"""Unit tests for OrganizationInventory service (P5.1.2 - Phase 1.2)."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from meraki_dashboard_exporter.core.network_filter import NetworkFilter
from meraki_dashboard_exporter.services.inventory import OrganizationInventory
from tests.helpers.factories import DeviceFactory, NetworkFactory, OrganizationFactory


@pytest.fixture
def mock_api():
    """Create a mock Meraki API client."""
    api = MagicMock()
    for operation in (
        "getOrganization",
        "getOrganizations",
        "getOrganizationNetworks",
        "getOrganizationDevices",
        "getOrganizationDevicesAvailabilities",
        "getOrganizationLicensesOverview",
        "getOrganizationLicenses",
    ):
        setattr(api.organizations, operation, MagicMock(__name__=operation))
    return api


@pytest.fixture
def mock_settings():
    """Create mock settings."""
    settings = MagicMock()
    settings.meraki.org_id = None  # Multi-org by default
    return settings


@pytest.fixture
def inventory_service(mock_api, mock_settings):
    """Create an inventory service instance."""
    return OrganizationInventory(mock_api, mock_settings)


class TestOrganizationInventoryBasics:
    """Test basic inventory service functionality."""

    async def test_get_organizations_single_org(self, mock_api, mock_settings, inventory_service):
        """Test getting organizations when org_id is configured."""
        # Configure for single org
        mock_settings.meraki.org_id = "123456"

        result = await inventory_service.get_organizations()

        assert len(result) == 1
        assert result[0]["id"] == "123456"
        # In single-org mode, API is NOT called - org list is created directly
        mock_api.organizations.getOrganizations.assert_not_called()

    async def test_get_organizations_multi_org(self, mock_api, mock_settings, inventory_service):
        """Test getting all organizations in multi-org mode."""
        mock_settings.meraki.org_id = None

        orgs = OrganizationFactory.create_many(3)
        mock_api.organizations.getOrganizations.return_value = orgs

        result = await inventory_service.get_organizations()

        assert len(result) == 3
        mock_api.organizations.getOrganizations.assert_called_once_with(total_pages="all")

    async def test_get_organizations_caching(self, mock_api, mock_settings, inventory_service):
        """Test that organizations are cached."""
        orgs = OrganizationFactory.create_many(2)
        mock_api.organizations.getOrganizations.return_value = orgs

        # First call - should hit API
        result1 = await inventory_service.get_organizations()
        assert len(result1) == 2
        assert mock_api.organizations.getOrganizations.call_count == 1

        # Second call - should use cache
        result2 = await inventory_service.get_organizations()
        assert len(result2) == 2
        assert result1 == result2
        # API should not be called again
        assert mock_api.organizations.getOrganizations.call_count == 1

    def test_set_ttl_for_tier_removed(self, inventory_service):
        """Dead code (#275): set_ttl_for_tier had zero callers and was deleted.

        The cache TTL is fixed at TTL_MEDIUM (900s) for all tiers; do not
        reintroduce tier-based TTL wiring without a caller.
        """
        assert not hasattr(inventory_service, "set_ttl_for_tier")

    async def test_get_networks(self, mock_api, inventory_service):
        """Test getting networks for an organization."""
        org_id = "org_123"
        networks = NetworkFactory.create_many(5, org_id=org_id)
        mock_api.organizations.getOrganizationNetworks.return_value = networks

        result = await inventory_service.get_networks(org_id)

        assert len(result) == 5
        assert all(net["organizationId"] == org_id for net in result)
        mock_api.organizations.getOrganizationNetworks.assert_called_once_with(
            org_id, total_pages="all"
        )

    async def test_get_networks_caching(self, mock_api, inventory_service):
        """Test that networks are cached per organization."""
        org_id = "org_123"
        networks = NetworkFactory.create_many(3, org_id=org_id)
        mock_api.organizations.getOrganizationNetworks.return_value = networks

        # First call - should hit API
        result1 = await inventory_service.get_networks(org_id)
        assert len(result1) == 3
        assert mock_api.organizations.getOrganizationNetworks.call_count == 1

        # Second call - should use cache
        result2 = await inventory_service.get_networks(org_id)
        assert len(result2) == 3
        assert result1 == result2
        # API should not be called again
        assert mock_api.organizations.getOrganizationNetworks.call_count == 1

    async def test_get_devices_all(self, mock_api, inventory_service):
        """Test getting all devices for an organization."""
        org_id = "org_123"
        devices = DeviceFactory.create_many(10)
        mock_api.organizations.getOrganizationDevices.return_value = devices

        result = await inventory_service.get_devices(org_id)

        assert len(result) == 10
        mock_api.organizations.getOrganizationDevices.assert_called_once_with(
            org_id, total_pages="all"
        )

    async def test_get_devices_filtered_by_network(self, mock_api, inventory_service):
        """Test getting devices filtered by network."""
        org_id = "org_123"
        network_id = "N_456"

        # Create devices for different networks
        devices_net1 = DeviceFactory.create_many(5, network_id=network_id)
        devices_net2 = DeviceFactory.create_many(3, network_id="N_789")
        all_devices = devices_net1 + devices_net2

        mock_api.organizations.getOrganizationDevices.return_value = all_devices

        result = await inventory_service.get_devices(org_id, network_id=network_id)

        # Should only return devices for specified network
        assert len(result) == 5
        assert all(dev["networkId"] == network_id for dev in result)

    async def test_get_devices_caching(self, mock_api, inventory_service):
        """Test that devices are cached."""
        org_id = "org_123"
        devices = DeviceFactory.create_many(5)
        mock_api.organizations.getOrganizationDevices.return_value = devices

        # First call - should hit API
        result1 = await inventory_service.get_devices(org_id)
        assert len(result1) == 5
        assert mock_api.organizations.getOrganizationDevices.call_count == 1

        # Second call - should use cache
        result2 = await inventory_service.get_devices(org_id)
        assert len(result2) == 5
        assert result1 == result2
        # API should not be called again
        assert mock_api.organizations.getOrganizationDevices.call_count == 1

    async def test_get_devices_returns_defensive_copies(self, mock_api, inventory_service):
        """Mutating the returned dicts must not pollute the shared cache (F-078).

        collectors/device.py enriches each device in place
        (availability_status/networkName/orgId/orgName). Before the fix those
        mutations hit the cached dict objects by reference and persisted for the
        rest of the cache TTL, corrupting every later consumer of the inventory.
        """
        org_id = "org_123"
        devices = DeviceFactory.create_many(3)
        mock_api.organizations.getOrganizationDevices.return_value = devices

        first = await inventory_service.get_devices(org_id)
        # Simulate collector enrichment mutating the returned dicts in place.
        for dev in first:
            dev["availability_status"] = "online"
            dev["orgId"] = org_id
            dev["networkName"] = "polluted"

        # A subsequent (cache-hit) read must be pristine.
        second = await inventory_service.get_devices(org_id)
        assert mock_api.organizations.getOrganizationDevices.call_count == 1  # cache hit
        for dev in second:
            assert "availability_status" not in dev
            assert "orgId" not in dev
            assert "networkName" not in dev

        # Returned lists must not alias each other's dict objects either.
        assert first[0] is not second[0]


class TestOrganizationInventoryCacheInvalidation:
    """Test cache invalidation functionality."""

    async def test_invalidate_specific_org(self, mock_api, inventory_service):
        """Test invalidating cache for a specific organization."""
        org_id = "org_123"
        networks = NetworkFactory.create_many(3, org_id=org_id)
        devices = DeviceFactory.create_many(5)

        mock_api.organizations.getOrganizationNetworks.return_value = networks
        mock_api.organizations.getOrganizationDevices.return_value = devices

        # Cache networks and devices
        await inventory_service.get_networks(org_id)
        await inventory_service.get_devices(org_id)

        # Verify cached
        assert mock_api.organizations.getOrganizationNetworks.call_count == 1
        assert mock_api.organizations.getOrganizationDevices.call_count == 1

        # Invalidate specific org
        await inventory_service.invalidate(org_id=org_id)

        # Next call should hit API again
        await inventory_service.get_networks(org_id)
        await inventory_service.get_devices(org_id)

        assert mock_api.organizations.getOrganizationNetworks.call_count == 2
        assert mock_api.organizations.getOrganizationDevices.call_count == 2

    async def test_invalidate_all_orgs(self, mock_api, mock_settings, inventory_service):
        """Test invalidating cache for all organizations."""
        mock_settings.meraki.org_id = None
        orgs = OrganizationFactory.create_many(2)
        mock_api.organizations.getOrganizations.return_value = orgs

        # Cache organizations
        await inventory_service.get_organizations()
        assert mock_api.organizations.getOrganizations.call_count == 1

        # Invalidate all
        await inventory_service.invalidate()

        # Next call should hit API again
        await inventory_service.get_organizations()
        assert mock_api.organizations.getOrganizations.call_count == 2

    async def test_cache_stats(self, mock_api, inventory_service):
        """Test cache statistics reporting."""
        org_id = "org_123"
        networks = NetworkFactory.create_many(3, org_id=org_id)
        devices = DeviceFactory.create_many(5)

        mock_api.organizations.getOrganizationNetworks.return_value = networks
        mock_api.organizations.getOrganizationDevices.return_value = devices

        # Initial stats should be empty
        stats = inventory_service.get_cache_stats()
        assert stats["cache_hits"] == 0
        assert stats["cache_misses"] == 0

        # Access data to populate cache
        await inventory_service.get_networks(org_id)  # miss
        await inventory_service.get_networks(org_id)  # hit
        await inventory_service.get_devices(org_id)  # miss
        await inventory_service.get_devices(org_id)  # hit

        # Check stats - global counters across all cache types
        stats = inventory_service.get_cache_stats()
        assert stats["cache_hits"] == 2  # 1 network hit + 1 device hit
        assert stats["cache_misses"] == 2  # 1 network miss + 1 device miss
        assert stats["cached_networks"] == 1  # One org's networks cached
        assert stats["cached_devices"] == 1  # One org's devices cached


class TestOrganizationInventoryConcurrency:
    """Test concurrent access to inventory service."""

    async def test_concurrent_network_access(self, mock_api, inventory_service):
        """Test concurrent access to same organization networks."""
        import time

        org_id = "org_123"
        networks = NetworkFactory.create_many(5, org_id=org_id)

        # Simulate slow API call (synchronous, called via asyncio.to_thread)
        def slow_get_networks(*args, **kwargs):
            time.sleep(0.1)
            return networks

        mock_api.organizations.getOrganizationNetworks.side_effect = slow_get_networks

        # Make concurrent requests
        results = await asyncio.gather(
            inventory_service.get_networks(org_id),
            inventory_service.get_networks(org_id),
            inventory_service.get_networks(org_id),
        )

        # All should return same result
        assert all(len(r) == 5 for r in results)
        assert all(r == results[0] for r in results)

        # API should only be called once (due to locking)
        assert mock_api.organizations.getOrganizationNetworks.call_count == 1

    async def test_concurrent_different_orgs(self, mock_api, inventory_service):
        """Test concurrent access to different organizations."""
        org1 = "org_123"
        org2 = "org_456"

        networks1 = NetworkFactory.create_many(3, org_id=org1)
        networks2 = NetworkFactory.create_many(4, org_id=org2)

        def side_effect(*args, **kwargs):
            org_id = args[0]
            if org_id == org1:
                return networks1
            return networks2

        mock_api.organizations.getOrganizationNetworks.side_effect = side_effect

        # Make concurrent requests for different orgs
        result1, result2 = await asyncio.gather(
            inventory_service.get_networks(org1),
            inventory_service.get_networks(org2),
        )

        assert len(result1) == 3
        assert len(result2) == 4
        # Should call API twice (once per org)
        assert mock_api.organizations.getOrganizationNetworks.call_count == 2


class TestOrganizationInventoryEdgeCases:
    """Test edge cases and error handling."""

    async def test_empty_organizations(self, mock_api, mock_settings, inventory_service):
        """Test handling of empty organization list."""
        mock_settings.meraki.org_id = None
        mock_api.organizations.getOrganizations.return_value = []

        result = await inventory_service.get_organizations()

        assert len(result) == 0

    async def test_empty_networks(self, mock_api, inventory_service):
        """Test handling of organization with no networks."""
        org_id = "org_123"
        mock_api.organizations.getOrganizationNetworks.return_value = []

        result = await inventory_service.get_networks(org_id)

        assert len(result) == 0

    async def test_empty_devices(self, mock_api, inventory_service):
        """Test handling of organization with no devices."""
        org_id = "org_123"
        mock_api.organizations.getOrganizationDevices.return_value = []

        result = await inventory_service.get_devices(org_id)

        assert len(result) == 0

    async def test_api_error_handling(self, mock_api, inventory_service):
        """Test that API errors are propagated."""
        org_id = "org_123"
        mock_api.organizations.getOrganizationNetworks.side_effect = Exception("API Error")

        with pytest.raises(Exception, match="API Error"):
            await inventory_service.get_networks(org_id)

    async def test_network_filter_with_no_matching_devices(self, mock_api, inventory_service):
        """Test network filtering when no devices match."""
        org_id = "org_123"
        network_id = "N_nonexistent"

        devices = DeviceFactory.create_many(5, network_id="N_other")
        mock_api.organizations.getOrganizationDevices.return_value = devices

        result = await inventory_service.get_devices(org_id, network_id=network_id)

        assert len(result) == 0


def _make_api_error(status_code: int):
    """Build a real ``meraki.exceptions.APIError`` with the given HTTP status."""
    from meraki.exceptions import APIError

    metadata = {"tags": ["organizations"], "operation": "test"}
    response = MagicMock()
    response.status_code = status_code
    response.reason = "Error"
    response.json.return_value = {"errors": [f"HTTP {status_code}"]}
    return APIError(metadata, response)


class TestMakeApiCallAuthLatch:
    """`_make_api_call` records the auth-outcome latch on AsyncMerakiClient (#509)."""

    async def test_success_records_auth_true(self, inventory_service) -> None:
        """A successful fetch records the latch as authenticated (True)."""
        from meraki_dashboard_exporter.api.client import AsyncMerakiClient

        def fetcher(*args, **kwargs):
            return {"ok": True}

        result = await inventory_service._make_api_call(fetcher, expect=dict)

        assert result == {"ok": True}
        assert AsyncMerakiClient.get_auth_ok() is True

    async def test_401_raises_and_records_auth_false(self, inventory_service) -> None:
        """A 401 APIError propagates AND records the latch as unauthenticated (False)."""
        from meraki.exceptions import APIError

        from meraki_dashboard_exporter.api.client import AsyncMerakiClient

        def fetcher(*args, **kwargs):
            raise _make_api_error(401)

        with pytest.raises(APIError):
            await inventory_service._make_api_call(fetcher, expect=dict)

        assert AsyncMerakiClient.get_auth_ok() is False

    async def test_500_leaves_latch_unchanged(self, inventory_service) -> None:
        """A non-401 APIError (e.g. 500) does not alter the auth latch."""
        from meraki.exceptions import APIError

        from meraki_dashboard_exporter.api.client import AsyncMerakiClient

        AsyncMerakiClient.record_auth_outcome(True)

        def fetcher(*args, **kwargs):
            raise _make_api_error(500)

        with pytest.raises(APIError):
            await inventory_service._make_api_call(fetcher, expect=dict)

        assert AsyncMerakiClient.get_auth_ok() is True


class TestWarmCacheAuthError:
    """warm_cache logs a concise 401 warning, not a frame-locals blob (#589)."""

    async def test_401_on_get_organizations_logs_concise_warning(
        self, mock_api, mock_settings, monkeypatch
    ) -> None:
        """A 401 fetching organizations produces one WARNING + DEBUG traceback, no blob."""
        from meraki_dashboard_exporter.services import inventory as inv_mod

        mock_logger = MagicMock()
        monkeypatch.setattr(inv_mod, "logger", mock_logger)

        mock_api.organizations.getOrganizations.side_effect = _make_api_error(401)
        service = OrganizationInventory(mock_api, mock_settings)

        await service.warm_cache()

        # logger.exception would dump the 2KB frame-locals blob - must NOT be used.
        mock_logger.exception.assert_not_called()
        assert mock_logger.warning.call_count == 1
        warning_msg = mock_logger.warning.call_args.args[0]
        assert "401" in warning_msg
        assert "MERAKI_EXPORTER_MERAKI__API_KEY" in warning_msg
        # Full traceback is emitted only at DEBUG (exc_info=True).
        assert any(call.kwargs.get("exc_info") for call in mock_logger.debug.call_args_list)

    async def test_401_on_per_org_warm_logs_concise_warning(
        self, mock_api, mock_settings, monkeypatch
    ) -> None:
        """A 401 while warming a specific org also gets the concise treatment."""
        from meraki_dashboard_exporter.services import inventory as inv_mod

        mock_logger = MagicMock()
        monkeypatch.setattr(inv_mod, "logger", mock_logger)

        orgs = OrganizationFactory.create_many(1)
        mock_api.organizations.getOrganizations.return_value = orgs
        mock_api.organizations.getOrganizationNetworks.side_effect = _make_api_error(401)
        service = OrganizationInventory(mock_api, mock_settings)

        await service.warm_cache()

        mock_logger.exception.assert_not_called()
        assert mock_logger.warning.call_count == 1
        warning_msg = mock_logger.warning.call_args.args[0]
        assert "401" in warning_msg
        assert "MERAKI_EXPORTER_MERAKI__API_KEY" in warning_msg
        assert any(call.kwargs.get("exc_info") for call in mock_logger.debug.call_args_list)

    async def test_non_401_error_still_uses_exception_log(
        self, mock_api, mock_settings, monkeypatch
    ) -> None:
        """A non-401 failure keeps the existing logger.exception behavior."""
        from meraki_dashboard_exporter.services import inventory as inv_mod

        mock_logger = MagicMock()
        monkeypatch.setattr(inv_mod, "logger", mock_logger)

        mock_api.organizations.getOrganizations.side_effect = _make_api_error(500)
        service = OrganizationInventory(mock_api, mock_settings)

        await service.warm_cache()

        mock_logger.exception.assert_called_once()
        mock_logger.warning.assert_not_called()


class TestOrganizationInventoryMetrics:
    """Test metrics tracking in inventory service."""

    async def test_cache_hit_metrics(self, mock_api, inventory_service):
        """Test that cache hits are tracked correctly."""
        org_id = "org_123"
        networks = NetworkFactory.create_many(3, org_id=org_id)
        mock_api.organizations.getOrganizationNetworks.return_value = networks

        # First access (miss)
        await inventory_service.get_networks(org_id)

        # Multiple subsequent accesses (hits)
        await inventory_service.get_networks(org_id)
        await inventory_service.get_networks(org_id)
        await inventory_service.get_networks(org_id)

        stats = inventory_service.get_cache_stats()
        assert stats["cache_hits"] == 3
        assert stats["cache_misses"] == 1
        assert stats["cached_networks"] == 1  # One org cached

    async def test_cache_miss_metrics(self, mock_api, inventory_service):
        """Test that cache misses are tracked correctly."""
        networks1 = NetworkFactory.create_many(3, org_id="org_1")
        networks2 = NetworkFactory.create_many(4, org_id="org_2")

        def side_effect(*args, **kwargs):
            org_id = args[0]
            if org_id == "org_1":
                return networks1
            return networks2

        mock_api.organizations.getOrganizationNetworks.side_effect = side_effect

        # Access different orgs (all misses)
        await inventory_service.get_networks("org_1")
        await inventory_service.get_networks("org_2")

        stats = inventory_service.get_cache_stats()
        assert stats["cache_misses"] == 2
        assert stats["cache_hits"] == 0
        assert stats["cached_networks"] == 2  # Two orgs cached


class TestOrganizationInventoryNetworkFilter:
    """Network-filter behaviour at the inventory read path."""

    async def test_get_networks_applies_filter(self, mock_api, mock_settings) -> None:
        """get_networks returns only filtered networks; cache stores the full list."""
        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings
        from meraki_dashboard_exporter.core.network_filter import NetworkFilter

        mock_api.organizations.getOrganizationNetworks.return_value = [
            {"id": "L_1", "name": "prod-a", "tags": ["production"]},
            {"id": "L_2", "name": "lab-a", "tags": ["lab"]},
        ]
        nf = NetworkFilter(NetworkFilterSettings(exclude_tags=["lab"]))
        inv = OrganizationInventory(mock_api, mock_settings, network_filter=nf)

        result = await inv.get_networks("ORG")
        assert [n["id"] for n in result] == ["L_1"]

        # Cache contains the full unfiltered list.
        assert [n["id"] for n in inv._networks.entries["ORG"].value] == ["L_1", "L_2"]

        # unfiltered=True returns the full list.
        full = await inv.get_networks("ORG", unfiltered=True)
        assert [n["id"] for n in full] == ["L_1", "L_2"]

    async def test_get_networks_no_filter_returns_all(self, mock_api, mock_settings) -> None:
        """When no filter is supplied, get_networks returns all networks."""
        mock_api.organizations.getOrganizationNetworks.return_value = [
            {"id": "L_1", "name": "x", "tags": []},
            {"id": "L_2", "name": "y", "tags": []},
        ]
        inv = OrganizationInventory(mock_api, mock_settings, network_filter=None)

        result = await inv.get_networks("ORG")
        assert [n["id"] for n in result] == ["L_1", "L_2"]

    async def test_get_networks_filter_applies_on_cache_hit(self, mock_api, mock_settings) -> None:
        """Regression: filter must apply on cache-hit returns, not just cache-miss.

        The cache-hit path is the production-warm path — missing it is a silent
        regression. This test exercises both pre-lock and post-lock cache hits.
        """
        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings
        from meraki_dashboard_exporter.core.network_filter import NetworkFilter

        mock_api.organizations.getOrganizationNetworks.return_value = [
            {"id": "L_1", "name": "prod", "tags": []},
            {"id": "L_2", "name": "lab", "tags": ["lab"]},
        ]
        nf = NetworkFilter(NetworkFilterSettings(exclude_tags=["lab"]))
        inv = OrganizationInventory(mock_api, mock_settings, network_filter=nf)

        # First call populates the cache.
        first = await inv.get_networks("ORG")
        assert [n["id"] for n in first] == ["L_1"]

        # Second call must hit the cache AND still apply the filter.
        second = await inv.get_networks("ORG")
        assert [n["id"] for n in second] == ["L_1"]

        # Confirm the SDK was only called once — second call was a cache hit.
        assert mock_api.organizations.getOrganizationNetworks.call_count == 1

    async def test_get_devices_drops_devices_in_excluded_networks(
        self, mock_api, mock_settings
    ) -> None:
        """Devices whose networkId is excluded are dropped from get_devices."""
        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings
        from meraki_dashboard_exporter.core.network_filter import NetworkFilter

        mock_api.organizations.getOrganizationNetworks.return_value = [
            {"id": "L_1", "name": "prod", "tags": []},
            {"id": "L_2", "name": "lab", "tags": ["lab"]},
        ]
        mock_api.organizations.getOrganizationDevices.return_value = [
            {"serial": "Q1", "networkId": "L_1"},
            {"serial": "Q2", "networkId": "L_2"},
            {"serial": "Q3", "networkId": "L_1"},
        ]
        nf = NetworkFilter(NetworkFilterSettings(exclude_tags=["lab"]))
        inv = OrganizationInventory(mock_api, mock_settings, network_filter=nf)
        # Populate networks cache first so the filter has a list to resolve against.
        await inv.get_networks("ORG")

        result = await inv.get_devices("ORG")
        assert sorted(d["serial"] for d in result) == ["Q1", "Q3"]

        # Underlying cache still has all devices.
        assert {d["serial"] for d in inv._devices.entries["ORG"].value} == {"Q1", "Q2", "Q3"}

        # unfiltered returns all.
        all_devices = await inv.get_devices("ORG", unfiltered=True)
        assert sorted(d["serial"] for d in all_devices) == ["Q1", "Q2", "Q3"]

    async def test_get_device_availabilities_filters_by_network(
        self, mock_api, mock_settings
    ) -> None:
        """Device availability records for excluded networks are dropped."""
        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings
        from meraki_dashboard_exporter.core.network_filter import NetworkFilter

        mock_api.organizations.getOrganizationNetworks.return_value = [
            {"id": "L_1", "name": "prod", "tags": []},
            {"id": "L_2", "name": "lab", "tags": ["lab"]},
        ]
        mock_api.organizations.getOrganizationDevicesAvailabilities.return_value = [
            {"serial": "Q1", "network": {"id": "L_1"}, "status": "online"},
            {"serial": "Q2", "network": {"id": "L_2"}, "status": "online"},
        ]
        nf = NetworkFilter(NetworkFilterSettings(exclude_tags=["lab"]))
        inv = OrganizationInventory(mock_api, mock_settings, network_filter=nf)
        await inv.get_networks("ORG")

        result = await inv.get_device_availabilities("ORG")
        assert [a["serial"] for a in result] == ["Q1"]

    async def test_get_device_availabilities_filters_flat_network_id_shape(
        self, mock_api, mock_settings
    ) -> None:
        """Filter handles availability records with flat networkId field too."""
        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings
        from meraki_dashboard_exporter.core.network_filter import NetworkFilter

        mock_api.organizations.getOrganizationNetworks.return_value = [
            {"id": "L_1", "name": "prod", "tags": []},
            {"id": "L_2", "name": "lab", "tags": ["lab"]},
        ]
        mock_api.organizations.getOrganizationDevicesAvailabilities.return_value = [
            {"serial": "Q1", "networkId": "L_1", "status": "online"},
            {"serial": "Q2", "networkId": "L_2", "status": "online"},
        ]
        nf = NetworkFilter(NetworkFilterSettings(exclude_tags=["lab"]))
        inv = OrganizationInventory(mock_api, mock_settings, network_filter=nf)
        await inv.get_networks("ORG")

        result = await inv.get_device_availabilities("ORG")
        assert [a["serial"] for a in result] == ["Q1"]

    async def test_get_device_availabilities_with_cold_network_cache_does_not_deadlock(
        self, mock_api, mock_settings
    ) -> None:
        """An active filter with no cached networks must not re-enter the inventory lock.

        The availability fetch used to apply the filter while still holding the
        (non-reentrant) lock; with a cold network cache the filter calls
        ``get_networks``, which needs the same lock, and the call hung until the
        collector timeout.
        """
        import asyncio

        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings
        from meraki_dashboard_exporter.core.network_filter import NetworkFilter

        mock_api.organizations.getOrganizationNetworks.return_value = [
            {"id": "L_1", "name": "prod", "tags": []},
            {"id": "L_2", "name": "lab", "tags": ["lab"]},
        ]
        mock_api.organizations.getOrganizationDevicesAvailabilities.return_value = [
            {"serial": "Q1", "network": {"id": "L_1"}, "status": "online"},
            {"serial": "Q2", "network": {"id": "L_2"}, "status": "online"},
        ]
        nf = NetworkFilter(NetworkFilterSettings(exclude_tags=["lab"]))
        inv = OrganizationInventory(mock_api, mock_settings, network_filter=nf)
        # Deliberately no get_networks() first: the network cache is cold.

        result = await asyncio.wait_for(inv.get_device_availabilities("ORG"), timeout=2.0)
        assert [a["serial"] for a in result] == ["Q1"]


class TestOrganizationInventoryValidation:
    """Reject SDK responses with the exhausted-retry error shape before caching.

    The Meraki SDK returns a ``{"errors": [...]}`` dict on retry exhaustion or
    semantic validation failures. Inventory must surface those via
    ``validate_response_format`` so downstream collectors don't iterate over
    error dicts.
    """

    async def test_get_organizations_rejects_error_shape(self, mock_api, mock_settings) -> None:
        """Reject SDK error-shape responses for getOrganizations and skip caching."""
        from meraki_dashboard_exporter.core.error_handling import DataValidationError

        mock_settings.meraki.org_id = None
        mock_api.organizations.getOrganizations.return_value = {"errors": ["something broke"]}
        inventory = OrganizationInventory(mock_api, mock_settings)

        with pytest.raises(DataValidationError):
            await inventory.get_organizations()

        # Cache must remain unpopulated.
        assert "global" not in inventory._organizations.entries  # Neither value nor timestamp.

    async def test_get_organizations_rate_limit_in_body_raises_retryable(
        self, mock_api, mock_settings
    ) -> None:
        """Rate-limit errors in the body raise RetryableAPIError so retries kick in."""
        from meraki_dashboard_exporter.core.error_handling import RetryableAPIError

        mock_settings.meraki.org_id = None
        mock_api.organizations.getOrganizations.return_value = {
            "errors": ["API rate limit exceeded for organization"]
        }
        inventory = OrganizationInventory(mock_api, mock_settings)

        with pytest.raises(RetryableAPIError):
            await inventory.get_organizations()
        assert "global" not in inventory._organizations.entries

    async def test_get_networks_rejects_error_shape(self, mock_api, inventory_service) -> None:
        """Reject SDK error-shape responses for getOrganizationNetworks and skip caching."""
        from meraki_dashboard_exporter.core.error_handling import DataValidationError

        mock_api.organizations.getOrganizationNetworks.return_value = {
            "errors": ["network fetch failed"]
        }

        with pytest.raises(DataValidationError):
            await inventory_service.get_networks("ORG")

        assert "ORG" not in inventory_service._networks.entries

    async def test_get_networks_rejects_unexpected_dict(self, mock_api, inventory_service) -> None:
        """A bare dict where a list is expected raises DataValidationError."""
        from meraki_dashboard_exporter.core.error_handling import DataValidationError

        # A dict (not list, not "items"-wrapped, not "errors"-shaped) is invalid.
        mock_api.organizations.getOrganizationNetworks.return_value = {"id": "L_1"}

        with pytest.raises(DataValidationError):
            await inventory_service.get_networks("ORG")
        assert "ORG" not in inventory_service._networks.entries

    async def test_get_devices_rejects_error_shape(self, mock_api, inventory_service) -> None:
        """Reject SDK error-shape responses for getOrganizationDevices and skip caching."""
        from meraki_dashboard_exporter.core.error_handling import DataValidationError

        mock_api.organizations.getOrganizationDevices.return_value = {
            "errors": ["device fetch failed"]
        }

        with pytest.raises(DataValidationError):
            await inventory_service.get_devices("ORG")
        assert "ORG" not in inventory_service._devices.entries

    async def test_get_device_availabilities_rejects_error_shape(
        self, mock_api, inventory_service
    ) -> None:
        """Reject SDK error-shape responses for getOrganizationDevicesAvailabilities."""
        from meraki_dashboard_exporter.core.error_handling import DataValidationError

        mock_api.organizations.getOrganizationDevicesAvailabilities.return_value = {
            "errors": ["availability fetch failed"]
        }

        with pytest.raises(DataValidationError):
            await inventory_service.get_device_availabilities("ORG")
        assert "ORG" not in inventory_service._device_availabilities.entries

    @pytest.mark.parametrize(
        "method", ["getOrganizationLicensesOverview", "getOrganizationLicenses"]
    )
    async def test_get_licenses_rejects_error_shape(
        self, method, mock_api, inventory_service
    ) -> None:
        """An error-shape licence response is a failure that the collector must see (#509)."""
        from meraki_dashboard_exporter.core.error_handling import DataValidationError

        getattr(mock_api.organizations, method).return_value = {"errors": ["fetch failed"]}
        read = {
            "getOrganizationLicensesOverview": inventory_service.get_licenses_overview,
            "getOrganizationLicenses": inventory_service.get_licenses,
        }[method]

        with pytest.raises(DataValidationError):
            await read("ORG")
        assert "ORG" not in inventory_service._licenses_overview.entries
        assert "ORG" not in inventory_service._licenses.entries


class TestOrganizationInventoryAllowedIds:
    """`get_allowed_network_ids` exposes the filter-resolved network set to collectors."""

    async def test_returns_none_when_no_filter(self, mock_api, mock_settings) -> None:
        """Without a NetworkFilter the helper returns None (filtering disabled)."""
        inventory = OrganizationInventory(mock_api, mock_settings, network_filter=None)
        assert await inventory.get_allowed_network_ids("ORG") is None

    async def test_returns_none_when_filter_inactive(self, mock_api, mock_settings) -> None:
        """An empty NetworkFilter is inactive and the helper returns None."""
        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings
        from meraki_dashboard_exporter.core.network_filter import NetworkFilter

        nf = NetworkFilter(NetworkFilterSettings())  # no rules → inactive
        inventory = OrganizationInventory(mock_api, mock_settings, network_filter=nf)
        assert await inventory.get_allowed_network_ids("ORG") is None

    async def test_returns_filtered_set(self, mock_api, mock_settings) -> None:
        """Active filter returns the resolved set of allowed network IDs."""
        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings
        from meraki_dashboard_exporter.core.network_filter import NetworkFilter

        mock_api.organizations.getOrganizationNetworks.return_value = [
            {"id": "L_1", "name": "prod", "tags": []},
            {"id": "L_2", "name": "lab", "tags": ["lab"]},
            {"id": "L_3", "name": "prod-2", "tags": []},
        ]
        nf = NetworkFilter(NetworkFilterSettings(exclude_tags=["lab"]))
        inventory = OrganizationInventory(mock_api, mock_settings, network_filter=nf)

        allowed = await inventory.get_allowed_network_ids("ORG")
        assert allowed == {"L_1", "L_3"}

    async def test_populates_network_cache_once(self, mock_api, mock_settings) -> None:
        """Repeated calls reuse the cached network list — no extra API call."""
        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings
        from meraki_dashboard_exporter.core.network_filter import NetworkFilter

        mock_api.organizations.getOrganizationNetworks.return_value = [
            {"id": "L_1", "name": "prod", "tags": []}
        ]
        nf = NetworkFilter(NetworkFilterSettings(exclude_tags=["lab"]))
        inventory = OrganizationInventory(mock_api, mock_settings, network_filter=nf)

        await inventory.get_allowed_network_ids("ORG")
        await inventory.get_allowed_network_ids("ORG")
        assert mock_api.organizations.getOrganizationNetworks.call_count == 1

    async def test_force_refresh_bumps_api_call(self, mock_api, mock_settings) -> None:
        """force_refresh=True bypasses the cache and fetches a fresh list."""
        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings
        from meraki_dashboard_exporter.core.network_filter import NetworkFilter

        mock_api.organizations.getOrganizationNetworks.return_value = [
            {"id": "L_1", "name": "prod", "tags": []}
        ]
        nf = NetworkFilter(NetworkFilterSettings(exclude_tags=["lab"]))
        inventory = OrganizationInventory(mock_api, mock_settings, network_filter=nf)

        await inventory.get_allowed_network_ids("ORG")
        await inventory.get_allowed_network_ids("ORG", force_refresh=True)
        assert mock_api.organizations.getOrganizationNetworks.call_count == 2


class TestFilterMatchSeriesExpiry:
    """meraki_network_filter_match series must not leak for deleted networks (F-079)."""

    def test_stale_filter_match_series_removed(self, inventory_service) -> None:
        """Deleted networks must have their filter_match series removed.

        A network present in one refresh but gone in the next must have its
        filter_match series removed, not left as a stale orphan.
        """
        gauge = inventory_service._filter_match_gauge

        nets_v1 = [
            {"id": "N_1", "name": "one"},
            {"id": "N_2", "name": "two"},
        ]
        inventory_service._emit_filter_metrics("ORG", nets_v1)
        assert ("ORG", "N_1") in gauge._metrics
        assert ("ORG", "N_2") in gauge._metrics

        # N_2 deleted; refresh with only N_1.
        inventory_service._emit_filter_metrics("ORG", [{"id": "N_1", "name": "one"}])
        assert ("ORG", "N_1") in gauge._metrics
        assert ("ORG", "N_2") not in gauge._metrics

    def test_uses_metric_name_enums(self, inventory_service) -> None:
        """The filter/cache-size gauges must use enum-derived names, not raw literals."""
        from meraki_dashboard_exporter.core.constants.metrics_constants import (
            CollectorMetricName,
            NetworkMetricName,
        )

        assert (
            inventory_service._filter_match_gauge._name
            == NetworkMetricName.NETWORK_FILTER_MATCH.value
        )
        assert (
            inventory_service._cache_size._name == CollectorMetricName.INVENTORY_CACHE_ENTRIES.value
        )


class TestOrganizationInventoryLicenses:
    """`get_licenses_overview` / `get_licenses` caching and failure semantics."""

    async def test_get_licenses_overview_caching(self, mock_api, inventory_service) -> None:
        """The overview is cached across calls - only one API call."""
        org_id = "org_lic_1"
        mock_api.organizations.getOrganizationLicensesOverview.return_value = {
            "status": "OK",
            "licensedDeviceCounts": {"MS": 5},
        }

        result1 = await inventory_service.get_licenses_overview(org_id)
        result2 = await inventory_service.get_licenses_overview(org_id)

        assert result1 == {"status": "OK", "licensedDeviceCounts": {"MS": 5}}
        assert result2 == result1
        assert mock_api.organizations.getOrganizationLicensesOverview.call_count == 1

    @pytest.mark.parametrize("status", [400, 402, 404])
    async def test_get_licenses_overview_returns_none_when_unsupported(
        self, status, mock_api, inventory_service
    ) -> None:
        """An organisation without this licensing model yields None, not {} (F-100, #516)."""
        org_id = "org_lic_2"
        mock_api.organizations.getOrganizationLicensesOverview.side_effect = _make_api_error(status)

        result = await inventory_service.get_licenses_overview(org_id)

        assert result is None
        assert org_id not in inventory_service._licenses_overview.entries

    async def test_get_licenses_overview_raises_on_failure(
        self, mock_api, inventory_service
    ) -> None:
        """Any other failure reaches the collector, which counts it (#509)."""
        mock_api.organizations.getOrganizationLicensesOverview.side_effect = Exception(
            "Connection timeout"
        )

        with pytest.raises(Exception, match="Connection timeout"):
            await inventory_service.get_licenses_overview("org_lic_2")
        assert "org_lic_2" not in inventory_service._licenses_overview.entries

    async def test_get_licenses_caching(self, mock_api, inventory_service) -> None:
        """The per-device license list is cached across calls (F-102) - only one API call."""
        org_id = "org_lic_3"
        licenses = [
            {"licenseType": "ENT", "state": "active"},
            {"licenseType": "ENT", "state": "active"},
        ]
        mock_api.organizations.getOrganizationLicenses.return_value = licenses

        result1 = await inventory_service.get_licenses(org_id)
        result2 = await inventory_service.get_licenses(org_id)

        assert result1 == licenses
        assert result2 == licenses
        assert mock_api.organizations.getOrganizationLicenses.call_count == 1

    async def test_get_licenses_passes_total_pages_all(self, mock_api, inventory_service) -> None:
        """get_licenses must paginate the full list, mirroring the collector's own fetch."""
        org_id = "org_lic_4"
        mock_api.organizations.getOrganizationLicenses.return_value = []

        await inventory_service.get_licenses(org_id)

        call_args = mock_api.organizations.getOrganizationLicenses.call_args
        assert call_args[0][0] == org_id
        assert call_args[1]["total_pages"] == "all"

    @pytest.mark.parametrize("status", [400, 402, 404])
    async def test_get_licenses_returns_none_when_unsupported(
        self, status, mock_api, inventory_service
    ) -> None:
        """An unsupported licence list yields None, distinct from an empty list."""
        org_id = "org_lic_5"
        mock_api.organizations.getOrganizationLicenses.side_effect = _make_api_error(status)

        result = await inventory_service.get_licenses(org_id)

        assert result is None
        assert org_id not in inventory_service._licenses.entries

    async def test_get_licenses_raises_on_failure(self, mock_api, inventory_service) -> None:
        """Any other failure reaches the collector, which counts it (#509)."""
        mock_api.organizations.getOrganizationLicenses.side_effect = Exception("Connection error")

        with pytest.raises(Exception, match="Connection error"):
            await inventory_service.get_licenses("org_lic_5")
        assert "org_lic_5" not in inventory_service._licenses.entries

    async def test_get_licenses_force_refresh_bypasses_cache(
        self, mock_api, inventory_service
    ) -> None:
        """force_refresh=True bypasses the cache and re-fetches."""
        org_id = "org_lic_6"
        mock_api.organizations.getOrganizationLicenses.return_value = []

        await inventory_service.get_licenses(org_id)
        await inventory_service.get_licenses(org_id, force_refresh=True)

        assert mock_api.organizations.getOrganizationLicenses.call_count == 2

    async def test_invalidate_clears_license_list_cache(self, mock_api, inventory_service) -> None:
        """invalidate(org_id) must also clear the new per-device license cache."""
        org_id = "org_lic_7"
        mock_api.organizations.getOrganizationLicenses.return_value = []

        await inventory_service.get_licenses(org_id)
        assert org_id in inventory_service._licenses.entries

        await inventory_service.invalidate(org_id=org_id)
        assert org_id not in inventory_service._licenses.entries  # Includes the timestamp.


class TestOrganizationInventorySingleOrgName:
    """Single-org mode must fetch the real organization name (F-116)."""

    async def test_single_org_mode_fetches_real_name(
        self, mock_api, mock_settings, inventory_service
    ) -> None:
        """getOrganization is called and its name used, not the placeholder org_id."""
        org_id = "123456"
        mock_settings.meraki.org_id = org_id
        mock_api.organizations.getOrganization.return_value = {
            "id": org_id,
            "name": "Acme Corp HQ",
        }

        result = await inventory_service.get_organizations()

        assert len(result) == 1
        assert result[0]["id"] == org_id
        assert result[0]["name"] == "Acme Corp HQ"
        mock_api.organizations.getOrganization.assert_called_once_with(org_id)
        mock_api.organizations.getOrganizations.assert_not_called()

    async def test_single_org_mode_falls_back_to_org_id_on_failure(
        self, mock_api, mock_settings, inventory_service
    ) -> None:
        """If getOrganization fails, fall back to the org_id placeholder name."""
        org_id = "654321"
        mock_settings.meraki.org_id = org_id
        mock_api.organizations.getOrganization.side_effect = Exception("Connection error")

        result = await inventory_service.get_organizations()

        assert len(result) == 1
        assert result[0]["id"] == org_id
        assert result[0]["name"] == org_id

    async def test_single_org_mode_name_is_cached(
        self, mock_api, mock_settings, inventory_service
    ) -> None:
        """The fetched org name is cached like any other organizations() call."""
        org_id = "789012"
        mock_settings.meraki.org_id = org_id
        mock_api.organizations.getOrganization.return_value = {
            "id": org_id,
            "name": "Cached Org",
        }

        result1 = await inventory_service.get_organizations()
        result2 = await inventory_service.get_organizations()

        assert result1[0]["name"] == "Cached Org"
        assert result2[0]["name"] == "Cached Org"
        assert mock_api.organizations.getOrganization.call_count == 1

    async def test_single_org_mode_keeps_cached_name_when_refresh_fails(
        self, mock_api, mock_settings, inventory_service
    ) -> None:
        """A failed refresh keeps the last good name and retries after 60 s."""
        org_id = "112233"
        mock_settings.meraki.org_id = org_id
        get_org = mock_api.organizations.getOrganization
        get_org.return_value = {"id": org_id, "name": "Acme"}

        clock = MagicMock()
        clock.time.return_value = 1000.0
        with patch("meraki_dashboard_exporter.services.inventory.time", clock):
            first = await inventory_service.get_organizations()
            assert first[0]["name"] == "Acme"
            assert get_org.call_count == 1

            # Past the maximum jittered TTL (900 x 1.1 = 990 s), the refresh fails.
            clock.time.return_value = 1000.0 + 1000.0
            failure_time = clock.time.return_value
            get_org.side_effect = Exception("Connection error")
            second = await inventory_service.get_organizations()
            assert second[0]["name"] == "Acme"
            assert get_org.call_count == 2

            # Within the retry window no new SDK call is made.
            clock.time.return_value = failure_time + 30.0
            third = await inventory_service.get_organizations()
            assert third[0]["name"] == "Acme"
            assert get_org.call_count == 2

            # 61 s after the failure the lookup is retried and the new name returned.
            clock.time.return_value = failure_time + 61.0
            get_org.side_effect = None
            get_org.return_value = {"id": org_id, "name": "Acme Renamed"}
            fourth = await inventory_service.get_organizations()
            assert fourth[0]["name"] == "Acme Renamed"
            assert get_org.call_count == 3

    async def test_single_org_mode_first_failure_placeholder_retries_after_60s(
        self, mock_api, mock_settings, inventory_service
    ) -> None:
        """A first fetch that fails returns the org id, then retries after 60 s."""
        org_id = "445566"
        mock_settings.meraki.org_id = org_id
        get_org = mock_api.organizations.getOrganization
        get_org.side_effect = Exception("Connection error")

        clock = MagicMock()
        clock.time.return_value = 5000.0
        with patch("meraki_dashboard_exporter.services.inventory.time", clock):
            first = await inventory_service.get_organizations()
            assert first[0]["name"] == org_id
            assert get_org.call_count == 1

            clock.time.return_value = 5030.0
            await inventory_service.get_organizations()
            assert get_org.call_count == 1

            clock.time.return_value = 5061.0
            get_org.side_effect = None
            get_org.return_value = {"id": org_id, "name": "Real Name"}
            again = await inventory_service.get_organizations()
            assert again[0]["name"] == "Real Name"
            assert get_org.call_count == 2


class TestGetOrgShape:
    """Tests for OrganizationInventory.get_org_shape (#617, adaptive scheduler)."""

    @staticmethod
    def _dev(product_type: str, model: str, network_id: str) -> dict:
        """Build a device dict with the productType field the shape reads."""
        return DeviceFactory.create(
            model=model, network_id=network_id, product_type=product_type
        ) | {"productType": product_type}

    def _inventory_with_filter(self, mock_api, mock_settings, network_filter=None):
        """Construct an inventory optionally wired with a NetworkFilter."""
        return OrganizationInventory(mock_api, mock_settings, network_filter=network_filter)

    async def test_mixed_org_counts(self, mock_api, mock_settings):
        """A mixed org yields correct per-type network and device counts."""
        inv = self._inventory_with_filter(mock_api, mock_settings)
        org_id = "O1"

        networks = [
            NetworkFactory.create(network_id="N_w", product_types=["wireless"]),
            NetworkFactory.create(network_id="N_ws", product_types=["wireless", "switch"]),
            NetworkFactory.create(network_id="N_appl", product_types=["appliance"]),
            NetworkFactory.create(network_id="N_sensor", product_types=["sensor"]),
            NetworkFactory.create(network_id="N_cam", product_types=["camera"]),
            NetworkFactory.create(network_id="N_cell", product_types=["cellularGateway"]),
        ]
        devices = [
            self._dev("wireless", "MR36", "N_w"),
            self._dev("wireless", "MR46", "N_ws"),
            self._dev("switch", "MS250-48", "N_ws"),
            self._dev("appliance", "MX64", "N_appl"),
            self._dev("appliance", "vmx-small", "N_appl"),  # virtual MX (excluded from physical)
            self._dev("camera", "MV12", "N_cam"),
            self._dev("sensor", "MT10", "N_sensor"),
            self._dev("cellularGateway", "MG21", "N_cell"),
        ]
        mock_api.organizations.getOrganizationNetworks.return_value = networks
        mock_api.organizations.getOrganizationDevices.return_value = devices

        shape = await inv.get_org_shape(org_id)

        assert shape.org_id == org_id
        # Networks (classified by productTypes membership)
        assert shape.network_count == 6
        assert shape.wireless_network_count == 2
        assert shape.switch_network_count == 1
        assert shape.appliance_network_count == 1
        assert shape.sensor_network_count == 1
        assert shape.camera_network_count == 1
        assert shape.cellular_network_count == 1
        # Devices (classified by productType)
        assert shape.device_count == 8
        assert shape.ap_count == 2
        assert shape.switch_count == 1
        assert shape.appliance_count == 2  # incl. vMX
        assert shape.physical_mx_count == 1  # vMX excluded (model starts VMX, case-insensitive)
        assert shape.camera_count == 1
        assert shape.sensor_count == 1
        assert shape.cellular_count == 1

    async def test_network_filter_reduces_counts(self, mock_api, mock_settings):
        """NetworkFilter shrinks both the network and device counts."""
        from meraki_dashboard_exporter.core.config_models import NetworkFilterSettings

        network_filter = NetworkFilter(NetworkFilterSettings(exclude_tags=["lab"]))
        inv = self._inventory_with_filter(mock_api, mock_settings, network_filter)
        org_id = "O1"

        networks = [
            NetworkFactory.create(network_id="N_prod", product_types=["wireless"], tags=[]),
            NetworkFactory.create(
                network_id="N_lab", product_types=["wireless", "switch"], tags=["lab"]
            ),
        ]
        devices = [
            self._dev("wireless", "MR36", "N_prod"),
            self._dev("wireless", "MR46", "N_lab"),  # dropped by filter
            self._dev("switch", "MS250-48", "N_lab"),  # dropped by filter
        ]
        mock_api.organizations.getOrganizationNetworks.return_value = networks
        mock_api.organizations.getOrganizationDevices.return_value = devices

        shape = await inv.get_org_shape(org_id)

        # Only the prod network + its single AP survive the filter.
        assert shape.network_count == 1
        assert shape.wireless_network_count == 1
        assert shape.switch_network_count == 0
        assert shape.device_count == 1
        assert shape.ap_count == 1
        assert shape.switch_count == 0

    async def test_empty_org_all_zeros(self, mock_api, mock_settings):
        """An org with no networks/devices yields an all-zero shape."""
        inv = self._inventory_with_filter(mock_api, mock_settings)
        org_id = "O_empty"
        mock_api.organizations.getOrganizationNetworks.return_value = []
        mock_api.organizations.getOrganizationDevices.return_value = []

        shape = await inv.get_org_shape(org_id)

        assert shape.org_id == org_id
        assert shape.network_count == 0
        assert shape.wireless_network_count == 0
        assert shape.switch_network_count == 0
        assert shape.appliance_network_count == 0
        assert shape.sensor_network_count == 0
        assert shape.camera_network_count == 0
        assert shape.cellular_network_count == 0
        assert shape.device_count == 0
        assert shape.ap_count == 0
        assert shape.switch_count == 0
        assert shape.appliance_count == 0
        assert shape.physical_mx_count == 0
        assert shape.camera_count == 0
        assert shape.sensor_count == 0
        assert shape.cellular_count == 0

    async def test_no_extra_api_calls_when_cached(self, mock_api, mock_settings):
        """get_org_shape triggers at most one networks + one devices fetch."""
        inv = self._inventory_with_filter(mock_api, mock_settings)
        org_id = "O1"
        mock_api.organizations.getOrganizationNetworks.return_value = [
            NetworkFactory.create(network_id="N_w", product_types=["wireless"])
        ]
        mock_api.organizations.getOrganizationDevices.return_value = [
            TestGetOrgShape._dev("wireless", "MR36", "N_w")
        ]

        # Warm the cache, then call again -- second call must be cache-only.
        await inv.get_org_shape(org_id)
        await inv.get_org_shape(org_id)

        assert mock_api.organizations.getOrganizationNetworks.call_count == 1
        assert mock_api.organizations.getOrganizationDevices.call_count == 1
