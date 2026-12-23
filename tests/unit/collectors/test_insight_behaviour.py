"""What the exporter publishes about Meraki Insight.

Expected values come from the Meraki API reference (the vendored OpenAPI document), from
docs/metrics/metrics.md and from docs/support-matrix.md. No test organisation has Insight, so no
recorded response confirms the shapes.
"""

from __future__ import annotations

import contextlib
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from meraki_dashboard_exporter.collectors.insight import InsightCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import NothingCollectedError
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName, EndpointScheduler
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard

APPLICATIONS = "getOrganizationInsightApplications"
HEALTH = "getNetworkInsightApplicationHealthByTime"
PREFIX = "meraki_insight_application_"
INFO = f"{PREFIX}info"
WAN = f"{PREFIX}wan_latency_seconds"
ERRORS = "io_m7kni_exporter_collector_errors_total"
REFUSED = {"errors": ["Forbidden"]}

# Metric, documented field, a value of that field and the value to publish.
READINGS = [
    ("wan_latency_seconds", "wanLatencyMs", 10.5, 0.0105),
    ("lan_latency_seconds", "lanLatencyMs", 3.25, 0.00325),
    ("wan_loss_percent", "wanLossPercent", 0.2, 0.2),
    ("lan_loss_percent", "lanLossPercent", 0.1, 0.1),
    ("response_duration_seconds", "responseDuration", 210, 0.21),
    ("sent_bytes_per_second", "sent", 1000, 1_000_000),
    ("recv_bytes_per_second", "recv", 5000, 5_000_000),
    ("clients_count", "numClients", 2, 2),
]


def application(identifier: str = "19.12", name: str = "Meraki HTTPS") -> dict[str, Any]:
    """Return one tracked application."""
    return {
        "applicationId": identifier,
        "name": name,
        "thresholds": {"type": "smart", "byNetwork": []},
    }


def bucket(ended: int = 5, **fields: Any) -> dict[str, Any]:
    """Return the five minutes that ended this many minutes ago."""
    end = datetime.now(UTC) - timedelta(minutes=ended)

    def stamp(moment: datetime) -> str:
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "startTs": stamp(end - timedelta(minutes=5)),
        "endTs": stamp(end),
        "wanGoodput": 20000000,
        "lanGoodput": 100000000,
        **{field: value for _, field, value, _ in READINGS},
        **fields,
    }


