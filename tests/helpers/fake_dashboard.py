"""A fake Meraki Dashboard behind the real SDK client, and a reader for the published metrics.

Collector behaviour tests answer at the HTTP edge, so the exporter's own client, facade and response
checks all run. An operation, path value or query parameter that the vendored OpenAPI document does
not describe fails the test, which a permissive mock would accept.
"""

from __future__ import annotations

import gzip
import json
import re
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import create_autospec
from urllib.parse import unquote

import httpx
import meraki
import pytest
from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.parser import text_string_to_metric_families

from meraki_dashboard_exporter.api.client import AsyncMerakiClient
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.network_filter import NetworkFilter
from meraki_dashboard_exporter.core.rate_limiter import OrgRateLimiter
from meraki_dashboard_exporter.services.inventory import OrganizationInventory

from .base import BaseCollectorTest

_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Operation:
    """One documented GET operation."""

    name: str
    path: str
    pattern: re.Pattern[str]
    query: frozenset[str]


def _load_operations() -> dict[str, Operation]:
    document = json.loads(gzip.decompress((_ROOT / "spec" / "meraki-openapi.json.gz").read_bytes()))
    operations: dict[str, Operation] = {}
    for path, methods in document["paths"].items():
        if "get" not in methods:
            continue
        get = methods["get"]
        parameters = [*methods.get("parameters", []), *get.get("parameters", [])]
        pattern = re.compile(re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", path) + r"\Z")
        operations[get["operationId"]] = Operation(
            get["operationId"],
            path,
            pattern,
            frozenset(item["name"] for item in parameters if item["in"] == "query"),
        )
    return operations


def _load_published() -> frozenset[str]:
    page = (_ROOT / "docs" / "metrics" / "metrics.md").read_text(encoding="utf-8")
    return frozenset(re.findall(r"^\| `(\w+)` \|", page, re.M))


# Read once at import: the document is large, and mutation runs share imported modules.
OPERATIONS = _load_operations()
PUBLISHED = _load_published()


@dataclass
class Request:
    """A request the exporter sent."""

    operation: str
    path: dict[str, str]
    query: dict[str, Any]


@dataclass
class _Reply:
    status: int
    pages: list[Any]
    path: dict[str, str]
    headers: dict[str, str]
    link: str


@dataclass
class FakeDashboard:
    """Answers documented Meraki operations over the real SDK's HTTP transport."""

    settings: Settings
    requests: list[Request] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    # Set pause to hold each answer, and read most_at_once for the peak of requests in flight.
    pause: float = 0.0
    most_at_once: int = 0
    _in_flight: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _replies: dict[str, list[_Reply]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Build the exporter's own client and replace only its network transport."""
        self.client = AsyncMerakiClient(self.settings)
        http = self.client.api._session._client
        http._transport = httpx.MockTransport(self._handle)
        http._mounts = {}

    @property
    def api(self) -> meraki.DashboardAPI:
        """The SDK client to hand to a collector."""
        return self.client.api

    def reply(
        self,
        operation: str,
        body: Any = None,
        *,
        status: int = 200,
        pages: Iterable[Any] | None = None,
        headers: dict[str, str] | None = None,
        link: str = "next",
        **path: str,
    ) -> None:
        """Answer an operation, for every caller or only for the given path values.

        A later reply replaces an earlier one for the same path values, and a reply that names path
        values wins over one that does not. Give ``pages`` to answer page by page with Link headers,
        and ``link="prev"`` for the two logs whose first page is the newest: the SDK pages
        getNetworkEvents and getOrganizationConfigurationChanges backwards.
        """
        documented = OPERATIONS.get(operation)
        assert documented, f"{operation} is not a documented GET operation"
        unknown = set(path) - set(documented.pattern.groupindex)
        assert not unknown, f"{operation} has no path values {sorted(unknown)}: {documented.path}"
        replies = self._replies.setdefault(operation, [])
        replies[:] = [item for item in replies if item.path != path]
        replies.append(
            _Reply(status, [body] if pages is None else list(pages), path, headers or {}, link)
        )
        replies.sort(key=lambda item: -len(item.path))

    def sent(self, operation: str) -> list[Request]:
        """Return the requests sent for one operation, in order."""
        assert operation in OPERATIONS, f"{operation} is not a documented GET operation"
        return [item for item in self.requests if item.operation == operation]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            self._in_flight += 1
            self.most_at_once = max(self.most_at_once, self._in_flight)
        try:
            time.sleep(self.pause)
            return self._answer(request)
        finally:
            with self._lock:
                self._in_flight -= 1

    def _answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        # A literal path such as /devices/statuses wins over a templated one.
        found = sorted(
            (
                (len(match.groupdict()), operation, match)
                for operation in OPERATIONS.values()
                if (match := operation.pattern.match(path))
            ),
            key=lambda item: item[0],
        )
        if request.method != "GET" or not found:
            self.problems.append(f"undocumented request: {request.method} {path}")
            return httpx.Response(404, json={"errors": ["Not found"]})
        _, operation, match = found[0]
        values = {key: unquote(value) for key, value in match.groupdict().items()}
        query: dict[str, Any] = {}
        for key in request.url.params:
            items = request.url.params.get_list(key)
            query[key.removesuffix("[]")] = items if key.endswith("[]") else items[-1]
        undocumented = set(query) - operation.query
        if undocumented:
            self.problems.append(f"{operation.name}: undocumented query {sorted(undocumented)}")
        self.requests.append(Request(operation.name, values, query))
        for item in self._replies.get(operation.name, []):
            if item.path.items() <= values.items():
                return self._page(request, item, query)
        return httpx.Response(404, json={"errors": ["Not found"]})

    @staticmethod
    def _page(request: httpx.Request, reply: _Reply, query: dict[str, Any]) -> httpx.Response:
        cursor = "startingAfter" if reply.link == "next" else "endingBefore"
        at = str(query.get(cursor, ""))
        index = int(at.removeprefix("page-")) if at.startswith("page-") else 0
        headers = dict(reply.headers)
        if index + 1 < len(reply.pages):
            following = request.url.copy_set_param(cursor, f"page-{index + 1}")
            headers["Link"] = f"<{following}>; rel={reply.link}"
        return httpx.Response(reply.status, json=reply.pages[index], headers=headers)


class PublishedMetrics:
    """Reads metrics the way Prometheus does, from the rendered exposition."""

    def __init__(self, registry: CollectorRegistry) -> None:
        """Read from the registry the collector publishes to."""
        self._registry = registry

    def series(self, name: str) -> dict[frozenset[tuple[str, str]], float]:
        """Return every series of a published metric, keyed by its full set of labels.

        Histogram parts are read as ``<name>_count``, ``<name>_sum`` and ``<name>_bucket``.
        """
        base = re.sub(r"_(count|sum|bucket)\Z", "", name)
        assert name in PUBLISHED or base in PUBLISHED, (
            f"{name} is not on the published metrics page"
        )
        text = generate_latest(self._registry).decode()
        return {
            frozenset(sample.labels.items()): sample.value
            for family in text_string_to_metric_families(text)
            for sample in family.samples
            if sample.name == name
        }

    def value(self, metric: str, /, **labels: str) -> float | None:
        """Return the one series that carries these labels, or None when there is none."""
        wanted = labels.items()
        found = {
            key: value for key, value in self.series(metric).items() if wanted <= dict(key).items()
        }
        assert len(found) < 2, f"{metric} has {len(found)} series matching {labels}"
        return next(iter(found.values()), None)


class CollectorBehaviourTest(BaseCollectorTest):
    """Drives a collector through ``collect()``: fake HTTP in, published metrics out."""

    @pytest.fixture
    def dashboard(self, settings: Settings) -> Iterable[FakeDashboard]:
        """Provide the fake Dashboard, and fail the test on any undocumented request."""
        fake = FakeDashboard(settings)
        yield fake
        fake.client.executor.shutdown(wait=False)
        fake.api._session.close()
        assert not fake.problems, fake.problems

    @pytest.fixture
    def mock_api(self, dashboard: FakeDashboard) -> meraki.DashboardAPI:
        """Give the collector and the inventory the real SDK client."""
        return dashboard.api

    @pytest.fixture
    def inventory(
        self, mock_api: meraki.DashboardAPI, settings: Settings, rate_limiter: OrgRateLimiter
    ) -> OrganizationInventory:
        """Build the inventory as the collector manager does, with the configured network filter."""
        return OrganizationInventory(
            mock_api,
            settings,
            rate_limiter=rate_limiter,
            network_filter=NetworkFilter(settings.network_filter),
        )

    @pytest.fixture
    def rate_limiter(self) -> OrgRateLimiter:
        """Provide a limiter with the real interface that never waits."""
        limiter = create_autospec(OrgRateLimiter, instance=True)
        limiter.acquire.return_value = 0.0
        return limiter

    @pytest.fixture
    def inventory(
        self, mock_api: meraki.DashboardAPI, settings: Settings, rate_limiter: OrgRateLimiter
    ) -> OrganizationInventory:
        """Provide the inventory with the operator's network filter, as the manager builds it."""
        return OrganizationInventory(
            mock_api,
            settings,
            rate_limiter=rate_limiter,
            network_filter=NetworkFilter(settings.network_filter),
        )

    @pytest.fixture
    def published(self, isolated_registry: CollectorRegistry) -> PublishedMetrics:
        """Read what the collector publishes."""
        return PublishedMetrics(isolated_registry)
