"""Unit tests for the :mod:`client_store` service."""

# ruff: noqa: S101

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from typing import Any

import pytest
from structlog.testing import capture_logs

from meraki_dashboard_exporter.core.api_models import NetworkClient
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.services.client_store import ClientStore


@pytest.fixture
def store(monkeypatch):
    """Create a :class:`ClientStore` instance for testing."""

    monkeypatch.setenv("MERAKI_EXPORTER_MERAKI__API_KEY", "a" * 40)
    settings = Settings()
    return ClientStore(settings)


def _make_client(client_id: str, ip: str, status: str = "Online") -> NetworkClient:
    """Create a minimal :class:`NetworkClient` model."""
    now = datetime.now(UTC)
    return NetworkClient(
        id=client_id,
        mac="aa:bb:cc:dd:ee:" + client_id[-2:],
        ip=ip,
        firstSeen=now,
        lastSeen=now,
        status=status,
    )


def _stored(store: ClientStore, network_id: str, client_id: str):
    """Return one stored client through the per-network read, or None."""
    return next((c for c in store.get_network_clients(network_id) if c.id == client_id), None)


def _stored_count(store: ClientStore) -> int:
    """Count stored clients across every network."""
    return store.get_statistics()["total_clients"]


def test_update_and_retrieve_client(store):
    """Verify clients can be added, updated and retrieved."""

    c1 = _make_client("c1", "10.0.0.1")
    store.update_clients(
        "N1", [c1], network_name="Net1", org_id="O1", hostnames={"10.0.0.1": "host1"}
    )

    retrieved = _stored(store, "N1", "c1")
    assert retrieved is not None
    assert retrieved.hostname == "host1"
    assert store.get_network_clients("N1") == [retrieved]
    assert store.get_network_names() == {"N1": "Net1"}
    assert store.is_network_stale("N1") is False

    # update existing client
    updated = _make_client("c1", "10.0.0.2", status="Offline")
    store.update_clients("N1", [updated])
    retrieved2 = _stored(store, "N1", "c1")
    assert retrieved2.ip == "10.0.0.2"
    assert retrieved2.status == "Offline"


def test_is_network_stale_and_cleanup(store):
    """Ensure stale networks are detected and removed."""

    c1 = _make_client("c1", "10.0.0.1")
    store.update_clients("N1", [c1])
    # Force last update to be old
    store._last_update["N1"] = time.time() - store.cache_ttl - 1
    assert store.is_network_stale("N1") is True
    removed = store.cleanup_stale_networks()
    assert removed == 1
    assert store.get_network_clients("N1") == []


def test_update_clients_per_network_log_is_debug(store, force_debug_log_capture):
    """F-171: the per-network "Updated client data" line must be debug-level.

    At ~100 networks this fired once per network per cycle at INFO, flooding
    logs (~2,400 lines/hour). It is demoted to debug.
    """
    c1 = _make_client("c1", "10.0.0.1")

    with capture_logs() as caps:
        store.update_clients("N1", [c1], network_name="Net1", org_id="O1")

    updated_events = [e for e in caps if e.get("event") == "Updated client data"]
    assert updated_events, "expected an 'Updated client data' log event"
    assert all(e["log_level"] == "debug" for e in updated_events), (
        f"'Updated client data' must be debug-level, got: {updated_events}"
    )


def test_global_cap_blocks_new_clients_but_updates_existing(store):
    """#533: a global cap on stored clients blocks NEW clients once reached.

    Updates to already-stored clients must still proceed even when the global
    cap is reached, and a warning must be logged when new clients are skipped.
    """

    store.settings.clients.max_clients_total = 2
    store.max_clients_total = 2

    c1 = _make_client("c1", "10.0.0.1")
    c2 = _make_client("c2", "10.0.0.2")
    store.update_clients("N_A", [c1, c2], network_name="NetA", org_id="O1")

    assert _stored(store, "N_A", "c1") is not None
    assert _stored(store, "N_A", "c2") is not None
    assert _stored_count(store) == 2

    c3 = _make_client("c3", "10.0.1.1")
    c4 = _make_client("c4", "10.0.1.2")
    with capture_logs() as caps:
        store.update_clients("N_B", [c3, c4], network_name="NetB", org_id="O1")

    assert _stored(store, "N_B", "c3") is None
    assert _stored(store, "N_B", "c4") is None
    assert _stored_count(store) == 2

    cap_events = [e for e in caps if "cap" in e.get("event", "").lower()]
    assert cap_events, f"expected a global-cap warning event, got: {caps}"
    assert any(e["log_level"] == "warning" for e in cap_events)

    updated_c1 = _make_client("c1", "10.0.0.1", status="Offline")
    store.update_clients("N_A", [updated_c1])
    retrieved = _stored(store, "N_A", "c1")
    assert retrieved.status == "Offline"


