"""Regression tests for the theme toggle live region and announcement behaviour (#1546)."""

from __future__ import annotations

import re
import shutil
import subprocess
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


class _ThemeToggleParser(HTMLParser):
    """Extract #theme-toggle, #theme-status, and <header class='brandbar'> containment."""

    def __init__(self) -> None:
        super().__init__()
        self._in_header = False
        self.toggle_buttons: list[dict[str, str | None]] = []
        self.status_nodes: list[dict[str, object]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if tag == "header" and "brandbar" in classes:
            self._in_header = True
        if tag == "button" and attr_map.get("id") == "theme-toggle":
            self.toggle_buttons.append(attr_map)
        if attr_map.get("id") == "theme-status":
            self.status_nodes.append({
                "tag": tag,
                "attrs": attr_map,
                "classes": classes,
                "in_header": self._in_header,
            })

    def handle_endtag(self, tag: str) -> None:
        if tag == "header" and self._in_header:
            self._in_header = False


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
def test_theme_toggle_omits_aria_live_and_has_status_region(
    path: str,
    expected_status: int,
) -> None:
    """#1546: #theme-toggle has no aria-live and pairs with a dedicated status node."""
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

    parser = _ThemeToggleParser()
    parser.feed(response.text)

    assert len(parser.toggle_buttons) == 1
    toggle = parser.toggle_buttons[0]
    assert "aria-live" not in toggle
    assert "aria-pressed" not in toggle

    assert len(parser.status_nodes) == 1
    status_node = parser.status_nodes[0]
    assert status_node["in_header"] is True
    attrs = status_node["attrs"]
    classes = status_node["classes"]
    assert isinstance(attrs, dict)
    assert isinstance(classes, set)
    assert attrs.get("role") == "status"
    assert "sr-only" in classes


def test_theme_toggle_sr_only_css_stays_out_of_flow() -> None:
    """#1546: app.css defines .sr-only with absolute positioning and no display/visibility hide."""
    client = _make_client(clients_enabled=True)
    css_response = client.get("/static/css/app.css")
    assert css_response.status_code == 200

    match = re.search(r"\.sr-only\s*\{([^}]*)\}", css_response.text)
    assert match is not None, "app.css must define .sr-only"
    rules = match.group(1)
    assert re.search(r"\bposition\s*:\s*absolute\b", rules) is not None
    assert re.search(r"\bclip-path\s*:\s*inset\(50%\)", rules) is not None
    assert re.search(r"\bdisplay\s*:\s*none\b", rules) is None
    assert re.search(r"\bvisibility\s*:\s*hidden\b", rules) is None


def test_theme_toggle_js_announces_only_on_click() -> None:
    """#1546: theme.js stays silent on dark load and media change, announcing only clicks."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")

    client = _make_client(clients_enabled=True)
    js_response = client.get("/static/js/theme.js")
    assert js_response.status_code == 200

    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const source = process.argv[1];

function runThemeScenario({ savedTheme = null, prefersDark = false }) {
  const storage = new Map();
  if (savedTheme !== null) storage.set("mde-theme", savedTheme);

  const root = { dataset: { theme: "" } };
  const labelSpan = { textContent: "Dark" };
  const buttonListeners = new Map();
  const button = {
    attrs: new Map(),
    lastElementChild: labelSpan,
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; },
    setAttribute(k, v) { this.attrs.set(k, String(v)); },
    addEventListener(type, fn) {
      if (!buttonListeners.has(type)) buttonListeners.set(type, []);
      buttonListeners.get(type).push(fn);
    },
    click() {
      for (const fn of buttonListeners.get("click") || []) fn();
    },
  };
  const status = { textContent: "" };

  const mediaListeners = [];
  const mediaQuery = {
    matches: prefersDark,
    addEventListener(type, fn) {
      if (type === "change") mediaListeners.push(fn);
    },
    triggerChange(nextMatches) {
      this.matches = nextMatches;
      const event = { matches: nextMatches, media: "(prefers-color-scheme: dark)" };
      for (const fn of mediaListeners) fn(event);
    },
  };

  const docListeners = new Map();
  let domLoaded = false;

  vm.runInNewContext(source, {
    window: {
      matchMedia: () => mediaQuery,
    },
    localStorage: {
      getItem: (k) => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v)),
    },
    document: {
      documentElement: root,
      getElementById: (id) => {
        if (!domLoaded) return null;
        if (id === "theme-toggle") return button;
        if (id === "theme-status") return status;
        return null;
      },
      addEventListener: (type, fn) => {
        if (!docListeners.has(type)) docListeners.set(type, []);
        docListeners.get(type).push(fn);
      },
    },
  });

  // Pre-paint call runs before DOMContentLoaded and must leave status empty.
  assert.equal(status.textContent, "");

  domLoaded = true;
  for (const fn of docListeners.get("DOMContentLoaded") || []) fn();

  return { root, labelSpan, button, status, mediaQuery, storage };
}

// 1. Dark-mode page load via localStorage stays silent in #theme-status.
const darkSaved = runThemeScenario({ savedTheme: "dark", prefersDark: false });
assert.equal(darkSaved.root.dataset.theme, "dark");
assert.equal(darkSaved.labelSpan.textContent, "Light");
assert.equal(darkSaved.button.getAttribute("aria-label"), "Switch to light theme");
assert.equal(darkSaved.status.textContent, "");

// 2. Dark-mode page load via prefers-color-scheme stays silent, and media changes stay silent.
const systemDark = runThemeScenario({ savedTheme: null, prefersDark: true });
assert.equal(systemDark.root.dataset.theme, "dark");
assert.equal(systemDark.labelSpan.textContent, "Light");
assert.equal(systemDark.status.textContent, "");

systemDark.mediaQuery.triggerChange(false);
assert.equal(systemDark.root.dataset.theme, "light");
assert.equal(systemDark.labelSpan.textContent, "Dark");
assert.equal(systemDark.button.getAttribute("aria-label"), "Switch to dark theme");
assert.equal(systemDark.status.textContent, "");

// 3. Clicking the toggle announces the newly active theme and persists preference.
systemDark.button.click();
assert.equal(systemDark.root.dataset.theme, "dark");
assert.equal(systemDark.labelSpan.textContent, "Light");
assert.equal(systemDark.button.getAttribute("aria-label"), "Switch to light theme");
assert.equal(systemDark.status.textContent, "Dark theme enabled");
assert.equal(systemDark.storage.get("mde-theme"), "dark");

systemDark.button.click();
assert.equal(systemDark.root.dataset.theme, "light");
assert.equal(systemDark.labelSpan.textContent, "Dark");
assert.equal(systemDark.button.getAttribute("aria-label"), "Switch to dark theme");
assert.equal(systemDark.status.textContent, "Light theme enabled");
assert.equal(systemDark.storage.get("mde-theme"), "light");
"""

    result = subprocess.run(
        [node, "-e", script, js_response.text],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
