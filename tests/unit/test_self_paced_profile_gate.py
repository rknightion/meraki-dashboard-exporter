"""Self-paced per-key throttles honour the collection profile and shedding."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any
from unittest.mock import MagicMock

import pytest

from meraki_dashboard_exporter.collectors.clients import ClientsCollector
from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.core.api_models import NetworkClient
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName, EndpointScheduler, OrgShape
from tests.helpers.base import BaseCollectorTest


def _shape() -> OrgShape:
    return OrgShape(
        org_id="fixture",
        network_count=60,
        wireless_network_count=50,
        switch_network_count=40,
        appliance_network_count=60,
        sensor_network_count=0,
        camera_network_count=1,
        cellular_network_count=0,
        device_count=500,
        ap_count=300,
        switch_count=100,
        appliance_count=80,
        physical_mx_count=60,
        camera_count=2,
        sensor_count=0,
        cellular_count=0,
    )


def _client_shape() -> OrgShape:
    """Compact shape that stays within budget so profile tests isolate profile gating."""
    return OrgShape(
        org_id="fixture",
        network_count=2,
        wireless_network_count=2,
        switch_network_count=0,
        appliance_network_count=0,
        sensor_network_count=0,
        camera_network_count=0,
        cellular_network_count=0,
        device_count=4,
        ap_count=2,
        switch_count=0,
        appliance_count=0,
        physical_mx_count=0,
        camera_count=0,
        sensor_count=0,
        cellular_count=0,
    )


def _attach_scheduler(
    collector: Any,
    profile: str,
    rate_limiter: MagicMock,
    *,
    shape: OrgShape | None = None,
) -> EndpointScheduler:
    """Resolve a real EndpointScheduler for the collector's groups and attach it."""
    collector.settings.collectors.profile = profile
    collector.settings.scheduler.aimd_enabled = False
    rate_limiter.effective_rate_per_second.return_value = 5.0
    scheduler = EndpointScheduler(collector.settings, rate_limiter)
    scheduler.register_groups(collector.get_endpoint_groups())
    scheduler.resolve(shape or _shape())
    collector.scheduler = scheduler
    return scheduler


def _priority_4_device_throttles(
    collector: DeviceCollector,
) -> dict[EndpointGroupName, Callable[[], bool]]:
    """Per-key throttles for every priority-4 self-paced DeviceCollector group.

    Uses the initialized production subcollector hierarchy, including
    ``DeviceCollector -> MXCollector -> MXFirewallCollector``.
    """
    firewall = collector.mx_collector.firewall_collector
    mx = collector.mx_collector
    ms = collector.ms_collector
    mv = collector.mv_collector
    return {
        EndpointGroupName.MX_FIREWALL_CONFIG: partial(
            firewall._should_collect_firewall_rules, "N_1"
        ),
        EndpointGroupName.MX_SECURITY_CONFIG: partial(
            firewall._should_collect_security_config, "N_1"
        ),
        EndpointGroupName.MX_NAT_CONFIG: partial(firewall._should_collect_nat_config, "N_1"),
        EndpointGroupName.MX_VLAN_CONFIG: partial(firewall._should_collect_vlan_config, "N_1"),
        EndpointGroupName.MX_DHCP_SUBNETS: partial(mx._should_collect_dhcp_subnets, "Q_1"),
        EndpointGroupName.MS_STP: ms._should_collect_stp_priorities,
        EndpointGroupName.MV_ANALYTICS: partial(mv._should_collect_analytics, "Q_2"),
        EndpointGroupName.MV_SENSE_CONFIG: partial(mv._should_collect_sense, "Q_2"),
    }


def _priority_3_device_throttles(
    collector: DeviceCollector,
) -> dict[EndpointGroupName, Callable[[], bool]]:
    """Per-key throttles for priority-3 DeviceCollector groups, and the port usage group gate."""
    mx = collector.mx_collector
    ms = collector.ms_collector
    return {
        EndpointGroupName.MX_PERFORMANCE: partial(mx._should_collect_performance, "Q_1"),
        EndpointGroupName.MS_PORT_USAGE: partial(
            collector._should_run_group, EndpointGroupName.MS_PORT_USAGE
        ),
        EndpointGroupName.MS_PACKET_STATS: partial(ms._should_collect_packet_stats, "Q_3"),
    }


