"""What the network health collector publishes for documented Meraki responses.

Expected values come from the Meraki API reference (the vendored OpenAPI document), the recorded
responses in tests/harness/corpus and evidence/, docs/metrics/metrics.md, docs/upgrading.md,
docs/scaling-guide.md and docs/data-freshness.md, never from the collector.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from structlog.testing import capture_logs

from meraki_dashboard_exporter.collectors.network_health import NetworkHealthCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import NothingCollectedError
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.org_health import OrgHealthTracker
from meraki_dashboard_exporter.core.scheduler import (
    EndpointGroupName,
    EndpointScheduler,
    OrgShape,
)
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

UTILISATION = "getOrganizationWirelessDevicesChannelUtilizationByDevice"
CONNECTIONS = "getNetworkWirelessConnectionStats"
DATA_RATES = "getNetworkWirelessDataRateHistory"
BLUETOOTH = "getNetworkBluetoothClients"
FAILED = "getNetworkWirelessFailedConnections"
NETWORK_UTILISATION = "getOrganizationWirelessDevicesChannelUtilizationByNetwork"
DEVICE_LATENCY = "getNetworkWirelessDevicesLatencyStats"
CLIENT_LATENCY = "getNetworkWirelessClientsLatencyStats"
AIR_MARSHAL = "getNetworkWirelessAirMarshal"
MESH = "getNetworkWirelessMeshStatuses"
PER_NETWORK = (
    CONNECTIONS,
    DATA_RATES,
    BLUETOOTH,
    FAILED,
    DEVICE_LATENCY,
    CLIENT_LATENCY,
    AIR_MARSHAL,
    MESH,
)
# The shape the SDK returns when it runs out of retries.
SDK_ERROR = {"errors": ["Internal error"]}
ERRORS = "io_m7kni_exporter_collector_errors_total"
BLUETOOTH_COUNT = "meraki_network_bluetooth_clients_count"
CONNECTION_COUNT = "meraki_network_wireless_connection_stats_count"
DOWNLOAD = "meraki_network_wireless_download_bytes_per_second"
UPLOAD = "meraki_network_wireless_upload_bytes_per_second"
SSID_FAILED = "meraki_mr_ssid_failed_connections_count"
AP_LATENCY = "meraki_mr_device_latency_seconds"
NETWORK_LATENCY = "meraki_mr_network_client_latency_seconds"
CLASSES = ("backgroundTraffic", "bestEffortTraffic", "videoTraffic", "voiceTraffic")
AP_1, AP_2, AP_3 = "Q2XX-0000-0001", "Q2XX-0000-0002", "Q2XX-0000-0003"


def network(identifier: str, *products: str) -> dict[str, Any]:
    """Build one network."""
    return {
        "id": identifier,
        "name": identifier,
        "productTypes": list(products or ["wireless"]),
        "tags": [],
    }


def device(serial: str, network_id: str) -> dict[str, Any]:
    """Build one access point."""
    return {
        "serial": serial,
        "networkId": network_id,
        "productType": "wireless",
        "model": "MR46",
        "name": serial,
        "tags": [],
    }


def band(number: str, wifi: float, non_wifi: float, total: float) -> dict[str, Any]:
    """Build one band of the channel utilisation answer."""
    return {
        "band": number,
        "wifi": {"percentage": wifi},
        "nonWifi": {"percentage": non_wifi},
        "total": {"percentage": total},
    }


def radios(serial: str, network_id: str, *bands: dict[str, Any]) -> dict[str, Any]:
    """Build one access point's channel utilisation row."""
    return {
        "serial": serial,
        "mac": "02:00:00:00:00:01",
        "network": {"id": network_id},
        "byBand": list(bands),
    }


def averages(network_id: str, *bands: dict[str, Any]) -> dict[str, Any]:
    """Build one network's channel utilisation row."""
    return {"network": {"id": network_id, "name": network_id}, "byBand": list(bands)}


def rate(end: str, download: int | None, upload: int | None) -> dict[str, Any]:
    """Build one data rate bucket ending at the given minute of the hour."""
    return {
        "startTs": f"2026-01-01T00:{int(end) - 5:02d}:00Z",
        "endTs": f"2026-01-01T00:{end}:00Z",
        "averageKbps": download,
        "downloadKbps": download,
        "uploadKbps": upload,
    }


def failure_event(number: int, step: str) -> dict[str, Any]:
    """Build one failed connection."""
    return {
        "ssidNumber": number,
        "vlan": 100,
        "clientMac": "02:00:00:00:00:02",
        "serial": AP_1,
        "failureStep": step,
        "type": "802.1X auth fail",
        "ts": "2026-01-01T00:00:00Z",
    }


def latency(**averages: float | None) -> dict[str, Any]:
    """Build latency statistics from a milliseconds average per traffic class."""
    return {name: {"avg": value} for name, value in averages.items()}


def foreign(*bssids: tuple[str, bool], **fields: Any) -> dict[str, Any]:
    """Build one Air Marshal SSID entry from its (bssid, contained) pairs."""
    return {
        "ssid": "other",
        "bssids": [
            {"bssid": name, "contained": contained, "detectedBy": []} for name, contained in bssids
        ],
        "channels": [1],
        "wiredMacs": [],
        "types": [],
        **fields,
    }


def mesh(serial: str, mbps: Any, metric: Any, usage: Any) -> dict[str, Any]:
    """Build one repeater's mesh status."""
    return {
        "serial": serial,
        "meshRoute": [serial, AP_1],
        "latestMeshPerformance": {"mbps": mbps, "metric": metric, "usagePercentage": usage},
    }


def by_label(published: PublishedMetrics, metric: str, label: str) -> dict[str, float]:
    """Map one label of every series to its value."""
    series = published.series(metric)
    found = {dict(key)[label]: value for key, value in series.items()}
    assert len(found) == len(series), f"{metric} has several series per {label}: {series}"
    return found


def only(network_id: str) -> frozenset[tuple[str, str]]:
    """Return the labels of a network-wide series."""
    return frozenset({("org_id", "1"), ("network_id", network_id)})


def add_second_organisation(dashboard: FakeDashboard) -> None:
    """Put a second organisation with one wireless network behind the same key."""
    dashboard.reply(
        "getOrganizations", [{"id": "1", "name": "Org 1"}, {"id": "2", "name": "Org 2"}]
    )
    dashboard.reply("getOrganizationNetworks", [network("N_9")], organizationId="2")


class Clock:
    """Moves both clocks forward without waiting."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the clocks."""
        self.ahead = 0.0
        wall, steady = time.time, time.monotonic
        monkeypatch.setattr(time, "time", lambda: wall() + self.ahead)
        monkeypatch.setattr(time, "monotonic", lambda: steady() + self.ahead)
        # The collector imports the function by name, so replace that binding too.
        monkeypatch.setattr(
            "meraki_dashboard_exporter.collectors.network_health.monotonic",
            lambda: steady() + self.ahead,
        )


