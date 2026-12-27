"""What the device collector publishes, taken from the Meraki API pages and the metrics reference.

Operation pages are under https://developer.cisco.com/meraki/api-v1/, for example
get-organization-devices-availabilities. "Metrics page" means docs/metrics/metrics.md.
"""

from __future__ import annotations

import asyncio
import math
import time
from datetime import UTC, datetime
from typing import Any

import pytest
from prometheus_client import REGISTRY
from pydantic import SecretStr
from structlog.testing import capture_logs

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.core.api_facade import run_sdk_semaphore
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import (
    CollectorError,
    ErrorCategory,
    NothingCollectedError,
)
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.network_filter import NetworkFilter
from meraki_dashboard_exporter.core.org_health import OrgHealthTracker
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName, EndpointScheduler
from meraki_dashboard_exporter.core.webhook_handler import WebhookHandler, WebhookOutcome
from meraki_dashboard_exporter.services.inventory import OrganizationInventory
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

UP = "meraki_device_up"
INFO = "meraki_device_status_info"
TOTAL = "meraki_device_memory_total_bytes"
USED = "meraki_device_memory_used_bytes"
FREE = "meraki_device_memory_free_bytes"
PERCENT = "meraki_device_memory_usage_percent"

AVAILABILITIES = "getOrganizationDevicesAvailabilities"
MEMORY = "getOrganizationDevicesSystemMemoryUsageHistoryByInterval"

SWITCH = "Q2XX-0000-0001"
AP = "Q2XX-0000-0002"

# The body the SDK returns when its retries run out.
EXHAUSTED = {"errors": ["Reached retry limit"]}


def device(
    serial: str = SWITCH,
    model: str = "MS120-8LP",
    product: str = "switch",
    network: str = "N_1",
    name: str | None = "Core",
) -> dict[str, Any]:
    """Build one getOrganizationDevices row."""
    return {
        "serial": serial,
        "model": model,
        "productType": product,
        "networkId": network,
        "name": name,
        "mac": "02:00:00:00:00:01",
        "tags": [],
    }


def row(
    serial: str = SWITCH, status: str | None = "online", network: str = "N_1"
) -> dict[str, Any]:
    """Build one getOrganizationDevicesAvailabilities row."""
    return {"serial": serial, "status": status, "network": {"id": network}, "tags": []}


def interval(
    used: tuple[int | None, int | None, int | None] = (100, 150, 120),
    free: tuple[int | None, int | None, int | None] = (200, 260, 220),
    percent: int | None = 40,
) -> dict[str, Any]:
    """Build one memory interval from (minimum, maximum, median) in kB."""
    names = ("minimum", "maximum", "median")
    return {
        "startTs": "2026-01-01T00:00:00Z",
        "endTs": "2026-01-01T00:05:00Z",
        "memory": {
            "used": {**dict(zip(names, used, strict=True)), "percentages": {"maximum": percent}},
            "free": dict(zip(names, free, strict=True)),
        },
    }


def memory(
    *intervals: dict[str, Any],
    serial: str = SWITCH,
    provisioned: int | None = 400,
    network: str = "N_1",
) -> dict[str, Any]:
    """Build one memory history item."""
    return {
        "serial": serial,
        "model": "MS120-8LP",
        "name": "Core",
        "network": {"id": network, "name": "Site", "tags": []},
        "provisioned": provisioned,
        "used": {"median": None},
        "free": {"median": None},
        "intervals": list(intervals),
    }


def serve(
    dashboard: FakeDashboard,
    devices: list[dict[str, Any]],
    rows: list[dict[str, Any]] | None = None,
    networks: tuple[str, ...] = ("N_1",),
) -> None:
    """Serve one organisation. By default every device is online."""
    kinds = sorted({item["productType"] for item in devices})
    dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
    dashboard.reply(
        "getOrganizationNetworks",
        [
            {"id": item, "name": f"Site {item}", "productTypes": kinds, "tags": []}
            for item in networks
        ],
    )
    dashboard.reply("getOrganizationDevices", devices)
    if rows is None:
        rows = [row(item["serial"], network=item["networkId"]) for item in devices]
    dashboard.reply(AVAILABILITIES, rows)
    dashboard.reply(MEMORY, {"items": []})


class DeviceBehaviour(CollectorBehaviourTest):
    """Runs the real device collector."""

    collector_class = DeviceCollector


class TestAvailability(DeviceBehaviour):
    """meraki_device_up and meraki_device_status_info."""

    @pytest.mark.parametrize(
        ("status", "up"), [("online", 1), ("offline", 0), ("alerting", 0), ("dormant", 0)]
    )
    async def test_every_documented_status(
        self, collector, dashboard, published, status: str, up: int
    ) -> None:
        """The metrics page defines 1 as online; the status label is the API's own value."""
        serve(dashboard, [device()], [row(status=status)])

        await collector.collect()

        assert published.series(UP) == {
            frozenset(
                {
                    "org_id": "1",
                    "network_id": "N_1",
                    "serial": SWITCH,
                    "model": "MS120-8LP",
                    "device_type": "MS",
                }.items()
            ): up
        }
        assert published.series(INFO) == {
            frozenset(
                {
                    "org_id": "1",
                    "network_id": "N_1",
                    "serial": SWITCH,
                    "name": "Core",
                    "model": "MS120-8LP",
                    "device_type": "MS",
                    "status": status,
                }.items()
            ): 1
        }

    @pytest.mark.parametrize("rows", [[], [row(status=None)], [{"serial": SWITCH}]])
    async def test_device_without_a_status_is_not_offline(
        self, collector, dashboard, published, rows: list[dict[str, Any]]
    ) -> None:
        """docs/upgrading.md: a device with no availability row or status is skipped."""
        serve(dashboard, [device(), device(AP, "MR56", "wireless")], [*rows, row(AP)])

        await collector.collect()

        assert published.value(UP, serial=SWITCH) is None
        assert published.value(INFO, serial=SWITCH) is None
        assert published.value(UP, serial=AP) == 1

    async def test_lost_row_keeps_the_last_value(
        self, collector, dashboard, published, inventory
    ) -> None:
        """docs/upgrading.md: both series keep their last value when a row goes missing."""
        serve(dashboard, [device()])
        await collector.collect()
        dashboard.reply(AVAILABILITIES, [])
        await inventory.invalidate()

        await collector.collect()

        assert published.value(UP, serial=SWITCH) == 1
        assert published.value(INFO, serial=SWITCH, status="online") == 1

    @pytest.mark.parametrize(
        ("after", "status"),
        [
            (device(name="Renamed"), "online"),
            (device(), "offline"),
            (device(network="N_2"), "online"),
        ],
        ids=["rename", "status", "network"],
    )
    async def test_changed_device_has_one_info_series(
        self, collector, dashboard, published, inventory, after: dict[str, Any], status: str
    ) -> None:
        """docs/stability.md: a superseded info series goes in the same pass."""
        serve(dashboard, [device()], networks=("N_1", "N_2"))
        await collector.collect()
        serve(dashboard, [after], [row(status=status)], networks=("N_1", "N_2"))
        await inventory.invalidate()

        await collector.collect()

        (labels,) = [dict(key) for key in published.series(INFO)]
        assert (labels["name"], labels["network_id"], labels["status"]) == (
            after["name"],
            after["networkId"],
            status,
        )

    async def test_unnamed_device_is_published(self, collector, dashboard, published) -> None:
        """A device without a name still has its state."""
        serve(dashboard, [device(name=None)])

        await collector.collect()

        assert published.value(UP, serial=SWITCH) == 1
        assert published.value(INFO, serial=SWITCH) == 1

    async def test_all_pages_are_read(self, collector, dashboard, published) -> None:
        """Both operations page with Link headers."""
        serve(dashboard, [device()])
        dashboard.reply(
            "getOrganizationDevices", pages=[[device()], [device(AP, "MR56", "wireless")]]
        )
        dashboard.reply(AVAILABILITIES, pages=[[row()], [row(AP, "offline")]])

        await collector.collect()

        assert published.value(UP, serial=SWITCH) == 1
        assert published.value(UP, serial=AP) == 0

    async def test_organisation_without_devices(self, collector, dashboard, published) -> None:
        """An empty device list is a valid answer, not a failure."""
        serve(dashboard, [])

        await collector.collect()

        assert published.series(UP) == {}
        assert published.series("io_m7kni_exporter_collector_errors_total") == {}

    async def test_failed_network_list_leaves_device_state(
        self, collector, dashboard, published
    ) -> None:
        """The availabilities page gives serial and status, so device state needs no network list."""
        serve(dashboard, [device()], [row(status="offline")])
        dashboard.reply("getOrganizationNetworks", EXHAUSTED)
        dashboard.reply(MEMORY, {"items": [memory(interval())]})
        dashboard.reply(PORTS, ports(SWITCH))

        await collector.collect()

        assert published.value(UP, serial=SWITCH) == 0
        assert published.value(INFO, serial=SWITCH, status="offline") == 1
        assert published.value(TOTAL, serial=SWITCH) == 400 * 1024
        assert published.value("meraki_ms_port_status", serial=SWITCH) == 1

    @pytest.mark.parametrize("answer", [EXHAUSTED, "404"], ids=["exhausted-retries", "404"])
    async def test_failed_request_is_not_an_outage(
        self, collector, dashboard, published, answer: Any
    ) -> None:
        """No answer about availability says nothing about the devices; memory still publishes."""
        serve(dashboard, [device()])
        if answer == "404":
            dashboard.reply(AVAILABILITIES, {"errors": ["Not found"]}, status=404)
        else:
            dashboard.reply(AVAILABILITIES, answer)
        dashboard.reply(MEMORY, {"items": [memory(interval())]})

        await collector.collect()

        assert published.series(UP) == {}
        assert published.series(INFO) == {}
        assert published.value(TOTAL, serial=SWITCH) == 400 * 1024

    async def test_null_uptime_publishes_no_series_and_logs_no_exception(
        self, collector, dashboard, published, isolated_registry
    ) -> None:
        """A device payload with null uptimeInSeconds publishes no uptime series or error."""
        item = device(model="MT10", product="sensor")
        item["uptimeInSeconds"] = None
        serve(dashboard, [item])

        with capture_logs() as logs:
            await collector.collect()

        assert published.value(UP, serial=SWITCH) == 1
        assert published.value(INFO, serial=SWITCH, status="online") == 1
        assert not any(
            "uptime" in family.name for family in isolated_registry.collect() if family.samples
        )
        assert not any(event.get("log_level") == "error" or event.get("exc_info") for event in logs)


