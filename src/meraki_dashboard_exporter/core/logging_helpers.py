"""Helper functions for consistent structured logging patterns."""

from __future__ import annotations

from typing import Any

import structlog

logger = structlog.get_logger()


class LogContext:
    """Context manager for adding structured logging context.

    Examples
    --------
    with LogContext(org_id="123", network_id="456"):
        logger.info("Processing network")
        # All logs within this context will include org_id and network_id

    """

    def __init__(self, **kwargs: Any) -> None:
        """Initialize with context fields."""
        self.context = kwargs
        self._token: Any = None

    def __enter__(self) -> LogContext:
        """Add context on entry."""
        self._token = structlog.contextvars.bind_contextvars(**self.context)
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Remove context on exit."""
        if self._token:
            structlog.contextvars.unbind_contextvars(*self.context.keys())


# Structured logging message templates
