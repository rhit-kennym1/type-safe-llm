"""Structure-aware chunking for large documents.

The chunker keeps headings and paragraph boundaries when possible, then falls
back to sentence-aware token windows for oversized structural units. Token
counts are deterministic estimates based on lexical tokens; callers that use
a provider-specific tokenizer can replace the estimator at the boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Callable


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
        tokens = _TOKEN_RE.findall(text)
        return [" ".join(tokens[i : i + max_tokens]) for i in range(0, len(tokens), max_tokens)]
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


def _tail_tokens(text: str, count: int) -> str:
    if count == 0:
        return ""
    tokens = _TOKEN_RE.findall(text)
    return " ".join(tokens[-count:])
