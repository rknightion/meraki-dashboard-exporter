"""Tests for the MR per-client wireless DATA-LOG producers (#323 + #622).

These producers emit OTLP data-log records (via ``DataLogEmitter``) and create NO
Prometheus series. The tests assert:
- both events off (or emitter absent) => no API call, no records (zero cost);
- packet-loss records carry the right bounded attributes; PII is gated;
- NetworkFilter is enforced on the org-wide response;
- the experimental signal-quality fan-out emits per-client records;
- the producer creates NO new Prometheus series;
- the fetcher normalizes the SDK exhausted-retry error shape.
"""

from __future__ import annotations

import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter  # noqa: PLC2701
from prometheus_client import CollectorRegistry
from prometheus_client.core import REGISTRY
from structlog.testing import capture_logs

from meraki_dashboard_exporter.collectors.devices.mr.client_logs import (
    MRClientLogsCollector,
    _PacketLossByClientRow,  # noqa: PLC2701
)
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import DataValidationError
from meraki_dashboard_exporter.core.otel_data_logs import DataLogEmitter, DataLogEvent
from tests.helpers.inventory import empty_inventory

PACKET_LOSS = DataLogEvent.WIRELESS_CLIENT_PACKET_LOSS.value
SIGNAL_QUALITY = DataLogEvent.WIRELESS_CLIENT_SIGNAL_QUALITY.value


def _make_emitter(exporter: InMemoryLogRecordExporter, **logs: object) -> DataLogEmitter:
    """Build a DataLogEmitter with an isolated registry + in-memory exporter."""
    otel: dict[str, object] = {"logs": logs} if logs else {}
    settings = Settings(meraki={"api_key": "a" * 40}, otel=otel)
    return DataLogEmitter(settings, registry=CollectorRegistry(), exporter=exporter)


def _pl_row(
    client_id: str,
    network_id: str,
    *,
    mac: str = "aa:bb:cc:dd:ee:ff",
    name: str = "Net",
) -> dict[str, Any]:
    """Build one getOrganizationWirelessDevicesPacketLossByClient row."""
    return {
        "client": {"id": client_id, "mac": mac},
        "network": {"id": network_id, "name": name},
        "downstream": {"total": 1000, "lost": 10, "lossPercentage": 1.0},
        "upstream": {"total": 500, "lost": 5, "lossPercentage": 2.0},
    }


def _sq_history() -> list[dict[str, Any]]:
    """Two signal-quality buckets; newest (by endTs) is snr=35/rssi=-55."""
    return [
        {
            "startTs": "2026-01-01T00:00:00Z",
            "endTs": "2026-01-01T01:00:00Z",
            "snr": 30,
            "rssi": -60,
        },
        {
            "startTs": "2026-01-01T01:00:00Z",
            "endTs": "2026-01-01T02:00:00Z",
            "snr": 35,
            "rssi": -55,
        },
    ]


def _wl_client(client_id: str, *, mac: str = "aa:bb:cc:dd:ee:ff") -> dict[str, Any]:
    """Build one getNetworkClients row for an active wireless client."""
    return {"id": client_id, "mac": mac, "recentDeviceConnection": "Wireless", "ssid": "corp"}


