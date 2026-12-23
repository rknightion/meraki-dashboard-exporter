"""Base class for the MR sub-collectors."""

from __future__ import annotations

from typing import TYPE_CHECKING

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
