"""Public developer-facing entry point.

This should contain the TypedLLM class.

Responsibilities:
- accept a prompt + expected JSON Schema
- accept user configuration
- call the core pipeline
- return a validated structured result

Keep this file small.
The implementation details belong in core/.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

from .config import GenerationConfig
from .errors import TypedLLMError
from .core.pipeline import GenerationPipeline
from .models.request import GenerateRequest
from .models.result import GenerateResult
from .providers.base import Provider


class TypedLLM:
    """Generate JSON that is validated against a caller-supplied JSON Schema."""

    def __init__(
        self,
        provider: Provider,
        *,
        config: GenerationConfig | None = None,
    ) -> None:
        self._config = config or GenerationConfig()
        self._pipeline = GenerationPipeline(provider)

    async def generate(
        self,
        prompt: str,
        schema: dict[str, Any],
        *,
        config: GenerationConfig | None = None,
    ) -> GenerateResult:
        """Generate and validate one structured response."""

        request = GenerateRequest(
            prompt=prompt,
            schema=schema,
            config=config or self._config,
        )
        return await self._pipeline.run(request)

    async def generate_many(
        self,
        prompts: Iterable[str],
        schema: dict[str, Any],
        *,
        max_concurrency: int = 5,
        config: GenerationConfig | None = None,
    ) -> list[GenerateResult | TypedLLMError]:
        """Generate one structured response per prompt, concurrently.

        At most ``max_concurrency`` documents are in progress at once. Results
        come back in input order. A document that fails with a library error
        (validation exhausted, provider failure, rate limit exhausted) gets
        that exception in its slot instead of stopping the batch; any other
        exception cancels the remaining documents and is raised.

        For hosted providers, wrap the provider in ``RateLimitedProvider`` so
        the whole batch shares one request budget.
        """

        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")

        semaphore = asyncio.Semaphore(max_concurrency)

        async def run_one(prompt: str) -> GenerateResult | TypedLLMError:
            async with semaphore:
                try:
                    return await self.generate(prompt, schema, config=config)
                except TypedLLMError as exc:
                    return exc

        tasks = [asyncio.ensure_future(run_one(prompt)) for prompt in prompts]
        try:
            return list(await asyncio.gather(*tasks))
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
