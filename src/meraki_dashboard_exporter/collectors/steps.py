"""Isolate sequential collector steps without deciding group or organisation health."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..core.error_handling import ErrorCategory, categorize_error

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


@dataclass(frozen=True, slots=True)
class StepResult:
    """Outcome of an attempted step. API_NOT_AVAILABLE is distinct from a failure."""

    category: ErrorCategory | None = None

    @property
    def ok(self) -> bool:
        """Whether the step completed normally, not whether its group ran."""
        return self.category is None


@dataclass(frozen=True, slots=True)
class StepRunner:
    """Run one void operation at a time. Callers keep gates and skip decisions."""

    log_exception: Callable[..., None]
    track_error: Callable[[ErrorCategory], None]
    classify: Callable[[Exception], ErrorCategory] = categorize_error

    async def __call__(
        self, message: str, operation: Callable[[], Awaitable[None]], **context: str
    ) -> StepResult:
        """Log and count escaping exceptions once. Cancellation propagates."""
        try:
            await operation()
        except Exception as exc:
            self.log_exception(message, **context)
            category = self.classify(exc)
            self.track_error(category)
            return StepResult(category)
        return StepResult()
