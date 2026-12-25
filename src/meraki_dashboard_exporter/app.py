"""FastAPI application for the Meraki Dashboard Exporter."""

from __future__ import annotations

import asyncio
import gzip
import hmac
import json
import time
from collections.abc import AsyncGenerator, Callable
from collections.abc import Set as AbstractSet
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, cast

import psutil  # type: ignore[import-untyped]
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi import Request as FastAPIRequest
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Gauge, generate_latest
from prometheus_client.exposition import choose_encoder, gzip_accepted
from pydantic import BaseModel
from starlette.requests import Request

from .__version__ import __version__, get_commit
from .api.client import AsyncMerakiClient
from .collectors.manager import CollectorManager
from .core.async_utils import shutdown_executor
from .core.build_info import register_build_info
from .core.cardinality import CardinalityMonitor, setup_cardinality_endpoint
from .core.config import Settings
from .core.config_logger import log_startup_summary
from .core.constants.metrics_constants import CollectorMetricName
from .core.discovery import DiscoveryService, resolve_org_id
from .core.error_handling import StartupConfigurationError
from .core.logging import get_logger, setup_logging
from .core.metric_expiration import MetricExpirationManager
from .core.otel_data_logs import DataLogEmitter
from .core.otel_metrics import OTelMetricsBridge
from .core.otel_tracing import TracingConfig
from .core.webhook_handler import (
    DeviceStateApplier,
    WebhookFailureReason,
    WebhookHandler,
    WebhookOutcome,
    enforce_webhook_security,
)
from .services.status import (
    StatusService,
    build_collector_display_state,
    build_effective_config,
)

if TYPE_CHECKING:
    from .core.collector import MetricCollector

logger = get_logger(__name__)

# #277: cadence for the lightweight exporter process self-resource sampler
# (see ExporterApp._resource_metrics_loop). Deliberately NOT a full collector
# tier - just a cheap psutil read on a fixed interval.
RESOURCE_METRICS_INTERVAL_SECONDS = 30.0
# One absolute budget shared by the DNS, SDK, and serving executor drains.
# Running Python threads cannot be interrupted; after this bound the stateless
# process relies on its orchestrator's existing force-kill grace boundary.
EXECUTOR_SHUTDOWN_TIMEOUT_SECONDS = 5.0
REGISTRY_WORKER_COUNT = 2
REGISTRY_RETRY_AFTER_SECONDS = "1"
CLIENT_PAGE_WORKER_COUNT = 1
CLIENTS_DEFAULT_PAGE_SIZE = 250
CLIENTS_MAX_PAGE_SIZE = 1000


class RegistryWorkSaturatedError(RuntimeError):
    """Raised when fail-fast registry work has no immediately available slot."""


class ClientPageWorkSaturatedError(RuntimeError):
    """Raised when a client-page traversal is already in progress."""


# SECURITY (SEC-01 / #558): sensitive GET UIs that leak PII (client MAC/IP/
# hostname), full topology, or metric label surface. When
# ``server.api_token`` is set these require a bearer token; when
# ``server.ui_enabled`` is false the human UI surface is suppressed entirely.
# ``/metrics`` is deliberately NOT gated - Prometheus must scrape it - and
# ``/health`` / ``/ready`` stay open for orchestrator probes.
SENSITIVE_UI_PREFIXES: tuple[str, ...] = (
    "/clients",
    "/status",
    "/config",
    "/cardinality",
    "/api/metrics/cardinality",
)

SENSITIVE_HTML_PAGE_PATHS: frozenset[str] = frozenset({
    "/clients",
    "/status",
    "/cardinality",
    "/cardinality/all-metrics",
    "/cardinality/all-labels",
})

CONTROL_POST_PATHS: frozenset[str] = frozenset({
    "/api/clients/clear-dns-cache",
    "/api/collectors/trigger",
})


def _is_sensitive_ui_path(path: str) -> bool:
    """Return True if ``path`` is a sensitive GET UI/endpoint (see #558)."""
    return any(path == p or path.startswith(p + "/") for p in SENSITIVE_UI_PREFIXES)


def _accepts_html(accept_header: str) -> bool:
    """Return True when ``accept_header`` explicitly accepts ``text/html``."""
    for raw_range in accept_header.split(","):
        media_type, *params = (part.strip().lower() for part in raw_range.split(";"))
        if media_type != "text/html":
            continue
        q_zero = False
        for param in params:
            key, sep, value = param.partition("=")
            if sep and key.strip() == "q":
                try:
                    if float(value.strip()) <= 0.0:
                        q_zero = True
                except ValueError:
                    pass
        if not q_zero:
            return True
    return False


def _is_browser_html_request(
    request: Request,
    html_paths: AbstractSet[str] = SENSITIVE_HTML_PAGE_PATHS,
) -> bool:
    """Return True when ``request`` asks for one of ``html_paths`` as HTML.

    ``/status?format=json`` explicitly requests JSON and is treated as an API
    request even when a browser sends ``Accept: text/html``.
    """
    path = request.url.path
    if path not in html_paths:
        return False
    if path == "/status" and request.query_params.get("format") == "json":
        return False
    accept_header = ",".join(request.headers.getlist("accept"))
    return _accepts_html(accept_header)


def _bearer_token_matches(auth_header: str, expected: str) -> bool:
    """Return True when ``auth_header`` is ``Bearer <expected>``, compared in constant time.

    The scheme is matched case-insensitively. The comparison is on bytes because
    ``hmac.compare_digest`` refuses non-ASCII ``str`` input: Starlette decodes
    header bytes as latin-1, so encoding back to latin-1 recovers the bytes the
    client sent. The configured token is compared as UTF-8 with
    ``surrogateescape``, so undecodable bytes from the environment round-trip to
    the bytes the operator set. A value on either side that cannot be encoded
    never matches.
    """
    scheme, _, provided = auth_header.partition(" ")
    if scheme.lower() != "bearer":
        return False
    try:
        provided_bytes = provided.encode("latin-1")
        expected_bytes = expected.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(provided_bytes, expected_bytes)


def _parse_accept_q(raw_q: str) -> float | None:
    """Parse an HTTP Accept quality value in ``[0.0, 1.0]`` or return None."""
    try:
        q = float(raw_q.strip())
    except ValueError:
        return None
    if not (0.0 <= q <= 1.0):
        return None
    return q


class _AcceptRange(NamedTuple):
    media_type: str
    params: frozenset[tuple[str, str | None]]
    q: float
    raw_without_q: str


def _split_unquoted(text: str, sep: str) -> list[str]:
    """Split ``text`` on ``sep`` outside RFC 9110 double-quoted strings."""
    parts: list[str] = []
    start = 0
    in_quotes = False
    escaped = False
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if in_quotes:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_quotes = False
        elif ch == '"':
            in_quotes = True
        elif ch == sep:
            parts.append(text[start:idx])
            start = idx + 1
    parts.append(text[start:])
    return parts


def _unquote_http_param(value: str) -> str:
    r"""Strip outer quotes and unescape ``\\`` / ``\"`` in RFC 9110 §5.6.4 strings."""
    stripped = value.strip()
    if len(stripped) >= 2 and stripped.startswith('"') and stripped.endswith('"'):
        chars: list[str] = []
        escaped = False
        for ch in stripped[1:-1]:
            if escaped:
                chars.append(ch)
                escaped = False
            elif ch == "\\":
                escaped = True
            else:
                chars.append(ch)
        if escaped:
            chars.append("\\")
        return "".join(chars)
    return stripped


def _resolved_media_params(content_type: str) -> frozenset[tuple[str, str | None]]:
    """Extract normalized media parameters from a ``prometheus_client`` content type."""
    params: set[tuple[str, str | None]] = set()
    has_escaping = False
    for raw_param in _split_unquoted(content_type, ";")[1:]:
        param = raw_param.strip()
        if not param:
            continue
        key, sep, value = param.partition("=")
        if not sep:
            params.add((param.lower(), None))
            continue
        key_lower = key.strip().lower()
        if key_lower == "escaping":
            has_escaping = True
        params.add((key_lower, _unquote_http_param(value).lower()))
    if not has_escaping:
        # Both OpenMetrics and generate_latest default to underscores escaping.
        params.add(("escaping", "underscores"))
    return frozenset(params)


