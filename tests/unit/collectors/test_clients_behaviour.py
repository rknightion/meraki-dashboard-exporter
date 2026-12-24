"""What the exporter publishes for the clients of a network.

Operation pages are under https://developer.cisco.com/meraki/api-v1/. "Metrics page" means
docs/metrics/metrics.md. Field shapes come from spec/meraki-openapi.json.gz. The API counts in
kilobytes of 1024 bytes (#1032).
"""

from __future__ import annotations

import socket
import time
from typing import Any

import pytest
from prometheus_client import REGISTRY
from structlog.testing import capture_logs

from meraki_dashboard_exporter.collectors.clients import ClientsCollector
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import NothingCollectedError
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.org_health import OrgHealthTracker
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName, EndpointScheduler
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

STATUS = "meraki_client_status"
INFO = "meraki_client_info"
SENT = "meraki_client_usage_sent_bytes"
RECV = "meraki_client_usage_recv_bytes"
TOTAL = "meraki_client_usage_total_bytes"
PER_SSID = "meraki_clients_per_ssid_count"
PER_VLAN = "meraki_clients_per_vlan_count"
CAPABILITIES = "meraki_wireless_client_capabilities_count"
APP_SENT = "meraki_client_application_usage_sent_bytes"
APP_RECV = "meraki_client_application_usage_recv_bytes"
APP_TOTAL = "meraki_client_application_usage_total_bytes"
RSSI = "meraki_wireless_client_rssi"
SNR = "meraki_wireless_client_snr"
OVER_CAP = "meraki_exporter_clients_over_cap"
STORED = "meraki_exporter_client_store_total"
STORED_NETWORKS = "meraki_exporter_client_store_networks"
DNS = "meraki_exporter_client_dns_"
ERRORS = "io_m7kni_exporter_collector_errors_total"

CLIENTS_OP = "getNetworkClients"
APPS_OP = "getNetworkClientsApplicationUsage"
SIGNAL_OP = "getNetworkWirelessSignalQualityHistory"
EXHAUSTED = {"errors": ["Reached retry limit"]}


def client(client_id: str = "k1", **changes: Any) -> dict[str, Any]:
    """Build one wireless client."""
    return {
        "id": client_id,
        "mac": "02:00:00:00:00:01",
        "ip": None,
        "ip6": None,
        "description": "Laptop",
        "firstSeen": "2026-01-01T00:00:00Z",
        "lastSeen": "2026-01-01T01:00:00Z",
        "vlan": "10",
        "ssid": "Staff",
        "status": "Online",
        # The API document lists no total, but the live API sends one.
        "usage": {"sent": 1, "recv": 2, "total": 3},
        "recentDeviceConnection": "Wireless",
        "wirelessCapabilities": "802.11ac - 2.4 and 5 GHz",
        **changes,
    }


def app(name: str | None, received: float, sent: float) -> dict[str, Any]:
    """Build one application row."""
    return {"application": name, "received": received, "sent": sent}


def apps(*rows: dict[str, Any], client_id: str = "k1") -> dict[str, Any]:
    """Build one client of an application usage answer."""
    return {
        "clientId": client_id,
        "clientIp": "192.0.2.1",
        "clientMac": "02:00:00:00:00:01",
        "applicationUsage": list(rows),
    }


def sample(rssi: int | None, snr: int | None) -> dict[str, Any]:
    """Build one signal quality sample."""
    return {
        "startTs": "2026-01-01T00:00:00Z",
        "endTs": "2026-01-01T00:05:00Z",
        "rssi": rssi,
        "snr": snr,
    }


def serve(
    dashboard: FakeDashboard, *clients: dict[str, Any], networks: tuple[str, ...] = ("N_1",)
) -> None:
    """Serve one organisation with the same clients in each network."""
    dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
    dashboard.reply("getOrganizationDevices", [])
    dashboard.reply(
        "getOrganizationNetworks",
        [
            {"id": n, "name": f"Site {n}", "productTypes": ["wireless"], "tags": []}
            for n in networks
        ],
    )
    dashboard.reply(CLIENTS_OP, list(clients))
    dashboard.reply(APPS_OP, [])
    dashboard.reply(SIGNAL_OP, [])


def series(**labels: str) -> frozenset[tuple[str, str]]:
    """Key of a series of the first network."""
    return frozenset({"org_id": "1", "network_id": "N_1", **labels}.items())


def info(published: PublishedMetrics) -> dict[str, str]:
    """Return the labels of the only client information series."""
    (labels,) = [dict(key) for key in published.series(INFO)]
    return labels


def error_count(published: PublishedMetrics) -> float:
    """Sum the collector error counter."""
    return sum(published.series(ERRORS).values())


