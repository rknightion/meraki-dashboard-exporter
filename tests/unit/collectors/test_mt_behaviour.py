"""What the two MT sensor collectors publish for documented Meraki responses.

Expected values come from the Meraki API reference (getOrganizationSensorReadingsLatest,
getOrganizationSensorGatewaysConnectionsLatest, getNetworkSensorAlertsCurrentOverviewByMetric,
getNetworkSensorAlertsProfiles and getNetworkSensorRelationships), the recorded responses in
tests/harness/corpus, docs/metrics/metrics.md and docs/observability/scheduler.md, never from the
collectors.
"""

from __future__ import annotations

import contextlib
import time
from datetime import UTC, datetime
from typing import Any

import pytest
from prometheus_client import REGISTRY
from structlog.testing import capture_logs

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.collectors.mt_alerts import MTSensorAlertsCollector
from meraki_dashboard_exporter.collectors.mt_sensor import MTSensorCollector
from meraki_dashboard_exporter.core.collector import MetricCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import NothingCollectedError
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.org_health import OrgHealthTracker
from meraki_dashboard_exporter.core.scheduler import EndpointScheduler, OrgShape
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

READINGS = "getOrganizationSensorReadingsLatest"
GATEWAYS = "getOrganizationSensorGatewaysConnectionsLatest"
ALERTING = "getNetworkSensorAlertsCurrentOverviewByMetric"
PROFILES = "getNetworkSensorAlertsProfiles"
RELATIONSHIPS = "getNetworkSensorRelationships"

SENSOR = "Q2XX-0000-0001"
OTHER = "Q2XX-0000-0002"
GATEWAY = "Q2XX-0000-0003"

TS = "2026-01-01T00:00:00Z"
EPOCH = datetime(2026, 1, 1, tzinfo=UTC).timestamp()

ERRORS = "io_m7kni_exporter_collector_errors_total"
READ_AT = "meraki_mt_reading_timestamp_seconds"
PRESSED_AT = "meraki_mt_button_last_press_timestamp_seconds"
TEMPERATURE = "meraki_mt_temperature_celsius"
HUMIDITY = "meraki_mt_humidity_percent"
RSSI = "meraki_mt_gateway_rssi"
CONNECTED_AT = "meraki_mt_gateway_last_connected_timestamp_seconds"
ALERTING_COUNT = "meraki_mt_alerting_sensors_count"
PROFILE_COUNT = "meraki_mt_alert_profiles"
RELATED = "meraki_mt_related_device_info"

# The shape the SDK returns when it runs out of retries.
SDK_ERROR = {"errors": ["Internal error"]}
FAILURES = [(200, SDK_ERROR), (403, {"errors": ["Forbidden"]}), (404, {"errors": ["Not found"]})]
FAILURE_IDS = ["exhausted-retries", "403", "404"]


def device(serial: str, network_id: str, model: str = "MT10", product: str = "sensor") -> dict:
    """Build one getOrganizationDevices row."""
    return {
        "serial": serial,
        "networkId": network_id,
        "productType": product,
        "model": model,
        "name": serial,
        "tags": [],
    }


def network(identifier: str, *products: str) -> dict:
    """Build one network."""
    return {
        "id": identifier,
        "name": identifier,
        "productTypes": list(products or ("sensor",)),
        "tags": [],
    }


def reading(metric: str, value: Any, ts: str = TS) -> dict[str, Any]:
    """Build one reading, whose value object is named after its metric."""
    return {"ts": ts, "metric": metric, metric: value}


def sensor(*readings: dict, serial: str = SENSOR, network_id: str = "N_1") -> dict[str, Any]:
    """Build one getOrganizationSensorReadingsLatest row."""
    return {
        "serial": serial,
        "network": {"id": network_id, "name": network_id},
        "readings": list(readings),
    }


def temperature(celsius: float, ts: str = TS) -> dict[str, Any]:
    """Build one temperature reading."""
    return reading("temperature", {"celsius": celsius, "fahrenheit": celsius * 9 / 5 + 32}, ts)


def connection(
    serial: str = SENSOR, rssi: int = -61, network_id: str = "N_1", **fields: Any
) -> dict[str, Any]:
    """Build one sensor to gateway connection."""
    return {
        "lastReportedAt": TS,
        "lastConnectedAt": TS,
        "rssi": rssi,
        "network": {"id": network_id, "name": network_id},
        "sensor": {"serial": serial, "name": serial, "mac": "02:00:00:00:00:12"},
        "gateway": {"serial": GATEWAY, "name": "gateway", "mac": "02:00:00:00:00:03"},
        **fields,
    }


def relationship(serial: str, *related: str, product: str = "sensor") -> dict[str, Any]:
    """Build one getNetworkSensorRelationships row."""
    return {
        "device": {"name": serial, "serial": serial, "productType": product},
        "relationships": {
            "livestream": {
                "relatedDevices": [{"serial": item, "productType": "camera"} for item in related]
            }
        },
    }


async def run(collector: MetricCollector) -> None:
    """Run one cycle of a collector that may have nothing answered."""
    with contextlib.suppress(NothingCollectedError):
        await collector.collect()


def errors(published: PublishedMetrics) -> float:
    """Add up the collector errors."""
    return sum(published.series(ERRORS).values())


def attempted_operations() -> set[str]:
    """Return the operations the exporter counted an attempt for."""
    attempts = PublishedMetrics(REGISTRY).series("meraki_exporter_api_request_attempts_total")
    return {dict(key)["operation"] for key in attempts}


def labels(published: PublishedMetrics, metric: str) -> list[dict[str, str]]:
    """Return the label sets of a metric."""
    return [dict(key) for key in published.series(metric)]


