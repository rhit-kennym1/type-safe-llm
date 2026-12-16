"""Structure-aware chunking for large documents, and chunked extraction.

Splitting (from SCRUM-6, see background-information/chunking-research.md):
the chunker keeps headings and paragraph boundaries when possible, then falls
back to sentence-aware token windows for oversized structural units. Token
counts are deterministic estimates based on lexical tokens; callers that use
a provider-specific tokenizer can replace the estimator at the boundary.
Overlap is copied exactly from the end of the previous chunk, starting at a
line break where the overlap contains one, so a line is never cut in half.

Extraction: ``TypedLLM.generate_chunked`` extracts one object from every chunk
and merges them field by field:

- each chunk is extracted against a relaxed copy of the schema in which every
  top-level field may be null, meaning "this part doesn't state it";
- array fields are joined in document order; with overlapping chunks, items
  repeated across a chunk boundary are kept once;
- any other field takes the first non-null value in document order, and later
  different values are recorded as conflicts;
- the merged object is validated against the caller's original schema, so
  chunking never weakens type safety.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
import re
from typing import Any, Callable

from ..errors import InvalidSchemaError


_TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)
_HEADING_RE = re.compile(r"^(?:#{1,6}\s+|(?:\d+(?:\.\d+)*[.)]?\s+))\S")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


@dataclass(frozen=True, slots=True)
class DocumentChunk:
    """A retrievable passage and the source metadata needed to cite it."""

    chunk_id: str
    document_id: str
    text: str
    token_count: int
    section: str | None
    paragraph_start: int
    paragraph_end: int
    parent_chunk_id: str | None = None


def estimate_tokens(text: str) -> int:
    """Return a stable, dependency-free token estimate for chunk sizing."""

    return len(_TOKEN_RE.findall(text))


def chunk_document(
    text: str,
    *,
    document_id: str = "document",
    target_tokens: int = 600,
    max_tokens: int = 900,
    overlap_tokens: int = 100,
    token_counter: Callable[[str], int] = estimate_tokens,
) -> tuple[DocumentChunk, ...]:
    """Split a document into structure-aware, bounded chunks.

    Headings are carried into the following passage. Paragraphs are packed
    until the target size; an oversized paragraph is split at sentence
    boundaries and, finally, token boundaries. Overlap is copied from the end
    of the previous chunk without creating a duplicate-only chunk.
    """

    if not text.strip():
        return ()
    if target_tokens < 1 or max_tokens < target_tokens:
        raise ValueError("require 1 <= target_tokens <= max_tokens")
    if overlap_tokens < 0 or overlap_tokens >= max_tokens:
        raise ValueError("overlap_tokens must be in [0, max_tokens)")

    units = _paragraph_units(text)
    chunks: list[DocumentChunk] = []
    pending: list[tuple[int, str, str | None]] = []

    def flush() -> None:
        if not pending:
            return
        start = pending[0][0]
        end = pending[-1][0]
        section = pending[-1][2]
        body = "\n\n".join(item[1] for item in pending).strip()
        if not body:
            pending.clear()
            return
        chunk_id = f"{document_id}:{len(chunks)}"
        chunks.append(
            DocumentChunk(
                chunk_id=chunk_id,
                document_id=document_id,
                text=body,
                token_count=token_counter(body),
                section=section,
                paragraph_start=start,
                paragraph_end=end,
            )
        )
        pending.clear()

    for paragraph_number, paragraph, section in units:
        pieces = _split_oversized(paragraph, max_tokens, token_counter)
        for piece in pieces:
            candidate = "\n\n".join(item[1] for item in pending + [(paragraph_number, piece, section)])
            if pending and token_counter(candidate) > target_tokens:
                previous_text = "\n\n".join(item[1] for item in pending)
                flush()
                overlap = _tail_tokens(previous_text, overlap_tokens)
                if overlap:
                    pending.append((paragraph_number, overlap, section))
            pending.append((paragraph_number, piece, section))
            if token_counter("\n\n".join(item[1] for item in pending)) >= target_tokens:
                flush()

    flush()
    return tuple(chunks)


def _paragraph_units(text: str) -> list[tuple[int, str, str | None]]:
    section: str | None = None
    units: list[tuple[int, str, str | None]] = []
    for number, raw in enumerate(re.split(r"\n\s*\n", text.strip()), start=0):
        paragraph = raw.strip()
        if not paragraph:
            continue
        if _HEADING_RE.match(paragraph.splitlines()[0]):
            section = paragraph.splitlines()[0].strip()
        units.append((number, paragraph, section))
    return units


def _split_oversized(
    text: str,
    max_tokens: int,
    token_counter: Callable[[str], int],
) -> list[str]:
    if token_counter(text) <= max_tokens:
        return [text]
    sentences = [part.strip() for part in _SENTENCE_RE.split(text) if part.strip()]
    if len(sentences) <= 1:
        return _token_windows(text, max_tokens)
    pieces: list[str] = []
    current: list[str] = []
    for sentence in sentences:
        candidate = " ".join(current + [sentence])
        if current and token_counter(candidate) > max_tokens:
            pieces.append(" ".join(current))
            current = [sentence]
        else:
            current.append(sentence)
    if current:
        pieces.append(" ".join(current))
    return [piece for sentence in pieces for piece in _split_oversized(sentence, max_tokens, token_counter)]


def _token_windows(text: str, max_tokens: int) -> list[str]:
    """Cut ``text`` every ``max_tokens`` tokens, keeping its original characters.

    Rebuilding the windows by joining tokens with spaces would turn "$35.70"
    into "$ 35 . 70", which a model can misread; slicing keeps the text as written.
    """

    starts = [match.start() for match in _TOKEN_RE.finditer(text)]
    windows: list[str] = []
    for i in range(0, len(starts), max_tokens):
        end = starts[i + max_tokens] if i + max_tokens < len(starts) else len(text)
        windows.append(text[starts[i]:end].strip())
    return windows


def _tail_tokens(text: str, count: int) -> str:
    """Return the end of ``text``, at most ``count`` tokens, copied exactly.

    If that tail contains a line break, the overlap starts on the line after
    it, so the next chunk never opens with the second half of a line (such as
    a line item with its description cut off). A tail inside one long line,
    as in running prose, is kept as is.
    """

    if count == 0:
        return ""
    starts = [match.start() for match in _TOKEN_RE.finditer(text)]
    if not starts:
        return ""
    start = starts[-count] if count <= len(starts) else starts[0]
    if start > 0 and text[start - 1] != "\n":
        newline = text.find("\n", start)
        if newline != -1 and text[newline + 1:].strip():
            start = newline + 1
    return text[start:].strip()


# --- chunked extraction ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ChunkConflict:
    """A field that different chunks gave different non-null values for.

    ``kept_chunk`` and ``other_chunk`` are positions in the chunk list.
    """

    field: str
    kept: Any
    kept_chunk: int
    other: Any
    other_chunk: int


def chunk_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Copy ``schema`` with every top-level property also allowing null.

    ``required`` is kept, so the model still answers every field, using null
    for what its part of the document doesn't state.
    """

    if schema.get("type") != "object" or not isinstance(schema.get("properties"), dict):
        raise InvalidSchemaError("chunked extraction needs an object schema with properties")

    relaxed = copy.deepcopy(schema)
    relaxed["properties"] = {
        name: _nullable(prop) for name, prop in relaxed["properties"].items()
    }
    return relaxed


