"""Exception hierarchy for Type-Safe LLM.

All library-defined exceptions live here so callers have one predictable place
to import errors from.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .core.chunking import DocumentChunk
    from .core.validation import ValidationIssue
    from .models.attempt import Attempt


class TypedLLMError(Exception):
    """Base class for all Type-Safe LLM exceptions."""


class InvalidSchemaError(TypedLLMError, ValueError):
    """Raised when the caller supplies an invalid JSON Schema."""


class OutputParsingError(TypedLLMError, ValueError):
    """Raised when model output cannot be parsed in the expected format."""


class DuplicateJsonKeyError(OutputParsingError):
    """Raised when a JSON object contains the same key more than once."""


class ProviderError(TypedLLMError, RuntimeError):
    """Raised when a provider request fails before structured output is produced."""


class RateLimitError(ProviderError):
    """Raised when a provider rejects a request because a rate limit was hit.

    ``retry_after`` is the provider's suggested wait in seconds, when it sent one
    (for example an HTTP ``Retry-After`` header). Wrap the provider in
    ``RateLimitedProvider`` to retry these automatically.
    """

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TypedOutputError(TypedLLMError, RuntimeError):
    """Raised when every allowed model attempt fails validation."""

    def __init__(self, attempts: tuple[Attempt, ...]) -> None:
        self.attempts = attempts
        super().__init__(
            "Could not produce valid structured output after "
            f"{len(attempts)} attempt(s)"
        )


class ChunkedOutputError(TypedLLMError, RuntimeError):
    """Raised when chunked extraction can't produce a valid merged object.

    Either some chunks failed every attempt (``failed_chunks``), or the merged
    object doesn't satisfy the original schema (``issues``). ``partial_data``
    holds the merge of the chunks that did succeed, for inspection only: it
    is not validated.
    """

    def __init__(
        self,
        message: str,
        *,
        partial_data: dict,
        issues: tuple["ValidationIssue", ...] = (),
        failed_chunks: tuple[tuple["DocumentChunk", TypedLLMError], ...] = (),
    ) -> None:
        self.partial_data = partial_data
        self.issues = issues
        self.failed_chunks = failed_chunks
        super().__init__(message)


__all__ = [
    "ChunkedOutputError",
    "DuplicateJsonKeyError",
    "InvalidSchemaError",
    "OutputParsingError",
    "ProviderError",
    "RateLimitError",
    "TypedLLMError",
    "TypedOutputError",
]
