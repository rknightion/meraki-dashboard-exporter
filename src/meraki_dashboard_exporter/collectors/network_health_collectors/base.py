"""Base network health collector with common functionality."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...core.error_handling import ErrorCategory
from ...core.logging import get_logger
from ..subcollector_mixin import SubCollectorMixin

if TYPE_CHECKING:
    from ...core.config import Settings
    from ..network_health import NetworkHealthCollector

logger = get_logger(__name__)


class BaseNetworkHealthCollector(SubCollectorMixin):
    """Base class for network health sub-collectors."""

    def __init__(self, parent: NetworkHealthCollector) -> None:
        """Initialize base network health collector.

        Parameters
        ----------
        parent : NetworkHealthCollector
            Parent NetworkHealthCollector instance that has metrics defined.

        """
        self.parent = parent
        self.api = parent.api
        self.settings: Settings = parent.settings

    def _track_error(self, category: ErrorCategory) -> None:
        """Count a failure that ``with_error_handling`` logged, on the owning collector.

        A 402 or 404 is not counted, as in ``MetricCollector._track_logged_failure``: the endpoint
        is not available to this network, and one such answer per network would set off the
        collector error alert.

        Parameters
        ----------
        category : ErrorCategory
            The kind of failure.

        """
        if category is not ErrorCategory.API_NOT_AVAILABLE:
            super()._track_error(category)
