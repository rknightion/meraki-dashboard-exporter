"""MR wireless client connection metrics collector."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from ....core.api_facade import facade_for
from ....core.async_utils import ManagedTaskGroup
from ....core.constants import MRMetricName
from ....core.error_handling import ErrorCategory, with_error_handling
from ....core.label_helpers import create_device_labels
from ....core.logging import get_logger
from ....core.logging_decorators import log_api_call
from ....core.logging_helpers import LogContext
from ....core.metrics import LabelName
from ....core.scheduler import EndpointGroupName
from .base import MRSubCollector

if TYPE_CHECKING:
    from ...device import DeviceCollector

logger = get_logger(__name__)


class MRClientsCollector(MRSubCollector):
    """Collector for MR wireless client connection metrics."""

    def __init__(self, parent: DeviceCollector) -> None:
        """Initialize MR clients collector.

        Parameters
        ----------
        parent : DeviceCollector
            Parent DeviceCollector instance that owns the metrics.

        """
        super().__init__(parent)
        self._initialize_metrics()

    def _initialize_metrics(self) -> None:
        """Initialize client-related metrics."""
        self._ap_clients = self.parent._create_gauge(
            MRMetricName.MR_CLIENTS_CONNECTED,
            "Number of clients connected to access point",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._ap_connection_stats = self.parent._create_gauge(
            MRMetricName.MR_CONNECTION_STATS_COUNT,
            "Wireless connection statistics over the last 30 minutes (assoc/auth/dhcp/dns/success)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.STAT_TYPE,
            ],
        )

    async def collect(self, device: dict[str, Any]) -> None:
        """Collect per-device wireless client metrics.

        Note: Client counts are now collected at org-level via collect_wireless_clients()
        using getOrganizationWirelessClientsOverviewByDevice for efficiency.

        Connection stats are collected at network-level via collect_connection_stats()
        using getNetworkWirelessDevicesConnectionStats.

        This method is now a no-op as all MR client metrics are collected at
        org/network level for better API efficiency.

        Parameters
        ----------
        device : dict[str, Any]
            Wireless device data (unused - kept for interface compatibility).

        """
        # All MR client metrics are now collected at org/network level:
        # - Client counts: collect_wireless_clients() uses org-wide endpoint
        # - Connection stats: collect_connection_stats() uses network-level endpoint
        # This eliminates N per-device API calls in favor of fewer bulk calls
        pass

    @log_api_call("getNetworkWirelessDevicesConnectionStats")
    @with_error_handling(
        operation="Collect MR connection stats (network-level)",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
        # Many requests, each with its own deadline.
        apply_deadline=False,
    )
    async def collect_connection_stats(
        self,
        org_id: str,
        org_name: str,
        networks: list[dict[str, Any]],
        device_lookup: dict[str, dict[str, Any]],
    ) -> None:
        """Collect wireless connection statistics for all MR devices (network-level).

        Uses getNetworkWirelessDevicesConnectionStats to collect connection stats
        for all devices in each network with a single API call per network,
        rather than one API call per device.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        networks : list[dict[str, Any]]
            List of wireless networks in the organization.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table for device info.

        """
        # Scheduler gate: skip the whole per-network fan-out when not due (#617).
        if not self.parent._should_run_group(EndpointGroupName.MR_CONNECTION_STATS):
            return
        ttl = self.parent._group_ttl_seconds(EndpointGroupName.MR_CONNECTION_STATS)

        wireless_networks = [
            network for network in networks if "wireless" in network.get("productTypes", [])
        ]

        tasks: list[asyncio.Task[bool]] = []
        async with ManagedTaskGroup(
            name="mr_connection_stats_networks",
            max_concurrency=self.settings.api.concurrency_limit,
        ) as group:
            for network in wireless_networks:
                network_id = network.get("id", "")
                network_name = network.get("name", network_id)
                tasks.append(
                    await group.create_task(
                        self._collect_network_connection_stats(
                            org_id,
                            org_name,
                            network_id,
                            network_name,
                            device_lookup,
                            ttl,
                        ),
                        name=f"connection_stats_{network_id}",
                    )
                )

        # Mark ran only when >=1 network's fetch succeeded (#617/#629). A total
        # failure leaves the gate open so the next cycle retries the whole org.
        if any(
            not task.cancelled() and task.exception() is None and task.result() for task in tasks
        ):
            self.parent._mark_group_ran(EndpointGroupName.MR_CONNECTION_STATS)

    async def _collect_network_connection_stats(
        self,
        org_id: str,
        org_name: str,
        network_id: str,
        network_name: str,
        device_lookup: dict[str, dict[str, Any]],
        ttl: float | None,
    ) -> bool:
        """Collect wireless connection statistics for a single wireless network.

        Returns ``True`` if the fetch succeeded (including an empty list) and
        ``False`` on error.
        """
        try:
            with LogContext(org_id=org_id, network_id=network_id):
                # Get connection stats for all devices in this network
                connection_stats = await facade_for(self).call(
                    self.api.wireless.getNetworkWirelessDevicesConnectionStats,
                    network_id,
                    timespan=1800,  # 30 minutes
                    expect=list,
                )

            # Process each device's connection stats
            for device_stats in connection_stats:
                serial = device_stats.get("serial", "")
                if not serial:
                    continue

                # Copy cached device info so concurrent tasks never mutate device_lookup
                device_info = {
                    **device_lookup.get(serial, {"serial": serial}),
                    "networkId": network_id,
                    "networkName": network_name,
                    "orgId": org_id,
                    "orgName": org_name,
                }

                stats = device_stats.get("connectionStats") or {}

                # Set metrics for each connection stat type
                for stat_type in ("assoc", "auth", "dhcp", "dns", "success"):
                    value = stats.get(stat_type)
                    if value is None:
                        continue
                    labels = create_device_labels(
                        device_info, org_id=org_id, org_name=org_name, stat_type=stat_type
                    )
                    self.parent._set_metric(
                        self._ap_connection_stats,
                        labels,
                        value,
                        ttl_seconds=ttl,
                    )

            # Fetch succeeded (incl. a successful-empty list) — count it (#629).
            return True

        except Exception as exc:
            self.parent._track_logged_failure(exc)
            logger.exception(
                "Failed to collect connection stats for network",
                org_id=org_id,
                network_id=network_id,
            )
            return False

    @log_api_call("getOrganizationWirelessClientsOverviewByDevice")
    @with_error_handling(
        operation="Collect MR wireless clients",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def collect_wireless_clients(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect wireless client counts for MR devices (org-level).

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table for device info.

        """
        # Scheduler gate: skip the org-wide fetch when not due (#617).
        if not self.parent._should_run_group(EndpointGroupName.MR_WIRELESS_CLIENTS):
            return
        ttl = self.parent._group_ttl_seconds(EndpointGroupName.MR_WIRELESS_CLIENTS)

        try:
            with LogContext(org_id=org_id):
                client_data = await facade_for(self).call(
                    self.api.wireless.getOrganizationWirelessClientsOverviewByDevice,
                    org_id,
                    total_pages="all",
                    expect=list,
                )

            # Fetch succeeded — record the run so the gate can stretch (#617).
            self.parent._mark_group_ran(EndpointGroupName.MR_WIRELESS_CLIENTS)

            rows = await self.parent.inventory.allowed_rows(
                org_id, client_data, lambda row: (row.get("network") or {}).get("id")
            )

            # Process each device's client data
            for device_data in rows:
                serial = device_data.get("serial")
                if not serial:
                    continue
                network = device_data.get("network") or {}
                network_id = network.get("id", "")
                network_name = network.get("name", network_id)

                # Get online client count
                counts = device_data.get("counts") or {}
                online_clients = (counts.get("byStatus") or {}).get("online")
                if online_clients is None:
                    continue

                # Look up device info from our cache
                device_info = device_lookup.get(serial, {"serial": serial})
                device_info["networkId"] = network_id
                device_info["networkName"] = network_name
                device_info["orgId"] = org_id
                device_info["orgName"] = org_name

                # Create standard device labels
                labels = create_device_labels(device_info, org_id=org_id, org_name=org_name)

                # Set metric - using P3.2 pattern for expiration tracking
                self.parent._set_metric(
                    self._ap_clients,
                    labels,
                    online_clients,
                    ttl_seconds=ttl,
                )

        except Exception as exc:
            self.parent._track_logged_failure(exc)
            logger.exception(
                "Failed to collect wireless client counts",
                org_id=org_id,
            )
