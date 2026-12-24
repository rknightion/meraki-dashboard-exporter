"""One Meraki request adds one to the collector API call counter, under its own operation name.

For a single-page fleet without retries, the fake Dashboard requests and published logical
counts must both match the independent budget on each cold and cached run.
"""

from __future__ import annotations

from collections import Counter
from functools import partial
from typing import Any

import pytest
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter  # noqa: PLC2701
from prometheus_client import Counter as PrometheusCounter
from structlog.testing import capture_logs

from meraki_dashboard_exporter.api.client import AsyncMerakiClient
from meraki_dashboard_exporter.collectors.alerts import AlertsCollector
from meraki_dashboard_exporter.collectors.clients import ClientsCollector
from meraki_dashboard_exporter.collectors.config import ConfigCollector
from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.collectors.insight import InsightCollector
from meraki_dashboard_exporter.collectors.mt_alerts import MTSensorAlertsCollector
from meraki_dashboard_exporter.collectors.mt_sensor import MTSensorCollector
from meraki_dashboard_exporter.collectors.network_health import NetworkHealthCollector
from meraki_dashboard_exporter.collectors.organization import OrganizationCollector
from meraki_dashboard_exporter.core.collector import MetricCollector
from meraki_dashboard_exporter.core.discovery import DiscoveryService, resolve_org_id
from meraki_dashboard_exporter.core.error_handling import NothingCollectedError
from meraki_dashboard_exporter.core.otel_data_logs import DataLogEmitter
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

CALLS = "meraki_exporter_collector_api_calls_total"

# One device of each family: model and product type.
FLEET = [
    ("MS120-8LP", "switch"),
    ("MR56", "wireless"),
    ("MX68", "appliance"),
    ("MV12", "camera"),
    ("MT10", "sensor"),
    ("MG21", "cellularGateway"),
]

# Cold requests for one organisation, one network and one device of each family.
ORG = {"getOrganizations"}
NETWORKS = ORG | {"getOrganizationNetworks"}
DEVICES = NETWORKS | {"getOrganizationDevices"}
STATUS = DEVICES | {"getOrganizationDevicesAvailabilities"}
SIGNAL = "getNetworkWirelessSignalQualityHistory"
CLIENT_LOSS = "getOrganizationWirelessDevicesPacketLossByClient"
SWITCH_BULK = {
    "getOrganizationSwitchPortsStatusesBySwitch",
    "getOrganizationSwitchPortsUsageHistoryByDeviceByInterval",
    "getOrganizationSwitchPortsClientsOverviewByDevice",
}
SWITCH_SINGLE = "getDeviceSwitchPortsStatuses"

# Only ordinary groups run again without a scheduler. Per-key pacing and the
# inventory cache keep the following reads off the wire on the second pass.
DEVICE_COLD = STATUS | {
    "getNetworkWirelessSsids",
    "getNetworkWirelessSsidFirewallL3FirewallRules",
    "getNetworkWirelessSsidFirewallL7FirewallRules",
    SIGNAL,
    "getDeviceSwitchPortsStatusesPackets",
    "getNetworkSwitchStp",
    "getNetworkApplianceFirewallL3FirewallRules",
    "getNetworkApplianceFirewallL7FirewallRules",
    "getNetworkApplianceSecurityIntrusion",
    "getNetworkApplianceSecurityMalware",
    "getNetworkApplianceContentFiltering",
    "getNetworkApplianceFirewallPortForwardingRules",
    "getNetworkApplianceFirewallOneToOneNatRules",
    "getNetworkApplianceFirewallOneToManyNatRules",
    "getNetworkApplianceSettings",
    "getNetworkApplianceVlans",
    "getNetworkApplianceStaticRoutes",
    "getDeviceAppliancePerformance",
    "getDeviceApplianceDhcpSubnets",
    "getDeviceCameraAnalyticsZones",
    "getDeviceCameraAnalyticsRecent",
    "getDeviceCameraQualityAndRetention",
    "getDeviceCameraSense",
}
HEALTH_COLD = DEVICES | {
    "getNetworkBluetoothClients",
    "getNetworkWirelessAirMarshal",
    "getNetworkWirelessClientsLatencyStats",
    "getNetworkWirelessConnectionStats",
    "getNetworkWirelessDataRateHistory",
    "getNetworkWirelessDevicesLatencyStats",
    "getNetworkWirelessFailedConnections",
    "getNetworkWirelessMeshStatuses",
}

