"""Regression tests for screen-reader status announcements on table filter counts (#1352)."""

from __future__ import annotations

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


class _FilterCountParser(HTMLParser):
    """Collect data-count-for spans and linked scripts from rendered HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.count_spans: list[dict[str, str | None]] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if "data-count-for" in attr_map:
            self.count_spans.append(attr_map)


def _make_client() -> TestClient:
    """Create a TestClient with populated /clients and /cardinality data."""
    settings = Settings(
        meraki=MerakiSettings(
            api_key=SecretStr("test_api_key_at_least_30_characters_long"),
            org_id="123456",
        )
    )
    settings.clients.enabled = True
    with patch.object(
        AsyncMerakiClient,
        "api",
        new_callable=PropertyMock,
        return_value=MagicMock(),
    ):
        exporter = ExporterApp(settings)

    now = datetime(2026, 1, 1, tzinfo=UTC)
    collector = MagicMock()
    collector.is_active = True
    collector.client_store.get_page_snapshot.return_value = ClientPageSnapshot(
        clients=[
            ClientData(
                id="client-1",
                mac="00:00:5e:00:53:01",
                description="Alpha Workstation",
                status="Online",
                networkId="network-1",
                networkName="Network One",
                firstSeen=now,
                lastSeen=now,
            ),
            ClientData(
                id="client-2",
                mac="00:00:5e:00:53:02",
                description="Beta Printer",
                status="Offline",
                networkId="network-1",
                networkName="Network One",
                firstSeen=now,
                lastSeen=now,
            ),
        ],
        total_clients=2,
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
    manager.get_collector_by_class_name.return_value = collector
    exporter.collector_manager = manager

    registry = CollectorRegistry()
    Gauge(
        "meraki_synthetic_device_status",
        "Synthetic device status metric",
        labelnames=["region"],
        registry=registry,
    ).labels(region="east").set(1)
    Gauge(
        "meraki_synthetic_port_errors",
        "Synthetic port errors metric",
        labelnames=["port_role"],
        registry=registry,
    ).labels(port_role="uplink").set(2)

    monitor = CardinalityMonitor(
        registry=registry,
        inventory_ready_callback=lambda: True,
    )
    monitor.mark_first_run_complete()
    exporter.cardinality_monitor = monitor

    return TestClient(exporter.create_app(), raise_server_exceptions=True)


@pytest.mark.parametrize(
    ("path", "expected_targets"),
    [
        ("/clients", ["clients-table"]),
        ("/cardinality", ["metrics-table", "labels-table"]),
        ("/cardinality/all-metrics", ["metrics-table"]),
        ("/cardinality/all-labels", ["labels-table"]),
    ],
)
def test_filter_count_spans_render_with_role_status(
    path: str,
    expected_targets: list[str],
) -> None:
    """AC1: Every data-count-for span renders with role='status' across all four pages."""
    client = _make_client()
    response = client.get(path)
    assert response.status_code == 200

    parser = _FilterCountParser()
    parser.feed(response.text)

    assert "/static/js/ui.js" in parser.scripts
    targets = [span.get("data-count-for") for span in parser.count_spans]
    assert targets == expected_targets

    for span in parser.count_spans:
        assert span.get("role") == "status", (
            f"{path} span for {span.get('data-count-for')} must have role='status'"
        )
        assert "aria-atomic" not in span


def test_ui_js_filter_updates_target_count_only_keeps_focus_and_resets_immediately() -> None:
    """AC2 & AC3: Input updates only its table count ('0 of N shown' included), keeps focus, and resets pagination synchronously."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")

    js_response = _make_client().get("/static/js/ui.js")
    assert js_response.status_code == 200

    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const source = process.argv[1];

class FakeElement {
  constructor({ textContent = "", dataset = {} } = {}) {
    this.textContent = textContent;
    this.dataset = { ...dataset };
    this.hidden = false;
    this.value = "";
    this.listeners = new Map();
    this.focusCalls = 0;
    this.blurCalls = 0;
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type) {
    for (const fn of this.listeners.get(type) || []) fn({ target: this });
  }
  focus() {
    this.focusCalls += 1;
    doc.activeElement = this;
  }
  blur() {
    this.blurCalls += 1;
  }
}

class FakeTable {
  constructor(rows) {
    this.rows = rows;
    this.tBodies = [];
  }
  querySelectorAll(sel) {
    if (sel === "tbody tr") return this.rows;
    if (sel === "tbody tr:not([hidden])") return this.rows.filter((r) => !r.hidden);
    return [];
  }
}

