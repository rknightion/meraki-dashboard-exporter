"""Unit tests for BaseOrganizationCollector helpers."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import structlog

from meraki_dashboard_exporter.collectors.organization_collectors.base import (
    BaseOrganizationCollector,
)
from meraki_dashboard_exporter.core.error_handling import CollectorError, ErrorCategory


class _HTTPStatusError(Exception):
    def __init__(self, status: int, message: str) -> None:
        self.status = status
        super().__init__(message)


class _DummyOrganizationSubCollector(BaseOrganizationCollector):
    """Concrete sub-collector for testing BaseOrganizationCollector."""


def _make_sub_collector() -> _DummyOrganizationSubCollector:
    parent = MagicMock()
    return _DummyOrganizationSubCollector(parent)


class TestHandleUnavailableEndpoint:
    """Focused checks for BaseOrganizationCollector._handle_unavailable_endpoint."""

    @pytest.mark.parametrize(
        "exc",
        [
            _HTTPStatusError(402, "Payment Required"),
            _HTTPStatusError(404, "Not Found"),
            CollectorError("not available", ErrorCategory.API_NOT_AVAILABLE),
        ],
    )
    def test_suppresses_api_not_available_and_logs_debug(self, exc: Exception) -> None:
        """Unavailable-endpoint errors log at debug level and exit the block cleanly."""
        sub = _make_sub_collector()
        sub_logger = MagicMock()
        continued = False

        with sub._handle_unavailable_endpoint(
            sub_logger,
            org_id="1",
            org_name="Org",
            unavailable_message="Endpoint not available",
        ):
            raise exc
            continued = True  # pragma: no cover

        assert not continued
        sub_logger.debug.assert_called_once_with(
            "Endpoint not available",
            org_id="1",
            org_name="Org",
        )

    @pytest.mark.parametrize(
        "exc",
        [
            _HTTPStatusError(500, "Request 404 failed"),
            _HTTPStatusError(403, "Forbidden"),
            RuntimeError("boom"),
        ],
    )
    def test_reraises_non_unavailable_errors(self, exc: Exception) -> None:
        """Real failures re-raise instead of being treated as unavailable endpoints."""
        sub = _make_sub_collector()
        sub_logger = MagicMock()

        with (
            pytest.raises(type(exc)),
            sub._handle_unavailable_endpoint(
                sub_logger,
                org_id="1",
                org_name="Org",
                unavailable_message="Endpoint not available",
            ),
        ):
            raise exc

        sub_logger.debug.assert_not_called()

    def test_binds_and_unbinds_log_context(self) -> None:
        """LogContext carries org_id and org_name inside the block and clears on exit."""
        structlog.contextvars.clear_contextvars()
        sub = _make_sub_collector()
        sub_logger = MagicMock()
        seen: dict[str, object] = {}

        with sub._handle_unavailable_endpoint(
            sub_logger,
            org_id="42",
            org_name="Example Org",
            unavailable_message="Endpoint not available",
        ):
            seen = dict(structlog.contextvars.get_contextvars())

        assert seen == {"org_id": "42", "org_name": "Example Org"}
        assert structlog.contextvars.get_contextvars() == {}
