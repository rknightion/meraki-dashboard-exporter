"""Base device collector with common functionality."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from ...core.api_facade import facade_for
from ...core.error_handling import (
    ErrorCategory,
    categorize_error,
    validate_response_format,
    with_error_handling,
)
from ...core.label_helpers import create_device_labels
from ...core.logging import get_logger
from ...core.logging_decorators import log_api_call
from ...core.logging_helpers import LogContext
from ...core.otel_tracing import trace_method
from ...core.scheduler import EndpointGroupName
from ..subcollector_mixin import SubCollectorMixin

if TYPE_CHECKING:
    from meraki import DashboardAPI

    from ...core.config import Settings
    from ..device import DeviceCollector

logger = get_logger(__name__)


class BaseDeviceCollector(SubCollectorMixin, ABC):
    """Base class for device-specific collectors."""

    def __init__(self, parent: DeviceCollector) -> None:
        """Initialize base device collector.

        Parameters
        ----------
        parent : DeviceCollector
            Parent DeviceCollector instance that has metrics defined.

        """
        self.parent = parent
        self.api: DashboardAPI = parent.api
        self.settings: Settings = parent.settings

    @abstractmethod
    async def collect(self, device: dict[str, Any]) -> None:
        """Collect device-specific metrics.

        Parameters
        ----------
        device : dict[str, Any]
            Device data with status_info added.

        """
        ...

    def _get_device_type(self, device: dict[str, Any]) -> str:
        """Get device type from device model.

        Parameters
        ----------
        device : dict[str, Any]
            Device data.

        Returns
        -------
        str
            Device type.

        """
        model = device.get("model", "")
        device_type = model[:2] if len(model) >= 2 else "Unknown"

        if device_type == "Unknown":
            logger.warning(
                "Unable to determine device type from model",
                model=model,
                serial=device.get("serial", "unknown"),
            )

        return device_type

    @trace_method("collect.device_memory")
    @log_api_call("getOrganizationDevicesSystemMemoryUsageHistoryByInterval")
    @with_error_handling(
        operation="Collect device memory metrics",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def collect_memory_metrics(
        self, org_id: str, org_name: str, device_lookup: dict[str, dict[str, Any]] | None = None
    ) -> None:
        """Collect memory metrics for all devices in an organization.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        device_lookup : dict[str, dict[str, Any]] | None
            Optional device lookup table. If not provided, uses parent's _device_lookup.

        """
        # #617: gate the org-wide memory-history fetch by the device_memory group.
        # When it isn't due this cycle we skip the fetch and let the memory series
        # ride on their (stretched) TTL.
        if not self.parent._should_run_group(EndpointGroupName.DEVICE_MEMORY):
            return
        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.DEVICE_MEMORY)

        try:
            # Use a short timespan (300 seconds = 5 minutes) with 300 second interval
            # This gives us the most recent memory data block
            with LogContext(org_id=org_id):
                memory_response = await facade_for(self).call(
                    "getOrganizationDevicesSystemMemoryUsageHistoryByInterval",
                    self.api.organizations.getOrganizationDevicesSystemMemoryUsageHistoryByInterval,
                    org_id,
                    timespan=300,
                    interval=300,
                    total_pages="all",
                    # Endpoint max is 20 (SDK default is 10) -- requesting the max
                    # halves the page count per cycle at scale (#548).
                    perPage=20,
                )

            memory_data = validate_response_format(
                memory_response,
                expected_type=list,
                operation="getOrganizationDevicesSystemMemoryUsageHistoryByInterval",
            )

            # Fetch succeeded (response normalized) — record the group run so
            # failures retry on the next heartbeat rather than being marked ran.
            self.parent._mark_group_ran(EndpointGroupName.DEVICE_MEMORY)

            if memory_data:
                logger.debug(
                    "Processing memory data for devices",
                    org_id=org_id,
                    device_count=len(memory_data),
                )

            # Resolve allowed network IDs for filter enforcement on org-wide responses.
            allowed_network_ids = (
                await self.parent.inventory.get_allowed_network_ids(org_id)
                if self.parent.inventory is not None
                else None
            )
            skipped = 0

            # Process each device's memory data
            for device_data in memory_data:
                # Add org info to device data for label creation
                device_data["orgId"] = org_id
                device_data["orgName"] = org_name

                # Extract network info from nested structure
                network_info = device_data.get("network") or {}
                device_data["networkId"] = network_info.get("id", "")
                device_data["networkName"] = network_info.get("name", device_data["networkId"])

                if (
                    allowed_network_ids is not None
                    and device_data["networkId"] not in allowed_network_ids
                ):
                    skipped += 1
                    continue

                # Create standard device labels
                labels = create_device_labels(device_data, org_id=org_id, org_name=org_name)

                # Total provisioned memory
                provisioned_kb = device_data.get("provisioned")
                if provisioned_kb and provisioned_kb > 0:
                    self._set_metric_value(
                        "_device_memory_total_bytes",
                        labels,
                        provisioned_kb * 1024,  # Convert KB to bytes
                        ttl_seconds=ttl_seconds,
                    )

                # Get the most recent interval data
                intervals = device_data.get("intervals") or []
                if intervals:
                    # Use the first interval (most recent)
                    latest_interval = intervals[0] or {}
                    memory_stats = latest_interval.get("memory") or {}

                    # Used memory stats
                    used_stats = memory_stats.get("used") or {}
                    if used_stats:
                        # Maximum used
                        used_maximum = used_stats.get("maximum")
                        if used_maximum is not None:
                            # Create labels with stat
                            used_labels = create_device_labels(
                                device_data, org_id=org_id, org_name=org_name, stat="max"
                            )
                            self._set_metric_value(
                                "_device_memory_used_bytes",
                                used_labels,
                                used_maximum * 1024,  # Convert KB to bytes
                                ttl_seconds=ttl_seconds,
                            )

                        # Memory usage percentage (use maximum percentage)
                        percentages = used_stats.get("percentages") or {}
                        percentage_maximum = percentages.get("maximum")
                        if percentage_maximum is not None:
                            self._set_metric_value(
                                "_device_memory_usage_percent",
                                labels,
                                percentage_maximum,
                                ttl_seconds=ttl_seconds,
                            )

                    # Free memory stats
                    free_stats = memory_stats.get("free") or {}
                    if free_stats:
                        # Minimum free
                        free_minimum = free_stats.get("minimum")
                        if free_minimum is not None:
                            # Create labels with stat
                            free_labels = create_device_labels(
                                device_data, org_id=org_id, org_name=org_name, stat="min"
                            )
                            self._set_metric_value(
                                "_device_memory_free_bytes",
                                free_labels,
                                free_minimum * 1024,  # Convert KB to bytes
                                ttl_seconds=ttl_seconds,
                            )

            if skipped:
                logger.debug(
                    "Memory metrics: skipped rows outside network filter",
                    org_id=org_id,
                    skipped_count=skipped,
                )

        except Exception as exc:
            logger.exception(
                "Failed to collect memory metrics",
                org_id=org_id,
            )
            self._track_error(categorize_error(exc))
