"""What the exporter publishes for MG cellular gateways.

Operation pages are under https://developer.cisco.com/meraki/api-v1/. "Metrics page" means
docs/metrics/metrics.md. No live MG response exists (docs/support-matrix.md), so field shapes come
from spec/meraki-openapi.json.gz.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from prometheus_client import REGISTRY

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.scheduler import EndpointScheduler
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

INFO = "meraki_mg_uplink_status_info"
RSRP = "meraki_mg_uplink_signal_rsrp_dbm"
RSRQ = "meraki_mg_uplink_signal_rsrq_db"
ROAMING = "meraki_mg_uplink_roaming"
BANDS = "meraki_mg_cellular_bands"
CELL = "meraki_mg_serving_cell_info"
ESIMS = "meraki_mg_esims"
ESIM_INFO = "meraki_mg_esim_info"
ESIM_ACTIVE = "meraki_mg_esim_active"
HA_ENABLED = "meraki_mg_ha_enabled"
HA_ROLE = "meraki_mg_ha_role"
ERRORS = "io_m7kni_exporter_collector_errors_total"
ALL_METRICS = (
    INFO,
    RSRP,
    RSRQ,
    ROAMING,
    BANDS,
    CELL,
    ESIMS,
    ESIM_INFO,
    ESIM_ACTIVE,
    HA_ENABLED,
    HA_ROLE,
)

STATUSES = "getOrganizationCellularGatewayUplinkStatuses"
BANDS_OP = "getOrganizationDevicesCellularUplinksBandsByDevice"
TOWERS_OP = "getOrganizationDevicesCellularUplinksTowersByDevice"
ESIMS_OP = "getOrganizationCellularGatewayEsimsInventory"
HA_OP = "getOrganizationUplinksStatuses"
MG_OPERATIONS = (STATUSES, BANDS_OP, TOWERS_OP, ESIMS_OP, HA_OP)
FAMILIES_OF = {
    STATUSES: (INFO, RSRP, RSRQ, ROAMING),
    BANDS_OP: (BANDS,),
    TOWERS_OP: (CELL,),
    ESIMS_OP: (ESIMS, ESIM_INFO, ESIM_ACTIVE),
    HA_OP: (HA_ENABLED, HA_ROLE),
}

GATEWAY = "Q2XX-0000-0001"
OTHER = "Q2XX-0000-0002"
APPLIANCE = "Q2XX-0000-0003"
EID = "89000000000000000000000000000001"
EXHAUSTED = {"errors": ["Reached retry limit"]}

LABELS = {
    "org_id": "1",
    "network_id": "N_1",
    "serial": GATEWAY,
    "model": "MG41",
    "device_type": "MG",
}


def device(
    serial: str = GATEWAY,
    model: str = "MG41",
    product: str = "cellularGateway",
    network: str = "N_1",
) -> dict[str, Any]:
    """Build one getOrganizationDevices row."""
    return {
        "serial": serial,
        "model": model,
        "productType": product,
        "networkId": network,
        "name": "Gateway",
        "mac": "02:00:00:00:00:01",
        "tags": [],
    }


def uplink(**changes: Any) -> dict[str, Any]:
    """Build one cellular uplink, from the operation's example."""
    return {
        "interface": "cellular",
        "status": "active",
        "ip": "192.0.2.1",
        "provider": "Carrier",
        "signalStat": {"rsrp": "-120", "rsrq": "-13"},
        "roaming": {"status": "home"},
        "connectionType": "4g",
        "apn": "internet",
        "signalType": "4G",
        **changes,
    }


def status_row(*uplinks: dict[str, Any], serial: str = GATEWAY, network: str = "N_1") -> dict:
    """Build one getOrganizationCellularGatewayUplinkStatuses row."""
    return {
        "networkId": network,
        "serial": serial,
        "model": "MG41",
        "lastReportedAt": "2026-01-01T00:00:00Z",
        "uplinks": list(uplinks) or [uplink()],
    }


def items(*rows: dict[str, Any]) -> dict[str, Any]:
    """Wrap rows as the bands, towers and eSIM operations do."""
    return {
        "items": list(rows),
        "meta": {"counts": {"items": {"total": len(rows), "remaining": 0}}},
    }


def bands(serial: str = GATEWAY, **lists: Any) -> dict[str, Any]:
    """Build one bands item with a single slot and signal type."""
    signal = {
        "type": "LTE",
        "masked": ["2"],
        "enabled": ["8", "10"],
        "supported": ["2", "8", "10"],
        **lists,
    }
    return {"serial": serial, "bySlot": [{"slot": "sim1", "bySignalType": [signal]}]}


def tower(
    serial: str = GATEWAY, cell: str | None = "1234567890", tac: str | None = "0x3F2A"
) -> dict[str, Any]:
    """Build one towers item."""
    return {"serial": serial, "connection": {"cell": {"id": cell}, "tac": tac}}


