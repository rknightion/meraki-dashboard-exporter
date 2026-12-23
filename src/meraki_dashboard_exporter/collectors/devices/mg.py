"""MG cellular gateway collector."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from ...core.api_facade import facade_for
from ...core.constants import MGMetricName
from ...core.domain_models import CellularGatewayUplinkStatus
from ...core.error_handling import ErrorCategory, validate_response_format, with_error_handling
from ...core.label_helpers import create_device_labels
from ...core.logging import get_logger
from ...core.logging_decorators import log_api_call
from ...core.metrics import LabelName, create_labels
from ...core.scheduler import EndpointGroupName
from .base import BaseDeviceCollector

if TYPE_CHECKING:
    from prometheus_client import Gauge

    from ..device import DeviceCollector

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# #304 — Cellular band config + serving cell (Phase 4, spec-only)
#
# ⚠ No MG hardware is available to confirm the live response of either endpoint
# below, and the OpenAPI spec is known to be wrong for some Meraki endpoints
# (see evidence/live-api-verification.md). The documented shape is read first,
# then the shapes accepted before it was read. Nested values stay untyped and
# are checked where they are used, so an unexpected value costs only its own
# field and never the response. Verify against a live response before
# tightening either model.
# ---------------------------------------------------------------------------


class MGCellularBandsDevice(BaseModel):
    """Per-device cellular band-configuration row.

    Source: ``getOrganizationDevicesCellularUplinksBandsByDevice``, which lists
    every cellular device, not only MG. The document gives ``serial`` and
    ``bySlot``; the other fields are unverified.
    """

    __meraki_op__ = "getOrganizationDevicesCellularUplinksBandsByDevice"

    serial: Any = None
    bySlot: Any = None
    model: Any = None
    network: Any = None
    networkId: Any = None
    bands: Any = None

    model_config = ConfigDict(extra="allow")


class MGCellularTowersDevice(BaseModel):
    """Per-device serving-cell-tower row.

    Source: ``getOrganizationDevicesCellularUplinksTowersByDevice``, which lists
    every cellular device, not only MG. The document gives ``serial`` and
    ``connection``; the other fields are unverified.
    """

    __meraki_op__ = "getOrganizationDevicesCellularUplinksTowersByDevice"

    serial: Any = None
    connection: Any = None
    model: Any = None
    network: Any = None
    networkId: Any = None
    towers: Any = None

    model_config = ConfigDict(extra="allow")


def _text(value: Any) -> str:
    """Return a string or whole number as text, and "" for anything else."""
    if isinstance(value, str):
        return value
    return str(value) if isinstance(value, int) and not isinstance(value, bool) else ""


def _objects(value: Any) -> list[dict[str, Any]]:
    """Return the objects of a list, and [] when the value is not a list."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _cellular_device(
    row: MGCellularBandsDevice | MGCellularTowersDevice, device_lookup: dict[str, dict[str, Any]]
) -> dict[str, str] | None:
    """Return the serial, model and network ID of an MG row, or None for another device.

    The document names only the serial, so the device list fills in what the row leaves out.
    """
    serial = _text(row.serial)
    model = _text(row.model)
    if not _is_mg_row(model, serial, device_lookup):
        return None
    info = device_lookup.get(serial, {})
    nested = row.network.get("id") if isinstance(row.network, dict) else None
    return {
        "serial": serial,
        "model": model or info.get("model", ""),
        "networkId": _text(row.networkId) or _text(nested) or info.get("network_id", ""),
    }


# Bounded label vocabularies (frozen spec, #618 Phase 4 seam) - anything
# outside these sets is dropped/normalized rather than emitted verbatim, so a
# malformed or attacker-influenced API response can never grow cardinality.
_KNOWN_SLOTS = ("sim1", "sim2", "sim3")
_KNOWN_STATUSES = ("masked", "enabled", "supported")

# #328: bounded HA role vocabulary per the OpenAPI spec ("for devices that do
# not support HA, this will be 'primary'"). Anything else is dropped rather
# than emitted, so an unexpected API value can never grow label cardinality.
_KNOWN_HA_ROLES = frozenset({"primary", "spare"})

# Radio access technologies, normalized to the CONNECTION_TYPE label vocabulary.
_RAT_ALIASES: dict[str, str] = {
    "lte": "lte",
    "4g": "lte",
    "5gnsa": "5gNsa",
    "5gsa": "5gSa",
    "5g": "5gNsa",  # ambiguous bare "5G" - most common early NSA deployment
}


