import asyncio

import pytest

from typedllm.errors import ProviderError, RateLimitError
from typedllm.providers.base import Message, ProviderResponse
from typedllm.providers.rate_limit import RateLimitedProvider


MESSAGES = [Message(role="user", content="hi")]


class FakeClock:
    """Virtual time: sleeping advances the clock instantly."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)


class ScriptedProvider:
    def __init__(self, *outcomes) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    async def complete(self, messages, *, response_schema=None) -> ProviderResponse:
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if isinstance(outcome, Exception):
            raise outcome
        return ProviderResponse(text=outcome)


def limited(provider, clock: FakeClock, **kwargs) -> RateLimitedProvider:
    return RateLimitedProvider(provider, sleep=clock.sleep, clock=clock, jitter=False, **kwargs)


async def test_retries_rate_limit_using_retry_after():
    clock = FakeClock()
    inner = ScriptedProvider(RateLimitError("429", retry_after=7.0), "done")
    provider = limited(inner, clock)

    response = await provider.complete(MESSAGES)

    assert response.text == "done"
    assert inner.calls == 2
    assert clock.sleeps == [7.0]
    assert provider.stats.rate_limited == 1
    assert provider.stats.requests == 2
    assert provider.stats.wait_seconds == pytest.approx(7.0)


async def test_backoff_is_exponential_without_retry_after():
    clock = FakeClock()
    inner = ScriptedProvider(RateLimitError("429"), RateLimitError("429"), RateLimitError("429"), "ok")
    provider = limited(inner, clock, base_delay=1.0, max_delay=3.0)

    await provider.complete(MESSAGES)

    assert clock.sleeps == [1.0, 2.0, 3.0]  # capped at max_delay


async def test_gives_up_after_max_retries():
    clock = FakeClock()
    inner = ScriptedProvider(*[RateLimitError("429")] * 5)
    provider = limited(inner, clock, max_retries=2)

    with pytest.raises(RateLimitError):
        await provider.complete(MESSAGES)

    assert inner.calls == 3


async def test_other_provider_errors_are_not_retried():
    clock = FakeClock()
    inner = ScriptedProvider(ProviderError("bad key"))
    provider = limited(inner, clock)

    with pytest.raises(ProviderError, match="bad key"):
        await provider.complete(MESSAGES)

    assert inner.calls == 1


async def test_requests_per_minute_spaces_out_starts():
    waits: list[float] = []

    async def record_wait(seconds: float) -> None:
        waits.append(seconds)

    # The clock stays at 0 while the requests are reserved together, so each
    # wait is that request's offset from the first start.
    provider = RateLimitedProvider(
        ScriptedProvider(),
        max_concurrency=10,
        requests_per_minute=60,
        sleep=record_wait,
        clock=lambda: 0.0,
    )

    await asyncio.gather(*(provider.complete(MESSAGES) for _ in range(4)))

    assert sorted(waits) == [1.0, 2.0, 3.0]  # first starts at once


async def test_concurrency_cap_limits_in_flight_requests():
    active = 0
    peak = 0

    class Slow:
        async def complete(self, messages, *, response_schema=None):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.005)
            active -= 1
            return ProviderResponse(text="ok")

    provider = RateLimitedProvider(Slow(), max_concurrency=3)

    await asyncio.gather(*(provider.complete(MESSAGES) for _ in range(10)))

    assert peak == 3


async def test_rate_limit_cooldown_holds_back_other_requests():
    clock = FakeClock()
    starts: list[tuple[str, float]] = []
    first = True

    class LimitedOnce:
        async def complete(self, messages, *, response_schema=None):
            nonlocal first
            starts.append((messages[0].content, clock.now))
            if first:
                first = False
                raise RateLimitError("429", retry_after=5.0)
            return ProviderResponse(text="ok")

    provider = limited(LimitedOnce(), clock, max_concurrency=1)

    await provider.complete([Message(role="user", content="a")])
    await provider.complete([Message(role="user", content="b")])

    # "b" waits out the cooldown set by "a"'s 429 rather than starting at once.
    assert starts == [("a", 0.0), ("a", 5.0), ("b", 5.0)]


def test_invalid_settings_are_rejected():
    inner = ScriptedProvider()
    with pytest.raises(ValueError):
        RateLimitedProvider(inner, max_concurrency=0)
    with pytest.raises(ValueError):
        RateLimitedProvider(inner, requests_per_minute=0)
    with pytest.raises(ValueError):
        RateLimitedProvider(inner, base_delay=5, max_delay=1)
