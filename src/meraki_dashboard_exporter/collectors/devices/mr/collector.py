"""MR collector coordinator that delegates to specialized sub-collectors."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ....core.logging import get_logger
from ....core.otel_tracing import trace_method
from ...devices.base import BaseDeviceCollector
from .catalyst import MRCatalystCollector
from .client_logs import MRClientLogsCollector
from .clients import MRClientsCollector
from .firewall import MRFirewallCollector
from .performance import MRPerformanceCollector
from .rf_profiles import MRRfProfilesCollector
from .signal_quality import MRSignalQualityCollector
from .wireless import MRWirelessCollector

if TYPE_CHECKING:
    from meraki import DashboardAPI

    from ...device import DeviceCollector

logger = get_logger(__name__)


class MRCollector(BaseDeviceCollector):
    """Coordinator for Meraki MR (Wireless AP) device collectors.

    This coordinator delegates to specialized sub-collectors:
    - MRClientsCollector: Client connection and authentication metrics
    - MRPerformanceCollector: Ethernet status, packet loss, CPU metrics
    - MRWirelessCollector: SSID status, radio configuration, usage metrics

    Pattern established in Phase 3.1 following Phase 3.2 metric expiration integration.
    """

    def __init__(self, parent: DeviceCollector) -> None:
        """Initialize MR collector coordinator.

        Parameters
        ----------
        parent : DeviceCollector
            Parent DeviceCollector instance.

        """
        super().__init__(parent)

        # Initialize sub-collectors
        self.clients = MRClientsCollector(parent)
        self.performance = MRPerformanceCollector(parent)
        self.wireless = MRWirelessCollector(parent)
        self.firewall = MRFirewallCollector(parent)
        self.rf_profiles = MRRfProfilesCollector(parent)
        self.signal_quality = MRSignalQualityCollector(parent)
        self.catalyst = MRCatalystCollector(parent)
        # Phase 4C-2 (#323/#622) — per-client wireless DATA-LOG producers (packet
        # loss + experimental signal quality). Emits OTLP log records only; owns
        # NO Prometheus metrics, so there is nothing to re-expose below.
        self.client_logs = MRClientLogsCollector(parent)

    def update_api(self, api: DashboardAPI) -> None:
        """Propagate API updates to sub-collectors."""
        super().update_api(api)
        self.clients.api = api
        self.performance.api = api
        self.wireless.api = api
        self.firewall.api = api
        self.rf_profiles.api = api
        self.signal_quality.api = api
        self.catalyst.api = api
        self.client_logs.api = api

    async def collect(self, device: dict[str, Any]) -> None:
        """Collect per-device wireless AP metrics.

        Delegates to clients sub-collector. Performance and wireless metrics
        are collected at org-level via separate methods.

        Parameters
        ----------
        device : dict[str, Any]
            Wireless device data.

        """
        # Delegate to clients sub-collector for per-device metrics
        await self.clients.collect(device)

        # Note: Performance metrics (ethernet, packet loss, CPU) and wireless
        # metrics (SSID status, radio config) are collected at org-level via
        # separate delegation methods called from the parent DeviceCollector

    @trace_method("collect.mr_wireless_clients")
    async def collect_wireless_clients(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect wireless client counts for MR devices (org-level).

        Delegates to clients sub-collector.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table for device info.

        """
        await self.clients.collect_wireless_clients(org_id, org_name, device_lookup)

    @trace_method("collect.mr_ethernet_status")
    async def collect_ethernet_status(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect ethernet status for MR devices (org-level).

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table for device info.

        """
        await self.performance.collect_ethernet_status(org_id, org_name, device_lookup)
        # Fold in the current power-mode collection (#325): both are org-wide,
        # device-indexed power/ethernet data, so reusing this call site keeps
        # the Phase 4B wiring self-contained within the subpackage (no new
        # top-level DeviceCollector call site / no device.py edit).
        await self.performance.collect_power_mode(org_id, org_name, device_lookup)

    @trace_method("collect.mr_packet_loss")
    async def collect_packet_loss(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect packet loss metrics for MR devices (org-level).

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table for device info.

        """
        await self.performance.collect_packet_loss(org_id, org_name, device_lookup)

    @trace_method("collect.mr_cpu_load")
    async def collect_cpu_load(
        self, org_id: str, org_name: str, devices: list[dict[str, Any]]
    ) -> None:
        """Collect CPU load metrics for MR devices (org-level).

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        devices : list[dict[str, Any]]
            List of device data.

        """
        await self.performance.collect_cpu_load(org_id, org_name, devices)
        # Fold in the per-AP signal-quality fan-out (#324): this is the org-wide
        # MR pass that already receives the full ``devices`` list (carrying tags
        # + networkId needed for tag-scoping and the per-network endpoint), so
        # reusing it keeps the wiring inside the subpackage (no device.py edit).
        await self.signal_quality.collect_signal_quality(org_id, org_name, devices)

    @trace_method("collect.mr_ssid_status")
    async def collect_ssid_status(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect SSID status metrics (org-level).

        Also fans out to the RF profile assignment collector (#291): both are
        AP/radio-config-level, org-wide, device-indexed data, and folding the
        new call in here (rather than a new top-level DeviceCollector call
        site) keeps the Phase 4 (#618) wiring self-contained within this
        subpackage.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table for device info.

        """
        await self.wireless.collect_ssid_status(org_id, org_name, device_lookup)
        await self.rf_profiles.collect_rf_profile_assignments(org_id, org_name)
        # Fold in the Catalyst wireless-controller association collection
        # (#326): another AP/config-level, org-wide, device-indexed dataset, so
        # reusing this call site avoids a new top-level DeviceCollector call
        # (no device.py edit), same as the RF-profile fold above.
        await self.catalyst.collect_wireless_controllers(org_id, org_name)

    @trace_method("collect.mr_ssid_usage")
    async def collect_ssid_usage(self, org_id: str, org_name: str) -> None:
        """Collect SSID usage metrics (org-level).

        Also fans out to the per-client wireless DATA-LOG producers (#323 packet
        loss + #622 signal quality). Both take only ``org_id``/``org_name`` and are
        org-wide, so reusing this existing org-level MR call site keeps the Phase
        4C-2 (#618) wiring self-contained within the subpackage (no new top-level
        DeviceCollector call site / no ``device.py`` edit). The producers emit
        nothing and skip all API calls unless the OTel data-log emitter is enabled
        for their event, so this fold is free for non-users.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.

        """
        await self.wireless.collect_ssid_usage(org_id, org_name)
        await self.client_logs.collect_client_logs(org_id, org_name)

    @trace_method("collect.mr_connection_stats")
    async def collect_connection_stats(
        self,
        org_id: str,
        org_name: str,
        networks: list[dict[str, Any]],
        device_lookup: dict[str, dict[str, Any]],
    ) -> None:
        """Collect wireless connection statistics for MR devices (network-level).

        Also fans out to the SSID firewall rule collector (#290), reusing the
        same pre-filtered ``networks`` list already passed in here (rather
        than a new top-level DeviceCollector call site) so the Phase 4 (#618)
        wiring stays self-contained within this subpackage.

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
        await self.clients.collect_connection_stats(org_id, org_name, networks, device_lookup)
        await self.firewall.collect_ssid_firewall(org_id, org_name, networks)
