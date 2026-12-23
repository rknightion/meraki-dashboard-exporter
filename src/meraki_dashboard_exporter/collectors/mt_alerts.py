"""Medium-tier MT sensor alerting metric collector.

This collector reports the count of currently-alerting MT sensors per
network per metric (e.g. temperature, humidity, door, water, co2, noise),
via the per-network `getNetworkSensorAlertsCurrentOverviewByMetric` endpoint.
Because this endpoint is per-network it is a dedicated collector, apart from
the org-wide `MTSensorCollector`.
"""

from __future__ import annotations

import asyncio
from typing import Any, ClassVar, cast

from pydantic import BaseModel, ConfigDict, Field

from ..core.api_facade import facade_for
from ..core.batch_processing import process_in_batches_with_errors
from ..core.collector import MetricCollector
from ..core.constants import MTMetricName, ProductType
from ..core.domain_models import SensorAlertsOverviewByMetric
from ..core.error_handling import (
    ErrorCategory,
    validate_response_format,
    with_error_handling,
)
from ..core.logging import get_logger
from ..core.logging_decorators import log_api_call
from ..core.logging_helpers import LogContext, log_metric_collection_summary
from ..core.metrics import LabelName, create_labels
from ..core.registry import register_collector
from ..core.scheduler import EndpointGroup, EndpointGroupName

logger = get_logger(__name__)


class SensorRelatedDevice(BaseModel):
    """One related-device entry under ``relationships.livestream.relatedDevices`` (#308).

    ⚠ Phase-6 LIVE VERIFICATION: confirm the field names (``serial``,
    ``productType``) and the overall response shape of
    ``getNetworkSensorRelationships`` against the live API before freezing.
    ``extra="allow"`` keeps parsing forward-compatible until then. These
    models live here (not ``core/domain_models.py``) per the #618
    seam-funnelling convention - domain_models.py is a shared seam edited only
    during the integration/wiring pass (see ``mv.py``'s
    ``CameraAnalyticsRecentZone`` for the same precedent).
    """

    __meraki_derived__ = True

    serial: str | None = None
    productType: str | None = None

    model_config = ConfigDict(extra="allow")


class SensorLivestreamRelationship(BaseModel):
    """The ``relationships.livestream`` object of a sensor-relationship entry."""

    __meraki_derived__ = True

    relatedDevices: list[SensorRelatedDevice] = Field(default_factory=list)

    model_config = ConfigDict(extra="allow")


class SensorRelationshipSet(BaseModel):
    """The ``relationships`` object of a sensor-relationship entry."""

    __meraki_derived__ = True

    livestream: SensorLivestreamRelationship | None = None

    model_config = ConfigDict(extra="allow")


class SensorRelationshipDeviceRef(BaseModel):
    """The ``device`` object of a sensor-relationship entry."""

    __meraki_derived__ = True

    serial: str | None = None

    model_config = ConfigDict(extra="allow")


class SensorRelationshipEntry(BaseModel):
    """One row from ``getNetworkSensorRelationships`` (#308)."""

    __meraki_op__ = "getNetworkSensorRelationships"

    device: SensorRelationshipDeviceRef | None = None
    relationships: SensorRelationshipSet | None = None

    model_config = ConfigDict(extra="allow")


