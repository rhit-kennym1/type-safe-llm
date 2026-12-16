"""Schema envelopes and unwrapping for grounded extraction."""
from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
from typing import Any

from . import evidence
from .missing_data import is_nullable_schema, nullable_schema, record_missing
from .models import FieldReport, FieldStatus, Safeguards

QUOTE = "quote"
STATUS = "status"
VALUE = "value"
FOUND = "found"
MISSING = "missing"
QUOTED_NO_VALUE = "quoted source text but gave no value"

class ValueKind(str, Enum):
    STRING = "string"
    NUMBER = "number"
    BOOLEAN = "boolean"
    ENUM = "enum"
    ARRAY = "array"
    OBJECT = "object"
    OTHER = "other"

@dataclass(frozen=True, slots=True)
class PlanField:
    name: str
    schema: dict[str, Any]
    required: bool
    nullable: bool
    kind: ValueKind
    item_kind: ValueKind | None
    description: str | None

@dataclass(frozen=True, slots=True)
class Unwrapped:
    plain: dict[str, Any]
    fields: tuple[FieldReport, ...]
    missing_required: tuple[str, ...]


def plan_fields(schema: dict[str, Any]) -> tuple[PlanField, ...] | None:
    root = _resolve_root(schema)
    if root is None:
        return None
    properties = root.get("properties")
    if not isinstance(properties, dict):
        return None
    required = set(root.get("required") or ())
    result: list[PlanField] = []
    for name, raw_schema in properties.items():
        if not isinstance(raw_schema, dict):
            return None
        inner, nullable = _unwrap_nullable(raw_schema)
        kind = _kind_of(inner)
        item_kind = None
        if kind is ValueKind.ARRAY and isinstance(inner.get("items"), dict):
            item_kind = _kind_of(_unwrap_nullable(inner["items"])[0])
        result.append(PlanField(
            name=name,
            schema=deepcopy(raw_schema),
            required=name in required,
            nullable=nullable,
            kind=kind,
            item_kind=item_kind,
            description=raw_schema.get("description") if isinstance(raw_schema.get("description"), str) else None,
        ))
    return tuple(result)


def envelope(schema: dict[str, Any], fields: tuple[PlanField, ...], safeguards: Safeguards) -> dict[str, Any]:
    properties = {field.name: _field_envelope(field, safeguards) for field in fields}
    result: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": [field.name for field in fields],
        "additionalProperties": False,
    }
    if "$defs" in schema:
        result["$defs"] = deepcopy(schema["$defs"])
    return result


def instructions(safeguards: Safeguards) -> str:
    parts = ["Each field of the result is an object."]
    if safeguards.require_evidence:
        parts.append('"quote" holds the exact words copied from the source that state the value, written first.')
    if _uses_status(safeguards):
        parts.append('"status" is "found" or "missing".')
    parts.append('"value" holds the field\'s value.')
    if safeguards.allow_missing:
        parts.append('A field is stated if the source gives it in any words, even informally.')
        if safeguards.require_evidence:
            parts.append('Only if nothing in the source states a field, leave its quote empty and set value to null.')
        else:
            parts.append('Only if nothing in the source states a field, set status to "missing" and value to null.')
        parts.append("Do not invent values.")
    return " ".join(parts)


