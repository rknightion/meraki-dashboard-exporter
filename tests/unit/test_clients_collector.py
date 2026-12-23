"""Tests for the ClientsCollector using test helpers."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from structlog.testing import capture_logs

import meraki_dashboard_exporter.collectors.clients as clients_module
from meraki_dashboard_exporter.collectors.clients import ClientsCollector
from meraki_dashboard_exporter.core.api_models import NetworkClient
from meraki_dashboard_exporter.core.org_health import OrgHealthTracker
from meraki_dashboard_exporter.services.inventory import OrganizationInventory
from tests.helpers.base import BaseCollectorTest
from tests.helpers.factories import ClientFactory, NetworkFactory, OrganizationFactory


class TestClientsCollectorOrgHealthGating(BaseCollectorTest):
    """F-169: ClientsCollector honours the shared OrgHealthTracker per-org gate."""

    collector_class = ClientsCollector

    def _build_collector(
        self, mock_api_builder, settings, isolated_registry, tracker, rate_limiter
    ):
        """Build a clients-enabled collector over a two-org mock API."""
        settings.clients.enabled = True
        org_backed = OrganizationFactory.create(org_id="BACKED", name="Backed Org")
        org_healthy = OrganizationFactory.create(org_id="HEALTHY", name="Healthy Org")
        net_b = NetworkFactory.create(org_id="BACKED")
        net_h = NetworkFactory.create(org_id="HEALTHY")
        api = (
            mock_api_builder
            .with_organizations([org_backed, org_healthy])
            .with_networks([net_b], org_id="BACKED")
            .with_networks([net_h], org_id="HEALTHY")
            .build()
        )
        inventory = OrganizationInventory(api, settings, rate_limiter=rate_limiter)
        collector = ClientsCollector(
            api=api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            org_health_tracker=tracker,
            rate_limiter=rate_limiter,
        )
        return collector

    async def test_backed_off_org_is_skipped(
        self, mock_api_builder, settings, isolated_registry, rate_limiter
    ):
        """A backed-off org is skipped in the per-org loop; a healthy org is processed."""
        tracker = OrgHealthTracker()
        for _ in range(tracker.max_consecutive_failures):
            tracker.record_failure("BACKED", "Backed Org")
        assert tracker.should_collect("BACKED") is False

        collector = self._build_collector(
            mock_api_builder, settings, isolated_registry, tracker, rate_limiter
        )
        processed: list[str] = []

        async def _spy(org_id: str, org_name: str, networks: list) -> None:
            processed.append(org_id)

        collector._process_network_batch = _spy  # type: ignore[method-assign]

        await collector._collect_impl()
        assert processed == ["HEALTHY"]

    async def test_none_tracker_collects_all(
        self, mock_api_builder, settings, isolated_registry, rate_limiter
    ):
        """With no tracker wired in, every org is processed (backward compatible)."""
        collector = self._build_collector(
            mock_api_builder, settings, isolated_registry, None, rate_limiter
        )
        assert collector.org_health_tracker is None
        processed: list[str] = []

        async def _spy(org_id: str, org_name: str, networks: list) -> None:
            processed.append(org_id)

        collector._process_network_batch = _spy  # type: ignore[method-assign]

        await collector._collect_impl()
        assert sorted(processed) == ["BACKED", "HEALTHY"]


class TestClientsCollector(BaseCollectorTest):
    """Test ClientsCollector functionality."""

    collector_class = ClientsCollector

    def _update_collector_api(self, collector: ClientsCollector, api: MagicMock) -> None:
        """Point the collector and its inventory at the mock API."""
        collector.api = api
        collector.inventory.api = api

    @pytest.fixture
    def settings_with_clients_enabled(self, settings):
        """Create settings with client collection enabled."""
        settings.clients.enabled = True
        return settings

    @pytest.fixture
    def collector(
        self, mock_api, settings_with_clients_enabled, isolated_registry, inventory, rate_limiter
    ):
        """Create the collector instance with clients enabled."""
        return self.collector_class(
            api=mock_api,
            settings=settings_with_clients_enabled,
            inventory=inventory,
            registry=isolated_registry,
            rate_limiter=rate_limiter,
        )

    async def test_collect_when_disabled(self, mock_api, settings, isolated_registry, inventory):
        """Test that collector skips collection when disabled."""
        settings.clients.enabled = False
        collector = self.collector_class(
            api=mock_api, settings=settings, inventory=inventory, registry=isolated_registry
        )

        await collector._collect_impl()

        # Should not make any API calls when disabled
        mock_api.organizations.getOrganizations.assert_not_called()

    async def test_empty_organization_scope_is_not_an_endpoint_failure(self, collector):
        """An admitted clients group with no organizations is explicitly inapplicable."""
        collector._should_run_group = MagicMock(return_value=True)  # type: ignore[method-assign]
        collector._mark_group_not_applicable = MagicMock()  # type: ignore[method-assign]
        collector.inventory.get_organizations = AsyncMock(return_value=[])

        await collector._collect_impl()

        collector._mark_group_not_applicable.assert_called_once_with(
            clients_module.EndpointGroupName.CLIENTS_LIST
        )

    def test_windowed_metric_help_states_window(self, collector, metrics):
        """MET-09: HELP text for windowed client metrics must state the data window.

        wireless_client_rssi/_snr are the latest sample from a 5-minute
        (timespan=300, resolution=300) getNetworkWirelessSignalQualityHistory
        query (see _collect_wireless_signal_quality); capabilities/per-ssid/
        per-vlan counts are aggregated from a 1-hour (timespan=3600)
        getNetworkClients query (see _collect_network_clients). These are
        gauges, not instantaneous readings, so the HELP text must say so.
        """
        rssi = metrics.get_metric("meraki_wireless_client_rssi")
        snr = metrics.get_metric("meraki_wireless_client_snr")
        assert "5-min" in rssi.documentation.lower() or "5 min" in rssi.documentation.lower()
        assert "5-min" in snr.documentation.lower() or "5 min" in snr.documentation.lower()

        capabilities = metrics.get_metric("meraki_wireless_client_capabilities_count")
        per_ssid = metrics.get_metric("meraki_clients_per_ssid_count")
        per_vlan = metrics.get_metric("meraki_clients_per_vlan_count")
        for doc in (
            capabilities.documentation.lower(),
            per_ssid.documentation.lower(),
            per_vlan.documentation.lower(),
        ):
            assert "last hour" in doc or "1-hour" in doc or "1 hour" in doc

    async def test_collect_with_no_clients(self, collector, mock_api_builder, metrics):
        """Test collection when no clients exist."""
        # Set up test data
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        # Configure mock API
        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", [])
            .build()
        )
        self._update_collector_api(collector, api)

        # Run collection
        await self.run_collector(collector)

        # Verify success
        self.assert_collector_success(collector, metrics)
        self.assert_api_call_tracked(collector, metrics, "getNetworkClients")

    async def test_collect_basic_client_metrics(self, collector, mock_api_builder, metrics):
        """Test collection of basic client metrics."""
        # Set up test data
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        clients = [
            ClientFactory.create(
                client_id="c1",
                mac="aa:bb:cc:dd:ee:01",
                ip="10.0.0.1",
                description="Client 1",
                status="Online",
                ssid="Corporate",
                vlan=100,
                usage={"sent": 1000, "recv": 2000, "total": 3000},
            ),
            ClientFactory.create(
                client_id="c2",
                mac="aa:bb:cc:dd:ee:02",
                ip="10.0.0.2",
                description="Client 2",
                status="Offline",
                ssid="Guest",
                vlan=200,
                usage={"sent": 500, "recv": 1500, "total": 2000},
            ),
        ]

        # Configure mock API
        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        self._update_collector_api(collector, api)

        # Mock DNS resolution
        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {
                "10.0.0.1": "client1.example.com",
                "10.0.0.2": "client2.example.com",
            }

            # Run collection
            await self.run_collector(collector)

        # Verify basic client metrics (numeric series are ID-only -- #533)
        metrics.assert_gauge_value("meraki_client_status", 1, client_id="c1")
        metrics.assert_gauge_value("meraki_client_status", 0, client_id="c2")

        # Verify usage metrics
        metrics.assert_gauge_value("meraki_client_usage_sent_bytes", 1000 * 1024, client_id="c1")
        metrics.assert_gauge_value("meraki_client_usage_recv_bytes", 2000 * 1024, client_id="c1")
        metrics.assert_gauge_value("meraki_client_usage_total_bytes", 3000 * 1024, client_id="c1")

    async def test_collect_aggregated_metrics(self, collector, mock_api_builder, metrics):
        """Test collection of aggregated metrics (capabilities, SSID, VLAN counts)."""
        # Set up test data
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        clients = [
            # Wireless clients with capabilities
            ClientFactory.create(
                client_id="c1",
                recentDeviceConnection="Wireless",
                wirelessCapabilities="802.11ac - 2.4 and 5 GHz",
                ssid="Corporate",
                vlan=100,
            ),
            ClientFactory.create(
                client_id="c2",
                recentDeviceConnection="Wireless",
                wirelessCapabilities="802.11ac - 2.4 and 5 GHz",
                ssid="Corporate",
                vlan=100,
            ),
            ClientFactory.create(
                client_id="c3",
                recentDeviceConnection="Wireless",
                wirelessCapabilities="802.11n - 2.4 GHz",
                ssid="Guest",
                vlan=200,
            ),
            # Wired client
            ClientFactory.create(
                client_id="c4",
                recentDeviceConnection="Wired",
                ssid=None,
                vlan=None,  # Will be "untagged"
            ),
        ]

        # Configure mock API
        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        self._update_collector_api(collector, api)

        # Mock DNS resolution
        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}

            # Run collection
            await self.run_collector(collector)

        # Verify wireless capabilities count
        metrics.assert_gauge_value(
            "meraki_wireless_client_capabilities_count",
            2,
            type="802_11ac_2_4_and_5_ghz",
            network_id="N_123",
        )
        metrics.assert_gauge_value(
            "meraki_wireless_client_capabilities_count",
            1,
            type="802_11n_2_4_ghz",
            network_id="N_123",
        )

        # Verify SSID counts
        metrics.assert_gauge_value(
            "meraki_clients_per_ssid_count", 2, ssid="Corporate", network_id="N_123"
        )
        metrics.assert_gauge_value(
            "meraki_clients_per_ssid_count", 1, ssid="Guest", network_id="N_123"
        )
        metrics.assert_gauge_value(
            "meraki_clients_per_ssid_count", 1, ssid="Wired", network_id="N_123"
        )

        # Verify VLAN counts
        metrics.assert_gauge_value(
            "meraki_clients_per_vlan_count", 2, vlan="100", network_id="N_123"
        )
        metrics.assert_gauge_value(
            "meraki_clients_per_vlan_count", 1, vlan="200", network_id="N_123"
        )
        metrics.assert_gauge_value(
            "meraki_clients_per_vlan_count", 1, vlan="untagged", network_id="N_123"
        )

    async def test_collect_application_usage(self, collector, mock_api_builder, metrics):
        """Test collection of application usage metrics."""
        # Set up test data
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        clients = [
            ClientFactory.create(client_id="c1", mac="aa:bb:cc:dd:ee:01"),
            ClientFactory.create(client_id="c2", mac="aa:bb:cc:dd:ee:02"),
        ]

        app_usage_data = [
            {
                "clientId": "c1",
                "clientIp": "10.0.0.1",
                "clientMac": "aa:bb:cc:dd:ee:01",
                "applicationUsage": [
                    {"application": "Google HTTPS", "received": 7197, "sent": 2704},
                    {"application": "Miscellaneous secure web", "received": 2554, "sent": 2480},
                    {"application": "Non-web TCP", "received": 161222, "sent": 929591},
                ],
            },
            {
                "clientId": "c2",
                "clientIp": "10.0.0.2",
                "clientMac": "aa:bb:cc:dd:ee:02",
                "applicationUsage": [
                    {"application": "UDP", "received": 0, "sent": 168068},
                    {"application": "Encrypted TCP (SSL)", "received": 3985, "sent": 95770},
                ],
            },
        ]

        # Configure mock API
        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .with_custom_response("getNetworkClientsApplicationUsage", app_usage_data)
            .build()
        )
        self._update_collector_api(collector, api)

        # Mock DNS resolution
        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}

            # Run collection
            await self.run_collector(collector)

        # Verify application usage metrics for client 1
        metrics.assert_gauge_value(
            "meraki_client_application_usage_sent_bytes",
            2704 * 1024,
            client_id="c1",
            type="google_https",
        )
        metrics.assert_gauge_value(
            "meraki_client_application_usage_recv_bytes",
            7197 * 1024,
            client_id="c1",
            type="google_https",
        )
        metrics.assert_gauge_value(
            "meraki_client_application_usage_total_bytes",
            (2704 + 7197) * 1024,
            client_id="c1",
            type="google_https",
        )

        # Verify sanitization of application names
        metrics.assert_gauge_value(
            "meraki_client_application_usage_sent_bytes",
            929591 * 1024,
            client_id="c1",
            type="non_web_tcp",
        )

        # Verify client 2 metrics
        metrics.assert_gauge_value(
            "meraki_client_application_usage_sent_bytes",
            168068 * 1024,
            client_id="c2",
            type="udp",
        )
        metrics.assert_gauge_value(
            "meraki_client_application_usage_sent_bytes",
            95770 * 1024,
            client_id="c2",
            type="encrypted_tcp_ssl",
        )

    async def test_collect_wireless_signal_quality(self, collector, mock_api_builder, metrics):
        """Test collection of wireless signal quality metrics."""
        # Signal quality collection is opt-in and default-off (#533).
        collector.settings.clients.signal_quality_enabled = True

        # Set up test data
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        clients = [
            ClientFactory.create(
                client_id="c1",
                mac="aa:bb:cc:dd:ee:01",
                recentDeviceConnection="Wireless",
                ssid="Corporate",
            ),
            ClientFactory.create(
                client_id="c2",
                mac="aa:bb:cc:dd:ee:02",
                recentDeviceConnection="Wireless",
                ssid="Guest",
            ),
            ClientFactory.create(
                client_id="c3",
                mac="aa:bb:cc:dd:ee:03",
                recentDeviceConnection="Wired",  # Should be skipped
            ),
        ]

        # Signal quality data
        signal_data_c1 = [
            {
                "startTs": "2025-07-21T17:25:00Z",
                "endTs": "2025-07-21T17:30:00Z",
                "snr": 50,
                "rssi": -47,
            }
        ]

        signal_data_c2 = [
            {
                "startTs": "2025-07-21T17:25:00Z",
                "endTs": "2025-07-21T17:30:00Z",
                "snr": 35,
                "rssi": -62,
            }
        ]

        # Configure mock API
        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )

        # Mock the wireless signal quality endpoint
        def signal_quality_handler(network_id, clientId=None, **kwargs):  # noqa: N803
            if clientId == "c1":
                return signal_data_c1
            elif clientId == "c2":
                return signal_data_c2
            return []

        api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            side_effect=signal_quality_handler
        )
        self._update_collector_api(collector, api)

        # Mock DNS resolution
        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}

            # Run collection
            await self.run_collector(collector)

        # Verify wireless signal quality metrics (numeric series are ID-only -- #533)
        metrics.assert_gauge_value("meraki_wireless_client_rssi", -47, client_id="c1")
        metrics.assert_gauge_value("meraki_wireless_client_snr", 50, client_id="c1")

        metrics.assert_gauge_value("meraki_wireless_client_rssi", -62, client_id="c2")
        metrics.assert_gauge_value("meraki_wireless_client_snr", 35, client_id="c2")

        # Verify API was called with correct parameters
        api.wireless.getNetworkWirelessSignalQualityHistory.assert_any_call(
            "N_123", clientId="c1", timespan=300, resolution=300
        )
        api.wireless.getNetworkWirelessSignalQualityHistory.assert_any_call(
            "N_123", clientId="c2", timespan=300, resolution=300
        )

        # Verify wired client was skipped (should have 2 calls, not 3)
        assert api.wireless.getNetworkWirelessSignalQualityHistory.call_count == 2

    async def test_signal_quality_failure_log_omits_client_identifiers(
        self, collector, monkeypatch
    ):
        """Client-specific failures retain only a safe operation and error type above DEBUG."""

        collector.settings.clients.signal_quality_enabled = True
        client = NetworkClient.model_validate(
            ClientFactory.create(
                client_id="private-client-id",
                ip="198.51.100.77",
                mac="aa:bb:cc:dd:ee:77",
                description="private client description",
                recentDeviceConnection="Wireless",
                ssid="private-ssid",
            )
        )

        class FailingFacade:
            async def call(self, *args, **kwargs):
                raise RuntimeError(
                    "private-client-id 198.51.100.77 aa:bb:cc:dd:ee:77 private client description "
                    "private-hostname private-ssid"
                )

        monkeypatch.setattr(clients_module, "facade_for", lambda _collector: FailingFacade())

        with capture_logs() as captured:
            await collector._collect_wireless_signal_quality(
                "org", "Organization", "network", "Network", [client]
            )

        failure_events = [
            event for event in captured if event["event"] == "Failed to fetch client signal quality"
        ]
        assert failure_events
        protected_values = {
            "private-client-id",
            "198.51.100.77",
            "aa:bb:cc:dd:ee:77",
            "private client description",
            "private-hostname",
            "private-ssid",
        }
        assert all(
            value not in str(event)
            for event in captured
            if event["log_level"] in {"info", "warning", "error"}
            for value in protected_values
        )

    async def test_application_name_sanitization(self, collector):
        """Test sanitization of various application names."""
        test_cases = [
            ("Google HTTPS", "google_https"),
            ("Non-web TCP", "non_web_tcp"),
            ("Encrypted TCP (SSL)", "encrypted_tcp_ssl"),
            ("Microsoft 365 - Teams", "microsoft_365_teams"),
            ("Some/Slash\\Name", "some_slash_name"),
            ("Name.With.Dots", "name_with_dots"),
            ("Name:With;Colons", "name_with_colons"),
            ('Name\'s "quoted"', "names_quoted"),
            ("Multiple   Spaces", "multiple_spaces"),
            ("--Leading-Dashes--", "leading_dashes"),
            ("", "unknown"),
            (None, "unknown"),
        ]

        for input_name, expected_output in test_cases:
            result = collector._sanitize_application_name(input_name)
            assert result == expected_output, f"Failed for input: {input_name}"

    async def test_capability_sanitization(self, collector):
        """Test sanitization of wireless capability strings."""
        test_cases = [
            ("802.11ac - 2.4 and 5 GHz", "802_11ac_2_4_and_5_ghz"),
            ("802.11n - 2.4 GHz", "802_11n_2_4_ghz"),
            ("802.11ax - 5 GHz", "802_11ax_5_ghz"),
            ("", "unknown"),
            (None, "unknown"),
        ]

        for input_cap, expected_output in test_cases:
            result = collector._sanitize_capability_for_metric(input_cap)
            assert result == expected_output, f"Failed for input: {input_cap}"

    async def test_error_handling_in_application_usage(self, collector, mock_api_builder, metrics):
        """Test error handling when application usage API fails."""
        # Set up test data
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network")
        clients = [ClientFactory.create(client_id="c1")]

        # Configure mock API
        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )

        # Make application usage API fail
        api.networks.getNetworkClientsApplicationUsage = MagicMock(
            side_effect=Exception("API Error")
        )
        self._update_collector_api(collector, api)

        # Mock DNS resolution
        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}

            # Run collection - should not raise exception
            await self.run_collector(collector)

        metrics.assert_counter_value(
            "io_m7kni_exporter_collector_errors",
            1,
            io_m7kni_exporter_collector_name="ClientsCollector",
            error_type="api_client_error",
        )

    async def test_error_handling_in_signal_quality(self, collector, mock_api_builder, metrics):
        """Test error handling when signal quality API fails."""
        # Signal quality collection is opt-in and default-off (#533).
        collector.settings.clients.signal_quality_enabled = True

        # Set up test data
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network")
        clients = [
            ClientFactory.create(
                client_id="c1", recentDeviceConnection="Wireless", ssid="Corporate"
            )
        ]

        # Configure mock API
        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .with_custom_response("getNetworkClientsApplicationUsage", [])
            .build()
        )

        # Make signal quality API fail
        api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            side_effect=Exception("API Error")
        )
        self._update_collector_api(collector, api)

        # Mock DNS resolution
        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}

            # Run collection - should not raise exception
            await self.run_collector(collector)

        metrics.assert_counter_value(
            "io_m7kni_exporter_collector_errors",
            1,
            io_m7kni_exporter_collector_name="ClientsCollector",
            error_type="api_client_error",
        )
        api.wireless.getNetworkWirelessSignalQualityHistory.assert_called_once()

    async def test_collect_network_with_fractional_usage_not_dropped(
        self, collector, mock_api_builder, metrics
    ):
        """F-112: a client with fractional (float) usage must not drop the network."""
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        clients = [
            ClientFactory.create(
                client_id="c1",
                mac="aa:bb:cc:dd:ee:01",
                ip="10.0.0.1",
                status="Online",
                ssid="Corporate",
                # Live API returns floats for KB usage.
                usage={"sent": 225.6, "recv": 852.5, "total": 1078.1},
            ),
        ]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        self._update_collector_api(collector, api)

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}
            await self.run_collector(collector)

        # Network was processed (not dropped by a ValidationError).
        metrics.assert_gauge_value("meraki_client_status", 1, client_id="c1")
        metrics.assert_gauge_value("meraki_client_usage_sent_bytes", 225.6 * 1024, client_id="c1")
        metrics.assert_gauge_value("meraki_client_usage_recv_bytes", 852.5 * 1024, client_id="c1")

    async def test_signal_quality_respects_max_clients_and_rate_limiter(
        self, collector, mock_api_builder, metrics
    ):
        """F-060: signal-quality fan-out is capped and acquires the rate limiter."""
        # Signal quality collection is opt-in and default-off (#533).
        collector.settings.clients.signal_quality_enabled = True

        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        clients = [
            ClientFactory.create(
                client_id=f"c{i}",
                mac=f"aa:bb:cc:dd:ee:{i:02d}",
                recentDeviceConnection="Wireless",
                ssid="Corporate",
            )
            for i in range(5)
        ]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=[{"rssi": -50, "snr": 40}]
        )
        self._update_collector_api(collector, api)

        # Cap to 2 wireless clients per network and attach a rate limiter.
        # acquire() returns the seconds waited (0.0 here), mirroring OrgRateLimiter.
        collector.settings.api.client_signal_quality_max_clients = 2
        collector.rate_limiter = AsyncMock()
        collector.rate_limiter.acquire = AsyncMock(return_value=0.0)

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}
            await self.run_collector(collector)

        # Only the capped number of clients were queried (not all 5).
        assert api.wireless.getNetworkWirelessSignalQualityHistory.call_count == 2
        # The shared rate limiter was engaged for the per-client fan-out.
        assert collector.rate_limiter.acquire.await_count >= 1
        collector.rate_limiter.acquire.assert_any_await(
            "123", "getNetworkWirelessSignalQualityHistory"
        )

    async def test_signal_quality_interval_gates_repeat_collection(
        self, collector, mock_api_builder, metrics
    ):
        """F-060: a second immediate collection is skipped by the interval gate."""
        # Signal quality collection is opt-in and default-off (#533).
        collector.settings.clients.signal_quality_enabled = True

        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        clients = [
            ClientFactory.create(
                client_id="c1",
                mac="aa:bb:cc:dd:ee:01",
                recentDeviceConnection="Wireless",
                ssid="Corporate",
            ),
        ]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=[{"rssi": -50, "snr": 40}]
        )
        self._update_collector_api(collector, api)

        # Default interval is 600s > 0, so the second run should be gated out.
        collector.settings.api.client_signal_quality_interval = 600

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}
            await self.run_collector(collector)
            first_calls = api.wireless.getNetworkWirelessSignalQualityHistory.call_count
            await self.run_collector(collector)
            second_calls = api.wireless.getNetworkWirelessSignalQualityHistory.call_count

        assert first_calls == 1
        # No additional signal-quality calls on the immediate second cycle.
        assert second_calls == first_calls

    async def test_per_network_fetch_log_is_debug(
        self, collector, mock_api_builder, metrics, force_debug_log_capture
    ):
        """F-171: per-network "Fetched client data" is debug; an INFO summary is emitted."""
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])
        clients = [ClientFactory.create(client_id="c1", mac="aa:bb:cc:dd:ee:01")]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        self._update_collector_api(collector, api)

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}
            with capture_logs() as caps:
                await self.run_collector(collector)

        fetched = [e for e in caps if e.get("event") == "Fetched client data"]
        assert fetched, "expected a 'Fetched client data' log event"
        assert all(e["log_level"] == "debug" for e in fetched), (
            f"'Fetched client data' must be debug-level, got: {fetched}"
        )

        # An aggregate INFO summary is emitted once for the collection.
        summaries = [
            e
            for e in caps
            if e.get("event") == "Completed client data collection" and e["log_level"] == "info"
        ]
        assert summaries, f"expected an INFO collection summary, captured: {caps}"

    async def test_large_client_batch_handling(self, collector, mock_api_builder, metrics):
        """Test handling of large numbers of clients for application usage."""
        # Set up test data
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        # Create 2500 clients to test batching (batch size is 100, per #525 -- capped
        # to avoid HTTP 414 URL-too-long risk from a 1000-client-ID query string)
        clients = [ClientFactory.create(client_id=f"c{i}") for i in range(2500)]

        # Create application usage data for all clients
        app_usage_data = []
        for i in range(2500):
            app_usage_data.append({
                "clientId": f"c{i}",
                "applicationUsage": [{"application": "Test App", "received": 100, "sent": 200}],
            })

        # Configure mock API
        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )

        # Track API calls
        call_count = 0

        def app_usage_handler(network_id, clients=None, **kwargs):
            nonlocal call_count
            call_count += 1
            client_ids = clients.split(",") if clients else []
            # Return data for requested clients
            return [d for d in app_usage_data if d["clientId"] in client_ids]

        api.networks.getNetworkClientsApplicationUsage = MagicMock(side_effect=app_usage_handler)
        self._update_collector_api(collector, api)

        # Mock DNS resolution
        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}

            # Run collection
            await self.run_collector(collector)

        # Verify batching worked correctly (2500 clients / 100 per batch = 25 calls)
        assert call_count == 25

        # Verify some metrics were set
        metrics.assert_gauge_value(
            "meraki_client_application_usage_sent_bytes",
            200 * 1024,
            client_id="c0",
            type="test_app",
        )
        metrics.assert_gauge_value(
            "meraki_client_application_usage_sent_bytes",
            200 * 1024,
            client_id="c2499",
            type="test_app",
        )

    async def test_application_usage_batches_over_100_clients(
        self, collector, mock_api_builder, metrics
    ):
        """#525: client-ID batches must be capped well below 1000 (414 risk).

        150 clients must be split into multiple `getNetworkClientsApplicationUsage`
        calls, each carrying no more than 100 client IDs.
        """
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        clients = [ClientFactory.create(client_id=f"c{i}") for i in range(150)]

        app_usage_data = [
            {
                "clientId": f"c{i}",
                "applicationUsage": [{"application": "Test App", "received": 10, "sent": 20}],
            }
            for i in range(150)
        ]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )

        call_batches: list[list[str]] = []

        def app_usage_handler(network_id, clients=None, **kwargs):
            batch_ids = clients.split(",") if clients else []
            call_batches.append(batch_ids)
            return [d for d in app_usage_data if d["clientId"] in batch_ids]

        api.networks.getNetworkClientsApplicationUsage = MagicMock(side_effect=app_usage_handler)
        self._update_collector_api(collector, api)

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}
            await self.run_collector(collector)

        # 150 clients must be split into more than one request.
        assert len(call_batches) > 1
        # Each individual batch must stay well below the old 1000-ID limit.
        for batch in call_batches:
            assert len(batch) <= 100
        # All client IDs must be covered exactly once across the batches.
        assert sorted(cid for batch in call_batches for cid in batch) == sorted(
            f"c{i}" for i in range(150)
        )

        metrics.assert_gauge_value(
            "meraki_client_application_usage_sent_bytes", 20 * 1024, client_id="c0", type="test_app"
        )
        metrics.assert_gauge_value(
            "meraki_client_application_usage_sent_bytes",
            20 * 1024,
            client_id="c149",
            type="test_app",
        )

    async def test_numeric_client_series_are_id_only(self, collector, mock_api_builder, metrics):
        """Acceptance regression (#533): every per-client numeric series is ID-only.

        Fails prior to the label-contract change because labels included
        mac/description/hostname/ssid.
        """
        collector.settings.clients.signal_quality_enabled = True

        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        clients = [
            ClientFactory.create(
                client_id="c1",
                mac="aa:bb:cc:dd:ee:01",
                ip="10.0.0.1",
                description="Client 1",
                status="Online",
                ssid="Corporate",
                recentDeviceConnection="Wireless",
                vlan=100,
                usage={"sent": 1000, "recv": 2000, "total": 3000},
            ),
            ClientFactory.create(
                client_id="c2",
                mac="aa:bb:cc:dd:ee:02",
                ip="10.0.0.2",
                description="Client 2",
                status="Offline",
                ssid="Guest",
                recentDeviceConnection="Wireless",
                vlan=200,
                usage={"sent": 500, "recv": 1500, "total": 2000},
            ),
        ]

        app_usage_data = [
            {
                "clientId": "c1",
                "applicationUsage": [{"application": "Google HTTPS", "received": 100, "sent": 200}],
            },
        ]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .with_custom_response("getNetworkClientsApplicationUsage", app_usage_data)
            .build()
        )
        api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=[{"rssi": -50, "snr": 40}]
        )
        self._update_collector_api(collector, api)

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {
                "10.0.0.1": "client1.example.com",
                "10.0.0.2": "client2.example.com",
            }
            await self.run_collector(collector)

        for metric_name in (
            "meraki_client_status",
            "meraki_client_usage_sent_bytes",
            "meraki_client_usage_recv_bytes",
            "meraki_client_usage_total_bytes",
        ):
            label_sets = metrics.get_all_label_sets(metric_name)
            assert label_sets, f"expected series for {metric_name}"
            assert all(set(ls.keys()) == {"org_id", "network_id", "client_id"} for ls in label_sets)

        app_usage_label_sets = metrics.get_all_label_sets(
            "meraki_client_application_usage_sent_bytes"
        )
        assert app_usage_label_sets
        assert all(
            set(ls.keys()) == {"org_id", "network_id", "client_id", "type"}
            for ls in app_usage_label_sets
        )

        for metric_name in ("meraki_wireless_client_rssi", "meraki_wireless_client_snr"):
            label_sets = metrics.get_all_label_sets(metric_name)
            assert label_sets, f"expected series for {metric_name}"
            assert all(set(ls.keys()) == {"org_id", "network_id", "client_id"} for ls in label_sets)

        # Happy path: nothing was dropped by the emission cap.
        metrics.assert_gauge_value("meraki_exporter_clients_over_cap", 0, network_id="N_123")

    async def test_client_info_join_metric_emitted(self, collector, mock_api_builder, metrics):
        """meraki_client_info carries mac/description/hostname/ssid, one series per client (#533)."""
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        clients = [
            ClientFactory.create(
                client_id="c1",
                mac="aa:bb:cc:dd:ee:01",
                ip="10.0.0.1",
                description="Client 1",
                status="Online",
                ssid="Corporate",
            ),
            ClientFactory.create(
                client_id="c2",
                mac="aa:bb:cc:dd:ee:02",
                ip="10.0.0.2",
                description="Client 2",
                status="Offline",
                ssid="Guest",
            ),
        ]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        self._update_collector_api(collector, api)

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {
                "10.0.0.1": "client1.example.com",
                "10.0.0.2": "client2.example.com",
            }
            await self.run_collector(collector)

        metrics.assert_gauge_value(
            "meraki_client_info",
            1,
            client_id="c1",
            mac="aa:bb:cc:dd:ee:01",
            network_id="N_123",
        )

        label_sets = metrics.get_all_label_sets("meraki_client_info")
        assert len(label_sets) == 2  # one series per client
        expected_keys = {
            "org_id",
            "network_id",
            "client_id",
            "mac",
            "description",
            "hostname",
            "ip",
            "ip6",
            "ssid",
        }
        assert all(set(ls.keys()) == expected_keys for ls in label_sets)

        c1_labels = next(ls for ls in label_sets if ls["client_id"] == "c1")
        # DNS-resolved "client1.example.com" sanitized (dots -> hyphens).
        assert c1_labels["hostname"] == "client1-example-com"
        # The IP is NOT sanitized -- dots survive (#764).
        assert c1_labels["ip"] == "10.0.0.1"
        # ip6 is opt-in and off by default, so the key is present but empty.
        assert not c1_labels["ip6"]

    async def test_client_info_ip_change_evicts_the_superseded_series(
        self, collector, mock_api_builder, metrics
    ):
        """#764: a client's old info series is removed the moment its IP changes.

        Left to the TTL sweep the client would have two live info series for up
        to a full TTL, and a `* on(client_id) group_left(...)` join against it
        fails the whole query with a many-to-one match error.
        """
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        def _client(ip: str) -> dict:
            return ClientFactory.create(
                client_id="c1",
                mac="aa:bb:cc:dd:ee:01",
                ip=ip,
                description="Client 1",
                status="Online",
                ssid="Corporate",
            )

        for ip in ("10.0.0.1", "10.0.0.9"):
            api = (
                mock_api_builder
                .with_organizations([org])
                .with_networks([network], org_id=org["id"])
                .with_custom_response("getNetworkClients", [_client(ip)])
                .build()
            )
            self._update_collector_api(collector, api)
            with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
                mock_resolve.return_value = {}
                await self.run_collector(collector)

        label_sets = metrics.get_all_label_sets("meraki_client_info")
        assert [ls["ip"] for ls in label_sets] == ["10.0.0.9"]

    async def test_client_info_ip_labels_honour_their_settings(
        self, collector, mock_api_builder, metrics
    ):
        """ip can be switched off and ip6 switched on; both keys always exist (#764)."""
        collector._ip_label_enabled = False
        collector._ip6_label_enabled = True

        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])
        clients = [
            ClientFactory.create(
                client_id="c1",
                mac="aa:bb:cc:dd:ee:01",
                ip="10.0.0.1",
                ip6="2001:db8::1",
            ),
            # An unparseable address must be dropped rather than mint a series.
            ClientFactory.create(
                client_id="c2",
                mac="aa:bb:cc:dd:ee:02",
                ip="10.0.0.2",
                ip6="not-an-address",
            ),
        ]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        self._update_collector_api(collector, api)

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}
            await self.run_collector(collector)

        label_sets = {
            ls["client_id"]: ls for ls in metrics.get_all_label_sets("meraki_client_info")
        }
        # ip disabled: key present, value empty. ip6 enabled and colons intact.
        assert not label_sets["c1"]["ip"]
        assert label_sets["c1"]["ip6"] == "2001:db8::1"
        assert not label_sets["c2"]["ip6"]

    def test_ip_label_value_rejects_wrong_family_and_link_local(self, collector):
        """#764: ip takes only IPv4, ip6 only a non-link-local IPv6."""
        assert collector._ip_label_value("192.0.2.10", version=4) == "192.0.2.10"
        assert collector._ip_label_value("2001:db8::1", version=6) == "2001:db8::1"
        # An IPv4 link-local is real evidence of a failed DHCP and is kept.
        assert collector._ip_label_value("169.254.1.1", version=4) == "169.254.1.1"
        # Wrong family either way.
        assert not collector._ip_label_value("2001:db8::1", version=4)
        assert not collector._ip_label_value("192.0.2.10", version=6)
        # The docs promise the link-local address is never exposed.
        assert not collector._ip_label_value("fe80::1", version=6)
        assert not collector._ip_label_value("not-an-address", version=4)
        assert not collector._ip_label_value(None, version=4)

    async def test_info_label_memo_drops_departed_clients(
        self, collector, mock_api_builder, metrics
    ):
        """#764: the eviction memo must not grow one entry per client ever seen."""
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])

        for client_id in ("c1", "c2"):
            api = (
                mock_api_builder
                .with_organizations([org])
                .with_networks([network], org_id=org["id"])
                .with_custom_response(
                    "getNetworkClients",
                    [ClientFactory.create(client_id=client_id, ip="10.0.0.1")],
                )
                .build()
            )
            self._update_collector_api(collector, api)
            with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
                mock_resolve.return_value = {}
                await self.run_collector(collector)

        # c1 departed on the second complete snapshot, so its memo entry is gone.
        assert set(collector._last_info_labels["N_123"]) == {"c2"}

    async def test_per_network_cap_drops_and_alarms(self, collector, mock_api_builder, metrics):
        """#533: the per-network cap truncates emitted clients and alarms via clients_over_cap."""
        collector.settings.clients.max_clients_per_network = 2

        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])
        clients = [
            ClientFactory.create(client_id=f"c{i}", mac=f"aa:bb:cc:dd:ee:{i:02d}") for i in range(3)
        ]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        self._update_collector_api(collector, api)

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}
            with capture_logs() as caps:
                await self.run_collector(collector)

        warnings = [e for e in caps if "Client cap exceeded" in e.get("event", "")]
        assert warnings, f"expected a 'Client cap exceeded' warning, captured: {caps}"

        label_sets = metrics.get_all_label_sets("meraki_client_status")
        client_ids = {ls["client_id"] for ls in label_sets}
        assert len(client_ids) == 2

        metrics.assert_gauge_value("meraki_exporter_clients_over_cap", 1, network_id="N_123")

    async def test_truncated_client_fetch_marks_store_snapshot_incomplete(
        self, collector, mock_api_builder, metrics
    ):
        """The store retains membership when the collector deliberately caps a fetch."""
        collector.settings.clients.max_clients_per_network = 1
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])
        clients = [
            ClientFactory.create(client_id="c1", mac="aa:bb:cc:dd:ee:01"),
            ClientFactory.create(client_id="c2", mac="aa:bb:cc:dd:ee:02"),
        ]
        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        self._update_collector_api(collector, api)

        with (
            patch.object(collector.dns_resolver, "resolve_multiple", return_value={}),
            patch.object(
                collector.client_store,
                "update_clients",
                wraps=collector.client_store.update_clients,
            ) as store_update,
        ):
            await self.run_collector(collector)

        assert store_update.call_args.kwargs["complete_snapshot"] is False

    async def test_signal_quality_default_off(self, collector, mock_api_builder, metrics):
        """#533: signal quality collection is disabled by default (opt-in)."""
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])
        clients = [
            ClientFactory.create(
                client_id="c1", recentDeviceConnection="Wireless", ssid="Corporate"
            )
        ]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )
        api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
            return_value=[{"rssi": -50, "snr": 40}]
        )
        self._update_collector_api(collector, api)

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}
            await self.run_collector(collector)

        api.wireless.getNetworkWirelessSignalQualityHistory.assert_not_called()
        metrics.assert_metric_not_set("meraki_wireless_client_rssi")

    async def test_client_metrics_are_expiration_tracked(
        self,
        mock_api_builder,
        settings,
        isolated_registry,
        rate_limiter,
        inventory,
    ):
        """Client metric families route through _set_metric for expiration tracking (#533)."""
        settings.clients.enabled = True

        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])
        clients = [
            ClientFactory.create(
                client_id="c1",
                mac="aa:bb:cc:dd:ee:01",
                ip="10.0.0.1",
                description="Client 1",
                status="Online",
                usage={"sent": 1000, "recv": 2000, "total": 3000},
            ),
        ]

        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", clients)
            .build()
        )

        expiration_manager = MagicMock()
        collector = ClientsCollector(
            api=api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            expiration_manager=expiration_manager,
            rate_limiter=rate_limiter,
        )

        with patch.object(collector.dns_resolver, "resolve_multiple") as mock_resolve:
            mock_resolve.return_value = {}
            await self.run_collector(collector)

        tracked_metric_names = {
            call.kwargs["metric_name"]
            for call in expiration_manager.track_metric_update.call_args_list
        }
        assert "meraki_client_status" in tracked_metric_names
        assert "meraki_client_info" in tracked_metric_names