class TestDeviceSelfPacedProfileGate(BaseCollectorTest):
    """DeviceCollector self-paced throttles honour profile and shedding via real subcollectors."""

    collector_class = DeviceCollector

    @pytest.mark.parametrize(("profile", "expected"), [("standard", False), ("full", True)])
    def test_priority_4_self_paced_groups_follow_the_profile(
        self,
        collector: DeviceCollector,
        rate_limiter: MagicMock,
        profile: str,
        expected: bool,
    ) -> None:
        """The standard profile (priorities 1-3) must stop the priority-4 per-key fan-outs."""
        _attach_scheduler(collector, profile, rate_limiter)

        for group, should_collect in _priority_4_device_throttles(collector).items():
            assert collector._group_enabled(group) is expected, group
            assert should_collect() is expected, group

    @pytest.mark.parametrize(("profile", "expected"), [("availability", False), ("standard", True)])
    def test_priority_3_self_paced_groups_follow_the_profile(
        self,
        collector: DeviceCollector,
        rate_limiter: MagicMock,
        profile: str,
        expected: bool,
    ) -> None:
        """The availability profile (priority 1 only) must stop priority-3 per-key fan-outs."""
        _attach_scheduler(collector, profile, rate_limiter)

        for group, should_collect in _priority_3_device_throttles(collector).items():
            assert collector._group_enabled(group) is expected, group
            assert should_collect() is expected, group

    def test_shed_group_is_not_collected_by_its_per_key_throttle(
        self,
        collector: DeviceCollector,
        rate_limiter: MagicMock,
    ) -> None:
        """Over-budget shedding stops a self-paced group through MXCollector delegation too."""
        scheduler = _attach_scheduler(collector, "full", rate_limiter)
        scheduler._shed_groups = {EndpointGroupName.MX_SECURITY_CONFIG}
        throttles = _priority_4_device_throttles(collector)

        assert throttles[EndpointGroupName.MX_SECURITY_CONFIG]() is False
        assert throttles[EndpointGroupName.MX_NAT_CONFIG]() is True

    def test_group_enabled_fails_open_without_a_scheduler(
        self,
        collector: DeviceCollector,
    ) -> None:
        """Standalone collectors without a scheduler keep collecting through every delegation."""
        assert collector.scheduler is None
        assert collector._group_enabled(EndpointGroupName.MX_SECURITY_CONFIG) is True
        assert (
            collector.mx_collector.firewall_collector._should_collect_security_config("N_1") is True
        )


class TestClientsSelfPacedProfileGate(BaseCollectorTest):
    """ClientsCollector self-paced fan-outs honour profile and shedding."""

    collector_class = ClientsCollector

    @pytest.fixture
    def settings(self) -> Settings:
        """Enable both client app usage and wireless signal quality."""
        settings = Settings()
        settings.clients.enabled = True
        settings.clients.signal_quality_enabled = True
        return settings

    @staticmethod
    def _wireless_client() -> NetworkClient:
        now = datetime.now(UTC)
        return NetworkClient(
            id="k000001",
            mac="00:11:22:33:44:55",
            firstSeen=now,
            lastSeen=now,
            recentDeviceConnection="Wireless",
            status="Online",
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("profile", "expected_calls"), [("standard", 0), ("full", 1)])
    async def test_client_self_paced_groups_follow_the_profile(
        self,
        collector: ClientsCollector,
        mock_api: MagicMock,
        rate_limiter: MagicMock,
        profile: str,
        expected_calls: int,
    ) -> None:
        """Under standard profile, priority-4 client self-paced fan-outs make zero API calls."""
        _attach_scheduler(collector, profile, rate_limiter, shape=_client_shape())
        mock_api.networks.getNetworkClientsApplicationUsage.return_value = []
        mock_api.wireless.getNetworkWirelessSignalQualityHistory.return_value = []
        clients = [self._wireless_client()]

        await collector._collect_application_usage("org_1", "Org", "N_1", "Net", clients)
        await collector._collect_wireless_signal_quality("org_1", "Org", "N_1", "Net", clients)

        assert mock_api.networks.getNetworkClientsApplicationUsage.call_count == expected_calls
        assert mock_api.wireless.getNetworkWirelessSignalQualityHistory.call_count == expected_calls

    @pytest.mark.asyncio
    async def test_shed_client_self_paced_group_skips_api_call(
        self,
        collector: ClientsCollector,
        mock_api: MagicMock,
        rate_limiter: MagicMock,
    ) -> None:
        """Over-budget shedding stops only the shed client fan-out."""
        scheduler = _attach_scheduler(collector, "full", rate_limiter, shape=_client_shape())
        scheduler._shed_groups = {EndpointGroupName.CLIENTS_APP_USAGE}
        mock_api.networks.getNetworkClientsApplicationUsage.return_value = []
        mock_api.wireless.getNetworkWirelessSignalQualityHistory.return_value = []
        clients = [self._wireless_client()]

        await collector._collect_application_usage("org_1", "Org", "N_1", "Net", clients)
        await collector._collect_wireless_signal_quality("org_1", "Org", "N_1", "Net", clients)

        assert mock_api.networks.getNetworkClientsApplicationUsage.call_count == 0
        assert mock_api.wireless.getNetworkWirelessSignalQualityHistory.call_count == 1
