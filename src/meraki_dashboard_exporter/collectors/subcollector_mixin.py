"""Mixin providing common sub-collector delegation patterns."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..core.error_handling import ErrorCategory
from ..core.logging import get_logger

if TYPE_CHECKING:
    from meraki import DashboardAPI

logger = get_logger(__name__)


class SubCollectorMixin:
    """Mixin for sub-collectors that delegate to a parent collector.

    Provides consistent implementations of _track_api_call, _track_error,
    and update_api so all sub-collector base classes share the same delegation
    logic instead of each implementing their own version.

    Requires the using class to have:
    - self.parent: The parent collector instance
    - self.api: The Meraki DashboardAPI instance

    """

    parent: Any
    api: DashboardAPI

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
