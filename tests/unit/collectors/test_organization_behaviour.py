"""What the exporter publishes about an organisation.

Expected values come from the Meraki API reference (the vendored OpenAPI document), from the
recorded responses in tests/harness/corpus, from evidence/live-api-verification.md and from
docs/metrics/metrics.md.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter  # noqa: PLC2701
from prometheus_client import CollectorRegistry
from structlog.testing import capture_logs

from meraki_dashboard_exporter.collectors.organization import OrganizationCollector
from meraki_dashboard_exporter.collectors.steps import StepResult
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import (
    CollectorError,
    ErrorCategory,
    NothingCollectedError,
)
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.otel_data_logs import DataLogEmitter
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName, EndpointScheduler
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

NETWORKS = "getOrganizationNetworks"
DEVICES = "getOrganizationDevices"
AVAILABILITIES = "getOrganizationDevicesAvailabilities"
HISTORY = "getOrganizationDevicesAvailabilitiesChangeHistory"
API_USAGE = "getOrganizationApiRequestsOverview"
REQUEST_LOG = "getOrganizationApiRequests"
CLIENTS = "getOrganizationClientsOverview"
MODELS = "getOrganizationDevicesOverviewByModel"
CAPTURES = "getOrganizationDevicesPacketCaptureCaptures"
CATEGORIES = "getOrganizationSummaryTopApplicationsCategoriesByUsage"
TOP_CLIENTS = "getOrganizationSummaryTopClientsByUsage"
TOP_MAKERS = "getOrganizationSummaryTopClientsManufacturersByUsage"
TOP_SSIDS = "getOrganizationSummaryTopSsidsByUsage"
UPGRADES = "getOrganizationFirmwareUpgrades"
BY_DEVICE = "getOrganizationFirmwareUpgradesByDevice"
LICENCES = "getOrganizationLicensesOverview"
LICENCE_LIST = "getOrganizationLicenses"
TEMPLATES = "getOrganizationConfigTemplates"
POLICY = "getOrganizationAdaptivePolicyOverview"
OPT_INS = "getOrganizationEarlyAccessFeaturesOptIns"
WEBHOOKS = "getOrganizationWebhooksLogs"

ERRORS = "io_m7kni_exporter_collector_errors_total"
SUCCESS = "io_m7kni_exporter_collector_last_success_timestamp_seconds"
COLLECTION = "meraki_exporter_org_collection_status"
REFUSED = {"errors": ["Forbidden"]}
BROKEN = {"errors": ["Internal error"]}
# Checked against the dashboard: a Meraki megabyte is 1024 * 1024 bytes (docs/upgrading.md).
MB = 1024 * 1024
DAY = 86400

SWITCH = "Q2XX-0000-0001"
AP = "Q2XX-0000-0002"
SENSOR = "Q2XX-0000-0003"


def network(identifier: str = "N_1", name: str = "Site", **fields: Any) -> dict[str, Any]:
    """Return one network."""
    return {
        "id": identifier,
        "organizationId": "1",
        "name": name,
        "productTypes": ["switch", "wireless", "sensor"],
        "tags": [],
        "isBoundToConfigTemplate": False,
        **fields,
    }


def device(serial: str, model: str, product: str, place: str = "N_1") -> dict[str, Any]:
    """Return one device."""
    return {
        "serial": serial,
        "model": model,
        "productType": product,
        "networkId": place,
        "name": f"Device {serial[-1]}",
        "mac": "02:00:00:00:00:01",
        "firmware": f"{product}-15-14",
        "tags": [],
    }


FLEET = [
    device(SWITCH, "MS120-8LP", "switch"),
    device(AP, "MR56", "wireless"),
    device(SENSOR, "MT14", "sensor"),
]


def availability(
    status: str = "online", product: str = "switch", serial: str = SWITCH, place: str = "N_1"
) -> dict[str, Any]:
    """Return the current status of one device."""
    return {
        "mac": "02:00:00:00:00:01",
        "name": "Device",
        "network": {"id": place},
        "productType": product,
        "serial": serial,
        "status": status,
        "tags": [],
    }


def transition(
    new: str = "offline", product: str = "wireless", place: str = "N_1", old: str = "online"
) -> dict[str, Any]:
    """Return one change of status."""
    return {
        "ts": "2026-01-01T00:00:00Z",
        "device": {"serial": AP, "name": "AP", "productType": product, "model": "MR56"},
        "details": {
            "old": [{"name": "status", "value": old}],
            "new": [{"name": "status", "value": new}],
        },
        "network": {"id": place, "name": "Site", "url": "https://example.com", "tags": []},
    }


def codes(**counts: int) -> dict[str, Any]:
    """Return the request counts. The live API sends every code it knows, with 0 for most."""
    known = {str(code): 0 for code in (200, 201, 204, 400, 404, 429, 500)}
    return {"responseCodeCounts": {**known, **{key[1:]: value for key, value in counts.items()}}}


def logged(operation: str | None, code: int = 200) -> dict[str, Any]:
    """Return one row of the request log."""
    return {
        "adminId": "212406",
        "method": "GET",
        "host": "api.meraki.com",
        "path": "/api/v1/organizations/1/networks",
        "queryString": "",
        "userAgent": "PostmanRuntime/7.6.0",
        "ts": "2026-01-01T00:00:00Z",
        "responseCode": code,
        "sourceIp": "192.0.2.1",
        "version": 1,
        "operationId": operation,
    }


def overview(total: Any = 20, usage: Any = (1024.0, 768.0, 256.0)) -> dict[str, Any]:
    """Return the client overview, with usage in MiB."""
    whole, down, up = usage
    return {
        "counts": {"total": total},
        "usage": {
            "overall": {"total": whole, "downstream": down, "upstream": up},
            "average": 51.2,
        },
    }


def category(name: str = "Video", **fields: Any) -> dict[str, Any]:
    """Return one application category, with usage in megabytes."""
    return {
        "category": name,
        "total": 18.0,
        "downstream": 10.0,
        "upstream": 8.0,
        "percentage": 80.25,
        **fields,
    }


def top(name: str, total: Any = 18.5, place: str = "N_1") -> dict[str, Any]:
    """Return one leaderboard row, with usage in megabytes."""
    return {
        "id": name,
        "name": name,
        "mac": "02:00:00:00:00:02",
        "network": {"id": place, "name": "Site"},
        "clients": {"counts": {"total": 4}},
        "usage": {"total": total, "downstream": 10.0, "upstream": 8.5, "percentage": 80.2},
    }


def upgrade(
    status: str = "Completed", product: str = "switch", place: str = "N_1"
) -> dict[str, Any]:
    """Return one firmware upgrade event."""
    version = {"id": "1", "shortName": "MS 15.14", "firmware": "switch-15-14"}
    return {
        "upgradeId": "1",
        "upgradeBatchId": "2",
        "network": {"id": place, "name": "Site"},
        "status": status,
        "time": "2026-01-01T00:00:00Z",
        "completedAt": None,
        "productTypes": product,
        "toVersion": version,
        "fromVersion": version,
    }


def device_upgrade(serial: str = SWITCH, status: str = "Completed") -> dict[str, Any]:
    """Return one upgrade of one device."""
    version = {"id": "1", "shortName": "MS 15.14", "releaseDate": "2026-01-01T00:00:00Z"}
    return {
        "serial": serial,
        "name": "Device",
        "deviceStatus": status.lower(),
        "upgrade": {
            "id": "1",
            "upgradeBatchId": "2",
            "status": status,
            "time": "2026-01-01T00:00:00Z",
            "fromVersion": version,
            "toVersion": version,
        },
    }


def human(days: float) -> str:
    """Write a date as the co-termination overview does."""
    moment = datetime.now(UTC) + timedelta(days=days)
    return f"{moment:%b} {moment.day}, {moment.year} UTC"


def co_termination(days: float = 400, **counts: int) -> dict[str, Any]:
    """Return the overview of an organisation whose licences share one date."""
    return {
        "status": "OK",
        "expirationDate": human(days),
        "licensedDeviceCounts": counts or {"MR-ADV": 3, "MT": 8},
    }


def licence(kind: str = "ENT", state: str = "active", days: float | None = 400) -> dict[str, Any]:
    """Return one licence of an organisation with a licence for each device."""
    ends = None if days is None else datetime.now(UTC) + timedelta(days=days)
    return {
        "id": "1",
        "licenseType": kind,
        "state": state,
        "deviceSerial": None,
        "networkId": None,
        "durationInDays": 365,
        "expirationDate": f"{ends:%Y-%m-%dT%H:%M:%SZ}" if ends else None,
    }


def opt_in(name: str = "has_new_feature", identifier: str = "1", *places: str) -> dict[str, Any]:
    """Return one Early Access opt-in."""
    return {
        "id": identifier,
        "shortName": name,
        "limitScopeToNetworks": [{"id": item, "name": "Site"} for item in places],
        "optOutEligibility": None,
        "createdAt": "2026-01-01T00:00:00Z",
    }


def delivery(code: Any = 200, place: str = "N_1") -> dict[str, Any]:
    """Return one webhook delivery."""
    return {
        "alertType": "Settings changed",
        "loggedAt": "2026-01-01T00:00:01Z",
        "sentAt": "2026-01-01T00:00:00Z",
        "networkId": place,
        "organizationId": "1",
        "responseCode": code,
        "responseDuration": 244,
        "url": "https://example.com/path",
    }


BODIES: dict[str, Any] = {
    NETWORKS: [network()],
    DEVICES: FLEET,
    AVAILABILITIES: [availability()],
    HISTORY: [transition()],
    API_USAGE: codes(_200=5),
    REQUEST_LOG: [logged("getOrganizationNetworks")],
    CLIENTS: overview(),
    MODELS: {"counts": [{"model": "MR56", "total": 1}]},
    CAPTURES: {"items": [], "meta": {"counts": {"items": {"total": 7, "remaining": 4}}}},
    CATEGORIES: [category()],
    TOP_CLIENTS: [top("k01")],
    TOP_MAKERS: [top("Maker")],
    TOP_SSIDS: [top("Lab")],
    UPGRADES: [upgrade()],
    BY_DEVICE: [device_upgrade()],
    LICENCES: co_termination(),
    TEMPLATES: [{"id": "T_1", "name": "Template", "productTypes": ["switch"]}],
    POLICY: {"counts": {"groups": 2, "customAcls": 3, "policies": 4}, "limits": {}},
    OPT_INS: [opt_in()],
    WEBHOOKS: [delivery()],
}

# One family for each operation, enough to see whether that operation was published.
FAMILIES = {
    AVAILABILITIES: "meraki_org_devices_availability",
    HISTORY: "meraki_org_devices_availability_changes_count",
    API_USAGE: "meraki_org_api_requests_count",
    CLIENTS: "meraki_org_clients_count",
    MODELS: "meraki_org_devices_by_model",
    CAPTURES: "meraki_org_packetcaptures",
    CATEGORIES: "meraki_org_application_usage_total_bytes",
    TOP_CLIENTS: "meraki_org_top_client_usage_total_bytes",
    TOP_MAKERS: "meraki_org_top_manufacturer_usage_total_bytes",
    TOP_SSIDS: "meraki_org_top_ssid_usage_total_bytes",
    UPGRADES: "meraki_org_firmware_upgrades",
    BY_DEVICE: "meraki_network_firmware_up_to_date",
    LICENCES: "meraki_org_licenses",
    TEMPLATES: "meraki_org_config_templates",
    POLICY: "meraki_org_adaptive_policy_groups",
    OPT_INS: "meraki_org_has_beta_api",
    WEBHOOKS: "meraki_org_webhook_deliveries_count",
}


def by(published: PublishedMetrics, metric: str, *labels: str) -> dict[Any, float]:
    """Return the series that do not read 0, keyed by the values of some labels."""
    found = {}
    for key, value in published.series(metric).items():
        assert dict(key)["org_id"] == "1"
        values = tuple(dict(key)[label] for label in labels)
        if value:
            found[values if len(labels) > 1 else values[0]] = value
    return found


class OrganizationBehaviour(CollectorBehaviourTest):
    """One organisation that answers every operation."""

    collector_class = OrganizationCollector

    @pytest.fixture(autouse=True)
    def organisation(self, setup_env: None, dashboard: FakeDashboard) -> None:
        """Answer everything, so that each test states only what differs."""
        dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
        for operation, body in BODIES.items():
            dashboard.reply(operation, body)

    @staticmethod
    async def next_run(collector: Any) -> None:
        """Collect again with the inventory read afresh."""
        await collector.inventory.invalidate()
        await collector.collect()


class TestInventory(OrganizationBehaviour):
    """getOrganizations, getOrganizationNetworks and getOrganizationDevices."""

    async def test_organisation(self, collector, dashboard, published) -> None:
        """The info series carries the name, and the run is marked as a success."""
        await collector.collect()

        assert by(published, "meraki_org_info", "org_id", "org_name") == {("1", "Org"): 1}
        assert published.value(COLLECTION, org_id="1") == 1
        assert published.series(ERRORS) == {}

    async def test_a_renamed_organisation_has_one_name(
        self, collector, dashboard, published
    ) -> None:
        """Two names would break the join on org_id."""
        await collector.collect()
        dashboard.reply("getOrganizations", [{"id": "1", "name": "Renamed"}])
        await self.next_run(collector)

        assert by(published, "meraki_org_info", "org_name") == {"Renamed": 1}

    async def test_networks_and_tags(self, collector, dashboard, published) -> None:
        """One series for each network, and one for each network and tag."""
        dashboard.reply(NETWORKS, [network(tags=["a", "b"]), network("N_2", "Other", tags=["a"])])

        await collector.collect()

        assert published.value("meraki_org_networks", org_id="1") == 2
        assert published.series("meraki_network_info") == {
            frozenset({("org_id", "1"), ("network_id", item), ("network_name", name)}): 1
            for item, name in (("N_1", "Site"), ("N_2", "Other"))
        }
        assert published.series("meraki_network_tag_info") == {
            frozenset({("org_id", "1"), ("network_id", item), ("tag", tag)}): 1
            for item, tag in (("N_1", "a"), ("N_1", "b"), ("N_2", "a"))
        }

    async def test_changed_networks_leave_nothing_behind(
        self, collector, dashboard, published
    ) -> None:
        """A rename, a removed tag and a removed network."""
        dashboard.reply(NETWORKS, [network(tags=["a", "b"]), network("N_2", "Other", tags=["a"])])
        await collector.collect()
        dashboard.reply(NETWORKS, [network(name="Renamed", tags=["b"])])
        await self.next_run(collector)

        assert published.value("meraki_org_networks", org_id="1") == 1
        assert by(published, "meraki_network_info", "network_id", "network_name") == {
            ("N_1", "Renamed"): 1
        }
        assert by(published, "meraki_network_tag_info", "network_id", "tag") == {("N_1", "b"): 1}

    async def test_devices_by_type(self, collector, dashboard, published) -> None:
        """A type is the letters of the model. A type that is gone reads 0."""
        dashboard.reply(DEVICES, [*FLEET, device("Q2XX-0000-0004", "MS250-24P", "switch")])
        await collector.collect()
        assert by(published, "meraki_org_devices", "device_type") == {"MS": 2, "MR": 1, "MT": 1}

        dashboard.reply(DEVICES, FLEET[:1])
        await self.next_run(collector)

        assert by(published, "meraki_org_devices", "device_type") == {"MS": 1}

    async def test_devices_by_model(self, collector, dashboard, published) -> None:
        """The count that Meraki gives for each model."""
        dashboard.reply(
            MODELS, {"counts": [{"model": "MR56", "total": 3}, {"model": "MT14", "total": 6}]}
        )
        await collector.collect()
        assert by(published, "meraki_org_devices_by_model", "model") == {"MR56": 3, "MT14": 6}

    @pytest.mark.parametrize("counts", [[{"model": "MR56", "total": 2}], []])
    async def test_a_model_that_is_gone(self, counts, collector, dashboard, published) -> None:
        """It does not keep its count, also when no device is left."""
        dashboard.reply(
            MODELS, {"counts": [{"model": "MR56", "total": 3}, {"model": "MT14", "total": 6}]}
        )
        await collector.collect()
        dashboard.reply(MODELS, {"counts": counts})
        await self.next_run(collector)

        assert by(published, "meraki_org_devices_by_model", "model") == {
            row["model"]: row["total"] for row in counts
        }

    async def test_models_in_an_items_list(self, collector, dashboard, published) -> None:
        """Current behaviour, unconfirmed: the API document has only the counts list."""
        dashboard.reply(MODELS, {"items": [{"model": "MR56", "total": 3}]})

        await collector.collect()

        assert by(published, "meraki_org_devices_by_model", "model") == {"MR56": 3}

    async def test_a_refused_inventory_says_nothing(self, collector, dashboard, published) -> None:
        """A refusal is neither no networks and no devices, nor the end of the known ones."""
        for operation in (NETWORKS, DEVICES):
            dashboard.reply(operation, REFUSED, status=403)
        await collector.collect()
        families = ("meraki_org_networks", "meraki_network_info", "meraki_org_devices")
        assert [published.series(name) for name in families] == [{}, {}, {}]
        assert published.value(COLLECTION, org_id="1") == 0

        for operation in (NETWORKS, DEVICES):
            dashboard.reply(operation, BODIES[operation])
        await self.next_run(collector)
        before = [published.series(name) for name in families]
        for operation in (NETWORKS, DEVICES):
            dashboard.reply(operation, REFUSED, status=403)
        await self.next_run(collector)

        assert all(before)
        assert [published.series(name) for name in families] == before


class TestAvailability(OrganizationBehaviour):
    """getOrganizationDevicesAvailabilities and its change history."""

    async def test_devices_by_status(self, collector, dashboard, published) -> None:
        """Every documented status, on every page. A status that is gone reads 0."""
        dashboard.reply(
            AVAILABILITIES,
            pages=[
                [availability("online"), availability("online"), availability("alerting")],
                [availability("offline", "wireless"), availability("dormant", "sensor")],
            ],
        )
        await collector.collect()
        assert by(published, "meraki_org_devices_availability", "status", "product_type") == {
            ("online", "switch"): 2,
            ("alerting", "switch"): 1,
            ("offline", "wireless"): 1,
            ("dormant", "sensor"): 1,
        }

        dashboard.reply(AVAILABILITIES, [availability("online")])
        await self.next_run(collector)

        assert by(published, "meraki_org_devices_availability", "status", "product_type") == {
            ("online", "switch"): 1
        }

    async def test_transitions(self, collector, dashboard, published) -> None:
        """The new status counts, on every page. A window without one reads 0."""
        metric = "meraki_org_devices_availability_changes_count"
        dashboard.reply(
            HISTORY,
            pages=[
                [transition("offline"), transition("offline")],
                [transition("online", old="offline"), transition("alerting", "switch")],
            ],
        )
        await collector.collect()
        assert by(published, metric, "product_type", "status") == {
            ("wireless", "offline"): 2,
            ("wireless", "online"): 1,
            ("switch", "alerting"): 1,
        }

        dashboard.reply(HISTORY, [])
        await self.next_run(collector)

        assert by(published, metric, "product_type", "status") == {}

    async def test_the_status_is_found_among_other_details(
        self, collector, dashboard, published
    ) -> None:
        """The details are a list of names and values."""
        row = transition("offline")
        row["details"]["new"].insert(0, {"name": "other", "value": "x"})
        dashboard.reply(HISTORY, [row])

        await collector.collect()

        assert by(published, "meraki_org_devices_availability_changes_count", "status") == {
            "offline": 1
        }

    async def test_a_transition_without_a_status(self, collector, dashboard, published) -> None:
        """Current behaviour, unconfirmed: it still counts, as unknown."""
        row = transition()
        row["details"]["new"] = []
        dashboard.reply(HISTORY, [row])

        await collector.collect()

        assert by(published, "meraki_org_devices_availability_changes_count", "status") == {
            "unknown": 1
        }

    async def test_the_window_is_the_interval(self, collector, dashboard) -> None:
        """A longer window would count a change twice, a shorter one would lose it."""
        await collector.collect()

        assert [float(item.query["timespan"]) for item in dashboard.sent(HISTORY)] == [300]


class TestUsage(OrganizationBehaviour):
    """API requests, clients, packet captures and application categories."""

    @staticmethod
    def operations(published: PublishedMetrics) -> dict[Any, float]:
        """Return the request counts by operation and code."""
        return by(published, "meraki_org_api_requests_by_operation", "endpoint", "status_code")

    async def test_api_requests(self, collector, dashboard, published) -> None:
        """The trailing hour, in total and by code. A code that stops reads 0."""
        metric = "meraki_org_api_requests_by_status"
        dashboard.reply(API_USAGE, codes(_200=1714, _400=84, _404=2, _429=5, _500=1))
        await collector.collect()
        assert published.value("meraki_org_api_requests_count", org_id="1") == 1806
        assert by(published, metric, "status_code") == {
            "200": 1714,
            "400": 84,
            "404": 2,
            "429": 5,
            "500": 1,
        }
        assert float(dashboard.sent(API_USAGE)[0].query["timespan"]) == 3600

        dashboard.reply(API_USAGE, codes(_200=10))
        await self.next_run(collector)

        assert published.value("meraki_org_api_requests_count", org_id="1") == 10
        assert by(published, metric, "status_code") == {"200": 10}

        # The API document does not promise every code, so one can also be left out (F-096).
        dashboard.reply(API_USAGE, {"responseCodeCounts": {"404": 1}})
        await self.next_run(collector)

        assert by(published, metric, "status_code") == {"404": 1}

    async def test_requests_by_operation(self, collector, dashboard, published) -> None:
        """The trailing hour by operation and code. A pair that leaves the log goes at once."""
        metric = "meraki_org_api_requests_by_operation"
        networks, devices = "getOrganizationNetworks", "getOrganizationDevices"
        dashboard.reply(
            REQUEST_LOG,
            [*[logged(networks)] * 3, logged(networks, 429), logged(devices), logged(None)],
        )
        await collector.collect()
        assert published.series(metric) == {
            frozenset({("org_id", "1"), ("endpoint", name), ("status_code", code)}): count
            for name, code, count in (
                (networks, "200", 3),
                (networks, "429", 1),
                (devices, "200", 1),
                ("other", "200", 1),
            )
        }
        assert float(dashboard.sent(REQUEST_LOG)[0].query["timespan"]) == 3600

        dashboard.reply(REQUEST_LOG, [logged(networks)])
        await self.next_run(collector)

        assert self.operations(published) == {(networks, "200"): 1}

        dashboard.reply(REQUEST_LOG, [])
        await self.next_run(collector)

        assert published.series(metric) == {}

    async def test_the_busiest_operations_are_named(self, collector, dashboard, published) -> None:
        """Twenty names at most (#274). The rest are counted together, and a change of place moves."""
        rows = [logged(f"getThing{rank}") for rank in range(1, 26) for _ in range(rank)]
        named = {(f"getThing{rank}", "200"): rank for rank in range(6, 26)}
        dashboard.reply(REQUEST_LOG, rows)
        await collector.collect()
        assert self.operations(published) == {**named, ("other", "200"): 1 + 2 + 3 + 4 + 5}

        dashboard.reply(REQUEST_LOG, rows + [logged("getThing1")] * 30)
        await self.next_run(collector)

        del named["getThing6", "200"]
        assert self.operations(published) == {
            **named,
            ("getThing1", "200"): 31,
            ("other", "200"): 2 + 3 + 4 + 5 + 6,
        }

    async def test_the_whole_request_log_is_read(self, collector, dashboard, published) -> None:
        """No page limit cuts the log, so an operation that is not in it was not used."""
        dashboard.reply(REQUEST_LOG, pages=[[logged("getOrganizationNetworks")]] * 40)

        await collector.collect()

        assert len(dashboard.sent(REQUEST_LOG)) == 40
        assert self.operations(published) == {("getOrganizationNetworks", "200"): 40}

    async def test_a_log_that_breaks_off_changes_nothing(
        self, collector, dashboard, published
    ) -> None:
        """A page that cannot be read says nothing about the operations that are missing."""
        dashboard.reply(REQUEST_LOG, [logged("getOrganizationNetworks")] * 2)
        await collector.collect()
        dashboard.reply(
            REQUEST_LOG, pages=[[logged("getOrganizationDevices")], {"errors": ["Unavailable"]}]
        )
        await self.next_run(collector)

        assert len(dashboard.sent(REQUEST_LOG)) == 3
        assert self.operations(published) == {("getOrganizationNetworks", "200"): 2}
        assert sum(published.series(ERRORS).values()) == 1

    async def test_a_count_that_is_not_a_number(self, collector, dashboard, published) -> None:
        """The other codes and the total are still published (F-099)."""
        dashboard.reply(API_USAGE, {"responseCodeCounts": {"200": 7, "404": None}})

        await collector.collect()

        assert by(published, "meraki_org_api_requests_by_status", "status_code") == {"200": 7}
        assert published.value("meraki_org_api_requests_count", org_id="1") == 7

    async def test_no_api_requests(self, collector, dashboard, published) -> None:
        """An hour without requests is a measurement of 0."""
        dashboard.reply(API_USAGE, codes())

        await collector.collect()

        assert published.value("meraki_org_api_requests_count", org_id="1") == 0

    async def test_clients(self, collector, dashboard, published) -> None:
        """The API reference gives usage in MiB, over the hour that the metrics page names."""
        await collector.collect()

        assert published.value("meraki_org_clients_count", org_id="1") == 20
        assert published.value("meraki_org_usage_total_bytes", org_id="1") == 1024 * MB
        assert published.value("meraki_org_usage_downstream_bytes", org_id="1") == 768 * MB
        assert published.value("meraki_org_usage_upstream_bytes", org_id="1") == 256 * MB
        assert float(dashboard.sent(CLIENTS)[0].query["timespan"]) == 3600

    async def test_a_passing_zero_is_not_published(
        self, collector, dashboard, published, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Meraki sometimes answers 0 for everything. Three such answers are ignored.

        organization_collectors/AGENTS.md: the last values stay for three answers or for 900
        seconds, and after that a 0 is believed.
        """
        await collector.collect()
        dashboard.reply(CLIENTS, overview(0, (0, 0, 0)))
        seen = []
        for _ in range(4):
            await self.next_run(collector)
            seen.append((
                published.value("meraki_org_clients_count", org_id="1"),
                published.value("meraki_org_usage_total_bytes", org_id="1"),
                published.value("meraki_org_usage_downstream_bytes", org_id="1"),
                published.value("meraki_org_usage_upstream_bytes", org_id="1"),
            ))
        assert seen == [(20, 1024 * MB, 768 * MB, 256 * MB)] * 3 + [(0, 0, 0, 0)]

        dashboard.reply(CLIENTS, overview())
        await self.next_run(collector)
        dashboard.reply(CLIENTS, overview(0, (0, 0, 0)))
        wall = time.time
        monkeypatch.setattr(time, "time", lambda: wall() + 901)
        await self.next_run(collector)

        assert published.value("meraki_org_clients_count", org_id="1") == 0

    async def test_no_clients_from_the_start(self, collector, dashboard, published) -> None:
        """Without an earlier value a 0 is published at once."""
        dashboard.reply(CLIENTS, overview(0, (0, 0, 0)))

        await collector.collect()

        assert published.value("meraki_org_clients_count", org_id="1") == 0
        assert published.value("meraki_org_usage_total_bytes", org_id="1") == 0

    async def test_packet_captures(self, collector, dashboard, published) -> None:
        """The counts come from the meta block, so one page is enough."""
        await collector.collect()

        assert published.value("meraki_org_packetcaptures", org_id="1") == 7
        assert published.value("meraki_org_packetcaptures_remaining", org_id="1") == 4
        assert len(dashboard.sent(CAPTURES)) == 1

    async def test_packet_captures_without_counts(self, collector, dashboard, published) -> None:
        """Counts that Meraki leaves out are not 0."""
        dashboard.reply(CAPTURES, {"items": []})

        await collector.collect()

        assert published.series("meraki_org_packetcaptures") == {}
        assert published.series("meraki_org_packetcaptures_remaining") == {}

    async def test_application_categories(self, collector, dashboard, published) -> None:
        """Megabytes over one day, and a percentage from 0 to 100 (recorded response).

        The metrics page does not say how a category name is written. Lower case, with other
        characters as underscores, is what dashboards join on today.
        """
        dashboard.reply(
            CATEGORIES,
            [
                category(),
                category("Mail", total=2.0, downstream=1.5, upstream=0.5, percentage=0.4),
                category("Software & anti-virus updates"),
                category("Games (all)", total=0, downstream=0, upstream=0, percentage=0.1),
            ],
        )

        await collector.collect()

        prefix = "meraki_org_application_usage_"
        assert by(published, f"{prefix}total_bytes", "category") == {
            "video": 18 * MB,
            "mail": 2 * MB,
            "software_and_anti_virus_updates": 18 * MB,
        }
        assert by(published, f"{prefix}downstream_bytes", "category") == {
            "video": 10 * MB,
            "mail": 1.5 * MB,
            "software_and_anti_virus_updates": 10 * MB,
        }
        assert by(published, f"{prefix}upstream_bytes", "category") == {
            "video": 8 * MB,
            "mail": 0.5 * MB,
            "software_and_anti_virus_updates": 8 * MB,
        }
        assert by(published, f"{prefix}percent", "category") == {
            "video": 80.25,
            "mail": 0.4,
            "software_and_anti_virus_updates": 80.25,
            "games_all": 0.1,
        }
        # The API allows at most 50 (F-042).
        assert int(dashboard.sent(CATEGORIES)[0].query["quantity"]) == 50
        # The API answers for one day when no timespan is given.
        assert float(dashboard.sent(CATEGORIES)[0].query.get("timespan", DAY)) == DAY

    async def test_a_category_that_leaves_the_list(self, collector, dashboard, published) -> None:
        """It has no usage in the window that the metric describes."""
        dashboard.reply(CATEGORIES, [category(), category("Mail")])
        await collector.collect()
        dashboard.reply(CATEGORIES, [category()])
        await self.next_run(collector)

        for name in ("total_bytes", "downstream_bytes", "upstream_bytes", "percent"):
            assert set(by(published, f"meraki_org_application_usage_{name}", "category")) == {
                "video"
            }


class TestTopUsage(OrganizationBehaviour):
    """The three leaderboards."""

    BOARDS = {
        TOP_CLIENTS: ("meraki_org_top_client_usage_total_bytes", "client_id"),
        TOP_MAKERS: ("meraki_org_top_manufacturer_usage_total_bytes", "manufacturer"),
        TOP_SSIDS: ("meraki_org_top_ssid_usage_total_bytes", "ssid"),
    }

    @pytest.mark.parametrize("operation", BOARDS)
    async def test_usage(self, operation, collector, dashboard, published) -> None:
        """Megabytes over one day."""
        metric, label = self.BOARDS[operation]
        dashboard.reply(operation, [top("a"), top("b", 0.5)])

        await collector.collect()

        assert published.series(metric) == {
            frozenset({("org_id", "1"), (label, "a")}): 18.5 * MB,
            frozenset({("org_id", "1"), (label, "b")}): 0.5 * MB,
        }
        assert float(dashboard.sent(operation)[0].query.get("timespan", DAY)) == DAY

    @pytest.mark.parametrize("operation", BOARDS)
    async def test_leaving_the_list(self, operation, collector, dashboard, published) -> None:
        """The metric is the current top list, so it stays bounded."""
        metric, label = self.BOARDS[operation]
        dashboard.reply(operation, [top("a"), top("b")])
        await collector.collect()
        dashboard.reply(operation, [top("b"), top("c")])
        await self.next_run(collector)

        assert set(by(published, metric, label)) == {"b", "c"}


class TestLicences(OrganizationBehaviour):
    """getOrganizationLicensesOverview and getOrganizationLicenses."""

    async def test_co_termination(self, collector, dashboard, published) -> None:
        """One count for each type, and no list to ask for."""
        await collector.collect()

        assert by(published, "meraki_org_licenses", "license_type", "status") == {
            ("MR-ADV", "OK"): 3,
            ("MT", "OK"): 8,
        }
        assert by(published, "meraki_org_licenses_expiring", "license_type") == {}
        assert dashboard.sent(LICENCE_LIST) == []

    @pytest.mark.parametrize(("days", "expiring"), [(10, True), (60, False)])
    async def test_co_termination_date(
        self, days, expiring, collector, dashboard, published
    ) -> None:
        """All the licences share the date. The default warning is 30 days."""
        dashboard.reply(LICENCES, co_termination(days))

        await collector.collect()

        for kind, count in (("MR-ADV", 3), ("MT", 8)):
            assert published.value("meraki_org_licenses_expiring", license_type=kind) == (
                count if expiring else 0
            )

    async def test_co_termination_after_the_date(self, collector, dashboard, published) -> None:
        """The expiring count does not depend on the status (F-097)."""
        dashboard.reply(LICENCES, {**co_termination(-5, MT=8), "status": "License Expired"})

        await collector.collect()

        assert by(published, "meraki_org_licenses", "license_type", "status") == {
            ("MT", "License Expired"): 8
        }
        assert by(published, "meraki_org_licenses_expiring", "license_type") == {"MT": 8}

    async def test_one_licence_for_each_device(self, collector, dashboard, published) -> None:
        """The overview has no counts, so the list is counted, on every page."""
        dashboard.reply(LICENCES, {"licenseCount": 5, "states": {}})
        dashboard.reply(
            LICENCE_LIST,
            pages=[
                [licence(), licence(days=10), licence(state="expired", days=-5)],
                [licence("MX64-ENT", "expiring", 20), licence("MX64-ENT", "unused", None)],
            ],
        )

        await collector.collect()

        assert by(published, "meraki_org_licenses", "license_type", "status") == {
            ("ENT", "active"): 2,
            ("ENT", "expired"): 1,
            ("MX64-ENT", "expiring"): 1,
            ("MX64-ENT", "unused"): 1,
        }
        # An expired licence is not about to expire.
        assert by(published, "meraki_org_licenses_expiring", "license_type") == {
            "ENT": 1,
            "MX64-ENT": 1,
        }

    async def test_a_licence_without_a_state(self, collector, dashboard, published) -> None:
        """Current behaviour, unconfirmed: it still counts, as Unknown."""
        row = licence()
        del row["state"], row["licenseType"]
        dashboard.reply(LICENCES, {"licenseCount": 1, "states": {}})
        dashboard.reply(LICENCE_LIST, [row])

        await collector.collect()

        assert by(published, "meraki_org_licenses", "license_type", "status") == {
            ("Unknown", "Unknown"): 1
        }

    async def test_licence_states(self, collector, dashboard, published) -> None:
        """An overview with counts by state needs no list (evidence sample 2, #516)."""
        states = {"active": 10, "expired": 2, "expiring": 3, "unused": 2}
        dashboard.reply(
            LICENCES,
            {"licenseCount": 17, "states": {key: {"count": n} for key, n in states.items()}},
        )

        await collector.collect()

        assert by(published, "meraki_org_licenses", "license_type", "status") == {
            ("All", key): count for key, count in states.items()
        }
        assert by(published, "meraki_org_licenses_expiring", "license_type") == {"All": 3}
        assert dashboard.sent(LICENCE_LIST) == []

    async def test_a_state_that_is_gone(self, collector, dashboard, published) -> None:
        """A renewed licence is active and no longer expiring."""
        dashboard.reply(LICENCES, {"licenseCount": 1, "states": {}})
        dashboard.reply(LICENCE_LIST, [licence(state="expiring", days=10)])
        await collector.collect()
        dashboard.reply(LICENCE_LIST, [licence()])
        await self.next_run(collector)

        assert by(published, "meraki_org_licenses", "license_type", "status") == {
            ("ENT", "active"): 1
        }
        assert by(published, "meraki_org_licenses_expiring", "license_type") == {}

    @pytest.mark.parametrize("status", [400, 402, 404])
    async def test_an_organisation_without_this_licensing_is_quiet(
        self, status, collector, dashboard, published
    ) -> None:
        """Evidence sample 2: a subscription organisation refuses the overview."""
        dashboard.reply(LICENCES, {"errors": ["not supported"]}, status=status)
        dashboard.reply(LICENCE_LIST, {"errors": ["not supported"]}, status=status)

        await collector.collect()

        assert published.series("meraki_org_licenses") == {}
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize("operation", [LICENCES, LICENCE_LIST])
    async def test_a_failed_request_is_counted(
        self, operation, collector, dashboard, published
    ) -> None:
        """A refusal is not an organisation without licences."""
        dashboard.reply(LICENCES, {"licenseCount": 1, "states": {}})
        dashboard.reply(LICENCE_LIST, [licence()])
        dashboard.reply(operation, REFUSED, status=403)

        await collector.collect()

        assert published.series("meraki_org_licenses") == {}
        assert sum(published.series(ERRORS).values()) == 1
        assert published.value(COLLECTION, org_id="1") == 0


class TestLicenceWarning(OrganizationBehaviour):
    """docs/config.md: LICENSE_EXPIRATION_WARNING_DAYS."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Warn 90 days ahead."""
        monkeypatch.setenv("MERAKI_EXPORTER_MONITORING__LICENSE_EXPIRATION_WARNING_DAYS", "90")
        return Settings()

    async def test_co_termination(self, collector, dashboard, published) -> None:
        """Sixty days ahead is inside the longer window."""
        dashboard.reply(LICENCES, co_termination(60))

        await collector.collect()

        assert published.value("meraki_org_licenses_expiring", license_type="MT") == 8

    async def test_one_licence_for_each_device(self, collector, dashboard, published) -> None:
        """The same window for the list."""
        dashboard.reply(LICENCES, {"licenseCount": 2, "states": {}})
        dashboard.reply(LICENCE_LIST, [licence(days=60), licence(days=120)])

        await collector.collect()

        assert published.value("meraki_org_licenses_expiring", license_type="ENT") == 1


class TestFirmware(OrganizationBehaviour):
    """getOrganizationFirmwareUpgrades and getOrganizationFirmwareUpgradesByDevice."""

    async def test_events(self, collector, dashboard, published) -> None:
        """Every page is counted, by product and status."""
        dashboard.reply(
            UPGRADES,
            pages=[
                [upgrade(), upgrade(), upgrade("Canceled")],
                [upgrade("Scheduled", "wireless"), upgrade("Started", "wireless")],
            ],
        )

        await collector.collect()

        found = by(published, "meraki_org_firmware_upgrades", "product_type", "status")
        assert {(product, status.lower()): value for (product, status), value in found.items()} == {
            ("switch", "completed"): 2,
            ("switch", "canceled"): 1,
            ("wireless", "scheduled"): 1,
            ("wireless", "started"): 1,
        }
        assert by(published, "meraki_org_firmware_upgrades_pending", "product_type") == {
            "wireless": 2
        }

    async def test_a_finished_upgrade_is_no_longer_pending(
        self, collector, dashboard, published
    ) -> None:
        """Neither the old status nor the pending count stays."""
        dashboard.reply(UPGRADES, [upgrade("Scheduled")])
        await collector.collect()
        dashboard.reply(UPGRADES, [upgrade("Completed")])
        await self.next_run(collector)

        found = by(published, "meraki_org_firmware_upgrades", "status")
        assert {status.lower() for status in found} == {"completed"}
        assert by(published, "meraki_org_firmware_upgrades_pending", "product_type") == {}

    async def test_running_firmware(self, collector, dashboard, published) -> None:
        """One join series for each device. An update replaces it."""
        await collector.collect()
        assert (
            published.series("meraki_device_firmware_info")[
                frozenset({
                    ("org_id", "1"),
                    ("network_id", "N_1"),
                    ("serial", SWITCH),
                    ("model", "MS120-8LP"),
                    ("device_type", "MS"),
                    ("firmware", "switch-15-14"),
                })
            ]
            == 1
        )

        dashboard.reply(DEVICES, [{**FLEET[0], "firmware": "switch-16-1"}])
        await self.next_run(collector)

        firmware = by(published, "meraki_device_firmware_info", "serial", "firmware")
        assert {key for key in firmware if key[0] == SWITCH} == {(SWITCH, "switch-16-1")}

    @pytest.mark.parametrize(
        ("status", "value"), [("Completed", 1), ("Canceled", 1), ("Scheduled", 0), ("Started", 0)]
    )
    async def test_a_network_with_an_upgrade_in_flight(
        self, status, value, collector, dashboard, published
    ) -> None:
        """The metrics page: 0 while an upgrade is scheduled or started."""
        dashboard.reply(BY_DEVICE, [device_upgrade(), device_upgrade(AP, status)])

        await collector.collect()

        assert published.value("meraki_network_firmware_up_to_date", network_id="N_1") == value

    async def test_each_network_has_its_own_state(self, collector, dashboard, published) -> None:
        """A network with neither a switch nor an access point has none."""
        dashboard.reply(NETWORKS, [network(), network("N_2", "Two"), network("N_3", "Three")])
        dashboard.reply(
            DEVICES,
            [
                device(SWITCH, "MS120-8LP", "switch"),
                device(AP, "MR56", "wireless", "N_2"),
                device(SENSOR, "MT14", "sensor", "N_3"),
            ],
        )
        dashboard.reply(BY_DEVICE, pages=[[device_upgrade()], [device_upgrade(AP, "Started")]])

        await collector.collect()

        found = {
            dict(key)["network_id"]: value
            for key, value in published.series("meraki_network_firmware_up_to_date").items()
        }
        assert found == {"N_1": 1, "N_2": 0}

    async def test_a_refused_list_leaves_the_running_firmware(
        self, collector, dashboard, published
    ) -> None:
        """The join series come from the inventory."""
        dashboard.reply(BY_DEVICE, REFUSED, status=403)

        await collector.collect()

        assert len(published.series("meraki_device_firmware_info")) == len(FLEET)

    async def test_no_upgrades(self, collector, dashboard, published) -> None:
        """Nothing scheduled is up to date."""
        dashboard.reply(BY_DEVICE, [])

        await collector.collect()

        assert published.value("meraki_network_firmware_up_to_date", network_id="N_1") == 1


class TestConfiguration(OrganizationBehaviour):
    """Templates, adaptive policy, Early Access and webhooks."""

    async def test_templates(self, collector, dashboard, published) -> None:
        """The templates, and the networks bound to one."""
        dashboard.reply(
            NETWORKS,
            [
                network(isBoundToConfigTemplate=True),
                network("N_2", "Two", isBoundToConfigTemplate=True),
                network("N_3", "Three"),
            ],
        )

        await collector.collect()

        assert published.value("meraki_org_config_templates", org_id="1") == 1
        assert published.value("meraki_org_networks_bound_to_template", org_id="1") == 2

    async def test_no_templates(self, collector, dashboard, published) -> None:
        """An empty list is an answer."""
        dashboard.reply(TEMPLATES, [])

        await collector.collect()

        assert published.value("meraki_org_config_templates", org_id="1") == 0
        assert published.value("meraki_org_networks_bound_to_template", org_id="1") == 0

    async def test_adaptive_policy(self, collector, dashboard, published) -> None:
        """Three of the documented counts."""
        await collector.collect()

        assert published.value("meraki_org_adaptive_policy_groups", org_id="1") == 2
        assert published.value("meraki_org_adaptive_policy_acls", org_id="1") == 3
        assert published.value("meraki_org_adaptive_policy_policies", org_id="1") == 4

    async def test_early_access(self, collector, dashboard, published) -> None:
        """A feature can be limited to some networks, and 0 means the whole organisation."""
        dashboard.reply(
            OPT_INS, [opt_in("has_beta_api", "7"), opt_in("has_new_feature", "8", "N_1", "N_2")]
        )
        scoped = "meraki_org_early_access_opt_in_scoped_networks"

        await collector.collect()

        assert published.series("meraki_org_early_access_opt_in_info") == {
            frozenset({("org_id", "1"), ("feature", name), ("opt_in_id", identifier)}): 1
            for name, identifier in (("has_beta_api", "7"), ("has_new_feature", "8"))
        }
        assert published.value(scoped, feature="has_beta_api") == 0
        assert published.value(scoped, feature="has_new_feature") == 2
        assert published.value("meraki_org_has_beta_api", org_id="1") == 1

    async def test_opting_out(self, collector, dashboard, published) -> None:
        """The metrics page: one series for each active opt-in."""
        dashboard.reply(OPT_INS, [opt_in("has_beta_api", "7", "N_1")])
        await collector.collect()
        dashboard.reply(OPT_INS, [])
        await self.next_run(collector)

        assert published.value("meraki_org_has_beta_api", org_id="1") == 0
        assert by(published, "meraki_org_early_access_opt_in_info", "feature") == {}
        assert by(published, "meraki_org_early_access_opt_in_scoped_networks", "feature") == {}

    async def test_no_early_access(self, collector, dashboard, published) -> None:
        """The metrics page: the beta series reads 0 for an organisation without the opt-in."""
        dashboard.reply(OPT_INS, [])

        await collector.collect()

        assert published.value("meraki_org_has_beta_api", org_id="1") == 0

    async def test_a_delivery_without_an_answer_is_a_failure(
        self, collector, dashboard, published
    ) -> None:
        """The metrics page counts every code outside 2xx as a failure."""
        dashboard.reply(WEBHOOKS, [delivery(None)])

        await collector.collect()

        assert published.series("meraki_org_webhook_deliveries_count") == {
            frozenset({("org_id", "1"), ("status_code", "0")}): 1
        }

    async def test_webhook_deliveries(self, collector, dashboard, published) -> None:
        """The trailing hour on every page, by code. A code that stops reads 0."""
        metric = "meraki_org_webhook_deliveries_count"
        dashboard.reply(WEBHOOKS, pages=[[delivery(), delivery()], [delivery(500), delivery()]])
        await collector.collect()
        assert by(published, metric, "status_code") == {"200": 3, "500": 1}
        assert {float(item.query["timespan"]) for item in dashboard.sent(WEBHOOKS)} == {3600}
        # The largest page that the API allows, to spend fewer requests (#978).
        assert {int(item.query["perPage"]) for item in dashboard.sent(WEBHOOKS)} == {1000}

        dashboard.reply(WEBHOOKS, [delivery()])
        await self.next_run(collector)

        assert by(published, metric, "status_code") == {"200": 1}


class TestWebhookLog(OrganizationBehaviour):
    """docs/observability/otel.md: one record for each delivery attempt."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Switch the channel on for this event."""
        monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__ENABLED", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__ENDPOINT", "http://192.0.2.1:4317")
        monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__EVENTS", '["meraki.org.webhook.delivery"]')
        return Settings()

    async def test_the_address_stays_out(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter
    ) -> None:
        """A webhook address can hold a secret, so only its host is recorded."""
        exported = InMemoryLogRecordExporter()
        collector = OrganizationCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            data_log_emitter=DataLogEmitter(
                settings, registry=CollectorRegistry(), exporter=exported
            ),
        )
        row = {**delivery(500), "url": "https://example.com/secret?token=secret"}
        dashboard.reply(WEBHOOKS, [delivery(), row])

        await collector.collect()

        records = [dict(item.log_record.attributes or {}) for item in exported.get_finished_logs()]
        assert [(item["org.id"], item["network.id"], item["status_code"]) for item in records] == [
            ("1", "N_1", "200"),
            ("1", "N_1", "500"),
        ]
        assert {item["url.host"] for item in records} == {"example.com"}
        assert "secret" not in str(records)

    async def test_delivery_logs_respect_network_scope(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, published
    ) -> None:
        """The metric and OTLP records both omit excluded network deliveries."""
        settings.network_filter.exclude_names = ["Dropped"]
        exported = InMemoryLogRecordExporter()
        collector = OrganizationCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            data_log_emitter=DataLogEmitter(
                settings, registry=CollectorRegistry(), exporter=exported
            ),
        )
        dashboard.reply(NETWORKS, [network(), network("N_2", "Dropped")])
        dashboard.reply(
            WEBHOOKS,
            [delivery(200), delivery(500, "N_2"), {**delivery(404), "networkId": None}],
        )

        await collector.collect()

        records = [dict(item.log_record.attributes or {}) for item in exported.get_finished_logs()]
        assert [(record.get("network.id"), record["status_code"]) for record in records] == [
            ("N_1", "200"),
            (None, "404"),
        ]
        assert by(published, "meraki_org_webhook_deliveries_count", "status_code") == {
            "200": 1,
            "404": 1,
        }


