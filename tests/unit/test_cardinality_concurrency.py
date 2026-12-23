"""Cardinality pages while an analysis runs on another thread.

An analysis walks the whole registry. It must not hold the event loop, and a page must not show the
tables that a running analysis has only partly rebuilt.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from prometheus_client import CollectorRegistry
from prometheus_client.core import GaugeMetricFamily, HistogramMetricFamily, Metric
from pydantic import SecretStr

from meraki_dashboard_exporter.app import ExporterApp
from meraki_dashboard_exporter.core.cardinality import CardinalityMonitor
from meraki_dashboard_exporter.core.config import Settings
from meraki_dashboard_exporter.core.config_models import MerakiSettings


class PausedRegistry(CollectorRegistry):
    """Yields a gauge, then waits for the test before it yields a histogram's samples."""

    def __init__(self, on_pause: Callable[[], object]) -> None:
        """Call ``on_pause`` when an analysis reaches the pause."""
        super().__init__()
        self.release = threading.Event()
        self.gave_up = False
        self._on_pause = on_pause

    def pause(self) -> None:
        """Wait for the test, or give up so that a blocked event loop fails instead of hanging."""
        self._on_pause()
        if not self.release.wait(timeout=5.0):
            self.gave_up = True

    def collect(self) -> Iterator[Metric]:
        """Yield two product families, the second one with samples that pause."""
        gauge = GaugeMetricFamily("meraki_first", "First", labels=["site"])
        gauge.add_metric(["a"], 1)
        yield gauge
        histogram = HistogramMetricFamily("meraki_second", "Second", labels=["switch_slot"])
        histogram.add_metric(["1"], [("1", 1), ("+Inf", 2)], 3)
        histogram.samples = _PausingSamples(histogram.samples, self.pause)
        yield histogram


class _PausingSamples(list[Any]):
    """Samples that pause when they are read."""

    def __init__(self, samples: list[Any], pause: Callable[[], None]) -> None:
        super().__init__(samples)
        self._pause = pause

    def __iter__(self) -> Iterator[Any]:
        self._pause()
        return super().__iter__()


@pytest.mark.parametrize(
    "read",
    [
        CardinalityMonitor.get_all_metrics,
        CardinalityMonitor.get_all_labels,
        CardinalityMonitor.get_histogram_analysis,
        CardinalityMonitor.get_label_value_distribution,
    ],
    ids=lambda read: read.__name__,
)
def test_reader_never_sees_a_half_built_table(read: Callable[[CardinalityMonitor], Any]) -> None:
    """A read that starts during an analysis returns what the finished analysis holds."""
    paused = threading.Event()
    registry = PausedRegistry(paused.set)
    monitor = CardinalityMonitor(registry=registry)
    monitor.mark_first_run_complete()

    with ThreadPoolExecutor(max_workers=2) as pool:
        analysis = pool.submit(monitor.analyze_cardinality)
        assert paused.wait(timeout=15.0)
        reading = pool.submit(read, monitor)
        wait([reading], timeout=0.2)
        registry.release.set()
        analysis.result(timeout=15.0)
        seen = reading.result(timeout=15.0)

    assert not registry.gave_up
    assert seen == read(monitor)


@pytest.fixture
def exporter() -> ExporterApp:
    """Provide the real application."""
    return ExporterApp(Settings(meraki=MerakiSettings(api_key=SecretStr("a" * 40), org_id="1")))


@pytest.mark.parametrize(
    ("path", "analysis_running"),
    [
        # These analyse for themselves when the cache is cold.
        ("/cardinality", False),
        ("/api/metrics/cardinality", False),
        ("/api/metrics/cardinality?format=full", False),
        ("/cardinality/export/json", False),
        # These only read the tables, which a running analysis is rebuilding.
        ("/cardinality/all-metrics", True),
        ("/cardinality/all-labels", True),
        ("/cardinality/label-values/meraki_second", True),
    ],
)
async def test_route_leaves_the_event_loop_free(
    exporter: ExporterApp, path: str, analysis_running: bool
) -> None:
    """The event loop still runs while the analysis a page needs is in progress."""
    loop = asyncio.get_running_loop()
    paused = asyncio.Event()
    registry = PausedRegistry(lambda: loop.call_soon_threadsafe(paused.set))
    monitor = exporter.cardinality_monitor
    monitor.registry = registry
    monitor.mark_first_run_complete()

    transport = ASGITransport(app=exporter.create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        tasks: list[asyncio.Task[Any]] = []
        if analysis_running:
            tasks.append(
                asyncio.create_task(exporter._run_registry_work(monitor.analyze_cardinality))
            )
            await asyncio.wait_for(paused.wait(), timeout=15.0)
        request = asyncio.create_task(client.get(path))
        tasks.append(request)
        await asyncio.wait_for(paused.wait(), timeout=15.0)
        await asyncio.wait({request}, timeout=0.2)
        registry.release.set()
        await asyncio.gather(*tasks)

    assert not registry.gave_up, "the event loop was blocked until the analysis gave up waiting"
    response = request.result()
    assert response.status_code == 200
    assert "switch_slot" in response.text


async def test_json_replies_keep_their_shape(exporter: ExporterApp) -> None:
    """Scripts read these keys."""
    registry = PausedRegistry(lambda: None)
    registry.release.set()
    exporter.cardinality_monitor.registry = registry
    exporter.cardinality_monitor.mark_first_run_complete()

    transport = ASGITransport(app=exporter.create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        summary = (await client.get("/api/metrics/cardinality?k=1&sort_by=growth")).json()
        full = (await client.get("/api/metrics/cardinality?format=full")).json()
        export = (await client.get("/cardinality/export/json")).json()
        values = (await client.get("/cardinality/label-values/meraki_first")).json()

    assert summary.keys() == {
        "top_metrics",
        "total_metrics_analyzed",
        "total_series",
        "warnings_count",
        "critical_count",
        "sort_by",
        "k",
        "timestamp",
    }
    assert (summary["k"], summary["sort_by"], len(summary["top_metrics"])) == (1, "growth", 1)
    assert (
        full.keys()
        == export.keys()
        == {
            "timestamp",
            "summary",
            "all_metrics",
            "all_labels",
            "label_value_distribution",
            "histogram_analysis",
            "growth_rates",
        }
    )
    assert values == {"meraki_first": {"site": ["a"]}}


async def test_busy_registry_workers_refuse_the_page(exporter: ExporterApp) -> None:
    """A page does not queue behind busy workers; it answers 503 as /metrics and /status do."""
    exporter._registry_work_slots = asyncio.BoundedSemaphore(1)
    await exporter._registry_work_slots.acquire()

    transport = ASGITransport(app=exporter.create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/cardinality/export/json")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "1"