class TestNetworkFilter(DeviceBehaviour):
    """MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS, docs/config.md."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude network N_2."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", '["N_2"]')
        return Settings()

    @pytest.fixture
    def inventory(self, dashboard, settings: Settings, rate_limiter) -> OrganizationInventory:
        """Build the inventory with its filter, as the manager does."""
        return OrganizationInventory(
            dashboard.api,
            settings,
            rate_limiter=rate_limiter,
            network_filter=NetworkFilter(settings.network_filter),
        )

    async def test_excluded_network_publishes_nothing(
        self, collector, dashboard, published
    ) -> None:
        """Org-wide answers include excluded networks, so their rows are dropped."""
        serve(
            dashboard,
            [device(), device(AP, "MR56", "wireless", network="N_2")],
            networks=("N_1", "N_2"),
        )
        dashboard.reply(
            MEMORY,
            {
                "items": [
                    memory(interval()),
                    memory(interval(), serial=AP, network="N_2"),
                ]
            },
        )

        await collector.collect()

        for metric in (UP, INFO, TOTAL, PERCENT):
            assert published.value(metric, serial=SWITCH) is not None
            assert published.value(metric, serial=AP) is None
        for metric in (USED, FREE):
            assert {dict(key)["serial"] for key in published.series(metric)} == {SWITCH}


class TestMemory(DeviceBehaviour):
    """The memory gauges, from kB fields the metrics page says are scaled by 1024."""

    async def test_values_and_labels(self, collector, dashboard, published) -> None:
        """Sizes are bytes and the percentage is unscaled.

        Only the peak use and the lowest free figure are published, as stat "max" and "min". That
        choice is current behaviour, unconfirmed: no page says which statistics appear.
        """
        serve(dashboard, [device()])
        dashboard.reply(MEMORY, {"items": [memory(interval())]})

        await collector.collect()

        labels = {
            "org_id": "1",
            "network_id": "N_1",
            "serial": SWITCH,
            "model": "MS120-8LP",
            "device_type": "MS",
        }
        assert published.series(TOTAL) == {frozenset(labels.items()): 400 * 1024}
        assert published.series(PERCENT) == {frozenset(labels.items()): 40}
        assert published.series(USED) == {frozenset({**labels, "stat": "max"}.items()): 150 * 1024}
        assert published.series(FREE) == {frozenset({**labels, "stat": "min"}.items()): 200 * 1024}

    async def test_most_recent_interval_is_used(self, collector, dashboard, published) -> None:
        """The operation page: "with the most recent snapshot first"."""
        serve(dashboard, [device()])
        older = interval(used=(1, 1, 1), free=(2, 2, 2), percent=3)
        dashboard.reply(MEMORY, {"items": [memory(interval(), older, older)]})

        await collector.collect()

        assert published.value(PERCENT, serial=SWITCH) == 40
        assert published.value(USED, serial=SWITCH, stat="max") == 150 * 1024
        assert published.value(FREE, serial=SWITCH, stat="min") == 200 * 1024

    async def test_device_without_memory_data(self, collector, dashboard, published) -> None:
        """Real sensors answer provisioned null and no intervals (tests/harness/corpus)."""
        serve(dashboard, [device(), device(AP, "MT14", "sensor")])
        dashboard.reply(
            MEMORY, {"items": [memory(serial=AP, provisioned=None), memory(interval())]}
        )

        await collector.collect()

        for metric in (TOTAL, USED, FREE, PERCENT):
            assert {dict(key)["serial"] for key in published.series(metric)} == {SWITCH}

    @pytest.mark.parametrize(
        ("item", "missing"),
        [
            (memory(interval(), provisioned=None), {TOTAL}),
            (memory(interval(used=(100, None, 120))), {USED}),
            (memory(interval(free=(None, 260, 220))), {FREE}),
            (memory(interval(percent=None)), {PERCENT}),
            (memory({"memory": {"used": None, "free": {"minimum": 200}}}), {USED, PERCENT}),
            (memory({"memory": {"used": {"maximum": 1}, "free": None}}), {FREE, PERCENT}),
            (
                memory({"memory": {"used": {"maximum": 1, "percentages": None}}}),
                {FREE, PERCENT},
            ),
            (memory({"memory": None}), {USED, FREE, PERCENT}),
            (memory({"startTs": "2026-01-01T00:00:00Z"}), {USED, FREE, PERCENT}),
            ({**memory(), "intervals": None}, {USED, FREE, PERCENT}),
            ({"serial": SWITCH, "network": {"id": "N_1"}}, {TOTAL, USED, FREE, PERCENT}),
        ],
        ids=[
            "provisioned",
            "used-maximum",
            "free-minimum",
            "percentage",
            "used",
            "free",
            "percentages",
            "memory",
            "no-memory",
            "intervals",
            "bare-row",
        ],
    )
    async def test_missing_figure_hides_only_itself(
        self, collector, dashboard, published, item: dict[str, Any], missing: set[str]
    ) -> None:
        """A null or absent figure is never 0, and the next device is still read."""
        serve(dashboard, [device(), device(AP, "MR56", "wireless")])
        dashboard.reply(MEMORY, {"items": [item, memory(interval(), serial=AP)]})

        await collector.collect()

        for metric in (TOTAL, USED, FREE, PERCENT):
            assert (published.value(metric, serial=SWITCH) is None) is (metric in missing), metric
            assert published.value(metric, serial=AP) is not None

    async def test_zero_is_a_reading(self, collector, dashboard, published) -> None:
        """Zero is a valid integer and is published."""
        serve(dashboard, [device()])
        dashboard.reply(
            MEMORY,
            {"items": [memory(interval(used=(0, 0, 0), free=(0, 0, 0), percent=0))]},
        )

        await collector.collect()

        assert list(published.series(USED).values()) == [0]
        assert list(published.series(FREE).values()) == [0]
        assert published.value(PERCENT, serial=SWITCH) == 0

    async def test_all_pages_are_read(self, collector, dashboard, published) -> None:
        """The page size limit is 20, so any real fleet has several pages."""
        serve(dashboard, [device(), device(AP, "MS250-24P")])
        dashboard.reply(
            MEMORY,
            pages=[
                {"items": [memory(interval())]},
                {"items": [memory(interval(), serial=AP, provisioned=800)]},
            ],
        )

        await collector.collect()

        assert published.value(TOTAL, serial=SWITCH) == 400 * 1024
        assert published.value(TOTAL, serial=AP) == 800 * 1024
        assert 3 <= int(dashboard.sent(MEMORY)[0].query["perPage"]) <= 20

    @pytest.mark.parametrize(
        ("body", "status"),
        [(EXHAUSTED, 200), ({"errors": ["Not found"]}, 404)],
        ids=["exhausted-retries", "404"],
    )
    async def test_failure_leaves_availability(
        self, collector, dashboard, published, body: dict[str, Any], status: int
    ) -> None:
        """A failed memory request costs only the memory series."""
        serve(dashboard, [device()])
        dashboard.reply(MEMORY, body, status=status)

        await collector.collect()

        assert published.value(UP, serial=SWITCH) == 1
        for metric in (TOTAL, USED, FREE, PERCENT):
            assert published.series(metric) == {}

    @pytest.mark.parametrize("operation", [AVAILABILITIES, MEMORY])
    async def test_failure_is_an_exporter_error(
        self, collector, dashboard, published, operation: str
    ) -> None:
        """The metrics page: io_m7kni_exporter_collector_errors_total counts collector errors."""
        serve(dashboard, [device()])
        dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        errors = published.value(
            "io_m7kni_exporter_collector_errors_total",
            io_m7kni_exporter_collector_name="DeviceCollector",
            error_type="validation",
        )
        assert errors == 1


class TestOrganisations(DeviceBehaviour):
    """Several organisations behind one key."""

    @pytest.fixture
    def tracker(self) -> OrgHealthTracker:
        """Back an organisation off after two failures."""
        return OrgHealthTracker(max_consecutive_failures=2)

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, tracker
    ) -> DeviceCollector:
        """Build the collector with a health tracker, as the manager does."""
        return DeviceCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            org_health_tracker=tracker,
        )

    @staticmethod
    def serve_two(dashboard: FakeDashboard) -> None:
        """Serve one switch in organisation 1 and one access point in organisation 2."""
        serve(dashboard, [device()])
        dashboard.reply(
            "getOrganizations", [{"id": "1", "name": "Org"}, {"id": "2", "name": "Other"}]
        )
        dashboard.reply(
            "getOrganizationDevices", [device(AP, "MR56", "wireless")], organizationId="2"
        )
        dashboard.reply(AVAILABILITIES, [row(AP)], organizationId="2")
        dashboard.reply(
            MEMORY,
            {"items": [memory(interval(), serial=AP)]},
            organizationId="2",
        )

    async def test_each_has_its_own_series(self, collector, dashboard, published) -> None:
        """Series carry the organisation that owns the device."""
        self.serve_two(dashboard)

        await collector.collect()

        owners = {(dict(key)["org_id"], dict(key)["serial"]) for key in published.series(UP)}
        assert owners == {("1", SWITCH), ("2", AP)}
        assert published.value(TOTAL, org_id="2", serial=AP) == 400 * 1024
        assert published.value(TOTAL, org_id="1") is None

    async def test_ms_pacing_after_partial_discovery(
        self, collector, dashboard, inventory, monkeypatch
    ) -> None:
        """A failed inventory is not a departure, but a complete empty one is."""
        monkeypatch.setattr(time, "time", lambda: 1_800_000_000.0)
        packets = "getDeviceSwitchPortsStatusesPackets"
        serve(dashboard, [device()])
        dashboard.reply("getOrganizations", [{"id": "1"}, {"id": "2"}])
        dashboard.reply(packets, [])
        other = [device("other-switch", network="N_2")]
        dashboard.reply(AVAILABILITIES, [row("other-switch", network="N_2")], organizationId="2")

        async def cycle(second: list[dict[str, Any]], *, failed: bool = False) -> list[str]:
            dashboard.reply(
                "getOrganizationDevices",
                EXHAUSTED if failed else [device()],
                status=403 if failed else 200,
                organizationId="1",
            )
            dashboard.reply("getOrganizationDevices", second, organizationId="2")
            await inventory.invalidate()
            start = len(dashboard.sent(packets))
            await collector.collect()
            return sorted(request.path["serial"] for request in dashboard.sent(packets)[start:])

        assert await cycle(other) == sorted([SWITCH, "other-switch"])
        assert await cycle(other, failed=True) == []
        # The first switch recovers before its interval. The second leaves, so
        # its presence in the partial cycle must not keep its timer alive.
        assert await cycle([]) == []
        assert await cycle(other) == ["other-switch"]

    async def test_departed_mx_mv_pacing(self, collector, dashboard, inventory) -> None:
        """Only a complete fleet inventory can retire shared pacing keys."""
        dashboard.reply("getOrganizations", [{"id": "1"}, {"id": "2"}])
        dashboard.reply("getOrganizationNetworks", [])
        dashboard.reply(AVAILABILITIES, [])
        dashboard.reply(
            "getOrganizationDevices",
            [device("router", "MX67", "appliance"), device("camera", "MV12", "camera")],
            organizationId="2",
        )
        mx, mv = collector.mx_collector, collector.mv_collector
        fw = mx.firewall_collector
        groups = (
            ((mx.performance, mx.dhcp_subnets), "router", "old-router"),
            ((mv.analytics, mv.sense), "camera", "old-camera"),
            ((fw.firewall, fw.security, fw.nat, fw.vlan, fw._appliance_settings), "N_1", "N_2"),
        )
        for timers, live, departed in groups:
            for timer in timers:
                timer.done(live)
                timer.done(departed)

        original = [
            device("old-router", "MX67", "appliance", "N_2"),
            device("old-camera", "MV12", "camera", "N_2"),
        ]
        for body, status in ((original, 200), (EXHAUSTED, 403), ([{"model": "MX67"}], 200)):
            dashboard.reply("getOrganizationDevices", body, status=status, organizationId="1")
            await inventory.invalidate()
            await collector.collect()
            for timers, live, departed in groups:
                for timer in timers:
                    assert set(timer.stamps) == {live, departed}

        dashboard.reply("getOrganizationDevices", [], organizationId="1")
        await inventory.invalidate()
        await collector.collect()
        for timers, live, _ in groups:
            for timer in timers:
                assert set(timer.stamps) == {live}, "departed pacing key survived full inventory"

    async def test_failing_organisation_backs_off_alone(
        self, collector, dashboard, published, inventory
    ) -> None:
        """docs/troubleshooting.md: repeated failure stops requests for that organisation only."""
        self.serve_two(dashboard)
        for operation in ("getOrganizationDevices", AVAILABILITIES, MEMORY):
            dashboard.reply(operation, {"errors": ["Forbidden"]}, status=403, organizationId="1")

        for _ in range(4):
            await inventory.invalidate()
            await collector.collect()

        requests = [
            item.path["organizationId"] for item in dashboard.sent("getOrganizationDevices")
        ]
        assert requests.count("2") == 4
        assert requests.count("1") == 2
        assert published.value(UP, org_id="2", serial=AP) == 1

    async def test_success_clears_the_failure_count(self, collector, dashboard, inventory) -> None:
        """MERAKI_EXPORTER_COLLECTORS__MAX_CONSECUTIVE_FAILURES counts consecutive failures."""
        self.serve_two(dashboard)
        refused = {"errors": ["Forbidden"]}

        for body, status in ((refused, 403), ([device()], 200), (refused, 403), (refused, 403)):
            dashboard.reply("getOrganizationDevices", body, status=status, organizationId="1")
            await inventory.invalidate()
            await collector.collect()

        requests = [
            item.path["organizationId"] for item in dashboard.sent("getOrganizationDevices")
        ]
        assert requests.count("1") == 4

    async def test_nothing_collected_is_a_failed_run(self, collector, dashboard, inventory) -> None:
        """#509: every organisation failing, or waiting out its backoff, is not a success."""
        serve(dashboard, [device()])
        dashboard.reply("getOrganizationDevices", {"errors": ["Forbidden"]}, status=403)

        for failed, skipped in ((1, 0), (1, 0), (0, 1)):
            await inventory.invalidate()
            with pytest.raises(NothingCollectedError) as raised:
                await collector.collect()
            assert (raised.value.failed, raised.value.skipped_backoff) == (failed, skipped)

    async def test_processing_error_fails_run_without_backoff(
        self, collector, dashboard, published, inventory
    ) -> None:
        """#1445: an unexpected device-processing error fails the cycle without org backoff."""
        serve(dashboard, [device()])
        dashboard.reply(
            "getOrganizationDevices",
            [{"model": "MS120-8LP", "productType": "switch", "networkId": "N_1"}],
        )

        for _ in range(3):
            await inventory.invalidate()
            with pytest.raises(NothingCollectedError) as raised:
                await collector.collect()
            assert (raised.value.failed, raised.value.skipped_backoff) == (1, 0)

        assert len(dashboard.sent("getOrganizationDevices")) == 3
        labels = {"io_m7kni_exporter_collector_name": "DeviceCollector"}
        assert (
            published.value("io_m7kni_exporter_collector_last_success_timestamp_seconds", **labels)
            is None
        )
        assert (
            published.value(
                "io_m7kni_exporter_collector_errors_total", error_type="unknown", **labels
            )
            == 3
        )
        assert (
            published.value(
                "io_m7kni_exporter_collector_errors_total",
                error_type="NothingCollectedError",
                **labels,
            )
            == 3
        )

    async def test_organisation_list_failure_is_a_failed_run(self, collector, dashboard) -> None:
        """#509: without a list of organisations there is nothing to publish."""
        dashboard.reply("getOrganizations", EXHAUSTED)

        with pytest.raises(CollectorError):
            await collector.collect()

    async def test_no_organisations(self, collector, dashboard, published) -> None:
        """An empty list of organisations is a valid answer."""
        dashboard.reply("getOrganizations", [])

        await collector.collect()

        assert published.series(UP) == {}


