"""Org-wide top-N usage collector (#299).

Collects the organization "summary top" usage leaderboards (top clients, top
SSIDs, top client-device manufacturers) over the API's default trailing 1-day
window. Each client row names its network, so NetworkFilter applies to it. The
other two are org-wide summaries without a network, so they are emitted
unfiltered, like ``_collect_application_usage_metrics`` on the coordinator.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, cast

from ...core.api_facade import facade_for
from ...core.constants.api_constants import MERAKI_MB_BYTES
from ...core.error_handling import (
    ErrorCategory,
    validate_response_format,
    with_error_handling,
)
from ...core.label_helpers import create_org_labels
from ...core.logging import get_logger
from ...core.logging_decorators import log_api_call
from ...core.logging_helpers import LogContext
from ...core.scheduler import EndpointGroupName
from .base import BaseOrganizationCollector

if TYPE_CHECKING:
    pass

logger = get_logger(__name__)

# Bounded top-N requested from each leaderboard endpoint.
_TOP_N = 10

# The summary top endpoints report usage in Meraki megabytes (spec, and confirmed
# against the dashboard on 2026-11-11, #995), the same unit
# collectors/devices/mr/wireless.py reads from getOrganizationSummaryTopSsidsByUsage.
_USAGE_MB_TO_BYTES = MERAKI_MB_BYTES


class TopUsageCollector(BaseOrganizationCollector):
    """Collector for organization-wide top-N usage leaderboards."""

    @log_api_call("getOrganizationSummaryTopClientsByUsage")
    async def _fetch_top_clients(self, org_id: str) -> list[dict[str, Any]]:
        """Fetch the top-N clients by usage."""
        response = await facade_for(self).call(
            "getOrganizationSummaryTopClientsByUsage",
            self.api.organizations.getOrganizationSummaryTopClientsByUsage,
            org_id,
            quantity=_TOP_N,
        )
        return cast(
            list[dict[str, Any]],
            validate_response_format(
                response,
                expected_type=list,
                operation="getOrganizationSummaryTopClientsByUsage",
            ),
        )

    @log_api_call("getOrganizationSummaryTopSsidsByUsage")
    async def _fetch_top_ssids(self, org_id: str) -> list[dict[str, Any]]:
        """Fetch the top-N SSIDs by usage."""
        response = await facade_for(self).call(
            "getOrganizationSummaryTopSsidsByUsage",
            self.api.organizations.getOrganizationSummaryTopSsidsByUsage,
            org_id,
            quantity=_TOP_N,
        )
        return cast(
            list[dict[str, Any]],
            validate_response_format(
                response,
                expected_type=list,
                operation="getOrganizationSummaryTopSsidsByUsage",
            ),
        )

    @log_api_call("getOrganizationSummaryTopClientsManufacturersByUsage")
    async def _fetch_top_manufacturers(self, org_id: str) -> list[dict[str, Any]]:
        """Fetch the top-N client-device manufacturers by usage."""
        response = await facade_for(self).call(
            "getOrganizationSummaryTopClientsManufacturersByUsage",
            self.api.organizations.getOrganizationSummaryTopClientsManufacturersByUsage,
            org_id,
            quantity=_TOP_N,
        )
        return cast(
            list[dict[str, Any]],
            validate_response_format(
                response,
                expected_type=list,
                operation="getOrganizationSummaryTopClientsManufacturersByUsage",
            ),
        )

    @staticmethod
    def _usage_total_bytes(entry: dict[str, Any]) -> float | None:
        """Extract an entry's total usage (megabytes) and convert to bytes.

        Handled leniently so an unexpected shape yields None, no reading, rather
        than raising.
        """
        usage = entry.get("usage")
        total: Any = None
        if isinstance(usage, dict):
            total = usage.get("total")
        elif isinstance(usage, (int, float)) and not isinstance(usage, bool):
            # Some summary endpoints report usage as a bare number.
            total = usage
        if not isinstance(total, (int, float)) or isinstance(total, bool):
            return None
        return float(total) * _USAGE_MB_TO_BYTES

    @with_error_handling(
        operation="Fetch org top usage leaderboard",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
        return_error_category=True,
    )
    async def _fetch_board(
        self, fetch: Callable[[str], Awaitable[list[dict[str, Any]]]], org_id: str
    ) -> list[dict[str, Any]] | ErrorCategory:
        """Fetch one leaderboard, or say why it has no rows.

        A 400 is reported like a 402 or 404: this organization has no such leaderboard.
        """
        try:
            return await fetch(org_id)
        except Exception as e:
            if getattr(e, "status", None) == 400:
                return ErrorCategory.API_NOT_AVAILABLE
            raise  # The decorator retries rate limits, counts the failure and names its kind

    async def collect(self, org_id: str, org_name: str) -> bool:
        """Collect org-wide top-N usage metrics.

        Each leaderboard stands alone, so one that fails leaves the other two published.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.

        Returns
        -------
        bool
            ``False`` when a leaderboard failed, which the coordinator treats as
            a failure (F-172). A leaderboard that is unavailable for this org
            (400, 402 or 404) is not one.

        """
        if not self.parent._should_run_group(EndpointGroupName.ORG_TOP_USAGE):
            return True

        with LogContext(org_id=org_id, org_name=org_name):
            clients = await self._fetch_board(self._fetch_top_clients, org_id)
            ssids = await self._fetch_board(self._fetch_top_ssids, org_id)
            manufacturers = await self._fetch_board(self._fetch_top_manufacturers, org_id)

        boards = (clients, ssids, manufacturers)
        if any(isinstance(rows, list) for rows in boards):
            self.parent._mark_group_ran(EndpointGroupName.ORG_TOP_USAGE)

        if isinstance(clients, list):
            allowed = await self.inventory.get_allowed_network_ids(org_id)
            if allowed is not None:
                clients = [
                    row for row in clients if (row.get("network") or {}).get("id") in allowed
                ]
            # ID-only per #533; name joins via meraki_client_info.
            self._publish_board(
                org_id,
                "_org_top_client_usage_total_bytes",
                "client_id",
                [(row.get("id") or row.get("clientId"), row) for row in clients],
            )
        if isinstance(ssids, list):
            self._publish_board(
                org_id,
                "_org_top_ssid_usage_total_bytes",
                "ssid",
                [(row.get("name"), row) for row in ssids],
            )
        if isinstance(manufacturers, list):
            self._publish_board(
                org_id,
                "_org_top_manufacturer_usage_total_bytes",
                "manufacturer",
                [(row.get("name"), row) for row in manufacturers],
            )

        return all(
            isinstance(rows, list) or rows is ErrorCategory.API_NOT_AVAILABLE for rows in boards
        )

    def _publish_board(
        self,
        org_id: str,
        metric_name: str,
        label: str,
        rows: list[tuple[str | None, dict[str, Any]]],
    ) -> None:
        """Publish one leaderboard from its (label value, row) pairs."""
        ttl = self.parent._group_ttl_seconds(EndpointGroupName.ORG_TOP_USAGE)
        board = [
            (create_org_labels({"id": org_id}, **{label: str(value)}), usage)
            for value, row in rows
            if value and (usage := self._usage_total_bytes(row)) is not None
        ]
        self.parent._expire_absent_series(
            getattr(self.parent, metric_name), (org_id,), [labels for labels, _ in board]
        )
        for labels, usage in board:
            self._set_metric_value(metric_name, labels, usage, ttl_seconds=ttl)
        logger.debug("Collected org top usage", org_id=org_id, metric=metric_name, rows=len(rows))
