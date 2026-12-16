"""Input/request models."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any
from ..config import GenerationConfig

@dataclass(frozen=True, slots=True)
class GenerateRequest:
    prompt: str
    schema: dict[str, Any]
    config: GenerationConfig = field(default_factory=GenerationConfig)
    output_type: Any | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.prompt.strip():
            raise ValueError("prompt must not be empty")
        if not isinstance(self.schema, dict):
            raise TypeError("schema must be a dictionary containing JSON Schema")