def _nullable(prop: Any) -> Any:
    if not isinstance(prop, dict):
        return prop
    prop = dict(prop)
    kind = prop.get("type")
    if isinstance(kind, str):
        if kind != "null":
            prop["type"] = [kind, "null"]
    elif isinstance(kind, list):
        if "null" not in kind:
            prop["type"] = [*kind, "null"]
    else:
        return {"anyOf": [prop, {"type": "null"}]}
    if "enum" in prop and None not in prop["enum"]:
        prop["enum"] = [*prop["enum"], None]
    if "const" in prop:
        return {"anyOf": [prop, {"type": "null"}]}
    return prop


def chunk_prompt(instructions: str, chunk: DocumentChunk, index: int, total: int) -> str:
    """The user message for the chunk at position ``index`` of ``total``."""

    header = f"{instructions.strip()}\n\n" if instructions.strip() else ""
    # The research recommends the nearest heading with every chunk; a chunk
    # that starts mid-section doesn't contain it, so it is named here.
    section = (
        f"This part is in the section: {chunk.section}\n"
        if chunk.section and chunk.section not in chunk.text
        else ""
    )
    return (
        f"{header}"
        f"This is part {index + 1} of {total} of a longer document. "
        "Extract only what this part states. Use null for any field this part "
        "does not state, and an empty list when this part lists none. Do not "
        "calculate or guess values from other parts.\n"
        f"{section}\n"
        f'<document part="{index + 1}" of="{total}">\n{chunk.text}\n</document>'
    )


