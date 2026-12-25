"""Regression tests for pagination focus retention and status announcements (#1381)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser

from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry, Gauge
from pydantic import SecretStr

from meraki_dashboard_exporter.app import ExporterApp
from meraki_dashboard_exporter.core.cardinality import CardinalityMonitor
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import MerakiSettings


class _AllMetricsParser(HTMLParser):
    """Collect scripts, stylesheets, pagination controls, and metric table rows."""

    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.inline_scripts = 0
        self.inline_styles = 0
        self.pager: dict[str, str | None] | None = None
        self.prev_button: dict[str, str | None] | None = None
        self.next_button: dict[str, str | None] | None = None
        self.page_info: dict[str, str | None] | None = None
        self.page_info_text = ""
        self.headers: list[dict[str, str | None]] = []
        self.rows: list[list[str]] = []
        self._in_script = False
        self._in_style = False
        self._in_page_info = False
        self._page_info_parts: list[str] = []
        self._in_metrics_table = False
        self._in_thead = False
        self._in_tbody = False
        self._in_row = False
        self._in_cell = False
        self._current_row: list[str] = []
        self._cell_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record scripts, styles, pager markup, headers, and table cells."""
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            href = attr_map["href"]
            if href is not None:
                self.stylesheets.append(href)
        elif tag == "script":
            src = attr_map.get("src")
            if src:
                self.scripts.append(src)
            else:
                self._in_script = True
                self.inline_scripts += 1
        elif tag == "style":
            self._in_style = True
            self.inline_styles += 1
        elif tag == "div" and attr_map.get("id") == "pagination":
            self.pager = attr_map
        elif tag == "button" and attr_map.get("id") == "prev-page":
            self.prev_button = attr_map
        elif tag == "button" and attr_map.get("id") == "next-page":
            self.next_button = attr_map
        elif tag == "span" and "page-info" in classes:
            self.page_info = attr_map
            self._in_page_info = True
            self._page_info_parts = []
        elif tag == "table" and attr_map.get("id") == "metrics-table":
            self._in_metrics_table = True
        elif self._in_metrics_table and tag == "thead":
            self._in_thead = True
        elif self._in_thead and tag == "th":
            self.headers.append(attr_map)
        elif self._in_metrics_table and tag == "tbody":
            self._in_tbody = True
        elif self._in_tbody and tag == "tr":
            self._in_row = True
            self._current_row = []
        elif self._in_row and tag == "td":
            self._in_cell = True
            self._cell_parts = []

    def handle_data(self, data: str) -> None:
        """Capture text inside .page-info and table cells."""
        if self._in_script or self._in_style:
            return
        if self._in_page_info:
            self._page_info_parts.append(data)
        if self._in_cell:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        """Close tracked regions and finalise captured rows."""
        if tag == "script":
            self._in_script = False
        elif tag == "style":
            self._in_style = False
        elif tag == "span" and self._in_page_info:
            self.page_info_text = "".join(self._page_info_parts).strip()
            self._in_page_info = False
        elif tag == "td" and self._in_cell:
            self._current_row.append("".join(self._cell_parts).strip())
            self._in_cell = False
        elif tag == "tr" and self._in_row:
            self.rows.append(self._current_row)
            self._in_row = False
        elif tag == "tbody" and self._in_tbody:
            self._in_tbody = False
        elif tag == "thead" and self._in_thead:
            self._in_thead = False
        elif tag == "table" and self._in_metrics_table:
            self._in_metrics_table = False


def _make_client(metric_count: int = 105) -> TestClient:
    """Create a TestClient with a ready CardinalityMonitor and synthetic metrics."""
    exporter = ExporterApp(Settings(meraki=MerakiSettings(api_key=SecretStr("a" * 40), org_id="1")))
    registry = CollectorRegistry()
    for idx in range(metric_count):
        Gauge(
            f"meraki_synthetic_metric_{idx:03d}",
            f"Synthetic metric {idx}",
            labelnames=["site"],
            registry=registry,
        ).labels(site=f"site-{idx % 3}").set(idx + 1)

    monitor = CardinalityMonitor(
        registry=registry,
        inventory_ready_callback=lambda: True,
    )
    monitor.mark_first_run_complete()
    exporter.cardinality_monitor = monitor
    return TestClient(exporter.create_app(), raise_server_exceptions=True)


def _node_harness_header() -> str:
    """Return shared DOM fake classes for Node vm pagination checks."""
    return r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");

