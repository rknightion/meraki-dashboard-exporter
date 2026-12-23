"""Tests for the ClientOverviewCollector."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from meraki_dashboard_exporter.collectors.organization_collectors.client_overview import (
    ClientOverviewCollector,
)
from meraki_dashboard_exporter.core.error_handling import RetryableAPIError
from tests.helpers.inventory import empty_inventory

if TYPE_CHECKING:
    pass


class TestClientOverviewCollector:
    """Test ClientOverviewCollector functionality."""

    @pytest.fixture
    def mock_api_builder(self):
        """Create a mock API builder."""
        from tests.helpers.mock_api import MockAPIBuilder

        return MockAPIBuilder()

    @pytest.fixture
    def settings(self):
        """Create test settings."""
        from pydantic import SecretStr

        from meraki_dashboard_exporter.core.config import Settings
        from meraki_dashboard_exporter.core.config_models import MerakiSettings

        return Settings(
            meraki=MerakiSettings(
                api_key=SecretStr("6bec40cf957de430a6f1f2baa056b367d6172e1e"), org_id="test-org-id"
            )
        )

    @pytest.fixture
    def isolated_registry(self, monkeypatch):
        """Create an isolated Prometheus registry."""
        from prometheus_client import CollectorRegistry

        registry = CollectorRegistry()
        return registry

    @pytest.fixture
    def client_overview_collector(
        self, mock_api_builder, settings, isolated_registry
    ) -> ClientOverviewCollector:
        """Create ClientOverviewCollector instance with mocked dependencies."""

        # Create a mock parent collector with required attributes
        class MockParentCollector:
            def __init__(self) -> None:
                self.api = mock_api_builder.build()
                self.settings = settings
                self.inventory = empty_inventory()
                self._api_calls: dict[str, int] = {}
                self._metrics: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}

            def _should_run_group(self, group: object) -> bool:
                return True

            def _mark_group_ran(self, group: object) -> None:
                pass

            def _group_ttl_seconds(self, group: object) -> float | None:
                return None

            def _track_api_call(self, method_name: str) -> None:
                self._api_calls[method_name] = self._api_calls.get(method_name, 0) + 1

            def _set_metric_value(
                self,
                metric_name: str,
                labels: dict[str, str],
                value: float | None,
                ttl_seconds: float | None = None,
            ) -> None:
                # Store metrics for verification
                if value is not None:
                    key = (metric_name, tuple(sorted(labels.items())))
                    self._metrics[key] = value

        parent = MockParentCollector()
        return ClientOverviewCollector(parent=parent)  # type: ignore[arg-type]

    async def test_collect_client_overview_metrics(
        self, client_overview_collector, mock_api_builder
    ):
        """Test collection of client overview metrics with typical data."""
        # Set up test data
        org_id = "123"
        org_name = "Test Org"

        # Create API response with client and usage data
        api_response = {
            "counts": {"total": 150, "wireless": 120, "wired": 30},
            "usage": {
                "overall": {
                    "total": 1048576,  # raw MB
                    "downstream": 786432,  # raw MB
                    "upstream": 262144,  # raw MB
                }
            },
        }

        # Configure mock API
        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", api_response
        ).build()
        client_overview_collector.api = api

        # Run collection
        await client_overview_collector.collect(org_id, org_name)

        # Verify API was called with correct parameters
        assert api.organizations.getOrganizationClientsOverview.called
        assert api.organizations.getOrganizationClientsOverview.call_args[0][0] == org_id
        assert api.organizations.getOrganizationClientsOverview.call_args[1]["timespan"] == 3600

        # Verify metrics were set correctly
        parent = client_overview_collector.parent

        # Check client count metric
        client_key = ("_clients_total", (("org_id", org_id),))
        assert client_key in parent._metrics
        assert parent._metrics[client_key] == 150

        # Check usage metrics
        total_usage_key = ("_usage_total_kb", (("org_id", org_id),))
        assert total_usage_key in parent._metrics
        assert parent._metrics[total_usage_key] == 1_048_576 * 1_048_576

        downstream_key = ("_usage_downstream_kb", (("org_id", org_id),))
        assert downstream_key in parent._metrics
        assert parent._metrics[downstream_key] == 786_432 * 1_048_576

        upstream_key = ("_usage_upstream_kb", (("org_id", org_id),))
        assert upstream_key in parent._metrics
        assert parent._metrics[upstream_key] == 262_144 * 1_048_576

        # Verify API call was tracked exactly once (by the @log_api_call decorator);
        # the redundant manual _track_api_call was removed (F-014, no double count).
        assert parent._api_calls.get("getOrganizationClientsOverview") == 1

    async def test_overview_usage_is_megabytes(self, client_overview_collector, mock_api_builder):
        """usage.overall is Meraki megabytes of 1_048_576 bytes (checked against the dashboard on 2026-11-11, #1031)."""
        org_id = "mb-org"
        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview",
            {
                "counts": {"total": 1},
                "usage": {"overall": {"total": 3, "downstream": 2, "upstream": 1}},
            },
        ).build()
        client_overview_collector.api = api

        await client_overview_collector.collect(org_id, "MB Org")

        m = client_overview_collector.parent._metrics
        labels = (("org_id", org_id),)
        assert m[("_usage_total_kb", labels)] == 3 * 1_048_576
        assert m[("_usage_downstream_kb", labels)] == 2 * 1_048_576
        assert m[("_usage_upstream_kb", labels)] == 1 * 1_048_576

    async def test_collect_with_zero_values_and_caching(
        self, client_overview_collector, mock_api_builder
    ):
        """Test that collector caches non-zero values and uses them when API returns all zeros."""
        org_id = "456"
        org_name = "Cache Test Org"

        # First collection with non-zero values
        good_response = {
            "counts": {"total": 100},
            "usage": {
                "overall": {"total": 500000, "downstream": 300000, "upstream": 200000}
            },  # raw MB
        }

        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", good_response
        ).build()
        client_overview_collector.api = api

        # First collection - should cache values
        await client_overview_collector.collect(org_id, org_name)

        # Verify cached values
        assert org_id in client_overview_collector._last_non_zero_values
        cached = client_overview_collector._last_non_zero_values[org_id]
        assert cached["total_clients"] == 100
        assert cached["total_bytes"] == 500_000 * 1_048_576
        assert cached["downstream_bytes"] == 300_000 * 1_048_576
        assert cached["upstream_bytes"] == 200_000 * 1_048_576

        # Second collection with all zeros
        zero_response = {
            "counts": {"total": 0},
            "usage": {"overall": {"total": 0, "downstream": 0, "upstream": 0}},
        }

        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", zero_response
        ).build()
        client_overview_collector.api = api

        # Clear previous metrics for clean test
        parent = client_overview_collector.parent
        parent._metrics.clear()

        # Second collection - should use cached values
        await client_overview_collector.collect(org_id, org_name)

        # Verify cached values were used
        client_key = ("_clients_total", (("org_id", org_id),))
        assert parent._metrics[client_key] == 100  # Cached value

        total_usage_key = ("_usage_total_kb", (("org_id", org_id),))
        assert parent._metrics[total_usage_key] == 500_000 * 1_048_576  # Cached value

        downstream_key = ("_usage_downstream_kb", (("org_id", org_id),))
        assert parent._metrics[downstream_key] == 300_000 * 1_048_576  # Cached value

        upstream_key = ("_usage_upstream_kb", (("org_id", org_id),))
        assert parent._metrics[upstream_key] == 200_000 * 1_048_576  # Cached value

    async def test_collect_with_missing_fields(self, client_overview_collector, mock_api_builder):
        """Test handling of response with missing fields."""
        org_id = "789"
        org_name = "Partial Data Org"

        # Response with missing usage data
        api_response = {
            "counts": {"total": 50}
            # Missing usage field entirely
        }

        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", api_response
        ).build()
        client_overview_collector.api = api

        # Run collection - should handle gracefully
        await client_overview_collector.collect(org_id, org_name)

        parent = client_overview_collector.parent

        # Client count should be set
        client_key = ("_clients_total", (("org_id", org_id),))
        assert client_key in parent._metrics
        assert parent._metrics[client_key] == 50

        # Usage metrics should be set to 0
        total_usage_key = ("_usage_total_kb", (("org_id", org_id),))
        assert total_usage_key in parent._metrics
        assert parent._metrics[total_usage_key] == 0

    async def test_collect_with_empty_response(self, client_overview_collector, mock_api_builder):
        """Test handling of empty API response."""
        org_id = "111"
        org_name = "Empty Response Org"

        # Configure mock API to return empty dict
        api = mock_api_builder.with_custom_response("getOrganizationClientsOverview", {}).build()
        client_overview_collector.api = api

        # Run collection - should handle gracefully
        await client_overview_collector.collect(org_id, org_name)

        parent = client_overview_collector.parent

        # When response is empty (no client overview data), no metrics should be set
        # This is the actual behavior as shown in the code: it logs a warning but doesn't set metrics
        assert len(parent._metrics) == 0

    async def test_collect_with_none_response(self, client_overview_collector, mock_api_builder):
        """Test handling when API returns None."""
        org_id = "222"
        org_name = "None Response Org"

        # Configure mock API to return None
        api = mock_api_builder.with_custom_response("getOrganizationClientsOverview", None).build()
        client_overview_collector.api = api

        # Run collection - should handle gracefully
        await client_overview_collector.collect(org_id, org_name)

        # Verify no metrics were set
        parent = client_overview_collector.parent
        assert len(parent._metrics) == 0

    async def test_collect_with_404_error(self, client_overview_collector, mock_api_builder):
        """Test handling of 404 error (endpoint not available)."""
        org_id = "333"
        org_name = "404 Error Org"

        # Configure mock API with 404 error
        api = mock_api_builder.with_error(
            "getOrganizationClientsOverview", Exception("404 Not Found")
        ).build()
        client_overview_collector.api = api

        # Run collection - should handle 404 gracefully
        await client_overview_collector.collect(org_id, org_name)

        # Verify no metrics were set
        parent = client_overview_collector.parent
        assert len(parent._metrics) == 0

    async def test_collect_with_general_api_error(
        self, client_overview_collector, mock_api_builder
    ):
        """Test handling of general API errors."""
        org_id = "444"
        org_name = "API Error Org"

        # Configure mock API with general error
        api = mock_api_builder.with_error(
            "getOrganizationClientsOverview", Exception("Connection timeout")
        ).build()
        client_overview_collector.api = api

        # Run collection - should handle error gracefully
        await client_overview_collector.collect(org_id, org_name)

        # Verify no metrics were set
        parent = client_overview_collector.parent
        assert len(parent._metrics) == 0

    async def test_collect_with_partial_usage_data(
        self, client_overview_collector, mock_api_builder
    ):
        """Test handling of response with partial usage data."""
        org_id = "555"
        org_name = "Partial Usage Org"

        # Response with incomplete usage data
        api_response = {
            "counts": {"total": 75},
            "usage": {
                "overall": {
                    "total": 100000
                    # Missing downstream and upstream
                }
            },
        }

        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", api_response
        ).build()
        client_overview_collector.api = api

        # Run collection
        await client_overview_collector.collect(org_id, org_name)

        parent = client_overview_collector.parent

        # Client count should be set
        client_key = ("_clients_total", (("org_id", org_id),))
        assert parent._metrics[client_key] == 75

        # Total usage should be set
        total_usage_key = ("_usage_total_kb", (("org_id", org_id),))
        assert parent._metrics[total_usage_key] == 100_000 * 1_048_576

        # Downstream and upstream should default to 0
        downstream_key = ("_usage_downstream_kb", (("org_id", org_id),))
        assert parent._metrics[downstream_key] == 0

        upstream_key = ("_usage_upstream_kb", (("org_id", org_id),))
        assert parent._metrics[upstream_key] == 0

    async def test_caching_across_multiple_organizations(
        self, client_overview_collector, mock_api_builder
    ):
        """Test that caching works correctly for multiple organizations."""
        org1_id, org1_name = "org1", "Org 1"
        org2_id, org2_name = "org2", "Org 2"

        # First collection for both orgs with different values
        response1 = {
            "counts": {"total": 100},
            "usage": {"overall": {"total": 1000, "downstream": 600, "upstream": 400}},
        }
        response2 = {
            "counts": {"total": 200},
            "usage": {"overall": {"total": 2000, "downstream": 1200, "upstream": 800}},
        }

        # Collect for org1
        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", response1
        ).build()
        client_overview_collector.api = api
        await client_overview_collector.collect(org1_id, org1_name)

        # Collect for org2
        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", response2
        ).build()
        client_overview_collector.api = api
        await client_overview_collector.collect(org2_id, org2_name)

        # Verify both orgs have cached values
        assert org1_id in client_overview_collector._last_non_zero_values
        assert org2_id in client_overview_collector._last_non_zero_values

        # Verify cached values are correct for each org
        cached1 = client_overview_collector._last_non_zero_values[org1_id]
        assert cached1["total_clients"] == 100
        assert cached1["total_bytes"] == 1000 * 1_048_576

        cached2 = client_overview_collector._last_non_zero_values[org2_id]
        assert cached2["total_clients"] == 200
        assert cached2["total_bytes"] == 2000 * 1_048_576

    async def test_fetch_client_overview_parameters(
        self, client_overview_collector, mock_api_builder
    ):
        """Test that _fetch_client_overview passes correct parameters."""
        org_id = "test-org-666"

        # Configure mock API
        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", {"counts": {"total": 10}}
        ).build()
        client_overview_collector.api = api

        # Call the method directly
        result = await client_overview_collector._fetch_client_overview(org_id)

        # Verify API was called with correct parameters
        assert api.organizations.getOrganizationClientsOverview.called
        call_args = api.organizations.getOrganizationClientsOverview.call_args
        assert call_args[0][0] == org_id
        assert call_args[1]["timespan"] == 3600
        assert result == {"counts": {"total": 10}}

    # --- F-095: validate_response_format wrapping ---

    async def test_fetch_client_overview_validates_exhausted_retry_error_shape(
        self, client_overview_collector, mock_api_builder
    ):
        """SDK exhausted-retry error dict ({"errors": [...]}) must raise, not be treated as data."""
        org_id = "test-org-777"

        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", {"errors": ["rate limit exceeded"]}
        ).build()
        client_overview_collector.api = api

        with pytest.raises(RetryableAPIError):
            await client_overview_collector._fetch_client_overview(org_id)

    async def test_collect_with_exhausted_retry_error_shape_does_not_write_zero_metrics(
        self, client_overview_collector, mock_api_builder
    ):
        """collect() must not silently interpret an errors-dict as an all-zero response."""
        org_id = "test-org-778"
        org_name = "Exhausted Retry Org"

        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", {"errors": ["rate limit exceeded"]}
        ).build()
        client_overview_collector.api = api

        # Should be handled gracefully by collect()'s error handling - no metrics written.
        await client_overview_collector.collect(org_id, org_name)

        parent = client_overview_collector.parent
        assert len(parent._metrics) == 0
        # And critically, the errors-dict must not have been mistaken for cached-worthy data.
        assert org_id not in client_overview_collector._last_non_zero_values

    # --- F-101: stale-zero guard must be bounded ---

    async def test_stale_zero_guard_stops_replaying_after_max_consecutive_zeros(
        self, client_overview_collector, mock_api_builder
    ):
        """After enough consecutive all-zero responses, the guard emits the real zero."""
        org_id = "stale-zero-org"
        org_name = "Stale Zero Org"

        # Prime the cache with a non-zero response.
        good_response = {
            "counts": {"total": 100},
            "usage": {"overall": {"total": 500000, "downstream": 300000, "upstream": 200000}},
        }
        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", good_response
        ).build()
        client_overview_collector.api = api
        await client_overview_collector.collect(org_id, org_name)

        parent = client_overview_collector.parent
        client_key = ("_clients_total", (("org_id", org_id),))
        assert parent._metrics[client_key] == 100

        # Now the org genuinely goes to zero forever - simulate many consecutive cycles.
        zero_response = {
            "counts": {"total": 0},
            "usage": {"overall": {"total": 0, "downstream": 0, "upstream": 0}},
        }
        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", zero_response
        ).build()
        client_overview_collector.api = api

        max_replays = client_overview_collector._MAX_CONSECUTIVE_ZERO_REPLAYS
        for _ in range(max_replays + 2):
            parent._metrics.clear()
            await client_overview_collector.collect(org_id, org_name)

        # After exceeding the replay budget, the real (truthful) zero must be emitted.
        assert parent._metrics[client_key] == 0

    async def test_stale_zero_guard_expires_cache_by_age(
        self, client_overview_collector, mock_api_builder
    ):
        """A cached snapshot older than the max age must not be replayed."""
        org_id = "aged-cache-org"
        org_name = "Aged Cache Org"

        # Prime the cache directly (avoids sleeping in the test) with a snapshot that is
        # older than the configured max age.
        client_overview_collector._last_non_zero_values[org_id] = {
            "total_clients": 100,
            "total_bytes": 500000,
            "downstream_bytes": 300000,
            "upstream_bytes": 200000,
        }
        import time

        max_age = client_overview_collector._MAX_CACHE_AGE_SECONDS
        client_overview_collector._last_non_zero_timestamp[org_id] = time.time() - (max_age + 1)

        zero_response = {
            "counts": {"total": 0},
            "usage": {"overall": {"total": 0, "downstream": 0, "upstream": 0}},
        }
        api = mock_api_builder.with_custom_response(
            "getOrganizationClientsOverview", zero_response
        ).build()
        client_overview_collector.api = api

        await client_overview_collector.collect(org_id, org_name)

        parent = client_overview_collector.parent
        client_key = ("_clients_total", (("org_id", org_id),))
        # Cache is stale by age - the real zero must be emitted, not the cached 100.
        assert parent._metrics[client_key] == 0
