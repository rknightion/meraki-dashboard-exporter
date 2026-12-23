"""Every collector runs for the one organisation under the same failure rule.

The rule is in ``core/error_handling.py`` (``NothingCollectedError``): a run that collected nothing,
because the organisation failed or is waiting out its backoff, is a failed run. The collectors are
built by the real manager, so this also shows that each one is given the shared health tracker.
"""

from __future__ import annotations

from typing import Any

import pytest

from meraki_dashboard_exporter.collectors.manager import CollectorManager
from meraki_dashboard_exporter.core.collector import MetricCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import ErrorCategory
from tests.helpers.fake_dashboard import (
    OPERATIONS,
    CollectorBehaviourTest,
    FakeDashboard,
    PublishedMetrics,
)

COLLECTORS = (
    "AlertsCollector",
    "ClientsCollector",
    "ConfigCollector",
    "DeviceCollector",
    "InsightCollector",
    "MTSensorAlertsCollector",
    "MTSensorCollector",
    "NetworkHealthCollector",
    "OrganizationCollector",
)


@pytest.mark.parametrize("name", COLLECTORS)
class TestOrganizationRun(CollectorBehaviourTest):
    """What a run counts as when the organisation gives nothing."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Name the organisation and turn on every collector."""
        monkeypatch.setenv("MERAKI_EXPORTER_MERAKI__ORG_ID", "1")
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__ENABLED", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__COLLECT_INSIGHT", "true")
        names = ",".join(name.removesuffix("Collector").lower() for name in COLLECTORS)
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__ENABLED_COLLECTORS", names)
        return Settings()

    @pytest.fixture
    def manager(
        self, dashboard: FakeDashboard, settings: Settings, isolated_registry: Any
    ) -> CollectorManager:
        """Build the real manager over an organisation that refuses everything but its name."""
        for operation in OPERATIONS:
            dashboard.reply(operation, {"errors": ["Forbidden"]}, status=403)
        dashboard.reply("getOrganization", {"id": "1", "name": "Org"})
        manager = CollectorManager(dashboard.client, settings)
        assert {type(item).__name__ for item in manager.collectors} == set(COLLECTORS)
        return manager

    @staticmethod
    async def run(manager: CollectorManager, name: str) -> MetricCollector:
        """Run one collector as its loop does."""
        collector = manager.get_collector_by_class_name(name)
        assert collector is not None
        await manager.run_collector_once(collector)
        return collector

    @staticmethod
    def assert_failed(manager: CollectorManager, published: PublishedMetrics, name: str) -> None:
        """The run is a failure for the streak, the error counter and the success time."""
        health = manager.collector_health[name]
        assert (health["failure_streak"], health["total_successes"]) == (1, 0)
        label = {"io_m7kni_exporter_collector_name": name}
        errors = "io_m7kni_exporter_collector_errors_total"
        assert published.value(errors, error_type="NothingCollectedError", **label) == 1
        assert published.series("io_m7kni_exporter_collector_last_success_timestamp_seconds") == {}

    async def test_an_organization_in_backoff_is_a_failed_run_without_requests(
        self, name, manager, dashboard, published
    ) -> None:
        """docs/troubleshooting.md: a refused key pauses every collector, and that is no success."""
        for _ in range(manager.org_health_tracker.max_consecutive_failures):
            manager.org_health_tracker.record_failure(
                "1", "Org", category=ErrorCategory.API_AUTH_ERROR
            )

        await self.run(manager, name)

        self.assert_failed(manager, published, name)
        assert {item.operation for item in dashboard.requests} <= {"getOrganization"}

    async def test_a_failing_organization_is_a_failed_run(self, name, manager, published) -> None:
        """An organisation that refuses every request has collected nothing."""
        await self.run(manager, name)

        self.assert_failed(manager, published, name)
