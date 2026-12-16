"""Public package exports."""
from .benchmark import BenchmarkResult, DocumentTiming, run_concurrent, run_sequential
from .client import TypedLLM
from .config import GenerationConfig
from .core.chunking import ChunkConflict, DocumentChunk, chunk_document, estimate_tokens
from .errors import (
    ChunkedOutputError,
    DuplicateJsonKeyError,
    InvalidSchemaError,
    OutputParsingError,
    ProviderError,
    TypedLLMError,
    TypedOutputError,
)
from .models.attempt import Attempt
from .models.chunked import ChunkedResult
from .models.request import GenerateRequest
from .models.result import GenerateResult
from .providers.base import Message, Provider, ProviderResponse
from .providers.caching import CachingProvider
from .providers.fake import FakeProvider
from .providers.rate_limit import RateLimitedProvider
from .safeguards import (
    ExtractionComplete, ExtractionFailed, ExtractionIncomplete, ExtractionResult,
    ExtractionUngrounded, FieldReport, FieldStatus, Safeguards,
)
from .typed import TypedModel, schema_for_type

__all__ = [
    "Attempt",
    "ChunkConflict",
    "ChunkedOutputError",
    "ChunkedResult",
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
    "TypedLLM",
    "TypedLLMError",
    "TypedOutputError",
    "chunk_document",
    "estimate_tokens",
]
