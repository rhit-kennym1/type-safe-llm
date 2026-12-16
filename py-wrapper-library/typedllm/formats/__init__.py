"""Structured-output format registry."""
from __future__ import annotations
from .base import FormatAdapter
from .json import JSON, JsonFormat
from .yaml import YAML, YamlFormat

_FORMATS: dict[str, FormatAdapter] = {JSON.name: JSON, YAML.name: YAML}

def get_format(name: str) -> FormatAdapter:
    normalized = name.strip().lower()
    if normalized == "yml":
        normalized = "yaml"
    try:
        return _FORMATS[normalized]
    except KeyError as exc:
        supported = ", ".join(sorted(_FORMATS))
        raise ValueError(f"Unsupported output format {name!r}. Supported formats: {supported}") from exc

__all__ = ["FormatAdapter", "JSON", "JsonFormat", "YAML", "YamlFormat", "get_format"]
