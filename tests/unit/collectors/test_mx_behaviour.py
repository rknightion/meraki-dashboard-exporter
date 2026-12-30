"""What the exporter publishes for MX security appliances.

Operation pages are under https://developer.cisco.com/meraki/api-v1/. "Metrics page" means
docs/metrics/metrics.md. No recorded MX response exists (docs/support-matrix.md), so field shapes
come from spec/meraki-openapi.json.gz.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from prometheus_client import REGISTRY
from structlog.testing import capture_logs

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.scheduler import EndpointScheduler, OrgShape
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

UPLINK_INFO = "meraki_mx_uplink_info"
RSRP = "meraki_mx_uplink_signal_rsrp_dbm"
RSRQ = "meraki_mx_uplink_signal_rsrq_db"
BY_STATUS = "meraki_mx_uplinks_by_status"
SCORE = "meraki_mx_performance_score"
DHCP_USED = "meraki_mx_dhcp_subnet_used_ips"
DHCP_FREE = "meraki_mx_dhcp_subnet_free_ips"
LATENCY = "meraki_mx_uplink_latency_seconds"
LOSS = "meraki_mx_uplink_loss_percent"
SENT = "meraki_mx_uplink_sent_bytes"
RECEIVED = "meraki_mx_uplink_recv_bytes"
HA_ENABLED = "meraki_mx_ha_enabled"
HA_MODE = "meraki_mx_ha_mode"
HA_ROLE = "meraki_mx_ha_role"
VPN_HUBS = "meraki_mx_vpn_hubs"
VPN_SUBNETS = "meraki_mx_vpn_subnets_advertised"
VPN_MODE = "meraki_mx_vpn_site_to_site_mode"
VPN_PEERS = "meraki_mx_vpn_peers"
VPN_PEER_STATUS = "meraki_mx_vpn_peer_status"
VPN_LATENCY = "meraki_mx_vpn_stats_avg_latency_seconds"
VPN_JITTER = "meraki_mx_vpn_stats_avg_jitter_seconds"
VPN_LOSS = "meraki_mx_vpn_stats_avg_loss_percent"
VPN_MOS = "meraki_mx_vpn_stats_avg_mos"
VPN_SENT = "meraki_mx_vpn_usage_sent_bytes"
VPN_RECEIVED = "meraki_mx_vpn_usage_recv_bytes"
RULES = "meraki_mx_firewall_rules"
DEFAULT_POLICY = "meraki_mx_firewall_default_policy"
BLOCKED_CATEGORIES = "meraki_mx_content_filtering_blocked_categories"
BLOCKED_URLS = "meraki_mx_content_filtering_blocked_url_patterns"
ALLOWED_URLS = "meraki_mx_content_filtering_allowed_url_patterns"
AMP = "meraki_mx_malware_protection_enabled"
AMP_URLS = "meraki_mx_malware_allowed_urls"
AMP_FILES = "meraki_mx_malware_allowed_files"
IDS_MODE = "meraki_mx_ids_mode"
IDS_RULESET = "meraki_mx_ids_ruleset"
FORWARDING = "meraki_mx_port_forwarding_rules"
NAT = "meraki_mx_nat_rules"
VLANS = "meraki_mx_vlans"
ROUTES = "meraki_mx_static_routes"
ROUTES_ENABLED = "meraki_mx_static_routes_enabled"
EVENTS = "meraki_mx_security_events_count"
NETWORK_EVENTS = "meraki_mx_security_events_by_network_count"
ERRORS = "io_m7kni_exporter_collector_errors_total"

STATUSES_OP = "getOrganizationApplianceUplinkStatuses"
OVERVIEW_OP = "getOrganizationApplianceUplinksStatusesOverview"
SCORE_OP = "getDeviceAppliancePerformance"
DHCP_OP = "getDeviceApplianceDhcpSubnets"
HEALTH_OP = "getOrganizationDevicesUplinksLossAndLatency"
USAGE_OP = "getOrganizationApplianceUplinksUsageByNetwork"
HA_OP = "getOrganizationApplianceDevicesRedundancyByNetwork"
VPN_STATUS_OP = "getOrganizationApplianceVpnStatuses"
VPN_STATS_OP = "getOrganizationApplianceVpnStats"
VPN_CONFIG_OP = "getNetworkApplianceVpnSiteToSiteVpn"
L3_OP = "getNetworkApplianceFirewallL3FirewallRules"
L7_OP = "getNetworkApplianceFirewallL7FirewallRules"
CONTENT_OP = "getNetworkApplianceContentFiltering"
AMP_OP = "getNetworkApplianceSecurityMalware"
IDS_OP = "getNetworkApplianceSecurityIntrusion"
FORWARDING_OP = "getNetworkApplianceFirewallPortForwardingRules"
ONE_TO_ONE_OP = "getNetworkApplianceFirewallOneToOneNatRules"
ONE_TO_MANY_OP = "getNetworkApplianceFirewallOneToManyNatRules"
VLANS_OP = "getNetworkApplianceVlans"
ROUTES_OP = "getNetworkApplianceStaticRoutes"
SETTINGS_OP = "getNetworkApplianceSettings"
EVENTS_OP = "getOrganizationApplianceSecurityEvents"
FAMILIES_OF = {
    STATUSES_OP: (UPLINK_INFO,),
    OVERVIEW_OP: (BY_STATUS,),
    SCORE_OP: (SCORE,),
    DHCP_OP: (DHCP_USED, DHCP_FREE),
    HEALTH_OP: (LATENCY, LOSS),
    USAGE_OP: (SENT, RECEIVED),
    HA_OP: (HA_ENABLED, HA_MODE, HA_ROLE),
    VPN_STATUS_OP: (VPN_PEERS, VPN_PEER_STATUS),
    VPN_STATS_OP: (VPN_LATENCY, VPN_JITTER, VPN_LOSS, VPN_MOS, VPN_SENT, VPN_RECEIVED),
    VPN_CONFIG_OP: (VPN_HUBS, VPN_SUBNETS, VPN_MODE),
    CONTENT_OP: (BLOCKED_CATEGORIES, BLOCKED_URLS, ALLOWED_URLS),
    AMP_OP: (AMP, AMP_URLS, AMP_FILES),
    IDS_OP: (IDS_MODE, IDS_RULESET),
    FORWARDING_OP: (FORWARDING,),
    VLANS_OP: (VLANS,),
    ROUTES_OP: (ROUTES, ROUTES_ENABLED),
    EVENTS_OP: (EVENTS, NETWORK_EVENTS),
}
# Two operations share each of these metrics, and one label tells them apart.
SHARED = {
    L3_OP: (RULES, {"rule_type": "L3"}),
    L7_OP: (RULES, {"rule_type": "L7"}),
    ONE_TO_ONE_OP: (NAT, {"nat_type": "1:1"}),
    ONE_TO_MANY_OP: (NAT, {"nat_type": "1:many"}),
}
MX_OPERATIONS = (*FAMILIES_OF, *SHARED)
GROUPS = {
    "mx_uplink_status": (STATUSES_OP,),
    "mx_uplinks_overview": (OVERVIEW_OP,),
    "mx_uplink_health": (HEALTH_OP,),
    "mx_uplink_usage": (USAGE_OP,),
    "mx_ha": (HA_OP,),
    "mx_vpn": (VPN_STATUS_OP, VPN_STATS_OP),
    "mx_vpn_config": (VPN_CONFIG_OP,),
    "mx_security_events": (EVENTS_OP,),
}
# These keep their own clock for each appliance or network, so a failure in them is counted as
# a collector error and not as a failed group.
SELF_PACED = {
    "mx_performance": (SCORE_OP,),
    "mx_dhcp_subnets": (DHCP_OP,),
    "mx_firewall_config": (L3_OP, L7_OP),
    "mx_security_config": (CONTENT_OP, AMP_OP, IDS_OP),
    "mx_nat_config": (FORWARDING_OP, ONE_TO_ONE_OP, ONE_TO_MANY_OP),
    "mx_vlan_config": (VLANS_OP, ROUTES_OP),
    "mx_appliance_settings": (SETTINGS_OP,),
}
GROUP_OF = {op: group for group, ops in (GROUPS | SELF_PACED).items() for op in ops}
# Meraki answers 400 or 404 when the network has no licence or no routed mode for these, so neither
# is an error (devices/AGENTS.md).
OPTIONAL = {CONTENT_OP, AMP_OP, IDS_OP, VLANS_OP, ROUTES_OP}
ALL_METRICS = (*(m for metrics in FAMILIES_OF.values() for m in metrics), RULES, NAT)

APPLIANCE = "Q2XX-0000-0001"
OTHER = "Q2XX-0000-0002"
MAC = "02:00:00:00:00:01"
EXHAUSTED = {"errors": ["Reached retry limit"]}

NETWORK = {"org_id": "1", "network_id": "N_1"}
LABELS = {**NETWORK, "serial": APPLIANCE, "model": "MX68", "device_type": "MX"}


def device(
    serial: str = APPLIANCE,
    model: str = "MX68",
    product: str = "appliance",
    network: str = "N_1",
    mac: str = MAC,
) -> dict[str, Any]:
    """Build one getOrganizationDevices row."""
    return {
        "serial": serial,
        "model": model,
        "productType": product,
        "networkId": network,
        "name": "Appliance",
        "mac": mac,
        "tags": [],
    }


def uplinks(
    *links: dict[str, Any],
    serial: str = APPLIANCE,
    network: str = "N_1",
    role: str = "primary",
) -> dict[str, Any]:
    """Build one getOrganizationApplianceUplinkStatuses row."""
    return {
        "networkId": network,
        "serial": serial,
        "model": "MX68",
        "lastReportedAt": "2026-01-01T00:00:00Z",
        "highAvailability": {"enabled": role == "spare", "role": role},
        "uplinks": list(links) or [{"interface": "wan1", "status": "active", "ip": "192.0.2.1"}],
    }


def sample(
    loss: float | None = 5.3, latency: float | None = 194.9, ts: str = "18:46:13"
) -> dict[str, Any]:
    """Build one loss and latency sample, from the operation's example."""
    return {"ts": f"2026-01-31T{ts}Z", "lossPercent": loss, "latencyMs": latency}


