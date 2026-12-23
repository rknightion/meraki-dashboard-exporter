"""What the exporter publishes about an organisation's configuration.

Expected values come from the Meraki API reference (the vendored OpenAPI document) and from
docs/metrics/metrics.md.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from meraki.exceptions import APIError

from meraki_dashboard_exporter.collectors.config import ConfigCollector
from meraki_dashboard_exporter.core import metric_expiration
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.error_handling import NothingCollectedError
from meraki_dashboard_exporter.core.metric_expiration import MetricExpirationManager
from meraki_dashboard_exporter.core.scheduler import EndpointScheduler
from tests.helpers.fake_dashboard import CollectorBehaviourTest, FakeDashboard, PublishedMetrics

LOGIN = "meraki_org_login_security_"
SWITCHES = {
    "enforcePasswordExpiration": "password_expiration_enabled",
    "enforceDifferentPasswords": "different_passwords_enabled",
    "enforceAccountLockout": "account_lockout_enabled",
    "enforceIdleTimeout": "idle_timeout_enabled",
    "enforceTwoFactorAuth": "two_factor_enabled",
    "enforceLoginIpRanges": "ip_ranges_enabled",
    "ipRestrictionsForKeys": "api_ip_restrictions_enabled",
}
# The documented values of authenticationMethod.
METHODS = [
    "Cisco Customer Identity",
    "Cisco SecureX Sign-On",
    "Cisco Unified Identity",
    "Email",
    "SAML",
]
# One family per operation, enough to see whether that operation was published.
FAMILIES = {
    "getOrganizationLoginSecurity": f"{LOGIN}minimum_password_length",
    "getOrganizationAdmins": "meraki_org_admins",
    "getOrganizationSaml": "meraki_org_saml_enabled",
    "getOrganizationSamlIdps": "meraki_org_saml_idps",
    "getOrganizationConfigurationChanges": "meraki_org_configuration_changes_count",
}

# Every family on the ConfigCollector part of the metrics page.
ALL = {
    *FAMILIES.values(),
    *(f"{LOGIN}{name}" for name in SWITCHES.values()),
    f"{LOGIN}account_lockout_attempts",
    f"{LOGIN}different_passwords_count",
    f"{LOGIN}idle_timeout_seconds",
    f"{LOGIN}password_expiration_seconds",
    "meraki_org_admins_two_factor_enabled",
}


def login_security(**changes: Any) -> dict[str, Any]:
    """Return an organisation that enforces nothing, as the live API answers it."""
    enabled = changes.pop("ipRestrictionsForKeys", False)
    return {
        "enforcePasswordExpiration": False,
        "passwordExpirationDays": None,
        "enforceDifferentPasswords": False,
        "numDifferentPasswords": None,
        "enforceStrongPasswords": True,
        "minimumPasswordLength": 8,
        "enforceAccountLockout": False,
        "accountLockoutAttempts": None,
        "enforceIdleTimeout": False,
        "idleTimeoutMinutes": None,
        "enforceTwoFactorAuth": False,
        "enforceLoginIpRanges": False,
        "loginIpRanges": [],
        "apiAuthentication": {"ipRestrictionsForKeys": {"enabled": enabled, "ranges": []}},
        **changes,
    }


def admin(**changes: Any) -> dict[str, Any]:
    """Return one dashboard administrator."""
    return {
        "id": "1",
        "name": "Admin",
        "email": "admin@example.com",
        "orgAccess": "full",
        "accountStatus": "ok",
        "twoFactorAuthEnabled": False,
        "hasApiKey": False,
        "lastActive": None,
        "tags": [],
        "networks": [],
        "authenticationMethod": "Email",
        **changes,
    }


def change(network_id: str | None = "N_1") -> dict[str, Any]:
    """Return one row of the change log."""
    return {
        "ts": "2026-01-01T00:00:00.000000Z",
        "adminName": "Admin",
        "networkId": network_id,
        "page": "via API",
        "label": "Setting",
        "oldValue": "1",
        "newValue": "2",
    }


BODIES: dict[str, Any] = {
    "getOrganizationLoginSecurity": login_security(),
    "getOrganizationAdmins": [admin()],
    "getOrganizationSaml": {"enabled": True},
    "getOrganizationSamlIdps": [{"idpId": "a"}],
    "getOrganizationConfigurationChanges": [change()],
}


class ConfigBehaviourTest(CollectorBehaviourTest):
    """One organisation that answers every configuration operation."""

    collector_class = ConfigCollector

    @pytest.fixture(autouse=True)
    def organisation(self, setup_env: None, dashboard: FakeDashboard) -> None:
        """Answer everything, so that each test states only what differs."""
        dashboard.reply("getOrganizations", [{"id": "1", "name": "Org"}])
        dashboard.reply(
            "getOrganizationNetworks",
            [{"id": "N_1", "name": "Kept"}, {"id": "N_2", "name": "Dropped"}],
        )
        for operation, body in BODIES.items():
            dashboard.reply(operation, body)


class TestLoginSecurity(ConfigBehaviourTest):
    """getOrganizationLoginSecurity."""

    @pytest.mark.parametrize("field", SWITCHES)
    async def test_each_switch_has_its_own_gauge(
        self, field, collector, dashboard, published
    ) -> None:
        """A switch that is on reads 1 and all the others read 0."""
        dashboard.reply("getOrganizationLoginSecurity", login_security(**{field: True}))

        await collector.collect()

        assert {
            name: published.value(f"{LOGIN}{name}", org_id="1") for name in SWITCHES.values()
        } == {name: float(name == SWITCHES[field]) for name in SWITCHES.values()}

    async def test_limits_are_published_in_the_unit_of_their_name(
        self, collector, dashboard, published
    ) -> None:
        """The API gives the expiry in days and the idle timeout in minutes."""
        dashboard.reply(
            "getOrganizationLoginSecurity",
            login_security(
                passwordExpirationDays=90,
                numDifferentPasswords=3,
                minimumPasswordLength=12,
                accountLockoutAttempts=5,
                idleTimeoutMinutes=30,
            ),
        )

        await collector.collect()

        assert published.value(f"{LOGIN}password_expiration_seconds", org_id="1") == 90 * 86400
        assert published.value(f"{LOGIN}idle_timeout_seconds", org_id="1") == 30 * 60
        assert published.value(f"{LOGIN}different_passwords_count", org_id="1") == 3
        assert published.value(f"{LOGIN}minimum_password_length", org_id="1") == 12
        assert published.value(f"{LOGIN}account_lockout_attempts", org_id="1") == 5

    @pytest.mark.parametrize("missing", [False, True])
    async def test_a_limit_that_is_not_set_reads_zero(
        self, missing, collector, dashboard, published
    ) -> None:
        """The metrics page promises 0 for these four, and the live API answers null."""
        fields = {
            "passwordExpirationDays": "password_expiration_seconds",
            "numDifferentPasswords": "different_passwords_count",
            "accountLockoutAttempts": "account_lockout_attempts",
            "idleTimeoutMinutes": "idle_timeout_seconds",
        }
        body = login_security()
        if missing:
            for field in fields:
                del body[field]
        dashboard.reply("getOrganizationLoginSecurity", body)

        await collector.collect()

        for name in fields.values():
            assert published.value(f"{LOGIN}{name}", org_id="1") == 0

    async def test_an_answer_without_fields_reads_zero(
        self, collector, dashboard, published
    ) -> None:
        """Current behaviour, unconfirmed: a setting the API leaves out reads 0.

        No document says when a field is left out, and the live answer carries them all.
        """
        dashboard.reply("getOrganizationLoginSecurity", {})

        await collector.collect()

        for name in [*SWITCHES.values(), "minimum_password_length"]:
            assert published.value(f"{LOGIN}{name}", org_id="1") == 0


class TestAdmins(ConfigBehaviourTest):
    """getOrganizationAdmins."""

    @pytest.mark.parametrize("method", METHODS)
    @pytest.mark.parametrize("status", ["locked", "ok", "pending", "unverified"])
    async def test_every_documented_group_is_counted(
        self, method, status, collector, dashboard, published
    ) -> None:
        """Admins that share a method and a status are counted together."""
        member = admin(authenticationMethod=method, accountStatus=status)
        dashboard.reply("getOrganizationAdmins", [member, member])

        await collector.collect()

        # The groups with nobody in them read 0.
        found = {
            key: value for key, value in published.series("meraki_org_admins").items() if value
        }
        assert found == {
            frozenset({
                ("org_id", "1"),
                ("authentication_method", method),
                ("account_status", status),
            }): 2
        }

    async def test_groups_and_two_factor_are_counted_separately(
        self, collector, dashboard, published
    ) -> None:
        """Two-factor counts across the groups."""
        dashboard.reply(
            "getOrganizationAdmins",
            [
                admin(twoFactorAuthEnabled=True),
                admin(authenticationMethod="SAML", twoFactorAuthEnabled=True),
                admin(accountStatus="locked"),
                admin(),
            ],
        )

        await collector.collect()

        def count(method: str, status: str) -> float | None:
            return published.value(
                "meraki_org_admins", authentication_method=method, account_status=status
            )

        assert count("Email", "ok") == 2
        assert count("SAML", "ok") == 1
        assert count("Email", "locked") == 1
        assert published.value("meraki_org_admins_two_factor_enabled", org_id="1") == 2

    @pytest.mark.parametrize("field", ["accountStatus", "authenticationMethod"])
    @pytest.mark.parametrize("missing", [False, True])
    async def test_an_admin_without_a_field_is_still_counted(
        self, field, missing, collector, dashboard, published
    ) -> None:
        """The metric is the number of admins, so none may be lost."""
        incomplete = admin(**{field: None})
        if missing:
            del incomplete[field]
        dashboard.reply("getOrganizationAdmins", [admin(), incomplete])

        await collector.collect()

        assert sum(published.series("meraki_org_admins").values()) == 2
        assert published.value("meraki_org_admins_two_factor_enabled", org_id="1") == 0

    @pytest.mark.parametrize("method", METHODS)
    async def test_an_admin_who_changes_group_leaves_the_old_one(
        self, method, collector, dashboard, published
    ) -> None:
        """The metric is a current number, so an accepted invitation is no longer pending."""

        def count(status: str) -> float | None:
            return published.value(
                "meraki_org_admins", authentication_method=method, account_status=status
            )

        member = admin(authenticationMethod=method)
        dashboard.reply("getOrganizationAdmins", [{**member, "accountStatus": "pending"}])
        await collector.collect()
        assert count("pending") == 1
        dashboard.reply("getOrganizationAdmins", [{**member, "accountStatus": "ok"}])
        await collector.collect()

        assert count("ok") == 1
        assert count("pending") == 0

    async def test_no_admins(self, collector, dashboard, published) -> None:
        """An empty list is an answer."""
        dashboard.reply("getOrganizationAdmins", [])

        await collector.collect()

        assert published.value("meraki_org_admins_two_factor_enabled", org_id="1") == 0
        assert sum(published.series("meraki_org_admins").values()) == 0


class TestSaml(ConfigBehaviourTest):
    """getOrganizationSaml and getOrganizationSamlIdps."""

    @pytest.mark.parametrize("idps", [0, 2])
    async def test_providers_are_counted(self, idps, collector, dashboard, published) -> None:
        """Single sign-on can be on before a provider is configured."""
        dashboard.reply("getOrganizationSamlIdps", [{"idpId": str(n)} for n in range(idps)])

        await collector.collect()

        assert published.value("meraki_org_saml_enabled", org_id="1") == 1
        assert published.value("meraki_org_saml_idps", org_id="1") == idps

    async def test_providers_read_zero_while_single_sign_on_is_off(
        self, collector, dashboard, published
    ) -> None:
        """Current behaviour, unconfirmed: the providers are not asked for and read 0.

        The API reference does not say what the provider list answers in this state.
        """
        dashboard.reply("getOrganizationSaml", {"enabled": False})

        await collector.collect()

        assert published.value("meraki_org_saml_enabled", org_id="1") == 0
        assert published.value("meraki_org_saml_idps", org_id="1") == 0
        assert dashboard.sent("getOrganizationSamlIdps") == []


class TestConfigurationChanges(ConfigBehaviourTest):
    """getOrganizationConfigurationChanges."""

    async def test_every_page_of_the_last_day_is_counted(
        self, collector, dashboard, published
    ) -> None:
        """Without a timespan the API answers for 365 days."""
        dashboard.reply(
            "getOrganizationConfigurationChanges",
            pages=[[change(), change()], [change("N_2")]],
            link="prev",
        )

        await collector.collect()

        assert published.value("meraki_org_configuration_changes_count", org_id="1") == 3
        requests = dashboard.sent("getOrganizationConfigurationChanges")
        assert [float(item.query["timespan"]) for item in requests] == [86400, 86400]

    async def test_a_row_without_a_time_is_left_out(self, collector, dashboard, published) -> None:
        """Current behaviour, unconfirmed: the reference gives every row a ``ts``."""
        broken = change()
        del broken["ts"]
        dashboard.reply("getOrganizationConfigurationChanges", [broken, change(), change()])

        await collector.collect()

        assert published.value("meraki_org_configuration_changes_count", org_id="1") == 2

    async def test_no_changes(self, collector, dashboard, published) -> None:
        """An empty change log reads 0, not absent."""
        dashboard.reply("getOrganizationConfigurationChanges", [])

        await collector.collect()

        assert published.value("meraki_org_configuration_changes_count", org_id="1") == 0


class TestNetworkFilter(ConfigBehaviourTest):
    """An operator who excludes a network."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Exclude N_2 by name."""
        monkeypatch.setenv("MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_NAMES", "Dropped")
        return Settings()

    async def test_changes_in_an_excluded_network_are_not_counted(
        self, collector, dashboard, published
    ) -> None:
        """A change to the organisation itself names no network and still counts."""
        dashboard.reply(
            "getOrganizationConfigurationChanges",
            [change("N_1"), change("N_2"), change("N_2"), change("N_2"), change(None)],
        )

        await collector.collect()

        assert published.value("meraki_org_configuration_changes_count", org_id="1") == 2


