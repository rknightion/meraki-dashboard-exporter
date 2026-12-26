"""What the exporter publishes for wireless access points, taken from the Meraki API pages.

Operation pages are under https://developer.cisco.com/meraki/api-v1/, for example
get-organization-wireless-devices-ethernet-statuses. "Metrics page" means docs/metrics/metrics.md and
"recorded" means a real response in tests/harness/corpus.
"""

from __future__ import annotations

import asyncio
import copy
import time
from typing import Any
from unittest.mock import AsyncMock

import pytest
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter  # noqa: PLC2701
from prometheus_client import REGISTRY, CollectorRegistry

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.core.api_facade import MerakiApiFacade
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.otel_data_logs import DataLogEmitter
from meraki_dashboard_exporter.core.scheduler import (
    EndpointGroupName,
    EndpointScheduler,
    OrgShape,
)
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

AP = "Q2XX-0000-0001"
AP2 = "Q2XX-0000-0002"
AP3 = "Q2XX-0000-0003"

CLIENTS = "getOrganizationWirelessClientsOverviewByDevice"
CONNECTIONS = "getNetworkWirelessDevicesConnectionStats"
ETHERNET = "getOrganizationWirelessDevicesEthernetStatuses"
LOSS = "getOrganizationWirelessDevicesPacketLossByDevice"
NETWORK_LOSS = "getOrganizationWirelessDevicesPacketLossByNetwork"
CLIENT_LOSS = "getOrganizationWirelessDevicesPacketLossByClient"
CPU = "getOrganizationWirelessDevicesSystemCpuLoadHistory"
MODES = "getOrganizationWirelessDevicesPowerModeHistory"
RADIOS = "getOrganizationWirelessSsidsStatusesByDevice"
SSID_USAGE = "getOrganizationSummaryTopSsidsByUsage"
PROFILES = "getOrganizationWirelessRfProfilesAssignmentsByDevice"
CONTROLLERS = "getOrganizationWirelessDevicesWirelessControllersByDevice"
SSIDS = "getNetworkWirelessSsids"
L3 = "getNetworkWirelessSsidFirewallL3FirewallRules"
L7 = "getNetworkWirelessSsidFirewallL7FirewallRules"
SIGNAL = "getNetworkWirelessSignalQualityHistory"
NETWORK_CLIENTS = "getNetworkClients"

ERRORS = "io_m7kni_exporter_collector_errors_total"

# The body the SDK returns when its retries run out.
EXHAUSTED = {"errors": ["Reached retry limit"]}


