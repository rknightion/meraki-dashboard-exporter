"""A failed organization run must reach the manager's alerting signals."""

from __future__ import annotations

import pytest
from prometheus_client import REGISTRY

from meraki_dashboard_exporter.collectors.manager import CollectorManager
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import ErrorCategory
from tests.helpers.fake_dashboard import (
    OPERATIONS,
    CollectorBehaviourTest,
    FakeDashboard,
    PublishedMetrics,
)


@pytest.mark.parametrize(
    "name",
    [
        "AlertsCollector",
        "ClientsCollector",
        "ConfigCollector",
        "DeviceCollector",
        "InsightCollector",
        "MTSensorAlertsCollector",
        "MTSensorCollector",
        "NetworkHealthCollector",
        "OrganizationCollector",
    ],
)
class TestOrganizationRun(CollectorBehaviourTest):
    """Run each registered collector through the real manager over fake HTTP."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch, name: str) -> Settings:
        """Enable only the collector under test, against one configured organization."""
        monkeypatch.setenv("MERAKI_EXPORTER_MERAKI__ORG_ID", "1")
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__ENABLED", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__COLLECT_INSIGHT", "true")
        monkeypatch.setenv(
            "MERAKI_EXPORTER_COLLECTORS__ENABLED_COLLECTORS", name.removesuffix("Collector").lower()
        )
        settings = Settings()
        settings.monitoring.max_consecutive_failures = 1
        return settings

    @pytest.mark.parametrize("backoff", [True, False], ids=["backoff", "refused"])
    async def test_uncollected_organization_counts_as_failed(
        self,
        name: str,
        backoff: bool,
        settings: Settings,
        dashboard: FakeDashboard,
        published: PublishedMetrics,
    ) -> None:
        """Never advance success or clear the alert streak without an answer."""
        for operation in OPERATIONS:
            dashboard.reply(operation, {"errors": ["Forbidden"]}, status=403)
        dashboard.reply("getOrganization", {"id": "1", "name": "Org"})
        if name == "ClientsCollector":
            dashboard.reply("getOrganizationNetworks", [{"id": "N_1", "name": "Network"}])

        manager = CollectorManager(dashboard.client, settings)
        [collector] = manager.collectors
        assert type(collector).__name__ == name
        if backoff:
            manager.org_health_tracker.record_failure(
                "1", "Org", category=ErrorCategory.API_AUTH_ERROR
            )

        await manager.run_collector_once(collector, force=True)

        if backoff:
            assert {request.operation for request in dashboard.requests} <= {"getOrganization"}
        elif name == "ClientsCollector":
            assert dashboard.sent("getNetworkClients")

        labels = {"io_m7kni_exporter_collector_name": name}
        streak = PublishedMetrics(REGISTRY).value(
            "meraki_exporter_collector_failure_streak", **labels
        )
        assert streak == 1, "a run without collection must advance the alert failure streak"
        assert (
            published.value(
                "io_m7kni_exporter_collector_errors_total",
                error_type="NothingCollectedError",
                **labels,
            )
            == 1
        )
        assert (
            published.value("io_m7kni_exporter_collector_last_success_timestamp_seconds", **labels)
            is None
        )
