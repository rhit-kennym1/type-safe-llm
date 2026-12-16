"""Backend service for the browser demo.

The JSON shapes intentionally match the Kotlin demo UI so the same frontend can
be reused: targets, scripted scenarios, live model choices, attempts, outcomes,
and field-by-field safeguard reports.
"""
from __future__ import annotations

import os
import re
import time
from enum import Enum
from dataclasses import dataclass
from typing import Any, Sequence

from pydantic import BaseModel

from typedllm import (
    ExtractionComplete,
    ExtractionFailed,
    ExtractionIncomplete,
    ExtractionUngrounded,
    FakeProvider,
    GenerationConfig,
    ProviderError,
    Safeguards,
    TypedLLM,
    schema_for_type,
)
from typedllm.models.attempt import Attempt
from typedllm.providers.base import Message, Provider, ProviderResponse
from typedllm.providers.gemini import GeminiProvider
from typedllm.providers.openai import OpenAICompatibleProvider

from .models import (
    CONTRACT_SOURCE,
    EVENT_SOURCE,
    ORDER_SOURCE,
    THREAD_SOURCE,
    CommentNode,
    Contract,
    Event,
    LivePrompts,
    Order,
)
from .scenarios import SCENARIOS, Scenario
from .usage_log import RunRecord, UsageLog, now_utc

MAX_ATTEMPTS = 3
SCENARIO_INSTRUCTION = "Pull the structured data out of this message:"


class RecordingProvider:
    """Provider wrapper that records the exact messages sent on each call."""

    def __init__(self, delegate: Provider) -> None:
        self.delegate = delegate
        self.requests: list[tuple[Message, ...]] = []
        self.schemas: list[dict[str, Any] | None] = []

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        response_schema: dict[str, Any] | None = None,
    ) -> ProviderResponse:
        self.requests.append(tuple(messages))
        self.schemas.append(response_schema)
        return await self.delegate.complete(messages, response_schema=response_schema)


@dataclass(frozen=True, slots=True)
class LiveModel:
    id: str
    label: str
    description: str
    model: str
    enforce_schema: bool
    backend: str = "openai-compatible"

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "model": self.model,
        }


