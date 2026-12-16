import asyncio

import pytest

from typedllm.errors import ProviderError
from typedllm.providers.base import Message, ProviderResponse
from typedllm.providers.caching import CachingProvider, cache_key


MESSAGES = [Message(role="system", content="schema"), Message(role="user", content="doc")]
SCHEMA = {"type": "object"}


class CountingProvider:
    model = "model-a"

    def __init__(self, delay: float = 0.0, fail: bool = False) -> None:
        self.calls = 0
        self.delay = delay
        self.fail = fail

    async def complete(self, messages, *, response_schema=None):
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.fail:
            raise ProviderError("down")
        return ProviderResponse(
            text=f"answer {self.calls}",
            provider="fake",
            model=self.model,
            input_tokens=100,
            output_tokens=20,
        )


async def test_repeated_request_is_served_from_cache_without_tokens():
    inner = CountingProvider()
    provider = CachingProvider(inner)

    first = await provider.complete(MESSAGES, response_schema=SCHEMA)
    second = await provider.complete(MESSAGES, response_schema=SCHEMA)

    assert inner.calls == 1
    assert second.text == first.text
    assert first.output_tokens == 20
    assert (second.input_tokens, second.output_tokens) == (0, 0)
    assert (provider.stats.hits, provider.stats.misses) == (1, 1)


async def test_any_change_in_request_is_a_miss():
    inner = CountingProvider()
    provider = CachingProvider(inner)

    await provider.complete(MESSAGES, response_schema=SCHEMA)
    await provider.complete(MESSAGES, response_schema={"type": "array"})
    await provider.complete([MESSAGES[0], Message(role="user", content="other doc")],
                            response_schema=SCHEMA)

    assert inner.calls == 3


def test_key_includes_namespace_so_models_never_share_entries():
    assert cache_key(MESSAGES, SCHEMA, "a") == cache_key(MESSAGES, SCHEMA, "a")
    assert cache_key(MESSAGES, SCHEMA, "a") != cache_key(MESSAGES, SCHEMA, "b")


def test_default_namespace_names_provider_and_model():
    assert CachingProvider(CountingProvider()).namespace == "CountingProvider:model-a"


async def test_identical_in_flight_requests_share_one_call():
    inner = CountingProvider(delay=0.01)
    provider = CachingProvider(inner)

    responses = await asyncio.gather(
        *(provider.complete(MESSAGES, response_schema=SCHEMA) for _ in range(5))
    )

    assert inner.calls == 1
    assert len({response.text for response in responses}) == 1


async def test_errors_are_not_cached():
    inner = CountingProvider(fail=True)
    provider = CachingProvider(inner)

    for _ in range(2):
        with pytest.raises(ProviderError):
            await provider.complete(MESSAGES)

    assert inner.calls == 2


async def test_disk_cache_survives_a_new_provider(tmp_path):
    first_inner = CountingProvider()
    await CachingProvider(first_inner, directory=tmp_path).complete(MESSAGES)

    second_inner = CountingProvider()
    response = await CachingProvider(second_inner, directory=tmp_path).complete(MESSAGES)

    assert second_inner.calls == 0
    assert response.text == "answer 1"


async def test_corrupt_disk_entry_is_a_miss(tmp_path):
    provider = CachingProvider(CountingProvider(), directory=tmp_path)
    key = cache_key(MESSAGES, None, provider.namespace)
    (tmp_path / f"{key}.json").write_text("not json", encoding="utf-8")

    response = await provider.complete(MESSAGES)

    assert response.text == "answer 1"
