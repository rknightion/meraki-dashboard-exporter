"""Regression tests for visible table cell details without hover (#1379)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from unittest.mock import MagicMock, PropertyMock, patch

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

_LONG_DOC = (
    "Synthetic metric documentation exceeding one hundred characters to verify full "
    "visibility without hover clipping across both cardinality tables in the exporter UI."
)


class _TableHtmlParser(HTMLParser):
    """Parse data tables, cell titles/data-values, disabled buttons, and inline assets."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[dict[str, Any]] = []
        self.cell_titles: list[str] = []
        self.disabled_button_titles: list[str] = []
        self.details_count = 0
        self.inline_scripts = 0
        self.inline_styles = 0
        self._current_table: dict[str, Any] | None = None
        self._in_thead = False
        self._in_tbody = False
        self._in_th = False
        self._in_tr = False
        self._in_td = False
        self._th_attrs: dict[str, str | None] = {}
        self._th_parts: list[str] = []
        self._current_row: list[dict[str, Any]] = []
        self._td_attrs: dict[str, str | None] = {}
        self._td_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if tag == "details":
            self.details_count += 1
        elif tag == "script" and not attr_map.get("src"):
            self.inline_scripts += 1
        elif tag == "style":
            self.inline_styles += 1
        elif tag == "button" and "disabled" in attr_map and attr_map.get("title"):
            title = attr_map["title"]
            if title is not None:
                self.disabled_button_titles.append(title)

        if tag == "table" and "data" in classes:
            self._current_table = {
                "id": attr_map.get("id") or "",
                "classes": sorted(classes),
                "headers": [],
                "rows": [],
            }
        elif self._current_table is not None and tag == "thead":
            self._in_thead = True
        elif self._in_thead and tag == "th":
            self._in_th = True
            self._th_attrs = attr_map
            self._th_parts = []
        elif self._current_table is not None and tag == "tbody":
            self._in_tbody = True
        elif self._in_tbody and tag == "tr":
            self._in_tr = True
            self._current_row = []
        elif self._in_tr and tag == "td":
            self._in_td = True
            self._td_attrs = attr_map
            self._td_parts = []
            if "title" in attr_map:
                self.cell_titles.append(attr_map["title"] or "")
        elif self._in_td and "title" in attr_map:
            self.cell_titles.append(attr_map["title"] or "")

    def handle_data(self, data: str) -> None:
        if self._in_th:
            self._th_parts.append(data)
        if self._in_td:
            self._td_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._current_table is None:
            return
        if tag == "th" and self._in_th:
            self._current_table["headers"].append({
                "text": "".join(self._th_parts).strip(),
                "classes": (self._th_attrs.get("class") or "").split(),
                "data_type": self._th_attrs.get("data-type"),
            })
            self._in_th = False
        elif tag == "thead":
            self._in_thead = False
        elif tag == "td" and self._in_td:
            self._current_row.append({
                "text": "".join(self._td_parts).strip(),
                "classes": (self._td_attrs.get("class") or "").split(),
                "data_value": self._td_attrs.get("data-value"),
                "data_sort": self._td_attrs.get("data-sort"),
            })
            self._in_td = False
        elif tag == "tr" and self._in_tr:
            self._current_table["rows"].append(self._current_row)
            self._in_tr = False
        elif tag == "tbody":
            self._in_tbody = False
        elif tag == "table":
            self.tables.append(self._current_table)
            self._current_table = None