class ClientsBehaviour(CollectorBehaviourTest):
    """Runs the real clients collector. Reverse DNS answers from a table."""

    collector_class = ClientsCollector

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Turn client collection on. It is off by default."""
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__ENABLED", "true")
        return Settings()

    @pytest.fixture(autouse=True)
    def names(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
        """Answer reverse DNS from this table, and refuse every other address."""
        table: dict[str, str] = {}

        def lookup(address: str) -> tuple[str, list[str], list[str]]:
            if address not in table:
                raise socket.herror(1, "Unknown host")
            return table[address], [], [address]

        monkeypatch.setattr(socket, "gethostbyaddr", lookup)
        return table


class TestClients(ClientsBehaviour):
    """getNetworkClients."""

    async def test_status_and_usage(self, collector, dashboard, published) -> None:
        """Numeric series carry ids only (#533). Usage may be fractional."""
        serve(
            dashboard,
            client(usage={"sent": 1.5, "recv": 2}),
            client("k2", status="Offline", usage={"sent": 0, "recv": 0}),
        )

        await collector.collect()

        one, two = series(client_id="k1"), series(client_id="k2")
        assert published.series(STATUS) == {one: 1, two: 0}
        assert published.series(SENT) == {one: 1536, two: 0}
        assert published.series(RECV) == {one: 2048, two: 0}
        (request,) = dashboard.sent(CLIENTS_OP)
        assert request.query["timespan"] == "3600"
        assert request.query["perPage"] == "5000"

    async def test_client_without_usage(self, collector, dashboard, published) -> None:
        """No reading is not a zero."""
        serve(dashboard, client(usage=None))

        await collector.collect()

        assert published.value(STATUS, client_id="k1") == 1
        assert published.series(SENT) == published.series(RECV) == {}

    async def test_all_pages_are_read(self, collector, dashboard, published) -> None:
        """The operation pages with Link headers."""
        serve(dashboard)
        dashboard.reply(CLIENTS_OP, pages=[[client()], [client("k2")]])

        await collector.collect()

        assert {dict(key)["client_id"] for key in published.series(STATUS)} == {"k1", "k2"}
        assert published.value(PER_SSID, ssid="Staff") == 2

    async def test_information(self, collector, dashboard, published) -> None:
        """The one series that carries names. An address label keeps its own form."""
        serve(dashboard, client(description="Rm. 4/printer", ip="192.0.2.10", ip6="2001:db8::1"))

        await collector.collect()

        assert info(published) == {
            "org_id": "1",
            "network_id": "N_1",
            "client_id": "k1",
            "mac": "02:00:00:00:00:01",
            "description": "Rm- 4-printer",
            "hostname": "Rm- 4-printer",
            "ip": "192.0.2.10",
            "ip6": "",
            "ssid": "Staff",
        }

    @pytest.mark.parametrize(
        ("changes", "hostname"),
        [
            ({"ip": "192.0.2.1", "description": "Laptop"}, "resolved"),
            ({"ip": "192.0.2.2", "description": "Laptop"}, "Laptop"),
            ({"ip": "192.0.2.2", "description": None}, "192-0-2-2"),
            ({"ip": None, "description": None}, "unknown"),
        ],
    )
    async def test_hostname(
        self, collector, dashboard, published, names, changes: dict[str, Any], hostname: str
    ) -> None:
        """The DNS name without its domain, else the description, else the address."""
        names["192.0.2.1"] = "resolved.example.test"
        serve(dashboard, client(**changes))

        await collector.collect()

        assert info(published)["hostname"] == hostname

    @pytest.mark.parametrize(
        ("changes", "ssid"),
        [
            ({"recentDeviceConnection": "Wired", "ssid": None}, "Wired"),
            ({"recentDeviceConnection": "Wireless", "ssid": None}, "Unknown"),
            ({"recentDeviceConnection": "Wireless", "ssid": "Staff"}, "Staff"),
        ],
    )
    async def test_network_name(
        self, collector, dashboard, published, changes: dict[str, Any], ssid: str
    ) -> None:
        """A wired client is counted under Wired."""
        serve(dashboard, client(**changes))

        await collector.collect()

        assert info(published)["ssid"] == ssid
        assert published.series(PER_SSID) == {series(ssid=ssid): 1}

    async def test_groups(self, collector, dashboard, published) -> None:
        """Counts by SSID, VLAN and capability. A wired client has no wireless capability."""
        serve(
            dashboard,
            client(),
            client("k2", ssid="Guest", wirelessCapabilities="802.11ax - 6 GHz"),
            client("k3", vlan=None, wirelessCapabilities=None),
            client("k4", vlan=20, recentDeviceConnection="Wired", ssid=None),
        )

        await collector.collect()

        assert published.series(PER_SSID) == {
            series(ssid="Staff"): 2,
            series(ssid="Guest"): 1,
            series(ssid="Wired"): 1,
        }
        assert published.series(PER_VLAN) == {
            series(vlan="10"): 2,
            series(vlan="untagged"): 1,
            series(vlan="20"): 1,
        }
        assert published.series(CAPABILITIES) == {
            series(type="802_11ac_2_4_and_5_ghz"): 1,
            series(type="802_11ax_6_ghz"): 1,
        }

    async def test_changed_client_has_one_information_series(
        self, collector, dashboard, published, inventory
    ) -> None:
        """#764: two would break every join on client_id."""
        serve(dashboard, client(ip="192.0.2.1"))
        await collector.collect()
        dashboard.reply(CLIENTS_OP, [client(ip="192.0.2.2", ssid="Guest")])
        await inventory.invalidate()

        await collector.collect()

        assert info(published)["ip"] == "192.0.2.2"
        assert info(published)["ssid"] == "Guest"

    @pytest.mark.parametrize(
        ("usage", "expected"),
        [
            ({"sent": 1.5, "recv": 2, "total": 4}, 4096),
            ({"sent": None, "recv": 2, "total": 4}, 4096),
            ({"sent": 1, "recv": 2, "total": 0}, 0),
            ({"sent": 1.5, "recv": 2}, 3584),
            ({"sent": 1.5, "recv": 2, "total": None}, 3584),
        ],
    )
    async def test_total_usage(
        self, collector, dashboard, published, usage: dict[str, float | None], expected: int
    ) -> None:
        """The live API sends a total. The API document lists none, so without one it is the sum."""
        serve(dashboard, client(usage=usage))

        await collector.collect()

        assert published.series(TOTAL) == {series(client_id="k1"): expected}

    async def test_emptied_group(self, collector, dashboard, published, inventory) -> None:
        """The metrics page: these count the clients of the last hour, so no client, no count."""
        serve(dashboard, client(), client("k2", ssid="Guest", vlan="20", wirelessCapabilities="n"))
        await collector.collect()
        dashboard.reply(CLIENTS_OP, [client()])
        await inventory.invalidate()

        await collector.collect()

        assert published.series(PER_SSID) == {series(ssid="Staff"): 1}
        assert published.series(PER_VLAN) == {series(vlan="10"): 1}
        assert published.series(CAPABILITIES) == {series(type="802_11ac_2_4_and_5_ghz"): 1}

    async def test_null_fields(self, collector, dashboard, published) -> None:
        """A null field has no reading, and it does not cost the other clients of the network."""
        empty = dict.fromkeys(("status", "smInstalled", "firstSeen", "lastSeen", "vlan"))
        serve(dashboard, client("k0", usage={"sent": None, "recv": 1}, **empty), client())

        await collector.collect()

        assert published.series(STATUS) == {series(client_id="k1"): 1}
        assert published.value(SENT, client_id="k0") is None
        assert published.value(RECV, client_id="k0") == 1024
        assert published.value(TOTAL, client_id="k0") is None
        assert published.value(SENT, client_id="k1") == 1024
        assert published.series(ERRORS) == {}


class TestAddressLabels(ClientsBehaviour):
    """MERAKI_EXPORTER_CLIENTS__IP_LABEL_ENABLED and __IP6_LABEL_ENABLED, docs/config.md."""

    @pytest.mark.parametrize(
        ("ip", "ip6", "expected"),
        [
            ("192.0.2.1", "2001:db8::1", ("192.0.2.1", "2001:db8::1")),
            ("169.254.0.1", "fe80::1", ("169.254.0.1", "")),
            ("2001:db8::1", "192.0.2.1", ("", "")),
            ("not an address", "", ("", "")),
        ],
    )
    async def test_both_on(
        self,
        collector,
        dashboard,
        published,
        settings,
        ip: str,
        ip6: str,
        expected: tuple[str, str],
    ) -> None:
        """Only an address of the right family. A link-local IPv6 address is left out."""
        settings.clients.ip6_label_enabled = True
        collector._ip6_label_enabled = True
        serve(dashboard, client(ip=ip, ip6=ip6))

        await collector.collect()

        assert (info(published)["ip"], info(published)["ip6"]) == expected


class TestAddressLabelsOff(ClientsBehaviour):
    """The labels stay and are empty."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Switch the address label off."""
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__ENABLED", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__IP_LABEL_ENABLED", "false")
        return Settings()

    async def test_address_is_empty(self, collector, dashboard, published) -> None:
        """No address is published."""
        serve(dashboard, client(ip="192.0.2.1", ip6="2001:db8::1"))

        await collector.collect()

        assert (info(published)["ip"], info(published)["ip6"]) == ("", "")


