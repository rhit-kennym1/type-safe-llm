"""Anthropic Claude provider adapter (Messages API, via the official ``anthropic`` SDK).

Install with ``pip install -e ".[anthropic]"``.

Credentials are never stored in code. The adapter takes them, in order, from:

1. the ``api_key`` argument;
2. the environment variable named by ``api_key_env`` (``ANTHROPIC_API_KEY``);
3. whatever else the SDK resolves on its own: ``ANTHROPIC_AUTH_TOKEN`` or a
   browser sign-in made with ``ant auth login``.

When a response schema is given and ``native_structured_output`` is on, it is
sent as ``output_config.format`` so Claude can only write JSON that fits it.
Claude's structured output does not accept recursive schemas or free-form maps;
for those the schema is left out of the request and Claude is guided by the
prompt alone. The library validates every answer either way.
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from typing import Any, Literal

import anthropic

from ..errors import ProviderError, RateLimitError
from .base import Message, ProviderResponse
from .schema_adapters import adapt_anthropic_schema

DEFAULT_MODEL = "claude-opus-5-5"

# Server-side refusal fallback: if the requested model declines for policy
# reasons, the API re-runs the request on a substitute model in the same call.
# On models without fallbacks, "default" simply runs the requested model alone.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class AnthropicProvider:
    """Call Claude through the Messages API, with native JSON-schema output."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        api_key: str | None = None,
        api_key_env: str = "ANTHROPIC_API_KEY",
        base_url: str | None = None,
        native_structured_output: bool = True,
        max_tokens: int = 16_000,
        effort: Effort | None = None,
        refusal_fallback: bool = True,
        options: Mapping[str, Any] | None = None,
        timeout: float = 120.0,
        max_retries: int = 2,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        if not model.strip():
            raise ValueError("model must not be empty")
        if max_tokens < 1:
            raise ValueError("max_tokens must be at least 1")

        self.model = model
        self.native_structured_output = native_structured_output
        self.max_tokens = max_tokens
        self.effort = effort
        self.refusal_fallback = refusal_fallback
        self.options = dict(options or {})

        if client is not None:
            self._client = client
            return

        key = api_key if api_key is not None else (os.getenv(api_key_env) or None)
        kwargs: dict[str, Any] = {"timeout": timeout, "max_retries": max_retries}
        if key is not None:
            kwargs["api_key"] = key
        if base_url is not None:
            kwargs["base_url"] = base_url
        try:
            self._client = anthropic.AsyncAnthropic(**kwargs)
        except anthropic.AnthropicError as exc:
            raise ValueError(
                f"No Claude credentials: pass api_key, set {api_key_env}, "
                "or sign in with `ant auth login`"
            ) from exc

    async def aclose(self) -> None:
        await self._client.close()

    async def __aenter__(self) -> "AnthropicProvider":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        response_schema: dict[str, Any] | None = None,
    ) -> ProviderResponse:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": [
                {"role": m.role, "content": m.content}
                for m in messages
                if m.role != "system"
            ],
            **self.options,
        }
        if system:
            request["system"] = system

        output_config: dict[str, Any] = dict(request.pop("output_config", None) or {})
        if self.effort is not None:
            output_config["effort"] = self.effort
        if response_schema is not None and self.native_structured_output:
            schema = adapt_anthropic_schema(response_schema)
            if schema is not None:
                output_config["format"] = {"type": "json_schema", "schema": schema}
        if output_config:
            request["output_config"] = output_config

        try:
            if self.refusal_fallback:
                response = await self._client.beta.messages.create(
                    betas=[_FALLBACK_BETA], fallbacks="default", **request
                )
            else:
                response = await self._client.messages.create(**request)
        except anthropic.RateLimitError as exc:
            raise RateLimitError(
                f"Claude rate limit for model {self.model!r}: {_message(exc)}",
                retry_after=_retry_after_seconds(exc.response.headers),
            ) from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(
                f"Claude returned HTTP {exc.status_code} for model {self.model!r}: {_message(exc)}"
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError(f"Claude request failed for model {self.model!r}: {exc}") from exc
        except anthropic.AnthropicError as exc:
            raise ProviderError(f"Claude request failed for model {self.model!r}: {exc}") from exc

        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None)
            suffix = f" ({category})" if category else ""
            raise ProviderError(f"Claude declined the request{suffix}")

        text = "".join(
            block.text for block in response.content if getattr(block, "type", None) == "text"
        )
        usage = response.usage
        return ProviderResponse(
            text=text,
            provider="anthropic",
            model=response.model or self.model,
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )

    @classmethod
    def from_environment(cls, model: str | None = None, **kwargs: Any) -> "AnthropicProvider":
        """Build from ``CLAUDE_MODEL`` (default ``claude-opus-5-5``) and ``ANTHROPIC_API_KEY``."""

        return cls(model or os.getenv("CLAUDE_MODEL") or DEFAULT_MODEL, **kwargs)


def _message(exc: anthropic.APIStatusError) -> str:
    text = str(getattr(exc, "message", "") or exc)
    return text if len(text) <= 300 else text[:300] + "..."


def _retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    value = next((v for k, v in headers.items() if k.lower() == "retry-after"), None)
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


__all__ = ["DEFAULT_MODEL", "AnthropicProvider"]
