"""What the exporter publishes for switches.

Operation pages are under https://developer.cisco.com/meraki/api-v1/. "Metrics page" means
docs/metrics/metrics.md. Field shapes come from spec/meraki-openapi.json.gz and from the recorded
switch responses in tests/harness/corpus.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from prometheus_client import REGISTRY
from structlog.testing import capture_logs

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.scheduler import EndpointScheduler
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

PORT_STATUS = "meraki_ms_port_status"
PORT_INFO = "meraki_ms_port_info"
PORT_ERROR = "meraki_ms_port_error_active"
PORT_WARNING = "meraki_ms_port_warning_active"
STP_STATE = "meraki_ms_port_stp_state"
AUTH_STATUS = "meraki_ms_port_8021x_status"
AUTH_ACTIVE = "meraki_ms_port_8021x_active"
NEIGHBOR = "meraki_ms_port_neighbor_present"
TRAFFIC = "meraki_ms_port_traffic_bytes_per_second"
USAGE_BYTES = "meraki_ms_port_usage_bytes"
CLIENT_COUNT = "meraki_ms_port_client_count"
PORT_ENERGY = "meraki_ms_poe_port_energy_joules"
SWITCH_ENERGY = "meraki_ms_poe_total_energy_joules"
NETWORK_ENERGY = "meraki_ms_poe_network_total_energy_joules"
POWER = "meraki_ms_power_usage_watts"
PORTS_ACTIVE = "meraki_ms_ports_active"
PORTS_INACTIVE = "meraki_ms_ports_inactive"
BY_MEDIA = "meraki_ms_ports_by_media"
BY_SPEED = "meraki_ms_ports_by_link_speed"
POE_DRAW = "meraki_ms_org_poe_draw_watts"
STP_PRIORITY = "meraki_ms_stp_priority"
DHCP_SEEN = "meraki_ms_dhcp_servers_seen_count"
DAI_SUPPORTED = "meraki_ms_dai_supported"
DAI_TRUSTED = "meraki_ms_dai_trusted_port_configured"
LAGS = "meraki_ms_link_aggregations"
LAG_MEMBER = "meraki_ms_link_aggregation_member"
PSU = "meraki_ms_power_supply_status"
STACK_MEMBERS = "meraki_ms_stack_members"
STACK_MEMBER = "meraki_ms_stack_member_status"
ERRORS = "io_m7kni_exporter_collector_errors_total"

STATUSES_OP = "getOrganizationSwitchPortsStatusesBySwitch"
USAGE_OP = "getOrganizationSwitchPortsUsageHistoryByDeviceByInterval"
CLIENTS_OP = "getOrganizationSwitchPortsClientsOverviewByDevice"
SWITCH_OP = "getDeviceSwitchPortsStatuses"
PACKETS_OP = "getDeviceSwitchPortsStatusesPackets"
OVERVIEW_OP = "getOrganizationSwitchPortsOverview"
DRAW_OP = "getOrganizationSummarySwitchPowerHistory"
STP_OP = "getNetworkSwitchStp"
DHCP_OP = "getNetworkSwitchDhcpV4ServersSeen"
DAI_OP = "getNetworkSwitchDhcpServerPolicyArpInspectionWarningsByDevice"
LAGS_OP = "getNetworkSwitchLinkAggregations"
STACKS_OP = "getNetworkSwitchStacks"
PSU_OP = "getOrganizationDevicesPowerModulesStatusesByDevice"

# The series each operation feeds.
FAMILIES_OF = {
    STATUSES_OP: (PORT_STATUS, PORT_INFO, PORT_ERROR, STP_STATE, AUTH_STATUS, AUTH_ACTIVE),
    USAGE_OP: (TRAFFIC, USAGE_BYTES, CLIENT_COUNT, PORT_ENERGY, SWITCH_ENERGY, POWER),
    PACKETS_OP: ("meraki_ms_port_packets_count", "meraki_ms_port_packets_rate"),
    OVERVIEW_OP: (PORTS_ACTIVE, PORTS_INACTIVE, BY_MEDIA, BY_SPEED),
    DRAW_OP: (POE_DRAW,),
    STP_OP: (STP_PRIORITY,),
    DHCP_OP: (DHCP_SEEN,),
    DAI_OP: (DAI_SUPPORTED, DAI_TRUSTED),
    LAGS_OP: (LAGS, LAG_MEMBER),
    STACKS_OP: (STACK_MEMBERS, STACK_MEMBER),
    PSU_OP: (PSU,),
}
# The scheduler group each operation belongs to, docs/observability/scheduler.md.
GROUP_OF = {
    STATUSES_OP: "ms_port_status",
    USAGE_OP: "ms_port_usage",
    OVERVIEW_OP: "ms_port_overview",
    DRAW_OP: "ms_power_summary",
    DHCP_OP: "ms_dhcp_security",
    LAGS_OP: "ms_link_aggregations",
    STACKS_OP: "ms_stacks",
    PSU_OP: "ms_power",
}

SWITCH = "Q2XX-0000-0001"
OTHER = "Q2XX-0000-0002"
SENSOR = "Q2XX-0000-0003"
EXHAUSTED = {"errors": ["Reached retry limit"]}

LABELS = {
    "org_id": "1",
    "network_id": "N_1",
    "serial": SWITCH,
    "model": "MS225-24P",
    "device_type": "MS",
}


def device(
    serial: str = SWITCH,
    model: str = "MS225-24P",
    product: str = "switch",
    network: str = "N_1",
) -> dict[str, Any]:
    """Build one getOrganizationDevices row."""
    return {
        "serial": serial,
        "model": model,
        "productType": product,
        "networkId": network,
        "name": "Core",
        "mac": "02:00:00:00:00:01",
        "tags": [],
    }


def items(*rows: dict[str, Any]) -> dict[str, Any]:
    """Wrap rows as the organisation-wide port operations do."""
    return {
        "items": list(rows),
        "meta": {"counts": {"items": {"total": len(rows), "remaining": 0}}},
    }


def port(port_id: str = "1", **changes: Any) -> dict[str, Any]:
    """Build one port of a status answer, connected and healthy."""
    return {
        "portId": port_id,
        "name": "Uplink",
        "enabled": True,
        "status": "Connected",
        "isUplink": False,
        "errors": [],
        "warnings": [],
        "speed": "1 Gbps",
        "duplex": "full",
        "spanningTree": {"statuses": ["Forwarding"]},
        "poe": {"isAllocated": False},
        "securePort": {"active": False, "authenticationStatus": "Disabled"},
        **changes,
    }


def switch(
    *ports: dict[str, Any], serial: str = SWITCH, network: str = "N_1", model: str = "MS225-24P"
) -> dict[str, Any]:
    """Build one switch of an organisation-wide port answer."""
    return {
        "name": "Core",
        "serial": serial,
        "mac": "02:00:00:00:00:01",
        "network": {"id": network, "name": "Site"},
        "model": model,
        "ports": list(ports),
    }


def interval(
    data: tuple[int, int] | None = None,
    rate: tuple[float, float] | None = None,
    energy: float | None = None,
) -> dict[str, Any]:
    """Build one usage interval. data (KB) and rate (kbps) are (upstream, downstream)."""
    body: dict[str, Any] = {"startTs": "2026-01-01T00:00:00Z", "endTs": "2026-01-01T00:20:00Z"}
    for name, pair in (("data", data), ("bandwidth", rate)):
        if pair is not None:
            up, down = pair
            body[name] = {"usage": {"total": up + down, "upstream": up, "downstream": down}}
    if energy is not None:
        body["energy"] = {"usage": {"total": energy}}
    return body


def usage_port(*intervals: dict[str, Any], port_id: str = "1") -> dict[str, Any]:
    """Build one port of the usage history."""
    return {"portId": port_id, "intervals": list(intervals)}


def online(count: int, port_id: str = "1") -> dict[str, Any]:
    """Build one port of the clients overview."""
    return {"portId": port_id, "counts": {"byStatus": {"online": count}}}


def packet(desc: str = "Total", total: int = 30, sent: int = 20, recv: int = 10) -> dict[str, Any]:
    """Build one packet counter whose rates are a tenth of its counts."""
    return {
        "desc": desc,
        "total": total,
        "sent": sent,
        "recv": recv,
        "ratePerSec": {"total": total // 10, "sent": sent // 10, "recv": recv // 10},
    }


def overview() -> dict[str, Any]:
    """Build the port overview, from the recorded response."""
    return {
        "counts": {
            "total": 40,
            "byStatus": {
                "active": {
                    "total": 25,
                    "byMediaAndLinkSpeed": {
                        "rj45": {"10": 0, "100": 11, "1000": 9, "total": 20},
                        "sfp": {"1000": 2, "10000": 3, "total": 5},
                    },
                },
                "inactive": {
                    "total": 15,
                    "byMedia": {"rj45": {"total": 12}, "sfp": {"total": 3}},
                },
            },
        }
    }


def power_modules(
    status: str = "powering", serial: str = SWITCH, network: str = "N_1"
) -> dict[str, Any]:
    """Build one power module row. The operation sends no device model."""
    return {
        "mac": "02:00:00:00:00:01",
        "name": "Core",
        "network": {"id": network},
        "productType": "switch",
        "serial": serial,
        "tags": [],
        "slots": [{"number": 1, "serial": "PSU-1", "model": "PWR-1", "status": status}],
    }


def member(serial: str, role: str) -> dict[str, Any]:
    """Build one stack member."""
    return {
        "serial": serial,
        "name": "Core",
        "model": "C9300-24P",
        "mac": "02:00:00:00:00:01",
        "role": role,
    }


def stack(*members: dict[str, Any], stack_id: str = "8") -> dict[str, Any]:
    """Build one switch stack."""
    return {
        "id": stack_id,
        "name": "Stack",
        "serials": [item["serial"] for item in members],
        "members": list(members),
    }


def lag(*ports: str, lag_id: str = "L_1") -> dict[str, Any]:
    """Build one link aggregation of the first switch."""
    return {"id": lag_id, "switchPorts": [{"serial": SWITCH, "portId": item} for item in ports]}


def stp(*groups: tuple[int, list[str]]) -> dict[str, Any]:
    """Build a spanning tree answer from (priority, switches)."""
    return {
        "rstpEnabled": True,
        "stpBridgePriority": [
            {"stpPriority": priority, "switches": switches} for priority, switches in groups
        ],
    }


def serve(
    dashboard: FakeDashboard,
    devices: list[dict[str, Any]] | None = None,
    networks: tuple[str, ...] = ("N_1",),
) -> None:
    """Serve one organisation whose switch operations each describe the first switch."""
    devices = [device()] if devices is None else devices
    kinds = sorted({item["productType"] for item in devices})
    dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
    dashboard.reply(
        "getOrganizationNetworks",
        [{"id": n, "name": f"Site {n}", "productTypes": kinds, "tags": []} for n in networks],
    )
    dashboard.reply("getOrganizationDevices", devices)
    dashboard.reply(
        "getOrganizationDevicesAvailabilities",
        [
            {"serial": d["serial"], "status": "online", "network": {"id": d["networkId"]}}
            for d in devices
        ],
    )
    dashboard.reply("getOrganizationDevicesSystemMemoryUsageHistoryByInterval", {"items": []})
    dashboard.reply(STATUSES_OP, items(switch(port(errors=["Port disconnected"]))))
    dashboard.reply(USAGE_OP, items(switch(usage_port(interval((3, 5), (8.0, 16.0), 2.0)))))
    dashboard.reply(CLIENTS_OP, items(switch(online(4))))
    dashboard.reply(PACKETS_OP, [{"portId": "1", "packets": [packet()]}])
    dashboard.reply(OVERVIEW_OP, overview())
    dashboard.reply(DRAW_OP, [{"ts": "2026-01-01T00:20:00Z", "draw": 31.5}])
    dashboard.reply(STP_OP, stp((4096, [SWITCH])))
    dashboard.reply(DHCP_OP, [{"mac": "02:00:00:00:00:09", "isAllowed": True}])
    dashboard.reply(
        DAI_OP, [{"serial": SWITCH, "supportsInspection": True, "hasTrustedPort": False}]
    )
    dashboard.reply(LAGS_OP, [lag("1", "2")])
    dashboard.reply(STACKS_OP, [stack(member(SWITCH, "active"), member(OTHER, "standby"))])
    dashboard.reply(PSU_OP, [power_modules()])


def series(**labels: str) -> frozenset[tuple[str, str]]:
    """Key of a series of the first switch."""
    return frozenset({**LABELS, **labels}.items())


def error_count(published: PublishedMetrics) -> float:
    """Sum the collector error counter."""
    return sum(published.series(ERRORS).values())


class MSBehaviour(CollectorBehaviourTest):
    """Runs the real device collector."""

    collector_class = DeviceCollector


class PerSwitch(MSBehaviour):
    """MERAKI_EXPORTER_API__MS_PORT_STATUS_USE_ORG_ENDPOINT=false, docs/config.md."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Read ports switch by switch."""
        monkeypatch.setenv("MERAKI_EXPORTER_API__MS_PORT_STATUS_USE_ORG_ENDPOINT", "false")
        return Settings()


