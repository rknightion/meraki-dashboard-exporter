"""Contracts for explicit endpoint-group outcomes (#733)."""
# ruff: noqa: D103

from __future__ import annotations

from collections.abc import Mapping
from unittest.mock import MagicMock

import pytest
from prometheus_client import REGISTRY, CollectorRegistry

from meraki_dashboard_exporter.core.collector import MetricCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.scheduler import (
    EndpointGroup,
    EndpointGroupName,
    EndpointGroupVerdict,
    EndpointScheduler,
)
from tests.helpers.base import BaseCollectorTest
from tests.helpers.inventory import empty_inventory


class _VerdictCollector(MetricCollector):
    outcomes: Mapping[EndpointGroupName, EndpointGroupVerdict] = {}
    endpoint_groups = tuple(
        EndpointGroup(name=name, priority=3, floor_seconds=300, cost_fn=lambda s: 1.0)
        for name in (EndpointGroupName.CLIENTS_LIST, EndpointGroupName.CLIENTS_APP_USAGE)
    )

    def _initialize_metrics(self) -> None:
        pass

    async def _collect_impl(self) -> None:
        for group, outcome in self.outcomes.items():
            if not self._should_run_group(group):
                continue
            if outcome is EndpointGroupVerdict.SUCCEEDED:
                self._mark_group_ran(group)
            elif outcome is EndpointGroupVerdict.NOT_APPLICABLE:
                self._mark_group_not_applicable(group)


def _collector(
    settings: Settings,
    registry: CollectorRegistry,
    outcomes: Mapping[EndpointGroupName, EndpointGroupVerdict],
) -> _VerdictCollector:
    scheduler = EndpointScheduler(settings, MagicMock())
    scheduler.register_groups(_VerdictCollector.endpoint_groups)
    collector = _VerdictCollector(
        api=MagicMock(),
        settings=settings,
        inventory=empty_inventory(),
        registry=registry,
        scheduler=scheduler,
    )
    collector.outcomes = outcomes
    return collector


def _failures(group: EndpointGroupName) -> float:
    return (
        REGISTRY.get_sample_value(
            "meraki_exporter_scheduler_group_failures_total", {"group": str(group)}
        )
        or 0.0
    )


def _succeeded(collector: _VerdictCollector, group: EndpointGroupName) -> bool:
    assert collector.scheduler is not None
    rows = {row["name"]: row for row in collector.scheduler.diagnostics()["groups"]}
    assert rows[str(group)]["attempts"] == 1
    return rows[str(group)]["last_success_timestamp_seconds"] is not None


class TestEndpointGroupVerdicts(BaseCollectorTest):
    """Explicit outcomes preserve scheduler group failure accounting."""

    @pytest.mark.asyncio
    async def test_not_applicable_group_never_records_a_failure(
        self, settings: Settings, isolated_registry: CollectorRegistry
    ) -> None:
        """An empty applicable scope closes without a failed endpoint attempt."""
        group = EndpointGroupName.CLIENTS_LIST
        collector = _collector(
            settings, isolated_registry, {group: EndpointGroupVerdict.NOT_APPLICABLE}
        )
        before = _failures(group)

        await collector.collect()

        assert _failures(group) == before
        assert not _succeeded(collector, group)

    @pytest.mark.asyncio
    async def test_partial_success_only_completes_the_successful_group(
        self, settings: Settings, isolated_registry: CollectorRegistry
    ) -> None:
        """One successful group can coexist with an inapplicable sibling."""
        done, empty = EndpointGroupName.CLIENTS_LIST, EndpointGroupName.CLIENTS_APP_USAGE
        collector = _collector(
            settings,
            isolated_registry,
            {done: EndpointGroupVerdict.SUCCEEDED, empty: EndpointGroupVerdict.NOT_APPLICABLE},
        )
        before = _failures(done), _failures(empty)

        await collector.collect()

        assert (_failures(done), _failures(empty)) == before
        assert _succeeded(collector, done)
        assert not _succeeded(collector, empty)

    @pytest.mark.asyncio
    async def test_swallowed_group_failure_is_recorded_once(
        self, settings: Settings, isolated_registry: CollectorRegistry
    ) -> None:
        """An attempt left open when the run ends counts as exactly one failure."""
        group = EndpointGroupName.CLIENTS_LIST
        collector = _collector(settings, isolated_registry, {group: EndpointGroupVerdict.ATTEMPTED})
        before = _failures(group)

        await collector.collect()
        await collector.collect()  # not due yet: the closed attempt is not counted again

        assert _failures(group) == before + 1
        assert not _succeeded(collector, group)
