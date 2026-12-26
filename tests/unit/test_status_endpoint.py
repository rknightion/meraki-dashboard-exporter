"""Tests for the /status endpoint."""

from __future__ import annotations

from html.parser import HTMLParser
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry, Gauge
from pydantic import SecretStr

from meraki_dashboard_exporter.app import ExporterApp
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import MerakiSettings
from meraki_dashboard_exporter.core.constants.metrics_constants import NetworkMetricName
from meraki_dashboard_exporter.services.status import (
    ApiHealthStatus,
    CollectorStatus,
    DataFreshnessStatus,
    NetworkFilterStatus,
    StatusSnapshot,
    SystemStatus,
    WebhookStatus,
)


@pytest.fixture
def test_settings() -> Settings:
    """Create minimal settings for endpoint testing."""
    return Settings(
        meraki=MerakiSettings(
            api_key=SecretStr("test_api_key_at_least_30_characters_long"),
            org_id="123456",
        ),
    )


@pytest.fixture
def app_client(test_settings: Settings) -> TestClient:
    """Create a TestClient for the FastAPI app."""
    exporter = ExporterApp(test_settings)
    fastapi_app = exporter.create_app()
    return TestClient(fastapi_app, raise_server_exceptions=True)


def _make_snapshot() -> StatusSnapshot:
    """Build a minimal StatusSnapshot for testing."""
    return StatusSnapshot(
        timestamp="2026-04-14T12:00:00Z",
        system=SystemStatus(
            version="1.0.0",
            uptime="1h 30m",
            readiness={"ready": True, "collectors": {"DeviceCollector": True}},
            org_health=[],
        ),
        collectors=[
            CollectorStatus(
                name="DeviceCollector",
                cadence_seconds=60.0,
                total_runs=10,
                total_successes=9,
                total_failures=1,
                success_rate=90.0,
                failure_streak=0,
                last_success_time=1000.0,
                last_success_ago="30s ago",
                is_running=False,
                staleness="ok",
            ),
        ],
        api_health=ApiHealthStatus(total_calls=42, throttle_events=0, per_org_rate_limits=[]),
        data_freshness=DataFreshnessStatus(
            total_tracked_metrics=500, by_collector={}, ttl_multiplier=2.0
        ),
    )


class TestStatusEndpointHTML:
    """Tests for GET /status returning HTML."""

    def test_status_returns_html_by_default(self, app_client: TestClient) -> None:
        """GET /status returns an HTML page by default."""
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=_make_snapshot(),
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "Exporter Status" in response.text
        assert "DeviceCollector" in response.text

    def test_status_html_contains_sections(self, app_client: TestClient) -> None:
        """The HTML page contains all expected sections."""
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=_make_snapshot(),
        ):
            response = app_client.get("/status")

        body = response.text
        assert "Collectors" in body
        assert "API Health" in body
        assert "Data Freshness" in body


class TestStatusEndpointJSON:
    """Tests for GET /status?format=json returning JSON."""

    def test_status_returns_json_when_requested(self, app_client: TestClient) -> None:
        """GET /status?format=json returns a JSON response."""
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=_make_snapshot(),
        ):
            response = app_client.get("/status?format=json")

        assert response.status_code == 200
        assert "application/json" in response.headers["content-type"]
        data = response.json()
        assert data["timestamp"] == "2026-04-14T12:00:00Z"
        assert data["system"]["version"] == "1.0.0"
        assert len(data["collectors"]) == 1
        assert data["collectors"][0]["name"] == "DeviceCollector"

    def test_status_json_matches_snapshot_structure(self, app_client: TestClient) -> None:
        """The JSON output has the expected top-level keys."""
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=_make_snapshot(),
        ):
            response = app_client.get("/status?format=json")

        data = response.json()
        assert set(data.keys()) == {
            "timestamp",
            "system",
            "collectors",
            "api_health",
            "data_freshness",
            "network_filter",
            "webhook",
            "scheduler",
            "data_logs",
        }


