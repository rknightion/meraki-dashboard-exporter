"""Tests for ExporterApp endpoints and helper methods to increase app.py coverage."""

from __future__ import annotations

import asyncio
import gzip
import threading
import time
from datetime import UTC, datetime
from html.parser import HTMLParser
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Counter
from pydantic import SecretStr

from meraki_dashboard_exporter.app import ExporterApp
from meraki_dashboard_exporter.collectors.manager import CollectorManager
from meraki_dashboard_exporter.core.api_models import NetworkClient
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import MerakiSettings
from meraki_dashboard_exporter.core.domain_models import ClientData
from meraki_dashboard_exporter.core.error_handling import StartupConfigurationError
from meraki_dashboard_exporter.core.exemplars import ExemplarManager
from meraki_dashboard_exporter.core.scheduler import EndpointGroup, EndpointGroupName
from meraki_dashboard_exporter.services.client_store import ClientPageSnapshot, ClientStore

# Scheduling diagnostics shape returned by CollectorManager.get_scheduling_diagnostics
# after the #631 de-tiering: a flat per-collector cadence list plus the adaptive
# scheduler sub-dict (no tiers / collector_offsets / endpoint_intervals).
_SCHEDULING_DIAGNOSTICS: dict = {
    "collectors": [
        {"collector": "DeviceCollector", "cadence_seconds": 300.0, "phase_offset_seconds": 0.0},
    ],
    "smoothing": {
        "enabled": True,
        "window_ratio": 0.3,
        "min_batch_delay": 0.1,
        "max_batch_delay": 2.0,
        "window_cap_seconds": 230.0,
    },
    "collector_timeout_seconds": 240,
    "rate_limiter": {"enabled": True, "rps": 10, "burst": 5, "share_fraction": 0.5},
    "scheduler": {},
}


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
def exporter(test_settings: Settings) -> ExporterApp:
    """Create an ExporterApp instance for testing."""
    return ExporterApp(test_settings)


@pytest.fixture
def app_client(exporter: ExporterApp) -> TestClient:
    """Create a TestClient for the FastAPI app."""
    fastapi_app = exporter.create_app()
    return TestClient(fastapi_app, raise_server_exceptions=True)


@pytest.fixture
def mock_collector() -> MagicMock:
    """Create a mock collector with standard attributes."""
    collector = MagicMock()
    collector.__class__ = type("DeviceCollector", (), {})
    collector.is_active = True
    collector.collector_cadence_seconds = MagicMock(return_value=300.0)
    return collector


@pytest.fixture
def exporter_with_mock_manager(
    exporter: ExporterApp, mock_collector: MagicMock
) -> tuple[ExporterApp, MagicMock]:
    """Create an ExporterApp with a mock CollectorManager."""
    mock_manager = MagicMock()
    mock_manager.collectors = [mock_collector]
    mock_manager.collector_health = {
        "DeviceCollector": {
            "total_runs": 10,
            "total_successes": 9,
            "failure_streak": 0,
            "last_success_time": time.time() - 30,
        },
    }
    mock_manager.skipped_collectors = []
    mock_manager.is_collector_running.return_value = False
    mock_manager.has_attempted_collection.return_value = False
    mock_manager.get_scheduling_diagnostics.return_value = _SCHEDULING_DIAGNOSTICS
    mock_manager.get_readiness_status.return_value = {"ready": True}
    exporter.collector_manager = mock_manager
    return exporter, mock_manager


@pytest.fixture
def client_with_mock_manager(
    exporter_with_mock_manager: tuple[ExporterApp, MagicMock],
) -> TestClient:
    """Create a TestClient backed by a mock CollectorManager."""
    exporter, _ = exporter_with_mock_manager
    fastapi_app = exporter.create_app()
    return TestClient(fastapi_app, raise_server_exceptions=True)


@pytest.fixture
def app_and_manager_health(test_settings: Settings) -> tuple[TestClient, MagicMock]:
    """TestClient with a mock manager for controlling liveness (F-043) state."""
    exporter = ExporterApp(test_settings)
    fastapi_app = exporter.create_app()

    mock_manager = MagicMock()
    mock_manager._exporter_ref = exporter
    exporter.collector_manager = mock_manager

    client = TestClient(fastapi_app, raise_server_exceptions=True)
    return client, mock_manager


# ---------------------------------------------------------------------------
# Tests for GET / (root endpoint)
# ---------------------------------------------------------------------------