class TestLimits(ClientsBehaviour):
    """MERAKI_EXPORTER_CLIENTS__MAX_CLIENTS_PER_NETWORK and __MAX_CLIENTS_TOTAL."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Allow two clients in a network and three in all."""
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__ENABLED", "true")
        settings = Settings()
        settings.clients.max_clients_per_network = 2
        settings.clients.max_clients_total = 3
        settings.api.concurrency_limit = 1
        return settings

    async def test_clients_over_the_limit(self, collector, dashboard, published) -> None:
        """They have no series, no DNS lookup and no place in the store, and are counted."""
        crowd = [client(f"k{n}", ip=f"192.0.2.{n}") for n in range(3)]
        serve(dashboard, *crowd, networks=("N_1", "N_2", "N_3"))

        await collector.collect()

        kept = [dict(key)["network_id"] for key in published.series(STATUS)]
        assert (kept.count("N_1"), kept.count("N_2"), kept.count("N_3")) == (2, 1, 0)
        assert {
            dict(key)["network_id"]: value for key, value in published.series(OVER_CAP).items()
        } == {"N_1": 1, "N_2": 2, "N_3": 3}
        assert published.value(DNS + "lookups_total") == 3
        assert published.value(STORED) == 3

    async def test_within_the_limit(self, collector, dashboard, published) -> None:
        """The metrics page: 0 is within the limits."""
        serve(dashboard, client(), client("k2"))

        await collector.collect()

        assert published.series(OVER_CAP) == {series(): 0}

    async def test_cut_list_removes_no_group(
        self, collector, dashboard, published, settings, inventory
    ) -> None:
        """A group that a limit hides may still have clients. A full list decides what is gone."""
        guest = client("k2", ssid="Guest", vlan="20", wirelessCapabilities="n")
        lab = client("k3", ssid="Lab", vlan="30", wirelessCapabilities="ac")
        serve(dashboard, client(), guest)
        await collector.collect()

        # The per-network limit keeps only the first client.
        settings.clients.max_clients_per_network = 1
        dashboard.reply(CLIENTS_OP, [lab, client(), guest])
        await inventory.invalidate()
        await collector.collect()

        assert {dict(key)["ssid"] for key in published.series(PER_SSID)} == {
            "Staff",
            "Guest",
            "Lab",
        }
        assert {dict(key)["vlan"] for key in published.series(PER_VLAN)} == {"10", "20", "30"}
        assert len(published.series(CAPABILITIES)) == 3

        settings.clients.max_clients_per_network = 2
        dashboard.reply(CLIENTS_OP, [client()])
        await inventory.invalidate()
        await collector.collect()

        assert published.series(PER_SSID) == {series(ssid="Staff"): 1}
        assert published.series(PER_VLAN) == {series(vlan="10"): 1}
        assert len(published.series(CAPABILITIES)) == 1

    async def test_spent_overall_limit_removes_no_group(
        self, collector, dashboard, published, settings, inventory
    ) -> None:
        """The networks before it used up the overall limit, so nothing is known about this one."""
        settings.clients.max_clients_total = 2
        serve(dashboard, client(), networks=("N_1", "N_2"))
        await collector.collect()
        dashboard.reply(CLIENTS_OP, [client(), client("k2")])
        await inventory.invalidate()

        await collector.collect()

        assert published.value(OVER_CAP, network_id="N_2") == 2
        for metric in (PER_SSID, PER_VLAN, CAPABILITIES):
            assert {dict(key)["network_id"] for key in published.series(metric)} == {"N_1", "N_2"}