def unwrap(
    parsed: Any,
    fields: tuple[PlanField, ...],
    source: str,
    safeguards: Safeguards,
) -> Unwrapped:
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object with one entry per field.")
    names = {field.name for field in fields}
    unknown = set(parsed) - names
    if unknown:
        raise ValueError(f"Unknown field(s): {', '.join(sorted(unknown))}. Only these fields are allowed: {', '.join(f.name for f in fields)}.")

    plain: dict[str, Any] = {}
    reports: list[FieldReport] = []
    missing_required: list[str] = []
    expected = set(_expected_keys(safeguards))

    for field in fields:
        raw = parsed.get(field.name, _ABSENT)
        if raw is _ABSENT:
            if not safeguards.allow_missing:
                raise ValueError(f"Field {field.name!r} is required.")
            record_missing(name=field.name, required=field.required, nullable=field.nullable, plain=plain, missing_required=missing_required)
            reports.append(FieldReport(field.name, FieldStatus.MISSING, note="left out of the answer"))
            continue
        if not isinstance(raw, dict):
            raise ValueError(f"Field {field.name!r} must be an object with {', '.join(_expected_keys(safeguards))}.")
        extra = set(raw) - expected
        if extra:
            raise ValueError(f"Field {field.name!r} has unexpected key(s): {', '.join(sorted(extra))}.")

        status = FOUND
        if _uses_status(safeguards):
            status = raw.get(STATUS)
            if status not in (FOUND, MISSING):
                raise ValueError(f"Field {field.name!r} needs status \"found\" or \"missing\".")

        value = raw.get(VALUE)
        quote = None
        if safeguards.require_evidence:
            quote_raw = raw.get(QUOTE)
            if not isinstance(quote_raw, str):
                raise ValueError(f"Field {field.name!r} needs a string quote.")
            quote = quote_raw

        marked_missing = safeguards.allow_missing and (status == MISSING or value is None)
        if marked_missing:
            record_missing(name=field.name, required=field.required, nullable=field.nullable, plain=plain, missing_required=missing_required)
            matched = evidence.locate(quote, source).text if quote and evidence.locate(quote, source) else None
            reports.append(FieldReport(
                field.name,
                FieldStatus.MISSING,
                quote=quote or None,
                note=QUOTED_NO_VALUE if matched is not None else None,
            ))
            continue

        if quote is None:
            plain[field.name] = value
            reports.append(FieldReport(field.name, FieldStatus.FOUND, value=value))
            continue

        checked = evidence.check(value, field, quote, source)
        plain[field.name] = checked.value
        reports.append(FieldReport(
            field.name,
            FieldStatus.FOUND if checked.problem is None else FieldStatus.UNVERIFIED,
            value=checked.value,
            quote=quote or None,
            note=checked.problem or checked.note,
        ))

    return Unwrapped(plain, tuple(reports), tuple(missing_required))


def _field_envelope(field: PlanField, safeguards: Safeguards) -> dict[str, Any]:
    props: dict[str, Any] = {}
    required: list[str] = []
    if safeguards.require_evidence:
        props[QUOTE] = {
            "type": "string",
            "description": "The exact words copied from the source that state this value. Empty if the source does not state it.",
        }
        required.append(QUOTE)
    if _uses_status(safeguards):
        props[STATUS] = {"type": "string", "enum": [FOUND, MISSING]}
        required.append(STATUS)
    props[VALUE] = nullable_schema(field.schema) if safeguards.allow_missing and not field.nullable else deepcopy(field.schema)
    required.append(VALUE)
    result: dict[str, Any] = {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }
    if field.description:
        result["description"] = field.description
    return result


def _uses_status(safeguards: Safeguards) -> bool:
    return safeguards.allow_missing and not safeguards.require_evidence


def _expected_keys(safeguards: Safeguards) -> tuple[str, ...]:
    keys: list[str] = []
    if safeguards.require_evidence: keys.append(QUOTE)
    if _uses_status(safeguards): keys.append(STATUS)
    keys.append(VALUE)
    return tuple(keys)


def _resolve_root(schema: dict[str, Any]) -> dict[str, Any] | None:
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        defs = schema.get("$defs")
        target = defs.get(ref.removeprefix("#/$defs/")) if isinstance(defs, dict) else None
        return target if isinstance(target, dict) else None
    return schema if schema.get("type") == "object" else None


def _unwrap_nullable(schema: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    if not is_nullable_schema(schema):
        return schema, False
    type_value = schema.get("type")
    if isinstance(type_value, list):
        non_null = [item for item in type_value if item != "null"]
        if len(non_null) == 1:
            inner = deepcopy(schema)
            inner["type"] = non_null[0]
            return inner, True
    branches = schema.get("anyOf")
    if isinstance(branches, list):
        others = [branch for branch in branches if not (isinstance(branch, dict) and branch.get("type") == "null")]
        if len(others) == 1 and isinstance(others[0], dict):
            return others[0], True
    return schema, True


def _kind_of(schema: dict[str, Any]) -> ValueKind:
    if "enum" in schema:
        return ValueKind.ENUM
    type_value = schema.get("type")
    if type_value == "string": return ValueKind.STRING
    if type_value in ("integer", "number"): return ValueKind.NUMBER
    if type_value == "boolean": return ValueKind.BOOLEAN
    if type_value == "array": return ValueKind.ARRAY
    if type_value == "object": return ValueKind.OBJECT
    if type_value is None and any(key in schema for key in ("$ref", "oneOf", "anyOf", "allOf")):
        return ValueKind.OBJECT
    return ValueKind.OTHER

_ABSENT = object()

__all__ = [
    "FOUND", "MISSING", "QUOTED_NO_VALUE", "PlanField", "Unwrapped", "ValueKind",
    "envelope", "instructions", "plan_fields", "unwrap",
]
