"""Bluetooth collector for wireless network Bluetooth client metrics."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ...core.api_facade import facade_for
from ...core.label_helpers import create_network_labels
from ...core.logging import get_logger
from ...core.logging_decorators import log_api_call
from ...core.logging_helpers import LogContext
from ...core.scheduler import EndpointGroupName
from .base import BaseNetworkHealthCollector

if TYPE_CHECKING:
    pass

logger = get_logger(__name__)


class BluetoothCollector(BaseNetworkHealthCollector):
    """Collector for Bluetooth clients detected by MR devices in a network."""

    @log_api_call("getNetworkBluetoothClients")
    async def _fetch_bluetooth_clients(
        self, network_id: str, org_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Fetch Bluetooth clients for a network.

        Parameters
        ----------
        network_id : str
            Network ID.
        org_id : str | None
            Organization ID for logging and rate-limiting context (F-170). The
            @log_api_call decorator reads it from kwargs so the client-side rate
            limiter keys by the owning org instead of the shared "global" bucket.

        Returns
        -------
        list[dict[str, Any]]
            List of Bluetooth clients.

        """
        _ = org_id  # Consumed by the @log_api_call decorator for rate-limit keying.
        return await facade_for(self).call(
            self.api.networks.getNetworkBluetoothClients,
            network_id,
            timespan=300,  # 5 minutes
            perPage=1000,
            total_pages="all",
            expect=list,
        )

    async def collect(self, network: dict[str, Any]) -> None:
        """Collect Bluetooth clients detected by MR devices in a network.

        Parameters
        ----------
        network : dict[str, Any]
            Network data.

        """
        network_id = network["id"]
        network_name = network.get("name", network_id)
        org_id = network.get("orgId", "")
        org_name = network.get("orgName", org_id)

        with self._handle_collection_errors(
            logger,
            network_id=network_id,
            network_name=network_name,
            unavailable_message="Bluetooth clients API not available",
            failure_message="Failed to collect Bluetooth clients",
        ):
            with LogContext(network_id=network_id, network_name=network_name, org_id=org_id):
                # Get Bluetooth clients for the last 5 minutes with page size 1000
                bluetooth_clients = await self._fetch_bluetooth_clients(network_id, org_id=org_id)

            # Count the total number of Bluetooth clients
            client_count = len(bluetooth_clients) if bluetooth_clients else 0

            # Create network labels using helper
            labels = create_network_labels(
                network,
                org_id=org_id,
                org_name=org_name,
            )

            # Set the metric (per-series TTL from the group interval, #617 §1f).
            ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.NH_BLUETOOTH)
            self.parent._set_metric(
                self.parent._network_bluetooth_clients_total,
                labels,
                client_count,
                ttl_seconds=ttl_seconds,
            )