FAILURES = [
    pytest.param(400, {"errors": ["Bad request"]}, id="400"),
    pytest.param(404, {"errors": ["Not found"]}, id="404"),
    pytest.param(403, {"errors": ["Forbidden"]}, id="403"),
    pytest.param(200, {"errors": ["Internal error"]}, id="exhausted-retries"),
    pytest.param(200, "text", id="wrong-type"),
]


class TestFailures(ConfigBehaviourTest):
    """An operation that fails must say nothing and must not stop the others."""

    @pytest.mark.parametrize("operation", FAMILIES)
    @pytest.mark.parametrize(("status", "body"), FAILURES)
    async def test_a_failed_operation_publishes_nothing_and_spares_the_rest(
        self, operation, status, body, collector, dashboard, published
    ) -> None:
        """Only the family of the failed operation is absent, and the failure is counted."""
        dashboard.reply(operation, body, status=status)

        await collector.collect()

        absent = {name for name, metric in FAMILIES.items() if not published.series(metric)}
        expected = {operation}
        if operation == "getOrganizationSaml":
            # The providers are asked for only when single sign-on is known to be on.
            expected.add("getOrganizationSamlIdps")
        assert absent == expected
        errors = published.series("io_m7kni_exporter_collector_errors_total")
        assert sum(errors.values()) >= 1

    @pytest.mark.parametrize("operation", FAMILIES)
    @pytest.mark.parametrize(("status", "body"), FAILURES)
    async def test_a_later_failure_does_not_change_the_last_value(
        self, operation, status, body, collector, dashboard, published
    ) -> None:
        """A failure is not a measurement of 0."""
        await collector.collect()
        before = published.series(FAMILIES[operation])
        dashboard.reply(operation, body, status=status)
        await collector.collect()

        assert before
        assert published.series(FAMILIES[operation]) == before

    async def test_a_cycle_that_collects_nothing_fails(
        self, collector, dashboard, published
    ) -> None:
        """The success timestamp must not advance when every call failed (#509)."""
        for operation in FAMILIES:
            dashboard.reply(operation, {"errors": ["Forbidden"]}, status=403)

        with pytest.raises(NothingCollectedError):
            await collector.collect()

        assert published.series("io_m7kni_exporter_collector_last_success_timestamp_seconds") == {}

    async def test_a_failed_organisation_list_fails_the_cycle(
        self, collector, dashboard, published
    ) -> None:
        """Without the organisations nothing can be collected (#509)."""
        dashboard.reply("getOrganizations", {"errors": ["Forbidden"]}, status=403)

        with pytest.raises(APIError):
            await collector.collect()

        assert published.series("io_m7kni_exporter_collector_last_success_timestamp_seconds") == {}


