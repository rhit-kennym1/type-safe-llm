"""JSON Schema validation and construction helpers."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from ..errors import InvalidSchemaError


def validator_for_schema(schema: dict[str, Any]) -> Draft202012Validator:
    """Validate a schema and return a reusable Draft 2020-12 validator.

    Checking a schema against the metaschema costs a few milliseconds of CPU,
    about 40x more than validating a typical output, and a batch reuses one
    schema for every document and attempt. Checked validators are therefore
    cached by the schema's canonical JSON.
    """

    try:
        key = json.dumps(schema, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        # Not plain JSON (for example a non-string key): check without caching.
        return _checked_validator(schema)
    return _cached_validator(key)


@lru_cache(maxsize=128)
def _cached_validator(schema_json: str) -> Draft202012Validator:
    return _checked_validator(json.loads(schema_json))


def _checked_validator(schema: dict[str, Any]) -> Draft202012Validator:
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise InvalidSchemaError(f"Invalid JSON Schema: {exc.message}") from exc

    return Draft202012Validator(schema)


def validate_schema(schema: dict[str, Any]) -> None:
    """Fail fast before an LLM call if the schema itself is invalid."""

    validator_for_schema(schema)