def _normalize_connection_type(value: Any) -> str:
    """Map a signal type to the bounded CONNECTION_TYPE label vocabulary.

    Parameters
    ----------
    value : Any
        The documented values are "LTE", "5GNSA" and "5GSA".

    Returns
    -------
    str
        "lte", "5gNsa", "5gSa", or "other" for anything else - never the raw
        input, so an unexpected string can't grow label cardinality.

    """
    normalized = _text(value).strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    return _RAT_ALIASES.get(normalized, "other")


def _count_bands(row: MGCellularBandsDevice) -> dict[tuple[str, str, str], int]:
    """Count cellular bands per (slot, connection_type, status).

    Parameters
    ----------
    row : MGCellularBandsDevice
        One device's row.

    Returns
    -------
    dict[tuple[str, str, str], int]
        Band counts from the documented ``bySlot``, or from ``bands`` when that
        has none. A list the API did not send has no entry.

    """
    counts: Counter[tuple[str, str, str]] = Counter()
    for slot in _objects(row.bySlot):
        if slot.get("slot") in _KNOWN_SLOTS:
            for signal in _objects(slot.get("bySignalType")):
                _add_band_lists(counts, slot["slot"], signal.get("type"), signal)
    if not counts and isinstance(row.bands, dict):
        _count_undocumented_bands(counts, row.bands)
    return dict(counts)


def _add_band_lists(
    counts: Counter[tuple[str, str, str]], slot: str, technology: Any, lists: dict[str, Any]
) -> None:
    """Add the length of each band list of one slot and technology.

    A masked value of "all" stands for every supported band.
    """
    for status in _KNOWN_STATUSES:
        bands = lists.get(status)
        if status == "masked" and bands in ("all", ["all"]):
            bands = lists.get("supported")
        if isinstance(bands, list):
            counts[slot, _normalize_connection_type(technology), status] += len(bands)


def _count_undocumented_bands(counts: Counter[tuple[str, str, str]], bands: dict[str, Any]) -> None:
    """Count ``bands`` keyed by slot, in the three unverified shapes accepted since #304.

    A slot holds lists by technology and state (``{"lte": {"enabled": [...]}}``), lists by
    state only, counted as "other", or one entry for each band
    (``[{"connectionType": ..., "status": ...}]``).
    """
    for slot in _KNOWN_SLOTS:
        value = bands.get(slot)
        if isinstance(value, dict):
            if any(status in value for status in _KNOWN_STATUSES):
                _add_band_lists(counts, slot, None, value)
                continue
            for technology, lists in value.items():
                if isinstance(lists, dict):
                    _add_band_lists(counts, slot, technology, lists)
        for entry in _objects(value):
            if entry.get("status") in _KNOWN_STATUSES:
                technology = entry.get("connectionType") or entry.get("type") or entry.get("rat")
                counts[slot, _normalize_connection_type(technology), entry["status"]] += 1


def _serving_cell(row: MGCellularTowersDevice) -> tuple[str, str] | None:
    """Return the serving cell and its tracking area code.

    Parameters
    ----------
    row : MGCellularTowersDevice
        One device's row.

    Returns
    -------
    tuple[str, str] | None
        ``(cell_id, tac)`` from the documented ``connection``, or from ``towers``,
        where an entry flagged as serving wins. None when no cell is reported.

    """
    connection = row.connection if isinstance(row.connection, dict) else {}
    towers = _objects(row.towers)
    towers.sort(
        key=lambda entry: entry.get("serving") is not True and entry.get("isServing") is not True
    )
    for cell, area in ((connection.get("cell"), connection), *((entry, entry) for entry in towers)):
        if not isinstance(cell, dict):
            continue
        for key in ("cellId", "id", "servingCellId", "cid"):
            if cell_id := _text(cell.get(key)):
                return cell_id, _text(area.get("tac")) or _text(area.get("trackingAreaCode"))
    return None


def _parse_float(value: Any) -> float | None:
    """Parse a signal-strength value (may be a string, empty, or non-numeric) to a float.

    Parameters
    ----------
    value : Any
        Raw value from the API (typically a string like "-90", "", or None).

    Returns
    -------
    float | None
        The parsed float, or None if the value is missing/empty/non-numeric.

    """
    if value in {None, ""}:
        return None
    try:
        return float(value)
    except TypeError, ValueError:
        return None


# ---------------------------------------------------------------------------
# #327 — eSIM inventory (Phase 4B, spec-only)
#
# ⚠ No MG hardware is available to confirm the live response shape; models
# are kept lenient/defensive (see module docstring above for #304's identical
# rationale). MUST be re-verified against a live response in Phase 6.
# ---------------------------------------------------------------------------