def serve_estate(dashboard: FakeDashboard) -> None:
    """One organisation: sensors in N_1 and N_2, and a switch alone in N_3."""
    dashboard.reply("getOrganizations", [{"id": "1", "name": "Org 1"}])
    dashboard.reply("getOrganization", {"id": "1", "name": "Org 1"})
    dashboard.reply(
        "getOrganizationNetworks",
        [network("N_1"), network("N_2"), network("N_3", "switch")],
    )
    dashboard.reply(
        "getOrganizationDevices",
        [
            # The sensors come last: rows that are skipped must not end the loop.
            device(GATEWAY, "N_3", "MS120-8", "switch"),
            device(OTHER, "N_2", "MT40"),
            device(SENSOR, "N_1"),
        ],
    )
    dashboard.reply(READINGS, [])
    dashboard.reply(GATEWAYS, {"items": []})
    dashboard.reply(ALERTING, {"supportedMetrics": [], "counts": {}})
    dashboard.reply(PROFILES, [])
    dashboard.reply(RELATIONSHIPS, [])


class SensorBehaviour(CollectorBehaviourTest):
    """The collector of sensor readings and gateway connections."""

    collector_class = MTSensorCollector

    @pytest.fixture(autouse=True)
    def estate(self, setup_env: None, dashboard: FakeDashboard) -> None:
        """Serve the estate."""
        serve_estate(dashboard)


class AlertsBehaviour(CollectorBehaviourTest):
    """The collector of alerting counts, alert profiles and relationships."""

    collector_class = MTSensorAlertsCollector

    @pytest.fixture(autouse=True)
    def estate(self, setup_env: None, dashboard: FakeDashboard) -> None:
        """Serve the estate."""
        serve_estate(dashboard)


class TestReadings(SensorBehaviour):
    """getOrganizationSensorReadingsLatest."""

    @pytest.mark.parametrize(
        ("metric", "value", "name", "expected"),
        [
            ("temperature", {"celsius": 22.11, "fahrenheit": 71.8}, TEMPERATURE, 22.11),
            ("temperature", {"celsius": -5.5, "fahrenheit": 22.1}, TEMPERATURE, -5.5),
            ("humidity", {"relativePercentage": 65}, HUMIDITY, 65),
            ("co2", {"concentration": 472}, "meraki_mt_co2_ppm", 472),
            # The API reference gives micrograms per cubic metre; the metric name says ppb.
            ("tvoc", {"concentration": 58}, "meraki_mt_tvoc_ppb", 58),
            ("pm25", {"concentration": 3}, "meraki_mt_pm25_ug_m3", 3),
            ("pm10", {"concentration": 7}, "meraki_mt_pm10_ug_m3", 7),
            ("no2", {"concentration": 11}, "meraki_mt_no2_ppb", 11),
            ("o3", {"concentration": 13}, "meraki_mt_o3_ppb", 13),
            ("noise", {"ambient": {"level": 56}}, "meraki_mt_noise_db", 56),
            ("indoorAirQuality", {"score": 97}, "meraki_mt_indoor_air_quality_score", 97),
            ("battery", {"percentage": 91}, "meraki_mt_battery_percent", 91),
            ("voltage", {"level": 239.4}, "meraki_mt_voltage_volts", 239.4),
            ("current", {"draw": 0.29}, "meraki_mt_current_amps", 0.29),
            ("realPower", {"draw": 39.0}, "meraki_mt_real_power_watts", 39.0),
            ("apparentPower", {"draw": 69.4}, "meraki_mt_apparent_power_va", 69.4),
            ("powerFactor", {"percentage": 56}, "meraki_mt_power_factor_percent", 56),
            ("frequency", {"level": 50.1}, "meraki_mt_frequency_hz", 50.1),
            ("door", {"open": True}, "meraki_mt_door_status", 1),
            ("door", {"open": False}, "meraki_mt_door_status", 0),
            ("water", {"present": True}, "meraki_mt_water_detected", 1),
            ("water", {"present": False}, "meraki_mt_water_detected", 0),
            ("downstreamPower", {"enabled": True}, "meraki_mt_downstream_power_enabled", 1),
            ("downstreamPower", {"enabled": False}, "meraki_mt_downstream_power_enabled", 0),
            ("remoteLockoutSwitch", {"locked": True}, "meraki_mt_remote_lockout_status", 1),
            ("remoteLockoutSwitch", {"locked": False}, "meraki_mt_remote_lockout_status", 0),
        ],
    )
    async def test_each_documented_reading(
        self, collector, dashboard, published, metric, value, name, expected
    ) -> None:
        """The value lands on the metric of its unit, with the time it was taken."""
        dashboard.reply(READINGS, [sensor(reading(metric, value))])

        await collector.collect()

        assert published.series(name) == {
            frozenset({
                ("org_id", "1"),
                ("network_id", "N_1"),
                ("serial", SENSOR),
                ("model", "MT10"),
                ("device_type", "MT"),
            }): expected
        }
        assert published.value(READ_AT, serial=SENSOR, metric=metric) == EPOCH

    async def test_raw_temperature_does_not_replace_the_calibrated_one(
        self, collector, dashboard, published
    ) -> None:
        """rawTemperature ignores the calibration offset (API reference)."""
        dashboard.reply(
            READINGS,
            [sensor(temperature(20.0), reading("rawTemperature", {"celsius": 25.0}))],
        )

        await collector.collect()

        assert published.value(TEMPERATURE, serial=SENSOR) == 20.0

    async def test_two_sensors_keep_their_own_values(self, collector, dashboard, published) -> None:
        """Each series carries the network and model of its own sensor."""
        dashboard.reply(
            READINGS,
            [sensor(temperature(20.0)), sensor(temperature(30.0), serial=OTHER, network_id="N_2")],
        )

        await collector.collect()

        assert published.value(TEMPERATURE, serial=SENSOR, network_id="N_1", model="MT10") == 20
        assert published.value(TEMPERATURE, serial=OTHER, network_id="N_2", model="MT40") == 30

    async def test_a_row_without_a_network_uses_the_inventory_one(
        self, collector, dashboard, published
    ) -> None:
        """network is not a required field of the row."""
        row = sensor(temperature(20.0))
        del row["network"]
        dashboard.reply(READINGS, [row])

        await collector.collect()

        assert published.value(TEMPERATURE, serial=SENSOR, network_id="N_1") == 20

    async def test_the_organization_list_comes_from_the_shared_cache(
        self, collector, dashboard
    ) -> None:
        """Two runs ask for the organisations once."""
        await collector.collect()
        await collector.collect()

        assert len(dashboard.sent("getOrganizations")) == 1

    async def test_a_button_press(self, collector, dashboard, published) -> None:
        """The press is published as the time it happened, by press type."""
        dashboard.reply(READINGS, [sensor(reading("button", {"pressType": "short"}))])

        await collector.collect()

        assert published.value(PRESSED_AT, serial=SENSOR, press_type="short") == EPOCH

    @pytest.mark.parametrize(
        "broken",
        [
            {"ts": TS, "metric": "temperature"},
            {"ts": TS, "metric": "temperature", "temperature": None},
            {"ts": TS, "metric": "temperature", "temperature": {}},
            {"ts": TS, "metric": "temperature", "temperature": {"celsius": None}},
            {"ts": TS, "metric": "door", "door": {}},
            {"ts": TS, "metric": "button", "button": None},
            {"ts": TS, "metric": "noise", "noise": {}},
            {"ts": TS, "metric": "somethingNew", "somethingNew": {"level": 1}},
        ],
    )
    async def test_a_reading_without_a_value_costs_only_itself(
        self, collector, dashboard, published, broken
    ) -> None:
        """The value objects are nullable: nothing is invented, and the rest is kept."""
        dashboard.reply(READINGS, [sensor(broken, reading("humidity", {"relativePercentage": 40}))])

        await collector.collect()

        assert published.value(HUMIDITY, serial=SENSOR) == 40
        for name in (TEMPERATURE, "meraki_mt_door_status", "meraki_mt_noise_db", PRESSED_AT):
            assert published.series(name) == {}, name

    @pytest.mark.parametrize("ts", [None, "not a time"])
    async def test_a_reading_without_a_time_keeps_its_value(
        self, collector, dashboard, published, ts
    ) -> None:
        """Current behaviour, unconfirmed: no timestamp series is made up."""
        item = temperature(21.0)
        item["ts"] = ts
        dashboard.reply(READINGS, [sensor(item)])

        await collector.collect()

        assert published.value(TEMPERATURE, serial=SENSOR) == 21
        assert published.series(READ_AT) == {}

    async def test_nothing_to_read(self, collector, published) -> None:
        """An organisation with no readings publishes none, and that is not an error."""
        await collector.collect()

        assert published.series(TEMPERATURE) == {}
        assert published.series(RSSI) == {}
        assert errors(published) == 0

    async def test_every_page_is_read(self, collector, dashboard, published) -> None:
        """The operation is paginated."""
        dashboard.reply(
            READINGS,
            pages=[
                [sensor(temperature(20.0))],
                [sensor(temperature(30.0), serial=OTHER, network_id="N_2")],
            ],
        )

        await collector.collect()

        assert len(published.series(TEMPERATURE)) == 2


