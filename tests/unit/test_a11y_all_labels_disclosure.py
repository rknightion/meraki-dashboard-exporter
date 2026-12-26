"""Regression tests for metric disclosure collapse and filter on /cardinality/all-labels (#1468)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from typing import Any

import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry, Gauge
from pydantic import SecretStr

from meraki_dashboard_exporter.app import ExporterApp
from meraki_dashboard_exporter.core.cardinality import CardinalityMonitor
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import MerakiSettings


class _AllLabelsParser(HTMLParser):
    """Extract stylesheets, scripts, filter controls, and #labels-table rows."""

    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.has_filter_input = False
        self.has_count_span = False
        self.rows: list[dict[str, Any]] = []
        self._in_tbody = False
        self._in_labels_table = False
        self._current_row: dict[str, Any] | None = None
        self._in_button = False
        self._in_row_header = False
        self._row_header_buf: list[str] = []
        self._in_taglist = False
        self._in_tag = False
        self._tag_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        elif tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        elif tag == "input" and attr_map.get("data-filter-table") == "labels-table":
            self.has_filter_input = True
        elif tag == "span" and attr_map.get("data-count-for") == "labels-table":
            self.has_count_span = True
        elif tag == "table" and attr_map.get("id") == "labels-table":
            self._in_labels_table = True
        elif self._in_labels_table and tag == "tbody":
            self._in_tbody = True
        elif self._in_tbody and tag == "tr":
            self._current_row = {
                "text_parts": [],
                "row_headers": [],
                "button": None,
                "taglist": None,
            }
            self._in_row_header = False
            self._row_header_buf = []
        elif self._current_row is not None and tag == "th":
            self._in_row_header = True
            self._row_header_buf = []
            self._current_row["row_headers"].append({
                "scope": attr_map.get("scope"),
                "classes": sorted(classes),
                "text": "",
            })
        elif self._current_row is not None and tag == "button" and "data-expands" in attr_map:
            self._in_button = True
            self._current_row["button"] = {
                "data_expands": attr_map["data-expands"],
                "aria_expanded": attr_map.get("aria-expanded"),
                "aria_controls": attr_map.get("aria-controls"),
                "aria_label": attr_map.get("aria-label"),
                "classes": sorted(classes),
                "text_parts": [],
            }
        elif self._current_row is not None and tag == "div" and "taglist" in classes:
            self._in_taglist = True
            self._current_row["taglist"] = {
                "id": attr_map.get("id"),
                "classes": sorted(classes),
                "has_hidden_attr": "hidden" in attr_map,
                "metrics": [],
            }
        elif self._in_taglist and tag == "span" and "tag" in classes:
            self._in_tag = True
            self._tag_buf = []

    def handle_data(self, data: str) -> None:
        if self._current_row is None:
            return
        self._current_row["text_parts"].append(data)
        if self._in_row_header:
            self._row_header_buf.append(data)
        if self._in_button and self._current_row["button"] is not None:
            self._current_row["button"]["text_parts"].append(data)
        if self._in_tag:
            self._tag_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "span" and self._in_tag:
            if self._current_row is not None and self._current_row["taglist"] is not None:
                self._current_row["taglist"]["metrics"].append("".join(self._tag_buf).strip())
            self._in_tag = False
            self._tag_buf = []
        elif tag == "div" and self._in_taglist:
            self._in_taglist = False
        elif tag == "th" and self._in_row_header:
            if self._current_row is not None and self._current_row["row_headers"]:
                self._current_row["row_headers"][-1]["text"] = "".join(
                    self._row_header_buf
                ).strip()
            self._in_row_header = False
            self._row_header_buf = []
        elif tag == "button" and self._in_button:
            if self._current_row is not None and self._current_row["button"] is not None:
                self._current_row["button"]["text"] = "".join(
                    self._current_row["button"].pop("text_parts")
                ).strip()
            self._in_button = False
        elif tag == "tr" and self._current_row is not None:
            self._current_row["text"] = "".join(self._current_row.pop("text_parts"))
            self.rows.append(self._current_row)
            self._current_row = None
        elif tag == "tbody" and self._in_tbody:
            self._in_tbody = False
        elif tag == "table" and self._in_labels_table:
            self._in_labels_table = False


