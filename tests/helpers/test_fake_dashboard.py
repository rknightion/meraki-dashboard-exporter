"""The fake Dashboard must refuse what the real one would not have."""

from __future__ import annotations

import pytest
from meraki.exceptions import APIError
from prometheus_client import CollectorRegistry, Gauge

from meraki_dashboard_exporter.collectors.alerts import AlertsCollector
from meraki_dashboard_exporter.core.config import Settings

from .fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeDashboard:
    """Provide a fake whose problems the test reads itself."""
    monkeypatch.setenv("MERAKI_EXPORTER_MERAKI__API_KEY", "a" * 40)
    return FakeDashboard(Settings())


def test_pages_are_followed_through_the_real_sdk(fake: FakeDashboard) -> None:
    """The SDK follows the Link headers and joins the pages."""
    fake.reply("getOrganizationNetworks", pages=[[{"id": "N_1"}], [{"id": "N_2"}]])

    networks = fake.api.organizations.getOrganizationNetworks("1", total_pages="all")

    assert networks == [{"id": "N_1"}, {"id": "N_2"}]
    assert len(fake.sent("getOrganizationNetworks")) == 2
    assert fake.problems == []


def test_a_log_is_paged_backwards(fake: FakeDashboard) -> None:
    """The SDK follows rel=prev for the change log, whose first page is the newest."""
    fake.reply(
        "getOrganizationConfigurationChanges", pages=[[{"ts": "2"}], [{"ts": "1"}]], link="prev"
    )

    changes = fake.api.organizations.getOrganizationConfigurationChanges("1", total_pages="all")

    assert changes == [{"ts": "2"}, {"ts": "1"}]
    assert fake.problems == []


def test_a_reply_for_one_path_value_wins(fake: FakeDashboard) -> None:
    """A named path value gets its own answer and the rest get the general one."""
    fake.reply("getDeviceCameraSense", {"senseEnabled": True}, serial="Q2XX-0000-0001")
    fake.reply("getDeviceCameraSense", {"senseEnabled": False})

    assert fake.api.camera.getDeviceCameraSense("Q2XX-0000-0001") == {"senseEnabled": True}
    assert fake.api.camera.getDeviceCameraSense("Q2XX-0000-0002") == {"senseEnabled": False}


def test_an_unanswered_operation_is_not_found(fake: FakeDashboard) -> None:
    """An operation without a reply raises the SDK's own error."""
    with pytest.raises(APIError) as raised:
        fake.api.camera.getDeviceCameraSense("Q2XX-0000-0001")
    assert raised.value.status == 404


def test_undocumented_names_are_refused(fake: FakeDashboard) -> None:
    """A misspelt operation, path value or query parameter is reported."""
    with pytest.raises(AssertionError, match="not a documented"):
        fake.reply("getDeviceCameraSenses", {})
    with pytest.raises(AssertionError, match="no path values"):
        fake.reply("getDeviceCameraSense", {}, networkId="N_1")
    fake.reply("getOrganizations", [])
    fake.api._session._client.get("https://api.meraki.com/api/v1/organizations?colour=red")
    assert fake.problems == ["getOrganizations: undocumented query ['colour']"]


def test_only_published_metrics_can_be_read() -> None:
    """A misspelt metric name fails instead of reading as absent."""
    registry = CollectorRegistry()
    Gauge("meraki_device_up", "Up", ["serial"], registry=registry).labels("a").set(1)
    published = PublishedMetrics(registry)

    assert published.value("meraki_device_up", serial="a") == 1
    assert published.value("meraki_device_up", serial="b") is None
    with pytest.raises(AssertionError, match="not on the published metrics page"):
        published.value("meraki_device_upp", serial="a")


class TestCollectorBehaviour(CollectorBehaviourTest):
    """The base class runs a whole collector with the real inventory and client."""

    collector_class = AlertsCollector

    async def test_collector_publishes_from_http(self, collector, dashboard, published) -> None:
        """An alert served over HTTP reaches the exposition."""
        dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
        dashboard.reply("getOrganizationNetworks", [{"id": "N_1", "name": "Net"}])
        dashboard.reply("getOrganizationDevices", [])
        dashboard.reply(
            "getOrganizationAssuranceAlerts",
            [
                {
                    "id": "9",
                    "categoryType": "connectivity",
                    "type": "unreachable",
                    "severity": "critical",
                    "network": {"id": "N_1", "name": "Net"},
                    "deviceType": "MX",
                    "dismissedAt": None,
                    "resolvedAt": None,
                }
            ],
        )

        await collector.collect()

        assert published.value("meraki_alerts_by_severity", org_id="1", severity="critical") == 1
