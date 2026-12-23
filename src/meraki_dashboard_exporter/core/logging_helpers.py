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


def log_metric_collection_summary(
    collector_name: str, metrics_collected: int, duration_seconds: float, **stats: Any
) -> None:
    """Log a summary of metric collection with consistent format.

    Parameters
    ----------
    collector_name : str
        Name of the collector
    metrics_collected : int
        Number of metrics collected
    duration_seconds : float
        Time taken to collect metrics
    **stats : Any
        Additional statistics (devices_processed, api_calls_made, etc.)

    """
    summary = {
        "collector": collector_name,
        "metrics_collected": metrics_collected,
        "duration_seconds": round(duration_seconds, 3),
        "metrics_per_second": round(metrics_collected / duration_seconds, 2)
        if duration_seconds > 0
        else 0,
    }
    summary.update(stats)

    logger.debug(f"Collection summary: {collector_name}", **summary)


# Structured logging message templates
