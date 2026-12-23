"""Base test class for collector testing."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from prometheus_client import CollectorRegistry

from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.services.inventory import OrganizationInventory

from .metrics import MetricAssertions, MetricSnapshot
from .mock_api import MockAPIBuilder

if TYPE_CHECKING:
    from meraki_dashboard_exporter.core.collector import MetricCollector


class BaseCollectorTest:
    """Base class for collector tests with common fixtures and helpers.

    Subclasses should set:
    - collector_class: The collector class to test

    Examples
    --------
    class TestDeviceCollector(BaseCollectorTest):
        collector_class = DeviceCollector

        def test_collect_devices(self, collector, mock_api_builder):
            # Test implementation
            pass

    """

    collector_class: type[MetricCollector] | None = None

    @pytest.fixture(autouse=True)
    def setup_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Set up environment for tests."""
        monkeypatch.setenv("MERAKI_EXPORTER_MERAKI__API_KEY", "a" * 40)

    @pytest.fixture
    def settings(self) -> Settings:
        """Create test settings."""
        return Settings()

    @pytest.fixture
    def isolated_registry(self, monkeypatch: pytest.MonkeyPatch) -> CollectorRegistry:
        """Create an isolated Prometheus registry."""
        registry = CollectorRegistry()
        # Patch the global registry used by collectors
        monkeypatch.setattr("meraki_dashboard_exporter.core.collector.REGISTRY", registry)
        # Also reset the initialization flag and clear class-level metrics
        monkeypatch.setattr(
            "meraki_dashboard_exporter.core.collector.MetricCollector._metrics_initialized", False
        )
        monkeypatch.setattr(
            "meraki_dashboard_exporter.core.collector.MetricCollector._collector_duration", None
        )
        monkeypatch.setattr(
            "meraki_dashboard_exporter.core.collector.MetricCollector._collector_errors", None
        )
        monkeypatch.setattr(
            "meraki_dashboard_exporter.core.collector.MetricCollector._collector_last_success", None
        )
        monkeypatch.setattr(
            "meraki_dashboard_exporter.core.collector.MetricCollector._collector_api_calls", None
        )
        return registry

    @pytest.fixture
    def mock_api_builder(self) -> MockAPIBuilder:
        """Create a mock API builder."""
        return MockAPIBuilder()

    @pytest.fixture
    def mock_api(self, mock_api_builder: MockAPIBuilder) -> MagicMock:
        """Create a default mock API."""
        return mock_api_builder.build()

    @pytest.fixture
    def rate_limiter(self) -> MagicMock:
        """Provide the shared organization limiter required by the API facade."""
        limiter = MagicMock()
        limiter.acquire = AsyncMock()
        return limiter

    @pytest.fixture
    def collector(
        self,
        mock_api: MagicMock,
        settings: Settings,
        isolated_registry: CollectorRegistry,
        inventory: OrganizationInventory,
        rate_limiter: MagicMock,
    ) -> MetricCollector:
        """Create the collector instance."""
        if not self.collector_class:
            raise NotImplementedError("Set collector_class in your test class")

        return self.collector_class(
            api=mock_api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
        )

    @pytest.fixture
    def metrics(self, isolated_registry: CollectorRegistry) -> MetricAssertions:
        """Create metric assertion helper."""
        return MetricAssertions(isolated_registry)

    @pytest.fixture
    def metric_snapshot(self, isolated_registry: CollectorRegistry) -> MetricSnapshot:
        """Create a metric snapshot."""
        return MetricSnapshot(isolated_registry)

    @pytest.fixture
    def inventory(
        self, mock_api: MagicMock, settings: Settings, rate_limiter: MagicMock
    ) -> OrganizationInventory:
        """Provide an inventory service backed by the mock API."""
        return OrganizationInventory(mock_api, settings, rate_limiter=rate_limiter)

    # Helper methods

    def assert_collector_success(
        self, collector: MetricCollector, metrics: MetricAssertions
    ) -> None:
        """Assert collector ran successfully.

        Parameters
        ----------
        collector : MetricCollector
            The collector instance
        metrics : MetricAssertions
            Metric assertion helper

        """
        # Check collector metrics
        collector_name = collector.__class__.__name__

        # Should have recorded duration
        metrics.assert_histogram_count(
            "io_m7kni_exporter_collector_duration_seconds",
            1,
            io_m7kni_exporter_collector_name=collector_name,
            error_type="",
        )

        # Should have set last success timestamp
        last_success = metrics.get_metric_value(
            "io_m7kni_exporter_collector_last_success_timestamp_seconds",
            io_m7kni_exporter_collector_name=collector_name,
        )
        assert last_success is not None
        assert last_success > 0

    def assert_collector_error(
        self, collector: MetricCollector, metrics: MetricAssertions, error_type: str = "Exception"
    ) -> None:
        """Assert collector recorded an error.

        Parameters
        ----------
        collector : MetricCollector
            The collector instance
        metrics : MetricAssertions
            Metric assertion helper
        error_type : str
            Expected error type

        """
        collector_name = collector.__class__.__name__

        # NOTE: `assert_counter_incremented` appends the `_total` suffix itself
        # (Counters are registered under the bare name - prometheus_client
        # strips a trailing `_total` from the family name), so the name passed
        # here must NOT include it (matching `assert_api_call_tracked` above).
        metrics.assert_counter_incremented(
            "io_m7kni_exporter_collector_errors",
            io_m7kni_exporter_collector_name=collector_name,
            error_type=error_type,
        )

    def assert_api_call_tracked(
        self, collector: MetricCollector, metrics: MetricAssertions, endpoint: str, count: int = 1
    ) -> None:
        """Assert API calls were tracked.

        Parameters
        ----------
        collector : MetricCollector
            The collector instance
        metrics : MetricAssertions
            Metric assertion helper
        endpoint : str
            API endpoint name
        count : int
            Expected call count

        """
        collector_name = collector.__class__.__name__

        metrics.assert_counter_value(
            "meraki_exporter_collector_api_calls",
            count,
            io_m7kni_exporter_collector_name=collector_name,
            endpoint=endpoint,
        )

    async def run_collector(
        self, collector: MetricCollector, expect_success: bool = True
    ) -> Exception | None:
        """Run collector and optionally check for success.

        Parameters
        ----------
        collector : MetricCollector
            The collector to run
        expect_success : bool
            Whether to expect success

        Returns
        -------
        Exception | None
            Any exception that was raised

        """
        # Ensure helper services use the latest API instance (tests often swap mock APIs)
        if hasattr(collector, "inventory") and collector.inventory is not None:
            collector.inventory.api = collector.api
        if hasattr(collector, "api_helper") and hasattr(collector.api_helper, "api"):
            collector.api_helper.api = collector.api
        if hasattr(collector, "_sync_subcollector_api"):
            collector._sync_subcollector_api()

        try:
            await collector.collect()
            if not expect_success:
                pytest.fail("Expected collector to fail but it succeeded")
            return None
        except Exception as e:
            if expect_success:
                pytest.fail(f"Collector failed unexpectedly: {e}")
            return e

    def setup_standard_test_data(
        self,
        mock_api_builder: MockAPIBuilder,
        org_count: int = 1,
        network_count: int = 2,
        device_count: int = 4,
    ) -> dict[str, Any]:
        """Set up standard test data on the mock API.

        Parameters
        ----------
        mock_api_builder : MockAPIBuilder
            The API builder to configure
        org_count : int
            Number of organizations
        network_count : int
            Number of networks per org
        device_count : int
            Number of devices per network

        Returns
        -------
        dict[str, Any]
            The test data that was set up

        """
        from .factories import DeviceFactory, NetworkFactory, OrganizationFactory

        # Create organizations
        orgs = OrganizationFactory.create_many(org_count)
        mock_api_builder.with_organizations(orgs)

        # Create networks and devices
        all_networks = []
        all_devices = []

        for org in orgs:
            # Create networks for this org
            networks = NetworkFactory.create_many(network_count, org_id=org["id"])
            all_networks.extend(networks)
            mock_api_builder.with_networks(networks, org_id=org["id"])

            # Create devices for each network
            org_devices = []
            for network in networks:
                devices = DeviceFactory.create_mixed(device_count, network_id=network["id"])
                all_devices.extend(devices)
                org_devices.extend(devices)

            mock_api_builder.with_devices(org_devices, org_id=org["id"])

        return {
            "organizations": orgs,
            "networks": all_networks,
            "devices": all_devices,
        }

    def verify_no_metrics_set(self, metrics: MetricAssertions, metric_names: list[str]) -> None:
        """Verify that none of the given metrics were set.

        Parameters
        ----------
        metrics : MetricAssertions
            Metric assertion helper
        metric_names : list[str]
            List of metric names to check

        """
        for metric_name in metric_names:
            try:
                metric = metrics.get_metric(metric_name)
                # If metric exists, check it has no samples
                samples = [
                    s
                    for s in metric.samples
                    if s.name == metric_name
                    or (
                        s.name
                        in {
                            f"{metric_name}_{suffix}"
                            for suffix in ("total", "count", "sum", "bucket")
                        }
                        and s.value > 0
                    )
                ]
                if samples:
                    pytest.fail(
                        f"Metric {metric_name} was set but should not have been. "
                        f"Found {len(samples)} samples."
                    )
            except AssertionError:
                # Metric doesn't exist at all, which is fine
                pass


class AsyncCollectorTestMixin:
    """Mixin for async collector testing patterns.

    Provides additional async test helpers.
    """

    async def collect_with_timeout(self, collector: MetricCollector, timeout: float = 5.0) -> None:
        """Run collector with a timeout.

        Parameters
        ----------
        collector : MetricCollector
            The collector to run
        timeout : float
            Timeout in seconds

        """
        import asyncio

        try:
            await asyncio.wait_for(collector.collect(), timeout=timeout)
        except TimeoutError:
            pytest.fail(f"Collector timed out after {timeout}s")

    async def collect_multiple_times(
        self, collector: MetricCollector, count: int = 3, interval: float = 0.1
    ) -> None:
        """Run collector multiple times.

        Parameters
        ----------
        collector : MetricCollector
            The collector to run
        count : int
            Number of times to run
        interval : float
            Delay between runs

        """
        import asyncio

        for i in range(count):
            await collector.collect()
            if i < count - 1:
                await asyncio.sleep(interval)
