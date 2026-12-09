"""Self-paced per-key throttles honour the collection profile and shedding."""

from __future__ import annotations

from functools import partial
from types import SimpleNamespace
from typing import Any

import pytest

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.collectors.devices.ms import MSCollector
from meraki_dashboard_exporter.collectors.devices.mv import MVCollector
from meraki_dashboard_exporter.collectors.devices.mx import MXCollector
from meraki_dashboard_exporter.collectors.devices.mx_firewall import MXFirewallCollector
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName, EndpointScheduler, OrgShape


def _settings(profile: str) -> SimpleNamespace:
    return SimpleNamespace(
        api=SimpleNamespace(rate_limit_requests_per_second=10.0, rate_limit_shared_fraction=0.5),
        monitoring=SimpleNamespace(metric_ttl_multiplier=2.0),
        collectors=SimpleNamespace(profile=profile),
        scheduler=SimpleNamespace(
            mode="adaptive",
            target_utilization=0.7,
            max_stretch_factor=4.0,
            max_interval_seconds=3600,
            resolve_interval_seconds=900,
            aimd_enabled=False,
            aimd_resolve_hysteresis=0.2,
            group_interval_overrides={},
            failure_retry_seconds=300,
        ),
    )


class _Limiter:
    def effective_rate_per_second(self) -> float:
        return 5.0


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


def _device_collector(profile: str) -> DeviceCollector:
    scheduler = EndpointScheduler(_settings(profile), _Limiter())  # type: ignore[arg-type]
    scheduler.register_groups(DeviceCollector.endpoint_groups)
    scheduler.resolve(_shape())
    collector = object.__new__(DeviceCollector)
    collector.scheduler = scheduler
    return collector


def _sub(cls: type, parent: Any, **attrs: Any) -> Any:
    sub = object.__new__(cls)
    sub.parent = parent
    sub.settings = SimpleNamespace(api=SimpleNamespace(ms_port_metrics_enabled=True))
    for name, value in attrs.items():
        setattr(sub, name, value)
    return sub


def _throttles(parent: Any) -> dict[EndpointGroupName, Any]:
    """One per-key throttle per priority-4 self-paced group, with nothing collected yet."""
    firewall = _sub(
        MXFirewallCollector,
        parent,
        _last_firewall_collection={},
        _last_security_config_collection={},
        _last_nat_config_collection={},
        _last_vlan_config_collection={},
    )
    mx = _sub(MXCollector, parent, _last_dhcp_subnets_collection={})
    ms = _sub(MSCollector, parent, _last_stp_collection=0.0)
    mv = _sub(MVCollector, parent, _last_analytics_collection={}, _last_sense_collection={})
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


@pytest.mark.parametrize(("profile", "expected"), [("standard", False), ("full", True)])
def test_priority_4_self_paced_groups_follow_the_profile(profile: str, expected: bool) -> None:
    """The standard profile (priorities 1-3) must stop the priority-4 per-key fan-outs."""
    collector = _device_collector(profile)

    for group, should_collect in _throttles(collector).items():
        assert collector._group_enabled(group) is expected, group
        assert should_collect() is expected, group


def test_shed_group_is_not_collected_by_its_per_key_throttle() -> None:
    """Over-budget shedding stops a self-paced group too."""
    collector = _device_collector("full")
    collector.scheduler._shed_groups = {EndpointGroupName.MX_SECURITY_CONFIG}
    throttles = _throttles(collector)

    assert throttles[EndpointGroupName.MX_SECURITY_CONFIG]() is False
    assert throttles[EndpointGroupName.MX_NAT_CONFIG]() is True


def test_group_enabled_fails_open_without_a_scheduler() -> None:
    """Tests and standalone collectors without a scheduler keep collecting."""
    collector = object.__new__(DeviceCollector)
    collector.scheduler = None

    assert collector._group_enabled(EndpointGroupName.MX_SECURITY_CONFIG) is True