def esim(
    serial: str = GATEWAY,
    network: str = "N_1",
    eid: str = EID,
    active: bool | None = True,
    profiles: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Build one eSIM inventory item. profiles are (status, service provider)."""
    chosen = [("activated", "Carrier")] if profiles is None else profiles
    return {
        "device": {"serial": serial, "model": "MG41", "name": "Gateway", "status": "online"},
        "active": active,
        "eid": eid,
        "network": {"id": network},
        "profiles": [
            {"iccid": "8900000000000000000", "status": state, "serviceProvider": {"name": name}}
            for state, name in chosen
        ],
    }


def ha_row(
    serial: str = GATEWAY,
    enabled: bool = True,
    role: str = "primary",
    network: str = "N_1",
    model: str = "MG41",
) -> dict[str, Any]:
    """Build one getOrganizationUplinksStatuses row."""
    return {
        "networkId": network,
        "serial": serial,
        "model": model,
        "highAvailability": {"enabled": enabled, "role": role},
        "uplinks": [],
    }


def serve(
    dashboard: FakeDashboard,
    devices: list[dict[str, Any]] | None = None,
    networks: tuple[str, ...] = ("N_1",),
) -> None:
    """Serve one organisation whose MG operations each describe the first gateway."""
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
    dashboard.reply(STATUSES, [status_row()])
    dashboard.reply(BANDS_OP, items(bands()))
    dashboard.reply(TOWERS_OP, items(tower()))
    dashboard.reply(ESIMS_OP, items(esim()))
    dashboard.reply(HA_OP, [ha_row()])


def error_count(published: PublishedMetrics) -> float:
    """Sum the collector error counter."""
    return sum(published.series(ERRORS).values())


class MGBehaviour(CollectorBehaviourTest):
    """Runs the real device collector."""

    collector_class = DeviceCollector


class TestUplinks(MGBehaviour):
    """getOrganizationCellularGatewayUplinkStatuses."""

    async def test_one_uplink(self, collector, dashboard, published) -> None:
        """The metrics page gives the labels and units."""
        serve(dashboard)

        await collector.collect()

        keyed = {**LABELS, "interface": "cellular"}
        assert published.series(INFO) == {
            frozenset(
                {
                    **keyed,
                    "status": "active",
                    "provider": "Carrier",
                    "connection_type": "4g",
                    "signal_type": "4G",
                    "roaming_status": "home",
                    "apn": "internet",
                    "ip": "192.0.2.1",
                }.items()
            ): 1
        }
        assert published.series(RSRP) == {frozenset(keyed.items()): -120}
        assert published.series(RSRQ) == {frozenset(keyed.items()): -13}
        assert published.series(ROAMING) == {frozenset(keyed.items()): 0}
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize("status", ["active", "connecting", "failed", "not connected", "ready"])
    async def test_status_is_the_api_value(self, collector, dashboard, published, status) -> None:
        """The info metric is 1 whatever the documented status is."""
        serve(dashboard)
        dashboard.reply(STATUSES, [status_row(uplink(status=status))])

        await collector.collect()

        assert published.value(INFO, serial=GATEWAY, status=status) == 1

    @pytest.mark.parametrize(
        ("roaming", "value"),
        [
            ({"status": "roaming"}, 1),
            ({"status": "home"}, 0),
            ({"status": "unknown"}, None),
            ({"status": None}, None),
            ({}, None),
            (None, None),
        ],
    )
    async def test_roaming(self, collector, dashboard, published, roaming, value) -> None:
        """The metrics page: 1 is roaming and 0 is home, so neither means not known."""
        serve(dashboard)
        dashboard.reply(STATUSES, [status_row(uplink(roaming=roaming))])

        await collector.collect()

        assert published.value(ROAMING, serial=GATEWAY) == value
        assert published.value(INFO, serial=GATEWAY) == 1

    @pytest.mark.parametrize(
        ("signal", "rsrp", "rsrq"),
        [
            ({"rsrp": "0", "rsrq": "0"}, 0, 0),
            ({"rsrp": "-95.5", "rsrq": "-9.5"}, -95.5, -9.5),
            ({"rsrp": None, "rsrq": "-13"}, None, -13),
            ({"rsrp": "-120"}, -120, None),
            ({"rsrp": "", "rsrq": "n/a"}, None, None),
            ({}, None, None),
            (None, None, None),
        ],
    )
    async def test_signal(self, collector, dashboard, published, signal, rsrp, rsrq) -> None:
        """A missing figure is not a zero reading, and hides only itself."""
        serve(dashboard)
        dashboard.reply(STATUSES, [status_row(uplink(signalStat=signal))])

        await collector.collect()

        assert published.value(RSRP, serial=GATEWAY) == rsrp
        assert published.value(RSRQ, serial=GATEWAY) == rsrq
        assert published.value(INFO, serial=GATEWAY) == 1

    async def test_bare_uplink(self, collector, dashboard, published) -> None:
        """Optional fields may all be absent."""
        serve(dashboard)
        dashboard.reply(STATUSES, [status_row({"interface": "cellular", "status": "ready"})])

        await collector.collect()

        assert published.value(INFO, serial=GATEWAY, status="ready", interface="cellular") == 1
        assert published.series(RSRP) == {}
        assert published.series(ROAMING) == {}
        assert published.series(ERRORS) == {}

    async def test_fields_the_document_does_not_name(self, collector, dashboard, published) -> None:
        """A new API field does not cost the readings beside it."""
        serve(dashboard)
        dashboard.reply(STATUSES, [{**status_row(uplink(added=1)), "added": {"nested": True}}])
        dashboard.reply(ESIMS_OP, items({**esim(), "added": True}))
        dashboard.reply(HA_OP, [{**ha_row(), "added": True}])

        await collector.collect()

        for metric in (INFO, ESIM_INFO, HA_ENABLED):
            assert published.value(metric, serial=GATEWAY) == 1, metric

    async def test_each_interface_and_gateway(self, collector, dashboard, published) -> None:
        """Every uplink of every gateway has its own series."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(
            STATUSES,
            [
                status_row(uplink(), uplink(interface="wan1", signalStat={"rsrp": "-90"})),
                status_row(uplink(signalStat={"rsrp": "-80"}), serial=OTHER),
            ],
        )

        await collector.collect()

        assert published.value(RSRP, serial=GATEWAY, interface="cellular") == -120
        assert published.value(RSRP, serial=GATEWAY, interface="wan1") == -90
        assert published.value(RSRP, serial=OTHER, interface="cellular") == -80
        assert len(published.series(INFO)) == 3

    async def test_all_pages_are_read(self, collector, dashboard, published) -> None:
        """The operation pages with Link headers."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(STATUSES, pages=[[status_row()], [status_row(serial=OTHER)]])

        await collector.collect()

        assert published.value(INFO, serial=GATEWAY) == 1
        assert published.value(INFO, serial=OTHER) == 1

    async def test_changed_uplink_has_one_info_series(
        self, collector, dashboard, published, inventory
    ) -> None:
        """docs/stability.md: a superseded info series goes in the same pass."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(STATUSES, [status_row(uplink(status="failed", ip="192.0.2.9"))])
        await inventory.invalidate()

        await collector.collect()

        (labels,) = [dict(key) for key in published.series(INFO)]
        assert (labels["status"], labels["ip"]) == ("failed", "192.0.2.9")

    async def test_empty_list(self, collector, dashboard, published) -> None:
        """An empty answer is not a failure."""
        serve(dashboard)
        dashboard.reply(STATUSES, [])

        await collector.collect()

        assert published.series(INFO) == {}
        assert published.series(RSRP) == {}
        assert published.series(ERRORS) == {}

    async def test_gateway_the_inventory_does_not_list_yet(
        self, collector, dashboard, published
    ) -> None:
        """The row names its own model and network. Current behaviour, unconfirmed."""
        serve(dashboard)
        dashboard.reply(STATUSES, [status_row(serial=OTHER)])

        await collector.collect()

        assert published.value(INFO, serial=OTHER, model="MG41", network_id="N_1") == 1

    async def test_row_without_model_uses_the_inventory(
        self, collector, dashboard, published
    ) -> None:
        """model is in the device list too."""
        serve(dashboard, [device(model="MG21")])
        row = status_row()
        del row["model"]
        dashboard.reply(STATUSES, [row])

        await collector.collect()

        assert published.value(INFO, serial=GATEWAY, model="MG21") == 1

    async def test_organisations_keep_their_own_series(
        self, collector, dashboard, published, inventory
    ) -> None:
        """One organisation's answer never removes another's series."""
        serve(dashboard)
        dashboard.reply(
            "getOrganizations", [{"id": "1", "name": "Org"}, {"id": "2", "name": "Other"}]
        )
        dashboard.reply("getOrganizationDevices", [device(OTHER)], organizationId="2")
        dashboard.reply(STATUSES, [status_row(serial=OTHER)], organizationId="2")
        dashboard.reply(HA_OP, [ha_row(OTHER)], organizationId="2")
        dashboard.reply(ESIMS_OP, items(esim(OTHER)), organizationId="2")
        dashboard.reply(TOWERS_OP, items(tower(OTHER)), organizationId="2")
        dashboard.reply(BANDS_OP, items(bands(OTHER)), organizationId="2")
        await collector.collect()
        await inventory.invalidate()

        await collector.collect()

        for metric in (INFO, HA_ROLE, ESIM_INFO, BANDS, CELL):
            owners = {(dict(k)["org_id"], dict(k)["serial"]) for k in published.series(metric)}
            assert owners == {("1", GATEWAY), ("2", OTHER)}, metric


