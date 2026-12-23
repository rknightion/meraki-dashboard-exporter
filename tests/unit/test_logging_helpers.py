"""Tests for logging helpers functions."""

# ruff: noqa: S101

import structlog

from meraki_dashboard_exporter.core import logging_helpers as lh


def test_log_context_binds_and_unbinds(monkeypatch):
    """Ensure LogContext binds and unbinds values."""
    calls: list[tuple[str, object]] = []

    def fake_bind(**kwargs):
        calls.append(("bind", kwargs))
        return object()

    def fake_unbind(*args):
        calls.append(("unbind", args))

    monkeypatch.setattr(structlog.contextvars, "bind_contextvars", fake_bind)
    monkeypatch.setattr(structlog.contextvars, "unbind_contextvars", fake_unbind)

    with lh.LogContext(example="value"):
        pass

    assert calls == [("bind", {"example": "value"}), ("unbind", ("example",))]
