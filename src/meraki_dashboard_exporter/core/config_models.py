"""Nested configuration models for better organization."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, Literal, get_args
from urllib.parse import urlparse

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import NoDecode

from .constants.config_constants import (
    MERAKI_API_BASE_URL,
    MERAKI_API_BASE_URL_CANADA,
    MERAKI_API_BASE_URL_CHINA,
    MERAKI_API_BASE_URL_INDIA,
    MERAKI_API_BASE_URL_US_FED,
)
from .logging import get_logger

logger = get_logger(__name__)

#: Well-known Meraki regional API base URLs. Custom HTTPS origins require the
#: explicit ``allow_custom_api_base_url`` opt-in - see :class:`MerakiSettings`.
KNOWN_REGION_BASE_URLS: frozenset[str] = frozenset({
    MERAKI_API_BASE_URL,
    MERAKI_API_BASE_URL_CANADA,
    MERAKI_API_BASE_URL_CHINA,
    MERAKI_API_BASE_URL_INDIA,
    MERAKI_API_BASE_URL_US_FED,
})


def _split_collector_csv(v: object) -> set[str]:
    """Accept a set/list or a comma-separated / JSON-array string of names.

    pydantic-settings does not auto-coerce a CSV env string into a ``set[str]``
    for nested ``BaseModel`` fields (only at the top ``BaseSettings`` boundary),
    so - like :class:`NetworkFilterSettings` - we normalise here. This lets the
    documented ``COLLECTORS__ENABLED_COLLECTORS=a,b,c`` env form boot instead of
    raising ``SettingsError`` (#514).
    """
    if v is None:
        return set()
    if isinstance(v, (set, frozenset, list, tuple)):
        return {str(item).strip() for item in v if str(item).strip()}
    if isinstance(v, str):
        stripped = v.strip()
        if not stripped:
            return set()
        # Allow JSON-array form too (consistent with histogram_buckets).
        if stripped.startswith("[") and stripped.endswith("]"):
            import json

            parsed = json.loads(stripped)
            return {str(item).strip() for item in parsed if str(item).strip()}
        return {item.strip() for item in stripped.split(",") if item.strip()}
    raise ValueError(f"Collector set field got unsupported type: {type(v)!r}")


def _split_collector_csv_list(v: object) -> list[str]:
    """List-preserving, order-stable variant of :func:`_split_collector_csv`.

    Accepts a list/tuple or a comma-separated / JSON-array string of names and
    returns a de-duplicated-preserving ``list[str]`` (order kept). Used for tag
    scoping where order/duplicates carry no meaning but a stable list keeps the
    config surface predictable.
    """
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [str(item).strip() for item in v if str(item).strip()]
    if isinstance(v, str):
        stripped = v.strip()
        if not stripped:
            return []
        if stripped.startswith("[") and stripped.endswith("]"):
            import json

            parsed = json.loads(stripped)
            return [str(item).strip() for item in parsed if str(item).strip()]
        return [item.strip() for item in stripped.split(",") if item.strip()]
    raise ValueError(f"Collector list field got unsupported type: {type(v)!r}")


class APISettings(BaseModel):
    """API-related configuration settings."""

    max_retries: int = Field(
        3,
        ge=1,
        le=10,
        description=(
            "Total SDK attempts per request for connection errors and 5xx responses "
            "(1 means no retry), and the number of exporter retries for 429 responses"
        ),
    )
    timeout: int = Field(
        30,
        ge=10,
        le=300,
        description=(
            "Per-request API timeout in seconds (SDK single_request_timeout). Note this "
            "applies to EACH page request, so a total_pages='all' bulk fetch may make "
            "many such requests; the overall fetch is additionally bounded by "
            "per_fetch_deadline_seconds. Reviewed for large-org bulk fetches (#556): "
            "kept at 30s (raise only if large-org page latencies are observed to exceed it)."
        ),
    )
    concurrency_limit: int = Field(
        5,
        ge=1,
        le=20,
        description=(
            "Max in-flight sub-requests within a SINGLE collector's fan-out: both the "
            "ManagedTaskGroup fan-outs and the batch fan-outs (process_in_batches_with_errors "
            "in the device, network_health, alerts, clients and config collectors), so a batch "
            "of api.device_batch_size or api.network_batch_size items starts at most this many "
            "at a time. "
            "This caps concurrency BREADTH (in-flight memory + SDK executor-thread "
            "pressure), which is distinct from the client-side AIMD rate limiter that "
            "caps request RATE: the limiter paces how fast requests leave, this caps how "
            "many are outstanding at once. Both are needed. Not to be confused with "
            "collectors.max_concurrent_collectors, which bounds how many collector loops "
            "run at once globally (#636)."
        ),
    )
    batch_size: int = Field(
        20,  # Increased from 10 for better throughput
        ge=1,
        le=100,  # Increased max from 50
        description="Default batch size for API operations",
    )
    device_batch_size: int = Field(
        20,  # Optimized for device operations
        ge=1,
        le=100,
        description="Batch size for device operations",
    )
    network_batch_size: int = Field(
        30,  # Optimized for network operations
        ge=1,
        le=100,
        description="Batch size for network operations",
    )
    client_batch_size: int = Field(
        20,  # Optimized for client operations
        ge=1,
        le=100,
        description="Batch size for client operations (e.g., MR client metrics)",
    )
    batch_delay: float = Field(
        0.5,
        ge=0.0,
        le=5.0,
        description="Delay between batches in seconds",
    )
    rate_limit_retry_wait: int = Field(
        5,
        ge=1,
        le=60,
        description="Wait time in seconds when rate limited",
    )
    action_batch_retry_wait: int = Field(
        10,
        ge=1,
        le=60,
        description="Wait time for action batch retries",
    )
    validate_kwargs: bool = Field(
        False,
        description=(
            "When True, the Meraki SDK logs warnings if API methods are called with "
            "unrecognized kwargs. Recommended for dev/CI; off by default in production."
        ),
    )
    requests_proxy: str | None = Field(
        None,
        description=(
            "HTTPS proxy URL for Meraki API requests (SDK requests_proxy); when unset "
            "the requests HTTPS_PROXY/NO_PROXY env vars still apply."
        ),
    )
    certificate_path: str | None = Field(
        None,
        description=(
            "Path to a custom CA bundle for verifying the Meraki API TLS cert (SDK "
            "certificate_path); mount into read-only containers as a volume."
        ),
    )
    rate_limit_enabled: bool = Field(
        True,
        description="Enable client-side rate limiting to smooth API calls",
    )
    rate_limit_requests_per_second: float = Field(
        10.0,
        ge=1.0,
        le=50.0,
        description="Target requests per second per organization",
    )
    rate_limit_burst: int = Field(
        10,
        ge=1,
        le=100,
        description=(
            "Token bucket burst capacity per organization. Defaults to Meraki's documented "
            "+10 first-second allowance; refill supplies the sustained rate separately."
        ),
    )
    rate_limit_shared_fraction: float = Field(
        0.8,
        ge=0.1,
        le=1.0,
        description=(
            "Fraction of the org API call budget this exporter is allowed to consume. "
            "Defaults to 0.8 so ~20% headroom is left for other consumers of the same "
            "org budget (dashboards, other tools, humans); set to 1.0 to claim the whole "
            "budget (#550)."
        ),
    )
    rate_limit_jitter_ratio: float = Field(
        0.1,
        ge=0.0,
        le=0.5,
        description="Jitter ratio applied to client-side rate limiter waits",
    )
    smoothing_enabled: bool = Field(
        True,
        description="Spread batch work across the collection interval",
    )
    smoothing_window_ratio: float = Field(
        0.8,
        ge=0.1,
        le=1.0,
        description="Fraction of the collection interval used for smoothing",
    )
    smoothing_min_batch_delay: float = Field(
        1.0,
        ge=0.0,
        le=60.0,
        description="Minimum delay between batches when smoothing",
    )
    smoothing_max_batch_delay: float = Field(
        15.0,
        ge=0.0,
        le=300.0,
        description="Maximum delay between batches when smoothing",
    )
    ms_port_status_use_org_endpoint: bool = Field(
        True,
        description="Use org-level switch port status endpoint for MS status metrics",
    )
    ms_port_metrics_enabled: bool = Field(
        True,
        description=(
            "Collect dense per-port MS series (status, errors/warnings, usage/PoE/client count, "
            "packets, STP/802.1X, neighbours, and port-info). Disable to suppress about 74 "
            "observed meraki_ms_* samples per observed port; org-level port overview, switch-level "
            "STP, stack, and other MS metrics remain enabled."
        ),
    )
    ms_port_usage_interval: int = Field(
        600,
        ge=1,
        le=3600,
        description=(
            "Minimum seconds between port usage/POE refreshes; in per-switch mode "
            "(ms_port_status_use_org_endpoint=false), a single switch-port pass refreshes both "
            "status and usage at the shorter interval"
        ),
    )
    ms_packet_stats_interval: int = Field(
        600,
        ge=1,
        le=3600,
        description="Minimum seconds between per-switch packet stats refreshes",
    )
    client_app_usage_interval: int = Field(
        600,
        ge=1,
        le=3600,
        description="Minimum seconds between client application usage refreshes",
    )
    client_signal_quality_interval: int = Field(
        600,
        ge=1,
        le=3600,
        description="Minimum seconds between per-client wireless signal-quality refreshes",
    )
    client_signal_quality_max_clients: int = Field(
        200,
        ge=0,
        le=5000,
        description=(
            "Maximum wireless clients queried for signal quality per network per cycle "
            "(0 disables the cap). Bounds the sequential per-client API fan-out."
        ),
    )
    retry_after_max_seconds: int = Field(
        60,
        ge=1,
        le=3600,
        description=(
            "Upper bound (seconds) honoured for a server-sent Retry-After header when "
            "backing off a throttled (429/503) request. Caps pathological Retry-After "
            "values so a single throttled request cannot stall a collection cycle "
            "indefinitely."
        ),
    )
    executor_workers: int = Field(
        10,
        ge=1,
        le=100,
        description=(
            "Size of the thread pool used to run the synchronous Meraki SDK off the "
            "event loop (the asyncio.to_thread executor). Bounds the number of "
            "concurrent blocking SDK calls independently of the per-collector API "
            "concurrency limit."
        ),
    )
    per_fetch_deadline_seconds: int = Field(
        120,
        ge=1,
        le=600,
        description=(
            "Wall-clock deadline (seconds) for a single logical fetch, including all "
            "paginated page requests made under total_pages='all'. Sits between the SDK "
            "per-request timeout (see 'timeout') and the per-collector timeout so a slow "
            "bulk fetch fails fast instead of consuming the whole collector budget."
        ),
    )


class MonitoringSettings(BaseModel):
    """Monitoring and observability settings."""

    max_consecutive_failures: int = Field(
        5,
        ge=1,
        le=100,
        description="Consecutive failed collection cycles for one organisation source before that source is backed off",
    )
    histogram_buckets: list[float] = Field(
        default=[0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0],
        description="Histogram buckets for collector duration metrics",
    )
    license_expiration_warning_days: int = Field(
        30,
        ge=7,
        le=90,
        description="Days before license expiration to start warning",
    )
    metric_ttl_multiplier: float = Field(
        2.0,
        ge=1.0,
        le=10.0,
        description="Multiplier for metric TTL (collection_interval * multiplier)",
    )
    liveness_max_stale_seconds: int = Field(
        0,
        ge=0,
        le=86400,
        description=(
            "Dead-man switch threshold. /health returns 503 once no collector has "
            "completed a successful run within this many seconds, so Kubernetes/Docker "
            "restart a wedged exporter instead of leaving it serving stale metrics. "
            "0 (default) auto-derives the threshold as 3x the fastest solved "
            "endpoint-group interval, so a stalled fast poll trips liveness promptly "
            "while slower groups never cause false positives (the threshold widens "
            "automatically as the scheduler stretches intervals). Set a large value "
            "to effectively disable."
        ),
    )

    @field_validator("histogram_buckets")
    @classmethod
    def validate_buckets(cls, v: list[float]) -> list[float]:
        """Ensure buckets are sorted and positive."""
        if not v:
            raise ValueError("Histogram buckets cannot be empty")
        if not all(b > 0 for b in v):
            raise ValueError("All bucket values must be positive")
        if v != sorted(v):
            raise ValueError("Bucket values must be in ascending order")
        return v


class CardinalitySettings(BaseModel):
    """Metric cardinality guard-rail settings (SCALE-01 / #540 family).

    Bounds per-metric-family series growth at scale and configures the
    cardinality monitor. This is only the config surface; the behaviour that
    consumes these settings (the per-family cap enforcement and the monitor)
    lives in ``core/cardinality.py`` and the collector emit path.
    """

    max_series_per_family: int = Field(
        50000,
        ge=100,
        le=10_000_000,
        description=(
            "Maximum number of active time series permitted per metric family (metric "
            "name). When a family exceeds this, ``action`` decides what happens."
        ),
    )
    action: Literal["warn", "drop"] = Field(
        "warn",
        description=(
            "What to do when a metric family exceeds max_series_per_family: 'warn' logs "
            "and keeps emitting; 'drop' stops emitting new series for that family."
        ),
    )
    # NoDecode disables pydantic-settings JSON-parsing of complex types so the raw
    # env-var string reaches our _split_csv validator - the documented CSV form
    # (CARDINALITY__DISABLED_METRICS=a,b,c) would otherwise crash at boot with
    # SettingsError because a bare CSV string is not valid JSON (same pattern as #514).
    disabled_metrics: Annotated[set[str], NoDecode] = Field(
        default_factory=set,
        description=(
            "Metric family names to disable entirely (never emitted). Accepts a "
            "comma-separated string or a JSON array via env "
            "(MERAKI_EXPORTER_CARDINALITY__DISABLED_METRICS=a,b,c)."
        ),
    )
    monitor_interval_seconds: int = Field(
        300,
        ge=10,
        le=3600,
        description="How often (seconds) the cardinality monitor samples the registry.",
    )
    monitor_max_label_values: int = Field(
        100,
        ge=1,
        le=100000,
        description=(
            "Maximum distinct values retained per label when the cardinality monitor "
            "tracks label-value breakdowns, bounding the monitor's own memory."
        ),
    )

    @field_validator("disabled_metrics", mode="before")
    @classmethod
    def _split_csv(cls, v: object) -> set[str]:
        """Accept a set, a comma-separated string, or a JSON array from env vars."""
        return _split_collector_csv(v)


class SchedulerSettings(BaseModel):
    """Adaptive budget-aware API scheduler settings (#617).

    Env prefix ``MERAKI_EXPORTER_SCHEDULER__*``. Only the config surface; the
    solver/AIMD behaviour that consumes these settings lives in
    ``core/scheduler.py`` and the manager/fetch sites. Each endpoint group runs
    at its own solved interval (floored at its volatility floor); the four
    existing gate settings on :class:`APISettings` (``ms_port_usage_interval``,
    ``ms_packet_stats_interval``, ``client_app_usage_interval``,
    ``client_signal_quality_interval``) survive as operator ``setting_pin``s,
    detected via ``settings.api.model_fields_set``.
    """

    mode: Literal["adaptive", "fixed"] = Field(
        "adaptive",
        description=(
            "'adaptive' (default): solver stretches endpoint-group intervals to fit the API "
            "budget. 'fixed': floors/pins only, no stretching, no shedding, no AIMD (transition fallback)."
        ),
    )
    target_utilization: float = Field(
        0.7,
        ge=0.1,
        le=1.0,
        description="Fraction of the effective budget the solver plans to; headroom absorbs bursts.",
    )
    max_stretch_factor: float = Field(
        4.0,
        ge=1.0,
        le=16.0,
        description="Per-group interval cap as a multiple of its volatility floor.",
    )
    max_interval_seconds: int = Field(
        3600,
        ge=300,
        le=86400,
        description="Absolute per-group interval cap.",
    )
    resolve_interval_seconds: int = Field(
        900,
        ge=60,
        le=86400,
        description="How often the solver recomputes from org shape (matches inventory TTL).",
    )
    failure_retry_seconds: int = Field(
        300,
        ge=30,
        le=3600,
        description=(
            "After a group's fetch fails (its gate is left open), wait this long "
            "before re-attempting it, instead of hot-looping. The wait is capped at "
            "the group's own interval, so a group whose interval is shorter than this "
            "retries after its interval."
        ),
    )
    aimd_enabled: bool = Field(
        True,
        description="429/Retry-After budget feedback (adaptive mode only).",
    )
    aimd_backoff_multiplier: float = Field(0.5, ge=0.1, le=0.9)
    aimd_recovery_rps_per_minute: float = Field(0.1, ge=0.01, le=5.0)
    aimd_resolve_hysteresis: float = Field(0.2, ge=0.05, le=1.0)
    group_interval_overrides: dict[str, Annotated[int, Field(gt=0)]] = Field(
        default_factory=dict,
        description=(
            'Per-group interval pins, e.g. {"nh_connection_stats": 900}. '
            "Every interval must be greater than zero. Pinned groups are excluded from solver "
            "stretching. Env: JSON object."
        ),
    )

    @field_validator("group_interval_overrides", mode="before")
    @classmethod
    def _parse_overrides(cls, v: object) -> object:
        """Accept a JSON-object string as well as a native dict.

        The pydantic-settings env source already JSON-decodes complex fields,
        but direct construction (and any raw-string source) passes the value
        through verbatim; normalise a JSON-object string to a dict so both
        layers behave identically.
        """
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                return {}
            import json

            return json.loads(stripped)
        return v


class OTelLogsSettings(BaseModel):
    """OpenTelemetry *data-log* emitter settings (#622).

    A dedicated OTLP **log** channel for high-cardinality per-entity product
    data (e.g. per-client wireless packet loss) that must never become a
    labelled Prometheus series. This is INDEPENDENT of ``OTelSettings.enabled``
    (which gates tracing): an operator may want per-client logs without traces,
    or traces without logs. Hard off by default.

    Env prefix: ``MERAKI_EXPORTER_OTEL__LOGS__*``.
    """

    enabled: bool = Field(
        False,
        description=(
            "Enable the OTLP data-log emitter for high-cardinality per-entity "
            "product data. Independent of otel.enabled (tracing). Off by default."
        ),
    )
    endpoint: str | None = Field(
        None,
        description=(
            "OTLP gRPC endpoint for data logs. When None, falls back to "
            "otel.endpoint. An endpoint must resolve (own or inherited) when "
            "logs.enabled is True."
        ),
    )
    insecure: bool | None = Field(
        None,
        description=(
            "Send OTLP data logs over an insecure (non-TLS) channel. When None, "
            "inherits otel.insecure."
        ),
    )
    include_identifiers: bool = Field(
        False,
        description=(
            "PII opt-in. When False (default), the emitter drops identifier "
            "attributes (client.mac / client.hostname / client.description) from "
            "every record; only stable IDs (client.id) are emitted. Set True to "
            "include the human-readable identifiers."
        ),
    )
    events: list[str] | None = Field(
        None,
        description=(
            "Per-data-class allowlist of built-in data-log event names (see "
            "DataLogEvent in core/otel_data_logs.py, e.g. "
            '"meraki.wireless.client.packet_loss"). None (default) enables all '
            "built-in events; an explicit list enables only the named events. "
            "Env: JSON array."
        ),
    )


class OTelMetricsSettings(BaseModel):
    """OpenTelemetry OTLP *metrics bridge* settings (#313/#339).

    Pushes a periodic snapshot of the Prometheus ``REGISTRY`` via OTLP gRPC.
    This is INDEPENDENT of ``OTelSettings.enabled`` (tracing) and
    ``OTelSettings.logs.enabled`` (data logs). Off by default; enabling it does
    not alter ``/metrics`` scrape output in any way - the registry stays the
    single source of truth.

    Env prefix: ``MERAKI_EXPORTER_OTEL__METRICS__*``.
    """

    enabled: bool = Field(
        False,
        description=(
            "Enable the OTLP metrics bridge (push a periodic snapshot of the "
            "Prometheus registry via OTLP gRPC). Independent of otel.enabled "
            "(tracing) and otel.logs.enabled. Off by default; the /metrics "
            "scrape is unchanged either way."
        ),
    )
    endpoint: str | None = Field(
        None,
        description=(
            "OTLP gRPC endpoint for metrics. When None, falls back to "
            "otel.endpoint. Must resolve (own or inherited) when "
            "metrics.enabled is True."
        ),
    )
    insecure: bool | None = Field(
        None,
        description=(
            "Send OTLP metrics over an insecure (non-TLS) channel. When None, "
            "inherits otel.insecure."
        ),
    )
    export_interval_seconds: int = Field(
        60,
        ge=10,
        le=3600,
        description="Seconds between registry snapshots pushed via OTLP.",
    )
    include: Literal["product", "self", "all"] = Field(
        "all",
        description=(
            "Which telemetry plane to push, keyed on the metric-name prefix "
            'split: "product" = meraki_* excluding meraki_exporter_*; "self" = '
            "everything else (io_m7kni_exporter_*, otel_sdk_exporter_*, "
            'meraki_exporter_* and the process/python runtime families); "all" = both.'
        ),
    )
    temporality: Literal["cumulative"] = Field(
        "cumulative",
        description=(
            "Counter/histogram temporality. v1 accepts only 'cumulative' "
            "(Grafana Cloud expects cumulative; prometheus_client counters are "
            "cumulative-since-start, so this is the only faithful translation)."
        ),
    )


class OTelSettings(BaseModel):
    """OpenTelemetry configuration settings."""

    enabled: bool = Field(
        False,
        description="Enable OpenTelemetry tracing",
    )
    endpoint: str | None = Field(
        None,
        description="OpenTelemetry collector endpoint (OTLP gRPC)",
    )
    insecure: bool = Field(
        True,
        description=(
            "Send OTLP traces over an insecure (non-TLS) channel. Set False to use "
            "TLS/system-trust-store transport to the collector endpoint."
        ),
    )
    service_name: str = Field(
        "meraki-dashboard-exporter",
        description="Service name for OpenTelemetry tracing",
    )
    sampling_rate: float = Field(
        0.1,
        ge=0.0,
        le=1.0,
        description=(
            "Trace sampling rate (0.0-1.0). 0 disables sampling, 1 samples every "
            "trace, values in between use ratio-based parent sampling."
        ),
    )
    resource_attributes: dict[str, str] = Field(
        default_factory=dict,
        description="Additional resource attributes for OpenTelemetry",
    )
    logs: OTelLogsSettings = Field(
        default_factory=OTelLogsSettings,
        description="OTLP data-log emitter settings (#622); independent of tracing.",
    )
    metrics: OTelMetricsSettings = Field(
        default_factory=OTelMetricsSettings,
        description="OTLP metrics bridge settings (#313/#339); independent of tracing.",
    )
    ca_cert_path: str | None = Field(
        None,
        description=(
            "Path to a CA certificate (PEM) used to verify the OTLP collector's "
            "TLS certificate, shared by all three OTLP channels (traces, data "
            "logs, metrics). Paths only - no inline PEM material (#314)."
        ),
    )
    client_cert_path: str | None = Field(
        None,
        description=(
            "Path to a client certificate (PEM) for mTLS to the OTLP collector, "
            "shared by all three OTLP channels. Must be set together with "
            "client_key_path (#314)."
        ),
    )
    client_key_path: str | None = Field(
        None,
        description=(
            "Path to a client private key (PEM) for mTLS to the OTLP collector, "
            "shared by all three OTLP channels. Must be set together with "
            "client_cert_path (#314)."
        ),
    )

    @model_validator(mode="after")
    def validate_endpoint(self) -> OTelSettings:
        """Ensure an endpoint is provided when tracing and/or data logs are enabled.

        Tracing (``enabled``), data logs (``logs.enabled``), and the metrics
        bridge (``metrics.enabled``) are independent; each channel's endpoint
        may be inherited from ``endpoint`` when its own ``*.endpoint`` is unset.
        Also validates the shared (#314) cert-path fields.
        """
        if self.enabled and not self.endpoint:
            raise ValueError("OTEL endpoint must be provided when OTEL is enabled")
        if self.logs.enabled and not (self.logs.endpoint or self.endpoint):
            raise ValueError(
                "OTEL data-log endpoint must be provided (otel.logs.endpoint or "
                "otel.endpoint) when otel.logs.enabled is True"
            )
        if self.metrics.enabled and not (self.metrics.endpoint or self.endpoint):
            raise ValueError(
                "OTEL metrics endpoint must be provided (otel.metrics.endpoint or "
                "otel.endpoint) when otel.metrics.enabled is True"
            )
        if bool(self.client_cert_path) != bool(self.client_key_path):
            raise ValueError(
                "OTEL client_cert_path and client_key_path must both be set "
                "(mTLS requires both) or both left unset"
            )
        cert_fields_set = bool(self.ca_cert_path or self.client_cert_path or self.client_key_path)
        if cert_fields_set:
            enabled_channels_insecure = []
            if self.enabled:
                enabled_channels_insecure.append(self.insecure)
            if self.logs.enabled:
                enabled_channels_insecure.append(self.logs_insecure)
            if self.metrics.enabled:
                enabled_channels_insecure.append(self.metrics_insecure)
            if enabled_channels_insecure and all(enabled_channels_insecure):
                raise ValueError(
                    "OTEL cert paths configured but every OTLP channel is "
                    "insecure - certs would never be used"
                )
        return self

    @property
    def logs_endpoint(self) -> str | None:
        """Resolved data-log OTLP endpoint (own value, else inherited tracing endpoint)."""
        return self.logs.endpoint or self.endpoint

    @property
    def logs_insecure(self) -> bool:
        """Resolved data-log TLS toggle (own value, else inherited tracing insecure)."""
        return self.insecure if self.logs.insecure is None else self.logs.insecure

    @property
    def metrics_endpoint(self) -> str | None:
        """Resolved metrics-bridge OTLP endpoint (own value, else inherited tracing endpoint)."""
        return self.metrics.endpoint or self.endpoint

    @property
    def metrics_insecure(self) -> bool:
        """Resolved metrics-bridge TLS toggle (own value, else inherited tracing insecure)."""
        return self.insecure if self.metrics.insecure is None else self.metrics.insecure


class ServerSettings(BaseModel):
    """HTTP server configuration."""

    host: str = Field(
        "0.0.0.0",  # nosec B104
        description="Host to bind the exporter to",
    )
    port: int = Field(
        9099,
        ge=1,
        le=65535,
        description="Port to bind the exporter to",
    )
    api_token: SecretStr | None = Field(
        None,
        description=(
            "Bearer token required to enable state-changing POST control "
            "endpoints (/api/collectors/trigger, /api/clients/clear-dns-cache). "
            "When unset (default) these endpoints fail closed with HTTP 401 and "
            "their UI controls are disabled. When set, the browser controls are hidden and "
            "requests must present 'Authorization: Bearer <token>'."
        ),
    )

    @field_validator("api_token", mode="after")
    @classmethod
    def normalize_blank_api_token(cls, value: SecretStr | None) -> SecretStr | None:
        """Treat an empty or whitespace-only control token as unconfigured."""
        if value is None:
            return None
        normalized = value.get_secret_value().strip()
        if not normalized:
            return None
        return SecretStr(normalized)

    ui_enabled: bool = Field(
        True,
        description=(
            "When false, sensitive GET UI/status endpoints return 404 "
            "(metrics/health/ready stay open)."
        ),
    )


class WebhookSettings(BaseModel):
    """Webhook receiver configuration."""

    enabled: bool = Field(
        False,
        description="Enable webhook receiver endpoint",
    )
    shared_secret: SecretStr | None = Field(
        None,
        description="Shared secret for webhook validation (recommended)",
    )
    require_secret: bool = Field(
        True,
        description="Require shared secret validation (disable for testing only)",
    )
    allow_insecure: bool = Field(
        False,
        description=(
            "Explicit opt-in to run the webhook receiver enabled without require_secret; "
            "startup refuses the insecure combo unless this is true."
        ),
    )
    max_payload_size: int = Field(
        1024 * 1024,  # 1MB
        ge=1024,
        le=10 * 1024 * 1024,  # 10MB max
        description="Maximum webhook payload size in bytes",
    )
    freshness_window_seconds: int = Field(
        300,
        ge=30,
        le=3600,
        description="Maximum accepted webhook clock skew in seconds",
    )
    replay_cache_ttl_seconds: int = Field(
        3600,
        ge=60,
        le=86400,
        description="TTL in seconds for successful-delivery deduplication entries",
    )
    replay_cache_max_entries: int = Field(
        10000,
        ge=100,
        le=1000000,
        description="Maximum successful-delivery deduplication entries",
    )


class CollectorSettings(BaseModel):
    """Collector-specific settings."""

    profile: Literal["availability", "standard", "full"] | None = Field(
        None,
        description=(
            "Collection profile controlling which endpoint priorities run: availability "
            "includes priority 1, standard includes priorities 1-3, and full includes all "
            "priorities. When unset, the full surface is preserved if the solved full-plan "
            "demand fits the adaptive scheduler's budget target; above that threshold, startup "
            "requires an explicit profile choice. Fixed scheduler mode does not apply this gate."
        ),
    )

    # NoDecode disables pydantic-settings JSON-parsing of complex types so the
    # raw env-var string reaches our _split_csv validator - the documented CSV
    # form (COLLECTORS__ENABLED_COLLECTORS=a,b,c) would otherwise crash at boot
    # with SettingsError because a bare CSV string is not valid JSON (#514).
    enabled_collectors: Annotated[set[str], NoDecode] = Field(
        default_factory=lambda: {
            "alerts",
            "clients",
            "config",
            "device",
            "mtsensor",
            "mtsensoralerts",
            "networkhealth",
            "organization",
            "insight",
        },
        description="Enabled collector names",
    )
    disable_collectors: Annotated[set[str], NoDecode] = Field(
        default_factory=set,
        description="Explicitly disabled collectors (overrides enabled)",
    )
    collector_timeout: int = Field(
        240,
        ge=30,
        le=600,
        description="Timeout for individual collector runs in seconds",
    )
    max_concurrent_collectors: int = Field(
        5,
        ge=1,
        le=50,
        description=(
            "Configured ceiling for collector runs admitted concurrently, GLOBALLY. The "
            "effective limit is min(max_concurrent_collectors, "
            "api.executor_workers // api.concurrency_limit), with a floor of 1, so nested "
            "collector fan-out cannot create an invisible SDK executor queue. This is "
            "distinct from api.concurrency_limit, which bounds fan-out inside one "
            "collector; shipped defaults therefore admit 2 collectors (#636/#710)."
        ),
    )
    collect_ap_signal_quality: bool = Field(
        True,
        description=(
            "Collect per-AP wireless signal quality (RSSI/SNR). Costs ONE API call per "
            "selected AP per cycle (hourly cadence; no bulk endpoint exists). Scope the "
            "fan-out with ap_signal_quality_tags, or disable entirely."
        ),
    )
    # NoDecode disables pydantic-settings JSON-parsing so the raw CSV env string
    # reaches our list-preserving validator below.
    ap_signal_quality_tags: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description=(
            "Meraki device tags scoping AP signal-quality collection. Empty = all APs; "
            "non-empty = only APs carrying at least one of these tags (CSV or JSON array)."
        ),
    )
    collect_insight: bool = Field(
        False,
        description=(
            "Enable the Meraki Insight collector (license-gated WAN/application health). "
            "Off by default; degrades to a debug-level skip when the org lacks Insight."
        ),
    )
    insight_app_health_enabled: bool = Field(
        True,
        description=(
            "When collect_insight is on, also fan out per-network application health "
            "(one call per network x monitored application per cycle)."
        ),
    )

    @field_validator("enabled_collectors", "disable_collectors", mode="before")
    @classmethod
    def _split_csv(cls, v: object) -> set[str]:
        """Accept a set, a comma-separated string, or a JSON array from env vars."""
        return _split_collector_csv(v)

    @field_validator("ap_signal_quality_tags", mode="before")
    @classmethod
    def _split_tags_csv(cls, v: object) -> list[str]:
        """Accept a list, a comma-separated string, or a JSON array from env vars."""
        return _split_collector_csv_list(v)

    @property
    def active_collectors(self) -> set[str]:
        """The final set of active collectors."""
        return self.enabled_collectors - self.disable_collectors


class ClientSettings(BaseModel):
    """Client data collection settings."""

    enabled: bool = Field(
        False,
        description="Enable client data collection",
    )
    application_top_n: int = Field(
        20,
        ge=1,
        le=200,
        description=(
            "Maximum application names retained per client collection scope; remaining "
            "application usage is aggregated into the optional other bucket."
        ),
    )
    application_other_bucket: bool = Field(
        True,
        description=(
            "Aggregate application usage outside application_top_n into a stable other bucket."
        ),
    )
    application_allowlist: list[str] = Field(
        default_factory=list,
        description=(
            "Application names always retained in addition to the configured top-N; empty "
            "keeps only the ranked applications and optional other bucket."
        ),
    )
    ip_label_enabled: bool = Field(
        True,
        description=(
            "Populate the ip label on meraki_client_info with the client's IPv4 address, "
            "so a historical IP-to-client lookup can be answered from Prometheus retention "
            "(#764). The label key is always present; disabling this leaves it empty. Each "
            "address change mints a new info series in your TSDB, which is the point, but "
            "it is index growth over your retention window."
        ),
    )
    ip6_label_enabled: bool = Field(
        False,
        description=(
            "Populate the ip6 label on meraki_client_info with the client's global IPv6 "
            "address. Off by default: SLAAC privacy extensions (RFC 8981) rotate the "
            "temporary address roughly daily on current desktop and mobile operating "
            "systems, so this mints about one new info series per client per day by "
            "construction. The link-local ip6Local address is never exposed."
        ),
    )
    dns_reverse_lookup_enabled: bool = Field(
        True,
        description=(
            "Enable reverse-DNS lookups for client IP addresses. Enabled by default to preserve "
            "the existing hostname-enrichment behaviour; disable to avoid sending client IPs "
            "to the configured system resolver."
        ),
    )
    dns_max_concurrent_lookups: int = Field(
        32,
        ge=1,
        le=512,
        description="Maximum number of reverse-DNS lookups in flight at once.",
    )
    dns_timeout: float = Field(
        5.0,
        ge=0.5,
        le=10.0,
        description="DNS lookup timeout in seconds",
    )
    dns_cache_ttl: int = Field(
        21600,  # 6 hours
        ge=300,  # 5 minutes minimum
        le=86400,  # 24 hours maximum
        description="DNS cache TTL in seconds (default: 6 hours)",
    )
    dns_cache_max_entries: int = Field(
        100000,
        ge=1000,
        le=5_000_000,
        description=(
            "Maximum number of reverse-DNS cache entries (and per-client IP-tracking "
            "entries) held in memory. When exceeded, expired entries are pruned first, "
            "then the oldest entries are evicted so RSS stays bounded under sustained "
            "client churn (#543)."
        ),
    )
    cache_ttl: int = Field(
        3600,
        ge=300,
        le=86400,
        description="Client cache TTL in seconds (for ID/hostname mappings, not metrics)",
    )
    max_clients_per_network: int = Field(
        10000,
        ge=100,
        le=50000,
        description="Maximum clients to track per network",
    )
    max_clients_total: int = Field(
        25000,
        ge=100,
        le=1_000_000,
        description=(
            "Global cap on clients emitted as metric series across ALL networks per "
            "collection cycle. Clients beyond the cap are dropped from metric emission "
            "with a warning and counted in meraki_exporter_clients_over_cap."
        ),
    )
    signal_quality_enabled: bool = Field(
        False,
        description=(
            "Enable per-client wireless signal quality (RSSI/SNR) collection. Costs one "
            "API call per wireless client per cycle (interval-gated); prohibitively "
            "expensive at scale, so disabled by default."
        ),
    )


class MerakiSettings(BaseModel):
    """Meraki API configuration."""

    api_key: SecretStr = Field(
        ...,
        description="Meraki Dashboard API key",
    )
    org_id: str | None = Field(
        None,
        description=(
            "Meraki organization ID. For v1 the single-organization contract "
            "applies (one poller instance = one organization): when the API key "
            "sees exactly one org it is auto-selected and org_id may be omitted; "
            "when the key sees several orgs, set org_id explicitly (startup fails "
            "fast on an ambiguous multi-org key). See discovery.py/app startup."
        ),
    )
    api_base_url: str = Field(
        "https://api.meraki.com/api/v1",
        description="Meraki API base URL (use regional endpoints if needed)",
    )
    allow_custom_api_base_url: bool = Field(
        False,
        description=(
            "Explicitly allow an HTTPS Meraki API base URL outside the known regional origins"
        ),
    )

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, v: SecretStr) -> SecretStr:
        """Validate API key format."""
        key = v.get_secret_value()
        if not key or len(key) < 30:
            raise ValueError("Invalid API key format")
        return v

    @field_validator("api_base_url", mode="before")
    @classmethod
    def validate_api_base_url(cls, v: object) -> str:
        """Reject malformed or clear-text base URLs.

        A typo'd base URL otherwise surfaces much later as an opaque connection
        failure (#590). API credentials may only be sent over HTTPS (#697).
        """
        if not isinstance(v, str):
            raise ValueError("api_base_url must be a string")
        url = v.strip()
        if not url:
            raise ValueError("api_base_url must not be empty")
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            from .config_logger import redact_url_setting  # noqa: PLC0415 (import cycle)

            raise ValueError(
                f"Invalid api_base_url {redact_url_setting(url)!r}: must be a well-formed HTTPS URL "
                "(e.g. https://api.meraki.com/api/v1)"
            )
        return url

    @model_validator(mode="after")
    def validate_custom_api_base_url_opt_in(self) -> MerakiSettings:
        """Require explicit opt-in for HTTPS origins outside known Meraki regions."""
        known_urls = {url.rstrip("/") for url in KNOWN_REGION_BASE_URLS}
        if self.api_base_url.rstrip("/") in known_urls:
            return self
        if not self.allow_custom_api_base_url:
            raise ValueError(
                "api_base_url is not a recognised Meraki regional URL; set "
                "meraki.allow_custom_api_base_url=true to opt in to a custom HTTPS origin"
            )
        from .config_logger import redact_url_setting  # noqa: PLC0415 (import cycle)

        logger.warning(
            "Using explicitly allowed custom Meraki API base URL",
            api_base_url=redact_url_setting(self.api_base_url),
            known_regions=sorted(KNOWN_REGION_BASE_URLS),
        )
        return self

    @field_validator("org_id", mode="before")
    @classmethod
    def validate_org_id(cls, v: object) -> str | None:
        """Sanity-check org_id: reject empty/whitespace, warn on non-numeric.

        Meraki organization IDs are numeric strings; a non-numeric value is
        accepted (defensive - the format could change) but warned about so an
        obvious typo is visible at startup (#590 / CFG-04).
        """
        if v is None:
            return None
        org_id = str(v).strip()
        if not org_id:
            raise ValueError("org_id must not be empty or whitespace when set")
        if not org_id.isdigit():
            logger.warning(
                "org_id is not numeric; Meraki organization IDs are normally "
                "numeric - double-check for a typo",
                org_id=org_id,
            )
        return org_id


class NetworkFilterSettings(BaseModel):
    """Network-level filter for restricting which networks are scraped.

    All fields default to empty. If every field is empty, the filter is
    inactive and the exporter scrapes every network in every configured org
    (preserving pre-filter behaviour). Resolution semantics:

    - If any include_* field is non-empty, a network must match at least one
      include rule (across name OR id OR tag) to be considered.
    - If a network matches any exclude rule, it is dropped.
    - Names use glob patterns via fnmatch (case-sensitive).
    """

    # NoDecode disables pydantic-settings JSON-parsing of complex types so the
    # raw env-var string reaches our _split_csv validator. Without it, a value
    # like "prod-*,staging-*" raises SettingsError because it's not valid JSON.
    include_names: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Network name globs to include. Supports * and ? wildcards.",
    )
    include_ids: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Exact network IDs (e.g. L_xxx) to include.",
    )
    include_tags: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description=("Network tags to include. A network matches if it carries any of these tags."),
    )
    exclude_names: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Network name globs to exclude. Applied AFTER includes.",
    )
    exclude_ids: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Exact network IDs to exclude.",
    )
    exclude_tags: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Network tags to exclude.",
    )

    @field_validator(
        "include_names",
        "include_ids",
        "include_tags",
        "exclude_names",
        "exclude_ids",
        "exclude_tags",
        mode="before",
    )
    @classmethod
    def _split_csv(cls, v: object) -> list[str]:
        """Accept either a list or a comma-separated string from env vars.

        pydantic-settings does not auto-coerce csv -> list for nested
        BaseModel fields (only at the top BaseSettings boundary), so we
        normalise here.
        """
        if v is None:
            return []
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                return []
            # Allow JSON-array form too (consistent with histogram_buckets).
            if stripped.startswith("[") and stripped.endswith("]"):
                import json

                parsed = json.loads(stripped)
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in stripped.split(",") if item.strip()]
        raise ValueError(f"NetworkFilterSettings list field got unsupported type: {type(v)!r}")

    @model_validator(mode="after")
    def _validate_globs(self) -> NetworkFilterSettings:
        """Compile globs at config time so typos fail fast."""
        import fnmatch

        for field_name in ("include_names", "exclude_names"):
            for pattern in getattr(self, field_name):
                try:
                    fnmatch.translate(pattern)
                except Exception as exc:  # pragma: no cover - defensive
                    raise ValueError(
                        f"Invalid glob pattern in {field_name}: {pattern!r} ({exc})"
                    ) from exc
        return self

    @property
    def is_active(self) -> bool:
        """True iff any include or exclude rule is configured."""
        return bool(
            self.include_names
            or self.include_ids
            or self.include_tags
            or self.exclude_names
            or self.exclude_ids
            or self.exclude_tags
        )


class LoggingSettings(BaseModel):
    """Logging configuration."""

    level: str = Field(
        "INFO",
        description="Logging level (case-insensitive; normalised to upper-case)",
    )
    log_format: str = Field(
        "json",
        description=(
            "Structured-log renderer: 'json' (default) or 'logfmt'. JSON is the "
            "default because the primary sinks (Loki/ELK/CloudWatch) parse it "
            "cheaply and the multi-line exception field becomes valid nested "
            "JSON; set 'logfmt' for human-readable console output (#640)."
        ),
    )

    @field_validator("level", mode="before")
    @classmethod
    def _normalise_level(cls, v: object) -> str:
        """Accept case-insensitive log levels, normalising to upper-case (#598)."""
        if not isinstance(v, str):
            raise ValueError("Logging level must be a string")
        level = v.strip().upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in allowed:
            raise ValueError(
                f"Invalid log level {v!r}. Must be one of {sorted(allowed)} (case-insensitive)"
            )
        return level

    @field_validator("log_format", mode="before")
    @classmethod
    def _normalise_log_format(cls, v: object) -> str:
        """Accept case-insensitive 'logfmt'/'json', normalising to lower-case (#310)."""
        if not isinstance(v, str):
            raise ValueError("log_format must be a string")
        fmt = v.strip().lower()
        allowed = {"logfmt", "json"}
        if fmt not in allowed:
            raise ValueError(
                f"Invalid log_format {v!r}. Must be one of {sorted(allowed)} (case-insensitive)"
            )
        return fmt


def _submodel_of(annotation: Any) -> type[BaseModel] | None:
    """Return the nested ``BaseModel`` subclass in an annotation, if any.

    Handles direct annotations (``MerakiSettings``) and unions
    (``MerakiSettings | None``); returns ``None`` for scalar/collection leaves
    so those become terminal env-var names.
    """
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    for arg in get_args(annotation):
        if isinstance(arg, type) and issubclass(arg, BaseModel):
            return arg
    return None


def known_env_var_names(
    model_cls: type[BaseModel],
    *,
    prefix: str = "MERAKI_EXPORTER_",
    delimiter: str = "__",
) -> set[str]:
    """Compute the set of recognised (upper-cased) env-var names for a settings model.

    Recursively walks ``model_fields``, building ``PREFIX + path`` joined by the
    nested delimiter for every leaf field. Used to reconcile the observed
    environment against the schema so typo'd ``MERAKI_EXPORTER_*`` vars can be
    flagged at startup (#515).
    """
    names: set[str] = set()

    def _walk(cls: type[BaseModel], cur_prefix: str) -> None:
        for name, field in cls.model_fields.items():
            env_name = f"{cur_prefix}{name}".upper()
            sub = _submodel_of(field.annotation)
            if sub is not None:
                _walk(sub, f"{cur_prefix}{name}{delimiter}")
            else:
                names.add(env_name)

    _walk(model_cls, prefix)
    return names


# Prefixed env vars that are consumed directly via os.environ rather than the
# pydantic Settings schema (build metadata baked into the Docker image), so they
# are legitimate and must not be flagged as typos or redacted (#634).
KNOWN_NON_SCHEMA_ENV_VARS: frozenset[str] = frozenset({
    "MERAKI_EXPORTER_VERSION",
    "MERAKI_EXPORTER_COMMIT",
})

# Removed env vars are silently ignored by pydantic-settings, so an operator
# still setting one gets no effect and no clue.
# Each maps to the surviving replacement the startup warning points at.
REMOVED_ENV_VARS: dict[str, str] = {
    "MERAKI_EXPORTER_MONITORING__MAX_CARDINALITY_PER_COLLECTOR": "MERAKI_EXPORTER_CARDINALITY__MAX_SERIES_PER_FAMILY",
    "MERAKI_EXPORTER_UPDATE_INTERVALS__FAST": "MERAKI_EXPORTER_SCHEDULER__GROUP_INTERVAL_OVERRIDES",
    "MERAKI_EXPORTER_UPDATE_INTERVALS__MEDIUM": "MERAKI_EXPORTER_SCHEDULER__GROUP_INTERVAL_OVERRIDES",
    "MERAKI_EXPORTER_UPDATE_INTERVALS__SLOW": "MERAKI_EXPORTER_SCHEDULER__GROUP_INTERVAL_OVERRIDES",
    "MERAKI_EXPORTER_API__CONCURRENCY_LIMIT_FAST": "MERAKI_EXPORTER_COLLECTORS__MAX_CONCURRENT_COLLECTORS",
    "MERAKI_EXPORTER_API__CONCURRENCY_LIMIT_MEDIUM": "MERAKI_EXPORTER_COLLECTORS__MAX_CONCURRENT_COLLECTORS",
    "MERAKI_EXPORTER_API__CONCURRENCY_LIMIT_SLOW": "MERAKI_EXPORTER_COLLECTORS__MAX_CONCURRENT_COLLECTORS",
}


def find_removed_env_vars(
    environ: Mapping[str, str],
) -> list[tuple[str, str]]:
    """Return ``(original_key, replacement_hint)`` for each set, now-removed env var.

    Pydantic-settings silently ignores these. The caller emits an explicit
    startup WARNING naming each and pointing
    at the surviving knob. Values are never returned.
    """
    found: list[tuple[str, str]] = []
    for key in environ:
        replacement = REMOVED_ENV_VARS.get(key.upper())
        if replacement is not None:
            found.append((key, replacement))
    return sorted(found)


def find_unrecognized_env_vars(
    environ: Mapping[str, str],
    model_cls: type[BaseModel],
    *,
    prefix: str = "MERAKI_EXPORTER_",
    delimiter: str = "__",
) -> list[str]:
    """Return ``MERAKI_EXPORTER_*`` env keys not recognised by the settings schema.

    Typo'd or unknown prefixed env vars are silently ignored by pydantic
    (``extra="ignore"``), so a misspelled setting looks applied but does nothing.
    This diffs the observed prefixed environment against the known field set and
    returns the offending original key names (values are never returned) so the
    caller can emit a startup WARN (#515). A ``<KNOWN>_FILE`` variant (the
    file-based secret convention, #587) is treated as recognised, as are the
    directly-consumed build-metadata vars (#634) and removed vars
    (reported separately with migration guidance by
    :func:`find_removed_env_vars`).
    """
    known = known_env_var_names(model_cls, prefix=prefix, delimiter=delimiter)
    upper_prefix = prefix.upper()
    unrecognized: list[str] = []
    for key in environ:
        upper = key.upper()
        if not upper.startswith(upper_prefix):
            continue
        if upper in known:
            continue
        # Non-schema build metadata consumed directly via os.environ (#634).
        if upper in KNOWN_NON_SCHEMA_ENV_VARS:
            continue
        # Removed vars are reported with migration guidance elsewhere.
        if upper in REMOVED_ENV_VARS:
            continue
        # Accept the file-based secret convention: MERAKI_EXPORTER_..._FILE
        if upper.endswith("_FILE") and upper[: -len("_FILE")] in known:
            continue
        unrecognized.append(key)
    return sorted(unrecognized)
