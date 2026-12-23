"""What the alerts collector publishes for documented Meraki responses.

Expected values come from the Meraki API reference (getOrganizationAssuranceAlerts and
getNetworkSensorAlertsOverviewByMetric), the recorded responses in tests/harness/corpus and
docs/metrics/metrics.md, never from the collector.
"""

from __future__ import annotations

import contextlib
import time
from typing import Any

import pytest

from meraki_dashboard_exporter.collectors.alerts import AlertsCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import NothingCollectedError
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.org_health import OrgHealthTracker
from meraki_dashboard_exporter.core.scheduler import (
    EndpointGroupName,
    EndpointScheduler,
    OrgShape,
)
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

ALERTS = "getOrganizationAssuranceAlerts"
SENSORS = "getNetworkSensorAlertsOverviewByMetric"
ALERT_METRICS = (
    "meraki_alerts_active",
    "meraki_alerts_by_severity",
    "meraki_alerts_by_network",
    "meraki_network_health_alerts",
)
# The shape the SDK returns when it runs out of retries.
SDK_ERROR = {"errors": ["Internal error"]}


def alert(network_id: str = "N_1", **fields: Any) -> dict[str, Any]:
    """Build one alert with every field the API marks as required."""
    return {
        "id": "1234",
        "categoryType": "connectivity",
        "network": {"id": network_id, "name": network_id, "url": "https://example.test/n"},
        "startedAt": "2026-01-01T00:00:00Z",
        "resolvedAt": None,
        "dismissedAt": None,
        "deviceType": "MS",
        "type": "unreachable",
        "title": "Unreachable",
        "description": None,
        "severity": "critical",
        **fields,
    }


def network(identifier: str) -> dict[str, Any]:
    """Build one network."""
    return {"id": identifier, "name": identifier, "productTypes": ["sensor", "switch"], "tags": []}


def device(serial: str, network_id: str, product_type: str) -> dict[str, Any]:
    """Build one device."""
    return {
        "serial": serial,
        "networkId": network_id,
        "productType": product_type,
        "model": "MT10" if product_type == "sensor" else "MS120-8",
        "name": serial,
        "tags": [],
    }


def bucket(**counts: Any) -> dict[str, Any]:
    """Build one time bucket of the sensor alert overview."""
    return {
        "startTs": "2026-01-01T00:00:00Z",
        "endTs": "2026-01-01T01:00:00Z",
        "counts": counts,
    }


def total(published: PublishedMetrics, metric: str) -> float:
    """Add up every series of a metric."""
    return sum(published.series(metric).values())


class AlertsBehaviour(CollectorBehaviourTest):
    """One organisation with two sensor networks and one switch network."""

    collector_class = AlertsCollector

    @pytest.fixture(autouse=True)
    def estate(self, setup_env: None, dashboard: FakeDashboard) -> None:
        """Answer the inventory calls, and every alert call with nothing to report."""
        dashboard.reply("getOrganizations", [{"id": "1", "name": "Org 1"}])
        dashboard.reply("getOrganization", {"id": "1", "name": "Org 1"})
        dashboard.reply(
            "getOrganizationDevices",
            [
                device("Q2XX-0000-0001", "N_1", "sensor"),
                device("Q2XX-0000-0002", "N_2", "sensor"),
                device("Q2XX-0000-0003", "N_3", "switch"),
            ],
        )
        dashboard.reply("getOrganizationNetworks", [network("N_1"), network("N_2"), network("N_3")])
        dashboard.reply(ALERTS, [])
        dashboard.reply(SENSORS, [])