class TestRootEndpoint:
    """Tests for the GET / index page endpoint."""

    def test_root_returns_html(self, client_with_mock_manager: TestClient) -> None:
        """Test that root returns a 200 with HTML content."""
        response = client_with_mock_manager.get("/")
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]

    def test_root_contains_version(self, client_with_mock_manager: TestClient) -> None:
        """Test that root page contains version information."""
        response = client_with_mock_manager.get("/")
        assert response.status_code == 200
        assert "Meraki Dashboard Exporter" in response.text

    def test_root_reports_startup_configuration_failure(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """The landing page must not advertise health after startup validation fails."""
        exporter, _ = exporter_with_mock_manager
        exporter._startup_configuration_error = StartupConfigurationError("invalid startup config")
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.get("/")

        assert response.status_code == 200
        assert "HEALTH CHECK FAILED" in response.text
        assert "startup configuration failed" in response.text
        assert "HEALTH CHECK OK" not in response.text

    def test_root_contains_collector_info(self, client_with_mock_manager: TestClient) -> None:
        """Test that root page renders collector data."""
        response = client_with_mock_manager.get("/")
        assert response.status_code == 200
        # The mock collector name with "Collector" stripped is "Device"
        assert "Device" in response.text

    def test_root_with_no_collectors(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test root renders with no active collectors."""
        exporter, mock_manager = exporter_with_mock_manager
        mock_manager.collectors = []
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200

    def test_root_with_skipped_collectors(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test root renders skipped collectors section."""
        exporter, mock_manager = exporter_with_mock_manager
        mock_manager.skipped_collectors = [
            {"name": "AlertsCollector", "reason": "disabled in config"},
        ]
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200
        assert "AlertsCollector" in response.text

    def test_root_with_inactive_collector(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test that inactive collectors are excluded from the root page."""
        exporter, mock_manager = exporter_with_mock_manager
        inactive_collector = MagicMock()
        inactive_collector.__class__.__name__ = "InactiveCollector"
        inactive_collector.is_active = False
        inactive_collector.collector_cadence_seconds = MagicMock(return_value=300.0)
        mock_manager.collectors.append(inactive_collector)
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200
        # Inactive collector should not appear
        assert "Inactive" not in response.text

    def test_root_last_success_never(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test root handles collectors with no last_success_time."""
        exporter, mock_manager = exporter_with_mock_manager
        mock_manager.collector_health["DeviceCollector"]["last_success_time"] = None
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200
        assert "Never" in response.text

    def test_root_last_success_minutes_ago(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test root displays last success in minutes format."""
        exporter, mock_manager = exporter_with_mock_manager
        # Set to 120 seconds (2 minutes) ago
        mock_manager.collector_health["DeviceCollector"]["last_success_time"] = time.time() - 120
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200
        assert "2m ago" in response.text

    def test_root_last_success_hours_ago(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test root displays last success in hours format."""
        exporter, mock_manager = exporter_with_mock_manager
        # Set to 7200 seconds (2 hours) ago
        mock_manager.collector_health["DeviceCollector"]["last_success_time"] = time.time() - 7200
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200
        assert "2h ago" in response.text

    def test_root_with_zero_total_runs(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test root handles collectors with zero total runs."""
        exporter, mock_manager = exporter_with_mock_manager
        mock_manager.collector_health["DeviceCollector"] = {
            "total_runs": 0,
            "total_successes": 0,
            "failure_streak": 0,
            "last_success_time": None,
        }
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200

    def test_root_with_no_org_id(self, test_settings: Settings) -> None:
        """Test root displays 'All' when no org_id is set."""
        test_settings.meraki.org_id = ""
        exporter = ExporterApp(test_settings)
        mock_manager = MagicMock()
        mock_manager.collectors = []
        mock_manager.collector_health = {}
        mock_manager.skipped_collectors = []
        mock_manager.has_attempted_collection.return_value = False
        mock_manager.get_scheduling_diagnostics.return_value = {
            "collectors": [],
            "smoothing": {
                "enabled": False,
                "window_ratio": 0.0,
                "min_batch_delay": 0.0,
                "max_batch_delay": 0.0,
                "window_cap_seconds": 0.0,
            },
            "collector_timeout_seconds": 240,
            "rate_limiter": {"enabled": False, "rps": 0, "burst": 0, "share_fraction": 0.0},
            "scheduler": {},
        }
        exporter.collector_manager = mock_manager
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200
        assert "All" in response.text

    def test_root_pending_collector_shows_pending_without_failure(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """AC1: collector with no completed run and not running shows PENDING and '-'."""
        exporter, mock_manager = exporter_with_mock_manager
        mock_manager.collector_health["DeviceCollector"] = {
            "total_runs": 0,
            "total_successes": 0,
            "total_failures": 0,
            "failure_streak": 0,
            "last_success_time": None,
        }
        mock_manager.is_collector_running.return_value = False
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200
        row = _find_collector_row(response.text, "Device")
        assert "row-fail" not in row["classes"]
        assert "row-warn" not in row["classes"]
        assert "PENDING" in row["cells"][2]
        assert "-" in row["cells"][2]
        assert "0.0%" not in row["cells"][2]
        assert "st-info" in row["cell_classes"][2]
        assert "st-fail" not in row["cell_classes"][2]

    def test_root_running_first_collector_shows_running_without_failure(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """AC1: collector with 1 in-flight run and 0 completed runs shows RUNNING and '-'."""
        exporter, mock_manager = exporter_with_mock_manager
        mock_manager.collector_health["DeviceCollector"] = {
            "total_runs": 1,
            "total_successes": 0,
            "total_failures": 0,
            "failure_streak": 0,
            "last_success_time": None,
        }
        mock_manager.is_collector_running.return_value = True
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200
        row = _find_collector_row(response.text, "Device")
        assert "row-fail" not in row["classes"]
        assert "row-warn" not in row["classes"]
        assert "RUNNING" in row["cells"][2]
        assert "-" in row["cells"][2]
        assert "0.0%" not in row["cells"][2]
        assert "st-info" in row["cell_classes"][2]
        assert "st-fail" not in row["cell_classes"][2]

    def test_root_second_run_in_flight_shows_completed_rate(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """AC2: 1 success + 2nd run in flight shows 100.0% without failure/warning styling."""
        exporter, mock_manager = exporter_with_mock_manager
        mock_manager.collector_health["DeviceCollector"] = {
            "total_runs": 2,
            "total_successes": 1,
            "total_failures": 0,
            "failure_streak": 0,
            "last_success_time": time.time() - 30,
        }
        mock_manager.is_collector_running.return_value = True
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200
        row = _find_collector_row(response.text, "Device")
        assert "row-fail" not in row["classes"]
        assert "row-warn" not in row["classes"]
        assert "100.0%" in row["cells"][2]
        assert "st-ok" in row["cell_classes"][2]

    def test_root_first_run_failed_shows_zero_rate_and_failure_styling(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """AC3: first run failed shows 0.0% and failure styling."""
        exporter, mock_manager = exporter_with_mock_manager
        mock_manager.collector_health["DeviceCollector"] = {
            "total_runs": 1,
            "total_successes": 0,
            "total_failures": 1,
            "failure_streak": 1,
            "last_success_time": None,
        }
        mock_manager.is_collector_running.return_value = False
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.get("/")
        assert response.status_code == 200
        row = _find_collector_row(response.text, "Device")
        assert "row-fail" in row["classes"]
        assert "0.0%" in row["cells"][2]
        assert "st-fail" in row["cell_classes"][2]


class _RootTableRowParser(HTMLParser):
    """Extract table rows from HTML with row classes, cell text, and cell CSS classes."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict[str, object]] = []
        self._in_tbody = False
        self._in_tr = False
        self._in_td = False
        self._row_classes: set[str] = set()
        self._cells: list[str] = []
        self._cell_classes: list[set[str]] = []
        self._chunks: list[str] = []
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
            self._chunks = []
            self._current_cell_classes = set((attr_map.get("class") or "").split())
        elif self._in_td and attr_map.get("class"):
            self._current_cell_classes.update((attr_map["class"] or "").split())

    def handle_data(self, data: str) -> None:
        if self._in_td:
            self._chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._in_td:
            self._cells.append(" ".join("".join(self._chunks).split()))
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


def _find_collector_row(html: str, name: str) -> dict[str, object]:
    parser = _RootTableRowParser()
    parser.feed(html)
    for row in parser.rows:
        cells = row["cells"]
        if isinstance(cells, list) and cells and cells[0] == name:
            return row
    raise AssertionError(f"Collector row {name!r} not found in HTML")


# ---------------------------------------------------------------------------
# Tests for GET /health
# ---------------------------------------------------------------------------


class TestHealthEndpoint:
    """Tests for the GET /health endpoint (F-043 dead-man switch)."""

    def test_health_returns_healthy(self, app_client: TestClient) -> None:
        """Test that /health returns a healthy status during startup (no attempts)."""
        response = app_client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "healthy"}

    def test_health_healthy_before_any_collection(
        self, app_and_manager_health: tuple[TestClient, MagicMock]
    ) -> None:
        """No collection attempted yet -> liveness stays green (startup grace)."""
        client, mock_manager = app_and_manager_health
        mock_manager.has_attempted_collection.return_value = False

        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"

    def test_health_healthy_with_recent_success(
        self, app_and_manager_health: tuple[TestClient, MagicMock]
    ) -> None:
        """A recent successful collection keeps liveness green."""
        client, mock_manager = app_and_manager_health
        mock_manager.has_attempted_collection.return_value = True
        mock_manager.get_last_success_time.return_value = time.time() - 5
        mock_manager.scheduler.fastest_effective_interval_seconds.return_value = 900

        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"

    def test_health_wedged_returns_503(
        self, app_and_manager_health: tuple[TestClient, MagicMock]
    ) -> None:
        """A wedged exporter (no success within threshold) flips /health to 503."""
        client, mock_manager = app_and_manager_health
        mock_manager.has_attempted_collection.return_value = True
        # Last success far beyond the derived threshold (3 * 900 = 2700s).
        mock_manager.get_last_success_time.return_value = time.time() - 100_000
        mock_manager.scheduler.fastest_effective_interval_seconds.return_value = 900

        response = client.get("/health")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "unhealthy"
        assert "reason" in body

    def test_health_wedged_when_attempted_but_never_succeeded(
        self, app_and_manager_health: tuple[TestClient, MagicMock]
    ) -> None:
        """Attempted collection but never succeeded past the grace window -> 503."""
        client, mock_manager = app_and_manager_health
        exporter = mock_manager._exporter_ref
        exporter._start_time = time.time() - 100_000
        mock_manager.has_attempted_collection.return_value = True
        mock_manager.get_last_success_time.return_value = None
        mock_manager.scheduler.fastest_effective_interval_seconds.return_value = 900

        response = client.get("/health")
        assert response.status_code == 503
        assert response.json()["status"] == "unhealthy"

    def test_health_respects_explicit_threshold(
        self, app_and_manager_health: tuple[TestClient, MagicMock]
    ) -> None:
        """An explicit liveness_max_stale_seconds overrides the derived threshold."""
        client, mock_manager = app_and_manager_health
        exporter = mock_manager._exporter_ref
        exporter.settings.monitoring.liveness_max_stale_seconds = 60
        mock_manager.has_attempted_collection.return_value = True
        mock_manager.get_last_success_time.return_value = time.time() - 120

        response = client.get("/health")
        assert response.status_code == 503


async def test_liveness_stays_green_when_one_initial_collector_times_out(
    exporter: ExporterApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout between successful initial runs does not trip liveness."""
    exporter.settings.collectors.collector_timeout = 240
    for metric in list(REGISTRY._collector_to_names):
        REGISTRY.unregister(metric)
    with (
        patch.object(CollectorManager, "_initialize_collectors"),
        patch.object(CollectorManager, "_validate_collector_configuration"),
    ):
        manager = CollectorManager(client=MagicMock(), settings=exporter.settings)
    exporter.collector_manager = manager
    manager.scheduler.register_groups([
        EndpointGroup(
            name=EndpointGroupName.MS_PORT_STATUS,
            priority=3,
            floor_seconds=60,
            cost_fn=lambda shape: 1.0,
        )
    ])
    assert exporter._liveness_threshold_seconds() == 480
    clock = [1000.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    observations: list[tuple[bool, str]] = []

    def make_collector(name: str, elapsed: float, *, timeout: bool = False, check: bool = False):
        async def collect(self):
            clock[0] += elapsed
            if timeout:
                raise TimeoutError
            if check:
                observations.append(exporter._liveness_check())

        return type(
            name,
            (),
            {
                "is_active": True,
                "collect": collect,
                "collector_cadence_seconds": lambda self: 60.0,
            },
        )()

    collectors = [
        make_collector("First", 10),
        make_collector("Second", 240, timeout=True),
        make_collector("Third", 30, check=True),
    ]
    manager.collectors = collectors
    for collector in collectors:
        name = type(collector).__name__
        manager.collector_health[name] = {
            "last_success_time": None,
            "failure_streak": 0,
            "total_runs": 0,
            "total_successes": 0,
            "total_failures": 0,
        }
        manager._collector_locks[name] = asyncio.Lock()
        await manager.run_collector_once(collector, force=True)

    assert observations and not observations[0][0], observations


class TestLivenessThresholdFastestGroup:
    """The auto-derived liveness threshold is 3x the fastest solved group interval (#631)."""

    def test_derives_from_fastest_effective_interval(
        self, app_and_manager_health: tuple[TestClient, MagicMock]
    ) -> None:
        """The threshold is 3x the scheduler's fastest effective interval."""
        _client, mock_manager = app_and_manager_health
        exporter = mock_manager._exporter_ref
        mock_manager.scheduler.fastest_effective_interval_seconds.return_value = 60
        exporter._first_collection_complete = True

        assert exporter._liveness_threshold_seconds() == pytest.approx(60 * 3.0)

    def test_slower_fastest_interval_gives_larger_threshold(
        self, app_and_manager_health: tuple[TestClient, MagicMock]
    ) -> None:
        """When the fastest group is slow (900s), the threshold widens to 3x it."""
        _client, mock_manager = app_and_manager_health
        exporter = mock_manager._exporter_ref
        mock_manager.scheduler.fastest_effective_interval_seconds.return_value = 900

        assert exporter._liveness_threshold_seconds() == pytest.approx(900 * 3.0)

    def test_shrinking_fastest_interval_shrinks_threshold(
        self, app_and_manager_health: tuple[TestClient, MagicMock]
    ) -> None:
        """A faster solved interval shrinks the derived threshold accordingly."""
        _client, mock_manager = app_and_manager_health
        exporter = mock_manager._exporter_ref
        exporter._first_collection_complete = True

        mock_manager.scheduler.fastest_effective_interval_seconds.return_value = 60
        original_threshold = exporter._liveness_threshold_seconds()

        mock_manager.scheduler.fastest_effective_interval_seconds.return_value = 30
        faster_threshold = exporter._liveness_threshold_seconds()

        assert original_threshold == pytest.approx(60 * 3.0)
        assert faster_threshold == pytest.approx(30 * 3.0)
        assert faster_threshold < original_threshold

    def test_explicit_threshold_overrides_derivation(
        self, app_and_manager_health: tuple[TestClient, MagicMock]
    ) -> None:
        """A configured liveness_max_stale_seconds wins over the derived value."""
        _client, mock_manager = app_and_manager_health
        exporter = mock_manager._exporter_ref
        exporter.settings.monitoring.liveness_max_stale_seconds = 123
        mock_manager.scheduler.fastest_effective_interval_seconds.return_value = 60

        assert exporter._liveness_threshold_seconds() == pytest.approx(123)
        exporter._first_collection_complete = True
        assert exporter._liveness_threshold_seconds() == pytest.approx(123)


# ---------------------------------------------------------------------------
# Tests for GET /metrics
# ---------------------------------------------------------------------------


class TestMetricsEndpoint:
    """Tests for the GET /metrics endpoint."""

    def test_metrics_returns_prometheus_format(self, app_client: TestClient) -> None:
        """Test that /metrics returns Prometheus text format."""
        response = app_client.get("/metrics")
        assert response.status_code == 200
        # Prometheus content type
        assert "text/plain" in response.headers["content-type"] or (
            "text/openmetrics" in response.headers["content-type"]
        )

    def test_metrics_contains_data(self, app_client: TestClient) -> None:
        """Test that /metrics returns non-empty content."""
        response = app_client.get("/metrics")
        assert response.status_code == 200
        assert len(response.content) > 0

    @pytest.mark.parametrize(
        "accept_header",
        [
            None,
            "text/plain",
            "text/plain; version=0.0.4",
            "text/plain; version=1.0.0",
        ],
    )
    def test_metrics_default_and_text_plain_preserve_content_type_and_format(
        self, exporter: ExporterApp, accept_header: str | None
    ) -> None:
        """Absent Accept or text/plain keeps CONTENT_TYPE_LATEST and Prometheus text."""
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)
        client.headers.pop("accept", None)
        client.headers.pop("accept-encoding", None)
        headers = {"Accept": accept_header} if accept_header is not None else {}

        response = client.get("/metrics", headers=headers)

        assert response.status_code == 200
        assert response.headers["content-type"] == CONTENT_TYPE_LATEST
        assert response.headers["vary"] == "Accept, Accept-Encoding"
        assert "content-encoding" not in response.headers
        assert not response.text.endswith("# EOF\n")

    def test_metrics_openmetrics_negotiation_emits_eof_and_exemplar(
        self, app_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """OpenMetrics Accept returns OpenMetrics 1.0.0 with # EOF and trace_id exemplar."""
        trace_id_int = 0x1234567890ABCDEF1234567890ABCDEF
        trace_id_hex = format(trace_id_int, "032x")
        span_id_int = 0x1234567890ABCDEF

        class DummySpan:
            def is_recording(self) -> bool:
                return True

            def get_span_context(self) -> object:
                return type(
                    "SpanContext",
                    (),
                    {"trace_id": trace_id_int, "span_id": span_id_int, "is_valid": True},
                )()

        monkeypatch.setattr(
            "meraki_dashboard_exporter.core.exemplars.trace.get_current_span",
            DummySpan,
        )

        counter = Counter(
            "test_openmetrics_exemplar_requests_total",
            "Test counter for OpenMetrics exemplar negotiation",
            registry=REGISTRY,
        )
        try:
            ExemplarManager().add_exemplar_to_metric(counter, value=1)
            response = app_client.get(
                "/metrics",
                headers={
                    "Accept": (
                        "application/openmetrics-text;version=1.0.0,"
                        "application/openmetrics-text;version=0.0.1;q=0.75,"
                        "text/plain;version=0.0.4;q=0.5,*/*;q=0.1"
                    ),
                    "Accept-Encoding": "identity",
                },
            )
        finally:
            REGISTRY.unregister(counter)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith(
            "application/openmetrics-text; version=1.0.0"
        )
        assert response.headers["vary"] == "Accept, Accept-Encoding"
        assert response.text.endswith("# EOF\n")
        assert f'trace_id="{trace_id_hex}"' in response.text

    def test_metrics_gzip_negotiation_and_opt_out(self, app_client: TestClient) -> None:
        """Accept-Encoding: gzip compresses body; identity and gzip;q=0 do not."""
        with app_client.stream("GET", "/metrics", headers={"Accept-Encoding": "gzip"}) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-encoding"] == "gzip"
            assert resp.headers["vary"] == "Accept, Accept-Encoding"
            raw_gzip = b"".join(resp.iter_raw())

        assert raw_gzip.startswith(b"\x1f\x8b")
        decompressed = gzip.decompress(raw_gzip)
        assert b"# HELP" in decompressed or b"# TYPE" in decompressed

        for encoding in ("identity", "gzip;q=0"):
            with app_client.stream(
                "GET", "/metrics", headers={"Accept-Encoding": encoding}
            ) as resp:
                assert resp.status_code == 200
                assert "content-encoding" not in resp.headers
                assert resp.headers["vary"] == "Accept, Accept-Encoding"
                raw_plain = b"".join(resp.iter_raw())

            assert not raw_plain.startswith(b"\x1f\x8b")
            assert b"# HELP" in raw_plain or b"# TYPE" in raw_plain

    @pytest.mark.parametrize(
        "accept_header",
        [
            "application/openmetrics-text;q=0, text/plain;q=1",
            "application/openmetrics-text;version=1.0.0;q=0, */*;q=0.5",
            "text/plain;q=1, application/openmetrics-text;q=0.5",
            "application/openmetrics-text;version=1.0.0;q=0",
            "application/openmetrics-text;version=1.0.0;q=0, application/openmetrics-text;version=0.0.1;q=0.5",
            "application/openmetrics-text;version=1.0.0;q=0, application/openmetrics-text;q=0.5",
            "application/openmetrics-text;version=1.0.0;q=0.4, application/openmetrics-text;version=0.0.1;q=0.8, text/plain;q=0.6",
            "application/openmetrics-text;q=invalid",
            "application/openmetrics-text;q=1.5",
            "application/openmetrics-text;q=-0.1",
            "application/openmetrics-text;version=1.0.0;escaping=underscores;q=0, application/openmetrics-text;version=1.0.0;q=0.5",
            "application/openmetrics-text;q=1, application/openmetrics-text;version=1.0.0;q=0",
            'application/openmetrics-text;version="1.0.0";q=0, application/openmetrics-text;q=1',
            "text/plain;charset=utf-8;q=1, application/openmetrics-text;version=1.0.0;q=0.5",
            'text/plain;charset="utf-8";q=1, application/openmetrics-text;version=1.0.0;q=0.5',
            "text/plain;version=1.0.0;q=1, application/openmetrics-text;version=1.0.0;q=0.5",
            "text/plain;q=0.1, text/plain;charset=utf-8;q=1, application/openmetrics-text;version=1.0.0;q=0.5",
            "*/*",
        ],
    )
    def test_metrics_accept_quality_negotiation_rejects_or_deprioritizes_openmetrics(
        self, app_client: TestClient, accept_header: str
    ) -> None:
        """q=0, lower-q OpenMetrics, or malformed q falls back to Prometheus text."""
        response = app_client.get(
            "/metrics",
            headers={"Accept": accept_header, "Accept-Encoding": "identity"},
        )

        assert response.status_code == 200
        assert response.headers["content-type"] == CONTENT_TYPE_LATEST
        assert response.headers["vary"] == "Accept, Accept-Encoding"
        assert "content-encoding" not in response.headers
        assert not response.text.endswith("# EOF\n")

    @pytest.mark.parametrize(
        "accept_header",
        [
            (
                "application/openmetrics-text;version=1.0.0;escaping=allow-utf-8;q=0.6,"
                "application/openmetrics-text;version=0.0.1;q=0.4,"
                "text/plain;version=0.0.4;q=0.2,*/*;q=0.1"
            ),
            (
                "application/openmetrics-text;version=1.0.0;escaping=allow-utf-8;q=0.6,"
                "application/openmetrics-text;version=0.0.1;q=0.4,"
                "text/plain;version=1.0.0;escaping=allow-utf-8;q=0.3,"
                "text/plain;version=0.0.4;q=0.2,*/*;q=0.1"
            ),
            "application/openmetrics-text; version=1.0.0; charset=utf-8",
            'application/openmetrics-text;version=1.0.0;charset="utf-8"',
            "application/openmetrics-text;version=1.0.0;q=0.5, text/plain;q=0.5",
            "text/plain;charset=iso-8859-1;q=1, application/openmetrics-text;version=1.0.0;q=0.5",
            "text/plain;version=0.0.4;q=1, application/openmetrics-text;version=1.0.0;q=0.5",
            "text/plain;q=1, text/plain;charset=utf-8;q=0.1, application/openmetrics-text;version=1.0.0;q=0.5",
            # Per RFC 9110 §12.5.1, the more specific versioned/escaping range overrides the unparameterized q=0 range.
            "application/openmetrics-text;q=0, application/openmetrics-text;version=1.0.0;escaping=underscores;q=1",
        ],
    )
    def test_metrics_accept_quality_negotiation_allows_openmetrics_when_preferred(
        self, app_client: TestClient, accept_header: str
    ) -> None:
        """Explicitly accepted OpenMetrics with q >= text/plain selects OpenMetrics."""
        response = app_client.get(
            "/metrics",
            headers={"Accept": accept_header, "Accept-Encoding": "identity"},
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith(
            "application/openmetrics-text; version=1.0.0"
        )
        assert response.headers["vary"] == "Accept, Accept-Encoding"
        assert response.text.endswith("# EOF\n")

    def test_metrics_accept_quality_negotiation_picks_highest_q_openmetrics_params(
        self, app_client: TestClient
    ) -> None:
        """When multiple OpenMetrics ranges are accepted, highest q parameters win."""
        response = app_client.get(
            "/metrics",
            headers={
                "Accept": (
                    "application/openmetrics-text;version=1.0.0;escaping=underscores;q=0.4, "
                    "application/openmetrics-text;version=1.0.0;escaping=allow-utf-8;q=0.8"
                ),
                "Accept-Encoding": "identity",
            },
        )

        assert response.status_code == 200
        assert "escaping=allow-utf-8" in response.headers["content-type"]
        assert response.text.endswith("# EOF\n")

    @pytest.mark.parametrize(
        "accept_header",
        [
            (
                "application/openmetrics-text;version=1.0.0;escaping=underscores;q=1, "
                "application/openmetrics-text;version=1.0.0;escaping=allow-utf-8;q=0, "
                "text/plain;q=0"
            ),
            (
                "application/openmetrics-text;version=1.0.0;escaping=allow-utf-8;q=0, "
                "application/openmetrics-text;version=1.0.0;q=0.5"
            ),
        ],
    )
    def test_metrics_accept_quality_negotiation_scopes_rejection_to_escaping_param(
        self, app_client: TestClient, accept_header: str
    ) -> None:
        """Rejecting one escaping scheme keeps an accepted alternative for the same version."""
        response = app_client.get(
            "/metrics",
            headers={"Accept": accept_header, "Accept-Encoding": "identity"},
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith(
            "application/openmetrics-text; version=1.0.0"
        )
        assert "escaping=underscores" in response.headers["content-type"]
        assert "escaping=allow-utf-8" not in response.headers["content-type"]
        assert response.text.endswith("# EOF\n")


# ---------------------------------------------------------------------------
# Tests for POST /api/collectors/trigger
# ---------------------------------------------------------------------------


class TestTriggerCollectorEndpoint:
    """Tests for the POST /api/collectors/trigger endpoint."""

    @pytest.fixture
    def trigger_client(self, test_settings: Settings) -> tuple[TestClient, MagicMock, ExporterApp]:
        """Create a fresh TestClient with mock manager for trigger tests."""
        test_settings.server.api_token = SecretStr("trigger-test-token")
        exporter = ExporterApp(test_settings)
        mock_manager = MagicMock()
        mock_manager.collectors = []
        mock_manager.collector_health = {}
        mock_manager.skipped_collectors = []
        mock_manager.is_collector_running.return_value = False
        mock_manager.get_scheduling_diagnostics.return_value = _SCHEDULING_DIAGNOSTICS
        exporter.collector_manager = mock_manager
        fastapi_app = exporter.create_app()
        client = TestClient(
            fastapi_app,
            raise_server_exceptions=False,
            headers={"Authorization": "Bearer trigger-test-token"},
        )
        return client, mock_manager, exporter

    def test_trigger_collector_not_found(
        self, trigger_client: tuple[TestClient, MagicMock, ExporterApp]
    ) -> None:
        """Test triggering a non-existent collector returns error."""
        client, mock_manager, _ = trigger_client
        mock_manager.get_collector_by_name.return_value = None

        response = client.post(
            "/api/collectors/trigger",
            json={"collector": "NonExistentCollector"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "error"
        assert "not found" in body["message"]

    def test_trigger_collector_disabled(
        self, trigger_client: tuple[TestClient, MagicMock, ExporterApp]
    ) -> None:
        """Test triggering a disabled collector returns error."""
        client, mock_manager, _ = trigger_client
        disabled_collector = MagicMock()
        disabled_collector.__class__.__name__ = "DisabledCollector"
        disabled_collector.is_active = False
        mock_manager.get_collector_by_name.return_value = disabled_collector

        response = client.post(
            "/api/collectors/trigger",
            json={"collector": "DisabledCollector"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "error"
        assert "disabled" in body["message"].lower()

    def test_trigger_collector_already_running(
        self, trigger_client: tuple[TestClient, MagicMock, ExporterApp]
    ) -> None:
        """Test triggering an already-running collector returns running status."""
        client, mock_manager, _ = trigger_client
        running_collector = MagicMock()
        running_collector.__class__.__name__ = "DeviceCollector"
        running_collector.is_active = True
        mock_manager.get_collector_by_name.return_value = running_collector
        mock_manager.is_collector_running.return_value = True

        response = client.post(
            "/api/collectors/trigger",
            json={"collector": "DeviceCollector"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "running"
        assert "already running" in body["message"]

    def test_trigger_collector_success(
        self, trigger_client: tuple[TestClient, MagicMock, ExporterApp]
    ) -> None:
        """Test successfully triggering a collector."""
        client, mock_manager, _ = trigger_client
        active_collector = MagicMock()
        active_collector.__class__.__name__ = "DeviceCollector"
        active_collector.is_active = True
        mock_manager.get_collector_by_name.return_value = active_collector
        mock_manager.is_collector_running.return_value = False
        mock_manager.run_collector_once = AsyncMock()

        response = client.post(
            "/api/collectors/trigger",
            json={"collector": "DeviceCollector"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "started"
        assert "triggered" in body["message"]

    @pytest.mark.asyncio
    async def test_concurrent_triggers_reserve_one_collector(self, test_settings: Settings) -> None:
        """Concurrent requests reserve synchronously and schedule exactly one run."""
        test_settings.server.api_token = SecretStr("trigger-test-token")
        exporter = ExporterApp(test_settings)
        mock_manager = MagicMock()
        active_collector = MagicMock()
        active_collector.__class__.__name__ = "DeviceCollector"
        active_collector.is_active = True
        mock_manager.get_collector_by_name.return_value = active_collector
        mock_manager.is_collector_running.return_value = False
        run_started = asyncio.Event()
        release_run = asyncio.Event()

        async def blocked_run(*_args: object, **_kwargs: object) -> None:
            run_started.set()
            await release_run.wait()

        mock_manager.run_collector_once = AsyncMock(side_effect=blocked_run)
        exporter.collector_manager = mock_manager
        transport = ASGITransport(app=exporter.create_app())
        headers = {"Authorization": "Bearer trigger-test-token"}

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            first_request = asyncio.create_task(
                client.post(
                    "/api/collectors/trigger",
                    json={"collector": "DeviceCollector"},
                    headers=headers,
                )
            )
            await asyncio.wait_for(run_started.wait(), timeout=1.0)
            duplicate = await client.post(
                "/api/collectors/trigger",
                json={"collector": "DeviceCollector"},
                headers=headers,
            )
            first = await first_request

        assert first.json()["status"] == "started"
        assert duplicate.json()["status"] == "running"
        assert mock_manager.run_collector_once.await_count == 1

        release_run.set()
        await asyncio.wait_for(
            asyncio.gather(*tuple(exporter._background_tasks), return_exceptions=True),
            timeout=1.0,
        )
        assert exporter._manual_collector_reservations == set()
        assert exporter._background_tasks == set()

    @pytest.mark.asyncio
    async def test_failed_manual_run_clears_reservation(self, test_settings: Settings) -> None:
        """A failed run releases its reservation and retained task."""
        test_settings.server.api_token = SecretStr("trigger-test-token")
        exporter = ExporterApp(test_settings)
        mock_manager = MagicMock()
        active_collector = MagicMock()
        active_collector.__class__.__name__ = "DeviceCollector"
        active_collector.is_active = True
        mock_manager.get_collector_by_name.return_value = active_collector
        mock_manager.is_collector_running.return_value = False
        run_failed = asyncio.Event()

        async def failed_run(*_args: object, **_kwargs: object) -> None:
            run_failed.set()
            raise RuntimeError("manual run failed")

        mock_manager.run_collector_once = AsyncMock(side_effect=failed_run)
        exporter.collector_manager = mock_manager
        transport = ASGITransport(app=exporter.create_app())
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/collectors/trigger",
                json={"collector": "DeviceCollector"},
                headers={"Authorization": "Bearer trigger-test-token"},
            )

        assert response.json()["status"] == "started"
        await asyncio.wait_for(run_failed.wait(), timeout=1.0)
        await asyncio.sleep(0)
        assert exporter._manual_collector_reservations == set()
        assert exporter._background_tasks == set()

    @pytest.mark.asyncio
    async def test_cancelled_manual_run_clears_reservation(self, test_settings: Settings) -> None:
        """Cancelling a retained manual task releases its reservation."""
        test_settings.server.api_token = SecretStr("trigger-test-token")
        exporter = ExporterApp(test_settings)
        mock_manager = MagicMock()
        active_collector = MagicMock()
        active_collector.__class__.__name__ = "DeviceCollector"
        active_collector.is_active = True
        mock_manager.get_collector_by_name.return_value = active_collector
        mock_manager.is_collector_running.return_value = False
        run_started = asyncio.Event()

        async def blocked_run(*_args: object, **_kwargs: object) -> None:
            run_started.set()
            await asyncio.Event().wait()

        mock_manager.run_collector_once = AsyncMock(side_effect=blocked_run)
        exporter.collector_manager = mock_manager
        transport = ASGITransport(app=exporter.create_app())
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/collectors/trigger",
                json={"collector": "DeviceCollector"},
                headers={"Authorization": "Bearer trigger-test-token"},
            )

        assert response.json()["status"] == "started"
        await asyncio.wait_for(run_started.wait(), timeout=1.0)
        manual_task = next(
            task
            for task in exporter._background_tasks
            if task.get_name() == "manual_DeviceCollector"
        )
        manual_task.cancel()
        await asyncio.gather(manual_task, return_exceptions=True)
        await asyncio.sleep(0)
        assert exporter._manual_collector_reservations == set()
        assert exporter._background_tasks == set()


# ---------------------------------------------------------------------------
# Tests for _handle_shutdown
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Tests for GET /clients endpoint
# ---------------------------------------------------------------------------


class TestClientsEndpoint:
    """Tests for the GET /clients endpoint."""

    @staticmethod
    def _page_snapshot(*, page: int = 2) -> ClientPageSnapshot:
        now = datetime.now(UTC)
        clients = [
            ClientData(
                id="client-1",
                mac="aa:bb:cc:dd:ee:01",
                description="First client",
                firstSeen=now,
                lastSeen=now,
                networkId="network-1",
                networkName="Network one",
            ),
            ClientData(
                id="client-2",
                mac="aa:bb:cc:dd:ee:02",
                description="Second client",
                firstSeen=now,
                lastSeen=now,
                networkId="network-2",
                networkName="Network two",
            ),
        ]
        return ClientPageSnapshot(
            clients=clients,
            total_clients=5,
            online_clients=3,
            network_count=2,
            page=page,
            total_pages=3,
        )

    @staticmethod
    def _clients_collector(snapshot: ClientPageSnapshot) -> MagicMock:
        collector = MagicMock()
        collector.__class__ = type("ClientsCollector", (), {})
        collector.is_active = True
        collector.client_store.get_page_snapshot.return_value = snapshot
        collector.dns_resolver = None
        return collector

    def test_clients_disabled(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test /clients returns 404 when client collection is disabled."""
        exporter, _ = exporter_with_mock_manager
        exporter.settings.clients.enabled = False
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=True)

        response = client.get("/clients")
        assert response.status_code == 404
        assert "text/html" in response.headers["content-type"]
        assert '<html lang="en"' in response.text
        assert (
            "<title>Client data collection is disabled - Meraki Dashboard Exporter</title>"
            in response.text
        )
        assert "<main>" in response.text
        assert "disabled" in response.text.lower()
        assert "MERAKI_EXPORTER_CLIENTS__ENABLED=true" in response.text

    def test_clients_no_collector_found(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test /clients returns 500 when ClientsCollector is not found."""
        exporter, mock_manager = exporter_with_mock_manager
        exporter.settings.clients.enabled = True
        # No ClientsCollector present -> lookup returns None
        mock_manager.get_collector_by_class_name.return_value = None
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=True)

        response = client.get("/clients")
        assert response.status_code == 500
        assert "text/html" in response.headers["content-type"]
        assert '<html lang="en"' in response.text
        assert (
            "<title>Client collector not found - Meraki Dashboard Exporter</title>" in response.text
        )
        assert "<main>" in response.text
        assert "not found" in response.text.lower()

    def test_clients_page_uses_bounded_snapshot_and_shows_navigation(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """The client page renders only its requested bounded page and navigation."""
        exporter, mock_manager = exporter_with_mock_manager
        exporter.settings.clients.enabled = True
        clients_collector = self._clients_collector(self._page_snapshot())
        mock_manager.get_collector_by_class_name.return_value = clients_collector
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.get("/clients?page=2&page_size=2")

        assert response.status_code == 200
        clients_collector.client_store.get_page_snapshot.assert_called_once_with(
            page=2, page_size=2
        )
        assert "Page 2 of 3" in response.text
        assert "?page=1&amp;page_size=2" in response.text
        assert "?page=3&amp;page_size=2" in response.text
        assert response.text.count("<tbody>") == 2

    def test_clients_defaults_to_first_page_of_250_clients(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """The unparameterized route requests only the bounded default page."""
        exporter, mock_manager = exporter_with_mock_manager
        exporter.settings.clients.enabled = True
        clients_collector = self._clients_collector(self._page_snapshot(page=1))
        mock_manager.get_collector_by_class_name.return_value = clients_collector
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.get("/clients")

        assert response.status_code == 200
        clients_collector.client_store.get_page_snapshot.assert_called_once_with(
            page=1,
            page_size=250,
        )

    @pytest.mark.parametrize("query", ("page=0", "page_size=0", "page_size=1001"))
    def test_clients_rejects_invalid_page_parameters(
        self,
        exporter_with_mock_manager: tuple[ExporterApp, MagicMock],
        query: str,
    ) -> None:
        """FastAPI rejects nonpositive and oversized client page parameters."""
        exporter, mock_manager = exporter_with_mock_manager
        exporter.settings.clients.enabled = True
        mock_manager.get_collector_by_class_name.return_value = self._clients_collector(
            self._page_snapshot()
        )
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.get(f"/clients?{query}")

        assert response.status_code == 422

    async def test_health_completes_while_client_snapshot_waits(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """A slow page snapshot must not hold the event loop needed by /health."""
        exporter, mock_manager = exporter_with_mock_manager
        exporter.settings.clients.enabled = True
        clients_collector = self._clients_collector(self._page_snapshot(page=1))
        mock_manager.get_collector_by_class_name.return_value = clients_collector
        loop = asyncio.get_running_loop()
        snapshot_started = asyncio.Event()
        release_snapshot = threading.Event()

        def delayed_snapshot(*, page: int, page_size: int) -> ClientPageSnapshot:
            loop.call_soon_threadsafe(snapshot_started.set)
            release_snapshot.wait(timeout=2.0)
            return self._page_snapshot(page=page)

        clients_collector.client_store.get_page_snapshot.side_effect = delayed_snapshot
        transport = ASGITransport(app=exporter.create_app())
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            page_request = asyncio.create_task(client.get("/clients"))
            try:
                await asyncio.wait_for(snapshot_started.wait(), timeout=1.0)
                health = await asyncio.wait_for(client.get("/health"), timeout=0.25)
                assert health.status_code == 200
            finally:
                release_snapshot.set()
                await page_request

    async def test_real_store_update_does_not_delay_health_during_page_walk(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """A stable real-store snapshot cannot make an update stall the event loop."""
        exporter, mock_manager = exporter_with_mock_manager
        exporter.settings.clients.enabled = True
        store = ClientStore(exporter.settings)
        now = datetime.now(UTC)
        store.update_clients(
            "network-1",
            [
                NetworkClient(
                    id="client-1",
                    mac="aa:bb:cc:dd:ee:01",
                    firstSeen=now,
                    lastSeen=now,
                    status="Online",
                )
            ],
        )
        snapshot_started = threading.Event()
        release_snapshot = threading.Event()

        class BlockingValuesDict(dict):
            def values(self):
                snapshot_started.set()
                assert release_snapshot.wait(timeout=1.0)
                return super().values()

        store._clients["network-1"] = BlockingValuesDict(store._clients["network-1"])
        clients_collector = self._clients_collector(self._page_snapshot(page=1))
        clients_collector.client_store = store
        mock_manager.get_collector_by_class_name.return_value = clients_collector
        transport = ASGITransport(app=exporter.create_app())

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            page_request = asyncio.create_task(client.get("/clients"))
            try:
                assert await asyncio.to_thread(snapshot_started.wait, 1.0)
                update_started = time.monotonic()
                store.update_clients(
                    "network-1",
                    [
                        NetworkClient(
                            id="client-2",
                            mac="aa:bb:cc:dd:ee:02",
                            firstSeen=now,
                            lastSeen=now,
                            status="Online",
                        )
                    ],
                )
                health = await asyncio.wait_for(client.get("/health"), timeout=0.25)
                assert health.status_code == 200
                assert time.monotonic() - update_started < 0.25
            finally:
                release_snapshot.set()
                await page_request

    async def test_clients_page_fails_fast_while_worker_is_busy(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Concurrent page traversals cannot accumulate behind the single worker."""
        exporter, mock_manager = exporter_with_mock_manager
        exporter.settings.clients.enabled = True
        clients_collector = self._clients_collector(self._page_snapshot(page=1))
        mock_manager.get_collector_by_class_name.return_value = clients_collector
        loop = asyncio.get_running_loop()
        snapshot_started = asyncio.Event()
        release_snapshot = threading.Event()

        def delayed_snapshot(*, page: int, page_size: int) -> ClientPageSnapshot:
            loop.call_soon_threadsafe(snapshot_started.set)
            release_snapshot.wait(timeout=2.0)
            return self._page_snapshot(page=page)

        clients_collector.client_store.get_page_snapshot.side_effect = delayed_snapshot
        transport = ASGITransport(app=exporter.create_app())
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            first_request = asyncio.create_task(client.get("/clients"))
            try:
                await asyncio.wait_for(snapshot_started.wait(), timeout=1.0)
                saturated = await asyncio.wait_for(client.get("/clients"), timeout=0.25)
                assert saturated.status_code == 503
                assert saturated.headers["retry-after"] == "1"
                assert "text/html" in saturated.headers["content-type"]
                assert '<html lang="en"' in saturated.text
                assert (
                    "<title>Service Unavailable - Meraki Dashboard Exporter</title>"
                    in saturated.text
                )
                assert "<main>" in saturated.text
                assert "Client page generation is busy; retry shortly." in saturated.text
                assert clients_collector.client_store.get_page_snapshot.call_count == 1
            finally:
                release_snapshot.set()
                first_response = await first_request

        assert first_response.status_code == 200


# ---------------------------------------------------------------------------
# Tests for POST /api/clients/clear-dns-cache
# ---------------------------------------------------------------------------


class TestClearDnsCacheEndpoint:
    """Tests for the POST /api/clients/clear-dns-cache endpoint."""

    def test_clear_dns_cache_disabled(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test clear-dns-cache returns error when clients disabled."""
        exporter, _ = exporter_with_mock_manager
        exporter.settings.server.api_token = SecretStr("dns-test-token")
        exporter.settings.clients.enabled = False
        fastapi_app = exporter.create_app()
        client = TestClient(
            fastapi_app,
            raise_server_exceptions=True,
            headers={"Authorization": "Bearer dns-test-token"},
        )

        response = client.post("/api/clients/clear-dns-cache")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "error"
        assert "disabled" in body["message"].lower()

    def test_clear_dns_cache_no_resolver(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test clear-dns-cache returns error when no DNS resolver found."""
        exporter, mock_manager = exporter_with_mock_manager
        exporter.settings.server.api_token = SecretStr("dns-test-token")
        exporter.settings.clients.enabled = True
        # No ClientsCollector -> lookup returns None -> no dns resolver
        mock_manager.get_collector_by_class_name.return_value = None
        fastapi_app = exporter.create_app()
        client = TestClient(
            fastapi_app,
            raise_server_exceptions=True,
            headers={"Authorization": "Bearer dns-test-token"},
        )

        response = client.post("/api/clients/clear-dns-cache")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "error"
        assert "not found" in body["message"].lower()

    def test_clear_dns_cache_success(
        self, exporter_with_mock_manager: tuple[ExporterApp, MagicMock]
    ) -> None:
        """Test clear-dns-cache successfully clears the cache."""
        exporter, mock_manager = exporter_with_mock_manager
        exporter.settings.server.api_token = SecretStr("dns-test-token")
        exporter.settings.clients.enabled = True

        # Create a mock ClientsCollector with a dns_resolver
        mock_dns_resolver = MagicMock()
        mock_clients_collector = MagicMock()
        mock_clients_collector.__class__ = type("ClientsCollector", (), {})
        mock_clients_collector.is_active = True
        mock_clients_collector.dns_resolver = mock_dns_resolver

        mock_manager.get_collector_by_class_name.return_value = mock_clients_collector
        fastapi_app = exporter.create_app()
        client = TestClient(
            fastapi_app,
            raise_server_exceptions=True,
            headers={"Authorization": "Bearer dns-test-token"},
        )

        response = client.post("/api/clients/clear-dns-cache")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "success"
        mock_dns_resolver.clear_cache.assert_called_once()


# ---------------------------------------------------------------------------
# Tests for ExporterApp._format_uptime()
# ---------------------------------------------------------------------------


class TestFormatUptime:
    """Tests for ExporterApp._format_uptime() helper."""

    def test_format_uptime_minutes_only(self, exporter: ExporterApp) -> None:
        """Test uptime formatting when under an hour."""
        exporter._start_time = time.time() - 300  # 5 minutes ago
        result = exporter._format_uptime()
        assert result == "5m"

    def test_format_uptime_zero_minutes(self, exporter: ExporterApp) -> None:
        """Test uptime formatting when just started."""
        exporter._start_time = time.time()
        result = exporter._format_uptime()
        assert result == "0m"

    def test_format_uptime_hours_and_minutes(self, exporter: ExporterApp) -> None:
        """Test uptime formatting when over an hour."""
        exporter._start_time = time.time() - 3900  # 1h 5m ago
        result = exporter._format_uptime()
        assert result == "1h 5m"

    def test_format_uptime_days_and_hours(self, exporter: ExporterApp) -> None:
        """Test uptime formatting when over a day."""
        exporter._start_time = time.time() - 90000  # 1d 1h ago
        result = exporter._format_uptime()
        assert result == "1d 1h"

    def test_format_uptime_multiple_days(self, exporter: ExporterApp) -> None:
        """Test uptime formatting for multiple days."""
        exporter._start_time = time.time() - 259200  # 3 days
        result = exporter._format_uptime()
        assert result == "3d 0h"


# ---------------------------------------------------------------------------
# Tests for ExporterApp._get_metrics_stats()
# ---------------------------------------------------------------------------


class TestGetMetricsStats:
    """Tests for ExporterApp._get_metrics_stats() helper."""

    def test_get_metrics_stats_returns_dict(self, exporter: ExporterApp) -> None:
        """Test that _get_metrics_stats returns a dict with required keys."""
        result = exporter._get_metrics_stats()
        assert "metric_count" in result
        assert "timeseries_count" in result
        assert isinstance(result["metric_count"], int)
        assert isinstance(result["timeseries_count"], int)

    def test_get_metrics_stats_nonnegative(self, exporter: ExporterApp) -> None:
        """Test that metric counts are non-negative."""
        result = exporter._get_metrics_stats()
        assert result["metric_count"] >= 0
        assert result["timeseries_count"] >= 0

    def test_get_metrics_stats_excludes_cardinality(self, exporter: ExporterApp) -> None:
        """Count ordinary families and samples but exclude cardinality monitoring."""
        from prometheus_client import Gauge

        baseline = exporter._get_metrics_stats()
        ordinary = Gauge("test_ordinary_metric_abc", "Ordinary metric", ["kind"])
        excluded = Gauge(
            "meraki_exporter_cardinality_test_metric_abc", "Cardinality metric", ["kind"]
        )
        try:
            for kind in ("one", "two"):
                ordinary.labels(kind=kind).set(1)
                excluded.labels(kind=kind).set(1)

            result = exporter._get_metrics_stats()
            assert result["metric_count"] == baseline["metric_count"] + 1
            assert result["timeseries_count"] == baseline["timeseries_count"] + 2
        finally:
            REGISTRY.unregister(ordinary)
            REGISTRY.unregister(excluded)


# ---------------------------------------------------------------------------
# Tests for Settings helper methods (covers core/config.py uncovered lines)
# ---------------------------------------------------------------------------


class TestSettingsHelpers:
    """Tests for Settings region and derived-value helpers."""

    def test_china_region_timeout_adjustment(self) -> None:
        """Test that the canonical China region URL triggers timeout adjustment (#518)."""
        settings = Settings(
            meraki=MerakiSettings(
                api_key=SecretStr("test_api_key_at_least_30_characters_long"),
                org_id="123456",
                api_base_url="https://api.meraki.cn/api/v1",
            ),
        )
        # With the canonical China host (api.meraki.cn) and default timeout < 45, bump to 45
        assert settings.api.timeout >= 45


class TestGetVersionFallback:
    """Tests for __version__.py fallback path."""

    def test_get_version_fallback_to_metadata(self) -> None:
        """Test get_version falls back to importlib.metadata when pyproject.toml missing."""
        from unittest.mock import patch

        from meraki_dashboard_exporter.__version__ import get_version

        # Patch Path.exists to return False so it falls back to importlib.metadata
        with patch("meraki_dashboard_exporter.__version__.Path.exists", return_value=False):
            version = get_version()
            # Should return the installed package version or dev fallback
            assert isinstance(version, str)
            assert len(version) > 0


# NOTE: TestUpdateIntervalValidation was removed with the #631 de-tiering — the
# UpdateIntervals config model (fast/medium/slow multiples) no longer exists.


# ---------------------------------------------------------------------------
# Tests for the optional API-token guard on control endpoints (F-167)
# ---------------------------------------------------------------------------


class TestApiTokenGuard:
    """State-changing POST endpoints honour the optional bearer-token guard."""

    def _make_client(
        self, settings: Settings, *, token: str | None
    ) -> tuple[TestClient, MagicMock]:
        from pydantic import SecretStr

        exporter = ExporterApp(settings)
        if token is not None:
            exporter.settings.server.api_token = SecretStr(token)
        mock_manager = MagicMock()
        mock_manager.collectors = []
        mock_manager.is_collector_running.return_value = False
        exporter.collector_manager = mock_manager
        fastapi_app = exporter.create_app()
        client = TestClient(fastapi_app, raise_server_exceptions=False)
        return client, mock_manager

    def test_trigger_requires_token_when_configured(self, test_settings: Settings) -> None:
        """POST /api/collectors/trigger returns 401 without the token when configured."""
        client, _ = self._make_client(test_settings, token="s3cret-token")
        response = client.post("/api/collectors/trigger", json={"collector": "DeviceCollector"})
        assert response.status_code == 401

    def test_trigger_accepts_valid_token(self, test_settings: Settings) -> None:
        """A valid bearer token passes the guard (then hits normal not-found path)."""
        client, mock_manager = self._make_client(test_settings, token="s3cret-token")
        mock_manager.get_collector_by_name.return_value = None
        response = client.post(
            "/api/collectors/trigger",
            json={"collector": "DeviceCollector"},
            headers={"Authorization": "Bearer s3cret-token"},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "error"  # not found, but guard passed

    def test_trigger_rejects_wrong_token(self, test_settings: Settings) -> None:
        """A wrong bearer token is rejected with 401."""
        client, _ = self._make_client(test_settings, token="s3cret-token")
        response = client.post(
            "/api/collectors/trigger",
            json={"collector": "DeviceCollector"},
            headers={"Authorization": "Bearer wrong"},
        )
        assert response.status_code == 401

    def test_trigger_fails_closed_when_token_unset(self, test_settings: Settings) -> None:
        """#695: no configured token means the mutating endpoint is unavailable."""
        client, _ = self._make_client(test_settings, token=None)
        response = client.post("/api/collectors/trigger", json={"collector": "DeviceCollector"})
        assert response.status_code == 401

    def test_clear_dns_cache_requires_token_when_configured(self, test_settings: Settings) -> None:
        """POST /api/clients/clear-dns-cache returns 401 without the token when configured."""
        client, _ = self._make_client(test_settings, token="s3cret-token")
        response = client.post("/api/clients/clear-dns-cache")
        assert response.status_code == 401

    def test_clear_dns_cache_accepts_valid_token(self, test_settings: Settings) -> None:
        """A valid token passes the guard on clear-dns-cache."""
        test_settings.clients.enabled = False
        client, _ = self._make_client(test_settings, token="s3cret-token")
        response = client.post(
            "/api/clients/clear-dns-cache",
            headers={"Authorization": "Bearer s3cret-token"},
        )
        assert response.status_code == 200
        # Guard passed; clients disabled -> error body
        assert response.json()["status"] == "error"


# ---------------------------------------------------------------------------
# Tests for discovery running off the startup critical path (F-104)
# ---------------------------------------------------------------------------


class TestStartupDiscoveryOffCriticalPath:
    """Discovery must run in the background so /health is serveable during startup."""

    async def test_startup_runs_discovery_before_initial_collection(
        self, test_settings: Settings
    ) -> None:
        """_startup_collections runs discovery, then the initial collection."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        exporter = ExporterApp(test_settings)

        ran: dict[str, bool] = {}

        async def fake_run_discovery() -> dict[str, int]:
            ran["discovery"] = True
            return {"orgs": 1}

        exporter.collector_manager.collect_initial = AsyncMock()  # type: ignore[method-assign]
        exporter.collector_manager.validate_profile_selection = AsyncMock()  # type: ignore[method-assign]
        # #631: _startup_collections now spawns one group-clocked loop per
        # collector plus the scheduler resolve loop — stub them so the test
        # exercises only discovery + initial collection ordering.
        exporter._collector_loop = AsyncMock()  # type: ignore[method-assign]
        exporter._scheduler_resolve_loop = AsyncMock()  # type: ignore[method-assign]
        exporter._wait_for_first_collection = AsyncMock()  # type: ignore[method-assign]

        with patch(
            "meraki_dashboard_exporter.app.DiscoveryService",
            lambda api, settings, rate_limiter=None: SimpleNamespace(
                run_discovery=fake_run_discovery
            ),
        ):
            await exporter._startup_collections()

        assert ran.get("discovery") is True
        assert exporter._discovery_summary == {"orgs": 1}
        exporter.collector_manager.collect_initial.assert_awaited_once()

    async def test_lifespan_does_not_block_on_slow_discovery(self, test_settings: Settings) -> None:
        """Entering the lifespan must not wait for a slow discovery to finish."""
        import asyncio
        from contextlib import AsyncExitStack
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        exporter = ExporterApp(test_settings)

        release = asyncio.Event()

        async def gated_run_discovery() -> dict[str, int]:
            await release.wait()
            return {"orgs": 1}

        exporter.collector_manager.collect_initial = AsyncMock()  # type: ignore[method-assign]
        exporter.collector_manager.validate_profile_selection = AsyncMock()  # type: ignore[method-assign]
        exporter._collector_loop = AsyncMock()  # type: ignore[method-assign]
        exporter._scheduler_resolve_loop = AsyncMock()  # type: ignore[method-assign]
        exporter._wait_for_first_collection = AsyncMock()  # type: ignore[method-assign]
        exporter._cardinality_monitor_loop = AsyncMock()  # type: ignore[method-assign]
        exporter.expiration_manager.start = AsyncMock()  # type: ignore[method-assign]
        exporter.expiration_manager.stop = AsyncMock()  # type: ignore[method-assign]
        exporter.client.close = AsyncMock()  # type: ignore[method-assign]

        fastapi_app = exporter.create_app()

        with patch(
            "meraki_dashboard_exporter.app.DiscoveryService",
            lambda api, settings, rate_limiter=None: SimpleNamespace(
                run_discovery=gated_run_discovery
            ),
        ):
            stack = AsyncExitStack()
            cm = exporter.lifespan(fastapi_app)
            # Startup must complete promptly even though discovery is gated.
            await asyncio.wait_for(stack.enter_async_context(cm), timeout=2.0)
            try:
                # Discovery has not completed yet; liveness is still green (startup).
                assert exporter._discovery_summary is None
                assert exporter._liveness_check()[0] is False
            finally:
                release.set()
                await stack.aclose()