@dataclass(frozen=True, slots=True)
class LiveConfig:
    base_url: str
    api_key: str
    models: tuple[LiveModel, ...]
    gemini_api_key: str | None = None
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None

    @classmethod
    def from_environment(cls) -> "LiveConfig":
        model = os.getenv("LIVE_MODEL", "llama3.2:3b")
        local = (
            LiveModel(
                id="prompt-only",
                label="Asked nicely",
                description="The fields are described in the prompt. Nothing forces the model to follow them.",
                model=os.getenv("LIVE_PROMPT_ONLY_MODEL", model),
                enforce_schema=False,
            ),
            LiveModel(
                id="enforced",
                label="Enforced",
                description="The fields are also sent to the provider, which only lets the model write answers that fit.",
                model=os.getenv("LIVE_ENFORCED_MODEL", model),
                enforce_schema=True,
            ),
        )

        gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or None
        gemini: tuple[LiveModel, ...] = ()
        if gemini_key:
            gemini_model = os.getenv("GEMINI_MODEL") or "gemini-3.1-flash-lite"
            gemini = (
                LiveModel(
                    id="gemini-prompt-only",
                    label="Gemini, asked nicely",
                    description="Native Gemini API. Fields described in the prompt only.",
                    model=gemini_model,
                    enforce_schema=False,
                    backend="gemini",
                ),
                LiveModel(
                    id="gemini-enforced",
                    label="Gemini, enforced",
                    description="Native Gemini API with responseJsonSchema. Gemini ignores schema keywords it doesn't support, so answers are still checked.",
                    model=gemini_model,
                    enforce_schema=True,
                    backend="gemini",
                ),
            )

        # Claude shows up when a key is set, or when CLAUDE_MODEL is set
        # explicitly (for people signed in with `ant auth login`, no key).
        anthropic_key = os.getenv("ANTHROPIC_API_KEY") or None
        claude_model = os.getenv("CLAUDE_MODEL") or None
        claude: tuple[LiveModel, ...] = ()
        if anthropic_key or claude_model:
            claude_model = claude_model or "claude-opus-5-5"
            claude = (
                LiveModel(
                    id="claude-prompt-only",
                    label="Claude, asked nicely",
                    description="Anthropic Messages API. Fields described in the prompt only.",
                    model=claude_model,
                    enforce_schema=False,
                    backend="anthropic",
                ),
                LiveModel(
                    id="claude-enforced",
                    label="Claude, enforced",
                    description="Anthropic Messages API with a JSON schema output format. Recursive types such as the comment thread fall back to the prompt, so answers are still checked.",
                    model=claude_model,
                    enforce_schema=True,
                    backend="anthropic",
                ),
            )

        openai_key = os.getenv("OPENAI_API_KEY") or None
        openai: tuple[LiveModel, ...] = ()
        if openai_key:
            openai_model = os.getenv("OPENAI_MODEL") or "gpt-5-mini"
            openai = (
                LiveModel(
                    id="openai-prompt-only",
                    label="OpenAI, asked nicely",
                    description="OpenAI Chat Completions API. Fields described in the prompt only.",
                    model=openai_model,
                    enforce_schema=False,
                    backend="openai",
                ),
                LiveModel(
                    id="openai-enforced",
                    label="OpenAI, enforced",
                    description="OpenAI Chat Completions API with a strict JSON schema response format. Free-form maps fall back to the prompt, so answers are still checked.",
                    model=openai_model,
                    enforce_schema=True,
                    backend="openai",
                ),
            )

        return cls(
            base_url=os.getenv("LIVE_BASE_URL", "http://localhost:11434/v1"),
            api_key=os.getenv("LIVE_API_KEY", "ollama"),
            models=local + gemini + claude + openai,
            gemini_api_key=gemini_key,
            anthropic_api_key=anthropic_key,
            openai_api_key=openai_key,
        )

    def provider_label(self, model: LiveModel) -> str:
        if model.backend in ("gemini", "anthropic", "openai"):
            return model.backend
        return "ollama" if "localhost:11434" in self.base_url else "openai-compatible"

    def provider_for(self, model: LiveModel) -> Provider:
        if model.backend == "anthropic":
            # Imported here so the demo still runs without the anthropic extra.
            try:
                from typedllm.providers.anthropic import AnthropicProvider
            except ImportError as exc:
                raise ProviderError(
                    'Claude support is not installed. Run: pip install -e ".[anthropic]"'
                ) from exc

            try:
                return AnthropicProvider(
                    model.model,
                    api_key=self.anthropic_api_key,
                    native_structured_output=model.enforce_schema,
                    timeout=120.0,
                )
            except ValueError as exc:
                raise ProviderError(str(exc)) from exc

        if model.backend == "openai":
            return OpenAICompatibleProvider(
                model.model,
                api_key=self.openai_api_key,
                provider_name="openai",
                response_format="json_schema" if model.enforce_schema else None,
                timeout=120.0,
            )

        if model.backend == "gemini":
            return GeminiProvider(
                model.model,
                api_key=self.gemini_api_key,
                native_structured_output=model.enforce_schema,
                timeout=120.0,
            )

        return OpenAICompatibleProvider(
            model.model,
            api_key=self.api_key,
            base_url=self.base_url,
            provider_name="ollama" if "localhost:11434" in self.base_url else "openai-compatible",
            response_format="json_schema" if model.enforce_schema else None,
            timeout=120.0,
        )