class TestGateways(SensorBehaviour):
    """getOrganizationSensorGatewaysConnectionsLatest."""

    async def test_signal_and_last_connection(self, collector, dashboard, published) -> None:
        """RSSI and the time of the last connection, per sensor and gateway."""
        dashboard.reply(GATEWAYS, {"items": [connection()]})

        await collector.collect()

        key = frozenset({
            ("org_id", "1"),
            ("network_id", "N_1"),
            ("serial", SENSOR),
            ("gateway_serial", GATEWAY),
        })
        assert published.series(RSSI) == {key: -61}
        assert published.series(CONNECTED_AT) == {key: EPOCH}

    @pytest.mark.parametrize("value", [None, "missing"])
    async def test_the_last_connection_is_optional(
        self, collector, dashboard, published, value
    ) -> None:
        """lastConnectedAt is not a required field."""
        item = connection(lastConnectedAt=value)
        if value == "missing":
            del item["lastConnectedAt"]
        dashboard.reply(GATEWAYS, {"items": [item]})

        await collector.collect()

        assert published.value(RSSI, serial=SENSOR) == -61
        assert published.series(CONNECTED_AT) == {}

    async def test_every_page_is_read(self, collector, dashboard, published) -> None:
        """The operation is paginated."""
        dashboard.reply(
            GATEWAYS,
            pages=[
                {"items": [connection()]},
                {"items": [connection(OTHER, -40, "N_2")]},
            ],
        )

        await collector.collect()

        assert published.value(RSSI, serial=SENSOR) == -61
        assert published.value(RSSI, serial=OTHER) == -40