def test_complete_snapshot_reclaims_departed_clients_before_global_cap(store):
    """A complete replacement snapshot frees departed IDs before admitting new ones."""

    store.settings.clients.max_clients_total = 2
    store.max_clients_total = 2

    c1 = _make_client("c1", "10.0.0.1")
    c2 = _make_client("c2", "10.0.0.2")
    store.update_clients("N1", [c1, c2], complete_snapshot=True)

    c3 = _make_client("c3", "10.0.0.3")
    store.update_clients("N1", [c2, c3], complete_snapshot=True)

    assert {client.id for client in store.get_network_clients("N1")} == {"c2", "c3"}


def test_incomplete_snapshot_retains_departed_clients(store):
    """A failed or capped partial result must not erase retained membership."""

    c1 = _make_client("c1", "10.0.0.1")
    c2 = _make_client("c2", "10.0.0.2")
    store.update_clients("N1", [c1, c2], complete_snapshot=True)

    store.update_clients("N1", [c2], complete_snapshot=False)

    assert {client.id for client in store.get_network_clients("N1")} == {"c1", "c2"}


def test_existing_client_refreshes_api_owned_identity_and_display_fields(store):
    """Existing records refresh API data while retaining a prior DNS-derived hostname."""

    original = _make_client("c1", "10.0.0.1").model_copy(
        update={
            "description": "Old description",
            "manufacturer": "Old manufacturer",
            "os": "Old OS",
        }
    )
    store.update_clients(
        "N1",
        [original],
        network_name="Old network",
        org_id="old-org",
        hostnames={"10.0.0.1": "old-host.example"},
        complete_snapshot=True,
    )

    refreshed = _make_client("c1", "10.0.0.2").model_copy(
        update={
            "mac": "ff:ee:dd:cc:bb:aa",
            "description": "New description",
            "manufacturer": "New manufacturer",
            "os": "New OS",
        }
    )
    store.update_clients(
        "N1",
        [refreshed],
        network_name="Renamed network",
        org_id="new-org",
        hostnames={},
        complete_snapshot=True,
    )

    client = _stored(store, "N1", "c1")
    assert client is not None
    assert client.mac == "ff:ee:dd:cc:bb:aa"
    assert client.description == "New description"
    assert client.manufacturer == "New manufacturer"
    assert client.os == "New OS"
    assert client.networkName == "Renamed network"
    assert client.organizationId == "new-org"
    assert client.hostname == "old-host.example"
    assert client.calculatedHostname == "New description"
    assert store.get_network_names() == {"N1": "Renamed network"}


def test_get_statistics(store):
    """Check that statistics reporting aggregates correctly."""

    c1 = _make_client("c1", "10.0.0.1")
    c2 = _make_client("c2", "10.0.0.2", status="Offline")
    store.update_clients("N1", [c1, c2])
    stats = store.get_statistics()
    assert stats["total_networks"] == 1
    assert stats["total_clients"] == 2
    assert stats["online_clients"] == 1
    assert stats["offline_clients"] == 1


def test_get_page_snapshot_bounds_copied_clients_and_preserves_insertion_order(store):
    """A page snapshot walks the cache without materializing every client."""

    clients = [_make_client(f"c{number}", f"10.0.0.{number}") for number in range(1, 6)]
    store.update_clients("N1", clients, network_name="Net1")

    snapshot = store.get_page_snapshot(page=2, page_size=2)

    assert [client.id for client in snapshot.clients] == ["c3", "c4"]
    assert len(snapshot.clients) == 2
    assert snapshot.total_clients == 5
    assert snapshot.online_clients == 5
    assert snapshot.network_count == 1
    assert snapshot.page == 2
    assert snapshot.total_pages == 3


