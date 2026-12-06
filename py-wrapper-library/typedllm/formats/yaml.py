"""Strict YAML format adapter."""
from __future__ import annotations
import re
from typing import Any
import yaml
from ..errors import OutputParsingError

_FENCE_RE = re.compile(r"^\s*```(?:yaml|yml)?\s*(.*?)\s*```\s*$", re.IGNORECASE | re.DOTALL)

class _UniqueKeyLoader(yaml.SafeLoader):
    pass

def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise OutputParsingError("YAML mapping keys must be hashable") from exc
        if duplicate:
            raise OutputParsingError(f"Duplicate YAML key: {key!r}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping

_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping,
)

class YamlFormat:
    name = "yaml"

    def parse(self, raw_output: str, *, allow_markdown_fences: bool = True) -> Any:
        text = raw_output
        if allow_markdown_fences:
            match = _FENCE_RE.match(raw_output)
            if match:
                text = match.group(1)
        try:
            return yaml.load(text, Loader=_UniqueKeyLoader)
        except OutputParsingError:
            raise
        except yaml.YAMLError as exc:
            raise OutputParsingError(f"Invalid YAML: {exc}") from exc

    def provider_schema(self, schema: dict[str, Any]) -> None:
        # Provider-native JSON Schema formatting would force JSON output.
        return None

YAML = YamlFormat()

__all__ = ["YAML", "YamlFormat"]
