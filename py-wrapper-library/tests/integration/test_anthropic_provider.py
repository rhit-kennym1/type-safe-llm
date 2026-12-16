"""Offline tests for the Claude adapter: every request goes to a mock transport."""
import json

import pytest

anthropic = pytest.importorskip("anthropic")
httpx2 = pytest.importorskip("httpx2")

from typedllm import TypedLLM, schema_for_type
from typedllm.errors import ProviderError, RateLimitError
from typedllm.providers.anthropic import AnthropicProvider
from typedllm.providers.base import Message
from typedllm.providers.schema_adapters import adapt_anthropic_schema

from demo_ui.models import CommentNode, Order

SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
    "additionalProperties": False,
}


def message(text='{"name":"Alice"}', stop_reason="end_turn", **extra):
    payload = {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-test-model",
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 12, "output_tokens": 5},
        **extra,
    }
    return httpx2.Response(200, json=payload)


def provider_with(handler, **kwargs):
    client = anthropic.AsyncAnthropic(
        api_key="test-key",
        max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return AnthropicProvider("claude-test", client=client, **kwargs)


@pytest.mark.asyncio
async def test_request_shape_and_typed_result():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return message()

    result = await TypedLLM(provider_with(handler)).generate("Alice", SCHEMA)

    body = seen["body"]
    assert seen["url"].endswith("/v1/messages")
    assert seen["headers"]["authorization"] == "Bearer test-key"
    assert "server-side-fallback-2026-07-01" in seen["headers"]["anthropic-beta"]
    assert body["model"] == "claude-test"
    assert body["fallbacks"] == "default"
    assert body["system"]  # system prompt moved to the top-level field
    assert [m["role"] for m in body["messages"]] == ["user"]
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["format"]["schema"]["properties"] == SCHEMA["properties"]
    assert "temperature" not in body
    assert result.data == {"name": "Alice"}
    assert result.final_attempt.input_tokens == 12
    assert result.final_attempt.output_tokens == 5


@pytest.mark.asyncio
async def test_prompt_only_mode_and_options():
    seen = {}

    def handler(request):
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return message("{}")

    provider = provider_with(
        handler, native_structured_output=False, refusal_fallback=False, effort="low", max_tokens=512
    )
    await provider.complete(
        [Message("system", "s"), Message("user", "u"), Message("assistant", "a"), Message("user", "again")],
        response_schema=SCHEMA,
    )
    body = seen["body"]
    assert "fallbacks" not in body
    assert "anthropic-beta" not in seen["headers"]
    assert body["output_config"] == {"effort": "low"}
    assert body["max_tokens"] == 512
    assert body["system"] == "s"
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]


@pytest.mark.asyncio
async def test_thinking_and_fallback_blocks_are_ignored():
    def handler(request):
        return httpx2.Response(
            200,
            json={
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": "claude-test-model",
                "content": [
                    {"type": "thinking", "thinking": "", "signature": "sig"},
                    {"type": "text", "text": '{"name":'},
                    {"type": "text", "text": '"Bo"}'},
                ],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )

    response = await provider_with(handler).complete([Message("user", "x")])
    assert response.text == '{"name":"Bo"}'
    assert response.provider == "anthropic"
    assert response.model == "claude-test-model"


@pytest.mark.asyncio
async def test_refusal_is_provider_error():
    def handler(request):
        return message(
            "",
            stop_reason="refusal",
            stop_details={"type": "refusal", "category": "cyber", "explanation": "no"},
        )

    with pytest.raises(ProviderError, match="declined.*cyber"):
        await provider_with(handler).complete([Message("user", "x")])


@pytest.mark.asyncio
async def test_429_becomes_rate_limit_error_with_retry_after():
    def handler(request):
        return httpx2.Response(
            429,
            headers={"retry-after": "7"},
            json={"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}},
        )

    with pytest.raises(RateLimitError) as info:
        await provider_with(handler).complete([Message("user", "x")])
    assert info.value.retry_after == 7


@pytest.mark.asyncio
async def test_http_error_message_never_contains_the_key():
    def handler(request):
        return httpx2.Response(
            401,
            json={"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}},
        )

    with pytest.raises(ProviderError) as info:
        await provider_with(handler).complete([Message("user", "x")])
    assert "401" in str(info.value)
    assert "test-key" not in str(info.value)


def test_api_key_read_from_named_env_var(monkeypatch):
    monkeypatch.setenv("MY_CLAUDE_KEY", "from-env")
    provider = AnthropicProvider("claude-test", api_key_env="MY_CLAUDE_KEY")
    assert provider._client.api_key == "from-env"


def test_from_environment_uses_claude_model(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("CLAUDE_MODEL", "claude-haiku-5-5")
    assert AnthropicProvider.from_environment().model == "claude-haiku-5-5"
    monkeypatch.delenv("CLAUDE_MODEL")
    assert AnthropicProvider.from_environment().model == "claude-opus-5-5"


def test_empty_model_rejected():
    with pytest.raises(ValueError):
        AnthropicProvider(" ", api_key="k")


# ---------- schema adapter ----------


def test_schema_adapter_turns_oneof_into_anyof_and_closes_objects():
    adapted = adapt_anthropic_schema(schema_for_type(Order))
    assert adapted is not None
    payment = adapted["properties"]["payment"]
    assert "anyOf" in payment and "oneOf" not in payment
    for definition in adapted["$defs"].values():
        if definition.get("type") == "object":
            assert definition["additionalProperties"] is False


def test_schema_adapter_skips_recursive_types():
    assert adapt_anthropic_schema(schema_for_type(CommentNode)) is None


def test_schema_adapter_skips_free_form_maps():
    schema = {
        "type": "object",
        "properties": {"tags": {"type": "object", "additionalProperties": {"type": "string"}}},
        "required": ["tags"],
        "additionalProperties": False,
    }
    assert adapt_anthropic_schema(schema) is None


def test_schema_adapter_moves_unsupported_constraints_into_description():
    schema = {
        "type": "object",
        "properties": {"age": {"type": "integer", "minimum": 0}},
        "required": ["age"],
        "additionalProperties": False,
    }
    adapted = adapt_anthropic_schema(schema)
    assert "minimum" not in adapted["properties"]["age"]


@pytest.mark.asyncio
async def test_recursive_schema_is_sent_prompt_only():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return message('{"author":"a","body":"b","replies":[]}')

    await provider_with(handler).complete(
        [Message("user", "x")], response_schema=schema_for_type(CommentNode)
    )
    assert "output_config" not in seen["body"]
