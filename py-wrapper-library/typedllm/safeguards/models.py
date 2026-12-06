"""Public safeguard configuration and extraction result models."""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
from typing import Any, Generic, TypeVar
from ..models.attempt import Attempt

T = TypeVar("T")

@dataclass(frozen=True, slots=True)
class Safeguards:
    """Optional defenses against values that are not supported by source text."""
    allow_missing: bool = False
    require_evidence: bool = False
    targeted_retry: bool = False
    cross_check: bool = False

    @property
    def grounded(self) -> bool:
        return self.allow_missing or self.require_evidence

    @classmethod
    def all(cls) -> "Safeguards":
        return cls(True, True, True, True)


class FieldStatus(str, Enum):
    FOUND = "found"
    MISSING = "missing"
    UNVERIFIED = "unverified"
    DISPUTED = "disputed"


@dataclass(frozen=True, slots=True)
class FieldReport:
    name: str
    status: FieldStatus
    value: Any | None = None
    quote: str | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class ExtractionComplete(Generic[T]):
    value: T
    fields: tuple[FieldReport, ...]
    attempts: tuple[Attempt, ...]
    cross_check: Attempt | None = None


@dataclass(frozen=True, slots=True)
class ExtractionIncomplete:
    partial: dict[str, Any]
    missing: tuple[str, ...]
    fields: tuple[FieldReport, ...]
    attempts: tuple[Attempt, ...]
    cross_check: Attempt | None = None


@dataclass(frozen=True, slots=True)
class ExtractionUngrounded(Generic[T]):
    value: T
    flagged: tuple[str, ...]
    fields: tuple[FieldReport, ...]
    attempts: tuple[Attempt, ...]
    cross_check: Attempt | None = None


@dataclass(frozen=True, slots=True)
class ExtractionFailed:
    attempts: tuple[Attempt, ...]
    fields: tuple[FieldReport, ...] = ()
    cross_check: Attempt | None = None


ExtractionResult = (
    ExtractionComplete[T]
    | ExtractionIncomplete
    | ExtractionUngrounded[T]
    | ExtractionFailed
)

__all__ = [
    "ExtractionComplete", "ExtractionFailed", "ExtractionIncomplete",
    "ExtractionResult", "ExtractionUngrounded", "FieldReport", "FieldStatus", "Safeguards",
]
