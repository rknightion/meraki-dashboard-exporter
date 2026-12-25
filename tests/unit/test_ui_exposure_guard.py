"""Tests for sensitive-GET exposure hardening (SEC-01 / #558) + /config (#312)."""

from __future__ import annotations

from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from meraki_dashboard_exporter.app import ExporterApp, ui_guard_decision
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import (
    APISettings,
    MerakiSettings,
    ServerSettings,
)
from tests.helpers.raw_asgi import raw_request_status

RAW_KEY = "supersecret_api_key_at_least_30_characters_long"


class _LinkCollector(HTMLParser):
    """Collect (href, visible text) pairs for all <a> tags in an HTML document."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._current_href: str | None = None
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._current_href = dict(attrs).get("href") or ""
            self._chunks = []

    def handle_data(self, data: str) -> None:
        if self._current_href is not None:
            self._chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._current_href is not None:
            text = " ".join("".join(self._chunks).split())
            self.links.append((self._current_href, text))
            self._current_href = None
            self._chunks = []


def _extract_links(html: str) -> list[tuple[str, str]]:
    parser = _LinkCollector()
    parser.feed(html)
    return parser.links


def _settings(
    *,
    api_token: str | None = None,
    ui_enabled: bool = True,
    clients_enabled: bool = False,
) -> Settings:
    server = (
        ServerSettings(api_token=SecretStr(api_token), ui_enabled=ui_enabled)
        if api_token
        else ServerSettings(ui_enabled=ui_enabled)
    )
    settings = Settings(
        meraki=MerakiSettings(api_key=SecretStr(RAW_KEY), org_id="123456"),
        server=server,
    )
    settings.clients.enabled = clients_enabled
    return settings


class TestUiGuardDecision:
    """Pure gating policy (no I/O) - testable without the config flags wired."""

    def test_open_when_no_token_and_ui_enabled(self) -> None:
        """Open when no token and ui enabled."""
        assert (
            ui_guard_decision(
                method="GET",
                path="/status",
                ui_enabled=True,
                api_token=None,
                auth_header="",
            )
            is None
        )

    def test_metrics_never_gated(self) -> None:
        """Metrics never gated."""
        # /metrics must stay scrapeable even with a token set.
        assert (
            ui_guard_decision(
                method="GET",
                path="/metrics",
                ui_enabled=True,
                api_token="tok",
                auth_header="",
            )
            is None
        )

    def test_ui_disabled_suppresses_sensitive_get(self) -> None:
        """Ui disabled suppresses sensitive get."""
        assert ui_guard_decision(
            method="GET",
            path="/clients",
            ui_enabled=False,
            api_token=None,
            auth_header="",
        ) == (404, "Web UI is disabled")

    def test_ui_disabled_suppresses_index(self) -> None:
        """Ui disabled suppresses index."""
        assert ui_guard_decision(
            method="GET",
            path="/",
            ui_enabled=False,
            api_token=None,
            auth_header="",
        ) == (404, "Web UI is disabled")

    def test_token_required_without_auth(self) -> None:
        """Token required without auth."""
        result = ui_guard_decision(
            method="GET",
            path="/clients",
            ui_enabled=True,
            api_token="tok",
            auth_header="",
        )
        assert result == (401, "Invalid or missing API token")

    def test_token_accepts_valid_bearer(self) -> None:
        """Token accepts valid bearer."""
        assert (
            ui_guard_decision(
                method="GET",
                path="/status",
                ui_enabled=True,
                api_token="tok",
                auth_header="Bearer tok",
            )
            is None
        )

    def test_token_rejects_wrong_bearer(self) -> None:
        """Token rejects wrong bearer."""
        result = ui_guard_decision(
            method="GET",
            path="/status",
            ui_enabled=True,
            api_token="tok",
            auth_header="Bearer wrong",
        )
        assert result == (401, "Invalid or missing API token")

    def test_index_not_token_gated(self) -> None:
        """Index not token gated."""
        # The index page is suppressible by ui_enabled but not token-gated.
        assert (
            ui_guard_decision(
                method="GET",
                path="/",
                ui_enabled=True,
                api_token="tok",
                auth_header="",
            )
            is None
        )

    @pytest.mark.parametrize(
        "path",
        [
            "/clients",
            "/status",
            "/config",
            "/cardinality",
            "/cardinality/all-metrics",
            "/api/metrics/cardinality",
        ],
    )
    def test_all_sensitive_paths_token_gated(self, path: str) -> None:
        """All sensitive paths token gated."""
        result = ui_guard_decision(
            method="GET",
            path=path,
            ui_enabled=True,
            api_token="tok",
            auth_header="",
        )
        assert result == (401, "Invalid or missing API token")

    def test_non_get_not_gated(self) -> None:
        """Non get not gated."""
        assert (
            ui_guard_decision(
                method="POST",
                path="/status",
                ui_enabled=True,
                api_token="tok",
                auth_header="",
            )
            is None
        )


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
@pytest.mark.parametrize("ui_mode", ["default", "disabled", "token"])
def test_builtin_api_docs_are_unavailable(path: str, ui_mode: str) -> None:
    """Framework documentation is absent regardless of the UI guard configuration."""
    settings = _settings(api_token="secrettoken" if ui_mode == "token" else None)
    if ui_mode == "disabled":
        settings.server.ui_enabled = False
    client = TestClient(ExporterApp(settings).create_app(), follow_redirects=False)

    assert client.get("/health").status_code == 200
    assert client.get(path).status_code == 404


class TestTokenGateIntegration:
    """End-to-end middleware behaviour on the real app."""

    def test_sensitive_get_requires_token_when_configured(self) -> None:
        """Sensitive get requires token when configured."""
        exporter = ExporterApp(_settings(api_token="secrettoken"))
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        # No token -> 401.
        assert client.get("/status").status_code == 401
        # Correct token -> allowed through.
        ok = client.get("/status", headers={"Authorization": "Bearer secrettoken"})
        assert ok.status_code == 200
        # /metrics stays open with no token.
        assert client.get("/metrics").status_code == 200

    def test_open_by_default(self) -> None:
        """Open by default."""
        exporter = ExporterApp(_settings())
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)
        assert client.get("/status").status_code == 200


class TestNonAsciiBearer:
    """Bearer comparison works on bytes: non-ASCII input is a 401, never a 500."""

    def test_decision_rejects_non_ascii_header(self) -> None:
        """The pure policy answers 401 for a non-ASCII credential instead of raising."""
        assert ui_guard_decision(
            method="GET",
            path="/status",
            ui_enabled=True,
            api_token="secrettoken",
            auth_header="Bearer \xe9secrettoken",
        ) == (401, "Invalid or missing API token")

    @pytest.mark.parametrize("path", ["/status", "/config", "/clients"])
    def test_sensitive_get_with_non_ascii_header_byte_is_401(self, path: str) -> None:
        """An Authorization header carrying byte 0xE9 gets 401 on the real app."""
        exporter = ExporterApp(_settings(api_token="secrettoken"))
        headers = [(b"authorization", b"Bearer \xe9secrettoken")]

        assert raw_request_status(exporter.create_app(), "GET", path, headers) == 401

    def test_non_ascii_configured_token_accepted_as_utf8(self) -> None:
        """A configured token with a non-ASCII character matches its UTF-8 bytes."""
        token = "s\u00e9cret-t\u00f6ken"  # pragma: allowlist secret
        exporter = ExporterApp(_settings(api_token=token))
        client = TestClient(exporter.create_app(), raise_server_exceptions=False)

        ok = client.get("/status", headers={"Authorization": b"Bearer " + token.encode("utf-8")})
        assert ok.status_code == 200
        wrong = client.get("/status", headers={"Authorization": "Bearer secret-token"})
        assert wrong.status_code == 401


class TestSurrogateConfiguredToken:
    """A configured token holding surrogates (undecodable env bytes) never crashes the gate."""

    def test_decision_with_unencodable_token_rejects(self) -> None:
        """A token no byte string can encode answers 401 instead of raising."""
        assert ui_guard_decision(
            method="GET",
            path="/status",
            ui_enabled=True,
            api_token="tok\ud800",
            auth_header="Bearer tok",
        ) == (401, "Invalid or missing API token")

    def test_env_byte_token_matches_the_raw_bytes(self) -> None:
        """A token decoded from invalid UTF-8 env bytes matches those bytes on the wire."""
        token = "tok\udcff"  # what os.environ yields for the bytes b"tok\xff"
        app = ExporterApp(_settings(api_token=token)).create_app()

        assert (
            raw_request_status(app, "GET", "/status", [(b"authorization", b"Bearer tok\xff")])
            == 200
        )
        assert raw_request_status(app, "GET", "/status", [(b"authorization", b"Bearer tok")]) == 401
        assert raw_request_status(app, "GET", "/status", []) == 401


class TestConfigEndpoint:
    """/config returns the effective config with secrets redacted (#312)."""

    def test_config_masks_secrets(self) -> None:
        """Config masks secrets."""
        exporter = ExporterApp(_settings())
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        resp = client.get("/config")
        assert resp.status_code == 200
        data = resp.json()
        # Secret is masked, and the raw value never appears anywhere in the body.
        assert data["meraki"]["api_key"] == "**********"
        assert RAW_KEY not in resp.text
        # Non-secret resolved config is present.
        assert data["meraki"]["org_id"] == "123456"

    def test_config_redacts_proxy_credentials(self) -> None:
        """A credentialed proxy URL shows its host but neither its username nor password."""
        settings = _settings()
        settings.api = APISettings(requests_proxy="http://" + "u:proxypass" + "@proxy.example:3128")
        exporter = ExporterApp(settings)
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        resp = client.get("/config")

        assert resp.status_code == 200
        assert "u:p" not in resp.text
        assert "proxypass" not in resp.text
        assert "proxy.example:3128" in resp.text

    def test_config_token_gated(self) -> None:
        """Config token gated."""
        exporter = ExporterApp(_settings(api_token="secrettoken"))
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)
        assert client.get("/config").status_code == 401
        ok = client.get("/config", headers={"Authorization": "Bearer secrettoken"})
        assert ok.status_code == 200