@register_collector
class MTSensorAlertsCollector(MetricCollector):
    """Collector for network-wide currently-alerting MT sensor counts."""

    # #617 §2: per-sensor-network fetch (getNetworkSensorAlertsCurrentOverviewByMetric);
    # cost is one call per sensor-capable network.
    #
    # Phase 4 (#618): MT_ALERT_PROFILES (#302, getNetworkSensorAlertsProfiles)
    # and MT_RELATIONSHIPS (#308, getNetworkSensorRelationships) are two more
    # per-sensor-network fetches bundled into this same collector/tier; each
    # gates independently via its own scheduler group so they can stretch
    # apart from MT_SENSOR_ALERTS under adaptive budgeting.
    endpoint_groups: ClassVar[tuple[EndpointGroup, ...]] = (
        EndpointGroup(
            name=EndpointGroupName.MT_SENSOR_ALERTS,
            priority=2,
            floor_seconds=300,
            cost_fn=lambda shape: shape.sensor_network_count,
        ),
        EndpointGroup(
            name=EndpointGroupName.MT_ALERT_PROFILES,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda shape: float(shape.sensor_network_count),
        ),
        EndpointGroup(
            name=EndpointGroupName.MT_RELATIONSHIPS,
            priority=4,
            floor_seconds=900,
            cost_fn=lambda shape: float(shape.sensor_network_count),
        ),
    )

    def _initialize_metrics(self) -> None:
        """Initialize sensor alerting metrics."""
        self._alerting_sensors_count = self._create_gauge(
            MTMetricName.MT_ALERTING_SENSORS_COUNT,
            "Count of currently-alerting MT sensors per network per metric",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.METRIC,
            ],
        )

        # Phase 4 (#302): configured sensor alert profile count per network.
        # An empty list ([]) is a legitimate value (0 configured profiles) -
        # it is emitted, not skipped; only a fetch error skips emission.
        self._alert_profiles_count = self._create_gauge(
            MTMetricName.MT_ALERT_PROFILES,
            "Count of configured MT sensor alert profiles per network",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )

        # Phase 4 (#308): MT sensor <-> related-device (e.g. MV camera)
        # relationship join carrier. One series per sensor->related-device link.
        self._related_device_info = self._create_gauge(
            MTMetricName.MT_RELATED_DEVICE_INFO,
            "MT sensor to related-device link info (1 = present)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.SENSOR_SERIAL,
                LabelName.RELATED_SERIAL,
                LabelName.PRODUCT_TYPE,
            ],
        )

    async def _collect_impl(self) -> None:
        """Collect network-wide sensor alerting counts."""
        start_time = asyncio.get_running_loop().time()

        # #617 gate: skip the whole per-network fan-out only when NONE of this
        # collector's three groups (alerting counts, alert profiles, #308
        # MT<->related-device relationships) are due this heartbeat. Each
        # group's own due-ness is threaded down to the per-network fetch sites
        # so a group that stretched further under adaptive budgeting doesn't
        # get force-refreshed just because a sibling group is due.
        alerts_due = self._should_run_group(EndpointGroupName.MT_SENSOR_ALERTS)
        profiles_due = self._should_run_group(EndpointGroupName.MT_ALERT_PROFILES)
        relationships_due = self._should_run_group(EndpointGroupName.MT_RELATIONSHIPS)
        if not (alerts_due or profiles_due or relationships_due):
            logger.debug("No MT sensor alert-family groups due this heartbeat; skipping")
            return

        # Which groups sent a request, and which of those got an answer.
        asked: set[EndpointGroupName] = set()
        answered: set[EndpointGroupName] = set()

        async def collect_org(org: dict[str, Any]) -> bool:
            org_id = org["id"]
            org_asked: set[EndpointGroupName] = set()
            org_answered: set[EndpointGroupName] = set()
            await self._collect_org_sensor_alerts(
                org_id,
                org.get("name", org_id),
                alerts_due=alerts_due,
                profiles_due=profiles_due,
                relationships_due=relationships_due,
                asked=org_asked,
                answered=org_answered,
            )
            asked.update(org_asked)
            answered.update(org_answered)
            return not org_asked or bool(org_answered)

        organizations_processed = await self._collect_organizations(collect_org)
        if not organizations_processed:
            return

        # Advance the scheduler's last-ran clock for each due group, except one
        # whose every request failed: that attempt is then counted as a failure.
        for name, is_due in (
            (EndpointGroupName.MT_SENSOR_ALERTS, alerts_due),
            (EndpointGroupName.MT_ALERT_PROFILES, profiles_due),
            (EndpointGroupName.MT_RELATIONSHIPS, relationships_due),
        ):
            if is_due and (name in answered or name not in asked):
                self._mark_group_ran(name)

        log_metric_collection_summary(
            "MTSensorAlertsCollector",
            metrics_collected=0,
            duration_seconds=asyncio.get_running_loop().time() - start_time,
            organizations_processed=organizations_processed,
            api_calls_made=0,
        )

    @with_error_handling(
        operation="Collect organization MT sensor alerts",
        apply_deadline=False,
        continue_on_error=False,
    )
    async def _collect_org_sensor_alerts(
        self,
        org_id: str,
        org_name: str | None = None,
        alerts_due: bool = True,
        profiles_due: bool = False,
        relationships_due: bool = False,
        asked: set[EndpointGroupName] | None = None,
        answered: set[EndpointGroupName] | None = None,
    ) -> None:
        """Collect sensor alerting counts for all sensor-capable networks in an organization.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str | None
            Organization name.
        alerts_due : bool
            Whether the ``MT_SENSOR_ALERTS`` group is due this heartbeat
            (defaults to ``True`` for direct/legacy callers).
        profiles_due : bool
            Whether the ``MT_ALERT_PROFILES`` group (#302) is due this
            heartbeat.
        relationships_due : bool
            Whether the ``MT_RELATIONSHIPS`` group (#308) is due this
            heartbeat.
        asked : set[EndpointGroupName] | None
            Receives each group for which a request was sent.
        answered : set[EndpointGroupName] | None
            Receives each group for which at least one request was answered.

        """
        with LogContext(org_id=org_id):
            networks = await self.inventory.get_networks(org_id)

        sensor_networks = [
            network for network in networks if ProductType.SENSOR in network.get("productTypes", [])
        ]
        if not sensor_networks:
            return

        for network in sensor_networks:
            network["orgId"] = org_id
            network["orgName"] = org_name or org_id

        async def _process_network(network: dict[str, Any]) -> None:
            for name, is_due, collect_group in (
                (EndpointGroupName.MT_SENSOR_ALERTS, alerts_due, self._collect_network_alerts),
                (
                    EndpointGroupName.MT_ALERT_PROFILES,
                    profiles_due,
                    self._collect_network_alert_profiles,
                ),
                (
                    EndpointGroupName.MT_RELATIONSHIPS,
                    relationships_due,
                    self._collect_network_relationships,
                ),
            ):
                if not is_due:
                    continue
                if asked is not None:
                    asked.add(name)
                if await collect_group(network) and answered is not None:
                    answered.add(name)

        await process_in_batches_with_errors(
            sensor_networks,
            _process_network,
            batch_size=self.settings.api.network_batch_size,
            delay_between_batches=self.settings.api.batch_delay,
            max_concurrency=self.settings.api.concurrency_limit,
            item_description="MT sensor alerts",
            error_context_func=lambda network: {
                "org_id": org_id,
                "org_name": org_name or org_id,
                "network_id": network.get("id"),
                "network_name": network.get("name"),
            },
        )

    async def _collect_network_alerts(self, network: dict[str, Any]) -> bool:
        """Collect sensor alerting counts for a single network.

        Parameters
        ----------
        network : dict[str, Any]
            Network data (stamped with `orgId`/`orgName` by the caller).

        Returns
        -------
        bool
            False when the request failed. A 402 or 404 is an answer: there is nothing to ask for.

        """
        network_id = network.get("id", "")
        org_id = network.get("orgId", "")

        raw_overview = await self._fetch_network_alerts_overview(network_id)
        if isinstance(raw_overview, ErrorCategory):
            return raw_overview is ErrorCategory.API_NOT_AVAILABLE
        if raw_overview is None:
            return False

        overview = SensorAlertsOverviewByMetric.model_validate(raw_overview)
        counts = overview.counts
        if not isinstance(counts, dict):
            return True

        ttl_seconds = self._group_ttl_seconds(EndpointGroupName.MT_SENSOR_ALERTS)

        for metric_name, value in counts.items():
            numeric_value = self._normalize_count(value)
            if numeric_value is None:
                continue

            labels = create_labels(
                org_id=org_id,
                network_id=network_id,
                metric=metric_name,
            )
            self._set_metric(
                self._alerting_sensors_count,
                labels,
                numeric_value,
                MTMetricName.MT_ALERTING_SENSORS_COUNT.value,
                ttl_seconds=ttl_seconds,
            )

        return True

    async def _collect_network_alert_profiles(self, network: dict[str, Any]) -> bool:
        """Collect the configured sensor alert profile count for a single network (#302).

        An empty list (``[]``) is the documented normal case for a network
        with no configured profiles and IS emitted as ``0`` - only a fetch
        error (``None`` from the ``@with_error_handling``-wrapped fetcher)
        skips emission.

        Parameters
        ----------
        network : dict[str, Any]
            Network data (stamped with `orgId`/`orgName` by the caller).

        Returns
        -------
        bool
            False when the request failed. A 402 or 404 is an answer: there is nothing to ask for.

        """
        network_id = network.get("id", "")
        org_id = network.get("orgId", "")

        profiles = await self._fetch_network_alert_profiles(network_id)
        if isinstance(profiles, ErrorCategory):
            return profiles is ErrorCategory.API_NOT_AVAILABLE
        if profiles is None:
            return False

        ttl_seconds = self._group_ttl_seconds(EndpointGroupName.MT_ALERT_PROFILES)
        labels = create_labels(org_id=org_id, network_id=network_id)
        self._set_metric(
            self._alert_profiles_count,
            labels,
            len(profiles),
            MTMetricName.MT_ALERT_PROFILES.value,
            ttl_seconds=ttl_seconds,
        )

        return True

    async def _collect_network_relationships(self, network: dict[str, Any]) -> bool:
        """Collect MT sensor <-> related-device links for a single network (#308).

        Emits one ``meraki_mt_related_device_info`` series per
        sensor -> related-device link found under each entry's
        ``relationships.livestream.relatedDevices``.

        ⚠ Phase-6 LIVE VERIFICATION: the response shape (``device.serial`` +
        ``relationships.livestream.relatedDevices[{serial,productType}]``) has
        not been confirmed against a live network with MT<->MV pairings
        configured.

        Parameters
        ----------
        network : dict[str, Any]
            Network data (stamped with `orgId`/`orgName` by the caller).

        Returns
        -------
        bool
            False when the request failed. A 402 or 404 is an answer: there is nothing to ask for.

        """
        network_id = network.get("id", "")
        org_id = network.get("orgId", "")

        raw_entries = await self._fetch_network_sensor_relationships(network_id)
        if isinstance(raw_entries, ErrorCategory):
            return raw_entries is ErrorCategory.API_NOT_AVAILABLE
        if raw_entries is None:
            return False

        ttl_seconds = self._group_ttl_seconds(EndpointGroupName.MT_RELATIONSHIPS)

        for raw_entry in raw_entries:
            try:
                entry = SensorRelationshipEntry.model_validate(raw_entry)
            except Exception:
                logger.debug(
                    "Failed to parse sensor relationship entry",
                    network_id=network_id,
                )
                continue

            sensor_serial = entry.device.serial if entry.device else None
            if not sensor_serial:
                continue

            livestream = entry.relationships.livestream if entry.relationships else None
            related_devices = livestream.relatedDevices if livestream else []

            for related in related_devices:
                if not related.serial:
                    continue

                labels = create_labels(
                    org_id=org_id,
                    network_id=network_id,
                    sensor_serial=sensor_serial,
                    related_serial=related.serial,
                    product_type=related.productType or "",
                )
                self._set_metric(
                    self._related_device_info,
                    labels,
                    1,
                    MTMetricName.MT_RELATED_DEVICE_INFO.value,
                    ttl_seconds=ttl_seconds,
                )

        return True

    @staticmethod
    def _normalize_count(value: Any) -> int | None:
        """Normalize a `counts` entry to an int.

        Nested dicts (e.g. ``noise: {ambient: N}``) are summed across their
        integer leaf values; non-numeric/empty values are skipped.

        Parameters
        ----------
        value : Any
            Raw value from the API's `counts` mapping.

        Returns
        -------
        int | None
            Normalized count, or None if it could not be interpreted.

        """
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, dict):
            nested_total = 0
            found = False
            for nested_value in value.values():
                if isinstance(nested_value, bool):
                    continue
                if isinstance(nested_value, int):
                    nested_total += nested_value
                    found = True
            return nested_total if found else None
        return None

    @log_api_call("getNetworkSensorAlertsCurrentOverviewByMetric")
    @with_error_handling(
        operation="Fetch network sensor alerts overview",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_network_alerts_overview(
        self, network_id: str
    ) -> dict[str, Any] | ErrorCategory | None:
        """Fetch the currently-alerting sensor overview for a network.

        Parameters
        ----------
        network_id : str
            Network ID.

        Returns
        -------
        dict[str, Any] | None
            The overview response (`supportedMetrics` + `counts`), or None on error.

        """
        if self.api is None:
            raise RuntimeError("API client not initialized")
        raw = await facade_for(self).call(
            "getNetworkSensorAlertsCurrentOverviewByMetric",
            self.api.sensor.getNetworkSensorAlertsCurrentOverviewByMetric,
            network_id,
        )
        result = validate_response_format(
            raw, expected_type=dict, operation="getNetworkSensorAlertsCurrentOverviewByMetric"
        )
        return cast(dict[str, Any], result)

    @log_api_call("getNetworkSensorAlertsProfiles")
    @with_error_handling(
        operation="Fetch network sensor alert profiles",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_network_alert_profiles(
        self, network_id: str
    ) -> list[dict[str, Any]] | ErrorCategory | None:
        """Fetch the configured sensor alert profiles for a network (#302).

        Parameters
        ----------
        network_id : str
            Network ID.

        Returns
        -------
        list[dict[str, Any]] | None
            The list of configured alert profiles (empty list is a valid,
            emitted response), or None on error.

        """
        if self.api is None:
            raise RuntimeError("API client not initialized")
        raw = await facade_for(self).call(
            "getNetworkSensorAlertsProfiles",
            self.api.sensor.getNetworkSensorAlertsProfiles,
            network_id,
        )
        result = validate_response_format(
            raw, expected_type=list, operation="getNetworkSensorAlertsProfiles"
        )
        return cast(list[dict[str, Any]], result)

    @log_api_call("getNetworkSensorRelationships")
    @with_error_handling(
        operation="Fetch network sensor relationships",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _fetch_network_sensor_relationships(
        self, network_id: str
    ) -> list[dict[str, Any]] | ErrorCategory | None:
        """Fetch MT sensor <-> related-device relationships for a network (#308).

        Parameters
        ----------
        network_id : str
            Network ID.

        Returns
        -------
        list[dict[str, Any]] | None
            The raw list of sensor relationship entries, or None on error.

        """
        if self.api is None:
            raise RuntimeError("API client not initialized")
        raw = await facade_for(self).call(
            "getNetworkSensorRelationships",
            self.api.sensor.getNetworkSensorRelationships,
            network_id,
        )
        result = validate_response_format(
            raw, expected_type=list, operation="getNetworkSensorRelationships"
        )
        return cast(list[dict[str, Any]], result)
