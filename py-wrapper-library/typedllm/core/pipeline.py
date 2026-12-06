"""Main orchestration pipeline for type-safe structured generation."""

from __future__ import annotations

from time import perf_counter
from typing import Any

from ..errors import OutputParsingError, TypedOutputError
from ..formats import get_format
from ..models.attempt import Attempt
from ..models.request import GenerateRequest
from ..models.result import GenerateResult
from ..providers.base import Message, Provider
from ..safeguards.targeted_retry import (
    FieldRetryPlan,
    merge_field_retry,
    plan_field_retry,
)
from .prompts import (
    correction_prompt,
    field_correction_prompt,
    structured_output_prompt,
)
from .retry import decide_retry
from .schema import validate_schema
from .validation import ValidationIssue, validate_output


class GenerationPipeline:
    """Coordinate schema checking, provider calls, parsing, validation, and retry."""

    def __init__(self, provider: Provider) -> None:
        self._provider = provider

    async def run(self, request: GenerateRequest) -> GenerateResult:
        validate_schema(request.schema)
        output_format = get_format(request.config.output_format)

        messages: list[Message] = [
            Message(
                role="system",
                content=structured_output_prompt(
                    request.schema,
                    output_format=output_format.name,
                ),
            ),
            Message(
                role="user",
                content=request.prompt,
            ),
        ]

        attempts: list[Attempt] = []
        provider_schema = output_format.provider_schema(request.schema)
        request_schema = provider_schema
        field_plan: FieldRetryPlan | None = None

        for attempt_number in range(1, request.config.max_attempts + 1):
            started = perf_counter()

            response = await self._provider.complete(
                messages,
                response_schema=request_schema,
            )
            provider_ms = (perf_counter() - started) * 1000.0

            parsed: Any | None = None
            issues: tuple[ValidationIssue, ...] = ()
            errors: tuple[str, ...]

            try:
                parsed = output_format.parse(
                    response.text,
                    allow_markdown_fences=request.config.allow_markdown_fences,
                )
            except OutputParsingError as exc:
                errors = (str(exc),)
            else:
                errors = ()
                if field_plan is not None:
                    parsed, errors = merge_field_retry(field_plan, parsed)
                if not errors:
                    issues = validate_output(parsed, request.schema)
                    errors = tuple(str(issue) for issue in issues)

            duration_ms = (perf_counter() - started) * 1000.0

            attempt = Attempt(
                number=attempt_number,
                raw_output=response.text,
                parsed_output=parsed,
                errors=errors,
                duration_ms=duration_ms,
                provider=response.provider,
                model=response.model,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                provider_duration_ms=provider_ms,
            )
            attempts.append(attempt)

            if not errors:
                return GenerateResult(
                    data=parsed,
                    attempts=tuple(attempts),
                )

            decision = decide_retry(
                attempt_number=attempt_number,
                max_attempts=request.config.max_attempts,
            )

            if not decision.retry:
                break

            field_plan = None
            if request.config.retry_strategy == "fields" and issues:
                field_plan = plan_field_retry(parsed, request.schema, issues)

            if field_plan is not None:
                correction = field_correction_prompt(
                    errors,
                    kept=field_plan.kept,
                    retry_fields=field_plan.retry_fields,
                    output_format=output_format.name,
                )
                request_schema = output_format.provider_schema(field_plan.schema)
            else:
                correction = correction_prompt(
                    errors,
                    output_format=output_format.name,
                )
                request_schema = provider_schema

            messages.extend(
                [
                    Message(role="assistant", content=response.text),
                    Message(role="user", content=correction),
                ]
            )

        raise TypedOutputError(tuple(attempts))
