"""Evidence-aware typed extraction runner."""
from __future__ import annotations
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Generic, TypeVar

from ..formats import get_format
from ..models.attempt import Attempt
from ..providers.base import Message, Provider
from ..safeguards import cross_check
from ..safeguards.grounding import QUOTED_NO_VALUE, Unwrapped, envelope, plan_fields, unwrap
from ..safeguards.models import (
    ExtractionComplete, ExtractionFailed, ExtractionIncomplete, ExtractionResult,
    ExtractionUngrounded, FieldReport, FieldStatus, Safeguards,
)
from ..typed import validate_typed_output
from .hooks import AttemptCallback, notify_attempt
from .prompts import correction_prompt, grounded_output_prompt, grounding_correction_prompt, structured_output_prompt
from .schema import validate_schema
from .validation import validate_output

T = TypeVar("T")

@dataclass(slots=True)
class _Candidate(Generic[T]):
    plain: dict[str, Any]
    value: T | None
    fields: tuple[FieldReport, ...]
    missing_required: tuple[str, ...]

    def has_issues(self) -> bool:
        return bool(self.missing_required) or any(
            field.status is FieldStatus.UNVERIFIED or field.note == QUOTED_NO_VALUE
            for field in self.fields
        )


class ExtractionRunner:
    def __init__(self, provider: Provider, on_attempt: AttemptCallback | None = None) -> None:
        self._provider = provider
        self._on_attempt = on_attempt

    async def run(
        self,
        *,
        prompt: str,
        source: str,
        schema: dict[str, Any],
        output_type: Any,
        config: Any,
        safeguards: Safeguards,
    ) -> ExtractionResult[T]:
        validate_schema(schema)
        output_format = get_format(config.output_format)
        fields = plan_fields(schema)
        grounded = safeguards.grounded and fields is not None and output_format.name == "json"
        model_schema = envelope(schema, fields, safeguards) if grounded and fields is not None else schema
        system = grounded_output_prompt(model_schema, safeguards) if grounded else structured_output_prompt(schema, output_format=output_format.name)
        user_content = prompt if source == prompt else f"{prompt}\n\nSource:\n{source}"
        messages = [Message("system", system), Message("user", user_content)]
        native_schema = output_format.provider_schema(model_schema)

        attempts: list[Attempt] = []
        candidate: _Candidate[T] | None = None
        targeted_retry_used = False

        for number in range(1, config.max_attempts + 1):
            started = perf_counter()
            response = await self._provider.complete(messages, response_schema=native_schema)
            provider_ms = (perf_counter() - started) * 1000.0
            raw = response.text
            error: str | None = None
            parsed: Any | None = None
            step_candidate: _Candidate[T] | None = None

            try:
                parsed = output_format.parse(raw, allow_markdown_fences=config.allow_markdown_fences)
                if grounded and fields is not None:
                    unwrapped = unwrap(parsed, fields, source, safeguards)
                    step_candidate = self._grounded_candidate(unwrapped, output_type, schema)
                else:
                    step_candidate = self._plain_candidate(parsed, output_type, schema)
            except (ValueError, TypeError) as exc:
                error = str(exc)

            duration_ms = (perf_counter() - started) * 1000.0
            attempt = Attempt(
                number=number,
                raw_output=raw,
                parsed_output=parsed,
                errors=(error,) if error else (),
                duration_ms=duration_ms,
                provider=response.provider,
                model=response.model,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                provider_duration_ms=provider_ms,
            )
            attempts.append(attempt)
            await notify_attempt(self._on_attempt, attempt)

            last = number == config.max_attempts
            if step_candidate is None:
                if not last:
                    messages.extend([
                        Message("assistant", raw),
                        Message("user", correction_prompt((error or "Invalid structured output",), output_format=output_format.name)),
                    ])
                continue

            candidate = step_candidate
            should_target = safeguards.targeted_retry and not targeted_retry_used and not last and candidate.has_issues()
            if not should_target:
                break
            targeted_retry_used = True
            messages.extend([
                Message("assistant", raw),
                Message("user", grounding_correction_prompt(candidate.missing_required, candidate.fields)),
            ])

        if candidate is None:
            return ExtractionFailed(tuple(attempts))
        return await self._finalize(candidate, fields, source, safeguards, attempts)

    def _plain_candidate(self, parsed: Any, output_type: Any, schema: dict[str, Any]) -> _Candidate[T]:
        issues = validate_output(parsed, schema)
        if issues:
            raise ValueError("; ".join(str(issue) for issue in issues))
        value, typed_issues = validate_typed_output(output_type, parsed)
        if typed_issues:
            raise ValueError("; ".join(str(issue) for issue in typed_issues))
        plain = parsed if isinstance(parsed, dict) else {}
        reports = tuple(FieldReport(name, FieldStatus.FOUND, value=field_value) for name, field_value in plain.items())
        return _Candidate(plain, value, reports, ())

    def _grounded_candidate(self, unwrapped: Unwrapped, output_type: Any, schema: dict[str, Any]) -> _Candidate[T]:
        value: T | None = None
        if not unwrapped.missing_required:
            issues = validate_output(unwrapped.plain, schema)
            if issues:
                raise ValueError("; ".join(str(issue) for issue in issues))
            value, typed_issues = validate_typed_output(output_type, unwrapped.plain)
            if typed_issues:
                raise ValueError("; ".join(str(issue) for issue in typed_issues))
        return _Candidate(unwrapped.plain, value, unwrapped.fields, unwrapped.missing_required)

    async def _finalize(
        self,
        candidate: _Candidate[T],
        fields: tuple[Any, ...] | None,
        source: str,
        safeguards: Safeguards,
        attempts: list[Attempt],
    ) -> ExtractionResult[T]:
        reports = candidate.fields
        cross_attempt: Attempt | None = None
        if safeguards.cross_check and fields is not None:
            messages, schema = cross_check.request(fields, source)
            started = perf_counter()
            response = await self._provider.complete(messages, response_schema=schema)
            provider_ms = (perf_counter() - started) * 1000.0
            parse_error: str | None = None
            parsed: Any | None = None
            quotes = None
            try:
                parsed = get_format("json").parse(response.text)
                quotes = cross_check.parse(parsed, fields)
                if quotes is None:
                    parse_error = "Cross-check answer was not usable JSON; no fields were flagged by it."
            except ValueError:
                parse_error = "Cross-check answer was not usable JSON; no fields were flagged by it."
            cross_attempt = Attempt(
                number=len(attempts) + 1,
                raw_output=response.text,
                parsed_output=parsed,
                errors=(parse_error,) if parse_error else (),
                duration_ms=(perf_counter() - started) * 1000.0,
                provider=response.provider,
                model=response.model,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                provider_duration_ms=provider_ms,
            )
            if quotes is not None:
                reports = cross_check.apply(reports, quotes, fields, source)

        flagged = tuple(field.name for field in reports if field.status in (FieldStatus.UNVERIFIED, FieldStatus.DISPUTED))
        if candidate.missing_required or candidate.value is None:
            return ExtractionIncomplete(candidate.plain, candidate.missing_required, reports, tuple(attempts), cross_attempt)
        if flagged:
            return ExtractionUngrounded(candidate.value, flagged, reports, tuple(attempts), cross_attempt)
        return ExtractionComplete(candidate.value, reports, tuple(attempts), cross_attempt)

__all__ = ["ExtractionRunner"]
