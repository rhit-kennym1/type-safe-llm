"""Typed Python model support built on Pydantic v2."""
from __future__ import annotations
from functools import lru_cache
from typing import Any
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError
from .core.validation import ValidationIssue

class TypedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_default=True)

def schema_for_type(output_type: Any) -> dict[str, Any]:
    schema = _adapter_for_type(output_type).json_schema(mode="validation")
    if not isinstance(schema, dict):
        raise TypeError("Pydantic generated a non-object JSON Schema")
    return schema

def validate_typed_output(output_type: Any, data: Any) -> tuple[Any | None, tuple[ValidationIssue, ...]]:
    try:
        return _adapter_for_type(output_type).validate_python(data), ()
    except ValidationError as exc:
        return None, tuple(_issue_from_pydantic(error) for error in exc.errors(include_url=False))

def _issue_from_pydantic(error: dict[str, Any]) -> ValidationIssue:
    location = tuple(error.get("loc", ()))
    return ValidationIssue(path=_format_location(location), message=str(error.get("msg", "Invalid value")), rule=str(error.get("type")) if error.get("type") is not None else None, location=location)

def _format_location(location: tuple[Any, ...]) -> str:
    path = "$"
    for part in location:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return path

@lru_cache(maxsize=128)
def _cached_adapter(output_type: Any) -> TypeAdapter[Any]:
    return TypeAdapter(output_type)

def _adapter_for_type(output_type: Any) -> TypeAdapter[Any]:
    try:
        hash(output_type)
    except TypeError:
        return TypeAdapter(output_type)
    return _cached_adapter(output_type)

__all__ = ["TypedModel", "schema_for_type", "validate_typed_output"]