class TestStatusEndpointScheduler:
    """The scheduler diagnostics section (#617) rides the /status snapshot."""

    def _scheduler_diagnostics(self) -> dict:
        return {
            "mode": "adaptive",
            "org_shape": {
                "org_id": "123456",
                "network_count": 500,
                "wireless_network_count": 500,
                "switch_network_count": 400,
                "appliance_network_count": 500,
                "sensor_network_count": 50,
                "camera_network_count": 30,
                "cellular_network_count": 10,
                "device_count": 5000,
                "ap_count": 2000,
                "switch_count": 1500,
                "appliance_count": 500,
                "physical_mx_count": 480,
                "camera_count": 300,
                "sensor_count": 200,
                "cellular_count": 20,
            },
            "budget_rps": 8.0,
            "effective_budget_rps": 8.0,
            "target_utilization": 0.7,
            "over_budget": False,
            "total_demand_rps": 4.2,
            "last_resolve_ts": 1000.0,
            "groups": [
                {
                    "name": "nh_connection_stats",
                    "priority": 3,
                    "tier": "medium",
                    "floor_seconds": 1800.0,
                    "interval_seconds": 1800.0,
                    "stretch_factor": 1.0,
                    "pinned": False,
                    "cost_per_cycle": 500.0,
                    "demand_rps": 0.28,
                    "last_ran_ago_seconds": 42.0,
                },
            ],
        }

    def test_status_json_carries_scheduler_section(self, app_client: TestClient) -> None:
        """/status?format=json exposes the scheduler diagnostics dict verbatim."""
        snapshot = _make_snapshot()
        snapshot.scheduler = self._scheduler_diagnostics()
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status?format=json")

        assert response.status_code == 200
        sched = response.json()["scheduler"]
        assert sched["mode"] == "adaptive"
        assert sched["budget_rps"] == 8.0
        assert sched["effective_budget_rps"] == 8.0
        assert sched["org_shape"]["device_count"] == 5000
        assert sched["groups"][0]["name"] == "nh_connection_stats"
        assert sched["groups"][0]["interval_seconds"] == 1800.0

    def test_status_json_scheduler_absent_is_null(self, app_client: TestClient) -> None:
        """When the scheduler has not resolved, the section serializes as null."""
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=_make_snapshot(),
        ):
            response = app_client.get("/status?format=json")

        assert response.status_code == 200
        assert response.json()["scheduler"] is None

    def test_status_html_renders_scheduler_section(self, app_client: TestClient) -> None:
        """The HTML page renders the Scheduler card with the org shape + groups."""
        snapshot = _make_snapshot()
        snapshot.scheduler = self._scheduler_diagnostics()
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        body = response.text
        assert "Scheduler" in body
        assert "nh_connection_stats" in body
        assert "Org Shape" in body


