"""OpenAI-compatible provider tests against a mocked HTTP transport (no network)."""

import json

import pytest

httpx = pytest.importorskip("httpx")

from typedllm import TypedLLM  # noqa: E402
from typedllm.errors import ProviderError, RateLimitError  # noqa: E402
from typedllm.providers.base import Message  # noqa: E402
from typedllm.providers.openai import OpenAICompatibleProvider, retry_after_seconds  # noqa: E402


SCHEMA = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}


def provider_with(handler, **kwargs) -> OpenAICompatibleProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAICompatibleProvider("gpt-test", api_key="sk-test", client=client, **kwargs)


def completion(content: str, status: int = 200, headers=None) -> httpx.Response:
    return httpx.Response(
        status,
        headers=headers,
        json={
            "model": "gpt-test-2026",
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5},
        },
    )


async def test_sends_schema_and_parses_response():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return completion('{"name": "Alice"}')

    provider = provider_with(handler, options={"temperature": 0})
    result = await TypedLLM(provider).generate("Alice.", SCHEMA)

    assert result.data == {"name": "Alice"}
    assert seen["url"] == "https://api.openai.com/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-test"
    body = seen["body"]
    assert body["model"] == "gpt-test"
    assert body["temperature"] == 0
    native = body["response_format"]["json_schema"]
    assert native["strict"] is True
    assert native["schema"]["properties"] == SCHEMA["properties"]
    assert native["schema"]["additionalProperties"] is False
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    attempt = result.final_attempt
    assert (attempt.provider, attempt.model) == ("openai", "gpt-test-2026")
    assert (attempt.input_tokens, attempt.output_tokens) == (12, 5)


async def test_json_object_mode_and_custom_base_url():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return completion("{}")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAICompatibleProvider(
        "m", api_key="k", client=client, base_url="https://example.test/v1/",
        response_format="json_object",
    )
    await provider.complete([Message(role="user", content="x")], response_schema=SCHEMA)

    assert seen["url"] == "https://example.test/v1/chat/completions"
    assert seen["body"]["response_format"] == {"type": "json_object"}


async def test_429_becomes_rate_limit_error_with_retry_after():
    provider = provider_with(
        lambda request: httpx.Response(429, headers={"retry-after": "3"}, text="slow down")
    )

    with pytest.raises(RateLimitError) as info:
        await provider.complete([Message(role="user", content="x")])

    assert info.value.retry_after == 3.0


async def test_server_error_becomes_provider_error():
    provider = provider_with(lambda request: httpx.Response(500, text="boom"))

    with pytest.raises(ProviderError, match="HTTP 500"):
        await provider.complete([Message(role="user", content="x")])


async def test_network_error_becomes_provider_error():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(ProviderError, match="refused"):
        await provider_with(handler).complete([Message(role="user", content="x")])


async def test_malformed_body_becomes_provider_error():
    provider = provider_with(lambda request: httpx.Response(200, json={"oops": True}))

    with pytest.raises(ProviderError, match="unexpected response"):
        await provider.complete([Message(role="user", content="x")])


def test_missing_api_key_is_reported(monkeypatch):
    monkeypatch.delenv("NO_SUCH_KEY", raising=False)

    with pytest.raises(ValueError, match="NO_SUCH_KEY"):
        OpenAICompatibleProvider("m", api_key_env="NO_SUCH_KEY")


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Retry-After": "2"}, 2.0),
        ({"retry-after-ms": "1500", "retry-after": "9"}, 1.5),
        ({"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"}, None),
        ({}, None),
    ],
)
def test_retry_after_header_parsing(headers, expected):
    assert retry_after_seconds(headers) == expected


def test_from_environment_reads_openai_model(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-custom")
    assert OpenAICompatibleProvider.from_environment().model == "gpt-custom"
    monkeypatch.delenv("OPENAI_MODEL")
    assert OpenAICompatibleProvider.from_environment().model == "gpt-5-mini"


def test_missing_openai_key_is_clear_error(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        OpenAICompatibleProvider("gpt-test")