class MGEsimServiceProvider(BaseModel):
    """Cellular service-provider info nested in an eSIM profile.

    Not an independently fetched endpoint - nested sub-object of
    ``MGEsimProfile.serviceProvider``. ``plans`` is deliberately not modeled
    field-by-field: plan names are multi-valued per profile and are not
    emitted as metric labels in v1 (unbounded/high-cardinality).
    """

    __meraki_derived__ = True

    name: str | None = None

    model_config = ConfigDict(extra="allow")


class MGEsimProfile(BaseModel):
    """A single eSIM profile entry nested in an eSIM inventory row."""

    __meraki_derived__ = True

    iccid: str | None = None
    status: str | None = None
    serviceProvider: MGEsimServiceProvider | None = None

    model_config = ConfigDict(extra="allow")


class MGEsimDeviceRef(BaseModel):
    """Device reference nested in an eSIM inventory row."""

    __meraki_derived__ = True

    serial: str = ""
    model: str | None = None

    model_config = ConfigDict(extra="allow")


class MGEsimNetworkRef(BaseModel):
    """Network reference nested in an eSIM inventory row."""

    __meraki_derived__ = True

    id: str | None = None

    model_config = ConfigDict(extra="allow")


class MGEsimInventoryRow(BaseModel):
    """Per-eSIM inventory row.

    Source: ``getOrganizationCellularGatewayEsimsInventory`` (#327).
    """

    __meraki_op__ = "getOrganizationCellularGatewayEsimsInventory"

    eid: str = ""
    active: bool | None = None
    device: MGEsimDeviceRef | None = None
    network: MGEsimNetworkRef | None = None
    profiles: list[MGEsimProfile] = Field(default_factory=list)

    model_config = ConfigDict(extra="allow")

    def resolved_serial(self) -> str:
        """Resolve the device serial from the nested ``device`` object."""
        if self.device is not None and self.device.serial:
            return self.device.serial
        return ""

    def resolved_network_id(self) -> str | None:
        """Resolve the network ID from the nested ``network`` object."""
        if self.network is not None and self.network.id:
            return self.network.id
        return None

    def active_provider_name(self) -> str:
        """Return the active profile's carrier name, or "" if none/absent.

        "Active" here means the profile whose own ``status`` field is
        ``"activated"`` (distinct from the eSIM-level ``active`` boolean).
        Deliberately does NOT surface plan names (multi-valued).
        """
        for profile in self.profiles:
            if profile.status not in {"activated", "active"}:
                continue
            if profile.serviceProvider is not None and profile.serviceProvider.name:
                return profile.serviceProvider.name
            return ""
        return ""


# ---------------------------------------------------------------------------
# #328 — MG HA role from the device-agnostic org-wide uplinks/statuses
# endpoint (Phase 4B, spec-only)
# ---------------------------------------------------------------------------


class MGHighAvailability(BaseModel):
    """High-availability sub-object nested in an org-wide uplink-status row."""

    __meraki_derived__ = True

    enabled: bool | None = None
    role: str | None = None

    model_config = ConfigDict(extra="allow")


class MGUplinkStatusRow(BaseModel):
    """Per-device row from the device-agnostic org-wide uplinks/statuses endpoint.

    Source: ``getOrganizationUplinksStatuses`` (#328). This endpoint returns
    MX/MG/Z rows; only the ``highAvailability`` object of MG rows is consumed
    here. Per-uplink status/signal is already emitted from the dedicated
    ``getOrganizationCellularGatewayUplinkStatuses`` call
    (``_collect_uplink_status_details``) and is deliberately NOT re-emitted
    from this endpoint; MX rows are left untouched (owned by ``mx.py``).
    """

    __meraki_op__ = "getOrganizationUplinksStatuses"

    networkId: str | None = None
    serial: str = ""
    model: str | None = None
    highAvailability: MGHighAvailability | None = None

    model_config = ConfigDict(extra="allow")


def _is_mg_row(model: str, serial: str, device_lookup: dict[str, dict[str, Any]]) -> bool:
    """Identify whether an org-wide uplinks/statuses row belongs to an MG device.

    The endpoint returns MX/MG/Z rows with no dedicated per-product-type
    filter, so ownership is determined from the row's own ``model`` field
    first, falling back to the device lookup (by serial) when the row omits
    or has an empty ``model`` (#328).

    Parameters
    ----------
    model : str
        The row's own ``model`` field (may be empty).
    serial : str
        The row's device serial.
    device_lookup : dict[str, dict[str, Any]]
        Device lookup table keyed by serial.

    Returns
    -------
    bool
        True if this row should be treated as an MG cellular gateway.

    """
    if model.upper().startswith("MG"):
        return True
    info = device_lookup.get(serial)
    if info is None:
        return False
    looked_up_model = str(info.get("model", ""))
    if looked_up_model.upper().startswith("MG"):
        return True
    return bool(info.get("device_type") == "MG")