class PortCases:
    """Port state, which both port status operations describe in the same way."""

    def reply_ports(self, dashboard: FakeDashboard, *ports: dict[str, Any]) -> None:
        """Answer the port status operation for the first switch."""
        raise NotImplementedError

    @pytest.mark.parametrize(
        ("status", "speed", "duplex", "value"),
        [
            ("Connected", "10 Gbps", "full", 1),
            ("Connected", "100 Mbps", "half", 1),
            ("Disconnected", "", "", 0),
            ("Disabled", "", "", 0),
        ],
    )
    async def test_status(
        self, collector, dashboard, published, status: str, speed: str, duplex: str, value: int
    ) -> None:
        """The metrics page: 1 is connected. The labels are the API's own values."""
        serve(dashboard)
        self.reply_ports(dashboard, port(status=status, speed=speed, duplex=duplex))

        await collector.collect()

        assert published.series(PORT_STATUS) == {
            series(port_id="1", link_speed=speed, duplex=duplex): value
        }

    async def test_name_is_on_the_info_series(self, collector, dashboard, published) -> None:
        """A port without a name is called after its number. Current behaviour, unconfirmed."""
        serve(dashboard)
        unnamed = port("2")
        del unnamed["name"]
        self.reply_ports(dashboard, port(), unnamed)

        await collector.collect()

        keyed = {"org_id": "1", "network_id": "N_1", "serial": SWITCH}
        assert published.series(PORT_INFO) == {
            frozenset({**keyed, "port_id": "1", "port_name": "Uplink"}.items()): 1,
            frozenset({**keyed, "port_id": "2", "port_name": "Port 2"}.items()): 1,
        }

    async def test_errors_and_warnings(self, collector, dashboard, published) -> None:
        """Each one present reads 1."""
        serve(dashboard)
        self.reply_ports(
            dashboard,
            port(errors=["Port disconnected", "Loop detected"], warnings=["High broadcast rate"]),
            port("2"),
        )

        await collector.collect()

        assert published.series(PORT_ERROR) == {
            series(port_id="1", error_type="Port disconnected"): 1,
            series(port_id="1", error_type="Loop detected"): 1,
        }
        assert published.series(PORT_WARNING) == {
            series(port_id="1", warning_type="High broadcast rate"): 1
        }

    @pytest.mark.parametrize(
        "status",
        [
            "Authentication failure",
            "Authentication in progress",
            "Authentication successful",
            "Authentication timed out",
            "Disabled",
            "Enabled",
        ],
    )
    async def test_secure_port(self, collector, dashboard, published, status: str) -> None:
        """Every documented authenticationStatus."""
        serve(dashboard)
        self.reply_ports(
            dashboard, port(securePort={"active": True, "authenticationStatus": status})
        )

        await collector.collect()

        assert published.series(AUTH_STATUS) == {series(port_id="1", status=status): 1}
        assert published.series(AUTH_ACTIVE) == {series(port_id="1"): 1}

    async def test_inactive_secure_port(self, collector, dashboard, published) -> None:
        """active is false."""
        serve(dashboard)
        self.reply_ports(dashboard, port())

        await collector.collect()

        assert published.value(AUTH_ACTIVE, port_id="1") == 0

    async def test_spanning_tree(self, collector, dashboard, published) -> None:
        """statuses is a list, and may be empty."""
        serve(dashboard)
        self.reply_ports(
            dashboard,
            port(spanningTree={"statuses": ["Forwarding", "Is edge"]}),
            port("2", spanningTree={"statuses": []}),
        )

        await collector.collect()

        assert published.series(STP_STATE) == {
            series(port_id="1", state="Forwarding"): 1,
            series(port_id="1", state="Is edge"): 1,
        }

    async def test_changed_port_has_one_series(
        self, collector, dashboard, published, inventory
    ) -> None:
        """docs/stability.md and #998: the superseded series goes in the same pass."""
        serve(dashboard)
        # A second port, already in the state that the first one changes to.
        other = port(
            "2",
            spanningTree={"statuses": ["Blocking"]},
            securePort={"active": True, "authenticationStatus": "Authentication failure"},
        )
        self.reply_ports(
            dashboard, port(securePort={"active": True, "authenticationStatus": "Enabled"}), other
        )
        await collector.collect()
        self.reply_ports(
            dashboard,
            port(
                name="Renamed",
                status="Disconnected",
                speed="",
                duplex="",
                spanningTree={"statuses": ["Blocking"]},
                securePort={"active": True, "authenticationStatus": "Authentication failure"},
            ),
            other,
        )
        await inventory.invalidate()

        await collector.collect()

        assert published.series(PORT_STATUS) == {
            series(port_id="1", link_speed="", duplex=""): 0,
            series(port_id="2", link_speed="1 Gbps", duplex="full"): 1,
        }
        names = [dict(key) for key in published.series(PORT_INFO)]
        assert sorted(item["port_name"] for item in names) == ["Renamed", "Uplink"]
        assert published.series(STP_STATE) == {
            series(port_id=item, state="Blocking"): 1 for item in ("1", "2")
        }
        assert published.series(AUTH_STATUS) == {
            series(port_id=item, status="Authentication failure"): 1 for item in ("1", "2")
        }

    async def test_state_that_went_away(self, collector, dashboard, published, inventory) -> None:
        """A port that reports no state has no state series."""
        serve(dashboard)
        self.reply_ports(dashboard, port())
        await collector.collect()
        self.reply_ports(dashboard, port(spanningTree={"statuses": []}, securePort=None))
        await inventory.invalidate()

        await collector.collect()

        assert published.series(STP_STATE) == {}
        assert published.series(AUTH_STATUS) == {}

    async def test_cleared_condition(self, collector, dashboard, published, inventory) -> None:
        """The metrics page: 1 is "currently active", so a condition that ended has no series."""
        serve(dashboard)
        self.reply_ports(
            dashboard,
            port(errors=["Loop detected", "Port disconnected"], warnings=["High broadcast rate"]),
            port("2", errors=["Loop detected"]),
        )
        await collector.collect()
        self.reply_ports(
            dashboard,
            port(errors=["Loop detected"], securePort=None),
            port("2", errors=["Loop detected"]),
        )
        await inventory.invalidate()

        await collector.collect()

        assert published.series(PORT_ERROR) == {
            series(port_id="1", error_type="Loop detected"): 1,
            series(port_id="2", error_type="Loop detected"): 1,
        }
        assert published.series(PORT_WARNING) == {}
        assert published.series(AUTH_ACTIVE) == {series(port_id="2"): 0}

    async def test_bare_port(self, collector, dashboard, published) -> None:
        """Every field but the port id may be absent or null."""
        serve(dashboard)
        empty = dict.fromkeys(("errors", "warnings", "spanningTree", "securePort"))
        self.reply_ports(dashboard, {"portId": "1", "status": "Connected", **empty}, port("2"))

        await collector.collect()

        assert published.value(PORT_STATUS, port_id="1") == 1
        assert published.value(PORT_STATUS, port_id="2") == 1
        assert published.value(AUTH_ACTIVE, port_id="1") is None
        assert published.value(PORT_ERROR) is None


