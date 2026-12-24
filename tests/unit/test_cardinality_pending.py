"""Regression tests for cardinality startup pending state (#1355)."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from prometheus_client import CollectorRegistry, Gauge
from pydantic import SecretStr

from meraki_dashboard_exporter.app import ExporterApp
from meraki_dashboard_exporter.core.cardinality import CardinalityMonitor
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import MerakiSettings


def _make_exporter(
    *,
    first_run_complete: bool = False,
    inventory_ready: bool = True,
    warning_threshold: int = 1000,
    critical_threshold: int = 10000,
    with_product_metric: bool = True,
) -> ExporterApp:
    """Create an ExporterApp with an isolated registry and controllable monitor gates."""
    exporter = ExporterApp(Settings(meraki=MerakiSettings(api_key=SecretStr("a" * 40), org_id="1")))
    registry = CollectorRegistry()
    if with_product_metric:
        Gauge(
            "meraki_pending_test_metric",
            "Test product metric",
            labelnames=["site"],
            registry=registry,
        ).labels(site="site-a").set(1)

    monitor = CardinalityMonitor(
        registry=registry,
        warning_threshold=warning_threshold,
        critical_threshold=critical_threshold,
        inventory_ready_callback=lambda: inventory_ready,
    )
    if first_run_complete:
        monitor.mark_first_run_complete()
    exporter.cardinality_monitor = monitor
    return exporter


@pytest.mark.parametrize(
    ("first_run_complete", "inventory_ready", "expected_reason"),
    [
        (False, True, "Waiting for initial collector run to complete"),
        (True, False, "Waiting for inventory cache to be populated"),
    ],
)
async def test_pending_report_and_json_exports_report_pending_with_reason(
    first_run_complete: bool,
    inventory_ready: bool,
    expected_reason: str,
) -> None:
    """AC1: Report and JSON exports return health_status='pending' with reason when not ready."""
    exporter = _make_exporter(
        first_run_complete=first_run_complete,
        inventory_ready=inventory_ready,
    )

    report = exporter.cardinality_monitor.get_cardinality_report()
    assert report["summary"]["health_status"] == "pending"
    assert report["summary"]["pending_reason"] == expected_reason

    transport = ASGITransport(app=exporter.create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        export_resp = await client.get("/cardinality/export/json")
        full_resp = await client.get("/api/metrics/cardinality?format=full")

    for resp in (export_resp, full_resp):
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["summary"]["health_status"] == "pending"
        assert payload["summary"]["pending_reason"] == expected_reason


@pytest.mark.parametrize(
    ("first_run_complete", "inventory_ready", "expected_reason"),
    [
        (False, True, "Waiting for initial collector run to complete"),
        (True, False, "Waiting for inventory cache to be populated"),
    ],
)
@pytest.mark.parametrize(
    "path",
    ["/cardinality", "/cardinality/all-metrics", "/cardinality/all-labels"],
)
async def test_pending_html_pages_show_waiting_without_healthy_banner_or_empty_table(
    first_run_complete: bool,
    inventory_ready: bool,
    expected_reason: str,
    path: str,
) -> None:
    """AC2 & AC3: Pending pages show waiting reason, no healthy banner, no empty table, no auto-reload."""
    exporter = _make_exporter(
        first_run_complete=first_run_complete,
        inventory_ready=inventory_ready,
    )

    transport = ASGITransport(app=exporter.create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(path)

    assert response.status_code == 200
    body = response.text
    assert expected_reason in body
    assert "CARDINALITY LEVELS ARE HEALTHY" not in body
    assert "<table" not in body
    assert "window.location.reload" not in body
    assert "setTimeout" not in body
    assert "automatically refresh" not in body.lower()
    assert "refresh automatically" not in body.lower()


@pytest.mark.parametrize(
    "path",
    ["/cardinality", "/cardinality/all-metrics", "/cardinality/all-labels"],
)
async def test_ready_html_pages_have_no_timed_reload_or_auto_refresh_copy(path: str) -> None:
    """AC3: Ready cardinality pages contain no timed reload or automatic-refresh promise."""
    exporter = _make_exporter(
        first_run_complete=True,
        inventory_ready=True,
        with_product_metric=False,
    )

    transport = ASGITransport(app=exporter.create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(path)

    assert response.status_code == 200
    body = response.text
    assert "window.location.reload" not in body
    assert "setTimeout" not in body
    assert "automatically refresh" not in body.lower()
    assert "refresh automatically" not in body.lower()


async def test_all_metrics_works_on_first_visit_after_first_run() -> None:
    """AC4: Opening /cardinality/all-metrics before /cardinality lists metrics once ready."""
    exporter = _make_exporter(first_run_complete=True, inventory_ready=True)

    transport = ASGITransport(app=exporter.create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/cardinality/all-metrics")

    assert response.status_code == 200
    assert "meraki_pending_test_metric" in response.text


async def test_all_labels_works_on_first_visit_after_first_run() -> None:
    """AC4: Opening /cardinality/all-labels before /cardinality lists labels once ready."""
    exporter = _make_exporter(first_run_complete=True, inventory_ready=True)

    transport = ASGITransport(app=exporter.create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/cardinality/all-labels")

    assert response.status_code == 200
    assert "meraki_pending_test_metric" in response.text
    assert "site" in response.text


@pytest.mark.parametrize(
    ("series_count", "expected_status"),
    [
        (1, "healthy"),
        (2, "warning"),
        (3, "critical"),
    ],
)
def test_ready_monitor_preserves_healthy_warning_critical_statuses(
    series_count: int,
    expected_status: str,
) -> None:
    """AC5: Healthy, warning, and critical statuses are unchanged for a ready monitor."""
    registry = CollectorRegistry()
    gauge = Gauge(
        "meraki_status_threshold_metric",
        "Threshold test metric",
        labelnames=["idx"],
        registry=registry,
    )
    for i in range(series_count):
        gauge.labels(idx=str(i)).set(i)

    monitor = CardinalityMonitor(
        registry=registry,
        warning_threshold=2,
        critical_threshold=3,
        inventory_ready_callback=lambda: True,
    )
    monitor.mark_first_run_complete()

    report = monitor.get_cardinality_report()
    assert report["summary"]["health_status"] == expected_status
    assert "pending_reason" not in report["summary"]