class TestOrganisations(ConfigBehaviourTest):
    """Which organisations are collected."""

    async def test_each_organisation_has_its_own_series(
        self, collector, dashboard, published
    ) -> None:
        """One organisation that refuses everything leaves the other complete."""
        dashboard.reply(
            "getOrganizations",
            [{"id": "1", "name": "A"}, {"id": "2", "name": "B"}, {"id": "3", "name": "C"}],
        )
        for operation in FAMILIES:
            dashboard.reply(operation, {"errors": ["Forbidden"]}, status=403, organizationId="2")
        dashboard.reply("getOrganizationSamlIdps", [], organizationId="3")

        await collector.collect()

        for metric in FAMILIES.values():
            assert {dict(key)["org_id"] for key in published.series(metric)} == {"1", "3"}
        assert published.value("meraki_org_saml_idps", org_id="1") == 1
        assert published.value("meraki_org_saml_idps", org_id="3") == 0

    async def test_organisations_are_collected_side_by_side_within_the_limit(
        self, collector, dashboard, rate_limiter
    ) -> None:
        """The number of requests in flight stays within API__CONCURRENCY_LIMIT (F-016)."""
        collector.settings.api.concurrency_limit = 2
        dashboard.reply("getOrganizations", [{"id": str(n), "name": str(n)} for n in range(6)])
        waiting: list[str] = []
        most = 0

        async def acquire(org_id: str | None, endpoint: str) -> float:
            nonlocal most
            waiting.append(endpoint)
            most = max(most, len(waiting))
            await asyncio.sleep(0.005)
            waiting.remove(endpoint)
            return 0.0

        rate_limiter.acquire.side_effect = acquire

        await collector.collect()

        assert most == 2

    async def test_no_organisations(self, collector, dashboard, published) -> None:
        """A key that sees no organisation publishes nothing."""
        dashboard.reply("getOrganizations", [])

        await collector.collect()

        for metric in FAMILIES.values():
            assert published.series(metric) == {}


