"""Tests for API models."""

from __future__ import annotations

from datetime import UTC, datetime

from meraki_dashboard_exporter.core.api_models import (
    NetworkClient,
)


class TestNetworkClient:
    """Test NetworkClient model."""

    def test_network_client_basic(self):
        """Test basic network client."""
        first_seen = datetime.now(UTC)
        last_seen = datetime.now(UTC)

        client = NetworkClient(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
        )
        assert client.id == "c_123"
        assert client.mac == "00:11:22:33:44:55"
        assert client.status == "Offline"
        assert client.smInstalled is False
        assert client.vlan is None

    def test_network_client_vlan_conversion(self):
        """Test VLAN conversion to string."""
        first_seen = datetime.now(UTC)
        last_seen = datetime.now(UTC)

        # Integer VLAN converts to string
        client = NetworkClient(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
            vlan=100,  # type: ignore[arg-type]
        )
        assert client.vlan == "100"

        # String VLAN stays string
        client = NetworkClient(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
            vlan="200",
        )
        assert client.vlan == "200"

        # None stays None
        client = NetworkClient(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
            vlan=None,
        )
        assert client.vlan is None

    def test_network_client_fractional_usage(self):
        """Regression (F-112): live API returns float KB usage; must not raise.

        The Meraki API returns ``usage.sent``/``usage.recv`` as floats (e.g.
        ``225.6``). Typing ``usage`` as ``dict[str, int]`` made
        ``model_validate`` raise ``ValidationError`` on a fractional value,
        which - under ``@with_error_handling(continue_on_error=True)`` - dropped
        the whole network's client collection for that cycle.
        """
        now = datetime.now(UTC)

        client = NetworkClient(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=now,
            lastSeen=now,
            usage={"sent": 225.6, "recv": 852.5, "total": 1078.1},
        )
        assert client.usage == {"sent": 225.6, "recv": 852.5, "total": 1078.1}

        # Integer usage still round-trips (floats accept ints).
        client_int = NetworkClient(
            id="c_124",
            mac="00:11:22:33:44:66",
            firstSeen=now,
            lastSeen=now,
            usage={"sent": 1000, "recv": 2000},
        )
        assert client_int.usage == {"sent": 1000, "recv": 2000}

    def test_network_client_full(self):
        """Test network client with all fields."""
        first_seen = datetime.now(UTC)
        last_seen = datetime.now(UTC)

        client = NetworkClient(
            id="c_123",
            mac="00:11:22:33:44:55",
            description="Test Client",
            ip="192.168.1.100",
            ip6="2001:db8::1",
            ip6Local="fe80::1",
            user="test@example.com",
            firstSeen=first_seen,
            lastSeen=last_seen,
            manufacturer="Apple",
            os="macOS",
            deviceTypePrediction="MacBook",
            recentDeviceSerial="Q2XX-XXXX-XXXX",
            recentDeviceName="Office Switch",
            recentDeviceMac="00:AA:BB:CC:DD:EE",
            recentDeviceConnection="Wired",
            ssid=None,
            vlan="100",
            switchport="GigabitEthernet1/0/1",
            usage={"sent": 1000, "recv": 2000},
            status="Online",
            notes="Test notes",
            groupPolicy8021x="Employee",
            adaptivePolicyGroup="Standard",
            smInstalled=True,
            namedVlan="Corporate",
            pskGroup="Guest",
            wirelessCapabilities="802.11ax",
            is11beCapable=True,
            mcgSerial="Q2MG-XXXX-XXXX",
            mcgNodeName="Node1",
            mcgNodeMac="00:11:22:33:44:66",
            mcgNetworkId="N_456",
        )
        assert client.recentDeviceConnection == "Wired"
        assert client.is11beCapable is True
        assert client.mcgSerial == "Q2MG-XXXX-XXXX"
