"""Prompt construction for structured output, grounding, and retries."""
from __future__ import annotations
import json
from typing import Any, Iterable, Mapping, Sequence
from ..safeguards.grounding import QUOTED_NO_VALUE, instructions as grounding_instructions
from ..safeguards.models import FieldReport, FieldStatus, Safeguards


def structured_output_prompt(schema: dict[str, Any], *, output_format: str = "json") -> str:
    schema_text = json.dumps(schema, indent=2, sort_keys=True)
    return (
        f"Return exactly one {output_format.upper()} value that satisfies the JSON Schema below.\n"
        "Do not include explanations or surrounding prose.\n"
        "Do not invent factual values that are not supported by the user's input.\n\n"
        f"JSON Schema:\n{schema_text}"
    )


def grounded_output_prompt(schema: dict[str, Any], safeguards: Safeguards) -> str:
    schema_text = json.dumps(schema, indent=2, sort_keys=True)
    return (
        "You are a structured-output generator. Respond with ONLY a JSON document whose structure conforms to the JSON Schema below. "
        "No prose, no explanation, no extra fields.\n"
        f"{grounding_instructions(safeguards)}\n"
        f"JSON Schema:\n{schema_text}"
    )


def correction_prompt(errors: Iterable[str], *, output_format: str = "json") -> str:
    error_text = "\n".join(f"- {error}" for error in errors)
    return (
        "The previous response was rejected for these reasons:\n"
        f"{error_text}\n\n"
        f"Return the corrected {output_format.upper()} only.\n"
        "Correct schema/formatting problems, but do not invent missing facts."
    )


def field_correction_prompt(
    errors: Iterable[str], *, kept: Mapping[str, Any], retry_fields: Sequence[str], output_format: str = "json",
) -> str:
    error_text = "\n".join(f"- {error}" for error in errors)
    kept_text = json.dumps(kept, indent=2, sort_keys=True, ensure_ascii=False)
    return (
        "The previous response was rejected for these reasons:\n"
        f"{error_text}\n\n"
        "These fields were accepted and will be kept as they are:\n"
        f"{kept_text}\n\n"
        f"Return a {output_format.upper()} object containing only these fields: {', '.join(retry_fields)}.\n"
        "Do not repeat the accepted fields. Correct schema/formatting problems, but do not invent missing facts."
    )


def grounding_correction_prompt(
    missing_required: Sequence[str], fields: Sequence[FieldReport]
) -> str:
    parts: list[str] = []
    if missing_required:
        parts.append(
            f"You marked these required fields as missing: {', '.join(missing_required)}. "
            "Read the source again. If it states them, give the exact quote and the value. "
            "If it does not, keep them missing. Do not guess."
        )
    quoted_but_empty = [field for field in fields if field.note == QUOTED_NO_VALUE]
    if quoted_but_empty:
        details = ", ".join(f'{field.name} ("{field.quote}")' for field in quoted_but_empty)
        parts.append(f"You quoted source text but gave no value for: {details}. If that text states the value, give the value.")
    unsupported = [field for field in fields if field.status is FieldStatus.UNVERIFIED]
    if unsupported:
        details = ", ".join(f"{field.name} ({field.note})" for field in unsupported)
        parts.append(
            f"These values are not supported by the source: {details}. "
            "Copy the exact words from the source that state each value, or leave the quote empty and the value null if the source does not state it."
        )
    parts.append("Respond again with ONLY the complete JSON document.")
    return "\n".join(parts)
