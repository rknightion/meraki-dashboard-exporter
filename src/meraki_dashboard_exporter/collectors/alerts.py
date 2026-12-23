"""Meraki assurance alerts collector."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, ClassVar, cast

from ..core.api_facade import facade_for
from ..core.batch_processing import process_in_batches_with_errors
from ..core.collector import MetricCollector
from ..core.constants import AlertMetricName
from ..core.error_handling import (
    ErrorCategory,
    NothingCollectedError,
    validate_response_format,
    with_error_handling,
)
from ..core.label_helpers import create_network_labels
from ..core.logging import get_logger
from ..core.logging_decorators import log_api_call, log_batch_operation
from ..core.logging_helpers import LogContext, log_metric_collection_summary
from ..core.metrics import LabelName
from ..core.registry import register_collector
from ..core.scheduler import EndpointGroup, EndpointGroupName

if TYPE_CHECKING:
    from meraki import DashboardAPI
    from prometheus_client import CollectorRegistry

    from ..core.config import Settings
    from ..core.metric_expiration import MetricExpirationManager
    from ..core.org_health import OrgHealthTracker
    from ..services.inventory import OrganizationInventory

logger = get_logger(__name__)


@register_collector
class AlertsCollector(MetricCollector):
    """Collector for Meraki assurance alerts."""

    # Scheduler endpoint groups (#617 §2, MEDIUM tier). ``alerts_assurance``
    # (pri1) covers the org-wide getOrganizationAssuranceAlerts fetch; cost is
    # ~1 page. ``alerts_sensor_overview`` (pri2) is one call per sensor network.
    endpoint_groups: ClassVar[tuple[EndpointGroup, ...]] = (
        EndpointGroup(
            name=EndpointGroupName.ALERTS_ASSURANCE,
            priority=1,
            floor_seconds=300,
            cost_fn=lambda shape: 1.0,
        ),
        EndpointGroup(
            name=EndpointGroupName.ALERTS_SENSOR_OVERVIEW,
            priority=2,
            floor_seconds=300,
            cost_fn=lambda shape: float(shape.sensor_network_count),
        ),
    )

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
        """Initialize alerts collector."""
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

        # Shared per-org health tracker (F-169): when present, per-org collection is
        # skipped for organizations currently in backoff. Gating consumer only -- the
        # tracker is owned/updated by OrganizationCollector.
        self.org_health_tracker = org_health_tracker

        # Label keys emitted on the previous successful pass, per org (#992). A key
        # that is absent from the next successful response is written once as 0 so
        # a resolved alert reads 0 instead of freezing at its last count until TTL.
        self._seen_alert_keys: dict[str, set[tuple[str, str, str, str, str]]] = {}
        self._seen_alert_network_ids: dict[str, set[str]] = {}
        self._seen_health_alert_keys: dict[str, set[tuple[str, str, str]]] = {}

    def _initialize_metrics(self) -> None:
        """Initialize alert metrics."""
        # Active alerts count by various dimensions
        self._alerts_active = self._create_gauge(
            AlertMetricName.ALERTS_ACTIVE,
            "Number of active Meraki assurance alerts",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.ALERT_TYPE,
                LabelName.CATEGORY_TYPE,
                LabelName.SEVERITY,
                LabelName.DEVICE_TYPE,
            ],
        )

        # Total alerts by severity (simpler metric for quick dashboards)
        self._alerts_by_severity = self._create_gauge(
            AlertMetricName.ALERTS_BY_SEVERITY,
            "Number of active alerts by severity",
            labelnames=[LabelName.ORG_ID, LabelName.SEVERITY],
        )

        # Alerts by network (for network-level overview)
        self._alerts_by_network = self._create_gauge(
            AlertMetricName.ALERTS_BY_NETWORK,
            "Number of active alerts per network",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        # Sensor alerts by metric type
        self._sensor_alerts_total = self._create_gauge(
            AlertMetricName.SENSOR_ALERTS_COUNT,
            "Number of sensor alerts in the last hour by metric type",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.METRIC,
            ],
        )

        # Network health alerts (Phase 4.1)
        self._network_health_alerts_total = self._create_gauge(
            AlertMetricName.NETWORK_HEALTH_ALERTS,
            "Number of active network health alerts by category and severity",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.CATEGORY,
                LabelName.SEVERITY,
            ],
        )

    async def _get_organizations(self) -> list[dict[str, Any]]:
        """Get organizations from inventory cache or direct API.

        Uses inventory cache if available, otherwise falls back to direct API call.

        Returns
        -------
        list[dict[str, Any]]
            List of organization data.

        """
        if not self.inventory:
            logger.debug("Inventory not available, fetching organizations directly")
            return await self._fetch_organizations_direct() or []
        return await self.inventory.get_organizations()

    async def _get_networks(self, org_id: str) -> list[dict[str, Any]]:
        """Get networks for an organization from inventory cache or direct API.

        Uses inventory cache if available, otherwise falls back to direct API call.

        Parameters
        ----------
        org_id : str
            Organization ID.

        Returns
        -------
        list[dict[str, Any]]
            List of network data.

        """
        if not self.inventory:
            logger.debug("Inventory not available, fetching networks directly", org_id=org_id)
            return await self._fetch_networks_direct(org_id) or []
        return await self.inventory.get_networks(org_id)

    def _org_in_backoff(self, org_id: str) -> bool:
        """Return True if the org is currently backed off and should be skipped.

        Backward compatible: when no tracker is wired in (``None``) collection
        always proceeds (F-169).

        Parameters
        ----------
        org_id : str
            Organization ID.

        Returns
        -------
        bool
            True when the shared tracker says this org should NOT be collected.

        """
        return self.org_health_tracker is not None and not self.org_health_tracker.should_collect(
            org_id
        )

    async def _collect_impl(self) -> None:
        """Collect alert metrics."""
        start_time = time.time()
        metrics_collected = 0
        api_calls_made = 0

        # Get organizations from cache or API
        orgs_data = await self._get_organizations()
        if not orgs_data:
            logger.warning("No organizations found for alerts collection")
            return
        # Only count as API call if we didn't use cache
        if not self.inventory:
            api_calls_made += 1

        # Build org mapping
        if self.settings.meraki.org_id:
            org_ids = [self.settings.meraki.org_id]
            org_names = {self.settings.meraki.org_id: orgs_data[0].get("name", "configured_org")}
        else:
            org_ids = [org["id"] for org in orgs_data]
            org_names = {org["id"]: org.get("name", "unknown") for org in orgs_data}

        # Pre-filter orgs currently in backoff so an all-in-backoff cycle can't
        # masquerade as success (#509 / F-169).
        skipped_backoff = 0
        attempted_org_ids: list[str] = []
        for org_id in org_ids:
            if self._org_in_backoff(org_id):
                logger.debug(
                    "Skipping alert collection for organization in backoff",
                    org_id=org_id,
                    org_name=org_names.get(org_id, "unknown"),
                )
                skipped_backoff += 1
                continue
            attempted_org_ids.append(org_id)

        # Assurance alerts (getOrganizationAssuranceAlerts). Scheduler-gated as
        # the ``alerts_assurance`` group (#617 §2): when the group is not yet due
        # the whole per-org assurance fan-out is skipped this heartbeat.
        if self._should_run_group(EndpointGroupName.ALERTS_ASSURANCE):
            # Collect alerts for each organization (bounded concurrency)
            org_results = await process_in_batches_with_errors(
                attempted_org_ids,
                lambda org_id: self._collect_org_alerts(org_id, org_names.get(org_id, "unknown")),
                batch_size=self.settings.api.network_batch_size,
                delay_between_batches=self.settings.api.batch_delay,
                max_concurrency=self.settings.api.concurrency_limit,
                item_description="organization alerts",
                error_context_func=lambda org_id: {
                    "org_id": org_id,
                    "org_name": org_names.get(org_id, "unknown"),
                },
            )

            # Count successful collections
            for _, result in org_results:
                if not isinstance(result, Exception):
                    api_calls_made += 1

            org_failures = sum(1 for _, r in org_results if isinstance(r, Exception))
            org_successes = len(org_results) - org_failures
            if org_ids and org_successes == 0 and (org_failures > 0 or not attempted_org_ids):
                raise NothingCollectedError(
                    self.__class__.__name__,
                    attempted=len(attempted_org_ids),
                    failed=org_failures,
                    skipped_backoff=skipped_backoff,
                )

            # Record a successful assurance cycle so the gate throttles the next.
            self._mark_group_ran(EndpointGroupName.ALERTS_ASSURANCE)

        # Collect sensor alerts for networks with MT sensors. Scheduler-gated as
        # the ``alerts_sensor_overview`` group (#617 §2): the whole per-sensor-net
        # fan-out is skipped this heartbeat when the group is not yet due.
        # Only query networks that actually have sensor devices (reduces API calls).
        # Network health alerts no longer need a separate network list here: they
        # are derived from the org-wide getOrganizationAssuranceAlerts response
        # already fetched above in _collect_org_alerts (F-064 / issue #273), which
        # also drops the getNetworkHealthAlerts fan-out this loop used to build.
        if self._should_run_group(EndpointGroupName.ALERTS_SENSOR_OVERVIEW):
            sensor_networks = []
            for org_id in org_ids:
                # Skip sensor-alert fan-out for orgs in backoff too (F-169).
                if self._org_in_backoff(org_id):
                    continue
                if self.inventory:
                    # Use filtered network list (only networks with sensors)
                    org_sensor_networks = await self.inventory.get_networks_with_device_types(
                        org_id, ["sensor"]
                    )
                else:
                    # Fallback: get all networks (can't filter without inventory)
                    org_sensor_networks = await self._get_networks(org_id) or []
                    if org_sensor_networks:
                        api_calls_made += 1

                # Add org info to networks
                for network in org_sensor_networks:
                    network["orgId"] = org_id
                    network["orgName"] = org_names.get(org_id, org_id)
                sensor_networks.extend(org_sensor_networks)

            # Collect sensor alerts only for networks with sensors
            sensor_successes = 0
            if sensor_networks:
                logger.debug(
                    "Collecting sensor alerts for filtered networks",
                    networks_with_sensors=len(sensor_networks),
                )
                sensor_results = await process_in_batches_with_errors(
                    sensor_networks,
                    self._collect_network_sensor_alerts,
                    batch_size=self.settings.api.network_batch_size,
                    delay_between_batches=self.settings.api.batch_delay,
                    max_concurrency=self.settings.api.concurrency_limit,
                    item_description="sensor alert network",
                    error_context_func=lambda network: {
                        "org_id": network.get("orgId"),
                        "network_id": network.get("id"),
                        "network_name": network.get("name"),
                    },
                )

                # Count successful sensor alert collections
                sensor_successes = sum(
                    1 for _, result in sensor_results if not isinstance(result, Exception)
                )
                api_calls_made += sensor_successes

            # One answer is enough to advance the clock, and so is having no sensor
            # network to ask. When every network failed the group has not run.
            if sensor_networks and sensor_successes == 0:
                self._mark_group_failed(EndpointGroupName.ALERTS_SENSOR_OVERVIEW)
            else:
                self._mark_group_ran(EndpointGroupName.ALERTS_SENSOR_OVERVIEW)

        # Log collection summary
        duration = time.time() - start_time
        log_metric_collection_summary(
            "AlertsCollector",
            metrics_collected=metrics_collected,  # This would need to be tracked
            duration_seconds=duration,
            organizations_processed=len(org_ids),
            api_calls_made=api_calls_made,
        )

    @log_api_call("getOrganization")
    @with_error_handling(
        operation="Fetch organizations",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_organizations_direct(self) -> list[dict[str, Any]] | None:
        """Fetch organizations directly from API (fallback when inventory unavailable).

        Returns
        -------
        list[dict[str, Any]] | None
            List of organizations or None on error.

        """
        if self.settings.meraki.org_id:
            org = await facade_for(self).call(
                "getOrganization",
                self.api.organizations.getOrganization,
                self.settings.meraki.org_id,
            )
            org = validate_response_format(org, expected_type=dict, operation="getOrganization")
            return [cast(dict[str, Any], org)]
        else:
            orgs = await facade_for(self).call(
                "getOrganizations", self.api.organizations.getOrganizations
            )
            orgs = validate_response_format(orgs, expected_type=list, operation="getOrganizations")
            return cast(list[dict[str, Any]], orgs)

    @log_api_call("getOrganizationAssuranceAlerts")
    @with_error_handling(
        operation="Collect organization alerts",
        continue_on_error=False,
        error_category=ErrorCategory.API_NOT_AVAILABLE,
    )
    async def _collect_org_alerts(self, org_id: str, org_name: str) -> None:
        """Collect alerts for a specific organization.

        Note: the org-health-backoff gate has moved to ``_collect_impl`` (#509)
        so an all-orgs-in-backoff cycle is visible to the coordinator's failure
        accounting; this method no longer re-checks it.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.

        """
        with LogContext(org_id=org_id, org_name=org_name):
            # Get all active alerts
            alerts = await facade_for(self).call(
                "getOrganizationAssuranceAlerts",
                self.api.organizations.getOrganizationAssuranceAlerts,
                org_id,
                total_pages="all",
                # Endpoint max is 300 (SDK default is 30) -- requesting the max
                # cuts page count ~10x per cycle at scale (#548).
                perPage=300,
            )
            alerts = validate_response_format(
                alerts, expected_type=list, operation="getOrganizationAssuranceAlerts"
            )

            # NB: do NOT clear the gauges here. Organizations are processed
            # concurrently (process_in_batches_with_errors in _collect_impl), sharing
            # one gauge instance per metric, so a blanket clear would wipe every other
            # org's series mid-cycle (same reasoning as mx_ha.py/mg.py). Label
            # combinations that resolved since the last successful pass are instead
            # written once as 0 in _process_alerts (#992); a failed fetch raised above
            # and never reaches that step, so it writes nothing (F-015).

            allowed_network_ids = (
                await self.inventory.get_allowed_network_ids(org_id)
                if self.inventory is not None
                else None
            )

            if not alerts:
                # A successful empty response is a real zero: fall through so the
                # by-severity buckets and every previously emitted key read 0 (#992).
                logger.debug("No active alerts", org_id=org_id)

            # Process alerts and aggregate counts
            self._process_alerts(alerts, org_id, org_name, allowed_network_ids)

    @log_batch_operation("process alerts")
    def _process_alerts(
        self,
        alerts: list[dict[str, Any]],
        org_id: str,
        org_name: str,
        allowed_network_ids: set[str] | None = None,
    ) -> None:
        """Process alert data and update metrics.

        Also derives per-network health-alert counts (category/severity) from this
        same org-wide response instead of a separate per-network call, replacing the
        deprecated ``getNetworkHealthAlerts`` loop (F-064 / issue #273).

        Parameters
        ----------
        alerts : list[dict[str, Any]]
            List of alert data
        org_id : str
            Organization ID
        org_name : str
            Organization name
        allowed_network_ids : set[str] | None
            Network IDs that pass the configured NetworkFilter, or None when no
            filter is active (accept every row). Applied to *every* per-network
            aggregation below -- active alerts, by-severity, by-network, and the
            derived health-alert metric -- so no ``meraki_*_alert*`` series is
            emitted for a network excluded by the filter (F-173). Alerts with no
            network (org-wide, ``network.id`` absent) are dropped under an active
            filter, mirroring the row-filter pattern in devices/mx_ha.py /
            devices/mg.py.

        """
        # Composite keys are ID-only (issue #534, Option B): org_name/network_name
        # are no longer part of any emitted label set, so they are dropped from
        # these aggregation keys too -- they'd otherwise be dead weight. The
        # network_name/org_name join happens downstream via meraki_org_info /
        # meraki_network_info (NI-1, lane A).
        # Per-series TTL for the assurance group so a slow-polled (stretched)
        # cadence does not let these series flap between cycles (#617 §1f).
        ttl = self._group_ttl_seconds(EndpointGroupName.ALERTS_ASSURANCE)

        alert_counts: dict[tuple[str, str, str, str, str], int] = {}
        severity_counts = {"critical": 0, "warning": 0, "informational": 0, "other": 0}
        network_counts: dict[str, int] = {}
        health_alert_counts: dict[tuple[str, str, str], int] = {}

        for alert in alerts:
            # Skip dismissed or resolved alerts
            if alert.get("dismissedAt") or alert.get("resolvedAt"):
                continue

            # Extract alert details
            alert_type = alert.get("type", "unknown")
            category_type = alert.get("categoryType", "unknown")
            severity = alert.get("severity", "unknown")
            device_type = alert.get("deviceType", "none")  # Can be null for org-wide alerts

            network = alert.get("network", {})
            network_id = network.get("id", "unknown")

            # Skip alert rows whose network is outside the configured
            # NetworkFilter so no meraki_*_alert* series is emitted for an
            # excluded network (F-173). None => no filter active, accept all.
            if allowed_network_ids is not None and network_id not in allowed_network_ids:
                continue

            # Create composite key for aggregation
            key = (
                network_id,
                alert_type,
                category_type,
                severity,
                device_type or "none",  # Handle null device types
            )

            # Count alerts by composite key
            alert_counts[key] = alert_counts.get(key, 0) + 1

            # Count by severity, bucketing any unrecognized value into "other" so
            # by-severity totals still reconcile with the overall alert count
            # instead of silently dropping unknown severities (issue #524).
            severity_bucket = severity if severity in severity_counts else "other"
            severity_counts[severity_bucket] += 1

            # Count by network
            network_counts[network_id] = network_counts.get(network_id, 0) + 1

            # Count by network/category/severity for the derived health-alert metric.
            # Rows outside the configured NetworkFilter were already skipped above
            # (F-173), so every row reaching here belongs to an allowed network.
            health_key = (network_id, category_type, severity)
            health_alert_counts[health_key] = health_alert_counts.get(health_key, 0) + 1

        # Set metrics for active alerts. Routed through self._set_metric (rather than
        # raw .labels().set()) so the metric expiration manager tracks every label
        # combination and reaps series for alerts that have since resolved (F-059).
        seen_alert_keys = self._seen_alert_keys.setdefault(org_id, set())
        for stale_key in seen_alert_keys - alert_counts.keys():
            if allowed_network_ids is not None and stale_key[0] not in allowed_network_ids:
                continue  # F-173: no series for a network the filter now excludes
            self._set_metric(
                self._alerts_active,
                {
                    "org_id": org_id,
                    "network_id": stale_key[0],
                    "alert_type": stale_key[1],
                    "category_type": stale_key[2],
                    "severity": stale_key[3],
                    "device_type": stale_key[4],
                },
                0,
                AlertMetricName.ALERTS_ACTIVE.value,
                ttl_seconds=ttl,
            )
        for key, count in alert_counts.items():
            (
                network_id,
                alert_type,
                category_type,
                severity,
                device_type,
            ) = key

            self._set_metric(
                self._alerts_active,
                {
                    "org_id": org_id,
                    "network_id": network_id,
                    "alert_type": alert_type,
                    "category_type": category_type,
                    "severity": severity,
                    "device_type": device_type,
                },
                count,
                AlertMetricName.ALERTS_ACTIVE.value,
                ttl_seconds=ttl,
            )

        # Set severity summary metrics
        for severity, count in severity_counts.items():
            self._set_metric(
                self._alerts_by_severity,
                {
                    "org_id": org_id,
                    "severity": severity,
                },
                count,
                AlertMetricName.ALERTS_BY_SEVERITY.value,
                ttl_seconds=ttl,
            )

        seen_alert_keys.clear()
        seen_alert_keys.update(alert_counts.keys())

        # Set network summary metrics
        seen_network_ids = self._seen_alert_network_ids.setdefault(org_id, set())
        for stale_network_id in seen_network_ids - network_counts.keys():
            if allowed_network_ids is not None and stale_network_id not in allowed_network_ids:
                continue
            self._set_metric(
                self._alerts_by_network,
                {
                    "org_id": org_id,
                    "network_id": stale_network_id,
                },
                0,
                AlertMetricName.ALERTS_BY_NETWORK.value,
                ttl_seconds=ttl,
            )
        for network_id, count in network_counts.items():
            self._set_metric(
                self._alerts_by_network,
                {
                    "org_id": org_id,
                    "network_id": network_id,
                },
                count,
                AlertMetricName.ALERTS_BY_NETWORK.value,
                ttl_seconds=ttl,
            )

        seen_network_ids.clear()
        seen_network_ids.update(network_counts.keys())

        # Set derived network health alert metrics (replaces the deprecated
        # per-network getNetworkHealthAlerts loop, see F-064 / issue #273).
        seen_health_keys = self._seen_health_alert_keys.setdefault(org_id, set())
        for stale_network_id, stale_category, stale_severity in (
            seen_health_keys - health_alert_counts.keys()
        ):
            if allowed_network_ids is not None and stale_network_id not in allowed_network_ids:
                continue
            self._set_metric(
                self._network_health_alerts_total,
                {
                    "org_id": org_id,
                    "network_id": stale_network_id,
                    "category": stale_category,
                    "severity": stale_severity,
                },
                0,
                AlertMetricName.NETWORK_HEALTH_ALERTS.value,
                ttl_seconds=ttl,
            )
        for (network_id, category, severity), count in health_alert_counts.items():
            self._set_metric(
                self._network_health_alerts_total,
                {
                    "org_id": org_id,
                    "network_id": network_id,
                    "category": category,
                    "severity": severity,
                },
                count,
                AlertMetricName.NETWORK_HEALTH_ALERTS.value,
                ttl_seconds=ttl,
            )
        seen_health_keys.clear()
        seen_health_keys.update(health_alert_counts.keys())

        logger.debug(
            "Collected alert metrics",
            org_id=org_id,
            org_name=org_name,
            total_alerts=len(alerts),
            active_alerts=sum(alert_counts.values()),
            severity_breakdown=severity_counts,
            affected_networks=len(network_counts),
            health_alert_categories=len(health_alert_counts),
        )

    @log_api_call("getOrganizationNetworks")
    @with_error_handling(
        operation="Fetch networks",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_networks_direct(self, org_id: str) -> list[dict[str, Any]] | None:
        """Fetch networks directly from API (fallback when inventory unavailable).

        Even on this fallback path the configured NetworkFilter is applied
        so excluded networks do not leak into alert collection when the
        inventory service is missing.

        Parameters
        ----------
        org_id : str
            Organization ID.

        Returns
        -------
        list[dict[str, Any]] | None
            List of networks (filtered) or None on error.

        """
        networks = await facade_for(self).call(
            "getOrganizationNetworks",
            self.api.organizations.getOrganizationNetworks,
            org_id,
            total_pages="all",
        )
        networks = validate_response_format(
            networks, expected_type=list, operation="getOrganizationNetworks"
        )
        networks_list = cast(list[dict[str, Any]], networks)

        nf_settings = self.settings.network_filter
        if nf_settings.is_active:
            from ..core.network_filter import NetworkFilter

            networks_list = NetworkFilter(nf_settings).apply(networks_list)
        return networks_list

    @log_api_call("getNetworkSensorAlertsOverviewByMetric")
    @with_error_handling(
        operation="Collect network sensor alerts",
        # Raise, so that the batch in _collect_impl sees which networks failed.
        continue_on_error=False,
        error_category=ErrorCategory.API_NOT_AVAILABLE,
    )
    async def _collect_network_sensor_alerts(self, network: dict[str, Any]) -> None:
        """Collect sensor alerts for a specific network.

        Parameters
        ----------
        network : dict[str, Any]
            Network data with org info.

        """
        network_id = network["id"]
        network_name = network.get("name", network_id)
        org_id = network.get("orgId", "")
        org_name = network.get("orgName", org_id)

        # Per-series TTL for the sensor-overview group (#617 §1f).
        ttl = self._group_ttl_seconds(EndpointGroupName.ALERTS_SENSOR_OVERVIEW)

        with LogContext(network_id=network_id, network_name=network_name, org_id=org_id):
            # Get sensor alerts for the last hour
            overview = await facade_for(self).call(
                "getNetworkSensorAlertsOverviewByMetric",
                self.api.sensor.getNetworkSensorAlertsOverviewByMetric,
                network_id,
                timespan=3600,
                interval=3600,
            )

            overview = validate_response_format(
                overview, expected_type=list, operation="getNetworkSensorAlertsOverviewByMetric"
            )

            if not overview:
                logger.debug("No sensor alert data", network_id=network_id)
                return

            # Process the first (and should be only) interval
            if overview and len(overview) > 0:
                latest_interval = overview[0]
                counts = latest_interval.get("counts", {})

                # Create network labels using helper
                labels = create_network_labels(
                    network,
                    org_id=org_id,
                    org_name=org_name,
                )

                # Process each metric type
                for metric_type, value in counts.items():
                    # Handle nested noise structure
                    if metric_type == "noise" and isinstance(value, dict):
                        # Process nested ambient noise
                        ambient_value = value.get("ambient", 0)
                        metric_labels = {**labels, "metric": "noise_ambient"}
                        self._set_metric(
                            self._sensor_alerts_total,
                            metric_labels,
                            ambient_value,
                            AlertMetricName.SENSOR_ALERTS_COUNT.value,
                            ttl_seconds=ttl,
                        )
                    elif isinstance(value, (int, float)):
                        # Process regular numeric values
                        metric_labels = {**labels, "metric": metric_type}
                        self._set_metric(
                            self._sensor_alerts_total,
                            metric_labels,
                            value,
                            AlertMetricName.SENSOR_ALERTS_COUNT.value,
                            ttl_seconds=ttl,
                        )
                    else:
                        logger.warning(
                            "Unexpected sensor alert count format",
                            network_id=network_id,
                            metric_type=metric_type,
                            value_type=type(value).__name__,
                        )

                logger.debug(
                    "Collected sensor alert metrics",
                    network_id=network_id,
                    network_name=network_name,
                    metric_count=len(counts),
                )

    # NOTE: there used to be a `_collect_network_health_alerts` method here that called
    # the deprecated `getNetworkHealthAlerts` once per network. It has been removed
    # (F-064 / issue #273): `_network_health_alerts_total` is now derived from the
    # org-wide `getOrganizationAssuranceAlerts` response already fetched in
    # `_collect_org_alerts` (see `_process_alerts`), which drops a per-network API
    # call fan-out entirely and avoids the deprecated endpoint.
