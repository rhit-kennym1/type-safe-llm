"""Small helpers for optional user callbacks."""
from __future__ import annotations
import inspect
from collections.abc import Awaitable, Callable
from ..models.attempt import Attempt

AttemptCallback = Callable[[Attempt], None | Awaitable[None]]

async def notify_attempt(callback: AttemptCallback | None, attempt: Attempt) -> None:
    if callback is None:
        return
    result = callback(attempt)
    if inspect.isawaitable(result):
        await result

__all__ = ["AttemptCallback", "notify_attempt"]