def test_page_snapshot_is_stable_without_blocking_concurrent_store_mutation(store):
    """A page walk uses published state while a concurrent update can complete."""

    store.update_clients("N1", [_make_client("c1", "10.0.0.1")])
    snapshot_entered = Event()
    release_snapshot = Event()
    mutation_finished = Event()

    class BlockingValuesDict(dict):
        def values(self):
            snapshot_entered.set()
            assert release_snapshot.wait(timeout=1.0)
            return super().values()

    store._clients["N1"] = BlockingValuesDict(store._clients["N1"])

    def update_store() -> None:
        store.update_clients("N1", [_make_client("c2", "10.0.0.2")])
        mutation_finished.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        snapshot_future = executor.submit(store.get_page_snapshot, page=1, page_size=10)
        assert snapshot_entered.wait(timeout=1.0)
        update_future = executor.submit(update_store)
        try:
            assert mutation_finished.wait(timeout=0.05)
        finally:
            release_snapshot.set()

        snapshot = snapshot_future.result(timeout=1.0)
        update_future.result(timeout=1.0)

    assert snapshot.total_clients == 1
    assert [client.id for client in snapshot.clients] == ["c1"]
    assert [client.id for client in store.get_network_clients("N1")] == ["c1", "c2"]


def test_client_store_retains_all_network_client_fields_on_insert_and_update(store):
    """AC2: ClientStore preserves every NetworkClient field on insert and update."""
    insert_values: dict[str, Any] = {
        "id": "c1",
        "mac": "02:00:00:00:00:01",
        "description": "Client One",
        "ip": "192.0.2.10",
        "ip6": "2001:db8::10",
        "ip6Local": "fe80::10",
        "user": "alice@example.com",
        "firstSeen": datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
        "lastSeen": datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
        "manufacturer": "VendorA",
        "os": "Linux",
        "deviceTypePrediction": "Workstation",
        "recentDeviceSerial": "Q2XX-0000-0001",
        "recentDeviceName": "AP-1",
        "recentDeviceMac": "02:00:00:00:01:01",
        "recentDeviceConnection": "Wireless",
        "ssid": "Corp-WiFi",
        "vlan": "100",
        "switchport": "1",
        "usage": {"sent": 12.5, "recv": 34.5},
        "status": "Online",
        "notes": "Initial note",
        "groupPolicy8021x": "PolicyA",
        "adaptivePolicyGroup": "GroupA",
        "smInstalled": True,
        "namedVlan": "Staff",
        "pskGroup": "PSK-A",
        "wirelessCapabilities": "802.11be",
        "is11beCapable": True,
        "mcgSerial": "Q2MG-0000-0001",
        "mcgNodeName": "MCG-Node-1",
        "mcgNodeMac": "02:00:00:00:02:01",
        "mcgNetworkId": "N_mcg_1",
    }
    assert set(insert_values) == set(NetworkClient.model_fields)

    store.update_clients("N1", [NetworkClient(**insert_values)], network_name="Net1", org_id="O1")
    inserted = _stored(store, "N1", "c1")
    assert inserted is not None
    actual_insert = {
        field: getattr(inserted, field)
        for field in type(inserted).model_fields
        if field in insert_values
    }
    assert actual_insert == insert_values

    update_values: dict[str, Any] = {
        "id": "c1",
        "mac": "02:00:00:00:00:02",
        "description": "Client One Updated",
        "ip": "192.0.2.20",
        "ip6": "2001:db8::20",
        "ip6Local": "fe80::20",
        "user": "bob@example.com",
        "firstSeen": datetime(2026, 1, 2, 10, 0, tzinfo=UTC),
        "lastSeen": datetime(2026, 1, 2, 11, 0, tzinfo=UTC),
        "manufacturer": "VendorB",
        "os": "macOS",
        "deviceTypePrediction": "Laptop",
        "recentDeviceSerial": "Q2XX-0000-0002",
        "recentDeviceName": "Switch-1",
        "recentDeviceMac": "02:00:00:00:01:02",
        "recentDeviceConnection": "Wired",
        "ssid": "Guest-WiFi",
        "vlan": "200",
        "switchport": "2",
        "usage": {"sent": 55.0, "recv": 77.5},
        "status": "Offline",
        "notes": "Updated note",
        "groupPolicy8021x": "PolicyB",
        "adaptivePolicyGroup": "GroupB",
        "smInstalled": False,
        "namedVlan": "Guest",
        "pskGroup": "PSK-B",
        "wirelessCapabilities": "802.11ax",
        "is11beCapable": False,
        "mcgSerial": "Q2MG-0000-0002",
        "mcgNodeName": "MCG-Node-2",
        "mcgNodeMac": "02:00:00:00:02:02",
        "mcgNetworkId": "N_mcg_2",
    }
    assert set(update_values) == set(NetworkClient.model_fields)

    store.update_clients("N1", [NetworkClient(**update_values)], network_name="Net1", org_id="O1")
    updated = _stored(store, "N1", "c1")
    assert updated is not None
    actual_update = {
        field: getattr(updated, field)
        for field in type(updated).model_fields
        if field in update_values
    }
    assert actual_update == update_values