def health(
    *samples: dict[str, Any],
    serial: str = APPLIANCE,
    network: str = "N_1",
    uplink: str = "wan1",
    ip: str = "192.0.2.53",
) -> dict[str, Any]:
    """Build one getOrganizationDevicesUplinksLossAndLatency row."""
    return {
        "networkId": network,
        "serial": serial,
        "uplink": uplink,
        "ip": ip,
        "timeSeries": list(samples),
    }


def usage(*links: dict[str, Any], network: str = "N_1") -> dict[str, Any]:
    """Build one getOrganizationApplianceUplinksUsageByNetwork row."""
    return {
        "networkId": network,
        "name": "Main Office",
        "byUplink": list(links)
        or [{"serial": APPLIANCE, "interface": "wan1", "sent": 200, "received": 400}],
    }


def redundancy(
    *serials: str,
    network: str = "N_1",
    enabled: bool = True,
    mode: str = "active-passive",
) -> dict[str, Any]:
    """Build one getOrganizationApplianceDevicesRedundancyByNetwork row."""
    return {
        "networkId": network,
        "name": "Main Office",
        "enabled": enabled,
        "mode": mode,
        "designations": [
            {"serial": serial, "priority": index}
            for index, serial in enumerate(serials or (APPLIANCE,), 1)
        ],
    }


def peer(network: str = "N_9", reachability: str = "reachable") -> dict[str, Any]:
    """Build one Meraki VPN peer."""
    return {
        "networkId": network,
        "networkName": "New York Office",
        "reachability": reachability,
        "priority": 1,
    }


def third_party(address: str = "198.51.100.1", reachability: str = "reachable") -> dict[str, Any]:
    """Build one third-party VPN peer."""
    return {"name": "Tokyo Office", "publicIp": address, "reachability": reachability}


def vpn_status(
    meraki: list[dict[str, Any]] | None = None,
    others: list[dict[str, Any]] | None = None,
    network: str = "N_1",
) -> dict[str, Any]:
    """Build one getOrganizationApplianceVpnStatuses row."""
    return {
        "networkId": network,
        "networkName": "San Francisco Office",
        "deviceSerial": APPLIANCE,
        "deviceStatus": "online",
        "uplinks": [{"interface": "wan1", "publicIp": "192.0.2.1"}],
        "vpnMode": "hub",
        "exportedSubnets": [{"subnet": "192.0.2.0/24", "name": "sales"}],
        "merakiVpnPeers": [peer()] if meraki is None else meraki,
        "thirdPartyVpnPeers": [third_party()] if others is None else others,
    }


def summaries(field: str, *averages: float | None) -> list[dict[str, Any]]:
    """Build one summary for each pair of uplinks."""
    return [
        {"senderUplink": "wan1", "receiverUplink": f"wan{index}", field: average}
        for index, average in enumerate(averages, 1)
    ]


def peer_stats(network: str = "N_9", **changes: Any) -> dict[str, Any]:
    """Build one peer of getOrganizationApplianceVpnStats, from the operation's example."""
    return {
        "networkId": network,
        "networkName": "San Francisco Office",
        "usageSummary": {"receivedInKilobytes": 100, "sentInKilobytes": 200},
        "latencySummaries": summaries("avgLatencyMs", 15),
        "lossPercentageSummaries": summaries("avgLossPercentage", 0.5),
        "jitterSummaries": summaries("avgJitter", 2),
        "mosSummaries": summaries("avgMos", 4.1),
        **changes,
    }


def vpn_stats(*peers: dict[str, Any], network: str = "N_1") -> dict[str, Any]:
    """Build one getOrganizationApplianceVpnStats row."""
    return {
        "networkId": network,
        "networkName": "Main Office",
        "merakiVpnPeers": list(peers) or [peer_stats()],
    }


def l3_rule(comment: str = "Web", policy: str = "allow") -> dict[str, Any]:
    """Build one L3 firewall rule."""
    return {
        "comment": comment,
        "policy": policy,
        "protocol": "any",
        "srcPort": "Any",
        "srcCidr": "Any",
        "destPort": "Any",
        "destCidr": "Any",
        "syslogEnabled": False,
    }


def default_rule(policy: str = "allow") -> dict[str, Any]:
    """Build the default rule that Meraki appends to the L3 list."""
    return l3_rule("Default rule", policy)


def route(enabled: bool = True) -> dict[str, Any]:
    """Build one static route."""
    return {
        "id": "00000000-0000-0000-0000-000000000001",
        "ipVersion": 4,
        "networkId": "N_1",
        "enabled": enabled,
        "name": "My route",
        "subnet": "192.0.2.0/24",
        "gatewayIp": "192.0.2.5",
    }


def alert(**changes: Any) -> dict[str, Any]:
    """Build one IDS event, from the operation's example."""
    return {
        "ts": "2026-02-11T00:00:00.090210Z",
        "eventType": "IDS Alert",
        "deviceMac": MAC,
        "clientMac": "02:00:00:00:00:99",
        "srcIp": "192.0.2.4:34195",
        "destIp": "198.51.100.40:80",
        "protocol": "tcp/ip",
        "priority": "2",
        "classification": "4",
        "blocked": True,
        "message": "SERVER-WEBAPP access attempt",
        "signature": "1:21516:9",
        "ruleId": "meraki:intrusion/snort/GID/1/SID/26267",
        **changes,
    }


def file_scan() -> dict[str, Any]:
    """Build one malware event, which the document shows without a deviceMac."""
    return {
        "ts": "2026-02-11T00:00:00.090210Z",
        "eventType": "File Scanned",
        "clientMac": "02:00:00:00:00:98",
        "srcIp": "192.0.2.4",
        "destIp": "198.51.100.48",
        "protocol": "http",
        "disposition": "Malicious",
        "action": "Blocked",
    }


def intrusion(mode: str = "prevention", ruleset: str = "balanced") -> dict[str, Any]:
    """Build the intrusion settings."""
    return {"mode": mode, "idsRulesets": ruleset, "protectedNetworks": {"useDefault": True}}


def site_vpn(mode: str = "spoke", hubs: int = 1, subnets: tuple[bool, ...] = (True,)) -> dict:
    """Build the site-to-site VPN settings."""
    return {
        "mode": mode,
        "hubs": [{"hubId": f"N_{index}", "useDefaultRoute": False} for index in range(hubs)],
        "subnets": [
            {"localSubnet": f"192.0.{index}.0/24", "useVpn": used}
            for index, used in enumerate(subnets)
        ],
    }


def serve(
    dashboard: FakeDashboard,
    devices: list[dict[str, Any]] | None = None,
    networks: tuple[str, ...] = ("N_1",),
) -> None:
    """Serve one organisation whose MX operations each describe the first appliance."""
    devices = [device()] if devices is None else devices
    kinds = sorted({item["productType"] for item in devices})
    dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
    dashboard.reply(
        "getOrganizationNetworks",
        [{"id": n, "name": f"Site {n}", "productTypes": kinds, "tags": []} for n in networks],
    )
    dashboard.reply("getOrganizationDevices", devices)
    dashboard.reply(
        "getOrganizationDevicesAvailabilities",
        [
            {"serial": d["serial"], "status": "online", "network": {"id": d["networkId"]}}
            for d in devices
        ],
    )
    dashboard.reply("getOrganizationDevicesSystemMemoryUsageHistoryByInterval", {"items": []})
    # The device collector asks every organisation for these, with or without switches.
    dashboard.reply("getOrganizationSwitchPortsOverview", {"counts": {"total": 0}})
    dashboard.reply("getOrganizationSummarySwitchPowerHistory", [])
    dashboard.reply(STATUSES_OP, [uplinks()])
    counts = {"active": 5, "ready": 4, "failed": 3, "connecting": 2, "notConnected": 1}
    dashboard.reply(OVERVIEW_OP, {"counts": {"byStatus": counts}})
    dashboard.reply(SCORE_OP, {"perfScore": 10.5})
    dashboard.reply(
        DHCP_OP, [{"subnet": "192.0.2.0/24", "vlanId": 100, "usedCount": 2, "freeCount": 251}]
    )
    dashboard.reply(HEALTH_OP, [health(sample())])
    dashboard.reply(USAGE_OP, [usage()])
    dashboard.reply(HA_OP, [redundancy()])
    dashboard.reply(VPN_STATUS_OP, [vpn_status()])
    dashboard.reply(VPN_STATS_OP, [vpn_stats()])
    dashboard.reply(VPN_CONFIG_OP, site_vpn())
    dashboard.reply(L3_OP, {"rules": [l3_rule(), default_rule()]})
    dashboard.reply(
        L7_OP, {"rules": [{"policy": "deny", "type": "host", "value": "example.com"}] * 3}
    )
    dashboard.reply(
        CONTENT_OP,
        {
            "allowedUrlPatterns": ["a.example", "b.example", "c.example"],
            "blockedUrlPatterns": ["d.example", "e.example"],
            "blockedUrlCategories": [{"id": "meraki:contentFiltering/category/1", "name": "x"}],
            "urlCategoryListSize": "topSites",
        },
    )
    dashboard.reply(
        AMP_OP,
        {
            "mode": "enabled",
            "allowedUrls": [{"url": "a.example", "comment": ""}] * 2,
            "allowedFiles": [{"sha256": "00", "comment": ""}] * 3,
        },
    )
    dashboard.reply(IDS_OP, intrusion())
    dashboard.reply(FORWARDING_OP, {"rules": [{"lanIp": "192.0.2.1", "name": "x"}] * 2})
    dashboard.reply(ONE_TO_ONE_OP, {"rules": [{"name": "x", "publicIp": "192.0.2.3"}] * 3})
    dashboard.reply(
        ONE_TO_MANY_OP, {"rules": [{"publicIp": "192.0.2.3", "portRules": [{"name": "x"}]}]}
    )
    dashboard.reply(SETTINGS_OP, {"deploymentMode": "routed"})
    dashboard.reply(VLANS_OP, [{"id": "1", "name": "a"}, {"id": "2", "name": "b"}])
    dashboard.reply(ROUTES_OP, [route(), route(), route(enabled=False)])
    dashboard.reply(EVENTS_OP, [alert(), file_scan()])


