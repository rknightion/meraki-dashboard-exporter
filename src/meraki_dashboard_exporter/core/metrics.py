"""Standardized metric creation and management.

This module provides factories and utilities for consistent metric creation
across all collectors, enforcing naming conventions and type safety.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

from .constants import semconv

if TYPE_CHECKING:
    pass


class LabelName(StrEnum):
    """Standard label names used across all metrics."""

    # Organization labels
    ORG_ID = semconv.LABEL_ORG_ID
    ORG_NAME = semconv.LABEL_ORG_NAME

    # Network labels
    NETWORK_ID = semconv.LABEL_NETWORK_ID
    NETWORK_NAME = semconv.LABEL_NETWORK_NAME
    TAG = semconv.LABEL_TAG

    # Device labels
    SERIAL = semconv.LABEL_SERIAL
    NAME = semconv.LABEL_NAME  # Device name
    MODEL = semconv.LABEL_MODEL
    DEVICE_TYPE = semconv.LABEL_DEVICE_TYPE

    # Port/Interface labels
    PORT_ID = semconv.LABEL_PORT_ID
    PORT_NAME = semconv.LABEL_PORT_NAME

    # Status/State labels
    STATUS = semconv.LABEL_STATUS
    STATE = semconv.LABEL_STATE
    STATUS_CODE = semconv.LABEL_STATUS_CODE  # HTTP status code
    RESULT = semconv.LABEL_RESULT  # outcome of an operation (e.g. applied/unknown_serial, #614)

    # Direction labels
    DIRECTION = semconv.LABEL_DIRECTION  # rx/tx, upstream/downstream

    # Metric type labels
    STAT = semconv.LABEL_STAT  # min/max/avg
    STAT_TYPE = semconv.LABEL_STAT_TYPE

    # Alert/Error labels
    SEVERITY = semconv.LABEL_SEVERITY
    ALERT_TYPE = semconv.LABEL_ALERT_TYPE
    CATEGORY = semconv.LABEL_CATEGORY
    CATEGORY_TYPE = semconv.LABEL_CATEGORY_TYPE
    ERROR_TYPE = semconv.LABEL_ERROR_TYPE
    WARNING_TYPE = semconv.LABEL_WARNING_TYPE

    # License labels
    LICENSE_TYPE = semconv.LABEL_LICENSE_TYPE

    # Interface labels
    INTERFACE = semconv.LABEL_INTERFACE

    # Wireless specific
    SSID = semconv.LABEL_SSID
    BAND = semconv.LABEL_BAND
    RADIO = "radio"
    TYPE = semconv.LABEL_TYPE  # Generic type label
    # Wireless connection failure step (assoc/auth/dhcp/dns)
    FAILURE_STEP = semconv.LABEL_FAILURE_STEP

    # Sensor specific
    METRIC = semconv.LABEL_METRIC
    SENSOR_SERIAL = semconv.LABEL_SENSOR_SERIAL
    SENSOR_TYPE = "sensor_type"

    # Additional labels found in codebase
    MODE = semconv.LABEL_MODE  # Wireless mode
    DUPLEX = semconv.LABEL_DUPLEX  # Port duplex status
    STANDARD = semconv.LABEL_STANDARD  # Port standard
    RADIO_INDEX = semconv.LABEL_RADIO_INDEX  # Radio index for MR devices
    PRODUCT_TYPE = semconv.LABEL_PRODUCT_TYPE  # Product type from device availability API
    UTILIZATION_TYPE = semconv.LABEL_UTILIZATION_TYPE  # Type of utilization (total/wifi/non_wifi)

    # Client specific labels
    CLIENT_ID = semconv.LABEL_CLIENT_ID
    MAC = semconv.LABEL_MAC
    DESCRIPTION = semconv.LABEL_DESCRIPTION
    HOSTNAME = semconv.LABEL_HOSTNAME
    MANUFACTURER = semconv.LABEL_MANUFACTURER
    OS = "os"
    IP = semconv.LABEL_IP
    IP6 = semconv.LABEL_IP6  # Global IPv6 address (not the link-local ip6Local)
    VLAN = semconv.LABEL_VLAN
    FIRST_SEEN = "first_seen"
    LAST_SEEN = "last_seen"

    # Switch port specific
    MEDIA = semconv.LABEL_MEDIA  # rj45, sfp
    LINK_SPEED = semconv.LABEL_LINK_SPEED  # 10, 100, 1000, etc in Mbps

    # Collector infrastructure labels
    COLLECTOR = semconv.LABEL_IO_M7KNI_EXPORTER_COLLECTOR_NAME  # Shared by every exporter
    OTEL_COMPONENT_NAME = semconv.LABEL_OTEL_COMPONENT_NAME  # OTLP exporter instance
    OTEL_COMPONENT_TYPE = semconv.LABEL_OTEL_COMPONENT_TYPE  # OTLP exporter kind
    # Adaptive-scheduler endpoint group (#617); bounded, ~40 static values
    GROUP = semconv.LABEL_GROUP
    OPERATION = semconv.LABEL_OPERATION  # Meraki SDK operation ID
    PROFILE = semconv.LABEL_PROFILE  # Active collection profile (#701)
    PHASE = semconv.LABEL_PHASE  # Bounded task lifecycle phase (#710)

    # API client labels (Phase 2.1)
    ENDPOINT = semconv.LABEL_ENDPOINT  # API endpoint name
    METHOD = semconv.LABEL_METHOD  # HTTP method (GET, POST, etc)
    RETRY_REASON = semconv.LABEL_RETRY_REASON  # Reason for retry (rate_limit, timeout, etc)

    # Webhook labels (Phase 4.2)
    VALIDATION_ERROR = semconv.LABEL_VALIDATION_ERROR  # Webhook validation error reason

    # VPN labels
    PEER_NETWORK_ID = semconv.LABEL_PEER_NETWORK_ID
    PEER_TYPE = semconv.LABEL_PEER_TYPE

    # Switch stack labels
    STACK_ID = semconv.LABEL_STACK_ID
    ROLE = semconv.LABEL_ROLE

    # Firewall labels
    RULE_TYPE = semconv.LABEL_RULE_TYPE
    EVENT_TYPE = semconv.LABEL_EVENT_TYPE
    DEFAULT_POLICY = "default_policy"
    BLOCKED = semconv.LABEL_BLOCKED  # Security event blocked by IPS: true/false/unknown
    PRIORITY = semconv.LABEL_PRIORITY  # Security event (IDS rule) priority

    # MG cellular gateway labels
    PROVIDER = semconv.LABEL_PROVIDER  # Cellular carrier/provider name
    ROAMING_STATUS = semconv.LABEL_ROAMING_STATUS  # home/roaming/unknown
    CONNECTION_TYPE = semconv.LABEL_CONNECTION_TYPE  # Radio access type (LTE/5G/etc)
    SIGNAL_TYPE = semconv.LABEL_SIGNAL_TYPE  # Cellular signal type
    APN = semconv.LABEL_APN  # Access point name

    # MV camera labels
    ZONE_ID = semconv.LABEL_ZONE_ID  # Camera analytics zone ID
    ZONE_NAME = semconv.LABEL_ZONE_NAME  # Camera analytics zone label/name
    QUALITY = semconv.LABEL_QUALITY  # Camera video quality (Standard/Enhanced/High)
    RESOLUTION = semconv.LABEL_RESOLUTION  # Camera video resolution
    PROFILE_ID = semconv.LABEL_PROFILE_ID  # Camera quality-and-retention profile ID

    # Power supply / power module labels
    SLOT = semconv.LABEL_SLOT  # PSU/power-module slot number
    PSU_SERIAL = semconv.LABEL_PSU_SERIAL  # Power supply's own serial (distinct from device serial)
    # Power supply's own model/SKU (distinct from parent device model)
    PSU_MODEL = semconv.LABEL_PSU_MODEL

    # Wireless latency labels
    TRAFFIC_CLASS = semconv.LABEL_TRAFFIC_CLASS  # background/best_effort/video/voice traffic class

    # Admin / security-posture labels
    # Admin auth method (Email/Cisco SecureX Sign-On)
    AUTHENTICATION_METHOD = semconv.LABEL_AUTHENTICATION_METHOD
    # Admin account status (ok/locked/pending/unverified)
    ACCOUNT_STATUS = semconv.LABEL_ACCOUNT_STATUS

    # Sensor-gateway connectivity labels
    GATEWAY_SERIAL = semconv.LABEL_GATEWAY_SERIAL  # MT sensor's paired gateway serial

    # Exporter build-info labels
    VERSION = semconv.LABEL_VERSION  # Exporter build version (get_version())
    COMMIT = semconv.LABEL_COMMIT  # Git commit SHA the build was produced from (get_commit())

    # Phase 4 (#618)
    RULESET = semconv.LABEL_RULESET
    SUBNET = semconv.LABEL_SUBNET
    NAT_TYPE = semconv.LABEL_NAT_TYPE
    RF_PROFILE_ID = semconv.LABEL_RF_PROFILE_ID
    RF_PROFILE_NAME = semconv.LABEL_RF_PROFILE_NAME
    IS_DEFAULT = semconv.LABEL_IS_DEFAULT
    IS_ALLOWED = semconv.LABEL_IS_ALLOWED
    LAG_ID = semconv.LABEL_LAG_ID
    FIRMWARE = semconv.LABEL_FIRMWARE
    PRESS_TYPE = semconv.LABEL_PRESS_TYPE
    CELL_ID = semconv.LABEL_CELL_ID
    TAC = semconv.LABEL_TAC
    RELATED_SERIAL = semconv.LABEL_RELATED_SERIAL
    THREAT_TYPE = semconv.LABEL_THREAT_TYPE

    # Phase 4B (#618)
    # Catalyst AP's wireless controller cloud ID (#326)
    CONTROLLER_SERIAL = semconv.LABEL_CONTROLLER_SERIAL
    COUNTRY_CODE = semconv.LABEL_COUNTRY_CODE  # ISO-2 country code of a Catalyst AP (#326)
    EID = semconv.LABEL_EID  # Cellular gateway eSIM EID (#327; bounded by physical MG fleet)
    # Meraki Insight monitored-application ID (#613; <=30, capped)
    APPLICATION_ID = semconv.LABEL_APPLICATION_ID

    # Phase 4C (#622) — OTel data-log self-observability
    EVENT = semconv.LABEL_EVENT  # Built-in data-log event name (bounded by DataLogEvent enum)

    # Early Access opt-ins (#278, #279); bounded — a handful of opt-ins per org
    FEATURE = semconv.LABEL_FEATURE  # Early Access opt-in shortName (e.g. has_beta_api)
    OPT_IN_ID = semconv.LABEL_OPT_IN_ID  # Early Access opt-in id


def create_labels(**kwargs: str | None) -> dict[str, str]:
    """Create a label dictionary with validation.

    This function ensures that all label keys are valid LabelName enum values.
    A ``None`` value is coalesced to an empty string (``""``) rather than
    dropped, so the label is always present in the returned set — dropping a
    key would later make ``Gauge.labels()`` raise ``ValueError`` for a missing
    labelname and silently lose the metric series (F-019).

    Parameters
    ----------
    **kwargs : str | None
        Label key-value pairs. Keys must match LabelName enum values.

    Returns
    -------
    dict[str, str]
        Validated label dictionary; ``None`` values become ``""``.

    Raises
    ------
    ValueError
        If any key is not a valid LabelName enum value.

    Examples
    --------
    >>> create_labels(org_id="123", org_name="Test Org", network_id=None)
    {"org_id": "123", "org_name": "Test Org", "network_id": ""}

    """
    valid_keys = {label.value for label in LabelName}
    result = {}

    for key, value in kwargs.items():
        if key not in valid_keys:
            raise ValueError(
                f"Invalid label key: '{key}'. Must be one of: {', '.join(sorted(valid_keys))}"
            )
        # Coalesce None to an empty string rather than dropping the key (F-019).
        # Dropping a None-valued label leaves a hole in the labelname set, which
        # later makes Gauge.labels() raise ValueError (missing labelname) — a
        # bare except then swallows it, silently losing the whole metric series.
        result[key] = "" if value is None else str(value)

    return result
