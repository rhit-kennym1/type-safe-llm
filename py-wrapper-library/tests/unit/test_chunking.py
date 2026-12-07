"""Unit tests for core/chunking.py: splitting, the per-chunk schema, merging."""

import copy

import pytest

from typedllm import chunk_document
from typedllm.core.chunking import (
    DocumentChunk,
    chunk_prompt,
    chunk_schema,
    merge_chunks,
    merge_passes,
)
from typedllm.core.validation import validate_output
from typedllm.errors import InvalidSchemaError
from tests.fixtures.chunking.invoice_reader import load

LONG = load()
DOCUMENTS = LONG["documents"]
SCHEMA = LONG["schema"]
# (target_tokens, max_tokens, overlap_tokens); the last is the SCRUM-6 default.
SIZES = [(150, 250, 40), (250, 400, 60), (600, 900, 100)]


# --- chunk_document: SCRUM-6's original tests --------------------------------


def test_chunking_preserves_heading_and_metadata():
    chunks = chunk_document(
        "# Contract Terms\n\nThe first clause applies.\n\nThe second clause applies.",
        document_id="contract-1",
        target_tokens=5,
        max_tokens=20,
        overlap_tokens=1,
    )

    assert len(chunks) >= 1
    assert chunks[0].document_id == "contract-1"
    assert chunks[0].section == "# Contract Terms"
    assert chunks[0].chunk_id == "contract-1:0"


def test_oversized_text_is_bounded():
    chunks = chunk_document(
        "one two three four five six seven eight nine ten",
        target_tokens=3,
        max_tokens=4,
        overlap_tokens=1,
    )

    assert len(chunks) > 1
    assert all(chunk.token_count <= 4 for chunk in chunks)


def test_empty_text_returns_no_chunks():
    assert chunk_document("   ") == ()


# --- chunk_document on the long invoices -------------------------------------


def chunks_of(document, sizes):
    target, maximum, overlap = sizes
    return chunk_document(document["text"], document_id=document["id"], target_tokens=target,
                          max_tokens=maximum, overlap_tokens=overlap)


@pytest.mark.parametrize("sizes", SIZES, ids=str)
@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda d: d["id"])
def test_chunks_stay_within_the_token_limit(document, sizes):
    chunks = chunks_of(document, sizes)

    assert all(chunk.token_count <= sizes[1] for chunk in chunks)
    assert [chunk.chunk_id for chunk in chunks] == [f"{document['id']}:{i}" for i in range(len(chunks))]
    starts = [chunk.paragraph_start for chunk in chunks]
    assert starts == sorted(starts)


@pytest.mark.parametrize("sizes", SIZES, ids=str)
@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda d: d["id"])
def test_chunk_text_is_copied_exactly_from_the_document(document, sizes):
    # Paragraphs and overlap are joined with a blank line; every part must be
    # the document's own text, not rebuilt from tokens ("$35.70", not "$ 35 . 70").
    for chunk in chunks_of(document, sizes):
        for part in chunk.text.split("\n\n"):
            assert part in document["text"]


@pytest.mark.parametrize("sizes", SIZES, ids=str)
@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda d: d["id"])
def test_every_line_item_is_whole_in_some_chunk_and_never_cut(document, sizes):
    chunks = chunks_of(document, sizes)
    document_lines = set(document["text"].splitlines())

    for line in document["text"].splitlines():
        if line.startswith("- "):
            assert any(line in chunk.text.splitlines() for chunk in chunks), line
    for chunk in chunks:
        for line in chunk.text.splitlines():
            if line.startswith("- "):
                assert line in document_lines, f"cut line item: {line!r}"


def test_long_invoices_are_split_below_the_default_size():
    for document in DOCUMENTS:
        assert len(chunks_of(document, (250, 400, 60))) >= 3


