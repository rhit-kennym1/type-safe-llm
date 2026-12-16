"""Native Google Gemini generateContent provider adapter."""
from __future__ import annotations
import os
from collections.abc import Mapping, Sequence
from typing import Any
import httpx
from ..errors import ProviderError, RateLimitError
from .base import Message, ProviderResponse
from .schema_adapters import adapt_gemini_schema

DEFAULT_MODEL = "gemini-3.1-flash-lite"
_BLOCKING_FINISH_REASONS = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"}

class GeminiProvider:
    """Call Gemini's native generateContent API, including responseJsonSchema."""

    def __init__(
        self,
        model: str,
        *,
        api_key: str | None = None,
        api_key_env: str = "GEMINI_API_KEY",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        native_structured_output: bool = True,
        temperature: float | None = None,
        options: Mapping[str, Any] | None = None,
        timeout: float = 120.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not model.strip(): raise ValueError("model must not be empty")
        key = api_key if api_key is not None else (os.getenv(api_key_env) or os.getenv("GOOGLE_API_KEY"))
        if not key:
            raise ValueError(
                f"No API key: pass api_key or set the {api_key_env} (or GOOGLE_API_KEY) environment variable"
            )
        self.model = model
        self.native_structured_output = native_structured_output
        self.temperature = temperature
        self.options = dict(options or {})
        self._url = f"{base_url.rstrip('/')}/models/{model}:generateContent"
        self._headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
        self._client = client or httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None: await self._client.aclose()
    async def __aenter__(self) -> "GeminiProvider": return self
    async def __aexit__(self, *exc_info: object) -> None: await self.aclose()

    async def complete(self, messages: Sequence[Message], *, response_schema: dict[str, Any] | None = None) -> ProviderResponse:
        systems = [m.content for m in messages if m.role == "system"]
        contents = [
            {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
            for m in messages if m.role != "system"
        ]
        body: dict[str, Any] = {"contents": contents}
        if systems:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(systems)}]}

        generation_config = dict(self.options)
        if self.temperature is not None:
            generation_config["temperature"] = self.temperature
        if response_schema is not None and self.native_structured_output:
            generation_config["responseMimeType"] = "application/json"
            generation_config["responseJsonSchema"] = adapt_gemini_schema(response_schema)
        if generation_config:
            body["generationConfig"] = generation_config

        try:
            response = await self._client.post(self._url, json=body, headers=self._headers)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Gemini request failed for model {self.model!r}: {exc}") from exc
        if response.status_code == 429:
            raise RateLimitError(
                f"Gemini rate limit for model {self.model!r}: {_snippet(response)}",
                retry_after=_retry_after_seconds(response.headers),
            )
        if response.status_code >= 400:
            raise ProviderError(f"Gemini returned HTTP {response.status_code} for model {self.model!r}: {_snippet(response)}")

        try:
            payload = response.json()
            feedback = payload.get("promptFeedback") or {}
            if feedback.get("blockReason"):
                raise ProviderError(f"Gemini blocked the prompt: {feedback['blockReason']}")
            candidates = payload.get("candidates") or []
            if not candidates:
                raise ProviderError("Gemini response had no candidates")
            candidate = candidates[0]
            parts = ((candidate.get("content") or {}).get("parts") or [])
            text = "".join(part.get("text", "") for part in parts if part.get("thought") is not True and part.get("text") is not None)
            finish_reason = candidate.get("finishReason")
            if not text and finish_reason in _BLOCKING_FINISH_REASONS:
                raise ProviderError(f"Gemini stopped without an answer: {finish_reason}")
            usage = payload.get("usageMetadata") or {}
        except ProviderError:
            raise
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            raise ProviderError(f"Gemini returned an unexpected response: {_snippet(response)}") from exc

        output_tokens = _sum_optional(usage.get("candidatesTokenCount"), usage.get("thoughtsTokenCount"))
        return ProviderResponse(
            text=text,
            provider="gemini",
            model=payload.get("modelVersion") or self.model,
            input_tokens=usage.get("promptTokenCount"),
            output_tokens=output_tokens,
        )

    @classmethod
    def from_environment(cls, model: str | None = None, **kwargs: Any) -> "GeminiProvider":
        """Build from ``GEMINI_MODEL`` (default ``gemini-3.1-flash-lite``) and ``GEMINI_API_KEY``."""
        return cls(model or os.getenv("GEMINI_MODEL") or DEFAULT_MODEL, **kwargs)


def _sum_optional(*values: Any) -> int | None:
    numbers = [value for value in values if isinstance(value, int)]
    return sum(numbers) if numbers else None


def _retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    value = next((v for k, v in headers.items() if k.lower() == "retry-after"), None)
    if value is None: return None
    try: return float(value)
    except ValueError: return None


def _snippet(response: httpx.Response, limit: int = 300) -> str:
    text = response.text.strip()
    return text if len(text) <= limit else text[:limit] + "..."

__all__ = ["DEFAULT_MODEL", "GeminiProvider"]
