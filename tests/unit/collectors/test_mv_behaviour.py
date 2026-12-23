"""What the exporter publishes for MV security cameras.

Operation pages are under https://developer.cisco.com/meraki/api-v1/. "Metrics page" means
docs/metrics/metrics.md. No recorded MV response exists (docs/support-matrix.md), so field shapes
come from spec/meraki-openapi.json.gz.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from prometheus_client import REGISTRY

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.scheduler import EndpointScheduler
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

ZONES = "meraki_mv_analytics_zones"
ZONE_INFO = "meraki_mv_zone_info"
PEOPLE = "meraki_mv_people_count"
MOTION = "meraki_mv_motion_based_retention_enabled"
AUDIO = "meraki_mv_audio_recording_enabled"
RESTRICTED = "meraki_mv_restricted_bandwidth_mode_enabled"
QUALITY = "meraki_mv_quality_retention_info"
SENSE = "meraki_mv_sense_enabled"
MQTT = "meraki_mv_sense_mqtt_broker_configured"
ONBOARDING = "meraki_mv_onboarding_status"
ERRORS = "io_m7kni_exporter_collector_errors_total"

ZONES_OP = "getDeviceCameraAnalyticsZones"
RECENT_OP = "getDeviceCameraAnalyticsRecent"
QUALITY_OP = "getDeviceCameraQualityAndRetention"
SENSE_OP = "getDeviceCameraSense"
ONBOARDING_OP = "getOrganizationCameraOnboardingStatuses"
FAMILIES_OF = {
    ZONES_OP: (ZONES, ZONE_INFO),
    RECENT_OP: (PEOPLE,),
    QUALITY_OP: (MOTION, AUDIO, RESTRICTED, QUALITY),
    SENSE_OP: (SENSE, MQTT),
    ONBOARDING_OP: (ONBOARDING,),
}
MV_OPERATIONS = tuple(FAMILIES_OF)
ALL_METRICS = tuple(metric for metrics in FAMILIES_OF.values() for metric in metrics)

CAMERA = "Q2XX-0000-0001"
OTHER = "Q2XX-0000-0002"
EXHAUSTED = {"errors": ["Reached retry limit"]}

LABELS = {
    "org_id": "1",
    "network_id": "N_1",
    "serial": CAMERA,
    "model": "MV12W",
    "device_type": "MV",
}


def device(
    serial: str = CAMERA, model: str = "MV12W", product: str = "camera", network: str = "N_1"
) -> dict[str, Any]:
    """Build one getOrganizationDevices row."""
    return {
        "serial": serial,
        "model": model,
        "productType": product,
        "networkId": network,
        "name": "Camera",
        "mac": "02:00:00:00:00:01",
        "tags": [],
    }


def zone(zone_id: str = "0", label: str = "Full Frame") -> dict[str, Any]:
    """Build one analytics zone, from the operation's example."""
    return {
        "id": zone_id,
        "type": "occupancy",
        "label": label,
        "regionOfInterest": {"x0": "0.00", "y0": "0.00", "x1": "1.00", "y1": "1.00"},
    }


def recent(zone_id: int = 0, average: float | None = 2.54) -> dict[str, Any]:
    """Build one recent analytics record, from the operation's example."""
    return {
        "startTs": "2026-01-01T00:00:00Z",
        "endTs": "2026-01-01T00:01:00Z",
        "zoneId": zone_id,
        "entrances": 10,
        "averageCount": average,
    }


def quality(**changes: Any) -> dict[str, Any]:
    """Build the quality and retention settings, from the operation's example."""
    return {
        "profileId": "1234",
        "motionBasedRetentionEnabled": False,
        "audioRecordingEnabled": False,
        "restrictedBandwidthModeEnabled": False,
        "quality": "Standard",
        "resolution": "1280x720",
        "motionDetectorVersion": 2,
        **changes,
    }


def sense(**changes: Any) -> dict[str, Any]:
    """Build the sense settings, from the operation's example."""
    return {
        "senseEnabled": True,
        "mqttBrokerId": "1234",
        "mqttTopics": [],
        "audioDetection": {"enabled": False},
        "detectionModelId": "1234",
        **changes,
    }