class TestAssuranceAlerts(AlertsBehaviour):
    """Counts of active assurance alerts."""

    async def test_an_alert_carries_its_documented_fields_as_labels(
        self, collector, dashboard, published
    ) -> None:
        """Each label comes from the response field of the same meaning."""
        dashboard.reply(
            ALERTS,
            [
                alert(
                    type="crc_errors",
                    categoryType="device_health",
                    severity="warning",
                    deviceType="MS",
                )
            ],
        )

        await collector.collect()

        assert published.series("meraki_alerts_active") == {
            frozenset({
                ("org_id", "1"),
                ("network_id", "N_1"),
                ("alert_type", "crc_errors"),
                ("category_type", "device_health"),
                ("severity", "warning"),
                ("device_type", "MS"),
            }): 1
        }

    @pytest.mark.parametrize(
        ("field", "value", "label"),
        [
            ("type", "crc_errors", "alert_type"),
            ("categoryType", "insights", "category_type"),
            ("severity", "warning", "severity"),
            ("deviceType", "MX", "device_type"),
        ],
    )
    async def test_alerts_that_differ_in_one_label_are_counted_apart(
        self, collector, dashboard, published, field, value, label
    ) -> None:
        """Two alike alerts make 2, and a third that differs has its own series."""
        dashboard.reply(ALERTS, [alert(id="1"), alert(id="2"), alert(id="3", **{field: value})])

        await collector.collect()

        assert published.value("meraki_alerts_active", **{label: value}) == 1
        assert sorted(published.series("meraki_alerts_active").values()) == [1, 2]

    async def test_optional_fields_may_be_null_or_missing(
        self, collector, dashboard, published
    ) -> None:
        """The API marks deviceType and description as nullable and optional.

        Current behaviour, unconfirmed: the label for no device type is "none".
        """
        bare = alert(id="2")
        for name in ("deviceType", "description", "resolvedAt", "dismissedAt"):
            del bare[name]
        dashboard.reply(ALERTS, [alert(deviceType=None), bare])

        await collector.collect()

        assert published.value("meraki_alerts_active", network_id="N_1", device_type="none") == 2

    @pytest.mark.parametrize("field", ["resolvedAt", "dismissedAt"])
    async def test_a_closed_alert_is_not_active(
        self, collector, dashboard, published, field
    ) -> None:
        """An alert with a resolved or dismissed time counts nowhere."""
        dashboard.reply(ALERTS, [alert(id="2", **{field: "2026-01-02T00:00:00Z"}), alert()])

        await collector.collect()

        assert {name: total(published, name) for name in ALERT_METRICS} == dict.fromkeys(
            ALERT_METRICS, 1
        )

    async def test_severity_counts(self, collector, dashboard, published) -> None:
        """The three documented severities are counted, and any other value is "other" (#524)."""
        dashboard.reply(
            ALERTS,
            [
                alert(id="1", severity="critical"),
                alert("N_2", id="2", severity="critical"),
                alert(id="3", severity="warning"),
                alert(id="4", severity="informational"),
                alert(id="5", severity="brand_new"),
                alert(id="6", severity="also_new"),
            ],
        )

        await collector.collect()

        assert {
            dict(key)["severity"]: value
            for key, value in published.series("meraki_alerts_by_severity").items()
        } == {"critical": 2, "warning": 1, "informational": 1, "other": 2}

    async def test_network_counts(self, collector, dashboard, published) -> None:
        """Every alert of a network adds to that network's count, whatever its labels."""
        dashboard.reply(
            ALERTS,
            [alert(id="1"), alert(id="2", severity="warning", type="other"), alert("N_3", id="3")],
        )

        await collector.collect()

        assert published.value("meraki_alerts_by_network", org_id="1", network_id="N_1") == 2
        assert published.value("meraki_alerts_by_network", org_id="1", network_id="N_3") == 1

    async def test_health_alerts_by_category_and_severity(
        self, collector, dashboard, published
    ) -> None:
        """The operation returns "all health alerts", so every category counts."""
        categories = [
            "configuration",
            "connectivity",
            "device_health",
            "experience_metrics",
            "insights",
        ]
        dashboard.reply(
            ALERTS,
            [alert(id=name, categoryType=name) for name in categories]
            + [alert(id="7", categoryType="insights"), alert(id="8", severity="warning")],
        )

        await collector.collect()

        counts = {
            (dict(key)["network_id"], dict(key)["category"], dict(key)["severity"]): value
            for key, value in published.series("meraki_network_health_alerts").items()
        }
        assert counts == {
            **{("N_1", name, "critical"): 1 for name in categories},
            ("N_1", "insights", "critical"): 2,
            ("N_1", "connectivity", "warning"): 1,
        }

    async def test_no_alerts_publishes_zero_per_severity(self, collector, published) -> None:
        """A quiet organisation reads 0. Current behaviour, unconfirmed: it could be absent."""
        await collector.collect()

        for severity in ("critical", "warning", "informational"):
            assert published.value("meraki_alerts_by_severity", org_id="1", severity=severity) == 0
        assert total(published, "meraki_alerts_active") == 0
        assert total(published, "meraki_network_health_alerts") == 0
        assert total(published, "meraki_alerts_by_network") == 0

    async def test_a_cleared_alert_is_no_longer_counted(
        self, collector, dashboard, published
    ) -> None:
        """An alert missing from the next answer leaves every count."""
        dashboard.reply(
            ALERTS, [alert(), alert("N_2", id="2", severity="brand_new", categoryType="insights")]
        )
        await collector.collect()
        dashboard.reply(ALERTS, [alert()])

        await collector.collect()

        assert {name: total(published, name) for name in ALERT_METRICS} == dict.fromkeys(
            ALERT_METRICS, 1
        )
        assert published.value("meraki_alerts_active", network_id="N_1") == 1

    async def test_every_page_is_counted(self, collector, dashboard, published) -> None:
        """Pages are followed, each as large as the API allows: "4 - 300. Default is 30" (#548)."""
        dashboard.reply(ALERTS, pages=[[alert(id="1")], [alert(id="2")], [alert(id="3")]])

        await collector.collect()

        assert published.value("meraki_alerts_active", network_id="N_1") == 3
        assert dashboard.sent(ALERTS)[0].query["perPage"] == "300"

    async def test_a_row_without_a_network_does_not_hide_the_others(
        self, collector, dashboard, published
    ) -> None:
        """The API requires network, so a row without one must not stop the rest.

        Current behaviour, unconfirmed: such a row is counted under the network "unknown".
        """
        bare = alert(id="1")
        del bare["network"]
        dashboard.reply(ALERTS, [bare, alert(id="2", network={}), alert(id="3")])

        await collector.collect()

        assert published.value("meraki_alerts_by_network", network_id="N_1") == 1
        assert published.value("meraki_alerts_by_network", network_id="unknown") == 2