DEVICE_REPEAT = {
    "getOrganizationDevicesSystemMemoryUsageHistoryByInterval",
    "getOrganizationWirelessClientsOverviewByDevice",
    "getNetworkWirelessDevicesConnectionStats",
    "getOrganizationWirelessDevicesEthernetStatuses",
    "getOrganizationWirelessDevicesPacketLossByDevice",
    "getOrganizationWirelessDevicesPacketLossByNetwork",
    "getOrganizationWirelessDevicesSystemCpuLoadHistory",
    "getOrganizationWirelessDevicesPowerModeHistory",
    "getOrganizationWirelessSsidsStatusesByDevice",
    "getOrganizationSummaryTopSsidsByUsage",
    "getOrganizationWirelessRfProfilesAssignmentsByDevice",
    "getOrganizationWirelessDevicesWirelessControllersByDevice",
    "getOrganizationSwitchPortsOverview",
    "getOrganizationSummarySwitchPowerHistory",
    "getOrganizationDevicesPowerModulesStatusesByDevice",
    "getNetworkSwitchDhcpV4ServersSeen",
    "getNetworkSwitchDhcpServerPolicyArpInspectionWarningsByDevice",
    "getNetworkSwitchLinkAggregations",
    "getNetworkSwitchStacks",
    "getNetworkApplianceVpnSiteToSiteVpn",
    "getOrganizationApplianceUplinkStatuses",
    "getOrganizationApplianceUplinksStatusesOverview",
    "getOrganizationApplianceDevicesRedundancyByNetwork",
    "getOrganizationApplianceUplinksUsageByNetwork",
    "getOrganizationDevicesUplinksLossAndLatency",
    "getOrganizationApplianceSecurityEvents",
    "getOrganizationApplianceVpnStatuses",
    "getOrganizationApplianceVpnStats",
    "getOrganizationCameraOnboardingStatuses",
    "getOrganizationCellularGatewayUplinkStatuses",
    "getOrganizationDevicesCellularUplinksBandsByDevice",
    "getOrganizationDevicesCellularUplinksTowersByDevice",
    "getOrganizationCellularGatewayEsimsInventory",
    "getOrganizationUplinksStatuses",
}