class TestClientsCollectorMemoryAndDNSMetrics(BaseCollectorTest):
    """#543 store eviction wiring + #319 DNS resolver metrics."""

    collector_class = ClientsCollector

    @pytest.fixture
    def settings_with_clients_enabled(self, settings):
        """Enable client collection on the shared settings fixture."""
        settings.clients.enabled = True
        return settings

    @pytest.fixture
    def collector(
        self, mock_api, settings_with_clients_enabled, isolated_registry, inventory, rate_limiter
    ):
        """Build a clients-enabled collector on the isolated registry."""
        return self.collector_class(
            api=mock_api,
            settings=settings_with_clients_enabled,
            inventory=inventory,
            registry=isolated_registry,
            rate_limiter=rate_limiter,
        )

    def _update_collector_api(self, collector: ClientsCollector, api: MagicMock) -> None:
        """Point the collector and its inventory at the mock API."""
        collector.api = api
        collector.inventory.api = api

    async def test_collect_invokes_client_store_eviction(
        self, collector, mock_api_builder, metrics
    ):
        """#543: departed-network eviction (cleanup_stale_networks) runs each cycle."""
        org = OrganizationFactory.create(org_id="123", name="Test Org")
        network = NetworkFactory.create(network_id="N_123", name="Test Network", org_id=org["id"])
        api = (
            mock_api_builder
            .with_organizations([org])
            .with_networks([network], org_id=org["id"])
            .with_custom_response("getNetworkClients", [])
            .build()
        )
        self._update_collector_api(collector, api)

        with patch.object(
            collector.client_store,
            "cleanup_stale_networks",
            wraps=collector.client_store.cleanup_stale_networks,
        ) as spy:
            await self.run_collector(collector)

        spy.assert_called()

    def test_dns_stats_metrics_emitted(self, collector, metrics):
        """#319: DNS cache-hit ratio + cumulative resolution seconds are emitted."""
        resolver = collector.dns_resolver
        resolver._stats["total_lookups"] = 10
        resolver._stats["cache_hits"] = 4
        resolver._stats["successful_lookups"] = 5
        resolver._stats["failed_lookups"] = 1
        resolver._total_resolution_time = 2.5

        collector._update_cache_metrics()

        metrics.assert_gauge_value("meraki_exporter_client_dns_cache_hit_ratio", 0.4)
        metrics.assert_counter_value("meraki_exporter_client_dns_resolution_seconds", 2.5)
        metrics.assert_counter_value("meraki_exporter_client_dns_lookups", 10)
        metrics.assert_counter_value("meraki_exporter_client_dns_lookups_cached", 4)