class TestSensorAlerts(AlertsBehaviour):
    """Sensor alerts in the last hour."""

    async def test_the_last_hour_is_requested(self, collector, dashboard) -> None:
        """The published help says "in the last hour"; the API would default to 7 days.

        An interval as long as the timespan is what makes the API answer with one bucket, as the
        recorded response in the corpus shows.
        """
        await collector.collect()

        assert {
            (float(item.query["timespan"]), float(item.query["interval"]))
            for item in dashboard.sent(SENSORS)
        } == {(3600.0, 3600.0)}

    async def test_every_documented_metric_is_published(
        self, collector, dashboard, published
    ) -> None:
        """All 16 counts are published. The label "noise_ambient" is unconfirmed."""
        flat = [
            "apparentPower",
            "co2",
            "current",
            "door",
            "frequency",
            "humidity",
            "indoorAirQuality",
            "pm25",
            "powerFactor",
            "realPower",
            "temperature",
            "tvoc",
            "upstreamPower",
            "voltage",
            "water",
        ]
        counts = {name: number for number, name in enumerate(flat)}
        dashboard.reply(SENSORS, [bucket(**counts, noise={"ambient": 40})], networkId="N_1")

        await collector.collect()

        assert published.series("meraki_sensor_alerts_count") == {
            frozenset({("org_id", "1"), ("network_id", "N_1"), ("metric", name)}): value
            for name, value in {**counts, "noise_ambient": 40}.items()
        }

    async def test_only_networks_with_sensors_are_asked(self, collector, dashboard) -> None:
        """N_3 has a switch and no sensor."""
        await collector.collect()

        asked = sorted(item.path["networkId"] for item in dashboard.sent(SENSORS))
        assert asked == ["N_1", "N_2"]

    async def test_null_counts_do_not_hide_the_others(
        self, collector, dashboard, published
    ) -> None:
        """A null count is not a zero. Current behaviour, unconfirmed: no source shows a null."""
        dashboard.reply(
            SENSORS, [bucket(co2=None, noise={"ambient": None}, water=1)], networkId="N_1"
        )

        await collector.collect()

        assert published.value("meraki_sensor_alerts_count", metric="water") == 1
        assert published.value("meraki_sensor_alerts_count", metric="co2") is None

    async def test_a_bucket_without_counts_publishes_nothing(
        self, collector, dashboard, published
    ) -> None:
        """The API document does not mark counts as required, so this is no failure."""
        bare = bucket()
        del bare["counts"]
        dashboard.reply(SENSORS, [bare])

        await collector.collect()

        assert published.series("meraki_sensor_alerts_count") == {}
        assert published.series("io_m7kni_exporter_collector_errors_total") == {}

    async def test_an_empty_list_publishes_nothing(self, collector, published) -> None:
        """A network with no buckets has no count to publish."""
        await collector.collect()

        assert published.series("meraki_sensor_alerts_count") == {}

    @pytest.mark.parametrize("answer", [{"status": 404, "body": SDK_ERROR}, {"body": SDK_ERROR}])
    async def test_one_failing_network_does_not_affect_the_rest(
        self, collector, dashboard, published, answer
    ) -> None:
        """The failed network keeps its last count and the other one is updated."""
        dashboard.reply(SENSORS, [bucket(door=1)])
        await collector.collect()
        dashboard.reply(SENSORS, networkId="N_1", **answer)
        dashboard.reply(SENSORS, [bucket(door=7)], networkId="N_2")

        await collector.collect()

        assert published.value("meraki_sensor_alerts_count", network_id="N_1", metric="door") == 1
        assert published.value("meraki_sensor_alerts_count", network_id="N_2", metric="door") == 7


