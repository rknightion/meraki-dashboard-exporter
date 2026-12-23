"""Gate-semantics tests for #629 (mark ran only on >=1 successful sub-fetch).

Mark a scheduler group "ran" only when at least one sub-fetch of a multi-fetch
fan-out actually succeeded.

Covers a fan-out site that previously marked its group ran unconditionally
even when every ``@with_error_handling(continue_on_error=True)`` sub-fetch was
swallowed to ``None``:

- ``ClientsCollector._collect_impl`` — the per-network ``getNetworkClients``
  fan-out for the ``clients_list`` group.

Contract: partial success still marks (>=1 successful sub-fetch); a successful
empty response still marks; total failure (every sub-fetch failed) must NOT mark
so the gate stays open and the next cycle retries.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from meraki_dashboard_exporter.collectors.clients import ClientsCollector
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName
from tests.helpers.base import BaseCollectorTest
from tests.helpers.factories import (
    ClientFactory,
    NetworkFactory,
    OrganizationFactory,
)

# ======================================================================
# CLIENTS: clients_list per-network fan-out mark semantics
# ======================================================================


class TestClientsListGateSemantics(BaseCollectorTest):
    """clients_list is marked ran only when >=1 network fetch succeeds."""

    collector_class = ClientsCollector

    @staticmethod
    def _sched() -> MagicMock:
        sched = MagicMock()
        sched.should_run.return_value = True
        sched.ttl_seconds_for.return_value = 600.0
        sched.interval_for.return_value = 300.0
        return sched

    def _build(self, mock_api_builder, settings, isolated_registry, inventory, sched, *, fail):
        settings.clients.enabled = True
        org = OrganizationFactory.create(org_id="123", name="Org")
        net = NetworkFactory.create(network_id="N_123", name="Net", org_id="123")
        builder = mock_api_builder.with_organizations([org]).with_networks([net], org_id="123")
        if fail:
            builder = builder.with_error("getNetworkClients", Exception("Connection error"))
        else:
            clients = [ClientFactory.create(client_id="c1", mac="aa:bb:cc:dd:ee:01")]
            builder = builder.with_custom_response("getNetworkClients", clients)
        api = builder.build()
        inventory.api = api
        collector = ClientsCollector(
            api=api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            scheduler=sched,
        )
        return collector

    async def test_not_marked_when_all_networks_fail(
        self, mock_api_builder, settings, isolated_registry, inventory
    ) -> None:
        """Every network's getNetworkClients fails ⇒ clients_list not marked."""
        sched = self._sched()
        collector = self._build(
            mock_api_builder, settings, isolated_registry, inventory, sched, fail=True
        )

        with patch.object(collector.dns_resolver, "resolve_multiple", return_value={}):
            await collector.collect()

        marked = [c.args[0] for c in sched.mark_ran.call_args_list]
        assert EndpointGroupName.CLIENTS_LIST not in marked

    async def test_marked_when_one_network_succeeds(
        self, mock_api_builder, settings, isolated_registry, inventory
    ) -> None:
        """A single successful network fetch marks clients_list ran."""
        sched = self._sched()
        collector = self._build(
            mock_api_builder, settings, isolated_registry, inventory, sched, fail=False
        )

        with patch.object(collector.dns_resolver, "resolve_multiple", return_value={}):
            await collector.collect()

        marked = [c.args[0] for c in sched.mark_ran.call_args_list]
        assert EndpointGroupName.CLIENTS_LIST in marked