def onboarding(
    status: str | None = "complete", serial: str = CAMERA, network: str = "N_1"
) -> dict[str, Any]:
    """Build one onboarding row."""
    return {
        "networkId": network,
        "serial": serial,
        "status": status,
        "updatedAt": "2026-01-01T00:00:00Z",
    }


def serve(
    dashboard: FakeDashboard,
    devices: list[dict[str, Any]] | None = None,
    networks: tuple[str, ...] = ("N_1",),
) -> None:
    """Serve one organisation whose cameras all have the same settings."""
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
    dashboard.reply(ZONES_OP, [zone()])
    dashboard.reply(RECENT_OP, [recent()])
    dashboard.reply(QUALITY_OP, quality())
    dashboard.reply(SENSE_OP, sense())
    dashboard.reply(ONBOARDING_OP, [onboarding()])


def error_count(published: PublishedMetrics) -> float:
    """Sum the collector error counter."""
    return sum(published.series(ERRORS).values())


class Clock:
    """Moves both clocks forward without waiting."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the clocks."""
        self.ahead = 0.0
        wall, steady = time.time, time.monotonic
        monkeypatch.setattr(time, "time", lambda: wall() + self.ahead)
        monkeypatch.setattr(time, "monotonic", lambda: steady() + self.ahead)


class MVBehaviour(CollectorBehaviourTest):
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