class TestBandsAndCells(MGBehaviour):
    """The cellular bands and towers operations."""

    async def test_counts(self, collector, dashboard, published) -> None:
        """One count per slot, radio technology and state."""
        serve(dashboard)

        await collector.collect()

        keyed = {**LABELS, "slot": "sim1", "connection_type": "lte"}
        assert published.series(BANDS) == {
            frozenset({**keyed, "status": "masked"}.items()): 1,
            frozenset({**keyed, "status": "enabled"}.items()): 2,
            frozenset({**keyed, "status": "supported"}.items()): 3,
        }

    async def test_slots_and_technologies(self, collector, dashboard, published) -> None:
        """Each slot and signal type is counted apart."""
        serve(dashboard)
        row = bands()
        row["bySlot"][0]["bySignalType"].append({"type": "5GSA", "enabled": ["n30"]})
        row["bySlot"].append({"slot": "sim2", "bySignalType": [{"type": "LTE", "enabled": []}]})
        dashboard.reply(BANDS_OP, items(row))

        await collector.collect()

        assert published.value(BANDS, slot="sim1", connection_type="lte", status="enabled") == 2
        assert published.value(BANDS, slot="sim1", connection_type="5gSa", status="enabled") == 1
        assert published.value(BANDS, slot="sim2", connection_type="lte", status="enabled") == 0

    async def test_missing_list_is_not_zero(self, collector, dashboard, published) -> None:
        """No list says nothing; an empty list says none."""
        serve(dashboard)
        dashboard.reply(BANDS_OP, items(bands(masked=None, enabled=[])))

        await collector.collect()

        assert published.value(BANDS, status="masked") is None
        assert published.value(BANDS, status="enabled") == 0

    async def test_all_masked(self, collector, dashboard, published) -> None:
        """The operation page: 'all' stands for every band, so it is not a count of one."""
        serve(dashboard)
        dashboard.reply(BANDS_OP, items(bands(masked=["all"])))

        await collector.collect()

        assert published.value(BANDS, status="masked") == 3

    async def test_values_outside_the_enums(self, collector, dashboard, published) -> None:
        """Slots and types outside the documented enums do not become new label values."""
        serve(dashboard)
        row = bands()
        row["bySlot"].append({"slot": "sim9", "bySignalType": [{"type": "LTE", "enabled": []}]})
        row["bySlot"][0]["bySignalType"].append({"type": "6G", "enabled": ["1"]})
        dashboard.reply(BANDS_OP, items(row))

        await collector.collect()

        labels = [dict(key) for key in published.series(BANDS)]
        assert {item["slot"] for item in labels} == {"sim1"}
        assert {item["connection_type"] for item in labels} == {"lte", "other"}

    async def test_serving_cell(self, collector, dashboard, published) -> None:
        """The info metric carries the cell and its tracking area."""
        serve(dashboard)

        await collector.collect()

        assert published.series(CELL) == {
            frozenset({**LABELS, "cell_id": "1234567890", "tac": "0x3F2A"}.items()): 1
        }

    async def test_unreported_cell(self, collector, dashboard, published) -> None:
        """The operation page: both are null when no cell has been reported."""
        serve(dashboard)
        dashboard.reply(TOWERS_OP, items(tower(cell=None, tac=None)))

        await collector.collect()

        assert published.series(CELL) == {}
        assert published.series(ERRORS) == {}

    async def test_changed_cell_has_one_series(
        self, collector, dashboard, published, inventory
    ) -> None:
        """docs/stability.md: the superseded series goes."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(TOWERS_OP, items(tower(cell="99")))
        await inventory.invalidate()

        await collector.collect()

        (labels,) = [dict(key) for key in published.series(CELL)]
        assert labels["cell_id"] == "99"

    async def test_all_pages_are_read(self, collector, dashboard, published) -> None:
        """Both operations page with Link headers."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(BANDS_OP, pages=[items(bands()), items(bands(OTHER))])
        dashboard.reply(TOWERS_OP, pages=[items(tower()), items(tower(OTHER))])

        await collector.collect()

        for serial in (GATEWAY, OTHER):
            assert published.value(BANDS, serial=serial, status="enabled") == 2
            assert published.value(CELL, serial=serial) == 1

    async def test_page_size(self, collector, dashboard) -> None:
        """Both operations request the maximum page size."""
        serve(dashboard)

        await collector.collect()

        for operation in (BANDS_OP, TOWERS_OP):
            (request,) = dashboard.sent(operation)
            assert request.query.get("perPage") == "1000"

    async def test_other_cellular_devices(self, collector, dashboard, published) -> None:
        """Both operations list every cellular device; an MX is not an MG."""
        serve(dashboard, [device(), device(APPLIANCE, "MX68CW", "appliance")])
        dashboard.reply(BANDS_OP, items(bands(), bands(APPLIANCE)))
        dashboard.reply(TOWERS_OP, items(tower(), tower(APPLIANCE)))

        await collector.collect()

        for metric in (BANDS, CELL):
            assert {dict(key)["serial"] for key in published.series(metric)} == {GATEWAY}

    @pytest.mark.parametrize(
        ("shape", "expected"),
        [
            ({"sim1": {"lte": {"enabled": ["B2", "B4"]}}}, {("lte", "enabled"): 2}),
            ({"sim1": {"enabled": ["B2"]}}, {("other", "enabled"): 1}),
            (
                {
                    "sim1": [
                        {"connectionType": "5G-NSA", "status": "enabled"},
                        {"type": "4G", "status": "masked"},
                        {"rat": "LTE", "status": "masked"},
                    ]
                },
                {("5gNsa", "enabled"): 1, ("lte", "masked"): 2},
            ),
            (
                {
                    "sim9": {"lte": {"enabled": ["B2"]}},
                    "sim1": {"lte": {"enabled": 2, "masked": ["B4"], "new": ["B5"]}, "5G": "x"},
                },
                {("lte", "masked"): 1},
            ),
            ({"sim1": [{"type": "LTE", "status": ["enabled"]}, "x"]}, {}),
            (["x"], {}),
        ],
        ids=["by-technology", "by-state", "entries", "odd-values", "odd-entries", "odd-bands"],
    )
    async def test_undocumented_bands_shape(
        self, collector, dashboard, published, shape: Any, expected: dict
    ) -> None:
        """devices/AGENTS.md: no response has been seen, so the shapes read since #304 still count."""
        serve(dashboard)
        dashboard.reply(BANDS_OP, items({"serial": GATEWAY, "networkId": "N_1", "bands": shape}))

        await collector.collect()

        found = {
            (dict(key)["connection_type"], dict(key)["status"]): value
            for key, value in published.series(BANDS).items()
        }
        assert found == expected
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize(
        ("towers", "expected"),
        [
            ([{"cellId": "11", "tac": "1"}], ("11", "1")),
            ([{"id": 11, "trackingAreaCode": 7}], ("11", "7")),
            ([{"cellId": "11"}, {"servingCellId": "22", "isServing": True}], ("22", "")),
            ([{"cid": "11", "tac": {"hex": "1"}}, "x"], ("11", "")),
            ([{"other": "11"}], None),
            ({"cellId": "11"}, None),
        ],
        ids=["first", "numbers", "serving", "odd-area", "no-cell", "odd-towers"],
    )
    async def test_undocumented_towers_shape(
        self, collector, dashboard, published, towers: Any, expected: tuple[str, str] | None
    ) -> None:
        """The same for the serving cell."""
        serve(dashboard)
        row = {"serial": GATEWAY, "network": {"id": "N_1"}, "towers": towers}
        dashboard.reply(TOWERS_OP, items(row))

        await collector.collect()

        found = [(dict(key)["cell_id"], dict(key)["tac"]) for key in published.series(CELL)]
        assert found == ([] if expected is None else [expected])
        assert published.series(ERRORS) == {}

    async def test_undocumented_row_names_its_own_gateway(
        self, collector, dashboard, published
    ) -> None:
        """A row with its own model and network needs no device list entry."""
        serve(dashboard)
        place = {"serial": OTHER, "model": "MG21", "networkId": "N_1"}
        dashboard.reply(BANDS_OP, items({**place, "bands": {"sim1": {"lte": {"enabled": ["B2"]}}}}))
        dashboard.reply(TOWERS_OP, items({**place, "towers": [{"cellId": "11"}]}))

        await collector.collect()

        for metric in (BANDS, CELL):
            assert published.value(metric, serial=OTHER, model="MG21", network_id="N_1") == 1

    @pytest.mark.parametrize(
        ("changes", "enabled", "masked"),
        [
            ({"enabled": "8"}, None, 1),
            ({"enabled": [8, 10]}, 2, 1),
            ({"enabled": {"8": True}}, None, 1),
            ({"type": 5}, 2, 1),
            ({"masked": "all"}, 2, 3),
        ],
        ids=["text", "numbers", "object", "type", "all"],
    )
    async def test_oddly_typed_band_field_costs_only_itself(
        self, collector, dashboard, published, changes, enabled, masked
    ) -> None:
        """The lists beside it and the next gateway are still read."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(BANDS_OP, items(bands(**changes), bands(OTHER)))

        await collector.collect()

        assert published.value(BANDS, serial=GATEWAY, status="enabled") == enabled
        assert published.value(BANDS, serial=GATEWAY, status="masked") == masked
        assert published.value(BANDS, serial=OTHER, status="enabled") == 2
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize(
        "slots",
        [
            "sim1",
            {"slot": "sim1"},
            ["sim1"],
            [{"slot": ["sim1"]}],
            [{"slot": "sim1", "bySignalType": 1}],
        ],
        ids=["text", "object", "list-of-text", "slot-name", "signal-types"],
    )
    async def test_oddly_typed_slots_cost_only_that_gateway(
        self, collector, dashboard, published, slots: Any
    ) -> None:
        """The next gateway is still read."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(BANDS_OP, items({"serial": GATEWAY, "bySlot": slots}, bands(OTHER)))

        await collector.collect()

        assert {dict(key)["serial"] for key in published.series(BANDS)} == {OTHER}
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize(
        ("connection", "expected"),
        [
            ({"cell": {"id": 123}, "tac": "0x1"}, ("123", "0x1")),
            ({"cell": {"id": "123"}, "tac": ["0x1"]}, ("123", "")),
            ({"cell": {"id": ["123"]}, "tac": "0x1"}, None),
            ({"cell": "123", "tac": "0x1"}, None),
            ("123", None),
        ],
        ids=["number", "area", "cell-id", "cell", "connection"],
    )
    async def test_oddly_typed_tower_field_costs_only_itself(
        self, collector, dashboard, published, connection: Any, expected: tuple[str, str] | None
    ) -> None:
        """The next gateway is still read."""
        serve(dashboard, [device(), device(OTHER)])
        row = {"serial": GATEWAY, "connection": connection}
        dashboard.reply(TOWERS_OP, items(row, tower(OTHER)))

        await collector.collect()

        found = {
            dict(key)["serial"]: (dict(key)["cell_id"], dict(key)["tac"])
            for key in published.series(CELL)
        }
        assert found.pop(OTHER) == ("1234567890", "0x3F2A")
        assert found == ({} if expected is None else {GATEWAY: expected})
        assert published.series(ERRORS) == {}