class TestStore(ClientsBehaviour):
    """What the client page and its two gauges hold."""

    async def test_departed_client(self, collector, dashboard, published, inventory) -> None:
        """A complete answer replaces the clients of its network."""
        serve(dashboard, client(), client("k2"), networks=("N_1", "N_2"))
        await collector.collect()
        assert published.value(STORED) == 4
        assert published.value(STORED_NETWORKS) == 2
        dashboard.reply(CLIENTS_OP, [client("k3")], networkId="N_1")
        await inventory.invalidate()

        await collector.collect()

        assert published.value(STORED) == 3

    async def test_departed_network(
        self, collector, dashboard, published, inventory, settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """MERAKI_EXPORTER_CLIENTS__CACHE_TTL bounds how long it is kept."""
        serve(dashboard, client(), networks=("N_1", "N_2"))
        await collector.collect()
        serve(dashboard, client())
        wall = time.time
        kept = []
        for passed in (settings.clients.cache_ttl - 60, settings.clients.cache_ttl + 60):
            monkeypatch.setattr(time, "time", lambda passed=passed: wall() + passed)
            await inventory.invalidate()
            await collector.collect()
            kept.append(published.value(STORED_NETWORKS))

        assert kept == [2, 1]


class TestNames(ClientsBehaviour):
    """Reverse DNS counters."""

    async def test_lookups(self, collector, dashboard, published, names, inventory) -> None:
        """An address is looked up once and then read from the cache."""
        names["192.0.2.1"] = "one.example.test"
        serve(dashboard, client(ip="192.0.2.1"), client("k2", ip="192.0.2.2"))
        await collector.collect()
        await inventory.invalidate()

        await collector.collect()

        found = {
            name: published.value(f"{DNS}{name}")
            for name in (
                "lookups_total",
                "lookups_successful_total",
                "lookups_failed_total",
                "lookups_cached_total",
                "lookups_timeout_total",
                "cache_total",
                "cache_valid",
                "cache_expired",
                "cache_hit_ratio",
            )
        }
        assert found == {
            "lookups_total": 4,
            "lookups_successful_total": 1,
            "lookups_failed_total": 1,
            "lookups_cached_total": 2,
            "lookups_timeout_total": 0,
            "cache_total": 2,
            "cache_valid": 2,
            "cache_expired": 0,
            "cache_hit_ratio": 0.5,
        }
        assert published.value(DNS + "resolution_seconds_total") > 0


class TestApplications(ClientsBehaviour):
    """getNetworkClientsApplicationUsage, bounded by the application settings (#708)."""

    async def test_usage(self, collector, dashboard, published) -> None:
        """Rows whose names read the same after cleaning are one application."""
        serve(dashboard, client())
        dashboard.reply(
            APPS_OP,
            [
                apps(app("Google HTTPS", 10, 5), app("google-https", 1, 1), app(None, 2, 0)),
                apps(app("Other client", 1, 1), client_id="k9"),
            ],
        )

        await collector.collect()

        google, unnamed = (
            series(client_id="k1", type="google_https"),
            series(client_id="k1", type="unknown"),
        )
        assert published.series(APP_RECV) == {google: 11 * 1024, unnamed: 2 * 1024}
        assert published.series(APP_SENT) == {google: 6 * 1024, unnamed: 0}
        assert published.series(APP_TOTAL) == {google: 17 * 1024, unnamed: 2 * 1024}
        (request,) = dashboard.sent(APPS_OP)
        assert request.query["clients"] == "k1"
        assert request.query["timespan"] == "3600"

    async def test_punctuation_in_a_name(self, collector, dashboard, published) -> None:
        """Current behaviour, unconfirmed: punctuation reads as one underscore."""
        serve(dashboard, client())
        dashboard.reply(APPS_OP, [apps(app("Video:Calls (HD)", 1, 0))])

        await collector.collect()

        assert published.series(APP_RECV) == {series(client_id="k1", type="video_calls_hd"): 1024}

    @pytest.mark.parametrize(
        ("allowed", "other", "expected"),
        [
            ([], True, {"a": 9, "b": 5, "__other__": 6}),
            ([], False, {"a": 9, "b": 5}),
            (["D"], True, {"a": 9, "b": 5, "d": 1, "__other__": 5}),
        ],
    )
    async def test_busiest(
        self,
        collector,
        dashboard,
        published,
        settings,
        allowed: list[str],
        other: bool,
        expected: dict[str, int],
    ) -> None:
        """The top N by volume, names settling a tie, what is always kept, and the rest summed."""
        settings.clients.application_top_n = 2
        settings.clients.application_allowlist = allowed
        settings.clients.application_other_bucket = other
        serve(dashboard, client())
        dashboard.reply(
            APPS_OP, [apps(app("D", 1, 0), app("C", 2, 3), app("B", 4, 1), app("A", 4, 5))]
        )

        await collector.collect()

        assert {
            dict(key)["type"]: value / 1024 for key, value in published.series(APP_TOTAL).items()
        } == expected

    async def test_a_hundred_clients_in_a_request(self, collector, dashboard) -> None:
        """#525: a longer list makes the address too long."""
        serve(dashboard, *[client(f"k{n}") for n in range(101)])

        await collector.collect()

        sent = [request.query["clients"].split(",") for request in dashboard.sent(APPS_OP)]
        assert [len(batch) for batch in sent] == [100, 1]

    async def test_one_failed_batch(self, collector, dashboard, published) -> None:
        """The clients keep their other series, and the failure is counted."""
        serve(dashboard, client())
        dashboard.reply(APPS_OP, EXHAUSTED)

        await collector.collect()

        assert published.value(STATUS, client_id="k1") == 1
        assert published.series(APP_TOTAL) == {}
        assert error_count(published) == 1

    async def test_null_fields(self, collector, dashboard, published) -> None:
        """A null volume adds nothing, and it does not cost the next client."""
        serve(dashboard, client(), client("k2"), client("k3"))
        dashboard.reply(
            APPS_OP,
            [
                {**apps(), "applicationUsage": None},
                apps({"application": "A", "received": None, "sent": 1}, client_id="k2"),
                apps(app("A", 1, 1), client_id="k3"),
            ],
        )

        await collector.collect()

        assert published.series(APP_TOTAL) == {
            series(client_id="k2", type="a"): 1024,
            series(client_id="k3", type="a"): 2048,
        }
        assert published.series(ERRORS) == {}


class TestSignalOff(ClientsBehaviour):
    """Signal quality costs a request for each client, so it is off by default."""

    async def test_not_requested(self, collector, dashboard, published) -> None:
        """No request and no series."""
        serve(dashboard, client())

        await collector.collect()

        assert dashboard.sent(SIGNAL_OP) == []
        assert published.series(RSSI) == {}


class SignalOn(ClientsBehaviour):
    """MERAKI_EXPORTER_CLIENTS__SIGNAL_QUALITY_ENABLED=true."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Turn it on."""
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__ENABLED", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__SIGNAL_QUALITY_ENABLED", "true")
        return Settings()


