"""Regression coverage for disabled clients links and single-page client filter (#1356)."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime
from html.parser import HTMLParser
from unittest.mock import MagicMock, PropertyMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from meraki_dashboard_exporter.api.client import AsyncMerakiClient
from meraki_dashboard_exporter.app import ExporterApp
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


class _PageParser(HTMLParser):
    """Parse links, table rows, search inputs, and empty-filter regions from HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []
        self.rows: list[list[str]] = []
        self.filter_inputs: list[dict[str, str | None]] = []
        self.empty_elements: list[dict[str, object]] = []
        self._in_tr = False
        self._in_cell = False
        self._row_cells: list[str] = []
        self._cell_parts: list[str] = []
        self._empty_depth = 0
        self._current_empty: dict[str, object] | None = None
        self._empty_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "a" and "href" in attr_map and attr_map["href"] is not None:
            self.links.append(attr_map["href"])
        if tag == "input" and attr_map.get("data-filter-table") == "clients-table":
            self.filter_inputs.append(attr_map)
        if tag == "tr":
            self._in_tr = True
            self._row_cells = []
        elif tag in {"td", "th"} and self._in_tr:
            self._in_cell = True
            self._cell_parts = []
        if self._empty_depth > 0:
            self._empty_depth += 1
            if "role" in attr_map:
                assert self._current_empty is not None
                nested_roles = self._current_empty["nested_roles"]
                assert isinstance(nested_roles, list)
                nested_roles.append(attr_map["role"])
            if "aria-live" in attr_map:
                assert self._current_empty is not None
                nested_aria_live = self._current_empty["nested_aria_live"]
                assert isinstance(nested_aria_live, list)
                nested_aria_live.append(attr_map["aria-live"])
        elif attr_map.get("data-empty-for") == "clients-table":
            self._empty_depth = 1
            self._empty_text = []
            self._current_empty = {
                "tag": tag,
                "hidden": "hidden" in attr_map,
                "role": attr_map.get("role"),
                "aria_live": attr_map.get("aria-live"),
                "nested_roles": [],
                "nested_aria_live": [],
            }

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_parts.append(data)
        if self._empty_depth > 0:
            self._empty_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._in_cell:
            self._row_cells.append(" ".join("".join(self._cell_parts).split()))
            self._in_cell = False
        elif tag == "tr" and self._in_tr:
            self.rows.append(self._row_cells)
            self._in_tr = False
        if self._empty_depth > 0 and tag not in {"link", "meta", "input", "img", "br", "hr"}:
            self._empty_depth -= 1
            if self._empty_depth == 0 and self._current_empty is not None:
                self._current_empty["text"] = " ".join("".join(self._empty_text).split())
                self.empty_elements.append(self._current_empty)
                self._current_empty = None


