"""Final result models."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Generic, TypeVar
from .attempt import Attempt
T = TypeVar("T")

@dataclass(frozen=True, slots=True)
class GenerateResult(Generic[T]):
    data: T
    attempts: tuple[Attempt, ...]
    @property
    def attempt_count(self) -> int:
        return len(self.attempts)
    @property
    def final_attempt(self) -> Attempt:
        return self.attempts[-1]