class TestSignal(SignalOn):
    """getNetworkWirelessSignalQualityHistory."""

    async def test_latest_sample(self, collector, dashboard, published) -> None:
        """Wireless clients only, over the last five minutes."""
        serve(dashboard, client(), client("k2", recentDeviceConnection="Wired"))
        dashboard.reply(SIGNAL_OP, [sample(-70, 20), sample(-50, 40)])

        await collector.collect()

        assert published.series(RSSI) == {series(client_id="k1"): -50}
        assert published.series(SNR) == {series(client_id="k1"): 40}
        (request,) = dashboard.sent(SIGNAL_OP)
        assert request.query["clientId"] == "k1"
        assert (request.query["timespan"], request.query["resolution"]) == ("300", "300")

    @pytest.mark.parametrize(
        ("samples", "rssi", "snr"),
        [([], None, None), ([sample(None, None)], None, None), ([sample(None, 0)], None, 0)],
    )
    async def test_missing_reading(
        self,
        collector,
        dashboard,
        published,
        samples: list[dict[str, Any]],
        rssi: float | None,
        snr: float | None,
    ) -> None:
        """No reading has no series, and is not a failure."""
        serve(dashboard, client())
        dashboard.reply(SIGNAL_OP, samples)

        await collector.collect()

        assert published.value(RSSI, client_id="k1") == rssi
        assert published.value(SNR, client_id="k1") == snr
        assert published.series(ERRORS) == {}

    @pytest.mark.parametrize(("limit", "asked"), [(2, 2), (0, 3)])
    async def test_limit(self, collector, dashboard, settings, limit: int, asked: int) -> None:
        """MERAKI_EXPORTER_API__CLIENT_SIGNAL_QUALITY_MAX_CLIENTS; 0 is no limit."""
        settings.api.client_signal_quality_max_clients = limit
        serve(dashboard, client(), client("k2"), client("k3"))

        await collector.collect()

        assert len(dashboard.sent(SIGNAL_OP)) == asked

    async def test_one_failed_client(self, collector, dashboard, published) -> None:
        """The next client is still asked, and the failure is counted."""
        serve(dashboard, client())
        dashboard.reply(SIGNAL_OP, EXHAUSTED)

        await collector.collect()

        assert published.series(RSSI) == {}
        assert published.value(STATUS, client_id="k1") == 1
        assert error_count(published) == 1


