"""Independent second-pass evidence checking."""
from __future__ import annotations
import json
from typing import Any
from ..providers.base import Message
from . import evidence
from .grounding import PlanField
from .models import FieldReport, FieldStatus


def request(fields: tuple[PlanField, ...], source: str) -> tuple[list[Message], dict[str, Any]]:
    system = (
        "You check whether facts are stated in a source text. For each field listed, copy the exact words "
        "from the source that state its value. Use null if the source does not state it. Do not infer or guess. "
        "Respond with ONLY a JSON object with one key per field."
    )
    lines = [f"- {field.name}" + (f": {field.description}" if field.description else "") + f" ({field.kind.value})" for field in fields]
    schema = {
        "type": "object",
        "properties": {field.name: {"anyOf": [{"type": "string"}, {"type": "null"}]} for field in fields},
        "required": [field.name for field in fields],
        "additionalProperties": False,
    }
    return [Message("system", system), Message("user", f"Fields:\n{chr(10).join(lines)}\n\nSource:\n{source}")], schema


def parse(parsed: Any, fields: tuple[PlanField, ...]) -> dict[str, str | None] | None:
    if not isinstance(parsed, dict):
        return None
    result: dict[str, str | None] = {}
    for field in fields:
        value = parsed.get(field.name)
        if value is not None and not isinstance(value, str):
            return None
        result[field.name] = value.strip() or None if isinstance(value, str) else None
    return result


def apply(
    reports: tuple[FieldReport, ...],
    quotes: dict[str, str | None],
    fields: tuple[PlanField, ...],
    source: str,
) -> tuple[FieldReport, ...]:
    by_name = {field.name: field for field in fields}
    output: list[FieldReport] = []
    for report in reports:
        field = by_name.get(report.name)
        if field is None:
            output.append(report); continue
        quote = quotes.get(report.name)
        match = evidence.locate(quote, source) if quote else None
        source_quote = match.text if match else None
        if report.status is FieldStatus.FOUND:
            if source_quote is None:
                output.append(FieldReport(report.name, FieldStatus.DISPUTED, report.value, report.quote, "independent check found no supporting text in the source"))
            elif report.value is not None and not evidence.value_in_quote(report.value, field, source_quote):
                output.append(FieldReport(report.name, FieldStatus.DISPUTED, report.value, report.quote, f'independent check\'s quote doesn\'t contain this value: "{source_quote}"'))
            else:
                output.append(report)
        elif report.status is FieldStatus.MISSING and source_quote is not None:
            output.append(FieldReport(report.name, report.status, report.value, report.quote, f'independent check found possible text: "{source_quote}"'))
        else:
            output.append(report)
    return tuple(output)

__all__ = ["apply", "parse", "request"]
