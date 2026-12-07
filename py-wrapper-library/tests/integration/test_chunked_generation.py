"""TypedLLM.generate_chunked end to end, on long invoices built from the
benchmark invoices, with a fake model that reads only the chunk it is sent."""

import pytest

from typedllm import ChunkedOutputError, GenerationConfig, TypedLLM
from typedllm import chunk_document
from tests.fixtures.chunking.invoice_reader import (
    BENCHMARK_INVOICES,
    InvoiceReaderProvider,
    load,
    normalize,
)

LONG = load()
DOCUMENTS = LONG["documents"]
SCHEMA = LONG["schema"]
PROMPT = LONG["prompt"]


# Small enough that every long invoice splits into at least 3 overlapping chunks.
SMALL = {"target_tokens": 250, "max_tokens": 400, "overlap_tokens": 60}
TINY = {"target_tokens": 150, "max_tokens": 250, "overlap_tokens": 40}


async def extract(provider, text, **options):
    options = {**SMALL, **options}
    return await TypedLLM(provider).generate_chunked(text, SCHEMA, instructions=PROMPT, **options)


def count_chunks(text, sizes=SMALL):
    return len(chunk_document(text, **sizes))


@pytest.mark.parametrize("sizes", [TINY, SMALL, {"overlap_tokens": 0}],
                         ids=["tiny", "small", "small-no-overlap"])
@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda d: d["id"])
async def test_long_invoice_is_extracted_correctly(document, sizes):
    # With overlap, about 40 line items across the 8 invoices sit in two
    # chunks; the merge must keep each one once.
    result = await extract(InvoiceReaderProvider(), document["text"], **sizes)

    assert len(result.chunks) >= (3 if sizes.get("overlap_tokens", 1) else 2)
    assert normalize(result.data) == normalize(document["expected"])
    assert result.conflicts == ()


async def test_header_comes_from_page_one_and_total_from_the_last_page():
    document = DOCUMENTS[0]

    result = await extract(InvoiceReaderProvider(), document["text"])

    first, last = result.chunk_results[0][0].data, result.chunk_results[-1][0].data
    assert first["vendor"] == document["expected"]["vendor"]
    assert first["total"] is None
    assert last["total"] == document["expected"]["total"]
    assert last["vendor"] is None


async def test_one_call_per_chunk():
    provider = InvoiceReaderProvider()
    text = DOCUMENTS[3]["text"]

    result = await extract(provider, text)

    assert len(provider.calls) == count_chunks(text) == len(result.chunks)
    assert result.request_count == len(result.chunks)


async def test_chunks_are_sent_with_null_allowed():
    provider = InvoiceReaderProvider()

    await extract(provider, DOCUMENTS[0]["text"])

    for request, schema in provider.calls:
        assert "part " in request
        assert schema["properties"]["vendor"]["type"] == ["string", "null"]


async def test_short_document_takes_one_ordinary_call():
    import json

    invoice = json.loads(BENCHMARK_INVOICES.read_text(encoding="utf-8"))["documents"][0]
    provider = InvoiceReaderProvider()

    result = await extract(provider, invoice["text"])

    assert len(provider.calls) == 1
    request, schema = provider.calls[0]
    assert schema == SCHEMA
    assert "part " not in request
    assert normalize(result.data) == normalize(invoice["expected"])


async def test_a_second_pass_recovers_a_missed_item():
    document = DOCUMENTS[1]
    missed = document["expected"]["line_items"][5]["description"]

    one_pass = await extract(InvoiceReaderProvider(miss_on_first_pass=[missed]),
                             document["text"])
    two_passes = await extract(InvoiceReaderProvider(miss_on_first_pass=[missed]),
                               document["text"], passes=2)

    assert missed not in [item["description"] for item in one_pass.data["line_items"]]
    assert normalize(two_passes.data) == normalize(document["expected"])
    assert two_passes.request_count == 2 * len(two_passes.chunks)


async def test_two_clean_passes_do_not_double_items():
    document = DOCUMENTS[2]

    result = await extract(InvoiceReaderProvider(), document["text"], passes=2)

    assert normalize(result.data) == normalize(document["expected"])


async def test_each_chunk_gets_the_normal_retries():
    document = DOCUMENTS[4]

    result = await extract(InvoiceReaderProvider(invalid_first_answer=True),
                           document["text"])

    assert normalize(result.data) == normalize(document["expected"])
    assert result.request_count == 2 * len(result.chunks)


async def test_a_failing_chunk_is_reported_with_the_rest_kept():
    document = DOCUMENTS[0]
    chunks = chunk_document(document["text"], **SMALL)

    with pytest.raises(ChunkedOutputError) as caught:
        await extract(InvoiceReaderProvider(broken_parts=[2]), document["text"],
                      config=GenerationConfig(max_attempts=2))

    error = caught.value
    assert [chunk.chunk_id for chunk, _ in error.failed_chunks] == ["document:1"]
    assert error.partial_data["vendor"] == document["expected"]["vendor"]
    assert error.partial_data["total"] == document["expected"]["total"]
    kept = len(error.partial_data["line_items"])
    assert 0 < kept < len(document["expected"]["line_items"])
    assert len(chunks) >= 3


async def test_merged_object_must_still_satisfy_the_original_schema():
    text = DOCUMENTS[0]["text"].replace("From: ", "Sent by: ")

    with pytest.raises(ChunkedOutputError) as caught:
        await extract(InvoiceReaderProvider(), text)

    assert [issue.path for issue in caught.value.issues] == ["$.vendor"]


async def test_chunks_that_disagree_are_reported():
    document = DOCUMENTS[0]
    text = document["text"].replace("Total due:", "Invoice no.: WRONG-1\nTotal due:")

    result = await extract(InvoiceReaderProvider(), text)

    assert result.data["invoice_number"] == document["expected"]["invoice_number"]
    assert [(c.field, c.other) for c in result.conflicts] == [("invoice_number", "WRONG-1")]


async def test_concurrency_is_bounded():
    provider = InvoiceReaderProvider(delay=0.005)

    result = await extract(provider, DOCUMENTS[3]["text"], max_concurrency=3, **TINY)

    assert len(result.chunks) > 3
    assert provider.peak == 3


@pytest.mark.parametrize("options", [{"passes": 0}, {"max_concurrency": 0}, {"target_tokens": 0}])
async def test_bad_options_are_rejected(options):
    with pytest.raises(ValueError):
        await extract(InvoiceReaderProvider(), DOCUMENTS[0]["text"], **options)


async def test_empty_document_is_rejected():
    with pytest.raises(ValueError):
        await extract(InvoiceReaderProvider(), "")