class MGCollector(BaseDeviceCollector):
    """Collector for MG cellular gateway metrics."""

    def __init__(self, parent: DeviceCollector) -> None:
        """Initialize MG collector.

        Parameters
        ----------
        parent : DeviceCollector
            Parent DeviceCollector instance.

        """
        super().__init__(parent)

        # (metric, org, entity) -> the label set last emitted, for the series
        # whose labels carry a value that changes.
        self._emitted: dict[tuple[str, ...], dict[str, str]] = {}

        self._mg_uplink_status_info = self.parent._create_gauge(
            MGMetricName.MG_UPLINK_STATUS_INFO,
            "MG cellular gateway uplink status info (1 = present)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.INTERFACE,
                LabelName.STATUS,
                LabelName.PROVIDER,
                LabelName.CONNECTION_TYPE,
                LabelName.SIGNAL_TYPE,
                LabelName.ROAMING_STATUS,
                LabelName.APN,
                LabelName.IP,
            ],
        )

        signal_labelnames = [
            LabelName.ORG_ID,
            LabelName.NETWORK_ID,
            LabelName.SERIAL,
            LabelName.MODEL,
            LabelName.DEVICE_TYPE,
            LabelName.INTERFACE,
        ]

        self._mg_uplink_signal_rsrp = self.parent._create_gauge(
            MGMetricName.MG_UPLINK_SIGNAL_RSRP_DBM,
            "MG cellular gateway uplink RSRP signal strength in dBm",
            labelnames=signal_labelnames,
        )

        self._mg_uplink_signal_rsrq = self.parent._create_gauge(
            MGMetricName.MG_UPLINK_SIGNAL_RSRQ_DB,
            "MG cellular gateway uplink RSRQ signal quality in dB",
            labelnames=signal_labelnames,
        )

        self._mg_uplink_roaming = self.parent._create_gauge(
            MGMetricName.MG_UPLINK_ROAMING,
            "MG cellular gateway uplink roaming status (1 = roaming, 0 = home)",
            labelnames=signal_labelnames,
        )

        # #304 (Phase 4): cellular band configuration + serving cell.
        self._mg_cellular_bands = self.parent._create_gauge(
            MGMetricName.MG_CELLULAR_BANDS,
            "Count of cellular bands in a given state, per SIM slot and radio access technology",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.SLOT,
                LabelName.CONNECTION_TYPE,
                LabelName.STATUS,
            ],
        )

        self._mg_serving_cell_info = self.parent._create_gauge(
            MGMetricName.MG_SERVING_CELL_INFO,
            "MG cellular gateway current serving cell tower info (1 = present)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.CELL_ID,
                LabelName.TAC,
            ],
        )

        # Phase 4B (#327): eSIM inventory.
        self._mg_esims = self.parent._create_gauge(
            MGMetricName.MG_ESIMS,
            "Number of eSIMs in the organization's cellular gateway eSIM inventory",
            labelnames=[LabelName.ORG_ID],
        )

        self._mg_esim_info = self.parent._create_gauge(
            MGMetricName.MG_ESIM_INFO,
            "Cellular gateway eSIM inventory info (1 = present)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.EID,
                LabelName.SERIAL,
                LabelName.NETWORK_ID,
                LabelName.PROVIDER,
            ],
        )

        self._mg_esim_active = self.parent._create_gauge(
            MGMetricName.MG_ESIM_ACTIVE,
            "Cellular gateway eSIM active status (1 = active)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.EID,
                LabelName.SERIAL,
            ],
        )

        # Phase 4B (#328): HA role from org-wide uplinks/statuses (MG rows only).
        self._mg_ha_enabled = self.parent._create_gauge(
            MGMetricName.MG_HA_ENABLED,
            "Whether high availability is enabled for the cellular gateway (1 = enabled)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
            ],
        )

        self._mg_ha_role = self.parent._create_gauge(
            MGMetricName.MG_HA_ROLE,
            "Cellular gateway high-availability role (1 = current role)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.ROLE,
            ],
        )

    def _set_current(
        self,
        gauge: Gauge,
        name: MGMetricName,
        entity: tuple[str, ...],
        labels: dict[str, str],
        value: float,
        ttl_seconds: float | None,
    ) -> None:
        """Set one entity's series, removing the one its old labels named.

        Parameters
        ----------
        gauge : Gauge
            The gauge to set.
        name : MGMetricName
            Its metric name.
        entity : tuple[str, ...]
            The identity that must have one series, starting with the organization.
        labels : dict[str, str]
            The current label set.
        value : float
            The value to set.
        ttl_seconds : float | None
            Series lifetime.

        """
        key = (name.value, *entity)
        previous = self._emitted.get(key)
        if previous is not None and previous != labels:
            self.parent._expire_metric_series(gauge, previous, name.value)
        self.parent._set_metric(gauge, labels, value, name.value, ttl_seconds=ttl_seconds)
        self._emitted[key] = labels

    async def collect(self, device: dict[str, Any]) -> None:
        """Collect MG-specific metrics.

        Common device metrics (device_up, status_info, uptime) are handled
        by DeviceCollector._collect_common_metrics() before this is called.

        Cellular uplink status/signal metrics are collected org-wide via
        collect_uplink_statuses(), not per-device, so this remains a no-op.

        Parameters
        ----------
        device : dict[str, Any]
            Device data.

        """
        # Uplink statuses are collected separately via collect_uplink_statuses()

    async def collect_uplink_statuses(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect all MG organization-wide metrics for one organization.

        This is the single entry point ``DeviceCollector._collect_mg_specific_metrics``
        invokes, so it fans out to every independently-gated MG org-wide concern:
        uplink status/signal (#617), cellular band configuration + serving
        cell info (#304, Phase 4), eSIM inventory (#327, Phase 4B), and HA
        role (#328, Phase 4B). Each concern is gated by its own scheduler
        group so a stretched interval on one never blocks the others.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial.

        """
        await self._collect_uplink_status_details(org_id, org_name, device_lookup)
        await self._collect_cellular_config(org_id, org_name, device_lookup)
        await self._collect_esim_inventory(org_id, org_name, device_lookup)
        await self._collect_ha_status(org_id, org_name, device_lookup)

    @log_api_call("getOrganizationCellularGatewayUplinkStatuses")
    @with_error_handling(
        operation="Collect MG uplink statuses",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_uplink_status_details(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect cellular uplink statuses for all MG gateways in an organization.

        Update tier: MEDIUM (300s) — cellular uplink status/signal does not change
        second-to-second, and a single org-wide call covers all MG devices.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial.

        """
        # #617 gate: the mg_uplink_status group is declared on DeviceCollector;
        # skip the org-wide fetch when it is not due this heartbeat.
        if not self.parent._should_run_group(EndpointGroupName.MG_UPLINK_STATUS):
            return

        uplink_statuses = await facade_for(self).call(
            "getOrganizationCellularGatewayUplinkStatuses",
            self.api.cellularGateway.getOrganizationCellularGatewayUplinkStatuses,
            org_id,
            total_pages="all",
        )

        uplink_statuses = validate_response_format(
            uplink_statuses,
            expected_type=list,
            operation="getOrganizationCellularGatewayUplinkStatuses",
        )

        # Successful fetch: advance the group's last-ran clock.
        self.parent._mark_group_ran(EndpointGroupName.MG_UPLINK_STATUS)

        if not uplink_statuses:
            return

        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MG_UPLINK_STATUS)

        # NB: do NOT clear the gauge's label series here. This runs once per org
        # (concurrently across orgs, sharing one gauge instance), so a global
        # _metrics.clear() would wipe every other org's series mid-cycle. Stale
        # label series (status/provider transitions) are removed by the metric
        # expiration manager via parent._set_metric tracking instead.

        # Resolve allowed network IDs for filter enforcement on org-wide responses.
        allowed_network_ids = await self.parent.inventory.get_allowed_network_ids(org_id)
        skipped = 0
        uplink_count = 0

        for row in uplink_statuses:
            gateway = CellularGatewayUplinkStatus.model_validate(row)
            serial = gateway.serial
            device_info = device_lookup.get(serial, {})
            network_id = (
                gateway.networkId
                if gateway.networkId is not None
                else device_info.get("network_id", "")
            )

            if allowed_network_ids is not None and network_id not in allowed_network_ids:
                skipped += 1
                continue

            gateway_model = (
                gateway.model if gateway.model is not None else device_info.get("model", "")
            )
            device_data = {
                "serial": serial,
                "name": device_info.get("name", serial),
                "model": gateway_model,
                "networkId": network_id,
                "networkName": device_info.get("network_name", network_id),
            }

            for uplink in gateway.uplinks:
                uplink_count += 1
                interface = uplink.interface
                status = uplink.status
                roaming = uplink.roaming

                info_labels = create_device_labels(
                    device_data,
                    org_id=org_id,
                    org_name=org_name,
                    interface=interface,
                    status=status,
                    provider=uplink.provider or "",
                    connection_type=uplink.connectionType or "",
                    signal_type=uplink.signalType or "",
                    roaming_status=(roaming.status or "") if roaming is not None else "",
                    apn=uplink.apn or "",
                    ip=uplink.ip or "",
                )
                self._set_current(
                    self._mg_uplink_status_info,
                    MGMetricName.MG_UPLINK_STATUS_INFO,
                    (org_id, serial, interface),
                    info_labels,
                    1,
                    ttl_seconds,
                )

                signal_labels = create_device_labels(
                    device_data,
                    org_id=org_id,
                    org_name=org_name,
                    interface=interface,
                )

                signal = uplink.signalStat
                rsrp = _parse_float(signal.rsrp) if signal is not None else None
                if rsrp is not None:
                    self.parent._set_metric(
                        self._mg_uplink_signal_rsrp,
                        signal_labels,
                        rsrp,
                        MGMetricName.MG_UPLINK_SIGNAL_RSRP_DBM.value,
                        ttl_seconds=ttl_seconds,
                    )

                rsrq = _parse_float(signal.rsrq) if signal is not None else None
                if rsrq is not None:
                    self.parent._set_metric(
                        self._mg_uplink_signal_rsrq,
                        signal_labels,
                        rsrq,
                        MGMetricName.MG_UPLINK_SIGNAL_RSRQ_DB.value,
                        ttl_seconds=ttl_seconds,
                    )

                if roaming is not None and roaming.status in {"home", "roaming"}:
                    self.parent._set_metric(
                        self._mg_uplink_roaming,
                        signal_labels,
                        1.0 if roaming.status == "roaming" else 0.0,
                        MGMetricName.MG_UPLINK_ROAMING.value,
                        ttl_seconds=ttl_seconds,
                    )

        logger.debug(
            "Collected MG uplink statuses",
            org_id=org_id,
            gateway_count=len(uplink_statuses),
            uplink_count=uplink_count,
            skipped_count=skipped,
        )

    async def _collect_cellular_config(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect cellular band configuration + serving cell info (#304).

        Two org-wide bulk calls, gated together under a single scheduler group
        (``EndpointGroupName.MG_CELLULAR_CONFIG``, ``cost_fn=2.0`` in
        ``device.py``) since both are low-volatility config-like diagnostics
        for the same feature area.

        ⚠ Spec-only (#304): no MG hardware is available to confirm the live
        response shape against the OpenAPI spec, which is known to be wrong
        for some endpoints (see ``evidence/live-api-verification.md``).
        Parsing is deliberately defensive/lenient - verify field names against
        a live response in Phase 6 before trusting this as final.

        Update tier: MEDIUM (300s heartbeat), scheduler-stretched to a 900s
        floor - band/serving-cell config changes far less often than
        up/down uplink status.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial.

        """
        if not self.parent._should_run_group(EndpointGroupName.MG_CELLULAR_CONFIG):
            return

        bands_ok = await self._fetch_and_emit_cellular_bands(org_id, org_name, device_lookup)
        towers_ok = await self._fetch_and_emit_serving_cells(org_id, org_name, device_lookup)

        # A failed call leaves the group unmarked, so the scheduler counts the
        # failure and retries it (docs/upgrading.md).
        if bands_ok and towers_ok:
            self.parent._mark_group_ran(EndpointGroupName.MG_CELLULAR_CONFIG)

    @log_api_call("getOrganizationDevicesCellularUplinksBandsByDevice")
    @with_error_handling(
        operation="Collect MG cellular band configuration",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_and_emit_cellular_bands(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> bool:
        """Fetch + emit per-(slot, connection_type, status) band counts (#304).

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial.

        Returns
        -------
        bool
            True when the request was answered. The error decorator returns None
            when it was not.

        """
        raw = await facade_for(self).call(
            "getOrganizationDevicesCellularUplinksBandsByDevice",
            self.api.organizations.getOrganizationDevicesCellularUplinksBandsByDevice,
            org_id,
            total_pages="all",
        )

        rows = validate_response_format(
            raw,
            expected_type=list,
            operation="getOrganizationDevicesCellularUplinksBandsByDevice",
        )

        if not rows:
            return True

        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MG_CELLULAR_CONFIG)
        allowed_network_ids = await self.parent.inventory.get_allowed_network_ids(org_id)

        skipped = 0
        emitted = 0

        for row in rows:
            band_row = MGCellularBandsDevice.model_validate(row)
            device_data = _cellular_device(band_row, device_lookup)
            if device_data is None:
                continue
            network_id = device_data["networkId"]

            if allowed_network_ids is not None and network_id not in allowed_network_ids:
                skipped += 1
                continue

            for (slot, connection_type, status), count in _count_bands(band_row).items():
                labels = create_device_labels(
                    device_data,
                    org_id=org_id,
                    org_name=org_name,
                    slot=slot,
                    connection_type=connection_type,
                    status=status,
                )
                self.parent._set_metric(
                    self._mg_cellular_bands,
                    labels,
                    count,
                    MGMetricName.MG_CELLULAR_BANDS.value,
                    ttl_seconds=ttl_seconds,
                )
                emitted += 1

        logger.debug(
            "Collected MG cellular band configuration",
            org_id=org_id,
            device_count=len(rows),
            series_emitted=emitted,
            skipped_count=skipped,
        )
        return True

    @log_api_call("getOrganizationDevicesCellularUplinksTowersByDevice")
    @with_error_handling(
        operation="Collect MG serving cell info",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_and_emit_serving_cells(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> bool:
        """Fetch + emit the current serving cell tower per MG device (#304).

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial.

        Returns
        -------
        bool
            True when the request was answered. The error decorator returns None
            when it was not.

        """
        raw = await facade_for(self).call(
            "getOrganizationDevicesCellularUplinksTowersByDevice",
            self.api.organizations.getOrganizationDevicesCellularUplinksTowersByDevice,
            org_id,
            total_pages="all",
        )

        rows = validate_response_format(
            raw,
            expected_type=list,
            operation="getOrganizationDevicesCellularUplinksTowersByDevice",
        )

        if not rows:
            return True

        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MG_CELLULAR_CONFIG)
        allowed_network_ids = await self.parent.inventory.get_allowed_network_ids(org_id)

        skipped = 0
        emitted = 0

        for row in rows:
            tower_row = MGCellularTowersDevice.model_validate(row)
            device_data = _cellular_device(tower_row, device_lookup)
            if device_data is None:
                continue
            network_id = device_data["networkId"]

            if allowed_network_ids is not None and network_id not in allowed_network_ids:
                skipped += 1
                continue

            serving_cell = _serving_cell(tower_row)
            if serving_cell is None:
                continue

            cell_id, tac = serving_cell

            labels = create_device_labels(
                device_data,
                org_id=org_id,
                org_name=org_name,
                cell_id=cell_id,
                tac=tac,
            )
            self._set_current(
                self._mg_serving_cell_info,
                MGMetricName.MG_SERVING_CELL_INFO,
                (org_id, device_data["serial"]),
                labels,
                1,
                ttl_seconds,
            )
            emitted += 1

        logger.debug(
            "Collected MG serving cell info",
            org_id=org_id,
            device_count=len(rows),
            series_emitted=emitted,
            skipped_count=skipped,
        )
        return True

    @log_api_call("getOrganizationCellularGatewayEsimsInventory")
    @with_error_handling(
        operation="Collect MG eSIM inventory",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_esim_inventory(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect the organization's cellular gateway eSIM inventory (#327).

        ⚠ Spec-only: no MG hardware is available to confirm the live response
        shape against the OpenAPI spec. Plan names
        (``profiles[].serviceProvider.plans[]``) are multi-valued and are
        deliberately NOT emitted as metric labels in v1.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial (fallback source for network
            id resolution when a row omits its nested network reference).

        """
        if not self.parent._should_run_group(EndpointGroupName.MG_ESIMS):
            return

        raw = await facade_for(self).call(
            "getOrganizationCellularGatewayEsimsInventory",
            self.api.cellularGateway.getOrganizationCellularGatewayEsimsInventory,
            org_id,
        )

        rows = validate_response_format(
            raw,
            expected_type=list,
            operation="getOrganizationCellularGatewayEsimsInventory",
        )

        # Successful fetch: advance the group's last-ran clock.
        self.parent._mark_group_ran(EndpointGroupName.MG_ESIMS)

        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MG_ESIMS)

        # Snapshot count reflects the org-wide inventory total - deliberately
        # NOT filtered by NetworkFilter, matching other org-wide snapshot
        # gauges (e.g. ORG_DEVICES_BY_MODEL).
        self.parent._set_metric(
            self._mg_esims,
            create_labels(org_id=org_id),
            len(rows),
            MGMetricName.MG_ESIMS.value,
            ttl_seconds=ttl_seconds,
        )

        if not rows:
            return

        allowed_network_ids = await self.parent.inventory.get_allowed_network_ids(org_id)

        skipped = 0
        emitted = 0

        for row in rows:
            esim = MGEsimInventoryRow.model_validate(row)
            serial = esim.resolved_serial()
            device_info = device_lookup.get(serial, {})
            network_id = esim.resolved_network_id() or device_info.get("network_id", "")

            if allowed_network_ids is not None and network_id not in allowed_network_ids:
                skipped += 1
                continue

            info_labels = create_labels(
                org_id=org_id,
                eid=esim.eid,
                serial=serial,
                network_id=network_id,
                provider=esim.active_provider_name(),
            )
            self._set_current(
                self._mg_esim_info,
                MGMetricName.MG_ESIM_INFO,
                (org_id, esim.eid),
                info_labels,
                1,
                ttl_seconds,
            )

            if esim.active is not None:
                active_labels = create_labels(
                    org_id=org_id,
                    eid=esim.eid,
                    serial=serial,
                )
                self._set_current(
                    self._mg_esim_active,
                    MGMetricName.MG_ESIM_ACTIVE,
                    (org_id, esim.eid),
                    active_labels,
                    1.0 if esim.active else 0.0,
                    ttl_seconds,
                )
            emitted += 1

        logger.debug(
            "Collected MG eSIM inventory",
            org_id=org_id,
            row_count=len(rows),
            series_emitted=emitted,
            skipped_count=skipped,
        )

    @log_api_call("getOrganizationUplinksStatuses")
    @with_error_handling(
        operation="Collect MG HA status",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_ha_status(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect MG high-availability role from the org-wide uplinks/statuses endpoint (#328).

        This endpoint returns MX/MG/Z rows; ONLY the ``highAvailability``
        object of MG rows is consumed here. Per-uplink status is already
        emitted by ``_collect_uplink_status_details`` (dedicated
        cellularGateway endpoint) and is deliberately NOT re-emitted from
        this call; MX rows are left untouched (``mx.py`` owns MX uplink
        status).

        ⚠ Spec-only: no MG hardware is available to confirm the live
        response shape.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial, used to identify MG rows
            (fallback when a row's own ``model`` is missing/empty) and to
            resolve network id when a row omits it.

        """
        if not self.parent._should_run_group(EndpointGroupName.MG_HA):
            return

        raw = await facade_for(self).call(
            "getOrganizationUplinksStatuses",
            self.api.organizations.getOrganizationUplinksStatuses,
            org_id,
            total_pages="all",
            perPage=1000,
        )

        rows = validate_response_format(
            raw,
            expected_type=list,
            operation="getOrganizationUplinksStatuses",
        )

        # Successful fetch: advance the group's last-ran clock.
        self.parent._mark_group_ran(EndpointGroupName.MG_HA)

        if not rows:
            return

        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MG_HA)
        allowed_network_ids = await self.parent.inventory.get_allowed_network_ids(org_id)

        skipped = 0
        emitted = 0

        for row in rows:
            status_row = MGUplinkStatusRow.model_validate(row)
            serial = status_row.serial
            model = status_row.model or ""

            if not _is_mg_row(model, serial, device_lookup):
                continue

            device_info = device_lookup.get(serial, {})
            network_id = status_row.networkId or device_info.get("network_id", "")

            if allowed_network_ids is not None and network_id not in allowed_network_ids:
                skipped += 1
                continue

            ha = status_row.highAvailability
            if ha is None:
                continue

            if ha.enabled is not None:
                enabled_labels = create_labels(
                    org_id=org_id,
                    network_id=network_id,
                    serial=serial,
                )
                self.parent._set_metric(
                    self._mg_ha_enabled,
                    enabled_labels,
                    1.0 if ha.enabled else 0.0,
                    MGMetricName.MG_HA_ENABLED.value,
                    ttl_seconds=ttl_seconds,
                )

            if ha.role in _KNOWN_HA_ROLES:
                role_labels = create_labels(
                    org_id=org_id,
                    network_id=network_id,
                    serial=serial,
                    role=ha.role,
                )
                self._set_current(
                    self._mg_ha_role,
                    MGMetricName.MG_HA_ROLE,
                    (org_id, serial),
                    role_labels,
                    1,
                    ttl_seconds,
                )

            emitted += 1

        logger.debug(
            "Collected MG HA status",
            org_id=org_id,
            row_count=len(rows),
            series_emitted=emitted,
            skipped_count=skipped,
        )