class TestFailures(SignalOn):
    """How a refused request is counted."""

    @pytest.mark.parametrize("operation", [CLIENTS_OP, APPS_OP, SIGNAL_OP])
    @pytest.mark.parametrize(
        ("status", "kind"),
        [(400, "api_client_error"), (403, "api_auth_error"), (500, "api_server_error")],
    )
    async def test_refused(
        self, collector, dashboard, published, operation: str, status: int, kind: str
    ) -> None:
        """docs/deployment-operations.md names each kind of failure."""
        serve(dashboard, client())
        dashboard.reply(operation, {"errors": ["Boom"]}, status=status)

        expected_kinds = {kind}
        if operation == CLIENTS_OP:
            # The only network did not answer the client-list request.
            with pytest.raises(NothingCollectedError):
                await collector.collect()
            expected_kinds.add("NothingCollectedError")
        else:
            await collector.collect()

        assert published.series(ERRORS) == {
            frozenset({
                ("io_m7kni_exporter_collector_name", "ClientsCollector"),
                ("error_type", error_type),
            }): 1
            for error_type in expected_kinds
        }

    @pytest.mark.parametrize("operation", [CLIENTS_OP, APPS_OP, SIGNAL_OP])
    @pytest.mark.parametrize("status", [402, 404])
    async def test_not_available(
        self, collector, dashboard, published, operation: str, status: int
    ) -> None:
        """docs/upgrading.md: a 402 or 404 adds nothing to the counter."""
        serve(dashboard, client())
        dashboard.reply(operation, {"errors": ["Not found"]}, status=status)

        await collector.collect()

        assert published.series(ERRORS) == {}


class TestLogs(SignalOn):
    """What the log says about clients."""

    @pytest.mark.parametrize("operation", [CLIENTS_OP, APPS_OP, SIGNAL_OP])
    async def test_failure_names_no_client(self, collector, dashboard, operation: str) -> None:
        """An error line must not carry a client id, address or name."""
        serve(dashboard, client("secret-id", ip="192.0.2.1", description="secret-name"))
        dashboard.reply(operation, {"errors": ["about secret-id"]}, status=400)

        with capture_logs() as lines:
            if operation == CLIENTS_OP:
                with pytest.raises(NothingCollectedError):
                    await collector.collect()
            else:
                await collector.collect()

        shown = [line for line in lines if line["log_level"] in {"error", "warning", "info"}]
        assert [line for line in shown if line["log_level"] == "error"]
        for private in ("secret-id", "secret-name", "192.0.2.1", "02:00:00:00:00:01"):
            assert private not in str(shown)

    async def test_no_line_for_each_network(self, collector, dashboard) -> None:
        """A large organisation would fill the log at the default level."""
        serve(dashboard, client(), networks=("N_1", "N_2"))

        with capture_logs() as lines:
            await collector.collect()

        # The application pass has its own line, once in its own interval.
        shown = [
            line["event"] for line in lines if line["log_level"] != "debug" and "N_1" in str(line)
        ]
        assert shown in ([], ["Completed application usage collection"])