class NetworkHealthBehaviour(CollectorBehaviourTest):
    """One organisation: two wireless networks with access points, and one switch network."""

    collector_class = NetworkHealthCollector

    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> Clock:
        """Provide a clock the test can move."""
        return Clock(monkeypatch)

    @pytest.fixture(autouse=True)
    def estate(self, setup_env: None, dashboard: FakeDashboard) -> None:
        """Answer the inventory calls, and every other call with nothing to report."""
        dashboard.reply("getOrganizations", [{"id": "1", "name": "Org 1"}])
        dashboard.reply("getOrganization", {"id": "1", "name": "Org 1"})
        dashboard.reply(
            "getOrganizationNetworks",
            [network("N_1"), network("N_2"), network("N_3", "switch")],
        )
        dashboard.reply(
            "getOrganizationDevices",
            [device(AP_1, "N_1"), device(AP_2, "N_1"), device(AP_3, "N_2")],
        )
        dashboard.reply(UTILISATION, [])
        dashboard.reply(CONNECTIONS, {"assoc": 0, "auth": 0, "dhcp": 0, "dns": 0, "success": 0})
        for operation in (DATA_RATES, BLUETOOTH, FAILED, DEVICE_LATENCY, CLIENT_LATENCY):
            dashboard.reply(operation, [])
        dashboard.reply(AIR_MARSHAL, [])
        dashboard.reply(MESH, [])
        dashboard.reply(NETWORK_UTILISATION, [])


class TestScope(NetworkHealthBehaviour):
    """Which networks are asked."""

    async def test_every_request_is_paced_as_its_organisation(
        self, collector, rate_limiter
    ) -> None:
        """The client-side budget is per organisation, not one shared bucket (F-170)."""
        await collector.collect()

        charged = {(call.args[1], call.args[0]) for call in rate_limiter.acquire.await_args_list}
        assert {org for operation, org in charged if operation in PER_NETWORK} == {"1"}
        assert {operation for operation, _ in charged} >= set(PER_NETWORK)

    async def test_only_wireless_networks_are_asked(self, collector, dashboard) -> None:
        """Every operation here is a wireless one, and N_3 has a switch only."""
        await collector.collect()

        for operation in PER_NETWORK:
            asked = sorted(item.path["networkId"] for item in dashboard.sent(operation))
            assert asked == ["N_1", "N_2"], operation

    async def test_a_quiet_estate_is_not_a_failure(self, collector, published) -> None:
        """Empty answers are answers."""
        await collector.collect()

        assert published.series(ERRORS) == {}
        assert published.value(BLUETOOTH_COUNT, network_id="N_1") == 0

    @pytest.mark.parametrize("name", ["EXCLUDE_IDS", "EXCLUDE_NAMES"])
    class TestFiltered:
        """A network left out by the operator's filter, docs/config.md."""

        @pytest.fixture
        def settings(self, monkeypatch: pytest.MonkeyPatch, name: str) -> Settings:
            """Exclude N_2."""
            monkeypatch.setenv(f"MERAKI_EXPORTER_NETWORK_FILTER__{name}", "N_2")
            return Settings()

        async def test_it_is_neither_asked_nor_published(
            self, collector, dashboard, published
        ) -> None:
            """The org-wide utilisation answer can still mention it."""
            dashboard.reply(
                UTILISATION,
                [
                    radios(AP_1, "N_1", band("5", 1, 2, 3)),
                    radios(AP_3, "N_2", band("5", 4, 5, 9)),
                ],
            )
            dashboard.reply(
                NETWORK_UTILISATION,
                [
                    averages("N_1", band("5", 1, 2, 3)),
                    averages("N_2", band("5", 4, 5, 9)),
                ],
            )
            dashboard.reply(BLUETOOTH, [{"id": "1"}])

            await collector.collect()

            for operation in PER_NETWORK:
                assert [item.path["networkId"] for item in dashboard.sent(operation)] == ["N_1"]
            for metric in (
                "meraki_ap_channel_utilization_5ghz_percent",
                "meraki_network_channel_utilization_5ghz_percent",
                BLUETOOTH_COUNT,
            ):
                assert {dict(key)["network_id"] for key in published.series(metric)} == {"N_1"}


class TestOrganisations(NetworkHealthBehaviour):
    """Several organisations, and the shared backoff for one that keeps failing."""

    @pytest.fixture
    def tracker(self) -> OrgHealthTracker:
        """Provide the tracker the manager shares between collectors."""
        return OrgHealthTracker(max_consecutive_failures=2)

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, tracker
    ) -> NetworkHealthCollector:
        """Build the collector with the tracker."""
        return NetworkHealthCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            org_health_tracker=tracker,
        )

    async def test_one_failing_organisation_does_not_stop_the_other(
        self, collector, dashboard, published
    ) -> None:
        """Org 1's network list fails and Org 2 is collected."""
        add_second_organisation(dashboard)
        dashboard.reply("getOrganizationNetworks", SDK_ERROR, organizationId="1")

        await collector.collect()

        assert published.series(BLUETOOTH_COUNT) == {
            frozenset({("org_id", "2"), ("network_id", "N_9")}): 0
        }

    async def test_an_organisation_that_keeps_failing_is_backed_off(
        self, collector, dashboard, tracker
    ) -> None:
        """#547: with only that organisation behind the key, the cycle then fails (#509)."""
        dashboard.reply("getOrganizationNetworks", SDK_ERROR)
        for _ in range(2):
            with pytest.raises(NothingCollectedError):
                await collector.collect()
        assert not tracker.should_collect("1")
        asked = len(dashboard.sent("getOrganizationNetworks"))

        with pytest.raises(NothingCollectedError):
            await collector.collect()

        assert len(dashboard.sent("getOrganizationNetworks")) == asked

    async def test_a_success_clears_earlier_failures(self, collector, dashboard, tracker) -> None:
        """#547: failures must be consecutive to count."""
        dashboard.reply("getOrganizationNetworks", SDK_ERROR)
        with pytest.raises(NothingCollectedError):
            await collector.collect()
        dashboard.reply("getOrganizationNetworks", [network("N_1")])
        await collector.collect()

        health = tracker.get_health("1")
        assert health is not None
        assert health.consecutive_failures == 0

    async def test_a_key_without_organisations_is_not_a_failure(
        self, collector, dashboard, published
    ) -> None:
        """An empty list is an answer. Current behaviour, unconfirmed."""
        dashboard.reply("getOrganizations", [])

        await collector.collect()

        assert dashboard.sent(CONNECTIONS) == []
        assert published.series(ERRORS) == {}


