"""Cardinality monitoring and control for Prometheus metrics."""

from __future__ import annotations

import functools
import itertools
import threading
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Concatenate, Literal

from fastapi.responses import HTMLResponse
from prometheus_client import CollectorRegistry, Counter, Gauge
from prometheus_client.core import REGISTRY, Metric
from starlette.requests import Request

from .constants.metrics_constants import CollectorMetricName
from .logging import get_logger

if TYPE_CHECKING:
    from fastapi import FastAPI

logger = get_logger(__name__)


MetricFamilyKind = Literal["product", "exporter", "monitor"]


def normalize_metric_name(name: str) -> str:
    """Normalize a metric family name for comparison.

    Strips one trailing ``_total`` so counters match whether operators write
    the registered base name or the exposed sample name
    (prometheus_client strips/re-adds the suffix itself).

    Parameters
    ----------
    name : str
        Metric family wire name.

    Returns
    -------
    str
        Normalized name.

    """
    if name.endswith("_total"):
        return name[: -len("_total")]
    return name


def _coerce_int(value: Any, default: int) -> int:
    """Accept a settings value only if it is a real positive int, else ``default``.

    Deliberately strict (no ``int(...)`` casting): mock objects answer
    ``__int__`` with 1, which would silently shrink budgets to 1 under test
    doubles or malformed settings.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value if value > 0 else default


@dataclass(frozen=True)
class CardinalityConfig:
    """Resolved cardinality guard-rail settings (frozen CFG3 seam, #540/#554/#309).

    Defaults here mirror ``CardinalitySettings`` in ``core/config_models.py``
    (env prefix ``MERAKI_EXPORTER_CARDINALITY__``). Resolution is deliberately
    defensive: any settings object lacking the ``cardinality`` attribute — or
    carrying non-coercible values (e.g. test mocks, pre-CFG3 ``Settings``) —
    resolves to these defaults instead of raising.
    """

    max_series_per_family: int = 50000
    action: str = "warn"
    disabled_metrics: frozenset[str] = field(default_factory=frozenset)
    monitor_interval_seconds: int = 300
    monitor_max_label_values: int = 100

    @classmethod
    def from_settings(cls, settings: Any | None) -> CardinalityConfig:
        """Resolve cardinality config from an application settings object.

        Parameters
        ----------
        settings : Any | None
            Application ``Settings`` (or any object). A missing/partial
            ``cardinality`` attribute yields the seam defaults.

        Returns
        -------
        CardinalityConfig
            Resolved, validated configuration.

        """
        defaults = cls()
        card = getattr(settings, "cardinality", None) if settings is not None else None
        if card is None:
            return defaults

        action = getattr(card, "action", None)
        if action not in {"warn", "drop"}:
            action = defaults.action

        raw_disabled = getattr(card, "disabled_metrics", None)
        if isinstance(raw_disabled, set | frozenset | list | tuple):
            disabled = frozenset(normalize_metric_name(str(name)) for name in raw_disabled)
        else:
            disabled = defaults.disabled_metrics

        return cls(
            max_series_per_family=_coerce_int(
                getattr(card, "max_series_per_family", None),
                defaults.max_series_per_family,
            ),
            action=str(action),
            disabled_metrics=disabled,
            monitor_interval_seconds=_coerce_int(
                getattr(card, "monitor_interval_seconds", None),
                defaults.monitor_interval_seconds,
            ),
            monitor_max_label_values=_coerce_int(
                getattr(card, "monitor_max_label_values", None),
                defaults.monitor_max_label_values,
            ),
        )


def _locked[**P, R](
    method: Callable[Concatenate[CardinalityMonitor, P], R],
) -> Callable[Concatenate[CardinalityMonitor, P], R]:
    """Run a monitor method while no other thread rebuilds or reads the tables."""

    @functools.wraps(method)
    def wrapper(self: CardinalityMonitor, /, *args: P.args, **kwargs: P.kwargs) -> R:
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class CardinalityMonitor:
    """Monitors and reports on metric cardinality.

    Tracks the cardinality of metrics and labels to help identify
    high-cardinality metrics that might cause performance issues.

    An analysis rebuilds the tables that the reports read, so the public methods share one lock.
    They can wait for a whole registry walk: call them from a worker thread, not the event loop.

    Parameters
    ----------
    registry : CollectorRegistry | None
        Prometheus registry to monitor.
    warning_threshold : int
        Cardinality threshold for warnings (default: 1000).
    critical_threshold : int
        Cardinality threshold for critical alerts (default: 10000).
    inventory_ready_callback : Any | None
        Optional callable gating analysis until the inventory cache is warm.
    settings : Any | None
        Application settings; ``settings.cardinality`` (CFG3 seam) supplies
        ``monitor_interval_seconds`` (analysis cadence, exposed as
        ``analysis_interval_seconds`` for the app's monitor loop) and
        ``monitor_max_label_values`` (retention cap, #554). Missing or
        malformed settings fall back to the seam defaults (300s / 100).

    """

    def __init__(
        self,
        registry: CollectorRegistry | None = None,
        warning_threshold: int = 1000,
        critical_threshold: int = 10000,
        inventory_ready_callback: Any | None = None,
        settings: Any | None = None,
    ) -> None:
        """Initialize the cardinality monitor."""
        # Reentrant, because a report runs an analysis when the cache is cold.
        self._lock = threading.RLock()
        self.registry = registry or REGISTRY
        self.warning_threshold = warning_threshold
        self.critical_threshold = critical_threshold
        self._inventory_ready_callback = inventory_ready_callback

        config = CardinalityConfig.from_settings(settings)
        #: How often the app's monitor loop should run analyze_cardinality (#554).
        self.analysis_interval_seconds: int = config.monitor_interval_seconds
        #: Cap on distinct values retained per label — both in the persistent
        #: ``_label_value_distribution`` map (F-003) and in the per-metric
        #: ``label_values`` samples kept in ``_full_metric_data`` (#554).
        #: Without a cap these accumulate every label value ever seen forever —
        #: an unbounded memory leak driven by high-churn labels. Per-analysis
        #: cardinality COUNTS are computed from the full per-cycle sample set,
        #: so reporting stays accurate; only the retained value lists are a
        #: bounded sample.
        self._max_label_values: int = config.monitor_max_label_values

        # Track cardinality over time
        self._cardinality_history: dict[str, list[tuple[float, int]]] = defaultdict(list)
        self._last_check_time = time.time()

        # Cache for expensive analysis results. The cache TTL follows the
        # analysis interval so on-demand /cardinality endpoint hits cannot
        # force O(series) registry walks more often than the configured
        # cadence (#554).
        self._analysis_cache: dict[str, Any] | None = None
        self._cache_timestamp = 0.0
        self._cache_ttl = float(self.analysis_interval_seconds)

        # Track if collectors have run at least once
        self._first_run_complete = False
        self._first_analysis_time: float | None = None

        # Store full metric data for detailed views
        self._full_metric_data: dict[str, Any] = {}
        self._label_value_distribution: dict[str, dict[str, set[str]]] = defaultdict(
            lambda: defaultdict(set)
        )

        # Warning tracking
        self._warning_triggered: dict[str, bool] = {}  # Track if warning already triggered
        self._last_warning_time: dict[str, float] = {}  # Prevent warning spam
        # Filled from the metric objects after registration. Keeping this
        # instance-local avoids a second live registry walk and means the
        # monitor never needs a duplicated list of its own metric literals.
        self._monitor_metric_names: frozenset[str] = frozenset()

        # Initialize monitoring metrics
        self._initialize_metrics()

        logger.info(
            "Initialized CardinalityMonitor with inventory gating",
            warning_threshold=warning_threshold,
            critical_threshold=critical_threshold,
            inventory_gating=inventory_ready_callback is not None,
        )

    def _initialize_metrics(self) -> None:
        """Initialize cardinality monitoring metrics."""
        self.cardinality_warnings = Counter(
            CollectorMetricName.CARDINALITY_WARNINGS_TOTAL.value,
            "Number of cardinality warnings triggered",
            labelnames=["metric_name", "severity"],
            registry=self.registry,
        )

        self.total_series = Gauge(
            CollectorMetricName.CARDINALITY_TOTAL_SERIES.value,
            "Total number of time series across all metrics",
            registry=self.registry,
        )

        # Add analysis performance metrics
        self.analysis_duration = Gauge(
            CollectorMetricName.CARDINALITY_DURATION_SECONDS.value,
            "Time taken to complete cardinality analysis",
            registry=self.registry,
        )

        self.analyzed_metrics_count = Gauge(
            CollectorMetricName.CARDINALITY_ANALYZED_METRICS.value,
            "Number of metrics analyzed in last run",
            registry=self.registry,
        )

        self.product_series = Gauge(
            CollectorMetricName.CARDINALITY_PRODUCT_SERIES.value,
            "Product data series, excluding exporter self-instrumentation and CardinalityMonitor",
            registry=self.registry,
        )

        self.exporter_series = Gauge(
            CollectorMetricName.CARDINALITY_EXPORTER_SERIES.value,
            "Exporter self-instrumentation series, excluding CardinalityMonitor self-observability",
            registry=self.registry,
        )

        self.self_series = Gauge(
            CollectorMetricName.CARDINALITY_SELF_SERIES.value,
            "CardinalityMonitor self-observability series included in the scrape",
            registry=self.registry,
        )

        self.exposed_series = Gauge(
            CollectorMetricName.CARDINALITY_EXPOSED_SERIES.value,
            "Total metric series exposed by the Prometheus scrape",
            registry=self.registry,
        )

        monitor_metrics = (
            self.cardinality_warnings,
            self.total_series,
            self.analysis_duration,
            self.analyzed_metrics_count,
            self.product_series,
            self.exporter_series,
            self.self_series,
            self.exposed_series,
        )
        self._monitor_metric_names = frozenset(
            family.name for metric in monitor_metrics for family in metric.collect()
        )

    def _is_cache_valid(self) -> bool:
        """Check if the analysis cache is still valid.

        Returns
        -------
        bool
            True if cache is valid, False otherwise.

        """
        return (
            self._analysis_cache is not None
            and time.time() - self._cache_timestamp < self._cache_ttl
        )

    def _get_cached_analysis(self) -> dict[str, Any] | None:
        """Get cached analysis if valid.

        Returns
        -------
        dict[str, Any] | None
            Cached analysis or None if invalid.

        """
        if self._is_cache_valid():
            logger.debug("Using cached cardinality analysis")
            return self._analysis_cache
        return None

    def _cache_analysis(self, analysis: dict[str, Any]) -> None:
        """Cache analysis results.

        Parameters
        ----------
        analysis : dict[str, Any]
            Analysis results to cache.

        """
        self._analysis_cache = analysis
        self._cache_timestamp = time.time()
        logger.debug("Cached cardinality analysis results")

    def _is_inventory_ready(self) -> bool:
        """Check if inventory cache is ready for analysis.

        Returns
        -------
        bool
            True if inventory is ready or no callback configured.

        """
        if self._inventory_ready_callback is None:
            return True

        try:
            return bool(self._inventory_ready_callback())
        except Exception as e:
            logger.warning("Error checking inventory readiness", error=str(e))
            return False

    def mark_first_run_complete(self) -> None:
        """Mark that collectors have completed their first run."""
        self._first_run_complete = True
        logger.info("First collector run completed, cardinality analysis now available")

    def _classify_metric_family(self, metric_family: Metric) -> MetricFamilyKind:
        """Classify one materialized metric family for cardinality accounting.

        CardinalityMonitor's own family names are learned from the registered
        metric objects in ``_initialize_metrics``. All remaining exporter
        instrumentation and Python/process runtime families share the exporter
        bucket; only ``meraki_*`` families outside the exporter namespace are
        product data.

        Parameters
        ----------
        metric_family : Metric
            Materialized metric family from the current registry snapshot.

        Returns
        -------
        MetricFamilyKind
            The single accounting bucket for the family.

        """
        name = metric_family.name
        if name in self._monitor_metric_names:
            return "monitor"
        if name.startswith("meraki_") and not name.startswith("meraki_exporter_"):
            return "product"
        return "exporter"

    @_locked
    def analyze_cardinality(
        self, use_cache: bool = True, bypass_inventory_check: bool = False
    ) -> dict[str, Any]:
        """Analyze current metric cardinality.

        Parameters
        ----------
        use_cache : bool
            Whether to use cached results if available.
        bypass_inventory_check : bool
            Whether to bypass inventory readiness check (for testing).

        Returns
        -------
        dict[str, Any]
            Cardinality analysis results.

        """
        # Try to use cached results first
        if use_cache:
            cached = self._get_cached_analysis()
            if cached is not None:
                return cached

        # Don't analyze if collectors haven't run yet
        if not self._first_run_complete:
            return {
                "timestamp": time.time(),
                "metrics": {},
                "total_series": 0,
                "product_series": 0,
                "exporter_series": 0,
                "self_series": 0,
                "exposed_series": 0,
                "warnings": [],
                "critical": [],
                "error": "Waiting for initial collector run to complete",
                "first_run_pending": True,
            }

        # Gate analysis behind inventory cache if configured
        if not bypass_inventory_check and not self._is_inventory_ready():
            return {
                "timestamp": time.time(),
                "metrics": {},
                "total_series": 0,
                "product_series": 0,
                "exporter_series": 0,
                "self_series": 0,
                "exposed_series": 0,
                "warnings": [],
                "critical": [],
                "error": "Waiting for inventory cache to be populated",
                "inventory_not_ready": True,
            }

        start_time = time.time()
        if self._first_analysis_time is None:
            self._first_analysis_time = start_time

        results: dict[str, Any] = {
            "timestamp": start_time,
            "metrics": {},
            "total_series": 0,
            "product_series": 0,
            "exporter_series": 0,
            "self_series": 0,
            "exposed_series": 0,
            "warnings": [],
            "critical": [],
            "first_analysis_time": self._first_analysis_time,
        }

        metric_count = 0
        # Materialize the registry exactly once. Every bucket and every
        # product-only detail view below is derived from this same population;
        # a concurrent expiration cannot make a later live walk disagree with
        # the product count.
        try:
            snapshot = tuple(self.registry.collect())
            classified_snapshot = [
                (metric_family, self._classify_metric_family(metric_family))
                for metric_family in snapshot
            ]

            # These structures are the current product snapshot, not an
            # accumulation of exporter/runtime families or stale product
            # families that disappeared since the previous analysis. Keep the
            # bounded history for product families that are still present.
            product_metric_names = {
                metric_family.name
                for metric_family, family_kind in classified_snapshot
                if family_kind == "product"
            }
            self._full_metric_data.clear()
            for metric_name in tuple(self._label_value_distribution):
                if metric_name not in product_metric_names:
                    del self._label_value_distribution[metric_name]
            for metric_name in tuple(self._cardinality_history):
                if metric_name not in product_metric_names:
                    del self._cardinality_history[metric_name]

            for metric_family, family_kind in classified_snapshot:
                sample_count = len(metric_family.samples)
                results["exposed_series"] += sample_count

                if family_kind == "monitor":
                    results["self_series"] += sample_count
                    continue

                if family_kind == "exporter":
                    results["exporter_series"] += sample_count
                    continue

                # Product families are the only families analyzed into the
                # report and drill-down state.
                metric_info = self._analyze_metric(metric_family)
                results["product_series"] += sample_count
                if metric_info is None:
                    continue

                results["metrics"][metric_family.name] = metric_info
                metric_count += 1

                # Check thresholds
                if metric_info["cardinality"] >= self.critical_threshold:
                    results["critical"].append({
                        "metric": metric_family.name,
                        "cardinality": metric_info["cardinality"],
                        "type": metric_info["type"],
                    })
                    # Only increment counter once per metric (not on every analysis)
                    if not self._warning_triggered.get(f"{metric_family.name}_critical", False):
                        self.cardinality_warnings.labels(
                            metric_name=metric_family.name,
                            severity="critical",
                        ).inc()
                        self._warning_triggered[f"{metric_family.name}_critical"] = True
                        self._last_warning_time[f"{metric_family.name}_critical"] = time.time()
                elif metric_info["cardinality"] >= self.warning_threshold:
                    results["warnings"].append({
                        "metric": metric_family.name,
                        "cardinality": metric_info["cardinality"],
                        "type": metric_info["type"],
                    })
                    # Only increment counter once per metric
                    if not self._warning_triggered.get(f"{metric_family.name}_warning", False):
                        self.cardinality_warnings.labels(
                            metric_name=metric_family.name,
                            severity="warning",
                        ).inc()
                        self._warning_triggered[f"{metric_family.name}_warning"] = True
                        self._last_warning_time[f"{metric_family.name}_warning"] = time.time()
                else:
                    # Reset warning flags if metric drops below threshold
                    self._warning_triggered.pop(f"{metric_family.name}_warning", None)
                    self._warning_triggered.pop(f"{metric_family.name}_critical", None)

        except Exception as e:
            logger.exception("Error during cardinality analysis", error=str(e))
            results["error"] = f"Analysis failed: {e}"

        # Update monitoring metrics
        duration = time.time() - start_time
        self.analysis_duration.set(duration)
        self.analyzed_metrics_count.set(metric_count)
        self.product_series.set(results["product_series"])
        self.exporter_series.set(results["exporter_series"])

        # All three buckets were counted directly from the one snapshot above.
        # In particular, self_series is never inferred by subtracting two
        # counts that may have come from different registry populations.
        results["total_series"] = results["exposed_series"]

        self.self_series.set(results["self_series"])
        self.exposed_series.set(results["exposed_series"])
        # Retain the legacy family as an exact, exposed-total compatibility alias.
        self.total_series.set(results["exposed_series"])

        # Log summary
        logger.debug(
            "Cardinality analysis complete",
            duration=f"{duration:.3f}s",
            exposed_series=results["exposed_series"],
            product_series=results["product_series"],
            exporter_series=results["exporter_series"],
            self_series=results["self_series"],
            metrics_count=metric_count,
            warnings=len(results["warnings"]),
            critical=len(results["critical"]),
        )

        if results["critical"]:
            logger.error(
                "Critical cardinality threshold exceeded",
                critical_metrics=results["critical"],
            )
        elif results["warnings"]:
            logger.warning(
                "High cardinality metrics detected",
                warning_metrics=results["warnings"],
            )

        # Cache the results
        self._cache_analysis(results)
        return results

    def _analyze_metric(self, metric_family: Metric) -> dict[str, Any] | None:
        """Analyze a single metric's cardinality.

        Parameters
        ----------
        metric_family : Metric
            The metric family to analyze.

        Returns
        -------
        dict[str, Any] | None
            Metric analysis or None if no samples.

        """
        label_values: dict[str, set[str]] = defaultdict(set)
        sample_count = 0

        try:
            for sample in metric_family.samples:
                sample_count += 1

                # Track unique label values
                for label_name, label_value in sample.labels.items():
                    value_str = str(label_value)
                    label_values[label_name].add(value_str)
                    # Track label value distribution, bounded per label so the
                    # persistent map cannot grow without limit (F-003).
                    distribution = self._label_value_distribution[metric_family.name][label_name]
                    if value_str in distribution or len(distribution) < self._max_label_values:
                        distribution.add(value_str)

            if sample_count == 0:
                return None

            # Calculate per-label cardinality
            label_cardinalities = {label: len(values) for label, values in label_values.items()}

            # Store history
            current_time = time.time()
            history = self._cardinality_history[metric_family.name]
            history.append((current_time, sample_count))

            # Keep only last hour of history
            cutoff_time = current_time - 3600
            self._cardinality_history[metric_family.name] = [
                (t, c) for t, c in history if t > cutoff_time
            ]

            metric_data = {
                "cardinality": sample_count,
                "label_cardinalities": label_cardinalities,
                # Retain only a bounded sample of values per label (#554);
                # label_cardinalities above keeps the exact per-cycle counts.
                "label_values": {
                    label: list(itertools.islice(values, self._max_label_values))
                    for label, values in label_values.items()
                },
                "type": metric_family.type,
                "documentation": metric_family.documentation or "No documentation available",
                "label_count": len(label_cardinalities),
            }

            # Store full data for detailed views
            self._full_metric_data[metric_family.name] = metric_data

            return metric_data

        except Exception as e:
            logger.exception(
                "Error analyzing metric",
                metric_name=metric_family.name,
                error=str(e),
            )
            return None

    @_locked
    def get_cardinality_report(self) -> dict[str, Any]:
        """Generate a detailed cardinality report.

        Returns
        -------
        dict[str, Any]
            Detailed cardinality report.

        """
        analysis = self.analyze_cardinality()
        pending_reason = analysis.get("error")

        # Calculate health status
        if pending_reason is not None:
            health_status = "pending"
        elif analysis["critical"]:
            health_status = "critical"
        elif analysis["warnings"]:
            health_status = "warning"
        else:
            health_status = "healthy"

        summary: dict[str, Any] = {
            "total_series": analysis["total_series"],
            "product_series": analysis["product_series"],
            "exporter_series": analysis["exporter_series"],
            "self_series": analysis["self_series"],
            "total_metrics": len(analysis["metrics"]),
            "warnings": len(analysis["warnings"]),
            "critical": len(analysis["critical"]),
            "health_status": health_status,
            "analysis_timestamp": datetime.fromtimestamp(analysis["timestamp"]).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "warning_threshold": self.warning_threshold,
            "critical_threshold": self.critical_threshold,
        }
        if pending_reason is not None:
            summary["pending_reason"] = str(pending_reason)
            return {
                "summary": summary,
                "top_metrics": [],
                "high_cardinality_labels": [],
                "growth_rate": {},
                "warnings": [],
                "critical": [],
            }

        # Add top metrics by cardinality
        sorted_metrics = sorted(
            analysis["metrics"].items(),
            key=lambda x: x[1]["cardinality"],
            reverse=True,
        )

        report = {
            "summary": summary,
            "top_metrics": [
                {
                    "name": name,
                    "cardinality": info["cardinality"],
                    "labels": list(info["label_cardinalities"].keys()),
                    "label_values": info.get("label_values", {}),
                    "label_count": info.get("label_count", len(info["label_cardinalities"])),
                    "type": info.get("type", "unknown"),
                    "documentation": info.get("documentation", "No documentation"),
                }
                for name, info in sorted_metrics[:30]  # Increased from 20 to 30
            ],
            "high_cardinality_labels": self._find_high_cardinality_labels(analysis),
            "growth_rate": self._calculate_growth_rates(),
            "warnings": analysis.get("warnings", []),
            "critical": analysis.get("critical", []),
        }

        return report

    def _find_high_cardinality_labels(self, analysis: dict[str, Any]) -> list[dict[str, Any]]:
        """Find labels with high cardinality across metrics.

        Parameters
        ----------
        analysis : dict[str, Any]
            Cardinality analysis results.

        Returns
        -------
        list[dict[str, Any]]
            High cardinality labels.

        """
        label_stats: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"total_cardinality": 0, "metrics": [], "max_cardinality": 0}
        )

        for metric_name, info in analysis["metrics"].items():
            for label_name, cardinality in info["label_cardinalities"].items():
                label_stats[label_name]["total_cardinality"] += cardinality
                label_stats[label_name]["metrics"].append(metric_name)
                label_stats[label_name]["max_cardinality"] = max(
                    label_stats[label_name]["max_cardinality"], cardinality
                )

        # Sort by total cardinality
        sorted_labels = sorted(
            label_stats.items(),
            key=lambda x: x[1]["total_cardinality"],
            reverse=True,
        )

        return [
            {
                "label": label_name,
                "total_cardinality": stats["total_cardinality"],
                "max_cardinality": stats["max_cardinality"],
                "metric_count": len(stats["metrics"]),
                "example_metrics": stats["metrics"][:5],
            }
            for label_name, stats in sorted_labels[:30]  # Increased from 15 to 30
        ]

    def _calculate_growth_rates(self) -> dict[str, float]:
        """Calculate cardinality growth rates.

        Returns
        -------
        dict[str, float]
            Growth rates per metric.

        """
        growth_rates = {}
        current_time = time.time()

        for metric_name, history in self._cardinality_history.items():
            if len(history) < 2:
                continue

            # Calculate growth over last 10 minutes for better sensitivity
            ten_min_ago = current_time - 600
            recent_samples = [(t, c) for t, c in history if t > ten_min_ago]

            if len(recent_samples) >= 2:
                start_cardinality = recent_samples[0][1]
                end_cardinality = recent_samples[-1][1]

                if start_cardinality > 0:
                    growth_rate = ((end_cardinality - start_cardinality) / start_cardinality) * 100
                    growth_rates[metric_name] = round(growth_rate, 2)

        return growth_rates

    @_locked
    def get_threshold_recommendations(self) -> dict[str, Any]:
        """Get recommendations for threshold adjustments.

        Returns
        -------
        dict[str, Any]
            Threshold recommendations.

        """
        analysis = self.analyze_cardinality()

        recommendations: dict[str, Any] = {
            "current_thresholds": {
                "warning": self.warning_threshold,
                "critical": self.critical_threshold,
            },
            "recommendations": [],
        }

        # Analyze current distribution
        cardinalities = [info["cardinality"] for info in analysis["metrics"].values()]
        if cardinalities:
            cardinalities.sort()
            p95 = cardinalities[int(len(cardinalities) * 0.95)] if cardinalities else 0
            p99 = cardinalities[int(len(cardinalities) * 0.99)] if cardinalities else 0

            # Recommend based on percentiles
            if self.warning_threshold < p95:
                recommendations["recommendations"].append({
                    "type": "warning",
                    "message": f"Consider raising warning threshold to {p95} (95th percentile)",
                    "suggested_value": p95,
                })

            if self.critical_threshold < p99:
                recommendations["recommendations"].append({
                    "type": "critical",
                    "message": f"Consider raising critical threshold to {p99} (99th percentile)",
                    "suggested_value": p99,
                })

        return recommendations

    @_locked
    def get_label_value_distribution(self, metric_name: str | None = None) -> dict[str, Any]:
        """Get distribution of label values.

        Parameters
        ----------
        metric_name : str | None
            Specific metric to analyze, or None for all metrics.

        Returns
        -------
        dict[str, Any]
            Label value distribution data.

        """
        if metric_name:
            return {
                metric_name: {
                    label: list(values)
                    for label, values in self._label_value_distribution.get(metric_name, {}).items()
                }
            }

        # Get top label values across all metrics
        label_value_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

        for labels in self._label_value_distribution.values():
            for label, values in labels.items():
                for value in values:
                    label_value_counts[label][value] += 1

        # Get top 10 values per label
        result = {}
        for label, value_counts in label_value_counts.items():
            sorted_values = sorted(value_counts.items(), key=lambda x: x[1], reverse=True)
            result[label] = {
                "total_unique_values": len(value_counts),
                "top_values": [
                    {"value": value, "occurrence_count": count}
                    for value, count in sorted_values[:10]
                ],
            }

        return result

    @_locked
    def get_all_metrics(self) -> list[dict[str, Any]]:
        """Get all metrics with full details.

        Returns
        -------
        list[dict[str, Any]]
            All metrics sorted by name.

        """
        return [
            {
                "name": name,
                "cardinality": data.get("cardinality", 0),
                "type": data.get("type", "unknown"),
                "labels": list(data.get("label_cardinalities", {}).keys()),
                "label_count": data.get("label_count", 0),
                "documentation": data.get("documentation", ""),
            }
            for name, data in sorted(self._full_metric_data.items())
        ]

    @_locked
    def get_all_labels(self) -> list[dict[str, Any]]:
        """Get all labels with usage statistics.

        Returns
        -------
        list[dict[str, Any]]
            All labels sorted by total cardinality.

        """
        label_stats: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "total_cardinality": 0,
                "metrics_used_in": set(),
                "max_cardinality": 0,
                "unique_values": set(),
            }
        )

        for metric_name, metric_data in self._full_metric_data.items():
            for label_name, cardinality in metric_data.get("label_cardinalities", {}).items():
                label_stats[label_name]["total_cardinality"] += cardinality
                label_stats[label_name]["metrics_used_in"].add(metric_name)
                label_stats[label_name]["max_cardinality"] = max(
                    label_stats[label_name]["max_cardinality"], cardinality
                )
                # Add unique values
                if label_name in self._label_value_distribution.get(metric_name, {}):
                    label_stats[label_name]["unique_values"].update(
                        self._label_value_distribution[metric_name][label_name]
                    )

        # Convert to list and sort
        result = []
        for label_name, stats in label_stats.items():
            result.append({
                "label": label_name,
                "total_cardinality": stats["total_cardinality"],
                "max_cardinality": stats["max_cardinality"],
                "metrics_used_in": len(stats["metrics_used_in"]),
                "unique_value_count": len(stats["unique_values"]),
                "metrics": sorted(stats["metrics_used_in"]),
            })

        return sorted(result, key=lambda x: x["total_cardinality"], reverse=True)

    @_locked
    def get_histogram_analysis(self) -> list[dict[str, Any]]:
        """Analyze histogram metrics for bucket cardinality.

        Returns
        -------
        list[dict[str, Any]]
            Histogram metrics with bucket analysis.

        """
        histograms = []

        for metric_name, data in self._full_metric_data.items():
            if data.get("type") == "histogram":
                # Count bucket metrics
                bucket_count = sum(1 for label in data.get("label_values", {}).get("le", []))

                histograms.append({
                    "name": metric_name,
                    "total_cardinality": data.get("cardinality", 0),
                    "bucket_count": bucket_count,
                    "base_labels": [
                        label
                        for label in data.get("label_cardinalities", {}).keys()
                        if label != "le"
                    ],
                    "documentation": data.get("documentation", ""),
                })

        return sorted(histograms, key=lambda x: x["total_cardinality"], reverse=True)

    @_locked
    def get_top_k_metrics(self, k: int = 10, sort_by: str = "cardinality") -> dict[str, Any]:
        """Get top K metrics by cardinality or growth rate.

        Parameters
        ----------
        k : int
            Number of top metrics to return (default: 10).
        sort_by : str
            Sort criterion: "cardinality" or "growth" (default: "cardinality").

        Returns
        -------
        dict[str, Any]
            Top K metrics with detailed information.

        """
        analysis = self.analyze_cardinality()

        if "error" in analysis:
            return {
                "error": analysis["error"],
                "top_metrics": [],
                "total_metrics_analyzed": 0,
            }

        metrics_list: list[dict[str, Any]] = []
        growth_rates = self._calculate_growth_rates()

        for metric_name, info in analysis["metrics"].items():
            metric_data = {
                "name": metric_name,
                "cardinality": info["cardinality"],
                "type": info["type"],
                "labels": list(info["label_cardinalities"].keys()),
                "label_count": len(info["label_cardinalities"]),
                "label_cardinalities": info["label_cardinalities"],
                "documentation": info.get("documentation", ""),
                "growth_rate": growth_rates.get(metric_name, 0.0),
            }
            metrics_list.append(metric_data)

        # Sort by requested criterion
        if sort_by == "growth":
            metrics_list.sort(key=lambda x: abs(x["growth_rate"]), reverse=True)
        else:  # cardinality
            metrics_list.sort(key=lambda x: x["cardinality"], reverse=True)

        return {
            "top_metrics": metrics_list[:k],
            "total_metrics_analyzed": len(analysis["metrics"]),
            "total_series": analysis["total_series"],
            "warnings_count": len(analysis.get("warnings", [])),
            "critical_count": len(analysis.get("critical", [])),
            "sort_by": sort_by,
            "k": k,
            "timestamp": analysis["timestamp"],
        }

    @_locked
    def export_as_json(self) -> dict[str, Any]:
        """Export full cardinality data as JSON.

        Returns
        -------
        dict[str, Any]
            Complete cardinality data for export.

        """
        report = self.get_cardinality_report()
        if report["summary"]["health_status"] == "pending":
            return {
                "timestamp": report["summary"]["analysis_timestamp"],
                "summary": report["summary"],
                "all_metrics": [],
                "all_labels": [],
                "label_value_distribution": {},
                "histogram_analysis": [],
                "growth_rates": {},
            }
        return {
            "timestamp": report["summary"]["analysis_timestamp"],
            "summary": report["summary"],
            "all_metrics": self.get_all_metrics(),
            "all_labels": self.get_all_labels(),
            "label_value_distribution": self.get_label_value_distribution(),
            "histogram_analysis": self.get_histogram_analysis(),
            "growth_rates": report.get("growth_rate", {}),
        }

    @_locked
    def clear_cache(self) -> None:
        """Clear the analysis cache to force fresh analysis."""
        self._analysis_cache = None
        self._cache_timestamp = 0.0
        logger.debug("Cleared cardinality analysis cache")


def setup_cardinality_endpoint(
    app: FastAPI,
    monitor: CardinalityMonitor,
    run_registry_work: Callable[..., Awaitable[Any]],
) -> None:
    """Set up cardinality monitoring endpoint.

    Parameters
    ----------
    app : FastAPI
        FastAPI application.
    monitor : CardinalityMonitor
        Cardinality monitor instance.
    run_registry_work : Callable[..., Awaitable[Any]]
        Runs a function and its arguments on a worker thread.

    """

    def build_report() -> tuple[dict[str, Any], dict[str, Any]]:
        return monitor.get_cardinality_report(), monitor.get_threshold_recommendations()

    def build_drilldown(
        reader: Callable[[], list[dict[str, Any]]],
    ) -> tuple[list[dict[str, Any]], str | None]:
        with monitor._lock:
            analysis = monitor.analyze_cardinality()
            if "error" in analysis:
                return [], str(analysis["error"])
            return reader(), None

    @app.get("/api/metrics/cardinality")
    async def get_cardinality_api(
        k: int = 10, sort_by: str = "cardinality", format: str = "summary"
    ) -> dict[str, Any]:
        """Get cardinality analysis via JSON API.

        Query Parameters
        ----------------
        k : int
            Number of top metrics to return (default: 10, max: 100).
        sort_by : str
            Sort by 'cardinality' or 'growth' (default: 'cardinality').
        format : str
            Response format: 'summary' (top-K only) or 'full' (complete export).

        Returns
        -------
        dict[str, Any]
            Cardinality analysis data.

        """
        # Clamp k to reasonable range
        k = max(1, min(k, 100))

        if format == "full":
            return await run_registry_work(monitor.export_as_json)  # type: ignore[no-any-return]
        else:  # summary
            return await run_registry_work(monitor.get_top_k_metrics, k, sort_by)  # type: ignore[no-any-return]

    @app.get("/cardinality", response_class=HTMLResponse)
    async def get_cardinality_report(request: Request) -> HTMLResponse:
        """Get cardinality analysis report in HTML format."""
        # Get the report data
        report, recommendations = await run_registry_work(build_report)

        # Get app state for template access
        templates = app.state.templates

        # Prepare context for template
        context = {
            "report": report,
            "recommendations": recommendations,
        }

        return templates.TemplateResponse(request, "cardinality.html", context=context)  # type: ignore[no-any-return]

    @app.get("/cardinality/all-metrics", response_class=HTMLResponse)
    async def get_all_metrics(request: Request) -> HTMLResponse:
        """Get all metrics with cardinality details."""
        # Analyze (cached) and read in one worker call so a cold drilldown still populates
        all_metrics, pending_reason = await run_registry_work(
            build_drilldown, monitor.get_all_metrics
        )

        # Get app state for template access
        templates = app.state.templates

        # Prepare context for template
        context = {
            "metrics": all_metrics,
            "total_metrics": len(all_metrics),
            "pending_reason": pending_reason,
        }

        return templates.TemplateResponse(request, "cardinality_all_metrics.html", context=context)  # type: ignore[no-any-return]

    @app.get("/cardinality/all-labels", response_class=HTMLResponse)
    async def get_all_labels(request: Request) -> HTMLResponse:
        """Get all labels with usage statistics."""
        # Analyze (cached) and read in one worker call so a cold drilldown still populates
        all_labels, pending_reason = await run_registry_work(
            build_drilldown, monitor.get_all_labels
        )

        # Get app state for template access
        templates = app.state.templates

        # Prepare context for template
        context = {
            "labels": all_labels,
            "total_labels": len(all_labels),
            "pending_reason": pending_reason,
        }

        return templates.TemplateResponse(request, "cardinality_all_labels.html", context=context)  # type: ignore[no-any-return]

    @app.get("/cardinality/export/json")
    async def export_cardinality_json() -> dict[str, Any]:
        """Export cardinality data as JSON."""
        return await run_registry_work(monitor.export_as_json)  # type: ignore[no-any-return]

    @app.get("/cardinality/label-values/{metric_name}")
    async def get_metric_label_values(metric_name: str) -> dict[str, Any]:
        """Get label value distribution for a specific metric."""
        return await run_registry_work(monitor.get_label_value_distribution, metric_name)  # type: ignore[no-any-return]

    logger.info(
        "Added cardinality monitoring endpoints",
        endpoints=[
            "/api/metrics/cardinality (JSON API)",
            "/cardinality (HTML report)",
            "/cardinality/all-metrics",
            "/cardinality/all-labels",
            "/cardinality/export/json",
        ],
    )