class InsightBehaviourTest(CollectorBehaviourTest):
    """One licensed organisation with one appliance network and one tracked application."""

    collector_class = InsightCollector

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Switch the collector on. It is off by default."""
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__COLLECT_INSIGHT", "true")
        return Settings()

    @pytest.fixture(autouse=True)
    def organisation(self, setup_env: None, dashboard: FakeDashboard) -> None:
        """Answer everything, so that each test states only what differs."""
        dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
        dashboard.reply(
            "getOrganizationNetworks",
            [
                {"id": "N_1", "name": "Kept", "productTypes": ["appliance"], "tags": []},
                {"id": "N_2", "name": "Dropped", "productTypes": ["appliance"], "tags": []},
            ],
        )
        dashboard.reply("getOrganizationDevices", [])
        dashboard.reply(APPLICATIONS, [application()])
        dashboard.reply(HEALTH, [])
        dashboard.reply(HEALTH, [bucket()], networkId="N_1")


class TestApplications(InsightBehaviourTest):
    """getOrganizationInsightApplications."""

    async def test_count_and_names(self, collector, dashboard, published) -> None:
        """The name lives only on the info series."""
        dashboard.reply(APPLICATIONS, [application(), application("7", "Mail")])

        await collector.collect()

        assert published.value("meraki_insight_applications", org_id="1") == 2
        assert published.series(INFO) == {
            frozenset({("org_id", "1"), ("application_id", identifier), ("name", name)}): 1
            for identifier, name in (("19.12", "Meraki HTTPS"), ("7", "Mail"))
        }

    async def test_no_applications(self, collector, dashboard, published) -> None:
        """A licensed organisation that tracks nothing has 0 applications."""
        dashboard.reply(APPLICATIONS, [])

        await collector.collect()

        assert published.value("meraki_insight_applications", org_id="1") == 0
        assert published.series(INFO) == {}
        assert dashboard.sent(HEALTH) == []

    async def test_a_renamed_application_has_one_name(
        self, collector, dashboard, published
    ) -> None:
        """The metrics page maps an id to its name, and two names would break the join."""
        await collector.collect()
        dashboard.reply(APPLICATIONS, [application(name="Renamed")])
        await collector.collect()

        assert [dict(key)["name"] for key in published.series(INFO)] == ["Renamed"]


class TestLimits(InsightBehaviourTest):
    """Which pairs of network and application are asked for."""

    async def test_an_application_without_an_id_is_only_counted(
        self, collector, dashboard, published
    ) -> None:
        """Current behaviour, unconfirmed: the reference gives every row an id."""
        dashboard.reply(APPLICATIONS, [{"name": "Broken"}, application()])

        await collector.collect()

        assert published.value("meraki_insight_applications", org_id="1") == 2
        assert [dict(key)["application_id"] for key in published.series(INFO)] == ["19.12"]

    async def test_at_most_thirty_applications_are_followed(
        self, collector, dashboard, published
    ) -> None:
        """Current behaviour, unconfirmed: the count is true, and the lowest ids are followed."""
        dashboard.reply(APPLICATIONS, [application(f"app{n:02d}") for n in range(35, 0, -1)])

        await collector.collect()

        kept = {f"app{n:02d}" for n in range(1, 31)}
        assert published.value("meraki_insight_applications", org_id="1") == 35
        assert {dict(key)["application_id"] for key in published.series(INFO)} == kept
        assert {item.path["applicationId"] for item in dashboard.sent(HEALTH)} == kept

    async def test_only_networks_with_an_appliance_are_asked(self, collector, dashboard) -> None:
        """docs/support-matrix.md: Insight is layered on MX appliances."""
        dashboard.reply(
            "getOrganizationNetworks",
            [
                {"id": "N_1", "name": "A", "productTypes": ["switch", "appliance"]},
                {"id": "N_2", "name": "B", "productTypes": ["switch"]},
                {"id": "N_3", "name": "C"},
            ],
        )

        await collector.collect()

        assert [item.path["networkId"] for item in dashboard.sent(HEALTH)] == ["N_1"]


class TestHealth(InsightBehaviourTest):
    """getNetworkInsightApplicationHealthByTime."""

    async def test_values_units_and_labels(self, collector, dashboard, published) -> None:
        """The API gives milliseconds and kilobytes per second."""
        await collector.collect()

        labels = frozenset({
            ("org_id", "1"),
            ("network_id", "N_1"),
            ("application_id", "19.12"),
        })
        for name, _, _, expected in READINGS:
            assert published.series(f"{PREFIX}{name}") == {labels: pytest.approx(expected)}

    @pytest.mark.parametrize("missing", [False, True])
    @pytest.mark.parametrize(("name", "field"), [item[:2] for item in READINGS])
    async def test_a_missing_reading_hides_only_itself(
        self, name, field, missing, collector, dashboard, published
    ) -> None:
        """A reading that Meraki does not give is not a reading of 0."""
        reading = bucket(**{field: None})
        if missing:
            del reading[field]
        dashboard.reply(HEALTH, [reading], networkId="N_1")

        await collector.collect()

        found = {other for other, _, _, _ in READINGS if published.series(f"{PREFIX}{other}")}
        assert found == {other for other, _, _, _ in READINGS} - {name}

    @pytest.mark.parametrize(("name", "field"), [item[:2] for item in READINGS])
    async def test_a_reading_that_goes_is_dropped(
        self, name, field, collector, dashboard, published
    ) -> None:
        """An earlier value says nothing about a bucket without that reading."""
        await collector.collect()
        dashboard.reply(HEALTH, [bucket(**{field: None})], networkId="N_1")
        await collector.collect()

        found = {other for other, _, _, _ in READINGS if published.series(f"{PREFIX}{other}")}
        assert found == {other for other, _, _, _ in READINGS} - {name}

    async def test_an_hour_without_a_reading_drops_them_all(
        self, collector, dashboard, published
    ) -> None:
        """No complete bucket is left to read. The other network keeps its own series."""
        dashboard.reply(HEALTH, [bucket()], networkId="N_2")
        await collector.collect()
        dashboard.reply(HEALTH, [], networkId="N_1")
        await collector.collect()

        for name, _, _, _ in READINGS:
            networks = {dict(key)["network_id"] for key in published.series(f"{PREFIX}{name}")}
            assert networks == {"N_2"}

    async def test_zero_is_a_reading(self, collector, dashboard, published) -> None:
        """No loss and no clients are measurements."""
        dashboard.reply(
            HEALTH, [bucket(**{field: 0 for _, field, _, _ in READINGS})], networkId="N_1"
        )

        await collector.collect()

        for name, _, _, _ in READINGS:
            assert published.value(f"{PREFIX}{name}", network_id="N_1") == 0

    @pytest.mark.parametrize("newest_first", [False, True])
    async def test_the_latest_complete_bucket_is_used(
        self, newest_first, collector, dashboard, published
    ) -> None:
        """The metrics page: the most recent complete five minutes, so not the running ones.

        The API reference does not give the order of the rows.
        """
        rows = [
            bucket(35, wanLatencyMs=1000),
            bucket(5, wanLatencyMs=2000),
            bucket(-3, wanLatencyMs=3000),
        ]
        dashboard.reply(HEALTH, rows[::-1] if newest_first else rows, networkId="N_1")

        await collector.collect()

        assert published.value(WAN, network_id="N_1") == 2

    async def test_an_empty_bucket_is_passed_over(self, collector, dashboard, published) -> None:
        """Without any reading, the newest five minutes say nothing."""
        empty = bucket(5, **{field: None for _, field, _, _ in READINGS})
        dashboard.reply(HEALTH, [bucket(10, wanLatencyMs=1000), empty], networkId="N_1")

        await collector.collect()

        assert published.value(WAN, network_id="N_1") == 1

    async def test_no_buckets(self, collector, dashboard, published) -> None:
        """A network without traffic for the application publishes nothing."""
        dashboard.reply(HEALTH, [], networkId="N_1")

        await collector.collect()

        assert published.series(WAN) == {}
        assert published.series(ERRORS) == {}

    async def test_the_trailing_hour_is_asked_in_five_minute_steps(
        self, collector, dashboard
    ) -> None:
        """The metrics page names both, and the API allows a resolution of 300."""
        await collector.collect()

        for request in dashboard.sent(HEALTH):
            assert float(request.query["timespan"]) == 3600
            assert float(request.query["resolution"]) == 300

    async def test_each_network_and_application_has_its_own_series(
        self, collector, dashboard, published
    ) -> None:
        """One refused pair leaves the other three, and is counted."""
        dashboard.reply(APPLICATIONS, [application("1", "A"), application("2", "B")])
        for network in ("N_1", "N_2"):
            for identifier in ("1", "2"):
                dashboard.reply(
                    HEALTH,
                    [bucket(numClients=int(network[2:] + identifier))],
                    networkId=network,
                    applicationId=identifier,
                )
        dashboard.reply(HEALTH, REFUSED, status=403, networkId="N_1", applicationId="2")

        await collector.collect()

        found = {
            (dict(key)["network_id"], dict(key)["application_id"]): value
            for key, value in published.series(f"{PREFIX}clients_count").items()
        }
        assert found == {("N_1", "1"): 11, ("N_2", "1"): 21, ("N_2", "2"): 22}
        assert sum(published.series(ERRORS).values()) == 1


class TestAvailability(InsightBehaviourTest):
    """docs/support-matrix.md: licensed, opt-in and quiet where it is not available."""

    @pytest.mark.parametrize("status", [400, 402, 404])
    async def test_an_organisation_without_insight_is_quiet(
        self, status, collector, dashboard, published
    ) -> None:
        """The endpoints answer with an error there, which is not an exporter failure."""
        body = {"errors": ["This organization does not have a Meraki Insight license"]}
        dashboard.reply(APPLICATIONS, body, status=status)
        dashboard.reply(HEALTH, body, status=status, networkId="N_1")

        await collector.collect()

        assert published.series("meraki_insight_applications") == {}
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize(
        "body", [{"errors": ["Internal error"]}, "text"], ids=["exhausted-retries", "wrong-type"]
    )
    async def test_a_broken_answer_is_a_failure(
        self, body, collector, dashboard, published
    ) -> None:
        """It must not read as an organisation without applications."""
        dashboard.reply(APPLICATIONS, body)

        with contextlib.suppress(NothingCollectedError):
            await collector.collect()

        assert published.series("meraki_insight_applications") == {}
        assert sum(published.series(ERRORS).values()) >= 1

    @pytest.mark.parametrize(
        "body", [{"errors": ["Internal error"]}, "text"], ids=["exhausted-retries", "wrong-type"]
    )
    async def test_broken_health_leaves_the_applications(
        self, body, collector, dashboard, published
    ) -> None:
        """The failure is counted and the application list stays."""
        dashboard.reply(HEALTH, body, networkId="N_1")

        await collector.collect()

        assert published.series(WAN) == {}
        assert published.value("meraki_insight_applications", org_id="1") == 1
        assert sum(published.series(ERRORS).values()) >= 1


class TestSwitchedOff(InsightBehaviourTest):
    """docs/config.md: COLLECT_INSIGHT is false by default."""

    @pytest.fixture
    def settings(self) -> Settings:
        """Return the defaults."""
        return Settings()

    async def test_nothing_is_asked(self, collector, dashboard, published) -> None:
        """An organisation without the licence pays no requests."""
        assert not collector.is_active

        await collector.collect()

        assert dashboard.sent(APPLICATIONS) == []
        assert dashboard.sent(HEALTH) == []


class TestHealthSwitchedOff(InsightBehaviourTest):
    """docs/config.md: INSIGHT_APP_HEALTH_ENABLED."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Keep the application list only."""
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__COLLECT_INSIGHT", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__INSIGHT_APP_HEALTH_ENABLED", "false")
        return Settings()

    async def test_only_the_list_is_asked(self, collector, dashboard, published) -> None:
        """The fan-out costs one request for each network and application."""
        await collector.collect()

        assert published.value("meraki_insight_applications", org_id="1") == 1
        assert dashboard.sent(HEALTH) == []