# Collector, cold-only requests, requests on both passes.
TABLE: list[tuple[type[MetricCollector], set[str], set[str]]] = [
    (
        OrganizationCollector,
        STATUS | {"getOrganizationLicensesOverview", "getOrganizationLicenses"},
        {
            "getOrganizationSummaryTopClientsByUsage",
            "getOrganizationSummaryTopSsidsByUsage",
            "getOrganizationSummaryTopClientsManufacturersByUsage",
            "getOrganizationDevicesOverviewByModel",
            "getOrganizationDevicesPacketCaptureCaptures",
            "getOrganizationDevicesAvailabilitiesChangeHistory",
            "getOrganizationApiRequestsOverview",
            "getOrganizationApiRequests",
            "getOrganizationClientsOverview",
            "getOrganizationSummaryTopApplicationsCategoriesByUsage",
            "getOrganizationFirmwareUpgrades",
            "getOrganizationFirmwareUpgradesByDevice",
            "getOrganizationEarlyAccessFeaturesOptIns",
            "getOrganizationWebhooksLogs",
            "getOrganizationConfigTemplates",
            "getOrganizationAdaptivePolicyOverview",
        },
    ),
    (
        DeviceCollector,
        DEVICE_COLD | {"getNetworkClients"},
        DEVICE_REPEAT | SWITCH_BULK | {CLIENT_LOSS},
    ),
    # Per-switch status includes usage and clients. Also exercise a pinned org without client logs.
    (DeviceCollector, (DEVICE_COLD - ORG) | {"getOrganization"}, DEVICE_REPEAT | {SWITCH_SINGLE}),
    (
        ClientsCollector,
        NETWORKS | {"getNetworkClientsApplicationUsage", SIGNAL},
        {"getNetworkClients"},
    ),
    (
        ConfigCollector,
        ORG,
        {
            "getOrganizationLoginSecurity",
            "getOrganizationAdmins",
            "getOrganizationSaml",
            "getOrganizationSamlIdps",
            "getOrganizationConfigurationChanges",
        },
    ),
    (
        AlertsCollector,
        DEVICES,
        {"getOrganizationAssuranceAlerts", "getNetworkSensorAlertsOverviewByMetric"},
    ),
    (
        InsightCollector,
        NETWORKS,
        {"getOrganizationInsightApplications", "getNetworkInsightApplicationHealthByTime"},
    ),
    (
        NetworkHealthCollector,
        HEALTH_COLD,
        {
            "getOrganizationWirelessDevicesChannelUtilizationByDevice",
            "getOrganizationWirelessDevicesChannelUtilizationByNetwork",
        },
    ),
    (
        MTSensorCollector,
        ORG | {"getOrganizationDevices"},
        {"getOrganizationSensorReadingsLatest", "getOrganizationSensorGatewaysConnectionsLatest"},
    ),
    (
        MTSensorAlertsCollector,
        NETWORKS,
        {
            "getNetworkSensorAlertsCurrentOverviewByMetric",
            "getNetworkSensorAlertsProfiles",
            "getNetworkSensorRelationships",
        },
    ),
]