class TestEsims(MGBehaviour):
    """getOrganizationCellularGatewayEsimsInventory."""

    async def test_inventory(self, collector, dashboard, published) -> None:
        """The count, the info series and the active flag."""
        serve(dashboard)
        second = "89000000000000000000000000000002"
        dashboard.reply(ESIMS_OP, items(esim(), esim(eid=second, active=False)))

        await collector.collect()

        assert published.series(ESIMS) == {frozenset({"org_id": "1"}.items()): 2}
        assert (
            published.value(
                ESIM_INFO,
                org_id="1",
                eid=EID,
                serial=GATEWAY,
                network_id="N_1",
                provider="Carrier",
            )
            == 1
        )
        assert published.value(ESIM_ACTIVE, org_id="1", eid=EID, serial=GATEWAY) == 1
        assert published.value(ESIM_ACTIVE, eid=second) == 0
        # Plan names are many per profile and are not labels.
        assert {name for key in published.series(ESIM_INFO) for name, _ in key} == {
            "org_id",
            "eid",
            "serial",
            "network_id",
            "provider",
        }

    async def test_empty_inventory(self, collector, dashboard, published) -> None:
        """An answered empty inventory is a count of zero."""
        serve(dashboard)
        dashboard.reply(ESIMS_OP, items())

        await collector.collect()

        assert published.value(ESIMS, org_id="1") == 0
        assert published.series(ESIM_INFO) == {}

    async def test_unreported_active_flag(self, collector, dashboard, published) -> None:
        """No flag is not inactive."""
        serve(dashboard)
        dashboard.reply(ESIMS_OP, items(esim(active=None, profiles=[])))

        await collector.collect()

        assert published.series(ESIM_ACTIVE) == {}
        assert published.value(ESIM_INFO, eid=EID) == 1

    async def test_provider_of_the_activated_profile(self, collector, dashboard, published) -> None:
        """The provider in use is that of the activated profile."""
        serve(dashboard)
        profiles = [("disabled", "Old"), ("activated", "Current")]
        dashboard.reply(ESIMS_OP, items(esim(profiles=profiles)))

        await collector.collect()

        (labels,) = [dict(key) for key in published.series(ESIM_INFO)]
        assert labels["provider"] == "Current"

    async def test_esim_without_a_device(self, collector, dashboard, published) -> None:
        """An eSIM need not be in a device or a network."""
        serve(dashboard)
        dashboard.reply(ESIMS_OP, items({"eid": EID, "active": False}))

        await collector.collect()

        assert published.value(ESIMS, org_id="1") == 1
        assert published.value(ESIM_INFO, eid=EID, serial="", network_id="", provider="") == 1

    async def test_no_activated_profile(self, collector, dashboard, published) -> None:
        """A profile that is not in use names no provider."""
        serve(dashboard)
        dashboard.reply(ESIMS_OP, items(esim(profiles=[("disabled", "Old")])))

        await collector.collect()

        assert published.value(ESIM_INFO, eid=EID, provider="") == 1

    async def test_moved_esim_has_one_series(
        self, collector, dashboard, published, inventory
    ) -> None:
        """docs/stability.md: the superseded series goes."""
        serve(dashboard, [device(), device(OTHER)])
        await collector.collect()
        dashboard.reply(ESIMS_OP, items(esim(serial=OTHER)))
        await inventory.invalidate()

        await collector.collect()

        for metric in (ESIM_INFO, ESIM_ACTIVE):
            (labels,) = [dict(key) for key in published.series(metric)]
            assert labels["serial"] == OTHER


