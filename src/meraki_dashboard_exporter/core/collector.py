"""Base collector interface and registry."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Coroutine, Sequence
from typing import TYPE_CHECKING, Any, ClassVar, Protocol

from opentelemetry import trace
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, Info
from prometheus_client.core import REGISTRY

from ..core.api_facade import run_call_counter
from ..core.batch_processing import process_in_batches_with_errors
from ..core.cardinality import CardinalityConfig, normalize_metric_name
from ..core.constants.metrics_constants import CollectorMetricName
from ..core.error_handling import ErrorCategory, NothingCollectedError, categorize_error
from ..core.exemplars import add_exemplar
from ..core.logging import get_logger
from ..core.metrics import LabelName

if TYPE_CHECKING:
    from meraki import DashboardAPI

    from ..services.inventory import OrganizationInventory
    from .config import Settings
    from .metric_expiration import MetricExpirationManager
    from .org_health import OrgHealthTracker
    from .otel_data_logs import DataLogEmitter
    from .scheduler import EndpointGroup, EndpointGroupName, EndpointScheduler

logger = get_logger(__name__)


class MetricCollector(ABC):
    """Abstract base class for metric collectors.

    Parameters
    ----------
    api : DashboardAPI
        Meraki Dashboard API client.
    settings : Settings
        Application settings.
    inventory : OrganizationInventory
        Shared cache of organizations, networks and devices.
    registry : CollectorRegistry | None
        Prometheus collector registry, defaults to the global registry.

    """

    # Endpoint groups this collector owns for adaptive scheduling (#617 §1c).
    # Coordinators override this in Wave 2 (sub-collector groups are declared on
    # their coordinator — one file = one owner); the base declares none.
    endpoint_groups: ClassVar[tuple[EndpointGroup, ...]] = ()

    # None uses aggregate backoff; a named domain uses its own and global backoff.
    org_health_source: ClassVar[str | None] = None

    # Set True for the duration of a forced run (manual trigger) so every group's
    # gate opens regardless of its schedule (#631); the manager toggles it.
    _force_run: bool = False

    # Class-level performance metrics shared by all collectors
    _collector_duration: Histogram | None = None
    _collector_errors: Counter | None = None
    _collector_last_success: Gauge | None = None
    _collector_api_calls: Counter | None = None
    _collector_smoothing_window: Gauge | None = None
    _collector_start_offset: Gauge | None = None

    # Flag to ensure we initialize only once
    _metrics_initialized: bool = False

    # Whether this collector is actively collecting metrics
    # Subclasses can override this based on their configuration
    @property
    def is_active(self) -> bool:
        """Check if this collector is actively collecting metrics.

        Returns
        -------
        bool
            True if the collector is active, False otherwise.

        """
        return True

    @property
    def inactive_reason(self) -> str:
        """Why ``is_active`` is false, phrased for an operator reading a summary.

        Only read when ``is_active`` is false. Subclasses that gate themselves on
        a setting name the setting, so a startup summary can say which switch to
        flip rather than reporting the collector as enabled (MDE-0067).
        """
        return "disabled by configuration"

    def __init__(
        self,
        api: DashboardAPI,
        settings: Settings,
        inventory: OrganizationInventory,
        registry: CollectorRegistry | None = None,
        expiration_manager: MetricExpirationManager | None = None,
        rate_limiter: Any | None = None,
        scheduler: EndpointScheduler | None = None,
        data_log_emitter: DataLogEmitter | None = None,
        org_health_tracker: OrgHealthTracker | None = None,
    ) -> None:
        """Initialize the metric collector with API client and settings.

        Parameters
        ----------
        api : DashboardAPI
            Meraki Dashboard API client.
        settings : Settings
            Application settings.
        inventory : OrganizationInventory
            Shared cache of organizations, networks and devices. It applies the
            configured network filter.
        registry : CollectorRegistry | None
            Prometheus collector registry, defaults to the global registry.
        expiration_manager : MetricExpirationManager | None
            Manager for tracking and expiring stale metrics. If provided,
            the _set_metric() helper will automatically track metric updates.
        rate_limiter : Any | None
            Optional rate limiter to gate API calls per organization.
        scheduler : EndpointScheduler | None
            Adaptive endpoint scheduler (#617). When provided, the gate helpers
            (``_should_run_group`` etc.) consult it; when ``None`` (tests /
            standalone), gates fail open (always-run, no per-series TTL).
        data_log_emitter : DataLogEmitter | None
            Shared OTLP data-log emitter (#622) for high-cardinality per-entity
            product data. Sub-collectors reach it via
            ``self.parent.data_log_emitter``; ``None`` (tests / logs disabled)
            means producers gate on ``is_event_enabled`` and no-op.
        org_health_tracker : OrgHealthTracker | None
            Shared backoff state for organization collection.

        """
        self.api = api
        self.settings = settings
        self.registry = registry or REGISTRY
        self.inventory = inventory
        self.expiration_manager = expiration_manager
        self.rate_limiter = rate_limiter
        self.scheduler = scheduler
        self.data_log_emitter = data_log_emitter
        self.org_health_tracker = org_health_tracker
        self._metrics: dict[str, Any] = {}
        # Series last seen per gauge and scope, for _expire_absent_series.
        self._scoped_series: dict[tuple[Gauge, tuple[str, ...]], set[frozenset[tuple[str, str]]]]
        self._scoped_series = {}

        # Per-metric cardinality control (#309): families named in
        # cardinality.disabled_metrics are created UNREGISTERED (never exposed
        # on /metrics) and skipped by expiration tracking. Names are stored
        # normalized (trailing `_total` stripped) by CardinalityConfig.
        self._disabled_metrics: frozenset[str] = CardinalityConfig.from_settings(
            settings
        ).disabled_metrics

        # Initialize performance metrics only once
        if not MetricCollector._metrics_initialized:
            MetricCollector._initialize_performance_metrics(
                buckets=self.settings.monitoring.histogram_buckets
            )
            MetricCollector._metrics_initialized = True

        self._initialize_metrics()
        self._initialize_collector()

    def _initialize_collector(self) -> None:
        """Initialize collector-specific state after metric registration."""
        return None

    @abstractmethod
    def _initialize_metrics(self) -> None:
        """Initialize Prometheus metrics."""
        ...

    @abstractmethod
    async def _collect_impl(self) -> None:
        """Implement metric collection from the Meraki API.

        Subclasses should implement this method instead of collect().
        """
        ...

    async def _collect_organizations(
        self,
        worker: Callable[[dict[str, Any]], Coroutine[Any, Any, bool | None]],
        *,
        organizations: list[dict[str, Any]] | None = None,
        batch_size: int | None = None,
        batch_delay: float = 0.0,
    ) -> int:
        """Run organization work under the shared backoff and failure rule.

        Startup pins inventory to one organization. Direct collectors without
        startup still share this path. A worker's explicit False, or an
        exception, means it collected nothing; a normal empty answer is success.
        """
        if organizations is None:
            organizations = await self.inventory.get_organizations()
        if not organizations:
            return 0

        eligible = []
        for org in organizations:
            if self.org_health_tracker is not None and not self.org_health_tracker.should_collect(
                org["id"], source=self.org_health_source
            ):
                self._on_org_backoff(org)
            else:
                eligible.append(org)

        async def run_org(org: dict[str, Any]) -> bool:
            try:
                return await worker(org) is not False
            except Exception as exc:
                logger.error(
                    "Organization collection failed",
                    org_id=org["id"],
                    error_type=type(exc).__name__,
                )
                return False

        concurrency = self.settings.api.concurrency_limit
        results = await process_in_batches_with_errors(
            eligible,
            run_org,
            batch_size=batch_size or concurrency,
            delay_between_batches=batch_delay,
            max_concurrency=concurrency,
            item_description="organization",
        )
        successes = sum(result is True for _, result in results)
        if not successes:
            raise NothingCollectedError(
                type(self).__name__,
                attempted=len(eligible),
                failed=len(results),
                skipped_backoff=len(organizations) - len(eligible),
            )
        return successes

    def _on_org_backoff(self, org: dict[str, Any]) -> None:
        """Report a skipped organization before recording the run as failed."""
        logger.debug("Skipping organization in backoff", org_id=org["id"])

    async def collect(self) -> None:
        """Collect metrics from the Meraki API with performance tracking and tracing.

        The duration observation is per logical run and starts only after the
        manager has acquired both the per-collector lock and global admission
        capacity. It therefore measures collector-body wall clock and excludes
        lock/admission queue wait.
        """
        collector_name = self.__class__.__name__
        start_time = time.time()
        run_started_at = time.monotonic()

        # Get tracer for distributed tracing (returns no-op tracer if not configured)
        tracer = trace.get_tracer(__name__)

        with tracer.start_as_current_span(f"collect.{collector_name}") as span:
            # Set initial span attributes
            span.set_attribute("collector.name", collector_name)
            span.set_attribute("collector.active", self.is_active)
            span.set_attribute("collector.smoothing_enabled", self.settings.api.smoothing_enabled)

            # #648: attach the owning scheduler endpoint group(s) so self-o11y
            # traces can correlate observed API latency/cardinality back to the
            # scheduler's own budget/interval decisions without inferring it from
            # the HTTP URL path.
            groups = self.get_endpoint_groups()
            if groups:
                span.set_attribute(
                    "scheduler.endpoint_groups",
                    ",".join(g.name.value for g in groups),
                )

            counter_token = run_call_counter.set(self._track_api_call)
            try:
                self._record_smoothing_metrics()
                await self._collect_impl()

                # Record success
                duration = time.time() - start_time

                # Set duration on span
                span.set_attribute("collector.duration_seconds", duration)
                span.set_status(trace.Status(trace.StatusCode.OK))

                self._observe_duration(duration)

                if MetricCollector._collector_last_success is not None:
                    MetricCollector._collector_last_success.labels(
                        **{LabelName.COLLECTOR.value: collector_name},
                    ).set(time.time())
                else:
                    logger.warning("Collector last success metric not initialized")

                logger.debug(
                    "Collector completed successfully",
                    collector=collector_name,
                    duration=f"{duration:.2f}s",
                )

            except Exception as e:
                # Record error
                duration = time.time() - start_time

                # Set error on span
                span.set_attribute("collector.duration_seconds", duration)
                span.set_status(trace.Status(trace.StatusCode.ERROR, str(e)))
                span.record_exception(e)

                self.record_failed_run(duration, type(e).__name__)

                logger.error(
                    "Collector failed",
                    collector=collector_name,
                    duration=f"{duration:.2f}s",
                    error=str(e),
                    error_type=type(e).__name__,
                )
                raise

            finally:
                run_call_counter.reset(counter_token)
                # Also reached by a cancellation, which is how a timeout arrives.
                if self.scheduler is not None:
                    self.scheduler.finish_run([g.name for g in groups], started_at=run_started_at)

    def _observe_duration(self, duration: float, error_type: str = "") -> None:
        """Record how long a run took, with an error type only when it failed.

        An empty label value is the same as an absent label in Prometheus, and
        the OTLP bridge leaves it out.
        """
        if MetricCollector._collector_duration is None:
            logger.warning("Collector duration metric not initialized")
            return
        # Record once, attaching trace context as an exemplar when active.
        add_exemplar(
            MetricCollector._collector_duration,
            value=duration,
            labels={
                LabelName.COLLECTOR.value: self.__class__.__name__,
                LabelName.ERROR_TYPE.value: error_type,
            },
        )

    def record_failed_run(self, duration: float, error_type: str) -> None:
        """Count one failed run: its duration with the error type, and one error.

        ``collect()`` calls this for an exception. ``CollectorManager`` calls it when the
        run deadline cancels ``collect()``, which cannot tell that from a shutdown.

        Parameters
        ----------
        duration : float
            Seconds the run took before it failed.
        error_type : str
            Class name of the exception that ended the run.

        """
        self._observe_duration(duration, error_type)
        if MetricCollector._collector_errors is None:
            logger.warning("Collector errors metric not initialized")
            return
        # Record once, attaching trace context as an exemplar when active.
        add_exemplar(
            MetricCollector._collector_errors,
            value=1,
            labels={
                LabelName.COLLECTOR.value: self.__class__.__name__,
                LabelName.ERROR_TYPE.value: error_type,
            },
        )

    def _is_metric_disabled(self, name: str) -> bool:
        """Whether a metric family is disabled via ``cardinality.disabled_metrics``.

        Parameters
        ----------
        name : str
            Metric family wire name (a trailing ``_total`` is normalized away
            on both sides, so counters match either spelling).

        Returns
        -------
        bool
            True if the family must not be exposed.

        """
        return normalize_metric_name(str(name)) in self._disabled_metrics

    def _registry_for(self, name: str) -> CollectorRegistry | None:
        """Return the registry for a new metric, or None when it is disabled (#309).

        A disabled family is still constructed (so collector code can keep
        calling ``.labels().set()`` unchanged) but never registered, i.e. it
        never appears on ``/metrics``.
        """
        if self._is_metric_disabled(name):
            logger.info(
                "Metric family disabled via cardinality.disabled_metrics; not registering",
                metric=str(name),
                collector=self.__class__.__name__,
            )
            return None
        return self.registry

    def _create_gauge(
        self,
        name: str,
        documentation: str,
        labelnames: list[str] | None = None,
    ) -> Gauge:
        """Create and register a Gauge metric.

        Parameters
        ----------
        name : str
            Metric name.
        documentation : str
            Metric description.
        labelnames : list[str] | None
            Label names for the metric.

        Returns
        -------
        Gauge
            The created gauge metric.

        """
        gauge = Gauge(
            name,
            documentation,
            labelnames=labelnames or [],
            registry=self._registry_for(name),
        )
        self._metrics[name] = gauge
        return gauge

    def _create_counter(
        self,
        name: str,
        documentation: str,
        labelnames: list[str] | None = None,
    ) -> Counter:
        """Create and register a Counter metric.

        Parameters
        ----------
        name : str
            Metric name.
        documentation : str
            Metric description.
        labelnames : list[str] | None
            Label names for the metric.

        Returns
        -------
        Counter
            The created counter metric.

        """
        counter = Counter(
            name,
            documentation,
            labelnames=labelnames or [],
            registry=self._registry_for(name),
        )
        self._metrics[name] = counter
        return counter

    def _create_histogram(
        self,
        name: str,
        documentation: str,
        labelnames: list[str] | None = None,
        buckets: list[float] | None = None,
    ) -> Histogram:
        """Create and register a Histogram metric.

        Parameters
        ----------
        name : str
            Metric name.
        documentation : str
            Metric description.
        labelnames : list[str] | None
            Label names for the metric.
        buckets : list[float] | None
            Bucket boundaries for the histogram.

        Returns
        -------
        Histogram
            The created histogram metric.

        """
        histogram = Histogram(
            name,
            documentation,
            labelnames=labelnames or [],
            buckets=buckets or Histogram.DEFAULT_BUCKETS,
            registry=self._registry_for(name),
        )
        self._metrics[name] = histogram
        return histogram

    def _create_info(
        self,
        name: str,
        documentation: str,
        labelnames: list[str] | None = None,
    ) -> Info:
        """Create and register an Info metric.

        Parameters
        ----------
        name : str
            Metric name.
        documentation : str
            Metric description.
        labelnames : list[str] | None
            Label names for the metric.

        Returns
        -------
        Info
            The created info metric.

        """
        info = Info(
            name,
            documentation,
            labelnames=labelnames or [],
            registry=self._registry_for(name),
        )
        self._metrics[name] = info
        return info

    def _track_api_call(self, endpoint: str) -> None:
        """Count one API call. Only the API facade calls this, so a call is never counted twice.

        Parameters
        ----------
        endpoint : str
            The API endpoint being called.

        """
        # Log the API call at DEBUG level
        logger.debug(
            "API call tracked",
            collector=self.__class__.__name__,
            endpoint=endpoint,
        )

        # Always try to track (metrics should be initialized)
        if MetricCollector._collector_api_calls is not None:
            # Record once, attaching trace context as an exemplar when active.
            add_exemplar(
                MetricCollector._collector_api_calls,
                value=1,
                labels={
                    LabelName.COLLECTOR.value: self.__class__.__name__,
                    LabelName.ENDPOINT.value: endpoint,
                },
            )
        else:
            logger.warning("Collector API calls metric not initialized", endpoint=endpoint)

    def _track_error(self, category: ErrorCategory) -> None:
        """Track an error for monitoring.

        A 402 or 404 is not counted: the endpoint is not available to this organisation, and one
        such answer per network would set off the collector error alert.

        Parameters
        ----------
        category : ErrorCategory
            The category of error that occurred.

        """
        if category is ErrorCategory.API_NOT_AVAILABLE:
            return
        if MetricCollector._collector_errors is not None:
            # Record once, attaching trace context as an exemplar when active.
            add_exemplar(
                MetricCollector._collector_errors,
                value=1,
                labels={
                    LabelName.COLLECTOR.value: self.__class__.__name__,
                    LabelName.ERROR_TYPE.value: category.value,
                },
            )

    def _track_logged_failure(self, error: Exception) -> None:
        """Count a failure that a collector logs and then drops.

        Parameters
        ----------
        error : Exception
            The failure that was logged.

        """
        self._track_error(categorize_error(error))

    def _track_retry(self, operation: str, reason: str) -> None:
        """Track a retry attempt for metrics.

        Parameters
        ----------
        operation : str
            The operation being retried.
        reason : str
            The reason for the retry (e.g., 'http_200_rate_limit').

        """
        # Use the existing API retry counter from the API client
        try:
            from ..api.client import AsyncMerakiClient

            if AsyncMerakiClient._api_retry_attempts is not None:
                AsyncMerakiClient._api_retry_attempts.labels(
                    endpoint=operation,
                    retry_reason=reason,
                ).inc()
        except ImportError, AttributeError:
            # Silently fail if client not available - metrics are optional
            pass

    # -- adaptive scheduling gates (#617 §1c) --------------------------------

    def get_endpoint_groups(self) -> tuple[EndpointGroup, ...]:
        """Return the endpoint groups this collector contributes to the scheduler.

        Defaults to the class-level ``endpoint_groups`` declaration. Override to
        drop config-disabled groups (e.g. ``ClientsCollector`` when
        ``clients.enabled`` is False) so they never enter the solver.

        Returns
        -------
        tuple[EndpointGroup, ...]
            The active endpoint groups (empty on the base class).

        """
        return type(self).endpoint_groups

    def _should_run_group(self, group: EndpointGroupName) -> bool:
        """Whether a scheduler-gated endpoint group is due this heartbeat.

        Fails open: with no scheduler injected (tests / standalone) the group
        always runs. Sub-collectors call this via ``self.parent._should_run_group``.

        Parameters
        ----------
        group : EndpointGroupName
            The endpoint group to gate.

        Returns
        -------
        bool
            True when the group should run now.

        """
        if self.scheduler is None:
            return True
        if self._force_run:
            return self.scheduler.should_run(group, forced=True)
        return self.scheduler.should_run(group)

    def _mark_group_ran(self, group: EndpointGroupName) -> None:
        """Record a successful fetch of a group (no-op without a scheduler).

        Parameters
        ----------
        group : EndpointGroupName
            The endpoint group that just completed a successful fetch.

        """
        if self.scheduler is not None:
            self.scheduler.mark_ran(group)

    def _mark_group_not_applicable(self, group: EndpointGroupName) -> None:
        """Complete an admitted group that has no applicable work this cycle.

        Examples include an optional collector with no organizations or an
        organization with no networks matching its product family.  This is not
        an endpoint failure: it is not counted as one, and the group next runs
        after its normal interval.

        Parameters
        ----------
        group : EndpointGroupName
            The admitted group whose scope was empty or inapplicable.

        """
        if self.scheduler is not None:
            self.scheduler.mark_not_applicable(group)

    def _group_enabled(self, group: EndpointGroupName) -> bool:
        """Whether the active profile, shedding and org shape enable a group.

        For the self-paced per-key throttles, which never go through
        ``_should_run_group``: checks the same profile and shedding gates without
        recording an admission. Fails open without a scheduler.
        """
        is_enabled = getattr(getattr(self, "scheduler", None), "is_enabled", None)
        return not callable(is_enabled) or is_enabled(group) is not False

    def _group_interval(self, group: EndpointGroupName) -> float:
        """Current solved interval for a group in seconds.

        With a scheduler, delegates to ``interval_for``. Without one, falls back
        to the group's declared floor (no stretch); if the group is not declared
        on this collector, returns a large sentinel so any local gate treats the
        group as not-yet-due rather than re-fetching spuriously.

        Parameters
        ----------
        group : EndpointGroupName
            The endpoint group whose interval is requested.

        Returns
        -------
        float
            Interval in seconds.

        """
        if self.scheduler is not None:
            return self.scheduler.interval_for(group)
        for declared in self.get_endpoint_groups():
            if declared.name == group:
                return float(declared.floor_seconds)
        return float("inf")

    def _group_ttl_seconds(self, group: EndpointGroupName) -> float | None:
        """Per-series metric TTL for a group, or None without a scheduler.

        Scheduler-gated fetch sites forward this to ``_set_metric`` so a series
        polled slower than its tier heartbeat does not flap (#617 §1f).

        Parameters
        ----------
        group : EndpointGroupName
            The endpoint group whose TTL is requested.

        Returns
        -------
        float | None
            Fully-resolved TTL in seconds, or None (the collector-cadence fallback TTL applies).

        """
        if self.scheduler is None:
            return None
        return self.scheduler.ttl_seconds_for(group)

    def collector_cadence_seconds(self) -> float:
        """Return this collector's effective cadence in seconds.

        The cadence is the smallest solved interval among its enabled, gated
        endpoint groups (how often its loop wakes to fetch something).
        Falls back to ``scheduler.resolve_interval_seconds`` when the collector
        has no scheduler or no enabled gated groups. Load-bearing: it drives the
        fan-out smoothing window, the metric-TTL fallback, the utilization gauge
        denominator, and ``meraki_exporter_collector_cadence_seconds`` (#631).
        """
        if self.scheduler is not None:
            intervals = [
                self.scheduler.interval_for(g.name)
                for g in self.get_endpoint_groups()
                if g.gated and self.scheduler.is_enabled(g.name)
            ]
            if intervals:
                return float(min(intervals))
        scheduler_settings = getattr(self.settings, "scheduler", None)
        return float(getattr(scheduler_settings, "resolve_interval_seconds", 900))

    def phase_offset_seconds(self) -> float:
        """One-time deterministic phase offset for this collector's FIRST wake.

        De-synchronises collectors so their first steady-state polls don't all
        fire together; steady state then self-schedules off each group's clock.
        Bounded by ``min(0.5 × cadence, 120s)`` (#631). Deterministic per
        collector class (sha256), so a restart lands on the same phase.
        """
        if not self.settings.api.smoothing_enabled:
            return 0.0
        window = min(0.5 * self.collector_cadence_seconds(), 120.0)
        return self._offset_within(self.__class__.__name__, window)

    def _get_smoothing_window(self) -> float:
        """Smoothing window (seconds) for spreading a collector's per-item fan-out.

        Based on the collector's cadence, capped at 30% of the collector timeout
        budget so that multiple sequential phases (each drawing an initial_delay
        from this window) don't cumulatively exhaust the timeout.
        """
        if not self.settings.api.smoothing_enabled:
            return 0.0
        cadence = self.collector_cadence_seconds()
        window = max(0.0, cadence * self.settings.api.smoothing_window_ratio)

        # Cap at 30% of timeout budget.  Collectors have multiple sequential
        # phases that each add an initial_delay from this window; without the
        # cap the cumulative sleep can exceed the timeout.
        timeout_budget = float(self.settings.collectors.collector_timeout) - 10.0
        if timeout_budget > 0:
            window = min(window, timeout_budget * 0.3)

        return max(0.0, window)

    @staticmethod
    def _offset_within(key: str, window: float) -> float:
        """Stable sha256-derived offset in ``[0, window)`` for a given key."""
        import hashlib

        if window <= 0:
            return 0.0
        digest = hashlib.sha256(key.encode("utf-8")).digest()
        ratio = int.from_bytes(digest[:4], "big") / 0xFFFFFFFF
        return ratio * window

    def _get_smoothing_offset(self, key: str) -> float:
        """Compute a stable offset within the fan-out smoothing window for a key."""
        return self._offset_within(key, self._get_smoothing_window())

    def _record_smoothing_metrics(self) -> None:
        """Record smoothing window and base offset metrics for this collector."""
        if self._collector_smoothing_window is None and self._collector_start_offset is None:
            return

        window = self._get_smoothing_window()
        offset = self._get_smoothing_offset(self.__class__.__name__)

        if self._collector_smoothing_window is not None:
            self._collector_smoothing_window.labels(
                **{LabelName.COLLECTOR.value: self.__class__.__name__},
            ).set(window)

        if self._collector_start_offset is not None:
            self._collector_start_offset.labels(
                **{LabelName.COLLECTOR.value: self.__class__.__name__},
            ).set(offset)

    def _set_metric_value(
        self,
        metric_name: str,
        labels: dict[str, str],
        value: float | None,
        ttl_seconds: float | None = None,
    ) -> None:
        """Safely set a metric value with validation.

        This is a legacy helper method that accepts metric names as strings.
        It now uses `_set_metric()` internally for automatic expiration tracking.

        Parameters
        ----------
        metric_name : str
            Name of the metric attribute.
        labels : dict[str, str]
            Labels to apply to the metric.
        value : float | None
            Value to set. If None, the metric will not be updated.
        ttl_seconds : float | None
            Fully-resolved per-series TTL forwarded to ``_set_metric`` (#617
            §1f). Sub-collectors pass this via ``SubCollectorMixin``. ``None``
            (default) ⇒ the the collector-cadence fallback TTL applies.

        """
        # Skip if value is None - this happens when API returns null values
        if value is None:
            logger.debug(
                "Skipping metric update due to None value",
                metric_name=metric_name,
                labels=labels,
            )
            return

        metric = getattr(self, metric_name, None)
        if metric is None:
            logger.debug(
                "Metric not available",
                metric_name=metric_name,
            )
            return

        # Use _set_metric() for automatic expiration tracking (Phase 3.2.3)
        # Only works with Gauge metrics (Counter doesn't have .set() method)
        if isinstance(metric, Gauge):
            # Extract full metric name from metric object
            full_metric_name = getattr(metric, "_name", None)
            if full_metric_name:
                # Use new helper with expiration tracking
                self._set_metric(metric, labels, value, full_metric_name, ttl_seconds=ttl_seconds)
            else:
                # Fallback to direct set if we can't get metric name
                try:
                    metric.labels(**labels).set(value)
                    logger.debug(
                        "Set metric value (no expiration tracking - no name)",
                        metric_name=metric_name,
                        labels=labels,
                        value=value,
                    )
                except Exception:
                    logger.exception(
                        "Failed to set metric value",
                        metric_name=metric_name,
                        labels=labels,
                        value=value,
                    )
        else:
            # Non-Gauge metric (e.g., Counter) - use direct set without expiration
            try:
                metric.labels(**labels).set(value)
                logger.debug(
                    "Set metric value (no expiration tracking - not a Gauge)",
                    metric_name=metric_name,
                    labels=labels,
                    value=value,
                )
            except Exception:
                logger.exception(
                    "Failed to set metric value",
                    metric_name=metric_name,
                    labels=labels,
                    value=value,
                )

    def _set_metric(
        self,
        metric: Gauge,
        labels: dict[str, str],
        value: float,
        metric_name: str | None = None,
        ttl_seconds: float | None = None,
    ) -> None:
        """Set a metric value with automatic expiration tracking (Phase 3.2).

        This helper automatically tracks metric updates with the expiration manager
        when available. Use this instead of calling metric.labels().set() directly
        to enable automatic metric lifecycle management.

        Parameters
        ----------
        metric : Gauge
            The Gauge metric object to update.
        labels : dict[str, str]
            Labels to apply to the metric.
        value : float
            Value to set.
        metric_name : str | None
            Full metric name (e.g., "meraki_device_up"). If not provided,
            will attempt to extract from metric object.
        ttl_seconds : float | None
            Fully-resolved per-series TTL forwarded to the expiration manager
            (#617 §1f). Scheduler-gated fetch sites pass
            ``self._group_ttl_seconds(GROUP)`` so a slow-polled series does not
            flap. ``None`` (default) ⇒ the the collector-cadence fallback TTL applies.

        Examples
        --------
        >>> self._set_metric(
        ...     self.device_up,
        ...     {"org_id": "123", "serial": "ABC"},
        ...     1.0,
        ...     "meraki_device_up"
        ... )

        """
        try:
            # Set the metric value
            metric.labels(**labels).set(value)

            # Get metric name if not provided
            if metric_name is None:
                metric_name = getattr(metric, "_name", "unknown")

            # Disabled families (#309) are unregistered no-ops: skip the
            # expiration bookkeeping so they cost no tracking memory either.
            if self._is_metric_disabled(metric_name):
                return

            # Track for expiration if manager is available
            if self.expiration_manager:
                # Track the update (pass the Gauge so the series can be removed on expiry)
                self.expiration_manager.track_metric_update(
                    collector_name=self.__class__.__name__,
                    metric_name=metric_name,
                    label_values=labels,
                    metric=metric,
                    ttl_seconds=ttl_seconds,
                )

        except Exception:
            logger.exception(
                "Failed to set metric with tracking",
                metric_name=metric_name or "unknown",
                labels=labels,
                value=value,
            )

    def _expire_metric_series(
        self,
        metric: Gauge,
        labels: dict[str, str],
        metric_name: str | None = None,
    ) -> None:
        """Drop one superseded series now instead of waiting for its TTL.

        The counterpart to ``_set_metric`` for ``*_info`` carriers, whose label
        set changes whenever a mutable field they carry changes. Leaving the old
        label set to age out means the entity briefly has two live info series,
        and a ``* on(<id>) group_left(...)`` join against it then fails the whole
        query with a many-to-one match error. Call this with the previously
        emitted label set in the same pass that emits the new one.

        Parameters
        ----------
        metric : Gauge
            The Gauge owning the series.
        labels : dict[str, str]
            The superseded label set.
        metric_name : str | None
            Metric name; derived from the Gauge when omitted.

        """
        if metric_name is None:
            metric_name = getattr(metric, "_name", "unknown")

        # Disabled families (#309) are unregistered no-ops with no bookkeeping.
        if self._is_metric_disabled(metric_name):
            return

        try:
            if self.expiration_manager is not None:
                self.expiration_manager.expire_series(
                    collector_name=self.__class__.__name__,
                    metric_name=metric_name,
                    label_values=labels,
                    metric=metric,
                )
            else:
                labelnames = list(getattr(metric, "_labelnames", ()) or ())
                metric.remove(*[labels[name] for name in labelnames])
        except KeyError, ValueError:
            # Series already gone, or labels no longer match the gauge.
            pass
        except Exception:
            logger.exception(
                "Failed to expire superseded metric series",
                metric_name=metric_name,
                labels=labels,
            )

    # Fallback buckets if no configured buckets are supplied (mirrors the
    # MonitoringSettings.histogram_buckets default).
    _DEFAULT_DURATION_BUCKETS: tuple[float, ...] = (
        0.1,
        0.5,
        1.0,
        2.5,
        5.0,
        10.0,
        30.0,
        60.0,
        120.0,
        300.0,
    )

    def _expire_absent_series(
        self,
        metric: Gauge,
        scope: tuple[str, ...],
        current: list[dict[str, str]],
        *,
        complete: bool = True,
    ) -> None:
        """Drop the series of a scope that its latest complete answer no longer has.

        For a gauge that is set to 1 while something holds, such as an active port error. Call it
        only after an answered request, so that a failed one leaves the series to their TTL.

        Parameters
        ----------
        metric : Gauge
            The Gauge owning the series.
        scope : tuple[str, ...]
            What the answer describes completely, such as a network id, or a serial and a port id.
        current : list[dict[str, str]]
            Every label set that the answer produced for the scope.
        complete : bool
            False when a limit cut the answer. Nothing is dropped then, and the next complete
            answer decides.

        """
        seen = {frozenset(labels.items()) for labels in current}
        known = self._scoped_series.get((metric, scope), set())
        if complete:
            for gone in known - seen:
                self._expire_metric_series(metric, dict(gone))
        else:
            seen |= known
        if seen:
            self._scoped_series[metric, scope] = seen
        else:
            self._scoped_series.pop((metric, scope), None)

    def _publish_readings(
        self,
        metric: Gauge,
        scope: tuple[str, ...],
        readings: Sequence[tuple[dict[str, str], float | None]],
        *,
        ttl_seconds: float | None = None,
    ) -> None:
        """Publish what a complete answer gives for one gauge, and drop its other series.

        A reading of None is a figure that Meraki left out. It is not published, and an earlier
        value for the same labels goes with it.

        Parameters
        ----------
        metric : Gauge
            The Gauge owning the series.
        scope : tuple[str, ...]
            What the answer describes completely, as for ``_expire_absent_series``.
        readings : Sequence[tuple[dict[str, str], float | None]]
            Labels and value of every row of the answer.
        ttl_seconds : float | None
            Per-series TTL, as for ``_set_metric``.

        """
        given = [(labels, value) for labels, value in readings if value is not None]
        self._expire_absent_series(metric, scope, [labels for labels, _ in given])
        for labels, value in given:
            self._set_metric(metric, labels, value, ttl_seconds=ttl_seconds)

    @classmethod
    def _initialize_performance_metrics(cls, buckets: list[float] | None = None) -> None:
        """Initialize collector performance metrics.

        Parameters
        ----------
        buckets : list[float] | None
            Histogram bucket boundaries for the collector duration metric,
            sourced from ``MonitoringSettings.histogram_buckets`` (F-008). Falls
            back to ``_DEFAULT_DURATION_BUCKETS`` when not provided.

        """
        if cls._metrics_initialized:
            logger.debug("Performance metrics already initialized")
            return

        try:
            # Create metrics and assign to class attributes
            duration_metric = Histogram(
                CollectorMetricName.COLLECTOR_DURATION_SECONDS.value,
                (
                    "Per-run wall-clock time spent executing the admitted collector body; "
                    "excludes per-collector lock and global-capacity admission wait. A failed "
                    "run carries error_type"
                ),
                labelnames=[LabelName.COLLECTOR.value, LabelName.ERROR_TYPE.value],
                buckets=tuple(buckets) if buckets else cls._DEFAULT_DURATION_BUCKETS,
                registry=REGISTRY,
            )
            cls._collector_duration = duration_metric

            errors_metric = Counter(
                CollectorMetricName.COLLECTOR_ERRORS_TOTAL.value,
                "Errors a collector met, including errors that did not fail the whole run",
                labelnames=[LabelName.COLLECTOR.value, LabelName.ERROR_TYPE.value],
                registry=REGISTRY,
            )
            cls._collector_errors = errors_metric

            success_metric = Gauge(
                CollectorMetricName.COLLECTOR_LAST_SUCCESS_TIMESTAMP_SECONDS.value,
                "Unix timestamp of last successful collection. Absent until the first success",
                labelnames=[LabelName.COLLECTOR.value],
                registry=REGISTRY,
            )
            cls._collector_last_success = success_metric

            api_calls_metric = Counter(
                CollectorMetricName.COLLECTOR_API_CALLS_TOTAL.value,
                "Total number of API calls made by collectors",
                labelnames=[LabelName.COLLECTOR.value, LabelName.ENDPOINT.value],
                registry=REGISTRY,
            )
            cls._collector_api_calls = api_calls_metric

            cls._collector_smoothing_window = Gauge(
                CollectorMetricName.COLLECTION_SMOOTHING_WINDOW_SECONDS.value,
                "Configured smoothing window for collector runs",
                labelnames=[LabelName.COLLECTOR.value],
                registry=REGISTRY,
            )

            cls._collector_start_offset = Gauge(
                CollectorMetricName.COLLECTOR_START_OFFSET_SECONDS.value,
                "Configured collector start offset within smoothing window",
                labelnames=[LabelName.COLLECTOR.value],
                registry=REGISTRY,
            )

            logger.info("Successfully initialized collector performance metrics")

            # Do NOT pre-initialize per-collector gauge series to 0 (F-025).
            # Pre-seeding a hardcoded grid left phantom success_timestamp series
            # stuck at 0 forever — read as perpetually stale by
            # `time() - <timestamp>` staleness alerting. The real series are
            # created on first collection (success path) and by
            # _record_smoothing_metrics for the actual collector that runs.

            cls._metrics_initialized = True

        except ValueError as e:
            # Metrics already registered, retrieve them from registry
            if "Duplicated timeseries" in str(e) or "already registered" in str(e):
                logger.info("Performance metrics already registered, retrieving from registry")
                # Metrics are already registered, which is fine
                cls._metrics_initialized = True
            else:
                logger.error(f"Failed to initialize performance metrics: {e}")
                raise


class CollectorProtocol(Protocol):
    """Protocol for metric collectors."""

    async def collect(self) -> None:
        """Collect metrics from the Meraki API."""
        ...
