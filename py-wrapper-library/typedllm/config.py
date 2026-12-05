"""Configuration for type-safe generation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


RetryStrategy = Literal["full", "fields"]


@dataclass(frozen=True, slots=True)
class GenerationConfig:
    """Generic Type-Safe LLM settings.

    Provider credentials, model selection, and provider-specific options belong
    to the provider adapter rather than this configuration object.
    """

    max_attempts: int = 3
    output_format: str = "json"
    allow_markdown_fences: bool = True

    # "full": every retry asks the model for the whole object again.
    # "fields": keep the top-level fields that already passed validation and
    # ask the model only for the ones that failed. The merged object is still
    # validated against the full schema, so this never weakens type safety.
    retry_strategy: RetryStrategy = "full"

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")

        if not self.output_format.strip():
            raise ValueError("output_format must not be empty")

        if self.retry_strategy not in ("full", "fields"):
            raise ValueError("retry_strategy must be 'full' or 'fields'")
