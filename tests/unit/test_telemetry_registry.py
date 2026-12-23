"""Compare the telemetry registry with the metrics the whole exporter registers, both ways.

``semconv.METRICS`` is generated from ``telemetry/registry``, and ``just gen-check`` keeps
the two equal. The exporter runs in its own process, because several metrics register once per
process and other tests clear the global registry.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from meraki_dashboard_exporter.core.constants.semconv import METRICS

_LIST_INSTRUMENTS = """
import asyncio, json
from prometheus_client import REGISTRY
from meraki_dashboard_exporter.app import ExporterApp

class Exporter:
    def export(self, metrics_data, **kwargs):
        from opentelemetry.sdk.metrics.export import MetricExportResult
        return MetricExportResult.SUCCESS

app = ExporterApp()
app.otel_metrics_bridge._exporter = Exporter()
asyncio.run(app.otel_metrics_bridge._export_once())
found = {}
for instrument in set(REGISTRY._collector_to_names):
    if not hasattr(instrument, "_labelnames"):
        continue
    family = instrument.describe()[0]
    name = family.name + ("_total" if family.type == "counter" else "")
    found[name] = (family.type, family.documentation, sorted(instrument._labelnames))
print("INSTRUMENTS " + json.dumps(found))
"""


# Collected but never registered, so it is not published. The registry already describes it.
_NOT_PUBLISHED = {"meraki_org_api_requests_by_operation"}


def _registered() -> dict[str, tuple[str, str, set[str]]]:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("MERAKI_EXPORTER_")
    }
    environment |= {
        "PYTHONPATH": os.pathsep.join(path for path in sys.path if path),
        "MERAKI_EXPORTER_MERAKI__API_KEY": "0" * 40,
        "MERAKI_EXPORTER_MERAKI__ORG_ID": "123456",
        "MERAKI_EXPORTER_CLIENTS__ENABLED": "true",
        "MERAKI_EXPORTER_COLLECTORS__COLLECT_INSIGHT": "true",
        "MERAKI_EXPORTER_WEBHOOKS__ENABLED": "true",
        "MERAKI_EXPORTER_WEBHOOKS__SHARED_SECRET": "x" * 40,
        "MERAKI_EXPORTER_OTEL__ENDPOINT": "http://127.0.0.1:1",
        "MERAKI_EXPORTER_OTEL__METRICS__ENABLED": "true",
        "MERAKI_EXPORTER_OTEL__LOGS__ENABLED": "true",
    }
    result = subprocess.run(
        [sys.executable, "-c", _LIST_INSTRUMENTS],
        env=environment,
        capture_output=True,
        text=True,
        timeout=100,
        check=False,
    )
    lines = [line for line in result.stdout.splitlines() if line.startswith("INSTRUMENTS ")]
    assert lines, result.stderr[-2000:]
    return {
        name: (kind, text, set(labels))
        for name, (kind, text, labels) in json.loads(lines[0].removeprefix("INSTRUMENTS ")).items()
    }


@pytest.mark.timeout(120)  # A fresh interpreter imports the whole exporter, slow on a busy machine.
def test_registry_matches_the_registered_instruments() -> None:
    """A metric missing on either side, or with another type, help text or label, fails here."""
    registered = _registered()

    assert set(registered) - set(METRICS) == set()
    assert set(METRICS) - set(registered) <= _NOT_PUBLISHED
    for name, (kind, text, labels) in registered.items():
        metric = METRICS[name]
        declared = {attribute.replace(".", "_") for attribute in metric.attributes}
        assert kind == metric.instrument, name
        if "." not in metric.name:  # The shared and OpenTelemetry names have their own wording.
            assert text == metric.help, name
        if metric.name.startswith("otel."):
            # OpenTelemetry also offers optional attributes here that the bridge does not know.
            assert labels <= declared, name
        else:
            assert labels == declared, name