class TestFailures(AlertsBehaviour):
    """An answer without data is never read as "no alerts"."""

    @pytest.fixture(params=["not found", "error shape"])
    def failure(self, request: pytest.FixtureRequest) -> dict[str, Any]:
        """Return a 404, then the exhausted-retry shape, which the SDK hands over as data."""
        return {"body": SDK_ERROR, "status": 404 if request.param == "not found" else 200}

    async def test_a_failed_fetch_does_not_read_as_all_clear(
        self, collector, dashboard, published, failure
    ) -> None:
        """Earlier counts stay, and the cycle is a failure and not a success (#509)."""
        dashboard.reply(ALERTS, [alert()])
        await collector.collect()
        dashboard.reply(ALERTS, **failure)

        with pytest.raises(NothingCollectedError) as raised:
            await collector.collect()

        assert (raised.value.attempted, raised.value.failed) == (1, 1)
        assert {name: total(published, name) for name in ALERT_METRICS} == dict.fromkeys(
            ALERT_METRICS, 1
        )
        assert total(published, "io_m7kni_exporter_collector_errors_total") >= 1

    async def test_a_first_failure_publishes_no_counts(
        self, collector, dashboard, published, failure
    ) -> None:
        """With no answer yet there is no count, not even a zero."""
        dashboard.reply(ALERTS, **failure)

        with pytest.raises(NothingCollectedError):
            await collector.collect()

        assert {name: published.series(name) for name in ALERT_METRICS} == dict.fromkeys(
            ALERT_METRICS, {}
        )

    @pytest.mark.parametrize(
        ("operation", "body"),
        [(ALERTS, ["not an alert"]), (SENSORS, ["not a bucket"])],
        ids=["assurance", "sensor"],
    )
    async def test_an_unreadable_answer_is_counted(
        self, collector, dashboard, published, operation, body
    ) -> None:
        """docs/deployment-operations.md: an error that cannot be classified is unknown."""
        dashboard.reply(operation, body)

        with contextlib.suppress(NothingCollectedError):
            await collector.collect()

        found = published.series("io_m7kni_exporter_collector_errors_total")
        # A run that read nothing at all is counted once more, by its exception name.
        assert {dict(key)["error_type"] for key in found} - {"NothingCollectedError"} == {"unknown"}

    async def test_failing_to_list_organizations_fails_the_cycle(
        self, collector, dashboard, published, failure
    ) -> None:
        """Nothing can be collected without them, so the cycle must not count as a success."""
        dashboard.reply("getOrganizations", **failure)

        with pytest.raises(Exception, match="Internal error"):
            await collector.collect()

        assert published.series("io_m7kni_exporter_collector_last_success_timestamp_seconds") == {}

    async def test_a_key_without_organizations_is_not_a_failure(
        self, collector, dashboard, published
    ) -> None:
        """An empty list is an answer. Current behaviour, unconfirmed."""
        dashboard.reply("getOrganizations", [])

        await collector.collect()

        assert dashboard.sent(ALERTS) == []
        assert total(published, "io_m7kni_exporter_collector_last_success_timestamp_seconds") > 0