class TestHighAvailability(MGBehaviour):
    """The highAvailability object of getOrganizationUplinksStatuses."""

    @pytest.mark.parametrize(("enabled", "value"), [(True, 1), (False, 0)])
    async def test_enabled_and_role(
        self, collector, dashboard, published, enabled: bool, value: int
    ) -> None:
        """1 is enabled, and the current role reads 1."""
        serve(dashboard)
        dashboard.reply(HA_OP, [ha_row(enabled=enabled, role="spare")])

        await collector.collect()

        keyed = {"org_id": "1", "network_id": "N_1", "serial": GATEWAY}
        assert published.series(HA_ENABLED) == {frozenset(keyed.items()): value}
        assert published.series(HA_ROLE) == {frozenset({**keyed, "role": "spare"}.items()): 1}

    async def test_role_change(self, collector, dashboard, published, inventory) -> None:
        """Only the current role is left."""
        serve(dashboard)
        await collector.collect()
        dashboard.reply(HA_OP, [ha_row(role="spare")])
        await inventory.invalidate()

        await collector.collect()

        (labels,) = [dict(key) for key in published.series(HA_ROLE)]
        assert labels["role"] == "spare"

    async def test_other_products_and_missing_object(self, collector, dashboard, published) -> None:
        """The operation lists MX too; a row without the object says nothing."""
        serve(dashboard, [device(), device(APPLIANCE, "MX68", "appliance"), device(OTHER)])
        dashboard.reply(
            HA_OP,
            [
                ha_row(),
                ha_row(APPLIANCE, model="MX68"),
                {"networkId": "N_1", "serial": OTHER, "model": "MG41", "uplinks": []},
            ],
        )

        await collector.collect()

        for metric in (HA_ENABLED, HA_ROLE):
            assert {dict(key)["serial"] for key in published.series(metric)} == {GATEWAY}

    async def test_unknown_role_is_not_a_label(self, collector, dashboard, published) -> None:
        """The operation names primary and spare; anything else would grow the label set."""
        serve(dashboard)
        dashboard.reply(HA_OP, [ha_row(role="something-new")])

        await collector.collect()

        assert published.series(HA_ROLE) == {}
        assert published.value(HA_ENABLED, serial=GATEWAY) == 1

    async def test_row_without_model_or_network(self, collector, dashboard, published) -> None:
        """The device list supplies both."""
        serve(dashboard)
        dashboard.reply(HA_OP, [{"serial": GATEWAY, "highAvailability": {"enabled": True}}])

        await collector.collect()

        assert published.value(HA_ENABLED, serial=GATEWAY, network_id="N_1") == 1
        assert published.series(HA_ROLE) == {}

    async def test_all_pages_are_read(self, collector, dashboard, published) -> None:
        """The operation pages with Link headers."""
        serve(dashboard, [device(), device(OTHER)])
        dashboard.reply(HA_OP, pages=[[ha_row()], [ha_row(OTHER)]])

        await collector.collect()

        assert published.value(HA_ENABLED, serial=GATEWAY) == 1
        assert published.value(HA_ENABLED, serial=OTHER) == 1


