"""Public package exports

- TypedLLM
- configuration/result models
- public exceptions
"""
from .client import TypedLLM
from .benchmark import BenchmarkResult, DocumentTiming, run_concurrent, run_sequential
from .config import GenerationConfig
from .core.chunking import DocumentChunk, chunk_document, estimate_tokens
from .errors import (
    DuplicateJsonKeyError,
    InvalidSchemaError,
    OutputParsingError,
    ProviderError,
    RateLimitError,
    TypedLLMError,
    TypedOutputError,
)
from .models.attempt import Attempt
from .models.request import GenerateRequest
from .models.result import GenerateResult
from .providers.base import Message, Provider, ProviderResponse
from .providers.caching import CachingProvider
from .providers.fake import FakeProvider
from .providers.rate_limit import RateLimitedProvider

__all__ = [
    "Attempt",
    "BenchmarkResult",
    "CachingProvider",
    "DocumentTiming",
    "DuplicateJsonKeyError",
    "DocumentChunk",
    "FakeProvider",
    "GenerateRequest",
    "GenerateResult",
    "GenerationConfig",
    "InvalidSchemaError",
    "Message",
    "OutputParsingError",
    "ProviderError",
    "Provider",
    "ProviderResponse",
    "RateLimitError",
    "RateLimitedProvider",
    "TypedLLM",
    "TypedLLMError",
    "TypedOutputError",
    "run_concurrent",
    "run_sequential",
    "chunk_document",
    "estimate_tokens",
]
