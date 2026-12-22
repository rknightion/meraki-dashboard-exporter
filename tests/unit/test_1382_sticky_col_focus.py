"""Regression coverage for sticky-column header focus visibility (#1382)."""

from __future__ import annotations

import re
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


class _ClientsTableParser(HTMLParser):
    """Track sticky tables wrapped in .tbl-box containers."""

    def __init__(self) -> None:
        super().__init__()
        self._stack: list[tuple[str, set[str]]] = []
        self.sticky_tables_in_tbl_box = 0
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if (
            tag == "table"
            and "sticky-col" in classes
            and any(t == "div" and "tbl-box" in cls for t, cls in self._stack)
        ):
            self.sticky_tables_in_tbl_box += 1
        if tag not in {"link", "meta", "input", "img", "br", "hr"}:
            self._stack.append((tag, classes))

    def handle_endtag(self, tag: str) -> None:
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == tag:
                del self._stack[idx:]
                break


def _client() -> TestClient:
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
    collector = MagicMock()
    collector.is_active = True
    collector.client_store.get_page_snapshot.return_value = ClientPageSnapshot(
        clients=[
            ClientData(
                id="client-1",
                mac="00:00:5e:00:53:01",
                description="Synthetic Client Description",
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
    manager.get_collector_by_class_name.return_value = collector
    exporter.collector_manager = manager
    return TestClient(exporter.create_app(), raise_server_exceptions=True)


def test_clients_page_and_css_scope_sticky_scroll_padding() -> None:
    """#1382: scroll-padding-left is scoped to sticky-column .tbl-box containers."""
    client = _client()
    page = client.get("/clients")
    assert page.status_code == 200

    parser = _ClientsTableParser()
    parser.feed(page.text)
    assert parser.sticky_tables_in_tbl_box == 1
    assert "/static/css/app.css" in parser.stylesheets
    assert "/static/js/ui.js" in parser.scripts

    css = client.get("/static/css/app.css")
    assert css.status_code == 200

    plain_match = re.search(r"^\.tbl-box\s*\{([^}]*)\}", css.text, re.MULTILINE)
    assert plain_match is not None
    assert "scroll-padding-left" not in plain_match.group(1)

    sticky_match = re.search(
        r"\.tbl-box:has\(\s*>\s*\.sticky-col\s*\)\s*\{([^}]*)\}",
        css.text,
    )
    assert sticky_match is not None
    prop_match = re.search(
        r"scroll-padding-left\s*:\s*var\(\s*--sticky-col-width\s*,\s*(\d+)px\s*\)",
        sticky_match.group(1),
    )
    assert prop_match is not None
    assert int(prop_match.group(1)) >= 170


def test_ui_js_syncs_sticky_width_and_unobscures_focused_headers() -> None:
    """#1382: ui.js tracks sticky width dynamically and scrolls obscured headers clear."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")

    js_response = _client().get("/static/js/ui.js")
    assert js_response.status_code == 200

    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const source = process.argv[1];

class FakeElement {
  constructor(offsetWidth = 0, rect = { left: 0, right: 0, width: offsetWidth }) {
    Object.assign(this, { offsetWidth, _rect: rect, _closest: {}, _qs: {}, _contains: new Set() });
    this.styles = new Map();
    this.attrs = new Map();
    this.tabIndex = -1;
    this.scrollLeft = 0;
    this.scrollWidth = 1000;
    this.clientWidth = 400;
    this.style = {
      setProperty: (k, v) => this.styles.set(k, v),
      removeProperty: (k) => this.styles.delete(k),
      getPropertyValue: (k) => this.styles.get(k) || "",
    };
  }
  getBoundingClientRect() { return this._rect; }
  closest(sel) { return this._closest[sel] || null; }
  querySelector(sel) { return this._qs[sel] || null; }
  contains(el) { return this._contains.has(el); }
  setAttribute(k, v) { this.attrs.set(k, v); }
  removeAttribute(k) { this.attrs.delete(k); }
}

const stickyHeader = new FakeElement(162, { left: 0, right: 202.5, width: 202.5 });
const stickyButton = new FakeElement();
stickyHeader._contains.add(stickyButton);
const otherHeader = new FakeElement(100, { left: 152.5, right: 277.5, width: 125 });
const stickyBox = new FakeElement(400, { left: 0, right: 500, width: 500 });
stickyBox.scrollLeft = 200;
stickyBox._qs[":scope > .sticky-col > thead > tr > th:first-child"] = stickyHeader;
for (const el of [stickyHeader, stickyBox, stickyButton, otherHeader]) el._closest[".tbl-box"] = stickyBox;
const plainBox = new FakeElement(400);
plainBox._closest[".tbl-box"] = plainBox;
const listeners = new Map(), observed = [];
let resizeObserverCb = null;
vm.runInNewContext(source, {
  Element: FakeElement,
  ResizeObserver: class { constructor(cb) { resizeObserverCb = cb; } observe(el) { observed.push(el); } },
  window: { addEventListener: () => {} },
  document: {
    fonts: { ready: { then: () => {} } },
    querySelectorAll: (sel) =>
      sel === ".tbl-box"
        ? [stickyBox, plainBox]
        : sel === ".tbl-box > .sticky-col > thead > tr > th:first-child"
          ? [stickyHeader]
          : [],
    addEventListener: (type, fn) => listeners.set(type, fn),
  },
});

assert.equal(stickyBox.styles.get("--sticky-col-width"), "163px");
assert.equal(plainBox.styles.has("--sticky-col-width"), false);
assert.deepEqual(observed, [stickyHeader]);
stickyHeader.offsetWidth = 194;
resizeObserverCb([{ target: stickyHeader }]);
assert.equal(stickyBox.styles.get("--sticky-col-width"), "195px");
stickyHeader.offsetWidth = 0;
resizeObserverCb([{ target: stickyHeader }]);
assert.equal(stickyBox.styles.has("--sticky-col-width"), false);
stickyHeader.offsetWidth = 162;

const onFocusIn = listeners.get("focusin");
onFocusIn({ target: otherHeader });
assert.equal(stickyBox.scrollLeft, 160);
for (const target of [stickyBox, stickyHeader, stickyButton]) {
  onFocusIn({ target });
  assert.equal(stickyBox.scrollLeft, 160);
}
"""
    result = subprocess.run(
        [node, "-e", script, js_response.text],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
