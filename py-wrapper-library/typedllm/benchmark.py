"""Measure how long a batch of documents takes and where the time goes.

These helpers do not call a provider themselves. Pass a coroutine function that
processes one document and returns a ``GenerateResult`` (or anything with an
``attempts`` attribute). That keeps the same benchmark usable with the real
``TypedLLM`` client and with deterministic test doubles.

Each document's wall time is split into:

- ``provider_seconds``: waiting on the provider call (network + model);
- ``local_seconds``: parsing and validating responses in this process;
- ``overhead_seconds``: everything else, such as schema checks, prompt
  building and waiting for a concurrency slot or a rate-limit cooldown.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from time import perf_counter
from typing import Any

from .errors import TypedLLMError


DocumentProcessor = Callable[[str], Awaitable[Any]]


@dataclass(frozen=True, slots=True)
class DocumentTiming:
    """Measurements for one document."""

    index: int
    seconds: float
    provider_seconds: float
    local_seconds: float
    overhead_seconds: float
    requests: int
    input_tokens: int
    output_tokens: int
    succeeded: bool
    error: str | None = None


@dataclass(frozen=True, slots=True)
class BenchmarkResult:
    """Aggregate measurements for one benchmark run."""

    mode: str
    document_count: int
    succeeded: int
    total_seconds: float
    average_seconds: float
    provider_seconds: float
    local_seconds: float
    overhead_seconds: float
    request_count: int
    retry_count: int
    input_tokens: int
    output_tokens: int
    documents: tuple[DocumentTiming, ...]

    @property
    def failed(self) -> int:
        return self.document_count - self.succeeded

    @property
    def documents_per_minute(self) -> float:
        return 60.0 * self.document_count / self.total_seconds if self.total_seconds else 0.0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["failed"] = self.failed
        data["documents_per_minute"] = self.documents_per_minute
        return data


def _timing(index: int, seconds: float, outcome: Any) -> DocumentTiming:
    attempts = tuple(getattr(outcome, "attempts", ()))
    provider = 0.0
    attempt_total = 0.0
    input_tokens = 0
    output_tokens = 0

    for attempt in attempts:
        duration = float(getattr(attempt, "duration_ms", 0.0) or 0.0) / 1000.0
        provider_ms = getattr(attempt, "provider_duration_ms", None)
        # Older attempts without the split count wholly as provider time.
        provider += duration if provider_ms is None else float(provider_ms) / 1000.0
        attempt_total += duration
        input_tokens += getattr(attempt, "input_tokens", None) or 0
        output_tokens += getattr(attempt, "output_tokens", None) or 0

    failed = isinstance(outcome, BaseException)
    return DocumentTiming(
        index=index,
        seconds=seconds,
        provider_seconds=provider,
        local_seconds=max(0.0, attempt_total - provider),
        overhead_seconds=max(0.0, seconds - attempt_total),
        requests=len(attempts),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        succeeded=not failed,
        error=f"{type(outcome).__name__}: {outcome}" if failed else None,
    )


async def _timed(
    index: int,
    document: str,
    process_document: DocumentProcessor,
) -> tuple[DocumentTiming, Any]:
    started = perf_counter()
    try:
        outcome = await process_document(document)
    except TypedLLMError as exc:
        outcome = exc
    return _timing(index, perf_counter() - started, outcome), outcome


def _summarize(
    mode: str,
    total_seconds: float,
    timings: Sequence[DocumentTiming],
) -> BenchmarkResult:
    count = len(timings)
    requests = sum(timing.requests for timing in timings)
    return BenchmarkResult(
        mode=mode,
        document_count=count,
        succeeded=sum(timing.succeeded for timing in timings),
        total_seconds=total_seconds,
        average_seconds=(sum(t.seconds for t in timings) / count) if count else 0.0,
        provider_seconds=sum(t.provider_seconds for t in timings),
        local_seconds=sum(t.local_seconds for t in timings),
        overhead_seconds=sum(t.overhead_seconds for t in timings),
        request_count=requests,
        retry_count=sum(max(0, t.requests - 1) for t in timings),
        input_tokens=sum(t.input_tokens for t in timings),
        output_tokens=sum(t.output_tokens for t in timings),
        documents=tuple(timings),
    )


async def run_sequential(
    documents: Iterable[str],
    process_document: DocumentProcessor,
) -> tuple[BenchmarkResult, list[Any]]:
    """Process documents one after another: the baseline.

    Returns metrics plus one outcome per document, in order: the processor's
    result, or the ``TypedLLMError`` it raised.
    """

    started = perf_counter()
    pairs = [
        await _timed(index, document, process_document)
        for index, document in enumerate(documents)
    ]
    total = perf_counter() - started
    return _summarize("sequential", total, [p[0] for p in pairs]), [p[1] for p in pairs]


async def run_concurrent(
    documents: Iterable[str],
    process_document: DocumentProcessor,
    *,
    max_concurrency: int = 5,
) -> tuple[BenchmarkResult, list[Any]]:
    """Process documents concurrently, at most ``max_concurrency`` at a time.

    Outcomes keep input order so they line up with the sequential baseline.
    Summed provider time can exceed ``total_seconds`` here: that overlap is
    the speedup.
    """

    if max_concurrency < 1:
        raise ValueError("max_concurrency must be at least 1")

    semaphore = asyncio.Semaphore(max_concurrency)

    async def limited(index: int, document: str) -> tuple[DocumentTiming, Any]:
        async with semaphore:
            return await _timed(index, document, process_document)

    started = perf_counter()
    pairs = await asyncio.gather(
        *(limited(index, document) for index, document in enumerate(documents))
    )
    total = perf_counter() - started
    return (
        _summarize(f"concurrent x{max_concurrency}", total, [p[0] for p in pairs]),
        [p[1] for p in pairs],
    )


def format_report(results: Sequence[BenchmarkResult]) -> str:
    """Render benchmark runs as a plain-text comparison table."""

    if not results:
        return "(no benchmark runs)"

    baseline = results[0].total_seconds
    header = (
        f"{'mode':<16}{'docs':>6}{'ok':>5}{'total s':>10}{'s/doc':>8}"
        f"{'docs/min':>10}{'speedup':>9}{'requests':>10}{'retries':>9}"
        f"{'out tok':>9}{'provider':>10}{'local':>8}{'overhead':>10}"
    )
    lines = [header, "-" * len(header)]
    for result in results:
        accounted = result.provider_seconds + result.local_seconds + result.overhead_seconds
        share = (lambda part: f"{100 * part / accounted:.1f}%") if accounted else (lambda part: "-")
        speedup = baseline / result.total_seconds if result.total_seconds else 0.0
        lines.append(
            f"{result.mode:<16}{result.document_count:>6}{result.succeeded:>5}"
            f"{result.total_seconds:>10.2f}{result.average_seconds:>8.2f}"
            f"{result.documents_per_minute:>10.1f}{speedup:>8.2f}x"
            f"{result.request_count:>10}{result.retry_count:>9}{result.output_tokens:>9}"
            f"{share(result.provider_seconds):>10}{share(result.local_seconds):>8}"
            f"{share(result.overhead_seconds):>10}"
        )
    lines.append(
        "s/doc is mean per-document latency. provider/local/overhead are shares of "
        "summed per-document time."
    )
    return "\n".join(lines)