def _make_client() -> TestClient:
    """Create a TestClient with a ready CardinalityMonitor and synthetic product metrics."""
    exporter = ExporterApp(Settings(meraki=MerakiSettings(api_key=SecretStr("a" * 40), org_id="1")))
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


def test_all_labels_css_hides_collapsed_taglist() -> None:
    """AC4: Served app.css hides .taglist[hidden] without global !important or HTML hidden."""
    client = _make_client()
    page = client.get("/cardinality/all-labels")
    assert page.status_code == 200

    parser = _AllLabelsParser()
    parser.feed(page.text)
    assert "/static/css/app.css" in parser.stylesheets
    assert "/static/js/ui.js" in parser.scripts
    assert parser.has_filter_input
    assert parser.has_count_span
    assert len(parser.rows) == 2

    for row in parser.rows:
        btn = row["button"]
        taglist = row["taglist"]
        assert btn is not None
        assert taglist is not None
        assert btn["aria_expanded"] == "false"
        assert btn["data_expands"] == taglist["id"]
        # Leave out server-rendered hidden so JS-off browsers still see the metric list.
        assert taglist["has_hidden_attr"] is False

    css = client.get("/static/css/app.css")
    assert css.status_code == 200

    assert re.search(r"\.taglist\s*\{[^}]*\bdisplay\s*:\s*flex\b", css.text) is not None
    assert re.search(r"(?:^|[}\s,])\[hidden\]\s*\{[^}]*!important", css.text) is None, (
        "Do not add a global [hidden] !important override"
    )

    hidden_rule = re.search(r"\.taglist\[hidden\]\s*\{([^}]*)\}", css.text)
    assert hidden_rule is not None, (
        "app.css must define .taglist[hidden] { display: none; } so collapsed metric lists hide"
    )
    assert re.search(r"\bdisplay\s*:\s*none\b", hidden_rule.group(1)) is not None, (
        ".taglist[hidden] must set display: none"
    )