class TestNetworkFilter(MGBehaviour):
    """MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS, docs/config.md."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude network N_2."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", '["N_2"]')
        return Settings()

    async def test_excluded_network_publishes_nothing(
        self, collector, dashboard, published
    ) -> None:
        """Org-wide answers include excluded networks, so their rows are dropped."""
        serve(dashboard, [device(), device(OTHER, network="N_2")], networks=("N_1", "N_2"))
        dashboard.reply(STATUSES, [status_row(), status_row(serial=OTHER, network="N_2")])
        dashboard.reply(BANDS_OP, items(bands(), bands(OTHER)))
        dashboard.reply(TOWERS_OP, items(tower(), tower(OTHER)))
        second = "89000000000000000000000000000002"
        dashboard.reply(ESIMS_OP, items(esim(), esim(OTHER, "N_2", eid=second)))
        dashboard.reply(HA_OP, [ha_row(), ha_row(OTHER, network="N_2")])

        await collector.collect()

        # The count is the whole organisation's inventory. Current behaviour, unconfirmed.
        assert published.value(ESIMS, org_id="1") == 2
        for metric in ALL_METRICS:
            if metric == ESIMS:
                continue
            serials = {dict(key)["serial"] for key in published.series(metric)}
            assert serials == {GATEWAY}, metric

    async def test_allowed_gateway_the_inventory_does_not_list_yet(
        self, collector, dashboard, published
    ) -> None:
        """The row names its own network and model, and that network is allowed."""
        serve(dashboard)
        dashboard.reply(ESIMS_OP, items(esim(OTHER)))
        dashboard.reply(HA_OP, [ha_row(OTHER)])

        await collector.collect()

        assert published.value(ESIM_ACTIVE, serial=OTHER) == 1
        assert published.value(HA_ENABLED, serial=OTHER, network_id="N_1") == 1


class TestFailures(MGBehaviour):
    """Each operation fails on its own."""

    @pytest.mark.parametrize("operation", MG_OPERATIONS)
    @pytest.mark.parametrize(
        ("body", "status"),
        [(EXHAUSTED, 200), ({"errors": ["Bad request"]}, 400), ({"errors": ["Boom"]}, 500)],
        ids=["exhausted-retries", "400", "500"],
    )
    async def test_failure_is_counted_and_alone(
        self, collector, dashboard, published, operation: str, body: Any, status: int
    ) -> None:
        """The metrics page: collector errors are counted; no answer is not a zero."""
        serve(dashboard)
        dashboard.reply(operation, body, status=status)

        await collector.collect()

        for other, metrics in FAMILIES_OF.items():
            for metric in metrics:
                assert bool(published.series(metric)) is (other != operation), metric
        assert error_count(published) == 1

    @pytest.mark.parametrize("operation", MG_OPERATIONS)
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

    @pytest.mark.parametrize("operation", MG_OPERATIONS)
    async def test_failure_after_success_writes_no_zero(
        self, collector, dashboard, published, inventory, operation: str
    ) -> None:
        """A later failure leaves the last values to expire."""
        serve(dashboard)
        await collector.collect()
        before = {metric: published.series(metric) for metric in ALL_METRICS}
        dashboard.reply(operation, EXHAUSTED)
        await inventory.invalidate()

        await collector.collect()

        assert {metric: published.series(metric) for metric in ALL_METRICS} == before


class TestLifetime(MGBehaviour):
    """A series lives for its group's interval times metric_ttl_multiplier (docs/config.md)."""

    @pytest.fixture
    def expiration(self, settings: Settings) -> MetricExpirationManager:
        """Track series lifetimes."""
        return MetricExpirationManager(settings)

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, expiration
    ) -> DeviceCollector:
        """Build the collector with the real scheduler and expiry."""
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

    @pytest.mark.parametrize(
        ("group", "metrics"),
        [
            ("mg_uplink_status", (INFO, RSRP, RSRQ, ROAMING)),
            ("mg_cellular_config", (BANDS, CELL)),
            ("mg_esims", (ESIMS, ESIM_INFO, ESIM_ACTIVE)),
            ("mg_ha", (HA_ENABLED, HA_ROLE)),
        ],
    )
    async def test_series_live_for_their_group_interval(
        self,
        collector,
        dashboard,
        published,
        inventory,
        expiration,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        group: str,
        metrics: tuple[str, ...],
    ) -> None:
        """Each family keeps its series until its own lifetime passes."""
        intervals = {
            "mg_uplink_status": 1000,
            "mg_cellular_config": 4000,
            "mg_esims": 8000,
            "mg_ha": 16000,
        }
        settings.scheduler.group_interval_overrides = intervals
        settings.monitoring.metric_ttl_multiplier = 3.0
        serve(dashboard)
        collector.scheduler.resolve(await inventory.get_org_shape("1"))
        await collector.collect()
        lifetime = 3 * intervals[group]
        start = time.time()

        monkeypatch.setattr(time, "time", lambda: start + lifetime - 60)
        await expiration._cleanup_expired_metrics()
        assert all(published.series(metric) for metric in metrics)

        monkeypatch.setattr(time, "time", lambda: start + lifetime + 60)
        await expiration._cleanup_expired_metrics()
        assert not any(published.series(metric) for metric in metrics)


