"""MX security appliance collector."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, Any

from ...core.api_facade import facade_for
from ...core.constants import MXMetricName
from ...core.domain_models import ApplianceDhcpSubnet, CellularGatewayUplinkSignalStat
from ...core.error_handling import ErrorCategory, validate_response_format, with_error_handling
from ...core.label_helpers import create_device_labels
from ...core.logging import get_logger
from ...core.logging_decorators import log_api_call
from ...core.metrics import LabelName
from ...core.scheduler import EndpointGroupName
from .base import BaseDeviceCollector
from .mx_firewall import MXFirewallCollector
from .mx_vpn import MXVpnCollector

if TYPE_CHECKING:
    from ..device import DeviceCollector

logger = get_logger(__name__)

# Frozen (#330): the five verbatim API status keys from
# getOrganizationApplianceUplinksStatusesOverview's counts.byStatus object.
# All five are emitted every cycle (0 when absent) so PromQL sums over the
# label stay stable across cycles rather than only reflecting whichever
# statuses happened to be present.
_UPLINK_OVERVIEW_STATUSES: tuple[str, ...] = (
    "active",
    "ready",
    "failed",
    "connecting",
    "notConnected",
)


class MXCollector(BaseDeviceCollector):
    """Collector for MX security appliance metrics."""

    def __init__(self, parent: DeviceCollector) -> None:
        """Initialize MX collector.

        Parameters
        ----------
        parent : DeviceCollector
            Parent DeviceCollector instance.

        """
        super().__init__(parent)
        self.vpn_collector = MXVpnCollector(self)
        self.firewall_collector = MXFirewallCollector(self)

        # Per-serial throttle for the NEW mx_performance gate (#552/#617). The
        # per-device getDeviceAppliancePerformance call fans out across every
        # physical MX inside one MEDIUM-tier cycle, so a group-global run gate
        # (single last_ran) would collect only the first appliance and skip the
        # rest for the whole cycle. Instead each serial keeps its own timestamp
        # and reads the interval from the mx_performance endpoint group
        # (floor 1800s), mirroring the per-serial MS gates.
        self._last_performance_collection: dict[str, float] = {}

        # Per-serial throttle for the NEW mx_dhcp_subnets gate (#286/#617), mirroring
        # _last_performance_collection above for the same reason (a per-physical-MX
        # fan-out within one MEDIUM-tier cycle needs per-serial state, not a single
        # group-global run gate).
        self._last_dhcp_subnets_collection: dict[str, float] = {}

        # Serials of HA warm-spare MXs, read from the highAvailability object of
        # getOrganizationApplianceUplinkStatuses in collect_uplink_statuses().
        # getDeviceAppliancePerformance answers 400 "Feature not supported" for a
        # spare, so collect() skips the perf call for these. Updated per row
        # (add/discard) rather than replaced, because collect_uplink_statuses runs
        # once per org concurrently and serials are unique across orgs.
        self._ha_spare_serials: set[str] = set()

        self._mx_uplink_info = self.parent._create_gauge(
            MXMetricName.MX_UPLINK_INFO,
            "MX appliance uplink status info (1 = present)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.INTERFACE,
                LabelName.STATUS,
            ],
        )

        signal_labels = [
            LabelName.ORG_ID,
            LabelName.NETWORK_ID,
            LabelName.SERIAL,
            LabelName.MODEL,
            LabelName.DEVICE_TYPE,
            LabelName.INTERFACE,
        ]
        self._mx_signal_rsrp = self.parent._create_gauge(
            MXMetricName.MX_UPLINK_SIGNAL_RSRP_DBM,
            "MX cellular uplink RSRP signal strength in dBm",
            labelnames=signal_labels,
        )
        self._mx_signal_rsrq = self.parent._create_gauge(
            MXMetricName.MX_UPLINK_SIGNAL_RSRQ_DB,
            "MX cellular uplink RSRQ signal quality in dB",
            labelnames=signal_labels,
        )

        self._mx_performance_score = self.parent._create_gauge(
            MXMetricName.MX_PERFORMANCE_SCORE,
            "MX appliance performance score (0-100)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        # Phase 4 (#286): per-MX-device DHCP subnet utilization.
        dhcp_subnet_labelnames = [
            LabelName.ORG_ID,
            LabelName.NETWORK_ID,
            LabelName.SERIAL,
            LabelName.MODEL,
            LabelName.DEVICE_TYPE,
            LabelName.SUBNET,
            LabelName.VLAN,
        ]
        self._dhcp_subnet_used_ips = self.parent._create_gauge(
            MXMetricName.MX_DHCP_SUBNET_USED_IPS,
            "Number of IPs in use within a DHCP-served subnet on this MX",
            labelnames=dhcp_subnet_labelnames,
        )
        self._dhcp_subnet_free_ips = self.parent._create_gauge(
            MXMetricName.MX_DHCP_SUBNET_FREE_IPS,
            "Number of free IPs within a DHCP-served subnet on this MX",
            labelnames=dhcp_subnet_labelnames,
        )

        # Phase 4B (#330): org-wide uplink counts by status; snapshot gauge.
        self._mx_uplinks_by_status = self.parent._create_gauge(
            MXMetricName.MX_UPLINKS_BY_STATUS,
            "Number of MX appliance uplinks by status across the organization "
            "(point-in-time snapshot; ignores the network filter)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.STATUS,
            ],
        )

    def _create_gauge(self, *args: Any, **kwargs: Any) -> Any:
        """Delegate gauge creation to the parent DeviceCollector.

        Sub-collectors (e.g. MXVpnCollector) call ``self.parent._create_gauge``,
        where ``self.parent`` is this MXCollector.  MXCollector itself does not
        own a registry, so we forward the call to our own parent (DeviceCollector).
        """
        return self.parent._create_gauge(*args, **kwargs)

    def _set_metric(self, *args: Any, **kwargs: Any) -> Any:
        """Delegate metric setting to the parent DeviceCollector."""
        return self.parent._set_metric(*args, **kwargs)

    def _expire_absent_series(self, *args: Any, **kwargs: Any) -> None:
        """Delegate dropping the series of an ended state to the parent DeviceCollector."""
        self.parent._expire_absent_series(*args, **kwargs)

    # -- scheduler gate delegation (#617) ----------------------------------
    # MXVpnCollector / MXFirewallCollector take *this* MXCollector as their
    # ``parent``, but the scheduler gate helpers live on the top-level
    # DeviceCollector.  Forward them the same way _create_gauge/_set_metric are
    # forwarded so sub-collectors can call ``self.parent._should_run_group`` etc.

    def _should_run_group(self, group: EndpointGroupName) -> bool:
        """Delegate the run gate to the parent DeviceCollector."""
        return bool(self.parent._should_run_group(group))

    def _mark_group_ran(self, group: EndpointGroupName) -> None:
        """Delegate the run-marker to the parent DeviceCollector."""
        self.parent._mark_group_ran(group)

    def _group_interval(self, group: EndpointGroupName) -> float:
        """Delegate the solved-interval lookup to the parent DeviceCollector."""
        return float(self.parent._group_interval(group))

    def _group_enabled(self, group: EndpointGroupName) -> bool:
        """Delegate the profile/shedding gate to the parent DeviceCollector."""
        return bool(self.parent._group_enabled(group))

    def _group_ttl_seconds(self, group: EndpointGroupName) -> float | None:
        """Delegate the per-series TTL lookup to the parent DeviceCollector."""
        ttl = self.parent._group_ttl_seconds(group)
        return None if ttl is None else float(ttl)

    def _should_collect_performance(self, serial: str) -> bool:
        """Return whether enough time has elapsed to (re)collect this MX's perf score.

        Per-serial throttle for the mx_performance endpoint group (#552/#617),
        reading the interval from the scheduler-solved group interval (floor
        1800s) rather than a raw setting. A non-positive interval disables gating.
        """
        if not self._group_enabled(EndpointGroupName.MX_PERFORMANCE):
            return False
        interval = self._group_interval(EndpointGroupName.MX_PERFORMANCE)
        if interval <= 0:
            return True
        last = self._last_performance_collection.get(serial, 0.0)
        return (time.time() - last) >= interval

    def _mark_performance_collected(self, serial: str) -> None:
        """Record that the perf score was just collected for this serial."""
        self._last_performance_collection[serial] = time.time()

    def _should_collect_dhcp_subnets(self, serial: str) -> bool:
        """Return whether enough time has elapsed to (re)collect this MX's DHCP subnets.

        Per-serial throttle for the mx_dhcp_subnets endpoint group (#286/#617),
        mirroring ``_should_collect_performance`` above.
        """
        if not self._group_enabled(EndpointGroupName.MX_DHCP_SUBNETS):
            return False
        interval = self._group_interval(EndpointGroupName.MX_DHCP_SUBNETS)
        if interval <= 0:
            return True
        last = self._last_dhcp_subnets_collection.get(serial, 0.0)
        return (time.time() - last) >= interval

    def _mark_dhcp_subnets_collected(self, serial: str) -> None:
        """Record that DHCP subnets were just collected for this serial."""
        self._last_dhcp_subnets_collection[serial] = time.time()

    @property
    def inventory(self) -> Any:
        """Expose the parent DeviceCollector's inventory cache to sub-collectors."""
        return self.parent.inventory

    def update_api(self, api: Any) -> None:
        """Update the API client and propagate to sub-collectors.

        Parameters
        ----------
        api : Any
            New DashboardAPI instance.

        """
        super().update_api(api)
        self.vpn_collector.update_api(api)
        self.firewall_collector.update_api(api)

    async def collect(self, device: dict[str, Any]) -> None:
        """Collect MX-specific metrics.

        Common device metrics (device_up, status_info, uptime) are handled
        by DeviceCollector._collect_common_metrics() before this is called.

        Runs at the parent DeviceCollector's MEDIUM (300s) per-device cadence.
        The roadmap issue for this metric suggested a SLOW tier, but there is
        no separate SLOW per-device pipeline for MX appliances -- collect() is
        only ever invoked from the existing bounded MEDIUM-tier per-device
        fan-out, so MEDIUM is what this metric actually gets. That cadence is
        acceptable for a performance score.

        Uplink statuses are collected separately via collect_uplink_statuses().

        The performance score is skipped for HA warm spares, which the endpoint
        does not support. Spares are learned from the org-wide uplink statuses
        call, which runs after this per-device fan-out, so a spare can still be
        polled once (then throttled by the mx_performance interval) before the
        first uplink-status pass has seen it.

        Parameters
        ----------
        device : dict[str, Any]
            Device data.

        """
        if self._is_physical_mx_hardware(device):
            if device.get("serial", "") not in self._ha_spare_serials:
                await self._collect_performance_score(device)
            await self._collect_dhcp_subnets(device)

    @staticmethod
    def _is_physical_mx_hardware(device: dict[str, Any]) -> bool:
        """Return True only for physical MX hardware (not Z-series or vMX).

        ``getDeviceAppliancePerformance`` (the org's per-device performance score)
        is documented by Meraki as unavailable on Z-series teleworker gateways
        (Z3/Z3C/Z4) and on virtual MX (vMX) -- calling it for those anyway burns
        API budget and logs an error every collection cycle. Real MX hardware
        models are named e.g. "MX68"/"MX250"; Z-series models are named "Z3"/
        "Z4"/etc; vMX models are named "vMX100"/"vMX-S"/"vMX-M"/"vMX-L" (which do
        NOT start with "MX", so the same prefix check excludes them too).

        Parameters
        ----------
        device : dict[str, Any]
            Device data.

        Returns
        -------
        bool
            True if the device's model indicates physical MX hardware.

        """
        model = str(device.get("model", ""))
        return model.upper().startswith("MX")

    @log_api_call("getDeviceAppliancePerformance")
    @with_error_handling(
        operation="Collect MX performance score",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_performance_score(self, device: dict[str, Any]) -> None:
        """Collect the appliance performance score for a single MX device.

        Parameters
        ----------
        device : dict[str, Any]
            Device data.

        """
        serial = device.get("serial", "")

        # mx_performance gate (#552/#617): throttle the per-physical-MX perf call
        # to the mx_performance group's interval (floor 1800s). Keyed per serial so
        # every appliance is collected once per interval within the MEDIUM-tier
        # fan-out rather than only the first one.
        if not self._should_collect_performance(serial):
            return
        # Count the attempt before awaiting the SDK call. Unsupported devices
        # and transient failures otherwise retry on every device collection cycle.
        self._mark_performance_collected(serial)

        # Pass an explicit timespan so the score reflects a fixed, deterministic
        # window rather than drifting with whatever the API's undocumented
        # default happens to be. 1800s (30 minutes) is the minimum accepted
        # value (and also the SDK's documented default) -- it's the freshest
        # window available and matches this collector's per-cycle granularity,
        # so re-running collect() doesn't average over an ever-shifting range.
        resp = await facade_for(self).call(
            "getDeviceAppliancePerformance",
            self.api.appliance.getDeviceAppliancePerformance,
            serial,
            timespan=1800,
        )

        # #642: some MX models/states (observed on DevNet's MX100) have no
        # performance score available at all and the SDK returns None rather
        # than a dict. That is "no score available", not an error -- guard for
        # it BEFORE validate_response_format (which would otherwise raise
        # DataValidationError and flood error logs at the ~2/min fan-out rate).
        # Skip emission. Only None is swallowed here -- a genuine error-shaped
        # dict (e.g. {"errors": [...]}) still falls through to
        # validate_response_format and is handled/logged as a real failure.
        if resp is None:
            logger.debug(
                "No performance score available for MX device",
                serial=serial,
            )
            self._mark_group_ran(EndpointGroupName.MX_PERFORMANCE)
            return

        resp = validate_response_format(
            resp,
            expected_type=dict,
            operation="getDeviceAppliancePerformance",
        )
        self._mark_group_ran(EndpointGroupName.MX_PERFORMANCE)

        perf = resp.get("perfScore")
        if perf is not None:
            labels = create_device_labels(
                device,
                org_id=device.get("orgId", ""),
                org_name=device.get("orgName", device.get("orgId", "")),
            )
            self.parent._set_metric(
                self._mx_performance_score,
                labels,
                float(perf),
                MXMetricName.MX_PERFORMANCE_SCORE.value,
                ttl_seconds=self._group_ttl_seconds(EndpointGroupName.MX_PERFORMANCE),
            )

    @log_api_call("getDeviceApplianceDhcpSubnets")
    @with_error_handling(
        operation="Collect MX DHCP subnet utilization",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_dhcp_subnets(self, device: dict[str, Any]) -> None:
        """Collect per-subnet DHCP IP utilization for a single MX device (#286).

        ``getDeviceApplianceDhcpSubnets`` returns an empty list when the
        device serves no DHCP-enabled VLANs -- that is a normal, expected
        response and results in no metrics for this device, not an error.

        Parameters
        ----------
        device : dict[str, Any]
            Device data.

        """
        serial = device.get("serial", "")

        # mx_dhcp_subnets gate (#286/#617): throttle the per-physical-MX DHCP
        # subnets call to the mx_dhcp_subnets group's interval (floor 900s).
        if not self._should_collect_dhcp_subnets(serial):
            return

        resp = await facade_for(self).call(
            "getDeviceApplianceDhcpSubnets",
            self.api.appliance.getDeviceApplianceDhcpSubnets,
            serial,
        )

        resp = validate_response_format(
            resp,
            expected_type=list,
            operation="getDeviceApplianceDhcpSubnets",
        )

        # Mark after a successful fetch (before emit) so a failed call retries on
        # the next cycle rather than being throttled out.
        self._mark_dhcp_subnets_collected(serial)
        self._mark_group_ran(EndpointGroupName.MX_DHCP_SUBNETS)

        subnets = [ApplianceDhcpSubnet.model_validate(s) for s in resp]
        ttl_seconds = self._group_ttl_seconds(EndpointGroupName.MX_DHCP_SUBNETS)

        for subnet in subnets:
            labels = create_device_labels(
                device,
                org_id=device.get("orgId", ""),
                org_name=device.get("orgName", device.get("orgId", "")),
                subnet=subnet.subnet or "",
                vlan=str(subnet.vlanId) if subnet.vlanId is not None else "",
            )
            if subnet.usedCount is not None:
                self.parent._set_metric(
                    self._dhcp_subnet_used_ips,
                    labels,
                    float(subnet.usedCount),
                    ttl_seconds=ttl_seconds,
                )
            if subnet.freeCount is not None:
                self.parent._set_metric(
                    self._dhcp_subnet_free_ips,
                    labels,
                    float(subnet.freeCount),
                    ttl_seconds=ttl_seconds,
                )

    @log_api_call("getOrganizationApplianceUplinkStatuses")
    @with_error_handling(
        operation="Collect MX uplink statuses",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def collect_uplink_statuses(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]]
    ) -> None:
        """Collect uplink statuses for all MX appliances in an organization.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial.

        """
        # Phase 4B (#330): fold the org-wide uplink-status-overview aggregate
        # into this existing device.py-invoked pass so no new device.py
        # call-site is needed. This has its own independent
        # mx_uplinks_overview gate/cadence (900s floor), so it is collected
        # here UNCONDITIONALLY -- i.e. before the mx_uplink_status gate check
        # below -- so a closed mx_uplink_status gate (300s floor) never
        # suppresses it.
        await self.collect_uplink_status_overview(org_id, org_name)

        # mx_uplink_status gate (#617): single org-wide call per cycle.
        if not self.parent._should_run_group(EndpointGroupName.MX_UPLINK_STATUS):
            return

        uplink_statuses = await facade_for(self).call(
            "getOrganizationApplianceUplinkStatuses",
            self.api.appliance.getOrganizationApplianceUplinkStatuses,
            org_id,
            total_pages="all",
        )

        uplink_statuses = validate_response_format(
            uplink_statuses,
            expected_type=list,
            operation="getOrganizationApplianceUplinkStatuses",
        )

        if not uplink_statuses:
            # #629 Gap 3: an empty list is a SUCCESSFUL fetch (org with no MX
            # uplinks), so mark ran here too — otherwise the gate never closes
            # and this org re-fetches every cycle. Only a real failure (the
            # decorator short-circuits before this point) leaves the gate open.
            self.parent._mark_group_ran(EndpointGroupName.MX_UPLINK_STATUS)
            return

        # NB: do NOT clear the gauge's label series here. This runs once per org
        # (concurrently across orgs, sharing one gauge instance), so a global
        # _metrics.clear() would wipe every other org's series mid-cycle. A changed
        # status drops the uplink's old series through _expire_absent_series instead.

        def network_id_of(appliance: dict[str, Any]) -> str:
            info = device_lookup.get(appliance.get("serial", ""), {})
            return appliance.get("networkId", info.get("network_id", ""))

        # Keep the configured spare designation independent of metric scoping.
        for appliance in uplink_statuses:
            serial = appliance.get("serial", "")
            ha = appliance.get("highAvailability") or {}
            if ha.get("enabled") and ha.get("role") == "spare":
                self._ha_spare_serials.add(serial)
            else:
                self._ha_spare_serials.discard(serial)

        statuses = await self.parent.inventory.allowed_rows(org_id, uplink_statuses, network_id_of)
        for appliance in statuses:
            serial = appliance.get("serial", "")
            device_info = device_lookup.get(serial, {})
            network_id = network_id_of(appliance)

            device_data = {
                "serial": serial,
                "name": device_info.get("name", serial),
                "model": appliance.get("model", device_info.get("model", "")),
                "networkId": network_id,
                "networkName": device_info.get("network_name", network_id),
            }

            uplinks = appliance.get("uplinks", [])
            for uplink in uplinks:
                interface = uplink.get("interface", "")
                status = uplink.get("status", "not connected")

                labels = create_device_labels(
                    device_data,
                    org_id=org_id,
                    org_name=org_name,
                    interface=interface,
                    status=status,
                )

                ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MX_UPLINK_STATUS)
                self.parent._set_metric(self._mx_uplink_info, labels, 1, ttl_seconds=ttl_seconds)
                self.parent._expire_absent_series(
                    self._mx_uplink_info, (serial, interface), [labels]
                )

                signal_data = uplink.get("signalStat")
                if interface != "cellular" or not isinstance(signal_data, dict):
                    continue
                signal = CellularGatewayUplinkSignalStat.model_validate(signal_data)
                signal_labels = create_device_labels(
                    device_data, org_id=org_id, org_name=org_name, interface=interface
                )
                for raw, gauge, metric_name in (
                    (signal.rsrp, self._mx_signal_rsrp, MXMetricName.MX_UPLINK_SIGNAL_RSRP_DBM),
                    (signal.rsrq, self._mx_signal_rsrq, MXMetricName.MX_UPLINK_SIGNAL_RSRQ_DB),
                ):
                    if isinstance(raw, bool):
                        continue
                    try:
                        value = float(raw)
                    except TypeError, ValueError, OverflowError:
                        continue
                    if math.isfinite(value):
                        self.parent._set_metric(
                            gauge, signal_labels, value, metric_name.value, ttl_seconds=ttl_seconds
                        )

        # Mark after a successful org-wide fetch (failures retry next cycle).
        self.parent._mark_group_ran(EndpointGroupName.MX_UPLINK_STATUS)

        logger.debug(
            "Collected MX uplink statuses",
            org_id=org_id,
            appliance_count=len(uplink_statuses),
        )

    @log_api_call("getOrganizationApplianceUplinksStatusesOverview")
    @with_error_handling(
        operation="Collect MX uplink status overview",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def collect_uplink_status_overview(self, org_id: str, org_name: str) -> None:
        """Collect the org-wide aggregate uplink-status overview counts (#330).

        Standalone aggregate, not intended to join `MX_UPLINK_INFO`'s per-uplink
        `status` -- the five label values are the API's own status keys emitted
        verbatim, and all five are emitted every cycle (0 when absent) so
        PromQL sums over the label are stable.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name (unused; numeric series are ID-only per #533/#534,
            kept for call-site symmetry with the other org-wide MX collectors).

        """
        # mx_uplinks_overview gate (#330/#617): independent cadence (900s floor)
        # from mx_uplink_status (300s floor) -- see the call site in
        # collect_uplink_statuses for why this must not be gated together.
        if not self.parent._should_run_group(EndpointGroupName.MX_UPLINKS_OVERVIEW):
            return

        resp = await facade_for(self).call(
            "getOrganizationApplianceUplinksStatusesOverview",
            self.api.appliance.getOrganizationApplianceUplinksStatusesOverview,
            org_id,
        )

        resp = validate_response_format(
            resp,
            expected_type=dict,
            operation="getOrganizationApplianceUplinksStatusesOverview",
        )

        by_status = (resp.get("counts") or {}).get("byStatus") or {}
        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MX_UPLINKS_OVERVIEW)

        for status in _UPLINK_OVERVIEW_STATUSES:
            count = by_status.get(status) or 0
            self.parent._set_metric(
                self._mx_uplinks_by_status,
                {
                    "org_id": org_id,
                    "status": status,
                },
                float(count),
                ttl_seconds=ttl_seconds,
            )

        # Mark after a successful fetch+emit (failures retry next cycle), matching
        # collect_uplink_statuses's pattern above.
        self.parent._mark_group_ran(EndpointGroupName.MX_UPLINKS_OVERVIEW)

        logger.debug(
            "Collected MX uplink status overview",
            org_id=org_id,
            by_status=by_status,
        )