def serve(dashboard: FakeDashboard) -> None:
    """Serve one organisation with one network that holds every device family.

    An operation with no answer here gets a 404, which is still one request.
    """
    devices: list[dict[str, Any]] = [
        {
            "serial": f"Q2XX-0000-000{index}",
            "model": model,
            "productType": product,
            "networkId": "N_1",
            "name": model,
            "mac": f"02:00:00:00:00:0{index}",
            "tags": [],
        }
        for index, (model, product) in enumerate(FLEET)
    ]
    dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
    dashboard.reply("getOrganization", {"id": "1", "name": "Org"})
    dashboard.reply("getOrganizationLicensesOverview", {"status": "OK"})
    dashboard.reply("getOrganizationLicenses", [])
    dashboard.reply(
        "getOrganizationNetworks",
        [
            {
                "id": "N_1",
                "name": "Site",
                "productTypes": sorted(product for _, product in FLEET),
                "tags": [],
            }
        ],
    )
    dashboard.reply("getOrganizationDevices", devices)
    dashboard.reply("getOrganizationDevicesSystemMemoryUsageHistoryByInterval", {"items": []})
    dashboard.reply(
        "getOrganizationDevicesAvailabilities",
        [
            {"serial": item["serial"], "status": "online", "network": {"id": "N_1"}, "tags": []}
            for item in devices
        ],
    )
    dashboard.reply("getOrganizationWirelessClientsOverviewByDevice", {"items": []})
    dashboard.reply("getNetworkWirelessDevicesConnectionStats", [])
    dashboard.reply("getNetworkBluetoothClients", [])
    dashboard.reply("getNetworkWirelessAirMarshal", [])
    dashboard.reply("getNetworkWirelessClientsLatencyStats", [])
    dashboard.reply("getNetworkWirelessConnectionStats", {"success": 1})
    dashboard.reply("getNetworkWirelessDataRateHistory", [])
    dashboard.reply("getNetworkWirelessDevicesLatencyStats", [])
    dashboard.reply("getNetworkWirelessFailedConnections", [])
    dashboard.reply("getNetworkWirelessMeshStatuses", [])
    dashboard.reply("getOrganizationWirelessDevicesChannelUtilizationByDevice", [])
    dashboard.reply("getOrganizationWirelessDevicesChannelUtilizationByNetwork", [])
    dashboard.reply("getOrganizationWirelessDevicesEthernetStatuses", [])
    dashboard.reply("getOrganizationWirelessDevicesPacketLossByDevice", [])
    dashboard.reply("getOrganizationWirelessDevicesPacketLossByNetwork", [])
    dashboard.reply("getOrganizationWirelessDevicesPacketLossByClient", [])
    dashboard.reply("getOrganizationWirelessDevicesSystemCpuLoadHistory", {"items": []})
    dashboard.reply("getOrganizationWirelessDevicesPowerModeHistory", {"items": []})
    dashboard.reply("getOrganizationWirelessSsidsStatusesByDevice", {"items": []})
    dashboard.reply("getOrganizationWirelessRfProfilesAssignmentsByDevice", {"items": []})
    dashboard.reply("getOrganizationWirelessDevicesWirelessControllersByDevice", {"items": []})
    dashboard.reply("getNetworkWirelessSsids", [{"number": 0, "name": "Lab", "enabled": True}])
    dashboard.reply("getNetworkWirelessSsidFirewallL3FirewallRules", {"rules": []})
    dashboard.reply("getNetworkWirelessSsidFirewallL7FirewallRules", {"rules": []})
    dashboard.reply("getOrganizationSwitchPortsStatusesBySwitch", {"items": []})
    dashboard.reply("getOrganizationSwitchPortsUsageHistoryByDeviceByInterval", {"items": []})
    dashboard.reply("getOrganizationSwitchPortsClientsOverviewByDevice", {"items": []})
    dashboard.reply("getOrganizationSwitchPortsOverview", {"counts": {}})
    dashboard.reply("getOrganizationSummarySwitchPowerHistory", [])
    dashboard.reply("getOrganizationDevicesPowerModulesStatusesByDevice", {"items": []})
    dashboard.reply("getDeviceSwitchPortsStatuses", [])
    dashboard.reply("getDeviceSwitchPortsStatusesPackets", [])
    dashboard.reply("getNetworkSwitchStp", {"rstpEnabled": True})
    dashboard.reply("getNetworkSwitchDhcpV4ServersSeen", [])
    dashboard.reply("getNetworkSwitchDhcpServerPolicyArpInspectionWarningsByDevice", [])
    dashboard.reply("getNetworkSwitchLinkAggregations", [])
    dashboard.reply("getNetworkSwitchStacks", [])
    dashboard.reply("getNetworkApplianceFirewallL3FirewallRules", {"rules": []})
    dashboard.reply("getNetworkApplianceFirewallL7FirewallRules", {"rules": []})
    dashboard.reply("getNetworkApplianceSecurityIntrusion", {"mode": "disabled"})
    dashboard.reply("getNetworkApplianceSecurityMalware", {"mode": "disabled"})
    dashboard.reply("getNetworkApplianceContentFiltering", {"blockedUrlCategories": []})
    dashboard.reply("getNetworkApplianceFirewallPortForwardingRules", {"rules": []})
    dashboard.reply("getNetworkApplianceFirewallOneToOneNatRules", {"rules": []})
    dashboard.reply("getNetworkApplianceFirewallOneToManyNatRules", {"rules": []})
    dashboard.reply("getNetworkApplianceSettings", {"deploymentMode": "routed"})
    dashboard.reply("getNetworkApplianceVlans", [])
    dashboard.reply("getNetworkApplianceStaticRoutes", [])
    dashboard.reply("getNetworkApplianceVpnSiteToSiteVpn", {"mode": "none"})
    dashboard.reply("getDeviceAppliancePerformance", {"perfScore": 10})
    dashboard.reply("getDeviceApplianceDhcpSubnets", [])
    dashboard.reply("getOrganizationApplianceUplinkStatuses", [])
    dashboard.reply("getOrganizationApplianceUplinksStatusesOverview", {"counts": {"byStatus": {}}})
    dashboard.reply("getOrganizationApplianceDevicesRedundancyByNetwork", [])
    dashboard.reply("getOrganizationApplianceUplinksUsageByNetwork", [])
    dashboard.reply("getOrganizationDevicesUplinksLossAndLatency", [])
    dashboard.reply("getOrganizationApplianceSecurityEvents", [])
    dashboard.reply("getOrganizationApplianceVpnStatuses", [])
    dashboard.reply("getOrganizationApplianceVpnStats", [])
    dashboard.reply("getOrganizationCameraOnboardingStatuses", [])
    dashboard.reply("getDeviceCameraAnalyticsZones", [])
    dashboard.reply("getDeviceCameraAnalyticsRecent", [])
    dashboard.reply("getDeviceCameraQualityAndRetention", {"quality": "High"})
    dashboard.reply("getDeviceCameraSense", {"senseEnabled": True})
    dashboard.reply("getOrganizationCellularGatewayUplinkStatuses", [])
    dashboard.reply("getOrganizationDevicesCellularUplinksBandsByDevice", {"items": []})
    dashboard.reply("getOrganizationDevicesCellularUplinksTowersByDevice", {"items": []})
    dashboard.reply("getOrganizationCellularGatewayEsimsInventory", {"items": []})
    dashboard.reply("getOrganizationUplinksStatuses", [])
    dashboard.reply(
        "getOrganizationDevicesOverviewByModel", {"counts": [{"model": "MR56", "total": 1}]}
    )
    dashboard.reply(
        "getOrganizationDevicesPacketCaptureCaptures",
        {"items": [], "meta": {"counts": {"items": {"total": 7, "remaining": 4}}}},
    )
    dashboard.reply("getOrganizationApiRequestsOverview", {"responseCodeCounts": {"200": 1}})
    dashboard.reply("getOrganizationClientsOverview", {"counts": {"total": 3}})
    dashboard.reply("getOrganizationAdaptivePolicyOverview", {"counts": {}, "limits": {}})
    for operation in (
        "getOrganizationDevicesAvailabilitiesChangeHistory",
        "getOrganizationApiRequests",
        "getOrganizationFirmwareUpgrades",
        "getOrganizationFirmwareUpgradesByDevice",
        "getOrganizationEarlyAccessFeaturesOptIns",
        "getOrganizationWebhooksLogs",
        "getOrganizationConfigTemplates",
        "getOrganizationSummaryTopApplicationsCategoriesByUsage",
        "getOrganizationSummaryTopClientsByUsage",
        "getOrganizationSummaryTopSsidsByUsage",
        "getOrganizationSummaryTopClientsManufacturersByUsage",
    ):
        dashboard.reply(operation, [])
    dashboard.reply("getOrganizationAssuranceAlerts", [])
    dashboard.reply("getOrganizationSensorReadingsLatest", [])
    dashboard.reply("getOrganizationSensorGatewaysConnectionsLatest", [])
    dashboard.reply("getNetworkSensorAlertsOverviewByMetric", [])
    dashboard.reply("getNetworkSensorAlertsCurrentOverviewByMetric", {"counts": {"door": 1}})
    dashboard.reply("getNetworkSensorAlertsProfiles", [])
    dashboard.reply("getNetworkSensorRelationships", [])
    dashboard.reply("getOrganizationLoginSecurity", {"enforceTwoFactorAuth": True})
    dashboard.reply("getOrganizationAdmins", [])
    dashboard.reply("getOrganizationConfigurationChanges", [])
    dashboard.reply("getOrganizationSaml", {"enabled": True})
    dashboard.reply("getOrganizationSamlIdps", [])
    dashboard.reply("getOrganizationInsightApplications", [{"applicationId": "7", "name": "Mail"}])
    dashboard.reply("getNetworkInsightApplicationHealthByTime", [])
    dashboard.reply(
        "getNetworkClients",
        [
            {
                "id": f"k{index}",
                "mac": f"02:00:00:00:01:0{index}",
                "firstSeen": "2026-01-01T00:00:00Z",
                "lastSeen": "2026-01-01T00:00:00Z",
                "recentDeviceConnection": "Wireless",
                "status": "Online",
                "usage": {"sent": 1, "recv": 1, "total": 2},
            }
            for index in range(3)
        ],
    )
    dashboard.reply("getNetworkClientsApplicationUsage", [])
    dashboard.reply("getNetworkWirelessSignalQualityHistory", [])


