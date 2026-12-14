"""Wireless mesh link health collector for MR repeater access points (#307).

Repeater APs relay traffic to a "gateway" AP over a wireless mesh link;
``getNetworkWirelessMeshStatuses`` reports the current link quality per
repeater. The overwhelming majority of networks have no mesh topology at
all (no repeater APs configured) - for those, the endpoint returns an empty
list or a 400/404. Both cases are logged at debug and are NOT collection
failures, mirroring ``bluetooth.py``'s not-available handling (see
``network_health_collectors/CLAUDE.md`` - "error handling is not uniform").
A network that answers 404 ("No MR repeaters found on this network") is
asked again only after ``NO_REPEATERS_RECHECK_SECONDS``, not every pass.

⚠ Phase-6 LIVE VERIFICATION (do before freezing): the response shape here is
coded against the OpenAPI spec (array of ``{serial, meshRoute:[serial,...],
latestMeshPerformance:{mbps, metric, usagePercentage}}``). Unverified on the
wire:
- whether ``usagePercentage`` is really a percent-suffixed string (``"100%"``)
  as the spec example shows, or a bare number on some firmware - this
  collector parses both leniently;
- whether ``mbps``/``metric`` can be null/absent on a freshly-joined repeater
  (handled leniently - a missing sub-field just skips that one series).
No repeater APs exist in the homelab reference environment, so this
collector is expected to stay spec-only (no emitted series) until a real
mesh deployment is available to verify against.
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any

from ...core.api_facade import facade_for
from ...core.constants.metrics_constants import NetworkHealthMetricName
from ...core.error_handling import validate_response_format
from ...core.label_helpers import create_network_labels
from ...core.logging import get_logger
from ...core.logging_decorators import log_api_call
from ...core.logging_helpers import LogContext
from ...core.metrics import LabelName
from ...core.scheduler import EndpointGroupName
from .base import BaseNetworkHealthCollector

if TYPE_CHECKING:
    pass

logger = get_logger(__name__)

# Repeaters are rarely added, so a network with none is re-asked once a day.
NO_REPEATERS_RECHECK_SECONDS = 86400.0


class MeshCollector(BaseNetworkHealthCollector):
    """Collector for wireless mesh link health (repeater APs) - #307.

    Collects per-repeater-AP mesh throughput, route-quality metric, and link
    utilization percentage via ``getNetworkWirelessMeshStatuses``. Absent on
    any network with no repeaters configured (the common case).
    """

    def __init__(self, parent: Any) -> None:
        """Initialize the mesh collector.

        Parameters
        ----------
        parent : Any
            Parent NetworkHealthCollector instance that exposes
            ``_create_gauge``, ``_set_metric``, ``api``, and ``settings``.

        """
        super().__init__(parent)
        self._no_repeaters_at: dict[str, float] = {}
        self._initialize_metrics()

    def _initialize_metrics(self) -> None:
        """Initialize wireless mesh Prometheus gauge metrics."""
        labelnames = [
            LabelName.ORG_ID,
            LabelName.NETWORK_ID,
            LabelName.SERIAL,
        ]
        self._mesh_throughput_bps = self.parent._create_gauge(
            NetworkHealthMetricName.MR_MESH_THROUGHPUT_BYTES_PER_SECOND,
            "Wireless mesh repeater link throughput in bytes per second (API Mbps x1e6/8)",
            labelnames=labelnames,
        )
        self._mesh_route_metric = self.parent._create_gauge(
            NetworkHealthMetricName.MR_MESH_ROUTE_METRIC,
            "Wireless mesh route quality metric from repeater to gateway AP, "
            "unitless, lower is better",
            labelnames=labelnames,
        )
        self._mesh_usage_percent = self.parent._create_gauge(
            NetworkHealthMetricName.MR_MESH_USAGE_PERCENT,
            "Wireless mesh link utilization percentage (0-100)",
            labelnames=labelnames,
        )

    @log_api_call("getNetworkWirelessMeshStatuses")
    async def _fetch_mesh_statuses(self, network_id: str) -> list[dict[str, Any]]:
        """Fetch wireless mesh statuses for repeaters in a network.

        Parameters
        ----------
        network_id : str
            Network ID.

        Returns
        -------
        list[dict[str, Any]]
            List of per-repeater mesh status entries (empty on networks with
            no repeaters).

        """
        response = await facade_for(self).call(
            "getNetworkWirelessMeshStatuses",
            self.api.wireless.getNetworkWirelessMeshStatuses,
            network_id,
            total_pages="all",
            # Endpoint max is 500 (default 50) (#978).
            perPage=500,
        )
        result: list[dict[str, Any]] = validate_response_format(
            response,
            expected_type=list,
            operation="getNetworkWirelessMeshStatuses",
        )
        return result

    async def collect(self, network: dict[str, Any]) -> None:
        """Collect wireless mesh link health for a network's repeater APs.

        Parameters
        ----------
        network : dict[str, Any]
            Network data including id, name, orgId, and orgName. Already
            NetworkFilter-filtered by the coordinator.

        """
        network_id = network["id"]
        network_name = network.get("name", network_id)
        org_id = network.get("orgId", "")
        org_name = network.get("orgName", org_id)

        no_repeaters_at = self._no_repeaters_at.get(network_id)
        if no_repeaters_at is not None and (
            time.time() - no_repeaters_at < NO_REPEATERS_RECHECK_SECONDS
        ):
            logger.debug(
                "Skipping wireless mesh statuses (no repeaters at the last check)",
                network_id=network_id,
                network_name=network_name,
            )
            return

        try:
            with LogContext(network_id=network_id, network_name=network_name, org_id=org_id):
                entries = await self._fetch_mesh_statuses(network_id)
        except Exception as e:
            # Log at debug level if it's just not available (400/404 - the
            # network has no repeaters, by far the common case) or the API
            # exhausted retries on a rate limit. Deliberately do NOT emit any
            # value here - absence of mesh data is the expected steady state.
            # Prefer the structured HTTP status code (e.g. meraki.APIError.status)
            # over substring matching on str(e), which includes server response
            # body text and could falsely treat a 400/500 mentioning "404" as a
            # no-repeaters 404 (#1282).
            is_400, is_404, is_rate_limit = self._classify_fetch_error(e)
            if is_400 or is_404 or is_rate_limit:
                logger.debug(
                    "Wireless mesh statuses API not available (no repeaters on this network)",
                    network_id=network_id,
                    network_name=network_name,
                    error=str(e),
                )
                if not (is_400 or is_404):
                    raise
                if is_404:
                    self._no_repeaters_at[network_id] = time.time()
                return
            else:
                logger.exception(
                    "Failed to collect wireless mesh statuses",
                    network_id=network_id,
                    network_name=network_name,
                )
                raise

        self._no_repeaters_at.pop(network_id, None)
        if not entries:
            return

        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.NH_MESH)
        base_labels = create_network_labels(network, org_id=org_id, org_name=org_name)

        for entry in entries:
            serial = entry.get("serial")
            if not serial:
                # Lenient: a row without a serial can't be labeled - skip it.
                continue

            perf = entry.get("latestMeshPerformance") or {}
            labels = {**base_labels, LabelName.SERIAL: serial}

            mbps_value = self._parse_float(perf.get("mbps"))
            if mbps_value is not None:
                self.parent._set_metric(
                    self._mesh_throughput_bps,
                    labels,
                    mbps_value * 1_000_000 / 8,
                    NetworkHealthMetricName.MR_MESH_THROUGHPUT_BYTES_PER_SECOND.value,
                    ttl_seconds=ttl_seconds,
                )

            metric_value = self._parse_float(perf.get("metric"))
            if metric_value is not None:
                self.parent._set_metric(
                    self._mesh_route_metric,
                    labels,
                    metric_value,
                    NetworkHealthMetricName.MR_MESH_ROUTE_METRIC.value,
                    ttl_seconds=ttl_seconds,
                )

            usage_value = self._parse_usage_percentage(perf.get("usagePercentage"))
            if usage_value is not None:
                self.parent._set_metric(
                    self._mesh_usage_percent,
                    labels,
                    usage_value,
                    NetworkHealthMetricName.MR_MESH_USAGE_PERCENT.value,
                    ttl_seconds=ttl_seconds,
                )

    @staticmethod
    def _classify_fetch_error(error: Exception) -> tuple[bool, bool, bool]:
        """Classify a mesh fetch exception as ``(is_400, is_404, is_rate_limit)``.

        Prefers a structured HTTP status code (``error.status`` on
        ``meraki.APIError`` or ``error.response.status_code``) so response body
        text containing ``404`` cannot misclassify a non-404 error as a
        no-repeaters 404. Falls back to bounded token matching only when no
        structured status code is present.
        """
        status_code = getattr(error, "status", None)
        if status_code is None:
            response = getattr(error, "response", None)
            status_code = getattr(response, "status_code", None)
        if isinstance(status_code, int):
            return (
                status_code == 400,
                status_code == 404,
                status_code == 429,
            )

        error_str = str(error)
        error_lower = error_str.lower()
        is_400 = re.search(r"\b400\b", error_str) is not None or "bad request" in error_lower
        is_404 = not is_400 and re.search(r"\b404\b", error_str) is not None
        is_rate_limit = re.search(r"\b429\b", error_str) is not None or "rate limit" in error_lower
        return (is_400, is_404, is_rate_limit)

    @staticmethod
    def _parse_float(raw: Any) -> float | None:
        """Parse a numeric field leniently, returning None if absent/invalid."""
        if raw is None:
            return None
        try:
            return float(raw)
        except TypeError, ValueError:
            return None

    @staticmethod
    def _parse_usage_percentage(raw: Any) -> float | None:
        """Parse ``usagePercentage`` leniently.

        The OpenAPI spec documents this field as a percent-suffixed string
        (e.g. ``"100%"``), but some firmware/API versions may return a bare
        number - handle both (#307 ⚠ Phase-6).
        """
        if raw is None:
            return None
        if isinstance(raw, int | float):
            return float(raw)
        if isinstance(raw, str):
            cleaned = raw.strip().rstrip("%").strip()
            try:
                return float(cleaned)
            except ValueError:
                return None
        return None
