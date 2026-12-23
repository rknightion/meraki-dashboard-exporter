"""The signal quality sweep of access points: its budget, its lifetime and the scheduler (#324, #996)."""

from __future__ import annotations

import math
import time
from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock

from prometheus_client import REGISTRY, Gauge

from meraki_dashboard_exporter.collectors.device import DeviceCollector
from meraki_dashboard_exporter.collectors.devices.mr import signal_quality as sq_module
from meraki_dashboard_exporter.collectors.devices.mr.signal_quality import (
    MRSignalQualityCollector,
)
from meraki_dashboard_exporter.core.collector import MetricCollector
from meraki_dashboard_exporter.core.scheduler import EndpointGroupName, EndpointScheduler, OrgShape


def _make_gauge(name: object, description: str, labelnames: list[str]) -> Gauge:
    """Create a real Prometheus Gauge using the enum value as the metric name."""
    return Gauge(name.value if hasattr(name, "value") else name, description, labelnames)


def _ap(serial: str, network_id: str = "net1", model: str = "MR46", tags: list[str] | None = None):
    return {
        "serial": serial,
        "model": model,
        "networkId": network_id,
        "productType": "wireless",
        "tags": tags or [],
    }


# ----------------------------------------------------------------------
# Resumable fan-out cursor (#996)
# ----------------------------------------------------------------------

_SQ = EndpointGroupName.MR_SIGNAL_QUALITY


def _scheduler_settings() -> SimpleNamespace:
    """Settings carrying everything the scheduler and the sub-collector read."""
    return SimpleNamespace(
        api=SimpleNamespace(
            concurrency_limit=1,
            per_fetch_deadline_seconds=1,
            rate_limit_requests_per_second=5.0,
            rate_limit_shared_fraction=0.8,
            model_fields_set=set(),
        ),
        collectors=SimpleNamespace(
            profile="full", collect_ap_signal_quality=True, ap_signal_quality_tags=[]
        ),
        monitoring=SimpleNamespace(metric_ttl_multiplier=2.0),
        scheduler=SimpleNamespace(
            mode="fixed",
            target_utilization=0.7,
            max_stretch_factor=4.0,
            max_interval_seconds=3600,
            resolve_interval_seconds=900,
            aimd_enabled=False,
            aimd_resolve_hysteresis=0.2,
            group_interval_overrides={},
            failure_retry_seconds=300,
        ),
    )


class _AmpleLimiter:
    def effective_rate_per_second(self) -> float:
        return math.inf


async def test_spent_budget_ends_cleanly_and_records_no_scheduler_failure() -> None:
    """An attempt that spends its budget returns normally and fails nothing (AC3).

    Each fetch takes 0.2 s against a 1 s per-fetch deadline. The budget
    (0.5 x 1 s x 4 rps = 2 APs) finishes inside the deadline; fetching all eight
    APs in one pass would be cancelled by it and leave the group failed.
    """
    settings = _scheduler_settings()
    scheduler = EndpointScheduler(settings, _AmpleLimiter())  # type: ignore[arg-type]
    scheduler.register_groups(DeviceCollector.endpoint_groups)
    zeros = dict.fromkeys(
        (
            "network_count switch_network_count appliance_network_count sensor_network_count "
            "camera_network_count cellular_network_count device_count switch_count "
            "appliance_count physical_mx_count camera_count sensor_count cellular_count"
        ).split(),
        0,
    )
    scheduler.resolve(
        OrgShape(
            org_id="996",
            wireless_network_count=1,
            ap_count=8,
            signal_quality_ap_count=8,
            **zeros,
        )
    )

    api = MagicMock()

    def _slow(network_id, **kwargs):
        time.sleep(0.2)
        return [{"endTs": "z", "snr": 20, "rssi": -60}]

    api.wireless.getNetworkWirelessSignalQualityHistory = MagicMock(
        __name__="getNetworkWirelessSignalQualityHistory", side_effect=_slow
    )

    parent = MagicMock()
    parent.api = api
    parent.settings = settings
    parent.rate_limiter = None
    parent.scheduler = scheduler
    parent._force_run = False
    parent._create_gauge = MagicMock(side_effect=_make_gauge)
    parent._set_metric = MagicMock()
    parent.collector_cadence_seconds = MagicMock(return_value=300.0)
    for name in (
        "_should_run_group",
        "_mark_group_ran",
        "_group_interval",
        "_group_ttl_seconds",
    ):
        setattr(parent, name, MethodType(getattr(MetricCollector, name), parent))

    collector = MRSignalQualityCollector(parent)
    await collector.collect_signal_quality("org1", "Org", [_ap(f"Q{i}") for i in range(8)])
    parent._track_error.assert_not_called()
    failures = "meraki_exporter_scheduler_group_failures_total"
    before = REGISTRY.get_sample_value(failures, {"group": str(_SQ)})
    scheduler.finish_run([_SQ], started_at=0.0)

    assert api.wireless.getNetworkWirelessSignalQualityHistory.call_count == 2
    rows = {row["name"]: row for row in scheduler.diagnostics()["groups"]}
    assert rows[str(_SQ)]["attempts"] == 0
    assert REGISTRY.get_sample_value(failures, {"group": str(_SQ)}) == before


def test_per_attempt_budget_defaults_to_480_calls() -> None:
    """Shipped defaults: 0.5 x 120 s x (10 rps x 0.8) = 480 single-call items."""
    settings = SimpleNamespace(
        api=SimpleNamespace(
            per_fetch_deadline_seconds=120,
            rate_limit_requests_per_second=10,
            rate_limit_shared_fraction=0.8,
        )
    )
    assert sq_module.per_attempt_call_budget(settings, None) == 480
    assert sq_module.per_attempt_call_budget(settings, None, calls_per_item=8) == 60
    limiter = SimpleNamespace(effective_rate_per_second=lambda: 4.0)
    assert sq_module.per_attempt_call_budget(settings, limiter) == 240
    assert sq_module.per_attempt_call_budget(MagicMock(), MagicMock()) == 480


def test_sweep_ttl_is_unchanged_for_a_fleet_that_fits_one_attempt() -> None:
    """Fleets inside one budget keep the group TTL exactly."""
    assert sq_module.sweep_ttl_seconds(7200.0, 3600.0, 480, 480, 300.0) == 7200.0
    assert sq_module.sweep_ttl_seconds(None, 3600.0, 5000, 480, 300.0) is None
    assert sq_module.sweep_ttl_seconds(7200.0, 3600.0, 481, 480, 300.0) == 2.0 * (
        3600.0 + 2 * 300.0
    )