const metricsRows = [
  new FakeElement({ textContent: "meraki_synthetic_device_status gauge region" }),
  new FakeElement({ textContent: "meraki_synthetic_port_errors gauge port_role" }),
];
const labelsRows = [
  new FakeElement({ textContent: "region 1 meraki_synthetic_device_status" }),
  new FakeElement({ textContent: "port_role 1 meraki_synthetic_port_errors" }),
];
const metricsTable = new FakeTable(metricsRows);
const labelsTable = new FakeTable(labelsRows);

const metricsInput = new FakeElement({ dataset: { filterTable: "metrics-table" } });
const labelsInput = new FakeElement({ dataset: { filterTable: "labels-table" } });
const metricsCount = new FakeElement({ textContent: "initial-metrics" });
const labelsCount = new FakeElement({ textContent: "initial-labels" });

let timeoutCalls = 0;
const paginateResets = [];
const windowObj = {
  addEventListener: () => {},
  __paginate: {
    reset: () => {
      paginateResets.push({
        metricsHidden: metricsRows.map((r) => r.hidden),
        labelsHidden: labelsRows.map((r) => r.hidden),
        metricsCount: metricsCount.textContent,
        labelsCount: labelsCount.textContent,
      });
    },
  },
};

const doc = {
  activeElement: metricsInput,
  fonts: { ready: { then: () => {} } },
  addEventListener: () => {},
  querySelector: (sel) => {
    if (sel === "[data-count-for='metrics-table']") return metricsCount;
    if (sel === "[data-count-for='labels-table']") return labelsCount;
    return null;
  },
  querySelectorAll: (sel) => {
    if (sel === "[data-filter-table]") return [metricsInput, labelsInput];
    if (sel === "#metrics-table, table[data-filter-group='metrics-table']") return [metricsTable];
    if (sel === "#labels-table, table[data-filter-group='labels-table']") return [labelsTable];
    return [];
  },
};

vm.runInNewContext(source, {
  Element: FakeElement,
  window: windowObj,
  document: doc,
  setTimeout: () => {
    timeoutCalls += 1;
    return 1;
  },
});

// AC2 & AC3: Filter metrics-table to 1 match synchronously; labels-table untouched, focus kept.
metricsInput.value = "device_status";
metricsInput.dispatch("input");
assert.equal(metricsRows[0].hidden, false);
assert.equal(metricsRows[1].hidden, true);
assert.equal(metricsCount.textContent, "1 of 2 shown");
assert.equal(labelsRows[0].hidden, false);
assert.equal(labelsRows[1].hidden, false);
assert.equal(labelsCount.textContent, "initial-labels");
assert.equal(doc.activeElement, metricsInput);
assert.equal(metricsInput.focusCalls, 0);
assert.equal(metricsInput.blurCalls, 0);
assert.equal(paginateResets.length, 1);
assert.deepEqual(paginateResets[0].metricsHidden, [false, true]);
assert.equal(timeoutCalls, 0);

// AC2: Zero matches announces "0 of N shown" synchronously; focus remains in input.
metricsInput.value = "nonexistent_metric";
metricsInput.dispatch("input");
assert.equal(metricsRows[0].hidden, true);
assert.equal(metricsRows[1].hidden, true);
assert.equal(metricsCount.textContent, "0 of 2 shown");
assert.equal(labelsCount.textContent, "initial-labels");
assert.equal(doc.activeElement, metricsInput);
assert.equal(paginateResets.length, 2);
assert.deepEqual(paginateResets[1].metricsHidden, [true, true]);
assert.equal(timeoutCalls, 0);

// AC2: Clearing restores all metrics rows; filtering labels-table updates only labels count.
metricsInput.value = "";
metricsInput.dispatch("input");
assert.equal(metricsCount.textContent, "2 of 2 shown");
assert.equal(paginateResets.length, 3);

doc.activeElement = labelsInput;
labelsInput.value = "port_role";
labelsInput.dispatch("input");
assert.equal(labelsRows[0].hidden, true);
assert.equal(labelsRows[1].hidden, false);
assert.equal(labelsCount.textContent, "1 of 2 shown");
assert.equal(metricsCount.textContent, "2 of 2 shown");
assert.equal(doc.activeElement, labelsInput);
assert.equal(paginateResets.length, 4);
assert.deepEqual(paginateResets[3].labelsHidden, [true, false]);
assert.equal(timeoutCalls, 0);
"""
    result = subprocess.run(
        [node, "-e", script, js_response.text],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