class TestBrowserHtmlAuthGuidance:
    """Browser HTML 401 guidance and gated-link markers when api_token is set (#1354)."""

    _TOKEN = "browser-gate-test-token"
    _BROWSER_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    _HTML_GATED_PATHS = (
        "/clients",
        "/status",
        "/cardinality",
        "/cardinality/all-metrics",
        "/cardinality/all-labels",
    )

    @pytest.mark.parametrize("path", _HTML_GATED_PATHS)
    def test_browser_html_pages_return_401_html_guidance(self, path: str) -> None:
        """AC1 & AC5: Browser GETs to the 5 gated HTML pages return 401 HTML in shared layout."""
        exporter = ExporterApp(_settings(api_token=self._TOKEN, clients_enabled=True))
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.get(path, headers={"Accept": self._BROWSER_ACCEPT})

        assert response.status_code == 401
        assert response.headers["content-type"].startswith("text/html"), response.headers[
            "content-type"
        ]
        assert "Meraki Dashboard Exporter" in response.text
        assert "Primary navigation" in response.text
        assert "Authorization: Bearer" in response.text
        assert self._TOKEN not in response.text
        assert all(self._TOKEN not in val for val in response.headers.values())
        links = _extract_links(response.text)
        assert any(href == "/" for href, _text in links)
        assert "Export JSON" not in response.text

    @pytest.mark.parametrize(
        "path",
        [
            "/config",
            "/api/metrics/cardinality",
            "/cardinality/export/json",
            "/cardinality/label-values/meraki_device_up",
            "/status?format=json",
        ],
    )
    def test_json_and_api_paths_keep_json_401_even_with_html_accept(self, path: str) -> None:
        """AC2 & AC5: JSON/API paths keep JSON 401 even when Accept includes text/html."""
        exporter = ExporterApp(_settings(api_token=self._TOKEN, clients_enabled=True))
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.get(path, headers={"Accept": self._BROWSER_ACCEPT})

        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {"detail": "Invalid or missing API token"}
        assert self._TOKEN not in response.text
        assert all(self._TOKEN not in val for val in response.headers.values())

    @pytest.mark.parametrize("path", _HTML_GATED_PATHS)
    @pytest.mark.parametrize(
        "accept",
        ["*/*", "application/json", "text/html;q=0, application/json", None],
        ids=["wildcard", "json", "html-q0", "absent"],
    )
    def test_non_html_accept_keeps_json_401_on_html_pages(
        self,
        path: str,
        accept: str | None,
    ) -> None:
        """AC2: Non-HTML Accept headers (including */* and absent) keep JSON 401."""
        exporter = ExporterApp(_settings(api_token=self._TOKEN, clients_enabled=True))
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)
        client.headers.pop("accept", None)
        headers = {"Accept": accept} if accept is not None else {}

        response = client.get(path, headers=headers)

        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {"detail": "Invalid or missing API token"}
        assert self._TOKEN not in response.text

    @pytest.mark.parametrize(
        ("path", "payload"),
        [
            ("/api/collectors/trigger", {"collector": "DeviceCollector"}),
            ("/api/clients/clear-dns-cache", None),
        ],
    )
    def test_control_posts_keep_json_401_even_with_html_accept(
        self,
        path: str,
        payload: dict[str, str] | None,
    ) -> None:
        """AC2: Both control POSTs stay JSON 401 even if Accept includes text/html."""
        exporter = ExporterApp(_settings(api_token=self._TOKEN, clients_enabled=True))
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        response = client.post(path, json=payload, headers={"Accept": self._BROWSER_ACCEPT})

        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {"detail": "Invalid or missing API token"}
        assert self._TOKEN not in response.text

    def test_ui_disabled_keeps_json_404_for_browsers(self) -> None:
        """Suppressed UI (ui_enabled=false) keeps JSON 404 and does not render navigation."""
        exporter = ExporterApp(
            _settings(api_token=self._TOKEN, ui_enabled=False, clients_enabled=True)
        )
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)

        for path in ("/", "/status", "/clients", "/cardinality"):
            response = client.get(path, headers={"Accept": self._BROWSER_ACCEPT})
            assert response.status_code == 404
            assert response.headers["content-type"].startswith("application/json")
            assert response.json() == {"detail": "Web UI is disabled"}
            assert "Primary navigation" not in response.text

    def test_valid_bearer_returns_200_for_html_and_json_paths(self) -> None:
        """AC2 & AC5: Valid bearer still returns 200 and never leaks the token."""
        exporter = ExporterApp(_settings(api_token=self._TOKEN, clients_enabled=True))
        client = TestClient(exporter.create_app(), raise_server_exceptions=True)
        headers = {
            "Accept": self._BROWSER_ACCEPT,
            "Authorization": f"Bearer {self._TOKEN}",
        }

        for path in self._HTML_GATED_PATHS:
            response = client.get(path, headers=headers)
            assert response.status_code == 200, path
            assert response.headers["content-type"].startswith("text/html"), path
            assert self._TOKEN not in response.text
            assert all(self._TOKEN not in val for val in response.headers.values())

        for path in (
            "/config",
            "/api/metrics/cardinality",
            "/cardinality/export/json",
            "/status?format=json",
        ):
            response = client.get(path, headers=headers)
            assert response.status_code == 200, path
            assert response.headers["content-type"].startswith("application/json"), path
            assert self._TOKEN not in response.text
            assert all(self._TOKEN not in val for val in response.headers.values())

    def test_gated_link_markers_when_token_configured(self) -> None:
        """AC3 & AC5: Gated nav/overview links carry a marker only when unauthenticated."""
        gated_hrefs = {"/clients", "/status", "/cardinality"}
        open_hrefs = {"/", "/metrics", "/health"}

        locked_exporter = ExporterApp(_settings(api_token=self._TOKEN, clients_enabled=True))
        locked_client = TestClient(locked_exporter.create_app(), raise_server_exceptions=True)

        # Unauthenticated or wrong bearer -> gated links marked, open links unmarked.
        for headers in ({}, {"Authorization": "Bearer wrong-token"}):
            resp = locked_client.get("/", headers=headers)
            assert resp.status_code == 200
            assert self._TOKEN not in resp.text
            links = _extract_links(resp.text)
            for href in gated_hrefs:
                matching = [text for link_href, text in links if link_href == href]
                assert len(matching) >= 2, f"Expected nav and overview links for {href}"
                assert all("token required" in text.lower() for text in matching), (
                    f"Expected auth marker on all {href} links, got {matching}"
                )
            for href in open_hrefs:
                matching = [text for link_href, text in links if link_href == href]
                assert matching
                assert all("token required" not in text.lower() for text in matching), (
                    f"Did not expect auth marker on open {href} links, got {matching}"
                )

        # Valid bearer -> no marker on `/` or gated pages.
        auth_headers = {"Authorization": f"Bearer {self._TOKEN}"}
        for path in ("/", "/status"):
            resp = locked_client.get(path, headers=auth_headers)
            assert resp.status_code == 200
            assert self._TOKEN not in resp.text
            links = _extract_links(resp.text)
            assert all("token required" not in text.lower() for _href, text in links)

    def test_no_link_markers_when_no_token_configured(self) -> None:
        """AC3: No auth markers appear when no API token is configured."""
        open_exporter = ExporterApp(_settings(api_token=None, clients_enabled=True))
        open_client = TestClient(open_exporter.create_app(), raise_server_exceptions=True)

        resp = open_client.get("/")

        assert resp.status_code == 200
        links = _extract_links(resp.text)
        assert all("token required" not in text.lower() for _href, text in links)
