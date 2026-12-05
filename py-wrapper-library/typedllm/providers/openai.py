"""OpenAI-compatible provider adapter.

Speaks the Chat Completions wire format, so it works with OpenAI itself and
with any OpenAI-compatible endpoint by changing ``base_url``: Gemini's
compatibility endpoint, Groq, OpenRouter, Together, a remote vLLM or Ollama
server, and so on.

Install with: pip install -e ".[openai]"  (needs httpx)

The adapter makes exactly one HTTP request per call and does not retry. HTTP
429 becomes ``RateLimitError`` carrying the server's suggested wait, so
``RateLimitedProvider`` can apply one backoff policy across a whole batch.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from typing import Any, Literal

import httpx

from ..errors import ProviderError, RateLimitError
from .base import Message, ProviderResponse


ResponseFormat = Literal["json_schema", "json_object"] | None


class OpenAICompatibleProvider:
    """Provider adapter for OpenAI-style ``/chat/completions`` endpoints."""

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
        if not model.strip():
            raise ValueError("model must not be empty")

        key = api_key if api_key is not None else os.getenv(api_key_env)
        if not key:
            raise ValueError(
                f"No API key: pass api_key or set the {api_key_env} environment variable"
            )

        self.model = model
        self.provider_name = provider_name
        self.response_format = response_format
        # Extra request-body fields, such as {"temperature": 0, "seed": 1}.
        self.options = dict(options or {})
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {key}"}
        # One shared client keeps TCP/TLS connections alive between calls,
        # which matters when many documents run concurrently.
        self._client = client or httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> OpenAICompatibleProvider:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        response_schema: dict[str, Any] | None = None,
    ) -> ProviderResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in messages
            ],
            **self.options,
        }

        if response_schema is not None and self.response_format == "json_schema":
            # strict=False accepts any JSON Schema; the core validates the
            # result independently either way.
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "result",
                    "schema": response_schema,
                    "strict": False,
                },
            }
        elif response_schema is not None and self.response_format == "json_object":
            body["response_format"] = {"type": "json_object"}

        try:
            response = await self._client.post(self._url, json=body, headers=self._headers)
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"{self.provider_name} request failed for model {self.model!r}: {exc}"
            ) from exc

        if response.status_code == 429:
            raise RateLimitError(
                f"{self.provider_name} rate limit for model {self.model!r}: "
                f"{_snippet(response)}",
                retry_after=retry_after_seconds(response.headers),
            )

        if response.status_code >= 400:
            raise ProviderError(
                f"{self.provider_name} returned HTTP {response.status_code} for model "
                f"{self.model!r}: {_snippet(response)}"
            )

        try:
            payload = response.json()
            choice = payload["choices"][0]["message"]
            usage = payload.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError(
                f"{self.provider_name} returned an unexpected response: {_snippet(response)}"
            ) from exc

        return ProviderResponse(
            text=choice.get("content") or "",
            provider=self.provider_name,
            model=payload.get("model") or self.model,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )


def retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    """Read the server's suggested wait from rate-limit response headers."""

    lowered = {key.lower(): value for key, value in headers.items()}

    milliseconds = lowered.get("retry-after-ms")
    if milliseconds is not None:
        try:
            return float(milliseconds) / 1000.0
        except ValueError:
            pass

    seconds = lowered.get("retry-after")
    if seconds is not None:
        try:
            return float(seconds)
        except ValueError:
            pass  # HTTP-date form: fall back to the caller's backoff

    return None


def _snippet(response: httpx.Response, limit: int = 300) -> str:
    text = response.text.strip()
    return text if len(text) <= limit else text[:limit] + "..."
