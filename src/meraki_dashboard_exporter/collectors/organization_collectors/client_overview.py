"""Client overview collector for organization client and usage metrics."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, cast

from ...core.api_facade import facade_for
from ...core.constants.api_constants import MERAKI_MB_BYTES
from ...core.error_handling import ErrorCategory, categorize_error, validate_response_format
from ...core.label_helpers import create_org_labels
from ...core.logging import get_logger
from ...core.logging_decorators import log_api_call
from ...core.logging_helpers import LogContext
from ...core.scheduler import EndpointGroupName
from .base import BaseOrganizationCollector

if TYPE_CHECKING:
    pass

logger = get_logger(__name__)


class ClientOverviewCollector(BaseOrganizationCollector):
    """Collector for organization client overview metrics."""

    # F-101: bound the stale-zero replay guard below so a genuinely-zero org can't
    # replay a stale non-zero snapshot forever. MEDIUM tier collects every 300s;
    # allow up to 3 consecutive all-zero cycles (~15 min) to be absorbed as the known
    # API glitch, and independently distrust any cached snapshot older than the same
    # ~15 minute budget. Either bound tripping forces the real (truthful) zero to be
    # emitted.
    _MAX_CONSECUTIVE_ZERO_REPLAYS: int = 3
    _MAX_CACHE_AGE_SECONDS: float = 900.0

    def __init__(self, parent: Any) -> None:
        """Initialize the collector with caching for last non-zero values."""
        super().__init__(parent)
        # Cache for last non-zero values per org
        self._last_non_zero_values: dict[str, dict[str, float | None]] = {}
        # When each org's cache was last refreshed with a genuine non-zero response
        self._last_non_zero_timestamp: dict[str, float] = {}
        # How many consecutive all-zero responses have replayed the cache for this org
        self._consecutive_zero_replays: dict[str, int] = {}

    @log_api_call("getOrganizationClientsOverview")
    async def _fetch_client_overview(self, org_id: str) -> dict[str, Any]:
        """Fetch organization client overview.

        Parameters
        ----------
        org_id : str
            Organization ID.

        Returns
        -------
        dict[str, Any]
            Client overview data.

        """
        response = await facade_for(self).call(
            "getOrganizationClientsOverview",
            self.api.organizations.getOrganizationClientsOverview,
            org_id,
            timespan=3600,  # 1 hour - required for reliable data
        )
        return cast(
            dict[str, Any],
            validate_response_format(
                response,
                expected_type=dict,
                operation="getOrganizationClientsOverview",
            ),
        )

    async def collect(self, org_id: str, org_name: str) -> bool | ErrorCategory:
        """Collect client overview metrics.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.

        Returns
        -------
        bool
            ``True`` on success or when the endpoint is unavailable for this
            org (404); ``False`` on a real (non-404) failure. The parent
            coordinator uses this signal so an isolated failure here is counted
            by ``OrgHealthTracker`` (F-172) instead of being silently swallowed.

        """
        if not self.parent._should_run_group(EndpointGroupName.ORG_CLIENT_OVERVIEW):
            return True

        ttl = self.parent._group_ttl_seconds(EndpointGroupName.ORG_CLIENT_OVERVIEW)
        try:
            with LogContext(org_id=org_id, org_name=org_name):
                # Use 1-hour timespan for reliable data
                client_overview = await self._fetch_client_overview(org_id)

                logger.debug(
                    "Fetched client overview data",
                    org_id=org_id,
                    has_data=bool(client_overview),
                    data_keys=list(client_overview.keys()) if client_overview else [],
                )

            # Fetch succeeded — record the group ran so gating stretches.
            self.parent._mark_group_ran(EndpointGroupName.ORG_CLIENT_OVERVIEW)

            if client_overview:
                # Extract client count
                counts = client_overview.get("counts") or {}
                total_clients = counts.get("total")

                # Extract usage data. The API reports megabytes (confirmed against
                # the dashboard on 2026-11-11, #1031); convert to bytes so the
                # meraki_org_usage_*_bytes gauges carry base-unit values.
                usage = client_overview.get("usage") or {}
                overall_usage = usage.get("overall") or {}
                total_bytes, downstream_bytes, upstream_bytes = (
                    # A figure that Meraki leaves out stays unpublished.
                    None
                    if overall_usage.get(field) is None
                    else overall_usage[field] * MERAKI_MB_BYTES
                    for field in ("total", "downstream", "upstream")
                )

                # Check if all values are zero (likely an API issue)
                if (
                    total_clients == 0
                    and total_bytes == 0
                    and downstream_bytes == 0
                    and upstream_bytes == 0
                ):
                    cached = self._last_non_zero_values.get(org_id)
                    cached_at = self._last_non_zero_timestamp.get(org_id)
                    replay_count = self._consecutive_zero_replays.get(org_id, 0)

                    cache_is_fresh = cached_at is not None and (
                        time.time() - cached_at <= self._MAX_CACHE_AGE_SECONDS
                    )
                    within_replay_budget = replay_count < self._MAX_CONSECUTIVE_ZERO_REPLAYS

                    if cached is not None and cache_is_fresh and within_replay_budget:
                        logger.warning(
                            "API returned all zero values, using cached non-zero values",
                            org_id=org_id,
                            replay_count=replay_count + 1,
                            max_replays=self._MAX_CONSECUTIVE_ZERO_REPLAYS,
                        )

                        total_clients = cached["total_clients"]
                        total_bytes = cached["total_bytes"]
                        downstream_bytes = cached["downstream_bytes"]
                        upstream_bytes = cached["upstream_bytes"]
                        self._consecutive_zero_replays[org_id] = replay_count + 1

                        logger.info(
                            "Using cached non-zero values",
                            org_id=org_id,
                            total_clients=total_clients,
                            total_bytes=total_bytes,
                        )
                    else:
                        # Replay budget or cache age exceeded (or no cache at all) - trust
                        # the API and emit the real, truthful zero instead of replaying a
                        # stale snapshot forever (F-101).
                        logger.warning(
                            "API returned all zero values; stale-zero cache exhausted, "
                            "emitting real zero values",
                            org_id=org_id,
                            had_cache=cached is not None,
                            cache_fresh=cache_is_fresh,
                            replay_count=replay_count,
                        )
                else:
                    # Update cache with non-zero values
                    self._last_non_zero_values[org_id] = {
                        "total_clients": total_clients,
                        "total_bytes": total_bytes,
                        "downstream_bytes": downstream_bytes,
                        "upstream_bytes": upstream_bytes,
                    }
                    self._last_non_zero_timestamp[org_id] = time.time()
                    self._consecutive_zero_replays[org_id] = 0

                logger.debug(
                    "Client overview metrics",
                    org_id=org_id,
                    total_clients=total_clients,
                    total_bytes=total_bytes,
                    downstream_bytes=downstream_bytes,
                    upstream_bytes=upstream_bytes,
                )

                # Create org labels using helper
                org_data = {"id": org_id, "name": org_name}
                org_labels = create_org_labels(org_data)

                # Set metrics
                self._set_metric_value(
                    "_clients_total",
                    org_labels,
                    total_clients,
                    ttl_seconds=ttl,
                )

                self._set_metric_value(
                    "_usage_total_kb",
                    org_labels,
                    total_bytes,
                    ttl_seconds=ttl,
                )

                self._set_metric_value(
                    "_usage_downstream_kb",
                    org_labels,
                    downstream_bytes,
                    ttl_seconds=ttl,
                )

                self._set_metric_value(
                    "_usage_upstream_kb",
                    org_labels,
                    upstream_bytes,
                    ttl_seconds=ttl,
                )

            else:
                logger.warning("No client overview data available", org_id=org_id)

            # Reached only when no exception was raised (success or benign
            # no-data). Signal success so the parent does not count this cycle
            # as a failure (F-172).
            return True

        except Exception as e:
            # Check if this is a 404 error (endpoint might not be available)
            if categorize_error(e) is ErrorCategory.API_NOT_AVAILABLE:
                logger.debug(
                    "Client overview API not available for organization",
                    org_id=org_id,
                    org_name=org_name,
                )
                # Not available for this org is expected, not a health failure.
                return True
            logger.exception(
                "Failed to collect client overview metrics",
                org_id=org_id,
                org_name=org_name,
            )
            # A real (non-404) failure must be surfaced to OrgHealthTracker via
            # the parent (F-172).
            category = categorize_error(e)
            self._track_error(category)
            return category
