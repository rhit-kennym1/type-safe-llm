"""Public developer-facing entry point."""
from __future__ import annotations

import asyncio
from typing import Any

from .config import GenerationConfig
from .errors import ChunkedOutputError, TypedLLMError
from .core import chunking
from .core.pipeline import GenerationPipeline
from .core.validation import validate_output
from .models.chunked import ChunkedResult
from .models.request import GenerateRequest
from .models.result import GenerateResult
from .providers.base import Provider
from .safeguards import ExtractionResult, Safeguards
from .typed import schema_for_type

T = TypeVar("T")


class TypedLLM:
    """Generate structured output validated by JSON Schema and Python types."""

    def __init__(
        self,
        provider: Provider,
        *,
        config: GenerationConfig | None = None,
        safeguards: Safeguards | None = None,
        on_attempt: AttemptCallback | None = None,
    ) -> None:
        self._config = config or GenerationConfig()
        self._safeguards = safeguards or Safeguards()
        self._pipeline = GenerationPipeline(provider, on_attempt)
        self._extraction = ExtractionRunner(provider, on_attempt)

    async def generate(
        self,
        prompt: str,
        schema: dict[str, Any],
        *,
        config: GenerationConfig | None = None,
    ) -> GenerateResult[Any]:
        return await self._pipeline.run(GenerateRequest(prompt, schema, config or self._config))

    async def generate_typed(
        self,
        prompt: str,
        output_type: type[T] | Any,
        *,
        config: GenerationConfig | None = None,
    ) -> GenerateResult[T]:
        schema = schema_for_type(output_type)
        return await self._pipeline.run(GenerateRequest(prompt, schema, config or self._config, output_type))

    async def extract(
        self,
        prompt: str,
        output_type: type[T] | Any,
        *,
        source: str | None = None,
        safeguards: Safeguards | None = None,
        config: GenerationConfig | None = None,
    ) -> ExtractionResult[T]:
        """Extract a typed value from source text with optional grounding safeguards."""
        if not prompt.strip():
            raise ValueError("prompt must not be empty")
        actual_source = prompt if source is None else source
        return await self._extraction.run(
            prompt=prompt,
            source=actual_source,
            schema=schema_for_type(output_type),
            output_type=output_type,
            config=config or self._config,
            safeguards=safeguards or self._safeguards,
        )
        return await self._pipeline.run(request)

    async def generate_chunked(
        self,
        document: str,
        schema: dict[str, Any],
        *,
        instructions: str = "",
        document_id: str = "document",
        target_tokens: int = 600,
        max_tokens: int = 900,
        overlap_tokens: int = 100,
        passes: int = 1,
        max_concurrency: int = 5,
        config: GenerationConfig | None = None,
    ) -> ChunkedResult:
        """Extract one object from a document that may be too long for one call.

        The document is split with ``chunk_document`` (structure-aware: whole
        paragraphs packed up to ``target_tokens``, at most ``max_tokens``, with
        ``overlap_tokens`` of the previous chunk repeated at the start of the
        next; see ``core/chunking.py``). Every chunk is extracted ``passes``
        times, at most ``max_concurrency`` calls at once, and the results are
        merged and validated against ``schema``. Items repeated across a chunk
        boundary because of the overlap are kept once.

        A document that fits in one chunk, with ``passes=1``, takes exactly one
        ordinary ``generate`` call with the original schema.

        Raises ``ChunkedOutputError`` if any chunk fails every attempt or the
        merged object doesn't satisfy ``schema``.
        """

        if passes < 1:
            raise ValueError("passes must be at least 1")
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")

        chunks = chunking.chunk_document(
            document,
            document_id=document_id,
            target_tokens=target_tokens,
            max_tokens=max_tokens,
            overlap_tokens=overlap_tokens,
        )
        if not chunks:
            raise ValueError("document is empty")

        if len(chunks) == 1 and passes == 1:
            result = await self.generate(
                chunking.whole_prompt(instructions, document), schema, config=config
            )
            return ChunkedResult(data=result.data, chunks=tuple(chunks),
                                 chunk_results=((result,),))

        relaxed = chunking.chunk_schema(schema)
        semaphore = asyncio.Semaphore(max_concurrency)

        async def run_one(index: int) -> GenerateResult | TypedLLMError:
            async with semaphore:
                try:
                    return await self.generate(
                        chunking.chunk_prompt(instructions, chunks[index], index, len(chunks)),
                        relaxed,
                        config=config,
                    )
                except TypedLLMError as exc:
                    return exc

        # Pass-major order, so with limited concurrency every chunk's first
        # pass starts before any second pass.
        jobs = [(index, asyncio.ensure_future(run_one(index)))
                for _ in range(passes) for index in range(len(chunks))]
        try:
            outcomes = await asyncio.gather(*(job for _, job in jobs))
        except BaseException:
            for _, job in jobs:
                job.cancel()
            await asyncio.gather(*(job for _, job in jobs), return_exceptions=True)
            raise

        per_chunk: list[list[GenerateResult]] = [[] for _ in chunks]
        errors: list[list[TypedLLMError]] = [[] for _ in chunks]
        for (index, _), outcome in zip(jobs, outcomes):
            if isinstance(outcome, TypedLLMError):
                errors[index].append(outcome)
            else:
                per_chunk[index].append(outcome)

        chunk_data = [
            chunking.merge_passes([r.data for r in results], relaxed) if results else None
            for results in per_chunk
        ]
        merged, conflicts = chunking.merge_chunks(
            chunk_data, relaxed, overlapping=overlap_tokens > 0
        )

        failed = tuple((chunk, errors[index][0])
                       for index, chunk in enumerate(chunks) if not per_chunk[index])
        if failed:
            raise ChunkedOutputError(
                f"{len(failed)} of {len(chunks)} chunk(s) failed every attempt",
                partial_data=merged,
                failed_chunks=failed,
            )

        issues = validate_output(merged, schema)
        if issues:
            raise ChunkedOutputError(
                "merged chunks do not satisfy the schema: "
                + "; ".join(str(issue) for issue in issues),
                partial_data=merged,
                issues=issues,
            )

        return ChunkedResult(
            data=merged,
            chunks=tuple(chunks),
            chunk_results=tuple(tuple(results) for results in per_chunk),
            conflicts=conflicts,
        )