def counted(published: PublishedMetrics) -> dict[tuple[str, str], float]:
    """Read the counter, keyed by collector and operation."""
    return {
        (labels["io_m7kni_exporter_collector_name"], labels["endpoint"]): value
        for labels, value in ((dict(key), value) for key, value in published.series(CALLS).items())
    }


def assert_attempts(published: PublishedMetrics, expected: Counter[str]) -> None:
    """Each successful single-page request has one attempt and one HTTP outcome."""
    assert published.series("meraki_exporter_api_request_attempts_total") == {
        frozenset({("operation", op), ("status", "200")}): n for op, n in expected.items()
    }
    assert published.series("meraki_exporter_api_requests_total") == {
        frozenset({("endpoint", op), ("method", "GET"), ("status_code", "200")}): n
        for op, n in expected.items()
    }


@pytest.fixture(autouse=True)
def isolated_attempts(monkeypatch, isolated_registry) -> None:
    """Publish facade counters alongside the isolated collector metrics."""
    monkeypatch.setattr(
        "meraki_dashboard_exporter.core.api_facade.Counter",
        partial(PrometheusCounter, registry=isolated_registry),
    )


class TestAlertThrottles(CollectorBehaviourTest):
    """A decorated collector must not restart a throttled SDK request."""

    collector_class = AlertsCollector

    @pytest.mark.parametrize(
        "status,reason", [(429, "http_429_rate_limit"), (200, "http_200_rate_limit")]
    )
    async def test_exhausted_alert_fetch(
        self, collector, dashboard, published, isolated_registry, monkeypatch, status, reason
    ) -> None:
        """A single retry consumes two attempts but only one logical call."""
        operation = "getOrganizationAssuranceAlerts"
        serve(dashboard)
        dashboard.reply(operation, {"errors": ["throttled"]}, status=status)
        collector.settings.api.max_retries = 1
        monkeypatch.setattr(AsyncMerakiClient, "_metrics_initialized", True)
        monkeypatch.setattr(
            AsyncMerakiClient,
            "_api_retry_attempts",
            PrometheusCounter(
                "meraki_exporter_api_retry_total",
                "Retries",
                ["endpoint", "retry_reason"],
                registry=isolated_registry,
            ),
        )
        with capture_logs() as events, pytest.raises(NothingCollectedError) as failure:
            await collector.collect()
        assert (failure.value.attempted, failure.value.failed) == (1, 1)
        assert len(dashboard.sent(operation)) == 2
        assert counted(published)[("AlertsCollector", operation)] == 1
        assert (
            published.value(
                "meraki_exporter_api_request_attempts_total",
                operation=operation,
                status=str(status),
            )
            == 2
        )
        assert published.series("meraki_exporter_api_retry_total") == {
            frozenset({("endpoint", operation), ("retry_reason", reason)}): 1
        }
        assert [
            event["collector"]
            for event in events
            if event["event"] == "Collect organization alerts rate limited after facade retries"
        ] == ["AlertsCollector"]
        assert [
            (event["org_id"], event["error_type"])
            for event in events
            if event["event"] == f"API call failed: {operation}"
        ] == [("1", "CollectorError")]


