"""Meraki assurance alerts collector."""

from __future__ import annotations

import time
from operator import itemgetter
from typing import Any, ClassVar

from ..core.api_facade import facade_for
from ..core.batch_processing import process_in_batches_with_errors
from ..core.collector import MetricCollector
from ..core.constants import AlertMetricName
from ..core.error_handling import (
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
from ..services.inventory import filter_network_rows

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

    def _initialize_collector(self) -> None:
        """Initialize the label sets used to report resolved alerts."""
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

    async def _collect_impl(self) -> None:
        """Collect alert metrics."""
        start_time = time.time()
        api_calls_made = 0
        organizations = await self.inventory.get_organizations()
        if not organizations:
            return

        if self._should_run_group(EndpointGroupName.ALERTS_ASSURANCE):

            async def collect_org(org: dict[str, Any]) -> None:
                await self._collect_org_alerts(org["id"], org.get("name", "unknown"))

            api_calls_made += await self._collect_organizations(
                collect_org,
                organizations=organizations,
                batch_size=self.settings.api.network_batch_size,
                batch_delay=self.settings.api.batch_delay,
            )
            self._mark_group_ran(EndpointGroupName.ALERTS_ASSURANCE)

        if self._should_run_group(EndpointGroupName.ALERTS_SENSOR_OVERVIEW):
            sensor_networks: list[dict[str, Any]] = []

            async def find_sensor_networks(org: dict[str, Any]) -> None:
                org_id = org["id"]
                networks = await self.inventory.get_networks_with_device_types(org_id, ["sensor"])
                sensor_networks.extend(
                    {**network, "orgId": org_id, "orgName": org.get("name", "unknown")}
                    for network in networks
                )

            await self._collect_organizations(
                find_sensor_networks, organizations=organizations, batch_size=1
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
            sensor_successes = sum(
                not isinstance(result, Exception) for _, result in sensor_results
            )
            api_calls_made += sensor_successes
            # No network to ask is also successful; all failed requests are not.
            if not sensor_networks or sensor_successes:
                self._mark_group_ran(EndpointGroupName.ALERTS_SENSOR_OVERVIEW)

        log_metric_collection_summary(
            "AlertsCollector",
            metrics_collected=0,
            duration_seconds=time.time() - start_time,
            organizations_processed=len(organizations),
            api_calls_made=api_calls_made,
        )

    @log_api_call("getOrganizationAssuranceAlerts")
    @with_error_handling(
        operation="Collect organization alerts",
        continue_on_error=False,
    )
    async def _collect_org_alerts(self, org_id: str, org_name: str) -> None:
        """Collect alerts for a specific organization.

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

            allowed_network_ids = await self.inventory.get_allowed_network_ids(org_id)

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
        allowed_network_ids: set[str] | None,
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

        active = (
            alert for alert in alerts if not (alert.get("dismissedAt") or alert.get("resolvedAt"))
        )
        for alert in filter_network_rows(
            active, lambda row: (row.get("network") or {}).get("id"), allowed_network_ids
        ):
            # Extract alert details
            alert_type = alert.get("type", "unknown")
            category_type = alert.get("categoryType", "unknown")
            severity = alert.get("severity", "unknown")
            device_type = alert.get("deviceType", "none")  # Can be null for org-wide alerts

            network = alert.get("network") or {}
            network_id = network.get("id", "unknown")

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
        for stale_key in filter_network_rows(
            seen_alert_keys - alert_counts.keys(), itemgetter(0), allowed_network_ids
        ):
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
        for stale_network_id in filter_network_rows(
            seen_network_ids - network_counts.keys(),
            lambda network_id: network_id,
            allowed_network_ids,
        ):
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
        for stale_network_id, stale_category, stale_severity in filter_network_rows(
            seen_health_keys - health_alert_counts.keys(), itemgetter(0), allowed_network_ids
        ):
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

    @log_api_call("getNetworkSensorAlertsOverviewByMetric")
    @with_error_handling(
        operation="Collect network sensor alerts",
        # Raise, so that the batch in _collect_impl sees which networks failed.
        continue_on_error=False,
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
