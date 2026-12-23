"""Gate-semantics tests for #629 (mark ran only on >=1 successful sub-fetch).

Mark a scheduler group "ran" only when at least one sub-fetch of a multi-fetch
fan-out actually succeeded.

Covers ``MVCollector.collect``: the ``mv_analytics`` three-call fan-out and the
single-call ``mv_sense_config`` site. Both previously marked their group ran even
when every ``@with_error_handling(continue_on_error=True)`` sub-fetch was
swallowed to ``None``. The clients list is in ``test_clients_behaviour``.

Contract: partial success still marks (>=1 successful sub-fetch); a successful
empty response still marks; total failure (every sub-fetch failed) must NOT mark
so the gate stays open and the next cycle retries.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from prometheus_client import Gauge

from meraki_dashboard_exporter.collectors.devices.mv import MVCollector
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName
from tests.helpers.inventory import empty_inventory

# ======================================================================
# MV: mv_analytics + mv_sense_config fan-out mark semantics
# ======================================================================


class TestMVGateSemantics:
    """MVCollector marks its groups ran only on >=1 successful sub-fetch."""

    @pytest.fixture
    def mock_api(self) -> MagicMock:
        """Mock Meraki API client with a camera controller."""
        api = MagicMock()
        api.camera = MagicMock()
        return api

    @pytest.fixture
    def mock_parent(self, mock_api: MagicMock) -> MagicMock:
        """Mock parent DeviceCollector with scheduler-gate helpers stubbed."""
        parent = MagicMock()
        parent.api = mock_api
        parent.settings = MagicMock()
        parent.rate_limiter = None
        parent.inventory = empty_inventory()
        parent._group_interval = MagicMock(return_value=900.0)
        parent._group_ttl_seconds = MagicMock(return_value=1800.0)
        parent._should_run_group = MagicMock(return_value=True)
        parent._mark_group_ran = MagicMock()

        def create_gauge(name, description, labelnames):
            return Gauge(name.value, description, labelnames)

        parent._create_gauge = MagicMock(side_effect=create_gauge)
        parent._set_metric = MagicMock()
        return parent

    @pytest.fixture
    def mv_collector(self, mock_parent: MagicMock) -> MVCollector:
        """MV collector under test."""
        return MVCollector(mock_parent)

    @pytest.fixture
    def device(self) -> dict[str, Any]:
        """A standard MV camera device dict."""
        return {
            "serial": "Q2CC-1234-5678",
            "name": "Lobby Camera",
            "model": "MV12",
            "networkId": "N_111",
            "networkName": "HQ Network",
            "orgId": "org1",
            "orgName": "Test Org",
        }

    @staticmethod
    def _marked_groups(mock_parent: MagicMock) -> list[EndpointGroupName]:
        return [call.args[0] for call in mock_parent._mark_group_ran.call_args_list]

    # ---- mv_analytics --------------------------------------------------

    async def test_analytics_not_marked_when_all_subfetches_fail(
        self,
        mv_collector: MVCollector,
        mock_api: MagicMock,
        mock_parent: MagicMock,
        device: dict[str, Any],
    ) -> None:
        """Every analytics sub-fetch fails ⇒ mv_analytics gate stays open."""
        boom = MagicMock(side_effect=Exception("API connection failed"))
        mock_api.camera.getDeviceCameraSense = boom
        mock_api.camera.getDeviceCameraAnalyticsZones = boom
        mock_api.camera.getDeviceCameraAnalyticsRecent = boom
        mock_api.camera.getDeviceCameraQualityAndRetention = boom

        await mv_collector.collect(device)

        assert EndpointGroupName.MV_ANALYTICS not in self._marked_groups(mock_parent)

    async def test_analytics_marked_when_one_subfetch_succeeds(
        self,
        mv_collector: MVCollector,
        mock_api: MagicMock,
        mock_parent: MagicMock,
        device: dict[str, Any],
    ) -> None:
        """Only zones succeeds (recent + quality fail) ⇒ mv_analytics marked."""
        mock_api.camera.getDeviceCameraSense = MagicMock(side_effect=Exception("sense boom"))
        mock_api.camera.getDeviceCameraAnalyticsZones = MagicMock(
            return_value=[{"id": "0", "label": "Entrance", "type": ["person"]}]
        )
        mock_api.camera.getDeviceCameraAnalyticsRecent = MagicMock(
            side_effect=Exception("recent boom")
        )
        mock_api.camera.getDeviceCameraQualityAndRetention = MagicMock(
            side_effect=Exception("quality boom")
        )

        await mv_collector.collect(device)

        assert EndpointGroupName.MV_ANALYTICS in self._marked_groups(mock_parent)

    async def test_analytics_marked_on_successful_empty(
        self,
        mv_collector: MVCollector,
        mock_api: MagicMock,
        mock_parent: MagicMock,
        device: dict[str, Any],
    ) -> None:
        """A successful-but-empty analytics cycle still marks the group ran."""
        mock_api.camera.getDeviceCameraSense = MagicMock(
            return_value={"senseEnabled": False, "mqttBrokerId": None}
        )
        mock_api.camera.getDeviceCameraAnalyticsZones = MagicMock(return_value=[])
        mock_api.camera.getDeviceCameraAnalyticsRecent = MagicMock(return_value=[])
        mock_api.camera.getDeviceCameraQualityAndRetention = MagicMock(
            return_value={
                "motionBasedRetentionEnabled": False,
                "audioRecordingEnabled": False,
                "restrictedBandwidthModeEnabled": False,
                "quality": "Standard",
                "resolution": "1280x720",
                "profileId": "123",
            }
        )

        await mv_collector.collect(device)

        assert EndpointGroupName.MV_ANALYTICS in self._marked_groups(mock_parent)

    # ---- mv_sense_config (single fetch) --------------------------------

    async def test_sense_not_marked_when_fetch_fails(
        self,
        mv_collector: MVCollector,
        mock_api: MagicMock,
        mock_parent: MagicMock,
        device: dict[str, Any],
    ) -> None:
        """A failed sense fetch must not mark mv_sense_config ran."""
        mock_api.camera.getDeviceCameraSense = MagicMock(side_effect=Exception("sense boom"))
        # Analytics succeed so only the sense-mark decision is under test.
        mock_api.camera.getDeviceCameraAnalyticsZones = MagicMock(return_value=[])
        mock_api.camera.getDeviceCameraAnalyticsRecent = MagicMock(return_value=[])
        mock_api.camera.getDeviceCameraQualityAndRetention = MagicMock(
            return_value={"quality": "Standard"}
        )

        await mv_collector.collect(device)

        assert EndpointGroupName.MV_SENSE_CONFIG not in self._marked_groups(mock_parent)

    async def test_sense_marked_when_fetch_succeeds(
        self,
        mv_collector: MVCollector,
        mock_api: MagicMock,
        mock_parent: MagicMock,
        device: dict[str, Any],
    ) -> None:
        """A successful sense fetch marks mv_sense_config ran."""
        mock_api.camera.getDeviceCameraSense = MagicMock(
            return_value={"senseEnabled": True, "mqttBrokerId": "12345"}
        )
        mock_api.camera.getDeviceCameraAnalyticsZones = MagicMock(return_value=[])
        mock_api.camera.getDeviceCameraAnalyticsRecent = MagicMock(return_value=[])
        mock_api.camera.getDeviceCameraQualityAndRetention = MagicMock(
            return_value={"quality": "Standard"}
        )

        await mv_collector.collect(device)

        assert EndpointGroupName.MV_SENSE_CONFIG in self._marked_groups(mock_parent)