def whole_prompt(instructions: str, text: str) -> str:
    """The user message when the document fits in one call."""

    header = f"{instructions.strip()}\n\n" if instructions.strip() else ""
    return f"{header}<document>\n{text}\n</document>"


def _is_array_field(prop: Any) -> bool:
    if not isinstance(prop, dict):
        return False
    kind = prop.get("type")
    return kind == "array" or (isinstance(kind, list) and "array" in kind)


def merge_passes(
    pass_data: Sequence[dict[str, Any]],
    schema: dict[str, Any],
) -> dict[str, Any]:
    """Combine several passes over the same chunk.

    Single values: the first pass with a non-null value wins. Arrays: each
    later pass is aligned with the items so far, and items only it found are
    inserted where it placed them, so document order is kept. An item seen in
    every pass is kept once; a genuinely repeated item is kept as often as
    the passes agree it appears.
    """

    properties = schema["properties"]
    merged: dict[str, Any] = {}
    for name, prop in properties.items():
        values = [data.get(name) for data in pass_data]
        if _is_array_field(prop):
            lists = [value for value in values if isinstance(value, list)]
            items: list[Any] | None = None
            for value in lists:
                items = list(value) if items is None else _align(items, value)
            merged[name] = items
        else:
            merged[name] = next((v for v in values if v is not None), None)
    return merged


def _align(kept: list[Any], other: list[Any]) -> list[Any]:
    """Merge ``other`` into ``kept``, keeping both lists' order."""

    matcher = SequenceMatcher(None, [_key(i) for i in kept], [_key(i) for i in other],
                              autojunk=False)
    out: list[Any] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        out.extend(kept[i1:i2])
        if tag in ("insert", "replace"):
            out.extend(other[j1:j2])
    return out


def merge_chunks(
    chunk_data: Sequence[dict[str, Any] | None],
    schema: dict[str, Any],
    *,
    overlapping: bool = False,
) -> tuple[dict[str, Any], tuple[ChunkConflict, ...]]:
    """Merge per-chunk objects, in document order, into one object.

    ``None`` entries (chunks that failed) are skipped. Arrays are joined;
    other fields take the first non-null value, and each later different
    value is returned once as a conflict.

    With ``overlapping=True`` (chunks share text at their boundaries), items
    at the start of a chunk's array that repeat the end of the previous
    chunk's array are dropped, since they come from the shared text. Only
    the boundary is checked, so a genuine repeat elsewhere is kept; a genuine
    repeat exactly at a boundary is indistinguishable and is kept once.
    """

    merged: dict[str, Any] = {}
    conflicts: list[ChunkConflict] = []
    for name, prop in schema["properties"].items():
        if _is_array_field(prop):
            joined: list[Any] = []
            previous: list[Any] = []  # the previous chunk's items, if it succeeded
            for data in chunk_data:
                value = None if data is None else data.get(name)
                items = value if isinstance(value, list) else []
                start = _boundary_repeat(previous, items) if overlapping else 0
                joined.extend(items[start:])
                previous = items if data is not None else []
            merged[name] = joined
            continue

        kept: Any = None
        kept_chunk = -1
        reported: set[str] = set()
        for index, data in enumerate(chunk_data):
            value = None if data is None else data.get(name)
            if value is None:
                continue
            if kept_chunk < 0:
                kept, kept_chunk = value, index
            elif _key(value) != _key(kept) and _key(value) not in reported:
                reported.add(_key(value))
                conflicts.append(ChunkConflict(name, kept, kept_chunk, value, index))
        merged[name] = kept
    return merged, tuple(conflicts)


# A real model reading the shared text twice sometimes reads the last item or
# two differently (llama3.2 gave one item a different quantity in each chunk),
# so the repeated run may end up to this many items before the previous end.
_BOUNDARY_SLACK = 2


def _boundary_repeat(previous: Sequence[Any], items: Sequence[Any]) -> int:
    """How many items at the start of ``items`` repeat the end of ``previous``.

    Finds the longest run at the start of ``items`` that appears, item for
    item, among the last items of ``previous``, ending at most
    ``_BOUNDARY_SLACK`` items before its end. Items are compared exactly, so
    two different items with the same description are never merged.
    """

    previous_keys = [_key(i) for i in previous]
    item_keys = [_key(i) for i in items]
    for size in range(min(len(previous_keys), len(item_keys)), 0, -1):
        head = item_keys[:size]
        for end in range(len(previous_keys), max(size, len(previous_keys) - _BOUNDARY_SLACK) - 1, -1):
            if previous_keys[end - size:end] == head:
                return size
    return 0


def _key(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)
