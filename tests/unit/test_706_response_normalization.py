"""Regression coverage for SDK exhausted-retry response normalization (#706)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_ROOT = Path(__file__).parents[2]


@pytest.mark.parametrize(
    ("source_file", "function_name", "method", "expected"),
    [
        (
            "src/meraki_dashboard_exporter/collectors/devices/ms_stack.py",
            "collect_for_network",
            "self.api.switch.getNetworkSwitchStacks",
            {"expect": "list"},
        ),
        (
            "src/meraki_dashboard_exporter/collectors/organization.py",
            "_collect_device_counts_by_model",
            "self.api.organizations.getOrganizationDevicesOverviewByModel",
            {"expect": "dict", "unwrap_items": "False"},
        ),
        (
            "src/meraki_dashboard_exporter/collectors/organization.py",
            "_collect_packet_capture_metrics",
            "self.api.organizations.getOrganizationDevicesPacketCaptureCaptures",
            {"expect": "dict", "unwrap_items": "False"},
        ),
    ],
)
def test_exhausted_retry_fetches_use_response_normalizer(
    source_file: str, function_name: str, method: str, expected: dict[str, str]
) -> None:
    """Every audited response fetch delegates error shapes to the shared normalizer."""
    tree = ast.parse((_ROOT / source_file).read_text())
    function = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name
    )
    assert any(
        isinstance(node, ast.Call)
        and ast.unparse(node.func) == "facade_for(self).call"
        and node.args
        and ast.unparse(node.args[0]) == method
        and expected.items() <= {(kw.arg, ast.unparse(kw.value)) for kw in node.keywords}
        for node in ast.walk(function)
    ), f"{function_name} must use facade normalization for {method} with {expected}"