class TestWebhook(DeviceBehaviour):
    """The webhook fast path in docs/data-freshness.md."""

    @staticmethod
    def deliver(collector: DeviceCollector, alert: str, serial: str) -> None:
        """Send one signed webhook through the exporter's own handler."""
        settings = Settings()
        settings.webhooks.shared_secret = SecretStr("s" * 32)
        handler = WebhookHandler(settings, device_state_applier=collector)
        result = handler.process_webhook({
            "version": "0.1",
            "sharedSecret": "s" * 32,
            "sentAt": datetime.now(UTC).isoformat(),
            "occurredAt": datetime.now(UTC).isoformat(),
            "organizationId": "1",
            "organizationName": "Org",
            "organizationUrl": "https://dashboard.example/o/1",
            "networkId": "N_1",
            "networkName": "Site",
            "deviceSerial": serial,
            "alertId": "1",
            "alertType": "APs went down",
            "alertTypeId": alert,
            "alertData": {},
        })
        assert result.outcome is WebhookOutcome.ACCEPTED

    async def test_down_until_the_next_poll(
        self, collector, dashboard, published, inventory
    ) -> None:
        """stopped_reporting sets 0 at once and the next poll restores 1."""
        serve(dashboard, [device(), device(AP, "MR56", "wireless")])
        await collector.collect()

        self.deliver(collector, "stopped_reporting", AP)

        assert published.value(UP, serial=AP) == 0
        assert published.value(UP, serial=SWITCH) == 1

        await inventory.invalidate()
        await collector.collect()
        assert published.value(UP, serial=AP) == 1

    async def test_recovery_event_changes_nothing(self, collector, dashboard, published) -> None:
        """started_reporting is deliberately not wired."""
        serve(dashboard, [device()], [row(status="offline")])
        await collector.collect()

        self.deliver(collector, "started_reporting", SWITCH)

        assert published.value(UP, serial=SWITCH) == 0

    async def test_removed_device_is_forgotten(
        self, collector, dashboard, published, inventory
    ) -> None:
        """A device that left the organisation is no longer known from a poll."""
        serve(dashboard, [device(), device(AP, "MR56", "wireless")])
        await collector.collect()
        serve(dashboard, [device()])
        await inventory.invalidate()
        await collector.collect()

        self.deliver(collector, "stopped_reporting", AP)

        assert published.value(UP, serial=AP) == 1

    async def test_unknown_serial_is_ignored(self, collector, dashboard, published) -> None:
        """Only a device known from a poll can be flipped."""
        serve(dashboard, [device()])
        await collector.collect()

        self.deliver(collector, "stopped_reporting", AP)

        assert {dict(key)["serial"] for key in published.series(UP)} == {SWITCH}


