"""Regression contracts for the paced Meraki SDK facade."""

from __future__ import annotations

import ast
import asyncio
import importlib
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Literal, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from meraki.api.organizations import Organizations
from meraki.exceptions import APIError
from meraki.session.sync import RestSession
from prometheus_client import CollectorRegistry, Counter
from pydantic import SecretStr

from meraki_dashboard_exporter.api.client import AsyncMerakiClient
from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.collectors.network_health import NetworkHealthCollector
from meraki_dashboard_exporter.collectors.organization import OrganizationCollector
from meraki_dashboard_exporter.core.api_facade import (
    FacadeRateLimiterUnavailableError,
    FacadeRateLimitExhaustedError,
    MerakiApiFacade,
    facade_for,
    run_call_counter,
)
from meraki_dashboard_exporter.core.collector import MetricCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import MerakiSettings
from meraki_dashboard_exporter.core.error_handling import DataValidationError, RetryableAPIError
from meraki_dashboard_exporter.core.rate_limiter import OrgRateLimiter
from meraki_dashboard_exporter.services.inventory import OrganizationInventory
from tests.helpers.mock_api import MockAPIBuilder

_SOURCE_ROOT = Path(__file__).parents[2] / "src" / "meraki_dashboard_exporter"
OwnerFamily = Literal[
    "collector",
    "device_subcollector",
    "network_health_subcollector",
    "organization_subcollector",
    "inventory",
]
_FACADE_OWNER_FAMILIES: dict[str, OwnerFamily] = {
    "collectors/devices": "device_subcollector",
    "collectors/network_health_collectors": "network_health_subcollector",
    "collectors/organization_collectors": "organization_subcollector",
    "collectors": "collector",
    "services/inventory.py": "inventory",
}
_FACADE_OWNER_EXCEPTIONS: dict[str, str] = {}


@dataclass(frozen=True, order=True)
class FacadeOwner:
    """One concrete production class passed to ``facade_for(self)``."""

    source_path: str
    class_name: str

    @property
    def key(self) -> str:
        """Stable source identifier for diagnostics and exemptions."""
        return f"{self.source_path}:{self.class_name}"


class _FacadeOwnerVisitor(ast.NodeVisitor):
    """Collect enclosing classes that use ``facade_for(self)``."""

    def __init__(self) -> None:
        self.class_name: str | None = None
        self.owners: set[str] = set()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """Track the class owning calls in its body."""
        previous_class_name = self.class_name
        self.class_name = node.name
        self.generic_visit(node)
        self.class_name = previous_class_name

    def visit_Call(self, node: ast.Call) -> None:
        """Record direct facade-owner calls and continue walking nested calls."""
        if self.class_name is not None and _is_facade_for_self(node):
            self.owners.add(self.class_name)
        self.generic_visit(node)


def _is_facade_for_self(node: ast.Call) -> bool:
    """Whether a call constructs a facade directly from the current owner."""
    if not isinstance(node.func, ast.Name) or node.func.id != "facade_for":
        return False
    if len(node.args) != 1 or not isinstance(node.args[0], ast.Name):
        return False
    return node.args[0].id == "self"


def _facade_owner_inventory() -> tuple[FacadeOwner, ...]:
    """Discover every production class that delegates through ``facade_for(self)``."""
    owners: set[FacadeOwner] = set()
    for path in _SOURCE_ROOT.rglob("*.py"):
        visitor = _FacadeOwnerVisitor()
        visitor.visit(ast.parse(path.read_text(), filename=str(path)))
        relative_path = str(path.relative_to(_SOURCE_ROOT))
        owners.update(FacadeOwner(relative_path, class_name) for class_name in visitor.owners)
    return tuple(sorted(owners))


def _owner_family(owner: FacadeOwner) -> OwnerFamily | None:
    """Return the concrete ownership construction family for an inventoried owner."""
    for path_prefix, family in _FACADE_OWNER_FAMILIES.items():
        if owner.source_path == path_prefix or owner.source_path.startswith(f"{path_prefix}/"):
            return family
    return None


def _owner_class(owner: FacadeOwner) -> type[object]:
    """Load the production class declared by one inventory record."""
    module_name = ".".join((
        "meraki_dashboard_exporter",
        *Path(owner.source_path).with_suffix("").parts,
    ))
    module = importlib.import_module(module_name)
    return cast("type[object]", getattr(module, owner.class_name))


def _blank_instance(owner_type: type[object]) -> object:
    """Create a concrete owner without its unrelated metric/API setup."""
    try:
        return object.__new__(owner_type)
    except TypeError:
        concrete_owner_type = type(
            f"FacadeLimiter{owner_type.__name__}",
            (owner_type,),
            {"collect": lambda self: None},
        )
        return object.__new__(concrete_owner_type)


