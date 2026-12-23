"""MR wireless performance metrics collector (ethernet, packet loss, CPU).

This module handles performance-related metrics for MR devices:
- Ethernet status and power metrics
- Packet loss statistics
- CPU load metrics

Pattern established in Phase 3.1 following Phase 3.2 metric expiration integration.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, cast

from pydantic import BaseModel, ConfigDict

from ....core.api_facade import facade_for
from ....core.constants import MRMetricName
from ....core.domain_models import WirelessDeviceCpuLoadHistory
from ....core.error_handling import ErrorCategory, validate_response_format, with_error_handling
from ....core.label_helpers import create_device_labels, create_network_labels
from ....core.logging import get_logger
from ....core.logging_decorators import log_api_call
from ....core.logging_helpers import LogContext
from ....core.metrics import LabelName
from ....core.scheduler import EndpointGroupName
from .base import MRSubCollector

if TYPE_CHECKING:
    from ...device import DeviceCollector

logger = get_logger(__name__)


class _PowerModeEvent(BaseModel):
    """One power-mode change event for an AP (#325)."""

    __meraki_derived__ = True

    model_config = ConfigDict(extra="allow")

    ts: str | None = None
    powerMode: str | None = None


class _PowerModeRow(BaseModel):
    """One AP's power-mode history row (#325).

    Lenient (``extra="allow"``); only the newest event's ``powerMode`` is used.
    """

    __meraki_op__ = "getOrganizationWirelessDevicesPowerModeHistory"

    model_config = ConfigDict(extra="allow")

    serial: str | None = None
    model: str | None = None
    network: dict[str, Any] | None = None
    events: list[_PowerModeEvent] | None = None


class MRPerformanceCollector(MRSubCollector):
    """Collector for MR wireless performance metrics."""

    def __init__(self, parent: DeviceCollector) -> None:
        """Initialize MR performance collector.

        Parameters
        ----------
        parent : DeviceCollector
            Parent DeviceCollector instance that owns the metrics.

        """
        super().__init__(parent)
        # Cache for packet metric values (for retention logic)
        self._packet_value_cache: dict[str, float] = {}
        # Keys written during the current packet-loss run; used to prune the cache
        self._active_packet_keys: set[str] = set()
        self._initialize_metrics()

    def _initialize_metrics(self) -> None:
        """Initialize performance-related metrics (ethernet/power, packet loss, CPU)."""
        # MR ethernet status metrics
        self._mr_power_info = self.parent._create_gauge(
            MRMetricName.MR_POWER_INFO,
            "Access point power information",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.MODE,
            ],
        )

        self._mr_power_ac_connected = self.parent._create_gauge(
            MRMetricName.MR_POWER_AC_CONNECTED,
            "Access point AC power connection status (1 = connected, 0 = not connected)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._mr_power_poe_connected = self.parent._create_gauge(
            MRMetricName.MR_POWER_POE_CONNECTED,
            "Access point PoE power connection status (1 = connected, 0 = not connected)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._mr_port_poe_info = self.parent._create_gauge(
            MRMetricName.MR_PORT_POE_INFO,
            "Access point port PoE information",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.PORT_NAME,
                LabelName.STANDARD,
            ],
        )

        self._mr_port_link_negotiation_info = self.parent._create_gauge(
            MRMetricName.MR_PORT_LINK_NEGOTIATION_INFO,
            "Access point port link negotiation information",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.PORT_NAME,
                LabelName.DUPLEX,
            ],
        )

        self._mr_port_link_negotiation_speed = self.parent._create_gauge(
            MRMetricName.MR_PORT_LINK_NEGOTIATION_SPEED_MBPS,
            "Access point port link negotiation speed in Mbps",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.PORT_NAME,
            ],
        )

        self._mr_aggregation_enabled = self.parent._create_gauge(
            MRMetricName.MR_AGGREGATION_ENABLED,
            "Access point port aggregation enabled status (1 = enabled, 0 = disabled)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._mr_aggregation_speed = self.parent._create_gauge(
            MRMetricName.MR_AGGREGATION_SPEED_MBPS,
            "Access point total aggregated port speed in Mbps",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        # MR packet loss metrics (per device, 5-minute window)
        self._mr_packets_downstream_total = self.parent._create_gauge(
            MRMetricName.MR_PACKETS_DOWNSTREAM_COUNT,
            "Total downstream packets transmitted by access point (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._mr_packets_downstream_lost = self.parent._create_gauge(
            MRMetricName.MR_PACKETS_DOWNSTREAM_LOST_COUNT,
            "Downstream packets lost by access point (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._mr_packet_loss_downstream_percent = self.parent._create_gauge(
            MRMetricName.MR_PACKET_LOSS_DOWNSTREAM_PERCENT,
            "Downstream packet loss percentage for access point (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._mr_packets_upstream_total = self.parent._create_gauge(
            MRMetricName.MR_PACKETS_UPSTREAM_COUNT,
            "Total upstream packets received by access point (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._mr_packets_upstream_lost = self.parent._create_gauge(
            MRMetricName.MR_PACKETS_UPSTREAM_LOST_COUNT,
            "Upstream packets lost by access point (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._mr_packet_loss_upstream_percent = self.parent._create_gauge(
            MRMetricName.MR_PACKET_LOSS_UPSTREAM_PERCENT,
            "Upstream packet loss percentage for access point (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        # Combined packet metrics (calculated)
        self._mr_packets_total = self.parent._create_gauge(
            MRMetricName.MR_PACKETS_COUNT,
            "Total packets (upstream + downstream) for access point (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._mr_packets_lost_total = self.parent._create_gauge(
            MRMetricName.MR_PACKETS_LOST_COUNT,
            "Total packets lost (upstream + downstream) for access point (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._mr_packet_loss_total_percent = self.parent._create_gauge(
            MRMetricName.MR_PACKET_LOSS_TOTAL_PERCENT,
            "Total packet loss percentage for access point (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        # Network-level packet loss metrics (aggregated, 5-minute window)
        self._mr_network_packets_downstream_total = self.parent._create_gauge(
            MRMetricName.MR_NETWORK_PACKETS_DOWNSTREAM_COUNT,
            "Total downstream packets for network (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        self._mr_network_packets_downstream_lost = self.parent._create_gauge(
            MRMetricName.MR_NETWORK_PACKETS_DOWNSTREAM_LOST_COUNT,
            "Downstream packets lost for network (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        self._mr_network_packet_loss_downstream_percent = self.parent._create_gauge(
            MRMetricName.MR_NETWORK_PACKET_LOSS_DOWNSTREAM_PERCENT,
            "Downstream packet loss percentage for network (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        self._mr_network_packets_upstream_total = self.parent._create_gauge(
            MRMetricName.MR_NETWORK_PACKETS_UPSTREAM_COUNT,
            "Total upstream packets for network (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        self._mr_network_packets_upstream_lost = self.parent._create_gauge(
            MRMetricName.MR_NETWORK_PACKETS_UPSTREAM_LOST_COUNT,
            "Upstream packets lost for network (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        self._mr_network_packet_loss_upstream_percent = self.parent._create_gauge(
            MRMetricName.MR_NETWORK_PACKET_LOSS_UPSTREAM_PERCENT,
            "Upstream packet loss percentage for network (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        self._mr_network_packets_total = self.parent._create_gauge(
            MRMetricName.MR_NETWORK_PACKETS_COUNT,
            "Total packets (upstream + downstream) for network (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        self._mr_network_packets_lost_total = self.parent._create_gauge(
            MRMetricName.MR_NETWORK_PACKETS_LOST_COUNT,
            "Total packets lost (upstream + downstream) for network (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        self._mr_network_packet_loss_total_percent = self.parent._create_gauge(
            MRMetricName.MR_NETWORK_PACKET_LOSS_TOTAL_PERCENT,
            "Total packet loss percentage for network (5-minute window)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        # MR CPU metrics
        self._mr_cpu_load_5min = self.parent._create_gauge(
            MRMetricName.MR_CPU_LOAD_5MIN,
            "Access point 5-minute load average per core, percent (100 = one runnable task per core)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        # MR current power mode (one-hot by mode; #325)
        self._mr_power_mode = self.parent._create_gauge(
            MRMetricName.MR_POWER_MODE,
            "Access point current power mode (1 = the device's most recent power "
            "mode within the trailing 1-day window; one series per mode)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.MODE,
            ],
        )

    @log_api_call("getOrganizationWirelessDevicesEthernetStatuses")
    @with_error_handling(
        operation="Collect MR ethernet status",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def collect_ethernet_status(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect ethernet status for MR devices.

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
        if not self.parent._should_run_group(EndpointGroupName.MR_ETHERNET_STATUS):
            return
        ttl = self.parent._group_ttl_seconds(EndpointGroupName.MR_ETHERNET_STATUS)

        try:
            with LogContext(org_id=org_id):
                ethernet_statuses = await facade_for(self).call(
                    "getOrganizationWirelessDevicesEthernetStatuses",
                    self.api.wireless.getOrganizationWirelessDevicesEthernetStatuses,
                    org_id,
                    total_pages="all",
                    perPage=1000,
                )

            ethernet_data = validate_response_format(
                ethernet_statuses,
                expected_type=list,
                operation="getOrganizationWirelessDevicesEthernetStatuses",
            )

            # Fetch succeeded — record the run so the gate can stretch (#617).
            self.parent._mark_group_ran(EndpointGroupName.MR_ETHERNET_STATUS)

            logger.debug(
                "Successfully fetched MR ethernet status",
                org_id=org_id,
                device_count=len(ethernet_data) if ethernet_data else 0,
            )

            # Resolve allowed network IDs for filter enforcement on org-wide responses.
            allowed_network_ids = (
                await self.parent.inventory.get_allowed_network_ids(org_id)
                if self.parent.inventory is not None
                else None
            )
            skipped = 0

            # Process each device's ethernet status
            for device_status in ethernet_data:
                serial = device_status.get("serial", "")
                device_info = device_lookup.get(serial, {"serial": serial})

                # Get device data from API response and merge with lookup
                network_info = device_status.get("network") or {}
                device_info["networkId"] = network_info.get("id", "")
                device_info["networkName"] = network_info.get(
                    "name", device_info.get("networkId", "")
                )

                if (
                    allowed_network_ids is not None
                    and device_info["networkId"] not in allowed_network_ids
                ):
                    skipped += 1
                    continue
                device_info["name"] = device_info.get("name") or device_status.get("name", serial)
                device_info["orgId"] = org_id
                device_info["orgName"] = org_name

                # Create standard device labels
                device_labels = create_device_labels(device_info, org_id=org_id, org_name=org_name)

                # Power mode information - using P3.2 pattern
                power = device_status.get("power") or {}
                power_mode = power.get("mode")
                if power_mode:
                    power_labels = create_device_labels(
                        device_info, org_id=org_id, org_name=org_name, mode=power_mode
                    )
                    self.parent._set_metric(
                        self._mr_power_info,
                        power_labels,
                        1,
                        ttl_seconds=ttl,
                    )

                # AC power status - using P3.2 pattern
                ac_connected = (power.get("ac") or {}).get("isConnected")
                if ac_connected is not None:
                    self.parent._set_metric(
                        self._mr_power_ac_connected,
                        device_labels,
                        1 if ac_connected else 0,
                        ttl_seconds=ttl,
                    )

                # PoE power status - using P3.2 pattern
                poe_connected = (power.get("poe") or {}).get("isConnected")
                if poe_connected is not None:
                    self.parent._set_metric(
                        self._mr_power_poe_connected,
                        device_labels,
                        1 if poe_connected else 0,
                        ttl_seconds=ttl,
                    )

                # Process port information
                ports = device_status.get("ports") or []

                for port in ports:
                    port_name = port.get("name", "")

                    # PoE information
                    poe_standard = (port.get("poe") or {}).get("standard")
                    if poe_standard:
                        poe_labels = create_device_labels(
                            device_info,
                            org_id=org_id,
                            org_name=org_name,
                            port_name=port_name,
                            standard=poe_standard,
                        )
                        self.parent._set_metric(
                            self._mr_port_poe_info,
                            poe_labels,
                            1,
                            ttl_seconds=ttl,
                        )

                    # Link negotiation information
                    link_negotiation = port.get("linkNegotiation") or {}
                    duplex = link_negotiation.get("duplex")
                    if duplex:
                        link_labels = create_device_labels(
                            device_info,
                            org_id=org_id,
                            org_name=org_name,
                            port_name=port_name,
                            duplex=duplex,
                        )
                        self.parent._set_metric(
                            self._mr_port_link_negotiation_info,
                            link_labels,
                            1,
                            ttl_seconds=ttl,
                        )

                    speed = link_negotiation.get("speed")
                    if speed:
                        speed_labels = create_device_labels(
                            device_info,
                            org_id=org_id,
                            org_name=org_name,
                            port_name=port_name,
                        )
                        self.parent._set_metric(
                            self._mr_port_link_negotiation_speed,
                            speed_labels,
                            speed,
                            ttl_seconds=ttl,
                        )

                # Aggregation belongs to the access point, not to a port. Catalyst access
                # points report null for both fields.
                aggregation = device_status.get("aggregation") or {}
                if aggregation.get("enabled") is not None:
                    self.parent._set_metric(
                        self._mr_aggregation_enabled,
                        device_labels,
                        1 if aggregation["enabled"] else 0,
                        ttl_seconds=ttl,
                    )

                if aggregation.get("speed") is not None:
                    self.parent._set_metric(
                        self._mr_aggregation_speed,
                        device_labels,
                        aggregation["speed"],
                        ttl_seconds=ttl,
                    )

            if skipped:
                logger.debug(
                    "MR ethernet status: skipped rows outside network filter",
                    org_id=org_id,
                    skipped_count=skipped,
                )

        except Exception as exc:
            self.parent._track_logged_failure(exc)
            logger.exception(
                "Failed to collect ethernet status",
                org_id=org_id,
            )

    @log_api_call("getOrganizationWirelessDevicesPowerModeHistory")
    @with_error_handling(
        operation="Collect MR power mode",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def collect_power_mode(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect the current power mode for every MR device (org-wide, #325).

        Emits a one-hot gauge (``meraki_mr_power_mode`` = 1) for each AP's most
        recent power mode within the trailing 1-day window. No history series is
        produced; stale mode series expire via the per-series TTL.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table for device info.

        """
        # Scheduler gate: skip the org-wide fetch when not due (#617/#623).
        if not self.parent._should_run_group(EndpointGroupName.MR_POWER_MODE):
            return
        ttl = self.parent._group_ttl_seconds(EndpointGroupName.MR_POWER_MODE)

        with LogContext(org_id=org_id):
            raw_history = await facade_for(self).call(
                "getOrganizationWirelessDevicesPowerModeHistory",
                self.api.wireless.getOrganizationWirelessDevicesPowerModeHistory,
                org_id,
                total_pages="all",
                # Endpoint max is 20 (default 10); matches the group cost_fn (#978).
                perPage=20,
                timespan=86400,
            )
        history = validate_response_format(
            raw_history,
            expected_type=list,
            operation="getOrganizationWirelessDevicesPowerModeHistory",
        )

        # Fetch succeeded — record the run so the gate can stretch (#617).
        self.parent._mark_group_ran(EndpointGroupName.MR_POWER_MODE)

        allowed_network_ids = (
            await self.parent.inventory.get_allowed_network_ids(org_id)
            if self.parent.inventory is not None
            else None
        )
        skipped = 0

        for raw_row in history:
            row = _PowerModeRow.model_validate(raw_row)

            serial = row.serial
            if not serial:
                continue

            network = row.network or {}
            network_id = network.get("id", "")
            if allowed_network_ids is not None and network_id not in allowed_network_ids:
                skipped += 1
                continue

            # Newest event's power mode (devices with no events are skipped).
            events = [e for e in row.events or [] if e.powerMode]
            if not events:
                continue
            newest = max(events, key=lambda e: e.ts or "")
            power_mode = newest.powerMode
            if not power_mode:
                continue

            device_info = device_lookup.get(serial, {"serial": serial})
            device_info["serial"] = serial
            device_info["networkId"] = network_id
            device_info["model"] = device_info.get("model") or (row.model or "")

            mode_labels = create_device_labels(
                device_info, org_id=org_id, org_name=org_name, mode=power_mode
            )
            self.parent._set_metric(
                self._mr_power_mode,
                mode_labels,
                1.0,
                ttl_seconds=ttl,
            )

        if skipped:
            logger.debug(
                "MR power mode: skipped rows outside network filter",
                org_id=org_id,
                skipped_count=skipped,
            )

    @log_api_call("getOrganizationWirelessDevicesPacketLossByNetwork")
    @with_error_handling(
        operation="Collect MR packet loss",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def collect_packet_loss(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect packet loss metrics for MR devices.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table for device info.

        """
        # Scheduler gate: skip both packet-loss fetches when not due (#617).
        if not self.parent._should_run_group(EndpointGroupName.MR_PACKET_LOSS):
            return

        self._active_packet_keys = set()

        try:
            # Fetch network-level packet loss data. ``None`` means the fetch
            # failed; a list (even empty) means it succeeded (#629).
            network_packet_loss = await self._fetch_network_packet_loss(org_id)
            network_ok = network_packet_loss is not None

            # Resolve allowed network IDs for filter enforcement on org-wide responses.
            allowed_network_ids = (
                await self.parent.inventory.get_allowed_network_ids(org_id)
                if self.parent.inventory is not None
                else None
            )
            skipped_networks = 0

            if not network_packet_loss:
                # Empty (successful-empty) or failed fetch: nothing to process
                # here. The device-level pass still runs below, and the group is
                # marked ran iff either fetch actually succeeded (#629).
                if network_ok:
                    logger.debug(
                        "No network packet loss data available",
                        org_id=org_id,
                    )

            # Process network-level packet loss.
            # getOrganizationWirelessDevicesPacketLossByNetwork nests the network
            # under a "network" object ({"id": ..., "name": ...}); there is no
            # top-level networkId/networkName and no per-device "devices" array
            # (device rows come from the separate ...PacketLossByDevice op).
            for network_data in network_packet_loss or []:
                network = network_data.get("network") or {}
                network_id = network.get("id", "")
                network_name = network.get("name", network_id)

                if allowed_network_ids is not None and network_id not in allowed_network_ids:
                    skipped_networks += 1
                    continue

                # Create network labels
                network_labels = create_network_labels(
                    network={"id": network_id, "name": network_name},
                    org_id=org_id,
                    org_name=org_name,
                )

                # Downstream metrics
                downstream = network_data.get("downstream") or {}
                downstream_total = downstream.get("total")
                downstream_lost = downstream.get("lost")
                downstream_loss_percent = downstream.get("lossPercentage")

                self._set_packet_metric_value(
                    "_mr_network_packets_downstream_total", network_labels, downstream_total
                )
                self._set_packet_metric_value(
                    "_mr_network_packets_downstream_lost", network_labels, downstream_lost
                )
                self._set_packet_metric_value(
                    "_mr_network_packet_loss_downstream_percent",
                    network_labels,
                    downstream_loss_percent,
                )

                # Upstream metrics
                upstream = network_data.get("upstream") or {}
                upstream_total = upstream.get("total")
                upstream_lost = upstream.get("lost")
                upstream_loss_percent = upstream.get("lossPercentage")

                self._set_packet_metric_value(
                    "_mr_network_packets_upstream_total", network_labels, upstream_total
                )
                self._set_packet_metric_value(
                    "_mr_network_packets_upstream_lost", network_labels, upstream_lost
                )
                self._set_packet_metric_value(
                    "_mr_network_packet_loss_upstream_percent",
                    network_labels,
                    upstream_loss_percent,
                )

                # Combined metrics
                if downstream_total is not None and upstream_total is not None:
                    total_packets = downstream_total + upstream_total
                    total_lost = self._total_lost(downstream_lost, upstream_lost)

                    self._set_packet_metric_value(
                        "_mr_network_packets_total", network_labels, total_packets
                    )
                    self._set_packet_metric_value(
                        "_mr_network_packets_lost_total", network_labels, total_lost
                    )

                    if total_lost is not None and total_packets > 0:
                        total_loss_percent = (total_lost / total_packets) * 100
                        self._set_packet_metric_value(
                            "_mr_network_packet_loss_total_percent",
                            network_labels,
                            total_loss_percent,
                        )

            if skipped_networks:
                logger.debug(
                    "MR packet loss: skipped networks outside filter",
                    org_id=org_id,
                    skipped_count=skipped_networks,
                )

            # Device-level packet loss comes from a distinct endpoint
            # (...PacketLossByDevice); the ByNetwork response carries no per-device
            # rows. Fetch and process it separately so the meraki_mr_packets_* /
            # meraki_mr_packet_loss_* device gauges are actually populated. Runs
            # regardless of the network-level result (an empty/failed ByNetwork
            # must not suppress the ByDevice pass). Returns True on a successful
            # fetch (incl. successful-empty), False on failure.
            device_ok = await self._collect_device_packet_loss(
                org_id, org_name, device_lookup, allowed_network_ids
            )

            # Mark ran when >=1 fetch succeeded, including a successful-empty
            # response (#617/#629). Only a total failure (both fetches errored)
            # leaves the gate open so the next cycle retries.
            if network_ok or device_ok:
                self.parent._mark_group_ran(EndpointGroupName.MR_PACKET_LOSS)

            # Prune retained values for keys this run did not write (removed or
            # re-homed devices and networks) (#979). Only when both fetches
            # succeeded: a failed fetch writes none of its keys, so pruning
            # then would drop the retained values of devices still present.
            if network_ok and device_ok:
                self._prune_packet_value_cache()

        except Exception as exc:
            self.parent._track_logged_failure(exc)
            logger.exception(
                "Failed to collect packet loss metrics",
                org_id=org_id,
            )

    async def _collect_device_packet_loss(
        self,
        org_id: str,
        org_name: str,
        device_lookup: dict[str, dict[str, Any]],
        allowed_network_ids: set[str] | None,
    ) -> bool:
        """Collect per-device MR packet-loss metrics.

        Uses getOrganizationWirelessDevicesPacketLossByDevice, whose rows are
        ``{"downstream": ..., "upstream": ..., "network": {"id", "name"}, "device": {...}}``.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table for device info.
        allowed_network_ids : set[str] | None
            Allowed network IDs from the configured NetworkFilter, or None when
            no inventory/filter is available (emit all rows).

        Returns
        -------
        bool
            True when the ByDevice fetch succeeded (including a successful-empty
            response), False when the fetch failed (helper returned ``None``).

        """
        device_packet_loss = await self._fetch_device_packet_loss(org_id)
        if device_packet_loss is None:
            # Fetch failed (decorated helper returns None on error).
            return False
        if not device_packet_loss:
            # Successful-empty response: nothing to emit, but the fetch worked.
            return True

        skipped_devices = 0
        for device_data in device_packet_loss:
            network = device_data.get("network") or {}
            network_id = network.get("id", "")
            network_name = network.get("name", network_id)

            if allowed_network_ids is not None and network_id not in allowed_network_ids:
                skipped_devices += 1
                continue

            device_obj = device_data.get("device") or {}
            serial = device_obj.get("serial", "")
            device_info = device_lookup.get(serial, {"serial": serial})
            device_info["serial"] = serial
            device_info["networkId"] = network_id
            device_info["networkName"] = network_name
            device_info["name"] = device_info.get("name") or device_obj.get("name", serial)
            device_info["orgId"] = org_id
            device_info["orgName"] = org_name

            device_labels = create_device_labels(device_info, org_id=org_id, org_name=org_name)

            # Device downstream metrics
            dev_downstream = device_data.get("downstream") or {}
            dev_downstream_total = dev_downstream.get("total")
            dev_downstream_lost = dev_downstream.get("lost")
            dev_downstream_loss_percent = dev_downstream.get("lossPercentage")

            self._set_packet_metric_value(
                "_mr_packets_downstream_total", device_labels, dev_downstream_total
            )
            self._set_packet_metric_value(
                "_mr_packets_downstream_lost", device_labels, dev_downstream_lost
            )
            self._set_packet_metric_value(
                "_mr_packet_loss_downstream_percent",
                device_labels,
                dev_downstream_loss_percent,
            )

            # Device upstream metrics
            dev_upstream = device_data.get("upstream") or {}
            dev_upstream_total = dev_upstream.get("total")
            dev_upstream_lost = dev_upstream.get("lost")
            dev_upstream_loss_percent = dev_upstream.get("lossPercentage")

            self._set_packet_metric_value(
                "_mr_packets_upstream_total", device_labels, dev_upstream_total
            )
            self._set_packet_metric_value(
                "_mr_packets_upstream_lost", device_labels, dev_upstream_lost
            )
            self._set_packet_metric_value(
                "_mr_packet_loss_upstream_percent", device_labels, dev_upstream_loss_percent
            )

            # Device combined metrics
            if dev_downstream_total is not None and dev_upstream_total is not None:
                dev_total_packets = dev_downstream_total + dev_upstream_total
                dev_total_lost = self._total_lost(dev_downstream_lost, dev_upstream_lost)

                self._set_packet_metric_value("_mr_packets_total", device_labels, dev_total_packets)
                self._set_packet_metric_value(
                    "_mr_packets_lost_total", device_labels, dev_total_lost
                )

                if dev_total_lost is not None and dev_total_packets > 0:
                    dev_total_loss_percent = (dev_total_lost / dev_total_packets) * 100
                    self._set_packet_metric_value(
                        "_mr_packet_loss_total_percent",
                        device_labels,
                        dev_total_loss_percent,
                    )

        if skipped_devices:
            logger.debug(
                "MR device packet loss: skipped devices outside filter",
                org_id=org_id,
                skipped_count=skipped_devices,
            )

        return True

    @log_api_call("getOrganizationWirelessDevicesPacketLossByDevice")
    @with_error_handling(
        operation="Fetch MR device packet loss",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_device_packet_loss(self, org_id: str) -> list[dict[str, Any]] | None:
        """Fetch per-device packet loss data.

        Parameters
        ----------
        org_id : str
            Organization ID.

        Returns
        -------
        list[dict[str, Any]] | None
            Per-device packet-loss rows, or None on error.

        """
        with LogContext(org_id=org_id):
            packet_loss = await facade_for(self).call(
                "getOrganizationWirelessDevicesPacketLossByDevice",
                self.api.wireless.getOrganizationWirelessDevicesPacketLossByDevice,
                org_id,
                total_pages="all",
                timespan=300,  # 5 minutes
            )
        result: list[dict[str, Any]] = validate_response_format(
            packet_loss,
            expected_type=list,
            operation="getOrganizationWirelessDevicesPacketLossByDevice",
        )
        return result

    @log_api_call("getOrganizationWirelessDevicesPacketLossByNetwork")
    async def _fetch_network_packet_loss(self, org_id: str) -> Any:
        """Fetch network packet loss data.

        Parameters
        ----------
        org_id : str
            Organization ID.

        Returns
        -------
        Any
            Packet loss data or None if unavailable.

        """
        try:
            with LogContext(org_id=org_id):
                packet_loss = await facade_for(self).call(
                    "getOrganizationWirelessDevicesPacketLossByNetwork",
                    self.api.wireless.getOrganizationWirelessDevicesPacketLossByNetwork,
                    org_id,
                    total_pages="all",
                    timespan=300,  # 5 minutes
                )
                packet_loss = validate_response_format(
                    packet_loss,
                    expected_type=list,
                    operation="getOrganizationWirelessDevicesPacketLossByNetwork",
                )
                return packet_loss
        except Exception as exc:
            self.parent._track_logged_failure(exc)
            logger.exception(
                "Failed to fetch network packet loss",
                org_id=org_id,
            )
            return None

    @with_error_handling(
        operation="Collect MR CPU load",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def collect_cpu_load(
        self, org_id: str, org_name: str, devices: list[dict[str, Any]]
    ) -> None:
        """Collect CPU load metrics for MR devices.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        devices : list[dict[str, Any]]
            List of device data.

        """
        # Scheduler gate: skip the batched CPU-load fetch when not due (#617).
        if not self.parent._should_run_group(EndpointGroupName.MR_CPU_LOAD):
            return

        try:
            # Filter for wireless devices: MR models plus Catalyst wireless access
            # points, the same rule as DeviceCollector's wireless admission.
            mr_devices = [
                d
                for d in devices
                if (d.get("model") or "").startswith("MR") or d.get("productType") == "wireless"
            ]

            if not mr_devices:
                logger.debug("No MR devices found for CPU load collection", org_id=org_id)
                return

            # Process in batches
            batch_size = self.settings.api.batch_size

            # Track whether at least one batch fetch succeeded so we only mark
            # the group ran on real progress (#629). Total failure (every batch
            # errored) must leave the gate open for a next-cycle retry.
            any_success = False

            # Process devices in batches (API requires batch processing)
            for i in range(0, len(mr_devices), batch_size):
                batch = mr_devices[i : i + batch_size]
                try:
                    await self._process_cpu_load_batch(org_id, org_name, batch)
                    any_success = True
                except Exception as exc:
                    self.parent._track_logged_failure(exc)
                    logger.exception(
                        "Failed to process CPU load batch",
                        org_id=org_id,
                        batch_start=i,
                        batch_size=len(batch),
                    )

                # Delay between batches (except for last)
                if i + batch_size < len(mr_devices):
                    await asyncio.sleep(0.5)

            # Mark ran only when >=1 batch succeeded (#617/#629). A total failure
            # leaves the gate open so the next cycle retries.
            if any_success:
                self.parent._mark_group_ran(EndpointGroupName.MR_CPU_LOAD)

            logger.debug(
                "Completed MR CPU load collection",
                org_id=org_id,
                device_count=len(mr_devices),
            )

        except Exception as exc:
            self.parent._track_logged_failure(exc)
            logger.exception(
                "Failed to collect MR CPU load",
                org_id=org_id,
            )

    @log_api_call("getOrganizationWirelessDevicesSystemCpuLoadHistory")
    async def _process_cpu_load_batch(
        self, org_id: str, org_name: str, devices: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Process a batch of devices for CPU load metrics.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        devices : list[dict[str, Any]]
            Batch of devices to process.

        Returns
        -------
        list[dict[str, Any]]
            List of device results.

        """
        serials = [d.get("serial") for d in devices if d.get("serial")]

        if not serials:
            return []

        # Let fetch/validation failures propagate: the caller (collect_cpu_load)
        # catches per-batch so it can distinguish a successful batch from a
        # failed one and only mark the group ran on >=1 success (#629).
        with LogContext(org_id=org_id):
            cpu_data_raw = await facade_for(self).call(
                "getOrganizationWirelessDevicesSystemCpuLoadHistory",
                self.api.wireless.getOrganizationWirelessDevicesSystemCpuLoadHistory,
                org_id,
                serials=serials,
                timespan=300,  # 5 minutes
                total_pages="all",
                perPage=20,  # SDK max; batches are batch_size serials (default 20)
            )
            cpu_data = cast(
                list[dict[str, Any]],
                validate_response_format(
                    cpu_data_raw,
                    expected_type=list,
                    operation="getOrganizationWirelessDevicesSystemCpuLoadHistory",
                ),
            )

        # Process CPU data for each device
        for item in cpu_data:
            serial = item.get("serial")
            if not serial:
                continue

            # Find device info
            device = next((d for d in devices if d.get("serial") == serial), None)
            if not device:
                continue

            # Extract CPU data
            cpu_value = self._extract_cpu_data(item)
            if cpu_value is None:
                continue

            # Process device CPU data
            self._process_device_cpu_data(device, cpu_value, org_id, org_name)

        return cpu_data

    def _extract_cpu_data(
        self,
        item: dict[str, Any],
    ) -> float | None:
        """Extract the 5-minute load average per core, as a percentage.

        The API's ``cpuLoad5`` is the Linux ``sysinfo`` load average in fixed point
        with 16 fractional bits, so the load is ``cpuLoad5 / 65536``. Dividing by the
        core count keeps the gauge comparable across models (100 = one runnable task
        per core).

        Parameters
        ----------
        item : dict[str, Any]
            CPU load history row from API.

        Returns
        -------
        float | None
            Load percentage per core from the newest non-null sample, or None when
            there is no such sample or the core count is missing or zero.

        """
        row = WirelessDeviceCpuLoadHistory.model_validate(item)
        if not row.cpuCount:
            return None

        samples = [s for s in row.series or [] if s.cpuLoad5 is not None]
        if not samples:
            return None

        # ISO 8601 UTC timestamps sort lexically; a null ts sorts lowest.
        newest = max(samples, key=lambda s: s.ts or "")
        assert newest.cpuLoad5 is not None
        return newest.cpuLoad5 / 65536 / row.cpuCount * 100

    def _process_device_cpu_data(
        self,
        device: dict[str, Any],
        cpu_load: float,
        org_id: str,
        org_name: str,
    ) -> None:
        """Process and set CPU load metric for a device.

        Parameters
        ----------
        device : dict[str, Any]
            Device data.
        cpu_load : float
            CPU load percentage.
        org_id : str
            Organization ID.
        org_name : str
            Organization name.

        """
        device_labels = create_device_labels(device, org_id=org_id, org_name=org_name)

        # Set CPU load metric - using P3.2 pattern
        self.parent._set_metric(
            self._mr_cpu_load_5min,
            device_labels,
            cpu_load,
            ttl_seconds=self.parent._group_ttl_seconds(EndpointGroupName.MR_CPU_LOAD),
        )

    @staticmethod
    def _total_lost(downstream: float | None, upstream: float | None) -> float | None:
        """Add the lost packets of both directions, or None when either is unknown."""
        if downstream is None or upstream is None:
            return None
        return downstream + upstream

    def _prune_packet_value_cache(self) -> None:
        """Drop retained packet values for keys not written in this run.

        Removes in place: ``MRCollector`` holds a reference to the same dict.
        """
        stale_keys = [
            key for key in self._packet_value_cache if key not in self._active_packet_keys
        ]
        for key in stale_keys:
            del self._packet_value_cache[key]
        if stale_keys:
            logger.debug(
                "Pruned stale MR packet value cache entries",
                pruned_count=len(stale_keys),
                remaining_count=len(self._packet_value_cache),
            )

    def _set_packet_metric_value(
        self, metric_name: str, labels: dict[str, str], value: float | None
    ) -> None:
        """Set packet metric value with retention logic for total packet counters.

        For packet loss metrics, 0 is a valid value. For total packet counters,
        we retain the last known value if the API returns None or 0.

        Parameters
        ----------
        metric_name : str
            Name of the metric attribute.
        labels : dict[str, str]
            Labels to apply to the metric.
        value : float | None
            Value to set. May be None if API returned null.

        """
        # Create a cache key from metric name and sorted labels
        cache_key = f"{metric_name}:{':'.join(f'{k}={v}' for k, v in sorted(labels.items()))}"
        self._active_packet_keys.add(cache_key)

        # Determine if this is a "total" metric that should retain values
        is_total_metric = (
            "total" in metric_name and "percent" not in metric_name and "lost" not in metric_name
        )

        # For total metrics, use cached value if current value is None or 0
        if is_total_metric:
            if value is None or value == 0:
                # Use cached value if available
                if cache_key in self._packet_value_cache:
                    value = self._packet_value_cache[cache_key]
                    logger.debug(
                        "Using cached packet value",
                        metric_name=metric_name,
                        cached_value=value,
                        cache_key=cache_key,
                    )
            else:
                # Update cache with new non-zero value
                self._packet_value_cache[cache_key] = value

        # Use parent's _set_metric with P3.2 pattern for expiration tracking.
        # Packet-loss series belong to the mr_packet_loss group; give them that
        # group's per-series TTL so a stretched gate doesn't flap (#617).
        metric = getattr(self, metric_name, None)
        if metric and value is not None:
            self.parent._set_metric(
                metric,
                labels,
                value,
                ttl_seconds=self.parent._group_ttl_seconds(EndpointGroupName.MR_PACKET_LOSS),
            )
