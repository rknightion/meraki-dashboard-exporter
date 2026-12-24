"""The SSID firewall sweep through the manager and the device cycle (#290)."""

from __future__ import annotations

import asyncio
import time
from inspect import signature
from threading import Event
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from meraki.api.wireless import Wireless
from structlog.testing import capture_logs

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.collectors.manager import CollectorManager
from meraki_dashboard_exporter.core.api_facade import MerakiApiFacade
from meraki_dashboard_exporter.core.fanout_cursor import FanoutCursor
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName
from tests.helpers.base import BaseCollectorTest
from tests.helpers.mock_api import HTTPError

if TYPE_CHECKING:
    pass


async def _no_pacing_delay(*args, **kwargs) -> None:
    """Keep pacer delay out of the independently controlled SDK latency."""


class TestRealFirewallPath(BaseCollectorTest):
    """Exercise the real owner, facade, fetchers and registry with an SDK fake."""

    collector_class = DeviceCollector

    @staticmethod
    def _name_firewall_methods(api):
        for method in (
            Wireless.getNetworkWirelessSsids,
            Wireless.getNetworkWirelessSsidFirewallL3FirewallRules,
            Wireless.getNetworkWirelessSsidFirewallL7FirewallRules,
        ):
            setattr(api.wireless, method.__name__, MagicMock(__name__=method.__name__))

    @pytest.fixture
    def mock_api(self, mock_api_builder):
        """Give the firewall stubs their SDK names before configuring each response."""
        api = mock_api_builder.build()
        self._name_firewall_methods(api)
        return api

    @staticmethod
    def _device_manager(settings, mock_api_builder, allowed, monkeypatch):
        settings.collectors.enabled_collectors = {"device"}
        settings.network_filter.include_ids = allowed
        networks = ["excluded", *allowed]
        api = (
            mock_api_builder
            .with_organizations([{"id": "org", "name": "Org"}])
            .with_networks([
                {"id": network, "name": network, "productTypes": ["wireless"]}
                for network in networks
            ])
            .with_devices(
                [{"serial": "test-ap", "model": "MR46", "networkId": allowed[0]}], org_id="org"
            )
            .build()
        )
        TestRealFirewallPath._name_firewall_methods(api)
        api.wireless.getOrganizationWirelessDevicesEthernetStatuses = MagicMock(
            __name__="getOrganizationWirelessDevicesEthernetStatuses"
        )
        manager = CollectorManager(client=MagicMock(api=api), settings=settings)
        collector = manager.get_collector_by_class_name("DeviceCollector")
        assert isinstance(collector, DeviceCollector)

        monkeypatch.setattr(manager.rate_limiter, "acquire", _no_pacing_delay)
        return api, manager, collector

    @pytest.fixture
    async def sdk_clock(self, monkeypatch):
        """Provide a virtual clock for the synchronous SDK executor.

        Returns ``(pause_sdk, advance)``: ``pause_sdk(latency)`` elapses ``latency``
        virtual seconds while an SDK call is pending, and ``advance(seconds)`` moves
        the clock directly.
        """
        # Keep the real facade timeouts and SDK executor; elapse virtual seconds
        # one timer turn at a time while the synchronous SDK call is pending.
        loop = asyncio.get_running_loop()
        real_time = loop.time
        offset = 0
        monkeypatch.setattr(loop, "time", lambda: real_time() + offset)
        monkeypatch.setattr(
            "meraki_dashboard_exporter.collectors.devices.mr.firewall.monotonic", loop.time
        )

        def advance(seconds: int) -> None:
            nonlocal offset
            offset += seconds

        def pause_sdk(latency: int) -> None:
            complete = Event()

            def tick(remaining: int) -> None:
                if remaining:
                    advance(1)
                    loop.call_soon(tick, remaining - 1)
                else:
                    complete.set()

            loop.call_soon_threadsafe(tick, latency)
            assert complete.wait(2), "virtual SDK clock stopped"

        return pause_sdk, advance

    @pytest.mark.parametrize(("timeout", "sdk_latency"), [(30, 5), (240, 39)])
    async def test_cycle_yields_before_cap_and_resumes_unattempted_networks(
        self,
        settings,
        mock_api_builder,
        isolated_registry,
        monkeypatch,
        sdk_clock,
        timeout,
        sdk_latency,
    ) -> None:
        """Run the manager, device cycle and facade against a latency-controlled SDK."""
        settings.collectors.collector_timeout = timeout
        settings.api.per_fetch_deadline_seconds = timeout // 3
        allowed = [f"net-{n}" for n in range(6)]
        api, manager, collector = self._device_manager(
            settings, mock_api_builder, allowed, monkeypatch
        )
        pause_sdk, advance = sdk_clock
        latency = sdk_latency
        loop = asyncio.get_running_loop()
        discovered: list[str] = []
        sibling_times: list[float] = []

        def discover(network):
            discovered.append(network)
            pause_sdk(latency)
            return [{"number": 0, "name": "guest", "enabled": True}]

        def rules(network, number):
            pause_sdk(latency)
            return {"rules": []}

        def ethernet(*args, **kwargs):
            sibling_times.append(loop.time())
            return []

        api.wireless.getNetworkWirelessSsids.side_effect = discover
        api.wireless.getNetworkWirelessSsidFirewallL3FirewallRules.side_effect = rules
        api.wireless.getNetworkWirelessSsidFirewallL7FirewallRules.side_effect = rules
        api.wireless.getOrganizationWirelessDevicesEthernetStatuses.side_effect = ethernet

        started = loop.time()
        await manager.run_collector_once(collector)
        health = manager.collector_health["DeviceCollector"]
        assert health["total_successes"] == 1, "firewall consumed the manager's cycle cap"
        # The next group's real SDK fetch is reached while the manager still has time.
        assert len(sibling_times) == 1 and sibling_times[0] - started < timeout - 2
        assert 0 < len(discovered) < len(allowed)
        first = discovered.copy()
        assert set(first) <= set(allowed)
        assert (
            isolated_registry.get_sample_value(
                "io_m7kni_exporter_collector_errors_total",
                {"io_m7kni_exporter_collector_name": "DeviceCollector", "error_type": "timeout"},
            )
            is None
        )

        def collected_rules(network):
            return [
                isolated_registry.get_sample_value(
                    "meraki_mr_ssid_firewall_rules",
                    {"org_id": "org", "network_id": network, "ssid": "guest", "rule_type": kind},
                )
                for kind in ("L3", "L7")
            ]

        assert collected_rules(first[0]) == [0, 0]
        latency = 0
        await manager.run_collector_once(collector)
        assert health["total_successes"] == 2
        assert sorted(discovered) == sorted(allowed)
        for network in set(allowed) - set(first):
            assert collected_rules(network) == [0, 0]

        # An interrupted pair was not declared fresh; it can complete after the
        # incomplete-attempt spacing without rediscovering already-fresh networks.
        advance(settings.scheduler.failure_retry_seconds + 1)
        await manager.run_collector_once(collector)
        assert health["total_successes"] == 3
        assert sorted(discovered) == sorted(allowed)
        assert all(collected_rules(network) == [0, 0] for network in allowed)

    async def test_rule_pair_split_across_device_cycles(
        self, settings, mock_api_builder, isolated_registry, monkeypatch, sdk_clock
    ) -> None:
        """Both fetches fit their own deadline, but never fit the same firewall window."""
        settings.collectors.collector_timeout = 30
        settings.api.per_fetch_deadline_seconds = 20
        api, manager, collector = self._device_manager(
            settings, mock_api_builder, ["net"], monkeypatch
        )
        pause_sdk, advance = sdk_clock
        calls = []

        def rules(kind, network, number):
            calls.append((kind, network, number))
            pause_sdk(13)
            return {"rules": []}

        api.wireless.getNetworkWirelessSsids.return_value = [{"number": 0, "enabled": True}]
        api.wireless.getNetworkWirelessSsidFirewallL3FirewallRules.side_effect = lambda n, s: rules(
            "L3", n, s
        )
        api.wireless.getNetworkWirelessSsidFirewallL7FirewallRules.side_effect = lambda n, s: rules(
            "L7", n, s
        )

        def sample(kind):
            return isolated_registry.get_sample_value(
                "meraki_mr_ssid_firewall_rules",
                {"org_id": "org", "network_id": "net", "ssid": "0", "rule_type": kind},
            )

        await manager.run_collector_once(collector)
        assert calls == [("L3", "net", "0"), ("L7", "net", "0")]
        assert (sample("L3"), sample("L7")) == (0, None)
        calls.clear()
        advance(settings.scheduler.failure_retry_seconds + 1)
        await manager.run_collector_once(collector)
        assert calls == [("L7", "net", "0")]
        assert (sample("L3"), sample("L7")) == (0, 0)
        assert manager.collector_health["DeviceCollector"]["total_successes"] == 2

    @pytest.mark.parametrize(
        ("call_budget", "passes"), [(3, 12), (30, 1)], ids=["bounded", "ample"]
    )
    async def test_sweep_fetches_and_emits_each_enabled_ssid(
        self, collector, mock_api, settings, isolated_registry, call_budget, passes
    ) -> None:
        """Complete the wireless fleet within budget, without fetching disabled SSIDs."""
        # Half of the two-second deadline gives one second of the configured API rate.
        settings.api.per_fetch_deadline_seconds = 2
        settings.api.rate_limit_requests_per_second = call_budget
        settings.api.rate_limit_shared_fraction = 1
        rows = {
            "net-0": [(0, True), (1, True), (2, True), (3, False)],
            "net-1": [(0, True)],
            "net-2": [],
            "net-3": [(0, False), (1, True)],
        }
        networks = [{"id": network, "productTypes": ["wireless"]} for network in rows] + [
            {"id": "wired", "productTypes": ["switch"]}
        ]
        calls: list[tuple[str, str, str]] = []

        def discover(network: str):
            calls.append(("discovery", network, ""))
            return [
                {"number": n, "name": f"ssid-{n}", "enabled": enabled}
                for n, enabled in rows.get(network, ())
            ]

        def l3(network: str, number: str):
            calls.append(("L3", network, number))
            return {"rules": [], "allowLanAccess": True}

        def l7(network: str, number: str):
            calls.append(("L7", network, number))
            return {"rules": []}

        def sdk_call(method, respond):
            # Bind as the installed SDK would, without invoking it or requiring positional calls.
            sdk_signature = signature(method)

            def call(*args, **kwargs):
                bound = sdk_signature.bind(None, *args, **kwargs)
                return respond(*bound.args[1:], **bound.kwargs)

            return call

        for method, respond in (
            (Wireless.getNetworkWirelessSsids, discover),
            (Wireless.getNetworkWirelessSsidFirewallL3FirewallRules, l3),
            (Wireless.getNetworkWirelessSsidFirewallL7FirewallRules, l7),
        ):
            getattr(mock_api.wireless, method.__name__).side_effect = sdk_call(method, respond)
        for _ in range(passes):
            before = len(calls)
            await collector.mr_collector.firewall.collect_ssid_firewall("org", "Org", networks)
            assert len(calls) - before <= call_budget

        expected_rules = {
            (kind, network, str(number))
            for network, number in [
                ("net-0", 0),
                ("net-0", 1),
                ("net-0", 2),
                ("net-1", 0),
                ("net-3", 1),
            ]
            for kind in ("L3", "L7")
        }
        expected_discoveries = [("discovery", network, "") for network in rows]
        assert sorted(calls) == sorted([*expected_discoveries, *expected_rules])
        samples = {
            (sample.labels["network_id"], sample.labels["ssid"], sample.labels["rule_type"])
            for metric in isolated_registry.collect()
            if metric.name == "meraki_mr_ssid_firewall_rules"
            for sample in metric.samples
        }
        assert samples == {
            (network, f"ssid-{number}", kind) for kind, network, number in expected_rules
        }

    @pytest.mark.parametrize(
        ("failed_stage", "error_type"), [("discovery", "timeout"), ("rules", "api_rate_limit")]
    )
    async def test_failed_item_records_owner_error_and_healthy_sibling_progresses(
        self, collector, mock_api, settings, isolated_registry, failed_stage, error_type
    ) -> None:
        """A swallowed item failure remains visible without starving other networks."""
        settings.api.per_fetch_deadline_seconds = 2
        settings.api.rate_limit_requests_per_second = 10
        settings.api.rate_limit_shared_fraction = 1
        networks = [{"id": n, "productTypes": ["wireless"]} for n in ("bad", "good")]

        class ThrottledError(Exception):
            status = 429

        def discover(network):
            if network == "bad" and failed_stage == "discovery":
                raise TimeoutError("fetch timed out")
            return [{"number": 0, "name": "guest", "enabled": True}]

        def l3(network, number):
            if network == "bad" and failed_stage == "rules":
                raise ThrottledError("busy")
            return {"rules": []}

        mock_api.wireless.getNetworkWirelessSsids.side_effect = discover
        mock_api.wireless.getNetworkWirelessSsidFirewallL3FirewallRules.side_effect = l3
        mock_api.wireless.getNetworkWirelessSsidFirewallL7FirewallRules.return_value = {"rules": []}
        await collector.mr_collector.firewall.collect_ssid_firewall("org", "Org", networks)
        assert (
            isolated_registry.get_sample_value(
                "meraki_mr_ssid_firewall_rules",
                {"org_id": "org", "network_id": "good", "ssid": "guest", "rule_type": "L7"},
            )
            == 0
        )
        assert (
            isolated_registry.get_sample_value(
                "io_m7kni_exporter_collector_errors_total",
                {"io_m7kni_exporter_collector_name": "DeviceCollector", "error_type": error_type},
            )
            == 1
        )

    @pytest.mark.parametrize("status", [402, 404])
    async def test_unavailable_discovery_is_empty_and_quiet(
        self, collector, mock_api, settings, isolated_registry, monkeypatch, status
    ) -> None:
        """Expected unavailability is a normal empty sweep, not a failed retry."""
        now = 100.0
        monkeypatch.setattr(
            "meraki_dashboard_exporter.collectors.devices.mr.firewall.monotonic", lambda: now
        )
        settings.scheduler.failure_retry_seconds = 60
        networks = [{"id": n, "productTypes": ["wireless"]} for n in ("unlicensed", "broken")]
        calls: list[str] = []

        def discover(network):
            calls.append(network)
            if network == "unlicensed":
                raise HTTPError("Feature unavailable", status)
            raise HTTPError(f"Server failure referring to {status}", 500)

        mock_api.wireless.getNetworkWirelessSsids.side_effect = discover
        firewall = collector.mr_collector.firewall
        with capture_logs() as logs:
            await firewall.collect_ssid_firewall("org", "Org", networks)
        assert calls == ["unlicensed", "broken"]
        errors = {
            sample.labels["error_type"]: sample.value
            for metric in isolated_registry.collect()
            if metric.name == "io_m7kni_exporter_collector_errors"
            for sample in metric.samples
            if sample.name == "io_m7kni_exporter_collector_errors_total"
            and sample.labels["io_m7kni_exporter_collector_name"] == "DeviceCollector"
        }
        assert errors == {"api_server_error": 1}
        # The inner API logger and the outer sweep must both avoid error noise.
        noisy = [log for log in logs if log["log_level"] in {"error", "warning", "exception"}]
        assert {log.get("network_id") for log in noisy} == {"broken"}
        attempts = MerakiApiFacade.requests_total().collect()[0].samples
        assert any(
            sample.name.endswith("_total")
            and sample.labels
            == {
                "endpoint": "getNetworkWirelessSsids",
                "method": "GET",
                "status_code": str(status),
            }
            and sample.value == 1
            for sample in attempts
        )

        now += 61
        await firewall.collect_ssid_firewall("org", "Org", networks)
        assert calls == ["unlicensed", "broken", "broken"]

    async def test_fetch_deadline_isolated_from_healthy_sibling(
        self, collector, mock_api, settings, isolated_registry
    ) -> None:
        """A slow first fetch times out per item rather than aborting the sweep."""
        settings.api.per_fetch_deadline_seconds = 1
        settings.api.rate_limit_requests_per_second = 10
        settings.api.rate_limit_shared_fraction = 1

        def discover(network):
            if network == "bad":
                time.sleep(1.2)
            return [{"number": 0, "name": "guest", "enabled": True}]

        mock_api.wireless.getNetworkWirelessSsids.side_effect = discover
        mock_api.wireless.getNetworkWirelessSsidFirewallL3FirewallRules.return_value = {"rules": []}
        mock_api.wireless.getNetworkWirelessSsidFirewallL7FirewallRules.return_value = {"rules": []}
        networks = [{"id": n, "productTypes": ["wireless"]} for n in ("bad", "good")]
        await collector.mr_collector.firewall.collect_ssid_firewall("org", "Org", networks)
        assert (
            isolated_registry.get_sample_value(
                "io_m7kni_exporter_collector_errors_total",
                {"io_m7kni_exporter_collector_name": "DeviceCollector", "error_type": "timeout"},
            )
            == 1
        )
        assert (
            isolated_registry.get_sample_value(
                "meraki_mr_ssid_firewall_rules",
                {"org_id": "org", "network_id": "good", "ssid": "guest", "rule_type": "L7"},
            )
            == 0
        )

    async def test_planning_work_scales_with_fleet_not_fleet_times_budget(
        self, collector, mock_api, settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Count real cursor inputs while a large first sweep makes bounded progress."""
        settings.api.per_fetch_deadline_seconds = 20
        settings.api.rate_limit_requests_per_second = 3
        settings.api.rate_limit_shared_fraction = 1
        networks = [{"id": f"net-{n}", "productTypes": ["wireless"]} for n in range(40)]
        mock_api.wireless.getNetworkWirelessSsids.return_value = [{"number": 0, "enabled": True}]
        mock_api.wireless.getNetworkWirelessSsidFirewallL3FirewallRules.return_value = {"rules": []}
        mock_api.wireless.getNetworkWirelessSsidFirewallL7FirewallRules.return_value = {"rules": []}
        original = FanoutCursor.select
        scanned = [0]

        def count_select(cursor, keys, **kwargs):
            scanned[0] += len(keys)
            return original(cursor, keys, **kwargs)

        monkeypatch.setattr(FanoutCursor, "select", count_select)
        await collector.mr_collector.firewall.collect_ssid_firewall("org", "Org", networks)
        assert mock_api.wireless.getNetworkWirelessSsidFirewallL7FirewallRules.call_count > 0
        assert scanned[0] <= 2 * len(networks) + 30

    async def test_failed_refresh_does_not_renew_stale_rules(
        self, collector, mock_api, settings, isolated_registry, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed refresh blocks stale rules until discovery recovers with changed SSIDs."""
        now = [100.0]
        monkeypatch.setattr(
            "meraki_dashboard_exporter.collectors.devices.mr.firewall.monotonic", lambda: now[0]
        )
        settings.api.per_fetch_deadline_seconds = 20
        settings.api.rate_limit_requests_per_second = 2
        settings.api.rate_limit_shared_fraction = 1
        networks = [{"id": n, "productTypes": ["wireless"]} for n in ("bad", "good")]
        mode = ["initial"]
        calls: list[tuple[str, str, str]] = []

        def discover(network):
            calls.append(("discovery", network, ""))
            if network == "bad" and mode[0] == "failed":
                raise ValueError("offline")
            if network == "bad" and mode[0] == "recovered":
                return [
                    {"number": 0, "name": "old", "enabled": False},
                    {"number": 1, "name": "new", "enabled": True},
                ]
            return [{"number": 0, "name": "old", "enabled": True}]

        def l3(network, number):
            calls.append(("L3", network, number))
            return {"rules": [], "allowLanAccess": True}

        def l7(network, number):
            calls.append(("L7", network, number))
            return {"rules": []}

        mock_api.wireless.getNetworkWirelessSsids.side_effect = discover
        mock_api.wireless.getNetworkWirelessSsidFirewallL3FirewallRules.side_effect = l3
        mock_api.wireless.getNetworkWirelessSsidFirewallL7FirewallRules.side_effect = l7
        firewall = collector.mr_collector.firewall
        await firewall.collect_ssid_firewall("org", "Org", networks)
        assert ("L7", "bad", "0") in calls
        calls.clear()
        mode[0] = "failed"
        now[0] += 901
        await firewall.collect_ssid_firewall("org", "Org", networks)
        await firewall.collect_ssid_firewall("org", "Org", networks)
        assert ("discovery", "bad", "") in calls
        assert not any(kind in {"L3", "L7"} and network == "bad" for kind, network, _ in calls)
        assert ("L7", "good", "0") in calls
        calls.clear()
        mode[0] = "recovered"
        now[0] += 301
        await firewall.collect_ssid_firewall("org", "Org", networks)
        assert ("L7", "bad", "1") in calls
        assert ("L7", "bad", "0") not in calls
        assert (
            isolated_registry.get_sample_value(
                "meraki_mr_ssid_firewall_rules",
                {"org_id": "org", "network_id": "bad", "ssid": "new", "rule_type": "L7"},
            )
            == 0
        )

    async def test_l3_refreshes_while_l7_keeps_failing(
        self, collector, mock_api, settings, isolated_registry, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failing L7 endpoint must not stop healthy L3 series from refreshing."""
        now = [100.0]
        monkeypatch.setattr(
            "meraki_dashboard_exporter.collectors.devices.mr.firewall.monotonic", lambda: now[0]
        )
        settings.api.per_fetch_deadline_seconds = 20
        settings.api.rate_limit_requests_per_second = 2
        settings.api.rate_limit_shared_fraction = 1
        networks = [{"id": "net", "productTypes": ["wireless"]}]
        calls: list[str] = []

        mock_api.wireless.getNetworkWirelessSsids.return_value = [
            {"number": 0, "name": "corp", "enabled": True}
        ]

        def l3(network, number):
            calls.append("L3")
            return {"rules": [], "allowLanAccess": True}

        def l7(network, number):
            calls.append("L7")
            raise ValueError("l7 offline")

        mock_api.wireless.getNetworkWirelessSsidFirewallL3FirewallRules.side_effect = l3
        mock_api.wireless.getNetworkWirelessSsidFirewallL7FirewallRules.side_effect = l7
        firewall = collector.mr_collector.firewall
        interval = float(firewall.parent._group_interval(EndpointGroupName.MR_SSID_FIREWALL))

        await firewall.collect_ssid_firewall("org", "Org", networks)
        assert calls == ["L3", "L7"]
        calls.clear()

        # A retry soon after the failure resumes at L7 without repeating L3.
        now[0] += settings.scheduler.failure_retry_seconds + 1
        assert now[0] - 100.0 < interval
        await firewall.collect_ssid_firewall("org", "Org", networks)
        assert calls == ["L7"]
        calls.clear()

        # Once the checkpointed L3 is older than the sweep interval, L3 refreshes
        # again before L7 so its series do not expire behind the L7 failure.
        now[0] += interval + 1
        await firewall.collect_ssid_firewall("org", "Org", networks)
        assert calls == ["L3", "L7"]
        calls.clear()

        # The refreshed L3 checkpoint resumes at L7 again on the next retry.
        now[0] += settings.scheduler.failure_retry_seconds + 1
        await firewall.collect_ssid_firewall("org", "Org", networks)
        assert calls == ["L7"]
