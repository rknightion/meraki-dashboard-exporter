"""Regression tests for the shared skip-to-main-content link (#1351)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from unittest.mock import MagicMock, PropertyMock, patch

import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry, Gauge
from pydantic import SecretStr

from meraki_dashboard_exporter.api.client import AsyncMerakiClient
from meraki_dashboard_exporter.app import ExporterApp
from meraki_dashboard_exporter.core.cardinality import CardinalityMonitor
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import MerakiSettings
from meraki_dashboard_exporter.core.domain_models import ClientData
from meraki_dashboard_exporter.services.client_store import ClientPageSnapshot
from meraki_dashboard_exporter.services.status import (
    ApiHealthStatus,
    CollectorStatus,
    DataFreshnessStatus,
    StatusSnapshot,
    SystemStatus,
)


class _BodySkipLinkParser(HTMLParser):
    """Inspect focusable elements, landmarks, and #main-content targets inside <body>."""

    def __init__(self) -> None:
        super().__init__()
        self._in_body = False
        self._in_head = False
        self.header_seen = False
        self.header_closed = False
        self.subnav_seen = False
        self.subnav_closed = False
        self.first_body_child_tag: str | None = None
        self.first_body_child_attrs: dict[str, str | None] = {}
        self.focusable_elements: list[tuple[str, dict[str, str | None]]] = []
        self.skip_links: list[dict[str, str | None]] = []
        self.main_targets: list[dict[str, str | None]] = []
        self.header_closed_before_target: bool | None = None
        self.subnav_closed_before_target: bool | None = None
        self.inline_style_count = 0
        self.stylesheets: list[str] = []

    @staticmethod
    def _is_focusable(tag: str, attr_map: dict[str, str | None]) -> bool:
        if "disabled" in attr_map:
            return False
        tabindex = attr_map.get("tabindex")
        if tabindex is not None:
            try:
                if int(tabindex) >= 0:
                    return True
            except ValueError:
                pass
        if tag in {"a", "area"} and attr_map.get("href") is not None:
            return True
        if tag in {"button", "select", "textarea"}:
            return True
        return tag == "input" and attr_map.get("type") != "hidden"

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if tag == "head":
            self._in_head = True
            return
        if tag == "body":
            self._in_body = True
            return
        if tag == "style":
            self.inline_style_count += 1
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"] or "")

        if not self._in_body:
            return

        if self.first_body_child_tag is None:
            self.first_body_child_tag = tag
            self.first_body_child_attrs = attr_map

        if tag == "header":
            self.header_seen = True
        if tag == "nav" and "subnav" in classes:
            self.subnav_seen = True

        if tag == "a" and "skip-link" in classes:
            self.skip_links.append(attr_map)

        if self._is_focusable(tag, attr_map):
            self.focusable_elements.append((tag, attr_map))

        if attr_map.get("id") == "main-content":
            self.main_targets.append(attr_map)
            self.header_closed_before_target = self.header_seen and self.header_closed
            self.subnav_closed_before_target = self.subnav_seen and self.subnav_closed

    def handle_endtag(self, tag: str) -> None:
        if tag == "head":
            self._in_head = False
            return
        if tag == "body":
            self._in_body = False
            return
        if not self._in_body:
            return
        if tag == "header" and self.header_seen:
            self.header_closed = True
        if tag == "nav" and self.subnav_seen:
            self.subnav_closed = True


def _make_client(*, clients_enabled: bool = True) -> TestClient:
    """Create a TestClient with synthetic data for every HTML endpoint."""
    settings = Settings(
        meraki=MerakiSettings(
            api_key=SecretStr("test_api_key_at_least_30_characters_long"),
            org_id="123456",
        ),
    )
    settings.clients.enabled = clients_enabled

    with patch.object(
        AsyncMerakiClient,
        "api",
        new_callable=PropertyMock,
        return_value=MagicMock(),
    ):
        exporter = ExporterApp(settings)

    registry = CollectorRegistry()
    Gauge(
        "meraki_synthetic_device_up",
        "Synthetic device status metric",
        labelnames=["region"],
        registry=registry,
    ).labels(region="east").set(1)

    monitor = CardinalityMonitor(
        registry=registry,
        inventory_ready_callback=lambda: True,
    )
    monitor.mark_first_run_complete()
    exporter.cardinality_monitor = monitor

    collector = MagicMock()
    collector.is_active = True
    collector.client_store.get_page_snapshot.return_value = ClientPageSnapshot(
        clients=[
            ClientData(
                id="client-1",
                mac="00:00:5e:00:53:01",
                description="Synthetic Client",
                status="Online",
                networkName="Example Network",
                firstSeen=datetime(2026, 1, 1, tzinfo=UTC),
                lastSeen=datetime(2026, 1, 1, tzinfo=UTC),
            )
        ],
        total_clients=1,
        online_clients=1,
        network_count=1,
        page=1,
        total_pages=1,
    )
    collector.dns_resolver.get_cache_stats.return_value = {
        "total_entries": 0,
        "valid_entries": 0,
        "expired_entries": 0,
        "tracked_clients": 0,
        "cache_ttl_seconds": 300,
    }
    manager = MagicMock()
    manager.collectors = []
    manager.collector_health = {}
    manager.skipped_collectors = []
    manager.is_collector_running.return_value = False
    manager.has_attempted_collection.return_value = False
    manager.get_scheduling_diagnostics.return_value = {
        "collectors": [],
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
    manager.get_readiness_status.return_value = {"ready": True}
    manager.get_collector_by_class_name.return_value = collector
    exporter.collector_manager = manager

    return TestClient(exporter.create_app(), raise_server_exceptions=True)


def _status_snapshot() -> StatusSnapshot:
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
                total_successes=10,
                total_failures=0,
                success_rate=100.0,
                failure_streak=0,
                last_success_time=1000.0,
                last_success_ago="30s ago",
                is_running=False,
                staleness="ok",
            ),
        ],
        api_health=ApiHealthStatus(total_calls=42, throttle_events=0, per_org_rate_limits=[]),
        data_freshness=DataFreshnessStatus(
            total_tracked_metrics=1, by_collector={}, ttl_multiplier=2.0
        ),
    )