def _parse_accept_ranges(accept_header: str) -> list[_AcceptRange]:
    """Parse an HTTP ``Accept`` header into normalized RFC 9110 media ranges."""
    ranges: list[_AcceptRange] = []
    for raw_range in _split_unquoted(accept_header, ","):
        media_range = raw_range.strip()
        if not media_range:
            continue
        parts = _split_unquoted(media_range, ";")
        media_type = parts[0].strip().lower()
        type_part, sep, subtype_part = media_type.partition("/")
        if not sep or not type_part or not subtype_part or "/" in subtype_part:
            continue
        if type_part == "*" and subtype_part != "*":
            continue

        q = 1.0
        q_valid = True
        params: set[tuple[str, str | None]] = set()
        normalized_params: list[str] = []

        for raw_param in parts[1:]:
            param = raw_param.strip()
            if not param:
                continue
            key, psep, value = param.partition("=")
            if not psep:
                params.add((param.lower(), None))
                normalized_params.append(param)
                continue
            key_lower = key.strip().lower()
            if key_lower == "q":
                parsed_q = _parse_accept_q(value)
                if parsed_q is None:
                    q_valid = False
                    break
                q = parsed_q
            else:
                val_unquoted = _unquote_http_param(value)
                params.add((key_lower, val_unquoted.lower()))
                normalized_params.append(f"{key_lower}={val_unquoted}")

        if not q_valid:
            continue

        raw_without_q = ";".join([media_type, *normalized_params])
        ranges.append(_AcceptRange(media_type, frozenset(params), q, raw_without_q))
    return ranges


def _effective_accept_quality(
    rep_type: str,
    rep_params: frozenset[tuple[str, str | None]],
    parsed_ranges: list[_AcceptRange],
) -> float | None:
    """Return RFC 9110 §12.5.1 effective quality for ``(rep_type, rep_params)``."""
    rep_main_type = rep_type.partition("/")[0]
    wildcard_subtype = f"{rep_main_type}/*"
    matches: list[tuple[tuple[int, int], float]] = []

    for accept_range in parsed_ranges:
        if not (accept_range.params <= rep_params):
            continue
        if accept_range.media_type == rep_type:
            type_spec = 2
        elif accept_range.media_type == wildcard_subtype:
            type_spec = 1
        elif accept_range.media_type == "*/*":
            type_spec = 0
        else:
            continue
        matches.append(((type_spec, len(accept_range.params)), accept_range.q))

    if not matches:
        return None

    best_spec = max(spec for spec, _ in matches)
    tied_qs = [q for spec, q in matches if spec == best_spec]
    return 0.0 if any(q == 0.0 for q in tied_qs) else max(tied_qs)


def _select_openmetrics_encoder(
    accept_header: str,
) -> tuple[Callable[..., bytes], str] | None:
    """Select an OpenMetrics encoder when RFC 9110 Accept quality values permit it.

    ``prometheus_client.exposition.choose_encoder`` ignores ``q`` weights and
    treats ``application/openmetrics-text;q=0`` as an OpenMetrics request.
    Score each candidate representation using RFC 9110 §12.5.1 media-range
    specificity so OpenMetrics is selected only when explicitly requested,
    supported by ``choose_encoder``, not rejected (``q > 0``), and at least as
    preferred as the fallback ``CONTENT_TYPE_LATEST`` representation.
    """
    if not accept_header or not accept_header.strip():
        return None

    parsed_ranges = _parse_accept_ranges(accept_header)
    if not parsed_ranges:
        return None

    seen_content_types: set[str] = set()
    scored_openmetrics: list[tuple[float, Callable[..., bytes], str]] = []

    for accept_range in parsed_ranges:
        if accept_range.media_type != "application/openmetrics-text" or accept_range.q == 0.0:
            continue
        encoder, content_type = choose_encoder(accept_range.raw_without_q)
        if not content_type.startswith("application/openmetrics-text"):
            continue
        if content_type in seen_content_types:
            continue
        seen_content_types.add(content_type)

        cand_params = _resolved_media_params(content_type)
        effective_q = _effective_accept_quality(
            "application/openmetrics-text",
            cand_params,
            parsed_ranges,
        )
        if effective_q is not None and effective_q > 0.0:
            scored_openmetrics.append((effective_q, encoder, content_type))

    if not scored_openmetrics:
        return None

    fallback_params = _resolved_media_params(CONTENT_TYPE_LATEST)
    fallback_q = _effective_accept_quality("text/plain", fallback_params, parsed_ranges)
    best_q, best_encoder, best_content_type = max(scored_openmetrics, key=lambda item: item[0])
    if fallback_q is not None and best_q < fallback_q:
        return None

    return best_encoder, best_content_type


def _render_metrics_payload(
    accept_header: str,
    accept_encoding_header: str,
) -> tuple[bytes, str, dict[str, str]]:
    """Serialize the Prometheus registry with OpenMetrics and gzip negotiation.

    ``prometheus_client.exposition.choose_encoder`` falls back to text/plain
    ``version=0.0.4`` for empty or plain-text ``Accept`` headers, whereas
    ``/metrics`` preserves ``CONTENT_TYPE_LATEST`` (``version=1.0.0``) unless
    OpenMetrics is selected. Both encoding and optional gzip compression run in
    this single helper on the serving executor.
    """
    selected = _select_openmetrics_encoder(accept_header)
    if selected is not None:
        encoder, content_type = selected
    else:
        encoder = generate_latest
        content_type = CONTENT_TYPE_LATEST

    data = encoder(REGISTRY)
    headers = {"Vary": "Accept, Accept-Encoding"}
    if gzip_accepted(accept_encoding_header):
        data = gzip.compress(data)
        headers["Content-Encoding"] = "gzip"

    return data, content_type, headers


def ui_guard_decision(
    *,
    method: str,
    path: str,
    ui_enabled: bool,
    api_token: str | None,
    auth_header: str,
) -> tuple[int, str] | None:
    """Decide whether a request to a sensitive GET UI should be short-circuited.

    Pure function (no I/O) so the gating policy is unit-testable without the
    config flags being wired yet (#558).

    Parameters
    ----------
    method : str
        HTTP method.
    path : str
        Request path (no query string).
    ui_enabled : bool
        Effective ``server.ui_enabled`` - when False the human UI is suppressed.
    api_token : str | None
        Effective ``server.api_token`` secret value, or None when unset.
    auth_header : str
        The raw ``Authorization`` header value.

    Returns
    -------
    tuple[int, str] | None
        ``(status_code, detail)`` to short-circuit the request, or ``None`` to
        allow it through.

    """
    if method != "GET":
        return None
    is_index = path == "/"
    is_sensitive = _is_sensitive_ui_path(path)
    if not (is_index or is_sensitive):
        return None
    if not ui_enabled:
        return (404, "Web UI is disabled")
    # Token gate applies only to the sensitive PII/detail endpoints, not the
    # index landing page.
    if is_sensitive and api_token is not None:
        if not _bearer_token_matches(auth_header, api_token):
            return (401, "Invalid or missing API token")
    return None


class CollectorTriggerRequest(BaseModel):
    """Request model for triggering a collector on-demand."""

    collector: str