def error_count(published: PublishedMetrics) -> float:
    """Sum the collector error counter."""
    return sum(published.series(ERRORS).values())


def present(published: PublishedMetrics, operation: str) -> set[bool]:
    """Say for each metric of an operation whether it has a series."""
    if operation in SHARED:
        metric, labels = SHARED[operation]
        return {published.value(metric, **labels) is not None}
    return {bool(published.series(metric)) for metric in FAMILIES_OF[operation]}


class Clock:
    """Moves both clocks forward without waiting."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the clocks."""
        self.ahead = 0.0
        wall, steady = time.time, time.monotonic
        monkeypatch.setattr(time, "time", lambda: wall() + self.ahead)
        monkeypatch.setattr(time, "monotonic", lambda: steady() + self.ahead)


class MXBehaviour(CollectorBehaviourTest):
    """Runs the real device collector."""

    collector_class = DeviceCollector

    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> Clock:
        """Provide a clock the test can move."""
        return Clock(monkeypatch)

    @pytest.fixture
    def collect_later(self, collector, inventory, clock):
        """Collect again after every group's interval."""

        async def run() -> None:
            clock.ahead += 100_000
            await inventory.invalidate()
            await collector.collect()

        return run


class TestUplinkStatuses(MXBehaviour):
    """getOrganizationApplianceUplinkStatuses."""

    async def test_one_uplink(self, collector, dashboard, published) -> None:
        """The metrics page gives the labels."""
        serve(dashboard)

        await collector.collect()

        assert published.series(UPLINK_INFO) == {
            frozenset({**LABELS, "interface": "wan1", "status": "active"}.items()): 1
        }
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize("status", ["active", "connecting", "failed", "not connected", "ready"])
    async def test_status_is_the_api_value(self, collector, dashboard, published, status) -> None:
        """The document lists five statuses."""
        serve(dashboard)
        dashboard.reply(STATUSES_OP, [uplinks({"interface": "wan2", "status": status})])

        await collector.collect()

        assert published.value(UPLINK_INFO, interface="wan2", status=status) == 1

    async def test_all_pages_and_uplinks(self, collector, dashboard, published) -> None:
        """The operation pages."""
        serve(dashboard, [device(), device(OTHER)])
        links = [{"interface": name, "status": "ready"} for name in ("wan1", "wan2", "cellular")]
        dashboard.reply(STATUSES_OP, pages=[[uplinks(*links)], [uplinks(serial=OTHER)]])

        await collector.collect()

        found = {(dict(k)["serial"], dict(k)["interface"]) for k in published.series(UPLINK_INFO)}
        assert found == {
            (APPLIANCE, "wan1"),
            (APPLIANCE, "wan2"),
            (APPLIANCE, "cellular"),
            (OTHER, "wan1"),
        }

    async def test_changed_status_has_one_series(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """An uplink has one status."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(STATUSES_OP, [uplinks({"interface": "wan1", "status": "failed"})])

        await collect_later()

        assert published.value(UPLINK_INFO, interface="wan1") == 1
        assert published.value(UPLINK_INFO, interface="wan1", status="failed") == 1

    @pytest.mark.parametrize(
        ("signal", "rsrp", "rsrq"),
        [
            ({"rsrp": "-120", "rsrq": "-13"}, -120, -13),
            ({"rsrp": -95.5, "rsrq": None}, -95.5, None),
            ({"rsrp": "", "rsrq": "n/a"}, None, None),
            ({"rsrp": "nan", "rsrq": True}, None, None),
            (None, None, None),
        ],
    )
    async def test_cellular_signal(
        self, collector, dashboard, published, signal: Any, rsrp: Any, rsrq: Any
    ) -> None:
        """The MG document gives signalStat as text; the MX one does not list it.

        Current behaviour, unconfirmed.
        """
        serve(dashboard)
        link = {"interface": "cellular", "status": "ready", "signalStat": signal}
        dashboard.reply(STATUSES_OP, [uplinks(link)])

        await collector.collect()

        assert published.value(RSRP, **LABELS, interface="cellular") == rsrp
        assert published.value(RSRQ, **LABELS, interface="cellular") == rsrq
        assert published.value(UPLINK_INFO, interface="cellular") == 1

    async def test_overview(self, collector, dashboard, published) -> None:
        """The document names five counts."""
        serve(dashboard)

        await collector.collect()

        found = {dict(k)["status"]: v for k, v in published.series(BY_STATUS).items()}
        assert found == {
            "active": 5,
            "ready": 4,
            "failed": 3,
            "connecting": 2,
            "notConnected": 1,
        }

    async def test_overview_without_a_status(self, collector, dashboard, published) -> None:
        """A status that Meraki leaves out reads 0. Current behaviour, unconfirmed."""
        serve(dashboard)
        dashboard.reply(OVERVIEW_OP, {"counts": {"byStatus": {"active": 5}}})

        await collector.collect()

        found = {dict(k)["status"]: v for k, v in published.series(BY_STATUS).items()}
        assert found == dict.fromkeys(found, 0) | {"active": 5}
        assert len(found) == 5

    async def test_appliance_the_inventory_does_not_list_yet(
        self, collector, dashboard, published
    ) -> None:
        """The rows name the network. Current behaviour, unconfirmed."""
        serve(dashboard)
        dashboard.reply(STATUSES_OP, [uplinks(serial=OTHER)])
        dashboard.reply(HEALTH_OP, [health(sample(), serial=OTHER)])
        link = {"serial": OTHER, "interface": "wan1", "sent": 1, "received": 2}
        dashboard.reply(USAGE_OP, [usage(link)])

        await collector.collect()

        for metric in (UPLINK_INFO, LOSS, LATENCY, SENT, RECEIVED):
            assert published.value(metric, serial=OTHER, network_id="N_1") is not None, metric

    async def test_fields_the_document_does_not_name(self, collector, dashboard, published) -> None:
        """A new API field does not cost the readings beside it."""
        serve(dashboard)
        rows = {
            STATUSES_OP: uplinks(),
            HEALTH_OP: health({**sample(), "added": 1}),
            USAGE_OP: usage(),
            HA_OP: redundancy(),
            VPN_STATUS_OP: vpn_status([{**peer(), "added": 1}]),
            VPN_STATS_OP: vpn_stats({**peer_stats(), "added": 1}),
            EVENTS_OP: alert(),
        }
        for operation, row in rows.items():
            dashboard.reply(operation, [{**row, "added": {"nested": True}}])

        await collector.collect()

        for operation in rows:
            assert present(published, operation) == {True}, operation


class TestApplianceDetail(MXBehaviour):
    """getDeviceAppliancePerformance and getDeviceApplianceDhcpSubnets."""

    async def test_performance_score(self, collector, dashboard, published) -> None:
        """The shortest window the operation takes is 1800 seconds."""
        serve(dashboard)

        await collector.collect()

        assert published.series(SCORE) == {frozenset(LABELS.items()): 10.5}
        (request,) = dashboard.sent(SCORE_OP)
        assert float(request.query["timespan"]) >= 1800

    @pytest.mark.parametrize(
        ("body", "status"), [(None, 204), ({}, 200), ({"perfScore": None}, 200)]
    )
    async def test_no_score_is_not_an_error(
        self, collector, dashboard, published, body: Any, status: int
    ) -> None:
        """The document: a 204 means that no data is available."""
        serve(dashboard)
        dashboard.reply(SCORE_OP, body, status=status)

        await collector.collect()

        assert published.series(SCORE) == {}
        assert published.series(ERRORS) == {}

    async def test_spare_is_not_asked_for_its_score(
        self, collector, dashboard, collect_later
    ) -> None:
        """Only primary appliances support the operation.

        The first pass has not read the roles yet, so it can ask once.
        """
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(STATUSES_OP, [uplinks(), uplinks(serial=OTHER, role="spare")])
        await collector.collect()

        await collect_later()

        asked = [r.path["serial"] for r in dashboard.sent(SCORE_OP)]
        assert (asked.count(APPLIANCE), asked.count(OTHER)) == (2, 1)
        assert [r.path["serial"] for r in dashboard.sent(DHCP_OP)].count(OTHER) == 2

        dashboard.reply(STATUSES_OP, [uplinks(role="spare"), uplinks(serial=OTHER)])
        await collect_later()
        await collect_later()
        asked = [r.path["serial"] for r in dashboard.sent(SCORE_OP)]
        assert (asked.count(APPLIANCE), asked.count(OTHER)) == (3, 2)

    @pytest.mark.parametrize("model", ["Z3", "Z4C", "vMX-M"])
    async def test_other_appliances_have_no_score(self, collector, dashboard, model: str) -> None:
        """Teleworker gateways and virtual appliances are not asked for a score or DHCP."""
        serve(dashboard, [device(), device(OTHER, model=model)])

        await collector.collect()

        for operation in (SCORE_OP, DHCP_OP):
            assert {r.path["serial"] for r in dashboard.sent(operation)} == {APPLIANCE}, operation

    async def test_dhcp_subnets(self, collector, dashboard, published) -> None:
        """A missing count is not 0."""
        serve(dashboard)
        dashboard.reply(
            DHCP_OP,
            [
                {"subnet": "192.0.2.0/24", "vlanId": 100, "usedCount": 2, "freeCount": 251},
                {"subnet": "198.51.100.0/24", "vlanId": 200, "usedCount": 0},
            ],
        )

        await collector.collect()

        first = frozenset({**LABELS, "subnet": "192.0.2.0/24", "vlan": "100"}.items())
        second = frozenset({**LABELS, "subnet": "198.51.100.0/24", "vlan": "200"}.items())
        assert published.series(DHCP_USED) == {first: 2, second: 0}
        assert published.series(DHCP_FREE) == {first: 251}

    async def test_no_dhcp(self, collector, dashboard, published) -> None:
        """An appliance that serves no DHCP answers with an empty list."""
        serve(dashboard)
        dashboard.reply(DHCP_OP, [])

        await collector.collect()

        assert published.series(DHCP_USED) == {}
        assert published.series(ERRORS) == {}


class TestUplinkHealth(MXBehaviour):
    """getOrganizationDevicesUplinksLossAndLatency."""

    async def test_units_and_labels(self, collector, dashboard, published) -> None:
        """Latency comes in milliseconds and is published in seconds."""
        serve(dashboard)

        await collector.collect()

        keyed = frozenset({**LABELS, "interface": "wan1"}.items())
        assert published.series(LATENCY) == {keyed: pytest.approx(0.1949)}
        assert published.series(LOSS) == {keyed: 5.3}

    async def test_latest_sample_counts(self, collector, dashboard, published) -> None:
        """The metrics page: latest sample."""
        serve(dashboard)
        series = [sample(90, 900, "18:40:00"), sample(1, 10, "18:46:00")]
        dashboard.reply(HEALTH_OP, [health(*series)])

        await collector.collect()

        assert published.value(LOSS) == 1
        assert published.value(LATENCY) == 0.01

    async def test_worst_destination_counts(self, collector, dashboard, published) -> None:
        """The metrics page: worst case across monitored destinations."""
        serve(dashboard)
        dashboard.reply(
            HEALTH_OP,
            [
                health(sample(1, 50), ip="192.0.2.53"),
                health(sample(9, 10), ip="192.0.2.54"),
                health(sample(3, 30), ip="192.0.2.55"),
                health(sample(0, 5), uplink="wan2"),
            ],
        )

        await collector.collect()

        assert published.value(LOSS, interface="wan1") == 9
        assert published.value(LATENCY, interface="wan1") == 0.05
        assert published.value(LOSS, interface="wan2") == 0
        assert published.value(LATENCY, interface="wan2") == 0.005

    async def test_total_loss_has_no_latency(self, collector, dashboard, published) -> None:
        """A sample without a latency is not a latency of 0."""
        serve(dashboard)
        dashboard.reply(HEALTH_OP, [health(sample(100, None))])

        await collector.collect()

        assert published.value(LOSS) == 100
        assert published.series(LATENCY) == {}

    async def test_no_samples(self, collector, dashboard, published) -> None:
        """An uplink without samples publishes nothing and costs the others nothing."""
        serve(dashboard)
        dashboard.reply(HEALTH_OP, [health(), health(sample(), uplink="wan2")])

        await collector.collect()

        assert {dict(key)["interface"] for key in published.series(LOSS)} == {"wan2"}
        assert published.series(ERRORS) == {}


class TestUplinkUsage(MXBehaviour):
    """getOrganizationApplianceUplinksUsageByNetwork."""

    async def test_bytes(self, collector, dashboard, published) -> None:
        """The counts are bytes; the metrics page says the last 5 minutes."""
        serve(dashboard)

        await collector.collect()

        keyed = frozenset({**LABELS, "interface": "wan1"}.items())
        assert published.series(SENT) == {keyed: 200}
        assert published.series(RECEIVED) == {keyed: 400}
        (request,) = dashboard.sent(USAGE_OP)
        assert float(request.query["timespan"]) == 300

    async def test_missing_count_is_not_zero(self, collector, dashboard, published) -> None:
        """A null count is no reading; a 0 is one."""
        serve(dashboard)
        dashboard.reply(
            USAGE_OP,
            [
                usage(
                    {"serial": APPLIANCE, "interface": "wan1", "sent": None, "received": 0},
                    {"serial": APPLIANCE, "interface": "wan2", "sent": 7, "received": 8},
                )
            ],
        )

        await collector.collect()

        assert published.value(SENT, interface="wan1") is None
        assert published.value(RECEIVED, interface="wan1") == 0
        assert published.value(SENT, interface="wan2") == 7


class TestHighAvailability(MXBehaviour):
    """getOrganizationApplianceDevicesRedundancyByNetwork."""

    async def test_pair(self, collector, dashboard, published) -> None:
        """Priority 1 is the primary and 2 the spare."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(HA_OP, [redundancy(APPLIANCE, OTHER)])

        await collector.collect()

        assert published.series(HA_ENABLED) == {frozenset(NETWORK.items()): 1}
        assert published.series(HA_MODE) == {
            frozenset({**NETWORK, "mode": "active-passive"}.items()): 1
        }
        assert published.series(HA_ROLE) == {
            frozenset({**NETWORK, "serial": APPLIANCE}.items()): 1,
            frozenset({**NETWORK, "serial": OTHER}.items()): 2,
        }

    async def test_disabled(self, collector, dashboard, published) -> None:
        """A single appliance has HA disabled."""
        serve(dashboard)
        dashboard.reply(HA_OP, [redundancy(enabled=False, mode="disabled")])

        await collector.collect()

        assert published.value(HA_ENABLED) == 0
        assert published.value(HA_MODE, mode="disabled") == 1

    async def test_unreported_state(self, collector, dashboard, published) -> None:
        """A row without the enabled flag or the mode does not say that HA is off."""
        serve(dashboard)
        row = redundancy()
        del row["enabled"], row["mode"]
        dashboard.reply(HA_OP, [row])

        await collector.collect()

        assert published.series(HA_ENABLED) == {}
        assert published.series(HA_MODE) == {}
        assert published.value(HA_ROLE, serial=APPLIANCE) == 1

    async def test_designation_without_a_priority(self, collector, dashboard, published) -> None:
        """An unranked appliance has no role."""
        serve(dashboard)
        row = redundancy(APPLIANCE, OTHER)
        row["designations"][1]["priority"] = None
        dashboard.reply(HA_OP, [row])

        await collector.collect()

        assert {dict(key)["serial"] for key in published.series(HA_ROLE)} == {APPLIANCE}

    async def test_changed_mode_has_one_series(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """A network has one mode."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(HA_OP, [redundancy(mode="active-active")])

        await collect_later()

        assert published.value(HA_MODE) == 1
        assert published.value(HA_MODE, mode="active-active") == 1

    async def test_all_pages(self, collector, dashboard, published) -> None:
        """The operation pages."""
        serve(dashboard, networks=("N_1", "N_2"))
        dashboard.reply(HA_OP, pages=[[redundancy()], [redundancy(network="N_2")]])

        await collector.collect()

        assert {dict(key)["network_id"] for key in published.series(HA_ENABLED)} == {"N_1", "N_2"}

    async def test_page_size(self, collector, dashboard) -> None:
        """The operation requests the maximum page size."""
        serve(dashboard)

        await collector.collect()

        (request,) = dashboard.sent(HA_OP)
        assert request.query.get("perPage") == "1000"


class TestVpnStatus(MXBehaviour):
    """getOrganizationApplianceVpnStatuses."""

    async def test_peers(self, collector, dashboard, published) -> None:
        """Both kinds of peer count; a third party has no network id, so its address stands in."""
        serve(dashboard)
        dashboard.reply(
            VPN_STATUS_OP,
            [
                vpn_status(
                    [peer(), peer("N_8", "unreachable")],
                    [third_party(), third_party("198.51.100.2", "unreachable")],
                )
            ],
        )

        await collector.collect()

        assert published.series(VPN_PEERS) == {frozenset(NETWORK.items()): 4}
        found = {
            dict(k)["peer_network_id"]: v for k, v in published.series(VPN_PEER_STATUS).items()
        }
        assert found == {"N_9": 1, "N_8": 0, "198.51.100.1": 1, "198.51.100.2": 0}
        kinds = {
            dict(k)["peer_network_id"]: dict(k)["peer_type"]
            for k in published.series(VPN_PEER_STATUS)
        }
        assert kinds["N_9"] == kinds["N_8"] != kinds["198.51.100.1"] == kinds["198.51.100.2"]

    async def test_no_peers(self, collector, dashboard, published) -> None:
        """A network without peers has 0."""
        serve(dashboard)
        dashboard.reply(VPN_STATUS_OP, [vpn_status([], [])])

        await collector.collect()

        assert published.value(VPN_PEERS, **NETWORK) == 0
        assert published.series(VPN_PEER_STATUS) == {}

    async def test_third_party_without_an_address(self, collector, dashboard, published) -> None:
        """A peer without its key field is still counted. Current behaviour, unconfirmed."""
        serve(dashboard)
        nameless = third_party()
        del nameless["publicIp"]
        dashboard.reply(VPN_STATUS_OP, [vpn_status([], [nameless])])

        await collector.collect()

        assert published.value(VPN_PEER_STATUS, peer_network_id="unknown") == 1

    async def test_unreported_reachability(self, collector, dashboard, published) -> None:
        """No reachability is not unreachable."""
        serve(dashboard)
        unknown = peer("N_8")
        del unknown["reachability"]
        dashboard.reply(VPN_STATUS_OP, [vpn_status([peer(), unknown], [])])

        await collector.collect()

        assert published.value(VPN_PEER_STATUS, peer_network_id="N_8") is None
        assert published.value(VPN_PEER_STATUS, peer_network_id="N_9") == 1

    async def test_all_pages(self, collector, dashboard, published) -> None:
        """Both VPN operations page."""
        serve(dashboard, networks=("N_1", "N_2"))
        dashboard.reply(VPN_STATUS_OP, pages=[[vpn_status()], [vpn_status(network="N_2")]])
        dashboard.reply(VPN_STATS_OP, pages=[[vpn_stats()], [vpn_stats(network="N_2")]])

        await collector.collect()

        for metric in (VPN_PEERS, VPN_LATENCY):
            assert {dict(k)["network_id"] for k in published.series(metric)} == {"N_1", "N_2"}


class TestVpnStats(MXBehaviour):
    """getOrganizationApplianceVpnStats."""

    async def test_units(self, collector, dashboard, published) -> None:
        """Usage is in kilobytes of 1024 bytes (docs/upgrading.md) and latency in milliseconds."""
        serve(dashboard)

        await collector.collect()

        keyed = frozenset({**NETWORK, "peer_network_id": "N_9"}.items())
        assert published.series(VPN_SENT) == {keyed: 200 * 1024}
        assert published.series(VPN_RECEIVED) == {keyed: 100 * 1024}
        assert published.series(VPN_LATENCY) == {keyed: 0.015}
        assert published.series(VPN_LOSS) == {keyed: 0.5}
        assert published.series(VPN_MOS) == {keyed: 4.1}

    async def test_jitter(self, collector, dashboard, published) -> None:
        """The document gives no unit for jitter, so milliseconds is current behaviour, unconfirmed."""
        serve(dashboard)

        await collector.collect()

        assert published.value(VPN_JITTER, peer_network_id="N_9") == 0.002

    async def test_window(self, collector, dashboard) -> None:
        """The API document: usageSummary comes from 20-minute aggregates and may be 0 below."""
        serve(dashboard)

        await collector.collect()

        (request,) = dashboard.sent(VPN_STATS_OP)
        assert float(request.query["timespan"]) == 1200

    async def test_mean_over_uplink_pairs(self, collector, dashboard, published) -> None:
        """The metrics page: averaged across all sender and receiver uplinks."""
        serve(dashboard)
        stats = peer_stats(
            latencySummaries=summaries("avgLatencyMs", 10, 30, None),
            lossPercentageSummaries=summaries("avgLossPercentage", 1, None, 2),
            jitterSummaries=summaries("avgJitter", 2, 6),
            mosSummaries=summaries("avgMos", 3, 4),
        )
        dashboard.reply(VPN_STATS_OP, [vpn_stats(stats)])

        await collector.collect()

        assert published.value(VPN_LATENCY) == 0.02
        assert published.value(VPN_LOSS) == 1.5
        assert published.value(VPN_JITTER) == 0.004
        assert published.value(VPN_MOS) == 3.5

    async def test_empty_summaries(self, collector, dashboard, published) -> None:
        """A peer without readings has no averages, and usage without a figure is absent."""
        serve(dashboard)
        empty = peer_stats(
            latencySummaries=[],
            lossPercentageSummaries=[],
            jitterSummaries=[],
            mosSummaries=[],
            usageSummary={"receivedInKilobytes": 5},
        )
        dashboard.reply(VPN_STATS_OP, [vpn_stats(empty, peer_stats("N_8"))])

        await collector.collect()

        for metric in (VPN_LATENCY, VPN_LOSS, VPN_JITTER, VPN_MOS, VPN_SENT):
            peers = {dict(k)["peer_network_id"] for k in published.series(metric)}
            assert peers == {"N_8"}, metric
        assert published.value(VPN_RECEIVED, peer_network_id="N_9") == 5 * 1024

    async def test_peer_without_usage(self, collector, dashboard, published) -> None:
        """A null usage summary costs neither the peer's averages nor the next peer."""
        serve(dashboard)
        dashboard.reply(VPN_STATS_OP, [vpn_stats(peer_stats(usageSummary=None), peer_stats("N_8"))])

        await collector.collect()

        assert {dict(k)["peer_network_id"] for k in published.series(VPN_SENT)} == {"N_8"}
        assert {dict(k)["peer_network_id"] for k in published.series(VPN_MOS)} == {"N_8", "N_9"}


class TestVpnConfig(MXBehaviour):
    """getNetworkApplianceVpnSiteToSiteVpn."""

    async def test_spoke(self, collector, dashboard, published) -> None:
        """Only the subnets in the VPN are advertised."""
        serve(dashboard)
        dashboard.reply(VPN_CONFIG_OP, site_vpn("spoke", 2, (True, False, True, True)))

        await collector.collect()

        assert published.series(VPN_HUBS) == {frozenset(NETWORK.items()): 2}
        assert published.series(VPN_SUBNETS) == {frozenset(NETWORK.items()): 3}

    @pytest.mark.parametrize("mode", ["none", "spoke", "hub"])
    async def test_one_mode_is_active(self, collector, dashboard, published, mode: str) -> None:
        """The metrics page: one-hot, 1 is the active mode."""
        serve(dashboard)
        dashboard.reply(VPN_CONFIG_OP, site_vpn(mode))

        await collector.collect()

        active = {dict(k)["mode"] for k, v in published.series(VPN_MODE).items() if v == 1}
        assert active == {mode}

    async def test_changed_mode(self, collector, dashboard, published, collect_later) -> None:
        """Only the present mode is 1."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(VPN_CONFIG_OP, site_vpn("hub", 0))

        await collect_later()

        active = {dict(k)["mode"] for k, v in published.series(VPN_MODE).items() if v == 1}
        assert active == {"hub"}
        assert published.value(VPN_HUBS) == 0


class TestFirewallRules(MXBehaviour):
    """getNetworkApplianceFirewallL3FirewallRules and L7."""

    async def test_counts_leave_out_the_default(self, collector, dashboard, published) -> None:
        """The metrics page: excludes default rule."""
        serve(dashboard)

        await collector.collect()

        assert published.value(RULES, **NETWORK, rule_type="L3") == 1
        assert published.value(RULES, **NETWORK, rule_type="L7") == 3

    @pytest.mark.parametrize(("policy", "value"), [("allow", 1), ("deny", 0)])
    async def test_default_policy(
        self, collector, dashboard, published, policy: str, value: int
    ) -> None:
        """The metrics page: 1=allow, 0=deny."""
        serve(dashboard)
        dashboard.reply(L3_OP, {"rules": [l3_rule(), default_rule(policy)]})

        await collector.collect()

        assert published.series(DEFAULT_POLICY) == {frozenset(NETWORK.items()): value}

    async def test_list_without_the_default(self, collector, dashboard, published) -> None:
        """The document says the list leaves the default out, and then its policy is unknown."""
        serve(dashboard)
        dashboard.reply(L3_OP, {"rules": [l3_rule(), l3_rule("Block", "deny")]})

        await collector.collect()

        assert published.value(RULES, rule_type="L3") == 2
        assert published.series(DEFAULT_POLICY) == {}

    async def test_no_rules(self, collector, dashboard, published) -> None:
        """No user rules is 0."""
        serve(dashboard)
        dashboard.reply(L3_OP, {"rules": [default_rule()]})
        dashboard.reply(L7_OP, {"rules": []})

        await collector.collect()

        assert published.value(RULES, rule_type="L3") == 0
        assert published.value(RULES, rule_type="L7") == 0


class TestSecurityConfig(MXBehaviour):
    """Content filtering, malware and intrusion settings."""

    async def test_counts(self, collector, dashboard, published) -> None:
        """Each list has its own count."""
        serve(dashboard)

        await collector.collect()

        keyed = frozenset(NETWORK.items())
        assert published.series(ALLOWED_URLS) == {keyed: 3}
        assert published.series(BLOCKED_URLS) == {keyed: 2}
        assert published.series(BLOCKED_CATEGORIES) == {keyed: 1}
        assert published.series(AMP) == {keyed: 1}
        assert published.series(AMP_URLS) == {keyed: 2}
        assert published.series(AMP_FILES) == {keyed: 3}

    async def test_malware_disabled(self, collector, dashboard, published) -> None:
        """Mode is enabled or disabled."""
        serve(dashboard)
        dashboard.reply(AMP_OP, {"mode": "disabled", "allowedUrls": [], "allowedFiles": []})

        await collector.collect()

        assert published.value(AMP) == 0
        assert published.value(AMP_URLS) == 0
        assert published.value(AMP_FILES) == 0

    async def test_unreported_malware_mode(self, collector, dashboard, published) -> None:
        """A missing mode does not say that the protection is off."""
        serve(dashboard)
        dashboard.reply(AMP_OP, {"allowedUrls": [], "allowedFiles": []})

        await collector.collect()

        assert published.series(AMP) == {}
        assert published.value(AMP_URLS) == 0

    @pytest.mark.parametrize("mode", ["detection", "disabled", "prevention"])
    async def test_intrusion_mode(self, collector, dashboard, published, mode: str) -> None:
        """The document lists three modes; the metric is one-hot."""
        serve(dashboard)
        dashboard.reply(IDS_OP, intrusion(mode))

        await collector.collect()

        active = {dict(k)["mode"] for k, v in published.series(IDS_MODE).items() if v == 1}
        assert active == {mode}
        assert published.series(IDS_RULESET) == {
            frozenset({**NETWORK, "ruleset": "balanced"}.items()): 1
        }

    async def test_changed_intrusion_settings(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """Only the present mode and ruleset are 1."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(IDS_OP, intrusion("detection", "security"))

        await collect_later()

        modes = {dict(k)["mode"] for k, v in published.series(IDS_MODE).items() if v == 1}
        rulesets = {dict(k)["ruleset"] for k, v in published.series(IDS_RULESET).items() if v == 1}
        assert modes == {"detection"}
        assert rulesets == {"security"}


class TestNatAndRouting(MXBehaviour):
    """Port forwarding, NAT, VLANs and static routes."""

    async def test_counts(self, collector, dashboard, published) -> None:
        """Each rule list has its own count."""
        serve(dashboard)

        await collector.collect()

        keyed = frozenset(NETWORK.items())
        assert published.series(FORWARDING) == {keyed: 2}
        assert published.value(NAT, **NETWORK, nat_type="1:1") == 3
        assert published.value(NAT, **NETWORK, nat_type="1:many") == 1
        assert published.series(VLANS) == {keyed: 2}
        assert published.series(ROUTES) == {keyed: 3}
        assert published.series(ROUTES_ENABLED) == {keyed: 2}

    async def test_empty_lists(self, collector, dashboard, published) -> None:
        """An empty list is a count of 0."""
        serve(dashboard)
        for operation in (FORWARDING_OP, ONE_TO_ONE_OP, ONE_TO_MANY_OP):
            dashboard.reply(operation, {"rules": []})
        dashboard.reply(VLANS_OP, [])
        dashboard.reply(ROUTES_OP, [])

        await collector.collect()

        assert set(published.series(NAT).values()) == {0}
        for metric in (FORWARDING, VLANS, ROUTES, ROUTES_ENABLED):
            assert published.value(metric, **NETWORK) == 0, metric

    async def test_passthrough_network(self, collector, dashboard, published) -> None:
        """Meraki answers 400 for VLANs and routes outside routed mode (devices/AGENTS.md)."""
        serve(dashboard)
        dashboard.reply(SETTINGS_OP, {"deploymentMode": "passthrough"})

        await collector.collect()

        assert dashboard.sent(VLANS_OP) == []
        assert dashboard.sent(ROUTES_OP) == []
        # Malware settings are missing only on a passthrough vMX.
        assert published.value(AMP) == 1
        assert published.value(IDS_MODE, mode="prevention") == 1

    async def test_passthrough_vmx(self, collector, dashboard, published) -> None:
        """A passthrough vMX answers 400 for malware settings (devices/AGENTS.md)."""
        serve(dashboard, [device(model="VMX-M")])
        dashboard.reply(SETTINGS_OP, {"deploymentMode": "passthrough"})

        await collector.collect()

        assert dashboard.sent(AMP_OP) == []
        assert published.value(BLOCKED_CATEGORIES) == 1
        assert published.value(IDS_MODE, mode="prevention") == 1


class TestDeploymentMode(MXBehaviour):
    """getNetworkApplianceSettings decides whether VLANs and routes are asked for."""

    async def test_mode_is_read_once_a_day(self, collector, dashboard, inventory, clock) -> None:
        """The mx_appliance_settings floor is 24 hours; the VLANs are read more often."""
        serve(dashboard)
        for clock.ahead in (0, 2000, 4000):
            await inventory.invalidate()
            await collector.collect()

        assert len(dashboard.sent(SETTINGS_OP)) == 1
        assert len(dashboard.sent(VLANS_OP)) == 3

    async def test_unreadable_mode_still_reads_the_routes(
        self, collector, dashboard, published, inventory, clock
    ) -> None:
        """Without a mode the VLANs are tried, and the mode is asked for again next time."""
        serve(dashboard)
        dashboard.reply(SETTINGS_OP, EXHAUSTED)
        for clock.ahead in (0, 2000):
            await inventory.invalidate()
            await collector.collect()

        assert published.value(VLANS) == 2
        assert published.value(ROUTES) == 3
        assert len(dashboard.sent(SETTINGS_OP)) == 2

    async def test_failure_text_is_not_logged(
        self, collector, dashboard, force_debug_log_capture
    ) -> None:
        """An error can carry request detail, so the collector logs only its type."""
        serve(dashboard)
        dashboard.reply(SETTINGS_OP, {"errors": ["private detail"]}, status=400)

        with capture_logs() as logs:
            await collector.collect()

        (line,) = [e for e in logs if e["event"].startswith("Appliance settings unavailable")]
        assert "private detail" not in repr(line)

    async def test_failed_refresh_keeps_the_known_mode(
        self, collector, dashboard, collect_later
    ) -> None:
        """A network known to be passthrough is not asked for VLANs after one failed read."""
        serve(dashboard)
        dashboard.reply(SETTINGS_OP, {"deploymentMode": "passthrough"})
        await collector.collect()
        dashboard.reply(SETTINGS_OP, EXHAUSTED)

        await collect_later()

        assert len(dashboard.sent(SETTINGS_OP)) == 2
        assert dashboard.sent(VLANS_OP) == []


class TestSecurityEvents(MXBehaviour):
    """getOrganizationApplianceSecurityEvents."""

    async def test_counts(self, collector, dashboard, published) -> None:
        """Events count by type for the organisation, and by appliance network."""
        serve(dashboard)
        events = [alert(), alert(), alert(blocked=False), alert(priority="1"), file_scan()]
        dashboard.reply(EVENTS_OP, pages=[events[:3], events[3:]])

        await collector.collect()

        found = {dict(k)["event_type"]: v for k, v in published.series(EVENTS).items()}
        assert found == {"IDS Alert": 4, "File Scanned": 1}
        known = {**NETWORK, "event_type": "IDS Alert"}
        assert published.value(NETWORK_EVENTS, **known, blocked="true", priority="2") == 2
        assert published.value(NETWORK_EVENTS, **known, blocked="false", priority="2") == 1
        assert published.value(NETWORK_EVENTS, **known, blocked="true", priority="1") == 1
        # The scanned file names no appliance, so it counts for the organisation alone.
        assert sum(published.series(NETWORK_EVENTS).values()) == 4

    async def test_window_and_page_size(self, collector, dashboard) -> None:
        """One window is one 300 second interval, in the largest page the operation takes."""
        serve(dashboard)

        await collector.collect()

        (request,) = dashboard.sent(EVENTS_OP)
        assert float(request.query["timespan"]) == 300
        assert request.query["perPage"] == "1000"

    async def test_unreported_fields(self, collector, dashboard, published) -> None:
        """The document gives no schema for a row, so odd values must not lose the count.

        Current behaviour, unconfirmed.
        """
        serve(dashboard)
        bare = alert(deviceMac=MAC.upper(), blocked=None, priority=None)
        odd = alert(blocked="maybe", priority=3)
        dashboard.reply(EVENTS_OP, [bare, odd, {"deviceMac": MAC}])

        await collector.collect()

        found = {dict(k)["event_type"]: v for k, v in published.series(EVENTS).items()}
        assert found == {"IDS Alert": 2, "unknown": 1}
        known = {**NETWORK, "event_type": "IDS Alert", "blocked": "unknown"}
        assert published.value(NETWORK_EVENTS, **known, priority="unknown") == 1
        assert published.value(NETWORK_EVENTS, **known, priority="3") == 1

    async def test_only_the_missing_type_reads_zero(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """A type that a window no longer has drops to 0 beside the ones that stay (#992)."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(EVENTS_OP, [file_scan(), file_scan()])

        await collect_later()

        found = {dict(k)["event_type"]: v for k, v in published.series(EVENTS).items()}
        assert found == {"IDS Alert": 0, "File Scanned": 2}
        assert set(published.series(NETWORK_EVENTS).values()) == {0}

    async def test_quiet_window_reads_zero(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """A window without events does not repeat the last count."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(EVENTS_OP, [])

        await collect_later()

        assert set(published.series(EVENTS).values()) == {0}
        assert set(published.series(NETWORK_EVENTS).values()) == {0}

    async def test_devices_cannot_be_read(
        self, collector, dashboard, published, inventory, monkeypatch, clock
    ) -> None:
        """Without the device list the events still count, and no network reads 0 (#992)."""
        serve(dashboard)
        await collector.collect()
        before = published.series(NETWORK_EVENTS)
        events = collector.mx_collector.firewall_collector
        get_devices = inventory.get_devices

        async def fail(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("no devices")

        monkeypatch.setattr(inventory, "get_devices", fail)
        dashboard.reply(EVENTS_OP, [alert(eventType="New", deviceMac=MAC)])
        clock.ahead = 1000
        await events.collect_org_security_events("1", "Org")

        assert published.series(NETWORK_EVENTS) == before
        found = {dict(k)["event_type"]: v for k, v in published.series(EVENTS).items()}
        assert found == {"IDS Alert": 1, "File Scanned": 1, "New": 1}

        monkeypatch.setattr(inventory, "get_devices", get_devices)
        dashboard.reply(EVENTS_OP, [])
        clock.ahead = 2000
        await events.collect_org_security_events("1", "Org")

        assert set(published.series(EVENTS).values()) == {0}
        assert set(published.series(NETWORK_EVENTS).values()) == {0}


class TestNetworkFilter(MXBehaviour):
    """MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS, docs/config.md."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude network N_2 and every network tagged retired."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", '["N_2"]')
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_TAGS", '["retired"]')
        return Settings()

    async def test_excluded_network_publishes_nothing(
        self, collector, dashboard, published
    ) -> None:
        """Org-wide answers include excluded networks, so their rows are dropped."""
        other_mac = "02:00:00:00:00:02"
        serve(
            dashboard,
            [device(), device(OTHER, network="N_2", mac=other_mac)],
            networks=("N_1", "N_2"),
        )
        link = {"serial": OTHER, "interface": "wan1", "sent": 1, "received": 1}
        rows = {
            STATUSES_OP: [uplinks(), uplinks(serial=OTHER, network="N_2")],
            HEALTH_OP: [health(sample()), health(sample(), serial=OTHER, network="N_2")],
            USAGE_OP: [usage(), usage(link, network="N_2")],
            HA_OP: [redundancy(), redundancy(OTHER, network="N_2")],
            VPN_STATUS_OP: [vpn_status(), vpn_status(network="N_2")],
            VPN_STATS_OP: [vpn_stats(), vpn_stats(network="N_2")],
            EVENTS_OP: [alert(), alert(deviceMac=other_mac)],
        }
        for operation, body in rows.items():
            dashboard.reply(operation, body)

        await collector.collect()

        for metric in ALL_METRICS:
            if metric in {EVENTS, BY_STATUS}:
                continue
            networks = {dict(key)["network_id"] for key in published.series(metric)}
            assert networks == {"N_1"}, metric
        for operation in set(MX_OPERATIONS) - set(rows) - {OVERVIEW_OP, SCORE_OP, DHCP_OP}:
            asked = {r.path["networkId"] for r in dashboard.sent(operation)}
            assert asked == {"N_1"}, operation

    async def test_newly_excluded_network_reads_no_zero(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """A network that gets an excluded tag has no closing 0 for its events."""
        other = device(OTHER, network="N_3", mac="02:00:00:00:00:03")
        serve(dashboard, [device(), other], networks=("N_1", "N_3"))
        await collector.collect()
        before = published.series(NETWORK_EVENTS)
        rows = [("N_1", ["retired"]), ("N_3", [])]
        dashboard.reply(
            "getOrganizationNetworks",
            [{"id": n, "name": n, "productTypes": ["appliance"], "tags": t} for n, t in rows],
        )
        dashboard.reply(EVENTS_OP, [])

        await collect_later()

        assert len(dashboard.sent(EVENTS_OP)) == 2
        assert before
        assert published.series(NETWORK_EVENTS) == before


class TestFailures(MXBehaviour):
    """Each operation fails on its own."""

    @pytest.mark.parametrize("operation", MX_OPERATIONS)
    @pytest.mark.parametrize(
        ("body", "status"),
        [(EXHAUSTED, 200), ({"errors": ["Bad request"]}, 400), ({"errors": ["Boom"]}, 500)],
        ids=["exhausted-retries", "400", "500"],
    )
    async def test_failure_is_counted(
        self, collector, dashboard, published, operation: str, body: Any, status: int
    ) -> None:
        """The metrics page: collector errors are counted; no answer is not a zero."""
        serve(dashboard)
        dashboard.reply(operation, body, status=status)

        await collector.collect()

        assert present(published, operation) == {False}
        for other in MX_OPERATIONS:
            if GROUP_OF[other] != GROUP_OF[operation]:
                assert present(published, other) == {True}, other
        assert error_count(published) == (0 if status == 400 and operation in OPTIONAL else 1)

    @pytest.mark.parametrize(
        ("operation", "group"),
        [(op, group) for group, ops in SELF_PACED.items() if len(ops) > 1 for op in ops],
    )
    async def test_failed_setting_does_not_stop_the_others(
        self, collector, dashboard, published, operation: str, group: str
    ) -> None:
        """Each setting has its own operation, so one that fails costs only its own series."""
        serve(dashboard)
        dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        for other in SELF_PACED[group]:
            assert present(published, other) == {other != operation}, other

    async def test_vpn_requests_fail_apart(self, collector, dashboard, published) -> None:
        """The two VPN requests share a group and not a failure."""
        serve(dashboard)
        dashboard.reply(VPN_STATUS_OP, EXHAUSTED)

        await collector.collect()

        assert present(published, VPN_STATUS_OP) == {False}
        assert present(published, VPN_STATS_OP) == {True}

    @pytest.mark.parametrize("operation", MX_OPERATIONS)
    async def test_unavailable_endpoint_is_not_a_failure(
        self, collector, dashboard, published, operation: str
    ) -> None:
        """docs/upgrading.md: a 402 or 404 publishes nothing and adds nothing to the counter."""
        serve(dashboard)
        dashboard.reply(operation, {"errors": ["Not found"]}, status=404)

        await collector.collect()

        assert present(published, operation) == {False}
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize("operation", MX_OPERATIONS)
    async def test_failure_after_success_writes_no_zero(
        self, collector, dashboard, published, collect_later, operation: str
    ) -> None:
        """A later failure leaves the last values to expire."""
        serve(dashboard)
        await collector.collect()
        before = {metric: published.series(metric) for metric in ALL_METRICS}
        dashboard.reply(operation, EXHAUSTED)

        await collect_later()

        assert {metric: published.series(metric) for metric in ALL_METRICS} == before
        assert error_count(published) == 1

    @pytest.mark.parametrize(
        "operation", [*SHARED, *sorted(OPTIONAL), FORWARDING_OP, VPN_CONFIG_OP]
    )
    async def test_one_network_does_not_stop_the_others(
        self, collector, dashboard, published, operation: str
    ) -> None:
        """The settings are read network by network."""
        serve(dashboard, [device(), device(OTHER, network="N_2")], networks=("N_1", "N_2"))
        dashboard.reply(operation, EXHAUSTED, networkId="N_1")

        await collector.collect()

        metric, labels = SHARED.get(operation) or (FAMILIES_OF[operation][0], {})
        networks = {
            dict(key)["network_id"]
            for key in published.series(metric)
            if labels.items() <= dict(key).items()
        }
        assert networks == {"N_2"}

    async def test_organisations_keep_their_own_series(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """One organisation's answer never removes another's series."""
        serve(dashboard)
        dashboard.reply(
            "getOrganizations", [{"id": "1", "name": "Org"}, {"id": "2", "name": "Other"}]
        )
        other_mac = "02:00:00:00:00:02"
        second = {
            "getOrganizationNetworks": [
                {"id": "N_2", "name": "b", "productTypes": ["appliance"], "tags": []}
            ],
            "getOrganizationDevices": [device(OTHER, network="N_2", mac=other_mac)],
            STATUSES_OP: [uplinks(serial=OTHER, network="N_2")],
            HEALTH_OP: [health(sample(), serial=OTHER, network="N_2")],
            USAGE_OP: [
                usage(
                    {"serial": OTHER, "interface": "wan1", "sent": 1, "received": 1}, network="N_2"
                )
            ],
            HA_OP: [redundancy(OTHER, network="N_2")],
            VPN_STATUS_OP: [vpn_status(network="N_2")],
            VPN_STATS_OP: [vpn_stats(network="N_2")],
            EVENTS_OP: [alert(deviceMac=other_mac)],
        }
        for operation, body in second.items():
            dashboard.reply(operation, body, organizationId="2")
        await collector.collect()

        await collect_later()

        for metric in ALL_METRICS:
            assert {dict(key)["org_id"] for key in published.series(metric)} == {"1", "2"}, metric
            if metric not in {BY_STATUS, EVENTS}:
                owners = {
                    (dict(k)["org_id"], dict(k)["network_id"]) for k in published.series(metric)
                }
                assert owners == {("1", "N_1"), ("2", "N_2")}, metric
        assert published.value(EVENTS, org_id="1", event_type="IDS Alert") == 1
        assert published.value(EVENTS, org_id="2", event_type="IDS Alert") == 1


class TestSchedule(MXBehaviour):
    """docs/observability/scheduler.md."""

    @pytest.fixture
    def expiration(self, settings: Settings) -> MetricExpirationManager:
        """Track series lifetimes."""
        return MetricExpirationManager(settings)

    @pytest.fixture
    def scheduler(self, settings: Settings, rate_limiter: Any) -> EndpointScheduler:
        """Schedule a small organisation."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(DeviceCollector.endpoint_groups)
        sizes = dict.fromkeys(OrgShape.__dataclass_fields__, 1)
        scheduler.resolve(OrgShape(**{**sizes, "org_id": "1"}))
        return scheduler

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, scheduler, expiration
    ) -> DeviceCollector:
        """Build the collector with the real scheduler, as the manager does."""
        return DeviceCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
            expiration_manager=expiration,
        )

    SUCCEEDED = "meraki_exporter_scheduler_group_success_timestamp_seconds"

    async def test_groups_wait_for_their_interval(
        self, collector, dashboard, inventory, clock
    ) -> None:
        """Nothing is asked again before its interval, and an appliance added later is asked."""
        serve(dashboard)
        await collector.collect()
        for group in GROUPS:
            assert PublishedMetrics(REGISTRY).value(self.SUCCEEDED, group=group), group
        clock.ahead = 1
        await inventory.invalidate()
        serve(dashboard, [device(), device(OTHER, network="N_2")], networks=("N_1", "N_2"))

        await collector.collect()

        for operation in (*MX_OPERATIONS, SETTINGS_OP):
            asked = [tuple(request.path.values()) for request in dashboard.sent(operation)]
            assert len(asked) == len(set(asked)), operation
            assert len(asked) == (1 if GROUP_OF[operation] in GROUPS else 2), operation

    async def test_groups_run_again_after_their_interval(
        self, collector, dashboard, collect_later
    ) -> None:
        """Every operation is due again a day later."""
        serve(dashboard)
        await collector.collect()

        await collect_later()

        for operation in (*MX_OPERATIONS, SETTINGS_OP):
            assert len(dashboard.sent(operation)) == 2, operation

    async def test_first_networks_do_not_fall_due_together(
        self, collector, dashboard, inventory, clock
    ) -> None:
        """The settings of a large estate are spread over the 900 second interval (#1258)."""
        networks = tuple(f"N_{index}" for index in range(20))
        devices = [
            device(f"Q2XX-0000-{index:04}", network=network)
            for index, network in enumerate(networks)
        ]
        serve(dashboard, devices, networks)
        await collector.collect()
        await inventory.invalidate()
        clock.ahead = 450

        await collector.collect()

        for operation in (L3_OP, CONTENT_OP, FORWARDING_OP, VLANS_OP):
            assert 20 < len(dashboard.sent(operation)) < 40, operation

    @pytest.mark.parametrize(
        ("operation", "again"),
        [
            (SCORE_OP, False),
            (VLANS_OP, False),
            (DHCP_OP, True),
            (L3_OP, True),
            (CONTENT_OP, True),
            (FORWARDING_OP, True),
        ],
    )
    async def test_failed_request_is_tried_again(
        self, collector, dashboard, inventory, clock, operation: str, again: bool
    ) -> None:
        """The score and the VLANs always fail for some appliances, so they wait (devices/AGENTS.md)."""
        serve(dashboard)
        dashboard.reply(operation, EXHAUSTED)
        await collector.collect()
        await inventory.invalidate()
        clock.ahead = 1

        await collector.collect()

        assert len(dashboard.sent(operation)) == 1 + again

    @pytest.mark.parametrize("group", GROUPS)
    async def test_failed_group_is_counted(self, collector, dashboard, group: str) -> None:
        """meraki_exporter_scheduler_group_failures_total names the group that failed."""
        serve(dashboard)
        for operation in GROUPS[group]:
            dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = exporter.series("meraki_exporter_scheduler_group_failures_total")
        assert {dict(key)["group"] for key in failures} == {group}
        assert exporter.value(self.SUCCEEDED, group=group) is None

    async def test_one_network_is_enough_for_a_success(self, collector, dashboard) -> None:
        """docs/observability/scheduler.md: at least one fetch succeeded."""
        serve(dashboard, [device(), device(OTHER, network="N_2")], networks=("N_1", "N_2"))
        dashboard.reply(VPN_CONFIG_OP, EXHAUSTED, networkId="N_1")

        await collector.collect()

        assert PublishedMetrics(REGISTRY).value(self.SUCCEEDED, group="mx_vpn_config")

    async def test_no_vpn_settings_is_an_answer(self, collector, dashboard) -> None:
        """A 404 from every network leaves nothing to ask for, which is not a failed group."""
        serve(dashboard)
        dashboard.reply(VPN_CONFIG_OP, {"errors": ["Not found"]}, status=404)

        await collector.collect()

        assert PublishedMetrics(REGISTRY).value(self.SUCCEEDED, group="mx_vpn_config")

    async def test_self_paced_groups_record_their_success(self, collector, dashboard) -> None:
        """The metrics page: time of the last successful endpoint-group fetch, for every group."""
        serve(dashboard)

        await collector.collect()

        for group in SELF_PACED:
            assert PublishedMetrics(REGISTRY).value(self.SUCCEEDED, group=group), group

    @pytest.mark.parametrize("group", SELF_PACED)
    async def test_failed_self_paced_group_has_not_succeeded(
        self, collector, dashboard, group: str
    ) -> None:
        """No request of the group was answered."""
        serve(dashboard)
        for operation in SELF_PACED[group]:
            dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        assert exporter.value(self.SUCCEEDED, group=group) is None
        for other in {*SELF_PACED} - {group}:
            assert exporter.value(self.SUCCEEDED, group=other), other

    async def test_one_setting_is_enough_for_a_success(self, collector, dashboard) -> None:
        """docs/observability/scheduler.md: at least one fetch succeeded."""
        serve(dashboard)
        for operations in SELF_PACED.values():
            for operation in operations[1:]:
                dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        for group in SELF_PACED:
            assert PublishedMetrics(REGISTRY).value(self.SUCCEEDED, group=group), group

    async def test_empty_answers_are_a_success(self, collector, dashboard, published) -> None:
        """An organisation-wide answer without rows is not a failed group."""
        serve(dashboard)
        operations = [
            op for ops in GROUPS.values() for op in ops if op not in {OVERVIEW_OP, VPN_CONFIG_OP}
        ]
        for operation in operations:
            dashboard.reply(operation, [])

        await collector.collect()

        for operation in operations:
            assert present(published, operation) == {False}, operation
            succeeded = PublishedMetrics(REGISTRY).value(self.SUCCEEDED, group=GROUP_OF[operation])
            assert succeeded, operation
        assert published.series(ERRORS) == {}

    async def test_standard_profile_leaves_the_settings_out(
        self, collector, dashboard, settings, scheduler
    ) -> None:
        """MERAKI_EXPORTER_COLLECTORS__PROFILE: standard stops before the priority 4 groups."""
        settings.collectors.profile = "standard"
        sizes = dict.fromkeys(OrgShape.__dataclass_fields__, 1)
        scheduler.resolve(OrgShape(**{**sizes, "org_id": "1"}))
        serve(dashboard)

        await collector.collect()

        asked = {op for op in (*MX_OPERATIONS, SETTINGS_OP) if dashboard.sent(op)}
        assert asked == {
            STATUSES_OP,
            HEALTH_OP,
            USAGE_OP,
            SCORE_OP,
            HA_OP,
            VPN_STATUS_OP,
            VPN_STATS_OP,
            EVENTS_OP,
        }

    async def test_no_appliances_no_requests(self, collector, dashboard) -> None:
        """An organisation without appliances costs no MX calls."""
        serve(dashboard, [device("Q2XX-0000-0004", "MT14", "sensor")])

        await collector.collect()

        for operation in (*MX_OPERATIONS, SETTINGS_OP):
            assert dashboard.sent(operation) == [], operation

    async def test_other_networks_are_not_asked_for_a_vpn(self, collector, dashboard) -> None:
        """Only an appliance network has site-to-site VPN settings."""
        serve(dashboard, networks=("N_1", "N_2"))
        rows = [("N_1", "appliance"), ("N_2", "switch")]
        dashboard.reply(
            "getOrganizationNetworks",
            [{"id": n, "name": n, "productTypes": [kind], "tags": []} for n, kind in rows],
        )

        await collector.collect()

        assert [r.path["networkId"] for r in dashboard.sent(VPN_CONFIG_OP)] == ["N_1"]

    @pytest.mark.parametrize(
        "group", [g for g in GROUPS | SELF_PACED if g != "mx_appliance_settings"]
    )
    async def test_series_live_for_their_group_interval(
        self, collector, dashboard, published, expiration, settings, scheduler, clock, group: str
    ) -> None:
        """A series lives for its group's interval times metric_ttl_multiplier (docs/config.md)."""
        names = [*GROUPS, *SELF_PACED]
        intervals = {name: 2000 * index for index, name in enumerate(names, 1)}
        settings.scheduler.group_interval_overrides = intervals
        settings.monitoring.metric_ttl_multiplier = 3.0
        sizes = dict.fromkeys(OrgShape.__dataclass_fields__, 1)
        scheduler.resolve(OrgShape(**{**sizes, "org_id": "1"}))
        serve(dashboard)
        await collector.collect()
        operations = (GROUPS | SELF_PACED)[group]

        clock.ahead = 3 * intervals[group] - 60
        await expiration._cleanup_expired_metrics()
        for operation in operations:
            assert present(published, operation) == {True}, operation

        clock.ahead += 120
        await expiration._cleanup_expired_metrics()
        for operation in operations:
            assert present(published, operation) == {False}, operation
