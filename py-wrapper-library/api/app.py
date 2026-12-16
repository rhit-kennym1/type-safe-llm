"""HTTP API for typed-llm: send a prompt and a JSON Schema, get back validated data.

A thin adapter around ``TypedLLM.generate``. Validation and retries happen in the
library, not here (see api/README.md).

Run from the py-wrapper-library folder:

    pip install -e ".[demo,gemini,openai]"
    python -m uvicorn api.app:app --host 0.0.0.0 --port 8000

Interactive docs: http://localhost:8000/docs

Providers are configured on the server through environment variables; callers
choose among them but never send API keys:

- ``GEMINI_API_KEY`` (+ optional ``GEMINI_MODEL``) enables provider "gemini"
- ``OPENAI_API_KEY`` (+ optional ``OPENAI_MODEL``, ``OPENAI_BASE_URL``) enables
  provider "openai". Point ``OPENAI_BASE_URL`` at any OpenAI-compatible server,
  e.g. Ollama at http://localhost:11434/v1 with ``OPENAI_API_KEY=ollama``.
- ``TYPEDLLM_API_TOKEN``: if set, every /v1 request needs
  ``Authorization: Bearer <token>``. Set it whenever the server is reachable by
  others, since each call spends your provider credits.
"""
from __future__ import annotations

import os
import secrets
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from typedllm import (
    Attempt, GenerationConfig, InvalidSchemaError, ProviderError, RateLimitError,
    TypedLLM, TypedOutputError,
)
from typedllm.formats import get_format
from typedllm.providers.base import Provider

MAX_PROMPT_CHARS = 200_000
MAX_ATTEMPTS = 5
# Formats this API will offer if the library supports them.
CANDIDATE_FORMATS = ("json", "yaml", "xml", "csv")


@dataclass(frozen=True)
class ProviderSpec:
    """A provider the server is allowed to call, and how to build it."""

    name: str
    default_model: str
    build: Callable[[str], Provider]


def providers_from_environment() -> dict[str, ProviderSpec]:
    specs: dict[str, ProviderSpec] = {}

    gemini_key = os.getenv("GEMINI_API_KEY")
    if gemini_key:
        from typedllm.providers.gemini import GeminiProvider

        specs["gemini"] = ProviderSpec(
            "gemini",
            os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
            lambda model: GeminiProvider(model, api_key=gemini_key),
        )

    openai_key = os.getenv("OPENAI_API_KEY")
    if openai_key:
        from typedllm.providers.openai import OpenAICompatibleProvider

        base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        specs["openai"] = ProviderSpec(
            "openai",
            os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            lambda model: OpenAICompatibleProvider(model, api_key=openai_key, base_url=base_url),
        )

    return specs


def supported_formats() -> list[str]:
    found = []
    for name in CANDIDATE_FORMATS:
        try:
            get_format(name)
        except ValueError:
            continue
        found.append(name)
    return found


class GenerateBody(BaseModel):
    prompt: str = Field(description="Instructions plus the text to extract from.")
    schema_: dict[str, Any] = Field(alias="schema", description="JSON Schema the output must satisfy.")
    format: str = Field("json", description="Format the model writes: see GET /v1/formats.")
    provider: str | None = Field(None, description="See GET /v1/providers. Defaults to the first one.")
    model: str | None = Field(None, description="Overrides the provider's default model.")
    max_attempts: int = Field(3, ge=1, le=MAX_ATTEMPTS)
    retry_strategy: Literal["full", "fields"] = "full"

    model_config = {"populate_by_name": True}


def attempt_json(attempt: Attempt) -> dict[str, Any]:
    return {
        "number": attempt.number,
        "succeeded": attempt.succeeded,
        "errors": list(attempt.errors),
        "raw_output": attempt.raw_output,
        "duration_ms": round(attempt.duration_ms, 1),
        "model": attempt.model,
        "input_tokens": attempt.input_tokens,
        "output_tokens": attempt.output_tokens,
    }


def create_app(providers: dict[str, ProviderSpec] | None = None, api_token: str | None = None) -> FastAPI:
    specs = providers if providers is not None else providers_from_environment()
    token = api_token if api_token is not None else os.getenv("TYPEDLLM_API_TOKEN") or None
    built: dict[tuple[str, str], Provider] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        for provider in built.values():
            close = getattr(provider, "aclose", None)
            if close is not None:
                await close()

    app = FastAPI(title="typed-llm API", version="0.1.0", lifespan=lifespan)

    def require_token(authorization: str | None = Header(None)) -> None:
        if token is None:
            return
        expected = f"Bearer {token}"
        if authorization is None or not secrets.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="Missing or wrong API token.")

    def provider_for(name: str | None, model: str | None) -> tuple[Provider, str, str]:
        if not specs:
            raise HTTPException(status_code=503, detail="No providers configured on the server.")
        spec = specs.get(name) if name else next(iter(specs.values()))
        if spec is None:
            raise HTTPException(status_code=400, detail=f"Unknown provider {name!r}. Available: {', '.join(specs)}")
        model_name = model or spec.default_model
        key = (spec.name, model_name)
        if key not in built:
            built[key] = spec.build(model_name)
        return built[key], spec.name, model_name

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/providers", dependencies=[Depends(require_token)])
    async def list_providers() -> list[dict[str, str]]:
        return [{"name": s.name, "default_model": s.default_model} for s in specs.values()]

    @app.get("/v1/formats", dependencies=[Depends(require_token)])
    async def list_formats() -> list[str]:
        return supported_formats()

    @app.post("/v1/generate", dependencies=[Depends(require_token)])
    async def generate(body: GenerateBody) -> JSONResponse:
        if not body.prompt.strip() or len(body.prompt) > MAX_PROMPT_CHARS:
            raise HTTPException(status_code=400, detail=f"prompt must be 1 to {MAX_PROMPT_CHARS} characters.")
        try:
            get_format(body.format)
            config = GenerationConfig(
                max_attempts=body.max_attempts,
                output_format=body.format,
                retry_strategy=body.retry_strategy,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        provider, provider_name, model_name = provider_for(body.provider, body.model)
        llm = TypedLLM(provider, config=config)
        meta = {"provider": provider_name, "model": model_name, "format": body.format}

        try:
            result = await llm.generate(body.prompt, body.schema_)
        except InvalidSchemaError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid schema: {exc}") from exc
        except TypedOutputError as exc:
            # The model never produced valid output. Return every attempt so the caller can see why.
            return JSONResponse(status_code=422, content={
                "ok": False, "error": str(exc), **meta,
                "attempts": [attempt_json(a) for a in exc.attempts],
            })
        except RateLimitError as exc:
            headers = {"Retry-After": str(int(exc.retry_after))} if exc.retry_after else None
            raise HTTPException(status_code=429, detail=str(exc), headers=headers) from exc
        except ProviderError as exc:
            raise HTTPException(status_code=502, detail=f"Provider error: {exc}") from exc

        return JSONResponse(content={
            "ok": True, "data": result.data, **meta,
            "attempts": [attempt_json(a) for a in result.attempts],
        })

    return app


app = create_app()