class _FakeParent:
    """Minimal DeviceCollector stand-in for the log producer."""

    def __init__(
        self,
        emitter: DataLogEmitter | None,
        *,
        allowed_network_ids: set[str] | None = None,
        wireless_clients: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.api = MagicMock()
        self.api.wireless = MagicMock()
        self.api.networks = MagicMock()
        self.settings = MagicMock()
        self.settings.api.concurrency_limit = 5
        # Real numbers: a MagicMock attribute cannot be compared with `>`.
        self.settings.api.client_signal_quality_interval = 600
        self.settings.api.client_signal_quality_max_clients = 200
        self.data_log_emitter = emitter
        # _create_gauge must NEVER be called by a log producer.
        self._create_gauge = MagicMock()
        if allowed_network_ids is None and wireless_clients is None:
            self.inventory = empty_inventory()
        else:
            self.inventory = MagicMock()
            self.inventory.get_allowed_network_ids = AsyncMock(
                return_value=allowed_network_ids or set()
            )
            # #637: signal-quality enumerates active wireless clients per network
            # via getNetworkClients, INDEPENDENTLY of the packet-loss response.
            clients_by_net = wireless_clients or {}
            self.inventory.get_networks = AsyncMock(
                return_value=[{"id": nid, "productTypes": ["wireless"]} for nid in clients_by_net]
            )
            self.api.networks.getNetworkClients = MagicMock(
                side_effect=lambda network_id, **_kw: clients_by_net.get(network_id, [])
            )


def _registry_metric_names() -> set[str]:
    return {family.name for family in REGISTRY.collect()}


class TestPacketLossProducer:
    """WIRELESS_CLIENT_PACKET_LOSS (#323) — the clean bulk primary."""

    async def test_emits_one_record_per_client_row(self) -> None:
        """Emits one record per client row."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(exp, enabled=True, endpoint="http://otel:4317")
        parent = _FakeParent(emitter)
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock(
            return_value=[_pl_row("c1", "N_1"), _pl_row("c2", "N_1")]
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        records = exp.get_finished_logs()
        assert len(records) == 2
        rec = records[0].log_record
        assert rec.event_name == PACKET_LOSS
        a = rec.attributes
        assert a["org.id"] == "org1"
        assert a["network.id"] == "N_1"
        assert a["network.name"] == "Net"
        assert a["client.id"] == "c1"
        assert a["downstream.total_packets"] == 1000
        assert a["downstream.lost_packets"] == 10
        assert a["downstream.loss_percent"] == 1.0
        assert a["upstream.total_packets"] == 500
        assert a["upstream.loss_percent"] == 2.0
        # total = (10+5)/(1000+500)*100 = 1.0
        assert a["total.loss_percent"] == pytest.approx(1.0)
        assert a["data.window_seconds"] == 300

    async def test_pii_dropped_by_default(self) -> None:
        """Pii dropped by default."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(exp, enabled=True, endpoint="http://otel:4317")
        parent = _FakeParent(emitter)
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock(
            return_value=[_pl_row("c1", "N_1")]
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        a = exp.get_finished_logs()[0].log_record.attributes
        assert "client.mac" not in a

    async def test_pii_included_when_opted_in(self) -> None:
        """Pii included when opted in."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(
            exp, enabled=True, endpoint="http://otel:4317", include_identifiers=True
        )
        parent = _FakeParent(emitter)
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock(
            return_value=[_pl_row("c1", "N_1", mac="11:22:33:44:55:66")]
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        a = exp.get_finished_logs()[0].log_record.attributes
        assert a["client.mac"] == "11:22:33:44:55:66"

    async def test_network_filter_enforced(self) -> None:
        """Network filter enforced."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(exp, enabled=True, endpoint="http://otel:4317")
        parent = _FakeParent(emitter, allowed_network_ids={"N_1"})
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock(
            return_value=[_pl_row("c1", "N_1"), _pl_row("c2", "N_denied")]
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        records = exp.get_finished_logs()
        assert len(records) == 1
        assert records[0].log_record.attributes["client.id"] == "c1"


class TestGatingZeroCost:
    """Disabled events / absent emitter => no API call, no records."""

    async def test_no_emitter_is_noop(self) -> None:
        """No emitter is noop."""
        parent = _FakeParent(None)
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock()
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient.assert_not_called()

    async def test_both_events_disabled_skips_fetch(self) -> None:
        """Both events disabled skips fetch."""
        exp = InMemoryLogRecordExporter()
        # enabled=False => is_event_enabled False for both events.
        emitter = _make_emitter(exp, enabled=False)
        parent = _FakeParent(emitter)
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock()
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient.assert_not_called()
        assert len(exp.get_finished_logs()) == 0

    async def test_signal_quality_only_does_not_touch_packet_loss_api(self) -> None:
        """With only signal-quality enabled, the packet-loss endpoint is never called (#637)."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(
            exp, enabled=True, endpoint="http://otel:4317", events=[SIGNAL_QUALITY]
        )
        parent = _FakeParent(emitter, wireless_clients={"N_1": [_wl_client("c1")]})
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock()
        parent.api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=_sq_history()
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        events = {r.log_record.event_name for r in exp.get_finished_logs()}
        assert events == {SIGNAL_QUALITY}
        # Decoupled: signal-quality no longer reads the packet-loss response.
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient.assert_not_called()


class TestSignalQualityProducer:
    """WIRELESS_CLIENT_SIGNAL_QUALITY (#622) — experimental per-client fan-out."""

    async def test_emits_newest_bucket_per_client(self) -> None:
        """Emits newest bucket per client (client universe from getNetworkClients)."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(
            exp, enabled=True, endpoint="http://otel:4317", events=[SIGNAL_QUALITY]
        )
        parent = _FakeParent(emitter, wireless_clients={"N_1": [_wl_client("c1")]})
        parent.api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=_sq_history()
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        records = exp.get_finished_logs()
        assert len(records) == 1
        a = records[0].log_record.attributes
        assert records[0].log_record.event_name == SIGNAL_QUALITY
        assert a["org.id"] == "org1"
        assert a["network.id"] == "N_1"
        assert a["client.id"] == "c1"
        assert a["signal.rssi_dbm"] == -55.0
        assert a["signal.snr_db"] == 35.0
        assert a["data.window_seconds"] == 3600
        # The per-client fan-out filtered by clientId.
        _, kwargs = parent.api.wireless.getNetworkWirelessSignalQualityHistory.call_args
        assert kwargs["clientId"] == "c1"

    async def test_client_enumeration_requests_maximum_page_size(self) -> None:
        """getNetworkClients pages at the endpoint maximum (3 - 5000)."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(
            exp, enabled=True, endpoint="http://otel:4317", events=[SIGNAL_QUALITY]
        )
        parent = _FakeParent(emitter, wireless_clients={"N_1": [_wl_client("c1")]})
        parent.api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=_sq_history()
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        _, kwargs = parent.api.networks.getNetworkClients.call_args
        assert kwargs["perPage"] == 5000
        assert kwargs["total_pages"] == "all"

    async def test_signal_quality_emits_when_packet_loss_empty(self) -> None:
        """#637 regression: a healthy client with EMPTY packet loss still emits signal quality.

        The bug: signal-quality's client universe was derived from the
        packet-loss response, so a zero-loss client (absent from packet loss)
        never got a signal-quality record. Now the universe is enumerated
        independently, so it emits regardless of packet-loss presence.
        """
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(
            exp, enabled=True, endpoint="http://otel:4317", events=[SIGNAL_QUALITY]
        )
        parent = _FakeParent(emitter, wireless_clients={"N_1": [_wl_client("healthy")]})
        # Packet loss is EMPTY (the healthy-fleet case) -- must not gate signal quality.
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock(
            return_value=[]
        )
        parent.api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=_sq_history()
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        records = exp.get_finished_logs()
        assert len(records) == 1
        assert records[0].log_record.event_name == SIGNAL_QUALITY
        assert records[0].log_record.attributes["client.id"] == "healthy"

    async def test_wired_clients_are_not_enumerated(self) -> None:
        """A wired client returned by getNetworkClients gets no signal-quality fan-out."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(
            exp, enabled=True, endpoint="http://otel:4317", events=[SIGNAL_QUALITY]
        )
        wired = {"id": "wired1", "mac": "aa:bb", "recentDeviceConnection": "Wired"}
        parent = _FakeParent(emitter, wireless_clients={"N_1": [wired]})
        parent.api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=_sq_history()
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        assert len(exp.get_finished_logs()) == 0
        parent.api.wireless.getNetworkWirelessSignalQualityHistory.assert_not_called()

    async def test_both_events_emit_both_record_types(self) -> None:
        """Both events emit their record types from their own independent sources."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(exp, enabled=True, endpoint="http://otel:4317")
        parent = _FakeParent(
            emitter,
            allowed_network_ids={"N_1"},
            wireless_clients={"N_1": [_wl_client("c2")]},
        )
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock(
            return_value=[_pl_row("c1", "N_1")]
        )
        parent.api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=_sq_history()
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        events = sorted(r.log_record.event_name for r in exp.get_finished_logs())
        assert events == sorted([PACKET_LOSS, SIGNAL_QUALITY])

    async def test_all_null_history_emits_nothing(self) -> None:
        """All null history emits nothing."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(
            exp, enabled=True, endpoint="http://otel:4317", events=[SIGNAL_QUALITY]
        )
        parent = _FakeParent(emitter, wireless_clients={"N_1": [_wl_client("c1")]})
        parent.api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=[{"startTs": "t", "endTs": "t", "snr": None, "rssi": None}]
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        assert len(exp.get_finished_logs()) == 0


class TestSignalQualityPacing:
    """The signal-quality fan-out is paced and capped per network (#981)."""

    @staticmethod
    def _build(
        wireless_clients: dict[str, list[dict[str, Any]]],
        *,
        interval: int = 600,
        max_clients: int = 200,
    ) -> tuple[MRClientLogsCollector, _FakeParent, InMemoryLogRecordExporter]:
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(
            exp, enabled=True, endpoint="http://otel:4317", events=[SIGNAL_QUALITY]
        )
        parent = _FakeParent(emitter, wireless_clients=wireless_clients)
        parent.settings.api.client_signal_quality_interval = interval
        parent.settings.api.client_signal_quality_max_clients = max_clients
        parent.api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=_sq_history()
        )
        return MRClientLogsCollector(parent), parent, exp  # type: ignore[arg-type]

    async def test_second_run_inside_interval_makes_no_calls(self) -> None:
        """Two consecutive runs inside the interval enumerate and fan out once in total."""
        collector, parent, exp = self._build({"N_1": [_wl_client("c1")]})

        await collector.collect_client_logs("org1", "Org One")
        await collector.collect_client_logs("org1", "Org One")

        assert parent.api.networks.getNetworkClients.call_count == 1
        assert parent.api.wireless.getNetworkWirelessSignalQualityHistory.call_count == 1
        assert len(exp.get_finished_logs()) == 1

    async def test_run_after_interval_elapsed_fans_out_again(self) -> None:
        """A network whose last run is older than the interval runs again."""
        collector, parent, _ = self._build({"N_1": [_wl_client("c1")]})

        await collector.collect_client_logs("org1", "Org One")
        collector._last_signal_quality_by_network["N_1"] -= 601
        await collector.collect_client_logs("org1", "Org One")

        assert parent.api.networks.getNetworkClients.call_count == 2
        assert parent.api.wireless.getNetworkWirelessSignalQualityHistory.call_count == 2

    async def test_pacing_is_per_network(self) -> None:
        """A recent run on one network does not hold back another network."""
        collector, parent, _ = self._build({"N_1": [_wl_client("c1")], "N_2": [_wl_client("c2")]})
        collector._last_signal_quality_by_network["N_1"] = time.time()

        await collector.collect_client_logs("org1", "Org One")

        enumerated = [c.args[0] for c in parent.api.networks.getNetworkClients.call_args_list]
        assert enumerated == ["N_2"]
        history = parent.api.wireless.getNetworkWirelessSignalQualityHistory
        assert history.call_count == 1
        assert history.call_args.args[0] == "N_2"

    async def test_cap_limits_history_calls_per_network(self) -> None:
        """A network over the cap gets exactly that many history calls and a warning."""
        clients = [_wl_client(f"c{i}", mac=f"aa:bb:cc:dd:ee:0{i}") for i in range(5)]
        collector, parent, exp = self._build({"N_1": clients}, max_clients=2)

        with capture_logs() as logs:
            await collector.collect_client_logs("org1", "Org One")

        history = parent.api.wireless.getNetworkWirelessSignalQualityHistory
        assert sorted(c.kwargs["clientId"] for c in history.call_args_list) == ["c0", "c1"]
        assert len(exp.get_finished_logs()) == 2
        warnings = [e for e in logs if e["log_level"] == "warning" and e.get("limit") == 2]
        assert len(warnings) == 1
        assert warnings[0]["network_id"] == "N_1"
        assert warnings[0]["total_wireless_clients"] == 5

    async def test_cap_applies_to_each_network_separately(self) -> None:
        """The cap is per network, not per organisation."""
        collector, parent, _ = self._build(
            {
                "N_1": [_wl_client(f"a{i}") for i in range(3)],
                "N_2": [_wl_client(f"b{i}") for i in range(3)],
            },
            max_clients=2,
        )

        await collector.collect_client_logs("org1", "Org One")

        assert parent.api.wireless.getNetworkWirelessSignalQualityHistory.call_count == 4

    async def test_cap_counts_wireless_clients_only(self) -> None:
        """Wired rows do not use up the cap."""
        wired = {"id": "w1", "mac": "11:22:33:44:55:66", "recentDeviceConnection": "Wired"}
        collector, parent, _ = self._build(
            {"N_1": [wired, wired | {"id": "w2"}, _wl_client("c1"), _wl_client("c2")]},
            max_clients=2,
        )

        await collector.collect_client_logs("org1", "Org One")

        history = parent.api.wireless.getNetworkWirelessSignalQualityHistory
        assert sorted(c.kwargs["clientId"] for c in history.call_args_list) == ["c1", "c2"]

    async def test_cap_of_zero_removes_the_limit(self) -> None:
        """A cap of 0 fans out to every client."""
        clients = [_wl_client(f"c{i}") for i in range(5)]
        collector, parent, _ = self._build({"N_1": clients}, max_clients=0)

        await collector.collect_client_logs("org1", "Org One")

        assert parent.api.wireless.getNetworkWirelessSignalQualityHistory.call_count == 5

    async def test_interval_of_zero_runs_every_call(self) -> None:
        """An interval of 0 disables the gate."""
        collector, parent, _ = self._build({"N_1": [_wl_client("c1")]}, interval=0)

        await collector.collect_client_logs("org1", "Org One")
        await collector.collect_client_logs("org1", "Org One")

        assert parent.api.networks.getNetworkClients.call_count == 2
        assert parent.api.wireless.getNetworkWirelessSignalQualityHistory.call_count == 2

    async def test_empty_network_is_enumerated_once_per_interval(self) -> None:
        """A network with no wireless clients is not enumerated again inside the interval."""
        collector, parent, _ = self._build({"N_1": []})

        await collector.collect_client_logs("org1", "Org One")
        await collector.collect_client_logs("org1", "Org One")
        assert parent.api.networks.getNetworkClients.call_count == 1

        collector._last_signal_quality_by_network["N_1"] -= 601
        await collector.collect_client_logs("org1", "Org One")
        assert parent.api.networks.getNetworkClients.call_count == 2
        parent.api.wireless.getNetworkWirelessSignalQualityHistory.assert_not_called()

    async def test_disabled_event_makes_no_calls_and_records_nothing(self) -> None:
        """With the event excluded there is no enumeration and no pacing state."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(
            exp, enabled=True, endpoint="http://otel:4317", events=[PACKET_LOSS]
        )
        parent = _FakeParent(emitter, wireless_clients={"N_1": [_wl_client("c1")]})
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock(
            return_value=[]
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")

        parent.api.networks.getNetworkClients.assert_not_called()
        assert collector._last_signal_quality_by_network == {}


class TestNoPrometheusSeries:
    """The producer must never create a Prometheus series."""

    async def test_producer_creates_no_series(self) -> None:
        """Producer creates no series."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(exp, enabled=True, endpoint="http://otel:4317")
        parent = _FakeParent(emitter)
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock(
            return_value=[_pl_row("c1", "N_1"), _pl_row("c2", "N_1")]
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        before = _registry_metric_names()
        await collector.collect_client_logs("org1", "Org One")
        after = _registry_metric_names()

        assert after == before
        # And the metric-creation seam was never touched.
        parent._create_gauge.assert_not_called()


class TestFetcherErrorShape:
    """validate_response_format normalizes the SDK exhausted-retry error shape."""

    async def test_error_shaped_response_raises(self) -> None:
        """Error shaped response raises."""
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(exp, enabled=True, endpoint="http://otel:4317")
        parent = _FakeParent(emitter)
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock(
            return_value={"errors": ["Bad request: invalid organization"]}
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        with pytest.raises(DataValidationError):
            await collector._fetch_packet_loss_by_client("org1")

    async def test_error_shaped_response_swallowed_by_collect(self) -> None:
        """Error shaped response swallowed by collect."""
        # The outer @with_error_handling(continue_on_error=True) means a bad
        # response never aborts the collection cycle and emits nothing.
        exp = InMemoryLogRecordExporter()
        emitter = _make_emitter(exp, enabled=True, endpoint="http://otel:4317")
        parent = _FakeParent(emitter)
        parent.api.wireless.getOrganizationWirelessDevicesPacketLossByClient = MagicMock(
            return_value={"errors": ["Bad request: invalid organization"]}
        )
        collector = MRClientLogsCollector(parent)  # type: ignore[arg-type]

        await collector.collect_client_logs("org1", "Org One")  # must not raise
        assert len(exp.get_finished_logs()) == 0


class TestModel:
    """Lenient parsing of the byClient row model."""

    def test_extra_fields_allowed(self) -> None:
        """Extra fields allowed."""
        row = _PacketLossByClientRow.model_validate({
            "client": {"id": "c1", "mac": "aa:bb", "extra": 1},
            "network": {"id": "N_1", "name": "Net"},
            "downstream": {"total": 10, "lost": 1, "lossPercentage": 10.0},
            "upstream": {"total": 5, "lost": 0, "lossPercentage": 0.0},
            "unknownTopLevel": "ignored",
        })
        assert row.client is not None and row.client.id == "c1"
        assert row.downstream is not None and row.downstream.total == 10