class TestScope(ClientsBehaviour):
    """Which networks are read."""

    async def test_one_failed_network(self, collector, dashboard, published) -> None:
        """The other network is still read, and the failure is counted."""
        serve(dashboard, client(), networks=("N_1", "N_2"))
        dashboard.reply(CLIENTS_OP, EXHAUSTED, networkId="N_1")

        await collector.collect()

        assert {dict(key)["network_id"] for key in published.series(STATUS)} == {"N_2"}
        assert error_count(published) == 1

    async def test_failure_after_success_writes_no_zero(
        self, collector, dashboard, published, inventory
    ) -> None:
        """A later failure leaves the last values to expire."""
        serve(dashboard, client())
        await collector.collect()
        before = {name: published.series(name) for name in (STATUS, SENT, PER_SSID, INFO)}
        dashboard.reply(CLIENTS_OP, EXHAUSTED)
        await inventory.invalidate()

        with pytest.raises(NothingCollectedError):
            await collector.collect()

        assert {name: published.series(name) for name in before} == before

    async def test_organisation_in_backoff(self, collector, dashboard) -> None:
        """An organisation that keeps failing is left alone for a while."""
        serve(dashboard, client())
        tracker = OrgHealthTracker(max_consecutive_failures=1)
        tracker.record_failure("1", "Org")
        collector.org_health_tracker = tracker

        with pytest.raises(NothingCollectedError):
            await collector.collect()

        assert dashboard.sent(CLIENTS_OP) == []


class TestNetworkFilter(ClientsBehaviour):
    """MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS, docs/config.md."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude network N_2."""
        monkeypatch.setenv("MERAKI_EXPORTER_CLIENTS__ENABLED", "true")
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS", '["N_2"]')
        return Settings()

    async def test_excluded_network_is_not_asked(self, collector, dashboard) -> None:
        """No request names it."""
        serve(dashboard, client(), networks=("N_1", "N_2"))

        await collector.collect()

        assert [request.path["networkId"] for request in dashboard.sent(CLIENTS_OP)] == ["N_1"]


class TestDisabled(CollectorBehaviourTest):
    """MERAKI_EXPORTER_CLIENTS__ENABLED is false by default."""

    collector_class = ClientsCollector

    async def test_nothing_is_requested(self, collector, dashboard) -> None:
        """No request, and no demand on the scheduler."""
        serve(dashboard, client())

        await collector.collect()

        assert dashboard.requests == []
        assert collector.get_endpoint_groups() == ()
        assert collector.is_active is False
        assert collector.inactive_reason == "clients.enabled is false"


