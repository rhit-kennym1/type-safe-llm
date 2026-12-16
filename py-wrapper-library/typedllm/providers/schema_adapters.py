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


def adapt_anthropic_schema(schema: dict[str, Any]) -> dict[str, Any] | None:
    """Adapt to Claude's ``output_config.format`` JSON schema, or return None.

    Claude's structured output needs a closed object at the root and rejects
    recursive schemas; the SDK's ``transform_schema`` handles the rest
    (``oneOf`` becomes ``anyOf``, every object gets
    ``additionalProperties: false``, unsupported constraints such as
    ``minimum`` move into the description). Two shapes are returned as None,
    so the caller falls back to prompt-only guidance, instead of being
    silently changed in meaning:

    - recursive types (a ``$defs`` entry that can reach itself);
    - free-form maps (``additionalProperties`` other than false), which the
      SDK would close, making every key invalid.
    """
    from anthropic import transform_schema

    root = _inline_root_ref(schema)
    if root is None or root.get("type") != "object":
        return None
    if _has_open_object(root) or _has_recursive_ref(root):
        return None
    collapsed = _collapse_allof_refs(root)
    try:
        return transform_schema(collapsed)
    except (ValueError, TypeError, KeyError):
        return None


def _has_open_object(value: Any) -> bool:
    if isinstance(value, list):
        return any(_has_open_object(item) for item in value)
    if not isinstance(value, dict):
        return False
    additional = value.get("additionalProperties", _MISSING)
    if additional is not _MISSING and additional is not False:
        return True
    return any(_has_open_object(item) for item in value.values())


def _has_recursive_ref(root: dict[str, Any]) -> bool:
    defs = root.get("$defs")
    if not isinstance(defs, dict):
        return False
    edges = {name: _refs_in(node) for name, node in defs.items()}

    def reaches(start: str, target: str, seen: set[str]) -> bool:
        for nxt in edges.get(start, ()):
            if nxt == target:
                return True
            if nxt not in seen:
                seen.add(nxt)
                if reaches(nxt, target, seen):
                    return True
        return False

    return any(reaches(name, name, set()) for name in defs)


def _refs_in(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, list):
        for item in value:
            found |= _refs_in(item)
    elif isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            found.add(ref.removeprefix("#/$defs/"))
        for item in value.values():
            found |= _refs_in(item)
    return found


def _collapse_allof_refs(value: Any) -> Any:
    if isinstance(value, list):
        return [_collapse_allof_refs(item) for item in value]
    if not isinstance(value, dict):
        return deepcopy(value)
    collapsed = _single_ref_allof(value)
    if collapsed is not None:
        return collapsed
    return {key: _collapse_allof_refs(item) for key, item in value.items()}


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

__all__ = ["adapt_anthropic_schema", "adapt_gemini_schema", "adapt_openai_schema"]