class TestSchedule(MGBehaviour):
    """docs/observability/scheduler.md."""

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter
    ) -> DeviceCollector:
        """Build the collector with the real scheduler."""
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
        )

    async def test_groups_wait_for_their_interval(self, collector, dashboard, inventory) -> None:
        """A group that just succeeded is not due again."""
        serve(dashboard)
        await collector.collect()
        await inventory.invalidate()

        await collector.collect()

        assert [len(dashboard.sent(operation)) for operation in MG_OPERATIONS] == [1] * 5
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        for group in ("mg_uplink_status", "mg_cellular_config", "mg_esims", "mg_ha"):
            assert PublishedMetrics(REGISTRY).value(succeeded, group=group), group

    @pytest.mark.parametrize(
        ("operation", "group"),
        [
            (STATUSES, "mg_uplink_status"),
            (BANDS_OP, "mg_cellular_config"),
            (TOWERS_OP, "mg_cellular_config"),
            (ESIMS_OP, "mg_esims"),
            (HA_OP, "mg_ha"),
        ],
    )
    async def test_failed_group_is_counted(
        self, collector, dashboard, operation: str, group: str
    ) -> None:
        """meraki_exporter_scheduler_group_failures_total names the group that failed."""
        serve(dashboard)
        dashboard.reply(operation, EXHAUSTED)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        assert exporter.value("meraki_exporter_scheduler_group_failures_total", group=group) == 1
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        assert exporter.value(succeeded, group=group) is None

    @pytest.mark.parametrize("status", [404, 500])
    async def test_both_cellular_requests_unanswered(
        self, collector, dashboard, published, status
    ) -> None:
        """Both calls run. Neither absence nor failure completes cellular config."""
        serve(dashboard)
        for operation in (BANDS_OP, TOWERS_OP):
            dashboard.reply(operation, {"errors": ["Upstream mentions 404"]}, status=status)

        await collector.collect()

        assert all(dashboard.sent(operation) for operation in (BANDS_OP, TOWERS_OP))
        assert error_count(published) == (0 if status == 404 else 2)
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        assert PublishedMetrics(REGISTRY).value(succeeded, group="mg_cellular_config") is None

    async def test_no_gateways_no_requests(self, collector, dashboard) -> None:
        """An organisation without cellular gateways costs no MG calls."""
        serve(dashboard, [device("Q2XX-0000-0004", "MT14", "sensor")])

        await collector.collect()

        for operation in MG_OPERATIONS:
            assert dashboard.sent(operation) == [], operation