class TwoOrganizations(AlertsBehaviour):
    """More than one organisation behind the key."""

    @pytest.fixture(autouse=True)
    def second(self, estate: None, dashboard: FakeDashboard) -> None:
        """Add a second organisation with one network."""
        dashboard.reply(
            "getOrganizations", [{"id": "1", "name": "Org 1"}, {"id": "2", "name": "Org 2"}]
        )
        dashboard.reply("getOrganizationNetworks", [network("N_9")], organizationId="2")
        dashboard.reply(
            "getOrganizationDevices",
            [device("Q2XX-0000-0009", "N_9", "sensor")],
            organizationId="2",
        )
        dashboard.reply(ALERTS, [alert(), alert(id="2")], organizationId="1")
        dashboard.reply(ALERTS, [alert("N_9")], organizationId="2")
        dashboard.reply(SENSORS, [bucket(door=6)], networkId="N_9")


class TestOrganizations(TwoOrganizations):
    """Counts and failures stay with their own organisation."""

    async def test_counts_are_kept_apart(self, collector, published) -> None:
        """Each organisation has its own counts."""
        await collector.collect()

        for org, count in (("1", 2), ("2", 1)):
            assert published.value("meraki_alerts_active", org_id=org) == count
            assert published.value("meraki_alerts_by_network", org_id=org) == count
            assert published.value("meraki_network_health_alerts", org_id=org) == count
            assert (
                published.value("meraki_alerts_by_severity", org_id=org, severity="critical")
                == count
            )
        assert published.value("meraki_sensor_alerts_count", org_id="2", network_id="N_9") == 6

    async def test_one_failing_organization_does_not_stop_the_other(
        self, collector, dashboard, published
    ) -> None:
        """A 404 for the first organisation leaves the second one collected."""
        dashboard.reply(ALERTS, SDK_ERROR, status=404, organizationId="1")

        await collector.collect()

        assert published.value("meraki_alerts_active", org_id="1") is None
        assert published.value("meraki_alerts_active", org_id="2") == 1

    async def test_an_organization_in_backoff_is_left_alone(
        self, dashboard, published, settings, isolated_registry, inventory, rate_limiter
    ) -> None:
        """docs/troubleshooting.md: a backed off organisation is skipped, the others are not."""
        tracker = OrgHealthTracker(max_consecutive_failures=1)
        tracker.record_failure("1", "Org 1")
        collector = AlertsCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            org_health_tracker=tracker,
        )

        await collector.collect()

        assert [item.path["organizationId"] for item in dashboard.sent(ALERTS)] == ["2"]
        assert [item.path["networkId"] for item in dashboard.sent(SENSORS)] == ["N_9"]
        assert published.value("meraki_alerts_active", org_id="2") == 1


class TestAllInBackoff(AlertsBehaviour):
    """Every organisation is backed off."""

    async def test_a_cycle_that_skipped_everything_is_not_a_success(
        self, collector, dashboard, published
    ) -> None:
        """A success here would hide a revoked key from the health check (#509)."""
        collector.org_health_tracker = OrgHealthTracker(max_consecutive_failures=1)
        collector.org_health_tracker.record_failure("1", "Org 1")

        with pytest.raises(NothingCollectedError) as raised:
            await collector.collect()

        assert (raised.value.attempted, raised.value.failed) == (0, 0)
        assert raised.value.skipped_backoff == 1
        assert dashboard.sent(ALERTS) == dashboard.sent(SENSORS) == []
        assert published.series("io_m7kni_exporter_collector_last_success_timestamp_seconds") == {}


class TestConfiguredOrganization(TwoOrganizations):
    """MERAKI_EXPORTER_MERAKI__ORG_ID limits collection to one organisation."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Name the first organisation."""
        monkeypatch.setenv("MERAKI_EXPORTER_MERAKI__ORG_ID", "1")
        return Settings()

    async def test_only_that_organization_is_collected(self, collector, dashboard) -> None:
        """No request names the other one."""
        await collector.collect()

        assert [item.path["organizationId"] for item in dashboard.sent(ALERTS)] == ["1"]


