"""Typed models for Meraki API responses.

This module provides the Pydantic model for the network clients response.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator


class NetworkClient(BaseModel):
    """Network client model for client-level metrics."""

    __meraki_op__ = "getNetworkClients"

    id: str
    mac: str
    description: str | None = None
    ip: str | None = None
    ip6: str | None = None
    ip6Local: str | None = None
    user: str | None = None
    firstSeen: datetime | None = None
    lastSeen: datetime | None = None
    manufacturer: str | None = None
    os: str | None = None
    deviceTypePrediction: str | None = None
    recentDeviceSerial: str | None = None
    recentDeviceName: str | None = None
    recentDeviceMac: str | None = None
    recentDeviceConnection: Literal["Wired", "Wireless"] | str | None = None
    ssid: str | None = None
    vlan: str | None = None  # Can be string or None in API
    switchport: str | None = None
    # Live API returns FLOAT kilobyte values (e.g. {"sent": 225.6, "recv": 852.5});
    # typing this as int made model_validate raise on fractional usage and drop the
    # whole network's client collection for that cycle. Floats accept ints too.
    usage: dict[str, float | None] | None = None
    status: Literal["Online", "Offline"] | str | None = "Offline"
    notes: str | None = None
    groupPolicy8021x: str | None = None
    adaptivePolicyGroup: str | None = None
    smInstalled: bool | None = False
    namedVlan: str | None = None
    pskGroup: str | None = None
    wirelessCapabilities: str | None = None
    is11beCapable: bool | None = None
    mcgSerial: str | None = None
    mcgNodeName: str | None = None
    mcgNodeMac: str | None = None
    mcgNetworkId: str | None = None

    @field_validator("vlan", mode="before")
    @classmethod
    def validate_vlan(cls, v: Any) -> str | None:
        """Convert vlan to string if needed."""
        if v is None:
            return None
        return str(v)

    model_config = ConfigDict(extra="allow")