def test_overlap_starts_on_a_line_and_repeats_the_previous_chunk():
    chunks = chunks_of(DOCUMENTS[3], (250, 400, 60))

    for previous, chunk in zip(chunks, chunks[1:]):
        first_part = chunk.text.split("\n\n")[0]
        # The opening part either repeats the end of the previous chunk or,
        # when that chunk ended without needing overlap, is new text.
        if first_part in previous.text:
            assert previous.text.endswith(first_part)
        assert not first_part.startswith((" ", "x ", ": "))


def test_overlap_inside_one_long_line_is_kept_as_prose():
    text = "Intro paragraph here.\n\n" + " ".join(f"word{i}" for i in range(60))

    chunks = chunk_document(text, target_tokens=40, max_tokens=50, overlap_tokens=5)

    assert all(part in text for chunk in chunks for part in chunk.text.split("\n\n"))


def test_token_window_fallback_keeps_original_characters():
    text = "$35.70;$12.10;$99.99;$1.00"  # no spaces or sentences to split on

    chunks = chunk_document(text, target_tokens=4, max_tokens=5, overlap_tokens=0)

    assert "".join(chunk.text for chunk in chunks) == text
    assert all(" " not in chunk.text for chunk in chunks)


def test_bad_sizes_are_rejected():
    with pytest.raises(ValueError):
        chunk_document("text", target_tokens=0)
    with pytest.raises(ValueError):
        chunk_document("text", target_tokens=10, max_tokens=5)
    with pytest.raises(ValueError):
        chunk_document("text", max_tokens=10, target_tokens=5, overlap_tokens=10)


# --- chunk_schema ------------------------------------------------------------


def test_every_top_level_field_accepts_null():
    relaxed = chunk_schema(SCHEMA)
    all_null = {name: None for name in SCHEMA["properties"]}

    assert validate_output(all_null, relaxed) == ()
    assert validate_output(all_null, SCHEMA) != ()


def test_relaxed_schema_keeps_the_rest_of_the_rules():
    relaxed = chunk_schema(SCHEMA)

    assert relaxed["required"] == SCHEMA["required"]
    assert relaxed["additionalProperties"] is False
    assert relaxed["properties"]["line_items"]["items"] == SCHEMA["properties"]["line_items"]["items"]
    assert relaxed["properties"]["currency"]["enum"] == ["USD", "EUR", "GBP", None]
    assert relaxed["properties"]["payment_terms"]["type"] == ["string", "null"]
    # A wrong type is still rejected.
    assert validate_output({**{n: None for n in SCHEMA["properties"]}, "total": "12.00"}, relaxed)
    # So is a bad date, when one is given.
    assert validate_output({**{n: None for n in SCHEMA["properties"]},
                            "invoice_date": "June 1"}, relaxed)


def test_relaxing_does_not_change_the_original():
    before = copy.deepcopy(SCHEMA)

    chunk_schema(SCHEMA)

    assert SCHEMA == before


def test_property_without_a_type_is_wrapped():
    schema = {"type": "object", "properties": {"x": {"$ref": "#/$defs/thing"}}}

    assert chunk_schema(schema)["properties"]["x"] == {
        "anyOf": [{"$ref": "#/$defs/thing"}, {"type": "null"}]
    }


def test_non_object_schema_is_rejected():
    with pytest.raises(InvalidSchemaError):
        chunk_schema({"type": "array", "items": {"type": "string"}})


def make_chunk(text, section=None):
    return DocumentChunk("doc:1", "doc", text, 1, section, 0, 0)


def test_chunk_prompt_names_the_part():
    prompt = chunk_prompt("Extract the invoice.", make_chunk("body"), 1, 3)

    assert prompt.startswith("Extract the invoice.")
    assert "part 2 of 3" in prompt
    assert '<document part="2" of="3">\nbody\n</document>' in prompt
    assert "section" not in prompt


def test_chunk_prompt_names_a_section_the_chunk_starts_inside():
    prompt = chunk_prompt("", make_chunk("clause text", section="## 4. Payment"), 0, 2)

    assert "This part is in the section: ## 4. Payment" in prompt


