import asyncio
import json

import pytest

from typedllm import RateLimitedProvider, TypedLLM, TypedOutputError
from typedllm.errors import RateLimitError
from typedllm.providers.base import ProviderResponse


SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
    "additionalProperties": False,
}


class EchoProvider:
    """Answers with the document's name; documents starting "bad" fail validation."""

    def __init__(self, delay: float = 0.0) -> None:
        self.delay = delay
        self.active = 0
        self.peak = 0

    async def complete(self, messages, *, response_schema=None):
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(self.delay)
        self.active -= 1
        document = messages[1].content
        if document.startswith("bad"):
            return ProviderResponse(text='{"name": 1}')
        return ProviderResponse(text=json.dumps({"name": document}))


async def test_results_keep_input_order():
    llm = TypedLLM(EchoProvider())
    prompts = [f"doc-{i}" for i in range(8)]

    results = await llm.generate_many(prompts, SCHEMA, max_concurrency=3)

    assert [result.data["name"] for result in results] == prompts


async def test_concurrency_is_bounded():
    provider = EchoProvider(delay=0.005)

    await TypedLLM(provider).generate_many([f"d{i}" for i in range(10)], SCHEMA, max_concurrency=4)

    assert provider.peak == 4


async def test_failed_document_does_not_stop_the_batch():
    results = await TypedLLM(EchoProvider()).generate_many(["ok", "bad", "fine"], SCHEMA)

    assert results[0].data == {"name": "ok"}
    assert isinstance(results[1], TypedOutputError)
    assert results[2].data == {"name": "fine"}


async def test_rate_limits_are_retried_across_a_batch():
    calls = 0

    class LimitedEvery3rd:
        async def complete(self, messages, *, response_schema=None):
            nonlocal calls
            calls += 1
            if calls % 3 == 0:
                raise RateLimitError("429", retry_after=0.0)
            return ProviderResponse(text=json.dumps({"name": messages[1].content}))

    provider = RateLimitedProvider(LimitedEvery3rd(), max_concurrency=2)
    results = await TypedLLM(provider).generate_many([f"d{i}" for i in range(6)], SCHEMA)

    assert [r.data["name"] for r in results] == [f"d{i}" for i in range(6)]
    assert provider.stats.rate_limited >= 1


async def test_unexpected_errors_cancel_the_batch():
    class Broken:
        async def complete(self, messages, *, response_schema=None):
            raise KeyError("bug")

    with pytest.raises(KeyError):
        await TypedLLM(Broken()).generate_many(["a", "b"], SCHEMA)


async def test_invalid_concurrency_is_rejected():
    with pytest.raises(ValueError, match="max_concurrency"):
        await TypedLLM(EchoProvider()).generate_many(["a"], SCHEMA, max_concurrency=0)
