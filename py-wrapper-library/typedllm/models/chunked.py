"""Result model for chunked extraction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core.chunking import ChunkConflict, DocumentChunk
from .result import GenerateResult


@dataclass(frozen=True, slots=True)
class ChunkedResult:
    """A merged, validated object plus how each chunk contributed.

    ``chunk_results[i]`` holds one ``GenerateResult`` per successful pass over
    ``chunks[i]``. A document that fit in one call has one chunk and one
    result, produced with the original schema and prompt.
    """

    data: Any
    chunks: tuple[DocumentChunk, ...]
    chunk_results: tuple[tuple[GenerateResult, ...], ...]
    conflicts: tuple[ChunkConflict, ...] = ()

    @property
    def request_count(self) -> int:
        return sum(r.attempt_count for results in self.chunk_results for r in results)
