"""Tests for logging decorators and their helpers."""

import pytest
from structlog.contextvars import bound_contextvars, get_contextvars
from structlog.testing import capture_logs

import meraki_dashboard_exporter.core.logging_decorators as ld


async def test_log_api_call_binds_context_for_the_async_call() -> None:
    """The awaited method sees the call context without leaking it to the caller."""

    @ld.log_api_call("fetch")
    async def fetch(_self: object, org_id: str) -> str:
        return get_contextvars()["org_id"]

    with bound_contextvars(org_id="outer-org"):
        assert await fetch(object(), org_id="inner-org") == "inner-org"
        assert get_contextvars()["org_id"] == "outer-org"


@pytest.mark.usefixtures("force_debug_log_capture")
async def test_log_collection_progress_logs_counts_and_returns_result() -> None:
    """The async method receives its counts and logs the corresponding progress."""

    @ld.log_collection_progress("items")
    async def process(_self: object, *, current: int, total: int) -> int:
        return total - current

    with capture_logs() as events:
        assert await process(object(), current=1, total=4) == 3

    assert events[0]["progress_percent"] == 25.0


def test_extract_context_from_args_and_kwargs():
    """Should prefer kwargs but fallback to first arg for org_id."""
    ctx = ld._extract_context(("org_123",), {"network_id": "n1", "name": "Test"})
    assert ctx == {"network_id": "n1", "name": "Test", "org_id": "org_123"}


def test_get_result_info_various_types():
    """Ensure result info summarises data correctly."""
    assert ld._get_result_info(None) == {"result": "none"}
    assert ld._get_result_info([1, 2]) == {"result_count": 2, "result_type": "list"}
    assert ld._get_result_info({"items": [1]}) == {"result_type": "dict", "result_count": 1}
    assert ld._get_result_info({"a": 1}) == {"result_type": "dict"}
    assert ld._get_result_info("hi") == {"result_type": "str"}