def _build_client(*, clients_enabled: bool, total_pages: int = 1, page: int = 1) -> TestClient:
    settings = Settings(
        meraki=MerakiSettings(
            api_key=SecretStr("test_api_key_at_least_30_characters_long"),
            org_id="123456",
        )
    )
    settings.clients.enabled = clients_enabled
    with patch.object(
        AsyncMerakiClient,
        "api",
        new_callable=PropertyMock,
        return_value=MagicMock(),
    ):
        exporter = ExporterApp(settings)

    now = datetime(2026, 1, 1, tzinfo=UTC)
    clients = [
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
            networkId="network-2",
            networkName="Network Two",
            firstSeen=now,
            lastSeen=now,
        ),
    ]

    collector = MagicMock()
    collector.is_active = True
    collector.client_store.get_page_snapshot.return_value = ClientPageSnapshot(
        clients=clients,
        total_clients=len(clients) * total_pages,
        online_clients=total_pages,
        network_count=2,
        page=page,
        total_pages=total_pages,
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
    manager.get_collector_by_class_name.return_value = collector
    exporter.collector_manager = manager

    snapshot = StatusSnapshot(
        timestamp="2026-01-01T00:00:00Z",
        system=SystemStatus(
            version="1.0.0",
            uptime="1m",
            readiness={"ready": True, "collectors": {}},
            org_health=[],
        ),
        collectors=[
            CollectorStatus(
                name="DeviceCollector",
                cadence_seconds=60.0,
                total_runs=1,
                total_successes=1,
                total_failures=0,
                success_rate=100.0,
                failure_streak=0,
                last_success_time=1000.0,
                last_success_ago="10s ago",
                is_running=False,
                staleness="ok",
            )
        ],
        api_health=ApiHealthStatus(total_calls=1, throttle_events=0, per_org_rate_limits=[]),
        data_freshness=DataFreshnessStatus(
            total_tracked_metrics=0, by_collector={}, ttl_multiplier=2.0
        ),
    )
    exporter.status_service.get_network_filter_status = MagicMock(return_value=None)
    exporter.status_service.get_snapshot = MagicMock(return_value=snapshot)

    return TestClient(exporter.create_app(), raise_server_exceptions=True)


def test_disabled_clients_hides_links_shows_status_and_keeps_404() -> None:
    """AC1 & AC2: disabled clients removes all /clients links, notes setting, and keeps 404."""
    client = _build_client(clients_enabled=False)

    for path, expected_status in (
        ("/", 200),
        ("/status", 200),
        ("/cardinality", 200),
        ("/cardinality/all-metrics", 200),
        ("/cardinality/all-labels", 200),
        ("/clients", 404),
    ):
        response = client.get(path)
        assert response.status_code == expected_status
        parser = _PageParser()
        parser.feed(response.text)
        assert "/clients" not in parser.links, f"{path} unexpectedly linked to /clients"

        if path == "/":
            clients_rows = [row for row in parser.rows if row and row[0] == "/clients"]
            assert len(clients_rows) == 1
            row_text = " ".join(clients_rows[0])
            assert "Disabled" in row_text
            assert "MERAKI_EXPORTER_CLIENTS__ENABLED=true" in row_text
        if path == "/clients":
            assert "Client data collection is disabled" in response.text
            assert "MERAKI_EXPORTER_CLIENTS__ENABLED=true" in response.text


def test_enabled_clients_shows_both_links_and_serves_page() -> None:
    """AC2: enabled clients renders both nav and overview /clients links and serves /clients."""
    client = _build_client(clients_enabled=True)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    index_parser = _PageParser()
    index_parser.feed(index_resp.text)
    assert index_parser.links.count("/clients") == 2

    for path in ("/status", "/cardinality", "/clients"):
        resp = client.get(path)
        assert resp.status_code == 200
        parser = _PageParser()
        parser.feed(resp.text)
        assert "/clients" in parser.links


@pytest.mark.parametrize(
    ("total_pages", "page", "expects_other_pages"),
    [
        (1, 1, False),
        (3, 2, True),
    ],
)
def test_clients_filter_labels_and_empty_state_markup(
    total_pages: int,
    page: int,
    expects_other_pages: bool,
) -> None:
    """AC3 & AC4: filter copy states current page only and empty state adapts to total_pages."""
    resp = _build_client(clients_enabled=True, total_pages=total_pages, page=page).get(
        f"/clients?page={page}"
    )
    assert resp.status_code == 200
    parser = _PageParser()
    parser.feed(resp.text)

    assert len(parser.filter_inputs) == 1
    filter_input = parser.filter_inputs[0]
    placeholder = (filter_input.get("placeholder") or "").lower()
    aria_label = (filter_input.get("aria-label") or "").lower()
    assert "this page" in placeholder
    assert "this page" in aria_label

    assert len(parser.empty_elements) == 1
    empty_el = parser.empty_elements[0]
    assert empty_el["hidden"] is True
    assert empty_el["role"] is None
    assert empty_el["aria_live"] is None
    assert empty_el["nested_roles"] == []
    assert empty_el["nested_aria_live"] == []
    empty_text = str(empty_el["text"]).lower()
    assert "this page" in empty_text
    assert ("other pages" in empty_text) is expects_other_pages


def test_ui_js_filter_toggles_empty_message_and_restores_rows() -> None:
    """AC4: ui.js hides sections and shows empty state on 0 matches, then restores on clear."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")

    client = _build_client(clients_enabled=True, total_pages=3, page=1)
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const source = process.argv[1];
const rowsText = JSON.parse(process.argv[2]);

class FakeRow {
  constructor(text) {
    this.textContent = text;
    this.hidden = false;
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

class FakeSection {
  constructor(table) {
    this.table = table;
    this.hidden = false;
  }
  querySelector(sel) {
    if (sel === "tbody tr:not([hidden])") {
      return this.table.rows.find((r) => !r.hidden) || null;
    }
    return null;
  }
}

const rows1 = [new FakeRow(rowsText[0])];
const rows2 = [new FakeRow(rowsText[1])];
const table1 = new FakeTable(rows1);
const table2 = new FakeTable(rows2);
const section1 = new FakeSection(table1);
const section2 = new FakeSection(table2);
const countNode = { textContent: "" };
const emptyNode = { hidden: true };

const inputListeners = new Map();
const filterInput = {
  value: "",
  dataset: { filterTable: "clients-table" },
  addEventListener: (type, fn) => inputListeners.set(type, fn),
};

vm.runInNewContext(source, {
  Element: class {},
  window: { addEventListener: () => {} },
  document: {
    fonts: { ready: { then: () => {} } },
    addEventListener: () => {},
    querySelector: (sel) => {
      if (sel === "[data-count-for='clients-table']") return countNode;
      if (sel === "[data-empty-for='clients-table']") return emptyNode;
      return null;
    },
    querySelectorAll: (sel) => {
      if (sel === "[data-filter-table]") return [filterInput];
      if (sel === "#clients-table, table[data-filter-group='clients-table']") {
        return [table1, table2];
      }
      if (sel === "[data-section-of='clients-table']") return [section1, section2];
      return [];
    },
  },
});

const onInput = inputListeners.get("input");
assert.equal(typeof onInput, "function");

// Partial match keeps empty state hidden and hides only unmatched section/row.
filterInput.value = "alpha";
onInput();
assert.equal(rows1[0].hidden, false);
assert.equal(rows2[0].hidden, true);
assert.equal(section1.hidden, false);
assert.equal(section2.hidden, true);
assert.equal(emptyNode.hidden, true);
assert.equal(countNode.textContent, "1 of 2 shown");

// Non-matching query hides all rows/sections and shows empty state.
filterInput.value = "no-such-client";
onInput();
assert.equal(rows1[0].hidden, true);
assert.equal(rows2[0].hidden, true);
assert.equal(section1.hidden, true);
assert.equal(section2.hidden, true);
assert.equal(emptyNode.hidden, false);
assert.equal(countNode.textContent, "0 of 2 shown");

// Clearing filter restores all rows and sections and hides empty state.
filterInput.value = "";
onInput();
assert.equal(rows1[0].hidden, false);
assert.equal(rows2[0].hidden, false);
assert.equal(section1.hidden, false);
assert.equal(section2.hidden, false);
assert.equal(emptyNode.hidden, true);
assert.equal(countNode.textContent, "2 of 2 shown");
"""
    result = subprocess.run(
        [
            node,
            "-e",
            script,
            js_response.text,
            json.dumps(["Alpha Workstation 00:00:5e:00:53:01", "Beta Printer 00:00:5e:00:53:02"]),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
