"""MX Firewall & Security Policy collector."""

from __future__ import annotations

import math
import time
import zlib
from typing import TYPE_CHECKING, Any

from meraki.exceptions import APIError

from ...core.api_facade import facade_for
from ...core.constants.metrics_constants import MXMetricName
from ...core.domain_models import (
    ApplianceContentFiltering,
    ApplianceFirewallRules,
    ApplianceOneToManyNatRules,
    ApplianceOneToOneNatRules,
    AppliancePortForwardingRules,
    ApplianceSecurityEvent,
    ApplianceSecurityIntrusionSettings,
    ApplianceSecurityMalwareSettings,
    ApplianceSettings,
    ApplianceStaticRoute,
    ApplianceVlan,
)
from ...core.error_handling import ErrorCategory, validate_response_format, with_error_handling
from ...core.logging import get_logger
from ...core.logging_decorators import log_api_call
from ...core.metrics import LabelName, create_labels
from ...core.scheduler import EndpointGroupName
from ..subcollector_mixin import SubCollectorMixin

if TYPE_CHECKING:
    from collections.abc import Sequence

    from meraki import DashboardAPI

    from ...core.config import Settings

logger = get_logger(__name__)


class MXFirewallCollector(SubCollectorMixin):
    """Collector for MX firewall rules and security policy metrics.

    Collects L3 and L7 firewall rule counts per network, plus the default
    policy setting for each appliance network. Firewall configuration changes
    infrequently, so this fan-out targets the ``mx_firewall_config`` group's
    solved interval (900s floor), but ``collect_for_network`` is actually
    dispatched every ``DeviceCollector`` cycle by
    ``_collect_mx_specific_metrics`` — there is no separate scheduling loop for
    this fan-out. That cadence is therefore self-enforced inside
    ``collect_for_network`` via
    ``_should_collect_firewall_rules``/``_mark_firewall_rules_collected``, keyed
    on the ``mx_firewall_config`` group's solved interval (see F-085).
    """

    def __init__(self, parent: Any) -> None:
        """Initialize MX firewall collector.

        Parameters
        ----------
        parent : Any
            Parent collector instance (MXCollector) that exposes
            ``_create_gauge``, ``_set_metric``, ``api``, and ``settings``.

        """
        self.parent = parent
        self.api: DashboardAPI = parent.api
        self.settings: Settings = parent.settings
        # Tracks the last time firewall rules were collected per network_id so the
        # mx_firewall_config cadence can be enforced even though collect_for_network
        # is dispatched every DeviceCollector cycle (see F-085).
        self._last_firewall_collection: dict[str, float] = {}
        # Phase 4 (#285/#288/#289): per-network throttles for the three NEW
        # config-drift endpoint groups, mirroring _last_firewall_collection above.
        # Each is a genuinely independent per-network fan-out (collect_for_network
        # is invoked once per appliance network per MEDIUM-tier cycle), so a
        # group-global _should_run_group/_mark_group_ran gate would collect only
        # the first network dispatched and skip every other network in the org
        # for the rest of the cycle -- exactly the bug _last_firewall_collection
        # already avoids for the firewall-rules group above.
        self._last_security_config_collection: dict[str, float] = {}
        self._last_nat_config_collection: dict[str, float] = {}
        self._last_vlan_config_collection: dict[str, float] = {}
        # Keys emitted since the last successful attribution pass, per org (#992).
        # A key absent from the next successful window is written once as 0 so a burst
        # is not re-exported for a second window.
        self._seen_security_event_types: dict[str, set[str]] = {}
        self._seen_security_events_by_network: dict[str, set[tuple[str, str, str, str]]] = {}
        self._last_appliance_settings_collection: dict[str, float] = {}
        self._deployment_modes: dict[str, str] = {}
        self._initialize_metrics()

    def _should_collect_firewall_rules(self, network_id: str) -> bool:
        """Return whether enough time has elapsed to (re)collect firewall rules.

        Mirrors the ``_should_collect_packet_stats``/``_mark_packet_stats_collected``
        throttle pattern in ``ms.py``. The interval is read from the
        ``mx_firewall_config`` endpoint group's solved interval (#617, floor
        900s), so the adaptive scheduler can stretch it; this collector is
        invoked every ``DeviceCollector`` cycle by
        ``_collect_mx_specific_metrics``.
        """
        if not self.parent._group_enabled(EndpointGroupName.MX_FIREWALL_CONFIG):
            return False
        interval = float(self.parent._group_interval(EndpointGroupName.MX_FIREWALL_CONFIG))
        if interval <= 0:
            return True
        last = self._last_firewall_collection.get(network_id, 0.0)
        return (time.time() - last) >= interval

    def _mark_firewall_rules_collected(self, network_id: str) -> None:
        """Record that firewall rules were just collected for this network."""
        self._last_firewall_collection[network_id] = self._collected_at(
            self._last_firewall_collection, network_id, EndpointGroupName.MX_FIREWALL_CONFIG
        )

    def _collected_at(
        self, stamps: dict[str, float], network_id: str, group: EndpointGroupName
    ) -> float:
        """Timestamp to record for a collection: now, backdated on a network's first one.

        All networks are first collected in one cycle and would then fall due
        together every interval. A stable per-network fraction of the interval
        spreads them; backdating keeps every gap within one interval (TTL-safe).
        """
        now = time.time()
        if network_id in stamps:
            return now
        interval = float(self.parent._group_interval(group))
        if not (interval > 0 and math.isfinite(interval)):
            return now
        fraction = zlib.crc32(f"{group}:{network_id}".encode()) / 2**32
        return now - fraction * interval

    def _should_collect_security_config(self, network_id: str) -> bool:
        """Return whether the mx_security_config group is due for this network (#285)."""
        if not self.parent._group_enabled(EndpointGroupName.MX_SECURITY_CONFIG):
            return False
        interval = float(self.parent._group_interval(EndpointGroupName.MX_SECURITY_CONFIG))
        if interval <= 0:
            return True
        last = self._last_security_config_collection.get(network_id, 0.0)
        return (time.time() - last) >= interval

    def _mark_security_config_collected(self, network_id: str) -> None:
        """Record that security config was just collected for this network."""
        self._last_security_config_collection[network_id] = self._collected_at(
            self._last_security_config_collection, network_id, EndpointGroupName.MX_SECURITY_CONFIG
        )

    def _should_collect_nat_config(self, network_id: str) -> bool:
        """Return whether the mx_nat_config group is due for this network (#288)."""
        if not self.parent._group_enabled(EndpointGroupName.MX_NAT_CONFIG):
            return False
        interval = float(self.parent._group_interval(EndpointGroupName.MX_NAT_CONFIG))
        if interval <= 0:
            return True
        last = self._last_nat_config_collection.get(network_id, 0.0)
        return (time.time() - last) >= interval

    def _mark_nat_config_collected(self, network_id: str) -> None:
        """Record that NAT config was just collected for this network."""
        self._last_nat_config_collection[network_id] = self._collected_at(
            self._last_nat_config_collection, network_id, EndpointGroupName.MX_NAT_CONFIG
        )

    def _should_collect_vlan_config(self, network_id: str) -> bool:
        """Return whether the mx_vlan_config group is due for this network (#289)."""
        if not self.parent._group_enabled(EndpointGroupName.MX_VLAN_CONFIG):
            return False
        interval = float(self.parent._group_interval(EndpointGroupName.MX_VLAN_CONFIG))
        if interval <= 0:
            return True
        last = self._last_vlan_config_collection.get(network_id, 0.0)
        return (time.time() - last) >= interval

    def _mark_vlan_config_collected(self, network_id: str) -> None:
        """Record that VLAN/static-route config was just collected for this network."""
        self._last_vlan_config_collection[network_id] = self._collected_at(
            self._last_vlan_config_collection, network_id, EndpointGroupName.MX_VLAN_CONFIG
        )

    def _mark_answered(
        self, group: EndpointGroupName, failures: Sequence[ErrorCategory | None]
    ) -> None:
        """Record a successful fetch of the group when at least one request was answered.

        A 402 or 404 is an answer: there is nothing to ask for.
        """
        if any(f in {None, ErrorCategory.API_NOT_AVAILABLE} for f in failures):
            self.parent._mark_group_ran(group)

    async def _deployment_mode(self, network_id: str) -> str | None:
        """Return the network's appliance deploymentMode, refreshed per mx_appliance_settings.

        A failed fetch keeps the last known mode (``None`` if never read), so the
        VLAN/static-route and malware calls fall back to being attempted.
        """
        interval = float(self.parent._group_interval(EndpointGroupName.MX_APPLIANCE_SETTINGS))
        last = self._last_appliance_settings_collection.get(network_id)
        if last is not None and (time.time() - last) < interval:
            return self._deployment_modes.get(network_id)
        self._last_appliance_settings_collection[network_id] = time.time()

        try:
            response = await facade_for(self).call(
                "getNetworkApplianceSettings",
                self.api.appliance.getNetworkApplianceSettings,
                network_id,
            )
            data = validate_response_format(
                response,
                expected_type=dict,
                operation="getNetworkApplianceSettings",
            )
            mode = ApplianceSettings.model_validate(data).deploymentMode
        except Exception as e:
            # Any failed read (API error, exhausted 429, timeout, bad body shape)
            # keeps the last known mode so the VLAN/static-route calls are still
            # attempted. Clear the window so the next VLAN pass retries the read
            # instead of waiting out the 24h interval. Log the type only: an
            # exception message can carry request detail.
            self._last_appliance_settings_collection.pop(network_id, None)
            logger.debug(
                "Appliance settings unavailable; using last known mode",
                network_id=network_id,
                status=getattr(e, "status", None),
                error_type=type(e).__name__,
            )
            return self._deployment_modes.get(network_id)
        self.parent._mark_group_ran(EndpointGroupName.MX_APPLIANCE_SETTINGS)
        if mode:
            self._deployment_modes[network_id] = mode
        return self._deployment_modes.get(network_id)

    def _initialize_metrics(self) -> None:
        """Initialize firewall-related Prometheus gauge metrics."""
        self._firewall_rules_total = self.parent._create_gauge(
            MXMetricName.MX_FIREWALL_RULES,
            "Number of user-defined firewall rules by type (excludes default rule)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.RULE_TYPE,
            ],
        )
        self._firewall_default_policy = self.parent._create_gauge(
            MXMetricName.MX_FIREWALL_DEFAULT_POLICY,
            "Firewall default policy for L3 rules (1=allow, 0=deny)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
            ],
        )
        self._security_events_count = self.parent._create_gauge(
            MXMetricName.MX_SECURITY_EVENTS_COUNT,
            "Security events by type in the current collection window (not a monotonic total)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.EVENT_TYPE,
            ],
        )
        self._security_events_by_network_count = self.parent._create_gauge(
            MXMetricName.MX_SECURITY_EVENTS_BY_NETWORK_COUNT,
            "Security events per appliance network by type, IPS outcome (blocked) and priority "
            "in the current collection window (not a monotonic total)",
            labelnames=[
                LabelName.ORG_ID,
                LabelName.NETWORK_ID,
                LabelName.EVENT_TYPE,
                LabelName.BLOCKED,
                LabelName.PRIORITY,
            ],
        )

        # Phase 4 (#285): content filtering + malware + IDS/IPS config drift.
        network_labels = [LabelName.ORG_ID, LabelName.NETWORK_ID]
        self._content_filtering_blocked_categories = self.parent._create_gauge(
            MXMetricName.MX_CONTENT_FILTERING_BLOCKED_CATEGORIES,
            "Number of blocked URL categories configured for content filtering",
            labelnames=network_labels,
        )
        self._content_filtering_blocked_url_patterns = self.parent._create_gauge(
            MXMetricName.MX_CONTENT_FILTERING_BLOCKED_URL_PATTERNS,
            "Number of blocked URL patterns configured for content filtering",
            labelnames=network_labels,
        )
        self._content_filtering_allowed_url_patterns = self.parent._create_gauge(
            MXMetricName.MX_CONTENT_FILTERING_ALLOWED_URL_PATTERNS,
            "Number of allowed URL patterns configured for content filtering",
            labelnames=network_labels,
        )
        self._malware_protection_enabled = self.parent._create_gauge(
            MXMetricName.MX_MALWARE_PROTECTION_ENABLED,
            "Advanced Malware Protection enablement (1=enabled, 0=disabled)",
            labelnames=network_labels,
        )
        self._malware_allowed_urls = self.parent._create_gauge(
            MXMetricName.MX_MALWARE_ALLOWED_URLS,
            "Number of URLs excluded from Advanced Malware Protection scanning",
            labelnames=network_labels,
        )
        self._malware_allowed_files = self.parent._create_gauge(
            MXMetricName.MX_MALWARE_ALLOWED_FILES,
            "Number of files excluded from Advanced Malware Protection scanning",
            labelnames=network_labels,
        )
        self._ids_mode = self.parent._create_gauge(
            MXMetricName.MX_IDS_MODE,
            "IDS/IPS mode one-hot indicator (1=active mode for this network)",
            labelnames=[*network_labels, LabelName.MODE],
        )
        self._ids_ruleset = self.parent._create_gauge(
            MXMetricName.MX_IDS_RULESET,
            "IDS/IPS ruleset one-hot indicator (1=active ruleset for this network)",
            labelnames=[*network_labels, LabelName.RULESET],
        )

        # Phase 4 (#288): port-forwarding / NAT rule counts.
        self._port_forwarding_rules = self.parent._create_gauge(
            MXMetricName.MX_PORT_FORWARDING_RULES,
            "Number of port forwarding rules configured for a network",
            labelnames=network_labels,
        )
        self._nat_rules = self.parent._create_gauge(
            MXMetricName.MX_NAT_RULES,
            "Number of NAT rules configured for a network by type",
            labelnames=[*network_labels, LabelName.NAT_TYPE],
        )

        # Phase 4 (#289): VLAN + static-route counts.
        self._vlans_total = self.parent._create_gauge(
            MXMetricName.MX_VLANS,
            "Number of VLANs configured for a network",
            labelnames=network_labels,
        )
        self._static_routes_total = self.parent._create_gauge(
            MXMetricName.MX_STATIC_ROUTES,
            "Total number of static routes configured for a network",
            labelnames=network_labels,
        )
        self._static_routes_enabled = self.parent._create_gauge(
            MXMetricName.MX_STATIC_ROUTES_ENABLED,
            "Number of enabled static routes configured for a network",
            labelnames=network_labels,
        )

    async def collect_for_network(
        self,
        org_id: str,
        org_name: str,
        network_id: str,
        network_name: str,
        *,
        vmx_only: bool = False,
    ) -> None:
        """Collect firewall rules, security, NAT and VLAN config for one network.

        Awaits four independent config families in order: firewall rules,
        security config, NAT config and VLAN config. Each carries its own
        error boundary, so a failure in one never blocks the others.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.
        network_id : str
            Network ID for the appliance network.
        network_name : str
            Human-readable network name.
        vmx_only : bool
            Whether all known appliances on the network are virtual MXs.

        """
        # Phase 4 (#285/#288/#289): each family is independently gated/decorated
        # (own per-network throttle + own error boundary), including the firewall
        # rules, so a failure in one config-drift domain never blocks the others
        # for this network/cycle.
        await self.collect_firewall_rules(org_id, network_id)
        await self.collect_security_config(org_id, network_id, vmx_only=vmx_only)
        await self.collect_nat_config(org_id, network_id)
        await self.collect_vlan_config(org_id, network_id)

    async def collect_firewall_rules(self, org_id: str, network_id: str) -> None:
        """Collect firewall rule counts and default policy for a single network.

        Fetches L3 and L7 firewall rules for the given appliance network.
        When the L3 list ends with the "Default rule", that rule gives the
        default policy and is excluded from the user-defined rule count.

        Parameters
        ----------
        org_id : str
            Organization ID.
        network_id : str
            Network ID for the appliance network.

        """
        if self._should_collect_firewall_rules(network_id):
            base_labels = {
                LabelName.ORG_ID: org_id,
                LabelName.NETWORK_ID: network_id,
            }
            ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MX_FIREWALL_CONFIG)

            # Each request gives None, or the category of its failure, and fails on its own.
            failures = [
                await self._collect_l3_rules(org_id, network_id, base_labels, ttl_seconds),
                await self._collect_l7_rules(org_id, network_id, base_labels, ttl_seconds),
            ]
            self._mark_answered(EndpointGroupName.MX_FIREWALL_CONFIG, failures)
            if not any(failures):
                self._mark_firewall_rules_collected(network_id)
        else:
            logger.debug(
                "Skipping firewall rules collection (group interval not yet elapsed)",
                org_id=org_id,
                network_id=network_id,
                interval_seconds=self.parent._group_interval(EndpointGroupName.MX_FIREWALL_CONFIG),
            )

    @log_api_call("getNetworkApplianceFirewallL3FirewallRules")
    @with_error_handling(
        operation="Collect MX L3 firewall rules",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_l3_rules(
        self,
        org_id: str,
        network_id: str,
        base_labels: dict[LabelName, str],
        ttl_seconds: float | None,
    ) -> ErrorCategory | None:
        """Collect the L3 rule count and default policy of a network."""
        # L3 rules. Wrap in validate_response_format so an SDK exhausted-retry
        # error shape (a dict with an "errors" key) raises instead of silently
        # yielding empty rules and emitting a false-zero rule count (F-034).
        l3_response = await facade_for(self).call(
            "getNetworkApplianceFirewallL3FirewallRules",
            self.api.appliance.getNetworkApplianceFirewallL3FirewallRules,
            network_id,
        )
        l3_data = validate_response_format(
            l3_response,
            expected_type=dict,
            operation="getNetworkApplianceFirewallL3FirewallRules",
        )
        l3_rules = ApplianceFirewallRules.model_validate(l3_data).rules

        # The built-in default rule is not a user rule, and may be missing from the list.
        user_l3_rules = [r for r in l3_rules if r.comment != "Default rule"]

        self.parent._set_metric(
            self._firewall_rules_total,
            {**base_labels, LabelName.RULE_TYPE: "L3"},
            float(len(user_l3_rules)),
            ttl_seconds=ttl_seconds,
        )

        # Without a default rule at the end the default policy is not known.
        if l3_rules and l3_rules[-1].comment == "Default rule" and l3_rules[-1].policy:
            self.parent._set_metric(
                self._firewall_default_policy,
                base_labels,
                1.0 if l3_rules[-1].policy == "allow" else 0.0,
                ttl_seconds=ttl_seconds,
            )

    @log_api_call("getNetworkApplianceFirewallL7FirewallRules")
    @with_error_handling(
        operation="Collect MX L7 firewall rules",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_l7_rules(
        self,
        org_id: str,
        network_id: str,
        base_labels: dict[LabelName, str],
        ttl_seconds: float | None,
    ) -> ErrorCategory | None:
        """Collect the L7 rule count of a network."""
        # L7 rules (same error-shape normalization as L3)
        l7_response = await facade_for(self).call(
            "getNetworkApplianceFirewallL7FirewallRules",
            self.api.appliance.getNetworkApplianceFirewallL7FirewallRules,
            network_id,
        )
        l7_data = validate_response_format(
            l7_response,
            expected_type=dict,
            operation="getNetworkApplianceFirewallL7FirewallRules",
        )
        l7_rules = ApplianceFirewallRules.model_validate(l7_data).rules

        self.parent._set_metric(
            self._firewall_rules_total,
            {**base_labels, LabelName.RULE_TYPE: "L7"},
            float(len(l7_rules)),
            ttl_seconds=ttl_seconds,
        )

    async def collect_security_config(
        self, org_id: str, network_id: str, *, vmx_only: bool = False
    ) -> None:
        """Collect content-filtering, malware, and IDS/IPS config drift (#285).

        Fetches three per-network config endpoints: content filtering, Advanced
        Malware Protection (AMP), and IDS/IPS (intrusion). Malware/intrusion
        return HTTP 400/404 when the network's org lacks an Advanced Security
        license -- that condition is caught locally and debug-logged, not raised,
        so a missing license on one sub-call never blocks the others. Malware is
        not requested for a passthrough vMX, which answers 400 "AMP is not
        supported by this network" even with IDS/IPS and traffic analysis enabled.

        Parameters
        ----------
        org_id : str
            Organization ID.
        network_id : str
            Network ID for the appliance network.
        vmx_only : bool
            Whether all known appliances on the network are virtual MXs.

        """
        if not self._should_collect_security_config(network_id):
            logger.debug(
                "Skipping security config collection (mx_security_config cadence not yet elapsed)",
                org_id=org_id,
                network_id=network_id,
            )
            return

        base_labels = {
            LabelName.ORG_ID: org_id,
            LabelName.NETWORK_ID: network_id,
        }
        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MX_SECURITY_CONFIG)

        failures = [
            await self._collect_content_filtering(org_id, network_id, base_labels, ttl_seconds)
        ]
        if vmx_only and await self._deployment_mode(network_id) == "passthrough":
            logger.debug(
                "Skipping malware protection (vMX in passthrough mode)",
                org_id=org_id,
                network_id=network_id,
            )
        else:
            failures.append(
                await self._collect_malware_settings(org_id, network_id, base_labels, ttl_seconds)
            )

        failures.append(
            await self._collect_intrusion_settings(org_id, network_id, base_labels, ttl_seconds)
        )

        self._mark_answered(EndpointGroupName.MX_SECURITY_CONFIG, failures)
        if not any(failures):
            self._mark_security_config_collected(network_id)

    @log_api_call("getNetworkApplianceContentFiltering")
    @with_error_handling(
        operation="Collect MX content filtering settings",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_content_filtering(
        self,
        org_id: str,
        network_id: str,
        base_labels: dict[LabelName, str],
        ttl_seconds: float | None,
    ) -> ErrorCategory | None:
        """Collect the content filtering list sizes of a network."""
        # Content filtering. The 400/404 handler mirrors the malware and intrusion
        # handlers below; whether this endpoint ever refuses is unconfirmed.
        try:
            cf_response = await facade_for(self).call(
                "getNetworkApplianceContentFiltering",
                self.api.appliance.getNetworkApplianceContentFiltering,
                network_id,
            )
            cf_data = validate_response_format(
                cf_response,
                expected_type=dict,
                operation="getNetworkApplianceContentFiltering",
            )
            content_filtering = ApplianceContentFiltering.model_validate(cf_data)
            self.parent._set_metric(
                self._content_filtering_blocked_categories,
                base_labels,
                float(len(content_filtering.blockedUrlCategories)),
                ttl_seconds=ttl_seconds,
            )
            self.parent._set_metric(
                self._content_filtering_blocked_url_patterns,
                base_labels,
                float(len(content_filtering.blockedUrlPatterns)),
                ttl_seconds=ttl_seconds,
            )
            self.parent._set_metric(
                self._content_filtering_allowed_url_patterns,
                base_labels,
                float(len(content_filtering.allowedUrlPatterns)),
                ttl_seconds=ttl_seconds,
            )
        except APIError as e:
            if e.status in {400, 404}:
                logger.debug(
                    "Content filtering not available",
                    org_id=org_id,
                    network_id=network_id,
                    status=e.status,
                )
            else:
                raise

    @log_api_call("getNetworkApplianceSecurityIntrusion")
    @with_error_handling(
        operation="Collect MX intrusion settings",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_intrusion_settings(
        self,
        org_id: str,
        network_id: str,
        base_labels: dict[LabelName, str],
        ttl_seconds: float | None,
    ) -> ErrorCategory | None:
        """Collect the IDS/IPS mode and ruleset of a network."""
        # IDS/IPS (intrusion) -- 400/404 without an Advanced Security license.
        try:
            intrusion_response = await facade_for(self).call(
                "getNetworkApplianceSecurityIntrusion",
                self.api.appliance.getNetworkApplianceSecurityIntrusion,
                network_id,
            )
            intrusion_data = validate_response_format(
                intrusion_response,
                expected_type=dict,
                operation="getNetworkApplianceSecurityIntrusion",
            )
            intrusion = ApplianceSecurityIntrusionSettings.model_validate(intrusion_data)
            if intrusion.mode:
                labels = {**base_labels, LabelName.MODE: intrusion.mode}
                self.parent._set_metric(self._ids_mode, labels, 1, ttl_seconds=ttl_seconds)
                self.parent._expire_absent_series(self._ids_mode, (network_id,), [labels])
            if intrusion.idsRulesets:
                labels = {**base_labels, LabelName.RULESET: intrusion.idsRulesets}
                self.parent._set_metric(self._ids_ruleset, labels, 1, ttl_seconds=ttl_seconds)
                self.parent._expire_absent_series(self._ids_ruleset, (network_id,), [labels])
        except APIError as e:
            if e.status in {400, 404}:
                logger.debug(
                    "IDS/IPS not available (no Advanced Security license)",
                    org_id=org_id,
                    network_id=network_id,
                    status=e.status,
                )
            else:
                raise

    @log_api_call("getNetworkApplianceSecurityMalware")
    @with_error_handling(
        operation="Collect MX malware protection settings",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_malware_settings(
        self,
        org_id: str,
        network_id: str,
        base_labels: dict[LabelName, str],
        ttl_seconds: float | None,
    ) -> ErrorCategory | None:
        """Collect Advanced Malware Protection settings; 400/404 without an Advanced Security license."""
        try:
            malware_response = await facade_for(self).call(
                "getNetworkApplianceSecurityMalware",
                self.api.appliance.getNetworkApplianceSecurityMalware,
                network_id,
            )
            malware_data = validate_response_format(
                malware_response,
                expected_type=dict,
                operation="getNetworkApplianceSecurityMalware",
            )
            malware = ApplianceSecurityMalwareSettings.model_validate(malware_data)
            if malware.mode:
                self.parent._set_metric(
                    self._malware_protection_enabled,
                    base_labels,
                    1.0 if malware.mode == "enabled" else 0.0,
                    ttl_seconds=ttl_seconds,
                )
            self.parent._set_metric(
                self._malware_allowed_urls,
                base_labels,
                float(len(malware.allowedUrls)),
                ttl_seconds=ttl_seconds,
            )
            self.parent._set_metric(
                self._malware_allowed_files,
                base_labels,
                float(len(malware.allowedFiles)),
                ttl_seconds=ttl_seconds,
            )
        except APIError as e:
            if e.status in {400, 404}:
                logger.debug(
                    "Malware protection not available (no Advanced Security license)",
                    org_id=org_id,
                    network_id=network_id,
                    status=e.status,
                )
            else:
                raise

    async def collect_nat_config(self, org_id: str, network_id: str) -> None:
        """Collect port-forwarding and NAT rule counts for a network (#288).

        Empty rule arrays are a normal, expected response (no port-forwarding
        or NAT rules configured) and are emitted as a count of 0, not skipped.

        Parameters
        ----------
        org_id : str
            Organization ID.
        network_id : str
            Network ID for the appliance network.

        """
        if not self._should_collect_nat_config(network_id):
            logger.debug(
                "Skipping NAT config collection (mx_nat_config cadence not yet elapsed)",
                org_id=org_id,
                network_id=network_id,
            )
            return

        base_labels = {
            LabelName.ORG_ID: org_id,
            LabelName.NETWORK_ID: network_id,
        }
        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MX_NAT_CONFIG)

        failures = [
            await self._collect_port_forwarding(org_id, network_id, base_labels, ttl_seconds),
            await self._collect_one_to_one_nat(org_id, network_id, base_labels, ttl_seconds),
            await self._collect_one_to_many_nat(org_id, network_id, base_labels, ttl_seconds),
        ]
        self._mark_answered(EndpointGroupName.MX_NAT_CONFIG, failures)
        if not any(failures):
            self._mark_nat_config_collected(network_id)

    @log_api_call("getNetworkApplianceFirewallPortForwardingRules")
    @with_error_handling(
        operation="Collect MX port forwarding rules",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_port_forwarding(
        self,
        org_id: str,
        network_id: str,
        base_labels: dict[LabelName, str],
        ttl_seconds: float | None,
    ) -> ErrorCategory | None:
        """Collect the port forwarding rule count of a network."""
        pf_response = await facade_for(self).call(
            "getNetworkApplianceFirewallPortForwardingRules",
            self.api.appliance.getNetworkApplianceFirewallPortForwardingRules,
            network_id,
        )
        pf_data = validate_response_format(
            pf_response,
            expected_type=dict,
            operation="getNetworkApplianceFirewallPortForwardingRules",
        )
        port_forwarding = AppliancePortForwardingRules.model_validate(pf_data)
        self.parent._set_metric(
            self._port_forwarding_rules,
            base_labels,
            float(len(port_forwarding.rules)),
            ttl_seconds=ttl_seconds,
        )

    @log_api_call("getNetworkApplianceFirewallOneToOneNatRules")
    @with_error_handling(
        operation="Collect MX 1:1 NAT rules",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_one_to_one_nat(
        self,
        org_id: str,
        network_id: str,
        base_labels: dict[LabelName, str],
        ttl_seconds: float | None,
    ) -> ErrorCategory | None:
        """Collect the 1:1 NAT rule count of a network."""
        one_to_one_response = await facade_for(self).call(
            "getNetworkApplianceFirewallOneToOneNatRules",
            self.api.appliance.getNetworkApplianceFirewallOneToOneNatRules,
            network_id,
        )
        one_to_one_data = validate_response_format(
            one_to_one_response,
            expected_type=dict,
            operation="getNetworkApplianceFirewallOneToOneNatRules",
        )
        one_to_one = ApplianceOneToOneNatRules.model_validate(one_to_one_data)
        self.parent._set_metric(
            self._nat_rules,
            {**base_labels, LabelName.NAT_TYPE: "1:1"},
            float(len(one_to_one.rules)),
            ttl_seconds=ttl_seconds,
        )

    @log_api_call("getNetworkApplianceFirewallOneToManyNatRules")
    @with_error_handling(
        operation="Collect MX 1:many NAT rules",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_one_to_many_nat(
        self,
        org_id: str,
        network_id: str,
        base_labels: dict[LabelName, str],
        ttl_seconds: float | None,
    ) -> ErrorCategory | None:
        """Collect the 1:many NAT rule count of a network."""
        one_to_many_response = await facade_for(self).call(
            "getNetworkApplianceFirewallOneToManyNatRules",
            self.api.appliance.getNetworkApplianceFirewallOneToManyNatRules,
            network_id,
        )
        one_to_many_data = validate_response_format(
            one_to_many_response,
            expected_type=dict,
            operation="getNetworkApplianceFirewallOneToManyNatRules",
        )
        one_to_many = ApplianceOneToManyNatRules.model_validate(one_to_many_data)
        self.parent._set_metric(
            self._nat_rules,
            {**base_labels, LabelName.NAT_TYPE: "1:many"},
            float(len(one_to_many.rules)),
            ttl_seconds=ttl_seconds,
        )

    async def collect_vlan_config(self, org_id: str, network_id: str) -> None:
        """Collect VLAN and static-route counts for a network (#289).

        ``getNetworkApplianceVlans`` returns HTTP 400 when VLANs are not
        enabled for the network (single-LAN mode) -- that is caught locally
        and debug-logged, not raised, so the static-route counts below are
        still collected. Both endpoints return HTTP 400 for a network that is
        not in routed (NAT) mode, such as a passthrough or VPN-concentrator
        appliance; that is debug-logged too. Only aggregate counts are
        emitted, never per-VLAN or per-route series (unbounded cardinality).

        Parameters
        ----------
        org_id : str
            Organization ID.
        network_id : str
            Network ID for the appliance network.

        """
        if not self._should_collect_vlan_config(network_id):
            logger.debug(
                "Skipping VLAN config collection (mx_vlan_config cadence not yet elapsed)",
                org_id=org_id,
                network_id=network_id,
            )
            return
        # Count the attempt before awaiting the SDK calls. Unsupported networks
        # and transient failures otherwise retry on every device collection cycle.
        self._mark_vlan_config_collected(network_id)

        if await self._deployment_mode(network_id) == "passthrough":
            logger.debug(
                "Skipping VLAN config collection (appliance in passthrough mode)",
                org_id=org_id,
                network_id=network_id,
            )
            return

        base_labels = {
            LabelName.ORG_ID: org_id,
            LabelName.NETWORK_ID: network_id,
        }
        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MX_VLAN_CONFIG)

        failures = [
            await self._collect_vlans(org_id, network_id, base_labels, ttl_seconds),
            await self._collect_static_routes(org_id, network_id, base_labels, ttl_seconds),
        ]
        self._mark_answered(EndpointGroupName.MX_VLAN_CONFIG, failures)

    @log_api_call("getNetworkApplianceVlans")
    @with_error_handling(
        operation="Collect MX VLANs",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_vlans(
        self,
        org_id: str,
        network_id: str,
        base_labels: dict[LabelName, str],
        ttl_seconds: float | None,
    ) -> ErrorCategory | None:
        """Collect the VLAN count of a network."""
        try:
            vlans_response = await facade_for(self).call(
                "getNetworkApplianceVlans",
                self.api.appliance.getNetworkApplianceVlans,
                network_id,
            )
            vlans_data = validate_response_format(
                vlans_response,
                expected_type=list,
                operation="getNetworkApplianceVlans",
            )
            vlans = [ApplianceVlan.model_validate(v) for v in vlans_data]
            self.parent._set_metric(
                self._vlans_total,
                base_labels,
                float(len(vlans)),
                ttl_seconds=ttl_seconds,
            )
        except APIError as e:
            if e.status in {400, 404}:
                logger.debug(
                    "VLANs not enabled for this network (single-LAN mode)",
                    org_id=org_id,
                    network_id=network_id,
                    status=e.status,
                )
            else:
                raise

    @log_api_call("getNetworkApplianceStaticRoutes")
    @with_error_handling(
        operation="Collect MX static routes",
        continue_on_error=True,
        return_error_category=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def _collect_static_routes(
        self,
        org_id: str,
        network_id: str,
        base_labels: dict[LabelName, str],
        ttl_seconds: float | None,
    ) -> ErrorCategory | None:
        """Collect the static route counts of a network."""
        try:
            routes_response = await facade_for(self).call(
                "getNetworkApplianceStaticRoutes",
                self.api.appliance.getNetworkApplianceStaticRoutes,
                network_id,
            )
        except APIError as e:
            if e.status in {400, 404}:
                logger.debug(
                    "Static routes unavailable for this network (not in routed mode)",
                    org_id=org_id,
                    network_id=network_id,
                    status=e.status,
                )
                return None
            raise
        routes_data = validate_response_format(
            routes_response,
            expected_type=list,
            operation="getNetworkApplianceStaticRoutes",
        )
        routes = [ApplianceStaticRoute.model_validate(r) for r in routes_data]
        self.parent._set_metric(
            self._static_routes_total,
            base_labels,
            float(len(routes)),
            ttl_seconds=ttl_seconds,
        )
        self.parent._set_metric(
            self._static_routes_enabled,
            base_labels,
            float(sum(1 for r in routes if r.enabled)),
            ttl_seconds=ttl_seconds,
        )

    async def _appliance_network_by_mac(self, org_id: str) -> dict[str, str] | None:
        """Map lower-case device MAC to network ID from the cached org device inventory.

        Returns None when the inventory read failed, so the caller can tell "no
        attribution available" from "no devices" and avoid writing a zero for keys it
        simply could not resolve this pass (#992, F-015).
        """
        try:
            devices = await self.parent.inventory.get_devices(org_id, unfiltered=True)
        except Exception as e:
            # The org-wide count does not need the device map: degrade to no
            # per-network attribution rather than losing the whole cycle.
            logger.warning(
                "Device inventory unavailable; security events not attributed per network",
                org_id=org_id,
                error_type=type(e).__name__,
            )
            return None
        return {
            str(d["mac"]).lower(): str(d["networkId"])
            for d in devices
            if d.get("mac") and d.get("networkId")
        }

    @log_api_call("getOrganizationApplianceSecurityEvents")
    @with_error_handling(
        operation="Collect MX security events",
        continue_on_error=True,
        error_category=ErrorCategory.API_CLIENT_ERROR,
    )
    async def collect_org_security_events(self, org_id: str, org_name: str) -> None:
        """Collect aggregated MX security event counts for an organization.

        Fetches org-wide IDS/IPS and AMP security events (``getOrganizationApplianceSecurityEvents``)
        in a single call per organization and aggregates the count of events by ``eventType``
        (e.g. "IDS Alert", "File Scanned") over the current collection window.

        The same events are also counted per appliance network, split by ``blocked`` (IPS
        outcome) and ``priority``. The live endpoint carries no ``networkId``: the network is
        resolved from the appliance ``deviceMac`` through the cached org device inventory, and
        the ``NetworkFilter`` is applied to that resolved network.

        The ``timespan`` is bounded to the ``mx_security_events`` group's solved
        interval (``parent._group_interval(EndpointGroupName.MX_SECURITY_EVENTS)``, 300s floor)
        because this method is invoked once per ``DeviceCollector`` cycle from
        ``_collect_mx_specific_metrics``.
        Bounding the timespan to the poll interval means each cycle's counts reflect only events
        detected since the previous cycle, avoiding double-counting events across cycles.

        Parameters
        ----------
        org_id : str
            Organization ID.
        org_name : str
            Organization name.

        """
        # mx_security_events gate (#617): single org-wide call per cycle.
        if not self.parent._should_run_group(EndpointGroupName.MX_SECURITY_EVENTS):
            return

        # Fetch the window since the last poll: the group's solved interval
        # (covers the whole cadence even when the solver stretches it, #631).
        timespan = int(self.parent._group_interval(EndpointGroupName.MX_SECURITY_EVENTS))

        events_response = await facade_for(self).call(
            "getOrganizationApplianceSecurityEvents",
            self.api.appliance.getOrganizationApplianceSecurityEvents,
            org_id,
            total_pages="all",
            timespan=timespan,
            perPage=1000,
        )

        events_response = validate_response_format(
            events_response,
            expected_type=list,
            operation="getOrganizationApplianceSecurityEvents",
        )

        # Resolve allowed network IDs for filter enforcement on this org-wide response.
        allowed_network_ids = await self.parent.inventory.get_allowed_network_ids(org_id)
        resolved_by_mac = await self._appliance_network_by_mac(org_id)
        # A failed device-inventory read is a failed fetch (F-015): events cannot be
        # attributed to networks, so this pass must not zero or replace the seen keys.
        attribution_ok = resolved_by_mac is not None
        network_by_mac = resolved_by_mac or {}
        skipped = 0
        counts: dict[str, int] = {}
        by_network: dict[tuple[str, str, str, str], int] = {}

        for raw_event in events_response:
            event = ApplianceSecurityEvent.model_validate(raw_event)
            network_id = event.networkId or network_by_mac.get((event.deviceMac or "").lower(), "")
            if allowed_network_ids is not None and network_id not in allowed_network_ids:
                skipped += 1
                continue

            event_type = event.eventType or "unknown"
            counts[event_type] = counts.get(event_type, 0) + 1
            if network_id:
                blocked = "unknown" if event.blocked is None else str(event.blocked).lower()
                key = (network_id, event_type, blocked, event.priority or "unknown")
                by_network[key] = by_network.get(key, 0) + 1

        # NB: do NOT clear the gauge here. collect_org_security_events runs once per
        # org (concurrently across orgs, sharing one gauge instance), so a global
        # _metrics.clear() would wipe every other org's series mid-cycle. Instead, keys
        # emitted by the previous successful window and absent from this one are written
        # once as 0 (#992), then the stored sets are replaced. A failed fetch raised
        # above, so it writes nothing and leaves the stored sets as they were (F-015);
        # a failed device-inventory read skips zeroing and preserves stored keys while
        # retaining any newly emitted org-wide types. Stale by-network keys for a network
        # the NetworkFilter now excludes are dropped without a sample (F-173).

        ttl_seconds = self.parent._group_ttl_seconds(EndpointGroupName.MX_SECURITY_EVENTS)
        seen_event_types = self._seen_security_event_types.setdefault(org_id, set())
        for stale_event_type in (seen_event_types - counts.keys()) if attribution_ok else ():
            self.parent._set_metric(
                self._security_events_count,
                {
                    LabelName.ORG_ID: org_id,
                    LabelName.EVENT_TYPE: stale_event_type,
                },
                0.0,
                ttl_seconds=ttl_seconds,
            )
        seen_by_network = self._seen_security_events_by_network.setdefault(org_id, set())
        for stale_key in (seen_by_network - by_network.keys()) if attribution_ok else ():
            if allowed_network_ids is not None and stale_key[0] not in allowed_network_ids:
                continue
            self.parent._set_metric(
                self._security_events_by_network_count,
                create_labels(
                    org_id=org_id,
                    network_id=stale_key[0],
                    event_type=stale_key[1],
                    blocked=stale_key[2],
                    priority=stale_key[3],
                ),
                0.0,
                ttl_seconds=ttl_seconds,
            )
        for event_type, count in counts.items():
            self.parent._set_metric(
                self._security_events_count,
                {
                    LabelName.ORG_ID: org_id,
                    LabelName.EVENT_TYPE: event_type,
                },
                float(count),
                ttl_seconds=ttl_seconds,
            )
        for (network_id, event_type, blocked, priority), count in by_network.items():
            self.parent._set_metric(
                self._security_events_by_network_count,
                create_labels(
                    org_id=org_id,
                    network_id=network_id,
                    event_type=event_type,
                    blocked=blocked,
                    priority=priority,
                ),
                float(count),
                ttl_seconds=ttl_seconds,
            )

        if attribution_ok:
            seen_event_types.clear()
            seen_by_network.clear()
            seen_by_network.update(by_network.keys())
        seen_event_types.update(counts.keys())

        # Mark after a successful org-wide fetch (failures retry next cycle).
        self.parent._mark_group_ran(EndpointGroupName.MX_SECURITY_EVENTS)

        logger.debug(
            "Collected MX security events",
            org_id=org_id,
            event_count=len(events_response),
            event_types=len(counts),
            skipped_count=skipped,
        )
