"""Regression tests for visible control API setup guidance on / (#1547)."""

from __future__ import annotations

from html.parser import HTMLParser
from unittest.mock import MagicMock, PropertyMock, patch

from fastapi.testclient import TestClient
from pydantic import SecretStr

from meraki_dashboard_exporter.api.client import AsyncMerakiClient
from meraki_dashboard_exporter.app import ExporterApp
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import MerakiSettings


class _ActiveCollectorsGuidanceParser(HTMLParser):
    """Extract #collectors-control-api-note and collector-trigger buttons."""

    def __init__(self) -> None:
        super().__init__()
        self.notes: list[dict[str, object]] = []
        self.trigger_buttons: list[dict[str, object]] = []
        self._in_note = False
        self._note_text: list[str] = []
        self._note_codes: list[str] = []
        self._note_links: list[str] = []
        self._in_code = False
        self._code_buf: list[str] = []
        self._in_button = False
        self._button_attrs: dict[str, str | None] = {}
        self._button_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if tag == "p" and attr_map.get("id") == "collectors-control-api-note":
            self._in_note = True
            self._note_text = []
            self._note_codes = []
            self._note_links = []
            self.notes.append({"classes": classes})
        elif self._in_note and tag == "code":
            self._in_code = True
            self._code_buf = []
        elif self._in_note and tag == "a" and attr_map.get("href"):
            self._note_links.append(attr_map["href"] or "")
        elif tag == "button" and "collector-trigger" in classes:
            self._in_button = True
            self._button_attrs = attr_map
            self._button_text = []

    def handle_data(self, data: str) -> None:
        if self._in_note:
            self._note_text.append(data)
        if self._in_code:
            self._code_buf.append(data)
        if self._in_button:
            self._button_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "code" and self._in_code:
            self._note_codes.append("".join(self._code_buf).strip())
            self._in_code = False
            self._code_buf = []
        elif tag == "p" and self._in_note:
            self.notes[-1]["text"] = " ".join("".join(self._note_text).split())
            self.notes[-1]["codes"] = list(self._note_codes)
            self.notes[-1]["links"] = list(self._note_links)
            self._in_note = False
        elif tag == "button" and self._in_button:
            self.trigger_buttons.append({
                "attrs": self._button_attrs,
                "text": " ".join("".join(self._button_text).split()),
            })
            self._in_button = False


def _make_client(*, api_token: str | None, collector_names: list[str]) -> TestClient:
    """Create a TestClient for / with configurable control API token and collectors."""
    settings = Settings(
        meraki=MerakiSettings(
            api_key=SecretStr("test_api_key_at_least_30_characters_long"),
            org_id="123456",
        )
    )
    if api_token is not None:
        settings.server.api_token = SecretStr(api_token)

    with patch.object(
        AsyncMerakiClient,
        "api",
        new_callable=PropertyMock,
        return_value=MagicMock(),
    ):
        exporter = ExporterApp(settings)

    collectors = []
    collector_health = {}
    for name in collector_names:
        collector = MagicMock()
        collector.__class__ = type(name, (), {})
        collector.is_active = True
        collector.collector_cadence_seconds.return_value = 300.0
        collectors.append(collector)
        collector_health[name] = {
            "total_runs": 0,
            "total_successes": 0,
            "failure_streak": 0,
            "last_success_time": None,
        }

    manager = MagicMock()
    manager.collectors = collectors
    manager.collector_health = collector_health
    manager.skipped_collectors = []
    manager.is_collector_running.return_value = False
    manager.has_attempted_collection.return_value = False
    manager.get_scheduling_diagnostics.return_value = {
        "collectors": [],
        "smoothing": {},
        "collector_timeout_seconds": 240,
        "rate_limiter": {},
        "scheduler": {},
    }
    exporter.collector_manager = manager
    return TestClient(exporter.create_app(), raise_server_exceptions=True)


def test_control_api_guidance_visible_on_index_when_token_unset() -> None:
    """#1547: / shows one visible server.api_token note linked via aria-describedby."""
    client = _make_client(
        api_token=None,
        collector_names=["DeviceCollector", "OrganizationCollector"],
    )
    response = client.get("/")
    assert response.status_code == 200

    parser = _ActiveCollectorsGuidanceParser()
    parser.feed(response.text)

    assert len(parser.notes) == 1
    note = parser.notes[0]
    assert "meta" in note["classes"]
    assert "server.api_token" in note["codes"]
    assert "https://m7kni.io/meraki-dashboard-exporter/security/#control-api" in note["links"]
    assert "manual actions are api-only" in str(note["text"]).lower()

    assert len(parser.trigger_buttons) == 2
    for button in parser.trigger_buttons:
        attrs = button["attrs"]
        assert isinstance(attrs, dict)
        assert "disabled" in attrs
        assert button["text"] == "API only"
        assert (
            attrs.get("title")
            == "Manual actions are API-only. Configure server.api_token to call the control API."
        )
        assert attrs.get("aria-describedby") == "collectors-control-api-note"


def test_control_api_guidance_omitted_when_collectors_empty() -> None:
    """#1547: #collectors-control-api-note is omitted when there are no active collectors."""
    empty_client = _make_client(api_token=None, collector_names=[])
    empty_response = empty_client.get("/")
    assert empty_response.status_code == 200

    empty_parser = _ActiveCollectorsGuidanceParser()
    empty_parser.feed(empty_response.text)
    assert empty_parser.notes == []
    assert empty_parser.trigger_buttons == []


def test_control_api_guidance_omitted_when_token_set() -> None:
    """#1547: #collectors-control-api-note is omitted and token does not leak when set."""
    token = "test-control-token"
    enabled_client = _make_client(
        api_token=token,
        collector_names=["DeviceCollector"],
    )
    enabled_response = enabled_client.get("/", headers={"Authorization": f"Bearer {token}"})
    assert enabled_response.status_code == 200
    assert token not in enabled_response.text

    enabled_parser = _ActiveCollectorsGuidanceParser()
    enabled_parser.feed(enabled_response.text)
    assert enabled_parser.notes == []
    assert enabled_parser.trigger_buttons == []