class TestChannelUtilisation(NetworkHealthBehaviour):
    """Per access point and per network, by band."""

    @pytest.mark.parametrize(
        ("number", "suffix"), [("2.4", "2_4ghz"), ("5", "5ghz"), ("6", "6ghz")]
    )
    async def test_each_band_has_its_own_metric(
        self, collector, dashboard, published, number, suffix
    ) -> None:
        """Total, Wi-Fi and non-Wi-Fi stay apart, with the inventory's model."""
        dashboard.reply(UTILISATION, [radios(AP_1, "N_1", band(number, 16.0, 4.0, 20.0))])
        dashboard.reply(NETWORK_UTILISATION, [averages("N_1", band(number, 8.0, 2.0, 10.0))])

        await collector.collect()

        labels = {
            ("org_id", "1"),
            ("network_id", "N_1"),
            ("serial", AP_1),
            ("model", "MR46"),
            ("device_type", "MR"),
        }
        assert published.series(f"meraki_ap_channel_utilization_{suffix}_percent") == {
            frozenset({*labels, ("utilization_type", kind)}): value
            for kind, value in (("total", 20.0), ("wifi", 16.0), ("non_wifi", 4.0))
        }
        network_labels = {("org_id", "1"), ("network_id", "N_1")}
        assert published.series(f"meraki_network_channel_utilization_{suffix}_percent") == {
            frozenset({*network_labels, ("utilization_type", kind)}): value
            for kind, value in (("total", 10.0), ("wifi", 8.0), ("non_wifi", 2.0))
        }
        for other in {"2_4ghz", "5ghz", "6ghz"} - {suffix}:
            assert published.series(f"meraki_ap_channel_utilization_{other}_percent") == {}
            assert published.series(f"meraki_network_channel_utilization_{other}_percent") == {}

    async def test_the_network_figure_is_the_one_meraki_averages(
        self, collector, dashboard, published
    ) -> None:
        """byNetwork gives the network-wide average; the access points are not averaged here."""
        dashboard.reply(UTILISATION, [radios(AP_1, "N_1", band("5", 10, 2, 12))])
        dashboard.reply(
            NETWORK_UTILISATION,
            [
                averages("N_1", band("5", 20, 3, 23), band("2.4", 50, 10, 60)),
                averages("N_2", band("5", 70, 6, 76)),
            ],
        )

        await collector.collect()

        metric = "meraki_network_channel_utilization_5ghz_percent"
        assert published.value(metric, network_id="N_1", utilization_type="total") == 23
        assert published.value(metric, network_id="N_2", utilization_type="total") == 76
        metric = "meraki_network_channel_utilization_2_4ghz_percent"
        assert published.value(metric, network_id="N_1", utilization_type="total") == 60

    async def test_the_last_ten_minutes_are_asked_for(self, collector, dashboard) -> None:
        """The published help says "10-min bucket"; the API would default to 7 days."""
        await collector.collect()

        for operation in (UTILISATION, NETWORK_UTILISATION):
            query = dashboard.sent(operation)[0].query
            assert (query["timespan"], query["interval"]) == ("600", "600")
            # The largest page the API allows, "3 - 1000".
            assert query["perPage"] == "1000"

    async def test_every_page_is_read(self, collector, dashboard, published) -> None:
        """Rows on the second page count too."""
        dashboard.reply(
            UTILISATION,
            pages=[
                [radios(AP_1, "N_1", band("5", 10, 0, 10))],
                [radios(AP_2, "N_1", band("5", 30, 0, 30))],
            ],
        )
        dashboard.reply(
            NETWORK_UTILISATION,
            pages=[
                [averages("N_1", band("5", 1, 0, 1))],
                [averages("N_2", band("5", 2, 0, 2))],
            ],
        )

        await collector.collect()

        metric = "meraki_ap_channel_utilization_5ghz_percent"
        assert published.value(metric, serial=AP_2, utilization_type="total") == 30
        metric = "meraki_network_channel_utilization_5ghz_percent"
        assert published.value(metric, network_id="N_2", utilization_type="total") == 2

    async def test_a_missing_figure_is_not_a_zero(self, collector, dashboard, published) -> None:
        """Current behaviour, unconfirmed: no source shows a null percentage."""
        partial = {"band": "5", "total": {"percentage": 40}, "wifi": {"percentage": None}}
        dashboard.reply(UTILISATION, [radios(AP_1, "N_1", partial)])
        dashboard.reply(NETWORK_UTILISATION, [averages("N_1", partial)])

        await collector.collect()

        for metric in (
            "meraki_ap_channel_utilization_5ghz_percent",
            "meraki_network_channel_utilization_5ghz_percent",
        ):
            assert published.value(metric, utilization_type="total") == 40
            assert published.value(metric, utilization_type="wifi") is None
            assert published.value(metric, utilization_type="non_wifi") is None


class TestConnectionStats(NetworkHealthBehaviour):
    """Connection outcomes over the last 30 minutes."""

    async def test_each_documented_count_is_published(
        self, collector, dashboard, published
    ) -> None:
        """One series per stat type, and another network keeps its own."""
        counts = {"assoc": 1, "auth": 5, "dhcp": 2, "dns": 3, "success": 51}
        dashboard.reply(CONNECTIONS, counts, networkId="N_1")

        await collector.collect()

        for name, value in counts.items():
            assert published.value(CONNECTION_COUNT, network_id="N_1", stat_type=name) == value
            assert published.value(CONNECTION_COUNT, network_id="N_2", stat_type=name) == 0
        assert len(published.series(CONNECTION_COUNT)) == 10
        assert {item.query["timespan"] for item in dashboard.sent(CONNECTIONS)} == {"1800"}


class TestDataRates(NetworkHealthBehaviour):
    """Wireless bandwidth of the latest five minutes."""

    async def test_kilobytes_per_second_become_bytes_per_second(
        self, collector, dashboard, published
    ) -> None:
        """The API gives kilobytes per second, and rates stay decimal (docs/upgrading.md)."""
        dashboard.reply(DATA_RATES, [rate("05", 144, 158)], networkId="N_1")

        await collector.collect()

        assert published.series(DOWNLOAD) == {only("N_1"): 144_000}
        assert published.series(UPLOAD) == {only("N_1"): 158_000}
        query = dashboard.sent(DATA_RATES)[0].query
        assert (query["timespan"], query["resolution"]) == ("300", "300")

    @pytest.mark.parametrize("order", [1, -1])
    async def test_the_latest_bucket_is_published(
        self, collector, dashboard, published, order
    ) -> None:
        """Whatever order the buckets arrive in."""
        dashboard.reply(DATA_RATES, [rate("05", 1, 2), rate("10", 3, 4)][::order])

        await collector.collect()

        assert published.value(DOWNLOAD, network_id="N_1") == 3000
        assert published.value(UPLOAD, network_id="N_1") == 4000

    async def test_a_quiet_bucket_of_nulls_reads_zero(
        self, collector, dashboard, published
    ) -> None:
        """The recorded response has a bucket of nulls. It reads 0 by decision, issue #632."""
        dashboard.reply(DATA_RATES, [rate("05", None, None)])

        await collector.collect()

        assert published.value(DOWNLOAD, network_id="N_1") == 0
        assert published.value(UPLOAD, network_id="N_1") == 0
        assert published.series(ERRORS) == {}