class TestSensorFailures(SensorBehaviour):
    """A request that does not answer."""

    @pytest.mark.parametrize(("status", "body"), FAILURES, ids=FAILURE_IDS)
    async def test_failed_readings_leave_the_gateways(
        self, collector, dashboard, published, status, body
    ) -> None:
        """No reading is invented, and the other operation is still published."""
        dashboard.reply(READINGS, body, status=status)
        dashboard.reply(GATEWAYS, {"items": [connection()]})

        await collector.collect()

        assert published.series(TEMPERATURE) == {}
        assert published.value(RSSI, serial=SENSOR) == -61
        # docs/upgrading.md: a 404 adds nothing to the error counter.
        assert errors(published) == (0 if status == 404 else 1)

    @pytest.mark.parametrize(("status", "body"), FAILURES, ids=FAILURE_IDS)
    async def test_failed_gateways_leave_the_readings(
        self, collector, dashboard, published, status, body
    ) -> None:
        """No signal strength is invented, and the readings are still published."""
        dashboard.reply(READINGS, [sensor(temperature(20.0))])
        dashboard.reply(GATEWAYS, body, status=status)

        await collector.collect()

        assert published.value(TEMPERATURE, serial=SENSOR) == 20
        assert published.series(RSSI) == {}
        # docs/upgrading.md: a 404 adds nothing to the error counter.
        assert errors(published) == (0 if status == 404 else 1)

    async def test_a_failure_keeps_the_last_values(self, collector, dashboard, published) -> None:
        """A failed request writes neither a zero nor a new value."""
        dashboard.reply(READINGS, [sensor(temperature(20.0))])
        dashboard.reply(GATEWAYS, {"items": [connection()]})
        await collector.collect()
        dashboard.reply(READINGS, SDK_ERROR)
        dashboard.reply(GATEWAYS, SDK_ERROR)

        await run(collector)

        assert published.value(TEMPERATURE, serial=SENSOR) == 20
        assert published.value(RSSI, serial=SENSOR) == -61

    async def test_nothing_answered_is_a_failed_run(self, collector, dashboard) -> None:
        """A run that collected nothing must not look like a success (#1401)."""
        dashboard.reply(READINGS, SDK_ERROR)
        dashboard.reply(GATEWAYS, SDK_ERROR)

        with pytest.raises(NothingCollectedError):
            await collector.collect()

    async def test_one_organization_failing_leaves_the_other(
        self, collector, dashboard, published
    ) -> None:
        """Each organisation is fetched on its own."""
        dashboard.reply(
            "getOrganizations", [{"id": "1", "name": "Org 1"}, {"id": "2", "name": "Org 2"}]
        )
        dashboard.reply("getOrganizationNetworks", [network("N_9")], organizationId="2")
        dashboard.reply("getOrganizationDevices", [device(OTHER, "N_9")], organizationId="2")
        dashboard.reply(READINGS, SDK_ERROR, organizationId="1")
        dashboard.reply(
            READINGS,
            [sensor(temperature(30.0), serial=OTHER, network_id="N_9")],
            organizationId="2",
        )

        await collector.collect()

        assert published.value(TEMPERATURE, org_id="2", serial=OTHER) == 30
        assert published.value(TEMPERATURE, org_id="1") is None


class TestMalformedRows(SensorBehaviour):
    """Rows the collector cannot use."""

    async def test_a_value_that_is_not_a_number_costs_only_itself(
        self, collector, dashboard, published
    ) -> None:
        """The sensor's other readings keep their values and times."""
        dashboard.reply(
            READINGS,
            [
                sensor(
                    reading("temperature", {"celsius": "warm"}),
                    reading("humidity", {"relativePercentage": 40}),
                    reading("battery", None),
                    reading("rawTemperature", {"celsius": 25.0}),
                    reading("somethingNew", {"level": 1}),
                    reading("button", {"pressType": "short"}),
                    {"ts": TS},
                )
            ],
        )

        with contextlib.suppress(ValueError):
            await collector.collect()

        assert published.value(HUMIDITY, org_id="1", serial=SENSOR) == 40
        assert published.value(PRESSED_AT, serial=SENSOR, press_type="short") == EPOCH
        assert "humidity" in {item["metric"] for item in labels(published, READ_AT)}

    @pytest.mark.parametrize("value", [{"present": None}, {"unexpected": True}])
    async def test_water_without_a_reading_is_not_dry(
        self, collector, dashboard, published, value
    ) -> None:
        """water.present says whether water is detected: without it nothing is known."""
        dashboard.reply(READINGS, [sensor(reading("water", value))])

        await collector.collect()

        assert published.series("meraki_mt_water_detected") == {}
        assert published.series(READ_AT) == {}

    async def test_only_sensors_of_the_inventory_are_published(
        self, collector, dashboard, published
    ) -> None:
        """A serial that is not an MT device of the organisation has no labels to carry."""
        dashboard.reply(
            READINGS,
            [
                sensor(temperature(1.0), serial="Q2XX-0000-0099"),
                sensor(temperature(2.0), serial=GATEWAY, network_id="N_3"),
                sensor(temperature(20.0)),
            ],
        )

        await collector.collect()

        assert [item["serial"] for item in labels(published, TEMPERATURE)] == [SENSOR]

    @pytest.mark.parametrize(
        "press",
        [
            reading("button", {}),
            reading("button", {"pressType": None}),
            reading("button", {"pressType": "double"}),
            reading("button", {"pressType": "short"}, None),  # type: ignore[arg-type]
            reading("button", {"pressType": "short"}, "not a time"),
        ],
    )
    async def test_a_press_needs_a_documented_type_and_a_time(
        self, collector, dashboard, published, press
    ) -> None:
        """pressType is long or short, and the value is the time of the press."""
        dashboard.reply(READINGS, [sensor(press, temperature(20.0))])

        await collector.collect()

        assert published.series(PRESSED_AT) == {}
        assert published.value(TEMPERATURE, serial=SENSOR) == 20

    async def test_a_connection_with_an_unreadable_time(
        self, collector, dashboard, published
    ) -> None:
        """The signal strength is kept, no timestamp series is published and no error is logged."""
        dashboard.reply(GATEWAYS, {"items": [connection(lastConnectedAt="yesterday")]})

        with capture_logs() as logs:
            await collector.collect()

        assert published.value(RSSI, serial=SENSOR) == -61
        assert published.series(CONNECTED_AT) == {}
        assert not any(event.get("log_level") == "error" or event.get("exc_info") for event in logs)

    async def test_a_connection_without_a_signal_strength(
        self, collector, dashboard, published
    ) -> None:
        """No zero is written for it, no series is published and no error is logged."""
        dashboard.reply(GATEWAYS, {"items": [connection(rssi=None)]})

        with capture_logs() as logs:
            await collector.collect()

        assert published.series(RSSI) == {}
        assert published.value(CONNECTED_AT, serial=SENSOR) == EPOCH
        assert not any(event.get("log_level") == "error" or event.get("exc_info") for event in logs)

    async def test_requests_are_paced_and_unfiltered(
        self, collector, dashboard, rate_limiter
    ) -> None:
        """#553: the shared limiter paces each request, and readings name no serials."""
        await collector.collect()

        assert rate_limiter.acquire.await_count == len(dashboard.requests)
        assert set(dashboard.sent(READINGS)[0].query) == {"perPage"}
        assert {READINGS, GATEWAYS} <= attempted_operations()