def _make_client(
    *,
    clients: list[ClientData] | None = None,
    metrics: list[tuple[str, str, int]] | None = None,
) -> TestClient:
    """Create a TestClient with synthetic client rows and cardinality metrics."""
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
    client_rows = (
        clients
        if clients is not None
        else [
            ClientData(
                id="client-1",
                mac="00:00:5e:00:53:01",
                description="Synthetic long client description for wrap verification",
                hostname="synthetic-host.example.invalid",
                calculatedHostname="synthetic-calc.example.invalid",
                ip="192.0.2.10",
                ip6="2001:db8::10",
                status="Online",
                manufacturer="Synthetic Vendor Corp",
                os="Synthetic OS",
                deviceTypePrediction="Workstation",
                user="synthetic-user",
                recentDeviceName="SW-Synthetic-01",
                usage={"sent": 120.5, "recv": 879.5, "total": 1000.0},
                networkId="network-1",
                networkName="Example Network",
                firstSeen=now,
                lastSeen=now,
            ),
            ClientData(
                id="client-2",
                mac="00:00:5e:00:53:02",
                description="Summed usage client",
                status="Online",
                usage={"sent": 50, "recv": 25},
                networkId="network-1",
                networkName="Example Network",
                firstSeen=now,
                lastSeen=now,
            ),
            ClientData(
                id="client-3",
                mac="00:00:5e:00:53:03",
                description="Zero usage client",
                status="Offline",
                usage={"sent": 0, "recv": 0, "total": 0},
                networkId="network-1",
                networkName="Example Network",
                firstSeen=now,
                lastSeen=now,
            ),
            ClientData(
                id="client-4",
                mac="00:00:5e:00:53:04",
                description="No usage client",
                status="Offline",
                usage=None,
                networkId="network-1",
                networkName="Example Network",
                firstSeen=now,
                lastSeen=now,
            ),
        ]
    )

    collector = MagicMock()
    collector.is_active = True
    collector.client_store.get_page_snapshot.return_value = ClientPageSnapshot(
        clients=client_rows,
        total_clients=len(client_rows),
        online_clients=sum(1 for c in client_rows if c.status == "Online"),
        network_count=1,
        page=1,
        total_pages=1,
    )
    collector.dns_resolver.get_cache_stats.return_value = {
        "total_entries": 1,
        "valid_entries": 1,
        "expired_entries": 0,
        "tracked_clients": 1,
        "cache_ttl_seconds": 300,
    }
    manager = MagicMock()
    manager.get_collector_by_class_name.return_value = collector
    exporter.collector_manager = manager

    registry = CollectorRegistry()
    metric_specs = (
        metrics
        if metrics is not None
        else [
            ("meraki_synthetic_long_doc_metric", _LONG_DOC, 3),
        ]
    )
    for name, doc, count in metric_specs:
        gauge = Gauge(name, doc, labelnames=["site"], registry=registry)
        for idx in range(count):
            gauge.labels(site=f"site-{idx}").set(idx + 1)

    monitor = CardinalityMonitor(
        registry=registry,
        inventory_ready_callback=lambda: True,
    )
    monitor.mark_first_run_complete()
    exporter.cardinality_monitor = monitor
    return TestClient(exporter.create_app(), raise_server_exceptions=True)


def _ui_js_harness() -> str:
    """Return a Node vm DOM harness for sorting, filtering, and pagination in ui.js."""
    return r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");