class TestBluetooth(NetworkHealthBehaviour):
    """Clients seen in the last five minutes."""

    async def test_clients_are_counted_over_every_page(
        self, collector, dashboard, published
    ) -> None:
        """Three clients on two pages."""
        dashboard.reply(
            BLUETOOTH, pages=[[{"id": "1"}, {"id": "2"}], [{"id": "3"}]], networkId="N_1"
        )

        await collector.collect()

        assert published.series(BLUETOOTH_COUNT) == {only("N_1"): 3, only("N_2"): 0}
        query = dashboard.sent(BLUETOOTH)[0].query
        assert (query["timespan"], query["perPage"]) == ("300", "1000")


class TestFailedConnections(NetworkHealthBehaviour):
    """Failed connections of the last hour by SSID and step."""

    async def test_failures_are_counted_by_ssid_and_step(
        self, collector, dashboard, published
    ) -> None:
        """Current behaviour, unconfirmed: the ssid label is the SSID number, not its name."""
        dashboard.reply(
            FAILED,
            [
                failure_event(0, "auth"),
                failure_event(0, "auth"),
                failure_event(0, "dns"),
                failure_event(1, "auth"),
                failure_event(1, "assoc"),
                failure_event(1, "dhcp"),
            ],
            networkId="N_1",
        )

        await collector.collect()

        assert {
            (dict(key)["network_id"], dict(key)["ssid"], dict(key)["failure_step"]): value
            for key, value in published.series(SSID_FAILED).items()
        } == {
            ("N_1", "0", "auth"): 2,
            ("N_1", "0", "dns"): 1,
            ("N_1", "1", "auth"): 1,
            ("N_1", "1", "assoc"): 1,
            ("N_1", "1", "dhcp"): 1,
        }
        assert {item.query["timespan"] for item in dashboard.sent(FAILED)} == {"3600"}

    async def test_only_the_combinations_that_stopped_read_zero(
        self, collector, dashboard, published, clock
    ) -> None:
        """A failed fetch in between does not lose track of what was counted (#992)."""
        dashboard.reply(FAILED, [failure_event(0, "auth"), failure_event(1, "dhcp")])
        await collector.collect()
        dashboard.reply(FAILED, SDK_ERROR)
        clock.ahead = 4000
        await collector.collect()
        dashboard.reply(FAILED, [failure_event(0, "auth")])
        clock.ahead = 8000

        await collector.collect()

        labels = {"network_id": "N_1"}
        assert published.value(SSID_FAILED, ssid="0", failure_step="auth", **labels) == 1
        assert published.value(SSID_FAILED, ssid="1", failure_step="dhcp", **labels) == 0

    async def test_an_event_without_ssid_or_step_is_still_counted(
        self, collector, dashboard, published
    ) -> None:
        """Current behaviour, unconfirmed: it is counted under "unknown"."""
        dashboard.reply(FAILED, [{"ts": "2026-01-01T00:00:00Z"}] * 2, networkId="N_1")

        await collector.collect()

        assert published.value(SSID_FAILED, ssid="unknown", failure_step="unknown") == 2

    async def test_failures_that_stopped_are_no_longer_counted(
        self, collector, dashboard, published, clock
    ) -> None:
        """The help says "over the last hour": a quiet hour must clear the old count."""
        dashboard.reply(FAILED, [failure_event(0, "auth")], networkId="N_1")
        await collector.collect()
        dashboard.reply(FAILED, [], networkId="N_1")
        clock.ahead = 4000

        await collector.collect()

        assert sum(published.series(SSID_FAILED).values()) == 0


class TestLatency(NetworkHealthBehaviour):
    """Wireless latency per access point and across clients."""

    async def test_access_point_latency_is_in_seconds_per_traffic_class(
        self, collector, dashboard, published
    ) -> None:
        """The API gives milliseconds."""
        stats = latency(
            backgroundTraffic=10, bestEffortTraffic=20, videoTraffic=30, voiceTraffic=40
        )
        dashboard.reply(DEVICE_LATENCY, [{"serial": AP_1, "latencyStats": stats}], networkId="N_1")

        await collector.collect()

        values = by_label(published, AP_LATENCY, "traffic_class")
        assert sorted(values.values()) == [0.01, 0.02, 0.03, 0.04]
        assert published.value(AP_LATENCY, serial=AP_1, traffic_class="voice") == 0.04
        assert published.value(AP_LATENCY, serial=AP_1, traffic_class="video") == 0.03
        assert {item.query["timespan"] for item in dashboard.sent(DEVICE_LATENCY)} == {"3600"}

    async def test_client_latency_is_averaged_over_the_network(
        self, collector, dashboard, published
    ) -> None:
        """Two clients, one without a voice average."""
        dashboard.reply(
            CLIENT_LATENCY,
            [
                {
                    "mac": "02:00:00:00:00:01",
                    "latencyStats": latency(videoTraffic=10, voiceTraffic=8),
                },
                {
                    "mac": "02:00:00:00:00:02",
                    "latencyStats": latency(videoTraffic=30, voiceTraffic=None),
                },
            ],
            networkId="N_1",
        )

        await collector.collect()

        assert published.value(NETWORK_LATENCY, network_id="N_1", traffic_class="video") == 0.02
        assert published.value(NETWORK_LATENCY, network_id="N_1", traffic_class="voice") == 0.008
        assert len(published.series(NETWORK_LATENCY)) == 2
        assert {item.query["timespan"] for item in dashboard.sent(CLIENT_LATENCY)} == {"3600"}

    async def test_missing_figures_publish_nothing(self, collector, dashboard, published) -> None:
        """Current behaviour, unconfirmed: no recorded response shows a gap."""
        dashboard.reply(
            DEVICE_LATENCY,
            [
                {"serial": AP_1, "latencyStats": {"videoTraffic": {}}},
                {"serial": AP_2},
                {"serial": AP_3, "latencyStats": latency(voiceTraffic=None)},
            ],
        )
        dashboard.reply(CLIENT_LATENCY, [{"mac": "02:00:00:00:00:01"}])

        await collector.collect()

        assert published.series(AP_LATENCY) == {}
        assert published.series(NETWORK_LATENCY) == {}
        assert published.series(ERRORS) == {}


