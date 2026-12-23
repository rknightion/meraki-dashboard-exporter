"""Gate-semantics tests for #629 on the MX device lane.

MX_UPLINK_STATUS: a SUCCESSFUL fetch that returns an empty list (org with no MX
uplinks) marks the group ran, so the gate closes and the org stops re-fetching
every cycle. Only a real failure leaves the gate open.

The lane reaches the scheduler through ``self.parent._*`` on the owning
``DeviceCollector``, so these tests drive a real ``DeviceCollector`` with a
controllable fake scheduler. The switch lane is in ``test_ms_behaviour``.
"""

from __future__ import annotations

from typing import Any

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName
from tests.helpers.base import BaseCollectorTest


class _FakeScheduler:
    """Minimal scheduler double: controls gates, intervals, ttl; records marks."""

    def __init__(
        self,
        run_map: dict[EndpointGroupName, bool] | None = None,
        interval_map: dict[EndpointGroupName, float] | None = None,
        ttl: float = 777.0,
    ) -> None:
        """Store the gate/interval maps and the fixed ttl value."""
        self.run_map = run_map or {}
        self.interval_map = interval_map or {}
        self.ttl = ttl
        self.marked: list[EndpointGroupName] = []

    def should_run(self, group: EndpointGroupName, now: float | None = None) -> bool:
        """Return the configured gate decision (default True)."""
        return self.run_map.get(group, True)

    def mark_ran(self, group: EndpointGroupName, now: float | None = None) -> None:
        """Record that a group was marked as having run."""
        self.marked.append(group)

    def interval_for(self, group: EndpointGroupName) -> float:
        """Return the configured interval for a group (default 300s)."""
        return self.interval_map.get(group, 300.0)

    def ttl_seconds_for(self, group: EndpointGroupName) -> float:
        """Return the fixed ttl for any group."""
        return self.ttl

    def register_groups(self, groups: Any) -> None:  # pragma: no cover - unused
        """No-op to satisfy the scheduler protocol."""

    def resolve(self, shape: Any) -> None:  # pragma: no cover - unused
        """No-op to satisfy the scheduler protocol."""


class _MXGateBase(BaseCollectorTest):
    """Shared helpers for MX gate tests driven via a real DeviceCollector."""

    collector_class = DeviceCollector

    def _device_collector(
        self, mock_api, settings, isolated_registry, inventory, scheduler
    ) -> DeviceCollector:
        """Build a DeviceCollector wired to the given fake scheduler."""
        return DeviceCollector(
            api=mock_api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            scheduler=scheduler,  # type: ignore[arg-type]
        )


class TestMXUplinkStatusEmptySuccess(_MXGateBase):
    """MX_UPLINK_STATUS marks ran on successful-empty; not on failure."""

    def _mx_collector(self, mock_api, settings, isolated_registry, inventory, sched):
        dc = self._device_collector(mock_api, settings, isolated_registry, inventory, sched)
        # The overview aggregate rides the same method; gate it off so these
        # tests exercise only the MX_UPLINK_STATUS path.
        return dc

    async def test_empty_success_marks_ran(
        self, mock_api, settings, isolated_registry, inventory
    ) -> None:
        """A successful fetch returning [] marks the group ran (gate closes)."""
        sched = _FakeScheduler({
            EndpointGroupName.MX_UPLINK_STATUS: True,
            EndpointGroupName.MX_UPLINKS_OVERVIEW: False,
        })
        dc = self._mx_collector(mock_api, settings, isolated_registry, inventory, sched)
        mock_api.appliance.getOrganizationApplianceUplinkStatuses.return_value = []

        await dc.mx_collector.collect_uplink_statuses("org1", "Org", {})

        mock_api.appliance.getOrganizationApplianceUplinkStatuses.assert_called_once()
        assert EndpointGroupName.MX_UPLINK_STATUS in sched.marked

    async def test_nonempty_success_marks_ran(
        self, mock_api, settings, isolated_registry, inventory
    ) -> None:
        """A successful fetch with data also marks the group ran (regression guard)."""
        sched = _FakeScheduler({
            EndpointGroupName.MX_UPLINK_STATUS: True,
            EndpointGroupName.MX_UPLINKS_OVERVIEW: False,
        })
        dc = self._mx_collector(mock_api, settings, isolated_registry, inventory, sched)
        mock_api.appliance.getOrganizationApplianceUplinkStatuses.return_value = [
            {
                "serial": "Q2XX-1",
                "networkId": "net1",
                "model": "MX",
                "uplinks": [{"interface": "wan1", "status": "active"}],
            }
        ]

        await dc.mx_collector.collect_uplink_statuses("org1", "Org", {})

        assert EndpointGroupName.MX_UPLINK_STATUS in sched.marked

    async def test_total_failure_does_not_mark_ran(
        self, mock_api, settings, isolated_registry, inventory
    ) -> None:
        """A real fetch failure (returns None) leaves the gate open (not marked)."""
        sched = _FakeScheduler({
            EndpointGroupName.MX_UPLINK_STATUS: True,
            EndpointGroupName.MX_UPLINKS_OVERVIEW: False,
        })
        dc = self._mx_collector(mock_api, settings, isolated_registry, inventory, sched)
        mock_api.appliance.getOrganizationApplianceUplinkStatuses.side_effect = Exception(
            "Connection error"
        )

        await dc.mx_collector.collect_uplink_statuses("org1", "Org", {})

        assert EndpointGroupName.MX_UPLINK_STATUS not in sched.marked
