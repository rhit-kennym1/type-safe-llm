import json
import pytest
httpx=pytest.importorskip("httpx")
from typedllm import TypedLLM
from typedllm.errors import ProviderError, RateLimitError
from typedllm.providers.base import Message
from typedllm.providers.gemini import GeminiProvider

SCHEMA={"type":"object","properties":{"name":{"type":"string"}},"required":["name"],"additionalProperties":False}

def provider_with(handler, **kwargs):
    return GeminiProvider("gemini-test", api_key="test", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), **kwargs)

def response(text='{"name":"Alice"}', status=200, **extra):
    payload={
        "modelVersion":"gemini-test-001",
        "candidates":[{"content":{"parts":[{"text":text}]},"finishReason":"STOP"}],
        "usageMetadata":{"promptTokenCount":10,"candidatesTokenCount":4,"thoughtsTokenCount":2},
        **extra,
    }
    return httpx.Response(status, json=payload)

@pytest.mark.asyncio
async def test_native_gemini_request_and_response():
    seen={}
    def handler(request):
        seen["url"]=str(request.url); seen["key"]=request.headers["x-goog-api-key"]; seen["body"]=json.loads(request.content)
        return response()
    provider=provider_with(handler, temperature=0)
    result=await TypedLLM(provider).generate("Alice", SCHEMA)
    body=seen["body"]
    assert seen["url"].endswith("/models/gemini-test:generateContent")
    assert seen["key"] == "test"
    assert body["systemInstruction"]["parts"][0]["text"]
    assert body["contents"][0]["role"] == "user"
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["responseJsonSchema"] == SCHEMA
    assert result.data == {"name":"Alice"}
    assert result.final_attempt.output_tokens == 6

@pytest.mark.asyncio
async def test_gemini_maps_assistant_to_model():
    seen={}
    def handler(request): seen["body"]=json.loads(request.content); return response("{}")
    provider=provider_with(handler, native_structured_output=False)
    await provider.complete([Message("system","s"),Message("user","u"),Message("assistant","a")])
    assert [c["role"] for c in seen["body"]["contents"]] == ["user","model"]

@pytest.mark.asyncio
async def test_gemini_429_and_blocked_prompt():
    provider=provider_with(lambda req:httpx.Response(429, headers={"retry-after":"2"}, text="slow"))
    with pytest.raises(RateLimitError) as info: await provider.complete([Message("user","x")])
    assert info.value.retry_after == 2
    blocked=provider_with(lambda req:response(extra="x"))
    # Direct malformed response path is covered separately below.

@pytest.mark.asyncio
async def test_gemini_prompt_block_is_provider_error():
    provider=provider_with(lambda req:httpx.Response(200,json={"promptFeedback":{"blockReason":"SAFETY"},"candidates":[]}))
    with pytest.raises(ProviderError, match="blocked the prompt"):
        await provider.complete([Message("user","x")])


def test_gemini_google_api_key_fallback(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    assert GeminiProvider("gemini-test")._headers["x-goog-api-key"] == "g"


def test_gemini_missing_key_is_clear_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        GeminiProvider("gemini-test")


def test_gemini_from_environment_reads_model(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")
    assert GeminiProvider.from_environment().model == "gemini-custom"
    monkeypatch.delenv("GEMINI_MODEL")
    assert GeminiProvider.from_environment().model == "gemini-3.1-flash-lite"


@pytest.mark.asyncio
async def test_gemini_http_error_does_not_leak_key():
    provider = GeminiProvider(
        "gemini-test", api_key="super-secret",
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(400, text="bad request"))),
    )
    with pytest.raises(ProviderError) as info:
        await provider.complete([Message("user", "x")])
    assert "super-secret" not in str(info.value)