class TestAirMarshal(NetworkHealthBehaviour):
    """Foreign SSIDs seen in the last hour."""

    async def test_an_entry_without_bssids_is_still_an_entry(
        self, collector, dashboard, published
    ) -> None:
        """Current behaviour, unconfirmed: no recorded entry lacks them."""
        dashboard.reply(AIR_MARSHAL, [{"ssid": "bare"}], networkId="N_1")

        await collector.collect()

        labels = {"network_id": "N_1"}
        assert published.value("meraki_mr_air_marshal_ssids_count", **labels) == 1
        assert published.value("meraki_mr_air_marshal_bssids_count", **labels) == 0
        assert published.value("meraki_mr_air_marshal_wired_detected_count", **labels) == 0

    async def test_entries_and_bssids_are_counted(self, collector, dashboard, published) -> None:
        """Three entries with five BSSIDs, two contained and one entry also on the wire."""
        dashboard.reply(
            AIR_MARSHAL,
            [
                foreign(("a", True), ("b", False), types=["rogue"]),
                foreign(("c", True), types=["spoof"], wiredMacs=["02:00:00:00:00:09"]),
                foreign(("d", False), ("e", False)),
            ],
            networkId="N_1",
        )

        await collector.collect()

        expected = {
            "meraki_mr_air_marshal_ssids_count": 3,
            "meraki_mr_air_marshal_bssids_count": 5,
            "meraki_mr_air_marshal_contained_bssids_count": 2,
            "meraki_mr_air_marshal_wired_detected_count": 1,
        }
        for metric, value in expected.items():
            assert published.series(metric) == {only("N_1"): value, only("N_2"): 0}, metric
        assert {item.query["timespan"] for item in dashboard.sent(AIR_MARSHAL)} == {"3600"}

    async def test_bssids_are_counted_under_each_threat_type_of_their_entry(
        self, collector, dashboard, published
    ) -> None:
        """The API gives a list, types, with the values rogue and spoof. It is empty for neither."""
        dashboard.reply(
            AIR_MARSHAL,
            [
                foreign(("a", True), ("b", False), types=["rogue"]),
                foreign(("c", True), types=["rogue", "spoof"]),
                foreign(("d", False), ("e", False)),
            ],
            networkId="N_1",
        )

        await collector.collect()

        assert {
            threat: published.value(
                "meraki_mr_air_marshal_bssids_by_threat_type_count",
                network_id="N_1",
                threat_type=threat,
            )
            for threat in ("rogue", "spoof", "other")
        } == {"rogue": 3, "spoof": 1, "other": 0}

    async def test_an_unknown_threat_type_is_counted_as_other(
        self, collector, dashboard, published
    ) -> None:
        """docs/metrics/metrics.md names rogue, spoof and other."""
        dashboard.reply(AIR_MARSHAL, [foreign(("a", False), types=["brand_new"])], networkId="N_1")

        await collector.collect()

        assert (
            published.value(
                "meraki_mr_air_marshal_bssids_by_threat_type_count",
                network_id="N_1",
                threat_type="other",
            )
            == 1
        )

    async def test_a_threat_that_left_is_no_longer_counted(
        self, collector, dashboard, published, clock
    ) -> None:
        """The help says "last hour": a rogue that has gone must not stay counted."""
        dashboard.reply(AIR_MARSHAL, [foreign(("a", True), types=["rogue"])])
        await collector.collect()
        dashboard.reply(AIR_MARSHAL, [])
        clock.ahead = 4000

        await collector.collect()

        for name in ("ssids", "bssids", "contained_bssids", "bssids_by_threat_type"):
            assert sum(published.series(f"meraki_mr_air_marshal_{name}_count").values()) == 0, name


class TestMesh(NetworkHealthBehaviour):
    """Wireless mesh repeaters."""

    async def test_each_figure_is_published_on_its_own(
        self, collector, dashboard, published
    ) -> None:
        """A bare number is a percentage too, and a row without a serial is skipped.

        Current behaviour, unconfirmed: the API example gives a string with a percent sign.
        """
        dashboard.reply(
            MESH,
            [
                {"latestMeshPerformance": {"mbps": 10}},
                mesh(AP_1, None, 99, 75),
                mesh(AP_2, 8, None, "n/a"),
            ],
            networkId="N_1",
        )

        await collector.collect()

        assert by_label(published, "meraki_mr_mesh_route_metric", "serial") == {AP_1: 99}
        assert by_label(published, "meraki_mr_mesh_usage_percent", "serial") == {AP_1: 75}
        assert by_label(published, "meraki_mr_mesh_throughput_bytes_per_second", "serial") == {
            AP_2: 1_000_000
        }

    async def test_a_400_is_asked_again(self, collector, dashboard, published, clock) -> None:
        """Only a 404 means "no repeaters here" (#1282), even if a 400 mentions 404.

        Current behaviour, unconfirmed: a 400 is not counted as an error.
        """
        dashboard.reply(MESH, {"errors": ["code 404 is not a parameter"]}, status=400)
        await collector.collect()
        clock.ahead = 4000

        await collector.collect()

        assert len(dashboard.sent(MESH)) == 4
        assert published.series(ERRORS) == {}

    async def test_a_repeater_is_published_in_base_units(
        self, collector, dashboard, published
    ) -> None:
        """Megabits become bytes, and the percentage string becomes a number."""
        dashboard.reply(MESH, [mesh(AP_2, 40, 12345, "87%")], networkId="N_1")

        await collector.collect()

        labels = frozenset({("org_id", "1"), ("network_id", "N_1"), ("serial", AP_2)})
        assert published.series("meraki_mr_mesh_throughput_bytes_per_second") == {labels: 5_000_000}
        assert published.series("meraki_mr_mesh_route_metric") == {labels: 12345}
        assert published.series("meraki_mr_mesh_usage_percent") == {labels: 87}

    async def test_missing_performance_publishes_nothing(
        self, collector, dashboard, published
    ) -> None:
        """Current behaviour, unconfirmed: no live repeater has been recorded."""
        dashboard.reply(MESH, [{"serial": AP_2}, mesh(AP_1, None, None, None)])

        await collector.collect()

        for name in ("throughput_bytes_per_second", "route_metric", "usage_percent"):
            assert published.series(f"meraki_mr_mesh_{name}") == {}, name
        assert published.series(ERRORS) == {}

    async def test_every_page_is_read(self, collector, dashboard, published) -> None:
        """A repeater on the second page is published."""
        dashboard.reply(
            MESH, pages=[[mesh(AP_1, 8, 1, "1%")], [mesh(AP_2, 16, 2, "2%")]], networkId="N_1"
        )

        await collector.collect()

        assert published.value("meraki_mr_mesh_route_metric", serial=AP_2) == 2
        assert dashboard.sent(MESH)[0].query["perPage"] == "500"