class TestNetworkFilter(AlertsBehaviour):
    """Networks the operator excluded."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude one of the two sensor networks."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", "N_2")
        return Settings()

    async def test_excluded_networks_count_nowhere(self, collector, dashboard, published) -> None:
        """The organisation-wide answer still lists them, so the rows must be dropped."""
        dashboard.reply(ALERTS, [alert("N_2", id="2", severity="warning"), alert("N_1")])
        dashboard.reply(SENSORS, [bucket(door=1)])

        await collector.collect()

        for metric in (*ALERT_METRICS, "meraki_sensor_alerts_count"):
            assert total(published, metric) == 1, metric
        assert [item.path["networkId"] for item in dashboard.sent(SENSORS)] == ["N_1"]


class TestLists(AlertsBehaviour):
    """The organisations and networks that the collector works through."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude one of the two sensor networks."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", "N_2")
        return Settings()

    async def test_lists_are_fetched_and_the_filter_applied(
        self, collector, dashboard, published
    ) -> None:
        """Every page of networks is read, and the excluded one is left out."""
        dashboard.reply(ALERTS, [alert()])
        dashboard.reply(
            "getOrganizationNetworks", pages=[[network("N_1"), network("N_2")], [network("N_3")]]
        )
        dashboard.reply(
            "getOrganizationDevices",
            [device(f"Q2XX-0000-000{n}", f"N_{n}", "sensor") for n in (1, 2, 3)],
        )
        dashboard.reply(SENSORS, [bucket(door=1)])

        await collector.collect()

        assert published.value("meraki_alerts_active", org_id="1", network_id="N_1") == 1
        assert {
            item.path["organizationId"] for item in dashboard.sent("getOrganizationNetworks")
        } == {"1"}
        assert {item.path["networkId"] for item in dashboard.sent(SENSORS)} == {"N_1", "N_3"}
        assert published.value("meraki_sensor_alerts_count", org_id="1", network_id="N_1") == 1

    async def test_an_error_shape_is_not_an_organization(
        self, collector, dashboard, settings, published
    ) -> None:
        """The exhausted-retry shape is not an answer, so the configured id is used (#519)."""
        settings.meraki.org_id = "1"
        dashboard.reply("getOrganization", SDK_ERROR)

        await collector.collect()

        assert [item.path["organizationId"] for item in dashboard.sent(ALERTS)] == ["1"]
        assert total(published, "io_m7kni_exporter_collector_errors_total") == 0

    async def test_the_configured_organization_is_fetched(
        self, collector, dashboard, settings
    ) -> None:
        """Only the configured organisation is looked up."""
        settings.meraki.org_id = "1"

        await collector.collect()

        for operation in ("getOrganization", ALERTS):
            asked = [item.path["organizationId"] for item in dashboard.sent(operation)]
            assert asked == ["1"], operation
        assert dashboard.sent("getOrganizations") == []


class TestLoad(AlertsBehaviour):
    """What the collector costs the API."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Allow two requests at a time, and do not wait between batches."""
        monkeypatch.setenv("MERAKI_EXPORTER_API__CONCURRENCY_LIMIT", "2")
        monkeypatch.setenv("MERAKI_EXPORTER_API__BATCH_DELAY", "0")
        return Settings()

    @pytest.mark.parametrize(("batch_size", "expected"), [(30, 2), (1, 1)])
    async def test_requests_in_flight_stay_within_the_limits(
        self, collector, dashboard, settings, batch_size, expected
    ) -> None:
        """docs/config.md: CONCURRENCY_LIMIT and NETWORK_BATCH_SIZE both bound it (#248, #1000)."""
        settings.api.network_batch_size = batch_size
        names = [f"N_{number}" for number in range(6)]
        dashboard.reply(
            "getOrganizations", [{"id": str(number), "name": "Org"} for number in range(6)]
        )
        dashboard.reply("getOrganizationNetworks", [])
        dashboard.reply("getOrganizationNetworks", list(map(network, names)), organizationId="0")
        dashboard.reply(
            "getOrganizationDevices",
            [device(f"Q2XX-0000-000{number}", name, "sensor") for number, name in enumerate(names)],
            organizationId="0",
        )
        dashboard.pause = 0.02

        await collector.collect()

        assert len(dashboard.sent(ALERTS)) == len(dashboard.sent(SENSORS)) == 6
        assert dashboard.most_at_once == expected

    async def test_every_request_waits_for_the_shared_limiter(
        self, collector, dashboard, rate_limiter
    ) -> None:
        """One limiter paces every collector, so no request may go round it."""
        await collector.collect()

        assert rate_limiter.acquire.await_count == len(dashboard.requests)

    async def test_requests_are_counted(self, collector, published) -> None:
        """The exporter reports its own calls by operation."""
        await collector.collect()

        calls = "meraki_exporter_collector_api_calls_total"
        assert (
            published.value(
                calls, io_m7kni_exporter_collector_name="AlertsCollector", endpoint=ALERTS
            )
            == 1
        )
        assert (
            published.value(
                calls, io_m7kni_exporter_collector_name="AlertsCollector", endpoint=SENSORS
            )
            == 2
        )


