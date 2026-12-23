"""Integration regression tests proving the network filter covers all paths.

Each test pins one collector's network-fetch path to go through inventory
(or to apply NetworkFilter on a fallback). If any future refactor
re-introduces a direct SDK call that bypasses the filter, these tests
fail fast.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

pytestmark = pytest.mark.asyncio


async def test_network_health_uses_inventory() -> None:
    """NetworkHealthCollector._fetch_networks_for_health goes via inventory."""
    from meraki_dashboard_exporter.collectors.network_health import (
        NetworkHealthCollector,
    )

    collector = NetworkHealthCollector.__new__(NetworkHealthCollector)
    collector.inventory = AsyncMock()
    collector.inventory.get_networks.return_value = [{"id": "L_1", "name": "x"}]
    collector._track_api_call = MagicMock()

    result = await collector._fetch_networks_for_health("ORG")

    collector.inventory.get_networks.assert_awaited_once_with("ORG")
    assert result == [{"id": "L_1", "name": "x"}]


async def test_device_poe_uses_inventory() -> None:
    """DeviceCollector._fetch_networks_for_poe goes via inventory."""
    from meraki_dashboard_exporter.collectors.device import DeviceCollector

    collector = DeviceCollector.__new__(DeviceCollector)
    collector.inventory = AsyncMock()
    collector.inventory.get_networks.return_value = [{"id": "L_1", "name": "x"}]

    result = await collector._fetch_networks_for_poe("ORG")

    collector.inventory.get_networks.assert_awaited_once_with("ORG")
    assert result == [{"id": "L_1", "name": "x"}]


async def test_ms_stp_uses_parent_inventory() -> None:
    """MSCollector.collect_stp_priorities fetches via parent.inventory."""
    from meraki_dashboard_exporter.collectors.devices.ms import MSCollector

    collector = MSCollector.__new__(MSCollector)
    parent = MagicMock()
    parent.inventory = AsyncMock()
    # Return a network list that contains no switches so the rest of the
    # method short-circuits and we only verify the network fetch path.
    parent.inventory.get_networks.return_value = []
    collector.parent = parent
    # F-037 gates collect_stp_priorities on the SLOW cadence; satisfy the gate
    # (fresh instance, never collected) so the network-fetch path runs. The
    # interval now comes from the scheduler's MS_STP group (#617, floor 900s).
    collector.settings = MagicMock()
    parent._group_interval = MagicMock(return_value=900.0)
    parent._group_ttl_seconds = MagicMock(return_value=None)
    collector._last_stp_collection = 0.0

    await collector.collect_stp_priorities("ORG", "Org Name", device_lookup={})

    # #292/#293/#295 fold: collect_stp_priorities now also invokes
    # collect_dhcp_security (#292 rogue DHCP + #293 DAI) and
    # collect_link_aggregations (#295) from this same per-org call site, and each
    # independently fetches networks via the CACHED
    # self.parent.inventory.get_networks(org_id). That is 3 awaits total
    # (dhcp-security + LACP + STP), all keyed by the same org; get_networks is
    # cached so the extra awaits are harmless.
    assert parent.inventory.get_networks.await_count == 3
    for call in parent.inventory.get_networks.await_args_list:
        assert call.args == ("ORG",)


class TestSsidUsage(CollectorBehaviourTest):
    """The SSID usage gauges are per organisation and SSID."""

    collector_class = DeviceCollector

    async def test_mr_ssid_usage_does_not_fetch_per_network(
        self, collector: DeviceCollector, dashboard: FakeDashboard, published: PublishedMetrics
    ) -> None:
        """One request answers for every network (F-035), and the total is not repeated (F-082)."""
        operation = "getOrganizationSummaryTopSsidsByUsage"
        usage = {"total": 100.0, "downstream": 60.0, "upstream": 40.0, "percentage": 75.0}
        dashboard.reply(
            operation, [{"name": "Corp", "usage": usage, "clients": {"counts": {"total": 3}}}]
        )

        await collector.mr_collector.collect_ssid_usage("1", "Org Name")

        assert [request.operation for request in dashboard.requests] == [operation]
        # org_name lives on meraki_org_info (#534), and there is never a network label.
        key = frozenset({"org_id": "1", "ssid": "Corp"}.items())
        megabyte = 1024 * 1024
        assert published.series("meraki_mr_ssid_usage_total_bytes") == {key: 100 * megabyte}
        assert published.series("meraki_mr_ssid_usage_downstream_bytes") == {key: 60 * megabyte}
        assert published.series("meraki_mr_ssid_usage_upstream_bytes") == {key: 40 * megabyte}
        assert published.series("meraki_mr_ssid_usage_percent") == {key: 75}
        assert published.series("meraki_mr_ssid_client_count") == {key: 3}