class TestFailures(NetworkHealthBehaviour):
    """An answer without data is never read as zero."""

    METRICS = {
        CONNECTIONS: (CONNECTION_COUNT,),
        DATA_RATES: (DOWNLOAD, UPLOAD),
        BLUETOOTH: (BLUETOOTH_COUNT,),
        FAILED: (SSID_FAILED,),
        DEVICE_LATENCY: (AP_LATENCY,),
        CLIENT_LATENCY: (NETWORK_LATENCY,),
        AIR_MARSHAL: ("meraki_mr_air_marshal_ssids_count",),
        MESH: ("meraki_mr_mesh_route_metric",),
        UTILISATION: (
            "meraki_ap_channel_utilization_5ghz_percent",
            "meraki_network_channel_utilization_5ghz_percent",
        ),
    }
    # The network-wide figures come from their own operation and are published with the others.
    METRICS[NETWORK_UTILISATION] = METRICS[UTILISATION]

    def answer_with_data(self, dashboard: FakeDashboard) -> None:
        """Give every operation something to publish."""
        stats = latency(voiceTraffic=40)
        dashboard.reply(UTILISATION, [radios(AP_1, "N_1", band("5", 1, 2, 3))])
        dashboard.reply(NETWORK_UTILISATION, [averages("N_1", band("5", 1, 2, 3))])
        dashboard.reply(CONNECTIONS, {"assoc": 1, "auth": 1, "dhcp": 1, "dns": 1, "success": 1})
        dashboard.reply(DATA_RATES, [rate("05", 1, 2)])
        dashboard.reply(BLUETOOTH, [{"id": "1"}])
        dashboard.reply(FAILED, [failure_event(0, "auth")])
        dashboard.reply(DEVICE_LATENCY, [{"serial": AP_1, "latencyStats": stats}])
        dashboard.reply(CLIENT_LATENCY, [{"mac": "02:00:00:00:00:01", "latencyStats": stats}])
        dashboard.reply(AIR_MARSHAL, [foreign(("a", True))])
        dashboard.reply(MESH, [mesh(AP_2, 8, 7, "9%")])

    @pytest.mark.parametrize("status", [200, 403], ids=["error shape", "forbidden"])
    @pytest.mark.parametrize("operation", list(METRICS))
    async def test_a_failed_fetch_is_counted_and_changes_nothing(
        self, collector, dashboard, published, clock, operation, status
    ) -> None:
        """Earlier values stay, and the failure reaches the error counter (#509)."""
        self.answer_with_data(dashboard)
        await collector.collect()
        before = {name: published.series(name) for name in self.METRICS[operation]}
        assert all(before.values()), before
        assert published.series(ERRORS) == {}
        dashboard.reply(operation, SDK_ERROR, status=status)
        clock.ahead = 4000

        await collector.collect()

        assert len(dashboard.sent(operation)) > 1
        assert {name: published.series(name) for name in self.METRICS[operation]} == before
        assert sum(published.series(ERRORS).values()) >= 1

    @pytest.mark.parametrize("operation", list(METRICS))
    async def test_a_first_failure_publishes_nothing_and_spares_the_rest(
        self, collector, dashboard, published, operation
    ) -> None:
        """Not even a zero, and every other operation still publishes."""
        self.answer_with_data(dashboard)
        dashboard.reply(operation, SDK_ERROR)

        await collector.collect()

        for names in self.METRICS.values():
            for name in names:
                assert bool(published.series(name)) == (name not in self.METRICS[operation]), name

    @pytest.mark.parametrize(
        ("operation", "status"),
        [
            *((operation, status) for operation in METRICS for status in (402, 404)),
            *((operation, 400) for operation in (CONNECTIONS, DATA_RATES, BLUETOOTH, FAILED)),
        ],
    )
    async def test_an_unavailable_endpoint_is_not_an_error(
        self, collector, dashboard, published, operation, status
    ) -> None:
        """docs/upgrading.md: 402/404 (and 400 on the four nh sub-collectors) add no error."""
        self.answer_with_data(dashboard)
        dashboard.reply(operation, SDK_ERROR, status=status)

        await collector.collect()

        for name in self.METRICS[operation]:
            assert published.series(name) == {}, name
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize("operation", [CONNECTIONS, DATA_RATES, BLUETOOTH, FAILED])
    async def test_rate_limit_re_raises_without_traceback_log(
        self, collector, dashboard, published, operation
    ) -> None:
        """AC4: rate-limit failures re-raise to the coordinator without logging a traceback."""
        collector.settings.api.max_retries = 0
        dashboard.reply(operation, {"errors": ["API rate limit exceeded"]}, status=429)

        with capture_logs() as logs:
            await collector.collect()

        assert sum(published.series(ERRORS).values()) == 2
        assert not any(event.get("exc_info") for event in logs)

    @pytest.mark.parametrize(
        ("operation", "status", "expected_errors"),
        [
            *(
                (operation, status, expected)
                for operation in (CONNECTIONS, DATA_RATES, BLUETOOTH, FAILED)
                for status, expected in ((500, 2), (402, 0))
            ),
        ],
    )
    async def test_other_failure_re_raises_with_traceback_log(
        self, collector, dashboard, published, operation, status, expected_errors
    ) -> None:
        """AC4: non-rate-limit failures (including 402) log a traceback and re-raise."""
        dashboard.reply(operation, SDK_ERROR, status=status)

        with capture_logs() as logs:
            await collector.collect()

        assert sum(published.series(ERRORS).values()) == expected_errors
        assert len([event for event in logs if event.get("exc_info")]) == 2

    @pytest.mark.parametrize("operation", [UTILISATION, NETWORK_UTILISATION])
    async def test_an_unlicensed_organisation_is_not_an_error(
        self, collector, dashboard, published, operation
    ) -> None:
        """docs/upgrading.md: a 402 adds nothing to the counter."""
        dashboard.reply(operation, SDK_ERROR, status=402)

        await collector.collect()

        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize("operation", [CONNECTIONS, DATA_RATES, BLUETOOTH, FAILED])
    async def test_a_status_like_number_in_the_message_does_not_hide_a_failure(
        self, collector, dashboard, published, operation
    ) -> None:
        """The HTTP status decides, not digits in the response body (#1282)."""
        dashboard.reply(operation, {"errors": ["VLAN 400 and 404 are unknown"]}, status=403)

        await collector.collect()

        assert sum(published.series(ERRORS).values()) == 2

    async def test_one_failing_network_does_not_hide_the_other(
        self, collector, dashboard, published
    ) -> None:
        """N_1 fails and N_2 is published."""
        self.answer_with_data(dashboard)
        dashboard.reply(BLUETOOTH, SDK_ERROR, networkId="N_1")

        await collector.collect()

        assert published.series(BLUETOOTH_COUNT) == {only("N_2"): 1}

    async def test_failing_to_list_organisations_fails_the_cycle(
        self, collector, dashboard, published
    ) -> None:
        """Nothing can be collected without them."""
        dashboard.reply("getOrganizations", SDK_ERROR)

        with pytest.raises(Exception, match="Internal error"):
            await collector.collect()

        assert published.series("io_m7kni_exporter_collector_last_success_timestamp_seconds") == {}

    async def test_failing_to_list_networks_fails_the_cycle(
        self, collector, dashboard, published
    ) -> None:
        """#509: an organisation with nothing collected is a failure and not a success."""
        dashboard.reply("getOrganizationNetworks", SDK_ERROR)

        with pytest.raises(NothingCollectedError):
            await collector.collect()

        assert published.series("io_m7kni_exporter_collector_last_success_timestamp_seconds") == {}