@pytest.mark.parametrize(
    ("path", "expected_status"),
    [
        ("/", 200),
        ("/clients", 200),
        ("/status", 200),
        ("/cardinality", 200),
        ("/cardinality/all-metrics", 200),
        ("/cardinality/all-labels", 200),
        ("/error-via-disabled-clients", 404),
    ],
)
def test_every_page_has_skip_link_first_and_single_main_target(
    path: str,
    expected_status: int,
) -> None:
    """AC1: First focusable element in body is the skip link and #main-content exists once."""
    if path == "/error-via-disabled-clients":
        client = _make_client(clients_enabled=False)
        response = client.get("/clients")
    else:
        client = _make_client(clients_enabled=True)
        with patch.object(
            client.app.state.exporter.status_service,
            "get_snapshot",
            return_value=_status_snapshot(),
        ):
            response = client.get(path)

    assert response.status_code == expected_status
    assert "text/html" in response.headers["content-type"]

    parser = _BodySkipLinkParser()
    parser.feed(response.text)

    assert parser.inline_style_count == 0
    assert "/static/css/app.css" in parser.stylesheets

    # First child and first focusable element inside <body> must be the skip link.
    assert parser.first_body_child_tag == "a"
    assert parser.first_body_child_attrs.get("href") == "#main-content"
    assert "skip-link" in (parser.first_body_child_attrs.get("class") or "").split()

    assert parser.focusable_elements, "Expected focusable elements inside <body>"
    first_tag, first_attrs = parser.focusable_elements[0]
    assert first_tag == "a"
    assert first_attrs.get("href") == "#main-content"
    assert len(parser.skip_links) == 1

    # Target #main-content must exist exactly once and be programmatically focusable.
    assert len(parser.main_targets) == 1
    target = parser.main_targets[0]
    assert target.get("tabindex") == "-1"
    assert "pagehead" in (target.get("class") or "").split()


@pytest.mark.parametrize(
    "path",
    [
        "/cardinality",
        "/cardinality/all-metrics",
        "/cardinality/all-labels",
    ],
)
def test_cardinality_skip_target_is_after_header_and_subnav(path: str) -> None:
    """AC2: #main-content sits after both the header and the cardinality subnav."""
    client = _make_client(clients_enabled=True)
    response = client.get(path)
    assert response.status_code == 200

    parser = _BodySkipLinkParser()
    parser.feed(response.text)

    assert len(parser.skip_links) == 1
    assert parser.subnav_seen is True
    assert parser.header_closed_before_target is True
    assert parser.subnav_closed_before_target is True


def test_skip_link_css_hides_off_focus_and_reveals_on_focus() -> None:
    """AC3: app.css positions .skip-link fixed above sticky headers and reveals it on focus."""
    client = _make_client(clients_enabled=True)
    css_response = client.get("/static/css/app.css")
    assert css_response.status_code == 200
    css = css_response.text

    base_match = re.search(r"(?:^|\n)\.skip-link\s*\{([^}]*)\}", css)
    assert base_match is not None, "app.css must define .skip-link"
    base_rules = base_match.group(1)

    assert re.search(r"\bposition\s*:\s*fixed\b", base_rules) is not None
    z_match = re.search(r"\bz-index\s*:\s*(\d+)\b", base_rules)
    assert z_match is not None and int(z_match.group(1)) > 3
    # Never hide with display: none or visibility: hidden, which removes the link from Tab order.
    assert re.search(r"\bdisplay\s*:\s*none\b", base_rules) is None
    assert re.search(r"\bvisibility\s*:\s*hidden\b", base_rules) is None

    focus_match = re.search(
        r"\.skip-link:focus\s*,\s*\.skip-link:focus-visible\s*\{([^}]*)\}",
        css,
    )
    assert focus_match is not None, "app.css must style .skip-link:focus, .skip-link:focus-visible"
    focus_rules = focus_match.group(1)
    assert re.search(r"\bwidth\s*:\s*auto\b", focus_rules) is not None
    assert re.search(r"\bheight\s*:\s*auto\b", focus_rules) is not None
    assert re.search(r"\bclip-path\s*:\s*none\b", focus_rules) is not None
    assert "var(--color-" in focus_rules
    assert re.search(r"\boutline\s*:", focus_rules) is not None
