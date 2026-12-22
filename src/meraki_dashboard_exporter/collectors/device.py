"""Device-level metric collector."""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, ClassVar, cast

from ..core.api_facade import facade_for
from ..core.async_utils import ManagedTaskGroup
from ..core.batch_processing import process_in_batches_with_errors
from ..core.collector import MetricCollector
from ..core.constants import (
    DeviceMetricName,
    DeviceStatus,
    DeviceType,
)
from ..core.error_handling import (
    CollectorError,
    ErrorCategory,
    NothingCollectedError,
    categorize_error,
    validate_response_format,
    with_error_handling,
)
from ..core.label_helpers import create_device_labels
from ..core.logging import get_logger
from ..core.logging_decorators import log_api_call, log_batch_operation
from ..core.logging_helpers import LogContext, log_metric_collection_summary
from ..core.metrics import LabelName
from ..core.otel_tracing import trace_method
from ..core.registry import register_collector
from ..core.scheduler import EndpointGroup, EndpointGroupName, pages
from .devices import (
    MGCollector,
    MRCollector,
    MSCollector,
    MSStackCollector,
    MTCollector,
    MVCollector,
    MXCollector,
)
from .devices.ms_power import MSPowerCollector
from .devices.mx_ha import MXHACollector
from .devices.mx_uplink_health import MXUplinkHealthCollector
from .devices.mx_uplink_usage import MXUplinkUsageCollector

if TYPE_CHECKING:
    from meraki import DashboardAPI
    from prometheus_client import CollectorRegistry

    from ..core.config import Settings
    from ..core.metric_expiration import MetricExpirationManager
    from ..core.org_health import OrgHealthTracker
    from ..services.inventory import OrganizationInventory

from ..core.org_health import SOURCE_DEVICE

logger = get_logger(__name__)