class TestProfile(NetworkHealthBehaviour):
    """The availability profile defers this collector's priority 3 groups."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Select the profile, docs/observability/scheduler.md."""
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__PROFILE", "availability")
        return Settings()

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter
    ) -> NetworkHealthCollector:
        """Build the collector with a scheduler that knows the profile."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(NetworkHealthCollector.endpoint_groups)
        shape = dict.fromkeys(OrgShape.__dataclass_fields__, 2)
        scheduler.resolve(OrgShape(**{**shape, "org_id": "1"}))
        return NetworkHealthCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
        )

    async def test_nothing_is_asked(self, collector, dashboard) -> None:
        """None of its endpoints is called."""
        await collector.collect()

        for operation in (UTILISATION, *PER_NETWORK):
            assert dashboard.sent(operation) == [], operation


class TestScheduled(NetworkHealthBehaviour):
    """With a real scheduler and expiry, wired as the manager does."""

    @pytest.fixture
    def scheduler(self, settings, rate_limiter) -> EndpointScheduler:
        """Register the collector's groups for two wireless networks."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(NetworkHealthCollector.endpoint_groups)
        shape = dict.fromkeys(OrgShape.__dataclass_fields__, 2)
        scheduler.resolve(OrgShape(**{**shape, "org_id": "1"}))
        return scheduler

    @pytest.fixture
    def expiration(self, settings) -> MetricExpirationManager:
        """Provide the manager that removes series past their lifetime."""
        return MetricExpirationManager(settings)

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, scheduler, expiration
    ) -> NetworkHealthCollector:
        """Build the collector with every shared service."""
        return NetworkHealthCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            expiration_manager=expiration,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
        )

    @staticmethod
    def succeeded(scheduler: EndpointScheduler) -> set[str]:
        """Return the groups the scheduler has recorded a success for."""
        return {
            group["name"]
            for group in scheduler.diagnostics()["groups"]
            if group["last_success_timestamp_seconds"] is not None
        }

    async def test_demand_is_what_the_collector_really_asks(self, scheduler) -> None:
        """For 2 wireless networks: one call each, two for latency, two org-wide."""
        costs = {
            str(group["name"]): group["cost_per_cycle"]
            for group in scheduler.diagnostics()["groups"]
        }

        assert costs.pop("nh_channel_utilization") == 2
        assert costs.pop("nh_latency_stats") == 4
        assert set(costs.values()) == {2}
        assert len(costs) == 6

    async def test_a_small_estate_is_polled_at_each_groups_floor(self, scheduler) -> None:
        """With budget to spare, nothing is asked more often than its data changes (#541)."""
        assert {
            group.name.value: scheduler.interval_for(group.name)
            for group in NetworkHealthCollector.endpoint_groups
        } == {
            "nh_channel_utilization": 300,
            "nh_connection_stats": 1800,
            "nh_data_rates": 300,
            "nh_bluetooth": 300,
            "nh_failed_connections": 3600,
            "nh_latency_stats": 3600,
            "nh_air_marshal": 3600,
            "nh_mesh": 3600,
        }

    async def test_an_organisation_without_wireless_has_nothing_due(self, scheduler) -> None:
        """#789: a group with no work must not read as due for ever."""
        shape = dict.fromkeys(OrgShape.__dataclass_fields__, 0)
        scheduler.resolve(OrgShape(**{**shape, "org_id": "1"}))

        for group in NetworkHealthCollector.endpoint_groups:
            assert not scheduler.is_enabled(group.name), group.name

    async def test_every_group_records_its_success(self, collector, scheduler) -> None:
        """An empty answer is a success."""
        await collector.collect()

        assert self.succeeded(scheduler) == {
            str(group.name) for group in NetworkHealthCollector.endpoint_groups
        }

    @pytest.mark.parametrize(
        ("operation", "group"),
        [
            (UTILISATION, "nh_channel_utilization"),
            (CONNECTIONS, "nh_connection_stats"),
            (DATA_RATES, "nh_data_rates"),
            (BLUETOOTH, "nh_bluetooth"),
            (FAILED, "nh_failed_connections"),
            (DEVICE_LATENCY, "nh_latency_stats"),
            (AIR_MARSHAL, "nh_air_marshal"),
            (MESH, "nh_mesh"),
        ],
    )
    async def test_a_group_that_failed_everywhere_records_no_success(
        self, collector, dashboard, scheduler, operation, group
    ) -> None:
        """#629: the other groups still record theirs."""
        dashboard.reply(operation, SDK_ERROR)

        await collector.collect()

        all_groups = {str(item.name) for item in NetworkHealthCollector.endpoint_groups}
        assert self.succeeded(scheduler) == all_groups - {group}

    @pytest.mark.parametrize(
        ("operation", "group"),
        [
            (CONNECTIONS, "nh_connection_stats"),
            (DATA_RATES, "nh_data_rates"),
            (BLUETOOTH, "nh_bluetooth"),
            (FAILED, "nh_failed_connections"),
            (DEVICE_LATENCY, "nh_latency_stats"),
            (AIR_MARSHAL, "nh_air_marshal"),
            (MESH, "nh_mesh"),
        ],
    )
    async def test_an_unavailable_endpoint_is_an_answer_and_not_retried_as_a_failure(
        self, collector, dashboard, scheduler, operation, group
    ) -> None:
        """#629: a 404 means there is nothing to ask for, so the group counts as done."""
        dashboard.reply(operation, SDK_ERROR, status=404)

        await collector.collect()

        assert group in self.succeeded(scheduler)

    async def test_one_answering_network_is_a_success_for_the_group(
        self, collector, dashboard, scheduler
    ) -> None:
        """#629."""
        dashboard.reply(BLUETOOTH, SDK_ERROR, networkId="N_1")

        await collector.collect()

        assert "nh_bluetooth" in self.succeeded(scheduler)

    async def test_a_large_estate_is_swept_over_several_wakes(
        self, collector, dashboard, rate_limiter, clock
    ) -> None:
        """docs/scaling-guide.md: half the fetch deadline times the rate is one wake's budget.

        0.1 requests a second and a 40 s deadline give 2 calls a wake.
        """
        rate_limiter.effective_rate_per_second.return_value = 0.1
        collector.settings.api.per_fetch_deadline_seconds = 40
        seen: list[int] = []
        for wake in range(12):
            clock.ahead = wake * 10
            before = sum(len(dashboard.sent(operation)) for operation in PER_NETWORK)
            await collector.collect()
            seen.append(sum(len(dashboard.sent(operation)) for operation in PER_NETWORK) - before)

        assert max(seen) == 2
        for operation in PER_NETWORK:
            asked = sorted(item.path["networkId"] for item in dashboard.sent(operation))
            assert asked == ["N_1", "N_2"], operation

    async def test_an_endpoint_is_not_asked_again_before_it_is_due(
        self, collector, dashboard, clock
    ) -> None:
        """docs/data-freshness.md gives the collector a cadence of about 300 s."""
        await collector.collect()
        clock.ahead = 100
        await collector.collect()

        for operation in (UTILISATION, *PER_NETWORK):
            assert len(dashboard.sent(operation)) == (1 if operation == UTILISATION else 2)

    async def test_only_the_failed_network_is_retried(
        self, collector, dashboard, published, clock
    ) -> None:
        """docs/scaling-guide.md: retried without refetching fresh siblings.

        Connection stats cover 30 minutes, so 400 s is past a retry and well short of a refresh.
        """
        dashboard.reply(CONNECTIONS, SDK_ERROR, networkId="N_1")
        await collector.collect()
        dashboard.reply(CONNECTIONS, {"assoc": 1}, networkId="N_1")
        clock.ahead = 400

        await collector.collect()

        asked = [item.path["networkId"] for item in dashboard.sent(CONNECTIONS)]
        assert sorted(asked) == ["N_1", "N_1", "N_2"]
        assert published.value(CONNECTION_COUNT, network_id="N_1", stat_type="assoc") == 1

    @pytest.mark.parametrize(
        ("operation", "group", "metric"),
        [
            (UTILISATION, "nh_channel_utilization", "meraki_ap_channel_utilization_5ghz_percent"),
            (CONNECTIONS, "nh_connection_stats", CONNECTION_COUNT),
            (DATA_RATES, "nh_data_rates", DOWNLOAD),
            (DATA_RATES, "nh_data_rates", UPLOAD),
            (FAILED, "nh_failed_connections", SSID_FAILED),
            (DEVICE_LATENCY, "nh_latency_stats", AP_LATENCY),
            (CLIENT_LATENCY, "nh_latency_stats", NETWORK_LATENCY),
            (AIR_MARSHAL, "nh_air_marshal", "meraki_mr_air_marshal_ssids_count"),
            (AIR_MARSHAL, "nh_air_marshal", "meraki_mr_air_marshal_bssids_count"),
            (AIR_MARSHAL, "nh_air_marshal", "meraki_mr_air_marshal_contained_bssids_count"),
            (AIR_MARSHAL, "nh_air_marshal", "meraki_mr_air_marshal_wired_detected_count"),
            (AIR_MARSHAL, "nh_air_marshal", "meraki_mr_air_marshal_bssids_by_threat_type_count"),
            (MESH, "nh_mesh", "meraki_mr_mesh_route_metric"),
            (MESH, "nh_mesh", "meraki_mr_mesh_usage_percent"),
            (MESH, "nh_mesh", "meraki_mr_mesh_throughput_bytes_per_second"),
        ],
    )
    async def test_each_series_lives_as_long_as_its_group_allows(
        self,
        collector,
        dashboard,
        published,
        scheduler,
        expiration,
        clock,
        operation,
        group,
        metric,
    ) -> None:
        """A series outlasts a slow group's interval, then leaves (#617)."""
        stats = latency(voiceTraffic=40)
        dashboard.reply(UTILISATION, [radios(AP_1, "N_1", band("5", 1, 2, 3))])
        dashboard.reply(DATA_RATES, [rate("05", 1, 2)])
        dashboard.reply(FAILED, [failure_event(0, "auth")])
        dashboard.reply(DEVICE_LATENCY, [{"serial": AP_1, "latencyStats": stats}])
        dashboard.reply(CLIENT_LATENCY, [{"mac": "02:00:00:00:00:01", "latencyStats": stats}])
        dashboard.reply(MESH, [mesh(AP_2, 8, 7, "9%")])
        await collector.collect()
        dashboard.reply(operation, SDK_ERROR)
        lifetime = scheduler.ttl_seconds_for(EndpointGroupName(group))

        clock.ahead = lifetime - 30
        await expiration._cleanup_expired_metrics()
        assert published.series(metric)

        clock.ahead = lifetime + 30
        await expiration._cleanup_expired_metrics()
        assert published.series(metric) == {}

    async def test_a_series_that_is_no_longer_refreshed_expires(
        self, collector, dashboard, published, scheduler, expiration, clock
    ) -> None:
        """docs/upgrading.md and docs/scaling-guide.md: it does not hold its value for ever."""
        dashboard.reply(BLUETOOTH, [{"id": "1"}], networkId="N_1")
        await collector.collect()
        dashboard.reply(BLUETOOTH, SDK_ERROR, networkId="N_1")
        clock.ahead = scheduler.ttl_seconds_for(EndpointGroupName.NH_BLUETOOTH) + 1

        await collector.collect()
        await expiration._cleanup_expired_metrics()

        assert published.value(BLUETOOTH_COUNT, network_id="N_1") is None
        assert published.value(BLUETOOTH_COUNT, network_id="N_2") == 0

    async def test_mesh_is_left_alone_for_a_day_after_a_404(
        self, collector, dashboard, clock
    ) -> None:
        """docs/data-freshness.md: a network without repeaters answers 404."""
        dashboard.reply(MESH, {"errors": ["Not found"]}, status=404, networkId="N_1")
        await collector.collect()
        clock.ahead = 86000
        await collector.collect()
        asked = [item.path["networkId"] for item in dashboard.sent(MESH)]
        assert sorted(asked) == ["N_1", "N_2", "N_2"]

        dashboard.reply(MESH, [], networkId="N_1")
        clock.ahead = 100_000
        await collector.collect()

        assert [item.path["networkId"] for item in dashboard.sent(MESH)].count("N_1") == 2