class TestAnalytics(MVBehaviour):
    """getDeviceCameraAnalyticsZones and getDeviceCameraAnalyticsRecent."""

    async def test_one_zone(self, collector, dashboard, published) -> None:
        """The metrics page gives the labels."""
        serve(dashboard)

        await collector.collect()

        assert published.series(ZONES) == {frozenset(LABELS.items()): 1}
        assert published.series(ZONE_INFO) == {
            frozenset(
                {
                    "org_id": "1",
                    "network_id": "N_1",
                    "serial": CAMERA,
                    "zone_id": "0",
                    "zone_name": "Full Frame",
                }.items()
            ): 1
        }
        assert published.series(PEOPLE) == {frozenset({**LABELS, "zone_id": "0"}.items()): 2.54}
        assert published.series(ERRORS) == {}

    async def test_each_zone(self, collector, dashboard, published) -> None:
        """The zone id joins the count to the zone name."""
        serve(dashboard)
        dashboard.reply(ZONES_OP, [zone(), zone("1", "Door"), zone("2", "Till")])
        dashboard.reply(RECENT_OP, [recent(average=0), recent(1, 3)])

        await collector.collect()

        assert published.value(ZONES) == 3
        names = {(dict(k)["zone_id"], dict(k)["zone_name"]) for k in published.series(ZONE_INFO)}
        assert names == {("0", "Full Frame"), ("1", "Door"), ("2", "Till")}
        counts = {dict(k)["zone_id"]: v for k, v in published.series(PEOPLE).items()}
        assert counts == {"0": 0, "1": 3}

    async def test_zone_id_as_a_real_camera_sends_it(self, collector, dashboard, published) -> None:
        """A real MV12W sent zoneId where the document has id (CameraAnalyticsZone, #630)."""
        serve(dashboard)
        real = zone("7", "Door")
        real["zoneId"] = real.pop("id")
        dashboard.reply(ZONES_OP, [real])

        await collector.collect()

        assert published.value(ZONE_INFO, zone_id="7", zone_name="Door") == 1

    async def test_zone_without_a_label(self, collector, dashboard, published) -> None:
        """An unnamed zone keeps its series, with no name. Current behaviour, unconfirmed."""
        serve(dashboard)
        unnamed = zone()
        del unnamed["label"]
        dashboard.reply(ZONES_OP, [unnamed])

        await collector.collect()

        assert published.value(ZONE_INFO, zone_name="") == 1

    async def test_people_are_asked_for(self, collector, dashboard) -> None:
        """ObjectType is person or vehicle, and defaults to person."""
        serve(dashboard)

        await collector.collect()

        (request,) = dashboard.sent(RECENT_OP)
        assert request.query.get("objectType", "person") == "person"

    async def test_no_zones(self, collector, dashboard, published) -> None:
        """A camera without zones has 0 zones and no people count."""
        serve(dashboard)
        dashboard.reply(ZONES_OP, [])
        dashboard.reply(RECENT_OP, [])

        await collector.collect()

        assert published.value(ZONES, serial=CAMERA) == 0
        assert published.series(ZONE_INFO) == {}
        assert published.series(PEOPLE) == {}
        assert published.series(ERRORS) == {}

    async def test_missing_count_is_not_zero(self, collector, dashboard, published) -> None:
        """A record without averageCount leaves the other zones alone."""
        serve(dashboard)
        dashboard.reply(ZONES_OP, [zone(), zone("1", "Door")])
        dashboard.reply(RECENT_OP, [recent(average=None), recent(1, 3)])

        await collector.collect()

        assert published.value(PEOPLE, zone_id="0") is None
        assert published.value(PEOPLE, zone_id="1") == 3

    async def test_renamed_zone_has_one_name(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """An info series maps an id to one name, so the join stays one to one."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(ZONES_OP, [zone(label="Entrance")])

        await collect_later()

        assert published.value(ZONE_INFO, zone_id="0") == 1
        assert published.value(ZONE_INFO, zone_name="Entrance") == 1

    async def test_removed_zone_is_dropped(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """A zone that the camera no longer has leaves with the next answer."""
        serve(dashboard)
        dashboard.reply(ZONES_OP, [zone(), zone("1", "Door")])
        await collector.collect()
        dashboard.reply(ZONES_OP, [zone()])

        await collect_later()

        assert published.value(ZONES) == 1
        assert {dict(key)["zone_id"] for key in published.series(ZONE_INFO)} == {"0"}


class TestQualityAndRetention(MVBehaviour):
    """getDeviceCameraQualityAndRetention."""

    async def test_settings(self, collector, dashboard, published) -> None:
        """The metrics page gives the labels."""
        serve(dashboard)

        await collector.collect()

        for metric in (MOTION, AUDIO, RESTRICTED):
            assert published.series(metric) == {frozenset(LABELS.items()): 0}, metric
        info = {**LABELS, "quality": "Standard", "resolution": "1280x720", "profile_id": "1234"}
        assert published.series(QUALITY) == {frozenset(info.items()): 1}

    @pytest.mark.parametrize(
        ("field", "metric"),
        [
            ("motionBasedRetentionEnabled", MOTION),
            ("audioRecordingEnabled", AUDIO),
            ("restrictedBandwidthModeEnabled", RESTRICTED),
        ],
    )
    async def test_each_flag(
        self, collector, dashboard, published, field: str, metric: str
    ) -> None:
        """Each flag drives its own metric."""
        serve(dashboard)
        dashboard.reply(QUALITY_OP, quality(**{field: True}))

        await collector.collect()

        found = {name: published.value(name) for name in (MOTION, AUDIO, RESTRICTED)}
        assert found == {MOTION: 0, AUDIO: 0, RESTRICTED: 0} | {metric: 1}

    @pytest.mark.parametrize(
        ("field", "metric"),
        [
            ("motionBasedRetentionEnabled", MOTION),
            ("audioRecordingEnabled", AUDIO),
            ("restrictedBandwidthModeEnabled", RESTRICTED),
        ],
    )
    async def test_missing_flag_is_not_off(
        self, collector, dashboard, published, field: str, metric: str
    ) -> None:
        """A flag that the camera does not report has no series."""
        serve(dashboard)
        body = quality()
        del body[field]
        dashboard.reply(QUALITY_OP, body)

        await collector.collect()

        assert published.series(metric) == {}
        for other in {MOTION, AUDIO, RESTRICTED} - {metric}:
            assert published.value(other) == 0, other

    async def test_camera_without_a_profile(self, collector, dashboard, published) -> None:
        """ProfileId is null without a profile; the other settings still stand."""
        serve(dashboard)
        dashboard.reply(QUALITY_OP, quality(profileId=None))

        await collector.collect()

        assert published.value(QUALITY, quality="Standard", resolution="1280x720") == 1
        assert published.value(QUALITY, profile_id="None") is None
        assert published.value(MOTION) == 0

    async def test_undecoded_quality(self, collector, dashboard, published) -> None:
        """Quality and resolution can be null, which must not hide the flags."""
        serve(dashboard)
        dashboard.reply(
            QUALITY_OP, quality(quality=None, resolution=None, audioRecordingEnabled=True)
        )

        await collector.collect()

        assert published.value(AUDIO) == 1
        assert published.value(QUALITY, quality="None") is None
        assert published.series(ERRORS) == {}

    async def test_changed_settings_have_one_series(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """The info series describes the present configuration."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(QUALITY_OP, quality(quality="High", resolution="1920x1080"))

        await collect_later()

        assert published.value(QUALITY, serial=CAMERA) == 1
        assert published.value(QUALITY, quality="High", resolution="1920x1080") == 1


class TestSense(MVBehaviour):
    """getDeviceCameraSense."""

    @pytest.mark.parametrize(
        ("body", "enabled", "broker"),
        [
            (sense(), 1, 1),
            (sense(senseEnabled=False, mqttBrokerId=None), 0, 0),
            (sense(mqttBrokerId=None), 1, 0),
        ],
        ids=["both", "neither", "no-broker"],
    )
    async def test_settings(
        self, collector, dashboard, published, body: Any, enabled: int, broker: int
    ) -> None:
        """The broker id is null if MQTT is disabled."""
        serve(dashboard)
        dashboard.reply(SENSE_OP, body)

        await collector.collect()

        assert published.value(SENSE, **LABELS) == enabled
        assert published.series(MQTT) == {frozenset(LABELS.items()): broker}

    async def test_missing_flag_is_not_off(self, collector, dashboard, published) -> None:
        """An unreported switch has no series, and the broker beside it is still read."""
        serve(dashboard)
        dashboard.reply(SENSE_OP, {"mqttBrokerId": "1234"})

        await collector.collect()

        assert published.series(SENSE) == {}
        assert published.value(MQTT) == 1


class TestOnboarding(MVBehaviour):
    """getOrganizationCameraOnboardingStatuses."""

    async def test_status(self, collector, dashboard, published) -> None:
        """One request covers the organisation."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(ONBOARDING_OP, [onboarding(), onboarding("made up", OTHER)])

        await collector.collect()

        assert len(dashboard.sent(ONBOARDING_OP)) == 1
        labels = {"org_id": "1", "network_id": "N_1"}
        assert published.series(ONBOARDING) == {
            frozenset({**labels, "serial": CAMERA, "status": "complete"}.items()): 1,
            frozenset({**labels, "serial": OTHER, "status": "other"}.items()): 1,
        }

    async def test_documented_example_status(self, collector, dashboard, published) -> None:
        """The document's example is pending onboarding, so it is a known status."""
        serve(dashboard)
        dashboard.reply(ONBOARDING_OP, [onboarding("pending onboarding")])

        await collector.collect()

        assert published.value(ONBOARDING, status="pending onboarding") == 1

    async def test_changed_status_has_one_series(
        self, collector, dashboard, published, collect_later
    ) -> None:
        """Only the current status stays."""
        serve(dashboard)
        dashboard.reply(ONBOARDING_OP, [onboarding("failed")])
        await collector.collect()
        dashboard.reply(ONBOARDING_OP, [onboarding()])

        await collect_later()

        current = {dict(k)["status"]: v for k, v in published.series(ONBOARDING).items() if v}
        assert current == {"complete": 1}

    async def test_rows_without_a_serial_or_status(self, collector, dashboard, published) -> None:
        """A row that names no camera is dropped; one without a status reads other.

        Current behaviour, unconfirmed.
        """
        serve(dashboard)
        dashboard.reply(ONBOARDING_OP, [{"networkId": "N_1"}, onboarding(None)])

        await collector.collect()

        (key,) = published.series(ONBOARDING)
        assert dict(key)["serial"] == CAMERA
        assert dict(key)["status"] == "other"

    async def test_empty_list(self, collector, dashboard, published) -> None:
        """An empty answer is not a failure."""
        serve(dashboard)
        dashboard.reply(ONBOARDING_OP, [])

        await collector.collect()

        assert published.series(ONBOARDING) == {}
        assert published.series(ERRORS) == {}


class TestNetworkFilter(MVBehaviour):
    """MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS, docs/config.md."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude network N_2."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", '["N_2"]')
        return Settings()

    async def test_excluded_network_publishes_nothing(
        self, collector, dashboard, published
    ) -> None:
        """No series and no requests for a camera in an excluded network."""
        serve(dashboard, [device(), device(OTHER, network="N_2")], networks=("N_1", "N_2"))
        dashboard.reply(ONBOARDING_OP, [onboarding(), onboarding(serial=OTHER, network="N_2")])

        await collector.collect()

        for metric in ALL_METRICS:
            assert {dict(key)["serial"] for key in published.series(metric)} == {CAMERA}, metric
        for operation in set(MV_OPERATIONS) - {ONBOARDING_OP}:
            assert {r.path["serial"] for r in dashboard.sent(operation)} == {CAMERA}, operation


class TestFailures(MVBehaviour):
    """Each operation fails on its own."""

    @pytest.mark.parametrize("operation", MV_OPERATIONS)
    @pytest.mark.parametrize(
        ("body", "status"),
        [(EXHAUSTED, 200), ({"errors": ["Bad request"]}, 400), ({"errors": ["Boom"]}, 500)],
        ids=["exhausted-retries", "400", "500"],
    )
    async def test_failure_is_counted_and_alone(
        self, collector, dashboard, published, operation: str, body: Any, status: int
    ) -> None:
        """The metrics page: collector errors are counted; no answer is not a zero."""
        serve(dashboard)
        dashboard.reply(operation, body, status=status)

        await collector.collect()

        for other, metrics in FAMILIES_OF.items():
            for metric in metrics:
                assert bool(published.series(metric)) is (other != operation), metric
        assert error_count(published) == 1

    @pytest.mark.parametrize("operation", MV_OPERATIONS)
    @pytest.mark.parametrize("status", [402, 404])
    async def test_unavailable_endpoint_is_not_a_failure(
        self, collector, dashboard, published, operation: str, status: int
    ) -> None:
        """docs/upgrading.md: a 402 or 404 publishes nothing and adds nothing to the counter."""
        serve(dashboard)
        dashboard.reply(operation, {"errors": ["Not found"]}, status=status)

        await collector.collect()

        for other, metrics in FAMILIES_OF.items():
            for metric in metrics:
                assert bool(published.series(metric)) is (other != operation), metric
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize("operation", MV_OPERATIONS)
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

    async def test_one_camera_does_not_stop_the_others(
        self, collector, dashboard, published
    ) -> None:
        """A camera that fails every request leaves the next one alone."""
        serve(dashboard, [device(), device(OTHER)])
        for operation in set(MV_OPERATIONS) - {ONBOARDING_OP}:
            dashboard.reply(operation, EXHAUSTED, serial=CAMERA)

        await collector.collect()

        for metric in set(ALL_METRICS) - {ONBOARDING}:
            assert {dict(key)["serial"] for key in published.series(metric)} == {OTHER}, metric


class TestSchedule(MVBehaviour):
    """docs/observability/scheduler.md."""

    # Two groups keep their own clock for each camera, so a failure in them is counted as a collector
    # error and not as a failed group.
    GROUPS = {
        "mv_analytics": (ZONES_OP, RECENT_OP, QUALITY_OP),
        "mv_sense_config": (SENSE_OP,),
        "mv_onboarding": (ONBOARDING_OP,),
    }
    SUCCEEDED = "meraki_exporter_scheduler_group_success_timestamp_seconds"

    @pytest.fixture
    def expiration(self, settings: Settings) -> MetricExpirationManager:
        """Track series lifetimes."""
        return MetricExpirationManager(settings)

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, expiration
    ) -> DeviceCollector:
        """Build the collector with the real scheduler and expiry."""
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

    async def test_retry_failed_analytics_next_cycle(self, collector, dashboard, clock) -> None:
        """Only the camera with no analytics answer needs a retry on the next sweep."""
        serve(dashboard, [device(), device(OTHER)])
        for operation in self.GROUPS["mv_analytics"]:
            dashboard.reply(operation, EXHAUSTED, serial=CAMERA)
        await collector.collect()

        clock.ahead = 600
        dashboard.reply(ZONES_OP, [], serial=CAMERA)
        await collector.collect()
        for operation in self.GROUPS["mv_analytics"]:
            asked = [r.path["serial"] for r in dashboard.sent(operation)]
            assert asked.count(CAMERA) == 2, operation
            assert asked.count(OTHER) == 1, operation

        # A successful empty response closes the gate even if the other two fail.
        clock.ahead = 1200
        await collector.collect()
        assert [r.path["serial"] for r in dashboard.sent(ZONES_OP)].count(CAMERA) == 2

    async def test_groups_wait_for_their_interval(
        self, collector, dashboard, inventory, clock
    ) -> None:
        """Each camera is asked once per interval, also when it was added later."""
        serve(dashboard)
        await collector.collect()
        for group in self.GROUPS:
            assert PublishedMetrics(REGISTRY).value(self.SUCCEEDED, group=group), group

        clock.ahead = 600
        await inventory.invalidate()
        serve(dashboard, [device(), device(OTHER)])
        await collector.collect()
        for operation in (*self.GROUPS["mv_analytics"], SENSE_OP):
            asked = [r.path["serial"] for r in dashboard.sent(operation)]
            assert asked == [CAMERA, OTHER], operation
        assert len(dashboard.sent(ONBOARDING_OP)) == 1

        clock.ahead = 1000
        await inventory.invalidate()
        await collector.collect()
        for operation in (*self.GROUPS["mv_analytics"], SENSE_OP):
            asked = [r.path["serial"] for r in dashboard.sent(operation)]
            assert asked == [CAMERA, OTHER, CAMERA], operation
        assert len(dashboard.sent(ONBOARDING_OP)) == 2

    @pytest.mark.parametrize("group", GROUPS)
    async def test_failed_group_has_not_succeeded(self, collector, dashboard, group: str) -> None:
        """A group succeeds when at least one of its requests does."""
        serve(dashboard)
        for operation in self.GROUPS[group]:
            dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        assert exporter.value(self.SUCCEEDED, group=group) is None
        failures = exporter.series("meraki_exporter_scheduler_group_failures_total")
        assert {dict(key)["group"] for key in failures} == {group} & {"mv_onboarding"}

    @pytest.mark.parametrize("operation", [ZONES_OP, RECENT_OP, QUALITY_OP])
    async def test_one_answer_is_a_success(self, collector, dashboard, operation: str) -> None:
        """The analytics group succeeds when any one of its requests does (#629)."""
        serve(dashboard)
        for other in set(self.GROUPS["mv_analytics"]) - {operation}:
            dashboard.reply(other, EXHAUSTED)

        await collector.collect()

        assert PublishedMetrics(REGISTRY).value(self.SUCCEEDED, group="mv_analytics")

    async def test_standard_profile_leaves_cameras_out(
        self, collector, dashboard, settings
    ) -> None:
        """MERAKI_EXPORTER_COLLECTORS__PROFILE: standard stops before the priority 4 groups."""
        settings.collectors.profile = "standard"
        serve(dashboard)

        await collector.collect()

        for operation in MV_OPERATIONS:
            assert dashboard.sent(operation) == [], operation

    async def test_no_cameras_no_requests(self, collector, dashboard) -> None:
        """An organisation without cameras costs no MV calls."""
        serve(dashboard, [device("Q2XX-0000-0004", "MT14", "sensor")])

        await collector.collect()

        for operation in MV_OPERATIONS:
            assert dashboard.sent(operation) == [], operation

    @pytest.mark.parametrize("group", GROUPS)
    async def test_series_live_for_their_group_interval(
        self, collector, dashboard, published, inventory, expiration, settings, clock, group: str
    ) -> None:
        """A series lives for its group's interval times metric_ttl_multiplier (docs/config.md)."""
        intervals = {"mv_analytics": 1000, "mv_sense_config": 4000, "mv_onboarding": 16000}
        settings.scheduler.group_interval_overrides = intervals
        settings.monitoring.metric_ttl_multiplier = 3.0
        serve(dashboard)
        collector.scheduler.resolve(await inventory.get_org_shape("1"))
        await collector.collect()
        metrics = [metric for op in self.GROUPS[group] for metric in FAMILIES_OF[op]]

        clock.ahead = 3 * intervals[group] - 60
        await expiration._cleanup_expired_metrics()
        assert all(published.series(metric) for metric in metrics)

        clock.ahead += 120
        await expiration._cleanup_expired_metrics()
        assert not any(published.series(metric) for metric in metrics)