class TestPorts(PortCases, MSBehaviour):
    """getOrganizationSwitchPortsStatusesBySwitch."""

    def reply_ports(self, dashboard: FakeDashboard, *ports: dict[str, Any]) -> None:
        """Answer for the whole organisation."""
        dashboard.reply(STATUSES_OP, items(switch(*ports)))

    async def test_all_pages_are_read(self, collector, dashboard, published) -> None:
        """The operation pages with Link headers, 20 switches at most."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(
            STATUSES_OP, pages=[items(switch(port())), items(switch(port(), serial=OTHER))]
        )

        await collector.collect()

        assert published.value(PORT_STATUS, serial=SWITCH) == 1
        assert published.value(PORT_STATUS, serial=OTHER) == 1
        assert {request.query["perPage"] for request in dashboard.sent(STATUSES_OP)} == {"20"}
        # Meraki refuses an explicit empty network list.
        assert "networkIds" not in dashboard.sent(STATUSES_OP)[0].query

    async def test_row_without_network_or_model(self, collector, dashboard, published) -> None:
        """The device list supplies both."""
        serve(dashboard)
        dashboard.reply(STATUSES_OP, items({"serial": SWITCH, "ports": [port()]}))

        await collector.collect()

        assert published.value(PORT_STATUS, **LABELS) == 1

    async def test_switch_the_device_list_does_not_name(
        self, collector, dashboard, published
    ) -> None:
        """Only listed switches are published. Current behaviour, unconfirmed."""
        serve(dashboard)
        dashboard.reply(
            STATUSES_OP,
            items({"ports": [port()]}, switch(port(), serial=OTHER), switch(port()), switch()),
        )

        await collector.collect()

        assert {dict(key)["serial"] for key in published.series(PORT_STATUS)} == {SWITCH}


class TestPortsPerSwitch(PortCases, PerSwitch):
    """getDeviceSwitchPortsStatuses."""

    def reply_ports(self, dashboard: FakeDashboard, *ports: dict[str, Any]) -> None:
        """Answer for the first switch."""
        dashboard.reply(SWITCH_OP, list(ports))

    async def test_neighbours(self, collector, dashboard, published) -> None:
        """A CDP or LLDP advertisement reads 1; its text is never a label."""
        serve(dashboard)
        self.reply_ports(
            dashboard,
            port(cdp={"systemName": "neighbour"}, lldp={"systemName": "neighbour"}),
            port("2", lldp={"portId": "3"}),
            port("3", cdp=None, lldp={}),
        )

        await collector.collect()

        assert published.series(NEIGHBOR) == {
            series(port_id="1", type="cdp"): 1,
            series(port_id="1", type="lldp"): 1,
            series(port_id="2", type="lldp"): 1,
        }

    async def test_neighbour_that_left(self, collector, dashboard, published, inventory) -> None:
        """The metrics page: the series is absent when no neighbour is advertised."""
        serve(dashboard)
        self.reply_ports(dashboard, port(cdp={"portId": "3"}, lldp={"portId": "3"}))
        await collector.collect()
        self.reply_ports(dashboard, port(lldp={"portId": "3"}))
        await inventory.invalidate()

        await collector.collect()

        assert published.series(NEIGHBOR) == {series(port_id="1", type="lldp"): 1}

    async def test_usage(self, collector, dashboard, published) -> None:
        """KB is 1024 bytes (#1032), kbps is 125 bytes a second, a watt-hour is 3600 joules."""
        serve(dashboard)
        self.reply_ports(
            dashboard,
            port(
                usageInKb={"total": 30, "sent": 10, "recv": 20},
                trafficInKbps={"total": 24.0, "sent": 8.0, "recv": 16.0},
                clientCount=4,
                poe={"isAllocated": True},
                powerUsageInWh=2.5,
            ),
            port("2", clientCount=0, poe={"isAllocated": True}, powerUsageInWh=0.5),
            port("3", clientCount=0, poe={"isAllocated": False}, powerUsageInWh=0.0),
        )

        await collector.collect()

        assert published.series(USAGE_BYTES) == {
            series(port_id="1", direction="tx"): 10 * 1024,
            series(port_id="1", direction="rx"): 20 * 1024,
            series(port_id="1", direction="total"): 30 * 1024,
        }
        assert published.series(TRAFFIC) == {
            series(port_id="1", direction="tx"): 1000,
            series(port_id="1", direction="rx"): 2000,
        }
        assert published.series(CLIENT_COUNT) == {
            series(port_id="1"): 4,
            series(port_id="2"): 0,
            series(port_id="3"): 0,
        }
        assert published.series(PORT_ENERGY) == {
            series(port_id="1"): 9000,
            series(port_id="2"): 1800,
            series(port_id="3"): 0,
        }
        assert published.series(SWITCH_ENERGY) == {series(): 10800}
        # Watt-hours over the one hour asked for are the average watts.
        assert published.series(POWER) == {series(): 3}
        (request,) = dashboard.sent(SWITCH_OP)
        assert request.query["timespan"] == "3600"

    async def test_missing_reading(self, collector, dashboard, published) -> None:
        """No reading is not a zero, and it does not cost the next port."""
        serve(dashboard)
        self.reply_ports(
            dashboard,
            port(poe=None, usageInKb=None, trafficInKbps=None, clientCount=None),
            port("2", poe={"isAllocated": True}, powerUsageInWh=None),
            port(
                "3",
                usageInKb={"total": None, "sent": 1, "recv": None},
                trafficInKbps={"total": None, "sent": 8.0, "recv": None},
                clientCount=4,
                poe={"isAllocated": True},
                powerUsageInWh=1.0,
            ),
        )

        await collector.collect()

        assert published.series(USAGE_BYTES) == {series(port_id="3", direction="tx"): 1024}
        assert published.series(TRAFFIC) == {series(port_id="3", direction="tx"): 1000}
        assert published.series(CLIENT_COUNT) == {series(port_id="3"): 4}
        assert published.value(PORT_ENERGY, port_id="2") is None
        assert published.value(PORT_ENERGY, port_id="3") == 3600
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize("known", [None, 1.0])
    async def test_total_with_an_unknown_port(
        self, collector, dashboard, published, inventory, known: float | None
    ) -> None:
        """A drawing port without a reading leaves no total for its switch or its network."""
        serve(dashboard, [device(), device(OTHER), device(SENSOR, network="N_2")])
        drawing = {"isAllocated": True}
        full = [port(poe=drawing, powerUsageInWh=2.0)]
        part = [
            port("2", poe=drawing, powerUsageInWh=known),
            port(poe=drawing, powerUsageInWh=None),
        ]
        dashboard.reply(SWITCH_OP, part, serial=SWITCH)
        dashboard.reply(SWITCH_OP, full, serial=OTHER)
        dashboard.reply(SWITCH_OP, full, serial=SENSOR)

        await collector.collect()

        for metric, value in ((SWITCH_ENERGY, 7200), (POWER, 2)):
            assert {dict(k)["serial"]: v for k, v in published.series(metric).items()} == {
                OTHER: value,
                SENSOR: value,
            }
        assert {dict(k)["network_id"]: v for k, v in published.series(NETWORK_ENERGY).items()} == {
            "N_2": 7200
        }

        dashboard.reply(SWITCH_OP, full, serial=SWITCH)
        await inventory.invalidate()
        await collector.collect()

        assert published.value(SWITCH_ENERGY, serial=SWITCH) == 7200
        assert published.value(NETWORK_ENERGY, network_id="N_1") == 14400

    async def test_reading_lost_later(self, collector, dashboard, published, inventory) -> None:
        """The last full totals stay for their lifetime, and no lower one replaces them."""
        serve(dashboard)
        drawing = {"isAllocated": True}
        self.reply_ports(
            dashboard,
            port(poe=drawing, powerUsageInWh=2.0),
            port("2", poe=drawing, powerUsageInWh=1.0),
        )
        await collector.collect()
        self.reply_ports(
            dashboard,
            port(poe=drawing, powerUsageInWh=2.0),
            port("2", poe=drawing, powerUsageInWh=None),
        )
        await inventory.invalidate()

        await collector.collect()

        assert published.value(SWITCH_ENERGY, serial=SWITCH) == 10800
        assert published.value(POWER, serial=SWITCH) == 3
        assert published.value(NETWORK_ENERGY, network_id="N_1") == 10800

    async def test_port_that_draws_nothing(self, collector, dashboard, published) -> None:
        """The live API sends null for some ports that draw nothing. They do not hide the total."""
        serve(dashboard)
        self.reply_ports(
            dashboard,
            port(poe={"isAllocated": True}, powerUsageInWh=2.0),
            port("2", poe={"isAllocated": False}, powerUsageInWh=None),
        )

        await collector.collect()

        assert published.value(PORT_ENERGY, port_id="2") == 0
        assert published.series(SWITCH_ENERGY) == {series(): 7200}
        assert published.value(NETWORK_ENERGY, network_id="N_1") == 7200

    async def test_one_failed_switch(self, collector, dashboard, published) -> None:
        """The other switch is still read, and the failure is counted."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(SWITCH_OP, [port()], serial=SWITCH)
        dashboard.reply(SWITCH_OP, EXHAUSTED, serial=OTHER)

        await collector.collect()

        assert {dict(key)["serial"] for key in published.series(PORT_STATUS)} == {SWITCH}
        assert error_count(published) == 1

    async def test_no_organisation_wide_port_requests(
        self, collector, dashboard, published
    ) -> None:
        """The setting replaces both organisation-wide operations."""
        serve(dashboard)
        self.reply_ports(dashboard, port())

        await collector.collect()

        assert dashboard.sent(STATUSES_OP) == dashboard.sent(USAGE_OP) == []
        assert published.value("meraki_ms_port_packets_count", direction="total") == 30


class TestUsage(MSBehaviour):
    """The usage history and the clients overview of an organisation's ports."""

    async def test_window_totals(self, collector, dashboard, published) -> None:
        """Data and energy add up over the hour, and the rate is its average."""
        serve(dashboard)
        dashboard.reply(
            USAGE_OP,
            items(
                switch(
                    usage_port(
                        interval((10, 20), (8.0, 16.0), 1.0), interval((30, 40), (24.0, 48.0), 1.5)
                    ),
                    usage_port(interval((0, 0), (0.0, 0.0), 0.5), port_id="2"),
                )
            ),
        )

        await collector.collect()

        assert published.series(USAGE_BYTES) == {
            series(port_id="1", direction="tx"): 40 * 1024,
            series(port_id="1", direction="rx"): 60 * 1024,
            series(port_id="1", direction="total"): 100 * 1024,
            series(port_id="2", direction="tx"): 0,
            series(port_id="2", direction="rx"): 0,
            series(port_id="2", direction="total"): 0,
        }
        assert published.series(TRAFFIC) == {
            series(port_id="1", direction="tx"): 2000,
            series(port_id="1", direction="rx"): 4000,
            series(port_id="2", direction="tx"): 0,
            series(port_id="2", direction="rx"): 0,
        }
        assert published.series(PORT_ENERGY) == {
            series(port_id="1"): 9000,
            series(port_id="2"): 1800,
        }
        assert published.series(SWITCH_ENERGY) == {series(): 10800}
        assert published.series(POWER) == {series(): 3}
        for operation in (USAGE_OP, CLIENTS_OP):
            (request,) = dashboard.sent(operation)
            assert request.query["timespan"] == "3600"
            assert "networkIds" not in request.query

    async def test_clients(self, collector, dashboard, published) -> None:
        """The clients operation lists only ports with an online client, so the rest have none."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(
            USAGE_OP,
            items(
                switch(usage_port(), usage_port(port_id="2")),
                switch(usage_port(), serial=OTHER),
            ),
        )
        dashboard.reply(
            CLIENTS_OP, pages=[items(switch(online(4))), items(switch(online(7), serial=OTHER))]
        )

        await collector.collect()

        assert published.value(CLIENT_COUNT, serial=SWITCH, port_id="1") == 4
        assert published.value(CLIENT_COUNT, serial=SWITCH, port_id="2") == 0
        assert published.value(CLIENT_COUNT, serial=OTHER, port_id="1") == 7

    async def test_interval_without_readings(self, collector, dashboard, published) -> None:
        """No reading is not a zero rate or a zero volume."""
        serve(dashboard)
        dashboard.reply(
            USAGE_OP,
            items(
                switch(
                    usage_port(interval(), {"data": None, "bandwidth": None, "energy": None}),
                    usage_port(interval(), interval((1, 2), (8.0, 16.0)), interval(), port_id="2"),
                )
            ),
        )

        await collector.collect()

        assert {dict(key)["port_id"] for key in published.series(USAGE_BYTES)} == {"2"}
        assert published.value(TRAFFIC, port_id="2", direction="rx") == 2000
        assert published.value(TRAFFIC, port_id="2", direction="tx") == 1000
        assert published.value(TRAFFIC, port_id="1", direction="rx") is None

    async def test_all_pages_are_read(self, collector, dashboard, published) -> None:
        """The usage history pages with Link headers."""
        serve(dashboard, [device(), device(OTHER)])
        busy = usage_port(interval((1, 2)))
        dashboard.reply(USAGE_OP, pages=[items(switch(busy)), items(switch(busy, serial=OTHER))])

        await collector.collect()

        assert published.value(USAGE_BYTES, serial=SWITCH, direction="total") == 3 * 1024
        assert published.value(USAGE_BYTES, serial=OTHER, direction="total") == 3 * 1024

    async def test_row_without_network_or_model(self, collector, dashboard, published) -> None:
        """The device list supplies both, and an unlisted switch is left out."""
        serve(dashboard)
        ports = [usage_port(interval((1, 2)))]
        dashboard.reply(
            USAGE_OP,
            items(
                {"ports": ports},
                switch(*ports, serial=OTHER),
                {"serial": SWITCH, "ports": ports},
            ),
        )
        dashboard.reply(
            CLIENTS_OP,
            items({"ports": [online(9)]}, switch(online(9), serial=OTHER), switch(online(4))),
        )

        await collector.collect()

        assert published.series(CLIENT_COUNT) == {series(port_id="1"): 4}

    async def test_failed_clients_request_costs_the_whole_group(
        self, collector, dashboard, published
    ) -> None:
        """Usage needs both answers. Current behaviour, unconfirmed."""
        serve(dashboard)
        dashboard.reply(CLIENTS_OP, EXHAUSTED)

        await collector.collect()

        assert published.series(CLIENT_COUNT) == {}
        assert published.series(USAGE_BYTES) == {}
        assert error_count(published) == 1


class TestPackets(MSBehaviour):
    """getDeviceSwitchPortsStatusesPackets."""

    @pytest.mark.parametrize(
        ("desc", "count", "rate"),
        [
            ("Total", "packets_count", "packets_rate"),
            ("Broadcast", "packets_broadcast_count", "packets_rate_broadcast"),
            ("Multicast", "packets_multicast_count", "packets_rate_multicast"),
            ("CRC align errors", "packets_crcerrors_count", "packets_rate_crcerrors"),
            ("Fragments", "packets_fragments_count", "packets_rate_fragments"),
            ("Collisions", "packets_collisions_count", "packets_rate_collisions"),
            (
                "Topology changes",
                "packets_topologychanges_count",
                "packets_rate_topologychanges",
            ),
        ],
    )
    async def test_counters(
        self, collector, dashboard, published, desc: str, count: str, rate: str
    ) -> None:
        """Counts over five minutes and their rates, by direction."""
        serve(dashboard)
        dashboard.reply(PACKETS_OP, [{"portId": "1", "packets": [packet("Unknown"), packet(desc)]}])

        await collector.collect()

        assert published.series(f"meraki_ms_port_{count}") == {
            series(port_id="1", direction="total"): 30,
            series(port_id="1", direction="sent"): 20,
            series(port_id="1", direction="recv"): 10,
        }
        assert published.series(f"meraki_ms_port_{rate}") == {
            series(port_id="1", direction="total"): 3,
            series(port_id="1", direction="sent"): 2,
            series(port_id="1", direction="recv"): 1,
        }
        (request,) = dashboard.sent(PACKETS_OP)
        assert request.query["timespan"] == "300"

    async def test_missing_counter(self, collector, dashboard, published) -> None:
        """No reading is not a zero, and it does not cost the next port."""
        serve(dashboard)
        partial = {"desc": "Total", "total": 30, "sent": None, "ratePerSec": {"recv": 1}}
        dashboard.reply(
            PACKETS_OP,
            [
                {"portId": "1", "packets": None},
                {"portId": "2", "packets": [{**packet(), "ratePerSec": None}]},
                {"portId": "3", "packets": [partial]},
            ],
        )

        await collector.collect()

        assert published.value("meraki_ms_port_packets_count", port_id="2", direction="sent") == 20
        assert published.value("meraki_ms_port_packets_count", port_id="3") == 30
        assert published.series("meraki_ms_port_packets_rate") == {
            series(port_id="3", direction="recv"): 1
        }
        assert published.series(ERRORS) == {}

    async def test_one_failed_switch(self, collector, dashboard, published) -> None:
        """The other switch is still read, and the failure is counted."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(PACKETS_OP, EXHAUSTED, serial=OTHER)

        await collector.collect()

        serials = {dict(key)["serial"] for key in published.series("meraki_ms_port_packets_count")}
        assert serials == {SWITCH}
        assert error_count(published) == 1


class TestOverview(MSBehaviour):
    """getOrganizationSwitchPortsOverview and getOrganizationSummarySwitchPowerHistory."""

    async def test_port_counts(self, collector, dashboard, published) -> None:
        """Counts by status, media and speed in Mbps."""
        serve(dashboard)

        await collector.collect()

        assert published.series(PORTS_ACTIVE) == {frozenset({"org_id": "1"}.items()): 25}
        assert published.series(PORTS_INACTIVE) == {frozenset({"org_id": "1"}.items()): 15}
        assert published.series(BY_MEDIA) == {
            frozenset({"org_id": "1", "media": media, "status": status}.items()): count
            for media, status, count in (
                ("rj45", "active", 20),
                ("sfp", "active", 5),
                ("rj45", "inactive", 12),
                ("sfp", "inactive", 3),
            )
        }
        assert published.series(BY_SPEED) == {
            frozenset({"org_id": "1", "media": media, "link_speed": speed}.items()): count
            for media, speed, count in (
                ("rj45", "10", 0),
                ("rj45", "100", 11),
                ("rj45", "1000", 9),
                ("sfp", "1000", 2),
                ("sfp", "10000", 3),
            )
        }
        # The operation refuses less than 12 hours.
        (request,) = dashboard.sent(OVERVIEW_OP)
        assert request.query["timespan"] == "43200"

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"counts": None},
            {"counts": {"byStatus": None}},
            {"counts": {"byStatus": {"active": None, "inactive": {"total": None}}}},
            {
                "counts": {
                    "byStatus": {
                        "active": {"byMediaAndLinkSpeed": {"rj45": {"total": None}, "sfp": None}},
                        "inactive": {"byMedia": None},
                    }
                }
            },
        ],
    )
    async def test_missing_counts(
        self, collector, dashboard, published, body: dict[str, Any]
    ) -> None:
        """No count is not a count of zero ports."""
        serve(dashboard)
        dashboard.reply(OVERVIEW_OP, body)

        await collector.collect()

        for metric in FAMILIES_OF[OVERVIEW_OP]:
            assert published.series(metric) == {}, metric
        assert published.series(ERRORS) == {}

    async def test_power_draw_is_the_newest(self, collector, dashboard, published) -> None:
        """The operation returns "a newest-first list of intervals", in watts."""
        serve(dashboard)
        dashboard.reply(
            DRAW_OP,
            [
                {"ts": "2026-01-01T00:40:00Z", "draw": 31.5},
                {"ts": "2026-01-01T00:20:00Z", "draw": 99.0},
            ],
        )

        await collector.collect()

        assert published.series(POE_DRAW) == {frozenset({"org_id": "1"}.items()): 31.5}

    @pytest.mark.parametrize("history", [[], [{"ts": "2026-01-01T00:20:00Z", "draw": None}]])
    async def test_power_draw_without_a_reading(
        self, collector, dashboard, published, history: list[dict[str, Any]]
    ) -> None:
        """No reading is not zero watts."""
        serve(dashboard)
        dashboard.reply(DRAW_OP, history)

        await collector.collect()

        assert published.series(POE_DRAW) == {}
        assert published.series(ERRORS) == {}


