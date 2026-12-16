"""Retry only the top-level fields that failed validation.

With the default "full" retry strategy, one wrong field makes the model
regenerate the whole object, which costs output tokens (the slowest part of a
call) and can break fields that were already correct. A field retry keeps the
top-level fields that passed, asks the model for the failing ones under a
narrowed schema, and merges the answer back in.

The merged object is always validated against the caller's full schema, so a
field retry can cost an extra attempt but never lets invalid data through.
Failures that cannot be pinned to individual top-level fields (a parse error,
a root-level ``oneOf`` or ``minProperties`` failure, and so on) return ``None``
and the pipeline falls back to a full retry.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..core.schema import validate_schema
from ..core.validation import ValidationIssue
from ..errors import InvalidSchemaError

# Root-level failures that still name specific top-level fields.
_ROOT_RULES_TIED_TO_FIELDS = frozenset({"required", "additionalProperties"})
# Keys a property schema may reference from the root via $ref.
_SHARED_SCHEMA_KEYS = ("$schema", "$defs", "definitions")


@dataclass(frozen=True, slots=True)
class FieldRetryPlan:
    """What to keep, what to ask for again, and the schema for the request."""

    kept: dict[str, Any]
    retry_fields: tuple[str, ...]
    schema: dict[str, Any]


def plan_field_retry(
    parsed: Any,
    schema: Mapping[str, Any],
    issues: Sequence[ValidationIssue],
) -> FieldRetryPlan | None:
    """Return a field retry plan, or ``None`` if a full retry is needed."""

    properties = schema.get("properties")
    if not isinstance(parsed, dict) or not isinstance(properties, Mapping) or not issues:
        return None

    failing: list[str] = []

    def add(name: str) -> None:
        if name not in failing:
            failing.append(name)

    extra_keys = set(parsed) - set(properties)

    for issue in issues:
        if issue.location:
            field = issue.location[0]
            if not isinstance(field, str) or field not in properties:
                return None
            add(field)
        elif issue.rule not in _ROOT_RULES_TIED_TO_FIELDS:
            return None

    for name in schema.get("required", ()):
        if name not in parsed:
            add(name)

    # Nothing to regenerate (for example only unexpected extra keys), or
    # everything is failing anyway: a field retry would save nothing.
    if not failing or len(failing) >= len(properties):
        return None

    kept = {
        key: value
        for key, value in parsed.items()
        if key not in failing and key not in extra_keys
    }

    partial: dict[str, Any] = {
        key: schema[key] for key in _SHARED_SCHEMA_KEYS if key in schema
    }
    partial.update(
        {
            "type": "object",
            "properties": {name: properties[name] for name in failing},
            "required": [name for name in failing if name in schema.get("required", ())],
            "additionalProperties": False,
        }
    )

    # A property may $ref something outside $defs (for example
    # "#/properties/other"); the narrowed schema would then be invalid.
    try:
        validate_schema(partial)
    except InvalidSchemaError:
        return None

    return FieldRetryPlan(kept=kept, retry_fields=tuple(failing), schema=partial)


def merge_field_retry(
    plan: FieldRetryPlan,
    partial: Any,
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    """Merge the model's partial answer into the kept fields.

    Returns ``(merged, ())`` on success or ``(None, errors)`` if the answer is
    not an object. Keys outside ``plan.retry_fields`` are ignored so a field
    that already passed cannot be changed by the retry.
    """

    if not isinstance(partial, dict):
        return None, (
            "$: expected an object containing only the fields "
            + ", ".join(plan.retry_fields),
        )

    merged = dict(plan.kept)
    for name in plan.retry_fields:
        if name in partial:
            merged[name] = partial[name]
    return merged, ()