def test_chunk_prompt_skips_a_section_heading_already_in_the_text():
    prompt = chunk_prompt("", make_chunk("## 4. Payment\n\nclause", section="## 4. Payment"), 0, 2)

    assert "This part is in the section" not in prompt


# --- merging -----------------------------------------------------------------

ITEM_A = {"description": "a", "quantity": 1, "unit_price": 1.0}
ITEM_B = {"description": "b", "quantity": 2, "unit_price": 2.0}
ITEM_C = {"description": "c", "quantity": 3, "unit_price": 3.0}


def blank(**fields):
    return {**{name: None for name in SCHEMA["properties"]}, "line_items": [], **fields}


def test_lists_join_in_document_order():
    merged, _ = merge_chunks(
        [blank(line_items=[ITEM_A]), blank(line_items=[ITEM_B, ITEM_C])], SCHEMA
    )

    assert merged["line_items"] == [ITEM_A, ITEM_B, ITEM_C]


def test_repeated_items_in_different_chunks_are_both_kept():
    merged, _ = merge_chunks([blank(line_items=[ITEM_A]), blank(line_items=[ITEM_A])], SCHEMA)

    assert merged["line_items"] == [ITEM_A, ITEM_A]


def test_single_values_take_the_first_stated():
    merged, conflicts = merge_chunks(
        [blank(vendor="Acme"), blank(total=12.5), blank()], SCHEMA
    )

    assert merged["vendor"] == "Acme"
    assert merged["total"] == 12.5
    assert merged["payment_terms"] is None
    assert conflicts == ()


def test_disagreeing_chunks_are_reported():
    merged, conflicts = merge_chunks(
        [blank(invoice_number="A-1"), blank(), blank(invoice_number="A-2")], SCHEMA
    )

    assert merged["invoice_number"] == "A-1"
    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert (conflict.field, conflict.kept, conflict.kept_chunk) == ("invoice_number", "A-1", 0)
    assert (conflict.other, conflict.other_chunk) == ("A-2", 2)


def test_agreeing_chunks_are_not_a_conflict():
    _, conflicts = merge_chunks([blank(currency="USD"), blank(currency="USD")], SCHEMA)

    assert conflicts == ()


def test_failed_chunks_are_skipped():
    merged, _ = merge_chunks([None, blank(vendor="Acme", line_items=[ITEM_B])], SCHEMA)

    assert merged["vendor"] == "Acme"
    assert merged["line_items"] == [ITEM_B]


def test_passes_union_their_items():
    merged = merge_passes(
        [blank(line_items=[ITEM_A, ITEM_B]), blank(line_items=[ITEM_A, ITEM_C])], SCHEMA
    )

    assert merged["line_items"] == [ITEM_A, ITEM_B, ITEM_C]


def test_passes_keep_an_item_as_often_as_one_pass_saw_it():
    merged = merge_passes(
        [blank(line_items=[ITEM_A, ITEM_A]), blank(line_items=[ITEM_A])], SCHEMA
    )

    assert merged["line_items"] == [ITEM_A, ITEM_A]


def test_passes_take_the_first_stated_value():
    merged = merge_passes([blank(), blank(total=9.0), blank(total=10.0)], SCHEMA)

    assert merged["total"] == 9.0


def test_an_item_found_by_a_later_pass_keeps_its_place():
    merged = merge_passes(
        [blank(line_items=[ITEM_A, ITEM_C]), blank(line_items=[ITEM_A, ITEM_B, ITEM_C])], SCHEMA
    )

    assert merged["line_items"] == [ITEM_A, ITEM_B, ITEM_C]


# --- merging overlapping chunks ----------------------------------------------


