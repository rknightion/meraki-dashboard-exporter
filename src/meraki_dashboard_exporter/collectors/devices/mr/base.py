"""Base class for the MR sub-collectors."""

from __future__ import annotations

from typing import TYPE_CHECKING

from prometheus_client import Gauge

from ....core.error_handling import ErrorCategory
from ...subcollector_mixin import SubCollectorMixin

if TYPE_CHECKING:
    from ...device import DeviceCollector


class MRSubCollector(SubCollectorMixin):
    """A wireless metric domain that publishes through the device collector."""

    def __init__(self, parent: DeviceCollector) -> None:
        """Keep the parent, its API client and its settings.

        Parameters
        ----------
        parent : DeviceCollector
            Parent DeviceCollector instance that owns the metrics.

        """
        self.parent = parent
        self.api = parent.api
        self.settings = parent.settings
        # Last label set written per gauge and entity; bounded by the access points and ports seen.
        self._state_labels: dict[tuple[Gauge, tuple[str, ...]], dict[str, str]] = {}

    def _set_state(
        self,
        metric: Gauge,
        entity: tuple[str, ...],
        labels: dict[str, str],
        ttl_seconds: float | None,
    ) -> None:
        """Set a gauge whose labels carry the state, and drop the state it replaces.

        Parameters
        ----------
        metric : Gauge
            The gauge to set to 1.
        entity : tuple[str, ...]
            What has one state at a time: an access point serial, or a serial and a port name.
        labels : dict[str, str]
            The labels of the current state.
        ttl_seconds : float | None
            Per-series TTL of the endpoint group.

        """
        previous = self._state_labels.get((metric, entity))
        if previous is not None and previous != labels:
            self.parent._expire_metric_series(metric, previous)
        self.parent._set_metric(metric, labels, 1, ttl_seconds=ttl_seconds)
        self._state_labels[metric, entity] = dict(labels)

    def _track_error(self, category: ErrorCategory) -> None:
        """Count a failure that ``with_error_handling`` logged, on the owning collector.

        A 402 or 404 is not counted, as in ``MetricCollector._track_logged_failure``: the endpoint
        is not available to this organisation, and one such answer per access point would set off
        the collector error alert.

        Parameters
        ----------
        category : ErrorCategory
            The kind of failure.

        """
        if category is not ErrorCategory.API_NOT_AVAILABLE:
            super()._track_error(category)
