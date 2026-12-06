import asyncio
from dataclasses import dataclass

import pytest

from typedllm.benchmark import format_report, run_concurrent, run_sequential
from typedllm.errors import TypedOutputError


@dataclass(frozen=True)
class FakeAttempt:
    duration_ms: float
    provider_duration_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class FakeResult:
    attempts: tuple[FakeAttempt, ...]


def result(*durations: float) -> FakeResult:
    return FakeResult(tuple(FakeAttempt(duration) for duration in durations))


async def test_sequential_counts_requests_retries_and_tokens():
    async def process(document: str) -> FakeResult:
        if document == "retry":
            return FakeResult((FakeAttempt(10.0, 8.0, 100, 20), FakeAttempt(20.0, 18.0, 150, 30)))
        return FakeResult((FakeAttempt(15.0, 15.0, 90, 25),))

    metrics, outcomes = await run_sequential(["retry", "ok"], process)

    assert len(outcomes) == 2
    assert metrics.mode == "sequential"
    assert metrics.document_count == 2
    assert metrics.succeeded == 2
    assert metrics.request_count == 3
    assert metrics.retry_count == 1
    assert metrics.provider_seconds == pytest.approx(0.041)
    assert metrics.local_seconds == pytest.approx(0.004)
    assert metrics.input_tokens == 340
    assert metrics.output_tokens == 75
    assert [doc.requests for doc in metrics.documents] == [2, 1]


async def test_attempts_without_provider_split_count_as_provider_time():
    async def process(document: str) -> FakeResult:
        return result(30.0)

    metrics, _ = await run_sequential(["a"], process)

    assert metrics.provider_seconds == pytest.approx(0.03)
    assert metrics.local_seconds == 0.0


async def test_overhead_is_time_outside_attempts():
    async def process(document: str) -> FakeResult:
        await asyncio.sleep(0.02)
        return result(1.0)

    metrics, _ = await run_sequential(["a"], process)

    assert metrics.overhead_seconds >= 0.015


async def test_library_failures_are_recorded_not_raised():
    async def process(document: str) -> FakeResult:
        if document == "bad":
            raise TypedOutputError((FakeAttempt(5.0), FakeAttempt(5.0)))  # type: ignore[arg-type]
        return result(5.0)

    metrics, outcomes = await run_sequential(["ok", "bad"], process)

    assert metrics.succeeded == 1
    assert metrics.failed == 1
    assert metrics.request_count == 3
    assert isinstance(outcomes[1], TypedOutputError)
    assert "TypedOutputError" in metrics.documents[1].error


async def test_unexpected_errors_propagate():
    async def process(document: str) -> FakeResult:
        raise KeyError("bug")

    with pytest.raises(KeyError):
        await run_sequential(["a"], process)


async def test_concurrent_processing_is_bounded_and_preserves_order():
    active = 0
    peak = 0

    async def process(document: str) -> str:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01 if document == "first" else 0.001)
        active -= 1
        return document

    metrics, outcomes = await run_concurrent(
        ["first", "second", "third", "fourth"],
        process,
        max_concurrency=2,
    )

    assert peak == 2
    assert metrics.mode == "concurrent x2"
    assert metrics.document_count == 4
    assert outcomes == ["first", "second", "third", "fourth"]
    assert [doc.index for doc in metrics.documents] == [0, 1, 2, 3]


async def test_concurrency_overlaps_waiting():
    async def process(document: str) -> FakeResult:
        await asyncio.sleep(0.05)
        return result(50.0)

    sequential, _ = await run_sequential(["a"] * 4, process)
    concurrent, _ = await run_concurrent(["a"] * 4, process, max_concurrency=4)

    assert concurrent.total_seconds < sequential.total_seconds / 2


async def test_invalid_concurrency_is_rejected():
    async def process(document: str) -> FakeResult:
        return result(1.0)

    with pytest.raises(ValueError, match="max_concurrency"):
        await run_concurrent([], process, max_concurrency=0)


async def test_report_lists_each_run_with_speedup():
    async def process(document: str) -> FakeResult:
        return result(1.0)

    first, _ = await run_sequential(["a", "b"], process)
    second, _ = await run_concurrent(["a", "b"], process, max_concurrency=2)

    report = format_report([first, second])

    assert "sequential" in report
    assert "concurrent x2" in report
    assert "1.00x" in report
    assert first.to_dict()["failed"] == 0
