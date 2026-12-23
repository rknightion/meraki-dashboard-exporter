"""Exemplar support for linking metrics to traces."""

from __future__ import annotations

from opentelemetry import trace
from prometheus_client import Counter, Gauge, Histogram

from .logging import get_logger

logger = get_logger(__name__)


class ExemplarManager:
    """Manages exemplars for Prometheus metrics to enable trace correlation.

    Exemplars allow jumping from a metric anomaly directly to the traces
    that contributed to that metric value.
    """

    def __init__(self) -> None:
        """Initialize the exemplar manager."""
        self._tracer = trace.get_tracer(__name__)
        self._enabled = True
        logger.debug("Initialized ExemplarManager")

    def add_exemplar_to_metric(
        self,
        metric: Gauge | Counter | Histogram,
        value: float | None = None,
        labels: dict[str, str] | None = None,
    ) -> None:
        """Record one metric update and attach trace context when available.

        Parameters
        ----------
        metric : Gauge | Counter | Histogram
            The metric to add an exemplar to.
        value : float | None
            The value to record (required for Counter/Histogram).
        labels : dict[str, str] | None
            Labels to apply to the metric.

        """
        span = trace.get_current_span()
        exemplar: dict[str, str] | None = None
        if self._enabled and span and span.is_recording():
            span_context = span.get_span_context()
            if span_context.is_valid:
                exemplar = {
                    "trace_id": format(span_context.trace_id, "032x"),
                    "span_id": format(span_context.span_id, "016x"),
                }

        metric_value = 0 if value is None else value
        try:
            if isinstance(metric, Gauge):
                gauge_metric = metric.labels(**labels) if labels else metric
                gauge_metric.set(metric_value)
            elif isinstance(metric, Counter):
                counter_metric = metric.labels(**labels) if labels else metric
                counter_metric.inc(1 if value is None else value, exemplar=exemplar)
            elif isinstance(metric, Histogram):
                histogram_metric = metric.labels(**labels) if labels else metric
                histogram_metric.observe(metric_value, exemplar=exemplar)

            if exemplar:
                logger.debug("Added exemplar to metric", metric_name=metric._name, **exemplar)
        except Exception as e:
            logger.debug(
                "Failed to record metric with exemplar",
                metric_name=metric._name,
                error=str(e),
            )
            self._enabled = False


# Global exemplar manager instance
_exemplar_manager: ExemplarManager | None = None


def get_exemplar_manager() -> ExemplarManager:
    """Get the global exemplar manager instance.

    Returns
    -------
    ExemplarManager
        The exemplar manager instance.

    """
    global _exemplar_manager
    if _exemplar_manager is None:
        _exemplar_manager = ExemplarManager()
    return _exemplar_manager


def add_exemplar(
    metric: Gauge | Counter | Histogram,
    value: float | None = None,
    labels: dict[str, str] | None = None,
) -> None:
    """Record one metric update, adding a trace exemplar when available.

    Parameters
    ----------
    metric : Gauge | Counter | Histogram
        The metric to add an exemplar to.
    value : float | None
        The value to record.
    labels : dict[str, str] | None
        Labels to apply to the metric.

    """
    manager = get_exemplar_manager()
    manager.add_exemplar_to_metric(metric, value, labels)