class TestNetworkFilter(InsightBehaviourTest):
    """An operator who excludes a network."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude N_2 by name."""
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__COLLECT_INSIGHT", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_NAMES", "Dropped")
        return Settings()

    async def test_an_excluded_network_is_not_asked(self, collector, dashboard) -> None:
        """Neither its series nor its requests exist."""
        await collector.collect()

        assert {item.path["networkId"] for item in dashboard.sent(HEALTH)} == {"N_1"}


class TestSchedule(InsightBehaviourTest):
    """docs/observability/scheduler.md and docs/data-freshness.md."""

    @pytest.fixture
    def scheduler(self, collector, settings, rate_limiter) -> EndpointScheduler:
        """Register the collector as the manager does."""
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(collector.get_endpoint_groups())
        collector.scheduler = scheduler
        return scheduler

    async def test_floors(self, collector, scheduler) -> None:
        """The freshness page: health about every 900 s, the application list every 3600 s."""
        floors = {str(group.name): group.floor_seconds for group in collector.get_endpoint_groups()}
        assert floors == {"insight_applications": 3600, "insight_app_health": 900}

    async def test_nothing_is_asked_twice_within_the_interval(
        self, collector, scheduler, dashboard
    ) -> None:
        """Both groups wait."""
        await collector.collect()
        first = len(dashboard.sent(APPLICATIONS)), len(dashboard.sent(HEALTH))
        await collector.collect()

        assert first == (1, 2)
        assert (len(dashboard.sent(APPLICATIONS)), len(dashboard.sent(HEALTH))) == first

    @pytest.mark.parametrize("networks", [[], [{"id": "N_1", "name": "A", "productTypes": []}]])
    async def test_nothing_to_ask_is_a_run(self, networks, collector, scheduler, dashboard) -> None:
        """An organisation without an appliance waits for the interval."""
        dashboard.reply("getOrganizationNetworks", networks)

        await collector.collect()

        assert scheduler.seconds_until_due([EndpointGroupName.INSIGHT_APP_HEALTH]) > 300

    async def test_one_answer_is_a_run(self, collector, scheduler, dashboard) -> None:
        """docs/observability/scheduler.md: a partial success advances the clock."""
        dashboard.reply(HEALTH, REFUSED, status=403, networkId="N_1")

        await collector.collect()

        assert scheduler.seconds_until_due([EndpointGroupName.INSIGHT_APP_HEALTH]) > 300

    async def test_failed_health_is_retried_early(self, collector, scheduler, dashboard) -> None:
        """docs/observability/scheduler.md: a group succeeds when at least one fetch does."""
        dashboard.reply(HEALTH, REFUSED, status=403)
        dashboard.reply(HEALTH, REFUSED, status=403, networkId="N_1")

        await collector.collect()

        assert 0 < scheduler.seconds_until_due([EndpointGroupName.INSIGHT_APP_HEALTH]) <= 300
        assert scheduler.seconds_until_due([EndpointGroupName.INSIGHT_APPLICATIONS]) > 300

    @pytest.mark.parametrize("reverse", [False, True], ids=["listed-order", "reverse-order"])
    @pytest.mark.parametrize(
        ("outcomes", "health_succeeded"),
        [
            pytest.param(("empty", "empty"), True, id="all-empty"),
            pytest.param(("empty", "refused"), False, id="empty-and-refused"),
            pytest.param(("refused", "answered"), True, id="one-answer"),
            pytest.param(("answered", "cut-short"), False, id="answer-and-cut-short"),
        ],
    )
    async def test_health_group_verdict_covers_the_whole_cycle(
        self,
        outcomes,
        health_succeeded,
        reverse,
        collector,
        scheduler,
        dashboard,
        settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The group retries incomplete or unanswered work, not an entirely empty cycle."""
        retry_seconds = 30
        settings.scheduler.failure_retry_seconds = retry_seconds
        org_ids = ["1", "2"]
        order = org_ids[::-1] if reverse else org_ids
        dashboard.reply("getOrganizations", [{"id": org, "name": "Org"} for org in order])
        health_networks = []
        for org, outcome in zip(org_ids, outcomes, strict=True):
            if outcome == "empty":
                dashboard.reply(APPLICATIONS, [], organizationId=org)
            elif outcome == "cut-short":
                dashboard.reply("getOrganizationNetworks", REFUSED, status=403, organizationId=org)
            else:
                network = f"N_{org}"
                health_networks.append(network)
                dashboard.reply(
                    "getOrganizationNetworks",
                    [{"id": network, "name": network, "productTypes": ["appliance"]}],
                    organizationId=org,
                )
                if outcome == "refused":
                    dashboard.reply(HEALTH, REFUSED, status=403, networkId=network)

        await collector.collect()

        assert sorted(item.path["networkId"] for item in dashboard.sent(HEALTH)) == health_networks
        groups = {item["name"]: item for item in scheduler.diagnostics()["groups"]}
        assert groups["insight_applications"]["last_success_timestamp_seconds"] is not None
        success = groups["insight_app_health"]["last_success_timestamp_seconds"]
        assert (success is not None) is health_succeeded, (
            "Insight health group success must describe the whole cycle"
        )

        before = time.monotonic
        monkeypatch.setattr(time, "monotonic", lambda: before() + retry_seconds + 1)
        await collector.collect()

        assert len(dashboard.sent(APPLICATIONS)) == 2
        assert len(dashboard.sent(HEALTH)) == len(health_networks) * (1 if health_succeeded else 2)

    @pytest.mark.parametrize("status", [404, 500])
    @pytest.mark.parametrize("operation", [APPLICATIONS, HEALTH])
    async def test_status_takes_precedence_over_license_text(
        self, collector, scheduler, dashboard, published, operation, status
    ) -> None:
        """Only unavailable Insight counts as an answer without data."""
        body = {"errors": ["Upstream mentions 404"]}
        dashboard.reply(operation, body, status=status)
        if operation == HEALTH:
            dashboard.reply(HEALTH, body, status=status, networkId="N_1")

        if operation == APPLICATIONS and status == 500:
            with pytest.raises(NothingCollectedError):
                await collector.collect()
        else:
            await collector.collect()

        group = (
            EndpointGroupName.INSIGHT_APP_HEALTH
            if operation == HEALTH
            else EndpointGroupName.INSIGHT_APPLICATIONS
        )
        assert (scheduler.seconds_until_due([group]) > 300) is (status == 404)
        assert bool(published.series(ERRORS)) is (status == 500)

    async def test_a_failed_application_list_fails_the_run(
        self, collector, scheduler, dashboard, published
    ) -> None:
        """The success time must not advance, and the list is asked for again early (#509)."""
        dashboard.reply(APPLICATIONS, REFUSED, status=403)

        with pytest.raises(NothingCollectedError):
            await collector.collect()

        assert published.series("io_m7kni_exporter_collector_last_success_timestamp_seconds") == {}
        assert 0 < scheduler.seconds_until_due([EndpointGroupName.INSIGHT_APPLICATIONS]) <= 300
