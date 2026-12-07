"""Demo: chunked extraction of long invoices.

Takes the long, multi-page invoices in tests/fixtures/chunking/long_invoices.json
(built from the 25 benchmark invoices by make_long_invoices.py), splits each with
the SCRUM-6 structure-aware chunker (whole paragraphs up to --target-tokens, at
most --max-tokens, with --overlap-tokens repeated between neighbouring chunks),
extracts every chunk concurrently, merges, and checks the result against the
known answer.

The defaults here (250 / 400 / 60) are smaller than the library's SCRUM-6
defaults (600 / 900 / 100) because these invoices are only 415-767 tokens long:
at 600, six of the eight would fit in one chunk and nothing would be chunked.

One document, showing every chunk and what was extracted from it:

    python scripts/demo_chunking.py                          # offline fake reader
    python scripts/demo_chunking.py --provider ollama --model llama3.2
    python scripts/demo_chunking.py --document long-invoice-04 --target-tokens 150 --passes 2

All 8 documents, chunked against the whole document in one call:

    python scripts/demo_chunking.py --all --compare-whole --provider ollama --model llama3.2

Hosted model (OpenAI, or any OpenAI-compatible endpoint, as in benchmark_documents.py):

    $env:OPENAI_API_KEY = "sk-..."
    python scripts/demo_chunking.py --all --compare-whole --provider openai --model gpt-4o-mini

The offline "reader" provider is the deterministic fake from the tests: it shows
how chunking and merging work, not how accurate a real model is.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from typedllm import ChunkedOutputError, GenerationConfig, TypedLLM, TypedLLMError  # noqa: E402
from tests.fixtures.chunking.invoice_reader import (  # noqa: E402
    InvoiceReaderProvider,
    load,
    normalize,
)

FIELDS = ("vendor", "invoice_number", "invoice_date", "currency", "total", "payment_terms")


def make_provider(args: argparse.Namespace):
    if args.provider == "reader":
        return InvoiceReaderProvider(delay=0.05)
    if args.provider == "openai":
        from typedllm.providers.openai import OpenAICompatibleProvider

        return OpenAICompatibleProvider(
            args.model, base_url=args.base_url, api_key_env=args.api_key_env,
            provider_name=args.provider_name, options={"temperature": 0},
        )
    from typedllm.providers.ollama import OllamaProvider

    return OllamaProvider(args.model, host=args.base_url, options={"temperature": 0})


def compare(data: dict[str, Any] | None, expected: dict[str, Any]) -> dict[str, Any]:
    """Field-by-field check against the known answer."""

    data = normalize(data or {})
    expected = normalize(expected)
    fields = {name: data.get(name) == expected[name] for name in FIELDS}
    got = Counter(json.dumps(item, sort_keys=True) for item in data.get("line_items") or [])
    want = Counter(json.dumps(item, sort_keys=True) for item in expected["line_items"])
    found = sum((got & want).values())
    return {
        "fields": fields,
        "items_found": found,
        "items_expected": sum(want.values()),
        "items_extra": sum((got - want).values()),
        "items_in_order": data.get("line_items") == expected["line_items"],
        "correct": data == expected,
    }


async def run_chunked(llm: TypedLLM, document: dict, prompt: str, schema: dict,
                      args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        result = await llm.generate_chunked(
            document["text"], schema, instructions=prompt, document_id=document["id"],
            target_tokens=args.target_tokens, max_tokens=args.max_tokens,
            overlap_tokens=args.overlap_tokens,
            passes=args.passes, max_concurrency=args.concurrency,
        )
        error, data = None, result.data
    except ChunkedOutputError as exc:
        result, error, data = None, str(exc), exc.partial_data
    except TypedLLMError as exc:
        result, error, data = None, str(exc), None
    seconds = time.perf_counter() - started
    return {"result": result, "error": error, "data": data, "seconds": seconds,
            "check": compare(data, document["expected"])}


async def run_whole(llm: TypedLLM, document: dict, prompt: str, schema: dict) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        result = await llm.generate(
            f"{prompt}\n\n<document>\n{document['text']}\n</document>", schema)
        error, data, requests = None, result.data, result.attempt_count
    except TypedLLMError as exc:
        error, data = str(exc), None
        requests = len(getattr(exc, "attempts", ())) or 1
    seconds = time.perf_counter() - started
    return {"error": error, "data": data, "seconds": seconds, "requests": requests,
            "check": compare(data, document["expected"])}


def sizes(args: argparse.Namespace) -> str:
    return (f"target_tokens={args.target_tokens} max_tokens={args.max_tokens} "
            f"overlap_tokens={args.overlap_tokens}")


def mark(ok: bool) -> str:
    return "ok " if ok else "XX "


def show_one(document: dict, chunked: dict, whole: dict | None, args: argparse.Namespace) -> None:
    text = document["text"]
    print(f"\n{document['id']}: {len(text):,} characters, "
          f"{len(document['expected']['line_items'])} line items, "
          f"built from {', '.join(document['source_ids'])}")
    print(f"{sizes(args)}  passes={args.passes}  concurrency={args.concurrency}\n")

    result = chunked["result"]
    if result is not None:
        print(f"Split into {len(result.chunks)} chunks:")
        for index, (chunk, results) in enumerate(zip(result.chunks, result.chunk_results)):
            first_line = chunk.text.strip().splitlines()[0][:48]
            stated = {}
            for r in results:
                for name in FIELDS:
                    if r.data.get(name) is not None:
                        stated.setdefault(name, r.data[name])
            items = max(len(r.data.get("line_items") or []) for r in results)
            said = ", ".join(f"{k}={v}" for k, v in stated.items()) or "-"
            print(f"  [{index + 1}] paragraphs {chunk.paragraph_start:>2}-{chunk.paragraph_end:<2} "
                  f"{chunk.token_count:>4} tokens {first_line!r:40} items={items:<2} {said}")
        for conflict in result.conflicts:
            print(f"  conflict: {conflict.field} = {conflict.kept!r} (chunk {conflict.kept_chunk + 1})"
                  f", chunk {conflict.other_chunk + 1} said {conflict.other!r}")
        print()
    if chunked["error"]:
        print(f"Chunked extraction failed: {chunked['error']}\n")

    rows = [("chunked", chunked, result.request_count if result else "-")]
    if whole is not None:
        rows.append(("whole", whole, whole["requests"]))
    print(f"{'':10}" + "".join(f"{name:>15}" for name in FIELDS) + f"{'line items':>16}{'s':>8}{'requests':>10}")
    for label, run, requests in rows:
        check = run["check"]
        cells = "".join(f"{mark(check['fields'][name]):>15}" for name in FIELDS)
        items = f"{check['items_found']}/{check['items_expected']}"
        if check["items_extra"]:
            items += f" +{check['items_extra']}"
        print(f"{label:10}{cells}{items:>16}{run['seconds']:>8.1f}{requests!s:>10}")
    print()
    for label, run, _ in rows:
        print(f"{label}: {'CORRECT' if run['check']['correct'] else 'not an exact match'}")


def show_all(documents: list, outcomes: list, args: argparse.Namespace) -> None:
    print(f"\n{len(documents)} long invoices, {sizes(args)}, passes={args.passes}\n")
    header = f"{'document':18}{'chars':>7}{'chunks':>8}{'items (chunked)':>17}{'s':>7}{'ok':>5}"
    if args.compare_whole:
        header += f"{'items (whole)':>16}{'s':>7}{'ok':>5}"
    print(header)
    totals = Counter()
    for document, (chunked, whole) in zip(documents, outcomes):
        check = chunked["check"]
        chunks = len(chunked["result"].chunks) if chunked["result"] else "-"
        line = (f"{document['id']:18}{len(document['text']):>7,}{chunks!s:>8}"
                f"{check['items_found']:>8}/{check['items_expected']:<8}"
                f"{chunked['seconds']:>7.1f}{'yes' if check['correct'] else 'no':>5}")
        totals["chunked_correct"] += check["correct"]
        totals["chunked_s"] += chunked["seconds"]
        totals["items"] += check["items_expected"]
        totals["chunked_items"] += check["items_found"]
        if whole is not None:
            w = whole["check"]
            line += (f"{w['items_found']:>8}/{w['items_expected']:<7}"
                     f"{whole['seconds']:>7.1f}{'yes' if w['correct'] else 'no':>5}")
            totals["whole_correct"] += w["correct"]
            totals["whole_s"] += whole["seconds"]
            totals["whole_items"] += w["items_found"]
        print(line)
    print(f"\nchunked: {totals['chunked_correct']}/{len(documents)} exactly correct, "
          f"{totals['chunked_items']}/{totals['items']} line items, {totals['chunked_s']:.1f} s")
    if args.compare_whole:
        print(f"whole:   {totals['whole_correct']}/{len(documents)} exactly correct, "
              f"{totals['whole_items']}/{totals['items']} line items, {totals['whole_s']:.1f} s")


async def main(args: argparse.Namespace) -> int:
    fixture = load()
    documents = fixture["documents"]
    if not args.all:
        matches = [d for d in documents if d["id"] == args.document]
        if not matches:
            print(f"unknown document {args.document}; choose from "
                  + ", ".join(d["id"] for d in documents))
            return 2
        documents = matches

    llm = TypedLLM(make_provider(args), config=GenerationConfig(max_attempts=args.max_attempts))
    outcomes = []
    for document in documents:
        chunked = await run_chunked(llm, document, fixture["prompt"], fixture["schema"], args)
        whole = (await run_whole(llm, document, fixture["prompt"], fixture["schema"])
                 if args.compare_whole else None)
        outcomes.append((chunked, whole))
        if args.all:
            print(f"  {document['id']} done", file=sys.stderr)

    if args.all:
        show_all(documents, outcomes, args)
    else:
        show_one(documents[0], *outcomes[0], args)

    if args.output or args.all:
        out = Path(args.output) if args.output else (
            ROOT / "benchmark_output" / f"chunking_{datetime.now():%Y%m%d_%H%M%S}.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        report = {
            "provider": args.provider, "model": args.model or None,
            "target_tokens": args.target_tokens, "max_tokens": args.max_tokens,
            "overlap_tokens": args.overlap_tokens, "passes": args.passes,
            "documents": [
                {"id": d["id"], "chunked": {k: c[k] for k in ("seconds", "error", "check", "data")},
                 "whole": None if w is None else {k: w[k] for k in ("seconds", "error", "check", "data")}}
                for d, (c, w) in zip(documents, outcomes)
            ],
        }
        out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nreport saved to {out}")
    return 0


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--provider", choices=("reader", "ollama", "openai"), default="reader")
    parser.add_argument("--model", default="")
    parser.add_argument("--base-url", default=None,
                        help="OpenAI-compatible base URL, or the Ollama host")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--provider-name", default="openai")
    parser.add_argument("--document", default="long-invoice-02")
    parser.add_argument("--all", action="store_true", help="run all 8 documents and summarize")
    parser.add_argument("--target-tokens", type=int, default=250)
    parser.add_argument("--max-tokens", type=int, default=400)
    parser.add_argument("--overlap-tokens", type=int, default=60)
    parser.add_argument("--passes", type=int, default=1)
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--compare-whole", action="store_true",
                        help="also send each whole document in one call, for comparison")
    parser.add_argument("--output", default=None)
    args = parser.parse_args(argv)
    if args.provider != "reader" and not args.model:
        parser.error("--model is required for real providers")
    if args.base_url is None:
        args.base_url = ("http://localhost:11434" if args.provider == "ollama"
                         else "https://api.openai.com/v1")
    return args


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(asyncio.run(main(parse_args())))