def test_items_repeated_across_an_overlap_are_kept_once():
    merged, _ = merge_chunks(
        [blank(line_items=[ITEM_A, ITEM_B]), blank(line_items=[ITEM_B, ITEM_C])],
        SCHEMA, overlapping=True,
    )

    assert merged["line_items"] == [ITEM_A, ITEM_B, ITEM_C]


def test_longest_repeated_run_is_removed():
    merged, _ = merge_chunks(
        [blank(line_items=[ITEM_A, ITEM_B, ITEM_C]), blank(line_items=[ITEM_B, ITEM_C, ITEM_A])],
        SCHEMA, overlapping=True,
    )

    assert merged["line_items"] == [ITEM_A, ITEM_B, ITEM_C, ITEM_A]


def test_without_overlap_boundary_repeats_are_genuine():
    merged, _ = merge_chunks(
        [blank(line_items=[ITEM_A, ITEM_B]), blank(line_items=[ITEM_B, ITEM_C])], SCHEMA,
    )

    assert merged["line_items"] == [ITEM_A, ITEM_B, ITEM_B, ITEM_C]


def test_repeat_away_from_the_boundary_is_kept():
    merged, _ = merge_chunks(
        [blank(line_items=[ITEM_A, ITEM_B]), blank(line_items=[ITEM_C, ITEM_A])],
        SCHEMA, overlapping=True,
    )

    assert merged["line_items"] == [ITEM_A, ITEM_B, ITEM_C, ITEM_A]


def test_no_overlap_check_across_a_failed_chunk():
    # Chunk 3 overlaps chunk 2, which failed, not chunk 1.
    merged, _ = merge_chunks(
        [blank(line_items=[ITEM_A]), None, blank(line_items=[ITEM_A, ITEM_B])],
        SCHEMA, overlapping=True,
    )

    assert merged["line_items"] == [ITEM_A, ITEM_A, ITEM_B]


def test_a_conflicting_value_seen_twice_is_reported_once():
    _, conflicts = merge_chunks(
        [blank(total=10.0), blank(total=99.0), blank(total=99.0)], SCHEMA, overlapping=True,
    )

    assert [(c.field, c.other, c.other_chunk) for c in conflicts] == [("total", 99.0, 1)]


ITEM_D = {"description": "d", "quantity": 4, "unit_price": 4.0}
ITEM_D_MISREAD = {"description": "d", "quantity": 40, "unit_price": 4.0}


def test_overlap_is_removed_when_the_model_misreads_the_last_shared_item():
    # Seen with llama3.2 on long-invoice-02: the third shared item got a
    # different quantity in each chunk, so the runs didn't match exactly.
    merged, _ = merge_chunks(
        [blank(line_items=[ITEM_A, ITEM_B, ITEM_C, ITEM_D_MISREAD]),
         blank(line_items=[ITEM_B, ITEM_C, ITEM_D, ITEM_A])],
        SCHEMA, overlapping=True,
    )

    assert merged["line_items"] == [ITEM_A, ITEM_B, ITEM_C, ITEM_D_MISREAD, ITEM_D, ITEM_A]


def test_a_run_far_from_the_boundary_is_not_treated_as_overlap():
    # B, C end three items before chunk 1's end: beyond the allowed slack.
    merged, _ = merge_chunks(
        [blank(line_items=[ITEM_B, ITEM_C, ITEM_A, ITEM_D, ITEM_A]),
         blank(line_items=[ITEM_B, ITEM_C])],
        SCHEMA, overlapping=True,
    )

    assert merged["line_items"] == [ITEM_B, ITEM_C, ITEM_A, ITEM_D, ITEM_A, ITEM_B, ITEM_C]


def test_same_description_with_a_different_price_is_a_different_item():
    merged, _ = merge_chunks(
        [blank(line_items=[ITEM_A, ITEM_D]), blank(line_items=[ITEM_D_MISREAD])],
        SCHEMA, overlapping=True,
    )

    assert merged["line_items"] == [ITEM_A, ITEM_D, ITEM_D_MISREAD]