class Clock:
    """Moves both clocks forward without waiting."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the clocks."""
        self.ahead = 0.0
        wall, steady = time.time, time.monotonic
        monkeypatch.setattr(time, "time", lambda: wall() + self.ahead)
        monkeypatch.setattr(time, "monotonic", lambda: steady() + self.ahead)


class Scheduled(AlertsBehaviour):
    """A collector with a real scheduler, wired as the manager does."""

    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> Clock:
        """Provide a clock the test can move."""
        return Clock(monkeypatch)

    @pytest.fixture
    def scheduler(self, settings, rate_limiter) -> EndpointScheduler:
        """Register the collector's groups for an organisation with 7 sensor networks."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(AlertsCollector.endpoint_groups)
        shape = dict.fromkeys(OrgShape.__dataclass_fields__, 1)
        scheduler.resolve(OrgShape(**{**shape, "org_id": "1", "sensor_network_count": 7}))
        return scheduler

    @pytest.fixture
    def expiration(self, settings) -> MetricExpirationManager:
        """Provide the manager that removes series past their lifetime."""
        return MetricExpirationManager(settings)

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, scheduler, expiration
    ) -> AlertsCollector:
        """Build the collector with every shared service."""
        return AlertsCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            expiration_manager=expiration,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
        )


class TestExpiry(Scheduled):
    """Series that are no longer refreshed leave after their group's own lifetime."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Pin the intervals, so assurance series live 2000 s and sensor series 4000 s."""
        monkeypatch.setenv(
            "MERAKI_EXPORTER_SCHEDULER__GROUP_INTERVAL_OVERRIDES",
            '{"alerts_assurance": 1000, "alerts_sensor_overview": 2000}',
        )
        monkeypatch.setenv("MERAKI_EXPORTER_MONITORING__METRIC_TTL_MULTIPLIER", "2")
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_TAGS", "skip")
        return Settings()

    async def test_series_outlive_their_interval_and_then_go(
        self, collector, dashboard, published, expiration, clock
    ) -> None:
        """A count stays between two slow fetches, and so does the 0 of a cleared alert."""
        dashboard.reply(ALERTS, [alert(), alert("N_2", id="2")])
        dashboard.reply(SENSORS, [bucket(door=1, noise={"ambient": 1})], networkId="N_1")
        await collector.collect()
        clock.ahead = 1000
        dashboard.reply(ALERTS, [alert()])
        await collector.collect()
        assert len(dashboard.sent(ALERTS)) == 2

        clock.ahead = 2990
        await expiration._cleanup_expired_metrics()
        for metric in ("meraki_alerts_active", *ALERT_METRICS[2:]):
            assert published.value(metric, network_id="N_1") == 1, metric
            assert published.value(metric, network_id="N_2") == 0, metric
        assert len(published.series("meraki_alerts_by_severity")) == 4

        clock.ahead = 3010
        await expiration._cleanup_expired_metrics()
        assert {name: published.series(name) for name in ALERT_METRICS} == dict.fromkeys(
            ALERT_METRICS, {}
        )

        clock.ahead = 3990
        await expiration._cleanup_expired_metrics()
        assert len(published.series("meraki_sensor_alerts_count")) == 2

        clock.ahead = 4010
        await expiration._cleanup_expired_metrics()
        assert published.series("meraki_sensor_alerts_count") == {}

    async def test_a_newly_excluded_network_is_not_refreshed(
        self, collector, dashboard, published, expiration, clock
    ) -> None:
        """Its series are neither set to 0 nor kept alive once the filter drops it (#992).

        Alerts that cleared elsewhere in the same cycle still read 0.
        """
        kinds = [f"kind_{number}" for number in range(6)]
        cleared = [alert("N_3", type=kind, categoryType=kind) for kind in kinds]
        dashboard.reply(ALERTS, [alert(), alert("N_2"), *cleared])
        await collector.collect()
        dashboard.reply(ALERTS, [alert(), alert("N_2")])
        dashboard.reply(
            "getOrganizationNetworks",
            [network("N_1"), {**network("N_2"), "tags": ["skip"]}, network("N_3")],
        )
        clock.ahead = 1000
        await collector.collect()

        clock.ahead = 2010
        await expiration._cleanup_expired_metrics()

        for metric in ("meraki_alerts_active", *ALERT_METRICS[2:]):
            assert published.value(metric, network_id="N_1") == 1, metric
            assert published.value(metric, network_id="N_2") is None, metric
        for kind in kinds:
            assert published.value("meraki_alerts_active", alert_type=kind) == 0
            assert published.value("meraki_network_health_alerts", category=kind) == 0