function createPaginationEnv(source, rowsData, headersData) {
  const doc = {
    body: { tagName: "BODY" },
    activeElement: null,
    fonts: { ready: { then: () => {} } },
    addEventListener: () => {},
  };
  doc.activeElement = doc.body;

  class FakeElement {
    constructor({ tagName = "DIV", id = null, textContent = "", attrs = {}, dataset = {} } = {}) {
      this.tagName = tagName.toUpperCase();
      this.id = id;
      this._textContent = textContent;
      this.attrs = new Map(Object.entries(attrs));
      this.dataset = { ...dataset };
      this.children = [];
      this.parentNode = null;
      this.listeners = new Map();
      this.hidden = false;
      this.value = "";
      this.style = { display: "" };
      this._disabled = false;
    }
    get firstChild() { return this.children[0] || null; }
    get textContent() { return this._textContent; }
    set textContent(val) { this._textContent = String(val); }
    get disabled() { return this._disabled; }
    set disabled(val) {
      this._disabled = Boolean(val);
      // Match browser behaviour: disabling the focused element drops focus to <body>.
      if (this._disabled && doc.activeElement === this) {
        doc.activeElement = doc.body;
      }
    }
    focus() {
      if (!this._disabled) doc.activeElement = this;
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
      if (sel === "button") {
        return this.children.find((c) => c.tagName === "BUTTON") || null;
      }
      return null;
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }
    dispatch(type, extra = {}) {
      let defaultPrevented = false;
      const event = {
        target: this,
        preventDefault: () => { defaultPrevented = true; },
        ...extra,
      };
      for (const fn of this.listeners.get(type) || []) fn(event);
      return defaultPrevented;
    }
    click() {
      if (this._disabled) return;
      this.dispatch("click");
    }
  }

  const rows = rowsData.map((cellTexts) => {
    const row = new FakeElement({ textContent: cellTexts.join(" ") });
    row.cells = cellTexts.map((txt) => new FakeElement({ textContent: txt }));
    return row;
  });

  const tbody = {
    rows,
    appendChild(row) {
      const idx = this.rows.indexOf(row);
      if (idx !== -1) this.rows.splice(idx, 1);
      this.rows.push(row);
    },
  };

  const headers = headersData.map((hdr, idx) => {
    const th = new FakeElement({
      dataset: hdr["data-type"] ? { type: hdr["data-type"] } : {},
    });
    th.cellIndex = idx;
    return th;
  });

  const table = {
    tBodies: [tbody],
    querySelectorAll(sel) {
      if (sel === "th.sortable") return headers.filter((_h, idx) => (headersData[idx].class || "").split(" ").includes("sortable"));
      if (sel === "th") return headers;
      if (sel === "tbody tr") return tbody.rows;
      if (sel === "tbody tr:not([hidden])") return tbody.rows.filter((r) => !r.hidden);
      return [];
    },
  };

  const prev = new FakeElement({ id: "prev-page" });
  const next = new FakeElement({ id: "next-page" });
  const info = new FakeElement({ textContent: "Page 1 of 1" });
  const pager = new FakeElement({ id: "pagination" });
  pager.querySelector = (sel) => (sel === ".page-info" ? info : null);

  const filterInput = new FakeElement({ dataset: { filterTable: "metrics-table" } });
  const countSpan = new FakeElement();
  const windowObj = { addEventListener: () => {} };

  const byId = new Map([
    ["metrics-table", table],
    ["pagination", pager],
    ["prev-page", prev],
    ["next-page", next],
  ]);

  doc.createElement = (tag) => new FakeElement({ tagName: tag });
  doc.getElementById = (id) => byId.get(id) || null;
  doc.querySelector = (sel) => {
    if (sel === "#pagination .page-info" || sel === ".page-info") return info;
    if (sel === "[data-count-for='metrics-table']") return countSpan;
    return null;
  };
  doc.querySelectorAll = (sel) => {
    if (sel === "table.data") return [table];
    if (sel === "[data-filter-table]") return [filterInput];
    if (sel === "#metrics-table, table[data-filter-group='metrics-table']") return [table];
    if (sel === "#pagination .page-info") return [info];
    return [];
  };

  function run() {
    vm.runInNewContext(source, {
      Element: FakeElement,
      window: windowObj,
      document: doc,
    });
  }

  return { doc, tbody, headers, prev, next, info, filterInput, countSpan, windowObj, run };
}
"""


def test_all_metrics_html_and_css_expose_status_role_no_inline_script_and_aria_disabled_style() -> (
    None
):
    """AC2 & AC3: Served HTML has role=status on .page-info, no inline script/CSS, and styled aria-disabled."""
    client = _make_client(metric_count=105)
    page = client.get("/cardinality/all-metrics")
    assert page.status_code == 200

    parser = _AllMetricsParser()
    parser.feed(page.text)

    assert len(parser.rows) == 105
    assert parser.inline_scripts == 0, "cardinality_all_metrics.html must have no inline <script>"
    assert parser.inline_styles == 0, "cardinality_all_metrics.html must have no inline <style>"
    assert "/static/js/ui.js" in parser.scripts
    assert "/static/css/app.css" in parser.stylesheets

    assert parser.pager is not None
    assert parser.prev_button is not None
    assert parser.next_button is not None
    assert "disabled" not in parser.prev_button
    assert "disabled" not in parser.next_button

    assert parser.page_info is not None
    assert parser.page_info.get("role") == "status"
    assert "aria-live" not in parser.page_info
    assert "aria-atomic" not in parser.page_info

    css = client.get("/static/css/app.css")
    assert css.status_code == 200
    disabled_rule = re.search(
        r"\.btn:disabled\s*,\s*\.btn\[aria-disabled=\"true\"\]\s*\{([^}]*)\}",
        css.text,
    )
    assert disabled_rule is not None, (
        'app.css must extend .btn:disabled to also match .btn[aria-disabled="true"]'
    )
    assert "not-allowed" in disabled_rule.group(1)


def test_ui_js_pagination_preserves_focus_at_boundaries_and_guards_aria_disabled() -> None:
    """AC1 & AC2: Boundary activation keeps focus on the button, marks aria-disabled='true', and is a no-op."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    client = _make_client(metric_count=105)
    page = client.get("/cardinality/all-metrics")
    assert page.status_code == 200
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    parser = _AllMetricsParser()
    parser.feed(page.text)
    assert len(parser.rows) == 105

    script = (
        _node_harness_header()
        + r"""
const source = process.argv[1];
const rowsData = JSON.parse(process.argv[2]);
const headersData = JSON.parse(process.argv[3]);

const env = createPaginationEnv(source, rowsData, headersData);
env.run();

const { doc, tbody, prev, next, info } = env;
const visibleIndices = () =>
  tbody.rows.map((r, i) => (r.style.display === "" ? i : -1)).filter((i) => i !== -1);

// Page 1 of 3 initially.
assert.equal(info.textContent, "Page 1 of 3");
assert.equal(prev.getAttribute("aria-disabled"), "true");
assert.equal(next.getAttribute("aria-disabled"), "false");
assert.equal(prev.disabled, false);
assert.equal(next.disabled, false);
assert.equal(visibleIndices().length, 50);
assert.equal(visibleIndices()[0], 0);
assert.equal(visibleIndices()[49], 49);

// AC2: Activating Previous while at page 1 boundary is a no-op and retains focus.
prev.focus();
prev.click();
assert.equal(info.textContent, "Page 1 of 3");
assert.equal(doc.activeElement, prev);
assert.equal(prev.getAttribute("aria-disabled"), "true");

// Advance onto page 2, then onto last page (page 3).
next.focus();
next.click();
assert.equal(info.textContent, "Page 2 of 3");
assert.equal(prev.getAttribute("aria-disabled"), "false");
assert.equal(next.getAttribute("aria-disabled"), "false");
assert.equal(doc.activeElement, next);
assert.equal(visibleIndices()[0], 50);
assert.equal(visibleIndices()[49], 99);

// AC1: Activating Next onto the last page keeps focus on Next and marks aria-disabled="true".
next.click();
assert.equal(info.textContent, "Page 3 of 3");
assert.equal(next.getAttribute("aria-disabled"), "true");
assert.equal(next.disabled, false);
assert.equal(doc.activeElement, next);
assert.deepEqual(visibleIndices(), [100, 101, 102, 103, 104]);

// AC2: Activating Next again at the last-page boundary does not change the page.
next.click();
assert.equal(info.textContent, "Page 3 of 3");
assert.equal(doc.activeElement, next);
assert.deepEqual(visibleIndices(), [100, 101, 102, 103, 104]);

// AC1: Activating Previous back to page 2, then onto page 1 keeps focus on Previous.
prev.focus();
prev.click();
assert.equal(info.textContent, "Page 2 of 3");
assert.equal(prev.getAttribute("aria-disabled"), "false");
assert.equal(next.getAttribute("aria-disabled"), "false");
assert.equal(doc.activeElement, prev);

prev.click();
assert.equal(info.textContent, "Page 1 of 3");
assert.equal(prev.getAttribute("aria-disabled"), "true");
assert.equal(prev.disabled, false);
assert.equal(doc.activeElement, prev);
assert.equal(visibleIndices()[0], 0);
assert.equal(visibleIndices()[49], 49);
"""
    )

    result = subprocess.run(
        [
            node,
            "-e",
            script,
            js_response.text,
            json.dumps(parser.rows),
            json.dumps(parser.headers),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_ui_js_pagination_avoids_redundant_status_writes_and_resets_on_filter_and_sort() -> None:
    """AC3 & AC4: .page-info textContent is only written when changed, and filter/sort reset to page 1."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    client = _make_client(metric_count=55)
    page = client.get("/cardinality/all-metrics")
    assert page.status_code == 200
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    parser = _AllMetricsParser()
    parser.feed(page.text)
    assert len(parser.rows) == 55

    script = (
        _node_harness_header()
        + r"""
const source = process.argv[1];
const rowsData = JSON.parse(process.argv[2]);
const headersData = JSON.parse(process.argv[3]);

const env = createPaginationEnv(source, rowsData, headersData);
const { tbody, headers, next, info, filterInput, countSpan } = env;

const textWrites = [];
let rawText = info.textContent;
Object.defineProperty(info, "textContent", {
  get() { return rawText; },
  set(val) {
    rawText = String(val);
    textWrites.push(rawText);
  },
});

env.run();

// Initial render changed "Page 1 of 1" -> "Page 1 of 2".
assert.deepEqual(textWrites, ["Page 1 of 2"]);

// AC3: Typing filter keystrokes that keep page=1 and total=2 must NOT rewrite .page-info.
filterInput.value = "meraki_synthetic_";
filterInput.dispatch("input");
assert.equal(countSpan.textContent, "55 of 55 shown");
assert.deepEqual(textWrites, ["Page 1 of 2"]);

filterInput.value = "meraki_synthetic_metric_";
filterInput.dispatch("input");
assert.equal(countSpan.textContent, "55 of 55 shown");
assert.deepEqual(textWrites, ["Page 1 of 2"]);

// Reducing matches to 10 rows (1 page) updates total from 2 -> 1 once.
filterInput.value = "meraki_synthetic_metric_00";
filterInput.dispatch("input");
assert.equal(countSpan.textContent, "10 of 55 shown");
assert.deepEqual(textWrites, ["Page 1 of 2", "Page 1 of 1"]);

// Further keystroke keeping 1 page (1 row) must NOT rewrite .page-info.
filterInput.value = "meraki_synthetic_metric_000";
filterInput.dispatch("input");
assert.equal(countSpan.textContent, "1 of 55 shown");
assert.deepEqual(textWrites, ["Page 1 of 2", "Page 1 of 1"]);

// Clearing filter restores 2 pages.
filterInput.value = "";
filterInput.dispatch("input");
assert.equal(countSpan.textContent, "55 of 55 shown");
assert.deepEqual(textWrites, ["Page 1 of 2", "Page 1 of 1", "Page 1 of 2"]);

// AC4: Filtering from page 2 resets back to page 1.
next.click();
assert.equal(info.textContent, "Page 2 of 2");
filterInput.value = "meraki_synthetic_";
filterInput.dispatch("input");
assert.equal(info.textContent, "Page 1 of 2");
assert.equal(tbody.rows.filter((r) => r.style.display === "").length, 50);

// AC4: Applying a sort from page 2 resets back to page 1 (click handler is on the button inside th.sortable per #1349).
const sortButton = headers[0].querySelector("button");
assert.ok(sortButton);
filterInput.value = "";
filterInput.dispatch("input");
next.click();
assert.equal(info.textContent, "Page 2 of 2");
sortButton.dispatch("click"); // ascending
assert.equal(info.textContent, "Page 1 of 2");
next.click();
assert.equal(info.textContent, "Page 2 of 2");
sortButton.dispatch("click"); // descending -> meraki_synthetic_metric_054 first
assert.equal(info.textContent, "Page 1 of 2");
assert.equal(tbody.rows[0].cells[0].textContent, "meraki_synthetic_metric_054");
assert.equal(tbody.rows[0].style.display, "");
"""
    )

    result = subprocess.run(
        [
            node,
            "-e",
            script,
            js_response.text,
            json.dumps(parser.rows),
            json.dumps(parser.headers),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_ui_js_pagination_does_not_write_single_page_status_on_initial_load() -> None:
    """AC3: With <=50 rows, initial render leaves 'Page 1 of 1' untouched without rewriting textContent."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    client = _make_client(metric_count=5)
    page = client.get("/cardinality/all-metrics")
    assert page.status_code == 200
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    parser = _AllMetricsParser()
    parser.feed(page.text)
    assert len(parser.rows) == 5

    script = (
        _node_harness_header()
        + r"""
const source = process.argv[1];
const rowsData = JSON.parse(process.argv[2]);
const headersData = JSON.parse(process.argv[3]);

const env = createPaginationEnv(source, rowsData, headersData);
const textWrites = [];
let rawText = env.info.textContent;
Object.defineProperty(env.info, "textContent", {
  get() { return rawText; },
  set(val) {
    rawText = String(val);
    textWrites.push(rawText);
  },
});

env.run();
assert.equal(env.info.textContent, "Page 1 of 1");
assert.deepEqual(textWrites, []);
assert.equal(env.prev.getAttribute("aria-disabled"), "true");
assert.equal(env.next.getAttribute("aria-disabled"), "true");
"""
    )

    result = subprocess.run(
        [
            node,
            "-e",
            script,
            js_response.text,
            json.dumps(parser.rows),
            json.dumps(parser.headers),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
