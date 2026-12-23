"""What the exporter publishes for an organisation's client overview.

Field shapes come from getOrganizationClientsOverview in spec/meraki-openapi.json.gz, which gives
usage in MiB, and from docs/metrics/metrics.md.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from prometheus_client import REGISTRY

from meraki_dashboard_exporter.collectors.organization import OrganizationCollector
from meraki_dashboard_exporter.core.error_handling import ErrorCategory
from meraki_dashboard_exporter.core.scheduler import EndpointScheduler
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

COUNT = "meraki_org_clients_count"
TOTAL = "meraki_org_usage_total_bytes"
DOWN = "meraki_org_usage_downstream_bytes"
UP = "meraki_org_usage_upstream_bytes"
METRICS = (COUNT, TOTAL, DOWN, UP)
ERRORS = "io_m7kni_exporter_collector_errors_total"
OVERVIEW_OP = "getOrganizationClientsOverview"
EXHAUSTED = {"errors": ["Reached retry limit"]}
MIB = 1024 * 1024


def overview(clients: int = 5, down: float = 2, up: float = 1) -> dict[str, Any]:
    """Build one overview."""
    return {
        "counts": {"total": clients},
        "usage": {
            "overall": {"total": down + up, "downstream": down, "upstream": up},
            "average": 1,
        },
    }


def serve(dashboard: FakeDashboard, body: dict[str, Any]) -> None:
    """Serve one organisation. Its other operations are not available, which is no failure."""
    dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
    dashboard.reply("getOrganizationNetworks", [])
    dashboard.reply("getOrganizationDevices", [])
    dashboard.reply(OVERVIEW_OP, body)


def values(published: PublishedMetrics) -> list[float | None]:
    """Return the four values in the order of METRICS."""
    return [published.value(metric, org_id="1") for metric in METRICS]


class OverviewBehaviour(CollectorBehaviourTest):
    """Runs the real organisation collector."""

    collector_class = OrganizationCollector


class TestOverview(OverviewBehaviour):
    """getOrganizationClientsOverview."""

    async def test_count_and_usage(self, collector, dashboard, published) -> None:
        """Usage in bytes, over the last hour (#1031)."""
        serve(dashboard, overview(5, 2.5, 1))

        await collector.collect()

        assert values(published) == [5, 3.5 * MIB, 2.5 * MIB, MIB]
        (request,) = dashboard.sent(OVERVIEW_OP)
        assert request.query["timespan"] == "3600"

    async def test_empty_organisation(self, collector, dashboard, published) -> None:
        """A first answer of zero is published as it is."""
        serve(dashboard, overview(0, 0, 0))

        await collector.collect()

        assert values(published) == [0, 0, 0, 0]

    async def test_zeros_after_readings(self, collector, dashboard, published, inventory) -> None:
        """Meraki sometimes sends all zeros. Three are held back. Current behaviour, unconfirmed."""
        serve(dashboard, overview())
        await collector.collect()
        found = []
        for body in (*[overview(0, 0, 0)] * 4, overview(7), overview(0, 0, 0)):
            dashboard.reply(OVERVIEW_OP, body)
            await inventory.invalidate()
            await collector.collect()
            found.append(published.value(COUNT, org_id="1"))

        assert found == [5, 5, 5, 0, 7, 7]
        assert values(published) == [7, 3 * MIB, 2 * MIB, MIB]

    async def test_zeros_long_after_readings(
        self, collector, dashboard, published, inventory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Readings older than 15 minutes are not repeated. Current behaviour, unconfirmed."""
        serve(dashboard, overview())
        await collector.collect()
        dashboard.reply(OVERVIEW_OP, overview(0, 0, 0))
        wall = time.time
        found = []
        for passed in (840, 960):
            monkeypatch.setattr(time, "time", lambda passed=passed: wall() + passed)
            await inventory.invalidate()
            await collector.collect()
            found.append(published.value(COUNT, org_id="1"))

        assert found == [5, 0]

    async def test_failure_after_success_writes_no_zero(
        self, collector, dashboard, published, inventory
    ) -> None:
        """A later failure leaves the last values to expire."""
        serve(dashboard, overview())
        await collector.collect()
        before = values(published)
        dashboard.reply(OVERVIEW_OP, EXHAUSTED)
        await inventory.invalidate()

        await collector.collect()

        assert values(published) == before


class TestAnswers(OverviewBehaviour):
    """Partial answers and refusals."""

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ({"counts": {"total": 5}}, [5, None, None, None]),
            ({"counts": None, "usage": {"overall": None}}, [None, None, None, None]),
            (
                {"counts": {"total": None}, "usage": {"overall": {"total": 3, "upstream": None}}},
                [None, 3 * MIB, None, None],
            ),
        ],
    )
    async def test_missing_fields(
        self, collector, dashboard, published, body: dict[str, Any], expected: list[float | None]
    ) -> None:
        """No reading is not a zero."""
        serve(dashboard, body)

        await collector.collect()

        assert values(published) == expected
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize(
        ("status", "text", "failed"),
        [(402, "Payment", False), (404, "Not found", False), (500, "Request 404 failed", True)],
    )
    async def test_refused(
        self, collector, dashboard, status: int, text: str, failed: bool
    ) -> None:
        """The HTTP status tells an endpoint that is not available from one that failed."""
        serve(dashboard, overview())
        dashboard.reply(OVERVIEW_OP, {"errors": [text]}, status=status)

        result = await collector.client_overview_collector.collect("1", "Org")

        assert (result.category not in {None, ErrorCategory.API_NOT_AVAILABLE}) is failed


class TestSchedule(OverviewBehaviour):
    """The org_client_overview group, docs/observability/scheduler.md."""

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter
    ) -> OrganizationCollector:
        """Build the collector as the manager does."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(OrganizationCollector.endpoint_groups)
        return OrganizationCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
        )

    async def test_waits_for_its_interval(self, collector, dashboard, inventory) -> None:
        """A group that just succeeded is not due again."""
        serve(dashboard, overview())
        await collector.collect()
        await inventory.invalidate()

        await collector.collect()

        assert len(dashboard.sent(OVERVIEW_OP)) == 1

    async def test_failure_is_counted(self, collector, dashboard) -> None:
        """meraki_exporter_scheduler_group_failures_total names the group."""
        serve(dashboard, overview())
        dashboard.reply(OVERVIEW_OP, EXHAUSTED)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        assert exporter.value(failures, group="org_client_overview") == 1