class TestConfiguredOrganisation(ConfigBehaviourTest):
    """An operator who names the organisation."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Configure organisation 7."""
        monkeypatch.setenv("MERAKI_EXPORTER_MERAKI__ORG_ID", "7")
        return Settings()

    async def test_only_the_configured_organisation_is_collected(
        self, collector, dashboard, published
    ) -> None:
        """The other organisations the key can see are left alone."""
        dashboard.reply("getOrganization", {"id": "7", "name": "Seven"}, organizationId="7")

        await collector.collect()

        for metric in FAMILIES.values():
            assert {dict(key)["org_id"] for key in published.series(metric)} == {"7"}


class TestWithoutInventory(ConfigBehaviourTest):
    """The collector asks for the organisations itself when it has no inventory."""

    @pytest.fixture
    def inventory(self) -> None:
        """Leave the inventory out."""

    async def test_every_visible_organisation_is_collected(
        self, collector, dashboard, published
    ) -> None:
        """No organisation is configured."""
        dashboard.reply("getOrganizations", [{"id": "1", "name": "A"}, {"id": "2", "name": "B"}])

        await collector.collect()

        for metric in FAMILIES.values():
            assert {dict(key)["org_id"] for key in published.series(metric)} == {"1", "2"}

    @pytest.mark.parametrize(
        ("body", "expected"),
        [({"id": "7", "name": "Seven"}, {"7"}), ({"errors": ["retries exhausted"]}, set())],
    )
    async def test_the_configured_organisation_is_checked(
        self, body, expected, collector, dashboard, published
    ) -> None:
        """An error body must not be taken for an organisation (#519)."""
        collector.settings.meraki.org_id = "7"
        dashboard.reply("getOrganization", body, organizationId="7")

        await collector.collect()

        for metric in FAMILIES.values():
            assert {dict(key)["org_id"] for key in published.series(metric)} == expected