class TestFirewallFetches(CollectorBehaviourTest):
    """The SSID rule fetch can fail validation after a successful transport attempt."""

    collector_class = DeviceCollector

    @pytest.mark.parametrize(
        "operation,layer",
        [
            ("getNetworkWirelessSsidFirewallL3FirewallRules", "L3"),
            ("getNetworkWirelessSsidFirewallL7FirewallRules", "L7"),
        ],
    )
    @pytest.mark.parametrize(
        "body,status,errors",
        [
            pytest.param({"rules": []}, "200", 0, id="valid"),
            pytest.param([], "200", 1, id="malformed"),
            pytest.param({"errors": ["Reached retry limit"]}, "exception", 1, id="error"),
        ],
    )
    async def test_ssid_rule_fetch_outcome(
        self,
        collector,
        dashboard,
        published,
        force_debug_log_capture,
        operation,
        layer,
        body,
        status,
        errors,
    ) -> None:
        """Count the request once, but publish a rule count only for a valid answer."""
        serve(dashboard)
        dashboard.reply(operation, body)
        with capture_logs() as events:
            await collector.collect()

        assert len(dashboard.sent(operation)) == 1
        assert counted(published)[("DeviceCollector", operation)] == 1
        assert (
            published.value(
                "meraki_exporter_api_request_attempts_total", operation=operation, status=status
            )
            == 1
        )
        assert published.value(
            "meraki_exporter_api_requests_total",
            endpoint=operation,
            method="GET",
            status_code="200",
        ) == (1 if status == "200" else None)
        assert sum(published.series("io_m7kni_exporter_collector_errors_total").values()) == errors
        assert published.value("meraki_mr_ssid_firewall_rules", ssid="Lab", rule_type=layer) == (
            None if errors else 0
        )
        assert (
            len([e for e in events if e["event"] == "Failed to collect SSID firewall rules"])
            == errors
        )
        outcome = (
            ("error", f"API call failed: {operation}")
            if errors
            else ("debug", f"API call completed: {operation}")
        )
        assert [
            (e["log_level"], e["event"])
            for e in events
            if e.get("operation") == operation and e["event"].startswith("API call")
        ] == [("debug", f"API call: {operation}"), outcome]