class TestSensorOrganizations(SensorBehaviour):
    """How many organisations answer."""

    async def test_no_organization_is_not_a_failure(self, collector, dashboard) -> None:
        """There is nothing to collect."""
        dashboard.reply("getOrganizations", [])

        await collector.collect()

        assert dashboard.sent(READINGS) == []


class TestSensorLists(SensorBehaviour):
    """The organisations and devices that the collector works through."""

    async def test_lists_are_fetched(self, collector, dashboard, published) -> None:
        """Readings are published for the sensors the organisation lists."""
        dashboard.reply(READINGS, [sensor(temperature(20.0))])

        await collector.collect()

        assert published.value(TEMPERATURE, org_id="1", serial=SENSOR, model="MT10") == 20

    @pytest.mark.parametrize("operation", ["getOrganizations", "getOrganizationDevices"])
    async def test_an_error_shape_is_not_a_list(
        self, collector, dashboard, published, operation
    ) -> None:
        """The exhausted-retry shape must not be read as organisations or devices."""
        dashboard.reply(operation, SDK_ERROR)
        dashboard.reply(READINGS, [sensor(temperature(20.0))])

        with contextlib.suppress(Exception):
            await collector.collect()

        assert dashboard.sent(READINGS) == []
        assert published.series(TEMPERATURE) == {}
        assert errors(published) >= 1


class TestSensorFilters(SensorBehaviour):
    """The operator's network filter and organisation id."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude one sensor network and name the organisation."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", "N_2")
        monkeypatch.setenv("MERAKI_EXPORTER_MERAKI__ORG_ID", "1")
        return Settings()

    async def test_excluded_networks_publish_nothing(self, collector, dashboard, published) -> None:
        """The organisation-wide answers still list them, so their rows are dropped."""
        dashboard.reply(
            READINGS,
            [sensor(temperature(20.0)), sensor(temperature(30.0), serial=OTHER, network_id="N_2")],
        )
        dashboard.reply(GATEWAYS, {"items": [connection(), connection(OTHER, -40, "N_2")]})

        await collector.collect()

        for name in (TEMPERATURE, READ_AT, RSSI, CONNECTED_AT):
            assert [item["network_id"] for item in labels(published, name)] == ["N_1"], name

    async def test_each_organization_is_filtered_by_its_own_networks(
        self, collector, dashboard, published, settings: Settings
    ) -> None:
        """A second organisation's rows are checked against its own network list."""
        settings.meraki.org_id = None
        dashboard.reply(
            "getOrganizations", [{"id": "1", "name": "Org 1"}, {"id": "2", "name": "Org 2"}]
        )
        dashboard.reply("getOrganizationNetworks", [network("N_9")], organizationId="2")
        dashboard.reply("getOrganizationDevices", [device(OTHER, "N_9")], organizationId="2")
        dashboard.reply(GATEWAYS, {"items": [connection(OTHER, -40, "N_9")]}, organizationId="2")
        reading = sensor(temperature(30.0), serial=OTHER, network_id="N_9")
        dashboard.reply(READINGS, [reading], organizationId="2")

        await collector.collect()

        assert published.value(TEMPERATURE, org_id="2", serial=OTHER) == 30

        assert published.value(RSSI, org_id="2", serial=OTHER) == -40

    async def test_only_the_configured_organization(self, collector, dashboard) -> None:
        """MERAKI_EXPORTER_MERAKI__ORG_ID."""
        await collector.collect()

        for operation in (READINGS, GATEWAYS):
            assert [item.path["organizationId"] for item in dashboard.sent(operation)] == ["1"]


class TestAlertingCounts(AlertsBehaviour):
    """getNetworkSensorAlertsCurrentOverviewByMetric."""

    async def test_every_count_of_every_sensor_network(
        self, collector, dashboard, published
    ) -> None:
        """Each metric is a series, zero included, and noise is read from its ambient count."""
        counts = {
            "apparentPower": 1,
            "co2": 2,
            "current": 3,
            "door": 4,
            "frequency": 5,
            "humidity": 6,
            "indoorAirQuality": 7,
            "noise": {"ambient": 8},
            "pm25": 9,
            "powerFactor": 10,
            "realPower": 11,
            "temperature": 12,
            "tvoc": 13,
            "upstreamPower": 14,
            "voltage": 15,
            "water": 0,
        }
        dashboard.reply(ALERTING, {"supportedMetrics": [], "counts": counts}, networkId="N_1")
        dashboard.reply(ALERTING, {"counts": {"door": 0}}, networkId="N_2")

        await collector.collect()

        assert {
            (item["org_id"], item["network_id"], item["metric"]): published.value(
                ALERTING_COUNT, **item
            )
            for item in labels(published, ALERTING_COUNT)
        } == {
            ("1", "N_2", "door"): 0,
            **{
                ("1", "N_1", name): value["ambient"] if name == "noise" else value
                for name, value in counts.items()
            },
        }
        for operation in (ALERTING, PROFILES, RELATIONSHIPS):
            assert sorted(item.path["networkId"] for item in dashboard.sent(operation)) == [
                "N_1",
                "N_2",
            ]

    async def test_missing_counts_are_not_zeros(self, collector, dashboard, published) -> None:
        """A metric the answer does not name has no series."""
        dashboard.reply(ALERTING, {"supportedMetrics": ["door"]})

        await collector.collect()

        assert published.series(ALERTING_COUNT) == {}


class TestUnusableCounts(AlertsBehaviour):
    """Values that are not the documented integers."""

    async def test_they_publish_nothing(self, collector, dashboard, published) -> None:
        """Current behaviour, unconfirmed: nested integers are added up."""
        counts = {
            "door": None,
            "co2": "3",
            "water": True,
            "tvoc": {},
            "noise": {"ambient": 1, "another": 2, "flag": True},
        }
        dashboard.reply(ALERTING, {"counts": counts}, networkId="N_1")

        await collector.collect()

        assert {item["metric"] for item in labels(published, ALERTING_COUNT)} == {"noise"}
        assert published.value(ALERTING_COUNT, metric="noise") == 3