class ScheduledConfigTest(ConfigBehaviourTest):
    """The collector with the scheduler that production gives it."""

    @pytest.fixture
    def scheduler(self, collector, settings, rate_limiter) -> EndpointScheduler:
        """Register the collector as the manager does."""
        scheduler = EndpointScheduler(settings, rate_limiter)
        scheduler.register_groups(collector.get_endpoint_groups())
        collector.scheduler = scheduler
        return scheduler

    @staticmethod
    def sent(dashboard: FakeDashboard) -> int:
        """Count the configuration requests."""
        return sum(len(dashboard.sent(operation)) for operation in FAMILIES)


class TestInterval(ScheduledConfigTest):
    """How often the operations are asked."""

    async def test_each_request_is_charged_to_its_organisation_and_operation(
        self, collector, dashboard, rate_limiter
    ) -> None:
        """The rate limiter's own metrics carry these two values as org_id and endpoint."""
        await collector.collect()

        charged = [call.args for call in rate_limiter.acquire.await_args_list]
        assert {item for item in charged if item[1] in FAMILIES} == {
            ("1", operation) for operation in FAMILIES
        }

    async def test_nothing_is_asked_twice_within_the_interval(
        self, collector, scheduler, dashboard, inventory
    ) -> None:
        """Configuration is collected about every 900 seconds, at the cost the solver plans for."""
        dashboard.reply("getOrganizationDevices", [])

        await collector.collect()
        first = self.sent(dashboard)
        await collector.collect()

        assert self.sent(dashboard) == first
        (group,) = collector.get_endpoint_groups()
        assert scheduler.interval_for(group.name) == 900
        assert group.cost_fn(await inventory.get_org_shape("1")) == first

    @pytest.mark.parametrize("failed", [1, len(FAMILIES)])
    async def test_only_a_cycle_that_collects_nothing_is_retried_early(
        self, failed, collector, scheduler, settings, dashboard
    ) -> None:
        """A partial success waits for the interval, a failure for failure_retry_seconds."""
        for operation in list(FAMILIES)[:failed]:
            dashboard.reply(operation, {"errors": ["Forbidden"]}, status=403)

        try:
            await collector.collect()
        except NothingCollectedError:
            pass

        due = scheduler.seconds_until_due([group.name for group in collector.get_endpoint_groups()])
        early = 0 < due <= settings.scheduler.failure_retry_seconds
        assert early == (failed == len(FAMILIES))


