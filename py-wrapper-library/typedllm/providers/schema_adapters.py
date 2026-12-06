"""Provider-specific JSON Schema rewrites for native structured output."""
from __future__ import annotations
from copy import deepcopy
from typing import Any


def adapt_openai_schema(schema: dict[str, Any]) -> dict[str, Any] | None:
    """Adapt to OpenAI strict structured-output schema, or return None.

    Mirrors the Kotlin adapter: root must be an object, oneOf becomes anyOf,
    root refs are inlined, single-ref allOf wrappers collapse, every object
    property becomes required, and free-form maps are rejected.
    """
    root = _inline_root_ref(schema)
    if root is None or root.get("type") != "object":
        return None
    try:
        return _adapt_openai(root)
    except _UnsupportedSchema:
        return None


def adapt_gemini_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Adapt library JSON Schema to Gemini responseJsonSchema."""
    root = _inline_root_ref(schema) or deepcopy(schema)
    return _adapt_gemini(root)


def _inline_root_ref(schema: dict[str, Any]) -> dict[str, Any] | None:
    copied = deepcopy(schema)
    ref = copied.get("$ref")
    if not isinstance(ref, str):
        return copied
    if not ref.startswith("#/$defs/"):
        return None
    defs = copied.get("$defs")
    if not isinstance(defs, dict):
        return None
    target = defs.get(ref.removeprefix("#/$defs/"))
    if not isinstance(target, dict):
        return None
    root = deepcopy(target)
    root["$defs"] = defs
    return root


def _single_ref_allof(node: dict[str, Any]) -> dict[str, Any] | None:
    all_of = node.get("allOf")
    if not isinstance(all_of, list) or len(all_of) != 1:
        return None
    only = all_of[0]
    if isinstance(only, dict) and set(only) == {"$ref"}:
        return deepcopy(only)
    return None


def _adapt_openai(value: Any) -> Any:
    if isinstance(value, list):
        return [_adapt_openai(item) for item in value]
    if not isinstance(value, dict):
        return deepcopy(value)

    collapsed = _single_ref_allof(value)
    if collapsed is not None:
        return collapsed

    additional = value.get("additionalProperties", _MISSING)
    if additional is not _MISSING and additional is not False:
        raise _UnsupportedSchema

    result: dict[str, Any] = {}
    for key, item in value.items():
        out_key = "anyOf" if key == "oneOf" else key
        result[out_key] = _adapt_openai(item)

    properties = value.get("properties")
    if isinstance(properties, dict):
        result["required"] = list(properties.keys())
        # Strict mode requires closed objects. Generated TypedModel schemas
        # already contain this; adding it also makes caller schemas usable.
        result["additionalProperties"] = False
    return result


def _adapt_gemini(value: Any) -> Any:
    if isinstance(value, list):
        return [_adapt_gemini(item) for item in value]
    if not isinstance(value, dict):
        return deepcopy(value)
    collapsed = _single_ref_allof(value)
    if collapsed is not None:
        return collapsed
    return {
        ("anyOf" if key == "oneOf" else key): _adapt_gemini(item)
        for key, item in value.items()
    }


class _UnsupportedSchema(RuntimeError):
    pass

_MISSING = object()

__all__ = ["adapt_gemini_schema", "adapt_openai_schema"]