class TestNetworkSettings(MSBehaviour):
    """Operations that are asked once for each network with switches."""

    async def test_stp_priority(self, collector, dashboard, published) -> None:
        """stpPriority applies to each listed switch. Each has its own series."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(STP_OP, stp((4096, [SWITCH]), (32768, [OTHER, "Q2XX-0000-0009"])))

        await collector.collect()

        assert published.value(STP_PRIORITY, **LABELS) == 4096
        assert published.value(STP_PRIORITY, serial=OTHER, network_id="N_1") == 32768
        # A switch the device list does not name yet.
        assert published.value(STP_PRIORITY, serial="Q2XX-0000-0009", org_id="1") == 32768

    async def test_stp_priority_of_stacks(self, collector, dashboard, published) -> None:
        """stpBridgePriority may name stacks: each member switch has the stack's priority."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(
            STP_OP, {"stpBridgePriority": [{"stpPriority": 8192, "stacks": ["8", "404"]}]}
        )

        await collector.collect()

        assert published.value(STP_PRIORITY, **LABELS) == 8192
        assert published.value(STP_PRIORITY, serial=OTHER, network_id="N_1") == 8192
        assert len(dashboard.sent(STACKS_OP)) == 1

    async def test_stp_priority_of_a_listed_switch_beats_its_stack(
        self, collector, dashboard, published
    ) -> None:
        """An entry that names the switch is closer to it than one that names its stack."""
        serve(dashboard)
        dashboard.reply(
            STP_OP,
            {
                "stpBridgePriority": [
                    {"stpPriority": 4096, "switches": [SWITCH]},
                    {"stpPriority": 8192, "stacks": ["8"]},
                ]
            },
        )

        await collector.collect()

        assert published.value(STP_PRIORITY, serial=SWITCH) == 4096
        assert published.value(STP_PRIORITY, serial=OTHER) == 8192

    @pytest.mark.usefixtures("force_debug_log_capture")
    async def test_stp_priority_of_switch_profiles(self, collector, dashboard, published) -> None:
        """No request the exporter makes names a profile's switches, so it is logged once."""
        serve(dashboard, networks=("N_1", "N_2"))
        dashboard.reply(
            STP_OP, {"stpBridgePriority": [{"stpPriority": 8192, "switchProfiles": ["1098"]}]}
        )

        with capture_logs() as logs:
            await collector.collect()

        assert published.series(STP_PRIORITY) == {}
        (entry,) = [log for log in logs if "switch profile" in log["event"]]
        assert entry["log_level"] == "debug"

    async def test_dhcp_servers(self, collector, dashboard, published) -> None:
        """Both labels always exist, so a network without unauthorised servers reads 0."""
        serve(dashboard, [device(), device(OTHER, network="N_2")], networks=("N_1", "N_2"))
        dashboard.reply(
            DHCP_OP,
            pages=[
                [{"mac": "02:00:00:00:00:0a", "isAllowed": True}],
                [
                    {"mac": "02:00:00:00:00:0b", "isAllowed": False},
                    {"mac": "02:00:00:00:00:0c", "isAllowed": False},
                ],
            ],
            networkId="N_1",
        )
        dashboard.reply(DHCP_OP, [], networkId="N_2")

        await collector.collect()

        assert published.series(DHCP_SEEN) == {
            frozenset({"org_id": "1", "network_id": n, "is_allowed": allowed}.items()): count
            for n, allowed, count in (
                ("N_1", "true", 1),
                ("N_1", "false", 2),
                ("N_2", "true", 0),
                ("N_2", "false", 0),
            )
        }

    async def test_arp_inspection(self, collector, dashboard, published) -> None:
        """supportsInspection and hasTrustedPort; a missing flag is not a zero."""
        serve(dashboard)
        dashboard.reply(
            DAI_OP,
            pages=[
                [{"serial": SWITCH, "supportsInspection": True, "hasTrustedPort": True}],
                [
                    {"serial": OTHER, "supportsInspection": False, "hasTrustedPort": False},
                    {"serial": SENSOR},
                    {"supportsInspection": True, "hasTrustedPort": True},
                ],
            ],
        )

        await collector.collect()

        keyed = {"org_id": "1", "network_id": "N_1"}
        expected = {
            frozenset({**keyed, "serial": SWITCH}.items()): 1,
            frozenset({**keyed, "serial": OTHER}.items()): 0,
        }
        assert published.series(DAI_SUPPORTED) == expected
        assert published.series(DAI_TRUSTED) == expected

    async def test_link_aggregations(self, collector, dashboard, published) -> None:
        """One series for each member port, and a count that may be 0."""
        serve(dashboard, [device(), device(OTHER, network="N_2")], networks=("N_1", "N_2"))
        dashboard.reply(LAGS_OP, [lag("1", "2"), lag(lag_id="L_2")], networkId="N_1")
        dashboard.reply(LAGS_OP, [], networkId="N_2")

        await collector.collect()

        assert published.value(LAGS, org_id="1", network_id="N_1") == 2
        assert published.value(LAGS, org_id="1", network_id="N_2") == 0
        keyed = {"org_id": "1", "network_id": "N_1", "lag_id": "L_1", "serial": SWITCH}
        assert published.series(LAG_MEMBER) == {
            frozenset({**keyed, "port_id": "1"}.items()): 1,
            frozenset({**keyed, "port_id": "2"}.items()): 1,
        }

    async def test_stacks(self, collector, dashboard, published) -> None:
        """Every documented role."""
        serve(dashboard)
        dashboard.reply(
            STACKS_OP,
            [
                stack(member("S1", "active"), member("S2", "standby"), member("S3", "member")),
                {"name": "No id", "serials": ["S9"], "members": [member("S9", "active")]},
            ],
        )

        await collector.collect()

        keyed = {"org_id": "1", "network_id": "N_1", "stack_id": "8"}
        assert published.series(STACK_MEMBERS) == {frozenset(keyed.items()): 3}
        assert published.series(STACK_MEMBER) == {
            frozenset({**keyed, "serial": serial, "role": role}.items()): 1
            for serial, role in (("S1", "active"), ("S2", "standby"), ("S3", "member"))
        }

    async def test_stack_without_member_details(self, collector, dashboard, published) -> None:
        """The first serial is called primary. Current behaviour, unconfirmed."""
        serve(dashboard)
        dashboard.reply(STACKS_OP, [{"id": "8", "name": "Stack", "serials": [SWITCH, OTHER]}])

        await collector.collect()

        assert published.value(STACK_MEMBERS, stack_id="8") == 2
        assert published.value(STACK_MEMBER, serial=SWITCH, role="primary") == 1
        assert published.value(STACK_MEMBER, serial=OTHER, role="member") == 1

    async def test_null_lists(self, collector, dashboard, published) -> None:
        """A null list holds nothing, and it does not cost the next entry."""
        serve(dashboard)
        answer = stp((4096, [SWITCH]))
        answer["stpBridgePriority"].insert(0, {"stpPriority": 8192, "switches": None})
        dashboard.reply(STP_OP, answer)
        dashboard.reply(
            STACKS_OP,
            [{"id": "9", "serials": None, "members": None}, stack(member(SWITCH, "active"))],
        )

        await collector.collect()

        assert published.value(STP_PRIORITY, serial=SWITCH) == 4096
        assert published.value(STACK_MEMBERS, stack_id="9") == 0
        assert published.value(STACK_MEMBERS, stack_id="8") == 1
        assert published.series(ERRORS) == {}

    async def test_changed_membership(self, collector, dashboard, published, inventory) -> None:
        """A port, a stack member or a stack that left has no series, and nobody has two roles."""
        serve(dashboard)
        dashboard.reply(
            STACKS_OP,
            [
                stack(member("S1", "active"), member("S2", "standby"), member("S3", "member")),
                stack(member("S4", "active"), stack_id="9"),
            ],
        )
        await collector.collect()
        dashboard.reply(LAGS_OP, [lag("1", "3")])
        dashboard.reply(STACKS_OP, [stack(member("S1", "standby"), member("S2", "active"))])
        await inventory.invalidate()

        await collector.collect()

        assert {dict(key)["port_id"] for key in published.series(LAG_MEMBER)} == {"1", "3"}
        assert {
            (dict(key)["serial"], dict(key)["role"]) for key in published.series(STACK_MEMBER)
        } == {("S1", "standby"), ("S2", "active")}
        assert {dict(key)["stack_id"] for key in published.series(STACK_MEMBERS)} == {"8"}

    async def test_networks_without_switches_are_not_asked(self, collector, dashboard) -> None:
        """productTypes tells which networks hold switches."""
        serve(dashboard)
        dashboard.reply(
            "getOrganizationNetworks",
            [
                {"id": "N_1", "name": "Site", "productTypes": ["switch", "wireless"], "tags": []},
                {"id": "N_2", "name": "Air", "productTypes": ["wireless"], "tags": []},
            ],
        )

        await collector.collect()

        for operation in (STP_OP, DHCP_OP, DAI_OP, LAGS_OP, STACKS_OP):
            asked = [request.path["networkId"] for request in dashboard.sent(operation)]
            assert asked == ["N_1"], operation

    @pytest.mark.parametrize("operation", [STP_OP, DHCP_OP, DAI_OP, LAGS_OP, STACKS_OP])
    async def test_one_failed_network(
        self, collector, dashboard, published, operation: str
    ) -> None:
        """The other network is still read, and the failure is counted."""
        serve(dashboard, [device(), device(OTHER, network="N_2")], networks=("N_1", "N_2"))
        dashboard.reply(operation, EXHAUSTED, networkId="N_1")

        await collector.collect()

        for metric in FAMILIES_OF[operation]:
            assert {dict(key)["network_id"] for key in published.series(metric)} == {"N_2"}
        assert error_count(published) == 1

    async def test_requests_at_once(self, collector, dashboard, settings: Settings) -> None:
        """MERAKI_EXPORTER_API__CONCURRENCY_LIMIT bounds the requests of a sweep."""
        settings.api.concurrency_limit = 2
        networks = tuple(f"N_{index}" for index in range(1, 7))
        serve(dashboard, networks=networks)
        dashboard.pause = 0.02

        await collector.collect()

        assert len(dashboard.sent(STP_OP)) == 6
        assert dashboard.most_at_once <= 2