class TestAvailabilityProfile(Scheduled):
    """docs/observability/scheduler.md: the availability profile keeps priority 1 only."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Select the profile."""
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__PROFILE", "availability")
        return Settings()

    async def test_alerts_are_kept_and_sensors_are_not(
        self, collector, dashboard, scheduler
    ) -> None:
        """Alerts are priority 1 and sensor data is priority 2."""
        await collector.collect()

        assert len(dashboard.sent(ALERTS)) == 1
        assert dashboard.sent(SENSORS) == []


class TestSchedule(Scheduled):
    """The collector follows docs/observability/scheduler.md."""

    @staticmethod
    def succeeded(scheduler: EndpointScheduler) -> set[str]:
        """Return the groups the scheduler has recorded a success for."""
        return {
            group["name"]
            for group in scheduler.diagnostics()["groups"]
            if group["last_success_timestamp_seconds"] is not None
        }

    async def test_demand_is_one_call_per_organization_and_sensor_network(self, scheduler) -> None:
        """The solver plans with the calls really made; evidence/scale-and-capacity.md: O + Sn."""
        assert {
            group["name"]: group["cost_per_cycle"] for group in scheduler.diagnostics()["groups"]
        } == {
            EndpointGroupName.ALERTS_ASSURANCE: 1,
            EndpointGroupName.ALERTS_SENSOR_OVERVIEW: 7,
        }

    async def test_both_groups_run_every_five_minutes(
        self, collector, dashboard, scheduler, clock
    ) -> None:
        """docs/data-freshness.md gives the collector a cadence of about 300 s."""
        await collector.collect()
        clock.ahead = 200
        await collector.collect()
        assert (len(dashboard.sent(ALERTS)), len(dashboard.sent(SENSORS))) == (1, 2)

        clock.ahead = 300
        await collector.collect()
        assert (len(dashboard.sent(ALERTS)), len(dashboard.sent(SENSORS))) == (2, 4)

    async def test_a_group_that_just_succeeded_is_not_fetched_again(
        self, collector, dashboard, scheduler
    ) -> None:
        """Both groups wait for their interval after a success."""
        await collector.collect()
        await collector.collect()

        assert len(dashboard.sent(ALERTS)) == 1
        assert len(dashboard.sent(SENSORS)) == 2
        assert self.succeeded(scheduler) == {
            EndpointGroupName.ALERTS_ASSURANCE,
            EndpointGroupName.ALERTS_SENSOR_OVERVIEW,
        }

    async def test_a_failed_group_is_not_recorded_as_a_success(
        self, collector, dashboard, scheduler
    ) -> None:
        """The failed group waits for its retry, and the next cycle still collects the sensors."""
        dashboard.reply(ALERTS, SDK_ERROR, status=404)
        with pytest.raises(NothingCollectedError):
            await collector.collect()
        assert self.succeeded(scheduler) == set()

        await collector.collect()

        assert len(dashboard.sent(ALERTS)) == 1
        assert self.succeeded(scheduler) == {EndpointGroupName.ALERTS_SENSOR_OVERVIEW}

    async def test_one_sensor_network_is_enough_for_a_success(
        self, collector, dashboard, scheduler
    ) -> None:
        """The page: "a partial success still advances the clock"."""
        dashboard.reply(SENSORS, SDK_ERROR, status=404, networkId="N_1")

        await collector.collect()

        assert len(dashboard.sent(SENSORS)) == 2
        assert EndpointGroupName.ALERTS_SENSOR_OVERVIEW in self.succeeded(scheduler)

    async def test_no_sensor_network_answering_is_a_failure(
        self, collector, dashboard, scheduler
    ) -> None:
        """With every network failing the group has not succeeded, and one failure is counted."""
        dashboard.reply(SENSORS, SDK_ERROR, status=404)
        assert scheduler._group_failures is not None
        # The counter belongs to the process, so compare it with its value before the run.
        failures = scheduler._group_failures.labels(group=EndpointGroupName.ALERTS_SENSOR_OVERVIEW)
        before = failures._value.get()

        await collector.collect()

        assert self.succeeded(scheduler) == {EndpointGroupName.ALERTS_ASSURANCE}
        assert failures._value.get() == before + 1