class TestSchedule(SignalOn):
    """docs/observability/scheduler.md, with the real scheduler and expiry."""

    @pytest.fixture
    def expiration(self, settings: Settings) -> MetricExpirationManager:
        """Track series lifetimes."""
        return MetricExpirationManager(settings)

    @pytest.fixture
    def collector(
        self, dashboard, settings, isolated_registry, inventory, rate_limiter, expiration
    ) -> ClientsCollector:
        """Build the collector as the manager does."""
        rate_limiter.effective_rate_per_second.return_value = 10.0
        settings.scheduler.group_interval_overrides = {
            "clients_list": 400,
            "clients_app_usage": 1000,
            "clients_signal_quality": 2000,
        }
        scheduler = EndpointScheduler(settings, rate_limiter)
        collector = ClientsCollector(
            api=dashboard.api,
            settings=settings,
            registry=isolated_registry,
            inventory=inventory,
            rate_limiter=rate_limiter,
            scheduler=scheduler,
            expiration_manager=expiration,
        )
        scheduler.register_groups(collector.get_endpoint_groups())
        return collector

    async def run_at(
        self, collector, inventory, monkeypatch: pytest.MonkeyPatch, *moments: int
    ) -> None:
        """Run the collector at each number of seconds after now."""
        wall, steady = time.time, time.monotonic
        for moment in moments:
            with monkeypatch.context() as patch:
                patch.setattr(time, "time", lambda moment=moment: wall() + moment)
                patch.setattr(time, "monotonic", lambda moment=moment: steady() + moment)
                await inventory.invalidate()
                await collector.collect()

    async def test_each_operation_waits_for_its_own_interval(
        self, collector, dashboard, inventory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The list every 400 seconds, applications every 1000 and signal every 2000."""
        serve(dashboard, client())
        collector.scheduler.resolve(await inventory.get_org_shape("1"))

        await self.run_at(collector, inventory, monkeypatch, 0, 100, 410, 820, 1230, 1640, 2050)

        assert len(dashboard.sent(CLIENTS_OP)) == 6
        assert len(dashboard.sent(APPS_OP)) == 2
        assert len(dashboard.sent(SIGNAL_OP)) == 2

    @pytest.mark.parametrize(
        ("operation", "group"),
        [(APPS_OP, "clients_app_usage"), (SIGNAL_OP, "clients_signal_quality")],
    )
    async def test_a_failure_is_tried_again_sooner(
        self,
        collector,
        dashboard,
        inventory,
        monkeypatch: pytest.MonkeyPatch,
        operation: str,
        group: str,
    ) -> None:
        """The failure spacing is at most 300 seconds, so the next list brings the next attempt."""
        serve(dashboard, client())
        dashboard.reply(operation, EXHAUSTED)
        collector.scheduler.resolve(await inventory.get_org_shape("1"))

        await self.run_at(collector, inventory, monkeypatch, 0, 410)

        assert len(dashboard.sent(operation)) == 2
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        assert PublishedMetrics(REGISTRY).value(succeeded, group=group) is None

    @pytest.mark.parametrize("status", [404, 500])
    async def test_client_status_controls_both_local_intervals(
        self, collector, dashboard, inventory, monkeypatch, published, status
    ) -> None:
        """Only an actual 404 is an answer, even when the body mentions 404."""
        serve(dashboard, client())
        for operation in (APPS_OP, SIGNAL_OP):
            dashboard.reply(operation, {"errors": ["Upstream mentions 404"]}, status=status)
        collector.scheduler.resolve(await inventory.get_org_shape("1"))

        await self.run_at(collector, inventory, monkeypatch, 0, 410)

        for operation in (APPS_OP, SIGNAL_OP):
            assert len(dashboard.sent(operation)) == (1 if status == 404 else 2)
        assert error_count(published) == (0 if status == 404 else 4)

    async def test_a_failed_list_is_counted(self, collector, dashboard) -> None:
        """meraki_exporter_scheduler_group_failures_total names the group."""
        serve(dashboard, client())
        dashboard.reply(CLIENTS_OP, EXHAUSTED)

        with pytest.raises(NothingCollectedError):
            await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        assert exporter.value(failures, group="clients_list") == 1
        assert exporter.value(succeeded, group="clients_list") is None

    async def test_one_answered_network_is_enough(self, collector, dashboard) -> None:
        """#629: the group succeeds when any of its networks answered."""
        serve(dashboard, client(), networks=("N_1", "N_2"))
        dashboard.reply(CLIENTS_OP, EXHAUSTED, networkId="N_1")

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        for group in ("clients_list", "clients_app_usage", "clients_signal_quality"):
            assert exporter.value(succeeded, group=group), group

    async def test_absent_on_every_network_is_read(self, collector, dashboard) -> None:
        """A 404 is an answer: there is nothing to read, so the list was read."""
        serve(dashboard, client(), networks=("N_1", "N_2"))
        dashboard.reply(CLIENTS_OP, {"errors": ["Not found"]}, status=404)

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        assert exporter.value(failures, group="clients_list") is None
        assert exporter.value(succeeded, group="clients_list")

    async def test_no_organisation_is_not_a_failure(self, collector, dashboard) -> None:
        """There was nothing to ask for."""
        serve(dashboard)
        dashboard.reply("getOrganizations", [])

        await collector.collect()

        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        assert exporter.value(failures, group="clients_list") is None

    async def test_empty_network_scope_is_not_a_failure(
        self, collector, dashboard, inventory, settings
    ) -> None:
        """An organisation with no selected networks is not applicable, not a failure."""
        serve(dashboard, networks=())
        assert collector.scheduler is not None
        collector.scheduler.resolve(await inventory.get_org_shape("1"))

        await collector.collect()

        assert dashboard.sent(CLIENTS_OP) == []
        exporter = PublishedMetrics(REGISTRY)
        failures = "meraki_exporter_scheduler_group_failures_total"
        succeeded = "meraki_exporter_scheduler_group_success_timestamp_seconds"
        assert exporter.value(failures, group="clients_list") is None
        assert exporter.value(succeeded, group="clients_list") is None
        due = collector.scheduler.seconds_until_due([EndpointGroupName.CLIENTS_LIST])
        assert due is not None and due > settings.scheduler.failure_retry_seconds

    async def test_series_live_for_their_group_interval(
        self,
        collector,
        dashboard,
        published,
        inventory,
        expiration,
        settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A lifetime is the interval of the group times metric_ttl_multiplier (docs/config.md)."""
        settings.monitoring.metric_ttl_multiplier = 3.0
        serve(dashboard, client())
        dashboard.reply(APPS_OP, [apps(app("A", 1, 1))])
        dashboard.reply(SIGNAL_OP, [sample(-50, 40)])
        collector.scheduler.resolve(await inventory.get_org_shape("1"))
        await collector.collect()
        lifetimes = {
            1200: (STATUS, INFO, SENT, RECV, PER_SSID, PER_VLAN, CAPABILITIES, OVER_CAP),
            3000: (APP_SENT, APP_RECV, APP_TOTAL),
            6000: (RSSI, SNR),
        }
        start = time.time()

        for lifetime, metrics in lifetimes.items():
            for passed, present in ((lifetime - 60, True), (lifetime + 60, False)):
                monkeypatch.setattr(time, "time", lambda passed=passed: start + passed)
                await expiration._cleanup_expired_metrics()
                for metric in metrics:
                    assert bool(published.series(metric)) is present, metric

    async def test_demand(self, collector, settings, inventory, dashboard) -> None:
        """docs/scaling-guide.md: a request for each network, and one per hundred clients."""
        serve(dashboard, networks=("N_1", "N_2"))
        shape = await inventory.get_org_shape("1")
        costs = {str(group.name): group.cost_fn(shape) for group in collector.get_endpoint_groups()}

        batches = -(-settings.clients.max_clients_per_network // 100)
        assert costs["clients_list"] == 2
        assert costs["clients_app_usage"] == 2 * batches
        assert "clients_signal_quality" in costs
        settings.clients.signal_quality_enabled = False
        assert "clients_signal_quality" not in {
            str(group.name) for group in collector.get_endpoint_groups()
        }
