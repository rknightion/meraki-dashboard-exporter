"""Regression tests for sortable table header button semantics and sort-clear pagination (#1349)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import TypedDict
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


class _ParsedHeader(TypedDict):
    text: str
    classes: list[str]
    data_type: str | None
    tabindex: str | None
    role: str | None
    has_button_in_html: bool


class _ParsedTable(TypedDict):
    id: str
    classes: list[str]
    headers: list[_ParsedHeader]
    rows: list[list[str]]


class _TableDataParser(HTMLParser):
    """Collect data tables, their headers, and rows from rendered HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[_ParsedTable] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self._current_table: _ParsedTable | None = None
        self._in_thead = False
        self._in_tbody = False
        self._in_th = False
        self._in_tr = False
        self._in_td = False
        self._th_attrs: dict[str, str | None] = {}
        self._th_parts: list[str] = []
        self._th_has_button = False
        self._current_row: list[str] = []
        self._td_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            href = attr_map["href"]
            if href is not None:
                self.stylesheets.append(href)
        elif tag == "script" and attr_map.get("src"):
            src = attr_map["src"]
            if src is not None:
                self.scripts.append(src)
        elif tag == "table" and "data" in classes:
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
            self._th_has_button = False
        elif self._in_th and tag == "button":
            self._th_has_button = True
        elif self._current_table is not None and tag == "tbody":
            self._in_tbody = True
        elif self._in_tbody and tag == "tr":
            self._in_tr = True
            self._current_row = []
        elif self._in_tr and tag == "td":
            self._in_td = True
            self._td_parts = []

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
                "tabindex": self._th_attrs.get("tabindex"),
                "role": self._th_attrs.get("role"),
                "has_button_in_html": self._th_has_button,
            })
            self._in_th = False
        elif tag == "thead":
            self._in_thead = False
        elif tag == "td" and self._in_td:
            self._current_row.append("".join(self._td_parts).strip())
            self._in_td = False
        elif tag == "tr" and self._in_tr:
            self._current_table["rows"].append(self._current_row)
            self._in_tr = False
        elif tag == "tbody":
            self._in_tbody = False
        elif tag == "table":
            self.tables.append(self._current_table)
            self._current_table = None