@dataclass(frozen=True, slots=True)
class TargetEntry:
    id: str
    display_name: str
    source: str
    note: str
    live_prompt: str
    output_type: Any

    @property
    def schema(self) -> dict[str, Any]:
        return schema_for_type(self.output_type)

    @property
    def view(self) -> dict[str, Any]:
        schema = self.schema
        return {
            "id": self.id,
            "name": self.display_name,
            "fields": _field_views(schema),
            "source": self.source,
            "schema": schema,
            "note": self.note,
            "livePrompt": self.live_prompt,
            "className": getattr(self.output_type, "__name__", self.display_name),
        }

    async def run(
        self,
        provider: Provider,
        *,
        output_format: str,
        prompt: str,
        max_attempts: int,
        model: str | None = None,
        enforced: bool = False,
        safeguards: Safeguards | None = None,
    ) -> dict[str, Any]:
        safeguards = safeguards or Safeguards()
        started = time.perf_counter()
        recorder = RecordingProvider(provider)
        llm = TypedLLM(
            recorder,
            config=GenerationConfig(max_attempts=max_attempts, output_format=output_format),
        )
        extraction = await llm.extract(
            prompt,
            self.output_type,
            source=prompt,
            safeguards=safeguards,
        )
        wall_ms = round((time.perf_counter() - started) * 1000)

        if isinstance(extraction, ExtractionComplete):
            outcome = {"type": "success", "value": _jsonable(extraction.value)}
        elif isinstance(extraction, ExtractionUngrounded):
            outcome = {
                "type": "unverified",
                "value": _jsonable(extraction.value),
                "flagged": list(extraction.flagged),
            }
        elif isinstance(extraction, ExtractionIncomplete):
            outcome = {
                "type": "incomplete",
                "partial": _jsonable(extraction.partial),
                "missing": list(extraction.missing),
            }
        elif isinstance(extraction, ExtractionFailed):
            outcome = {"type": "failure", "attempts": len(extraction.attempts)}
        else:  # defensive: ExtractionResult is closed, but keep API robust
            outcome = {"type": "failure", "attempts": 0}

        attempts = [
            _attempt_view(attempt, _new_messages(recorder.requests, index))
            for index, attempt in enumerate(extraction.attempts)
        ]

        cross_check_view = None
        if extraction.cross_check is not None:
            sent = [
                {"role": message.role, "content": message.content}
                for message in (recorder.requests[-1] if recorder.requests else ())
            ]
            cross_check_view = _attempt_view(extraction.cross_check, sent)
            if extraction.cross_check.errors:
                cross_check_view["check"] = "Cross-check"

        return {
            "format": output_format.upper(),
            "attempts": attempts,
            "outcome": outcome,
            "targetId": self.id,
            "model": model,
            "enforced": enforced,
            "safeguards": _safeguards_view(safeguards),
            "fields": [
                {
                    "name": field.name,
                    "status": field.status.value,
                    "value": _jsonable(field.value),
                    "quote": field.quote,
                    "note": field.note,
                }
                for field in extraction.fields
            ],
            "crossCheck": cross_check_view,
            "usage": _usage_view(extraction, wall_ms),
        }