function runUiJs(source, tablesData, { filterGroup = null, filterTableId = null, withPagination = false } = {}) {
  class FakeTextNode {
    constructor(text) {
      this.nodeType = 3;
      this._text = String(text);
      this.parentNode = null;
    }
    get textContent() { return this._text; }
    set textContent(v) { this._text = String(v); }
  }

  class FakeElement {
    constructor({ tagName = "DIV", id = null, text = "", classes = [], attrs = {}, dataset = {} } = {}) {
      this.nodeType = 1;
      this.tagName = tagName.toUpperCase();
      this.id = id;
      this.classes = new Set(classes);
      this.attrs = new Map(Object.entries(attrs));
      this.dataset = { ...dataset };
      this.children = [];
      this.parentNode = null;
      this.listeners = new Map();
      this.hidden = false;
      this.value = "";
      this.style = { display: "" };
      this.cellIndex = 0;
      if (text !== "") {
        this.appendChild(new FakeTextNode(text));
      }
    }
    get firstChild() { return this.children[0] || null; }
    get textContent() { return this.children.map((c) => c.textContent).join(""); }
    set textContent(val) {
      this.children = [];
      if (val !== "") this.appendChild(new FakeTextNode(String(val)));
    }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
    setAttribute(k, v) { this.attrs.set(k, String(v)); }
    removeAttribute(k) { this.attrs.delete(k); }
    appendChild(child) {
      if (child.parentNode) {
        const idx = child.parentNode.children.indexOf(child);
        if (idx !== -1) child.parentNode.children.splice(idx, 1);
      }
      child.parentNode = this;
      this.children.push(child);
      return child;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    querySelectorAll(sel) {
      if (sel === "button") {
        return this.children.filter((c) => c.nodeType === 1 && c.tagName === "BUTTON");
      }
      return [];
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }
    dispatch(type, extra = {}) {
      const event = { target: this, preventDefault: () => {}, ...extra };
      for (const fn of this.listeners.get(type) || []) fn(event);
    }
    click() { this.dispatch("click"); }
  }

  const tables = tablesData.map((tbl) => {
    const tbody = new FakeElement({ tagName: "TBODY" });
    tbody.rows = tbl.rows.map((cells) => {
      const row = new FakeElement({ tagName: "TR" });
      row.cells = cells.map((cell) => {
        const dataset = {};
        if (cell.data_value !== null && cell.data_value !== undefined) {
          dataset.value = String(cell.data_value);
        }
        if (cell.data_sort !== null && cell.data_sort !== undefined) {
          dataset.sort = String(cell.data_sort);
        }
        const td = new FakeElement({ tagName: "TD", text: cell.text, dataset });
        row.appendChild(td);
        return td;
      });
      row.parentNode = tbody;
      return row;
    });
    tbody.children = tbody.rows;
    tbody.appendChild = function (row) {
      const idx = this.rows.indexOf(row);
      if (idx !== -1) this.rows.splice(idx, 1);
      this.rows.push(row);
      row.parentNode = this;
      return row;
    };

    const headers = tbl.headers.map((hdr, idx) => {
      const th = new FakeElement({
        tagName: "TH",
        text: hdr.text,
        classes: hdr.classes || [],
        dataset: hdr.data_type ? { type: hdr.data_type } : {},
      });
      th.cellIndex = idx;
      return th;
    });

    const table = new FakeElement({
      tagName: "TABLE",
      id: tbl.id || null,
      classes: tbl.classes || ["data"],
    });
    table.tBodies = [tbody];
    table.headers = headers;
    table.querySelectorAll = (sel) => {
      if (sel === "th.sortable") return headers.filter((h) => h.classes.has("sortable"));
      if (sel === "th") return headers;
      if (sel === "tbody tr") return tbody.rows;
      if (sel === "tbody tr:not([hidden])") return tbody.rows.filter((r) => !r.hidden);
      return [];
    };
    return table;
  });

  const filterKey = filterGroup || filterTableId;
  const filterInput = filterKey
    ? new FakeElement({ tagName: "INPUT", dataset: { filterTable: filterKey } })
    : null;
  const countSpan = new FakeElement({ tagName: "SPAN" });
  const emptySection = new FakeElement({ tagName: "SECTION" });
  emptySection.hidden = true;
  const sections = tables.map((table) => {
    const sec = new FakeElement({ tagName: "SECTION" });
    sec.querySelector = (sel) =>
      sel === "tbody tr:not([hidden])"
        ? table.tBodies[0].rows.find((r) => !r.hidden) || null
        : null;
    return sec;
  });

  const prev = new FakeElement({ tagName: "BUTTON", id: "prev-page" });
  const next = new FakeElement({ tagName: "BUTTON", id: "next-page" });
  const info = new FakeElement({ tagName: "SPAN", text: "Page 1 of 1" });
  const pager = new FakeElement({ tagName: "DIV", id: "pagination" });
  pager.querySelector = (sel) => (sel === ".page-info" ? info : null);

  const metricsTable = tables.find((t) => t.id === "metrics-table") || tables[0] || null;
  const byId = withPagination && metricsTable
    ? new Map([
        ["metrics-table", metricsTable],
        ["pagination", pager],
        ["prev-page", prev],
        ["next-page", next],
      ])
    : new Map();

  const windowObj = { addEventListener: () => {} };
  const doc = {
    fonts: { ready: { then: () => {} } },
    addEventListener: () => {},
    createElement: (tag) => new FakeElement({ tagName: tag }),
    getElementById: (id) => byId.get(id) || null,
    querySelector: (sel) => {
      if (filterKey && sel === `[data-count-for='${filterKey}']`) return countSpan;
      if (filterKey && sel === `[data-empty-for='${filterKey}']`) return emptySection;
      if (withPagination && sel === "#pagination .page-info") return info;
      return null;
    },
    querySelectorAll: (sel) => {
      if (sel === "table.data") return tables;
      if (sel === "[data-filter-table]") return filterInput ? [filterInput] : [];
      if (filterKey && sel === `#${filterKey}, table[data-filter-group='${filterKey}']`) return tables;
      if (filterKey && sel === `[data-section-of='${filterKey}']`) return sections;
      if (withPagination && sel === "#pagination .page-info") return [info];
      return [];
    },
  };

  vm.runInNewContext(source, { Element: FakeElement, window: windowObj, document: doc });
  return { tables, filterInput, countSpan, emptySection, sections, prev, next, info };
}
"""


def test_clients_usage_shows_sent_and_received_without_hover_or_cell_titles() -> None:
    """AC1 & AC3: Clients table shows Sent/Received KB visibly, has no td title or <details>, keeps button title."""
    client = _make_client()
    page = client.get("/clients")
    assert page.status_code == 200

    parser = _TableHtmlParser()
    parser.feed(page.text)

    assert parser.details_count == 0
    assert parser.inline_scripts == 0
    assert parser.inline_styles == 0
    assert parser.cell_titles == [], f"Data cells must not use title tooltips: {parser.cell_titles}"
    assert len(parser.disabled_button_titles) == 1
    assert "API-only" in parser.disabled_button_titles[0]

    assert len(parser.tables) == 1
    rows_by_desc = {row[0]["text"]: row for row in parser.tables[0]["rows"]}
    assert len(rows_by_desc) == 4

    usage_idx = next(
        idx for idx, hdr in enumerate(parser.tables[0]["headers"]) if "Usage" in hdr["text"]
    )

    # Row with explicit total + sent + recv
    explicit_row = rows_by_desc["Synthetic long client description for wrap verification"]
    assert "1000.0 KB" in explicit_row[usage_idx]["text"]
    assert "Sent: 120.5 KB" in explicit_row[usage_idx]["text"]
    assert "Received: 879.5 KB" in explicit_row[usage_idx]["text"]
    assert explicit_row[usage_idx]["data_value"] == "1000.0"

    # Row with missing total falls back to sent + recv
    summed_row = rows_by_desc["Summed usage client"]
    assert "75.0 KB" in summed_row[usage_idx]["text"]
    assert "Sent: 50.0 KB" in summed_row[usage_idx]["text"]
    assert "Received: 25.0 KB" in summed_row[usage_idx]["text"]
    assert summed_row[usage_idx]["data_value"] == "75.0"

    # Row with zero usage still shows 0 KB and Sent/Received
    zero_row = rows_by_desc["Zero usage client"]
    assert "0.0 KB" in zero_row[usage_idx]["text"]
    assert "Sent: 0.0 KB" in zero_row[usage_idx]["text"]
    assert "Received: 0.0 KB" in zero_row[usage_idx]["text"]
    assert zero_row[usage_idx]["data_value"] == "0.0"

    # Row with no usage renders '-' without Sent/Received breakdown
    empty_row = rows_by_desc["No usage client"]
    assert empty_row[usage_idx]["text"] == "-"
    assert empty_row[usage_idx]["data_value"] == "0"


def test_cardinality_pages_render_full_documentation_without_cell_titles() -> None:
    """AC2 & AC3: Metric documentation >100 chars is shown in full without title tooltips."""
    assert len(_LONG_DOC) > 100
    client = _make_client()

    for path in ("/cardinality", "/cardinality/all-metrics"):
        page = client.get(path)
        assert page.status_code == 200

        parser = _TableHtmlParser()
        parser.feed(page.text)

        assert parser.details_count == 0, f"{path} must not use <details>"
        assert parser.inline_scripts == 0, f"{path} must have no inline <script>"
        assert parser.inline_styles == 0, f"{path} must have no inline <style>"
        assert parser.cell_titles == [], f"{path} data cells must not have title attributes"

        metrics_table = next(t for t in parser.tables if t["id"] == "metrics-table")
        doc_idx = next(
            idx
            for idx, hdr in enumerate(metrics_table["headers"])
            if hdr["text"] == "Documentation"
        )
        doc_cell = metrics_table["rows"][0][doc_idx]
        assert doc_cell["text"] == _LONG_DOC
        assert not doc_cell["text"].endswith("...")


def test_app_css_wraps_trunc_cells_and_widens_documentation_cells() -> None:
    """AC3: .trunc wraps with overflow-wrap: anywhere and documentation cells get a wider max-width."""
    css = _make_client().get("/static/css/app.css")
    assert css.status_code == 200

    trunc_match = re.search(r"^\.trunc\s*\{([^}]*)\}", css.text, re.MULTILINE)
    assert trunc_match is not None
    trunc_body = trunc_match.group(1)
    assert "white-space: normal" in trunc_body
    assert "overflow-wrap: anywhere" in trunc_body
    assert "overflow: hidden" not in trunc_body
    assert "text-overflow: ellipsis" not in trunc_body
    assert "white-space: nowrap" not in trunc_body

    doc_match = re.search(r"\.note\.trunc\s*\{([^}]*)\}", css.text)
    assert doc_match is not None
    width_match = re.search(r"max-width:\s*(\d+)px", doc_match.group(1))
    assert width_match is not None
    assert int(width_match.group(1)) >= 400


def test_clients_usage_sorts_by_total_and_filtering_works_via_ui_js() -> None:
    """AC4: Usage column sorts numerically by total data-value, and client filtering works."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    now = datetime(2026, 1, 1, tzinfo=UTC)
    # Totals (1000, 200, 2500, 0) intentionally differ from sent order (900, 10, 50, 0).
    clients = [
        ClientData(
            id="c-alpha",
            mac="00:00:5e:00:53:11",
            description="Alpha",
            status="Online",
            usage={"sent": 900, "recv": 100, "total": 1000},
            networkId="net-1",
            networkName="Net One",
            firstSeen=now,
            lastSeen=now,
        ),
        ClientData(
            id="c-beta",
            mac="00:00:5e:00:53:12",
            description="Beta",
            status="Online",
            usage={"sent": 10, "recv": 190, "total": 200},
            networkId="net-1",
            networkName="Net One",
            firstSeen=now,
            lastSeen=now,
        ),
        ClientData(
            id="c-gamma",
            mac="00:00:5e:00:53:13",
            description="Gamma",
            status="Online",
            usage={"sent": 50, "recv": 2450, "total": 2500},
            networkId="net-1",
            networkName="Net One",
            firstSeen=now,
            lastSeen=now,
        ),
        ClientData(
            id="c-delta",
            mac="00:00:5e:00:53:14",
            description="Delta",
            status="Offline",
            usage=None,
            networkId="net-1",
            networkName="Net One",
            firstSeen=now,
            lastSeen=now,
        ),
    ]

    app_client = _make_client(clients=clients)
    page = app_client.get("/clients")
    assert page.status_code == 200
    js_response = app_client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    parser = _TableHtmlParser()
    parser.feed(page.text)

    script = (
        _ui_js_harness()
        + r"""
const source = process.argv[1];
const tablesData = JSON.parse(process.argv[2]);
const { tables, filterInput, countSpan, emptySection } = runUiJs(source, tablesData, {
  filterGroup: "clients-table",
});

const table = tables[0];
const tbody = table.tBodies[0];
const usageIdx = table.headers.findIndex((h) => h.textContent.includes("Usage"));
assert.notEqual(usageIdx, -1);
const usageBtn = table.headers[usageIdx].querySelector("button");
assert.ok(usageBtn, "Usage header must have a sort button");

const names = () => tbody.rows.map((r) => r.cells[0].textContent);
assert.deepEqual(names(), ["Alpha", "Beta", "Delta", "Gamma"]);

usageBtn.click(); // ascending by data-value total: 0, 200, 1000, 2500
assert.deepEqual(names(), ["Delta", "Beta", "Alpha", "Gamma"]);

usageBtn.click(); // descending by data-value total: 2500, 1000, 200, 0
assert.deepEqual(names(), ["Gamma", "Alpha", "Beta", "Delta"]);

usageBtn.click(); // restored
assert.deepEqual(names(), ["Alpha", "Beta", "Delta", "Gamma"]);

// Filtering matches visible Sent/Received breakdown text too.
filterInput.value = "2450";
filterInput.dispatch("input");
assert.equal(countSpan.textContent, "1 of 4 shown");
assert.equal(emptySection.hidden, true);
assert.deepEqual(
  tbody.rows.filter((r) => !r.hidden).map((r) => r.cells[0].textContent),
  ["Gamma"]
);

filterInput.value = "";
filterInput.dispatch("input");
assert.equal(countSpan.textContent, "4 of 4 shown");
"""
    )

    result = subprocess.run(
        [node, "-e", script, js_response.text, json.dumps(parser.tables)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_all_metrics_filtering_and_pagination_preserve_behavior_with_long_docs() -> None:
    """AC4: All-metrics filtering and pagination work as before with full >100-char documentation."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    metrics = [
        (
            f"meraki_synthetic_doc_{idx:03d}",
            (
                f"{_LONG_DOC} Metric index {idx:03d} needle-long-doc-token."
                if idx == 54
                else f"{_LONG_DOC} Metric index {idx:03d}."
            ),
            (idx % 3) + 1,
        )
        for idx in range(55)
    ]

    app_client = _make_client(metrics=metrics)
    page = app_client.get("/cardinality/all-metrics")
    assert page.status_code == 200
    js_response = app_client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    parser = _TableHtmlParser()
    parser.feed(page.text)
    metrics_table = next(t for t in parser.tables if t["id"] == "metrics-table")
    assert len(metrics_table["rows"]) == 55

    script = (
        _ui_js_harness()
        + r"""
const source = process.argv[1];
const tableData = JSON.parse(process.argv[2]);
const { tables, filterInput, countSpan, next, info } = runUiJs(source, [tableData], {
  filterTableId: "metrics-table",
  withPagination: true,
});

const tbody = tables[0].tBodies[0];
const visibleRows = () => tbody.rows.filter((r) => !r.hidden && r.style.display === "");

assert.equal(info.textContent, "Page 1 of 2");
assert.equal(visibleRows().length, 50);

next.click();
assert.equal(info.textContent, "Page 2 of 2");
assert.equal(visibleRows().length, 5);

// Filtering against the full >100-char documentation resets back to page 1.
filterInput.value = "needle-long-doc-token";
filterInput.dispatch("input");
assert.equal(countSpan.textContent, "1 of 55 shown");
assert.equal(info.textContent, "Page 1 of 1");
assert.equal(visibleRows().length, 1);
assert.equal(visibleRows()[0].cells[0].textContent, "meraki_synthetic_doc_054");

filterInput.value = "";
filterInput.dispatch("input");
assert.equal(countSpan.textContent, "55 of 55 shown");
assert.equal(info.textContent, "Page 1 of 2");
assert.equal(visibleRows().length, 50);
"""
    )

    result = subprocess.run(
        [node, "-e", script, js_response.text, json.dumps(metrics_table)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