class TestWithoutSwitches(MSBehaviour):
    """An organisation that has no switch."""

    @pytest.mark.parametrize(
        "devices", [[], [device(SENSOR, "MT10", "sensor")], [device(SENSOR, "CW9166I", "wireless")]]
    )
    async def test_no_switch_request_is_sent(
        self, collector, dashboard, published, devices: list[dict[str, Any]]
    ) -> None:
        """A switch operation there costs a request and can only answer nothing."""
        serve(dashboard, devices)

        await collector.collect()

        assert [request for operation in FAMILIES_OF for request in dashboard.sent(operation)] == []

    async def test_catalyst_switch_is_a_switch(self, collector, dashboard, published) -> None:
        """productType names it, since the model does not start with MS."""
        serve(dashboard, [device(model="C9300-24P")])

        await collector.collect()

        for metrics in FAMILIES_OF.values():
            for metric in metrics:
                assert published.series(metric), metric


class TestPowerSupplies(MSBehaviour):
    """getOrganizationDevicesPowerModulesStatusesByDevice."""

    @pytest.mark.parametrize("status", ["connected", "not connected", "powering"])
    async def test_status(self, collector, dashboard, published, status: str) -> None:
        """Every documented status. The device list supplies the switch model."""
        serve(dashboard)
        dashboard.reply(PSU_OP, [power_modules(status)])

        await collector.collect()

        assert published.series(PSU) == {
            series(slot="1", psu_serial="PSU-1", psu_model="PWR-1", status=status): 1
        }
        (request,) = dashboard.sent(PSU_OP)
        assert request.query["productTypes"] == ["switch"]

    async def test_changed_status(self, collector, dashboard, published, inventory) -> None:
        """The metrics page: 1 is "reported this cycle", so the old status goes."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(PSU_OP, [power_modules("not connected")])
        await inventory.invalidate()

        await collector.collect()

        (labels,) = [dict(key) for key in published.series(PSU)]
        assert labels["status"] == "not connected"

    async def test_every_slot_and_page(self, collector, dashboard, published) -> None:
        """Slots start at 0, and an empty slot has no supply serial or model."""
        serve(dashboard, [device(), device(OTHER)])
        first = power_modules()
        first["slots"] = [
            {"number": 0, "serial": "PSU-0", "model": "PWR-1", "status": "powering"},
            {"number": 1, "serial": None, "model": None, "status": "not connected"},
        ]
        dashboard.reply(PSU_OP, pages=[[first], [power_modules(serial=OTHER)]])

        await collector.collect()

        assert published.value(PSU, serial=SWITCH, slot="0", psu_serial="PSU-0") == 1
        assert published.value(PSU, serial=SWITCH, slot="1", psu_serial="", psu_model="") == 1
        assert published.value(PSU, serial=OTHER, slot="1") == 1

    async def test_row_without_a_network(self, collector, dashboard, published) -> None:
        """The device list supplies it."""
        serve(dashboard)
        row = power_modules()
        del row["network"]
        dashboard.reply(PSU_OP, [row])

        await collector.collect()

        assert published.value(PSU, serial=SWITCH, network_id="N_1") == 1

    async def test_switches_without_modules(self, collector, dashboard, published) -> None:
        """An empty answer is not a failure."""
        serve(dashboard)
        dashboard.reply(PSU_OP, [])

        await collector.collect()

        assert published.series(PSU) == {}
        assert published.series(ERRORS) == {}


class TestNetworkFilter(MSBehaviour):
    """MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS, docs/config.md."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude network N_2."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", '["N_2"]')
        return Settings()

    async def test_excluded_network_publishes_nothing(
        self, collector, dashboard, published
    ) -> None:
        """Rows of an excluded network are dropped, and its settings are not asked for."""
        serve(dashboard, [device(), device(OTHER, network="N_2")], networks=("N_1", "N_2"))
        there = {"serial": OTHER, "network": "N_2"}
        dashboard.reply(STATUSES_OP, items(switch(port()), switch(port(), **there)))
        dashboard.reply(USAGE_OP, items(switch(usage_port()), switch(usage_port(), **there)))
        dashboard.reply(PSU_OP, [power_modules(), power_modules(**there)])

        await collector.collect()

        for metric in (PORT_STATUS, PORT_INFO, CLIENT_COUNT, PSU, LAGS, STACK_MEMBERS, DHCP_SEEN):
            networks = {dict(key)["network_id"] for key in published.series(metric)}
            assert networks == {"N_1"}, metric
        for operation in (STATUSES_OP, USAGE_OP, CLIENTS_OP):
            (request,) = dashboard.sent(operation)
            assert request.query["networkIds"] == ["N_1"]
        for operation in (STP_OP, DHCP_OP, DAI_OP, LAGS_OP, STACKS_OP):
            assert [item.path["networkId"] for item in dashboard.sent(operation)] == ["N_1"]


