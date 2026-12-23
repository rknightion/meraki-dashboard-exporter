"""Mixin providing common sub-collector delegation patterns."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..core.error_handling import ErrorCategory
from ..core.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Mapping

    from meraki import DashboardAPI
    from prometheus_client import Gauge

logger = get_logger(__name__)


class StateSeries:
    """Sets gauges whose labels carry a state, and drops the series of the state each one replaces."""

    def __init__(self, parent: Any) -> None:
        """Keep the collector that owns the gauges.

        Parameters
        ----------
        parent : Any
            Collector with ``_set_metric`` and ``_expire_metric_series``.

        """
        self._parent = parent
        # Last label set written per gauge and entity; bounded by the devices and networks seen.
        self._labels: dict[tuple[Gauge, tuple[str, ...]], dict[str, str]] = {}

    def set(
        self,
        metric: Gauge,
        entity: tuple[str, ...],
        labels: Mapping[str, str],
        ttl_seconds: float | None,
    ) -> None:
        """Set the gauge to 1 for the current state of one entity.

        Parameters
        ----------
        metric : Gauge
            The gauge to set.
        entity : tuple[str, ...]
            What has one state at a time, such as a network, or a serial and an interface.
        labels : Mapping[str, str]
            The labels of the current state.
        ttl_seconds : float | None
            Per-series TTL of the endpoint group.

        """
        current = dict(labels)
        previous = self._labels.get((metric, entity))
        if previous is not None and previous != current:
            self._parent._expire_metric_series(metric, previous)
        self._parent._set_metric(metric, current, 1, ttl_seconds=ttl_seconds)
        self._labels[metric, entity] = current


class SubCollectorMixin:
    """Mixin for sub-collectors that delegate metrics to a parent collector.

    Provides consistent implementations of _set_metric_value, _track_api_call,
    and update_api so all sub-collector base classes share the same delegation
    logic instead of each implementing their own version.

    Requires the using class to have:
    - self.parent: The parent collector instance
    - self.api: The Meraki DashboardAPI instance

    """

    parent: Any
    api: DashboardAPI

    def _set_metric_value(
        self,
        metric_name: str,
        labels: dict[str, str],
        value: float | None,
        ttl_seconds: float | None = None,
    ) -> None:
        """Set a metric value by delegating to the parent collector.

        Parameters
        ----------
        metric_name : str
            Name of the metric attribute on the parent.
        labels : dict[str, str]
            Labels to apply to the metric.
        value : float | None
            Value to set. If None, the metric will not be updated.
        ttl_seconds : float | None
            Fully-resolved per-series TTL forwarded to the parent's
            ``_set_metric_value`` (#617 §1f). Scheduler-gated sub-collector
            fetch sites pass ``self.parent._group_ttl_seconds(GROUP)``. ``None``
            (default) ⇒ the tier-derived TTL applies.

        """
        if hasattr(self.parent, "_set_metric_value"):
            self.parent._set_metric_value(metric_name, labels, value, ttl_seconds=ttl_seconds)

    def _track_api_call(self, method_name: str) -> None:
        """Track an API call by delegating to the parent collector.

        Parameters
        ----------
        method_name : str
            Name of the API method being called.

        """
        if hasattr(self.parent, "_track_api_call"):
            self.parent._track_api_call(method_name)

    def _track_error(self, category: ErrorCategory) -> None:
        """Track a classified sub-collector failure on the owning collector."""
        if hasattr(self.parent, "_track_error"):
            self.parent._track_error(category)

    def update_api(self, api: DashboardAPI) -> None:
        """Update the API client instance.

        Parameters
        ----------
        api : DashboardAPI
            New API client instance.

        """
        self.api = api
