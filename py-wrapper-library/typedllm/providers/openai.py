"""OpenAI-compatible Chat Completions provider adapter."""
from __future__ import annotations
import os
from collections.abc import Mapping, Sequence
from typing import Any, Literal
import httpx
from ..errors import ProviderError, RateLimitError
from .base import Message, ProviderResponse
from .schema_adapters import adapt_openai_schema

DEFAULT_MODEL = "gpt-5-mini"

ResponseFormat = Literal["json_schema", "json_object"] | None

class OpenAICompatibleProvider:
    def __init__(
        self,
        model: str,
        *,
        api_key: str | None = None,
        api_key_env: str = "OPENAI_API_KEY",
        base_url: str = "https://api.openai.com/v1",
        provider_name: str = "openai",
        response_format: ResponseFormat = "json_schema",
        options: Mapping[str, Any] | None = None,
        timeout: float = 120.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not model.strip(): raise ValueError("model must not be empty")
        key = api_key if api_key is not None else os.getenv(api_key_env)
        if not key:
            raise ValueError(f"No API key: pass api_key or set the {api_key_env} environment variable")
        self.model = model
        self.provider_name = provider_name
        self.response_format = response_format
        self.options = dict(options or {})
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {key}"}
        self._client = client or httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None: await self._client.aclose()
    async def __aenter__(self) -> "OpenAICompatibleProvider": return self
    async def __aexit__(self, *exc_info: object) -> None: await self.aclose()

    async def complete(self, messages: Sequence[Message], *, response_schema: dict[str, Any] | None = None) -> ProviderResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            **self.options,
        }
        if response_schema is not None and self.response_format == "json_schema":
            strict_schema = adapt_openai_schema(response_schema)
            if strict_schema is not None:
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "result", "schema": strict_schema, "strict": True},
                }
        elif response_schema is not None and self.response_format == "json_object":
            body["response_format"] = {"type": "json_object"}

        try:
            response = await self._client.post(self._url, json=body, headers=self._headers)
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.provider_name} request failed for model {self.model!r}: {exc}") from exc
        if response.status_code == 429:
            raise RateLimitError(
                f"{self.provider_name} rate limit for model {self.model!r}: {_snippet(response)}",
                retry_after=retry_after_seconds(response.headers),
            )
        if response.status_code >= 400:
            raise ProviderError(f"{self.provider_name} returned HTTP {response.status_code} for model {self.model!r}: {_snippet(response)}")
        try:
            payload = response.json()
            choice = payload["choices"][0]["message"]
            if choice.get("refusal"):
                raise ProviderError(f"Model refused: {choice['refusal']}")
            usage = payload.get("usage") or {}
            text = choice.get("content")
            if text is None:
                raise KeyError("content")
        except ProviderError:
            raise
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.provider_name} returned an unexpected response: {_snippet(response)}") from exc
        return ProviderResponse(
            text=text,
            provider=self.provider_name,
            model=payload.get("model") or self.model,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )

    @classmethod
    def from_environment(cls, model: str | None = None, **kwargs: Any) -> "OpenAICompatibleProvider":
        """Build from ``OPENAI_MODEL`` (default ``gpt-5-mini``) and ``OPENAI_API_KEY``."""
        return cls(model or os.getenv("OPENAI_MODEL") or DEFAULT_MODEL, **kwargs)


def retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    lowered = {key.lower(): value for key, value in headers.items()}
    milliseconds = lowered.get("retry-after-ms")
    if milliseconds is not None:
        try: return float(milliseconds) / 1000.0
        except ValueError: pass
    seconds = lowered.get("retry-after")
    if seconds is not None:
        try: return float(seconds)
        except ValueError: pass
    return None


def _snippet(response: httpx.Response, limit: int = 300) -> str:
    text = response.text.strip()
    return text if len(text) <= limit else text[:limit] + "..."

__all__ = ["DEFAULT_MODEL", "OpenAICompatibleProvider", "retry_after_seconds"]
