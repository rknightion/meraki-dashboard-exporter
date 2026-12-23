"""One record per endpoint-group attempt, seen from the collector and its loop.

These drive the real scheduler through a collector run on a fake clock, because
the faults they guard against sat between the two: a run that never reached a
group, a run that was cancelled, a forced run, and a shed group.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from prometheus_client import REGISTRY, CollectorRegistry
from pydantic import SecretStr

from meraki_dashboard_exporter.app import ExporterApp
from meraki_dashboard_exporter.core.collector import MetricCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import MerakiSettings
from meraki_dashboard_exporter.core.scheduler import (
    EndpointGroup,
    EndpointGroupName,
    EndpointScheduler,
    OrgShape,
)
from tests.helpers.inventory import empty_inventory

FAST = EndpointGroupName.DEVICE_AVAILABILITY
SLOW = EndpointGroupName.NH_DATA_RATES
FAST_INTERVAL = 120.0
SLOW_INTERVAL = 1800.0
FAILURE_RETRY = 300.0


class _Clock:
    """Hand-cranked clock standing in for the scheduler's and collector's ``time``."""

    def __init__(self) -> None:
        self.now = 10_000.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """Replace the clock the scheduler and the collector base read."""
    fake = _Clock()
    monkeypatch.setattr("meraki_dashboard_exporter.core.scheduler.time", fake)
    monkeypatch.setattr("meraki_dashboard_exporter.core.collector.time", fake)
    return fake


@pytest.fixture
def exporter_settings() -> Settings:
    """Minimal real settings."""
    return Settings(
        meraki=MerakiSettings(
            api_key=SecretStr("test_api_key_at_least_30_characters_long"),
            org_id="123456",
        ),
    )


def _shape(**counts: int) -> OrgShape:
    fields = dict.fromkeys(
        (
            "network_count wireless_network_count switch_network_count appliance_network_count "
            "sensor_network_count camera_network_count cellular_network_count device_count "
            "ap_count switch_count appliance_count physical_mx_count camera_count sensor_count "
            "cellular_count"
        ).split(),
        0,
    )
    return OrgShape(org_id="123456", **{**fields, **counts})


def _scheduler(*, budget_rps: float = math.inf, slow_cost: float = 1.0) -> EndpointScheduler:
    """Real scheduler over one fast priority-1 group and one slow priority-3 group."""
    settings = SimpleNamespace(
        api=SimpleNamespace(
            rate_limit_requests_per_second=10.0,
            rate_limit_shared_fraction=1.0,
            model_fields_set=set(),
        ),
        collectors=SimpleNamespace(profile="full"),
        monitoring=SimpleNamespace(metric_ttl_multiplier=2.0),
        scheduler=SimpleNamespace(
            mode="adaptive",
            max_stretch_factor=1.0,
            failure_retry_seconds=FAILURE_RETRY,
        ),
    )
    limiter = SimpleNamespace(effective_rate_per_second=lambda: budget_rps)
    scheduler = EndpointScheduler(settings, limiter)  # type: ignore[arg-type]
    scheduler.register_groups(_groups(slow_cost))
    scheduler.resolve(_shape(network_count=1, device_count=1))
    return scheduler


def _groups(slow_cost: float = 1.0) -> tuple[EndpointGroup, ...]:
    return (
        EndpointGroup(name=FAST, priority=1, floor_seconds=FAST_INTERVAL, cost_fn=lambda s: 1.0),
        EndpointGroup(
            name=SLOW, priority=3, floor_seconds=SLOW_INTERVAL, cost_fn=lambda s: slow_cost
        ),
    )


Body = Callable[[MetricCollector], Awaitable[None]]


class _ScriptedCollector(MetricCollector):
    """Collector whose cycle body is supplied by the test."""

    body: Body
    endpoint_groups = _groups()

    def _initialize_metrics(self) -> None:
        pass

    async def _collect_impl(self) -> None:
        await self.body(self)


def _collector(settings: Settings, scheduler: EndpointScheduler, body: Body) -> MetricCollector:
    collector = _ScriptedCollector(
        api=MagicMock(),
        settings=settings,
        inventory=empty_inventory(),
        registry=CollectorRegistry(),
        scheduler=scheduler,
    )
    collector.body = body  # type: ignore[method-assign]
    return collector


def _count(kind: str, group: EndpointGroupName) -> float:
    return (
        REGISTRY.get_sample_value(
            f"meraki_exporter_scheduler_group_{kind}_total", {"group": str(group)}
        )
        or 0.0
    )


def _attempts(scheduler: EndpointScheduler, group: EndpointGroupName) -> int:
    rows = {row["name"]: row for row in scheduler.diagnostics()["groups"]}
    return int(rows[str(group)]["attempts"])


async def test_loop_waits_between_runs_while_the_device_list_fails(
    exporter_settings: Settings, clock: _Clock
) -> None:
    """A run that fails before any gate must not be repeated every second."""
    exporter = ExporterApp(exporter_settings)
    manager = exporter.collector_manager
    collector = manager.get_collector_by_name("DeviceCollector")
    assert collector is not None and collector.inventory is not None
    manager.scheduler.resolve(
        _shape(network_count=1, device_count=1, switch_network_count=1, switch_count=1)
    )
    collector.inventory.get_organizations = AsyncMock(  # type: ignore[method-assign]
        return_value=[{"id": "123456", "name": "Org"}]
    )
    collector.inventory.get_devices = AsyncMock(side_effect=RuntimeError("down"))  # type: ignore[method-assign]

    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock.now += seconds
        if len(waits) == 5:
            exporter._shutdown_event.set()

    exporter._interruptible_sleep = sleep  # type: ignore[method-assign]
    await asyncio.wait_for(
        exporter._collector_loop(collector, initial_run_completed=False), timeout=30
    )

    # device_availability is the fastest group: it sets the retry pace.
    assert waits == [pytest.approx(FAST_INTERVAL)] * 5


async def test_timed_out_run_closes_its_attempt_and_spaces_the_rest(
    exporter_settings: Settings, clock: _Clock
) -> None:
    """A timeout arrives as a cancellation, and still counts as one failure."""
    scheduler = _scheduler()

    async def hang(collector: MetricCollector) -> None:
        assert collector._should_run_group(SLOW)
        await asyncio.Event().wait()

    collector = _collector(exporter_settings, scheduler, hang)
    manager = ExporterApp(exporter_settings).collector_manager
    failures = _count("failures", SLOW)

    await manager._run_collector_with_timeout(collector, 0.05)

    assert _count("failures", SLOW) == failures + 1
    assert scheduler.seconds_until_due([SLOW]) == pytest.approx(FAILURE_RETRY)
    # Never reached, so no failure of its own, but the loop must not spin on it.
    assert _attempts(scheduler, FAST) == 0
    assert scheduler.seconds_until_due([FAST]) == pytest.approx(FAST_INTERVAL)


async def test_unreached_group_runs_on_any_earlier_wake(
    exporter_settings: Settings, clock: _Clock
) -> None:
    """Spacing an unreached group delays the loop's wake, never the group itself."""
    scheduler = _scheduler()

    async def fast_only(collector: MetricCollector) -> None:
        if collector._should_run_group(FAST):
            collector._mark_group_ran(FAST)

    await _collector(exporter_settings, scheduler, fast_only).collect()
    assert scheduler.seconds_until_due([SLOW]) == pytest.approx(FAILURE_RETRY)

    clock.now += 10
    assert scheduler.should_run(SLOW) is True


