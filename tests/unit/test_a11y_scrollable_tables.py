"""Regression tests for scrollable table container landmark role and accessible name (#1515)."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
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
    NetworkFilterStatus,
    OrgHealthStatus,
    StatusSnapshot,
    SystemStatus,
    WebhookStatus,
)

_VOID_TAGS = frozenset({
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
})


class _DomTreeParser(HTMLParser):
    """Parse rendered HTML into a lightweight JSON-serializable element tree."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root: dict[str, Any] = {
            "tag": "DOCUMENT",
            "id": None,
            "classes": [],
            "attrs": {},
            "children": [],
            "text": "",
        }
        self._stack: list[dict[str, Any]] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_upper = tag.upper()
        attr_map = {k: (v if v is not None else "") for k, v in attrs}
        node: dict[str, Any] = {
            "tag": tag_upper,
            "id": attr_map.get("id") or None,
            "classes": (attr_map.get("class") or "").split(),
            "attrs": attr_map,
            "children": [],
            "text": "",
        }
        self._stack[-1]["children"].append(node)
        if tag.lower() not in _VOID_TAGS:
            self._stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag_upper = tag.upper()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx]["tag"] == tag_upper:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        self._stack[-1]["text"] += data


def _build_populated_client() -> TestClient:
    """Create a TestClient whose 6 HTML pages render all 17 .tbl-box wrappers."""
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
    clients_collector = MagicMock()
    clients_collector.is_active = True
    clients_collector.collector_cadence_seconds.return_value = 300.0
    clients_collector.client_store.get_page_snapshot.return_value = ClientPageSnapshot(
        clients=[
            ClientData(
                id="client-1",
                mac="00:00:5e:00:53:01",
                description="Synthetic Client",
                status="Online",
                networkId="network-1",
                networkName="Example Network",
                firstSeen=now,
                lastSeen=now,
            )
        ],
        total_clients=1,
        online_clients=1,
        network_count=1,
        page=1,
        total_pages=1,
    )
    clients_collector.dns_resolver.get_cache_stats.return_value = {
        "total_entries": 1,
        "valid_entries": 1,
        "expired_entries": 0,
        "tracked_clients": 1,
        "cache_ttl_seconds": 300,
    }

    manager = MagicMock()
    manager.collectors = [clients_collector]
    manager.collector_health = {
        "MagicMock": {
            "total_runs": 5,
            "total_successes": 5,
            "total_failures": 0,
            "failure_streak": 0,
            "last_success_time": time.time() - 10,
        }
    }
    manager.is_collector_running.return_value = False
    manager.skipped_collectors = []
    manager.has_attempted_collection.return_value = True
    manager.get_last_success_time.return_value = time.time() - 10
    manager.scheduler.fastest_effective_interval_seconds.return_value = 60.0
    manager.get_collector_by_class_name.return_value = clients_collector
    manager.get_scheduling_diagnostics.return_value = {
        "rate_limiter": {
            "enabled": True,
            "rps": 5.0,
            "burst": 10,
            "share_fraction": 0.8,
        },
        "smoothing": {
            "enabled": True,
            "window_ratio": 0.5,
            "min_batch_delay": 0.05,
            "max_batch_delay": 1.0,
            "window_cap_seconds": 10.0,
        },
        "collector_timeout_seconds": 120.0,
        "collectors": [
            {
                "collector": "ClientsCollector",
                "cadence_seconds": 300,
                "phase_offset_seconds": 0,
            }
        ],
        "scheduler": {
            "mode": "adaptive",
            "total_demand_rps": 0.5,
            "effective_budget_rps": 4.0,
            "over_budget": False,
        },
    }
    exporter.collector_manager = manager

    registry = CollectorRegistry()
    gauge = Gauge(
        "meraki_synthetic_device_status",
        "Synthetic device status",
        labelnames=["org_id", "serial"],
        registry=registry,
    )
    gauge.labels(org_id="123456", serial="Q2XX-0000-0001").set(1)
    gauge.labels(org_id="123456", serial="Q2XX-0000-0002").set(1)

    monitor = CardinalityMonitor(
        registry=registry,
        inventory_ready_callback=lambda: True,
    )
    monitor.mark_first_run_complete()
    # Seed non-zero growth history so Growth Rate Analysis table renders on /cardinality.
    now_ts = time.time()
    monitor._cardinality_history["meraki_synthetic_device_status"] = [
        (now_ts - 120, 1),
        (now_ts - 10, 2),
    ]
    exporter.cardinality_monitor = monitor

    snapshot = StatusSnapshot(
        timestamp="2026-04-14T12:00:00Z",
        system=SystemStatus(
            version="1.0.0",
            uptime="1h 30m",
            readiness={"ready": True, "collectors": {"ClientsCollector": True}},
            org_health=[
                OrgHealthStatus(
                    org_id="123456",
                    org_name="Example Org",
                    consecutive_failures=0,
                    in_backoff=False,
                    backoff_remaining_seconds=0.0,
                )
            ],
        ),
        collectors=[
            CollectorStatus(
                name="ClientsCollector",
                cadence_seconds=300.0,
                total_runs=5,
                total_successes=5,
                total_failures=0,
                success_rate=100.0,
                failure_streak=0,
                last_success_time=now_ts - 10,
                last_success_ago="10s ago",
                is_running=False,
                staleness="ok",
            )
        ],
        api_health=ApiHealthStatus(
            total_calls=42,
            throttle_events=0,
            per_org_rate_limits=[{"org_id": "123456", "tokens_remaining": 100}],
            authenticated=True,
        ),
        data_freshness=DataFreshnessStatus(
            total_tracked_metrics=2,
            by_collector={"ClientsCollector": 2},
            ttl_multiplier=2.0,
        ),
        network_filter=NetworkFilterStatus(
            is_active=True,
            include_names=["Example*"],
            include_ids=[],
            include_tags=[],
            exclude_names=[],
            exclude_ids=[],
            exclude_tags=[],
            per_org=[{"org_id": "123456", "total_networks": 2, "resolved_networks": 1}],
        ),
        webhook=WebhookStatus(
            enabled=True,
            require_secret=True,
            events_received=3,
            events_processed=3,
            events_failed=0,
            validation_failures=0,
            last_event_time=now_ts - 5,
            last_event_ago="5s ago",
            last_alert_type="APs went down",
            events_by_type={"APs went down": 3},
        ),
        scheduler={
            "mode": "adaptive",
            "budget_rps": 5.0,
            "effective_budget_rps": 4.0,
            "total_demand_rps": 0.5,
            "target_utilization": 0.8,
            "over_budget": False,
            "org_shape": {
                "network_count": 1,
                "device_count": 2,
                "ap_count": 1,
                "switch_count": 1,
                "appliance_count": 0,
                "camera_count": 0,
                "sensor_count": 0,
            },
            "groups": [
                {
                    "name": "clients",
                    "priority": 2,
                    "floor_seconds": 60,
                    "interval_seconds": 300,
                    "stretch_factor": 1.0,
                    "demand_rps": 0.1,
                    "pinned": False,
                    "last_ran_ago_seconds": 10,
                }
            ],
        },
        data_logs={
            "enabled": True,
            "total_emitted": 4,
            "total_dropped": 0,
            "emitted_by_event": {"meraki.wireless.client.packet_loss": 4},
            "dropped_by_event": {},
        },
    )
    exporter.status_service.get_snapshot = MagicMock(return_value=snapshot)

    return TestClient(exporter.create_app(), raise_server_exceptions=True)