class ExporterApp:
    """Main application class for the Meraki Dashboard Exporter.

    Parameters
    ----------
    settings : Settings | None
        Application settings, will load from environment if not provided.

    """

    def __init__(self, settings: Settings | None = None) -> None:
        """Initialize the exporter application with settings."""
        self.settings = settings or Settings()
        setup_logging(self.settings)

        # Initialize tracing before anything else
        self.tracing = TracingConfig(self.settings)
        self.tracing.setup_tracing()

        # Initialize the OTLP data-log emitter (#622): a dedicated log channel for
        # high-cardinality per-entity product data. Independent of tracing; hard
        # off by default. Constructing it while disabled is a cheap no-op.
        self.data_log_emitter = DataLogEmitter(self.settings)

        # Initialize the optional OTLP metrics bridge (#339/#313): a periodic
        # snapshot of the Prometheus registry pushed via OTLP for push-based
        # pipelines. Independent of tracing/logs; hard off by default; /metrics
        # scrape stays the sole default surface. Constructing it while disabled
        # is a cheap no-op. Its export loop is started/stopped in lifespan.
        self.otel_metrics_bridge = OTelMetricsBridge(self.settings)

        self.client = AsyncMerakiClient(self.settings)

        # #544: small dedicated pool for synchronous registry-iteration work
        # (/metrics generate_latest, _get_metrics_stats, cardinality analysis).
        # The SDK's own bounded executor (client.executor) becomes the loop's
        # DEFAULT executor in lifespan, so this separate pool guarantees scrapes
        # never queue behind blocked SDK threads during a 429 storm (RES-04).
        self._serving_executor = ThreadPoolExecutor(
            max_workers=REGISTRY_WORKER_COUNT,
            thread_name_prefix="registry-serve",
        )
        self._registry_work_slots = asyncio.BoundedSemaphore(REGISTRY_WORKER_COUNT)

        # Client-page snapshots traverse a separately locked mutable cache. A
        # dedicated single-worker pool prevents this optional UI from consuming
        # the SDK pool or queuing unbounded concurrent O(n) traversals.
        self._client_page_executor = ThreadPoolExecutor(
            max_workers=CLIENT_PAGE_WORKER_COUNT,
            thread_name_prefix="client-page",
        )
        self._client_page_work_slots = asyncio.BoundedSemaphore(CLIENT_PAGE_WORKER_COUNT)

        # Register the static build-info gauge (MET-10): constant value 1 with
        # version/commit labels identifying the running build.
        register_build_info()

        # Exporter process self-resource gauges (#277): unlabeled process-level
        # singletons, sampled periodically by _resource_metrics_loop (a
        # lightweight lifespan background task, not a full collector tier).
        # psutil.Process() is created once here; cpu_percent() is primed (its
        # first call always returns 0.0) at the top of the loop itself.
        self._resource_process = psutil.Process()
        self._resource_metrics_interval_seconds = RESOURCE_METRICS_INTERVAL_SECONDS
        self._resource_memory_gauge = Gauge(
            CollectorMetricName.EXPORTER_MEMORY_USAGE_BYTES.value,
            "Resident memory (RSS) used by the exporter process itself, in bytes (#277).",
        )
        self._resource_cpu_gauge = Gauge(
            CollectorMetricName.EXPORTER_CPU_USAGE_PERCENT.value,
            "CPU utilization percent of the exporter process itself, sampled periodically (#277).",
        )

        # Initialize metric expiration manager (Phase 3.2)
        self.expiration_manager = MetricExpirationManager(settings=self.settings)

        self.collector_manager = CollectorManager(
            client=self.client,
            settings=self.settings,
            expiration_manager=self.expiration_manager,
            data_log_emitter=self.data_log_emitter,
        )

        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._manual_collector_reservations: set[str] = set()
        self._shutdown_event = asyncio.Event()
        self._shutdown_lock = asyncio.Lock()
        self._shutdown_complete = False
        self._expiration_started = False
        self._collector_tasks: dict[str, asyncio.Task[Any]] = {}
        self._start_time = time.time()
        self._discovery_summary: dict[str, Any] | None = None

        # Setup webhook handler. SECURITY (SEC-03 / #561): refuse the insecure
        # combination (enabled + require_secret=false) at startup unless the
        # operator explicitly opted in via webhooks.allow_insecure.
        enforce_webhook_security(
            enabled=self.settings.webhooks.enabled,
            require_secret=self.settings.webhooks.require_secret,
            allow_insecure=self.settings.webhooks.allow_insecure,
        )
        self.webhook_handler: WebhookHandler | None = None
        if self.settings.webhooks.enabled:
            # #614: wire the DeviceCollector as the fast-path device-state applier
            # so a stopped_reporting webhook can flip meraki_device_up ahead of the poll.
            # Absent/disabled `device` collector => None => count-only degradation.
            device_collector = self.collector_manager.get_collector_by_class_name("DeviceCollector")
            self.webhook_handler = WebhookHandler(
                self.settings,
                device_state_applier=cast(
                    "DeviceStateApplier | None",
                    device_collector,
                ),
            )
            logger.info(
                "Webhook receiver enabled",
                require_secret=self.settings.webhooks.require_secret,
                device_state_fast_path=device_collector is not None,
            )

        # Initialize status service for /status endpoint
        self.status_service = StatusService(
            collector_manager=self.collector_manager,
            expiration_manager=self.expiration_manager,
            client=self.client,
            settings=self.settings,
            start_time=self._start_time,
            webhook_handler=self.webhook_handler,
            data_log_emitter=self.data_log_emitter,
        )

        self._startup_summary_logged = False
        self._first_collection_complete = False
        self._startup_configuration_error: StartupConfigurationError | None = None

        # Setup Jinja2 templates
        template_dir = Path(__file__).parent / "templates"
        self.templates = Jinja2Templates(
            directory=str(template_dir),
            context_processors=[self._ui_template_context],
        )

        # Setup cardinality monitor
        self.cardinality_monitor = CardinalityMonitor(
            registry=REGISTRY,
            warning_threshold=1000,
            critical_threshold=10000,
            settings=self.settings,
        )

    def _ui_template_context(self, request: Request) -> dict[str, Any]:
        """Return chrome metadata shared by every server-rendered page."""
        page_by_path = {
            "/": "index",
            "/clients": "clients",
            "/status": "status",
            "/cardinality": "cardinality",
            "/cardinality/all-metrics": "cardinality_all_metrics",
            "/cardinality/all-labels": "cardinality_all_labels",
        }
        api_token_setting = self.settings.server.api_token
        api_token = api_token_setting.get_secret_value() if api_token_setting is not None else None
        auth_header = request.headers.get("authorization", "")
        ui_auth_locked = api_token is not None and not _bearer_token_matches(auth_header, api_token)
        return {
            "page": page_by_path.get(request.url.path, ""),
            "port": self.settings.server.port,
            "version": __version__,
            "uptime": self._format_uptime(),
            "commit": get_commit(),
            "clients_enabled": self.settings.clients.enabled,
            "ui_auth_locked": ui_auth_locked,
        }

    async def _shutdown(self) -> None:
        """Drain process-owned work in dependency order; safe to call repeatedly."""
        async with self._shutdown_lock:
            if self._shutdown_complete:
                return
            logger.info("Shutting down Meraki Dashboard Exporter")
            self._shutdown_event.set()

            tasks = tuple(self._background_tasks)
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*tasks, return_exceptions=True), timeout=3.0
                    )
                except TimeoutError:
                    logger.warning("Some background tasks did not complete within timeout")

            if self._expiration_started:
                await self.expiration_manager.stop()
                self._expiration_started = False
                logger.info("Stopped metric expiration manager")

            # This performs the final OTLP export through the live default executor.
            await self.otel_metrics_bridge.stop()
            logger.info("Shutdown phase complete", phase="otel_metrics_stopped")
            self.tracing.shutdown()
            logger.info("Shutdown phase complete", phase="tracing_stopped")
            self.data_log_emitter.shutdown()
            logger.info("Shutdown phase complete", phase="data_log_stopped")

            loop = asyncio.get_running_loop()
            executor_deadline = loop.time() + EXECUTOR_SHUTDOWN_TIMEOUT_SECONDS

            def remaining_executor_time() -> float:
                return max(0.0, executor_deadline - loop.time())

            # DNS has a separate executor owned by the optional clients collector.
            dns_drained = True
            for collector in self.collector_manager.collectors:
                resolver = getattr(collector, "dns_resolver", None)
                if resolver is not None:
                    dns_drained = (
                        await resolver.close(timeout_seconds=remaining_executor_time())
                        and dns_drained
                    )
            logger.info(
                "Shutdown phase complete",
                phase="dns_executor_drained" if dns_drained else "dns_executor_deferred",
            )

            sdk_drained = await self.client.close(timeout_seconds=remaining_executor_time())
            logger.info(
                "Shutdown phase complete",
                phase="sdk_client_closed" if sdk_drained else "sdk_client_shutdown_deferred",
            )
            client_page_drained = await shutdown_executor(
                self._client_page_executor,
                timeout_seconds=remaining_executor_time(),
                thread_name="client-page-shutdown",
            )
            logger.info(
                "Shutdown phase complete",
                phase=(
                    "client_page_executor_drained"
                    if client_page_drained
                    else "client_page_executor_deferred"
                ),
            )
            serving_drained = await shutdown_executor(
                self._serving_executor,
                timeout_seconds=remaining_executor_time(),
                thread_name="registry-serve-shutdown",
            )
            logger.info(
                "Shutdown phase complete",
                phase=(
                    "serving_executor_drained" if serving_drained else "serving_executor_deferred"
                ),
            )
            self._shutdown_complete = True
            logger.info("Shutdown complete")

    def _liveness_threshold_seconds(self) -> float:
        """Return the dead-man staleness threshold in seconds (F-043).

        Uses ``monitoring.liveness_max_stale_seconds`` when set (>0), otherwise
        auto-derives the threshold as three times the **fastest solved
        endpoint-group interval** (RES-08 / #631) - so a stalled fast poll trips
        liveness promptly while slower groups don't cause false positives. Read
        fresh each check so AIMD stretching widens the threshold automatically.
        During initial collection, the auto-derived threshold is at least twice
        the collector timeout.
        """
        configured = self.settings.monitoring.liveness_max_stale_seconds
        if configured > 0:
            return float(configured)
        threshold = self.collector_manager.scheduler.fastest_effective_interval_seconds() * 3.0
        if not self._first_collection_complete:
            threshold = max(threshold, 2.0 * self.settings.collectors.collector_timeout)
        return threshold

    def _liveness_check(self) -> tuple[bool, str]:
        """Evaluate the dead-man liveness switch (F-043).

        Returns
        -------
        tuple[bool, str]
            ``(is_wedged, reason)``. The exporter is considered wedged only once
            it has attempted collection and no collector has succeeded within the
            staleness threshold - a fully failing exporter therefore flips
            /health to 503 so Kubernetes/Docker restart it. Stays healthy during
            startup/discovery before any collection has been attempted.

        """
        if self._startup_configuration_error is not None:
            return True, "startup configuration failed"
        manager = self.collector_manager
        if not manager.has_attempted_collection():
            return False, "starting up"

        threshold = self._liveness_threshold_seconds()
        now = time.time()
        last_success = manager.get_last_success_time()

        if last_success is None:
            stale_for = now - self._start_time
            if stale_for > threshold:
                return True, (
                    f"no collector has succeeded in {int(stale_for)}s (threshold {int(threshold)}s)"
                )
            return False, "no successful collection yet"

        stale_for = now - last_success
        if stale_for > threshold:
            return True, (
                f"last successful collection was {int(stale_for)}s ago "
                f"(threshold {int(threshold)}s)"
            )
        return False, "healthy"

    def _check_api_token(self, request: FastAPIRequest) -> None:
        """Fail closed unless a valid control API bearer token is configured.

        State-changing control endpoints are unavailable when ``server.api_token``
        is unset. When configured, requests must present ``Authorization: Bearer
        <token>`` or this raises ``HTTPException(401)``.
        """
        configured = self.settings.server.api_token
        expected = configured.get_secret_value() if configured is not None else ""
        if not expected.strip():
            raise HTTPException(status_code=401, detail="Invalid or missing API token")
        header = request.headers.get("authorization", "")
        if not _bearer_token_matches(header, expected):
            raise HTTPException(status_code=401, detail="Invalid or missing API token")

    def _format_uptime(self) -> str:
        """Format uptime in a human-readable format."""
        uptime_seconds = int(time.time() - self._start_time)
        days = uptime_seconds // 86400
        hours = (uptime_seconds % 86400) // 3600
        minutes = (uptime_seconds % 3600) // 60

        if days > 0:
            return f"{days}d {hours}h"
        elif hours > 0:
            return f"{hours}h {minutes}m"
        else:
            return f"{minutes}m"

    def _get_metrics_stats(self) -> dict[str, int]:
        """Calculate total metrics and timeseries from the Prometheus registry.

        Returns
        -------
        dict[str, int]
            Dictionary containing:
            - metric_count: Total number of unique metrics
            - timeseries_count: Total number of unique time series

        """
        from prometheus_client import REGISTRY

        metric_count = 0
        timeseries_count = 0

        for metric_family in REGISTRY.collect():
            # Skip internal cardinality metrics to avoid counting monitoring of monitoring
            if metric_family.name.startswith("meraki_exporter_cardinality_"):
                continue

            metric_count += 1

            # Count all samples (time series) for this metric
            for _sample in metric_family.samples:
                timeseries_count += 1

        return {
            "metric_count": metric_count,
            "timeseries_count": timeseries_count,
        }

    async def _run_registry_work[T](
        self,
        func: Callable[..., T],
        /,
        *args: Any,
        wait_for_slot: bool = True,
    ) -> T:
        """Run one registry walk without creating an executor backlog.

        HTTP request handlers use fail-fast admission so excess callers cannot
        accumulate queued full-registry serializations. The single background
        cardinality task may wait because its producer is already bounded.

        The slot is released by the executor future's completion callback rather
        than the awaiting task. This keeps a cancelled request's still-running
        thread admitted until the registry walk actually finishes.
        """
        if not wait_for_slot and self._registry_work_slots.locked():
            raise RegistryWorkSaturatedError

        await self._registry_work_slots.acquire()
        try:
            future = asyncio.get_running_loop().run_in_executor(
                self._serving_executor,
                func,
                *args,
            )
        except BaseException:
            self._registry_work_slots.release()
            raise

        future.add_done_callback(lambda _future: self._registry_work_slots.release())
        return await asyncio.shield(future)

    async def _run_client_page_work[T](self, func: Callable[..., T], /, *args: Any) -> T:
        """Run one client-store traversal with fail-fast bounded admission."""
        if self._client_page_work_slots.locked():
            raise ClientPageWorkSaturatedError

        await self._client_page_work_slots.acquire()
        try:
            future = asyncio.get_running_loop().run_in_executor(
                self._client_page_executor,
                func,
                *args,
            )
        except BaseException:
            self._client_page_work_slots.release()
            raise

        future.add_done_callback(lambda _future: self._client_page_work_slots.release())
        return await asyncio.shield(future)

    @asynccontextmanager
    async def lifespan(self, app: FastAPI) -> AsyncGenerator[None]:
        """Manage application lifecycle.

        Parameters
        ----------
        app : FastAPI
            The FastAPI application instance.

        Yields
        ------
        None
            Yields control during application runtime.

        """
        # #544: make the client's dedicated, sized SDK pool the event loop's
        # default executor. Every SDK call site already uses asyncio.to_thread
        # (which targets the default executor), so this single line routes all
        # blocking SDK work onto the bounded "meraki-sdk" pool without touching
        # the call sites; registry-serving work runs on self._serving_executor.
        asyncio.get_running_loop().set_default_executor(self.client.executor)

        # Enforce the single-organization contract (#585) BEFORE anything reads
        # org_id (inventory warm, discovery, collectors). When org_id is unset
        # and the key sees exactly one org it is auto-selected and written back
        # onto settings; a multi-org key with no org_id raises OrgResolutionError
        # here, which propagates out of lifespan startup and aborts the process
        # before it serves any request (fail fast). A configured org_id is used
        # as-is with no extra API call, so this never adds crash-loop risk to a
        # correctly-pinned single-org instance.
        try:
            await resolve_org_id(
                self.client.api,
                self.settings,
                rate_limiter=self.collector_manager.rate_limiter,
            )
            await self.collector_manager.validate_startup_configuration()
            await self.collector_manager.validate_profile_selection()
        except BaseException:
            await self._shutdown()
            raise

        logger.info(
            "Starting Meraki Dashboard Exporter",
            host=self.settings.server.host,
            port=self.settings.server.port,
            org_id=self.settings.meraki.org_id,
        )

        # NB: discovery is deliberately NOT awaited here (F-104). Running its
        # serial API calls before `yield` would keep uvicorn from binding, so a
        # slow/rate-limited discovery could trip the liveness probe and
        # crash-loop the pod during startup. It now runs inside the background
        # `_startup_collections` task, which already tolerates failure.

        # Start the optional OTLP metrics bridge export loop (#339/#313); it needs
        # the running event loop, so it starts here rather than in __init__. No-op
        # when otel.metrics.enabled is False.
        try:
            await self.otel_metrics_bridge.start()
        except BaseException:
            await self._shutdown()
            raise

        # Start metric expiration manager (Phase 3.2)
        try:
            await self.expiration_manager.start()
            self._expiration_started = True
        except BaseException:
            await self._shutdown()
            raise
        logger.info(
            "Started metric expiration manager",
            ttl_multiplier=self.settings.monitoring.metric_ttl_multiplier,
        )

        # Start background task for initial collection and tiered loops
        startup_task = asyncio.create_task(self._startup_collections())
        self._background_tasks.add(startup_task)
        startup_task.add_done_callback(self._on_startup_task_done)

        # Start periodic cardinality analysis
        cardinality_task = asyncio.create_task(self._cardinality_monitor_loop())
        self._background_tasks.add(cardinality_task)
        cardinality_task.add_done_callback(self._background_tasks.discard)

        # Start periodic exporter process self-resource sampling (#277)
        resource_metrics_task = asyncio.create_task(self._resource_metrics_loop())
        self._background_tasks.add(resource_metrics_task)
        resource_metrics_task.add_done_callback(self._background_tasks.discard)

        try:
            yield
        finally:
            await self._shutdown()

    async def _startup_collections(self) -> None:
        """Start tiered collection loops immediately."""
        try:
            # Run discovery off the lifespan critical path (F-104) so /health is
            # serveable within seconds of process start. It tolerates failure.
            discovery = DiscoveryService(
                self.client.api,
                self.settings,
                rate_limiter=self.collector_manager.rate_limiter,
            )
            try:
                self._discovery_summary = await discovery.run_discovery()
            except Exception:
                logger.exception("Discovery failed, continuing with normal operation")
                self._discovery_summary = {"errors": ["discovery_failed"]}

            # Run a sequential first collection to avoid startup bursts
            initial_collection_completed = False
            try:
                logger.info("Starting initial sequential collection")
                await self.collector_manager.collect_initial()
                self._first_collection_complete = True
                initial_collection_completed = True
                self.cardinality_monitor.mark_first_run_complete()
                logger.info("Initial collection completed")
            except StartupConfigurationError:
                raise
            except Exception:
                logger.exception("Initial collection failed, continuing with tiered loops")

            # Emit one-time startup summary after discovery + initial collection
            self._log_startup_summary()

            # Start one group-clocked collection loop per collector (#631). Each
            # loop wakes at its collector's earliest-due endpoint group, so every
            # group runs at exactly its solved interval.
            for collector in self.collector_manager.collectors:
                task = asyncio.create_task(
                    self._collector_loop(
                        collector, initial_run_completed=initial_collection_completed
                    )
                )
                self._collector_tasks[collector.__class__.__name__] = task
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)

            logger.info(
                "Started per-collector group-clocked loops",
                task_count=len(self._collector_tasks),
                collectors=list(self._collector_tasks.keys()),
            )

            # Start the adaptive scheduler resolve loop (#617). Same background-
            # task bookkeeping/shutdown pattern as the tier loops above: it
            # recomputes endpoint-group intervals from the org shape on the
            # inventory-TTL cadence and early-re-solves on AIMD budget moves.
            resolve_task = asyncio.create_task(self._scheduler_resolve_loop())
            self._background_tasks.add(resolve_task)
            resolve_task.add_done_callback(self._background_tasks.discard)

            # Wait for first collection cycle to complete (no-op if already done).
            # Track the task so lifespan shutdown cancels it instead of leaking it
            # (F-044) - mirrors the tier-loop / cardinality-loop bookkeeping.
            wait_task = asyncio.create_task(self._wait_for_first_collection())
            self._background_tasks.add(wait_task)
            wait_task.add_done_callback(self._background_tasks.discard)

        except StartupConfigurationError:
            raise
        except Exception:
            logger.exception("Failed during startup collections")
            # Don't crash the server if initial collection fails

    def _on_startup_task_done(self, task: asyncio.Task[None]) -> None:
        """Retrieve startup failures and make configuration failures unhealthy."""
        self._background_tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if isinstance(error, StartupConfigurationError):
            self._startup_configuration_error = error
            logger.error("Startup configuration validation failed", error=str(error))

    async def _run_manual_collector(
        self,
        collector: MetricCollector,
        collector_name: str,
    ) -> None:
        """Run one reserved manual collection without leaking background failures."""
        try:
            await self.collector_manager.run_collector_once(collector, force=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Manual collector run failed", collector=collector_name)

    def _on_manual_collector_task_done(
        self,
        collector_name: str,
        task: asyncio.Task[None],
    ) -> None:
        """Release manual-run state even when a task is cancelled before starting."""
        self._manual_collector_reservations.discard(collector_name)
        self._background_tasks.discard(task)

    async def _interruptible_sleep(self, seconds: float) -> None:
        """Sleep in 1s increments, waking early on shutdown."""
        remaining = float(seconds)
        while remaining > 0 and not self._shutdown_event.is_set():
            wait_time = min(1.0, remaining)
            await asyncio.sleep(wait_time)
            remaining -= wait_time

    async def _collector_loop(
        self,
        collector: MetricCollector,
        *,
        initial_run_completed: bool,
    ) -> None:
        """Group-clocked collection loop for a single collector (#631).

        Each iteration runs the collector once (its gates open exactly for the
        groups that are due), then sleeps until the earliest-due of its enabled
        endpoint groups, capped at one scheduler resolve period so re-solves /
        AIMD / re-enabled groups are picked up promptly. Spurious early wakes are
        cheap no-ops (the gates say "not due" and the loop sleeps again).

        Parameters
        ----------
        collector : MetricCollector
            The collector this loop drives.
        initial_run_completed : bool
            When True (the initial sequential collection already ran), the first
            steady-state wake is delayed by the collector's deterministic phase
            offset so collectors don't all fire together; skipped otherwise so
            readiness after a cold start / restart stays fast (#591).

        """
        manager = self.collector_manager
        scheduler = manager.scheduler
        name = collector.__class__.__name__
        resolve_cap = float(self.settings.scheduler.resolve_interval_seconds)

        try:
            if initial_run_completed:
                await self._interruptible_sleep(collector.phase_offset_seconds())

            while not self._shutdown_event.is_set():
                try:
                    await manager.run_collector_once(collector)
                except asyncio.CancelledError:
                    logger.info("Collector loop cancelled", collector=name)
                    raise
                except Exception:
                    # run_collector_once already swallows per-collector failures at
                    # its own boundary (honest health via /ready + failure_streak);
                    # anything reaching here is unexpected — log and keep looping.
                    logger.exception("Error during collector run", collector=name)

                # Sleep until this collector's earliest-due group, capped at one
                # resolve period. None (no schedulable groups) => just re-check.
                group_names = [g.name for g in collector.get_endpoint_groups()]
                due_in = scheduler.seconds_until_due(group_names)
                wait_seconds = resolve_cap if due_in is None else min(due_in, resolve_cap)
                # Floor at 1s so a just-past due time can't spin the loop.
                await self._interruptible_sleep(max(1.0, wait_seconds))

        except asyncio.CancelledError:
            logger.info("Collector loop cancelled, exiting cleanly", collector=name)
            raise

    async def _wait_for_first_collection(self) -> None:
        """Fallback timer that enables cardinality analysis if the initial run stalls.

        ``collect_initial`` normally sets ``_first_collection_complete`` when it
        finishes; this only fires if that never happened. A fixed 1800s timeout
        (the de-tiered replacement for the old SLOW-interval-derived wait, #631)
        bounds how long cardinality analysis stays disabled after a wedged start.
        """
        if self._first_collection_complete:
            return
        await asyncio.sleep(1800.0)
        if self._first_collection_complete:
            return
        self.cardinality_monitor.mark_first_run_complete()
        self._first_collection_complete = True
        logger.info("First collection cycle complete, cardinality analysis enabled")

    def _log_startup_summary(self) -> None:
        """Log a one-time startup summary with config + discovery details."""
        if self._startup_summary_logged:
            return
        try:
            scheduling = self.collector_manager.get_scheduling_diagnostics()
            log_startup_summary(
                self.settings,
                self._discovery_summary,
                scheduling,
                active_collector_names=self.collector_manager.active_collector_names(),
                disabled_collector_names=self.collector_manager.skipped_collector_names(),
            )
            self._startup_summary_logged = True
        except Exception:
            logger.exception("Failed to log startup summary")

    async def _cardinality_monitor_loop(self) -> None:
        """Background task for periodic cardinality monitoring."""
        # Cadence is operator-tunable via cardinality.monitor_interval_seconds (#554)
        check_interval = self.cardinality_monitor.analysis_interval_seconds

        # Wait 30 seconds after each collection cycle to ensure metrics are updated
        post_collection_delay = 30  # seconds

        logger.info(
            "Starting cardinality monitoring loop",
            check_interval=check_interval,
            post_collection_delay=post_collection_delay,
        )

        try:
            # Initial delay to let collectors run (fixed 330s: ~one medium-cadence
            # cycle + the post-collection settle window, de-tiered #631).
            await asyncio.sleep(300.0 + post_collection_delay)

            while not self._shutdown_event.is_set():
                try:
                    # Run cardinality analysis off the event loop - it iterates
                    # the whole registry synchronously (F-026) - on the serving
                    # pool, isolated from blocked SDK threads (#544).
                    await self._run_registry_work(self.cardinality_monitor.analyze_cardinality)
                except Exception:
                    logger.exception("Error during cardinality analysis")

                # Wait for next check
                remaining_time = float(check_interval)
                while remaining_time > 0 and not self._shutdown_event.is_set():
                    wait_time = min(1.0, remaining_time)
                    await asyncio.sleep(wait_time)
                    remaining_time -= wait_time

        except asyncio.CancelledError:
            logger.info("Cardinality monitoring task cancelled")
            raise

    async def _scheduler_resolve_loop(self) -> None:
        """Background task recomputing the adaptive scheduler's intervals (#617).

        Two cadences share one loop, checked on a fixed 60s tick:

        * **Every 60s** - ``scheduler.needs_resolve()``: an early re-solve when
          the AIMD-effective budget has moved past its hysteresis band (a 429
          burst lowered it, or clean-minute recovery lifted it), so the solver
          reacts to throttling faster than the scheduled cadence.
        * **Every ``settings.scheduler.resolve_interval_seconds``** (default
          900, matching the inventory TTL): a scheduled re-solve from a fresh
          ``OrgShape`` - the "on inventory refresh" hook.

        Both paths call ``inventory.get_org_shape(org_id)`` (cached reads - zero
        extra API calls in the steady state) then the synchronous, pure-CPU
        ``scheduler.resolve(shape)``. Exceptions are swallowed and logged so a
        transient inventory/solve failure never kills the loop; shutdown is
        honoured with the same 1s-increment interruptible wait as the tier
        loops, and cancellation exits cleanly.

        The initial resolve already ran inside ``collect_initial`` (the manager
        lane), so this loop deliberately does not re-solve on entry - the first
        60s tick only re-solves if AIMD already moved the budget.
        """
        scheduler = self.collector_manager.scheduler
        inventory = self.collector_manager.inventory
        org_id = self.settings.meraki.org_id
        if org_id is None:
            logger.warning("Scheduler resolve loop: no org_id resolved; not starting")
            return

        resolve_interval = float(self.settings.scheduler.resolve_interval_seconds)
        check_interval = 60.0

        async def _do_resolve() -> None:
            shape = await inventory.get_org_shape(org_id)
            scheduler.resolve(shape)
            # Refresh per-collector cadence gauges to reflect the new intervals.
            self.collector_manager._emit_cadence_gauges()

        logger.debug(
            "Starting scheduler resolve loop",
            resolve_interval_seconds=resolve_interval,
            check_interval_seconds=check_interval,
        )

        seconds_since_resolve = 0.0
        try:
            while not self._shutdown_event.is_set():
                try:
                    if seconds_since_resolve >= resolve_interval:
                        await _do_resolve()
                        seconds_since_resolve = 0.0
                    elif scheduler.needs_resolve():
                        logger.info("Scheduler re-solving early on AIMD budget change")
                        await _do_resolve()
                        seconds_since_resolve = 0.0
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Scheduler resolve loop iteration failed")

                # Interruptible wait in 1s increments (mirrors the tier loops).
                remaining_time = check_interval
                while remaining_time > 0 and not self._shutdown_event.is_set():
                    wait_time = min(1.0, remaining_time)
                    await asyncio.sleep(wait_time)
                    remaining_time -= wait_time
                seconds_since_resolve += check_interval

        except asyncio.CancelledError:
            logger.info("Scheduler resolve loop cancelled")
            raise

    def _sample_resource_metrics(self) -> None:
        """Sample the exporter's own RSS + CPU usage and update the gauges (#277).

        Cheap, synchronous psutil reads (no I/O, no event-loop blocking risk) -
        errors (e.g. the process handle becoming invalid) are logged and
        swallowed so a transient psutil failure never takes down the sampling
        loop or the exporter itself.
        """
        try:
            memory_bytes = self._resource_process.memory_info().rss
            cpu_percent = self._resource_process.cpu_percent()
        except Exception:
            logger.exception("Failed to sample exporter process resource metrics")
            return
        self._resource_memory_gauge.set(memory_bytes)
        self._resource_cpu_gauge.set(cpu_percent)

    async def _resource_metrics_loop(self) -> None:
        """Background task periodically sampling exporter process resources (#277).

        Deliberately not a full collector tier - just a fixed-cadence psutil
        sample (RSS + CPU percent) feeding two unlabeled singleton gauges.
        ``psutil.Process.cpu_percent()``'s first call always returns 0.0 (no
        prior sample to diff against), so it is primed here - once, before the
        loop's first real reading - regardless of whether shutdown is already
        signalled.
        """
        try:
            self._resource_process.cpu_percent()  # prime; see docstring
        except Exception:
            logger.exception("Failed to prime exporter resource metrics sampler")

        try:
            while not self._shutdown_event.is_set():
                self._sample_resource_metrics()

                remaining_time = float(self._resource_metrics_interval_seconds)
                while remaining_time > 0 and not self._shutdown_event.is_set():
                    wait_time = min(1.0, remaining_time)
                    await asyncio.sleep(wait_time)
                    remaining_time -= wait_time
        except asyncio.CancelledError:
            logger.info("Resource metrics sampling task cancelled")
            raise

    def create_app(self) -> FastAPI:
        """Create the FastAPI application.

        Returns
        -------
        FastAPI
            The configured FastAPI application.

        """
        app = FastAPI(
            title="Meraki Dashboard Exporter",
            description="Prometheus exporter for Cisco Meraki Dashboard metrics",
            version=__version__,
            openapi_url=None,
            lifespan=self.lifespan,
        )

        static_dir = Path(__file__).parent / "static"
        app.mount("/static", StaticFiles(directory=static_dir), name="static")

        # Instrument FastAPI with tracing
        self.tracing.instrument_fastapi(app)

        # Store reference to templates in app state
        app.state.templates = self.templates
        app.state.exporter = self

        def _render_error_page(
            request: Request,
            *,
            status_code: int,
            heading: str,
            message: str | None = None,
            detail: str | None = None,
            return_href: str | None = None,
            return_label: str | None = None,
            headers: dict[str, str] | None = None,
        ) -> HTMLResponse:
            return cast(
                HTMLResponse,
                app.state.templates.TemplateResponse(
                    request,
                    "error.html",
                    context={
                        "heading": heading,
                        "status_code": status_code,
                        "message": message,
                        "detail": detail,
                        "return_href": return_href,
                        "return_label": return_label,
                    },
                    status_code=status_code,
                    headers=headers,
                ),
            )

        @app.middleware("http")
        async def _ui_exposure_guard(
            request: Request,
            call_next: Any,
        ) -> Response:
            """Gate sensitive GET UIs by ui_enabled + optional bearer token (#558).

            Default posture is unchanged (open) unless the operator sets
            ``server.api_token`` (token-gate) or ``server.ui_enabled=false``
            (suppress the human UI). ``/metrics`` and the probes stay open.
            """
            api_token_setting = self.settings.server.api_token
            api_token = (
                api_token_setting.get_secret_value() if api_token_setting is not None else None
            )
            if request.method == "POST" and request.url.path in CONTROL_POST_PATHS:
                header = request.headers.get("authorization", "")
                if (
                    not api_token
                    or not api_token.strip()
                    or not _bearer_token_matches(header, api_token)
                ):
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "Invalid or missing API token"},
                    )
            decision = ui_guard_decision(
                method=request.method,
                path=request.url.path,
                ui_enabled=self.settings.server.ui_enabled,
                api_token=api_token,
                auth_header=request.headers.get("authorization", ""),
            )
            if decision is not None:
                status_code, detail = decision
                if status_code == 401 and _is_browser_html_request(request):
                    return _render_error_page(
                        request,
                        status_code=401,
                        heading="Authentication required",
                        message="This page requires an Authorization: Bearer <token> header.",
                        detail=(
                            "Send the configured API token in the Authorization header "
                            "(for example via curl or an authenticating reverse proxy). "
                            "The exporter does not provide browser login or session cookies."
                        ),
                        return_href="/",
                        return_label="Back to Overview",
                        headers={"Vary": "Accept"},
                    )
                response_headers = (
                    {"Vary": "Accept"}
                    if status_code == 401
                    and request.url.path in SENSITIVE_HTML_PAGE_PATHS
                    and not (
                        request.url.path == "/status"
                        and request.query_params.get("format") == "json"
                    )
                    else None
                )
                return JSONResponse(
                    status_code=status_code,
                    content={"detail": detail},
                    headers=response_headers,
                )
            return await call_next(request)  # type: ignore[no-any-return]

        @app.get("/", response_class=HTMLResponse)
        async def root(request: Request) -> HTMLResponse:
            """Root endpoint with HTML landing page."""
            # Get exporter instance from app state
            exporter = app.state.exporter

            # Get collector information with health status
            collectors = []
            for collector in exporter.collector_manager.collectors:
                # Only show active collectors
                if collector.is_active:
                    collector_name = collector.__class__.__name__
                    health = exporter.collector_manager.collector_health.get(collector_name, {})

                    # Calculate completed-run display state (#1469)
                    total_runs = health.get("total_runs", 0)
                    total_successes = health.get("total_successes", 0)
                    total_failures = health.get("total_failures", 0)
                    is_running = exporter.collector_manager.is_collector_running(collector_name)
                    display = build_collector_display_state(
                        total_successes=total_successes,
                        total_failures=total_failures,
                        is_running=is_running,
                    )

                    # Calculate last success age
                    last_success_time = health.get("last_success_time")
                    if last_success_time:
                        last_success_age = int(time.time() - last_success_time)
                        if last_success_age < 60:
                            last_success_str = f"{last_success_age}s ago"
                        elif last_success_age < 3600:
                            last_success_str = f"{last_success_age // 60}m ago"
                        else:
                            last_success_str = f"{last_success_age // 3600}h ago"
                    else:
                        last_success_str = "Never"

                    collectors.append({
                        "name": collector_name.replace("Collector", ""),
                        "key": collector_name,
                        "cadence": f"{collector.collector_cadence_seconds():.0f}s",
                        "failure_streak": health.get("failure_streak", 0),
                        "last_success": last_success_str,
                        "total_runs": total_runs,
                        "is_running": is_running,
                        **display,
                    })

            # Get skipped collectors
            skipped_collectors = exporter.collector_manager.skipped_collectors

            # Get organization count (if available)
            org_count = 1 if exporter.settings.meraki.org_id else "All"

            # Get real-time metrics stats. This iterates the whole registry
            # synchronously, so offload it to the serving pool (F-026/#544).
            try:
                metrics_stats = await exporter._run_registry_work(
                    exporter._get_metrics_stats,
                    wait_for_slot=False,
                )
            except RegistryWorkSaturatedError:
                return _render_error_page(
                    request,
                    status_code=503,
                    heading="Service Unavailable",
                    message="Registry work is temporarily saturated",
                    headers={"Retry-After": REGISTRY_RETRY_AFTER_SECONDS},
                )
            scheduling = exporter.collector_manager.get_scheduling_diagnostics()
            health_failed, health_reason = exporter._liveness_check()

            context = {
                "version": __version__,
                "uptime": exporter._format_uptime(),
                "collector_count": len(collectors),
                "org_count": org_count,
                "metric_count": metrics_stats["metric_count"],
                "timeseries_count": metrics_stats["timeseries_count"],
                "collectors": collectors,
                "skipped_collectors": skipped_collectors,
                "org_id": exporter.settings.meraki.org_id,
                "scheduling": scheduling,
                "control_api_enabled": exporter.settings.server.api_token is not None,
                "health_failed": health_failed,
                "health_reason": health_reason,
            }

            return app.state.templates.TemplateResponse(request, "index.html", context=context)  # type: ignore[no-any-return]

        @app.get("/health")
        async def health() -> JSONResponse:
            """Liveness endpoint with a dead-man switch (F-043).

            Returns 200 while the exporter is starting up or collecting
            successfully, and 503 once it is wedged - no collector has succeeded
            within the liveness staleness threshold - so Kubernetes/Docker
            restart the pod instead of leaving it serving stale/empty metrics.
            """
            exporter = app.state.exporter
            wedged, reason = exporter._liveness_check()
            if wedged:
                logger.error("Liveness dead-man switch tripped", reason=reason)
                return JSONResponse(
                    status_code=503,
                    content={"status": "unhealthy", "reason": reason},
                )
            return JSONResponse(status_code=200, content={"status": "healthy"})

        @app.get("/ready")
        async def readiness() -> JSONResponse:
            """Readiness probe - returns 200 when initial collection is complete.

            Returns 503 until every collector owning an enabled priority-<=3
            endpoint group has completed a successful run (#631). Config-only
            collectors (all priority-4 groups) are excluded so readiness probes
            aren't blocked waiting on slow config data.
            """
            exporter = app.state.exporter
            manager = exporter.collector_manager
            status = manager.get_readiness_status()

            if status["ready"]:
                return JSONResponse(status_code=200, content=status)
            return JSONResponse(status_code=503, content=status)

        @app.get("/metrics", response_class=Response)
        async def metrics(request: Request) -> Response:
            """Prometheus metrics endpoint."""
            # Offload the synchronous registry serialization and optional gzip
            # compression to the dedicated serving pool so a large registry
            # does not block the event loop (F-026) and scrapes never queue
            # behind blocked SDK threads (#544: the default executor is the
            # bounded meraki-sdk pool). prometheus_client's registry is thread-safe.
            exporter = app.state.exporter
            accept_header = ",".join(request.headers.getlist("accept"))
            accept_encoding_header = ",".join(request.headers.getlist("accept-encoding"))
            try:
                data, media_type, headers = await exporter._run_registry_work(
                    _render_metrics_payload,
                    accept_header,
                    accept_encoding_header,
                    wait_for_slot=False,
                )
            except RegistryWorkSaturatedError:
                return Response(
                    content="Registry work is temporarily saturated",
                    status_code=503,
                    media_type="text/plain",
                    headers={"Retry-After": REGISTRY_RETRY_AFTER_SECONDS},
                )

            return Response(
                content=data,
                media_type=media_type,
                headers=headers,
            )

        # Setup cardinality monitoring endpoint
        setup_cardinality_endpoint(
            app,
            self.cardinality_monitor,
            partial(self._run_registry_work, wait_for_slot=False),
        )

        def _render_saturated_response(request: Request) -> Response:
            if _is_browser_html_request(request):
                return _render_error_page(
                    request,
                    status_code=503,
                    heading="Service Unavailable",
                    message="Registry work is temporarily saturated",
                    headers={"Retry-After": REGISTRY_RETRY_AFTER_SECONDS},
                )
            return Response(
                content="Registry work is temporarily saturated",
                status_code=503,
                media_type="text/plain",
                headers={"Retry-After": REGISTRY_RETRY_AFTER_SECONDS},
            )

        @app.exception_handler(RegistryWorkSaturatedError)
        async def registry_work_saturated(
            request: Request, _exc: RegistryWorkSaturatedError
        ) -> Response:
            """Answer a registry-backed endpoint that found both registry workers busy."""
            return _render_saturated_response(request)

        @app.get("/clients", response_class=HTMLResponse)
        async def clients(
            request: Request,
            page: int = Query(default=1, ge=1),
            page_size: int = Query(
                default=CLIENTS_DEFAULT_PAGE_SIZE,
                ge=1,
                le=CLIENTS_MAX_PAGE_SIZE,
            ),
        ) -> HTMLResponse:
            """Client data visualization endpoint."""
            # Get exporter instance from app state
            exporter = app.state.exporter

            # Check if client collection is enabled
            if not exporter.settings.clients.enabled:
                return _render_error_page(
                    request,
                    status_code=404,
                    heading="Client data collection is disabled",
                    message="Set MERAKI_EXPORTER_CLIENTS__ENABLED=true to enable.",
                )

            # Get client store and DNS resolver from collector
            client_store = None
            dns_resolver = None
            clients_collector = exporter.collector_manager.get_collector_by_class_name(
                "ClientsCollector"
            )
            if clients_collector is not None and clients_collector.is_active:
                client_store = getattr(clients_collector, "client_store", None)
                dns_resolver = getattr(clients_collector, "dns_resolver", None)

            if not client_store:
                return _render_error_page(
                    request,
                    status_code=500,
                    heading="Client collector not found",
                )

            # The store traversal and aggregate statistics are O(n), so keep
            # them off the event loop and out of both the SDK and registry
            # pools. Admission is fail-fast so repeated UI requests cannot
            # accumulate an executor queue.
            try:
                snapshot = await exporter._run_client_page_work(
                    lambda: client_store.get_page_snapshot(page=page, page_size=page_size)
                )
            except ClientPageWorkSaturatedError:
                return _render_error_page(
                    request,
                    status_code=503,
                    heading="Service Unavailable",
                    message="Client page generation is busy; retry shortly.",
                    headers={"Retry-After": REGISTRY_RETRY_AFTER_SECONDS},
                )

            # Sort and group only the capped page, never the full client cache.
            page_clients = snapshot.clients
            page_clients.sort(key=lambda c: (c.networkName or "", c.display_name))

            # Group by network
            clients_by_network: dict[str, list[Any]] = {}
            for client in page_clients:
                network_key = f"{client.networkName or 'Unknown'} ({client.networkId or 'Unknown'})"
                if network_key not in clients_by_network:
                    clients_by_network[network_key] = []
                clients_by_network[network_key].append(client)

            # Get DNS cache statistics
            dns_cache_stats = dns_resolver.get_cache_stats() if dns_resolver else {}

            context = {
                "version": __version__,
                "clients_by_network": clients_by_network,
                "total_clients": snapshot.total_clients,
                "online_clients": snapshot.online_clients,
                "offline_clients": snapshot.total_clients - snapshot.online_clients,
                "network_count": snapshot.network_count,
                "current_page": snapshot.page,
                "total_pages": snapshot.total_pages,
                "page_size": page_size,
                "has_previous": snapshot.page > 1,
                "has_next": snapshot.page < snapshot.total_pages,
                "previous_page": snapshot.page - 1,
                "next_page": snapshot.page + 1,
                "cache_ttl": exporter.settings.clients.cache_ttl,
                "dns_cache_stats": dns_cache_stats,
                "control_api_enabled": exporter.settings.server.api_token is not None,
            }

            return app.state.templates.TemplateResponse(request, "clients.html", context=context)  # type: ignore[no-any-return]

        @app.get("/status", response_class=HTMLResponse)
        async def status(request: Request, format: str | None = None) -> Response:  # noqa: A002
            """Exporter self-health status dashboard."""
            exporter = app.state.exporter
            try:
                network_filter = await exporter._run_registry_work(
                    exporter.status_service.get_network_filter_status,
                    wait_for_slot=False,
                )
            except RegistryWorkSaturatedError:
                return _render_saturated_response(request)
            snapshot = exporter.status_service.get_snapshot(network_filter=network_filter)

            if format == "json":
                return JSONResponse(content=snapshot.to_dict())

            context = snapshot.to_dict()
            for collector in context["collectors"]:
                collector.update(
                    build_collector_display_state(
                        total_successes=collector["total_successes"],
                        total_failures=collector["total_failures"],
                        is_running=collector["is_running"],
                    )
                )

            return app.state.templates.TemplateResponse(  # type: ignore[no-any-return]
                request,
                "status.html",
                context=context,
            )

        @app.get("/config")
        async def config_view() -> JSONResponse:
            """Redacted effective-configuration view (#312).

            Returns the resolved settings as JSON with all secrets masked (see
            ``build_effective_config``). Gated as a sensitive GET by the
            ui-exposure middleware (ui_enabled + optional bearer token).
            """
            exporter = app.state.exporter
            return JSONResponse(content=build_effective_config(exporter.settings))

        @app.post("/api/clients/clear-dns-cache")
        async def clear_dns_cache(request: FastAPIRequest) -> dict[str, str]:
            """Clear the DNS cache through the authenticated control API."""
            # Get exporter instance from app state
            exporter = app.state.exporter

            # Fail-closed bearer-token guard (F-L8-01 / #695)
            exporter._check_api_token(request)

            # Check if client collection is enabled
            if not exporter.settings.clients.enabled:
                return {"status": "error", "message": "Client collection is disabled"}

            # Get DNS resolver from collector
            dns_resolver = None
            clients_collector = exporter.collector_manager.get_collector_by_class_name(
                "ClientsCollector"
            )
            if clients_collector is not None and clients_collector.is_active:
                dns_resolver = getattr(clients_collector, "dns_resolver", None)

            if not dns_resolver:
                return {"status": "error", "message": "DNS resolver not found"}

            # Clear the cache
            dns_resolver.clear_cache()
            return {"status": "success", "message": "DNS cache cleared"}

        @app.post("/api/collectors/trigger")
        async def trigger_collector(
            request: FastAPIRequest,
            payload: CollectorTriggerRequest,
        ) -> dict[str, str]:
            """Trigger a collector run through the authenticated control API."""
            exporter = app.state.exporter

            # Fail-closed bearer-token guard (F-L8-01 / #695)
            exporter._check_api_token(request)

            collector = exporter.collector_manager.get_collector_by_name(payload.collector)
            if collector is None:
                return {
                    "status": "error",
                    "message": f"Collector '{payload.collector}' not found",
                }

            collector_name = collector.__class__.__name__
            if not collector.is_active:
                return {
                    "status": "error",
                    "message": f"Collector '{collector_name}' is disabled",
                }

            if (
                collector_name in exporter._manual_collector_reservations
                or exporter.collector_manager.is_collector_running(collector_name)
            ):
                return {
                    "status": "running",
                    "message": f"Collector '{collector_name}' is already running",
                }

            # There is no await between the check and this reservation, so
            # concurrent requests cannot all report started before the new task
            # reaches CollectorManager's own run lock.
            exporter._manual_collector_reservations.add(collector_name)
            # force=True so a manual trigger fetches every group regardless of its
            # gate (otherwise in-window groups would silently no-op) — #631.
            try:
                task = asyncio.create_task(
                    exporter._run_manual_collector(collector, collector_name),
                    name=f"manual_{collector_name}",
                )
            except BaseException:
                exporter._manual_collector_reservations.discard(collector_name)
                raise
            exporter._background_tasks.add(task)
            task.add_done_callback(partial(exporter._on_manual_collector_task_done, collector_name))

            return {
                "status": "started",
                "message": f"Collector '{collector_name}' triggered",
            }

        @app.post("/api/webhooks/meraki")
        async def webhook_receiver(request: FastAPIRequest) -> dict[str, str]:
            """Meraki webhook receiver endpoint.

            This endpoint receives and processes webhook events from Meraki Dashboard.
            Events are validated and tracked via Prometheus metrics.

            Parameters
            ----------
            request : FastAPIRequest
                The incoming webhook request.

            Returns
            -------
            dict[str, str]
                Status response.

            Raises
            ------
            HTTPException
                If webhooks are disabled, validation fails, or processing errors occur.

            """
            # Get exporter instance from app state
            exporter = app.state.exporter

            # Check if webhooks are enabled
            if not exporter.settings.webhooks.enabled or not exporter.webhook_handler:
                raise HTTPException(
                    status_code=404,
                    detail="Webhook receiver is not enabled",
                )

            # Validate content type
            content_type = request.headers.get("content-type", "")
            if "application/json" not in content_type:
                logger.warning(
                    "Invalid content type for webhook",
                    content_type=content_type,
                )
                exporter.webhook_handler.record_validation_failure("invalid_content_type")
                raise HTTPException(
                    status_code=400,
                    detail="Content-Type must be application/json",
                )

            # Read the body while enforcing a hard byte cap regardless of the
            # Content-Length header (F-103). A chunked / Content-Length-absent
            # request must not be able to buffer an unbounded body before the
            # shared secret is validated, so we stream and abort the moment the
            # accumulated size exceeds the configured maximum. The early
            # Content-Length short-circuit below is a cheap fast-reject; the
            # streaming counter is the authoritative guard.
            max_size = exporter.settings.webhooks.max_payload_size

            content_length = request.headers.get("content-length")
            if content_length:
                try:
                    declared_size = int(content_length)
                except ValueError:
                    declared_size = 0
                if declared_size > max_size:
                    logger.warning(
                        "Webhook payload too large",
                        size=declared_size,
                        max_size=max_size,
                    )
                    exporter.webhook_handler.record_validation_failure("payload_too_large")
                    raise HTTPException(
                        status_code=413,
                        detail=f"Payload too large (max: {max_size} bytes)",
                    )

            body = bytearray()
            async for chunk in request.stream():
                remaining = max_size - len(body)
                if len(chunk) > remaining:
                    logger.warning(
                        "Webhook payload too large",
                        size=len(body) + len(chunk),
                        max_size=max_size,
                    )
                    exporter.webhook_handler.record_validation_failure("payload_too_large")
                    raise HTTPException(
                        status_code=413,
                        detail=f"Payload too large (max: {max_size} bytes)",
                    )
                body.extend(chunk)

            # Parse JSON body from the (size-capped) buffer.
            try:
                payload_data = json.loads(bytes(body))
            except Exception as e:
                logger.error("Failed to parse webhook JSON", error=str(e))
                exporter.webhook_handler.record_validation_failure("invalid_json")
                raise HTTPException(
                    status_code=400,
                    detail="Invalid JSON payload",
                ) from e

            # Process webhook
            result = exporter.webhook_handler.process_webhook(payload_data)

            if result.outcome is WebhookOutcome.REJECTED:
                status_code = (
                    401 if result.failure_reason is WebhookFailureReason.AUTHENTICATION else 400
                )
                raise HTTPException(
                    status_code=status_code,
                    detail="Webhook validation failed",
                )
            if result.outcome is WebhookOutcome.FAILED:
                raise HTTPException(status_code=500, detail="Webhook processing failed")
            if result.outcome is WebhookOutcome.DUPLICATE:
                return {"status": "duplicate", "message": "Webhook already processed"}
            if result.outcome is WebhookOutcome.STALE:
                return {"status": "stale", "message": "Stale webhook acknowledged"}

            # Return success
            return {"status": "success", "message": "Webhook processed"}

        return app


# Global app instance to prevent multiple initializations
_app_instance: FastAPI | None = None


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the FastAPI application.

    Parameters
    ----------
    settings : Settings | None
        Pre-built settings to reuse (threaded from ``main()`` so ``Settings()``
        is constructed exactly once on a normal server start, #635). When
        ``None`` a fresh ``Settings()`` is built.

    Returns
    -------
    FastAPI
        The configured FastAPI application.

    """
    global _app_instance
    if _app_instance is None:
        exporter = ExporterApp(settings=settings)
        _app_instance = exporter.create_app()
    assert _app_instance is not None  # Type checker hint
    return _app_instance
