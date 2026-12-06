"""Public developer-facing entry point."""
from __future__ import annotations
import asyncio
from collections.abc import Iterable
from typing import Any, TypeVar

from .config import GenerationConfig
from .core.extraction import ExtractionRunner
from .core.hooks import AttemptCallback
from .core.pipeline import GenerationPipeline
from .errors import TypedLLMError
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

    async def generate_many(
        self,
        prompts: Iterable[str],
        schema: dict[str, Any],
        *,
        max_concurrency: int = 5,
        config: GenerationConfig | None = None,
    ) -> list[GenerateResult[Any] | TypedLLMError]:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        semaphore = asyncio.Semaphore(max_concurrency)
        async def run_one(prompt: str) -> GenerateResult[Any] | TypedLLMError:
            async with semaphore:
                try:
                    return await self.generate(prompt, schema, config=config)
                except TypedLLMError as exc:
                    return exc
        tasks = [asyncio.ensure_future(run_one(prompt)) for prompt in prompts]
        try:
            return list(await asyncio.gather(*tasks))
        except BaseException:
            for task in tasks: task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    async def generate_many_typed(
        self,
        prompts: Iterable[str],
        output_type: type[T] | Any,
        *,
        max_concurrency: int = 5,
        config: GenerationConfig | None = None,
    ) -> list[GenerateResult[T] | TypedLLMError]:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        semaphore = asyncio.Semaphore(max_concurrency)
        async def run_one(prompt: str) -> GenerateResult[T] | TypedLLMError:
            async with semaphore:
                try:
                    return await self.generate_typed(prompt, output_type, config=config)
                except TypedLLMError as exc:
                    return exc
        tasks = [asyncio.ensure_future(run_one(prompt)) for prompt in prompts]
        try:
            return list(await asyncio.gather(*tasks))
        except BaseException:
            for task in tasks: task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
