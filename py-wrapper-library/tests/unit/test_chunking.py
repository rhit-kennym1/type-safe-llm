from typedllm import chunk_document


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