class TestInventoryRequests(CollectorBehaviourTest):
    """Inventory reads outside a collection run have no collector attribution."""

    @pytest.mark.parametrize(
        "configured,lookup", [("1", "getOrganization"), (None, "getOrganizations")]
    )
    async def test_cold_then_cached(
        self, dashboard, settings, inventory, published, configured, lookup
    ) -> None:
        """Only the cold read of each resource makes a request."""
        settings.meraki.org_id = configured
        serve(dashboard)
        for _ in range(2):
            assert await inventory.get_organizations() == [{"id": "1", "name": "Org"}]
            await inventory.get_networks("1")
            await inventory.get_devices("1")
            await inventory.get_device_availabilities("1")
            assert await inventory.get_licenses_overview("1") == {"status": "OK"}
            assert await inventory.get_licenses("1") == []
            expected = [
                lookup,
                "getOrganizationNetworks",
                "getOrganizationDevices",
                "getOrganizationDevicesAvailabilities",
                "getOrganizationLicensesOverview",
                "getOrganizationLicenses",
            ]
            assert [request.operation for request in dashboard.requests] == expected
            assert_attempts(published, Counter(expected))
            assert counted(published) == {}


class TestDiscoveryRequests(CollectorBehaviourTest):
    """Startup requests have operation labels but no collector attribution."""

    @pytest.mark.parametrize(
        ("configured", "expected"),
        [
            ("1", ["getOrganization", "getOrganizationNetworks"]),
            (None, ["getOrganizations", "getOrganizationNetworks", "getOrganizations"]),
        ],
    )
    async def test_unfiltered_audit(
        self,
        dashboard,
        settings,
        rate_limiter,
        configured,
        expected,
        published,
    ) -> None:
        """Exercise both audit paths and the resolver with and without a pinned org."""
        settings.meraki.org_id = configured
        settings.network_filter.exclude_names = ["excluded-*"]
        org = {"id": "1", "name": "Org"}
        dashboard.reply("getOrganizations", [org])
        dashboard.reply("getOrganization", org, organizationId="1")
        dashboard.reply(
            "getOrganizationNetworks",
            [{"id": "N_1", "name": "excluded-site", "productTypes": ["switch"]}],
            organizationId="1",
        )
        discovery = DiscoveryService(dashboard.api, settings, rate_limiter)
        # Auto-selection pins the org for the next audit. Discovery bypasses inventory.
        for budget in (expected, [*expected, "getOrganization", "getOrganizationNetworks"]):
            summary = await discovery.run_discovery()
            assert summary["networks"]["1"]["product_types"] == {"switch": 1}
            assert await resolve_org_id(dashboard.api, settings, rate_limiter) == "1"
            assert settings.meraki.org_id == "1"
            assert [request.operation for request in dashboard.requests] == budget
            assert_attempts(published, Counter(budget))
            assert counted(published) == {}


