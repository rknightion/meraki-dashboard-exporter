"""Base network health collector with common functionality."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from ...core.error_handling import RetryableAPIError
from ...core.logging import get_logger
from ..subcollector_mixin import SubCollectorMixin

if TYPE_CHECKING:
    from collections.abc import Generator

    from ...core.config import Settings
    from ..network_health import NetworkHealthCollector

logger = get_logger(__name__)


class BaseNetworkHealthCollector(SubCollectorMixin):
    """Base class for network health sub-collectors."""

    parent: NetworkHealthCollector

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

    @contextmanager
    def _handle_collection_errors(
        self,
        sub_logger: Any,
        *,
        network_id: str,
        network_name: str,
        unavailable_message: str,
        failure_message: str,
    ) -> Generator[None]:
        """Apply the shared 400/404 and rate-limit error policy for a sub-collector pass.

        Parameters
        ----------
        sub_logger : Any
            The sub-collector module's own logger so records keep their module name.
        network_id : str
            Network identifier for structured log fields.
        network_name : str
            Network name for structured log fields.
        unavailable_message : str
            Debug log message emitted when the endpoint responds 400 or 404.
        failure_message : str
            Exception log message emitted for non-rate-limit failures.

        """
        try:
            yield
        except Exception as e:
            # Deliberately do NOT emit a value here (F-015): a transient 429 or a
            # temporarily-unavailable endpoint must not manufacture a confident
            # zero reading. Skipping emission lets the series keep its prior
            # value and expire naturally.
            # The HTTP status decides: str(APIError) carries the response body (#1282).
            if getattr(e, "status", None) in {400, 404}:
                sub_logger.debug(
                    unavailable_message,
                    network_id=network_id,
                    network_name=network_name,
                    error=str(e),
                )
                return
            # A rate limit is expected under load, so it gets no traceback.
            if not (
                isinstance(e, RetryableAPIError)
                or getattr(e, "status", None) == 429
                or "rate limit" in str(e).lower()
            ):
                sub_logger.exception(
                    failure_message,
                    network_id=network_id,
                    network_name=network_name,
                )
            raise
