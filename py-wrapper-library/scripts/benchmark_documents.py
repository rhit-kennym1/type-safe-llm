"""Benchmark running many documents through TypedLLM, and compare speedups.

Runs the invoice fixture (25 documents) through these experiments:

  baseline     one document after another, full retries (the starting point)
  concurrency  the same documents with asyncio, at each --concurrency level
  fields       one after another, but retries keep fields that already passed
  cache        concurrent run with CachingProvider, cold and then warm

Every run shares one RateLimitedProvider, so hosted rate limits are respected.
A JSON report is written to benchmark_output/ (git-ignored).

Hosted model (OpenAI, or any OpenAI-compatible endpoint):

    pip install -e ".[openai]"
    $env:OPENAI_API_KEY = "sk-..."
    python scripts/benchmark_documents.py --provider openai --model gpt-4o-mini

    # Gemini through its OpenAI-compatible endpoint
    $env:GEMINI_API_KEY = "..."
    python scripts/benchmark_documents.py --provider openai --model gemini-2.5-flash `
        --base-url https://generativelanguage.googleapis.com/v1beta/openai `
        --api-key-env GEMINI_API_KEY --provider-name gemini

Ollama (local or remote):

    python scripts/benchmark_documents.py --provider ollama --model llama3.2

Offline, with a simulated hosted model (no key, no network; numbers come from
the simulator's latency model, NOT from a real provider):

    python scripts/benchmark_documents.py --provider simulated
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from typedllm import (  # noqa: E402
    CachingProvider,
    GenerationConfig,
    RateLimitedProvider,
    TypedLLM,
)
from typedllm.benchmark import (  # noqa: E402
    BenchmarkResult,
    format_report,
    run_concurrent,
    run_sequential,
)
from typedllm.errors import RateLimitError  # noqa: E402
from typedllm.providers.base import Message, ProviderResponse  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "benchmark" / "invoices.json"
EXPERIMENTS = ("baseline", "concurrency", "fields", "cache")


class SimulatedProvider:
    """Stand-in for a hosted model, with a simple latency and rate-limit model.

    Latency = time to first token + output tokens / tokens-per-second, with
    jitter. Every ``fail_every``-th document's first answer has a wrong type
    for ``total`` so retries are exercised. Requests over ``rpm`` in a rolling
    minute get a RateLimitError, like an HTTP 429.
    """

    model = "simulated-hosted"

    def __init__(
        self,
        documents: Sequence[dict[str, Any]],
        *,
        first_token_s: float = 0.6,
        tokens_per_s: float = 80.0,
        speed: float = 1.0,
        fail_every: int = 4,
        rpm: float | None = None,
        seed: int = 7,
    ) -> None:
        self._documents = documents
        self._first_token_s = first_token_s
        self._tokens_per_s = tokens_per_s
        self._speed = speed
        self._fail_every = fail_every
        self._rpm = rpm
        self._random = random.Random(seed)
        self._window: deque[float] = deque()

    def _document(self, messages: Sequence[Message]) -> tuple[int, dict[str, Any]]:
        user_text = messages[1].content
        for index, document in enumerate(self._documents):
            if document["text"] in user_text:
                return index, document
        raise ValueError("simulated provider received an unknown document")

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        response_schema: dict[str, Any] | None = None,
    ) -> ProviderResponse:
        if self._rpm:
            now = time.monotonic()
            while self._window and now - self._window[0] > 60.0 / self._speed:
                self._window.popleft()
            if len(self._window) >= self._rpm:
                retry_after = (60.0 / self._speed) - (now - self._window[0])
                raise RateLimitError("simulated 429", retry_after=max(0.0, retry_after))
            self._window.append(now)

        index, document = self._document(messages)
        answer: dict[str, Any] = dict(document["expected"])
        is_retry = len(messages) > 2

        if not is_retry and self._fail_every and index % self._fail_every == 0:
            answer["total"] = f"{answer['total']:,.2f}"  # a string: fails validation

        if response_schema is not None:
            wanted = response_schema.get("properties", {})
            answer = {key: value for key, value in answer.items() if key in wanted}

        text = json.dumps(answer)
        input_tokens = sum(len(message.content) for message in messages) // 4
        output_tokens = max(1, len(text) // 4)
        seconds = self._first_token_s + output_tokens / self._tokens_per_s
        seconds *= self._random.uniform(0.8, 1.25)
        await asyncio.sleep(seconds / self._speed)

        return ProviderResponse(
            text=text,
            provider="simulated",
            model=self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )


def make_base_provider(args: argparse.Namespace, documents: list[dict[str, Any]]):
    if args.provider == "simulated":
        return SimulatedProvider(
            documents,
            speed=args.sim_speed,
            rpm=args.sim_rpm,
            fail_every=args.sim_fail_every,
        )
    if args.provider == "openai":
        from typedllm.providers.openai import OpenAICompatibleProvider

        return OpenAICompatibleProvider(
            args.model,
            base_url=args.base_url,
            api_key_env=args.api_key_env,
            provider_name=args.provider_name,
            options={"temperature": 0},
        )
    if args.provider == "ollama":
        from typedllm.providers.ollama import OllamaProvider

        return OllamaProvider(args.model, host=args.base_url or "http://localhost:11434",
                              options={"temperature": 0})
    raise ValueError(args.provider)


def accuracy(outcomes: Sequence[Any], documents: Sequence[dict[str, Any]]) -> int:
    """Count documents whose extracted data exactly matches the ground truth."""

    correct = 0
    for outcome, document in zip(outcomes, documents):
        data = getattr(outcome, "data", None)
        if data is not None and _normalize(data) == _normalize(document["expected"]):
            correct += 1
    return correct


def _normalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _normalize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, float):
        return round(value, 2)
    return value


async def main(args: argparse.Namespace) -> int:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    documents = fixture["documents"][: args.documents]
    schema = fixture["schema"]
    prompts = [f"{fixture['prompt']}\n\n<document>\n{d['text']}\n</document>" for d in documents]

    base = make_base_provider(args, documents)
    limited = RateLimitedProvider(
        base,
        max_concurrency=max(args.concurrency),
        requests_per_minute=args.rpm,
        max_retries=args.max_rate_limit_retries,
    )
    full = GenerationConfig(retry_strategy="full")
    fields = GenerationConfig(retry_strategy="fields")

    def processor(llm: TypedLLM, config: GenerationConfig):
        async def process(prompt: str):
            return await llm.generate(prompt, schema, config=config)

        return process

    runs: list[tuple[BenchmarkResult, int, dict[str, Any]]] = []

    async def record(label: str, coro) -> None:
        before = asdict(limited.stats)
        result, outcomes = await coro
        after = asdict(limited.stats)
        result = _relabel(result, label)
        limits = {key: after[key] - before[key] for key in after}
        runs.append((result, accuracy(outcomes, documents), limits))
        print(f"  done: {label:<18} {result.total_seconds:7.2f}s", flush=True)

    llm = TypedLLM(limited)
    print(f"Running {len(documents)} documents on {args.provider}"
          f"{' / ' + args.model if args.model else ''}...", flush=True)

    if "baseline" in args.experiments:
        await record("sequential", run_sequential(prompts, processor(llm, full)))

    if "concurrency" in args.experiments:
        for level in args.concurrency:
            await record(f"concurrent x{level}",
                         run_concurrent(prompts, processor(llm, full), max_concurrency=level))

    if "fields" in args.experiments:
        await record("seq field-retry", run_sequential(prompts, processor(llm, fields)))

    if "cache" in args.experiments:
        cached = CachingProvider(limited)
        cached_llm = TypedLLM(cached)
        level = max(args.concurrency)
        for label in ("cache cold", "cache warm"):
            await record(f"{label} x{level}",
                         run_concurrent(prompts, processor(cached_llm, full), max_concurrency=level))

    results = [run[0] for run in runs]
    print()
    print(format_report(results))
    print()
    print(f"{'mode':<20}{'correct':>9}{'429s':>7}{'limiter wait s':>16}")
    for result, correct, limits in runs:
        print(f"{result.mode:<20}{correct:>5}/{result.document_count:<3}"
              f"{limits['rate_limited']:>7}{limits['wait_seconds']:>16.2f}")
    if args.provider == "simulated":
        print("\nNOTE: simulated provider. Timings come from its latency model, "
              "not from a real hosted model.")

    output = Path(args.output) if args.output else (
        ROOT / "benchmark_output" / f"benchmark-{args.provider}-{datetime.now():%Y%m%d-%H%M%S}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({
        "provider": args.provider,
        "model": args.model or getattr(base, "model", None),
        "documents": len(documents),
        "rpm": args.rpm,
        "runs": [
            {**result.to_dict(), "correct": correct, "rate_limit": limits}
            for result, correct, limits in runs
        ],
    }, indent=2), encoding="utf-8")
    print(f"\nWrote {output}")

    if hasattr(base, "aclose"):
        await base.aclose()
    return 0


def _relabel(result: BenchmarkResult, label: str) -> BenchmarkResult:
    from dataclasses import replace

    return replace(result, mode=label)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--provider", choices=("simulated", "openai", "ollama"), default="simulated")
    parser.add_argument("--model", default="")
    parser.add_argument("--base-url", default="https://api.openai.com/v1",
                        help="OpenAI-compatible base URL, or the Ollama host")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--provider-name", default="openai")
    parser.add_argument("--documents", type=int, default=25, help="how many fixture documents (max 25)")
    parser.add_argument("--concurrency", type=lambda s: [int(x) for x in s.split(",")],
                        default=[2, 5, 10], help="comma-separated levels, e.g. 2,5,10")
    parser.add_argument("--rpm", type=float, default=None,
                        help="client-side requests-per-minute budget (set to your tier's limit)")
    parser.add_argument("--max-rate-limit-retries", type=int, default=6)
    parser.add_argument("--experiments", type=lambda s: [x.strip() for x in s.split(",")],
                        default=list(EXPERIMENTS), help="comma-separated: " + ",".join(EXPERIMENTS))
    parser.add_argument("--output", default=None)
    parser.add_argument("--sim-speed", type=float, default=1.0,
                        help="simulated provider only: divide every delay by this")
    parser.add_argument("--sim-rpm", type=float, default=None,
                        help="simulated provider only: return 429 above this RPM")
    parser.add_argument("--sim-fail-every", type=int, default=4)
    args = parser.parse_args(argv)

    if args.provider != "simulated" and not args.model:
        parser.error("--model is required for real providers")
    if args.provider == "ollama" and args.base_url == "https://api.openai.com/v1":
        args.base_url = "http://localhost:11434"
    unknown = set(args.experiments) - set(EXPERIMENTS)
    if unknown:
        parser.error(f"unknown experiments: {', '.join(sorted(unknown))}")
    if any(level < 1 for level in args.concurrency):
        parser.error("--concurrency levels must be at least 1")
    return args


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(parse_args())))
