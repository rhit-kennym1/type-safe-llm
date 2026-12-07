"""Chunked extraction with a real model (Ollama), not the fake invoice reader.

test_chunked_generation.py checks the splitting and merging logic with a fake
model that reads invoices perfectly. These tests send the same long invoices to
a real LLM, so they check that chunked extraction works with a model that can
make mistakes. Chunks come from the SCRUM-6 structure-aware chunker with
overlap, so items in the shared text are read twice and must be kept once.

Thresholds come from a measured run of llama3.2 on all 8 long invoices
(2026-12-06, 250/400/60 tokens): header fields 8/8 correct, 116 of 120 line
items found, total correct on 7/8 (see test_total_comes_from_the_page_that_states_it).

Requirements (same as test_ollama_provider.py):
- install the Ollama extra: pip install -e ".[ollama,dev]"
- run Ollama and pull a model: ollama pull llama3.2
- set RUN_OLLAMA_TESTS=1

Windows PowerShell, from py-wrapper-library:

    $env:RUN_OLLAMA_TESTS="1"
    $env:OLLAMA_TEST_MODEL="llama3.2"
    python -m pytest tests/integration/test_chunked_ollama.py -v

Takes about a minute on a laptop GPU: each of the 3 test documents is 3
chunks, one model call each, and results are shared between tests.
"""

from __future__ import annotations

import os
from collections import Counter

import pytest

pytest.importorskip("ollama")

from typedllm import TypedLLM, chunk_document  # noqa: E402
from typedllm.providers.ollama import OllamaProvider  # noqa: E402
from tests.fixtures.chunking.invoice_reader import load, normalize  # noqa: E402

RUN_OLLAMA_TESTS = os.getenv("RUN_OLLAMA_TESTS") == "1"
MODEL = os.getenv("OLLAMA_TEST_MODEL", "llama3.2")

pytestmark = pytest.mark.skipif(
    not RUN_OLLAMA_TESTS,
    reason="Set RUN_OLLAMA_TESTS=1 to run live Ollama tests.",
)

LONG = load()
DOCUMENTS = {document["id"]: document for document in LONG["documents"]}
SCHEMA = LONG["schema"]
PROMPT = LONG["prompt"]
# SCRUM-6 structure-aware chunking, sized so each test invoice is 3 chunks
# (the library default of 600 tokens would leave these invoices in one chunk).
SIZES = {"target_tokens": 250, "max_tokens": 400, "overlap_tokens": 60}

# long-invoice-01: the model got everything right in the measured run.
# long-invoice-02: the model read an overlapping item differently in the two
# chunks, which first left two real items duplicated in the merge.
TEST_DOCUMENTS = ["long-invoice-01", "long-invoice-02"]

HEADER_FIELDS = ["vendor", "invoice_number", "invoice_date", "currency", "payment_terms"]

# Lowest line-item recall in the measured run was 87% (13 of 15).
MIN_ITEM_RECALL = 0.75

_results: dict[str, object] = {}


async def extracted(document_id: str):
    """Run chunked extraction once per document; later tests reuse the result."""

    if document_id not in _results:
        provider = OllamaProvider(model=MODEL, options={"temperature": 0})
        _results[document_id] = await TypedLLM(provider).generate_chunked(
            DOCUMENTS[document_id]["text"],
            SCHEMA,
            instructions=PROMPT,
            document_id=document_id,
            **SIZES,
        )
    return _results[document_id]


def item_key(item: dict) -> tuple:
    item = normalize(item)
    return (item["description"], item["quantity"], item["unit_price"])


@pytest.mark.parametrize("document_id", TEST_DOCUMENTS)
async def test_document_is_split_and_every_chunk_answers(document_id):
    result = await extracted(document_id)

    expected_chunks = len(chunk_document(DOCUMENTS[document_id]["text"], **SIZES))
    assert len(result.chunks) == expected_chunks >= 3
    # One successful answer per chunk; a failed chunk would have raised.
    assert all(len(answers) == 1 for answers in result.chunk_results)
    assert all(answers[0].final_attempt.provider == "ollama" for answers in result.chunk_results)


@pytest.mark.parametrize("document_id", TEST_DOCUMENTS)
async def test_header_fields_are_correct(document_id):
    result = await extracted(document_id)
    expected = DOCUMENTS[document_id]["expected"]

    for field in HEADER_FIELDS:
        assert result.data[field] == expected[field], field


@pytest.mark.parametrize("document_id", TEST_DOCUMENTS)
async def test_most_line_items_are_found(document_id):
    result = await extracted(document_id)
    expected = [item_key(item) for item in DOCUMENTS[document_id]["expected"]["line_items"]]
    got = [item_key(item) for item in result.data["line_items"]]

    found = sum((Counter(got) & Counter(expected)).values())
    assert found / len(expected) >= MIN_ITEM_RECALL, f"{found}/{len(expected)} line items found"


@pytest.mark.parametrize("document_id", TEST_DOCUMENTS)
async def test_overlap_does_not_duplicate_items(document_id):
    # Every item in the overlap is extracted from two chunks; the merge must
    # keep it once. A real item appearing more often than on the invoice
    # means the boundary de-duplication missed it.
    result = await extracted(document_id)
    expected = Counter(item_key(item) for item in DOCUMENTS[document_id]["expected"]["line_items"])
    got = Counter(item_key(item) for item in result.data["line_items"])

    duplicated = {item: got[item] for item in expected if got[item] > expected[item]}
    assert duplicated == {}


@pytest.mark.xfail(
    reason=(
        "Known merge weakness: a chunk without the total sometimes answers 0 "
        "instead of null, and merge_chunks keeps the first non-null value, so "
        "it beats the real total from the last page. Wrong on 1 of 8 long "
        "invoices with llama3.2 (long-invoice-06; 4 of 8 before SCRUM-6 chunking)."
    ),
    strict=False,
)
async def test_total_comes_from_the_page_that_states_it():
    result = await extracted("long-invoice-06")

    assert normalize(result.data["total"]) == DOCUMENTS["long-invoice-06"]["expected"]["total"]
