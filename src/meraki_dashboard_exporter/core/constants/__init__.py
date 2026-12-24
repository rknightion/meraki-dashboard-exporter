"""Domain-specific constants for the Meraki Dashboard Exporter.

This module provides organized constants split by domain for better maintainability
and LLM understanding. Constants are grouped into logical modules:

- device_constants: Device types, states, product types
- metrics_constants: Metric name enums organized by device type
- api_constants: API usage units and license states
- sensor_constants: Sensor-specific metric types and fields
- config_constants: Configuration dataclasses and defaults
"""

from __future__ import annotations

# Export all constants from domain-specific modules
from .api_constants import LicenseState
from .config_constants import (
    MERAKI_API_BASE_URL,
    MERAKI_API_BASE_URL_CANADA,
    MERAKI_API_BASE_URL_CHINA,
    MERAKI_API_BASE_URL_INDIA,
    MERAKI_API_BASE_URL_US_FED,
)
from .device_constants import (
    DeviceStatus,
    DeviceType,
    ProductType,
)
from .metrics_constants import (
    AlertMetricName,
    ClientMetricName,
    ConfigMetricName,
    DeviceMetricName,
    InsightMetricName,
    MGMetricName,
    MRMetricName,
    MSMetricName,
    MTMetricName,
    MVMetricName,
    MXMetricName,
    NetworkHealthMetricName,
    NetworkMetricName,
    OrgMetricName,
)
from .sensor_constants import (
    SensorDataField,
    SensorMetricType,
)

__all__ = [
    # Device constants
    "DeviceType",
    "DeviceStatus",
    "ProductType",
    # Metric constants (domain-specific)
    "OrgMetricName",
    "NetworkMetricName",
    "DeviceMetricName",
    "MSMetricName",
    "MRMetricName",
    "MGMetricName",
    "MVMetricName",
    "MXMetricName",
    "MTMetricName",
    "AlertMetricName",
    "ConfigMetricName",
    "NetworkHealthMetricName",
    "ClientMetricName",
    "InsightMetricName",
    # API constants
    "LicenseState",
    # Sensor constants
    "SensorMetricType",
    "SensorDataField",
    # Config constants
    "MERAKI_API_BASE_URL",
    "MERAKI_API_BASE_URL_CANADA",
    "MERAKI_API_BASE_URL_CHINA",
    "MERAKI_API_BASE_URL_INDIA",
    "MERAKI_API_BASE_URL_US_FED",
]
