"""An inventory stand-in for tests that build a sub-collector under a mock parent."""

from __future__ import annotations

from unittest.mock import MagicMock

from meraki_dashboard_exporter.services.inventory import OrganizationInventory


def empty_inventory() -> MagicMock:
    """Return an inventory that holds nothing and has no network filter.

    It has only the real methods, so a call the inventory does not offer fails the test.
    """
    inventory = MagicMock(spec=OrganizationInventory)
    inventory.get_allowed_network_ids.return_value = None
    inventory.network_id_query.return_value = {}
    inventory.allowed_rows.side_effect = lambda org_id, rows, network_id_of, **kwargs: rows
    for read in (
        inventory.get_organizations,
        inventory.get_networks,
        inventory.get_devices,
        inventory.get_device_availabilities,
        inventory.get_networks_with_device_types,
    ):
        read.return_value = []
    return inventory
