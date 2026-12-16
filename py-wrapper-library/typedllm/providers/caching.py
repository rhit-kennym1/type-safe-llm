"""Response caching so repeated provider requests are not paid for twice.

The cache key covers everything that determines the answer: every message
(including the system prompt, which embeds the schema), the response schema
sent to the provider, and a namespace naming the provider and model. A
different model, schema, prompt or document is therefore always a miss.

Caching is opt-in because it changes behaviour at temperature > 0: a cached
request returns the same output every time instead of a fresh sample. It pays
off when a batch is re-run (after a crash, a rate-limit failure or a code
change further down the pipeline) and when the same document appears more than
once. Identical requests already in flight are shared rather than sent twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from .base import Message, Provider, ProviderResponse


@dataclass(slots=True)
class CacheStats:
    hits: int = 0
    misses: int = 0


def cache_key(
    messages: Sequence[Message],
    response_schema: dict[str, Any] | None,
    namespace: str,
) -> str:
    """Return a stable SHA-256 key for one provider request."""

    payload = json.dumps(
        {
            "namespace": namespace,
            "messages": [[message.role, message.content] for message in messages],
            "response_schema": response_schema,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class CachingProvider:
    """Serve repeated requests from memory, and optionally from disk."""

    def __init__(
        self,
        provider: Provider,
        *,
        namespace: str | None = None,
        directory: str | Path | None = None,
    ) -> None:
        self._provider = provider
        self.namespace = namespace or (
            f"{type(provider).__name__}:{getattr(provider, 'model', None) or ''}"
        )
        self._directory = Path(directory) if directory is not None else None
        if self._directory is not None:
            self._directory.mkdir(parents=True, exist_ok=True)
        self._memory: dict[str, ProviderResponse] = {}
        self._in_flight: dict[str, asyncio.Task[ProviderResponse]] = {}
        self.stats = CacheStats()

    @property
    def model(self) -> str | None:
        return getattr(self._provider, "model", None)

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        response_schema: dict[str, Any] | None = None,
    ) -> ProviderResponse:
        key = cache_key(messages, response_schema, self.namespace)

        cached = self._memory.get(key) or self._read_disk(key)
        if cached is not None:
            self.stats.hits += 1
            self._memory[key] = cached
            return _as_hit(cached)

        task = self._in_flight.get(key)
        if task is not None:
            self.stats.hits += 1
            return _as_hit(await asyncio.shield(task))

        self.stats.misses += 1
        task = asyncio.ensure_future(
            self._provider.complete(messages, response_schema=response_schema)
        )
        self._in_flight[key] = task
        try:
            response = await asyncio.shield(task)
        finally:
            self._in_flight.pop(key, None)

        self._memory[key] = response
        self._write_disk(key, response)
        return response

    def _path(self, key: str) -> Path | None:
        return self._directory / f"{key}.json" if self._directory is not None else None

    def _read_disk(self, key: str) -> ProviderResponse | None:
        path = self._path(key)
        if path is None or not path.is_file():
            return None
        try:
            return ProviderResponse(**json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return None  # unreadable or stale entry: treat as a miss

    def _write_disk(self, key: str, response: ProviderResponse) -> None:
        path = self._path(key)
        if path is None:
            return
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(response), ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)


def _as_hit(response: ProviderResponse) -> ProviderResponse:
    # A cache hit costs no tokens; reporting the original counts would
    # double-count spend in benchmarks and cost estimates.
    return replace(response, input_tokens=0, output_tokens=0)