class DemoService:
    def __init__(
        self,
        live: LiveConfig | None = None,
        scenarios: tuple[Scenario, ...] = SCENARIOS,
        usage_log: UsageLog | None = None,
    ) -> None:
        self.live = live or LiveConfig.from_environment()
        self.usage_log = usage_log or UsageLog()
        self._scenarios = scenarios
        self._targets = (
            TargetEntry(
                id="event",
                display_name="Event",
                source=EVENT_SOURCE,
                note="A plain record pulled out of a casual message.",
                live_prompt=LivePrompts.EVENT,
                output_type=Event,
            ),
            TargetEntry(
                id="contract",
                display_name="Contract",
                source=CONTRACT_SOURCE,
                note="Nested objects, a list of clauses and an enum, from the contract-processing use case.",
                live_prompt=LivePrompts.CONTRACT,
                output_type=Contract,
            ),
            TargetEntry(
                id="thread",
                display_name="Comment thread",
                source=THREAD_SOURCE,
                note="A recursive type — comments contain replies that are themselves comments. The library emits $defs/$ref so the shape is defined once and referenced wherever it appears.",
                live_prompt=LivePrompts.THREAD,
                output_type=CommentNode,
            ),
            TargetEntry(
                id="order",
                display_name="Order with payment",
                source=ORDER_SOURCE,
                note="A discriminated union — payment can be a card, bank transfer, or cash. The library emits oneOf with each branch pinning the discriminator value.",
                live_prompt=LivePrompts.ORDER,
                output_type=Order,
            ),
        )
        self._targets_by_id = {target.id: target for target in self._targets}

    def targets(self) -> list[dict[str, Any]]:
        return [target.view for target in self._targets]

    def scenarios(self) -> list[dict[str, Any]]:
        return [scenario.summary() for scenario in self._scenarios]

    def live_models(self) -> list[dict[str, Any]]:
        return [model.summary() for model in self.live.models]

    def has_target(self, target_id: str) -> bool:
        return target_id in self._targets_by_id

    async def run_scenario(self, scenario_id: str) -> dict[str, Any] | None:
        scenario = next((s for s in self._scenarios if s.id == scenario_id), None)
        if scenario is None:
            return None
        target = self._targets_by_id.get(scenario.target_id)
        if target is None:
            return None
        return await target.run(
            FakeProvider(*scenario.model_answers),
            output_format=scenario.format,
            prompt=f"{SCENARIO_INSTRUCTION}\n\n{scenario.message}",
            max_attempts=MAX_ATTEMPTS,
        )

    async def run_live(
        self,
        *,
        prompt: str,
        model_id: str,
        target_id: str,
        safeguards: Safeguards,
    ) -> dict[str, Any] | None:
        target = self._targets_by_id.get(target_id)
        model = next((m for m in self.live.models if m.id == model_id), None)
        if target is None or model is None:
            return None
        started = time.perf_counter()
        provider = None
        try:
            provider = self.live.provider_for(model)
            result = await target.run(
                provider,
                output_format="json",
                prompt=prompt,
                max_attempts=MAX_ATTEMPTS,
                model=model.model,
                enforced=model.enforce_schema,
                safeguards=safeguards,
            )
        except ProviderError:
            # Record failed calls too, so the log shows how often each model errors.
            self._record(model, target, "error", 0, None, None, 0,
                         round((time.perf_counter() - started) * 1000))
            raise
        finally:
            closer = getattr(provider, "aclose", None)
            if closer is not None:
                await closer()

        usage = result["usage"]
        self._record(model, target, result["outcome"]["type"], usage["calls"],
                     usage["inputTokens"], usage["outputTokens"], usage["modelMs"], usage["wallMs"])
        return result

    def _record(self, model: LiveModel, target: TargetEntry, outcome: str, attempts: int,
                input_tokens: int | None, output_tokens: int | None, model_ms: int, wall_ms: int) -> None:
        try:
            self.usage_log.record(RunRecord(
                timestamp=now_utc(),
                choice=model.id,
                provider=self.live.provider_label(model),
                model=model.model,
                mode="enforced" if model.enforce_schema else "prompt only",
                target=target.id,
                outcome=outcome,
                attempts=attempts,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                model_ms=model_ms,
                wall_ms=wall_ms,
            ))
        except OSError:
            pass  # a full disk or locked file must not break the demo run


def _usage_view(extraction: Any, wall_ms: int) -> dict[str, Any]:
    """Totals over every model call in the run, cross-check included."""
    calls = list(extraction.attempts)
    if extraction.cross_check is not None:
        calls.append(extraction.cross_check)
    inputs = [c.input_tokens for c in calls if c.input_tokens is not None]
    outputs = [c.output_tokens for c in calls if c.output_tokens is not None]
    return {
        "calls": len(calls),
        "inputTokens": sum(inputs) if inputs else None,
        "outputTokens": sum(outputs) if outputs else None,
        "modelMs": round(sum(
            c.provider_duration_ms if c.provider_duration_ms is not None else c.duration_ms
            for c in calls
        )),
        "wallMs": wall_ms,
    }


def _safeguards_view(safeguards: Safeguards) -> dict[str, bool]:
    return {
        "allowMissing": safeguards.allow_missing,
        "requireEvidence": safeguards.require_evidence,
        "targetedRetry": safeguards.targeted_retry,
        "crossCheck": safeguards.cross_check,
    }