def _make_client(metric_count: int = 5) -> TestClient:
    """Create a TestClient with populated /clients and /cardinality pages."""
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
                description="Beta Device",
                status="Online",
                networkId="network-1",
                networkName="Network One",
                firstSeen=now,
                lastSeen=now,
            ),
            ClientData(
                id="client-2",
                mac="00:00:5e:00:53:02",
                description="Alpha Device",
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
    for idx in range(metric_count):
        gauge = Gauge(
            f"meraki_synthetic_metric_{idx:03d}",
            f"Synthetic metric {idx}",
            labelnames=["site"],
            registry=registry,
        )
        # Non-monotonic cardinalities so original, ascending, and descending orders differ.
        series_count = ((idx * 17) % max(metric_count, 1)) + 1
        for series_idx in range(series_count):
            gauge.labels(site=f"site-{series_idx}").set(series_idx + 1)

    monitor = CardinalityMonitor(
        registry=registry,
        inventory_ready_callback=lambda: True,
    )
    monitor.mark_first_run_complete()
    exporter.cardinality_monitor = monitor

    return TestClient(exporter.create_app(), raise_server_exceptions=True)


def _node_dom_harness() -> str:
    """Return a Node vm DOM harness modeling native <button type='button'> behavior and bubbling."""
    return r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");

function createSortableEnv(source, tablesData, { withPagination = false } = {}) {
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
      this.disabled = false;
      this.cellIndex = 0;
      if (text !== "") {
        this.appendChild(new FakeTextNode(text));
      }
    }
    get firstChild() { return this.children[0] || null; }
    get textContent() {
      return this.children.map((c) => c.textContent).join("");
    }
    set textContent(val) {
      this.children = [];
      if (val !== "") {
        this.appendChild(new FakeTextNode(String(val)));
      }
    }
    get type() {
      if (this.tagName === "BUTTON") {
        return this.attrs.get("type") || "submit";
      }
      return this.attrs.get("type") || "";
    }
    set type(val) {
      this.attrs.set("type", String(val));
    }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
    setAttribute(k, v) { this.attrs.set(k, String(v)); }
    removeAttribute(k) { this.attrs.delete(k); }
    appendChild(child) {
      if (child.parentNode) {
        const oldIdx = child.parentNode.children.indexOf(child);
        if (oldIdx !== -1) child.parentNode.children.splice(oldIdx, 1);
      }
      child.parentNode = this;
      this.children.push(child);
      return child;
    }
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    }
    querySelectorAll(sel) {
      if (sel === "button" || sel === ":scope > button") {
        return this.children.filter((c) => c.nodeType === 1 && c.tagName === "BUTTON");
      }
      return [];
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }
    dispatchEvent(type, extra = {}) {
      let defaultPrevented = false;
      let stopped = false;
      const event = {
        type,
        target: this,
        currentTarget: this,
        preventDefault: () => { defaultPrevented = true; },
        stopPropagation: () => { stopped = true; },
        ...extra,
      };
      let node = this;
      while (node && !stopped) {
        event.currentTarget = node;
        for (const fn of (node.listeners && node.listeners.get(type)) || []) {
          fn(event);
        }
        node = node.parentNode;
      }
      return { defaultPrevented };
    }
    click() {
      if (this.disabled) return;
      this.dispatchEvent("click");
    }
    pressKey(key) {
      const kd = this.dispatchEvent("keydown", { key });
      // Native <button type="button"> activates via click on Enter (keydown) and Space (keyup).
      if (this.tagName === "BUTTON") {
        if (key === "Enter" && !kd.defaultPrevented) {
          this.click();
        } else if (key === " ") {
          const ku = this.dispatchEvent("keyup", { key });
          if (!kd.defaultPrevented && !ku.defaultPrevented) {
            this.click();
          }
        }
      }
    }
  }

  const tables = tablesData.map((tbl) => {
    const tbody = new FakeElement({ tagName: "TBODY" });
    tbody.rows = tbl.rows.map((cellTexts) => {
      const row = new FakeElement({ tagName: "TR", text: cellTexts.join(" ") });
      row.cells = cellTexts.map((txt) => new FakeElement({ tagName: "TD", text: txt }));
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
      const initialAttrs = {};
      if (hdr.tabindex !== null && hdr.tabindex !== undefined) initialAttrs.tabindex = hdr.tabindex;
      if (hdr.role !== null && hdr.role !== undefined) initialAttrs.role = hdr.role;
      const th = new FakeElement({
        tagName: "TH",
        text: hdr.text,
        classes: hdr.classes || [],
        attrs: initialAttrs,
        dataset: hdr.data_type ? { type: hdr.data_type } : {},
      });
      th.cellIndex = idx;
      return th;
    });

    const table = new FakeElement({ tagName: "TABLE", id: tbl.id || null, classes: tbl.classes || ["data"] });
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

  const doc = {
    fonts: { ready: { then: () => {} } },
    addEventListener: () => {},
    createElement: (tag) => new FakeElement({ tagName: tag }),
    getElementById: (id) => byId.get(id) || null,
    querySelector: (sel) => (withPagination && sel === "#pagination .page-info" ? info : null),
    querySelectorAll: (sel) => {
      if (sel === "table.data") return tables;
      if (withPagination && sel === "#pagination .page-info") return [info];
      return [];
    },
  };

  const windowObj = { addEventListener: () => {} };
  vm.runInNewContext(source, {
    Element: FakeElement,
    window: windowObj,
    document: doc,
  });

  return { tables, prev, next, info, windowObj };
}
"""


@pytest.mark.parametrize(
    "path",
    [
        "/clients",
        "/cardinality",
        "/cardinality/all-metrics",
        "/cardinality/all-labels",
    ],
)
def test_sortable_headers_wrap_with_native_button_and_drop_th_tabindex(path: str) -> None:
    """AC1: After load, every th.sortable contains exactly one native button and no th has tabindex."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    client = _make_client(metric_count=5)
    page = client.get(path)
    assert page.status_code == 200
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    parser = _TableDataParser()
    parser.feed(page.text)
    assert len(parser.tables) >= 1, f"{path} must render at least one data table"
    sortable_count = sum(
        1 for tbl in parser.tables for hdr in tbl["headers"] if "sortable" in hdr["classes"]
    )
    assert sortable_count > 0, f"{path} must include sortable headers"
    for tbl in parser.tables:
        for hdr in tbl["headers"]:
            assert hdr["has_button_in_html"] is False, (
                f"{path} must leave buttons out of static HTML so JS-off renders no dead controls"
            )

    script = (
        _node_dom_harness()
        + r"""
const source = process.argv[1];
const tablesData = JSON.parse(process.argv[2]);
const { tables } = createSortableEnv(source, tablesData);

for (const table of tables) {
  for (const th of table.headers) {
    assert.equal(th.getAttribute("tabindex"), null, `th "${th.textContent}" must not have tabindex`);
    assert.equal(th.getAttribute("role"), null, `th "${th.textContent}" must not have redundant role`);
    const buttons = th.querySelectorAll("button");
    if (th.classes.has("sortable")) {
      assert.equal(buttons.length, 1, `sortable th "${th.textContent}" must contain exactly one button`);
      assert.equal(buttons[0].type, "button", `button in "${th.textContent}" must have type="button"`);
      assert.equal(buttons[0].getAttribute("type"), "button");
      assert.ok(buttons[0].textContent.trim().length > 0, "button must retain header label text");
    } else {
      assert.equal(buttons.length, 0, `non-sortable th "${th.textContent}" must not have a button`);
    }
  }
}
"""
    )

    result = subprocess.run(
        [node, "-e", script, js_response.text, json.dumps(parser.tables)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_sortable_header_click_enter_space_cycle_and_aria_sort_on_th_only() -> None:
    """AC2: Click, Enter and Space each cycle ascending/descending/original without double-fire, with aria-sort on th only."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    client = _make_client(metric_count=5)
    page = client.get("/cardinality")
    assert page.status_code == 200
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    parser = _TableDataParser()
    parser.feed(page.text)
    metrics_table = next(t for t in parser.tables if t["id"] == "metrics-table")

    script = (
        _node_dom_harness()
        + r"""
const source = process.argv[1];
const tableData = JSON.parse(process.argv[2]);
const { tables } = createSortableEnv(source, [tableData]);
const table = tables[0];
const tbody = table.tBodies[0];
const originalOrder = tbody.rows.map((r) => r.cells[0].textContent);

// Cardinality column (numeric, index 1) has non-monotonic values across the 5 metrics.
const cardTh = table.headers[1];
const cardBtn = cardTh.querySelector("button");
assert.ok(cardBtn, "Cardinality sortable header must contain a native button");

function assertAriaSortOnThOnly(expected) {
  assert.equal(cardTh.getAttribute("aria-sort"), expected);
  assert.equal(cardBtn.getAttribute("aria-sort"), null, "aria-sort must never be placed on <button>");
}

// 1. Mouse click cycle: ascending -> descending -> original
cardBtn.click();
assertAriaSortOnThOnly("ascending");
cardBtn.click();
assertAriaSortOnThOnly("descending");
cardBtn.click();
assertAriaSortOnThOnly(null);
assert.deepEqual(tbody.rows.map((r) => r.cells[0].textContent), originalOrder);

// 2. Enter key cycle (must advance exactly one step per press, no double-fire)
cardBtn.pressKey("Enter");
assertAriaSortOnThOnly("ascending");
cardBtn.pressKey("Enter");
assertAriaSortOnThOnly("descending");
cardBtn.pressKey("Enter");
assertAriaSortOnThOnly(null);
assert.deepEqual(tbody.rows.map((r) => r.cells[0].textContent), originalOrder);

// 3. Space key cycle (must advance exactly one step per press, no double-fire)
cardBtn.pressKey(" ");
assertAriaSortOnThOnly("ascending");
cardBtn.pressKey(" ");
assertAriaSortOnThOnly("descending");
cardBtn.pressKey(" ");
assertAriaSortOnThOnly(null);
assert.deepEqual(tbody.rows.map((r) => r.cells[0].textContent), originalOrder);
"""
    )

    result = subprocess.run(
        [node, "-e", script, js_response.text, json.dumps(metrics_table)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_all_metrics_sort_clear_resets_pagination_to_page_1() -> None:
    """AC3: On All Metrics with 51+ rows, clearing a sort shows the first 50 rows in original order on page 1."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    client = _make_client(metric_count=55)
    page = client.get("/cardinality/all-metrics")
    assert page.status_code == 200
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    parser = _TableDataParser()
    parser.feed(page.text)
    metrics_table = next(t for t in parser.tables if t["id"] == "metrics-table")
    assert len(metrics_table["rows"]) == 55

    script = (
        _node_dom_harness()
        + r"""
const source = process.argv[1];
const tableData = JSON.parse(process.argv[2]);
const { tables, prev, next, info } = createSortableEnv(source, [tableData], { withPagination: true });
const table = tables[0];
const tbody = table.tBodies[0];
const originalNames = tbody.rows.map((r) => r.cells[0].textContent);

const visibleNames = () =>
  tbody.rows.filter((r) => r.style.display === "").map((r) => r.cells[0].textContent);

assert.equal(info.textContent, "Page 1 of 2");
assert.deepEqual(visibleNames(), originalNames.slice(0, 50));

// Sort by Cardinality (column 1): ascending -> descending, move to page 2, then clear sort.
const cardTh = table.headers[1];
const cardBtn = cardTh.querySelector("button");
assert.ok(cardBtn, "Cardinality header must contain a native button");

cardBtn.click(); // ascending
assert.equal(cardTh.getAttribute("aria-sort"), "ascending");
assert.equal(info.textContent, "Page 1 of 2");
assert.notDeepEqual(visibleNames(), originalNames.slice(0, 50));

cardBtn.click(); // descending
assert.equal(cardTh.getAttribute("aria-sort"), "descending");
assert.equal(info.textContent, "Page 1 of 2");

next.click(); // move to page 2 before clearing sort
assert.equal(info.textContent, "Page 2 of 2");
assert.equal(visibleNames().length, 5);

cardBtn.click(); // clear sort -> back to page 1 with first 50 rows in original order
assert.equal(cardTh.getAttribute("aria-sort"), null);
assert.equal(info.textContent, "Page 1 of 2");
assert.equal(prev.getAttribute("aria-disabled"), "true");
assert.equal(next.getAttribute("aria-disabled"), "false");
assert.deepEqual(visibleNames(), originalNames.slice(0, 50));
"""
    )

    result = subprocess.run(
        [node, "-e", script, js_response.text, json.dumps(metrics_table)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_sortable_header_button_css_focus_ring_and_numeric_alignment() -> None:
    """AC4: CSS moves focus ring to th.sortable > button, stays visible in both themes, and keeps .num right-aligned."""
    client = _make_client(metric_count=5)
    css_resp = client.get("/static/css/app.css")
    assert css_resp.status_code == 200
    tokens_resp = client.get("/static/css/tokens.css")
    assert tokens_resp.status_code == 200

    css = css_resp.text
    tokens = tokens_resp.text

    # Focus ring must target the button inside th.sortable (not th itself).
    assert re.search(r"\.data\s+th:focus-visible\s*\{", css) is None, (
        "app.css must move the focus-visible rule off .data th onto th.sortable > button"
    )
    btn_focus = re.search(
        r"\.data\s+th\.sortable\s*>\s*button:focus-visible\s*\{([^}]*)\}",
        css,
    )
    assert btn_focus is not None, "app.css must style .data th.sortable > button:focus-visible"
    focus_body = btn_focus.group(1)
    assert "outline-offset: -3px" in focus_body
    # Either inherits global :focus-visible or explicitly sets outline using --color-bg-accent.
    if "outline:" in focus_body:
        assert "--color-bg-accent" in focus_body

    # Both light (:root) and dark ([data-theme="dark"]) themes define distinct accent & hover tokens.
    light_block = re.search(r":root\s*\{([^}]*)\}", tokens)
    dark_block = re.search(r'\[data-theme="dark"\]\s*\{([^}]*)\}', tokens)
    assert light_block is not None and dark_block is not None
    assert "--color-bg-accent:" in light_block.group(1)
    assert "--color-bg-accent:" in dark_block.group(1)

    # Sortable button resets browser chrome and preserves right-alignment on .num headers.
    btn_rule = re.search(r"\.data\s+th\.sortable\s*>\s*button\s*\{([^}]*)\}", css)
    assert btn_rule is not None, "app.css must reset browser styling on .data th.sortable > button"
    assert "background:" in btn_rule.group(1) or "background-color:" in btn_rule.group(1)
    assert "border:" in btn_rule.group(1)

    assert re.search(r"\.data\s+\.num\s*\{\s*text-align:\s*right;\s*\}", css) is not None
    num_btn_rule = re.search(
        r"\.data\s+th\.sortable\.num\s*>\s*button\s*\{([^}]*)\}",
        css,
    )
    if "display: flex" in btn_rule.group(1):
        assert num_btn_rule is not None and "justify-content: flex-end" in num_btn_rule.group(1)
    else:
        assert "text-align: inherit" in btn_rule.group(1)