class TestSchedule(DeviceBehaviour):
    """docs/observability/scheduler.md and docs/config.md."""

    @pytest.fixture
    def expiration(self, settings: Settings) -> MetricExpirationManager:
        """Track series lifetimes."""
        return MetricExpirationManager(settings)

    @pytest.fixture
    def collector(
        self,
        dashboard,
        settings: Settings,
        isolated_registry,
        inventory: OrganizationInventory,
        rate_limiter,
        expiration: MetricExpirationManager,
    ) -> DeviceCollector:
        """Build the collector with the real scheduler."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(DeviceCollector.endpoint_groups)
        return DeviceCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
            expiration_manager=expiration,
        )

    async def test_group_waits_for_its_interval(self, collector, dashboard, inventory) -> None:
        """A group that just succeeded is not due again."""
        serve(dashboard, [device()])
        dashboard.reply(MEMORY, {"items": [memory(interval())]})
        await collector.collect()
        await inventory.invalidate()

        await collector.collect()

        assert len(dashboard.sent(AVAILABILITIES)) == 1
        assert len(dashboard.sent(MEMORY)) == 1

    @pytest.mark.parametrize(
        ("operation", "group"),
        [(AVAILABILITIES, "device_availability"), (MEMORY, "device_memory")],
    )
    async def test_failure_is_counted(
        self, collector, dashboard, operation: str, group: str
    ) -> None:
        """meraki_exporter_scheduler_group_failures_total names the group that failed."""
        serve(dashboard, [device()])
        dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        other = {"device_availability", "device_memory"} - {group}
        assert exporter.value(failures, group=group) == 1
        assert exporter.value(succeeded, group=group) is None
        assert exporter.value(failures, group=other.pop()) is None

    async def test_failed_availability_is_retried(
        self, collector, dashboard, published, inventory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#629: a failure leaves the group due, so the next run after the retry gap asks again."""
        serve(dashboard, [device()])
        dashboard.reply(AVAILABILITIES, EXHAUSTED)
        await collector.collect()
        dashboard.reply(AVAILABILITIES, [row()])
        await inventory.invalidate()
        clock = time.monotonic
        monkeypatch.setattr(time, "monotonic", lambda: clock() + 121)

        await collector.collect()

        assert published.value(UP, serial=SWITCH) == 1

    async def test_webhook_keeps_the_polled_lifetime(
        self, collector, dashboard, published, expiration, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#614: a flipped series expires like a polled one."""
        serve(dashboard, [device()])
        await collector.collect()
        lifetime = 120 * Settings().monitoring.metric_ttl_multiplier
        start = time.time()
        TestWebhook.deliver(collector, "stopped_reporting", SWITCH)

        monkeypatch.setattr(time, "time", lambda: start + lifetime + 60)
        await expiration._cleanup_expired_metrics()

        assert published.series(UP) == {}

    @pytest.mark.parametrize(
        ("group", "operations"),
        [
            ("device_availability", {AVAILABILITIES: 1000}),
            ("device_memory", {MEMORY: 20}),
            ("mr_wireless_clients", {"getOrganizationWirelessClientsOverviewByDevice": 1000}),
            ("mr_ssid_status", {"getOrganizationWirelessSsidsStatusesByDevice": 500}),
            ("ms_port_status", {"getOrganizationSwitchPortsStatusesBySwitch": 20}),
            (
                "ms_port_usage",
                {
                    "getOrganizationSwitchPortsUsageHistoryByDeviceByInterval": 50,
                    "getOrganizationSwitchPortsClientsOverviewByDevice": 20,
                },
            ),
        ],
    )
    async def test_demand_matches_the_pages_read(
        self, collector, dashboard, inventory, group: str, operations: dict[str, int]
    ) -> None:
        """The estimated demand is the page count of a run divided by the interval.

        The page size is the one the request asks for, or the operation page's default of 1000.
        """
        serve(dashboard, [device(), device(AP, "MR56", "wireless")])
        dashboard.reply(USAGE, {"items": []})
        await collector.collect()
        for operation, size in operations.items():
            assert int(dashboard.sent(operation)[0].query.get("perPage", 1000)) == size
        kind = {"mr": 0, "ms": 1}.get(group[:2])
        fleet = [
            device(f"Q2XX-{index:04}-{number}", model, product)
            for number, (model, product) in enumerate((("MR56", "wireless"), ("MS120", "switch")))
            for index in range(1001)
        ]
        serve(dashboard, fleet)
        await inventory.invalidate()

        collector.scheduler.resolve(await inventory.get_org_shape("1"))

        exporter = PublishedMetrics(REGISTRY)
        calls = exporter.value(
            "meraki_exporter_scheduler_estimated_demand_rps", group=group
        ) * exporter.value("meraki_exporter_scheduler_interval_seconds", group=group)
        count = len(fleet) if kind is None else 1001
        assert calls == pytest.approx(sum(math.ceil(count / size) for size in operations.values()))

    @pytest.mark.parametrize(
        ("group", "networks", "devices", "expected_calls"),
        [
            (
                "mx_ha",
                tuple(f"N_{index}" for index in range(1001)),
                [device("Q2XX-0000-0003", "MX68", "appliance")],
                2.0,
            ),
            (
                "mg_cellular_config",
                ("N_1",),
                [
                    device(f"Q2XX-{index:04}-0001", "MG41", "cellularGateway")
                    for index in range(1001)
                ],
                4.0,
            ),
        ],
        ids=["mx-ha-networks", "mg-cellular-config-devices"],
    )
    async def test_mx_ha_and_mg_cellular_config_demand_scales_with_pages(
        self,
        collector,
        dashboard,
        inventory,
        group: str,
        networks: tuple[str, ...],
        devices: list[dict[str, Any]],
        expected_calls: float,
    ) -> None:
        """Multi-page fleets scale MX_HA by appliance networks and MG_CELLULAR_CONFIG by 2x cellular pages."""
        serve(dashboard, devices, networks=networks)

        collector.scheduler.resolve(await inventory.get_org_shape("1"))

        exporter = PublishedMetrics(REGISTRY)
        calls = exporter.value(
            "meraki_exporter_scheduler_estimated_demand_rps", group=group
        ) * exporter.value("meraki_exporter_scheduler_interval_seconds", group=group)
        assert calls == pytest.approx(expected_calls)

    @pytest.mark.parametrize(
        ("setting", "group"),
        [
            ("ms_port_usage_interval", "ms_port_usage"),
            ("ms_packet_stats_interval", "ms_packet_stats"),
        ],
    )
    async def test_port_interval_settings(
        self, collector, dashboard, inventory, settings: Settings, setting: str, group: str
    ) -> None:
        """MERAKI_EXPORTER_API__MS_PORT_USAGE_INTERVAL and MS_PACKET_STATS_INTERVAL in config.md."""
        setattr(settings.api, setting, 1234)
        serve(dashboard, [device()])

        collector.scheduler.resolve(await inventory.get_org_shape("1"))

        exporter = PublishedMetrics(REGISTRY)
        assert exporter.value("meraki_exporter_scheduler_interval_seconds", group=group) == 1234

    @pytest.mark.parametrize("joins", [False, True], ids=["same-switches", "switch-joins"])
    async def test_port_usage_is_read_for_every_switch_when_due(
        self,
        collector,
        dashboard,
        published,
        inventory,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        joins: bool,
    ) -> None:
        """docs/observability/scheduler.md: a group runs again after 0.9 of its interval.

        One request answers for every switch, so a due run refreshes all of them, whether or not a
        switch has joined since the last one.
        """
        settings.api.ms_port_usage_interval = 1000
        serve(dashboard, [device()])
        dashboard.reply(USAGE, usage((SWITCH, "N_1", 2.0)))
        dashboard.reply("getOrganizationSwitchPortsClientsOverviewByDevice", {"items": []})
        collector.scheduler.resolve(await inventory.get_org_shape("1"))
        await collector.collect()
        assert published.value("meraki_ms_poe_total_energy_joules", serial=SWITCH) == 2 * 3600

        serve(dashboard, [device(), device(AP)] if joins else [device()])
        dashboard.reply(USAGE, usage((SWITCH, "N_1", 5.0), (AP, "N_1", 3.0)))
        await inventory.invalidate()
        wall, steady = time.time, time.monotonic
        monkeypatch.setattr(time, "time", lambda: wall() + 950)
        monkeypatch.setattr(time, "monotonic", lambda: steady() + 950)

        await collector.collect()

        assert published.value("meraki_ms_poe_total_energy_joules", serial=SWITCH) == 5 * 3600

    async def test_availability_profile(
        self, collector, dashboard, published, settings: Settings
    ) -> None:
        """The availability profile runs priority 1 only."""
        settings.collectors.profile = "availability"
        serve(dashboard, [device()])

        await collector.collect()

        assert published.value(UP, serial=SWITCH) == 1
        assert dashboard.sent(MEMORY) == []
        assert dashboard.sent("getOrganizationSwitchPortsStatusesBySwitch") == []

    @pytest.mark.parametrize(
        ("group", "metrics"),
        [
            ("device_availability", (UP, INFO)),
            ("device_memory", (TOTAL, USED, FREE, PERCENT)),
        ],
    )
    async def test_series_outlive_one_missed_poll(
        self,
        collector,
        dashboard,
        published,
        inventory,
        expiration,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        group: str,
        metrics: tuple[str, ...],
    ) -> None:
        """A series lives for its group's interval times metric_ttl_multiplier."""
        settings.scheduler.group_interval_overrides = {
            "device_availability": 1000,
            "device_memory": 4000,
        }
        settings.monitoring.metric_ttl_multiplier = 3.0
        serve(dashboard, [device()])
        dashboard.reply(MEMORY, {"items": [memory(interval())]})
        collector.scheduler.resolve(await inventory.get_org_shape("1"))
        await collector.collect()
        lifetime = 3 * settings.scheduler.group_interval_overrides[group]
        start = time.time()

        monkeypatch.setattr(time, "time", lambda: start + lifetime - 60)
        await expiration._cleanup_expired_metrics()
        assert all(published.series(metric) for metric in metrics)

        monkeypatch.setattr(time, "time", lambda: start + lifetime + 60)
        await expiration._cleanup_expired_metrics()
        assert not any(published.series(metric) for metric in metrics)


def ports(serial: str) -> dict[str, Any]:
    """Answer one connected port."""
    return {
        "items": [
            {
                "serial": serial,
                "model": "MS120-8LP",
                "name": "Core",
                "network": {"id": "N_1", "name": "Site"},
                "ports": [
                    {
                        "portId": "1",
                        "enabled": True,
                        "status": "Connected",
                        "isUplink": False,
                        "errors": [],
                        "warnings": [],
                        "speed": "1 Gbps",
                        "duplex": "full",
                    }
                ],
            }
        ],
        "meta": {"counts": {"items": {"total": 1, "remaining": 0}}},
    }


def clients(serial: str) -> dict[str, Any]:
    """Answer seven online wireless clients."""
    return {
        "items": [
            {"network": {"id": "N_1"}, "serial": serial, "counts": {"byStatus": {"online": 7}}}
        ],
        "meta": {"counts": {"items": {"total": 1, "remaining": 0}}},
    }


def uplinks(serial: str) -> list[dict[str, Any]]:
    """Answer one active uplink, for an appliance or a cellular gateway."""
    return [
        {
            "networkId": "N_1",
            "serial": serial,
            "model": "MX68",
            "lastReportedAt": "2026-01-01T00:00:00Z",
            "highAvailability": {"enabled": False, "role": "primary"},
            "uplinks": [{"interface": "wan1", "status": "active"}],
        }
    ]


def usage(*switches: tuple[str, str, float]) -> dict[str, Any]:
    """Answer the energy one port used, as (serial, network, watt-hours)."""
    return {
        "items": [
            {
                "serial": serial,
                "model": "MS120-8LP",
                "network": {"id": network},
                "ports": [{"portId": "1", "intervals": [{"energy": {"usage": {"total": energy}}}]}],
            }
            for serial, network, energy in switches
        ]
    }


PORTS = "getOrganizationSwitchPortsStatusesBySwitch"
USAGE = "getOrganizationSwitchPortsUsageHistoryByDeviceByInterval"
NETWORK_POE = "meraki_ms_poe_network_total_energy_joules"
CLIENTS = "getOrganizationWirelessClientsOverviewByDevice"
APPLIANCE = "getOrganizationApplianceUplinkStatuses"
GATEWAY = "getOrganizationCellularGatewayUplinkStatuses"


class TestFamilies(DeviceBehaviour):
    """Each product family reaches its own collector. docs/support-matrix.md gives the routing."""

    @pytest.mark.parametrize(
        ("model", "product", "operation", "body", "metric", "value"),
        [
            ("MS120-8LP", "switch", PORTS, ports, "meraki_ms_port_status", 1),
            ("C9300-24T", "switch", PORTS, ports, "meraki_ms_port_status", 1),
            ("MR56", "wireless", CLIENTS, clients, "meraki_mr_clients_connected", 7),
            ("CW9166I", "wireless", CLIENTS, clients, "meraki_mr_clients_connected", 7),
            ("MX68", "appliance", APPLIANCE, uplinks, "meraki_mx_uplink_info", 1),
            ("Z4", "appliance", APPLIANCE, uplinks, "meraki_mx_uplink_info", 1),
            ("VMX-S", "appliance", APPLIANCE, uplinks, "meraki_mx_uplink_info", 1),
            ("MG41", "cellularGateway", GATEWAY, uplinks, "meraki_mg_uplink_status_info", 1),
        ],
    )
    async def test_model_reaches_its_family(
        self,
        collector,
        dashboard,
        published,
        model: str,
        product: str,
        operation: str,
        body: Any,
        metric: str,
        value: int,
    ) -> None:
        """Older, Catalyst, Z and virtual models all publish their family's metrics."""
        serve(dashboard, [device(model=model, product=product)])
        dashboard.reply(operation, body(SWITCH))

        await collector.collect()

        assert published.value(metric, org_id="1", network_id="N_1", serial=SWITCH) == value

    async def test_each_access_point_has_its_own_series(
        self, collector, dashboard, published
    ) -> None:
        """#669: client counts of two access points never share a series."""
        serve(dashboard, [device(model="MR56", product="wireless"), device(AP, "MR46", "wireless")])
        body = clients(SWITCH)
        body["items"] += clients(AP)["items"]
        body["items"][1]["counts"] = {"byStatus": {"online": 3}}
        dashboard.reply(CLIENTS, body)

        await collector.collect()

        assert published.value("meraki_mr_clients_connected", serial=SWITCH) == 7
        assert published.value("meraki_mr_clients_connected", serial=AP) == 3

    async def test_network_poe_is_the_sum_of_its_switches(
        self, collector, dashboard, published
    ) -> None:
        """energy.usage.total is in watt-hours; a watt-hour is 3600 joules."""
        third = "Q2XX-0000-0003"
        serve(
            dashboard,
            [device(), device(AP), device(third, network="N_2")],
            networks=("N_1", "N_2"),
        )
        dashboard.reply(USAGE, usage((SWITCH, "N_1", 2.0), (AP, "N_1", 3.0), (third, "N_2", 10.0)))
        dashboard.reply("getOrganizationSwitchPortsClientsOverviewByDevice", {"items": []})

        await collector.collect()

        assert published.series(NETWORK_POE) == {
            frozenset({"org_id": "1", "network_id": "N_1"}.items()): 5 * 3600,
            frozenset({"org_id": "1", "network_id": "N_2"}.items()): 10 * 3600,
        }

    async def test_network_poe_is_absent_when_the_request_failed(
        self, collector, dashboard, published
    ) -> None:
        """No answer about energy is not zero energy.

        The operation page gives energy.usage.total only in an answer. The switch's own series,
        meraki_ms_poe_total_energy_joules, is already absent in this case.
        """
        serve(dashboard, [device()])
        dashboard.reply(PORTS, ports(SWITCH))
        dashboard.reply(USAGE, EXHAUSTED)

        await collector.collect()

        assert published.series("meraki_ms_poe_total_energy_joules") == {}
        assert published.series(NETWORK_POE) == {}

    async def test_switch_by_switch(self, collector, dashboard, published, settings) -> None:
        """MERAKI_EXPORTER_API__MS_PORT_STATUS_USE_ORG_ENDPOINT=false reads each switch."""
        settings.api.ms_port_status_use_org_endpoint = False
        serve(dashboard, [device(), device(AP)])
        for serial, energy in ((SWITCH, 2.0), (AP, 3.0)):
            dashboard.reply(
                "getDeviceSwitchPortsStatuses",
                [
                    {
                        **ports(serial)["items"][0]["ports"][0],
                        "poe": {"isAllocated": True},
                        "powerUsageInWh": energy,
                    }
                ],
                serial=serial,
            )

        await collector.collect()

        assert dashboard.sent(PORTS) == []
        assert published.value("meraki_ms_port_status", serial=SWITCH) == 1
        assert published.value("meraki_ms_port_status", serial=AP) == 1
        assert published.value(NETWORK_POE, network_id="N_1") == 5 * 3600

    async def test_packet_counters(self, collector, dashboard, published) -> None:
        """Packet counters are read switch by switch."""
        serve(dashboard, [device()])
        dashboard.reply(PORTS, ports(SWITCH))
        dashboard.reply(
            "getDeviceSwitchPortsStatusesPackets",
            [
                {
                    "portId": "1",
                    "packets": [
                        {
                            "desc": "Total",
                            "total": 30,
                            "sent": 20,
                            "recv": 10,
                            "ratePerSec": {"total": 3, "sent": 2, "recv": 1},
                        }
                    ],
                }
            ],
        )

        await collector.collect()

        assert published.value("meraki_ms_port_packets_count", direction="total") == 30

    @pytest.mark.parametrize("model", ["MX68", "Z4", "VMX-S"])
    async def test_firewall_rules_of_appliance_networks(
        self, collector, dashboard, published, model: str
    ) -> None:
        """Rules are read for networks with an appliance, and for no other network.

        The rule_type value "L3" is current behaviour, unconfirmed: the metrics page does not name it.
        """
        serve(
            dashboard,
            [device(model=model, product="appliance"), device(AP, network="N_2")],
            networks=("N_1", "N_2"),
        )
        rule = {"comment": "", "policy": "deny", "protocol": "any", "srcCidr": "Any"}
        dashboard.reply(
            "getNetworkApplianceFirewallL3FirewallRules",
            {
                "rules": [
                    {**rule, "destCidr": "192.0.2.0/24"},
                    {**rule, "comment": "Default rule", "policy": "allow", "destCidr": "Any"},
                ]
            },
        )

        await collector.collect()

        assert published.value("meraki_mx_firewall_rules", network_id="N_1", rule_type="L3") == 1
        assert published.value("meraki_mx_firewall_rules", network_id="N_2") is None

    async def test_camera(self, collector, dashboard, published) -> None:
        """Cameras are read one by one."""
        serve(dashboard, [device(model="MV12", product="camera")])
        dashboard.reply(
            "getDeviceCameraSense",
            {"senseEnabled": True, "audioDetection": {"enabled": False}, "mqttBrokerId": None},
        )

        await collector.collect()

        assert published.value("meraki_mv_sense_enabled", serial=SWITCH) == 1

    async def test_camera_onboarding(self, collector, dashboard, published) -> None:
        """Onboarding is one request for the whole organisation."""
        serve(dashboard, [device(model="MV12", product="camera")])
        dashboard.reply(
            "getOrganizationCameraOnboardingStatuses",
            [{"networkId": "N_1", "serial": SWITCH, "status": "complete"}],
        )

        await collector.collect()

        assert published.value("meraki_mv_onboarding_status", serial=SWITCH, status="complete") == 1

    async def test_switch_extras(self, collector, dashboard, published) -> None:
        """Stacks, power supplies, STP and the port overview have their own operations."""
        serve(dashboard, [device()])
        dashboard.reply(
            "getNetworkSwitchStacks", [{"id": "8", "name": "Stack", "serials": [SWITCH, AP]}]
        )
        dashboard.reply(
            "getOrganizationDevicesPowerModulesStatusesByDevice",
            [
                {
                    "serial": SWITCH,
                    "productType": "switch",
                    "network": {"id": "N_1"},
                    "name": "Core",
                    "slots": [
                        {
                            "number": 1,
                            "serial": "Q2XX-0000-0009",
                            "model": "PWR-1",
                            "status": "powering",
                        }
                    ],
                }
            ],
        )
        dashboard.reply(
            "getNetworkSwitchStp",
            {
                "rstpEnabled": True,
                "stpBridgePriority": [{"switches": [SWITCH], "stacks": [], "stpPriority": 4096}],
            },
        )
        dashboard.reply(
            "getOrganizationSwitchPortsOverview",
            {
                "counts": {
                    "total": 12,
                    "byStatus": {
                        "active": {"total": 9, "byMediaAndLinkSpeed": {}},
                        "inactive": {"total": 3, "byMedia": {}},
                    },
                }
            },
        )

        await collector.collect()

        assert published.value("meraki_ms_stack_members", stack_id="8") == 2
        assert (
            published.value("meraki_ms_power_supply_status", serial=SWITCH, status="powering") == 1
        )
        assert published.value("meraki_ms_stp_priority", serial=SWITCH) == 4096
        assert published.value("meraki_ms_ports_active", org_id="1") == 9

    async def test_appliance_extras(self, collector, dashboard, published) -> None:
        """Warm spare, uplink health and uplink usage have their own operations."""
        serve(dashboard, [device(model="MX68", product="appliance")])
        dashboard.reply(
            "getOrganizationApplianceDevicesRedundancyByNetwork",
            [
                {
                    "networkId": "N_1",
                    "name": "Site",
                    "enabled": True,
                    "mode": "active-active",
                    "designations": [
                        {"serial": SWITCH, "priority": 1},
                        {"serial": AP, "priority": 2},
                    ],
                }
            ],
        )
        dashboard.reply(
            "getOrganizationDevicesUplinksLossAndLatency",
            [
                {
                    "networkId": "N_1",
                    "serial": SWITCH,
                    "uplink": "wan1",
                    "ip": "192.0.2.1",
                    "timeSeries": [
                        {"ts": "2026-01-01T00:00:00Z", "lossPercent": 5.3, "latencyMs": 194.9}
                    ],
                }
            ],
        )
        dashboard.reply(
            "getOrganizationApplianceUplinksUsageByNetwork",
            [
                {
                    "networkId": "N_1",
                    "name": "Site",
                    "byUplink": [
                        {"serial": SWITCH, "interface": "wan1", "sent": 200, "received": 400}
                    ],
                }
            ],
        )

        await collector.collect()

        assert published.value("meraki_mx_ha_enabled", network_id="N_1") == 1
        assert published.value("meraki_mx_uplink_loss_percent", serial=SWITCH) == 5.3
        assert published.value("meraki_mx_uplink_recv_bytes", serial=SWITCH) == 400

    async def test_wireless_extras(self, collector, dashboard, published) -> None:
        """Radio state and SSID usage have their own operations."""
        serve(dashboard, [device(model="MR56", product="wireless")])
        dashboard.reply(
            "getOrganizationWirelessSsidsStatusesByDevice",
            {
                "items": [
                    {
                        "serial": SWITCH,
                        "name": "AP",
                        "network": {"id": "N_1", "name": "Site"},
                        "basicServiceSets": [
                            {
                                "bssid": "02:00:00:00:00:01",
                                "ssid": {
                                    "name": "Lab",
                                    "number": 0,
                                    "enabled": True,
                                    "advertised": True,
                                },
                                "radio": {
                                    "band": "2.4",
                                    "channel": 11,
                                    "channelWidth": 20,
                                    "power": 18,
                                    "isBroadcasting": True,
                                    "index": "0",
                                },
                            }
                        ],
                    }
                ]
            },
        )
        dashboard.reply(
            "getOrganizationSummaryTopSsidsByUsage",
            [
                {
                    "name": "Lab",
                    "usage": {"total": 18.0, "downstream": 10.0, "upstream": 8.0, "percentage": 80},
                    "clients": {"counts": {"total": 4}},
                }
            ],
        )

        await collector.collect()

        assert published.value("meraki_mr_radio_channel", serial=SWITCH) == 11
        assert published.value("meraki_mr_ssid_client_count", ssid="Lab") == 4

    async def test_access_point_load_and_connections(self, collector, dashboard, published) -> None:
        """Metrics page: a load of 100 is one runnable task per core.

        cpuLoad5 has 16 fractional bits, so 65536 is one task, here shared by four cores.
        """
        serve(dashboard, [device(model="MR56", product="wireless")])
        dashboard.reply(
            "getOrganizationWirelessDevicesSystemCpuLoadHistory",
            {
                "items": [
                    {
                        "serial": SWITCH,
                        "model": "MR56",
                        "network": {"id": "N_1", "name": "Site", "tags": []},
                        "cpuCount": 4,
                        "series": [{"ts": "2026-01-01T00:00:00Z", "cpuLoad5": 65536}],
                    }
                ]
            },
        )
        dashboard.reply(
            "getNetworkWirelessDevicesConnectionStats",
            [
                {
                    "serial": SWITCH,
                    "connectionStats": {"assoc": 0, "auth": 1, "dhcp": 0, "dns": 0, "success": 43},
                }
            ],
        )

        await collector.collect()

        assert published.value("meraki_mr_cpu_load_5min", org_id="1", serial=SWITCH) == 25
        stats = "meraki_mr_connection_stats_count"
        assert published.value(stats, serial=SWITCH, stat_type="success") == 43
        assert published.value(stats, serial=SWITCH, stat_type="auth") == 1

    async def test_vpn_peers(self, collector, dashboard, published) -> None:
        """Meraki and third-party peers both count; reachability gives the status."""
        serve(dashboard, [device(model="MX68", product="appliance")])
        dashboard.reply(
            "getOrganizationApplianceVpnStatuses",
            [
                {
                    "networkId": "N_1",
                    "networkName": "Site",
                    "deviceSerial": SWITCH,
                    "deviceStatus": "online",
                    "uplinks": [],
                    "vpnMode": "hub",
                    "exportedSubnets": [],
                    "merakiVpnPeers": [
                        {"networkId": "N_2", "networkName": "Far", "reachability": "reachable"}
                    ],
                    "thirdPartyVpnPeers": [
                        {
                            "name": "Partner",
                            "publicIp": "192.0.2.9",
                            "reachability": "unreachable",
                        }
                    ],
                }
            ],
        )

        await collector.collect()

        assert published.value("meraki_mx_vpn_peers", org_id="1", network_id="N_1") == 2
        status = "meraki_mx_vpn_peer_status"
        assert published.value(status, peer_network_id="N_2", peer_type="meraki") == 1
        assert published.value(status, peer_type="third_party") == 0

    @pytest.mark.parametrize(("model", "asked"), [("VMX-S", False), ("MX68", True)])
    async def test_malware_is_not_asked_of_a_passthrough_virtual_appliance(
        self, collector, dashboard, model: str, asked: bool
    ) -> None:
        """A passthrough vMX answers 400, "AMP is not supported by this network"."""
        serve(dashboard, [device(model=model, product="appliance")])
        dashboard.reply("getNetworkApplianceSettings", {"deploymentMode": "passthrough"})
        dashboard.reply("getNetworkApplianceSecurityMalware", {"mode": "enabled"})

        await collector.collect()

        assert bool(dashboard.sent("getNetworkApplianceSecurityMalware")) is asked

    @pytest.mark.parametrize(
        ("model", "product", "operation"),
        [
            ("MR56", "wireless", CLIENTS),
            ("MR56", "wireless", "getNetworkWirelessDevicesConnectionStats"),
            ("MR56", "wireless", "getOrganizationWirelessDevicesEthernetStatuses"),
            ("MR56", "wireless", "getOrganizationWirelessDevicesPacketLossByNetwork"),
            ("MR56", "wireless", "getOrganizationWirelessDevicesSystemCpuLoadHistory"),
            ("MR56", "wireless", "getOrganizationWirelessSsidsStatusesByDevice"),
            ("MR56", "wireless", "getOrganizationSummaryTopSsidsByUsage"),
            ("MS120-8LP", "switch", "getDeviceSwitchPortsStatusesPackets"),
            ("MS120-8LP", "switch", "getNetworkSwitchStp"),
            ("MS120-8LP", "switch", "getNetworkSwitchDhcpV4ServersSeen"),
            (
                "MS120-8LP",
                "switch",
                "getNetworkSwitchDhcpServerPolicyArpInspectionWarningsByDevice",
            ),
            ("MS120-8LP", "switch", "getNetworkSwitchLinkAggregations"),
        ],
    )
    async def test_failed_family_request_is_counted(
        self, collector, dashboard, published, model: str, product: str, operation: str
    ) -> None:
        """#511: a failure that costs only its own series still counts as a collector error."""
        serve(dashboard, [device(model=model, product=product)])
        dashboard.reply(PORTS, ports(SWITCH))
        dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        assert len(dashboard.sent(operation)) == 1
        errors = "io_m7kni_exporter_collector_errors_total"
        assert (
            published.value(
                errors, io_m7kni_exporter_collector_name="DeviceCollector", error_type="validation"
            )
            == 1
        )

    async def test_unavailable_endpoint_is_not_a_counted_failure(
        self, collector, dashboard, published
    ) -> None:
        """An endpoint this organisation does not have must not set off the collector error alert."""
        serve(dashboard, [device()])
        await collector.collect()
        errors = {
            "io_m7kni_exporter_collector_name": "DeviceCollector",
            "error_type": "api_not_available",
        }
        before = published.value("io_m7kni_exporter_collector_errors_total", **errors)

        collector._track_logged_failure(CollectorError("gone", ErrorCategory.API_NOT_AVAILABLE))
        assert published.value("io_m7kni_exporter_collector_errors_total", **errors) == before

        collector._track_logged_failure(CollectorError("slow", ErrorCategory.TIMEOUT))
        errors["error_type"] = "timeout"
        assert published.value("io_m7kni_exporter_collector_errors_total", **errors) == 1

    async def test_failed_switch_is_counted(
        self, collector, dashboard, published, settings
    ) -> None:
        """#511, for a switch read on its own."""
        settings.api.ms_port_status_use_org_endpoint = False
        serve(dashboard, [device()])
        dashboard.reply("getDeviceSwitchPortsStatuses", EXHAUSTED)

        await collector.collect()

        errors = "io_m7kni_exporter_collector_errors_total"
        assert (
            published.value(
                errors, io_m7kni_exporter_collector_name="DeviceCollector", error_type="validation"
            )
            == 1
        )

    @pytest.mark.parametrize("failing", [PORTS, CLIENTS, APPLIANCE, GATEWAY])
    async def test_one_family_failing_leaves_the_rest(
        self, collector, dashboard, published, failing: str
    ) -> None:
        """An unlicensed or broken family costs only its own series."""
        serials = {name: f"Q2XX-0000-001{index}" for index, name in enumerate("srag")}
        serve(
            dashboard,
            [
                device(serials["s"]),
                device(serials["r"], "MR56", "wireless"),
                device(serials["a"], "MX68", "appliance"),
                device(serials["g"], "MG41", "cellularGateway"),
            ],
        )
        expected = {
            PORTS: ("meraki_ms_port_status", ports(serials["s"])),
            CLIENTS: ("meraki_mr_clients_connected", clients(serials["r"])),
            APPLIANCE: ("meraki_mx_uplink_info", uplinks(serials["a"])),
            GATEWAY: ("meraki_mg_uplink_status_info", uplinks(serials["g"])),
        }
        for operation, (_, body) in expected.items():
            dashboard.reply(operation, EXHAUSTED if operation == failing else body)

        await collector.collect()

        for operation, (metric, _) in expected.items():
            assert bool(published.series(metric)) is (operation != failing), metric
        assert len(published.series(UP)) == 4
        errors = "io_m7kni_exporter_collector_errors_total"
        assert (
            published.value(
                errors, io_m7kni_exporter_collector_name="DeviceCollector", error_type="validation"
            )
            == 1
        )


class TestOrgSubCollectionConcurrency(DeviceBehaviour):
    """Org-wide device sub-collections run with bounded concurrency and StepRunner isolation."""

    async def test_org_subcollections_overlap_within_concurrency_limit(
        self,
        collector,
        dashboard,
        published,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Org-wide sub-collections overlap up to concurrency_limit within collect()."""
        settings.api.concurrency_limit = 3
        dashboard.pause = 0.01
        mx_serial = "Q2XX-0000-0003"
        mg_serial = "Q2XX-0000-0004"
        mv_serial = "Q2XX-0000-0005"
        fleet = [
            device(SWITCH),
            device(AP, "MR56", "wireless"),
            device(mx_serial, "MX68", "appliance"),
            device(mg_serial, "MG41", "cellularGateway"),
            device(mv_serial, "MV12", "camera"),
        ]
        serve(dashboard, fleet)
        dashboard.reply(MEMORY, {"items": [memory(interval())]})
        dashboard.reply(CLIENTS, clients(AP))
        dashboard.reply(APPLIANCE, uplinks(mx_serial))
        dashboard.reply(GATEWAY, uplinks(mg_serial))
        dashboard.reply(
            "getOrganizationCameraOnboardingStatuses",
            [{"networkId": "N_1", "serial": mv_serial, "status": "complete"}],
        )

        active = 0
        peak_active = 0
        enters: list[float] = []
        exits: list[float] = []
        durations: list[float] = []
        sem_observed: list[bool] = []
        step_delay = 0.10

        targets = [
            (collector.ms_collector, "collect_memory_metrics"),
            (collector.mr_collector, "collect_wireless_clients"),
            (collector.mr_collector, "collect_ethernet_status"),
            (collector.mr_collector, "collect_packet_loss"),
            (collector.ms_collector, "collect_port_overview"),
            (collector.ms_power_collector, "collect_power_modules"),
            (collector.mx_collector, "collect_uplink_statuses"),
            (collector.mg_collector, "collect_uplink_statuses"),
            (collector.mv_collector, "collect_onboarding_statuses"),
        ]

        for owner, attr in targets:
            original = getattr(owner, attr)

            async def wrapped(
                *args: Any,
                _orig: Any = original,
                **kwargs: Any,
            ) -> Any:
                nonlocal active, peak_active
                sem_observed.append(run_sdk_semaphore.get() is not None)
                active += 1
                peak_active = max(peak_active, active)
                start = time.monotonic()
                enters.append(start)
                try:
                    await asyncio.sleep(step_delay)
                    return await _orig(*args, **kwargs)
                finally:
                    end = time.monotonic()
                    exits.append(end)
                    durations.append(end - start)
                    active -= 1

            monkeypatch.setattr(owner, attr, wrapped)

        assert run_sdk_semaphore.get() is None
        await collector.collect()
        assert run_sdk_semaphore.get() is None

        assert len(durations) == len(targets)
        assert all(sem_observed)
        assert peak_active > 1
        assert peak_active == settings.api.concurrency_limit
        assert 1 < dashboard.most_at_once <= settings.api.concurrency_limit
        wall_span = max(exits) - min(enters)
        assert wall_span < sum(durations) * 0.6

        assert published.value(TOTAL, serial=SWITCH) == 400 * 1024
        assert published.value("meraki_mr_clients_connected", serial=AP) == 7
        assert published.value("meraki_mx_uplink_info", serial=mx_serial) == 1
        assert published.value("meraki_mg_uplink_status_info", serial=mg_serial) == 1
        assert (
            published.value("meraki_mv_onboarding_status", serial=mv_serial, status="complete") == 1
        )

    @pytest.mark.parametrize("stacks_fails", [False, True])
    async def test_ms_stacks_finishes_before_stp_priorities_starts(
        self,
        collector,
        dashboard,
        published,
        monkeypatch: pytest.MonkeyPatch,
        stacks_fails: bool,
    ) -> None:
        """collect_stacks completes (or fails cleanly) before collect_stp_priorities starts."""
        serve(dashboard, [device()])
        dashboard.pause = 0.03
        if stacks_fails:
            dashboard.reply("getNetworkSwitchStacks", {"errors": ["Server error"]}, status=503)
        else:
            dashboard.reply(
                "getNetworkSwitchStacks",
                [{"id": "8", "name": "Stack", "serials": [SWITCH, AP]}],
            )
        dashboard.reply(
            "getNetworkSwitchStp",
            {
                "rstpEnabled": True,
                "stpBridgePriority": [{"switches": [SWITCH], "stacks": [], "stpPriority": 4096}],
            },
        )

        events: list[str] = []
        orig_stacks = collector.ms_stack_collector.collect_for_org
        orig_stp = collector.ms_collector.collect_stp_priorities
        orig_memory = collector.ms_collector.collect_memory_metrics

        async def wrapped_stacks(*args: Any, **kwargs: Any) -> Any:
            events.append("stacks_start")
            try:
                return await orig_stacks(*args, **kwargs)
            finally:
                events.append("stacks_end")

        async def wrapped_stp(*args: Any, **kwargs: Any) -> Any:
            events.append("stp_start")
            try:
                return await orig_stp(*args, **kwargs)
            finally:
                events.append("stp_end")

        async def wrapped_memory(*args: Any, **kwargs: Any) -> Any:
            events.append("mem_start")
            try:
                await asyncio.sleep(0.03)
                return await orig_memory(*args, **kwargs)
            finally:
                events.append("mem_end")

        monkeypatch.setattr(collector.ms_stack_collector, "collect_for_org", wrapped_stacks)
        monkeypatch.setattr(collector.ms_collector, "collect_stp_priorities", wrapped_stp)
        monkeypatch.setattr(collector.ms_collector, "collect_memory_metrics", wrapped_memory)

        await collector.collect()

        assert events.index("stacks_end") < events.index("stp_start")
        assert "stp_end" in events
        assert "mem_end" in events
        assert published.value("meraki_ms_stp_priority", serial=SWITCH) == 4096
        if stacks_fails:
            assert (
                published.value(
                    "io_m7kni_exporter_collector_errors_total",
                    io_m7kni_exporter_collector_name="DeviceCollector",
                    error_type="api_server_error",
                )
                == 1
            )
        else:
            assert published.value("meraki_ms_stack_members", stack_id="8") == 2

    async def test_mx_vpn_gate_evaluated_once_per_cycle(
        self,
        dashboard,
        settings: Settings,
        isolated_registry,
        inventory: OrganizationInventory,
        rate_limiter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """MX_VPN gate is evaluated once per cycle and the same due flag feeds both calls."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(DeviceCollector.endpoint_groups)
        collector = DeviceCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
        )

        serve(dashboard, [device(model="MX68", product="appliance")])
        dashboard.reply("getOrganizationApplianceVpnStatuses", [])
        dashboard.reply("getOrganizationApplianceVpnStats", [])

        vpn_gate_results: list[bool] = []
        collect_due_args: list[bool] = []
        stats_due_args: list[bool] = []

        orig_should_run = collector._should_run_group
        orig_vpn_collect = collector.mx_collector.vpn_collector.collect
        orig_vpn_stats = collector.mx_collector.vpn_collector.collect_vpn_stats

        def tracked_should_run(group: EndpointGroupName) -> bool:
            result = orig_should_run(group)
            if group is EndpointGroupName.MX_VPN:
                vpn_gate_results.append(result)
            return result

        async def tracked_vpn_collect(org_id: str, org_name: str, *, due: bool = True) -> Any:
            collect_due_args.append(due)
            return await orig_vpn_collect(org_id, org_name, due=due)

        async def tracked_vpn_stats(org_id: str, org_name: str, *, due: bool = True) -> Any:
            stats_due_args.append(due)
            return await orig_vpn_stats(org_id, org_name, due=due)

        monkeypatch.setattr(collector, "_should_run_group", tracked_should_run)
        monkeypatch.setattr(collector.mx_collector.vpn_collector, "collect", tracked_vpn_collect)
        monkeypatch.setattr(
            collector.mx_collector.vpn_collector, "collect_vpn_stats", tracked_vpn_stats
        )

        await collector.collect()
        await inventory.invalidate()
        await collector.collect()

        assert vpn_gate_results == [True, False]
        assert collect_due_args == [True, False]
        assert stats_due_args == [True, False]
        assert len(dashboard.sent("getOrganizationApplianceVpnStatuses")) == 1
        assert len(dashboard.sent("getOrganizationApplianceVpnStats")) == 1

    @pytest.mark.parametrize(
        ("failing_operation", "raise_in_mv", "expected_error_type"),
        [
            (CLIENTS, False, "api_server_error"),
            ("getOrganizationCameraOnboardingStatuses", False, "api_server_error"),
            (None, True, "unknown"),
        ],
        ids=["mr-clients-503", "mv-onboarding-503", "mv-step-runner-exception"],
    )
    async def test_failing_subcollection_isolated_and_does_not_cancel_siblings(
        self,
        collector,
        dashboard,
        published,
        monkeypatch: pytest.MonkeyPatch,
        failing_operation: str | None,
        raise_in_mv: bool,
        expected_error_type: str,
    ) -> None:
        """A failing org-wide step records its category and lets siblings publish."""
        dashboard.pause = 0.03
        mx_serial = "Q2XX-0000-0003"
        mg_serial = "Q2XX-0000-0004"
        mv_serial = "Q2XX-0000-0005"
        serve(
            dashboard,
            [
                device(SWITCH),
                device(AP, "MR56", "wireless"),
                device(mx_serial, "MX68", "appliance"),
                device(mg_serial, "MG41", "cellularGateway"),
                device(mv_serial, "MV12", "camera"),
            ],
        )
        dashboard.reply(MEMORY, {"items": [memory(interval())]})
        dashboard.reply(PORTS, ports(SWITCH))
        dashboard.reply(APPLIANCE, uplinks(mx_serial))
        dashboard.reply(GATEWAY, uplinks(mg_serial))
        if failing_operation is not None:
            dashboard.reply(failing_operation, {"errors": ["Unavailable"]}, status=503)

        if raise_in_mv:

            async def fail_fast(*_args: Any, **_kwargs: Any) -> None:
                raise RuntimeError("onboarding failed")

            monkeypatch.setattr(collector.mv_collector, "collect_onboarding_statuses", fail_fast)

        await collector.collect()

        assert (
            published.value(
                "io_m7kni_exporter_collector_errors_total",
                io_m7kni_exporter_collector_name="DeviceCollector",
                error_type=expected_error_type,
            )
            == 1
        )
        assert published.value(TOTAL, serial=SWITCH) == 400 * 1024
        assert published.value("meraki_ms_port_status", serial=SWITCH) == 1
        assert published.value("meraki_mx_uplink_info", serial=mx_serial) == 1
        assert published.value("meraki_mg_uplink_status_info", serial=mg_serial) == 1