def _construct_owner_with_limiter(owner: FacadeOwner, limiter: object) -> object:
    """Build the production owner-family chain used by ``facade_for``."""
    owner_instance = _blank_instance(_owner_class(owner))
    family = _owner_family(owner)
    assert family is not None, f"No construction family registered for {owner.key}"

    if family == "collector":
        assert isinstance(owner_instance, MetricCollector)
        owner_instance.rate_limiter = limiter
    elif family == "inventory":
        assert isinstance(owner_instance, OrganizationInventory)
        owner_instance.rate_limiter = limiter
    else:
        parent_types: dict[OwnerFamily, type[object]] = {
            "device_subcollector": DeviceCollector,
            "network_health_subcollector": NetworkHealthCollector,
            "organization_subcollector": OrganizationCollector,
        }
        parent = _blank_instance(parent_types[family])
        parent.rate_limiter = limiter
        owner_instance.parent = parent

    return owner_instance


@pytest.fixture
def metric_facade(
    monkeypatch: pytest.MonkeyPatch, isolated_registry: CollectorRegistry
) -> MerakiApiFacade:
    """Provide isolated facade counters for each metric-contract test."""
    attempts = Counter(
        "test_facade_attempts", "test", ["operation", "status"], registry=isolated_registry
    )
    requests = Counter(
        "test_facade_requests",
        "test",
        ["endpoint", "method", "status_code"],
        registry=isolated_registry,
    )
    retries = Counter(
        "test_facade_retries", "test", ["endpoint", "retry_reason"], registry=isolated_registry
    )
    monkeypatch.setattr(MerakiApiFacade, "_attempts_total", attempts)
    monkeypatch.setattr(MerakiApiFacade, "_requests_total", requests)
    monkeypatch.setattr(AsyncMerakiClient, "_metrics_initialized", True)
    monkeypatch.setattr(AsyncMerakiClient, "_api_requests_total", requests)
    monkeypatch.setattr(AsyncMerakiClient, "_api_retry_attempts", retries)
    return MerakiApiFacade(
        settings=SimpleNamespace(
            api=SimpleNamespace(
                max_retries=1,
                per_fetch_deadline_seconds=30,
                retry_after_max_seconds=7,
            )
        ),
        rate_limiter=SimpleNamespace(
            acquire=AsyncMock(return_value=0.0),
            record_throttle_event=MagicMock(),
        ),
    )


@pytest.mark.asyncio
async def test_method_schema_preserves_or_unwraps_the_same_envelope(
    metric_facade: MerakiApiFacade,
) -> None:
    """The method name drives pacing and schema errors, never the positional SDK arguments."""
    envelope = {"items": [{"id": "one"}], "total": 12}
    api = MockAPIBuilder().with_custom_response("getOrganizations", envelope).build()
    method = api.organizations.getOrganizations
    with pytest.raises(TypeError, match="expect"):
        await metric_facade.call(method)  # ty: ignore[missing-argument]
    with pytest.raises(TypeError, match="expect"):
        await metric_facade.call(method, expect=None)
    assert await metric_facade.call(method, expect=list) == envelope["items"]
    assert await metric_facade.call(method, expect=dict, unwrap_items=False) == envelope
    with pytest.raises(DataValidationError, match="getOrganizations: Expected dict, got list"):
        await metric_facade.call(method, expect=dict)
    assert method.call_count == 3


@pytest.mark.asyncio
async def test_no_content_requires_opt_in(metric_facade: MerakiApiFacade) -> None:
    """Only the facade consumes the nullable schema option, not the SDK."""
    method = MagicMock(__name__="getDeviceAppliancePerformance", return_value=None)
    with pytest.raises(DataValidationError, match="Expected dict, got NoneType"):
        await metric_facade.call(method, "device", timespan=1800, expect=dict)

    success = MagicMock()
    result = await metric_facade.call(
        method, "device", timespan=1800, expect=dict, allow_none=True, on_success=success
    )
    assert result is None
    success.assert_called_once_with()
    method.assert_called_with("device", timespan=1800)

    method.return_value = {"perfScore": 0}
    assert await metric_facade.call(method, "device", expect=dict, allow_none=True) == {
        "perfScore": 0
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [[], False, 0, "", {"errors": ["invalid filter"]}])
async def test_nullable_schema_still_rejects_invalid_bodies(
    metric_facade: MerakiApiFacade, body: object
) -> None:
    """Falsy non-dicts and API errors are not no-content responses."""
    method = MagicMock(__name__="getDeviceAppliancePerformance", return_value=body)
    with pytest.raises(DataValidationError, match="getDeviceAppliancePerformance"):
        await metric_facade.call(method, "device", expect=dict, allow_none=True)