class TestProfiles(AlertsBehaviour):
    """getNetworkSensorAlertsProfiles."""

    async def test_profiles_are_counted_per_network(self, collector, dashboard, published) -> None:
        """A network without profiles reads 0."""
        profiles = [{"profileId": str(number), "name": "p"} for number in range(3)]
        dashboard.reply(PROFILES, profiles, networkId="N_1")

        await collector.collect()

        assert published.value(PROFILE_COUNT, org_id="1", network_id="N_1") == 3
        assert published.value(PROFILE_COUNT, org_id="1", network_id="N_2") == 0
        assert published.value(PROFILE_COUNT, network_id="N_3") is None


class TestRelationships(AlertsBehaviour):
    """getNetworkSensorRelationships."""

    async def test_each_link_is_published(self, collector, dashboard, published) -> None:
        """One series per sensor and related device; a sensor without links has none."""
        dashboard.reply(
            RELATIONSHIPS,
            [relationship(SENSOR, "Q2XX-0000-0008", "Q2XX-0000-0009"), relationship(OTHER)],
            networkId="N_1",
        )

        await collector.collect()

        assert published.series(RELATED) == {
            frozenset({
                ("org_id", "1"),
                ("network_id", "N_1"),
                ("sensor_serial", SENSOR),
                ("related_serial", related),
                ("product_type", "camera"),
            }): 1
            for related in ("Q2XX-0000-0008", "Q2XX-0000-0009")
        }

    async def test_incomplete_rows_cost_only_themselves(
        self, collector, dashboard, published
    ) -> None:
        """A link needs both serials; the product type may be missing."""
        no_type = relationship(OTHER)
        no_type["relationships"]["livestream"]["relatedDevices"] = [
            {"productType": "camera"},
            {"serial": "Q2XX-0000-0009"},
        ]
        dashboard.reply(
            RELATIONSHIPS,
            [
                {"device": {"serial": SENSOR}},
                {"device": {"serial": SENSOR}, "relationships": {}},
                {"relationships": relationship(SENSOR, "Q2XX-0000-0008")["relationships"]},
                {"device": "not an object"},
                no_type,
            ],
            networkId="N_1",
        )

        await collector.collect()

        assert labels(published, RELATED) == [
            {
                "org_id": "1",
                "network_id": "N_1",
                "sensor_serial": OTHER,
                "related_serial": "Q2XX-0000-0009",
                "product_type": "",
            }
        ]


class TestAlertsOrganizations(AlertsBehaviour):
    """Several organisations, and the shared back-off."""

    @pytest.fixture
    def health(self) -> OrgHealthTracker:
        """Provide the tracker the manager shares between collectors."""
        return OrgHealthTracker(base_backoff=600, max_backoff=600)

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, health
    ) -> MTSensorAlertsCollector:
        """Build the collector with the tracker."""
        return MTSensorAlertsCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            org_health_tracker=health,
        )

    @staticmethod
    def two(dashboard: FakeDashboard) -> None:
        """Add a second organisation with one sensor network."""
        dashboard.reply(
            "getOrganizations", [{"id": "1", "name": "Org 1"}, {"id": "2", "name": "Org 2"}]
        )
        dashboard.reply("getOrganizationNetworks", [network("N_9")], organizationId="2")
        dashboard.reply("getOrganizationDevices", [device(OTHER, "N_9")], organizationId="2")

    @staticmethod
    def back_off(health: OrgHealthTracker, org_id: str) -> None:
        """Fail an organisation until the tracker stops it."""
        while health.should_collect(org_id):
            health.record_failure(org_id, f"Org {org_id}")

    async def test_an_organization_in_backoff_is_skipped(
        self, collector, dashboard, published, health
    ) -> None:
        """F-169: the other one is still collected."""
        self.two(dashboard)
        self.back_off(health, "1")

        await collector.collect()

        assert [item.path["networkId"] for item in dashboard.sent(PROFILES)] == ["N_9"]
        assert [item["org_id"] for item in labels(published, PROFILE_COUNT)] == ["2"]

    async def test_all_organizations_in_backoff_is_a_failed_run(
        self, collector, dashboard, health
    ) -> None:
        """#509."""
        self.back_off(health, "1")

        with pytest.raises(NothingCollectedError):
            await collector.collect()

    async def test_no_organization_is_not_a_failure(self, collector, dashboard) -> None:
        """There is nothing to collect."""
        dashboard.reply("getOrganizations", [])

        await collector.collect()

        assert dashboard.sent(PROFILES) == []

    async def test_one_organization_without_a_network_list_leaves_the_other(
        self, collector, dashboard, published
    ) -> None:
        """#509: a partial failure is not a failed run."""
        self.two(dashboard)
        dashboard.reply("getOrganizationNetworks", SDK_ERROR, organizationId="1")

        await collector.collect()

        assert [item["org_id"] for item in labels(published, PROFILE_COUNT)] == ["2"]
        assert errors(published) >= 1

    async def test_no_network_list_at_all_is_a_failed_run(self, collector, dashboard) -> None:
        """#509."""
        dashboard.reply("getOrganizationNetworks", SDK_ERROR)

        with pytest.raises(NothingCollectedError):
            await collector.collect()


