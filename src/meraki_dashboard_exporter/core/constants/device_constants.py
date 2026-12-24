"""Device-related constants for the Meraki Dashboard Exporter."""

from __future__ import annotations

from enum import StrEnum


class DeviceType(StrEnum):
    """Meraki device types."""

    MS = "MS"  # Switches
    MR = "MR"  # Wireless APs
    MV = "MV"  # Cameras
    MT = "MT"  # Sensors
    MX = "MX"  # Security appliances
    MG = "MG"  # Cellular gateways


class DeviceStatus(StrEnum):
    """Device status values."""

    ONLINE = "online"
    OFFLINE = "offline"
    ALERTING = "alerting"
    DORMANT = "dormant"


class ProductType(StrEnum):
    """Meraki product types as used in API responses."""

    SWITCH = "switch"
    WIRELESS = "wireless"
    CAMERA = "camera"
    SENSOR = "sensor"
    APPLIANCE = "appliance"
    CELLULAR_GATEWAY = "cellularGateway"