class TestFailures(MSBehaviour):
    """Each operation fails on its own."""

    @pytest.mark.parametrize("operation", FAMILIES_OF)
    @pytest.mark.parametrize(
        ("body", "status"),
        [(EXHAUSTED, 200), ({"errors": ["Boom"]}, 500)],
        ids=["exhausted-retries", "500"],
    )
    async def test_failure_is_counted_and_alone(
        self, collector, dashboard, published, operation: str, body: Any, status: int
    ) -> None:
        """docs/upgrading.md: a failed request is counted; no answer is not a zero."""
        serve(dashboard)
        dashboard.reply(operation, body, status=status)

        await collector.collect()

        for other, metrics in FAMILIES_OF.items():
            for metric in metrics:
                assert bool(published.series(metric)) is (other != operation), metric
        assert error_count(published) == 1

    @pytest.mark.parametrize("operation", FAMILIES_OF)
    @pytest.mark.parametrize("status", [402, 404])
    async def test_unavailable_endpoint_is_not_counted(
        self, collector, dashboard, published, operation: str, status: int
    ) -> None:
        """docs/upgrading.md: a 402 or 404 publishes nothing and adds nothing to the counter."""
        serve(dashboard)
        dashboard.reply(operation, {"errors": ["Not found"]}, status=status)

        await collector.collect()

        for metric in FAMILIES_OF[operation]:
            assert published.series(metric) == {}
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize("operation", FAMILIES_OF)
    async def test_failure_after_success_writes_no_zero(
        self, collector, dashboard, published, inventory, operation: str
    ) -> None:
        """A later failure leaves the last values to expire."""
        serve(dashboard)
        await collector.collect()
        metrics = FAMILIES_OF[operation]
        before = {metric: published.series(metric) for metric in metrics}
        dashboard.reply(operation, EXHAUSTED)
        await inventory.invalidate()

        await collector.collect()

        assert {metric: published.series(metric) for metric in metrics} == before


