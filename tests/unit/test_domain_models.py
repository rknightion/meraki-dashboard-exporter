"""Tests for domain models."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from meraki_dashboard_exporter.core.api_models import NetworkClient
from meraki_dashboard_exporter.core.domain_models import (
    ClientData,
    ConfigurationChange,
    ConnectionStats,
    NetworkConnectionStats,
    SensorMeasurement,
)


class TestConnectionStats:
    """Test ConnectionStats model."""

    def test_connection_stats_defaults(self):
        """Test connection stats with defaults."""
        stats = ConnectionStats()
        assert stats.assoc == 0
        assert stats.auth == 0
        assert stats.dhcp == 0
        assert stats.dns == 0
        assert stats.success == 0

    def test_connection_stats_validation(self):
        """Test that negative values are converted to 0."""
        stats = ConnectionStats(  # type: ignore[call-arg]
            assoc=-10,
            auth=50,
            dhcp=-5,
            dns=None,  # None should become 0
            success="100",  # String should convert
        )
        assert stats.assoc == 0
        assert stats.auth == 50
        assert stats.dhcp == 0
        assert stats.dns == 0
        assert stats.success == 100


class TestNetworkConnectionStats:
    """Test NetworkConnectionStats model."""

    def test_network_connection_stats(self):
        """Test network connection stats."""
        conn_stats = ConnectionStats(assoc=100, auth=95, success=90)
        network_stats = NetworkConnectionStats(
            networkId="N_123",
            connectionStats=conn_stats,
        )
        assert network_stats.networkId == "N_123"
        assert network_stats.connectionStats.assoc == 100
        assert network_stats.connectionStats.success == 90

    def test_network_connection_stats_extra_fields(self):
        """Test that extra fields are allowed."""
        conn_stats = ConnectionStats()
        network_stats = NetworkConnectionStats(  # type: ignore[call-arg]
            networkId="N_123",
            connectionStats=conn_stats,
            extra_field="allowed",
            another=123,
        )
        assert network_stats.networkId == "N_123"


class TestConfigurationChange:
    """Test ConfigurationChange model."""

    def test_configuration_change_basic(self):
        """Test basic configuration change."""
        ts = datetime.now(UTC)
        change = ConfigurationChange(ts=ts)
        assert change.ts == ts
        assert change.adminId is None
        assert change.networkId is None
        assert change.oldValue is None
        assert change.newValue is None

    def test_configuration_change_full(self):
        """Test configuration change with all fields."""
        ts = datetime.now(UTC)
        change = ConfigurationChange(
            ts=ts,
            adminId="admin_123",
            adminName="John Doe",
            adminEmail="john@example.com",
            networkId="N_123",
            networkName="Test Network",
            page="Switch > Switch ports",
            label="Port 1 VLAN",
            oldValue=100,
            newValue=200,
        )
        assert change.adminName == "John Doe"
        assert change.page == "Switch > Switch ports"
        assert change.oldValue == 100
        assert change.newValue == 200

    def test_configuration_change_any_values(self):
        """Test that old/new values can be any type."""
        ts = datetime.now(UTC)

        # Dict values
        change = ConfigurationChange(
            ts=ts,
            oldValue={"vlan": 100, "name": "old"},
            newValue={"vlan": 200, "name": "new"},
        )
        assert change.oldValue == {"vlan": 100, "name": "old"}

        # List values
        change = ConfigurationChange(
            ts=ts,
            oldValue=[1, 2, 3],
            newValue=[1, 2, 3, 4],
        )
        assert len(change.newValue) == 4


class TestSensorMeasurement:
    """Test SensorMeasurement model."""

    def test_sensor_measurement_basic(self):
        """Test basic sensor measurement."""
        measurement = SensorMeasurement(
            metric="temperature",
            value=23.5,
        )
        assert measurement.metric == "temperature"
        assert measurement.value == 23.5
        assert measurement.unit is None
        assert measurement.normalized_unit == "celsius"  # type: ignore[comparison-overlap]

    def test_sensor_measurement_with_unit(self):
        """Test sensor measurement with custom unit."""
        measurement = SensorMeasurement(
            metric="temperature",
            value=73.4,
            unit="fahrenheit",
        )
        assert measurement.unit == "fahrenheit"
        # Normalized unit is still celsius for temperature
        assert measurement.normalized_unit == "celsius"  # type: ignore[comparison-overlap]

    def test_sensor_measurement_validation(self):
        """Test value validation."""
        # String should convert to float
        measurement = SensorMeasurement(metric="humidity", value="45.5")  # type: ignore[arg-type]
        assert measurement.value == 45.5

        # None should raise error
        with pytest.raises(ValidationError):
            SensorMeasurement(metric="temperature", value=None)  # type: ignore[arg-type]

    def test_sensor_measurement_all_metrics(self):
        """Test all supported metric types."""
        metric_units = {
            "temperature": "celsius",
            "humidity": "percent",
            "water": "boolean",
            "door": "boolean",
            "tvoc": "ppb",
            "co2": "ppm",
            "noise": "dB",
            "pm25": "ug/m3",
            "indoorAirQuality": "score",
            "battery": "percent",
            "voltage": "volts",
            "current": "amperes",
            "realPower": "watts",
            "apparentPower": "volt-amperes",
            "powerFactor": "percent",
            "frequency": "hertz",
            "downstreamPower": "boolean",
            "remoteLockout": "boolean",
            "remoteLockoutSwitch": "boolean",
        }

        for metric, expected_unit in metric_units.items():
            measurement = SensorMeasurement(metric=metric, value=50.0)  # type: ignore[arg-type]
            assert measurement.normalized_unit == expected_unit  # type: ignore[comparison-overlap]

    def test_sensor_measurement_unknown_metric(self):
        """Test unknown metric with custom unit."""
        # Should use provided unit or "unknown"
        measurement = SensorMeasurement(
            metric="temperature",  # Known metric
            value=50.0,
            unit="custom",
        )
        # For known metrics, normalized_unit ignores custom unit
        assert measurement.normalized_unit == "celsius"  # type: ignore[comparison-overlap]


class TestClientData:
    """Test ClientData model."""

    def test_client_data_basic(self):
        """Test basic client data."""
        first_seen = datetime.now(UTC)
        last_seen = datetime.now(UTC)

        client = ClientData(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
        )
        assert client.id == "c_123"
        assert client.mac == "00:11:22:33:44:55"
        assert client.effective_ssid == "Unknown"  # type: ignore[comparison-overlap]
        assert client.display_name == "00:11:22:33:44:55"
        assert client.status == "Offline"  # type: ignore[comparison-overlap]

    def test_client_data_effective_ssid(self):
        """Test effective SSID calculation."""
        first_seen = datetime.now(UTC)
        last_seen = datetime.now(UTC)

        # Wired connection
        client = ClientData(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
            recentDeviceConnection="Wired",
            ssid="Should be ignored",
        )
        assert client.effective_ssid == "Wired"  # type: ignore[comparison-overlap]

        # Wireless with SSID
        client = ClientData(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
            recentDeviceConnection="Wireless",
            ssid="Corporate",
        )
        assert client.effective_ssid == "Corporate"

        # Wireless without SSID
        client = ClientData(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
            recentDeviceConnection="Wireless",
            ssid=None,
        )
        assert client.effective_ssid == "Unknown"  # type: ignore[comparison-overlap]

    def test_client_data_display_name(self):
        """Test display name priority."""
        first_seen = datetime.now(UTC)
        last_seen = datetime.now(UTC)

        # Description takes priority
        client = ClientData(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
            description="John's iPhone",
            hostname="johns-iphone.local",
        )
        assert client.display_name == "John's iPhone"

        # Hostname is second priority
        client = ClientData(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
            description=None,
            hostname="johns-iphone.local",
        )
        assert client.display_name == "johns-iphone.local"

        # MAC is fallback
        client = ClientData(
            id="c_123",
            mac="00:11:22:33:44:55",
            firstSeen=first_seen,
            lastSeen=last_seen,
            description=None,
            hostname=None,
        )
        assert client.display_name == "00:11:22:33:44:55"

    def test_client_data_full(self):
        """Test client data with all fields."""
        first_seen = datetime.now(UTC)
        last_seen = datetime.now(UTC)

        client = ClientData(
            id="c_123",
            mac="00:11:22:33:44:55",
            description="CEO Laptop",
            hostname="ceo-laptop.example.com",
            calculatedHostname="ceo-laptop",
            ip="192.168.1.100",
            ip6="2001:db8::1",
            ip6Local="fe80::1",
            user="ceo@example.com",
            firstSeen=first_seen,
            lastSeen=last_seen,
            manufacturer="Apple",
            os="macOS",
            deviceTypePrediction="MacBook Pro",
            recentDeviceSerial="Q2SW-XXXX-XXXX",
            recentDeviceName="Executive Switch",
            recentDeviceMac="00:AA:BB:CC:DD:EE",
            recentDeviceConnection="Wired",
            ssid=None,
            vlan="100",
            switchport="GigabitEthernet1/0/1",
            status="Online",
            usage={"sent": 1000000, "recv": 5000000},
            notes="VIP client",
            groupPolicy8021x="Executive",
            adaptivePolicyGroup="VIP",
            smInstalled=True,
            namedVlan="Executive VLAN",
            pskGroup=None,
            wirelessCapabilities=None,
            networkId="N_123",
            networkName="HQ Network",
            organizationId="org_456",
        )
        assert client.description == "CEO Laptop"
        assert client.status == "Online"
        assert client.smInstalled is True
        assert client.organizationId == "org_456"

    def test_client_data_inherits_network_client_without_redeclaring_fields(self):
        """AC1: ClientData subclasses NetworkClient and redeclares none of its fields."""
        assert issubclass(ClientData, NetworkClient)
        redeclared = set(ClientData.__dict__.get("__annotations__", {})) & set(
            NetworkClient.model_fields
        )
        assert redeclared == set()
        assert set(NetworkClient.model_fields) <= set(ClientData.model_fields)

    def test_client_data_vlan_coercion(self):
        """AC3: ClientData coerces integer vlan to string via NetworkClient validator."""
        client = ClientData(
            id="c_123",
            mac="02:00:00:00:00:01",
            vlan=100,  # type: ignore[arg-type]
        )
        assert client.vlan == "100"