class TestStandardProfile(ScheduledConfigTest):
    """The profile that leaves configuration out."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Select priorities 1 to 3."""
        monkeypatch.setenv("MERAKI_EXPORTER_COLLECTORS__PROFILE", "standard")
        return Settings()

    async def test_configuration_is_not_collected(
        self, collector, scheduler, dashboard, published: PublishedMetrics
    ) -> None:
        """Configuration has priority 4."""
        await collector.collect()

        assert self.sent(dashboard) == 0
        for metric in FAMILIES.values():
            assert published.series(metric) == {}


class TestExpiry(ScheduledConfigTest):
    """Series of an organisation that is no longer answered for."""

    @pytest.fixture
    def settings(self, monkeypatch: pytest.MonkeyPatch) -> Settings:
        """Collect every 3000 seconds and keep a series for two intervals."""
        monkeypatch.setenv(
            "MERAKI_EXPORTER_SCHEDULER__GROUP_INTERVAL_OVERRIDES", json.dumps({"config_org": 3000})
        )
        monkeypatch.setenv("MERAKI_EXPORTER_MONITORING__METRIC_TTL_MULTIPLIER", "2")
        return Settings()

    async def test_every_family_expires_after_two_intervals(
        self,
        collector,
        scheduler,
        inventory,
        settings,
        dashboard,
        published,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """METRIC_TTL_MULTIPLIER times the interval, for every metric this collector owns."""
        dashboard.reply("getOrganizationDevices", [])
        scheduler.resolve(await inventory.get_org_shape("1"))
        collector.expiration_manager = manager = MetricExpirationManager(settings)
        now = 1_000_000.0
        monkeypatch.setattr(metric_expiration, "time", SimpleNamespace(time=lambda: now))

        def series() -> dict[str, Any]:
            return {name: found for name in ALL if (found := published.series(name))}

        await collector.collect()
        collected = series()
        assert set(collected) == ALL
        now += 5900
        await manager._cleanup_expired_metrics()
        assert series() == collected
        now += 200
        await manager._cleanup_expired_metrics()
        assert series() == {}
