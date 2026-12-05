"""Client-side rate limiting for running many documents through one provider.

Hosted providers cap requests per minute (RPM) and tokens per minute (TPM) and
answer HTTP 429 when a caller goes over. ``RateLimitedProvider`` wraps any
provider and is meant to be shared by every concurrent document in a batch:

- ``max_concurrency`` caps how many requests are in flight at once;
- ``requests_per_minute`` spaces request starts evenly to stay under RPM;
- a ``RateLimitError`` (a 429) is retried with exponential backoff and jitter,
  honouring the provider's ``retry_after`` when it sends one. The cooldown is
  shared, so one 429 holds back every waiting request instead of letting the
  rest of the batch run into the same limit.

TPM is enforced reactively through the 429 path; providers report it in the
same error.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from ..errors import RateLimitError
from .base import Message, Provider, ProviderResponse


@dataclass(slots=True)
class RateLimitStats:
    """Counters for one ``RateLimitedProvider``, for benchmarks and logs."""

    requests: int = 0
    rate_limited: int = 0
    wait_seconds: float = 0.0


class RateLimitedProvider:
    """Wrap a provider with a concurrency cap, RPM pacing and 429 backoff."""

    def __init__(
        self,
        provider: Provider,
        *,
        max_concurrency: int = 4,
        requests_per_minute: float | None = None,
        max_retries: int = 5,
        base_delay: float = 1.0,
        max_delay: float = 60.0,
        jitter: bool = True,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        if requests_per_minute is not None and requests_per_minute <= 0:
            raise ValueError("requests_per_minute must be positive")
        if max_retries < 0:
            raise ValueError("max_retries must not be negative")
        if base_delay < 0 or max_delay < base_delay:
            raise ValueError("require 0 <= base_delay <= max_delay")

        self._provider = provider
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._interval = 60.0 / requests_per_minute if requests_per_minute else 0.0
        self._max_retries = max_retries
        self._base_delay = base_delay
        self._max_delay = max_delay
        self._jitter = jitter
        self._sleep = sleep
        self._clock = clock
        self._lock = asyncio.Lock()
        self._next_start = 0.0
        self._cooldown_until = 0.0
        self.stats = RateLimitStats()

    @property
    def model(self) -> str | None:
        """Expose the wrapped provider's model (used by ``CachingProvider``)."""

        return getattr(self._provider, "model", None)

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        response_schema: dict[str, Any] | None = None,
    ) -> ProviderResponse:
        async with self._semaphore:
            retries = 0
            while True:
                await self._wait_for_slot()
                self.stats.requests += 1
                try:
                    return await self._provider.complete(
                        messages,
                        response_schema=response_schema,
                    )
                except RateLimitError as exc:
                    self.stats.rate_limited += 1
                    if retries >= self._max_retries:
                        raise
                    delay = self._backoff(retries, exc.retry_after)
                    retries += 1
                    self._cooldown_until = max(
                        self._cooldown_until, self._clock() + delay
                    )

    def _backoff(self, retries: int, retry_after: float | None) -> float:
        if retry_after is not None and retry_after >= 0:
            return min(retry_after, self._max_delay)
        delay = min(self._max_delay, self._base_delay * (2**retries))
        if self._jitter:
            delay *= random.uniform(0.5, 1.0)
        return delay

    async def _wait_for_slot(self) -> None:
        # Reserve a start time under the lock so concurrent callers queue up
        # one interval apart instead of all starting at once.
        async with self._lock:
            now = self._clock()
            start = max(now, self._next_start, self._cooldown_until)
            self._next_start = start + self._interval
        delay = start - now
        if delay > 0:
            self.stats.wait_seconds += delay
            await self._sleep(delay)