def device(
    serial: str = AP, model: str = "MR56", network: str = "N_1", tags: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Build one getOrganizationDevices row for an access point."""
    return {
        "serial": serial,
        "model": model,
        "productType": "wireless",
        "networkId": network,
        "name": f"AP {serial[-1]}",
        "mac": "02:00:00:00:00:01",
        "tags": list(tags),
    }


def items(*rows: dict[str, Any]) -> dict[str, Any]:
    """Wrap rows as the operations that answer {"items": [...], "meta": ...} do."""
    return {
        "items": list(rows),
        "meta": {"counts": {"items": {"total": len(rows), "remaining": 0}}},
    }


# A valid answer with nothing in it, for every wireless operation.
EMPTY: dict[str, Any] = {
    CLIENTS: items(),
    CONNECTIONS: [],
    ETHERNET: [],
    LOSS: [],
    NETWORK_LOSS: [],
    CPU: {"items": []},
    MODES: {"items": []},
    RADIOS: items(),
    SSID_USAGE: [],
    PROFILES: items(),
    CONTROLLERS: items(),
    SSIDS: [],
    L3: {"rules": [], "allowLanAccess": True},
    L7: {"rules": []},
    SIGNAL: [],
    CLIENT_LOSS: [],
    NETWORK_CLIENTS: [],
}


def serve(dashboard: FakeDashboard, *devices: dict[str, Any]) -> None:
    """Serve one organisation of online access points that have nothing to report."""
    rows = list(devices) or [device()]
    dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
    dashboard.reply(
        "getOrganizationNetworks",
        [
            {"id": item, "name": f"Site {item}", "productTypes": ["wireless"], "tags": []}
            for item in sorted({row["networkId"] for row in rows})
        ],
    )
    dashboard.reply("getOrganizationDevices", rows)
    dashboard.reply(
        "getOrganizationDevicesAvailabilities",
        [
            {
                "serial": row["serial"],
                "status": "online",
                "network": {"id": row["networkId"]},
                "tags": [],
            }
            for row in rows
        ],
    )
    dashboard.reply("getOrganizationDevicesSystemMemoryUsageHistoryByInterval", {"items": []})
    for operation, body in EMPTY.items():
        dashboard.reply(operation, body)


def labels(serial: str = AP, model: str = "MR56", network: str = "N_1", **extra: str) -> Any:
    """Return the label set the metrics page gives a series of one access point."""
    return frozenset(
        {
            "org_id": "1",
            "network_id": network,
            "serial": serial,
            "model": model,
            "device_type": model[:2],
            **extra,
        }.items()
    )


def failures(published: PublishedMetrics) -> float:
    """Add up the collector errors, whatever their type."""
    return sum(published.series(ERRORS).values())


def serials(published: PublishedMetrics, metric: str) -> set[str]:
    """Return the serials that have a series of this metric."""
    return {dict(key)["serial"] for key in published.series(metric)}


class WirelessBehaviour(CollectorBehaviourTest):
    """Runs the real device collector for an organisation of access points."""

    collector_class = DeviceCollector


class ExcludesNetwork(WirelessBehaviour):
    """Runs with MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS set, docs/config.md."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude network N_2."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", '["N_2"]')
        return Settings()


def client_row(serial: str = AP, online: Any = 7, network: str = "N_1") -> dict[str, Any]:
    """Build one client overview row."""
    return {
        "network": {"id": network},
        "serial": serial,
        "counts": {"byStatus": {"online": online}},
    }


class TestClients(WirelessBehaviour):
    """meraki_mr_clients_connected, from counts.byStatus.online."""

    async def test_count_and_labels(self, collector, dashboard, published) -> None:
        """An access point nobody uses reports 0 (recorded)."""
        serve(dashboard, device(), device(AP2, "CW9166I", "N_2"))
        dashboard.reply(CLIENTS, items(client_row(), client_row(AP2, 0, "N_2")))

        await collector.collect()

        assert published.series("meraki_mr_clients_connected") == {
            labels(): 7,
            labels(AP2, "CW9166I", "N_2"): 0,
        }

    async def test_all_pages_are_read(self, collector, dashboard, published) -> None:
        """The operation pages with Link headers."""
        serve(dashboard, device(), device(AP2))
        dashboard.reply(CLIENTS, pages=[items(client_row()), items(client_row(AP2, 3))])

        await collector.collect()

        assert serials(published, "meraki_mr_clients_connected") == {AP, AP2}

    @pytest.mark.parametrize(
        "row",
        [
            client_row(online=None),
            {**client_row(), "counts": {}},
            {**client_row(), "counts": {"byStatus": {}}},
            {**client_row(), "counts": None},
            {**client_row(), "counts": {"byStatus": None}},
            {**client_row(), "serial": None},
        ],
        ids=["null", "no-status", "no-online", "null-counts", "null-status", "no-serial"],
    )
    async def test_unknown_count_is_not_zero(
        self, collector, dashboard, published, row: dict[str, Any]
    ) -> None:
        """A row without a count says nothing, and the row after it is still read."""
        serve(dashboard, device(), device(AP2))
        dashboard.reply(CLIENTS, items(row, client_row(AP2, 3)))

        await collector.collect()

        assert published.series("meraki_mr_clients_connected") == {labels(AP2): 3}


def connection_row(serial: str = AP, **stats: Any) -> dict[str, Any]:
    """Build one connection statistics row."""
    known = {"assoc": 1, "auth": 2, "dhcp": 3, "dns": 4, "success": 43}
    return {"serial": serial, "connectionStats": {**known, **stats}}


class TestConnections(WirelessBehaviour):
    """meraki_mr_connection_stats_count."""

    async def test_every_step(self, collector, dashboard, published) -> None:
        """One series for each documented figure, over the last 30 minutes (metrics page)."""
        serve(dashboard)
        dashboard.reply(CONNECTIONS, [connection_row()])

        await collector.collect()

        assert published.series("meraki_mr_connection_stats_count") == {
            labels(stat_type="assoc"): 1,
            labels(stat_type="auth"): 2,
            labels(stat_type="dhcp"): 3,
            labels(stat_type="dns"): 4,
            labels(stat_type="success"): 43,
        }
        (request,) = dashboard.sent(CONNECTIONS)
        assert int(request.query["timespan"]) == 1800

    async def test_each_network_is_asked(self, collector, dashboard, published) -> None:
        """The operation answers for one network, and one failing leaves the other."""
        serve(dashboard, device(), device(AP2, network="N_2"))
        dashboard.reply(CONNECTIONS, EXHAUSTED, networkId="N_1")
        dashboard.reply(CONNECTIONS, [connection_row(AP2, success=9)], networkId="N_2")

        await collector.collect()

        metric = "meraki_mr_connection_stats_count"
        assert published.value(metric, serial=AP2, stat_type="success") == 9
        assert published.value(metric, serial=AP2, stat_type="success", network_id="N_2") == 9
        assert serials(published, metric) == {AP2}

    async def test_zero_is_a_reading(self, collector, dashboard, published) -> None:
        """No failures is a figure."""
        serve(dashboard)
        dashboard.reply(CONNECTIONS, [connection_row(assoc=0)])

        await collector.collect()

        metric = "meraki_mr_connection_stats_count"
        assert published.value(metric, serial=AP, stat_type="assoc") == 0

    async def test_missing_statistics(self, collector, dashboard, published) -> None:
        """An absent figure is not 0, and does not stop the next row."""
        serve(dashboard, device(), device(AP2), device(AP3))
        dashboard.reply(
            CONNECTIONS,
            [
                {"serial": AP, "connectionStats": None},
                {"serial": AP3, "connectionStats": {"success": 5, "dns": None}},
                connection_row(AP2),
            ],
        )

        await collector.collect()

        metric = "meraki_mr_connection_stats_count"
        assert serials(published, metric) == {AP2, AP3}
        assert published.series(metric).keys() >= {labels(AP2, stat_type="success")}
        assert {
            dict(key)["stat_type"] for key in published.series(metric) if dict(key)["serial"] == AP3
        } == {"success"}

    async def test_concurrent_requests_bounded_by_concurrency_limit(
        self,
        collector,
        dashboard,
        published,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """More wireless networks than concurrency_limit run concurrently within the bound."""
        settings.api.concurrency_limit = 2
        wireless_networks = [f"N_{i}" for i in range(1, 6)]
        devices = [device(f"Q2XX-0000-000{i}", network=f"N_{i}") for i in range(1, 6)]
        serve(dashboard, *devices)
        dashboard.reply(
            "getOrganizationNetworks",
            [
                {
                    "id": net_id,
                    "name": f"Site {net_id}",
                    "productTypes": ["wireless"],
                    "tags": [],
                }
                for net_id in wireless_networks
            ]
            + [{"id": "N_SW", "name": "Switch Site", "productTypes": ["switch"], "tags": []}],
        )
        for i in range(1, 6):
            dashboard.reply(
                CONNECTIONS,
                [connection_row(f"Q2XX-0000-000{i}")],
                networkId=f"N_{i}",
            )

        original_call = MerakiApiFacade.call
        in_flight = 0
        peak_in_flight = 0

        async def tracked_call(
            facade: MerakiApiFacade,
            method: Any,
            /,
            *args: Any,
            **kwargs: Any,
        ) -> Any:
            nonlocal in_flight, peak_in_flight
            if getattr(method, "__name__", None) == CONNECTIONS:
                in_flight += 1
                peak_in_flight = max(peak_in_flight, in_flight)
                try:
                    await asyncio.sleep(0)
                    return await original_call(facade, method, *args, **kwargs)
                finally:
                    in_flight -= 1
            return await original_call(facade, method, *args, **kwargs)

        monkeypatch.setattr(MerakiApiFacade, "call", tracked_call)

        await collector.collect()

        assert 1 < peak_in_flight <= settings.api.concurrency_limit
        sent_networks = [req.path["networkId"] for req in dashboard.sent(CONNECTIONS)]
        assert sorted(sent_networks) == wireless_networks
        assert serials(published, "meraki_mr_connection_stats_count") == {
            f"Q2XX-0000-000{i}" for i in range(1, 6)
        }

    async def test_partial_failure_leaves_other_networks_and_counts_error(
        self, collector, dashboard, published
    ) -> None:
        """One failing network leaves the other networks' series published and counts one error."""
        serve(dashboard, device(), device(AP2, network="N_2"), device(AP3, network="N_3"))
        dashboard.reply(CONNECTIONS, [connection_row(AP)], networkId="N_1")
        dashboard.reply(CONNECTIONS, EXHAUSTED, networkId="N_2")
        dashboard.reply(CONNECTIONS, [connection_row(AP3)], networkId="N_3")

        await collector.collect()

        assert serials(published, "meraki_mr_connection_stats_count") == {AP, AP3}
        assert failures(published) == 1

    async def test_device_lookup_is_unchanged(self, collector, dashboard, published) -> None:
        """Collecting connection stats must not mutate the shared device_lookup entries."""
        serve(dashboard)
        dashboard.reply(CONNECTIONS, [connection_row(AP)])
        device_lookup = {
            AP: {
                "serial": AP,
                "name": "AP 1",
                "model": "MR56",
                "network_id": "N_1",
                "network_name": "Site N_1",
                "device_type": "MR",
            }
        }
        before = copy.deepcopy(device_lookup)
        networks = [{"id": "N_1", "name": "Site N_1", "productTypes": ["wireless"]}]

        await collector.mr_collector.clients.collect_connection_stats(
            "1", "Org", networks, device_lookup
        )

        assert (
            published.value("meraki_mr_connection_stats_count", serial=AP, stat_type="success")
            == 43
        )
        assert device_lookup == before


def ethernet_row(serial: str = AP, network: str = "N_1", **fields: Any) -> dict[str, Any]:
    """Build one Ethernet status row: a PoE access point with one gigabit port."""
    return {
        "serial": serial,
        "name": "AP",
        "network": {"id": network},
        "power": {
            "mode": "full",
            "ac": {"isConnected": False},
            "poe": {"isConnected": True},
        },
        "ports": [
            {
                "name": "Ethernet 0",
                "poe": {"standard": "802.3at"},
                "linkNegotiation": {"duplex": "full", "speed": 1000},
            }
        ],
        "aggregation": {"enabled": True, "speed": 2000},
        **fields,
    }


POWER = "meraki_mr_power_info"
AC = "meraki_mr_power_ac_connected"
POE = "meraki_mr_power_poe_connected"
AGGREGATION = "meraki_mr_aggregation_enabled"
AGGREGATION_SPEED = "meraki_mr_aggregation_speed_mbps"
STANDARD = "meraki_mr_port_poe_info"
DUPLEX = "meraki_mr_port_link_negotiation_info"
SPEED = "meraki_mr_port_link_negotiation_speed_mbps"


class TestEthernet(WirelessBehaviour):
    """Power, ports and link aggregation, from the Ethernet statuses."""

    async def test_values_and_labels(self, collector, dashboard, published) -> None:
        """Power and port fields each have their own series."""
        serve(dashboard)
        dashboard.reply(ETHERNET, [ethernet_row()])

        await collector.collect()

        port = {"port_name": "Ethernet 0"}
        assert published.series(POWER) == {labels(mode="full"): 1}
        assert published.series(AC) == {labels(): 0}
        assert published.series(POE) == {labels(): 1}
        assert published.series(STANDARD) == {labels(**port, standard="802.3at"): 1}
        assert published.series(DUPLEX) == {labels(**port, duplex="full"): 1}
        assert published.series(SPEED) == {labels(**port): 1000}

    async def test_mains_power(self, collector, dashboard, published) -> None:
        """The opposite of each power flag."""
        serve(dashboard)
        power = {"mode": "low", "ac": {"isConnected": True}, "poe": {"isConnected": False}}
        dashboard.reply(ETHERNET, [ethernet_row(power=power)])

        await collector.collect()

        assert published.series(POWER) == {labels(mode="low"): 1}
        assert published.series(AC) == {labels(): 1}
        assert published.series(POE) == {labels(): 0}

    @pytest.mark.parametrize(
        ("enabled", "speed"), [(True, 2000), (False, 0)], ids=["aggregated", "recorded"]
    )
    async def test_aggregation(
        self, collector, dashboard, published, enabled: bool, speed: int
    ) -> None:
        """The operation page: aggregation is a field of the access point, not of a port."""
        serve(dashboard)
        dashboard.reply(ETHERNET, [ethernet_row(aggregation={"enabled": enabled, "speed": speed})])

        await collector.collect()

        assert published.series(AGGREGATION) == {labels(): enabled}
        assert published.series(AGGREGATION_SPEED) == {labels(): speed}

    async def test_catalyst_nulls_are_not_readings(self, collector, dashboard, published) -> None:
        """The page: duplex, speed and aggregation "will return null on Catalyst devices"."""
        serve(dashboard, device(model="CW9166I"), device(AP2))
        dashboard.reply(
            ETHERNET,
            [
                ethernet_row(
                    ports=[
                        {
                            "name": "Ethernet 0",
                            "poe": {"standard": None},
                            "linkNegotiation": {"duplex": None, "speed": None},
                        }
                    ],
                    aggregation={"enabled": None, "speed": None},
                ),
                ethernet_row(AP2),
            ],
        )

        await collector.collect()

        assert published.value(POE, serial=AP) == 1
        for metric in (AGGREGATION, AGGREGATION_SPEED, STANDARD, DUPLEX, SPEED):
            assert serials(published, metric) == {AP2}, metric

    @pytest.mark.parametrize(
        ("fields", "missing"),
        [
            ({"power": None}, {POWER, AC, POE}),
            ({"power": {}}, {POWER, AC, POE}),
            ({"power": {"mode": None, "ac": None, "poe": None}}, {POWER, AC, POE}),
            (
                {"power": {"mode": "full", "ac": {}, "poe": {"isConnected": None}}},
                {AC, POE},
            ),
            ({"aggregation": None}, {AGGREGATION, AGGREGATION_SPEED}),
            ({"aggregation": {}}, {AGGREGATION, AGGREGATION_SPEED}),
            ({"ports": []}, {STANDARD, DUPLEX, SPEED}),
            ({"ports": None}, {STANDARD, DUPLEX, SPEED}),
            (
                {"ports": [{"name": "Ethernet 0", "poe": None, "linkNegotiation": None}]},
                {STANDARD, DUPLEX, SPEED},
            ),
        ],
        ids=[
            "null-power",
            "empty-power",
            "null-power-fields",
            "unknown-connection",
            "null-aggregation",
            "empty-aggregation",
            "no-ports",
            "null-ports",
            "null-port-fields",
        ],
    )
    async def test_missing_field_hides_only_itself(
        self, collector, dashboard, published, fields: dict[str, Any], missing: set[str]
    ) -> None:
        """An absent flag is not "disconnected", and the next access point is still read."""
        serve(dashboard, device(), device(AP2))
        dashboard.reply(ETHERNET, [ethernet_row(**fields), ethernet_row(AP2)])

        await collector.collect()

        every = {POWER, AC, POE, AGGREGATION, AGGREGATION_SPEED, STANDARD, DUPLEX, SPEED}
        assert {metric for metric in every if AP not in serials(published, metric)} == missing
        assert all(AP2 in serials(published, metric) for metric in every)

    async def test_changed_state_replaces_the_old_series(
        self, collector, dashboard, published, inventory
    ) -> None:
        """docs/stability.md: a superseded info series goes in the same pass."""
        serve(dashboard, device(), device(AP2))
        dashboard.reply(ETHERNET, [ethernet_row(), ethernet_row(AP2)])
        await collector.collect()
        low = {"mode": "low", "ac": {"isConnected": False}, "poe": {"isConnected": True}}
        port = {
            "name": "Ethernet 0",
            "poe": {"standard": "802.3af"},
            "linkNegotiation": {"duplex": "half", "speed": 100},
        }
        dashboard.reply(ETHERNET, [ethernet_row(power=low, ports=[port]), ethernet_row(AP2)])
        await inventory.invalidate()

        await collector.collect()

        assert published.series(POWER) == {labels(mode="low"): 1, labels(AP2, mode="full"): 1}
        assert published.series(STANDARD) == {
            labels(port_name="Ethernet 0", standard="802.3af"): 1,
            labels(AP2, port_name="Ethernet 0", standard="802.3at"): 1,
        }
        assert published.series(DUPLEX) == {
            labels(port_name="Ethernet 0", duplex="half"): 1,
            labels(AP2, port_name="Ethernet 0", duplex="full"): 1,
        }

    async def test_two_ports(self, collector, dashboard, published) -> None:
        """Each port keeps its own speed."""
        serve(dashboard)
        ports = [
            {
                "name": f"Ethernet {number}",
                "poe": {"standard": "802.3at"},
                "linkNegotiation": {"duplex": "full", "speed": speed},
            }
            for number, speed in enumerate((2500, 100))
        ]
        dashboard.reply(ETHERNET, [ethernet_row(ports=ports)])

        await collector.collect()

        assert published.series(SPEED) == {
            labels(port_name="Ethernet 0"): 2500,
            labels(port_name="Ethernet 1"): 100,
        }


def mode_row(*events: tuple[str, str | None], serial: str = AP) -> dict[str, Any]:
    """Build one power mode history item from (timestamp, mode) pairs."""
    return {
        "serial": serial,
        "model": "MR56",
        "name": "AP",
        "mac": "02:00:00:00:00:01",
        "tags": [],
        "network": {"id": "N_1", "name": "Site", "tags": []},
        "events": [{"ts": stamp, "powerMode": mode} for stamp, mode in events],
    }


class TestPowerMode(WirelessBehaviour):
    """meraki_mr_power_mode: the most recent mode of the last day (metrics page)."""

    METRIC = "meraki_mr_power_mode"
    EARLY = "2026-01-01T00:00:00Z"
    LATE = "2026-01-01T06:00:00Z"

    @pytest.mark.parametrize("newest_first", [False, True])
    async def test_latest_event_wins(
        self, collector, dashboard, published, newest_first: bool
    ) -> None:
        """The page orders events by timestamp but does not say which way."""
        serve(dashboard)
        events = [(self.EARLY, "low"), (self.LATE, "full")]
        dashboard.reply(MODES, {"items": [mode_row(*(events[::-1] if newest_first else events))]})

        await collector.collect()

        series = published.series(self.METRIC)
        assert {key: value for key, value in series.items() if value} == {labels(mode="full"): 1}

    async def test_no_event(self, collector, dashboard, published) -> None:
        """No change in the last day says nothing about the mode."""
        serve(dashboard, device(), device(AP2))
        rows = [mode_row(), mode_row((self.EARLY, "full"), serial=AP2)]
        dashboard.reply(MODES, {"items": rows})

        await collector.collect()

        assert serials(published, self.METRIC) == {AP2}

    async def test_changed_mode(self, collector, dashboard, published, inventory) -> None:
        """An access point has one current mode."""
        serve(dashboard)
        dashboard.reply(MODES, {"items": [mode_row((self.EARLY, "full"))]})
        await collector.collect()
        dashboard.reply(MODES, {"items": [mode_row((self.EARLY, "full"), (self.LATE, "low"))]})
        await inventory.invalidate()

        await collector.collect()

        series = published.series(self.METRIC)
        assert {key: value for key, value in series.items() if value} == {labels(mode="low"): 1}

    async def test_null_events(self, collector, dashboard, published) -> None:
        """No change in the last day says nothing about the mode."""
        serve(dashboard, device(), device(AP2), device(AP3))
        dashboard.reply(
            MODES,
            {
                "items": [
                    mode_row(),
                    {**mode_row(serial=AP3), "events": None},
                    mode_row((self.EARLY, "full"), serial=AP2),
                ]
            },
        )

        await collector.collect()

        assert serials(published, self.METRIC) == {AP2}

    async def test_window_and_pages(self, collector, dashboard, published) -> None:
        """The longest window is one day, and the operation pages with Link headers."""
        serve(dashboard, device(), device(AP2))
        dashboard.reply(
            MODES,
            pages=[
                {"items": [mode_row((self.EARLY, "full"))]},
                {"items": [mode_row((self.EARLY, "low"), serial=AP2)]},
            ],
        )

        await collector.collect()

        assert serials(published, self.METRIC) == {AP, AP2}
        assert int(dashboard.sent(MODES)[0].query["timespan"]) == 86400


def loss_row(
    down: tuple[Any, Any, Any] = (1000, 10, 1.0),
    up: tuple[Any, Any, Any] = (500, 20, 4.0),
    serial: str | None = AP,
    network: str = "N_1",
) -> dict[str, Any]:
    """Build one packet loss row from (total, lost, percentage). Without a serial it is a network."""
    names = ("total", "lost", "lossPercentage")
    return {
        "downstream": dict(zip(names, down, strict=True)),
        "upstream": dict(zip(names, up, strict=True)),
        "network": {"id": network, "name": "Site"},
        **(
            {"device": {"name": "AP", "serial": serial, "mac": "02:00:00:00:00:01"}}
            if serial
            else {}
        ),
    }


# The figures for loss_row(): (metric suffix, expected value).
LOSS_FIGURES = {
    "packets_downstream_count": 1000,
    "packets_downstream_lost_count": 10,
    "packet_loss_downstream_percent": 1.0,
    "packets_upstream_count": 500,
    "packets_upstream_lost_count": 20,
    "packet_loss_upstream_percent": 4.0,
    "packets_count": 1500,
    "packets_lost_count": 30,
    "packet_loss_total_percent": 2.0,
}
SCOPES = [("meraki_mr_", LOSS, AP), ("meraki_mr_network_", NETWORK_LOSS, None)]


class TestPacketLoss(WirelessBehaviour):
    """The 5-minute packet figures for each access point and each network."""

    @staticmethod
    def one(published: PublishedMetrics, metric: str) -> float | None:
        """Read the single series of a metric."""
        return next(iter(published.series(metric).values()), None)

    @pytest.mark.parametrize(("prefix", "operation", "serial"), SCOPES, ids=["device", "network"])
    async def test_figures(
        self, collector, dashboard, published, prefix: str, operation: str, serial: str | None
    ) -> None:
        """Totals add both directions, and the total loss is lost over sent."""
        serve(dashboard)
        dashboard.reply(operation, [loss_row(serial=serial)])

        await collector.collect()

        key = labels() if serial else frozenset({"org_id": "1", "network_id": "N_1"}.items())
        for suffix, value in LOSS_FIGURES.items():
            assert published.series(prefix + suffix) == {key: pytest.approx(value)}, suffix
        assert int(dashboard.sent(operation)[0].query["timespan"]) == 300

    @pytest.mark.parametrize(("prefix", "operation", "serial"), SCOPES, ids=["device", "network"])
    async def test_quiet_window(
        self, collector, dashboard, published, prefix: str, operation: str, serial: str | None
    ) -> None:
        """Recorded: with no traffic the counts are 0 and the percentage is null."""
        serve(dashboard)
        dashboard.reply(operation, [loss_row((0, 0, None), (0, 0, None), serial)])

        await collector.collect()

        assert self.one(published, prefix + "packets_downstream_lost_count") == 0
        assert self.one(published, prefix + "packets_upstream_lost_count") == 0
        assert self.one(published, prefix + "packet_loss_downstream_percent") is None
        assert self.one(published, prefix + "packet_loss_upstream_percent") is None

    @pytest.mark.parametrize(("prefix", "operation", "serial"), SCOPES, ids=["device", "network"])
    async def test_total_survives_an_empty_window(
        self,
        collector,
        dashboard,
        published,
        inventory,
        prefix: str,
        operation: str,
        serial: str | None,
    ) -> None:
        """Current behaviour, unconfirmed: a packet total keeps its last value over a 0 window.

        The mr/AGENTS.md page describes it as cover for an empty answer.
        """
        serve(dashboard)
        dashboard.reply(operation, [loss_row(serial=serial)])
        await collector.collect()
        dashboard.reply(operation, [loss_row((0, 0, None), (0, 0, None), serial)])
        await inventory.invalidate()

        await collector.collect()

        assert self.one(published, prefix + "packets_count") == 1500
        assert self.one(published, prefix + "packets_downstream_count") == 1000

    async def test_returning_access_point_starts_afresh(
        self, collector, dashboard, published, inventory
    ) -> None:
        """#979: an access point that left the answer has no value to fall back on."""
        serve(dashboard, device(), device(AP2))
        for rows in (
            [loss_row(), loss_row(serial=AP2)],
            [loss_row(serial=AP2)],
            [loss_row((0, 0, None), (0, 0, None)), loss_row(serial=AP2)],
        ):
            dashboard.reply(LOSS, rows)
            await inventory.invalidate()
            await collector.collect()

        assert published.value("meraki_mr_packets_count", serial=AP) == 0

    async def test_failed_request_keeps_the_fallback(
        self, collector, dashboard, published, inventory
    ) -> None:
        """#979: a failed answer says nothing about which access points left."""
        serve(dashboard)
        for rows in ([loss_row()], EXHAUSTED, [loss_row((0, 0, None), (0, 0, None))]):
            dashboard.reply(LOSS, rows)
            await inventory.invalidate()
            await collector.collect()

        assert published.value("meraki_mr_packets_count", serial=AP) == 1500

    @pytest.mark.parametrize(("prefix", "operation", "serial"), SCOPES, ids=["device", "network"])
    async def test_loss_that_stops_reads_zero(
        self,
        collector,
        dashboard,
        published,
        inventory,
        prefix: str,
        operation: str,
        serial: str | None,
    ) -> None:
        """A window without loss is a reading of 0, not the last bad window."""
        serve(dashboard)
        dashboard.reply(operation, [loss_row(serial=serial)])
        await collector.collect()
        dashboard.reply(operation, [loss_row((900, 0, 0.0), (400, 0, 0.0), serial)])
        await inventory.invalidate()

        await collector.collect()

        for suffix in ("packets_lost_count", "packet_loss_total_percent"):
            assert self.one(published, prefix + suffix) == 0, suffix
        for direction in ("downstream", "upstream"):
            assert self.one(published, f"{prefix}packets_{direction}_lost_count") == 0
            assert self.one(published, f"{prefix}packet_loss_{direction}_percent") == 0
        assert self.one(published, prefix + "packets_count") == 1300

    @pytest.mark.parametrize("empty", ["upstream", "downstream"])
    @pytest.mark.parametrize("operation", [LOSS, NETWORK_LOSS])
    async def test_null_direction_does_not_stop_the_next_row(
        self, collector, dashboard, published, operation: str, empty: str
    ) -> None:
        """Every row stands alone."""
        serve(dashboard, device(), device(AP2, network="N_2"))
        serials_ = (AP, AP2) if operation == LOSS else (None, None)
        rows = [
            loss_row(serial=serials_[0]),
            loss_row(serial=serials_[1], network="N_2"),
        ]
        dashboard.reply(operation, [{**rows[0], empty: None}, rows[1]])

        await collector.collect()

        prefix = "meraki_mr_" if operation == LOSS else "meraki_mr_network_"
        assert published.value(prefix + "packets_count", network_id="N_2") == 1500
        assert published.value(prefix + "packets_count", network_id="N_1") is None

    @pytest.mark.parametrize("operation", [LOSS, NETWORK_LOSS])
    async def test_unknown_lost_count_is_not_zero(
        self, collector, dashboard, published, operation: str
    ) -> None:
        """A null lost count leaves no total: 0 lost would be a guess."""
        serve(dashboard)
        serial = AP if operation == LOSS else None
        dashboard.reply(operation, [loss_row(up=(500, None, None), serial=serial)])

        await collector.collect()

        prefix = "meraki_mr_" if operation == LOSS else "meraki_mr_network_"
        assert set(published.series(prefix + "packets_count").values()) == {1500}
        assert published.series(prefix + "packets_lost_count") == {}
        assert published.series(prefix + "packet_loss_total_percent") == {}

    @pytest.mark.parametrize(("prefix", "operation", "serial"), SCOPES, ids=["device", "network"])
    async def test_one_direction_missing(
        self, collector, dashboard, published, prefix: str, operation: str, serial: str | None
    ) -> None:
        """A direction without figures has no series, and does not hide the other."""
        serve(dashboard)
        dashboard.reply(operation, [{**loss_row(serial=serial), "upstream": None}])

        await collector.collect()

        assert self.one(published, prefix + "packets_downstream_count") == 1000
        assert self.one(published, prefix + "packets_upstream_count") is None
        assert self.one(published, prefix + "packet_loss_upstream_percent") is None

    async def test_all_pages_are_read(self, collector, dashboard, published) -> None:
        """Both operations page with Link headers."""
        serve(dashboard, device(), device(AP2, network="N_2"))
        dashboard.reply(LOSS, pages=[[loss_row()], [loss_row(serial=AP2, network="N_2")]])
        dashboard.reply(
            NETWORK_LOSS,
            pages=[[loss_row(serial=None)], [loss_row(serial=None, network="N_2")]],
        )

        await collector.collect()

        assert serials(published, "meraki_mr_packets_count") == {AP, AP2}
        assert published.value("meraki_mr_packets_count", serial=AP2, network_id="N_2") == 1500
        assert published.value("meraki_mr_network_packets_count", network_id="N_2") == 1500


def cpu_row(serial: str = AP, cores: Any = 4, *loads: Any) -> dict[str, Any]:
    """Build one processor load item with a sample every five minutes, newest first."""
    return {
        "serial": serial,
        "model": "MR56",
        "name": "AP",
        "mac": "02:00:00:00:00:01",
        "tags": [],
        "network": {"id": "N_1", "name": "Site", "tags": []},
        "cpuCount": cores,
        "series": [
            {"ts": f"2026-01-01T00:{50 - 5 * index:02d}:00Z", "cpuLoad5": load}
            for index, load in enumerate(loads)
        ],
    }


class TestProcessorLoad(WirelessBehaviour):
    """meraki_mr_cpu_load_5min: percent per core, where 100 is one runnable task per core."""

    METRIC = "meraki_mr_cpu_load_5min"

    @pytest.mark.parametrize(
        ("cores", "load", "percent"), [(4, 26112, 9.9609375), (1, 65536, 100), (2, 0, 0)]
    )
    async def test_scale(
        self, collector, dashboard, published, cores: int, load: int, percent: float
    ) -> None:
        """cpuLoad5 has 16 fractional bits. 26112 on four cores is recorded."""
        serve(dashboard)
        dashboard.reply(CPU, {"items": [cpu_row(AP, cores, load)]})

        await collector.collect()

        assert published.series(self.METRIC) == {labels(): pytest.approx(percent)}

    @pytest.mark.parametrize("newest_first", [True, False])
    async def test_latest_sample_wins(
        self, collector, dashboard, published, newest_first: bool
    ) -> None:
        """Each sample carries its time, and the page does not promise an order."""
        serve(dashboard)
        row = cpu_row(AP, 1, 65536, 32768)
        if not newest_first:
            row["series"].reverse()
        dashboard.reply(CPU, {"items": [row]})

        await collector.collect()

        assert published.value(self.METRIC, serial=AP) == 100

    @pytest.mark.parametrize(
        "row",
        [cpu_row(AP, 4), cpu_row(AP, 4, None), {**cpu_row(AP, 4), "series": None}],
        ids=["no-sample", "null-load", "null-series"],
    )
    async def test_unknown_load_is_not_idle(
        self, collector, dashboard, published, row: dict[str, Any]
    ) -> None:
        """An access point without a sample has no series; the next one still does."""
        serve(dashboard, device(), device(AP2))
        dashboard.reply(CPU, {"items": [row, cpu_row(AP2, 1, 32768)]})

        await collector.collect()

        assert published.series(self.METRIC) == {labels(AP2): 50}

    @pytest.mark.parametrize("cores", [0, None])
    async def test_unknown_core_count(self, collector, dashboard, published, cores: Any) -> None:
        """A figure per core needs the number of cores."""
        serve(dashboard, device(), device(AP2))
        dashboard.reply(CPU, {"items": [cpu_row(AP, cores, 65536), cpu_row(AP2, 1, 32768)]})

        await collector.collect()

        assert published.series(self.METRIC) == {labels(AP2): 50}

    async def test_serials_go_in_batches(
        self, collector, dashboard, published, settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """MERAKI_EXPORTER_API__BATCH_SIZE splits the serials, and one failed batch is alone."""
        monkeypatch.setattr(asyncio, "sleep", AsyncMock())
        settings.api.batch_size = 2
        serve(dashboard, device(), device(AP2), device(AP3))
        dashboard.reply(CPU, {"items": [cpu_row(AP3, 1, 65536)]})

        await collector.collect()

        asked = [item.query["serials"] for item in dashboard.sent(CPU)]
        assert sorted(sum(asked, [])) == [AP, AP2, AP3]
        assert max(len(group) for group in asked) == 2
        assert published.value(self.METRIC, serial=AP3) == 100


def radio_row(*sets: dict[str, Any], serial: str = AP, network: str = "N_1") -> dict[str, Any]:
    """Build one BSSID status item."""
    return {
        "serial": serial,
        "name": "AP",
        "network": {"id": network, "name": "Site"},
        "basicServiceSets": list(sets),
    }


def service_set(number: int = 0, **radio: Any) -> dict[str, Any]:
    """Build one basic service set on the 5 GHz radio."""
    return {
        "bssid": f"02:00:00:00:00:0{number}",
        "ssid": {"name": f"Lab {number}", "number": number, "enabled": True, "advertised": True},
        "radio": {
            "band": "5",
            "channel": 44,
            "channelWidth": 40,
            "power": 17,
            "isBroadcasting": True,
            "index": "1",
            **radio,
        },
    }


BROADCASTING = "meraki_mr_radio_broadcasting"
CHANNEL = "meraki_mr_radio_channel"
WIDTH = "meraki_mr_radio_channel_width_mhz"
TX_POWER = "meraki_mr_radio_power_dbm"


class TestRadios(WirelessBehaviour):
    """Radio state, from the BSSID statuses."""

    async def test_values_and_labels(self, collector, dashboard, published) -> None:
        """Two radios of one access point each have their own series."""
        serve(dashboard)
        low = {"band": "2.4", "channel": 11, "channelWidth": 20, "power": 8, "index": "0"}
        dashboard.reply(
            RADIOS, items(radio_row(service_set(), service_set(**low, isBroadcasting=False)))
        )

        await collector.collect()

        five = labels(band="5", radio_index="1")
        two = labels(band="2.4", radio_index="0")
        assert published.series(BROADCASTING) == {five: 1, two: 0}
        assert published.series(CHANNEL) == {five: 44, two: 11}
        assert published.series(WIDTH) == {five: 40, two: 20}
        assert published.series(TX_POWER) == {five: 17, two: 8}

    async def test_access_point_without_radios(self, collector, dashboard, published) -> None:
        """Recorded: basicServiceSets can be empty. The next page is still read."""
        serve(dashboard, device(), device(AP2))
        dashboard.reply(
            RADIOS, pages=[items(radio_row()), items(radio_row(service_set(), serial=AP2))]
        )

        await collector.collect()

        for metric in (BROADCASTING, CHANNEL, WIDTH, TX_POWER):
            assert serials(published, metric) == {AP2}

    async def test_null_radio(self, collector, dashboard, published) -> None:
        """A row without a radio does not stop the next one."""
        serve(dashboard, device(), device(AP2), device(AP3))
        dashboard.reply(
            RADIOS,
            pages=[
                items(radio_row(), radio_row({**service_set(), "radio": None}, serial=AP3)),
                items(radio_row(service_set(), serial=AP2)),
            ],
        )

        await collector.collect()

        for metric in (BROADCASTING, CHANNEL, WIDTH, TX_POWER):
            assert serials(published, metric) == {AP2}

    @pytest.mark.parametrize(
        ("field", "metric"),
        [
            ("isBroadcasting", BROADCASTING),
            ("channel", CHANNEL),
            ("channelWidth", WIDTH),
            ("power", TX_POWER),
        ],
    )
    async def test_missing_field_hides_only_itself(
        self, collector, dashboard, published, field: str, metric: str
    ) -> None:
        """An absent figure is not 0."""
        serve(dashboard)
        dashboard.reply(RADIOS, items(radio_row(service_set(**{field: None}))))

        await collector.collect()

        for other in (BROADCASTING, CHANNEL, WIDTH, TX_POWER):
            assert (published.value(other, serial=AP) is None) == (other == metric), other


def usage_row(name: str = "Lab", **usage: Any) -> dict[str, Any]:
    """Build one SSID usage row, in megabytes."""
    known = {"total": 18.0, "downstream": 10.0, "upstream": 8.0, "percentage": 80.0}
    return {"name": name, "usage": {**known, **usage}, "clients": {"counts": {"total": 4}}}


class TestSsidUsage(WirelessBehaviour):
    """The organisation's SSID usage over the last day."""

    TOTAL = "meraki_mr_ssid_usage_total_bytes"
    DOWN = "meraki_mr_ssid_usage_downstream_bytes"
    UP = "meraki_mr_ssid_usage_upstream_bytes"
    SHARE = "meraki_mr_ssid_usage_percent"
    COUNT = "meraki_mr_ssid_client_count"

    async def test_values_and_labels(self, collector, dashboard, published) -> None:
        """The figures are megabytes of 1024 * 1024 bytes (docs/upgrading.md)."""
        serve(dashboard)
        dashboard.reply(SSID_USAGE, [usage_row()])

        await collector.collect()

        key = frozenset({"org_id": "1", "ssid": "Lab"}.items())
        megabyte = 1024 * 1024
        assert published.series(self.TOTAL) == {key: 18 * megabyte}
        assert published.series(self.DOWN) == {key: 10 * megabyte}
        assert published.series(self.UP) == {key: 8 * megabyte}
        assert published.series(self.SHARE) == {key: 80}
        assert published.series(self.COUNT) == {key: 4}
        (request,) = dashboard.sent(SSID_USAGE)
        # The operation's window is one day unless it is told otherwise.
        assert int(request.query.get("timespan", 86400)) == 86400
        assert int(request.query["quantity"]) == 50

    async def test_missing_figures(self, collector, dashboard, published) -> None:
        """An absent figure is not 0, and does not hide the next SSID."""
        serve(dashboard)
        dashboard.reply(
            SSID_USAGE,
            [
                {"name": "Bare", "usage": None, "clients": None},
                usage_row("Part", total=None),
                usage_row(total=0),
            ],
        )

        await collector.collect()

        assert published.value(self.TOTAL, ssid="Lab") == 0
        assert published.value(self.TOTAL, ssid="Part") is None
        assert published.value(self.UP, ssid="Part") == 8 * 1024 * 1024
        for metric in (self.TOTAL, self.DOWN, self.UP, self.SHARE, self.COUNT):
            assert published.value(metric, ssid="Bare") is None

    async def test_ssid_that_leaves_the_list(
        self, collector, dashboard, published, inventory
    ) -> None:
        """Only the top SSIDs are answered, so one that drops out has no current figure."""
        serve(dashboard)
        dashboard.reply(SSID_USAGE, [usage_row(), usage_row("Old")])
        await collector.collect()
        dashboard.reply(SSID_USAGE, [usage_row(total=20.0)])
        await inventory.invalidate()

        await collector.collect()

        assert published.value(self.TOTAL, ssid="Lab") == 20 * 1024 * 1024


def profile_row(serial: str = AP, **profile: Any) -> dict[str, Any]:
    """Build one RF profile assignment."""
    known = {
        "id": "900",
        "name": "Warehouse",
        "isIndoorDefault": False,
        "isOutdoorDefault": False,
    }
    return {
        "serial": serial,
        "name": "AP",
        "model": "MR56",
        "network": {"id": "N_1"},
        "rfProfile": {**known, **profile},
    }


class TestRfProfiles(WirelessBehaviour):
    """meraki_mr_rf_profile_info."""

    METRIC = "meraki_mr_rf_profile_info"

    @pytest.mark.parametrize(
        ("flags", "default"),
        [
            ({}, "false"),
            ({"isIndoorDefault": True}, "true"),
            ({"isOutdoorDefault": True}, "true"),
        ],
        ids=["custom", "indoor", "outdoor"],
    )
    async def test_labels(
        self, collector, dashboard, published, flags: dict[str, bool], default: str
    ) -> None:
        """Either default counts as a default profile."""
        serve(dashboard)
        dashboard.reply(PROFILES, items(profile_row(**flags)))

        await collector.collect()

        assert published.series(self.METRIC) == {
            frozenset(
                {
                    "org_id": "1",
                    "network_id": "N_1",
                    "serial": AP,
                    "rf_profile_id": "900",
                    "rf_profile_name": "Warehouse",
                    "is_default": default,
                }.items()
            ): 1
        }

    async def test_new_assignment_replaces_the_old_series(
        self, collector, dashboard, published, inventory
    ) -> None:
        """docs/stability.md: a superseded info series goes in the same pass."""
        serve(dashboard, device(), device(AP2))
        dashboard.reply(PROFILES, items(profile_row(), profile_row(AP2)))
        await collector.collect()
        dashboard.reply(PROFILES, items(profile_row(id="901", name="Office"), profile_row(AP2)))
        await inventory.invalidate()

        await collector.collect()

        found = {
            (dict(key)["serial"], dict(key)["rf_profile_name"])
            for key in published.series(self.METRIC)
        }
        assert found == {(AP, "Office"), (AP2, "Warehouse")}

    async def test_access_point_without_a_profile(self, collector, dashboard, published) -> None:
        """No assignment has no series. The next page is still read."""
        serve(dashboard, device(), device(AP2))
        dashboard.reply(
            PROFILES,
            pages=[items({**profile_row(), "rfProfile": None}), items(profile_row(AP2))],
        )

        await collector.collect()

        assert serials(published, self.METRIC) == {AP2}


def controller_row(serial: str = AP, **fields: Any) -> dict[str, Any]:
    """Build one Catalyst access point item."""
    return {
        "serial": serial,
        "network": {"id": "N_1"},
        "controller": {"serial": "Q2XX-0000-0009"},
        "joinedAt": "2026-01-01T00:00:00Z",
        "model": "CW9166I",
        "tags": [{"policy": "p", "site": "s", "rf": "r"}],
        "mode": "local",
        "countryCode": "GB",
        "details": [{"name": "n", "value": "v"}],
        **fields,
    }


class TestControllers(WirelessBehaviour):
    """The wireless controller of each Catalyst access point."""

    INFO = "meraki_mr_wireless_controller_info"
    JOINED = "meraki_mr_wireless_controller_joined_timestamp_seconds"

    async def test_values_and_labels(self, collector, dashboard, published) -> None:
        """The join time is a Unix time."""
        serve(dashboard, device(model="CW9166I"))
        dashboard.reply(CONTROLLERS, items(controller_row()))

        await collector.collect()

        place = {"org_id": "1", "network_id": "N_1", "serial": AP}
        assert published.series(self.INFO) == {
            frozenset(
                {
                    **place,
                    "model": "CW9166I",
                    "controller_serial": "Q2XX-0000-0009",
                    "mode": "local",
                    "country_code": "GB",
                }.items()
            ): 1
        }
        assert published.series(self.JOINED) == {frozenset(place.items()): 1767225600}

    @pytest.mark.parametrize("joined", [None, "soon"])
    async def test_unknown_join_time(self, collector, dashboard, published, joined: Any) -> None:
        """Without a usable time there is no time series, and the association stays."""
        serve(dashboard, device(model="CW9166I"), device(AP2, "CW9166I"))
        dashboard.reply(CONTROLLERS, items(controller_row(joinedAt=joined), controller_row(AP2)))

        await collector.collect()

        assert serials(published, self.JOINED) == {AP2}
        assert serials(published, self.INFO) == {AP, AP2}

    async def test_moved_access_point_has_one_controller(
        self, collector, dashboard, published, inventory
    ) -> None:
        """docs/stability.md: a superseded info series goes in the same pass."""
        serve(dashboard, device(model="CW9166I"))
        dashboard.reply(CONTROLLERS, items(controller_row()))
        await collector.collect()
        dashboard.reply(CONTROLLERS, items(controller_row(controller={"serial": "Q2XX-0000-0008"})))
        await inventory.invalidate()

        await collector.collect()

        assert [dict(key)["controller_serial"] for key in published.series(self.INFO)] == [
            "Q2XX-0000-0008"
        ]


def ssid_row(number: int, name: str, enabled: bool = True) -> dict[str, Any]:
    """Build one configured SSID."""
    return {"number": number, "name": name, "enabled": enabled}


def l3_rule(policy: str = "deny", **fields: Any) -> dict[str, Any]:
    """Build one layer 3 rule."""
    return {
        "comment": "",
        "policy": policy,
        "protocol": "tcp",
        "destPort": "443",
        "destCidr": "192.0.2.0/24",
        **fields,
    }


class TestSsidFirewall(WirelessBehaviour):
    """Firewall rules of each SSID."""

    RULES = "meraki_mr_ssid_firewall_rules"
    LAN = "meraki_mr_ssid_allow_lan_access"

    async def test_counts(self, collector, dashboard, published) -> None:
        """User rules only: the metrics page leaves out the implicit default rule."""
        serve(dashboard)
        dashboard.reply(SSIDS, [ssid_row(0, "Lab"), ssid_row(3, "Guest")])
        dashboard.reply(
            L3,
            {
                "rules": [l3_rule(), l3_rule("allow"), l3_rule("allow", comment="Default rule")],
                "allowLanAccess": True,
            },
            number="0",
        )
        dashboard.reply(L3, {"rules": [], "allowLanAccess": False}, number="3")
        dashboard.reply(
            L7, {"rules": [{"policy": "deny", "type": "port", "value": "23"}]}, number="3"
        )

        await collector.collect()

        rules = {
            (dict(key)["ssid"], dict(key)["rule_type"]): value
            for key, value in published.series(self.RULES).items()
        }
        assert rules == {("Lab", "L3"): 2, ("Lab", "L7"): 0, ("Guest", "L3"): 0, ("Guest", "L7"): 1}
        place = {"org_id": "1", "network_id": "N_1"}
        assert published.series(self.LAN) == {
            frozenset({**place, "ssid": "Lab"}.items()): 1,
            frozenset({**place, "ssid": "Guest"}.items()): 0,
        }

    async def test_unknown_lan_access(self, collector, dashboard, published) -> None:
        """allowLanAccess is optional, and absent is not "blocked"."""
        serve(dashboard)
        dashboard.reply(SSIDS, [ssid_row(0, "Lab")])
        dashboard.reply(L3, {"rules": [l3_rule()]})

        await collector.collect()

        assert published.series(self.LAN) == {}
        assert published.value(self.RULES, ssid="Lab", rule_type="L3") == 1

    async def test_disabled_ssid_is_not_asked(self, collector, dashboard, published) -> None:
        """Every network has 15 SSID slots, and a disabled one enforces nothing."""
        serve(dashboard)
        dashboard.reply(SSIDS, [ssid_row(0, "Lab"), ssid_row(1, "Unconfigured SSID 2", False)])

        await collector.collect()

        assert {item.path["number"] for item in dashboard.sent(L3)} == {"0"}
        assert {dict(key)["ssid"] for key in published.series(self.RULES)} == {"Lab"}

    @pytest.mark.parametrize(("failed", "absent"), [(L3, "L3"), (L7, "L7")])
    async def test_failed_layer_has_no_count(
        self, collector, dashboard, published, failed: str, absent: str
    ) -> None:
        """A layer that did not answer is not "0 rules", and the failure is counted once."""
        serve(dashboard, device(), device(AP2, network="N_2"))
        dashboard.reply(SSIDS, [ssid_row(0, "Lab")])
        dashboard.reply(failed, EXHAUSTED, networkId="N_1")

        await collector.collect()

        assert published.value(self.RULES, network_id="N_1", rule_type=absent) is None
        assert published.value(self.RULES, network_id="N_2", rule_type=absent) == 0
        assert failures(published) == 1

    @pytest.mark.parametrize("status", [402, 404])
    async def test_unlicensed_network_is_quiet(
        self, collector, dashboard, published, status: int
    ) -> None:
        """A network without the feature is not an error."""
        serve(dashboard)
        dashboard.reply(SSIDS, {"errors": ["Not available"]}, status=status)

        await collector.collect()

        assert published.series(self.RULES) == {}
        assert failures(published) == 0

    @staticmethod
    def limit(settings: Settings, rate_limiter: Any, calls: int) -> None:
        """Allow this many calls in one run: half the fetch deadline at the current rate."""
        settings.api.per_fetch_deadline_seconds = 120
        rate_limiter.effective_rate_per_second.return_value = calls / 60

    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> list[float]:
        """Provide a clock the test can move, in seconds."""
        now = [100.0]
        monkeypatch.setattr(
            "meraki_dashboard_exporter.collectors.devices.mr.firewall.monotonic", lambda: now[0]
        )
        return now

    async def test_failed_network_does_not_starve_the_others(
        self, collector, dashboard, published, inventory, settings, rate_limiter, clock
    ) -> None:
        """A small budget still reaches every network, and the failed one is tried again."""
        self.limit(settings, rate_limiter, 1)
        serve(dashboard, device(), device(AP2, network="N_2"))
        dashboard.reply(SSIDS, [ssid_row(0, "Lab")])
        dashboard.reply(SSIDS, EXHAUSTED, networkId="N_1")
        for _ in range(3):
            await collector.collect()
        first = {dict(key)["network_id"] for key in published.series(self.RULES)}
        dashboard.reply(SSIDS, [ssid_row(0, "Lab")], networkId="N_1")
        clock[0] += settings.scheduler.failure_retry_seconds + 1
        for _ in range(2):
            await collector.collect()

        assert first == {"N_2"}
        assert published.value(self.RULES, network_id="N_1", rule_type="L7") == 0

    async def test_reused_ssid_slot_starts_from_the_first_layer(
        self, collector, dashboard, published, inventory, clock
    ) -> None:
        """A slot that was switched off between runs has both layers read again."""
        serve(dashboard)
        dashboard.reply(SSIDS, [ssid_row(0, "Lab")])
        dashboard.reply(L7, EXHAUSTED)
        await collector.collect()
        dashboard.reply(SSIDS, [ssid_row(0, "Lab", enabled=False)])
        clock[0] += 100_000
        await collector.collect()
        dashboard.reply(SSIDS, [ssid_row(0, "Lab")])
        dashboard.reply(L3, {"rules": [l3_rule()]})
        dashboard.reply(L7, {"rules": []})
        clock[0] += 100_000

        await collector.collect()

        assert published.value(self.RULES, ssid="Lab", rule_type="L3") == 1
        assert published.value(self.RULES, ssid="Lab", rule_type="L7") == 0


def signal_row(rssi: Any, snr: Any, hour: int = 0) -> dict[str, Any]:
    """Build one signal quality bucket."""
    return {
        "startTs": f"2026-01-01T{hour:02d}:00:00Z",
        "endTs": f"2026-01-01T{hour + 1:02d}:00:00Z",
        "rssi": rssi,
        "snr": snr,
    }


class TestSignalQuality(WirelessBehaviour):
    """meraki_mr_signal_rssi_dbm and meraki_mr_signal_snr_db."""

    RSSI = "meraki_mr_signal_rssi_dbm"
    SNR = "meraki_mr_signal_snr_db"

    async def test_values_and_labels(self, collector, dashboard, published) -> None:
        """Each access point is asked for on its own."""
        serve(dashboard, device(), device(AP2, network="N_2"))
        dashboard.reply(SIGNAL, [signal_row(-61, 33)], networkId="N_1")
        dashboard.reply(SIGNAL, [signal_row(-70, 20)], networkId="N_2")

        await collector.collect()

        assert published.series(self.RSSI) == {labels(): -61, labels(AP2, network="N_2"): -70}
        assert published.series(self.SNR) == {labels(): 33, labels(AP2, network="N_2"): 20}
        assert {item.query["deviceSerial"] for item in dashboard.sent(SIGNAL)} == {AP, AP2}
        assert {int(item.query["resolution"]) for item in dashboard.sent(SIGNAL)} == {3600}

    async def test_latest_reading_wins(self, collector, dashboard, published) -> None:
        """Recorded: a bucket nobody used has null figures."""
        serve(dashboard)
        dashboard.reply(SIGNAL, [signal_row(-61, 33), signal_row(None, None, 1)])

        await collector.collect()

        assert published.value(self.RSSI, serial=AP) == -61
        assert published.value(self.SNR, serial=AP) == 33

    @pytest.mark.parametrize("body", [[], [signal_row(None, None)]], ids=["empty", "null"])
    async def test_no_reading(self, collector, dashboard, published, body: Any) -> None:
        """No clients means no signal, not 0 dBm."""
        serve(dashboard)
        dashboard.reply(SIGNAL, body)

        await collector.collect()

        assert published.series(self.RSSI) == {}
        assert published.series(self.SNR) == {}

    async def test_tags_choose_the_access_points(
        self, collector, dashboard, published, settings
    ) -> None:
        """MERAKI_EXPORTER_COLLECTORS__AP_SIGNAL_QUALITY_TAGS: at least one of these tags."""
        settings.collectors.ap_signal_quality_tags = ["core", "edge"]
        serve(dashboard, device(tags=("edge", "old")), device(AP2, tags=("other",)), device(AP3))
        dashboard.reply(SIGNAL, [signal_row(-61, 33)])

        await collector.collect()

        assert serials(published, self.RSSI) == {AP}
        assert len(dashboard.sent(SIGNAL)) == 1

    async def test_switched_off(self, collector, dashboard, published, settings) -> None:
        """MERAKI_EXPORTER_COLLECTORS__COLLECT_AP_SIGNAL_QUALITY=false sends nothing."""
        settings.collectors.collect_ap_signal_quality = False
        serve(dashboard)

        await collector.collect()

        assert dashboard.sent(SIGNAL) == []

    async def test_one_failure_leaves_the_others(self, collector, dashboard, published) -> None:
        """An access point that did not answer has no series."""
        serve(dashboard, device(), device(AP2, network="N_2"))
        dashboard.reply(SIGNAL, EXHAUSTED, networkId="N_1")
        dashboard.reply(SIGNAL, [signal_row(-70, 20)], networkId="N_2")

        await collector.collect()

        assert serials(published, self.RSSI) == {AP2}

    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> list[float]:
        """Provide a clock the test can move, in seconds."""
        now = [1000.0]
        monkeypatch.setattr(
            "meraki_dashboard_exporter.collectors.devices.mr.signal_quality._monotonic",
            lambda: now[0],
        )
        return now

    def asked(self, dashboard: FakeDashboard, start: int = 0) -> list[str]:
        """Return the access points asked for since the given request."""
        return [item.query["deviceSerial"] for item in dashboard.sent(SIGNAL)[start:]]

    async def test_large_fleet_is_covered_over_several_runs(
        self, collector, dashboard, published, settings, rate_limiter, clock
    ) -> None:
        """#996: each run asks for a few, never the same one twice, then the oldest first."""
        settings.api.per_fetch_deadline_seconds = 120
        rate_limiter.effective_rate_per_second.return_value = 2 / 60
        fleet = [device(f"Q2XX-0000-000{number}") for number in range(1, 6)]
        serve(dashboard, *fleet)
        dashboard.reply(SIGNAL, [signal_row(-61, 33)])
        runs = []
        for _ in range(4):
            start = len(dashboard.sent(SIGNAL))
            await collector.collect()
            runs.append(set(self.asked(dashboard, start)))
            clock[0] += 100

        assert [len(run) for run in runs] == [2, 2, 1, 0]
        assert set.union(*runs) == serials(published, self.RSSI) == {row["serial"] for row in fleet}
        clock[0] += 3600
        start = len(dashboard.sent(SIGNAL))
        await collector.collect()
        assert set(self.asked(dashboard, start)) == runs[0]

    async def test_failed_access_point_is_retried_after_the_gap(
        self, collector, dashboard, published, settings, clock
    ) -> None:
        """MERAKI_EXPORTER_SCHEDULER__FAILURE_RETRY_SECONDS spaces the retry of that one only."""
        serve(dashboard, device(), device(AP2, network="N_2"))
        dashboard.reply(SIGNAL, EXHAUSTED, networkId="N_1")
        dashboard.reply(SIGNAL, [signal_row(-70, 20)], networkId="N_2")
        await collector.collect()
        dashboard.reply(SIGNAL, [signal_row(-61, 33)], networkId="N_1")
        clock[0] += 10
        await collector.collect()
        early = self.asked(dashboard)
        clock[0] += settings.scheduler.failure_retry_seconds

        await collector.collect()

        assert sorted(early) == [AP, AP2]
        assert self.asked(dashboard)[2:] == [AP]
        assert published.value(self.RSSI, serial=AP) == -61


class TestNetworkFilter(ExcludesNetwork):
    """docs/config.md: an excluded network is not collected."""

    async def test_unattributed_ap_rows_are_dropped(self, collector, dashboard, published) -> None:
        """A per-AP inventory row without a network does not become org-wide data."""
        serve(dashboard, device(model="CW9166I"), device(AP2, "CW9166I", "N_2"))
        dashboard.reply(CONTROLLERS, items(controller_row(), controller_row(AP2, network=None)))
        dashboard.reply(PROFILES, items(profile_row(), {**profile_row(AP2), "network": None}))

        await collector.collect()

        for metric in (TestControllers.INFO, TestControllers.JOINED, TestRfProfiles.METRIC):
            assert serials(published, metric) == {AP}, metric

    async def test_excluded_network_publishes_nothing(
        self, collector, dashboard, published
    ) -> None:
        """Org-wide answers include excluded networks, so their rows are dropped."""
        serve(dashboard, device(model="CW9166I"), device(AP2, "CW9166I", "N_2"))
        both = ((AP, "N_1"), (AP2, "N_2"))

        def placed(make: Any, *args: Any) -> list[dict[str, Any]]:
            return [
                {**make(*args), "serial": serial, "network": {"id": network, "name": "Site"}}
                for serial, network in both
            ]

        dashboard.reply(CLIENTS, items(*placed(client_row)))
        dashboard.reply(ETHERNET, placed(ethernet_row))
        dashboard.reply(
            LOSS, [loss_row(serial=serial, network=network) for serial, network in both]
        )
        dashboard.reply(NETWORK_LOSS, [loss_row(serial=None, network=item) for _, item in both])
        dashboard.reply(CPU, {"items": placed(cpu_row, AP, 1, 65536)})
        dashboard.reply(MODES, {"items": placed(mode_row, ("2026-01-01T00:00:00Z", "full"))})
        dashboard.reply(RADIOS, items(*placed(radio_row, service_set())))
        dashboard.reply(PROFILES, items(*placed(profile_row)))
        dashboard.reply(CONTROLLERS, items(*placed(controller_row)))
        dashboard.reply(CONNECTIONS, [connection_row()])
        dashboard.reply(SSIDS, [ssid_row(0, "Lab")])
        dashboard.reply(SIGNAL, [signal_row(-61, 33)])

        await collector.collect()

        for metric in (
            "meraki_mr_clients_connected",
            "meraki_mr_connection_stats_count",
            POWER,
            AC,
            SPEED,
            AGGREGATION,
            "meraki_mr_packets_count",
            "meraki_mr_network_packets_count",
            "meraki_mr_network_packet_loss_total_percent",
            "meraki_mr_cpu_load_5min",
            "meraki_mr_power_mode",
            CHANNEL,
            "meraki_mr_rf_profile_info",
            "meraki_mr_wireless_controller_info",
            "meraki_mr_wireless_controller_joined_timestamp_seconds",
            "meraki_mr_ssid_firewall_rules",
            "meraki_mr_signal_rssi_dbm",
        ):
            networks = {dict(key)["network_id"] for key in published.series(metric)}
            assert networks == {"N_1"}, metric
        for operation in (CONNECTIONS, SSIDS, SIGNAL):
            assert {item.path["networkId"] for item in dashboard.sent(operation)} == {"N_1"}


FAILURES = [
    (CLIENTS, "meraki_mr_clients_connected"),
    (CONNECTIONS, "meraki_mr_connection_stats_count"),
    (ETHERNET, POWER),
    (LOSS, "meraki_mr_packets_count"),
    (NETWORK_LOSS, "meraki_mr_network_packets_count"),
    (CPU, "meraki_mr_cpu_load_5min"),
    (MODES, "meraki_mr_power_mode"),
    (RADIOS, CHANNEL),
    (SSID_USAGE, "meraki_mr_ssid_usage_total_bytes"),
    (PROFILES, "meraki_mr_rf_profile_info"),
    (CONTROLLERS, "meraki_mr_wireless_controller_info"),
    (SSIDS, "meraki_mr_ssid_firewall_rules"),
    (SIGNAL, "meraki_mr_signal_rssi_dbm"),
]


class TestFailures(WirelessBehaviour):
    """A request that failed is counted, publishes nothing and stops nothing else."""

    @pytest.mark.parametrize(("operation", "metric"), FAILURES, ids=[item[0] for item in FAILURES])
    async def test_failure_is_an_exporter_error(
        self, collector, dashboard, published, operation: str, metric: str
    ) -> None:
        """The metrics page: io_m7kni_exporter_collector_errors_total counts collector errors."""
        serve(dashboard, device(model="CW9166I"))
        dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        assert published.series(metric) == {}
        assert failures(published) == 1

    @pytest.mark.parametrize(
        "operation", [operation for operation, _ in FAILURES if operation != CLIENTS]
    )
    async def test_refused_request_leaves_the_rest(
        self, collector, dashboard, published, operation: str
    ) -> None:
        """A 400 for one operation does not stop the others."""
        serve(dashboard, device(model="CW9166I"))
        dashboard.reply(CLIENTS, items(client_row()))
        dashboard.reply(operation, {"errors": ["Bad request"]}, status=400)

        await collector.collect()

        assert published.value("meraki_mr_clients_connected", serial=AP) == 7
        assert failures(published) == 1

    @pytest.mark.parametrize("operation", [operation for operation, _ in FAILURES])
    async def test_unavailable_operation_is_quiet(
        self, collector, dashboard, published, operation: str
    ) -> None:
        """docs/upgrading.md: "An endpoint that answers 402 or 404 adds nothing here"."""
        serve(dashboard, device(model="CW9166I"))
        dashboard.reply(operation, {"errors": ["Not found"]}, status=404)

        await collector.collect()

        assert failures(published) == 0

    async def test_quiet_organisation_has_no_errors(self, collector, dashboard, published) -> None:
        """Empty answers are valid."""
        serve(dashboard, device(model="CW9166I"))

        await collector.collect()

        assert published.series(ERRORS) == {}


class TestSchedule(WirelessBehaviour):
    """docs/observability/scheduler.md: a group runs when its interval has passed."""

    @pytest.fixture
    def expiration(self, settings: Settings) -> MetricExpirationManager:
        """Track series lifetimes."""
        return MetricExpirationManager(settings)

    @pytest.fixture
    def scheduler(self, settings: Settings, rate_limiter: Any) -> EndpointScheduler:
        """Schedule a small organisation with Catalyst access points."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(DeviceCollector.endpoint_groups)
        scheduler.resolve(self.shape(catalyst=1))
        return scheduler

    @staticmethod
    def shape(catalyst: int) -> OrgShape:
        """Size the organisation."""
        sizes = dict.fromkeys(OrgShape.__dataclass_fields__, 1)
        return OrgShape(**{**sizes, "org_id": "1", "catalyst_ap_count": catalyst})

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, scheduler, expiration
    ) -> DeviceCollector:
        """Build the collector with the real scheduler, as the manager does."""
        return DeviceCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
            expiration_manager=expiration,
        )

    # Two groups keep their own clock for each network or access point, so a failure in them is
    # counted as a collector error and not as a failed group.
    SELF_PACED = {"mr_ssid_firewall": (SSIDS,), "mr_signal_quality": (SIGNAL,)}
    GROUPS = {
        "mr_wireless_clients": (CLIENTS,),
        "mr_connection_stats": (CONNECTIONS,),
        "mr_ethernet_status": (ETHERNET,),
        "mr_packet_loss": (LOSS, NETWORK_LOSS),
        "mr_cpu_load": (CPU,),
        "mr_ssid_status": (RADIOS,),
        "mr_ssid_usage": (SSID_USAGE,),
        "mr_rf_profiles": (PROFILES,),
        "mr_power_mode": (MODES,),
        "mr_wireless_controller": (CONTROLLERS,),
    }

    @staticmethod
    def failed_groups() -> set[str]:
        """Return the groups the scheduler has counted as failed."""
        metric = "meraki_exporter_scheduler_group_failures_total"
        return {dict(key)["group"] for key in PublishedMetrics(REGISTRY).series(metric)}

    async def test_groups_wait_for_their_interval(self, collector, dashboard, inventory) -> None:
        """A group that just succeeded, with or without rows, is not due again."""
        serve(dashboard, device(model="CW9166I"))
        await collector.collect()
        await inventory.invalidate()

        await collector.collect()

        assert self.failed_groups() == set()
        for operations in (self.GROUPS | self.SELF_PACED).values():
            for operation in operations:
                assert len(dashboard.sent(operation)) == 1, operation

    @pytest.mark.parametrize("group", [*GROUPS, *SELF_PACED])
    async def test_failure_is_retried(
        self, collector, dashboard, inventory, monkeypatch: pytest.MonkeyPatch, group: str
    ) -> None:
        """#629: a failed group is not marked as run, so it is asked again after the retry gap."""
        operations = (self.GROUPS | self.SELF_PACED)[group]
        serve(dashboard, device(model="CW9166I"))
        for operation in operations:
            dashboard.reply(operation, EXHAUSTED)
        await collector.collect()
        failed = self.failed_groups()
        await inventory.invalidate()
        clock = time.monotonic
        later = Settings().scheduler.failure_retry_seconds + 1
        monkeypatch.setattr(time, "monotonic", lambda: clock() + later)
        monkeypatch.setattr(
            "meraki_dashboard_exporter.collectors.devices.mr.firewall.monotonic", time.monotonic
        )

        await collector.collect()

        assert failed == ({group} & set(self.GROUPS))
        for operation in operations:
            assert len(dashboard.sent(operation)) == 2

    @pytest.mark.parametrize("operation", [CONNECTIONS, CPU])
    async def test_partial_success_is_a_run(
        self, collector, dashboard, settings, monkeypatch: pytest.MonkeyPatch, operation: str
    ) -> None:
        """#629: one network or batch that answered is enough for the group."""
        monkeypatch.setattr(asyncio, "sleep", AsyncMock())
        settings.api.batch_size = 1
        serve(dashboard, device(model="CW9166I"), device(AP2, "CW9166I", "N_2"))
        answers = iter([EXHAUSTED, EMPTY[operation]])
        answer = dashboard._answer

        def first_fails(request: Any) -> Any:
            if operation == CONNECTIONS:
                return answer(request)
            if request.url.path.endswith("/cpu/load/history"):
                dashboard.reply(CPU, next(answers))
            return answer(request)

        monkeypatch.setattr(dashboard, "_answer", first_fails)
        if operation == CONNECTIONS:
            dashboard.reply(CONNECTIONS, EXHAUSTED, networkId="N_1")

        await collector.collect()

        assert len(dashboard.sent(operation)) == 2
        assert self.failed_groups() == set()

    async def test_connection_stats_gate_empty_success_marks_ran(
        self, collector, dashboard, inventory
    ) -> None:
        """MR_CONNECTION_STATS is marked run when wireless networks return empty lists."""
        serve(dashboard, device(model="CW9166I"), device(AP2, "CW9166I", "N_2"))

        await collector.collect()
        await inventory.invalidate()
        await collector.collect()

        assert len(dashboard.sent(CONNECTIONS)) == 2
        assert self.failed_groups() == set()

    async def test_connection_stats_gate_partial_success_marks_ran(
        self, collector, dashboard, published, inventory
    ) -> None:
        """MR_CONNECTION_STATS is marked run when at least one wireless network succeeds."""
        serve(dashboard, device(model="CW9166I"), device(AP2, "CW9166I", "N_2"))
        dashboard.reply(CONNECTIONS, EXHAUSTED, networkId="N_1")
        dashboard.reply(CONNECTIONS, [connection_row(AP2)], networkId="N_2")

        await collector.collect()
        await inventory.invalidate()
        await collector.collect()

        assert len(dashboard.sent(CONNECTIONS)) == 2
        assert serials(published, "meraki_mr_connection_stats_count") == {AP2}
        assert failures(published) == 1
        assert self.failed_groups() == set()

    async def test_connection_stats_gate_total_failure_leaves_gate_open(
        self, collector, dashboard, published, inventory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """MR_CONNECTION_STATS is not marked run when every wireless network fails."""
        serve(dashboard, device(model="CW9166I"), device(AP2, "CW9166I", "N_2"))
        dashboard.reply(CONNECTIONS, EXHAUSTED, networkId="N_1")
        dashboard.reply(CONNECTIONS, EXHAUSTED, networkId="N_2")

        await collector.collect()

        assert "mr_connection_stats" in self.failed_groups()
        assert published.series("meraki_mr_connection_stats_count") == {}
        assert failures(published) == 2

        await inventory.invalidate()
        clock = time.monotonic
        later = Settings().scheduler.failure_retry_seconds + 1
        monkeypatch.setattr(time, "monotonic", lambda: clock() + later)

        await collector.collect()

        assert len(dashboard.sent(CONNECTIONS)) == 4

    @pytest.mark.parametrize(
        ("operation", "path"),
        [(CONNECTIONS, "/devices/connectionStats"), (CPU, "/cpu/load/history")],
    )
    async def test_fetch_deadline_is_for_each_network_or_batch(
        self, collector, dashboard, settings, monkeypatch: pytest.MonkeyPatch, operation, path
    ) -> None:
        """A slow first network or batch does not use up the time of the ones after it."""
        monkeypatch.setattr(asyncio, "sleep", AsyncMock())
        settings.api.batch_size = 1
        settings.api.per_fetch_deadline_seconds = 120
        # Serialize concurrent subcollections and network tasks so each request's
        # simulated +70s advance to the shared loop clock does not expire siblings.
        settings.api.concurrency_limit = 1
        serve(
            dashboard,
            device(model="CW9166I"),
            device(AP2, "CW9166I", "N_2"),
            device(AP3, "CW9166I", "N_3"),
        )
        loop, answer = asyncio.get_running_loop(), dashboard._answer
        clock, late = loop.time, [0.0]
        monkeypatch.setattr(loop, "time", lambda: clock() + late[0])

        def slow(request: Any) -> Any:
            # Each request takes 70 seconds of the loop's clock.
            if request.url.path.endswith(path):
                late[0] += 70
            return answer(request)

        monkeypatch.setattr(dashboard, "_answer", slow)

        await collector.collect()

        assert len(dashboard.sent(operation)) == 3
        assert self.failed_groups() == set()

    @pytest.mark.parametrize("operation", [LOSS, NETWORK_LOSS])
    async def test_one_packet_request_is_enough(self, collector, dashboard, operation: str) -> None:
        """#629: the group ran when either of its two requests answered."""
        serve(dashboard)
        dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        assert self.failed_groups() == set()

    async def test_standard_profile_leaves_out_the_self_paced_groups(
        self, collector, dashboard, settings, scheduler
    ) -> None:
        """MERAKI_EXPORTER_COLLECTORS__PROFILE: standard stops before the priority 4 groups."""
        settings.collectors.profile = "standard"
        scheduler.resolve(self.shape(catalyst=1))
        serve(dashboard)
        dashboard.reply(SSIDS, [ssid_row(0, "Lab")])

        await collector.collect()

        assert len(dashboard.sent(CONNECTIONS)) == 1
        for operation in (SIGNAL, SSIDS, L3, L7):
            assert dashboard.sent(operation) == [], operation

    async def test_controllers_need_a_catalyst_access_point(
        self, collector, dashboard, scheduler
    ) -> None:
        """The mr/AGENTS.md page: the list is not asked for without a Catalyst access point."""
        serve(dashboard)
        scheduler.resolve(self.shape(catalyst=0))

        await collector.collect()

        assert dashboard.sent(CONTROLLERS) == []

    LIFETIMES = {
        "mr_wireless_clients": (CLIENTS, items(client_row()), "meraki_mr_clients_connected"),
        "mr_connection_stats": (
            CONNECTIONS,
            [connection_row()],
            "meraki_mr_connection_stats_count",
        ),
        "mr_ethernet_status": (ETHERNET, [ethernet_row()], SPEED),
        "mr_packet_loss": (LOSS, [loss_row()], "meraki_mr_packets_count"),
        "mr_cpu_load": (CPU, {"items": [cpu_row(AP, 1, 65536)]}, "meraki_mr_cpu_load_5min"),
        "mr_ssid_status": (RADIOS, items(radio_row(service_set())), CHANNEL),
        "mr_ssid_usage": (SSID_USAGE, [usage_row()], "meraki_mr_ssid_usage_total_bytes"),
        "mr_rf_profiles": (PROFILES, items(profile_row()), "meraki_mr_rf_profile_info"),
        "mr_power_mode": (
            MODES,
            {"items": [mode_row(("2026-01-01T00:00:00Z", "full"))]},
            "meraki_mr_power_mode",
        ),
        "mr_wireless_controller": (
            CONTROLLERS,
            items(controller_row()),
            "meraki_mr_wireless_controller_info",
        ),
        "mr_ssid_firewall": (SSIDS, [ssid_row(0, "Lab")], "meraki_mr_ssid_firewall_rules"),
        "mr_signal_quality": (SIGNAL, [signal_row(-61, 33)], "meraki_mr_signal_rssi_dbm"),
    }

    @pytest.mark.parametrize("group", LIFETIMES)
    async def test_series_live_as_long_as_their_group(
        self,
        collector,
        dashboard,
        published,
        scheduler,
        expiration,
        settings,
        monkeypatch: pytest.MonkeyPatch,
        group: str,
    ) -> None:
        """docs/config.md: a series lives for its group's interval times the TTL multiplier."""
        operation, body, metric = self.LIFETIMES[group]
        serve(dashboard, device(model="CW9166I"))
        dashboard.reply(operation, body)
        lifetime = (
            scheduler.interval_for(EndpointGroupName(group))
            * settings.monitoring.metric_ttl_multiplier
        )
        await collector.collect()
        alive = []
        wall = time.time
        for age in (lifetime - 60, lifetime + 60):
            monkeypatch.setattr(time, "time", lambda age=age: wall() + age)
            await expiration._cleanup_expired_metrics()
            alive.append(bool(published.series(metric)))

        assert alive == [True, False]


class DataLogs(WirelessBehaviour):
    """Builds the collector with a live data-log channel, docs/observability/otel.md."""

    EVENTS: str | None = None
    IDENTIFIERS = "false"

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Switch the channel on."""
        monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__ENABLED", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__ENDPOINT", "http://192.0.2.1:4317")
        monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__INCLUDE_IDENTIFIERS", self.IDENTIFIERS)
        if self.EVENTS is not None:
            monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__EVENTS", self.EVENTS)
        return Settings()

    @pytest.fixture
    def exported(self) -> InMemoryLogRecordExporter:
        """Receive the records."""
        return InMemoryLogRecordExporter()

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, exported
    ) -> DeviceCollector:
        """Build the collector as the manager does."""
        return DeviceCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            data_log_emitter=DataLogEmitter(
                settings, registry=CollectorRegistry(), exporter=exported
            ),
        )

    @staticmethod
    def records(exported: InMemoryLogRecordExporter, event: str) -> list[dict[str, Any]]:
        """Return the attributes of each record of one event."""
        found = [dict(item.log_record.attributes or {}) for item in exported.get_finished_logs()]
        return [item for item in found if item["event.name"] == event]


def client_loss_row(identifier: str = "k01", network: str = "N_1", **fields: Any) -> dict[str, Any]:
    """Build one packet loss row of a client."""
    return {
        **loss_row(serial=None, network=network),
        "client": {"id": identifier, "mac": "02:00:00:00:00:77"},
        **fields,
    }


def network_client(identifier: str = "k01", **fields: Any) -> dict[str, Any]:
    """Build one online wireless client."""
    return {
        "id": identifier,
        "mac": "02:00:00:00:00:77",
        "description": "Laptop",
        "status": "Online",
        "recentDeviceConnection": "Wireless",
        "recentDeviceSerial": AP,
        "ssid": "Lab",
        **fields,
    }


PACKET_EVENT = "meraki.wireless.client.packet_loss"
SIGNAL_EVENT = "meraki.wireless.client.signal_quality"


class TestClientLogs(DataLogs):
    """One record for each wireless client."""

    async def test_packet_loss(self, collector, dashboard, published, exported) -> None:
        """Loss in both directions, without the MAC address.

        The attribute names of the figures are current behaviour: docs/observability/otel.md calls
        the record layout experimental and lists only the shared ones.
        """
        serve(dashboard)
        dashboard.reply(CLIENT_LOSS, [client_loss_row()])

        await collector.collect()

        (record,) = self.records(exported, PACKET_EVENT)
        assert record["org.id"] == "1"
        assert record["network.id"] == "N_1"
        assert record["client.id"] == "k01"
        assert "client.mac" not in record
        window = int(dashboard.sent(CLIENT_LOSS)[0].query["timespan"])
        assert record["data.window_seconds"] == window
        figures = {
            key: value for key, value in record.items() if "stream." in key or "total." in key
        }
        assert figures == {
            "downstream.total_packets": 1000,
            "downstream.lost_packets": 10,
            "downstream.loss_percent": 1.0,
            "upstream.total_packets": 500,
            "upstream.lost_packets": 20,
            "upstream.loss_percent": 4.0,
            "total.loss_percent": pytest.approx(2.0),
        }

    async def test_signal_quality(self, collector, dashboard, exported) -> None:
        """Each online wireless client is asked for on its own."""
        serve(dashboard)
        dashboard.reply(
            NETWORK_CLIENTS,
            [network_client(), network_client("k02", recentDeviceConnection="Wired", ssid=None)],
        )
        dashboard.reply(SIGNAL, [signal_row(-58, 37), signal_row(None, None, 1)])

        await collector.collect()

        (record,) = self.records(exported, SIGNAL_EVENT)
        assert (record["client.id"], record["network.id"]) == ("k01", "N_1")
        assert (record["signal.rssi_dbm"], record["signal.snr_db"]) == (-58, 37)
        assert "client.mac" not in record

    async def test_client_without_a_reading(self, collector, dashboard, exported) -> None:
        """Null figures (recorded) make no record."""
        serve(dashboard)
        dashboard.reply(NETWORK_CLIENTS, [network_client()])
        dashboard.reply(SIGNAL, [signal_row(None, None)])

        await collector.collect()

        assert self.records(exported, SIGNAL_EVENT) == []

    async def test_client_limit(self, collector, dashboard, exported, settings) -> None:
        """MERAKI_EXPORTER_API__CLIENT_SIGNAL_QUALITY_MAX_CLIENTS caps each network."""
        settings.api.client_signal_quality_max_clients = 2
        settings.collectors.collect_ap_signal_quality = False
        serve(dashboard)
        dashboard.reply(NETWORK_CLIENTS, [network_client(f"k0{number}") for number in range(4)])
        dashboard.reply(SIGNAL, [signal_row(-58, 37)])

        await collector.collect()

        assert len(self.records(exported, SIGNAL_EVENT)) == 2
        assert len(dashboard.sent(SIGNAL)) == 2

    async def test_fetch_deadline_is_for_each_request(
        self, collector, dashboard, exported, settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """MERAKI_EXPORTER_API__PER_FETCH_DEADLINE_SECONDS bounds one request, not the whole run."""
        settings.collectors.collect_ap_signal_quality = False
        settings.api.per_fetch_deadline_seconds = 120
        settings.api.concurrency_limit = 1
        serve(dashboard)
        dashboard.reply(NETWORK_CLIENTS, [network_client(f"k0{number}") for number in range(4)])
        dashboard.reply(SIGNAL, [signal_row(-58, 37)])
        loop, answer = asyncio.get_running_loop(), dashboard._answer
        clock, late = loop.time, [0.0]
        monkeypatch.setattr(loop, "time", lambda: clock() + late[0])

        def slow(request: Any) -> Any:
            # Each request takes 50 seconds of the loop's clock.
            if request.url.path.endswith("/signalQualityHistory"):
                late[0] += 50
            return answer(request)

        monkeypatch.setattr(dashboard, "_answer", slow)

        await collector.collect()

        assert late == [200]
        assert len(self.records(exported, SIGNAL_EVENT)) == 4

    async def test_signal_interval(
        self, collector, dashboard, inventory, monkeypatch: pytest.MonkeyPatch, settings
    ) -> None:
        """MERAKI_EXPORTER_API__CLIENT_SIGNAL_QUALITY_INTERVAL, 600 seconds by default."""
        settings.collectors.collect_ap_signal_quality = False
        serve(dashboard)
        dashboard.reply(NETWORK_CLIENTS, [network_client()])
        dashboard.reply(SIGNAL, [signal_row(-58, 37)])
        wall, steady = time.time, time.monotonic
        counts = []
        for offset in (0, 300, 700):
            monkeypatch.setattr(time, "time", lambda offset=offset: wall() + offset)
            monkeypatch.setattr(time, "monotonic", lambda offset=offset: steady() + offset)
            await inventory.invalidate()
            await collector.collect()
            counts.append(len(dashboard.sent(SIGNAL)))

        assert counts == [1, 1, 2]

    @pytest.mark.parametrize("operation", [CLIENT_LOSS, NETWORK_CLIENTS, SIGNAL])
    async def test_failure_is_an_exporter_error(
        self, collector, dashboard, published, exported, settings, operation: str
    ) -> None:
        """A failed request is counted once and leaves the access point series alone."""
        settings.collectors.collect_ap_signal_quality = False
        serve(dashboard)
        dashboard.reply(CLIENTS, items(client_row()))
        dashboard.reply(NETWORK_CLIENTS, [network_client()])
        dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        assert published.value("meraki_mr_clients_connected", serial=AP) == 7
        assert failures(published) == 1

    async def test_failed_packet_loss_leaves_signal_quality(
        self, collector, dashboard, exported
    ) -> None:
        """#637: the two events do not depend on each other."""
        serve(dashboard)
        dashboard.reply(CLIENT_LOSS, EXHAUSTED)
        dashboard.reply(NETWORK_CLIENTS, [network_client()])
        dashboard.reply(SIGNAL, [signal_row(-58, 37)])

        await collector.collect()

        assert len(self.records(exported, SIGNAL_EVENT)) == 1

    async def test_failed_network_leaves_the_others(self, collector, dashboard, exported) -> None:
        """A network that did not list its clients costs only its own records."""
        serve(dashboard, device(), device(AP2, network="N_2"), device(AP3, network="N_3"))
        dashboard.reply(NETWORK_CLIENTS, [network_client()])
        dashboard.reply(NETWORK_CLIENTS, EXHAUSTED, networkId="N_2")
        dashboard.reply(SIGNAL, [signal_row(-58, 37)])

        await collector.collect()

        found = {item["network.id"] for item in self.records(exported, SIGNAL_EVENT)}
        assert found == {"N_1", "N_3"}


class TestClientLogIdentifiers(DataLogs):
    """MERAKI_EXPORTER_OTEL__LOGS__INCLUDE_IDENTIFIERS=true."""

    IDENTIFIERS = "true"

    async def test_records_carry_the_address(self, collector, dashboard, exported) -> None:
        """The operator asked for identifiers."""
        serve(dashboard)
        dashboard.reply(CLIENT_LOSS, [client_loss_row()])
        dashboard.reply(NETWORK_CLIENTS, [network_client()])
        dashboard.reply(SIGNAL, [signal_row(-58, 37)])

        await collector.collect()

        for event in (PACKET_EVENT, SIGNAL_EVENT):
            (record,) = self.records(exported, event)
            assert record["client.mac"] == "02:00:00:00:00:77", event


class TestClientLogAllowlist(DataLogs):
    """MERAKI_EXPORTER_OTEL__LOGS__EVENTS."""

    EVENTS = '["meraki.wireless.client.packet_loss"]'

    async def test_other_event_costs_nothing(
        self, collector, dashboard, exported, settings
    ) -> None:
        """docs/observability/otel.md: an event that is not listed makes no API call."""
        settings.collectors.collect_ap_signal_quality = False
        serve(dashboard)
        dashboard.reply(CLIENT_LOSS, [client_loss_row()])

        await collector.collect()

        assert len(self.records(exported, PACKET_EVENT)) == 1
        assert dashboard.sent(NETWORK_CLIENTS) == []
        assert dashboard.sent(SIGNAL) == []


class TestClientLogFilter(DataLogs):
    """The network filter covers data logs too."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude network N_2 and switch the channel on."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", '["N_2"]')
        monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__ENABLED", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_OTEL__LOGS__ENDPOINT", "http://192.0.2.1:4317")
        return Settings()

    async def test_excluded_network_has_no_records(self, collector, dashboard, exported) -> None:
        """Org-wide answers include excluded networks."""
        serve(dashboard, device(), device(AP2, network="N_2"))
        dashboard.reply(CLIENT_LOSS, [client_loss_row(), client_loss_row("k02", "N_2")])

        await collector.collect()

        assert [item["client.id"] for item in self.records(exported, PACKET_EVENT)] == ["k01"]
        assert {item.path["networkId"] for item in dashboard.sent(NETWORK_CLIENTS)} == {"N_1"}


class TestSwitchedOff(WirelessBehaviour):
    """The data-log channel is off by default."""

    async def test_no_client_requests(self, collector, dashboard) -> None:
        """docs/observability/otel.md: a disabled event costs no API call."""
        serve(dashboard)

        await collector.collect()

        assert dashboard.sent(CLIENT_LOSS) == []
        assert dashboard.sent(NETWORK_CLIENTS) == []