class Scheduled(MSBehaviour):
    """The device collector with the real scheduler and expiry."""

    @pytest.fixture
    def expiration(self, settings: Settings) -> MetricExpirationManager:
        """Track series lifetimes."""
        return MetricExpirationManager(settings)

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, expiration
    ) -> DeviceCollector:
        """Build the collector as the manager does."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(DeviceCollector.endpoint_groups)
        return DeviceCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
            expiration_manager=expiration,
        )


class TestLifetime(Scheduled):
    """A series lives for its group's interval times metric_ttl_multiplier (docs/config.md)."""

    @pytest.mark.parametrize("operation", [*GROUP_OF, STP_OP, PACKETS_OP, DAI_OP])
    async def test_series_live_for_their_group_interval(
        self,
        collector,
        dashboard,
        published,
        inventory,
        expiration,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        operation: str,
    ) -> None:
        """Each family keeps its series until its own lifetime passes."""
        groups = {
            **GROUP_OF,
            STP_OP: "ms_stp",
            PACKETS_OP: "ms_packet_stats",
            DAI_OP: "ms_dhcp_security",
        }
        group = groups[operation]
        settings.scheduler.group_interval_overrides = {
            name: 40000 if name == group else 4000 for name in groups.values()
        }
        settings.monitoring.metric_ttl_multiplier = 3.0
        serve(dashboard)
        collector.scheduler.resolve(await inventory.get_org_shape("1"))
        await collector.collect()
        start = time.time()

        monkeypatch.setattr(time, "time", lambda: start + 120000 - 60)
        await expiration._cleanup_expired_metrics()
        for other, metrics in FAMILIES_OF.items():
            for metric in metrics:
                assert bool(published.series(metric)) is (groups[other] == group), metric

        monkeypatch.setattr(time, "time", lambda: start + 120000 + 60)
        await expiration._cleanup_expired_metrics()
        for metric in FAMILIES_OF[operation]:
            assert published.series(metric) == {}, metric