class _TableRowParser(HTMLParser):
    """Extract rendered collector rows with their row classes and cell texts/classes."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict[str, object]] = []
        self._in_tbody = False
        self._in_tr = False
        self._in_td = False
        self._row_classes: set[str] = set()
        self._cells: list[str] = []
        self._cell_classes: list[set[str]] = []
        self._current_chunks: list[str] = []
        self._current_cell_classes: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "tbody":
            self._in_tbody = True
        elif tag == "tr" and self._in_tbody:
            self._in_tr = True
            self._row_classes = set((attr_map.get("class") or "").split())
            self._cells = []
            self._cell_classes = []
        elif tag == "td" and self._in_tr:
            self._in_td = True
            self._current_chunks = []
            self._current_cell_classes = set((attr_map.get("class") or "").split())
        elif self._in_td and attr_map.get("class"):
            self._current_cell_classes.update((attr_map["class"] or "").split())

    def handle_data(self, data: str) -> None:
        if self._in_td:
            self._current_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._in_td:
            self._cells.append(" ".join("".join(self._current_chunks).split()))
            self._cell_classes.append(self._current_cell_classes)
            self._in_td = False
        elif tag == "tr" and self._in_tr:
            self.rows.append({
                "classes": self._row_classes,
                "cells": self._cells,
                "cell_classes": self._cell_classes,
            })
            self._in_tr = False
        elif tag == "tbody":
            self._in_tbody = False


def _collector_row(html: str, name: str) -> dict[str, object]:
    parser = _TableRowParser()
    parser.feed(html)
    for row in parser.rows:
        cells = row["cells"]
        if isinstance(cells, list) and cells and cells[0] == name:
            return row
    raise AssertionError(f"Collector row {name!r} not found in HTML")


def _snapshot_with_collector(
    *,
    total_runs: int,
    total_successes: int,
    total_failures: int,
    success_rate: float,
    failure_streak: int,
    last_success_time: float | None,
    last_success_ago: str,
    is_running: bool,
    staleness: str,
) -> StatusSnapshot:
    return StatusSnapshot(
        timestamp="2026-04-14T12:00:00Z",
        system=SystemStatus(
            version="1.0.0",
            uptime="0m",
            readiness={
                "ready": total_successes > 0,
                "collectors": {"DeviceCollector": total_successes > 0},
            },
            org_health=[],
        ),
        collectors=[
            CollectorStatus(
                name="DeviceCollector",
                cadence_seconds=60.0,
                total_runs=total_runs,
                total_successes=total_successes,
                total_failures=total_failures,
                success_rate=success_rate,
                failure_streak=failure_streak,
                last_success_time=last_success_time,
                last_success_ago=last_success_ago,
                is_running=is_running,
                staleness=staleness,
            ),
        ],
        api_health=ApiHealthStatus(total_calls=0, throttle_events=0, per_org_rate_limits=[]),
        data_freshness=DataFreshnessStatus(
            total_tracked_metrics=0, by_collector={}, ttl_multiplier=2.0
        ),
    )


class TestStatusCollectorStartupDisplay:
    """Regression tests for starting collector display state (#1469)."""

    def test_status_pending_collector_shows_pending_without_failure_or_stale(
        self, app_client: TestClient
    ) -> None:
        """AC1: collector with 0 completed runs and not running shows PENDING and '-'."""
        snapshot = _snapshot_with_collector(
            total_runs=0,
            total_successes=0,
            total_failures=0,
            success_rate=0.0,
            failure_streak=0,
            last_success_time=None,
            last_success_ago="Never",
            is_running=False,
            staleness="stale",
        )
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        row = _collector_row(response.text, "DeviceCollector")
        assert "row-fail" not in row["classes"]
        assert "row-warn" not in row["classes"]
        assert row["cells"][3] == "-"
        assert "0.0%" not in row["cells"]
        assert "PENDING" in row["cells"][6]
        assert "STALE" not in row["cells"][6]
        assert "st-info" in row["cell_classes"][6]
        assert "st-fail" not in row["cell_classes"][6]

    def test_status_running_first_collector_shows_running_without_failure_or_stale(
        self, app_client: TestClient
    ) -> None:
        """AC1: collector with 1 in-flight run and 0 completed runs shows RUNNING and '-'."""
        snapshot = _snapshot_with_collector(
            total_runs=1,
            total_successes=0,
            total_failures=0,
            success_rate=0.0,
            failure_streak=0,
            last_success_time=None,
            last_success_ago="Never",
            is_running=True,
            staleness="stale",
        )
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        row = _collector_row(response.text, "DeviceCollector")
        assert "row-fail" not in row["classes"]
        assert "row-warn" not in row["classes"]
        assert row["cells"][3] == "-"
        assert "0.0%" not in row["cells"]
        assert "RUNNING" in row["cells"][6]
        assert "STALE" not in row["cells"][6]
        assert "st-info" in row["cell_classes"][6]
        assert "st-fail" not in row["cell_classes"][6]

    def test_status_second_run_in_flight_shows_completed_rate(self, app_client: TestClient) -> None:
        """AC2: 1 success + 2nd run in flight shows 100.0% without failure/warning styling."""
        snapshot = _snapshot_with_collector(
            total_runs=2,
            total_successes=1,
            total_failures=0,
            success_rate=50.0,
            failure_streak=0,
            last_success_time=1000.0,
            last_success_ago="10s ago",
            is_running=True,
            staleness="ok",
        )
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        row = _collector_row(response.text, "DeviceCollector")
        assert "row-fail" not in row["classes"]
        assert "row-warn" not in row["classes"]
        assert row["cells"][3] == "100.0%"
        assert "OK" in row["cells"][6]
        assert "YES" in row["cells"][7]

    def test_status_first_run_failed_shows_zero_rate_failure_and_stale(
        self, app_client: TestClient
    ) -> None:
        """AC3: first run failed shows 0.0%, failure row styling, and STALE."""
        snapshot = _snapshot_with_collector(
            total_runs=1,
            total_successes=0,
            total_failures=1,
            success_rate=0.0,
            failure_streak=1,
            last_success_time=None,
            last_success_ago="Never",
            is_running=False,
            staleness="stale",
        )
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        row = _collector_row(response.text, "DeviceCollector")
        assert "row-fail" in row["classes"]
        assert row["cells"][3] == "0.0%"
        assert "STALE" in row["cells"][6]
        assert "st-fail" in row["cell_classes"][6]

    def test_status_json_preserves_raw_snapshot_values(self, app_client: TestClient) -> None:
        """AC4: /status?format=json returns raw staleness and success_rate unchanged."""
        snapshot = _snapshot_with_collector(
            total_runs=2,
            total_successes=1,
            total_failures=0,
            success_rate=50.0,
            failure_streak=0,
            last_success_time=1000.0,
            last_success_ago="10s ago",
            is_running=True,
            staleness="ok",
        )
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status?format=json")

        assert response.status_code == 200
        collector = response.json()["collectors"][0]
        assert collector["success_rate"] == 50.0
        assert collector["staleness"] == "ok"
        assert "rate_text" not in collector
        assert "display_state" not in collector
        assert "has_completed_runs" not in collector


class TestStatusEndpointNetworkFilter:
    """Tests for rendering Network Filter diagnostics on /status (AC1)."""

    def test_network_filter_counts_match_metrics(
        self,
        app_client: TestClient,
        isolated_registry: CollectorRegistry,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Both status formats report the published network-filter counts."""
        monkeypatch.setattr("meraki_dashboard_exporter.app.REGISTRY", isolated_registry)
        monkeypatch.setattr("meraki_dashboard_exporter.services.status.REGISTRY", isolated_registry)
        total_name = NetworkMetricName.NETWORK_FILTER_NETWORKS.value
        resolved_name = NetworkMetricName.NETWORK_FILTER_RESOLVED.value
        total = Gauge(total_name, "Total networks", ["org_id"], registry=isolated_registry)
        resolved = Gauge(resolved_name, "Included networks", ["org_id"], registry=isolated_registry)
        other = Gauge("test_other_metric", "Other metric", registry=isolated_registry)
        counts = {"org-a": (12, 4), "org-b": (8, 0)}
        for org, (all_count, included_count) in counts.items():
            total.labels(org_id=org).set(all_count)
            resolved.labels(org_id=org).set(included_count)

        with patch.object(other, "collect", wraps=other.collect) as collect:
            metrics = app_client.get("/metrics")
            assert metrics.status_code == 200
            assert collect.call_count == 1
            collect.reset_mock()
            html = app_client.get("/status")
            json = app_client.get("/status?format=json")

        assert html.status_code == json.status_code == 200
        expected = []
        for org, (all_count, included_count) in counts.items():
            assert f'{total_name}{{org_id="{org}"}} {all_count}.0\n' in metrics.text
            assert f'{resolved_name}{{org_id="{org}"}} {included_count}.0\n' in metrics.text
            assert _collector_row(html.text, org)["cells"][:3] == [
                org,
                str(all_count),
                str(included_count),
            ]
            expected.append({
                "org_id": org,
                "total_networks": all_count,
                "resolved_networks": included_count,
            })
        assert json.json()["network_filter"]["per_org"] == expected
        assert collect.call_count == 0, "status should collect only network filter counts"

    def test_active_filter_renders_rules_and_per_org_counts(self, app_client: TestClient) -> None:
        """AC1: active filter displays status, non-empty rules, and per-org counts."""
        snapshot = _make_snapshot()
        snapshot.network_filter = NetworkFilterStatus(
            is_active=True,
            include_names=["prod-*", "branch-*"],
            include_ids=[],
            include_tags=["critical"],
            exclude_names=[],
            exclude_ids=[],
            exclude_tags=["lab"],
            per_org=[{"org_id": "111222", "total_networks": 12, "resolved_networks": 4}],
        )
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        body = response.text
        assert "Network Filter" in body
        assert "Active" in body
        assert "prod-*" in body
        assert "branch-*" in body
        assert "critical" in body
        assert "lab" in body
        assert "Include IDs" not in body
        assert "Exclude Names" not in body
        assert "Exclude IDs" not in body
        row = _collector_row(body, "111222")
        assert row["cells"][1] == "12"
        assert row["cells"][2] == "4"
        assert "row-warn" not in row["classes"]

    def test_inactive_filter_renders_inactive_and_empty_per_org(
        self, app_client: TestClient
    ) -> None:
        """AC1: inactive filter with empty per_org reports inactive and no counts yet."""
        snapshot = _make_snapshot()
        snapshot.network_filter = NetworkFilterStatus(
            is_active=False,
            include_names=[],
            include_ids=[],
            include_tags=[],
            exclude_names=[],
            exclude_ids=[],
            exclude_tags=[],
            per_org=[],
        )
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        body = response.text
        assert "Network Filter" in body
        assert "Inactive" in body
        assert "No per-organisation network counts recorded yet" in body
        assert "ZERO INCLUDED" not in body

    def test_active_filter_with_zero_included_networks_flags_warning(
        self, app_client: TestClient
    ) -> None:
        """AC1: active filter matching zero networks flags a warning row and callout."""
        snapshot = _make_snapshot()
        snapshot.network_filter = NetworkFilterStatus(
            is_active=True,
            include_names=["nonexistent-*"],
            include_ids=[],
            include_tags=[],
            exclude_names=[],
            exclude_ids=[],
            exclude_tags=[],
            per_org=[{"org_id": "111222", "total_networks": 8, "resolved_networks": 0}],
        )
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        body = response.text
        assert "Active filter includes zero networks" in body
        row = _collector_row(body, "111222")
        assert "row-warn" in row["classes"]
        assert "ZERO INCLUDED" in row["cells"][3]
        assert "st-warn" in row["cell_classes"][3]


class _GridCellParser(HTMLParser):
    """Extract microlabel -> value pairs from .cell blocks."""

    def __init__(self) -> None:
        super().__init__()
        self.values: dict[str, str] = {}
        self._in_cell = False
        self._in_label = False
        self._in_value = False
        self._label_chunks: list[str] = []
        self._value_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = set((dict(attrs).get("class") or "").split())
        if tag == "div" and "cell" in classes:
            self._in_cell = True
            self._label_chunks = []
            self._value_chunks = []
        elif self._in_cell and tag == "span" and "microlabel" in classes:
            self._in_label = True
        elif self._in_cell and tag == "span" and "value" in classes:
            self._in_value = True

    def handle_data(self, data: str) -> None:
        if self._in_label:
            self._label_chunks.append(data)
        elif self._in_value:
            self._value_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "span" and self._in_label:
            self._in_label = False
        elif tag == "span" and self._in_value:
            self._in_value = False
        elif tag == "div" and self._in_cell and (self._label_chunks or self._value_chunks):
            label = " ".join("".join(self._label_chunks).split())
            value = " ".join("".join(self._value_chunks).split())
            if label and value:
                self.values[label] = value
            self._in_cell = False


def _grid_values(html: str) -> dict[str, str]:
    parser = _GridCellParser()
    parser.feed(html)
    return parser.values


class TestStatusEndpointWebhook:
    """Tests for rendering Webhook Receiver diagnostics on /status (AC2)."""

    def test_webhook_disabled_omits_section(self, app_client: TestClient) -> None:
        """AC2: when webhook is None (disabled), the Webhook Receiver section is absent."""
        snapshot = _make_snapshot()
        snapshot.webhook = None
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        assert "Webhook Receiver" not in response.text

    def test_webhook_enabled_renders_counts_last_event_and_types(
        self, app_client: TestClient
    ) -> None:
        """AC2: enabled webhook renders counts, last event, and events_by_type."""
        snapshot = _make_snapshot()
        snapshot.webhook = WebhookStatus(
            enabled=True,
            require_secret=True,
            events_received=25,
            events_processed=22,
            events_failed=1,
            validation_failures=2,
            last_event_time=1000.0,
            last_event_ago="45s ago",
            last_alert_type="APs went down",
            events_by_type={"APs went down": 15, "Settings changed": 7},
        )
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        body = response.text
        assert "Webhook Receiver" in body
        cells = _grid_values(body)
        assert cells["Events Received"] == "25"
        assert cells["Events Processed"] == "22"
        assert cells["Events Failed"] == "1"
        assert cells["Validation Failures"] == "2"
        assert cells["Last Event"] == "45s ago (APs went down)"
        row_ap = _collector_row(body, "APs went down")
        assert row_ap["cells"][1] == "15"
        row_settings = _collector_row(body, "Settings changed")
        assert row_settings["cells"][1] == "7"


class TestStatusEndpointDataLogs:
    """Tests for rendering Data Logs diagnostics on /status (AC3)."""

    def test_data_logs_disabled_renders_disabled_state(self, app_client: TestClient) -> None:
        """AC3: disabled data_logs renders the Data Logs section as Disabled."""
        snapshot = _make_snapshot()
        snapshot.data_logs = {
            "enabled": False,
            "total_emitted": 0,
            "total_dropped": 0,
            "emitted_by_event": {},
            "dropped_by_event": {},
        }
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        body = response.text
        assert "Data Logs" in body
        assert "Disabled" in body

    def test_data_logs_enabled_without_events_renders_totals(self, app_client: TestClient) -> None:
        """AC3: enabled data_logs with empty breakdowns still renders totals."""
        snapshot = _make_snapshot()
        snapshot.data_logs = {
            "enabled": True,
            "total_emitted": 0,
            "total_dropped": 0,
            "emitted_by_event": {},
            "dropped_by_event": {},
        }
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        body = response.text
        assert "Data Logs" in body
        assert "Enabled" in body
        cells = _grid_values(body)
        assert cells["Total Emitted"] == "0"
        assert cells["Total Dropped"] == "0"
        assert "No data-log events recorded yet." in body

    def test_data_logs_enabled_renders_totals_and_event_breakdown(
        self, app_client: TestClient
    ) -> None:
        """AC3: enabled data_logs renders totals and per-event emitted/dropped rows."""
        snapshot = _make_snapshot()
        snapshot.data_logs = {
            "enabled": True,
            "total_emitted": 14,
            "total_dropped": 3,
            "emitted_by_event": {
                "meraki.wireless.client.packet_loss": 10,
                "meraki.org.webhook.delivery": 4,
            },
            "dropped_by_event": {
                "meraki.wireless.client.packet_loss": 1,
                "meraki.wireless.client.signal_quality": 2,
            },
        }
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        body = response.text
        assert "Data Logs" in body
        assert "Enabled" in body
        cells = _grid_values(body)
        assert cells["Total Emitted"] == "14"
        assert cells["Total Dropped"] == "3"
        row_loss = _collector_row(body, "meraki.wireless.client.packet_loss")
        assert row_loss["cells"] == ["meraki.wireless.client.packet_loss", "10", "1"]
        row_webhook = _collector_row(body, "meraki.org.webhook.delivery")
        assert row_webhook["cells"] == ["meraki.org.webhook.delivery", "4", "0"]
        row_sq = _collector_row(body, "meraki.wireless.client.signal_quality")
        assert row_sq["cells"] == ["meraki.wireless.client.signal_quality", "0", "2"]


class TestStatusEndpointNullSafetyAndEscaping:
    """Tests for null-safety, HTML escaping, and JSON preservation (AC4)."""

    def test_all_three_fields_null_renders_cleanly(self, app_client: TestClient) -> None:
        """AC4: /status renders HTTP 200 when network_filter, webhook, and data_logs are None."""
        snapshot = _make_snapshot()
        assert snapshot.network_filter is None
        assert snapshot.webhook is None
        assert snapshot.data_logs is None
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        assert "Exporter Status" in response.text
        assert "Network Filter" not in response.text
        assert "Webhook Receiver" not in response.text
        assert "Data Logs" not in response.text

    def test_dynamic_values_are_html_escaped(self, app_client: TestClient) -> None:
        """AC4: dynamic values in all three sections are HTML-escaped."""
        xss_rule = "<script>alert('nf')</script>"
        xss_org = "<img src=x onerror=alert('org')>"
        xss_alert = "<script>alert('wh')</script>"
        xss_event = "<svg onload=alert('dl')>"

        snapshot = _make_snapshot()
        snapshot.network_filter = NetworkFilterStatus(
            is_active=True,
            include_names=[xss_rule],
            include_ids=[],
            include_tags=[],
            exclude_names=[],
            exclude_ids=[],
            exclude_tags=[],
            per_org=[{"org_id": xss_org, "total_networks": 1, "resolved_networks": 1}],
        )
        snapshot.webhook = WebhookStatus(
            enabled=True,
            require_secret=True,
            events_received=1,
            events_processed=1,
            events_failed=0,
            validation_failures=0,
            last_event_time=1000.0,
            last_event_ago="5s ago",
            last_alert_type=xss_alert,
            events_by_type={xss_alert: 1},
        )
        snapshot.data_logs = {
            "enabled": True,
            "total_emitted": 1,
            "total_dropped": 0,
            "emitted_by_event": {xss_event: 1},
            "dropped_by_event": {},
        }
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status")

        assert response.status_code == 200
        body = response.text
        assert xss_rule not in body
        assert xss_org not in body
        assert xss_alert not in body
        assert xss_event not in body
        assert "&lt;script&gt;alert(&#39;nf&#39;)&lt;/script&gt;" in body
        assert "&lt;img src=x onerror=alert(&#39;org&#39;)&gt;" in body
        assert "&lt;script&gt;alert(&#39;wh&#39;)&lt;/script&gt;" in body
        assert "&lt;svg onload=alert(&#39;dl&#39;)&gt;" in body

    def test_status_json_structure_unchanged_with_populated_diagnostics(
        self, app_client: TestClient
    ) -> None:
        """AC4: /status?format=json retains exact snapshot structure."""
        snapshot = _make_snapshot()
        snapshot.network_filter = NetworkFilterStatus(
            is_active=True,
            include_names=["prod-*"],
            include_ids=[],
            include_tags=[],
            exclude_names=[],
            exclude_ids=[],
            exclude_tags=[],
            per_org=[{"org_id": "111222", "total_networks": 5, "resolved_networks": 2}],
        )
        snapshot.webhook = WebhookStatus(
            enabled=True,
            require_secret=True,
            events_received=3,
            events_processed=3,
            events_failed=0,
            validation_failures=0,
            last_event_time=1000.0,
            last_event_ago="10s ago",
            last_alert_type="APs went down",
            events_by_type={"APs went down": 3},
        )
        snapshot.data_logs = {
            "enabled": True,
            "total_emitted": 7,
            "total_dropped": 0,
            "emitted_by_event": {"meraki.org.webhook.delivery": 7},
            "dropped_by_event": {},
        }
        with patch.object(
            app_client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=snapshot,
        ):
            response = app_client.get("/status?format=json")

        assert response.status_code == 200
        data = response.json()
        assert set(data.keys()) == {
            "timestamp",
            "system",
            "collectors",
            "api_health",
            "data_freshness",
            "network_filter",
            "webhook",
            "scheduler",
            "data_logs",
        }
        assert data["network_filter"]["is_active"] is True
        assert data["network_filter"]["include_names"] == ["prod-*"]
        assert data["webhook"]["events_received"] == 3
        assert data["data_logs"]["total_emitted"] == 7