async def test_failure_during_a_long_run_is_due_again_at_once(
    exporter_settings: Settings, clock: _Clock
) -> None:
    """A group that was reached is spaced from its attempt, not from the end of the run."""
    scheduler = _scheduler()

    async def slow_failure(collector: MetricCollector) -> None:
        assert collector._should_run_group(FAST)
        clock.now += FAST_INTERVAL + 5

    await _collector(exporter_settings, scheduler, slow_failure).collect()

    assert scheduler.seconds_until_due([FAST]) == 0.0


async def test_forced_run_is_recorded_and_its_failure_is_retried_on_the_next_wake(
    exporter_settings: Settings, clock: _Clock
) -> None:
    """Forced runs count like any other; a failed first run is not held back."""
    scheduler = _scheduler()
    succeed = {FAST}

    async def fetch(collector: MetricCollector) -> None:
        for group in (FAST, SLOW):
            if collector._should_run_group(group) and group in succeed:
                collector._mark_group_ran(group)

    collector = _collector(exporter_settings, scheduler, fetch)
    attempts, failures = _count("attempts", SLOW), _count("failures", SLOW)

    collector._force_run = True
    await collector.collect()
    collector._force_run = False

    assert _count("attempts", SLOW) == attempts + 1
    assert _count("failures", SLOW) == failures + 1
    assert _attempts(scheduler, FAST) == 1

    # The first scheduled wake retries it; only then does the failure spacing hold.
    clock.now += 5
    await collector.collect()
    assert _count("attempts", SLOW) == attempts + 2
    clock.now += 5
    await collector.collect()
    assert _count("attempts", SLOW) == attempts + 2
    assert scheduler.seconds_until_due([SLOW]) == pytest.approx(FAILURE_RETRY - 5)


async def test_nothing_to_do_waits_the_normal_interval(
    exporter_settings: Settings, clock: _Clock
) -> None:
    """An empty scope is not a failure and is not retried at the failure pace."""
    scheduler = _scheduler()

    async def empty(collector: MetricCollector) -> None:
        if collector._should_run_group(SLOW):
            collector._mark_group_not_applicable(SLOW)

    failures = _count("failures", SLOW)
    await _collector(exporter_settings, scheduler, empty).collect()

    assert _count("failures", SLOW) == failures
    assert scheduler.seconds_until_due([SLOW]) == pytest.approx(SLOW_INTERVAL * 0.9)
    rows = {row["name"]: row for row in scheduler.diagnostics()["groups"]}
    assert rows[str(SLOW)]["last_success_timestamp_seconds"] is None


async def test_shed_group_counts_one_skip_per_missed_interval(
    exporter_settings: Settings, clock: _Clock
) -> None:
    """The published skip counter moves for a collector run, once per missed interval."""
    scheduler = _scheduler(budget_rps=0.1, slow_cost=10_000.0)
    assert scheduler.is_shed(SLOW)

    async def fetch(collector: MetricCollector) -> None:
        assert collector._should_run_group(SLOW) is False

    collector = _collector(exporter_settings, scheduler, fetch)
    skips = _count("skips", SLOW)

    await collector.collect()
    clock.now += FAST_INTERVAL
    await collector.collect()
    assert _count("skips", SLOW) == skips + 1

    clock.now += SLOW_INTERVAL
    await collector.collect()
    assert _count("skips", SLOW) == skips + 2