@register_collector
class DeviceCollector(MetricCollector):
    """Collector for device-level metrics."""

    # #617 §2 — every MEDIUM endpoint group owned by DeviceCollector (including
    # those whose fetch sites live in the per-device-type sub-collectors, which
    # gate against these declarations via ``self.parent._should_run_group``).
    # cost_fn returns the estimated API calls (incl. pagination) for ONE run.
    endpoint_groups: ClassVar[tuple[EndpointGroup, ...]] = (
        EndpointGroup(
            name=EndpointGroupName.DEVICE_AVAILABILITY,
            priority=1,
            floor_seconds=120,
            cost_fn=lambda s: pages(s.device_count, 500),
            enabled_fn=lambda s: s.device_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.DEVICE_MEMORY,
            priority=3,
            floor_seconds=300,
            cost_fn=lambda s: pages(s.device_count, 20),
            enabled_fn=lambda s: s.device_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MR_WIRELESS_CLIENTS,
            priority=3,
            floor_seconds=300,
            cost_fn=lambda s: pages(s.ap_count, 1000),
            enabled_fn=lambda s: s.ap_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MR_CONNECTION_STATS,
            # floor 1800 == the fetcher's timespan=1800 (non-overlapping windows).
            # #331 verdict (live-verified 2026-07-03, org <org-id>): KEEP — the
            # per-device getNetworkWirelessDevicesConnectionStats returns per-serial
            # rows (AP-level assoc/auth/dhcp/dns/success attribution) that the
            # network-aggregate getNetworkWirelessConnectionStats (a single dict)
            # cannot provide, so it is not redundant.
            priority=3,
            floor_seconds=1800,
            cost_fn=lambda s: float(s.wireless_network_count),
            # Reached only when the org has APs and at least one network (#789).
            enabled_fn=lambda s: s.ap_count > 0 and s.network_count > 0,
        ),
        EndpointGroup(
            name=EndpointGroupName.MR_ETHERNET_STATUS,
            priority=3,
            floor_seconds=300,
            cost_fn=lambda s: pages(s.ap_count, 1000),
            enabled_fn=lambda s: s.ap_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MR_PACKET_LOSS,
            priority=3,
            floor_seconds=300,
            cost_fn=lambda s: 2 * pages(s.ap_count, 1000),
            enabled_fn=lambda s: s.ap_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MR_CPU_LOAD,
            priority=3,
            floor_seconds=300,
            cost_fn=lambda s: pages(s.ap_count, 20),
            enabled_fn=lambda s: s.ap_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MR_SSID_STATUS,
            priority=2,
            floor_seconds=300,
            cost_fn=lambda s: pages(s.ap_count, 500),
            enabled_fn=lambda s: s.ap_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MR_SSID_USAGE,
            # floor: 3600 — getOrganizationSummaryTopSsidsByUsage is a daily-summary
            # endpoint (min timespan 8h, default 1 day; the fetcher passes no
            # timespan so it gets the 1-day window). Polling faster than hourly
            # just re-reads a window that shifts ~1%/poll. spec+live-verified
            # 2026-07-03 (#630) — was 900.
            priority=4,
            floor_seconds=3600,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.ap_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MS_PORT_STATUS,
            priority=3,
            floor_seconds=300,
            cost_fn=lambda s: pages(s.switch_count, 20),
            enabled_fn=lambda s: s.switch_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MS_PORT_USAGE,
            priority=3,
            floor_seconds=600,
            cost_fn=lambda s: pages(s.switch_count, 50) + pages(s.switch_count, 20),
            setting_pin="ms_port_usage_interval",
            enabled_fn=lambda s: s.switch_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MS_PACKET_STATS,
            priority=3,
            floor_seconds=600,
            cost_fn=lambda s: float(s.switch_count),
            setting_pin="ms_packet_stats_interval",
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MS_PORT_OVERVIEW,
            # getOrganizationSwitchPortsOverview timespan minimum is 12h (default
            # 1 day); the fetcher passes timespan=43200 (the 12h minimum),
            # spec-verified 2026-07-03 (#630). floor 3600 is the freshest cadence
            # worth polling a 12h rolling aggregate and is priority-4 (stretches).
            priority=4,
            floor_seconds=3600,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.switch_count > 0,
        ),
        EndpointGroup(
            name=EndpointGroupName.MS_POWER,
            priority=3,
            floor_seconds=300,
            cost_fn=lambda s: pages(s.switch_count, 1000),
            enabled_fn=lambda s: s.switch_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MS_STACKS,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: float(s.switch_network_count),
            enabled_fn=lambda s: s.switch_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MS_STP,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: float(s.switch_network_count),
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MX_UPLINK_STATUS,
            priority=1,
            floor_seconds=300,
            cost_fn=lambda s: pages(s.appliance_count, 1000),
            enabled_fn=lambda s: s.appliance_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MX_UPLINK_HEALTH,
            priority=1,
            floor_seconds=300,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.appliance_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MX_UPLINK_USAGE,
            priority=3,
            floor_seconds=300,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.appliance_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MX_PERFORMANCE,
            # floor: 1800 — getDeviceAppliancePerformance rejects timespan<1800
            # ("'timespan' must be larger than or equal to 1800.0"), and the
            # fetcher passes timespan=1800, so a shorter floor just re-fetches an
            # overlapping 30-min window. live-verified 2026-07-03 (MX100,
            # org <demo-org-id>; #630) — was 900.
            priority=3,
            floor_seconds=1800,
            cost_fn=lambda s: float(s.physical_mx_count),
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MX_HA,
            priority=2,
            floor_seconds=300,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.appliance_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MX_VPN,
            priority=2,
            floor_seconds=300,
            cost_fn=lambda s: 2.0,
            enabled_fn=lambda s: s.appliance_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MX_SECURITY_EVENTS,
            priority=2,
            floor_seconds=300,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.appliance_count > 0,  # gate only reached when present (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MX_FIREWALL_CONFIG,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 2 * s.appliance_network_count,
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MV_ANALYTICS,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 3 * s.camera_count,
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        EndpointGroup(
            name=EndpointGroupName.MG_UPLINK_STATUS,
            # floor: spec-derived, not live-verifiable (no MG hardware in either
            # test org, #630). getOrganizationCellularGatewayUplinkStatuses is a
            # point-in-time status snapshot (no aggregation window), so 300s
            # mirrors the other priority-1 uplink-status groups (MX_UPLINK_STATUS).
            priority=1,
            floor_seconds=300,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.cellular_count > 0,  # gate only reached when present (#789)
        ),
        # Phase 4 (#285): content-filtering + malware + intrusion, 3 calls/appliance network
        EndpointGroup(
            name=EndpointGroupName.MX_SECURITY_CONFIG,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 3 * s.appliance_network_count,
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        # Phase 4 (#286): per-MX-device DHCP subnets, 1 call/physical MX
        EndpointGroup(
            name=EndpointGroupName.MX_DHCP_SUBNETS,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: float(s.physical_mx_count),
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        # Phase 4 (#287): site-to-site VPN, 1 call/appliance network
        EndpointGroup(
            name=EndpointGroupName.MX_VPN_CONFIG,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: float(s.appliance_network_count),
            enabled_fn=lambda s: s.appliance_count > 0,  # gate only reached when present (#789)
        ),
        # Phase 4 (#288): port-forwarding + 1:1 + 1:many NAT, 3 calls/appliance network
        EndpointGroup(
            name=EndpointGroupName.MX_NAT_CONFIG,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 3 * s.appliance_network_count,
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        # Phase 4 (#289): VLANs + static routes, 2 calls/appliance network
        EndpointGroup(
            name=EndpointGroupName.MX_VLAN_CONFIG,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 2 * s.appliance_network_count,
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        # deploymentMode gate for mx_vlan_config: 1 call/appliance network
        EndpointGroup(
            name=EndpointGroupName.MX_APPLIANCE_SETTINGS,
            priority=4,
            floor_seconds=86400,
            cost_fn=lambda s: float(s.appliance_network_count),
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        # One SSID discovery per network plus L3+L7 per enabled SSID. OrgShape
        # has no SSID count; estimate four enabled SSIDs per wireless network.
        EndpointGroup(
            name=EndpointGroupName.MR_SSID_FIREWALL,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 9 * s.wireless_network_count,
            enabled_fn=lambda s: s.ap_count > 0,  # gate only reached when present (#789)
            self_paced=True,  # resumable per-network and per-SSID cursors
        ),
        # Phase 4 (#291): single org-wide bulk RF-profile assignments (paginated over APs)
        EndpointGroup(
            name=EndpointGroupName.MR_RF_PROFILES,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: pages(s.ap_count, 1000),
            enabled_fn=lambda s: s.ap_count > 0,  # gate only reached when present (#789)
        ),
        # Phase 4 (#292+#293): rogue-DHCP + DAI, 2 calls/switch network
        EndpointGroup(
            name=EndpointGroupName.MS_DHCP_SECURITY,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 2 * s.switch_network_count,
            enabled_fn=lambda s: s.switch_count > 0,  # gate only reached when present (#789)
        ),
        # Phase 4 (#294): 1 org-wide PoE power-history call
        EndpointGroup(
            name=EndpointGroupName.MS_POWER_SUMMARY,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.switch_count > 0,  # gate only reached when present (#789)
        ),
        # Phase 4 (#295): 1 call/switch network
        EndpointGroup(
            name=EndpointGroupName.MS_LINK_AGGREGATIONS,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: float(s.switch_network_count),
            enabled_fn=lambda s: s.switch_count > 0,  # gate only reached when present (#789)
        ),
        # Phase 4 (#304): 2 org-wide bulk calls (bands + towers)
        EndpointGroup(
            name=EndpointGroupName.MG_CELLULAR_CONFIG,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 2.0,
            enabled_fn=lambda s: s.cellular_count > 0,  # gate only reached when present (#789)
        ),
        # Phase 4 (#305): 1 call/MV device
        EndpointGroup(
            name=EndpointGroupName.MV_SENSE_CONFIG,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: float(s.camera_count),
            self_paced=True,  # per-key timestamp throttle (#789)
        ),
        # Phase 4 (#306): 1 org-wide onboarding-status call
        EndpointGroup(
            name=EndpointGroupName.MV_ONBOARDING,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.camera_count > 0,  # gate only reached when present (#789)
        ),
        # Phase 4B (#324): per-AP signal quality; 1 call per selected AP, hourly cadence.
        EndpointGroup(
            name=EndpointGroupName.MR_SIGNAL_QUALITY,
            priority=4,
            floor_seconds=3600,
            cost_fn=lambda s: float(s.signal_quality_ap_count),
            enabled_fn=lambda s: s.signal_quality_ap_count > 0,
            self_paced=True,  # resumable per-AP cursor (#996)
        ),
        # Phase 4B (#325): current power mode; org-wide paginated (perPage max 20).
        EndpointGroup(
            name=EndpointGroupName.MR_POWER_MODE,
            priority=3,
            floor_seconds=900,
            cost_fn=lambda s: pages(s.ap_count, 20),
            enabled_fn=lambda s: s.ap_count > 0,
        ),
        # Phase 4B (#326): Catalyst AP wireless-controller association; org-wide paginated.
        EndpointGroup(
            name=EndpointGroupName.MR_WIRELESS_CONTROLLER,
            priority=4,
            floor_seconds=3600,
            cost_fn=lambda s: pages(s.catalyst_ap_count, 1000),
            enabled_fn=lambda s: s.catalyst_ap_count > 0,
        ),
        # Phase 4B (#327): eSIM inventory; 1 org-wide call.
        EndpointGroup(
            name=EndpointGroupName.MG_ESIMS,
            priority=4,
            floor_seconds=3600,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.cellular_count > 0,
        ),
        # Phase 4B (#328): HA role from org-wide uplinks/statuses (MX/MG/Z rows).
        EndpointGroup(
            name=EndpointGroupName.MG_HA,
            priority=3,
            floor_seconds=900,
            cost_fn=lambda s: pages(s.appliance_count + s.cellular_count, 1000),
            enabled_fn=lambda s: s.cellular_count > 0,
        ),
        # Phase 4B (#330): org-wide uplink-status overview aggregate; 1 call.
        EndpointGroup(
            name=EndpointGroupName.MX_UPLINKS_OVERVIEW,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda s: 1.0,
            enabled_fn=lambda s: s.appliance_count > 0,
        ),
    )

    @property
    def api(self) -> DashboardAPI:
        """The current API client."""
        return self._api

    @api.setter
    def api(self, api: DashboardAPI) -> None:
        """Update the API client and propagate to subcollectors when ready."""
        self._api = api
        if getattr(self, "_subcollectors_ready", False):
            self._sync_subcollector_api()

    def __init__(
        self,
        api: DashboardAPI,
        settings: Settings,
        registry: CollectorRegistry | None = None,
        inventory: OrganizationInventory | None = None,
        expiration_manager: MetricExpirationManager | None = None,
        rate_limiter: Any | None = None,
        scheduler: Any | None = None,
        data_log_emitter: Any | None = None,
        org_health_tracker: OrgHealthTracker | None = None,
    ) -> None:
        """Initialize device collector with sub-collectors."""
        self._subcollectors_ready = False
        super().__init__(
            api,
            settings,
            registry,
            inventory,
            expiration_manager,
            rate_limiter,
            scheduler=scheduler,
            data_log_emitter=data_log_emitter,
        )

        # Shared per-org health tracker (F-169 / #547): when present, per-org
        # collection is skipped for organizations currently in backoff, AND this
        # collector reports its own per-org verdict into the tracker under the
        # SOURCE_DEVICE failure domain so device-endpoint failures engage backoff
        # even when the organization collector is healthy or disabled.
        self.org_health_tracker = org_health_tracker
        self._ssid_firewall_cutoff: ContextVar[float | None] = ContextVar(
            "ssid_firewall_cutoff", default=None
        )

        # Initialize device-specific collectors
        self.mg_collector = MGCollector(self)
        self.mr_collector = MRCollector(self)
        self.ms_collector = MSCollector(self)
        self.ms_stack_collector = MSStackCollector(self)
        self.mt_collector = MTCollector.as_subcollector(self)
        self.mv_collector = MVCollector(self)
        self.mx_collector = MXCollector(self)
        # Org-wide standalone sub-collectors (not per-device-type dispatched)
        self.mx_uplink_health_collector = MXUplinkHealthCollector(self)
        self.mx_uplink_usage_collector = MXUplinkUsageCollector(self)
        self.mx_ha_collector = MXHACollector(self)
        self.ms_power_collector = MSPowerCollector(self)

        # Map device type strings to collectors
        self._device_collectors = {
            DeviceType.MG: self.mg_collector,
            DeviceType.MR: self.mr_collector,
            DeviceType.MS: self.ms_collector,
            DeviceType.MT: self.mt_collector,
            DeviceType.MV: self.mv_collector,
            DeviceType.MX: self.mx_collector,
        }

        # serial -> exact meraki_device_up label dict (create_device_labels output).
        # Replaced atomically per-org each poll; read by apply_webhook_device_state
        # so a webhook fast-path flip (#614) can only ever write a series the poll
        # already owns (byte-identical label tuple, same collector identity/TTL).
        self._webhook_device_labels: dict[str, dict[str, str]] = {}

        # serial -> last meraki_device_status_info label dict, so a rename, move,
        # model change or status change expires the superseded series in the same
        # pass that emits its replacement (#998). Pruned per org in
        # _collect_org_devices.
        self._last_status_info_labels: dict[str, dict[str, str]] = {}

        # Ensure all subcollectors share the current API instance
        self._subcollectors_ready = True
        self._sync_subcollector_api()

    def _sync_subcollector_api(self) -> None:
        """Ensure subcollectors use the current API client."""
        for collector in self._device_collectors.values():
            collector.update_api(self.api)
        self.ms_stack_collector.update_api(self.api)
        self.mx_uplink_health_collector.update_api(self.api)
        self.mx_uplink_usage_collector.update_api(self.api)
        self.mx_ha_collector.update_api(self.api)
        self.ms_power_collector.update_api(self.api)

    def _initialize_metrics(self) -> None:
        """Initialize device metrics."""
        # Common device metrics
        self._device_up = self._create_gauge(
            DeviceMetricName.DEVICE_UP,
            "Device online status (1 = online, 0 = offline)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._device_status_info = self._create_gauge(
            DeviceMetricName.DEVICE_STATUS_INFO,
            "Device status information",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.NAME,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.STATUS,
            ],
        )

        # Memory metrics - available via system memory usage history API
        self._device_memory_used_bytes = self._create_gauge(
            DeviceMetricName.DEVICE_MEMORY_USED_BYTES,
            "Device memory used in bytes (derived from the API's binary KiB value x1024), "
            "5-min window",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.STAT,
            ],
        )

        self._device_memory_free_bytes = self._create_gauge(
            DeviceMetricName.DEVICE_MEMORY_FREE_BYTES,
            "Device memory free in bytes (derived from the API's binary KiB value x1024), "
            "5-min window",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
                LabelName.STAT,
            ],
        )

        self._device_memory_total_bytes = self._create_gauge(
            DeviceMetricName.DEVICE_MEMORY_TOTAL_BYTES,
            "Device memory total provisioned in bytes (derived from the API's binary KiB value x1024)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

        self._device_memory_usage_percent = self._create_gauge(
            DeviceMetricName.DEVICE_MEMORY_USAGE_PERCENT,
            "Device memory usage percentage (maximum from most recent interval)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SERIAL,
                LabelName.MODEL,
                LabelName.DEVICE_TYPE,
            ],
        )

    @property
    def ssid_firewall_cutoff(self) -> float | None:
        """Latest loop time for SSID firewall work, or None outside a device cycle."""
        return self._ssid_firewall_cutoff.get()

    async def _collect_impl(self) -> None:
        """Collect device metrics with parallel organization processing.

        Organizations are processed in parallel with bounded concurrency
        to significantly improve performance for multi-org deployments.
        """
        start_time = asyncio.get_running_loop().time()
        timeout = self.settings.collectors.collector_timeout
        # The manager starts its clock before admission. Reserve headroom for
        # admission and later groups, scaled down for short configured cycles.
        # This is a firewall-only cutoff, not a deadline for the other groups.
        firewall_cutoff = start_time + timeout - min(10.0, timeout / 5)
        metrics_collected = 0
        organizations_processed = 0
        api_calls_made = 0

        # Get organizations with error handling
        organizations = await self._fetch_organizations()
        if not organizations:
            logger.warning("No organizations found for device collection")
            return
        api_calls_made += 1

        logger.info(
            "Starting parallel organization processing",
            org_count=len(organizations),
            concurrency_limit=self.settings.api.concurrency_limit,
        )

        # Process organizations in parallel with bounded concurrency. Backoff
        # gating happens here (before task creation) rather than inside the
        # worker so an all-in-backoff cycle can be distinguished from a
        # genuine success (#509 frozen coordinator rule).
        skipped_backoff = 0
        with self._ssid_firewall_cutoff.set(firewall_cutoff):
            async with ManagedTaskGroup(
                name="device_collector_orgs",
                max_concurrency=self.settings.api.concurrency_limit,
            ) as group:
                for org in organizations:
                    org_id = org["id"]
                    if (
                        self.org_health_tracker is not None
                        and not self.org_health_tracker.should_collect(org_id, source=SOURCE_DEVICE)
                    ):
                        skipped_backoff += 1
                        logger.debug(
                            "Skipping device collection for organization in backoff",
                            org_id=org_id,
                            org_name=org.get("name", org_id),
                        )
                        continue
                    await group.create_task(
                        self._collect_org_devices(org_id, org.get("name", org_id)),
                        name=f"org_{org_id}",
                    )
                    organizations_processed += 1

        attempted = len(organizations) - skipped_backoff
        if (
            organizations
            and group.succeeded_count == 0
            and (group.failed_count > 0 or attempted == 0)
        ):
            raise NothingCollectedError(
                self.__class__.__name__,
                attempted=attempted,
                failed=group.failed_count,
                skipped_backoff=skipped_backoff,
            )

        # Approximate API calls (actual count may vary)
        api_calls_made += organizations_processed * 10

        # Evict MS collector timestamp caches for serials no longer seen this cycle
        self.ms_collector._evict_stale_serials(self.ms_collector._active_serials)
        # Reset MS active serials for next cycle
        self.ms_collector._active_serials = set()

        # Log collection summary
        log_metric_collection_summary(
            "DeviceCollector",
            metrics_collected=metrics_collected,
            duration_seconds=asyncio.get_event_loop().time() - start_time,
            organizations_processed=organizations_processed,
            api_calls_made=api_calls_made,
        )

    @with_error_handling(
        operation="Fetch organizations",
        continue_on_error=False,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_organizations(self) -> list[dict[str, Any]]:
        """Fetch organizations for device collection using inventory cache.

        Returns
        -------
        list[dict[str, Any]]
            List of organizations.

        Raises
        ------
        RuntimeError
            If inventory service is not configured.

        """
        if not self.inventory:
            raise RuntimeError(
                "Inventory service not configured for DeviceCollector. "
                "This is a programming error - collectors must be initialized with inventory service."
            )

        return await self.inventory.get_organizations()

    @trace_method("process.organization")
    @log_batch_operation("collect devices", batch_size=None)
    @with_error_handling(
        operation="Collect organization devices",
        apply_deadline=False,
        continue_on_error=False,
    )
    async def _collect_org_devices(self, org_id: str, org_name: str) -> None:
        """Collect device metrics for an organization.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.

        """
        # #547: report this org's device-domain verdict into the shared tracker.
        # The verdict mirrors the coordinator's raise/return accounting exactly --
        # the worker "fails" (raises CollectorError) only when the device fetch
        # fails; every normal or swallowed-error return is a device-domain success.
        # Recorded in a finally so exactly one verdict is written per org per
        # cycle, on every control-flow path, before the raise propagates.
        device_failed = False
        failure_category: ErrorCategory | None = None
        try:
            with LogContext(org_id=org_id):
                # Local device lookup map - must not be an instance attribute
                # to avoid race conditions during concurrent org processing
                device_lookup: dict[str, dict[str, Any]] = {}

                # Fetch devices with error handling
                devices = await self._fetch_devices(org_id)
                if devices is None:
                    raise CollectorError(
                        "Device fetch failed for organization",
                        ErrorCategory.API_CLIENT_ERROR,
                        {"org_id": org_id},
                    )
                if not devices:
                    logger.info("No devices found", org_id=org_id)
                    return

                # #617: gate the org-wide availabilities fetch by the
                # device_availability endpoint group. When the scheduler says the
                # group isn't due this cycle we skip the refetch entirely and let
                # the device_up/status_info series ride on their (stretched) TTL
                # rather than re-emitting them with stale/default statuses.
                availability_due = self._should_run_group(EndpointGroupName.DEVICE_AVAILABILITY)
                availabilities: list[dict[str, Any]] = []
                if availability_due:
                    # #629 / #974: the two fetch paths fail differently and both are
                    # handled here. The inventory path (always taken in production)
                    # raises on an API error, rate-limit exhaustion or timeout; the
                    # direct path (no inventory) returns None instead. Either way
                    # the failure must not cancel the other device families, and
                    # must not be written as "every device is offline".
                    # Only mark the group ran when the fetch succeeded (a list,
                    # including a successful-empty []). On failure the group is
                    # left unmarked so the scheduler spaces the retry, and
                    # availability_due is cleared so this pass skips device_up and
                    # device_status_info and those series ride their TTL.
                    # Only Exception is caught: cancellation must propagate.
                    fetched: list[dict[str, Any]] | None
                    try:
                        fetched = await self._fetch_device_availabilities(org_id)
                    except Exception as exc:
                        logger.exception("Failed to fetch device availabilities", org_id=org_id)
                        self._track_error(categorize_error(exc))
                        fetched = None
                    if fetched is None:
                        availability_due = False
                    else:
                        availabilities = fetched
                        self._mark_group_ran(EndpointGroupName.DEVICE_AVAILABILITY)

                logger.debug(
                    "Processing devices",
                    device_count=len(devices),
                    availability_count=len(availabilities),
                    availability_due=availability_due,
                )

            # Resolved TTL for the device_availability group's series (device_up,
            # status_info); None when no scheduler ⇒ tier-derived TTL applies.
            availability_ttl = self._group_ttl_seconds(EndpointGroupName.DEVICE_AVAILABILITY)

            # Create availability lookup by serial. #989: only rows that carry both a
            # serial and a status count. A device with no usable row has an unknown
            # status, which is not the same as offline: it is skipped below and its
            # device_up / status_info series expire at their TTL instead of being
            # rewritten to 0 (the F-015 rule, never emit a value from missing data).
            availability_map = {
                a["serial"]: a["status"]
                for a in availabilities
                if a.get("serial") and a.get("status")
            }

            # Networks only add names here, so a failure must not cost the device
            # state that has already been read.
            networks: list[dict[str, Any]] = []
            try:
                networks = await self._fetch_networks_for_poe(org_id)
            except Exception as exc:
                logger.exception("Failed to fetch networks for device names", org_id=org_id)
                self._track_error(categorize_error(exc))
            network_map = {n["id"]: n["name"] for n in networks}

            # Group devices by type for batch processing
            devices_by_type: dict[DeviceType, list[dict[str, Any]]] = {}

            # #614: serial -> exact meraki_device_up label tuple for THIS org,
            # rebuilt every cycle. Populated only for supported device rows (the
            # poll never emits _device_up for unsupported types, so the webhook
            # map must not either). Rebound atomically after the loop.
            org_serial_labels: dict[str, dict[str, str]] = {}

            for device in devices:
                device_type_str = self._get_device_type(device)

                # Add to device lookup map
                serial = device["serial"]
                network_id = device.get("networkId", "")
                device_lookup[serial] = {
                    # #669: MUST carry the serial. Consumers feed this dict
                    # straight into create_device_labels(), which reads
                    # device.get("serial", ""); omitting it made every
                    # lookup-matched device emit serial="" -> identical label
                    # sets -> Prometheus collapsed all APs/switches into a single
                    # aggregated series (e.g. meraki_mr_clients_connected,
                    # meraki_mr_connection_stats_*, meraki_mr_power/port_*).
                    "serial": serial,
                    "name": device.get("name", serial),
                    "model": device.get("model", "Unknown"),
                    "network_id": network_id,
                    "network_name": network_map.get(network_id, network_id),
                    "device_type": device_type_str,
                }

                # Skip unsupported device types
                if device_type_str not in DeviceType.__members__.values():
                    logger.debug(
                        "Skipping device with unsupported type",
                        serial=device["serial"],
                        model=device.get("model", "Unknown"),
                        device_type=device_type_str,
                    )
                    continue

                # Convert to enum
                device_type = DeviceType(device_type_str)

                # Add availability status to device (#989: None when the response has
                # no usable row for it; _collect_common_metrics then skips it)
                device["availability_status"] = availability_map.get(device["serial"])

                # Add network name to device data
                network_id = device.get("networkId", "")
                device["networkName"] = network_map.get(network_id, network_id)

                # Add organization info to device data
                device["orgId"] = org_id
                device["orgName"] = org_name

                # #614: record this serial's exact meraki_device_up label tuple
                # using the SAME create_device_labels call the poll uses below,
                # so a webhook flip is byte-identical to a poll write.
                org_serial_labels[serial] = create_device_labels(
                    device, org_id=org_id, org_name=org_name
                )

                # Collect common metrics
                self._collect_common_metrics(
                    device,
                    org_id,
                    org_name,
                    availability_due=availability_due,
                    availability_ttl=availability_ttl,
                )

                # Group devices by type for batch processing
                if device_type not in devices_by_type:
                    devices_by_type[device_type] = []
                devices_by_type[device_type].append(device)

            # #614: atomically rebind the serial->labels map for this org. Drop
            # any prior entries owned by THIS org (pruning removed/renetworked
            # devices) and merge in the freshly-computed set. A failed org poll
            # (early return / raise before here) leaves prior entries intact --
            # the poll still owns those series until TTL expiry.
            self._webhook_device_labels = {
                s: lbl
                for s, lbl in self._webhook_device_labels.items()
                if lbl[LabelName.ORG_ID.value] != org_id
            } | org_serial_labels

            # #998: bound the status info memo. Only the memo entry goes; a device
            # that left the inventory still expires by TTL.
            self._last_status_info_labels = {
                s: lbl
                for s, lbl in self._last_status_info_labels.items()
                if lbl[LabelName.ORG_ID.value] != org_id or s in device_lookup
            }

            # Store references for device processing
            ms_devices = devices_by_type.get(DeviceType.MS, [])

            # Process MS devices
            if ms_devices:
                spread_window = self._get_smoothing_window()
                min_delay = self.settings.api.smoothing_min_batch_delay
                max_delay = self.settings.api.smoothing_max_batch_delay
                used_fallback = False

                if self.settings.api.ms_port_status_use_org_endpoint:
                    status_result = await self.ms_collector.collect_port_statuses_by_switch(
                        org_id,
                        org_name,
                        ms_devices,
                    )
                    if status_result is False:
                        # #997: False means the SDK lacks the org endpoint. A
                        # transient failure returns None and is not answered
                        # with a call per switch.
                        used_fallback = True
                        logger.warning(
                            "Org-level switch port status endpoint unavailable; falling back to per-device status",
                            org_id=org_id,
                        )
                        # Record an attempt for MS_PORT_USAGE so a failed pass is
                        # finalised as failed; the result is not needed.
                        self._should_run_group(EndpointGroupName.MS_PORT_USAGE)
                        await self._collect_ms_per_switch_pass(
                            org_id, ms_devices, spread_window, min_delay, max_delay
                        )
                    elif status_result is None:
                        logger.warning(
                            "Org-level switch port status collection failed; "
                            "skipping the per-device fallback this cycle",
                            org_id=org_id,
                        )

                    if not used_fallback:
                        usage_devices = [
                            device
                            for device in ms_devices
                            if self.ms_collector._should_collect_port_usage(
                                device.get("serial", "")
                            )
                        ]

                        if usage_devices:
                            # Prefer the org-wide usage/PoE endpoints (2 calls per
                            # org) over the per-switch loop (~1 call per switch) -
                            # F-168. Falls back to the per-device batched loop only
                            # when the SDK lacks the org-wide endpoints.
                            usage_result = await self.ms_collector.collect_port_usage_by_switch(
                                org_id,
                                org_name,
                                usage_devices,
                            )
                            if usage_result is False:
                                await process_in_batches_with_errors(
                                    usage_devices,
                                    self.ms_collector.collect_device_port_usage_metrics,
                                    batch_size=self.settings.api.device_batch_size,
                                    delay_between_batches=self.settings.api.batch_delay,
                                    spread_over_seconds=spread_window,
                                    initial_delay=self._get_smoothing_offset(f"{org_id}:ms_usage"),
                                    min_batch_delay=min_delay,
                                    max_batch_delay=max_delay,
                                    max_concurrency=self.settings.api.concurrency_limit,
                                    item_description="MS port usage",
                                    error_context_func=lambda device: {"serial": device["serial"]},
                                    on_error=lambda error: self._track_error(
                                        categorize_error(error)
                                    ),
                                )
                else:
                    # Per-switch collection is the only path here. Gate it on both
                    # port groups (no short-circuit: each needs its attempt
                    # recorded) so it runs once per interval, not on every wake.
                    # collect() owns packet statistics only when the pass runs; on
                    # a wake where neither group is due the independent packet-stats
                    # pass below must still run, so the flag is set with the pass.
                    #
                    # Register every switch whether or not the pass runs (same as
                    # collect_port_statuses_by_switch on the org path): the
                    # end-of-cycle eviction drops the packet-stats and port-usage
                    # throttle timestamps of any serial not registered, which would
                    # make every switch due again on the next wake.
                    self.ms_collector._active_serials.update(
                        serial for device in ms_devices if (serial := device.get("serial"))
                    )
                    status_due = self._should_run_group(EndpointGroupName.MS_PORT_STATUS)
                    usage_due = self._should_run_group(EndpointGroupName.MS_PORT_USAGE)
                    if status_due or usage_due:
                        used_fallback = True
                        await self._collect_ms_per_switch_pass(
                            org_id, ms_devices, spread_window, min_delay, max_delay
                        )

                # Collect packet statistics with smoothing and interval gating
                if not used_fallback:
                    # Filter before batching: the batch helper sleeps its smoothing
                    # delays for every item it is given, due or not (#975).
                    packet_devices = [
                        device
                        for device in ms_devices
                        if self.ms_collector._should_collect_packet_stats(device.get("serial", ""))
                    ]

                    if packet_devices:
                        await process_in_batches_with_errors(
                            packet_devices,
                            self.ms_collector._collect_packet_statistics,
                            batch_size=self.settings.api.device_batch_size,
                            delay_between_batches=self.settings.api.batch_delay,
                            spread_over_seconds=spread_window,
                            # A forced run (including startup) does not wait for the offset.
                            initial_delay=(
                                0.0
                                if self._force_run
                                else self._get_smoothing_offset(f"{org_id}:ms_packets")
                            ),
                            min_batch_delay=min_delay,
                            max_batch_delay=max_delay,
                            max_concurrency=self.settings.api.concurrency_limit,
                            item_description="MS packet stats",
                            error_context_func=lambda device: {"serial": device["serial"]},
                            on_error=lambda error: self._track_error(categorize_error(error)),
                        )

            # Note: MR per-device collection has been replaced with org/network-level
            # collection for efficiency. Client counts use org-wide endpoint and
            # connection stats use network-level endpoint. See _collect_mr_specific_metrics().

            # Process other device types (MX, MG, MV)
            for device_type, type_devices in devices_by_type.items():
                # Skip MS and MR as they're handled above (for now)
                if device_type in {DeviceType.MS, DeviceType.MR}:
                    continue

                if type_devices:
                    # Process devices in batches (configurable via device_batch_size)
                    # Create a coroutine factory to avoid loop variable issues
                    def make_collect_coroutine(dt: DeviceType) -> Any:
                        async def collect_device(d: dict[str, Any]) -> None:
                            await self._collect_device_with_timeout(d, dt)

                        return collect_device

                    await process_in_batches_with_errors(
                        type_devices,
                        make_collect_coroutine(device_type),
                        batch_size=self.settings.api.device_batch_size,
                        delay_between_batches=self.settings.api.batch_delay,
                        max_concurrency=self.settings.api.concurrency_limit,
                        item_description=f"{device_type} device",
                        error_context_func=lambda device: {"serial": device["serial"]},
                        on_error=lambda error: self._track_error(categorize_error(error)),
                    )

            # Aggregate network-wide POE metrics after all switches are collected
            try:
                await self._aggregate_network_poe(org_id, org_name, devices)
            except Exception as exc:
                logger.exception("Failed to aggregate POE metrics")
                self._track_error(categorize_error(exc))

            # Collect switch port overview metrics
            try:
                await self.ms_collector.collect_port_overview(org_id, org_name)
            except Exception as exc:
                logger.exception("Failed to collect switch port overview")
                self._track_error(categorize_error(exc))

            # Collect memory metrics for all devices
            try:
                # Use base collector's memory collection
                await self.ms_collector.collect_memory_metrics(org_id, org_name, device_lookup)
            except Exception as exc:
                logger.exception("Failed to collect memory metrics")
                self._track_error(categorize_error(exc))

            # Collect MR-specific metrics. Gate on productType == "wireless" in addition
            # to the "MR"-prefixed model check so Catalyst APs (productType "wireless",
            # model "CW91xx") are not silently skipped for the org-wide MR block - #624
            # (same fix shape as the MS gate below / F-030).
            if any(
                d
                for d in devices
                if d.get("model", "").startswith(DeviceType.MR)
                or d.get("productType") == "wireless"
            ):
                # Use MR collector for all MR-specific metrics
                await self._collect_mr_specific_metrics(org_id, org_name, devices, device_lookup)

            # Collect MS-specific metrics. Gate on productType == "switch" in addition
            # to the "MS"-prefixed model check so Meraki-managed Catalyst switches
            # (productType "switch", model not prefixed "MS", e.g. "C9300-48P") are
            # not silently skipped for the org-wide MS block (STP priorities,
            # ms_stack, port overview, PSU/power-supply collector) - see F-030.
            if any(
                d
                for d in devices
                if d.get("model", "").startswith(DeviceType.MS) or d.get("productType") == "switch"
            ):
                # Use MS collector for all MS-specific metrics
                await self._collect_ms_specific_metrics(org_id, org_name, devices, device_lookup)

            # Collect MX-specific metrics
            if any(
                d
                for d in devices
                if d.get("model", "").startswith(DeviceType.MX)
                or d.get("productType") == "appliance"
            ):
                await self._collect_mx_specific_metrics(org_id, org_name, device_lookup)

            # Collect MG-specific metrics
            if any(d for d in devices if d.get("model", "").startswith(DeviceType.MG)):
                await self._collect_mg_specific_metrics(org_id, org_name, device_lookup)

            # Collect MV-specific org-wide metrics (#306)
            if any(d for d in devices if d.get("model", "").startswith(DeviceType.MV)):
                await self.mv_collector.collect_onboarding_statuses(org_id, org_name)

        except CollectorError as exc:
            device_failed = True
            failure_category = exc.category
            raise
        except Exception as e:
            logger.exception(
                "Failed to collect devices for organization",
                org_id=org_id,
                error_type=type(e).__name__,
                error=str(e),
            )
            self._track_error(categorize_error(e))
        finally:
            self._record_org_health_verdict(
                org_id, org_name, success=not device_failed, category=failure_category
            )

    def _record_org_health_verdict(
        self,
        org_id: str,
        org_name: str,
        *,
        success: bool,
        category: ErrorCategory | None = None,
    ) -> None:
        """Report this org's device-domain verdict into the shared tracker (#547).

        No-op when no tracker is wired. Runs synchronously (no await) so
        concurrent per-org workers never interleave a read-modify-write on the
        tracker's per-source counters.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        success : bool
            True to record a device-domain success for this org, False a failure.
        category : ErrorCategory | None
            Classification of the failure, when available.

        """
        if self.org_health_tracker is None:
            return
        if success:
            self.org_health_tracker.record_success(org_id, org_name, source=SOURCE_DEVICE)
        else:
            self.org_health_tracker.record_failure(
                org_id, org_name, source=SOURCE_DEVICE, category=category
            )

    async def _collect_device_with_timeout(
        self, device: dict[str, Any], device_type: DeviceType
    ) -> None:
        """Collect device metrics with timeout.

        Parameters
        ----------
        device : dict[str, Any]
            Device data.
        device_type : DeviceType
            Device type enum value.

        """
        collector = self._device_collectors.get(device_type)
        if collector:
            await collector.collect(device)
        else:
            logger.debug(
                "No collector available for device type",
                device_type=device_type,
                serial=device["serial"],
            )

    async def _collect_ms_device_with_timeout(self, device: dict[str, Any]) -> bool | None:
        """Collect MS device metrics with timeout.

        Parameters
        ----------
        device : dict[str, Any]
            Device data.

        Returns
        -------
        bool | None
            The result of ``MSCollector.collect``: ``True`` when the switch answered.

        """
        result: bool | None = await self.ms_collector.collect(device)
        return result

    async def _collect_ms_per_switch_pass(
        self,
        org_id: str,
        ms_devices: list[dict[str, Any]],
        spread_window: float | None,
        min_delay: float | None,
        max_delay: float | None,
    ) -> bool:
        """Collect port status switch by switch and close the port groups (#997).

        One ``getDeviceSwitchPortsStatuses`` call per switch feeds both the
        port-status and the port-usage families, so after a pass in which at least
        one switch answered both groups are marked ran. When none answered nothing
        is marked, and an admitted group is finalised as failed.

        Returns
        -------
        bool
            True when at least one switch answered.

        """
        results = await process_in_batches_with_errors(
            ms_devices,
            self._collect_ms_device_with_timeout,
            batch_size=self.settings.api.device_batch_size,
            delay_between_batches=self.settings.api.batch_delay,
            spread_over_seconds=spread_window,
            initial_delay=self._get_smoothing_offset(f"{org_id}:ms_devices"),
            min_batch_delay=min_delay,
            max_batch_delay=max_delay,
            max_concurrency=self.settings.api.concurrency_limit,
            item_description="MS device",
            error_context_func=lambda device: {"serial": device["serial"]},
            on_error=lambda error: self._track_error(categorize_error(error)),
        )
        answered = any(result is True for _, result in results)
        if answered:
            self._mark_group_ran(EndpointGroupName.MS_PORT_STATUS)
            self._mark_group_ran(EndpointGroupName.MS_PORT_USAGE)
        return answered

    @trace_method("collect.mr_metrics")
    async def _collect_mr_specific_metrics(
        self,
        org_id: str,
        org_name: str,
        devices: list[dict[str, Any]],
        device_lookup: dict[str, dict[str, Any]],
    ) -> None:
        """Collect MR-specific organization-wide metrics.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        devices : list[dict[str, Any]]
            All devices in the organization.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial.

        """
        try:
            # Get networks for connection stats collection
            networks: list[dict[str, Any]] = []
            if self.inventory:
                networks = await self.inventory.get_networks(org_id)

            # Collect wireless client counts (org-wide - replaces per-device getDeviceWirelessStatus)
            try:
                await self.mr_collector.collect_wireless_clients(org_id, org_name, device_lookup)
            except Exception as exc:
                logger.exception("Failed to collect wireless client counts")
                self._track_error(categorize_error(exc))

            # Collect connection stats (network-level - replaces per-device getDeviceWirelessConnectionStats)
            if networks:
                try:
                    await self.mr_collector.collect_connection_stats(
                        org_id, org_name, networks, device_lookup
                    )
                except Exception as exc:
                    logger.exception("Failed to collect MR connection stats")
                    self._track_error(categorize_error(exc))

            # Collect MR ethernet status
            try:
                await self.mr_collector.collect_ethernet_status(org_id, org_name, device_lookup)
            except Exception as exc:
                logger.exception("Failed to collect MR ethernet status")
                self._track_error(categorize_error(exc))

            # Collect MR packet loss metrics
            try:
                await self.mr_collector.collect_packet_loss(org_id, org_name, device_lookup)
            except Exception as exc:
                logger.exception("Failed to collect MR packet loss metrics")
                self._track_error(categorize_error(exc))

            # Collect MR CPU load metrics
            try:
                await self.mr_collector.collect_cpu_load(org_id, org_name, devices)
            except Exception as exc:
                logger.exception("Failed to collect MR CPU load metrics")
                self._track_error(categorize_error(exc))

            # Collect MR SSID status metrics
            try:
                await self.mr_collector.collect_ssid_status(org_id, org_name, device_lookup)
            except Exception as exc:
                logger.exception("Failed to collect MR SSID status metrics")
                self._track_error(categorize_error(exc))

            # Collect MR SSID usage metrics
            try:
                await self.mr_collector.collect_ssid_usage(org_id, org_name)
            except Exception as exc:
                logger.exception("Failed to collect MR SSID usage metrics")
                self._track_error(categorize_error(exc))

        except Exception as exc:
            logger.exception(
                "Failed to collect MR-specific metrics",
                org_id=org_id,
            )
            self._track_error(categorize_error(exc))

    @trace_method("collect.ms_metrics")
    async def _collect_ms_specific_metrics(
        self,
        org_id: str,
        org_name: str,
        devices: list[dict[str, Any]],
        device_lookup: dict[str, dict[str, Any]],
    ) -> None:
        """Collect MS-specific organization-wide metrics.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        devices : list[dict[str, Any]]
            All devices in the organization.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial.

        """
        try:
            # Collect STP metrics
            try:
                await self.ms_collector.collect_stp_priorities(org_id, org_name, device_lookup)
            except Exception as exc:
                logger.exception("Failed to collect STP priorities")
                self._track_error(categorize_error(exc))

            # Collect switch stack metrics
            try:
                networks: list[dict[str, Any]] = []
                if self.inventory:
                    networks = await self.inventory.get_networks(org_id)
                await self.ms_stack_collector.collect_for_org(org_id, org_name, networks)
            except Exception as exc:
                logger.exception("Failed to collect switch stack metrics")
                self._track_error(categorize_error(exc))

            # Collect power-supply module status (org-wide, single call)
            try:
                await self.ms_power_collector.collect_power_modules(org_id, org_name, device_lookup)
            except Exception as exc:
                logger.exception("Failed to collect MS power module statuses")
                self._track_error(categorize_error(exc))
        except Exception as exc:
            logger.exception(
                "Failed to collect MS-specific metrics",
                org_id=org_id,
            )
            self._track_error(categorize_error(exc))

    @trace_method("collect.mx_metrics")
    async def _collect_mx_specific_metrics(
        self,
        org_id: str,
        org_name: str,
        device_lookup: dict[str, dict[str, Any]],
    ) -> None:
        """Collect MX-specific organization-wide metrics.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial.

        """
        try:
            # Collect uplink statuses
            try:
                await self.mx_collector.collect_uplink_statuses(org_id, org_name, device_lookup)
            except Exception as exc:
                logger.exception("Failed to collect MX uplink statuses")
                self._track_error(categorize_error(exc))

            # Collect per-uplink WAN loss & latency (org-wide, single call)
            try:
                await self.mx_uplink_health_collector.collect_uplink_loss_latency(
                    org_id, org_name, device_lookup
                )
            except Exception as exc:
                logger.exception("Failed to collect MX uplink loss and latency")
                self._track_error(categorize_error(exc))

            # Collect per-uplink WAN bandwidth usage (org-wide, single call)
            try:
                await self.mx_uplink_usage_collector.collect_uplink_usage(
                    org_id, org_name, device_lookup
                )
            except Exception as exc:
                logger.exception("Failed to collect MX uplink usage")
                self._track_error(categorize_error(exc))

            # Collect HA / warm-spare redundancy status (org-wide, paginated)
            try:
                await self.mx_ha_collector.collect_redundancy(org_id, org_name, device_lookup)
            except Exception as exc:
                logger.exception("Failed to collect MX HA redundancy")
                self._track_error(categorize_error(exc))

            # The mx_vpn group covers BOTH the VpnStatuses call (collect) and the
            # VpnStats call (collect_vpn_stats). Evaluate the gate ONCE here and
            # thread the result into both — ``_should_run_group`` mutates the
            # scheduler's attempt clock, so a second call would read as a failed
            # retry and suppress the pair mid-cycle (#631).
            mx_vpn_due = self._should_run_group(EndpointGroupName.MX_VPN)

            # Collect VPN health metrics (point-in-time statuses)
            try:
                await self.mx_collector.vpn_collector.collect(org_id, org_name, due=mx_vpn_due)
            except Exception as exc:
                logger.exception("Failed to collect MX VPN metrics")
                self._track_error(categorize_error(exc))

            # Collect VPN history stats (usage volume + per-peer-pair latency)
            try:
                await self.mx_collector.vpn_collector.collect_vpn_stats(
                    org_id, org_name, due=mx_vpn_due
                )
            except Exception as exc:
                logger.exception("Failed to collect MX VPN stats")
                self._track_error(categorize_error(exc))

            # Collect security events (org-wide, single call per org)
            try:
                await self.mx_collector.firewall_collector.collect_org_security_events(
                    org_id, org_name
                )
            except Exception as exc:
                logger.exception("Failed to collect MX security events")
                self._track_error(categorize_error(exc))

            # Collect firewall rules (SLOW tier: per-network API calls)
            try:
                networks: list[dict[str, Any]] = []
                if self.inventory:
                    networks = await self.inventory.get_networks(org_id)
                vmx_only_by_network: dict[str, bool] = {}
                for info in device_lookup.values():
                    network_id = info.get("network_id")
                    if not network_id or info.get("device_type") not in {"MX", "Z3", "Z4"}:
                        continue
                    is_vmx = str(info.get("model") or "").upper().startswith("VMX")
                    vmx_only_by_network[network_id] = is_vmx and vmx_only_by_network.get(
                        network_id, True
                    )
                network_map = {n["id"]: n.get("name", n["id"]) for n in networks}
                async with ManagedTaskGroup(
                    name="mx_firewall_networks",
                    max_concurrency=self.settings.api.concurrency_limit,
                ) as group:
                    for network_id, vmx_only in vmx_only_by_network.items():
                        network_name = network_map.get(network_id, network_id)
                        await group.create_task(
                            self.mx_collector.firewall_collector.collect_for_network(
                                org_id, org_name, network_id, network_name, vmx_only=vmx_only
                            ),
                            name=f"fw_{network_id}",
                        )
            except Exception as exc:
                logger.exception("Failed to collect MX firewall metrics")
                self._track_error(categorize_error(exc))

        except Exception as exc:
            logger.exception(
                "Failed to collect MX-specific metrics",
                org_id=org_id,
            )
            self._track_error(categorize_error(exc))

    @trace_method("collect.mg_metrics")
    async def _collect_mg_specific_metrics(
        self,
        org_id: str,
        org_name: str,
        device_lookup: dict[str, dict[str, Any]],
    ) -> None:
        """Collect MG-specific organization-wide metrics.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]]
            Device lookup table keyed by serial.

        """
        try:
            await self.mg_collector.collect_uplink_statuses(org_id, org_name, device_lookup)
        except Exception as exc:
            logger.exception(
                "Failed to collect MG-specific metrics",
                org_id=org_id,
            )
            self._track_error(categorize_error(exc))

    def _get_device_type(self, device: dict[str, Any]) -> str:
        """Get device type from device model.

        Parameters
        ----------
        device : dict[str, Any]
            Device data.

        Returns
        -------
        str
            Device type string (e.g., "MS", "MR", "MX").

        """
        model = device.get("model", "")
        device_type_str = model[:2] if len(model) >= 2 else "Unknown"

        # If device type based on the model isn't supported, use the product type instead
        if device_type_str not in DeviceType.__members__.values():
            # Try mapping it using the product type instead
            product_type = device.get("productType", "")
            match product_type:
                case "switch":
                    logger.debug("Overriding the device type", device_type_str=DeviceType.MS)
                    device_type_str = DeviceType.MS
                case "appliance":
                    logger.debug("Overriding the device type", device_type_str=DeviceType.MX)
                    device_type_str = DeviceType.MX
                case "wireless":
                    logger.debug("Overriding the device type", device_type_str=DeviceType.MR)
                    device_type_str = DeviceType.MR

        return device_type_str

    def _collect_common_metrics(
        self,
        device: dict[str, Any],
        org_id: str,
        org_name: str,
        *,
        availability_due: bool = True,
        availability_ttl: float | None = None,
    ) -> None:
        """Collect common device metrics.

        Parameters
        ----------
        device : dict[str, Any]
            Device data with status_info added.
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        availability_due : bool
            When False the device_availability endpoint group was gated out this
            cycle (#617); the availability-derived series (``meraki_device_up``,
            ``meraki_device_status_info``) are left to ride on their TTL rather
            than being re-emitted with stale/default statuses. A device whose
            ``availability_status`` is None (no row in the response, #989) is
            skipped the same way.
        availability_ttl : float | None
            Resolved per-series TTL for the device_availability group, forwarded
            to the availability-derived ``_set_metric`` calls (#617 §1f). ``None``
            ⇒ the tier-derived TTL applies.

        """
        availability_status = device.get("availability_status")

        # Create standard device labels (ID-only; see label_helpers.py, #534)
        labels = create_device_labels(device, org_id=org_id, org_name=org_name)

        # meraki_device_status_info keeps `name` as its designated device-name
        # carrier (docs/stability.md) even though create_device_labels() no
        # longer emits it, so it's supplied here as an explicit extra label.
        device_name = device.get("name", device.get("serial", ""))

        # Availability-derived series are emitted only when the device_availability
        # group ran this cycle; otherwise they survive on their TTL (#617). #989: a
        # device with no availability row (status None) is skipped the same way, so
        # an empty or partial response never reads as a fleet-wide outage.
        if availability_due and availability_status is not None:
            # Device up/down status
            is_online = 1 if availability_status == DeviceStatus.ONLINE else 0
            self._set_metric_value(
                "_device_up",
                labels,
                is_online,
                ttl_seconds=availability_ttl,
            )

            # Device status info metric
            status_labels = create_device_labels(
                device,
                org_id=org_id,
                org_name=org_name,
                name=device_name,
                status=availability_status,
            )
            # #998: status, name, model and network are all labels, so any change
            # leaves the previous series behind. Expire it in this pass (through
            # the helper, so its tracking entry goes with it).
            serial = device.get("serial", "")
            previous_status_labels = self._last_status_info_labels.get(serial)
            if previous_status_labels is not None and previous_status_labels != status_labels:
                self._expire_metric_series(
                    self._device_status_info,
                    previous_status_labels,
                    DeviceMetricName.DEVICE_STATUS_INFO.value,
                )
            self._set_metric_value(
                "_device_status_info",
                status_labels,
                1,
                ttl_seconds=availability_ttl,
            )
            self._last_status_info_labels[serial] = dict(status_labels)

        # Uptime
        if "uptimeInSeconds" in device:
            self._set_metric_value(
                "_device_uptime",
                labels,
                device["uptimeInSeconds"],
            )

    def apply_webhook_device_state(self, serial: str, up: bool) -> bool:
        """Fast-path flip of ``meraki_device_up`` from a webhook event (#614).

        The webhook is a fast-path *hint*: the MEDIUM poll
        (``_process_org_devices`` → ``device_availability`` group) remains the
        sole source of truth and re-asserts every series each cycle, so this can
        only *accelerate* a DOWN transition the poll would have made — never
        create a novel/relabelled series and never win a permanent disagreement.

        The flip goes through :meth:`_set_metric` on the DeviceCollector so it is
        indistinguishable from a poll write: (a) the expiration tracking key is
        ``(collector_name, metric_name, frozen_labels)`` with
        ``collector_name="DeviceCollector"``, so the write *refreshes* the
        existing tracked series rather than creating a parallel entry; (b) it
        forwards the same ``device_availability`` group TTL the poll uses so the
        flipped series expires/refreshes identically to a poll-written one. The
        label tuple comes from ``self._webhook_device_labels``, populated by the
        poll via the same ``create_device_labels`` call, so it is byte-identical
        to the poll's own — no duplicate series can be minted.

        ``meraki_device_status_info`` is deliberately NOT touched (its ``status``
        label needs the stale-series removal dance); a transient
        ``device_up=0`` while ``status_info{status="online"}=1`` is accepted
        until the next poll reconverges both.

        Thread-safety: no lock. ``process_webhook`` and the poll's map rebind
        both run as synchronous code on the event loop thread (SDK calls go via
        ``asyncio.to_thread`` but metric writes / the map rebuild do not), so
        cooperative scheduling serializes them. The map is maintained by
        single-assignment rebind (never in-place mutation), so even if
        ``process_webhook`` moved off-loop a reader would see the old or new
        dict — both valid — and ``Gauge.set`` is itself thread-safe.

        Parameters
        ----------
        serial : str
            Device serial from the webhook payload (attacker-influenced when
            ``require_secret=false``; the unknown-serial no-op is the guard).
        up : bool
            ``True`` to mark the device up (``meraki_device_up=1``), ``False``
            to mark it down (``0``). v1 webhooks only ever pass ``False``
            (DOWN-only); the ``True`` path ships for a future verified recovery
            alert type.

        Returns
        -------
        bool
            ``True`` if the serial is poll-known and the flip was applied;
            ``False`` (no-op) for an unknown/never-polled serial.

        """
        labels = self._webhook_device_labels.get(serial)
        if labels is None:
            return False
        self._set_metric(
            self._device_up,
            labels,
            1.0 if up else 0.0,
            DeviceMetricName.DEVICE_UP.value,
            ttl_seconds=self._group_ttl_seconds(EndpointGroupName.DEVICE_AVAILABILITY),
        )
        return True

    async def _fetch_networks_for_poe(self, org_id: str) -> list[dict[str, Any]]:
        """Fetch networks for POE aggregation via the shared inventory cache.

        Going through inventory ensures the configured network filter is
        applied and that the per-org network list is fetched at most once
        per cache TTL.

        Parameters
        ----------
        org_id : str
            Organization ID.

        Returns
        -------
        list[dict[str, Any]]
            List of networks (filtered by the configured NetworkFilter).

        """
        if self.inventory is None:
            raise RuntimeError(
                "Inventory service not configured for DeviceCollector. "
                "POE aggregation requires inventory to apply the network filter."
            )
        with LogContext(org_id=org_id):
            return await self.inventory.get_networks(org_id)

    async def _aggregate_network_poe(
        self, org_id: str, org_name: str, devices: list[dict[str, Any]]
    ) -> None:
        """Aggregate POE metrics at the network level.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        devices : list[dict[str, Any]]
            All devices in the organization.

        """
        try:
            # Get network names
            networks = await self._fetch_networks_for_poe(org_id)
            network_map = {n["id"]: n["name"] for n in networks}

            # Group switches by network
            network_switches: dict[str, list[str]] = {}
            for device in devices:
                if self._get_device_type(device) == DeviceType.MS:
                    network_id = device.get("networkId", "")
                    if network_id:
                        if network_id not in network_switches:
                            network_switches[network_id] = []
                        network_switches[network_id].append(device["serial"])

            # Calculate total POE per network
            for network_id, switch_serials in network_switches.items():
                total_poe = 0.0
                for serial in switch_serials:
                    # Get the current value from the metric
                    try:
                        # Find the switch in devices list to verify it exists
                        _ = next(d for d in devices if d["serial"] == serial)

                        # Get the POE value from the already collected metric
                        # The metric is indexed by serial, name, model, and network_id
                        for metric_sample in self.ms_collector._switch_poe_total_power._samples():
                            labels = metric_sample[1]
                            if (
                                labels.get("serial") == serial
                                and labels.get("network_id") == network_id
                            ):
                                total_poe += metric_sample[2]  # Add the value
                                break

                    except StopIteration:
                        logger.debug("Switch not found in devices list", serial=serial)
                        continue
                    except Exception:
                        logger.debug(
                            "Failed to get POE data for switch",
                            serial=serial,
                        )
                        continue

                # Set network-wide POE metric (ID-only labels, #534: org_name/
                # network_name dropped, join via meraki_org_info/meraki_network_info)
                network_name = network_map.get(network_id, network_id)
                self._set_metric(
                    self.ms_collector._switch_poe_network_total,
                    {
                        "org_id": org_id,
                        "network_id": network_id,
                    },
                    total_poe,
                )

                logger.debug(
                    "Set network POE total",
                    network_id=network_id,
                    network_name=network_name,
                    total_poe=total_poe,
                    switch_count=len(switch_serials),
                )

        except Exception as exc:
            logger.exception(
                "Failed to aggregate network POE metrics",
                org_id=org_id,
            )
            self._track_error(categorize_error(exc))

    @with_error_handling(
        operation="Fetch devices",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_devices(self, org_id: str) -> list[dict[str, Any]] | None:
        """Fetch devices for an organization using inventory cache.

        Parameters
        ----------
        org_id : str
            Organization ID.

        Returns
        -------
        list[dict[str, Any]] | None
            List of devices or None on error.

        Raises
        ------
        RuntimeError
            If inventory service is not configured.

        """
        if not self.inventory:
            raise RuntimeError(
                "Inventory service not configured for DeviceCollector. "
                "This is a programming error - collectors must be initialized with inventory service."
            )

        self._track_api_call("getOrganizationDevices")
        return await self.inventory.get_devices(org_id)

    async def _fetch_device_availabilities(self, org_id: str) -> list[dict[str, Any]] | None:
        """Fetch device availabilities for an organization.

        Uses inventory cache if available (1-min TTL), otherwise falls back to direct API call.

        Parameters
        ----------
        org_id : str
            Organization ID.

        Returns
        -------
        list[dict[str, Any]] | None
            List of device availabilities or None on error.

        """
        if self.inventory:
            logger.debug("Using inventory cache for device availabilities", org_id=org_id)
            return await self.inventory.get_device_availabilities(org_id)

        # Fallback to direct API call
        result = await self._fetch_device_availabilities_direct(org_id)
        return cast(list[dict[str, Any]] | None, result)

    @log_api_call("getOrganizationDevicesAvailabilities")
    @with_error_handling(
        operation="Fetch device availabilities",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_device_availabilities_direct(self, org_id: str) -> list[dict[str, Any]] | None:
        """Fetch device availabilities directly from API (fallback when inventory unavailable).

        Parameters
        ----------
        org_id : str
            Organization ID.

        Returns
        -------
        list[dict[str, Any]] | None
            List of device availabilities or None on error.

        """
        with LogContext(org_id=org_id):
            availabilities = await facade_for(self).call(
                "getOrganizationDevicesAvailabilities",
                self.api.organizations.getOrganizationDevicesAvailabilities,
                org_id,
                total_pages="all",
            )
            availabilities = validate_response_format(
                availabilities, expected_type=list, operation="getOrganizationDevicesAvailabilities"
            )
            return cast(list[dict[str, Any]], availabilities)