@pytest.mark.parametrize(
    ("collector_class", "cold", "repeat"), TABLE, ids=[row[0].__name__ for row in TABLE]
)
class TestRequestCounts(CollectorBehaviourTest):
    """Every collector, run against the same small organisation."""

    @pytest.fixture(autouse=True)
    def options(self, monkeypatch: pytest.MonkeyPatch, repeat: set[str]) -> None:
        """Turn on the collectors and fetches that are off by default."""
        if CLIENT_LOSS in repeat:
            monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__ENABLED", "true")
            monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__ENDPOINT", "http://192.0.2.1:4317")
        if SWITCH_SINGLE in repeat:
            monkeypatch.setenv("MERAKI_EXPORTER_MERAKI__ORG_ID", "1")
            monkeypatch.setenv("MERAKI_EXPORTER_API__MS_PORT_STATUS_USE_ORG_ENDPOINT", "false")
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__ENABLED", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__SIGNAL_QUALITY_ENABLED", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_API__CLIENT_SIGNAL_QUALITY_MAX_CLIENTS", "2")
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__COLLECT_INSIGHT", "true")

    @pytest.fixture
    def collector(  # type: ignore[override]
        self, collector_class, mock_api, settings, isolated_registry, inventory, rate_limiter
    ) -> MetricCollector:
        """Build the collector this row names."""
        return collector_class(
            api=mock_api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            data_log_emitter=DataLogEmitter(
                settings, registry=isolated_registry, exporter=InMemoryLogRecordExporter()
            )
            if settings.otel.logs.enabled
            else None,
        )

    async def test_each_request_is_counted_once(
        self, collector, dashboard, published, cold: set[str], repeat: set[str]
    ) -> None:
        """The second run reads the inventory from its cache, which must count nothing."""
        serve(dashboard)

        first = Counter(cold | repeat)
        if isinstance(collector, ClientsCollector):
            first[SIGNAL] = 2
        if CLIENT_LOSS in repeat:
            first[SIGNAL] = 3  # one AP and two clients
        total: Counter[str] = Counter()
        for budget in (first, Counter(repeat)):
            start = len(dashboard.requests)
            await collector.collect()
            sent = Counter(request.operation for request in dashboard.requests[start:])
            assert sent == budget, (sent - budget, budget - sent)
            total.update(budget)
            assert_attempts(published, total)
            assert counted(published) == {
                (type(collector).__name__, op): n for op, n in total.items()
            }

        if isinstance(collector, OrganizationCollector):
            assert published.value("meraki_org_packetcaptures", org_id="1") == 7
            assert published.value("meraki_org_packetcaptures_remaining", org_id="1") == 4
        if SIGNAL in cold:
            # AP and client producers share one operation label.
            signal = dashboard.sent(SIGNAL)
            assert sum("deviceSerial" in item.query for item in signal) == int(
                isinstance(collector, DeviceCollector)
            )
            clients = isinstance(collector, ClientsCollector) or CLIENT_LOSS in repeat
            assert sum("clientId" in item.query for item in signal) == (2 if clients else 0)