class TestMissingFigures(OrganizationBehaviour):
    """docs/upgrading.md: a series without a reading is absent and does not read 0."""

    left_out = pytest.mark.parametrize(
        ("operation", "body", "absent", "present"),
        [
            *(
                pytest.param(
                    board,
                    [top(BODIES[board][0]["name"], None), top("b")],
                    [],
                    [(metric, 1)],
                    id=board,
                )
                for board, (metric, _) in TestTopUsage.BOARDS.items()
            ),
            pytest.param(
                POLICY,
                {"counts": {"groups": 2, "customAcls": None}},
                ["meraki_org_adaptive_policy_acls", "meraki_org_adaptive_policy_policies"],
                [("meraki_org_adaptive_policy_groups", 1)],
                id="adaptive-policy",
            ),
            pytest.param(
                CAPTURES,
                {"items": [], "meta": {"counts": {"items": {"total": 7}}}},
                ["meraki_org_packetcaptures_remaining"],
                [("meraki_org_packetcaptures", 1)],
                id="packet-captures",
            ),
            pytest.param(
                CATEGORIES,
                [category(upstream=None, percentage=None)],
                [
                    "meraki_org_application_usage_upstream_bytes",
                    "meraki_org_application_usage_percent",
                ],
                [("meraki_org_application_usage_total_bytes", 1)],
                id="categories",
            ),
            pytest.param(
                MODELS,
                {"counts": [{"model": "MR56"}, {"model": "MT14", "total": 2}]},
                [],
                [("meraki_org_devices_by_model", 1)],
                id="models",
            ),
            pytest.param(
                CLIENTS,
                {"counts": {"total": 20}, "usage": {"overall": {"total": 1.0}}},
                ["meraki_org_usage_downstream_bytes", "meraki_org_usage_upstream_bytes"],
                [("meraki_org_clients_count", 1), ("meraki_org_usage_total_bytes", 1)],
                id="clients",
            ),
        ],
    )

    @left_out
    async def test_a_figure_that_is_left_out(
        self, operation, body, absent, present, collector, dashboard, published
    ) -> None:
        """The other figures of the same answer are still published."""
        dashboard.reply(operation, body)

        await collector.collect()

        assert {name: published.series(name) for name in absent} == {name: {} for name in absent}
        assert [(name, len(published.series(name))) for name, _ in present] == present
        assert published.series(ERRORS) == {}

    async def test_a_licence_count_that_goes_is_dropped(
        self, collector, dashboard, published
    ) -> None:
        """The other device types of the same overview are still published."""
        both = {**co_termination(), "licensedDeviceCounts": {"MS": 3, "MR": 2}}
        dashboard.reply(LICENCES, both)
        await collector.collect()
        dashboard.reply(LICENCES, {**both, "licensedDeviceCounts": {"MS": 3, "MR": None}})
        await self.next_run(collector)

        assert by(published, "meraki_org_licenses", "license_type") == {"MS": 3}
        assert published.series(ERRORS) == {}

    @left_out
    async def test_a_figure_that_goes_is_dropped(
        self, operation, body, absent, present, collector, dashboard, published
    ) -> None:
        """An earlier value says nothing about an answer that leaves the figure out."""
        await collector.collect()
        assert all(published.series(name) for name in absent)
        dashboard.reply(operation, body)
        await self.next_run(collector)

        assert {name: published.series(name) for name in absent} == {name: {} for name in absent}
        assert [(name, len(published.series(name))) for name, _ in present] == present