def _node_dom_harness() -> str:
    """Return a Node vm DOM harness modeling parent/sibling/selector traversal and resize."""
    return r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");

function createDomEnv(source, treeData, { overflowing = true } = {}) {
  class ClassList {
    constructor(initial = []) { this._set = new Set(initial); }
    contains(name) { return this._set.has(name); }
    add(name) { this._set.add(name); }
    remove(name) { this._set.delete(name); }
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
    constructor({ tagName = "DIV", id = null, classes = [], attrs = {}, text = "" } = {}) {
      this.nodeType = 1;
      this.tagName = tagName.toUpperCase();
      this.classList = new ClassList(classes);
      this.attrs = new Map(Object.entries(attrs));
      if (id) this.attrs.set("id", id);
      this.children = [];
      this.parentNode = null;
      this._text = text;
      this.dataset = {};
      this.tBodies = [];
      this.hidden = false;
      this.scrollLeft = 0;
      this.offsetWidth = 0;
      this.scrollWidth = classes.includes("tbl-box") ? (overflowing ? 1000 : 400) : 0;
      this.clientWidth = classes.includes("tbl-box") ? 400 : 0;
      this.style = {
        setProperty: () => {},
        removeProperty: () => {},
        getPropertyValue: () => "",
      };
      for (const [k, v] of Object.entries(attrs)) {
        if (k.startsWith("data-")) {
          const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
          this.dataset[camel] = v;
        }
      }
    }
    get id() { return this.attrs.get("id") || ""; }
    set id(val) {
      if (val) this.attrs.set("id", String(val));
      else this.attrs.delete("id");
    }
    get tabIndex() {
      const v = this.attrs.get("tabindex");
      return v !== undefined ? Number(v) : -1;
    }
    set tabIndex(val) {
      this.attrs.set("tabindex", String(val));
    }
    get textContent() {
      return this._text + this.children.map((c) => c.textContent).join("");
    }
    set textContent(val) {
      this._text = String(val);
      this.children = [];
    }
    get previousElementSibling() {
      if (!this.parentNode) return null;
      const sibs = this.parentNode.children;
      const idx = sibs.indexOf(this);
      return idx > 0 ? sibs[idx - 1] : null;
    }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
    setAttribute(k, v) { this.attrs.set(k, String(v)); }
    removeAttribute(k) { this.attrs.delete(k); }
    appendChild(child) {
      child.parentNode = this;
      this.children.push(child);
      return child;
    }
    closest(sel) {
      let cur = this;
      while (cur && cur.tagName !== "DOCUMENT") {
        if (matchesSingle(cur, sel, null)) return cur;
        cur = cur.parentNode;
      }
      return null;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    querySelectorAll(sel) {
      const parts = sel.split(",").map((s) => s.trim()).filter(Boolean);
      const found = [];
      for (const part of parts) {
        for (const el of querySubtree(this, part)) {
          if (!found.includes(el)) found.push(el);
        }
      }
      return found;
    }
  }

  function matchesSingle(el, token, scopeEl) {
    if (!el || el.tagName === "DOCUMENT") return false;
    if (token.startsWith(".")) return el.classList.contains(token.slice(1));
    if (token.startsWith("#")) return el.id === token.slice(1);
    return el.tagName === token.toUpperCase();
  }

  function querySubtree(root, selector) {
    if (selector === ":scope > h2") {
      return root.children.filter((c) => c.tagName === "H2");
    }
    if (selector === ":scope > .sticky-col > thead > tr > th:first-child") {
      return [];
    }
    if (selector === ".tbl-box > .sticky-col > thead > tr > th:first-child") {
      return [];
    }
    if (selector === "table.data" || selector === "[data-filter-table]" || selector === "[data-expands]") {
      return [];
    }

    const segments = selector.trim().split(/\s+/);
    const allDescendants = [];
    (function walk(node) {
      for (const child of node.children) {
        allDescendants.push(child);
        walk(child);
      }
    })(root);

    if (segments.length === 1) {
      return allDescendants.filter((el) => matchesSingle(el, segments[0], root));
    }
    if (segments.length === 2) {
      const [ancTok, descTok] = segments;
      return allDescendants.filter((el) => {
        if (!matchesSingle(el, descTok, root)) return false;
        let cur = el.parentNode;
        while (cur && cur !== root.parentNode) {
          if (matchesSingle(cur, ancTok, root)) return true;
          if (cur === root) break;
          cur = cur.parentNode;
        }
        return false;
      });
    }
    return [];
  }

  function hydrate(node) {
    const el = new FakeElement({
      tagName: node.tag,
      id: node.id,
      classes: node.classes || [],
      attrs: node.attrs || {},
      text: node.text || "",
    });
    for (const childData of node.children || []) {
      el.appendChild(hydrate(childData));
    }
    return el;
  }

  const rootEl = hydrate(treeData);
  const windowListeners = new Map();
  const windowObj = {
    addEventListener: (type, fn) => {
      if (!windowListeners.has(type)) windowListeners.set(type, []);
      windowListeners.get(type).push(fn);
    },
    dispatchResize: () => {
      for (const fn of windowListeners.get("resize") || []) fn({});
    },
  };

  const doc = {
    fonts: { ready: { then: () => {} } },
    addEventListener: () => {},
    getElementById: (id) => {
      let match = null;
      (function walk(node) {
        if (match) return;
        if (node.id === id) { match = node; return; }
        for (const child of node.children) walk(child);
      })(rootEl);
      return match;
    },
    querySelector: (sel) => rootEl.querySelector(sel),
    querySelectorAll: (sel) => rootEl.querySelectorAll(sel),
  };

  vm.runInNewContext(source, {
    Element: FakeElement,
    window: windowObj,
    document: doc,
  });

  return { rootEl, doc, windowObj, FakeElement };
}
"""


@pytest.mark.parametrize(
    ("path", "expected_headings"),
    [
        (
            "/",
            [
                "Available Endpoints",
                "Collector Cadences",
                "Active Collectors (1)",
            ],
        ),
        (
            "/clients",
            [
                "Example Network (network-1)",
            ],
        ),
        (
            "/status",
            [
                "Collectors (1)",
                "API Health",
                "Data Freshness",
                "Endpoint Groups (1)",
                "Organization Health",
                "Network Filter",
                "Webhook Receiver",
                "Data Logs",
            ],
        ),
        (
            "/cardinality",
            [
                "Top Metrics by Cardinality",
                "High Cardinality Labels",
                "Growth Rate Analysis",
            ],
        ),
        (
            "/cardinality/all-metrics",
            [
                "All Metrics",
            ],
        ),
        (
            "/cardinality/all-labels",
            [
                "All Labels",
            ],
        ),
    ],
)
def test_all_rendered_tbl_box_containers_get_region_role_and_heading_name(
    path: str,
    expected_headings: list[str],
) -> None:
    """Every overflowing .tbl-box across all 6 templates gets role=region and aria-labelledby."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    client = _build_populated_client()
    page = client.get(path)
    assert page.status_code == 200
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    parser = _DomTreeParser()
    parser.feed(page.text)

    script = (
        _node_dom_harness()
        + r"""
const source = process.argv[1];
const tree = JSON.parse(process.argv[2]);
const expectedHeadings = JSON.parse(process.argv[3]);

const { doc } = createDomEnv(source, tree, { overflowing: true });
const boxes = doc.querySelectorAll(".tbl-box");
assert.equal(boxes.length, expectedHeadings.length, `expected ${expectedHeadings.length} .tbl-box wrappers`);

const seenHeadingIds = new Set();
boxes.forEach((box, idx) => {
  assert.equal(box.tabIndex, 0, `box[${idx}] must be keyboard focusable when overflowing`);
  assert.equal(box.getAttribute("tabindex"), "0", `box[${idx}] must have tabindex="0"`);
  assert.equal(box.getAttribute("role"), "region", `box[${idx}] must have role="region"`);
  const labelledBy = box.getAttribute("aria-labelledby");
  assert.ok(labelledBy, `box[${idx}] must have non-empty aria-labelledby`);
  assert.equal(box.getAttribute("aria-label"), null, `box[${idx}] should not set aria-label when heading exists`);
  assert.equal(seenHeadingIds.has(labelledBy), false, `heading id ${labelledBy} must be unique per box`);
  seenHeadingIds.add(labelledBy);
  const heading = doc.getElementById(labelledBy);
  assert.ok(heading, `aria-labelledby="${labelledBy}" must resolve to an element in the document`);
  assert.equal(heading.textContent.trim(), expectedHeadings[idx]);
});
"""
    )

    result = subprocess.run(
        [
            node,
            "-e",
            script,
            js_response.text,
            json.dumps(parser.root),
            json.dumps(expected_headings),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_tbl_box_resize_lifecycle_cleans_up_and_restores_without_duplicate_ids() -> None:
    """Resizing overflowing -> non-overflowing -> overflowing cleans up and restores cleanly."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    client = _build_populated_client()
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    tree = {
        "tag": "DOCUMENT",
        "id": None,
        "classes": [],
        "attrs": {},
        "text": "",
        "children": [
            {
                "tag": "MAIN",
                "id": None,
                "classes": [],
                "attrs": {},
                "text": "",
                "children": [
                    {
                        "tag": "SECTION",
                        "id": None,
                        "classes": [],
                        "attrs": {},
                        "text": "",
                        "children": [
                            {
                                "tag": "DIV",
                                "id": None,
                                "classes": ["sechead"],
                                "attrs": {},
                                "text": "",
                                "children": [
                                    {
                                        "tag": "H2",
                                        "id": None,
                                        "classes": [],
                                        "attrs": {},
                                        "text": "Devices",
                                        "children": [],
                                    }
                                ],
                            },
                            {
                                "tag": "DIV",
                                "id": "heading-box",
                                "classes": ["tbl-box"],
                                "attrs": {},
                                "text": "",
                                "children": [],
                            },
                        ],
                    },
                    {
                        "tag": "DIV",
                        "id": "no-heading-box",
                        "classes": ["tbl-box"],
                        "attrs": {},
                        "text": "",
                        "children": [],
                    },
                ],
            }
        ],
    }

    script = (
        _node_dom_harness()
        + r"""
const source = process.argv[1];
const tree = JSON.parse(process.argv[2]);

const { doc, windowObj } = createDomEnv(source, tree, { overflowing: true });
const headingBox = doc.getElementById("heading-box");
const fallbackBox = doc.getElementById("no-heading-box");

// 1. Initially overflowing: both boxes get region semantics.
assert.equal(headingBox.getAttribute("tabindex"), "0");
assert.equal(headingBox.getAttribute("role"), "region");
const firstHeadingId = headingBox.getAttribute("aria-labelledby");
assert.ok(firstHeadingId);
assert.equal(headingBox.getAttribute("aria-label"), null);

assert.equal(fallbackBox.getAttribute("tabindex"), "0");
assert.equal(fallbackBox.getAttribute("role"), "region");
assert.equal(fallbackBox.getAttribute("aria-labelledby"), null);
assert.equal(fallbackBox.getAttribute("aria-label"), "Scrollable table");

// 2. Shrink to non-overflowing: script-managed attributes are removed.
headingBox.scrollWidth = 400;
fallbackBox.scrollWidth = 400;
windowObj.dispatchResize();

for (const box of [headingBox, fallbackBox]) {
  assert.equal(box.getAttribute("tabindex"), null);
  assert.equal(box.getAttribute("role"), null);
  assert.equal(box.getAttribute("aria-labelledby"), null);
  assert.equal(box.getAttribute("aria-label"), null);
}

// 3. Grow back to overflowing: attributes return and heading ID is reused (not duplicated).
headingBox.scrollWidth = 1000;
fallbackBox.scrollWidth = 1000;
windowObj.dispatchResize();

assert.equal(headingBox.getAttribute("tabindex"), "0");
assert.equal(headingBox.getAttribute("role"), "region");
assert.equal(headingBox.getAttribute("aria-labelledby"), firstHeadingId);
assert.equal(headingBox.getAttribute("aria-label"), null);

assert.equal(fallbackBox.getAttribute("tabindex"), "0");
assert.equal(fallbackBox.getAttribute("role"), "region");
assert.equal(fallbackBox.getAttribute("aria-labelledby"), null);
assert.equal(fallbackBox.getAttribute("aria-label"), "Scrollable table");
"""
    )

    result = subprocess.run(
        [node, "-e", script, js_response.text, json.dumps(tree)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_tbl_box_preserves_author_attributes_avoids_id_collisions_and_stops_at_previous_box() -> (
    None
):
    """Author attributes are preserved, existing/colliding IDs respected, and sibling walk stops."""
    node = shutil.which("node")
    assert node is not None, "node is required to execute ui.js tests"

    client = _build_populated_client()
    js_response = client.get("/static/js/ui.js")
    assert js_response.status_code == 200

    tree = {
        "tag": "DOCUMENT",
        "id": None,
        "classes": [],
        "attrs": {},
        "text": "",
        "children": [
            {
                "tag": "MAIN",
                "id": None,
                "classes": [],
                "attrs": {},
                "text": "",
                "children": [
                    {
                        "tag": "DIV",
                        "id": "tbl-region-heading-1",
                        "classes": [],
                        "attrs": {},
                        "text": "Pre-existing ID holder",
                        "children": [],
                    },
                    {
                        "tag": "SECTION",
                        "id": None,
                        "classes": [],
                        "attrs": {},
                        "text": "",
                        "children": [
                            {
                                "tag": "H2",
                                "id": "existing-sec-id",
                                "classes": [],
                                "attrs": {},
                                "text": "Section Heading",
                                "children": [],
                            },
                            {
                                "tag": "H3",
                                "id": None,
                                "classes": [],
                                "attrs": {},
                                "text": "First Table",
                                "children": [],
                            },
                            {
                                "tag": "DIV",
                                "id": "first-box",
                                "classes": ["tbl-box"],
                                "attrs": {},
                                "text": "",
                                "children": [],
                            },
                            {
                                "tag": "DIV",
                                "id": "second-box",
                                "classes": ["tbl-box"],
                                "attrs": {},
                                "text": "",
                                "children": [],
                            },
                        ],
                    },
                    {
                        "tag": "DIV",
                        "id": "author-box",
                        "classes": ["tbl-box"],
                        "attrs": {
                            "role": "group",
                            "aria-label": "Author Custom Table",
                        },
                        "text": "",
                        "children": [],
                    },
                    {
                        "tag": "DIV",
                        "id": "empty-heading-box",
                        "classes": ["tbl-box"],
                        "attrs": {},
                        "text": "",
                        "children": [],
                    },
                ],
            }
        ],
    }

    script = (
        _node_dom_harness()
        + r"""
const source = process.argv[1];
const tree = JSON.parse(process.argv[2]);

const { doc, windowObj } = createDomEnv(source, tree, { overflowing: true });

const firstBox = doc.getElementById("first-box");
const secondBox = doc.getElementById("second-box");
const authorBox = doc.getElementById("author-box");
const emptyHeadingBox = doc.getElementById("empty-heading-box");

// Collision avoidance: tbl-region-heading-1 was already in the DOM, so firstBox skips it.
assert.equal(firstBox.getAttribute("role"), "region");
const firstId = firstBox.getAttribute("aria-labelledby");
assert.notEqual(firstId, "tbl-region-heading-1");
assert.equal(doc.getElementById(firstId).textContent.trim(), "First Table");
assert.equal(doc.getElementById("tbl-region-heading-1").textContent.trim(), "Pre-existing ID holder");

// Sibling walk stops at firstBox (.tbl-box), so secondBox uses section's direct <h2> and reuses its existing ID.
assert.equal(secondBox.getAttribute("role"), "region");
assert.equal(secondBox.getAttribute("aria-labelledby"), "existing-sec-id");

// Author-supplied role and aria-label are preserved both when overflowing and after shrinking.
assert.equal(authorBox.getAttribute("tabindex"), "0");
assert.equal(authorBox.getAttribute("role"), "group");
assert.equal(authorBox.getAttribute("aria-label"), "Author Custom Table");
assert.equal(authorBox.getAttribute("aria-labelledby"), null);

// No heading anywhere -> fallback aria-label="Scrollable table".
assert.equal(emptyHeadingBox.getAttribute("role"), "region");
assert.equal(emptyHeadingBox.getAttribute("aria-label"), "Scrollable table");
assert.equal(emptyHeadingBox.getAttribute("aria-labelledby"), null);

authorBox.scrollWidth = 400;
windowObj.dispatchResize();
assert.equal(authorBox.getAttribute("tabindex"), null);
assert.equal(authorBox.getAttribute("role"), "group");
assert.equal(authorBox.getAttribute("aria-label"), "Author Custom Table");
"""
    )

    result = subprocess.run(
        [node, "-e", script, js_response.text, json.dumps(tree)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
