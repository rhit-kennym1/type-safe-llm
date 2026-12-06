"""Helpers for representing source fields that are genuinely absent."""
from __future__ import annotations
from copy import deepcopy
from typing import Any


def is_nullable_schema(schema: dict[str, Any]) -> bool:
    type_value = schema.get("type")
    if isinstance(type_value, list) and "null" in type_value:
        return True
    for key in ("anyOf", "oneOf"):
        branches = schema.get(key)
        if isinstance(branches, list) and any(
            isinstance(branch, dict) and branch.get("type") == "null"
            for branch in branches
        ):
            return True
    return False


def nullable_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Allow null without weakening the original non-null branch."""
    if is_nullable_schema(schema):
        return deepcopy(schema)
    return {"anyOf": [deepcopy(schema), {"type": "null"}]}


def record_missing(
    *,
    name: str,
    required: bool,
    nullable: bool,
    plain: dict[str, Any],
    missing_required: list[str],
) -> None:
    """Mirror Kotlin behavior for a field the source does not contain."""
    if not required:
        return
    if nullable:
        plain[name] = None
    else:
        missing_required.append(name)


__all__ = ["is_nullable_schema", "nullable_schema", "record_missing"]
