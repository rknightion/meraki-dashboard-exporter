"""One Meraki request adds one to the collector API call counter, under its own operation name.

The requests that reached the fake Dashboard are the expected counts, so an operation counted twice,
counted without a request, counted under another name or not counted fails here.
"""

from __future__ import annotations

from collections import Counter
from contextlib import suppress
from functools import partial
from typing import Any

import pytest
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter  # noqa: PLC2701
from prometheus_client import Counter as PrometheusCounter
from structlog.testing import capture_logs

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
from meraki_dashboard_exporter.core.error_handling import CollectorError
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

# Each collector, with operations it must have requested for its row to prove anything.
TABLE: list[tuple[type[MetricCollector], set[str]]] = [
    (
        OrganizationCollector,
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
            "getOrganizationLicensesOverview",
            "getOrganizationLicenses",
        },
    ),
    (
        DeviceCollector,
        {
            "getOrganizations",
            "getOrganizationNetworks",
            "getOrganizationDevices",
            "getOrganizationDevicesAvailabilities",
            "getOrganizationDevicesSystemMemoryUsageHistoryByInterval",
            "getOrganizationWirelessClientsOverviewByDevice",
            "getNetworkWirelessDevicesConnectionStats",
            "getOrganizationWirelessDevicesEthernetStatuses",
            "getOrganizationWirelessDevicesPacketLossByDevice",
            "getOrganizationWirelessDevicesPacketLossByNetwork",
            "getOrganizationWirelessDevicesPacketLossByClient",
            "getOrganizationWirelessDevicesSystemCpuLoadHistory",
            "getOrganizationWirelessDevicesPowerModeHistory",
            "getOrganizationWirelessSsidsStatusesByDevice",
            "getOrganizationSummaryTopSsidsByUsage",
            "getOrganizationWirelessRfProfilesAssignmentsByDevice",
            "getOrganizationWirelessDevicesWirelessControllersByDevice",
            "getNetworkWirelessSsids",
            "getNetworkWirelessSsidFirewallL3FirewallRules",
            "getNetworkWirelessSsidFirewallL7FirewallRules",
            "getNetworkClients",
            "getNetworkWirelessSignalQualityHistory",
            "getOrganizationSwitchPortsStatusesBySwitch",
            "getOrganizationSwitchPortsUsageHistoryByDeviceByInterval",
            "getOrganizationSwitchPortsClientsOverviewByDevice",
            "getOrganizationSwitchPortsOverview",
            "getOrganizationSummarySwitchPowerHistory",
            "getOrganizationDevicesPowerModulesStatusesByDevice",
            "getDeviceSwitchPortsStatusesPackets",
            "getNetworkSwitchStp",
            "getNetworkSwitchDhcpV4ServersSeen",
            "getNetworkSwitchDhcpServerPolicyArpInspectionWarningsByDevice",
            "getNetworkSwitchLinkAggregations",
            "getNetworkSwitchStacks",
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
            "getNetworkApplianceVpnSiteToSiteVpn",
            "getDeviceAppliancePerformance",
            "getDeviceApplianceDhcpSubnets",
            "getOrganizationApplianceUplinkStatuses",
            "getOrganizationApplianceUplinksStatusesOverview",
            "getOrganizationApplianceDevicesRedundancyByNetwork",
            "getOrganizationApplianceUplinksUsageByNetwork",
            "getOrganizationDevicesUplinksLossAndLatency",
            "getOrganizationApplianceSecurityEvents",
            "getOrganizationApplianceVpnStatuses",
            "getOrganizationApplianceVpnStats",
            "getOrganizationCameraOnboardingStatuses",
            "getDeviceCameraAnalyticsZones",
            "getDeviceCameraAnalyticsRecent",
            "getDeviceCameraQualityAndRetention",
            "getDeviceCameraSense",
            "getOrganizationCellularGatewayUplinkStatuses",
            "getOrganizationDevicesCellularUplinksBandsByDevice",
            "getOrganizationDevicesCellularUplinksTowersByDevice",
            "getOrganizationCellularGatewayEsimsInventory",
            "getOrganizationUplinksStatuses",
        },
    ),
    (DeviceCollector, {"getDeviceSwitchPortsStatuses"}),
    (
        ClientsCollector,
        {
            "getNetworkClients",
            "getNetworkClientsApplicationUsage",
            "getNetworkWirelessSignalQualityHistory",
        },
    ),
    (
        ConfigCollector,
        {
            "getOrganizationLoginSecurity",
            "getOrganizationAdmins",
            "getOrganizationSaml",
            "getOrganizationSamlIdps",
            "getOrganizationConfigurationChanges",
        },
    ),
    (AlertsCollector, {"getOrganizationAssuranceAlerts", "getNetworkSensorAlertsOverviewByMetric"}),
    (
        InsightCollector,
        {"getOrganizationInsightApplications", "getNetworkInsightApplicationHealthByTime"},
    ),
    (
        NetworkHealthCollector,
        {
            "getNetworkBluetoothClients",
            "getNetworkWirelessAirMarshal",
            "getNetworkWirelessClientsLatencyStats",
            "getNetworkWirelessConnectionStats",
            "getNetworkWirelessDataRateHistory",
            "getNetworkWirelessDevicesLatencyStats",
            "getNetworkWirelessFailedConnections",
            "getNetworkWirelessMeshStatuses",
            "getOrganizationWirelessDevicesChannelUtilizationByDevice",
            "getOrganizationWirelessDevicesChannelUtilizationByNetwork",
        },
    ),
    (
        MTSensorCollector,
        {"getOrganizationSensorReadingsLatest", "getOrganizationSensorGatewaysConnectionsLatest"},
    ),
    (
        MTSensorAlertsCollector,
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


@pytest.fixture(autouse=True)
def isolated_attempts(monkeypatch, isolated_registry) -> None:
    """Publish facade counters alongside the isolated collector metrics."""
    monkeypatch.setattr(
        "meraki_dashboard_exporter.core.api_facade.Counter",
        partial(PrometheusCounter, registry=isolated_registry),
    )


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
            sent = [request.operation for request in dashboard.requests]
            assert sent == [
                lookup,
                "getOrganizationNetworks",
                "getOrganizationDevices",
                "getOrganizationDevicesAvailabilities",
                "getOrganizationLicensesOverview",
                "getOrganizationLicenses",
            ]
            assert published.series("meraki_exporter_api_request_attempts_total") == {
                frozenset({("operation", operation), ("status", "200")}): 1 for operation in sent
            }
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
        summary = await DiscoveryService(dashboard.api, settings, rate_limiter).run_discovery()
        assert summary["networks"]["1"]["product_types"] == {"switch": 1}
        assert await resolve_org_id(dashboard.api, settings, rate_limiter) == "1"
        sent = [request.operation for request in dashboard.requests]
        assert sent == expected
        assert published.series("meraki_exporter_api_request_attempts_total") == {
            frozenset({("operation", operation), ("status", "200")}): count
            for operation, count in Counter(sent).items()
        }
        assert counted(published) == {}


@pytest.mark.parametrize(
    ("collector_class", "expected"), TABLE, ids=[row[0].__name__ for row in TABLE]
)
class TestRequestCounts(CollectorBehaviourTest):
    """Every collector, run against the same small organisation."""

    @pytest.fixture(autouse=True)
    def options(self, monkeypatch: pytest.MonkeyPatch, expected: set[str]) -> None:
        """Turn on the collectors and fetches that are off by default."""
        if "getOrganizationWirelessDevicesPacketLossByClient" in expected:
            monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__ENABLED", "true")
            monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__ENDPOINT", "http://192.0.2.1:4317")
        if "getDeviceSwitchPortsStatuses" in expected:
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
        self, collector, dashboard, published, expected: set[str]
    ) -> None:
        """The second run reads the inventory from its cache, which must count nothing."""
        serve(dashboard)

        for _ in range(2):
            # Some fetches have no answer here, and a run that got nothing raises.
            with suppress(CollectorError):
                await collector.collect()

        sent = Counter(request.operation for request in dashboard.requests)
        assert expected <= set(sent)
        if isinstance(collector, OrganizationCollector):
            assert sent["getOrganizationLicensesOverview"] == sent["getOrganizationLicenses"] == 1
            assert published.value("meraki_org_packetcaptures", org_id="1") == 7
            assert published.value("meraki_org_packetcaptures_remaining", org_id="1") == 4
        if isinstance(collector, DeviceCollector):
            # Without a scheduler, memory history is due even on the cached inventory run.
            assert sent["getOrganizationDevicesSystemMemoryUsageHistoryByInterval"] == 2
            # MX per-network settings and per-device performance stay paced.
            assert sent["getNetworkApplianceSettings"] == 1
            assert sent["getNetworkApplianceVlans"] == 1
            assert sent["getNetworkApplianceStaticRoutes"] == 1
            assert sent["getDeviceAppliancePerformance"] == 1
            if "getOrganizationWirelessDevicesPacketLossByClient" in expected:
                # The AP and client log producers share one operation label.
                signal = dashboard.sent("getNetworkWirelessSignalQualityHistory")
                assert sum("deviceSerial" in item.query for item in signal) == 1
                assert sum("clientId" in item.query for item in signal) == 2
        if isinstance(collector, MTSensorCollector):
            # Both sensor reads stay due when only the inventory is cached.
            assert sent["getOrganizationSensorReadingsLatest"] == 2
            assert sent["getOrganizationSensorGatewaysConnectionsLatest"] == 2
        if isinstance(collector, ClientsCollector):
            # Both runs refresh the list. The paced children run once, with two
            # signal requests for the three wireless clients in the fixture.
            assert sent["getNetworkClients"] == 2
            assert sent["getNetworkClientsApplicationUsage"] == 1
            assert sent["getNetworkWirelessSignalQualityHistory"] == 2
        name = type(collector).__name__
        requests = {(name, item): count for item, count in sent.items()}
        calls = counted(published)
        wrong = [
            f"{key[1]}: {requests.get(key, 0)} sent, {calls.get(key, 0):g} counted"
            for key in sorted(requests | calls)
            if requests.get(key, 0) != calls.get(key, 0)
        ]
        assert not wrong, "\n".join(wrong)