class TestAlertsFailures(AlertsBehaviour):
    """A request that does not answer."""

    @pytest.mark.parametrize(("status", "body"), FAILURES, ids=FAILURE_IDS)
    @pytest.mark.parametrize(
        ("operation", "metric"),
        [(ALERTING, ALERTING_COUNT), (PROFILES, PROFILE_COUNT), (RELATIONSHIPS, RELATED)],
        ids=["alerting", "profiles", "relationships"],
    )
    async def test_one_network_failing_costs_only_itself(
        self, collector, dashboard, published, operation, metric, status, body
    ) -> None:
        """No zero is written for the failed network, and the others are still published."""
        dashboard.reply(ALERTING, {"counts": {"door": 1}})
        dashboard.reply(PROFILES, [{"profileId": "1"}])
        dashboard.reply(RELATIONSHIPS, [relationship(SENSOR, "Q2XX-0000-0008")])
        dashboard.reply(operation, body, status=status, networkId="N_1")

        await collector.collect()

        for name in (ALERTING_COUNT, PROFILE_COUNT, RELATED):
            expected = ["N_2"] if name == metric else ["N_1", "N_2"]
            assert sorted(item["network_id"] for item in labels(published, name)) == expected, name
        # docs/upgrading.md: a 404 adds nothing to the error counter.
        assert errors(published) == (0 if status == 404 else 1)

    async def test_nothing_answered_is_a_failed_run(self, collector, dashboard) -> None:
        """A run that collected nothing must not look like a success (#1401)."""
        for operation in (ALERTING, PROFILES, RELATIONSHIPS):
            dashboard.reply(operation, SDK_ERROR)

        with pytest.raises(NothingCollectedError):
            await collector.collect()

    async def test_an_unavailable_endpoint_is_an_answer(self, collector, dashboard) -> None:
        """#629: a 404 means there is nothing to ask for, so the run does not fail."""
        for operation in (ALERTING, PROFILES, RELATIONSHIPS):
            dashboard.reply(operation, {"errors": ["Not found"]}, status=404)

        await collector.collect()


class TestAlertsFiltersAndLoad(AlertsBehaviour):
    """The network filter and what the collector costs the API."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude one sensor network."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", "N_2")
        return Settings()

    async def test_excluded_networks_are_not_asked(self, collector, dashboard, published) -> None:
        """No request names an excluded network."""
        dashboard.reply(ALERTING, {"counts": {"door": 1}})

        await collector.collect()

        for operation in (ALERTING, PROFILES, RELATIONSHIPS):
            assert [item.path["networkId"] for item in dashboard.sent(operation)] == ["N_1"]
        assert [item["network_id"] for item in labels(published, ALERTING_COUNT)] == ["N_1"]

    async def test_requests_are_paced_and_counted(
        self, collector, dashboard, published, rate_limiter
    ) -> None:
        """One limiter paces every collector, and the exporter reports its own calls."""
        await collector.collect()

        assert rate_limiter.acquire.await_count == len(dashboard.requests)
        calls = "meraki_exporter_collector_api_calls_total"
        for operation in (ALERTING, PROFILES, RELATIONSHIPS):
            found = published.value(
                calls,
                io_m7kni_exporter_collector_name="MTSensorAlertsCollector",
                endpoint=operation,
            )
            assert found == 1, operation
        assert {ALERTING, PROFILES, RELATIONSHIPS} <= attempted_operations()


class Clock:
    """Moves both clocks forward without waiting."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the clocks."""
        self.ahead = 0.0
        wall, steady = time.time, time.monotonic
        monkeypatch.setattr(time, "time", lambda: wall() + self.ahead)
        monkeypatch.setattr(time, "monotonic", lambda: steady() + self.ahead)


class Scheduled(CollectorBehaviourTest):
    """A collector with a real scheduler and expiry, wired as the manager does."""

    @pytest.fixture(autouse=True)
    def estate(self, setup_env: None, dashboard: FakeDashboard) -> None:
        """Serve the estate."""
        serve_estate(dashboard)

    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> Clock:
        """Provide a clock the test can move."""
        return Clock(monkeypatch)

    @pytest.fixture
    def scheduler(self, settings, rate_limiter) -> EndpointScheduler:
        """Register the collector's groups for an organisation with 7 sensor networks."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(self.collector_class.endpoint_groups)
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
    ) -> MetricCollector:
        """Build the collector with every shared service."""
        return self.collector_class(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            expiration_manager=expiration,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
        )

    @staticmethod
    def succeeded(scheduler: EndpointScheduler) -> set[str]:
        """Return the groups the scheduler has recorded a success for."""
        return {
            group["name"]
            for group in scheduler.diagnostics()["groups"]
            if group["last_success_timestamp_seconds"] is not None
        }


class TestSensorSchedule(Scheduled):
    """Readings and gateways under the scheduler."""

    collector_class = MTSensorCollector

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Pin the interval, so series live 2000 s."""
        monkeypatch.setenv(
            "MERAKI_EXPORTER_SCHEDULER__GROUP_INTERVAL_OVERRIDES",
            '{"mt_sensor_readings": 1000}',
        )
        monkeypatch.setenv("MERAKI_EXPORTER_MONITORING__METRIC_TTL_MULTIPLIER", "2")
        return Settings()

    async def test_the_readings_wait_for_their_interval(
        self, collector, dashboard, scheduler, clock
    ) -> None:
        """A group that just succeeded is not due again."""
        await collector.collect()
        clock.ahead = 800
        await collector.collect()
        assert len(dashboard.sent(READINGS)) == 1
        assert self.succeeded(scheduler) == {"mt_sensor_readings"}

        clock.ahead = 1001
        await collector.collect()
        assert len(dashboard.sent(READINGS)) == 2

    async def test_one_due_cycle_polls_both_sensor_operations_for_each_organization(
        self, collector, dashboard, scheduler, clock
    ) -> None:
        """The group clock belongs to the cycle, not to the first organisation."""
        dashboard.reply(
            "getOrganizations", [{"id": "1", "name": "Org 1"}, {"id": "2", "name": "Org 2"}]
        )
        dashboard.reply("getOrganizationNetworks", [network("N_9")], organizationId="2")
        dashboard.reply(
            "getOrganizationDevices", [device("Q2XX-0000-0009", "N_9")], organizationId="2"
        )

        await collector.collect()

        sent = {
            operation: [request.path["organizationId"] for request in dashboard.sent(operation)]
            for operation in (READINGS, GATEWAYS)
        }
        assert sent == {READINGS: ["1", "2"], GATEWAYS: ["1", "2"]}, (
            "a due MT cycle must poll both operations for both organisations"
        )
        [first] = scheduler.diagnostics()["groups"]
        assert first["attempts"] == 1
        assert first["last_success_timestamp_seconds"] is not None

        clock.ahead = 800
        await collector.collect()

        assert all(len(dashboard.sent(operation)) == 2 for operation in sent)
        [second] = scheduler.diagnostics()["groups"]
        assert second["attempts"] == first["attempts"]
        assert second["last_success_timestamp_seconds"] == first["last_success_timestamp_seconds"]

    async def test_a_failure_is_not_recorded_as_a_success(
        self, collector, dashboard, scheduler
    ) -> None:
        """The failed group is retried instead of waiting a whole interval."""
        dashboard.reply(READINGS, SDK_ERROR)
        dashboard.reply(GATEWAYS, SDK_ERROR)

        await run(collector)

        assert self.succeeded(scheduler) == set()

    async def test_series_live_for_their_lifetime_and_then_go(
        self, collector, dashboard, published, expiration, clock
    ) -> None:
        """A sensor that stops answering leaves, it does not keep its last value for ever."""
        dashboard.reply(
            READINGS,
            [sensor(temperature(20.0), reading("button", {"pressType": "long"}))],
        )
        dashboard.reply(GATEWAYS, {"items": [connection()]})
        await collector.collect()
        names = (TEMPERATURE, READ_AT, PRESSED_AT, RSSI, CONNECTED_AT)

        clock.ahead = 1990
        await expiration._cleanup_expired_metrics()
        for name in names:
            assert published.series(name), name

        clock.ahead = 2010
        await expiration._cleanup_expired_metrics()
        for name in names:
            assert published.series(name) == {}, name