class TestNetworkFilter(OrganizationBehaviour):
    """docs/config.md: an excluded network is not collected."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude N_2 by name."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_NAMES", "Dropped")
        return Settings()

    async def test_meraki_counts_only_the_allowed_networks(self, collector, dashboard) -> None:
        """Two answers are totals, so the request names the networks (F-098)."""
        dashboard.reply(NETWORKS, [network(), network("N_2", "Dropped")])

        await collector.collect()

        for operation in (MODELS, CAPTURES):
            assert [item.query["networkIds"] for item in dashboard.sent(operation)] == [["N_1"]]

    @pytest.mark.parametrize(
        ("operation", "metrics"),
        [
            pytest.param(MODELS, ("meraki_org_devices_by_model",), id="models"),
            pytest.param(
                CAPTURES,
                ("meraki_org_packetcaptures", "meraki_org_packetcaptures_remaining"),
                id="captures",
            ),
        ],
    )
    async def test_empty_filter_never_requests_org_totals(
        self, operation, metrics, collector, dashboard, published
    ) -> None:
        """If the last included network is renamed, the SDK must not request unscoped totals."""
        await collector.collect()
        assert all(published.series(metric) for metric in metrics)
        requests = dashboard.sent(operation)
        assert [item.query["networkIds"] for item in requests] == [["N_1"]]

        dashboard.reply(NETWORKS, [network(name="Dropped")])
        await self.next_run(collector)

        assert dashboard.sent(operation) == requests, (
            "Empty network filter sent an org-wide request"
        )
        assert all(not published.series(metric) for metric in metrics)

    async def test_rows_of_an_excluded_network_are_dropped(
        self, collector, dashboard, published
    ) -> None:
        """Organisation-wide answers include every network."""
        dashboard.reply(
            NETWORKS,
            [
                network(tags=["a"]),
                network("N_2", "Dropped", tags=["b"], isBoundToConfigTemplate=True),
            ],
        )
        dashboard.reply(DEVICES, [FLEET[0], device(AP, "MR56", "wireless", "N_2")])
        dashboard.reply(
            AVAILABILITIES, [availability(), availability("offline", "wireless", AP, "N_2")]
        )
        dashboard.reply(HISTORY, [transition("online"), transition("offline", place="N_2")])
        dashboard.reply(UPGRADES, [upgrade(), upgrade("Scheduled", "wireless", "N_2")])
        dashboard.reply(BY_DEVICE, [device_upgrade(), device_upgrade(AP, "Scheduled")])

        await collector.collect()

        assert published.value("meraki_org_networks", org_id="1") == 1
        assert published.value("meraki_org_networks_bound_to_template", org_id="1") == 0
        for metric in (
            "meraki_network_info",
            "meraki_network_tag_info",
            "meraki_device_firmware_info",
            "meraki_network_firmware_up_to_date",
        ):
            assert set(by(published, metric, "network_id")) == {"N_1"}
        assert by(published, "meraki_org_devices", "device_type") == {"MS": 1}
        assert by(published, "meraki_org_devices_availability", "status") == {"online": 1}
        assert by(published, "meraki_org_devices_availability_changes_count", "status") == {
            "online": 1
        }
        assert set(by(published, "meraki_org_firmware_upgrades", "product_type")) == {"switch"}
        assert by(published, "meraki_org_firmware_upgrades_pending", "product_type") == {}

    async def test_clients_of_an_excluded_network_are_dropped(
        self, collector, dashboard, published
    ) -> None:
        """Each client row names its network."""
        dashboard.reply(NETWORKS, [network(), network("N_2", "Dropped")])
        dashboard.reply(TOP_CLIENTS, [top("kept"), top("dropped", place="N_2")])

        await collector.collect()

        assert set(by(published, "meraki_org_top_client_usage_total_bytes", "client_id")) == {
            "kept"
        }

    async def test_deliveries_for_an_excluded_network_are_dropped(
        self, collector, dashboard, published
    ) -> None:
        """A delivery that names no network belongs to the organisation and counts."""
        dashboard.reply(NETWORKS, [network(), network("N_2", "Dropped")])
        dashboard.reply(
            WEBHOOKS,
            [delivery(200), delivery(500, "N_2"), {**delivery(404), "networkId": None}],
        )

        await collector.collect()

        assert by(published, "meraki_org_webhook_deliveries_count", "status_code") == {
            "200": 1,
            "404": 1,
        }


FAILURES = [
    pytest.param(403, REFUSED, id="403"),
    pytest.param(200, BROKEN, id="exhausted-retries"),
    pytest.param(200, "text", id="wrong-type"),
]


class TestFailures(OrganizationBehaviour):
    """An operation that fails must say nothing and must not stop the others."""

    @pytest.mark.parametrize("operation", FAMILIES)
    @pytest.mark.parametrize(("status", "body"), FAILURES)
    async def test_a_failure_is_counted_and_spares_the_rest(
        self, operation, status, body, collector, dashboard, published
    ) -> None:
        """Only the family of the failed operation is absent."""
        dashboard.reply(operation, body, status=status)

        await collector.collect()

        absent = {name for name, metric in FAMILIES.items() if not published.series(metric)}
        assert absent == {operation}
        assert sum(published.series(ERRORS).values()) == 1
        assert published.value(COLLECTION, org_id="1") == 0

    @pytest.mark.parametrize("operation", FAMILIES)
    @pytest.mark.parametrize(("status", "body"), FAILURES)
    async def test_a_later_failure_does_not_change_the_last_value(
        self, operation, status, body, collector, dashboard, published
    ) -> None:
        """A failure is not a measurement of 0."""
        await collector.collect()
        before = published.series(FAMILIES[operation])
        dashboard.reply(operation, body, status=status)
        await self.next_run(collector)

        assert before
        assert published.series(FAMILIES[operation]) == before

    @pytest.mark.parametrize("operation", FAMILIES)
    @pytest.mark.parametrize("status", [402, 404])
    async def test_an_unavailable_operation_is_quiet(
        self, operation, status, collector, dashboard, published
    ) -> None:
        """docs/upgrading.md: an endpoint that answers 402 or 404 adds nothing here."""
        dashboard.reply(operation, {"errors": ["Not available"]}, status=status)

        await collector.collect()

        assert published.series(FAMILIES[operation]) == {}
        assert published.series(ERRORS) == {}
        assert published.value(COLLECTION, org_id="1") == 1

    @pytest.mark.parametrize(
        "operation",
        [API_USAGE, CLIENTS, HISTORY, OPT_INS, UPGRADES, BY_DEVICE, WEBHOOKS],
    )
    async def test_a_500_mentioning_404_on_sub_collector_is_counted(
        self, operation, collector, dashboard, published
    ) -> None:
        """HTTP status decides unavailability: 500 with 404 in the body is still a failure."""
        dashboard.reply(operation, {"errors": ["Request 404 failed"]}, status=500)

        await collector.collect()

        assert published.series(FAMILIES[operation]) == {}
        assert sum(published.series(ERRORS).values()) == 1
        assert published.value(COLLECTION, org_id="1") == 0

    @pytest.mark.parametrize(
        "operation",
        [API_USAGE, CLIENTS, HISTORY, OPT_INS, UPGRADES, BY_DEVICE, WEBHOOKS],
    )
    @pytest.mark.parametrize("status", [402, 404])
    async def test_an_unavailable_sub_collector_logs_debug_without_traceback(
        self, operation, status, collector, dashboard, published, force_debug_log_capture
    ) -> None:
        """Unavailable sub-collector endpoints log debug with org context and emit no error."""
        dashboard.reply(operation, {"errors": ["Not available"]}, status=status)

        with capture_logs() as logs:
            await collector.collect()

        assert published.series(FAMILIES[operation]) == {}
        assert published.series(ERRORS) == {}
        assert published.value(COLLECTION, org_id="1") == 1
        assert not any(event.get("exc_info") for event in logs)
        assert any(
            event.get("log_level") == "debug"
            and event.get("org_id") == "1"
            and event.get("org_name") == "Org"
            and "available" in str(event.get("event", "")).lower()
            for event in logs
        )
        if operation == API_USAGE:
            assert dashboard.sent(REQUEST_LOG) == []

    @pytest.mark.parametrize("operation", [POLICY, TOP_CLIENTS, TOP_MAKERS, TOP_SSIDS])
    async def test_a_refusal_for_this_kind_of_organisation_is_quiet(
        self, operation, collector, dashboard, published
    ) -> None:
        """Current behaviour, unconfirmed: these four read a 400 as not available."""
        dashboard.reply(operation, {"errors": ["Not supported"]}, status=400)

        await collector.collect()

        assert published.series(FAMILIES[operation]) == {}
        assert published.series(ERRORS) == {}
        assert published.value(COLLECTION, org_id="1") == 1

    async def test_a_run_that_collects_nothing_fails(self, collector, dashboard, published) -> None:
        """The success time must not advance when every request failed (#509)."""
        for operation in BODIES:
            dashboard.reply(operation, REFUSED, status=403)

        with pytest.raises(NothingCollectedError):
            await collector.collect()

        assert published.value(COLLECTION, org_id="1") == 0
        assert published.series(SUCCESS) == {}

    async def test_an_organisation_that_keeps_failing_is_left_alone(
        self, collector, settings, dashboard, published
    ) -> None:
        """docs/config.md: MAX_CONSECUTIVE_FAILURES. A run that skips everything is no success."""
        dashboard.reply(TEMPLATES, REFUSED, status=403)
        for _ in range(settings.monitoring.max_consecutive_failures):
            await self.next_run(collector)
        asked = len(dashboard.sent(TEMPLATES))

        with pytest.raises(NothingCollectedError):
            await self.next_run(collector)

        assert len(dashboard.sent(TEMPLATES)) == asked
        assert published.value(COLLECTION, org_id="1") == 0

    async def test_the_request_log_is_not_needed_for_the_counts(
        self, collector, dashboard, published
    ) -> None:
        """A second request reads the log of requests. Its failure is counted and costs nothing."""
        dashboard.reply(REQUEST_LOG, REFUSED, status=403)

        await collector.collect()

        assert published.value("meraki_org_api_requests_count", org_id="1") == 5
        assert sum(published.series(ERRORS).values()) == 1
        assert published.value(COLLECTION, org_id="1") == 1

    async def test_one_refused_organisation_leaves_the_others(
        self, collector, dashboard, published
    ) -> None:
        """Each organisation has its own status."""
        dashboard.reply("getOrganizations", [{"id": "1", "name": "A"}, {"id": "2", "name": "B"}])
        for operation in BODIES:
            dashboard.reply(operation, REFUSED, status=403, organizationId="2")

        await collector.collect()

        assert published.value(COLLECTION, org_id="1") == 1
        assert published.value(COLLECTION, org_id="2") == 0
        for metric in FAMILIES.values():
            assert {dict(key)["org_id"] for key in published.series(metric)} == {"1"}


class TestSchedule(OrganizationBehaviour):
    """docs/observability/scheduler.md, with the scheduler that production gives the collector."""

    # Endpoint group: its operations and a metric that shows it.
    GROUPS = {
        "org_availabilities": ([AVAILABILITIES], FAMILIES[AVAILABILITIES]),
        "org_availability_history": ([HISTORY], FAMILIES[HISTORY]),
        "org_api_usage": ([API_USAGE], FAMILIES[API_USAGE]),
        "org_client_overview": ([CLIENTS], FAMILIES[CLIENTS]),
        "org_device_model_overview": ([MODELS], FAMILIES[MODELS]),
        "org_packet_captures": ([CAPTURES], FAMILIES[CAPTURES]),
        "org_app_usage": ([CATEGORIES], FAMILIES[CATEGORIES]),
        "org_firmware": ([UPGRADES], FAMILIES[UPGRADES]),
        "org_licenses": ([LICENCES], FAMILIES[LICENCES]),
        "org_config_templates": ([TEMPLATES], FAMILIES[TEMPLATES]),
        "org_adaptive_policy": ([POLICY], FAMILIES[POLICY]),
        "org_top_usage": ([TOP_CLIENTS, TOP_MAKERS, TOP_SSIDS], FAMILIES[TOP_CLIENTS]),
        "org_webhook_logs": ([WEBHOOKS], FAMILIES[WEBHOOKS]),
        "org_firmware_compliance": ([BY_DEVICE], FAMILIES[BY_DEVICE]),
        "org_early_access": ([OPT_INS], FAMILIES[OPT_INS]),
    }

    @pytest.fixture
    def scheduler(self, collector, settings, rate_limiter) -> EndpointScheduler:
        """Register the collector as the manager does."""
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(collector.get_endpoint_groups())
        collector.scheduler = scheduler
        return scheduler

    async def test_every_group_is_covered_here(self, collector) -> None:
        """A new endpoint group needs a row in the table above."""
        assert {str(group.name) for group in collector.get_endpoint_groups()} == set(self.GROUPS)

    async def test_the_declared_floors(self, collector) -> None:
        """No page lists the floors. They bound what each group may spend (#617, #630)."""
        found = {str(group.name): group.floor_seconds for group in collector.get_endpoint_groups()}

        assert found == {
            **dict.fromkeys(self.GROUPS, 900),
            "org_availabilities": 120,
            "org_availability_history": 300,
            "org_api_usage": 300,
            "org_client_overview": 300,
            "org_webhook_logs": 300,
            "org_licenses": 1800,
            "org_app_usage": 3600,
        }

    async def test_nothing_is_asked_twice_within_the_interval(
        self, collector, scheduler, dashboard
    ) -> None:
        """Each operation once, also when the collector wakes again at once."""
        await collector.collect()
        await collector.collect()

        assert {name: len(dashboard.sent(name)) for name in FAMILIES} == dict.fromkeys(FAMILIES, 1)

    @pytest.mark.parametrize("group", GROUPS)
    async def test_a_failed_group_is_retried_early(
        self, group, collector, scheduler, settings, dashboard
    ) -> None:
        """The others wait for their interval."""
        for operation in self.GROUPS[group][0]:
            dashboard.reply(operation, REFUSED, status=403)

        await collector.collect()

        for name in self.GROUPS:
            due = scheduler.seconds_until_due([EndpointGroupName(name)])
            interval = scheduler.interval_for(EndpointGroupName(name))
            spacing = min(settings.scheduler.failure_retry_seconds, interval)
            expected = spacing if name == group else interval * 0.9
            assert due == pytest.approx(expected, abs=20), name

    async def test_a_failed_licence_list_is_retried_early(
        self, collector, scheduler, settings, dashboard
    ) -> None:
        """The overview alone is not a run when the counts come from the list."""
        dashboard.reply(LICENCES, {"licenseCount": 1, "states": {}})
        dashboard.reply(LICENCE_LIST, REFUSED, status=403)

        await collector.collect()

        due = scheduler.seconds_until_due([EndpointGroupName.ORG_LICENSES])
        assert due <= settings.scheduler.failure_retry_seconds

    @pytest.mark.parametrize("failed", [TOP_CLIENTS, TOP_MAKERS, TOP_SSIDS])
    async def test_one_leaderboard_is_a_run(self, failed, collector, scheduler, dashboard) -> None:
        """A partial success advances the clock."""
        dashboard.reply(failed, REFUSED, status=403)

        await collector.collect()

        assert scheduler.seconds_until_due([EndpointGroupName.ORG_TOP_USAGE]) > 300

    @pytest.mark.parametrize("group", GROUPS)
    async def test_series_live_as_long_as_their_group(
        self,
        group,
        collector,
        scheduler,
        dashboard,
        published,
        settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """docs/config.md: a series lives for its group's interval times the TTL multiplier."""
        metric = self.GROUPS[group][1]
        collector.expiration_manager = expiration = MetricExpirationManager(settings)
        lifetime = (
            scheduler.interval_for(EndpointGroupName(group))
            * settings.monitoring.metric_ttl_multiplier
        )
        await collector.collect()
        alive = []
        wall = time.time
        for age in (lifetime - 60, lifetime + 60):
            monkeypatch.setattr(time, "time", lambda age=age: wall() + age)
            await expiration._cleanup_expired_metrics()
            alive.append(bool(published.series(metric)))

        assert alive == [True, False]

    async def test_the_network_count_expires(
        self, collector, settings, published, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An organisation that is no longer read does not keep its count for ever."""
        collector.expiration_manager = expiration = MetricExpirationManager(settings)
        await collector.collect()
        wall = time.time
        monkeypatch.setattr(time, "time", lambda: wall() + DAY)
        await expiration._cleanup_expired_metrics()

        assert published.series("meraki_org_networks") == {}


class TestAvailabilityProfile(OrganizationBehaviour):
    """The profile that keeps priority 1 only."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Select priority 1."""
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__PROFILE", "availability")
        return Settings()

    async def test_only_availability_is_asked(
        self, collector, settings, rate_limiter, dashboard
    ) -> None:
        """docs/observability/scheduler.md: the other groups have a lower priority."""
        collector.scheduler = scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(collector.get_endpoint_groups())

        await collector.collect()

        assert {name for name in FAMILIES if dashboard.sent(name)} == {AVAILABILITIES}


class _HTTPError(Exception):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"HTTP {status}")


def _stub_sub_collection_steps(
    monkeypatch: pytest.MonkeyPatch,
    collector: OrganizationCollector,
    handlers: dict[str, Callable[[str, str], Any]] | None = None,
    default_factory: Callable[[str], Callable[[str, str], Any]] | None = None,
) -> None:
    """Replace all 17 organization sub-collection step targets on ``collector``."""
    step_targets: list[tuple[str, object, str]] = [
        ("api_metrics", collector, "api_usage_collector"),
        ("network_metrics", collector, "_collect_network_metrics"),
        ("device_metrics", collector, "_collect_device_metrics"),
        ("device_counts_by_model", collector, "_collect_device_counts_by_model"),
        ("device_availability_metrics", collector, "_collect_device_availability_metrics"),
        ("device_availability_changes_metrics", collector, "device_availability_history_collector"),
        ("firmware_metrics", collector, "firmware_collector"),
        ("license_metrics", collector, "license_collector"),
        ("client_overview", collector, "client_overview_collector"),
        ("packet_capture_metrics", collector, "_collect_packet_capture_metrics"),
        ("application_usage_metrics", collector, "_collect_application_usage_metrics"),
        ("config_templates", collector, "_collect_config_templates"),
        ("adaptive_policy", collector, "_collect_adaptive_policy"),
        ("top_usage_metrics", collector, "top_usage_collector"),
        ("webhook_logs_metrics", collector, "webhook_logs_collector"),
        ("firmware_compliance_metrics", collector, "firmware_collector"),
        ("early_access_metrics", collector, "early_access_collector"),
    ]
    replaced_objects: dict[str, MagicMock] = {}
    for step_name, owner, attr in step_targets:
        if handlers and step_name in handlers:
            fn = handlers[step_name]
        elif default_factory is not None:
            fn = default_factory(step_name)
        else:
            fn = AsyncMock(return_value=StepResult())

        if attr.startswith("_collect_"):
            monkeypatch.setattr(owner, attr, fn)
        elif step_name == "firmware_compliance_metrics":
            fw_mock = replaced_objects.setdefault("firmware_collector", MagicMock())
            fw_mock.collect_compliance = fn
            monkeypatch.setattr(owner, "firmware_collector", fw_mock)
        elif step_name == "firmware_metrics":
            fw_mock = replaced_objects.setdefault("firmware_collector", MagicMock())
            fw_mock.collect = fn
            monkeypatch.setattr(owner, "firmware_collector", fw_mock)
        else:
            sub_mock = MagicMock()
            sub_mock.collect = fn
            monkeypatch.setattr(owner, attr, sub_mock)


class TestLoad(OrganizationBehaviour):
    """Bounded concurrency, ordering, and error isolation across org sub-collections (#1364)."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Allow three due sub-collections in flight at once."""
        monkeypatch.setenv("MERAKI_EXPORTER_API__CONCURRENCY_LIMIT", "3")
        return Settings()

    async def test_due_sub_collections_run_concurrently_within_limit(
        self, collector, dashboard, settings
    ) -> None:
        """AC1: At least two due steps run concurrently and never exceed api.concurrency_limit."""
        dashboard.pause = 0.03

        await collector.collect()

        assert 2 <= dashboard.most_at_once <= settings.api.concurrency_limit

    @pytest.mark.parametrize("limit", [2, 3])
    async def test_sub_collection_step_concurrency_probe(
        self, limit: int, collector, settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """AC1: Deterministic in-flight probe hits the concurrency limit without exceeding it."""
        settings.api.concurrency_limit = limit
        in_flight = 0
        peak_in_flight = 0

        def make_probe(_name: str) -> Callable[[str, str], Any]:
            async def _probe(_org_id: str, _org_name: str) -> StepResult:
                nonlocal in_flight, peak_in_flight
                in_flight += 1
                peak_in_flight = max(peak_in_flight, in_flight)
                try:
                    await asyncio.sleep(0)
                    return StepResult()
                finally:
                    in_flight -= 1

            return _probe

        _stub_sub_collection_steps(monkeypatch, collector, default_factory=make_probe)

        failed, succeeded, categories = await collector._run_org_sub_collections("1", "Org")

        assert failed == []
        assert succeeded == 17
        assert categories == []
        assert peak_in_flight == limit

    async def test_mixed_outcomes_preserve_declaration_order_and_categories(
        self, collector, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """AC2: Mixed success, 404, 401, and raised outcomes keep exact order and semantics."""
        tracked: list[ErrorCategory] = []
        monkeypatch.setattr(collector, "_track_error", tracked.append)

        async def api_401(_org_id: str, _org_name: str) -> StepResult:
            # Complete after later steps to catch completion-order bugs.
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            raise _HTTPError(401)

        async def network_not_available(_org_id: str, _org_name: str) -> StepResult:
            return StepResult(ErrorCategory.API_NOT_AVAILABLE)

        async def history_local_only(_org_id: str, _org_name: str) -> StepResult:
            await asyncio.sleep(0)
            raise CollectorError("history error", ErrorCategory.API_AUTH_ERROR)

        async def firmware_404(_org_id: str, _org_name: str) -> StepResult:
            raise _HTTPError(404)

        async def license_client_error(_org_id: str, _org_name: str) -> StepResult:
            raise CollectorError("license error", ErrorCategory.API_CLIENT_ERROR)

        async def webhooks_local_only(_org_id: str, _org_name: str) -> StepResult:
            raise CollectorError("webhook error", ErrorCategory.API_SERVER_ERROR)

        async def early_access_raised(_org_id: str, _org_name: str) -> StepResult:
            raise RuntimeError("unexpected failure")

        handlers: dict[str, Callable[[str, str], Any]] = {
            "api_metrics": api_401,
            "network_metrics": network_not_available,
            "device_availability_changes_metrics": history_local_only,
            "firmware_metrics": firmware_404,
            "license_metrics": license_client_error,
            "webhook_logs_metrics": webhooks_local_only,
            "early_access_metrics": early_access_raised,
        }
        _stub_sub_collection_steps(monkeypatch, collector, handlers=handlers)

        failed, succeeded, categories = await collector._run_org_sub_collections("1", "Org")

        assert failed == [
            "api_metrics",
            "device_availability_changes_metrics",
            "license_metrics",
            "webhook_logs_metrics",
            "early_access_metrics",
        ]
        assert succeeded == 10
        assert categories == [
            ErrorCategory.API_AUTH_ERROR,
            ErrorCategory.UNKNOWN,
            ErrorCategory.API_CLIENT_ERROR,
            ErrorCategory.UNKNOWN,
            ErrorCategory.UNKNOWN,
        ]
        assert len(tracked) == 2
        assert set(tracked) == {ErrorCategory.API_AUTH_ERROR, ErrorCategory.UNKNOWN}

    async def test_failing_steps_do_not_cancel_or_hide_other_metrics_under_concurrency(
        self, collector, dashboard, published
    ) -> None:
        """AC3: One or more failing steps under concurrency never cancel or hide other metrics."""
        dashboard.pause = 0.02
        dashboard.reply(TEMPLATES, REFUSED, status=403)
        dashboard.reply(CAPTURES, BROKEN, status=200)
        dashboard.reply(POLICY, {"errors": ["Not found"]}, status=404)
        dashboard.reply(WEBHOOKS, {"errors": ["Unauthorized"]}, status=401)

        await collector.collect()

        absent = {name for name, metric in FAMILIES.items() if not published.series(metric)}
        assert absent == {TEMPLATES, CAPTURES, POLICY, WEBHOOKS}
        assert published.value(COLLECTION, org_id="1") == 0