def _new_messages(requests: list[tuple[Message, ...]], index: int) -> list[dict[str, str]]:
    if index >= len(requests):
        return []
    current = requests[index]
    before = 0 if index == 0 else len(requests[index - 1])
    return [
        {"role": message.role, "content": message.content}
        for message in current[before:]
    ]


def _attempt_view(attempt: Attempt, sent: list[dict[str, str]]) -> dict[str, Any]:
    error = "\n".join(attempt.errors) if attempt.errors else None
    return {
        "number": attempt.number,
        "output": attempt.raw_output,
        "accepted": attempt.succeeded,
        "problem": _explain_error(error) if error else None,
        "error": error,
        "check": _check_name(error) if error else None,
        "sent": sent,
        "durationMs": round(attempt.duration_ms),
        "inputTokens": attempt.input_tokens,
        "outputTokens": attempt.output_tokens,
    }


def _check_name(error: str) -> str:
    lowered = error.lower()
    if "duplicate" in lowered:
        return "Duplicate field"
    if "additional properties" in lowered or "extra inputs" in lowered or "unknown" in lowered:
        return "Unknown field"
    if "required" in lowered or "field required" in lowered:
        return "Missing field"
    if "discriminator" in lowered or "tag" in lowered or "union" in lowered:
        return "Sealed-type choice"
    if "enum" in lowered or "literal" in lowered or "one of" in lowered:
        return "Enum value"
    if "json" in lowered or "expecting value" in lowered or "parse" in lowered:
        return "JSON syntax"
    return "Type or value"


def _explain_error(error: str) -> str:
    required = re.findall(r"'([^']+)' is a required property", error)
    if required:
        return "Missing " + _join_names(required)
    match = re.search(r"\$\.([\w.\[\]-]+): Field required", error)
    if match:
        return f"Missing the {match.group(1)}"
    extras = re.findall(r"Additional properties are not allowed \('([^']+)'", error)
    if extras:
        return "Has a field we didn't ask for: " + _join_names(extras)
    if "unable to extract tag" in error.lower() or "union_tag_not_found" in error.lower():
        return 'Didn\'t say which kind it is: the "type" field is missing'
    if "valid json" in error.lower() or "expecting value" in error.lower():
        return "Plain text instead of structured data"
    return "Doesn't match the fields we asked for"


def _join_names(names: list[str]) -> str:
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return ", ".join(names[:-1]) + f" and {names[-1]}"


def _jsonable(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    return value


def _field_views(schema: dict[str, Any]) -> list[dict[str, Any]]:
    root = _resolve(schema, schema)
    properties = root.get("properties", {}) if isinstance(root, dict) else {}
    required = set(root.get("required", [])) if isinstance(root, dict) else set()
    return [
        {
            "name": name,
            "type": _schema_label(field_schema, schema),
            "required": name in required,
        }
        for name, field_schema in properties.items()
    ]


def _schema_label(node: Any, root: dict[str, Any]) -> str:
    if not isinstance(node, dict):
        return "value"
    node = _resolve(node, root)
    if "anyOf" in node:
        options = [item for item in node["anyOf"] if not (isinstance(item, dict) and item.get("type") == "null")]
        if len(options) == 1:
            return _schema_label(options[0], root)
    if "oneOf" in node:
        return "one of several field groups"
    if "enum" in node:
        return "one of " + ", ".join(str(v) for v in node["enum"])
    node_type = node.get("type")
    if node_type == "string":
        return "text"
    if node_type == "boolean":
        return "yes or no"
    if node_type == "integer":
        return "whole number"
    if node_type == "number":
        return "number"
    if node_type == "array":
        return "list of " + _schema_label(node.get("items", {}), root)
    if node_type == "object" or "properties" in node:
        return "group of fields"
    return "value"


def _resolve(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    ref = node.get("$ref")
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return node
    current: Any = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, dict) or part not in current:
            return node
        current = current[part]
    return current if isinstance(current, dict) else node


__all__ = ["DemoService", "LiveConfig", "LiveModel", "ProviderError"]