class TestSensorlessOrganization(Scheduled):
    """An organisation without sensors (#623)."""

    collector_class = MTSensorCollector

    async def test_nothing_is_asked(self, collector, dashboard, scheduler) -> None:
        """The group is off, so neither operation is requested."""
        shape = dict.fromkeys(OrgShape.__dataclass_fields__, 1)
        scheduler.resolve(OrgShape(**{**shape, "org_id": "1", "sensor_count": 0}))

        await collector.collect()

        assert dashboard.sent(READINGS) == dashboard.sent(GATEWAYS) == []


class TestAlertsSchedule(Scheduled):
    """Alerting counts, profiles and relationships under the scheduler."""

    collector_class = MTSensorAlertsCollector

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Pin the three intervals."""
        monkeypatch.setenv(
            "MERAKI_EXPORTER_SCHEDULER__GROUP_INTERVAL_OVERRIDES",
            '{"mt_sensor_alerts": 1000, "mt_alert_profiles": 3000, "mt_relationships": 5000}',
        )
        monkeypatch.setenv("MERAKI_EXPORTER_MONITORING__METRIC_TTL_MULTIPLIER", "2")
        return Settings()

    async def test_demand_is_one_call_per_sensor_network(self, scheduler) -> None:
        """Each operation is asked once for each sensor network."""
        assert {
            group["name"]: group["cost_per_cycle"] for group in scheduler.diagnostics()["groups"]
        } == {"mt_sensor_alerts": 7, "mt_alert_profiles": 7, "mt_relationships": 7}

    async def test_each_group_waits_for_its_own_interval(
        self, collector, dashboard, scheduler, clock
    ) -> None:
        """A fetch of one group does not bring the others forward."""
        await collector.collect()
        clock.ahead = 1001
        await collector.collect()

        assert [len(dashboard.sent(item)) for item in (ALERTING, PROFILES, RELATIONSHIPS)] == [
            4,
            2,
            2,
        ]
        assert self.succeeded(scheduler) == {
            "mt_sensor_alerts",
            "mt_alert_profiles",
            "mt_relationships",
        }

    async def test_one_network_answering_is_a_success_and_none_is_not(
        self, collector, dashboard, scheduler
    ) -> None:
        """The scheduler page: "a partial success still advances the clock"."""
        dashboard.reply(ALERTING, SDK_ERROR, networkId="N_1")
        dashboard.reply(PROFILES, SDK_ERROR)

        await collector.collect()

        assert self.succeeded(scheduler) == {"mt_sensor_alerts", "mt_relationships"}

    async def test_each_series_lives_as_long_as_its_group(
        self, collector, dashboard, published, expiration, clock
    ) -> None:
        """A slow group's series stay between two of its fetches."""
        dashboard.reply(ALERTING, {"counts": {"door": 1}})
        dashboard.reply(PROFILES, [{"profileId": "1"}])
        dashboard.reply(RELATIONSHIPS, [relationship(SENSOR, "Q2XX-0000-0008")])
        await collector.collect()

        for ahead, left in [
            (1990, {ALERTING_COUNT, PROFILE_COUNT, RELATED}),
            (2010, {PROFILE_COUNT, RELATED}),
            (5990, {PROFILE_COUNT, RELATED}),
            (6010, {RELATED}),
            (9990, {RELATED}),
            (10010, set()),
        ]:
            clock.ahead = ahead
            await expiration._cleanup_expired_metrics()
            found = {
                name for name in (ALERTING_COUNT, PROFILE_COUNT, RELATED) if published.series(name)
            }
            assert found == left, ahead


class TestSensorsInTheDeviceCollector(CollectorBehaviourTest):
    """An MT device in the device collector."""

    collector_class = DeviceCollector

    @pytest.mark.parametrize(("status", "up"), [("online", 1), ("offline", 0)])
    async def test_availability_and_no_sensor_requests(
        self, collector, dashboard, published, status, up
    ) -> None:
        """MT devices are reported like any other; readings belong to the sensor collector."""
        serve_estate(dashboard)
        dashboard.reply("getOrganizationDevices", [device(SENSOR, "N_1")])
        dashboard.reply(
            "getOrganizationDevicesAvailabilities",
            [{"serial": SENSOR, "status": status, "network": {"id": "N_1"}, "tags": []}],
        )
        dashboard.reply("getOrganizationDevicesSystemMemoryUsageHistoryByInterval", {"items": []})

        await collector.collect()

        assert published.value("meraki_device_up", serial=SENSOR, device_type="MT") == up
        assert published.value("meraki_device_status_info", serial=SENSOR, status=status) == 1
        assert dashboard.sent(READINGS) == []