class TestSchedule(Scheduled):
    """docs/observability/scheduler.md."""

    async def test_groups_wait_for_their_interval(self, collector, dashboard, inventory) -> None:
        """A group that just succeeded is not due again."""
        serve(dashboard)
        await collector.collect()
        await inventory.invalidate()

        await collector.collect()

        assert {
            operation: len(dashboard.sent(operation)) for operation in FAMILIES_OF
        } == dict.fromkeys(FAMILIES_OF, 1)
        exporter = PublishedMetrics(REGISTRY)
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        for group in GROUP_OF.values():
            assert exporter.value(succeeded, group=group), group

    @pytest.mark.parametrize("operation", GROUP_OF)
    async def test_failed_group_is_counted(self, collector, dashboard, operation: str) -> None:
        """meraki_exporter_scheduler_group_failures_total names the group that failed."""
        serve(dashboard)
        dashboard.reply(operation, EXHAUSTED)
        if operation == DHCP_OP:
            # The group is answered as long as one of its two operations is.
            dashboard.reply(DAI_OP, EXHAUSTED)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        for group in GROUP_OF.values():
            failed = group == GROUP_OF[operation]
            assert exporter.value(failures, group=group) == (1 if failed else None), group
            assert (exporter.value(succeeded, group=group) is None) is failed, group

    @pytest.mark.parametrize("operation", [DHCP_OP, LAGS_OP, STACKS_OP])
    async def test_one_answered_network_is_enough(
        self, collector, dashboard, operation: str
    ) -> None:
        """#629: the group succeeds when any of its networks answered."""
        serve(dashboard, [device(), device(OTHER, network="N_2")], networks=("N_1", "N_2"))
        dashboard.reply(operation, EXHAUSTED, networkId="N_1")
        dashboard.reply(DAI_OP, EXHAUSTED)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        assert exporter.value(failures, group=GROUP_OF[operation]) is None

    @pytest.mark.parametrize("operation", [DHCP_OP, LAGS_OP])
    async def test_unavailable_setting_is_an_answer(
        self, collector, dashboard, published, operation: str
    ) -> None:
        """A 404 means the network has nothing to report, so it is no failure."""
        serve(dashboard)
        for item in (operation, DAI_OP):
            dashboard.reply(item, {"errors": ["Not found"]}, status=404)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        assert exporter.value(failures, group=GROUP_OF[operation]) is None
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize(
        ("operation", "group"), [(STP_OP, "ms_stp"), (PACKETS_OP, "ms_packet_stats")]
    )
    async def test_self_paced_group(
        self,
        collector,
        dashboard,
        inventory,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        operation: str,
        group: str,
    ) -> None:
        """Spanning tree and packet counters are asked again once their interval has passed."""
        settings.scheduler.group_interval_overrides = {group: 5000}
        serve(dashboard)
        collector.scheduler.resolve(await inventory.get_org_shape("1"))
        wall = time.time
        asked = []
        for passed in (0, 4900, 5100):
            monkeypatch.setattr(time, "time", lambda passed=passed: wall() + passed)
            await inventory.invalidate()
            await collector.collect()
            asked.append(len(dashboard.sent(operation)))

        assert asked == [1, 1, 2]

    async def test_failed_spanning_tree_is_retried_sooner(
        self,
        collector,
        dashboard,
        published,
        inventory,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failed group is tried again after 300 seconds."""
        settings.scheduler.group_interval_overrides = {"ms_stp": 5000}
        serve(dashboard)
        dashboard.reply(STP_OP, EXHAUSTED)
        collector.scheduler.resolve(await inventory.get_org_shape("1"))
        await collector.collect()
        dashboard.reply(STP_OP, stp((4096, [SWITCH])))
        wall = time.time
        found = []
        for passed in (200, 310):
            monkeypatch.setattr(time, "time", lambda passed=passed: wall() + passed)
            await inventory.invalidate()
            await collector.collect()
            found.append(published.value(STP_PRIORITY, serial=SWITCH))

        assert found == [None, 4096]

    async def test_failed_packet_request_is_retried(
        self, collector, dashboard, published, inventory
    ) -> None:
        """A switch whose counters could not be read is due at the next run."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(PACKETS_OP, EXHAUSTED, serial=OTHER)
        await collector.collect()
        dashboard.reply(PACKETS_OP, [{"portId": "1", "packets": [packet()]}], serial=OTHER)
        await inventory.invalidate()

        await collector.collect()

        asked = [request.path["serial"] for request in dashboard.sent(PACKETS_OP)]
        assert sorted(asked) == [SWITCH, OTHER, OTHER]
        assert (
            published.value("meraki_ms_port_packets_count", serial=OTHER, direction="total") == 30
        )

    @pytest.mark.parametrize("forced", [True, False])
    async def test_packet_requests_wait_for_their_offset(
        self, collector, dashboard, monkeypatch: pytest.MonkeyPatch, forced: bool
    ) -> None:
        """The offset spreads the load. A forced run, such as the first, does not wait for it."""
        serve(dashboard)
        collector._force_run = forced
        monkeypatch.setattr(
            collector, "_get_smoothing_offset", lambda key: 0.25 if "packets" in key else 0.0
        )
        waits: list[float] = []
        sleep = asyncio.sleep

        async def record(delay: float, *args: Any) -> None:
            waits.append(delay)
            await sleep(0, *args)

        monkeypatch.setattr(asyncio, "sleep", record)

        await collector.collect()

        assert (0.25 in waits) is not forced
        assert len(dashboard.sent(PACKETS_OP)) == 1

    async def test_port_metrics_switched_off(
        self, collector, dashboard, published, settings: Settings
    ) -> None:
        """MERAKI_EXPORTER_API__MS_PORT_METRICS_ENABLED=false keeps the other switch metrics."""
        settings.api.ms_port_metrics_enabled = False
        serve(dashboard)

        await collector.collect()

        for operation in (STATUSES_OP, USAGE_OP, CLIENTS_OP, SWITCH_OP, PACKETS_OP):
            assert dashboard.sent(operation) == [], operation
        assert published.value(PORTS_ACTIVE, org_id="1") == 25
        assert published.value(STP_PRIORITY, serial=SWITCH) == 4096
        # Readiness waits for a first success of each group, so these count as done.
        exporter = PublishedMetrics(REGISTRY)
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        for group in ("ms_port_status", "ms_port_usage", "ms_packet_stats"):
            assert exporter.value(succeeded, group=group), group


class TestSwitchWithoutSwitchNetwork(Scheduled):
    """A switch whose network does not list the switch product type."""

    async def test_nothing_to_ask_is_not_a_failure(self, collector, dashboard) -> None:
        """There is no network to read, so no group failed."""
        serve(dashboard)
        dashboard.reply(
            "getOrganizationNetworks",
            [{"id": "N_1", "name": "Site", "productTypes": ["wireless"], "tags": []}],
        )

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        for operation in (DHCP_OP, LAGS_OP, STACKS_OP):
            assert dashboard.sent(operation) == []
            assert exporter.value(failures, group=GROUP_OF[operation]) is None


class TestSchedulePerSwitch(Scheduled, PerSwitch):
    """The port groups when each switch is asked on its own."""

    async def test_both_port_groups_wait(self, collector, dashboard, inventory) -> None:
        """One pass answers both groups, and packet counters keep their own interval (#971)."""
        serve(dashboard)
        dashboard.reply(SWITCH_OP, [port()])
        for _ in range(3):
            await collector.collect()
            await inventory.invalidate()

        assert len(dashboard.sent(SWITCH_OP)) == 1
        assert len(dashboard.sent(PACKETS_OP)) == 1
        exporter = PublishedMetrics(REGISTRY)
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        assert exporter.value(succeeded, group="ms_port_status")
        assert exporter.value(succeeded, group="ms_port_usage")

    async def test_no_switch_answers(self, collector, dashboard) -> None:
        """#997: both groups failed."""
        serve(dashboard)
        dashboard.reply(SWITCH_OP, EXHAUSTED)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        assert exporter.value(failures, group="ms_port_status") == 1
        assert exporter.value(failures, group="ms_port_usage") == 1

    async def test_packets_are_read_between_port_passes(
        self,
        collector,
        dashboard,
        inventory,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Packet counters do not wait for a longer port interval."""
        settings.scheduler.group_interval_overrides = {
            "ms_port_status": 9000,
            "ms_port_usage": 9000,
            "ms_packet_stats": 700,
        }
        serve(dashboard)
        dashboard.reply(SWITCH_OP, [port()])
        collector.scheduler.resolve(await inventory.get_org_shape("1"))
        await collector.collect()
        await inventory.invalidate()
        wall, steady = time.time, time.monotonic
        monkeypatch.setattr(time, "time", lambda: wall() + 800)
        monkeypatch.setattr(time, "monotonic", lambda: steady() + 800)

        await collector.collect()

        assert len(dashboard.sent(SWITCH_OP)) == 1
        assert len(dashboard.sent(PACKETS_OP)) == 2

    async def test_port_metrics_switched_off(
        self, collector, dashboard, settings: Settings
    ) -> None:
        """MERAKI_EXPORTER_API__MS_PORT_METRICS_ENABLED=false asks no switch for its ports."""
        settings.api.ms_port_metrics_enabled = False
        serve(dashboard)

        await collector.collect()

        assert dashboard.sent(SWITCH_OP) == dashboard.sent(PACKETS_OP) == []
        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        assert exporter.value(failures, group="ms_port_status") is None
