"""Base organization collector with common functionality."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from ...core.error_handling import ErrorCategory, categorize_error
from ...core.logging import get_logger
from ...core.logging_helpers import LogContext
from ..subcollector_mixin import SubCollectorMixin

if TYPE_CHECKING:
    from collections.abc import Generator

    from ...core.config import Settings
    from ...services.inventory import OrganizationInventory
    from ..organization import OrganizationCollector

logger = get_logger(__name__)


class BaseOrganizationCollector(SubCollectorMixin):
    """Base class for organization sub-collectors."""

    parent: OrganizationCollector

    def __init__(self, parent: OrganizationCollector) -> None:
        """Initialize base organization collector.

        Parameters
        ----------
        parent : OrganizationCollector
            Parent OrganizationCollector instance that has metrics defined.

        """
        self.parent = parent
        self.api = parent.api
        self.settings: Settings = parent.settings
        self.inventory: OrganizationInventory = parent.inventory

    @contextmanager
    def _handle_unavailable_endpoint(
        self,
        sub_logger: Any,
        *,
        org_id: str,
        org_name: str,
        unavailable_message: str,
    ) -> Generator[None]:
        """Bind log context and suppress unavailable-endpoint (402/404) errors.

        Parameters
        ----------
        sub_logger : Any
            The sub-collector module's own logger so records keep their module name.
        org_id : str
            Organization identifier for structured log fields.
        org_name : str
            Organization name for structured log fields.
        unavailable_message : str
            Debug log message emitted when the endpoint is unavailable.

        """
        with LogContext(org_id=org_id, org_name=org_name):
            try:
                yield
            except Exception as exc:
                if categorize_error(exc) is ErrorCategory.API_NOT_AVAILABLE:
                    sub_logger.debug(
                        unavailable_message,
                        org_id=org_id,
                        org_name=org_name,
                    )
                    return
                raise