@pytest.mark.asyncio
async def test_preserving_an_envelope_does_not_bypass_throttle_detection(
    metric_facade: MerakiApiFacade, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An exhausted error body is not valid data even when it includes items."""
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    method = MagicMock(
        __name__="getOrganizations", return_value={"errors": ["too many requests"], "items": []}
    )
    success = MagicMock()
    with pytest.raises(FacadeRateLimitExhaustedError) as raised:
        await metric_facade.call(method, expect=dict, unwrap_items=False, on_success=success)
    assert isinstance(raised.value.__cause__, RetryableAPIError)
    assert method.call_count == 2
    success.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "authenticated"),
    [
        ({"unexpected": True}, True),
        ({"errors": ["invalid filter"], "items": []}, False),
    ],
)
async def test_inventory_auth_precedes_schema_but_follows_error_detection(
    metric_facade: MerakiApiFacade, body: dict, authenticated: bool
) -> None:
    """Inventory latches authenticated transport even for invalid payloads."""
    api = MockAPIBuilder().with_custom_response("getOrganizations", body).build()
    inventory = OrganizationInventory(api, SimpleNamespace(meraki=SimpleNamespace(org_id=None)))
    AsyncMerakiClient.record_auth_outcome(False)
    with pytest.raises(DataValidationError, match="getOrganizations"):
        await inventory.get_organizations()
    assert AsyncMerakiClient.get_auth_ok() is authenticated

    AsyncMerakiClient.record_auth_outcome(False)
    with pytest.raises(DataValidationError, match="getOrganizations"):
        await metric_facade.call(
            api.organizations.getOrganizations,
            expect=list,
            total_pages="all",
            on_success=lambda: AsyncMerakiClient.record_auth_outcome(True),
        )
    assert AsyncMerakiClient.get_auth_ok() is authenticated
    attempts = MerakiApiFacade._attempts_total
    assert attempts is not None
    assert attempts.labels(operation="getOrganizations", status="200")._value.get() == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 404])
async def test_inventory_only_latches_auth_failure_on_401(status: int) -> None:
    """Policy-specific SDK errors must survive unchanged for inventory."""
    error = APIError(
        {"tags": ["org"], "operation": "getOrganizations"}, _FakePageResponse(status, {}, {})
    )
    api = MockAPIBuilder().with_error("getOrganizations", error).build()
    inventory = OrganizationInventory(api, SimpleNamespace(meraki=SimpleNamespace(org_id=None)))
    AsyncMerakiClient.record_auth_outcome(True)
    with pytest.raises(APIError) as raised:
        await inventory.get_organizations()
    assert raised.value is error
    assert AsyncMerakiClient.get_auth_ok() is (status != 401)


@pytest.mark.asyncio
async def test_cancelled_method_wait_counts_once_without_an_attempt(
    metric_facade: MerakiApiFacade,
) -> None:
    """A cancelled token wait never dispatches or signals transport success."""
    waiting = asyncio.Event()

    async def acquire(*args: object) -> None:
        waiting.set()
        await asyncio.Event().wait()

    calls: list[str] = []
    limiter = SimpleNamespace(acquire=acquire)
    facade = MerakiApiFacade(rate_limiter=limiter, count_call=calls.append)
    method = MagicMock(__name__="getOrganizations")
    success = MagicMock()
    task = asyncio.create_task(facade.call(method, expect=list, on_success=success))
    await asyncio.wait_for(waiting.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls == ["getOrganizations"]
    method.assert_not_called()
    success.assert_not_called()
    attempts = MerakiApiFacade._attempts_total
    assert attempts is not None
    assert not next(iter(attempts.collect())).samples


@pytest.mark.asyncio
async def test_facade_paces_explicit_org_without_forwarding_it_to_sdk(
    metric_facade: MerakiApiFacade,
) -> None:
    """The pacing key is explicit facade metadata, not an SDK keyword argument."""
    sdk_call = MagicMock(__name__="getNetworkSwitchLinkAggregations", return_value=[])

    assert (
        await metric_facade.call(
            sdk_call,
            "network-id",
            expect=list,
            org_id="org-id",
        )
        == []
    )

    limiter = metric_facade._rate_limiter
    limiter.acquire.assert_awaited_once_with("org-id", "getNetworkSwitchLinkAggregations")
    sdk_call.assert_called_once_with("network-id")
    requests = MerakiApiFacade._requests_total
    assert requests is not None
    assert (
        requests.labels(
            endpoint="getNetworkSwitchLinkAggregations", method="GET", status_code="200"
        )._value.get()
        == 1
    )


@pytest.mark.asyncio
async def test_network_identifier_is_never_inferred_as_an_organization(
    metric_facade: MerakiApiFacade,
) -> None:
    """Network-shaped strings must not select an organization limiter bucket."""
    sdk_call = MagicMock(__name__="getNetworkSwitchStp", return_value={})
    network_id = "N_1234567890123456"

    await metric_facade.call(sdk_call, network_id, expect=dict)

    limiter = metric_facade._rate_limiter
    limiter.acquire.assert_awaited_once_with(None, "getNetworkSwitchStp")


@pytest.mark.asyncio
@pytest.mark.strict_facade_limiter
async def test_unresolved_limiter_fails_before_an_unpaced_sdk_call() -> None:
    """A broken owner tree must fail closed instead of silently bypassing pacing."""
    sdk_call = MagicMock(__name__="getOrganizations", return_value=[])
    facade = MerakiApiFacade(settings=SimpleNamespace(api=SimpleNamespace()), rate_limiter=None)

    with pytest.raises(FacadeRateLimiterUnavailableError):
        await facade.call(sdk_call, expect=list)

    sdk_call.assert_not_called()


@pytest.mark.asyncio
async def test_facade_for_resolves_parent_tree_limiter() -> None:
    """Sub-collector facade owners inherit the coordinator's configured limiter."""
    limiter = SimpleNamespace(
        acquire=AsyncMock(return_value=0.0), record_throttle_event=MagicMock()
    )
    owner = SimpleNamespace(parent=SimpleNamespace(parent=SimpleNamespace(rate_limiter=limiter)))
    sdk_call = MagicMock(__name__="getOrganizationDevices", return_value=[])

    await facade_for(owner).call(sdk_call, "org-id", expect=list)

    limiter.acquire.assert_awaited_once_with("org-id", "getOrganizationDevices")


def test_production_facade_owner_inventory_is_complete() -> None:
    """Every production ``facade_for`` owner has an explicit construction family."""
    owners = _facade_owner_inventory()
    unclassified = [owner.key for owner in owners if _owner_family(owner) is None]
    unexpected_exceptions = set(_FACADE_OWNER_EXCEPTIONS) - {owner.key for owner in owners}

    assert owners
    assert unclassified == []
    assert unexpected_exceptions == set()


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", _facade_owner_inventory(), ids=lambda owner: owner.key)
async def test_every_production_facade_owner_resolves_a_limiter_before_call(
    owner: FacadeOwner,
) -> None:
    """Every non-exempt production owner reaches a limiter before the SDK seam."""
    if reason := _FACADE_OWNER_EXCEPTIONS.get(owner.key):
        pytest.skip(reason)

    limiter = SimpleNamespace(
        acquire=AsyncMock(return_value=0.0), record_throttle_event=MagicMock()
    )
    sdk_call = MagicMock(__name__="getOrganizations", return_value=[])
    facade = facade_for(_construct_owner_with_limiter(owner, limiter))

    assert facade._rate_limiter is limiter
    assert await facade.call(sdk_call, expect=list) == []
    limiter.acquire.assert_awaited_once_with(None, "getOrganizations")
    sdk_call.assert_called_once_with()


@pytest.mark.asyncio
async def test_facade_retry_uses_fixture_counter_from_cold_start(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Lazy client initialisation must not replace the fixture's retry counter."""
    monkeypatch.setattr(AsyncMerakiClient, "_metrics_initialized", False)
    monkeypatch.setattr(AsyncMerakiClient, "_api_requests_total", None)
    monkeypatch.setattr(AsyncMerakiClient, "_api_retry_attempts", None)
    facade = request.getfixturevalue("metric_facade")
    retries = AsyncMerakiClient._api_retry_attempts
    assert retries is not None
    sdk_call = MagicMock(
        __name__="getOrganizations", side_effect=[RetryableAPIError("Rate limit exceeded"), []]
    )

    assert await facade.call(sdk_call, expect=list) == []
    assert (
        retries.labels(endpoint="getOrganizations", retry_reason="http_200_rate_limit")._value.get()
        == 1
    )


@pytest.mark.asyncio
async def test_facade_retry_records_one_compatibility_retry_and_honors_capped_retry_after(
    monkeypatch: pytest.MonkeyPatch, metric_facade: MerakiApiFacade
) -> None:
    """One 429 retry makes one counter increment and one jittered capped wait."""

    class RateLimitedError(Exception):
        status = 429
        retry_after = 99

    sdk_call = MagicMock(__name__="getOrganizationDevices", side_effect=[RateLimitedError(), []])
    sleep = AsyncMock()
    monkeypatch.setattr("meraki_dashboard_exporter.core.api_facade.asyncio.sleep", sleep)
    monkeypatch.setattr(
        "meraki_dashboard_exporter.core.api_facade._apply_jitter", lambda delay, _: delay
    )

    assert await metric_facade.call(sdk_call, "org-id", expect=list) == []

    retries = AsyncMerakiClient._api_retry_attempts
    assert retries is not None
    assert (
        retries.labels(
            endpoint="getOrganizationDevices", retry_reason="http_429_rate_limit"
        )._value.get()
        == 1
    )
    metric_facade._rate_limiter.record_throttle_event.assert_called_once_with("org-id", 7.0)
    sleep.assert_awaited_once_with(7.0)


@pytest.mark.real_facade_backoff
@pytest.mark.asyncio
async def test_facade_retry_uses_the_documented_ten_second_jittered_base(
    monkeypatch: pytest.MonkeyPatch, metric_facade: MerakiApiFacade
) -> None:
    """Absent Retry-After starts the facade's exponential sequence at ten seconds."""

    class RateLimitedError(Exception):
        status = 429

    sdk_call = MagicMock(__name__="getOrganizationDevices", side_effect=[RateLimitedError(), []])
    sleep = AsyncMock()
    monkeypatch.setattr("meraki_dashboard_exporter.core.api_facade.asyncio.sleep", sleep)
    monkeypatch.setattr(
        "meraki_dashboard_exporter.core.api_facade._apply_jitter", lambda delay, _: delay
    )

    assert await metric_facade.call(sdk_call, "org-id", expect=list) == []

    sleep.assert_awaited_once_with(10.0)


@pytest.mark.asyncio
async def test_non_http_exception_is_an_attempt_outcome_not_an_http_status(
    metric_facade: MerakiApiFacade,
) -> None:
    """The compatibility HTTP counter never contains exception-class label values."""
    sdk_call = MagicMock(
        __name__="getOrganizationDevices", side_effect=RuntimeError("socket closed")
    )

    with pytest.raises(RuntimeError, match="socket closed"):
        await metric_facade.call(sdk_call, "org-id", expect=list)

    attempts = MerakiApiFacade._attempts_total
    requests = MerakiApiFacade._requests_total
    assert attempts is not None
    assert requests is not None
    assert attempts.labels(operation="getOrganizationDevices", status="exception")._value.get() == 1
    assert requests.collect()[0].samples == []


class _FakePageResponse:
    """The slice of ``httpx.Response`` the SDK page loop and ``APIError`` read."""

    def __init__(self, status_code: int, body: object, links: dict[str, dict[str, str]]) -> None:
        self.status_code = status_code
        self.reason_phrase = "Too Many Requests" if status_code == 429 else "OK"
        self.headers: dict[str, str] = {}
        self.links = links
        self.content = b"x"
        self._body = body
        self.closed = False

    def json(self) -> object:
        return self._body

    def close(self) -> None:
        self.closed = True


class _FakePagedSession(RestSession):
    """A real SDK ``RestSession`` whose transport serves numbered pages.

    Only ``request`` is replaced, so on the unpaginated path the SDK's own
    ``get_pages`` loop runs unchanged. Each page is one HTTP request; a page
    listed in ``throttle_once`` answers 429 the first time it is requested, as
    the SDK does with ``wait_on_rate_limit=False``.
    """

    def __init__(
        self,
        pages: int,
        *,
        throttle_once: frozenset[int] = frozenset(),
        items_shape: bool = False,
        page_delay: dict[int, float] | None = None,
        errors_once: dict[int, str] | None = None,
    ) -> None:
        self._logger = None
        self._validate_kwargs = False
        self._use_iterator_for_get_pages = False
        self._pages = pages
        self._throttle_once = set(throttle_once)
        self._items_shape = items_shape
        self._page_delay = page_delay or {}
        self._errors_once = errors_once or {}
        self.requested_pages: list[int] = []
        self.first_params: object = None

    def request(self, metadata, method, url, **kwargs):  # type: ignore[no-untyped-def]
        assert method == "GET"
        page = int(url.rsplit("page=", 1)[1]) if "page=" in url else 1
        if page == 1:
            self.first_params = kwargs.get("params")
        self.requested_pages.append(page)
        time.sleep(self._page_delay.get(page, 0.0))
        if page in self._throttle_once:
            self._throttle_once.discard(page)
            raise APIError(metadata, _FakePageResponse(429, {"errors": ["throttled"]}, {}))
        items = [{"serial": f"Q2XX-PAGE-{page:04d}"}]
        links = (
            {
                "next": {
                    "url": f"https://api.meraki.com/api/v1/organizations/o/devices?page={page + 1}"
                }
            }
            if page < self._pages
            else {}
        )
        body: object = items
        if self._items_shape:
            body = {
                "items": items,
                "meta": {
                    "counts": {"items": {"total": self._pages, "remaining": self._pages - page}}
                },
            }
        if error := self._errors_once.pop(page, None):
            body = {"errors": [error], "items": [{"invalid": True}]}
        return _FakePageResponse(200, body, links)


@pytest.mark.asyncio
@pytest.mark.parametrize("page", [1, 2])
@pytest.mark.parametrize("items_shape", [False, True])
async def test_inventory_error_body_is_never_merged(
    metric_facade: MerakiApiFacade, page: int, items_shape: bool
) -> None:
    """Reject the error before following its link or caching its keys or items."""
    session = _FakePagedSession(3, items_shape=items_shape, errors_once={page: "invalid filter"})
    inventory = OrganizationInventory(
        SimpleNamespace(organizations=Organizations(session)),
        metric_facade._settings,
        rate_limiter=metric_facade._rate_limiter,
    )
    AsyncMerakiClient.record_auth_outcome(False)
    with pytest.raises(DataValidationError, match="getOrganizationDevices: API returned errors"):
        await inventory.get_devices("org-id")
    assert session.requested_pages == list(range(1, page + 1))
    assert AsyncMerakiClient.get_auth_ok() is False


@pytest.mark.asyncio
async def test_inventory_error_body_retries_only_the_affected_page(
    metric_facade: MerakiApiFacade, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One retry per page succeeds even though the logical call needs two retries."""
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    session = _FakePagedSession(3, errors_once={1: "throttled", 2: "too many requests"})
    limiter = metric_facade._rate_limiter
    inventory = OrganizationInventory(
        SimpleNamespace(organizations=Organizations(session)), metric_facade._settings, limiter
    )
    calls: list[str] = []
    with run_call_counter.set(calls.append):
        result = await inventory.get_devices("org-id")
    assert calls == ["getOrganizationDevices"]
    assert session.requested_pages == [1, 1, 2, 2, 3]
    assert (
        metric_facade.requests_total().labels("getOrganizationDevices", "GET", "200")._value.get()
        == 5
    )
    assert result == [{"serial": f"Q2XX-PAGE-{page:04d}"} for page in range(1, 4)]
    assert limiter.acquire.await_count == 5
    assert limiter.record_throttle_event.call_count == 2
    retries = AsyncMerakiClient._api_retry_attempts
    assert retries is not None
    assert retries.labels("getOrganizationDevices", "http_200_rate_limit")._value.get() == 2
    assert retries.labels("getOrganizationDevices", "http_429_rate_limit")._value.get() == 0


@pytest.mark.asyncio
async def test_inventory_error_body_retry_reason(
    metric_facade: MerakiApiFacade, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A decoded throttle body is not an HTTP 429, even without page capture."""
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    api = (
        MockAPIBuilder()
        .with_side_effect("getOrganizationDevices", [{"errors": ["throttled"]}, []])
        .build()
    )
    inventory = OrganizationInventory(api, metric_facade._settings, metric_facade._rate_limiter)
    assert await inventory.get_devices("org-id") == []
    retries = AsyncMerakiClient._api_retry_attempts
    assert retries is not None
    assert (
        retries.labels("getOrganizationDevices", "http_200_rate_limit")._value.get(),
        retries.labels("getOrganizationDevices", "http_429_rate_limit")._value.get(),
    ) == (1, 0)
    metric_facade._rate_limiter.record_throttle_event.assert_called_once_with("org-id", None)
    attempts = MerakiApiFacade._attempts_total
    assert attempts is not None
    assert (
        attempts.labels("getOrganizationDevices", "200")._value.get(),
        attempts.labels("getOrganizationDevices", "exception")._value.get(),
        metric_facade.requests_total().labels("getOrganizationDevices", "GET", "200")._value.get(),
    ) == (2, 0, 2)


def _paged_facade(limiter: SimpleNamespace, *, deadline: float = 30) -> MerakiApiFacade:
    return MerakiApiFacade(
        settings=SimpleNamespace(
            api=SimpleNamespace(
                max_retries=3,
                per_fetch_deadline_seconds=deadline,
                retry_after_max_seconds=7,
            )
        ),
        rate_limiter=limiter,
    )


def _counting_limiter() -> SimpleNamespace:
    return SimpleNamespace(acquire=AsyncMock(return_value=0.0), record_throttle_event=MagicMock())


@pytest.mark.asyncio
@pytest.mark.parametrize("items_shape", [False, True])
async def test_paginated_fetch_paces_and_retries_per_page(
    monkeypatch: pytest.MonkeyPatch, metric_facade: MerakiApiFacade, items_shape: bool
) -> None:
    """Five pages with one 429 on page 3: six page requests, six tokens, six attempts.

    The pages before the throttled one are not fetched again, and the result is
    the same five-device list the SDK's own page loop would have returned.
    """
    sleep = AsyncMock()
    monkeypatch.setattr("meraki_dashboard_exporter.core.api_facade.asyncio.sleep", sleep)
    session = _FakePagedSession(5, throttle_once=frozenset({3}), items_shape=items_shape)
    sdk = Organizations(session)

    calls: list[str] = []
    metric_facade._count_call = calls.append
    result = await metric_facade.call(
        sdk.getOrganizationDevices,
        "org-id",
        expect=list,
        org_id="org-id",
        total_pages="all",
        perPage=1000,
    )

    assert result == [{"serial": f"Q2XX-PAGE-{page:04d}"} for page in range(1, 6)]
    assert session.requested_pages == [1, 2, 3, 3, 4, 5]
    assert calls == ["getOrganizationDevices"]
    assert session.first_params == {"perPage": 1000}
    limiter = metric_facade._rate_limiter
    assert limiter.acquire.await_count == 6
    assert all(
        c.args == ("org-id", "getOrganizationDevices") for c in limiter.acquire.await_args_list
    )
    attempts = MerakiApiFacade._attempts_total
    requests = MerakiApiFacade._requests_total
    assert attempts is not None
    assert requests is not None
    assert attempts.labels(operation="getOrganizationDevices", status="200")._value.get() == 5
    assert attempts.labels(operation="getOrganizationDevices", status="429")._value.get() == 1
    assert (
        requests.labels(
            endpoint="getOrganizationDevices", method="GET", status_code="200"
        )._value.get()
        == 5
    )
    retries = AsyncMerakiClient._api_retry_attempts
    assert retries is not None
    assert (
        retries.labels(
            endpoint="getOrganizationDevices", retry_reason="http_429_rate_limit"
        )._value.get()
        == 1
    )
    sleep.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("items_shape", [False, True], ids=["list", "items"])
@pytest.mark.parametrize("total_pages", ["all", 3, "2"])
async def test_paginated_fetch_returns_the_sdk_page_loop_shape(
    items_shape: bool, total_pages: object
) -> None:
    """The facade's page loop returns exactly what the SDK's own loop returns."""
    sdk_session = _FakePagedSession(4, items_shape=items_shape)
    expected = Organizations(sdk_session).getOrganizationDevices(
        "org-id", total_pages=total_pages, perPage=3
    )
    session = _FakePagedSession(4, items_shape=items_shape)
    limiter = _counting_limiter()

    result = await _paged_facade(limiter).call(
        Organizations(session).getOrganizationDevices,
        "org-id",
        expect=dict if items_shape else list,
        unwrap_items=False,
        total_pages=total_pages,
        perPage=3,
    )

    assert result == expected
    assert session.requested_pages == sdk_session.requested_pages
    assert limiter.acquire.await_count == len(session.requested_pages)


@pytest.mark.asyncio
async def test_single_page_sdk_call_takes_one_token_and_one_attempt(
    metric_facade: MerakiApiFacade,
) -> None:
    """``total_pages=1`` and unpaginated calls stay one paced SDK call."""
    session = _FakePagedSession(5)

    result = await metric_facade.call(
        Organizations(session).getOrganizationDevices,
        "org-id",
        expect=list,
        total_pages=1,
    )

    assert result == [{"serial": "Q2XX-PAGE-0001"}]
    assert session.requested_pages == [1]
    metric_facade._rate_limiter.acquire.assert_awaited_once_with("org-id", "getOrganizationDevices")
    attempts = MerakiApiFacade._attempts_total
    assert attempts is not None
    assert attempts.labels(operation="getOrganizationDevices", status="200")._value.get() == 1


@pytest.mark.asyncio
async def test_paginated_fetch_exhausts_retries_on_the_throttled_page_only(
    monkeypatch: pytest.MonkeyPatch, metric_facade: MerakiApiFacade
) -> None:
    """The retry budget applies to the failing page; earlier pages are never refetched."""
    from meraki_dashboard_exporter.core.api_facade import FacadeRateLimitExhaustedError

    monkeypatch.setattr("meraki_dashboard_exporter.core.api_facade.asyncio.sleep", AsyncMock())

    class AlwaysThrottledSession(_FakePagedSession):
        def request(self, metadata, method, url, **kwargs):  # type: ignore[no-untyped-def]
            if "page=2" in url:
                self._throttle_once.add(2)
            return super().request(metadata, method, url, **kwargs)

    session = AlwaysThrottledSession(5)

    with pytest.raises(FacadeRateLimitExhaustedError):
        await metric_facade.call(
            Organizations(session).getOrganizationDevices,
            "org-id",
            expect=list,
            total_pages="all",
        )

    # metric_facade allows max_retries=1: page 1 once, page 2 twice, nothing after.
    assert session.requested_pages == [1, 2, 2]
    assert metric_facade._rate_limiter.acquire.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("items_shape", [False, True])
async def test_paginated_fetch_deadline_leaves_no_worker_thread_paging(items_shape: bool) -> None:
    """After the deadline no further page is requested by an abandoned worker thread."""
    session = _FakePagedSession(5, page_delay={2: 0.3}, items_shape=items_shape)
    facade = _paged_facade(_counting_limiter(), deadline=0.1)

    with pytest.raises(TimeoutError):
        await facade.call(
            Organizations(session).getOrganizationDevices,
            "org-id",
            total_pages="all",
            expect=list,
        )

    # Give an abandoned SDK page loop ample time to reach the later pages.
    await asyncio.sleep(0.6)
    assert session.requested_pages == [1, 2]


@pytest.mark.asyncio
async def test_sdk_semaphore_gates_rate_limiter_acquire_and_releases_before_retry_sleep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Queued calls cannot bank rate-limiter tokens ahead of semaphore admission."""
    settings = Settings(meraki=MerakiSettings(api_key=SecretStr("a" * 40)))
    settings.api.rate_limit_enabled = True
    settings.api.rate_limit_requests_per_second = 10.0
    settings.api.rate_limit_burst = 1
    settings.api.rate_limit_shared_fraction = 1.0
    settings.api.rate_limit_jitter_ratio = 0.0
    settings.api.max_retries = 1

    limiter = OrgRateLimiter(settings)
    sdk_semaphore = asyncio.Semaphore(1)
    facade = MerakiApiFacade(
        settings=settings,
        rate_limiter=limiter,
        sdk_semaphore=sdk_semaphore,
    )

    events: list[str] = []
    acquired_while_locked: list[bool] = []
    orig_acquire = limiter.acquire

    async def tracked_acquire(org_id: str | None = None, endpoint: str = "unknown") -> float:
        acquired_while_locked.append(sdk_semaphore.locked())
        events.append(f"acquire:{endpoint}")
        return await orig_acquire(org_id, endpoint)

    monkeypatch.setattr(limiter, "acquire", tracked_acquire)

    first_entered = threading.Event()
    release_first = threading.Event()

    def get_organization(org_id: str) -> dict[str, str]:
        events.append("exec:getOrganization")
        first_entered.set()
        release_first.wait(timeout=5.0)
        return {"id": org_id}

    def get_organizations() -> list[dict[str, str]]:
        events.append("exec:getOrganizations")
        return [{"id": "org-1"}]

    get_organization.__name__ = "getOrganization"
    get_organizations.__name__ = "getOrganizations"

    task1 = asyncio.create_task(facade.call(get_organization, "org-1", expect=dict))
    while not first_entered.is_set():
        await asyncio.sleep(0.005)

    task2 = asyncio.create_task(facade.call(get_organizations, expect=list))
    # Give task2 ample event-loop turns to attempt limiter.acquire if it were outside the semaphore.
    await asyncio.sleep(0.05)

    assert sdk_semaphore.locked()
    assert events == ["acquire:getOrganization", "exec:getOrganization"]
    assert acquired_while_locked == [True]

    release_first.set()
    assert await task1 == {"id": "org-1"}
    assert await task2 == [{"id": "org-1"}]

    assert events == [
        "acquire:getOrganization",
        "exec:getOrganization",
        "acquire:getOrganizations",
        "exec:getOrganizations",
    ]
    assert acquired_while_locked == [True, True]

    # Verify the semaphore slot is released before retry backoff sleep.
    sleep_locked_states: list[bool] = []

    async def tracked_sleep(_delay: float) -> None:
        sleep_locked_states.append(sdk_semaphore.locked())

    monkeypatch.setattr(
        "meraki_dashboard_exporter.core.api_facade.asyncio.sleep",
        tracked_sleep,
    )
    retry_facade = MerakiApiFacade(
        settings=settings,
        rate_limiter=_counting_limiter(),
        sdk_semaphore=sdk_semaphore,
    )

    attempts = 0

    def flaky_get_orgs() -> list[dict[str, str]]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise APIError(
                {"tags": ["organizations"], "operation": "getOrganizations"},
                _FakePageResponse(429, {"errors": ["throttled"]}, {}),
            )
        return [{"id": "org-1"}]

    flaky_get_orgs.__name__ = "getOrganizations"
    assert await retry_facade.call(flaky_get_orgs, expect=list) == [{"id": "org-1"}]
    assert sleep_locked_states == [False]