def test_all_labels_ui_js_disclosure_and_filter_match_collapsed_metrics() -> None:
    """AC2 & AC3: ui.js toggles hidden/aria-expanded and filter matches collapsed metric names."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")

    client = _make_client()
    page = client.get("/cardinality/all-labels")
    assert page.status_code == 200
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    parser = _AllLabelsParser()
    parser.feed(page.text)
    assert len(parser.rows) == 2

    payload = json.dumps(parser.rows)
    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const source = process.argv[1];
const parsedRows = JSON.parse(process.argv[2]);

class ClassList {
  constructor(initial = []) { this._set = new Set(initial); }
  contains(name) { return this._set.has(name); }
  toggle(name, force) {
    if (force === undefined) {
      if (this._set.has(name)) { this._set.delete(name); return false; }
      this._set.add(name); return true;
    }
    if (force) this._set.add(name); else this._set.delete(name);
    return Boolean(force);
  }
}

class FakeElement {
  constructor({ id = null, textContent = "", classes = [], attrs = {}, dataset = {} } = {}) {
    this.id = id;
    this.textContent = textContent;
    this.classList = new ClassList(classes);
    this.attrs = new Map(Object.entries(attrs));
    this.dataset = { ...dataset };
    this.listeners = new Map();
    this.hidden = false;
    this.value = "";
  }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  removeAttribute(k) { this.attrs.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type) {
    for (const fn of this.listeners.get(type) || []) fn({ target: this });
  }
}

const byId = new Map();
const buttons = [];
const rows = [];

for (const rowData of parsedRows) {
  const row = new FakeElement({ textContent: rowData.text });
  const btn = new FakeElement({
    textContent: rowData.button.text,
    classes: rowData.button.classes,
    attrs: { "aria-expanded": rowData.button.aria_expanded },
    dataset: { expands: rowData.button.data_expands },
  });
  const taglist = new FakeElement({
    id: rowData.taglist.id,
    classes: rowData.taglist.classes,
  });
  byId.set(taglist.id, taglist);
  buttons.push({ btn, taglist, metrics: rowData.taglist.metrics });
  rows.push({ row, metrics: rowData.taglist.metrics });
}

const filterInput = new FakeElement({ dataset: { filterTable: "labels-table" } });
const countSpan = new FakeElement();
const labelsTable = {
  querySelectorAll: (sel) => (sel === "tbody tr" ? rows.map((r) => r.row) : []),
};

vm.runInNewContext(source, {
  Element: FakeElement,
  window: { addEventListener: () => {} },
  document: {
    fonts: { ready: { then: () => {} } },
    getElementById: (id) => byId.get(id) || null,
    addEventListener: () => {},
    querySelector: (sel) => (sel === "[data-count-for='labels-table']" ? countSpan : null),
    querySelectorAll: (sel) => {
      if (sel === "[data-filter-table]") return [filterInput];
      if (sel === "#labels-table, table[data-filter-group='labels-table']") return [labelsTable];
      if (sel === "[data-expands]") return buttons.map((b) => b.btn);
      return [];
    },
  },
});

// Initial state after ui.js load: collapsed and aria-expanded="false".
for (const { btn, taglist } of buttons) {
  assert.equal(taglist.hidden, true);
  assert.equal(btn.getAttribute("aria-expanded"), "false");
}

// AC2: Click opens with aria-expanded="true", second click closes with "false".
const first = buttons[0];
first.btn.dispatch("click");
assert.equal(first.taglist.hidden, false);
assert.equal(first.btn.getAttribute("aria-expanded"), "true");
assert.match(first.btn.textContent, /^Hide /);
assert.equal(first.btn.classList.contains("btn-primary"), true);

first.btn.dispatch("click");
assert.equal(first.taglist.hidden, true);
assert.equal(first.btn.getAttribute("aria-expanded"), "false");
assert.match(first.btn.textContent, /^Show /);
assert.equal(first.btn.classList.contains("btn-primary"), false);

// AC3: Filtering by a metric name inside a collapsed list matches its row.
filterInput.value = "meraki_synthetic_port_errors";
filterInput.dispatch("input");
const portRow = rows.find((r) => r.metrics.includes("meraki_synthetic_port_errors"));
const otherRow = rows.find((r) => !r.metrics.includes("meraki_synthetic_port_errors"));
assert.ok(portRow && otherRow);
assert.equal(portRow.row.hidden, false);
assert.equal(otherRow.row.hidden, true);
assert.equal(countSpan.textContent, "1 of 2 shown");

filterInput.value = "";
filterInput.dispatch("input");
assert.equal(portRow.row.hidden, false);
assert.equal(otherRow.row.hidden, false);
assert.equal(countSpan.textContent, "2 of 2 shown");
"""

    result = subprocess.run(
        [node, "-e", script, js_response.text, payload],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_all_labels_disclosure_has_row_headers_and_label_context() -> None:
    """#1548: /cardinality/all-labels uses scoped row headers, aria-controls, and label-specific aria-label."""
    client = _make_client()
    page = client.get("/cardinality/all-labels")
    assert page.status_code == 200

    parser = _AllLabelsParser()
    parser.feed(page.text)
    assert len(parser.rows) == 2

    seen_labels: set[str] = set()
    for row in parser.rows:
        assert len(row["row_headers"]) == 1
        row_header = row["row_headers"][0]
        assert row_header["scope"] == "row"
        assert "key" in row_header["classes"]
        label_name = row_header["text"]
        assert label_name in {"region", "port_role"}
        seen_labels.add(label_name)

        btn = row["button"]
        taglist = row["taglist"]
        assert btn is not None
        assert taglist is not None
        assert btn["aria_controls"] == taglist["id"]
        assert btn["aria_label"] == f"{btn['text']} for {label_name}"
        assert btn["aria_label"].startswith(btn["text"])

    assert seen_labels == {"region", "port_role"}

    css = client.get("/static/css/app.css")
    assert css.status_code == 200
    assert re.search(r"(?:^|\n)\.data\s+th\s*\{", css.text) is None, (
        "app.css must scope sticky column-header rules to .data thead th"
    )
    assert re.search(r"\.data\s+thead\s+th\s*\{", css.text) is not None
    assert re.search(
        r"\.data\s+tr:last-child\s+td\s*,\s*\.data\s+tr:last-child\s+th\s*\{[^}]*\bborder-bottom\s*:\s*0",
        css.text,
    ) is not None


def test_all_labels_disclosure_js_preserves_label_context() -> None:
    """#1548: ui.js sets missing aria-controls, updates leading Show/Hide in aria-label, and keeps filter clean."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")

    client = _make_client()
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const source = process.argv[1];

class ClassList {
  constructor(initial = []) { this._set = new Set(initial); }
  contains(name) { return this._set.has(name); }
  toggle(name, force) {
    if (force === undefined) {
      if (this._set.has(name)) { this._set.delete(name); return false; }
      this._set.add(name); return true;
    }
    if (force) this._set.add(name); else this._set.delete(name);
    return Boolean(force);
  }
}

class FakeElement {
  constructor({ id = null, textContent = "", classes = [], attrs = {}, dataset = {} } = {}) {
    this.id = id;
    this.textContent = textContent;
    this.classList = new ClassList(classes);
    this.attrs = new Map(Object.entries(attrs));
    this.dataset = { ...dataset };
    this.listeners = new Map();
    this.hidden = false;
    this.value = "";
  }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  removeAttribute(k) { this.attrs.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type) {
    for (const fn of this.listeners.get(type) || []) fn({ target: this });
  }
}

const showLabelBtn = new FakeElement({
  textContent: "Show 1 Metrics",
  classes: ["btn", "btn-sm"],
  attrs: {
    "aria-expanded": "false",
    "aria-label": "Show 1 Metrics for Show_region",
  },
  dataset: { expands: "metrics-1" },
});
const showLabelTarget = new FakeElement({ id: "metrics-1", classes: ["taglist"] });
const rowOne = new FakeElement({ textContent: "Show_region 1 Show 1 Metrics meraki_a" });

const plainBtn = new FakeElement({
  textContent: "Show 2 Metrics",
  classes: ["btn", "btn-sm"],
  attrs: {
    "aria-expanded": "false",
    "aria-controls": "metrics-2",
    "aria-label": "Show 2 Metrics for port_role",
  },
  dataset: { expands: "metrics-2" },
});
const plainTarget = new FakeElement({ id: "metrics-2", classes: ["taglist"] });
const rowTwo = new FakeElement({ textContent: "port_role 2 Show 2 Metrics meraki_b" });

const filterInput = new FakeElement({ dataset: { filterTable: "labels-table" } });
const countSpan = new FakeElement();
const labelsTable = {
  querySelectorAll: (sel) => (sel === "tbody tr" ? [rowOne, rowTwo] : []),
};

vm.runInNewContext(source, {
  Element: FakeElement,
  window: { addEventListener: () => {} },
  document: {
    fonts: { ready: { then: () => {} } },
    getElementById: (id) => {
      if (id === "metrics-1") return showLabelTarget;
      if (id === "metrics-2") return plainTarget;
      return null;
    },
    addEventListener: () => {},
    querySelector: (sel) => (sel === "[data-count-for='labels-table']" ? countSpan : null),
    querySelectorAll: (sel) => {
      if (sel === "[data-filter-table]") return [filterInput];
      if (sel === "#labels-table, table[data-filter-group='labels-table']") return [labelsTable];
      if (sel === "[data-expands]") return [showLabelBtn, plainBtn];
      return [];
    },
  },
});

// ui.js populates missing aria-controls on initialization.
assert.equal(showLabelBtn.getAttribute("aria-controls"), "metrics-1");
assert.equal(plainBtn.getAttribute("aria-controls"), "metrics-2");

// Clicking toggles only leading Show/Hide in both textContent and aria-label.
showLabelBtn.dispatch("click");
assert.equal(showLabelTarget.hidden, false);
assert.equal(showLabelBtn.getAttribute("aria-expanded"), "true");
assert.equal(showLabelBtn.textContent, "Hide 1 Metrics");
assert.equal(showLabelBtn.getAttribute("aria-label"), "Hide 1 Metrics for Show_region");

showLabelBtn.dispatch("click");
assert.equal(showLabelTarget.hidden, true);
assert.equal(showLabelBtn.getAttribute("aria-expanded"), "false");
assert.equal(showLabelBtn.textContent, "Show 1 Metrics");
assert.equal(showLabelBtn.getAttribute("aria-label"), "Show 1 Metrics for Show_region");

// Filtering by "for" must not match rows whose label context is stored only in aria-label.
filterInput.value = "for";
filterInput.dispatch("input");
assert.equal(rowOne.hidden, true);
assert.equal(rowTwo.hidden, true);
assert.equal(countSpan.textContent, "0 of 2 shown");
"""

    result = subprocess.run(
        [node, "-e", script, js_response.text],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
