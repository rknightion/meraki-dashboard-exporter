"""Tests for batch processing utilities."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from meraki_dashboard_exporter.core.batch_processing import (
    process_in_batches_with_errors,
)


class TestProcessInBatchesWithErrors:
    """Test process_in_batches_with_errors functionality."""

    async def test_successful_batch_processing(self):
        """Test processing items successfully in batches."""
        processed_items = []

        async def process_item(item: int) -> str:
            await asyncio.sleep(0.01)
            processed_items.append(item)
            return f"processed_{item}"

        items = list(range(10))
        results = await process_in_batches_with_errors(
            items, process_item, batch_size=3, delay_between_batches=0.01, item_description="number"
        )

        # All items should be processed
        assert len(results) == 10
        assert sorted(processed_items) == items

        # Check results
        for i, (item, result) in enumerate(results):
            assert item == i
            assert result == f"processed_{i}"

    async def test_batch_processing_with_errors(self):
        """Test handling errors during batch processing."""

        async def process_item(item: int) -> str:
            await asyncio.sleep(0.01)
            if item % 3 == 0:
                raise ValueError(f"Item {item} failed")
            return f"processed_{item}"

        items = list(range(9))
        results = await process_in_batches_with_errors(
            items, process_item, batch_size=3, item_description="number"
        )

        # All items should have results (either success or exception)
        assert len(results) == 9

        # Check successful and failed items
        successful = 0
        failed = 0
        for item, result in results:
            if isinstance(result, Exception):
                failed += 1
                assert item % 3 == 0
                assert str(result) == f"Item {item} failed"
            else:
                successful += 1
                assert result == f"processed_{item}"

        assert successful == 6  # items 1,2,4,5,7,8
        assert failed == 3  # items 0,3,6

    async def test_batch_size_respected(self):
        """Test that batch size limits concurrency."""
        concurrent_count = 0
        max_concurrent = 0

        async def process_item(item: int) -> int:
            nonlocal concurrent_count, max_concurrent
            concurrent_count += 1
            max_concurrent = max(max_concurrent, concurrent_count)
            await asyncio.sleep(0.05)
            concurrent_count -= 1
            return item

        items = list(range(10))
        await process_in_batches_with_errors(
            items, process_item, batch_size=3, delay_between_batches=0
        )

        # Max concurrent should not exceed batch size
        assert max_concurrent <= 3

    async def test_delay_between_batches(self, monkeypatch):
        """Test batch starts follow the configured monotonic schedule."""
        batch_times = []
        clock = 0.0

        def monotonic() -> float:
            return clock

        async def sleep(delay: float) -> None:
            nonlocal clock
            clock += delay

        monkeypatch.setattr(
            "meraki_dashboard_exporter.core.batch_processing.time.monotonic", monotonic
        )
        monkeypatch.setattr("meraki_dashboard_exporter.core.batch_processing.asyncio.sleep", sleep)

        async def process_item(item: int) -> int:
            batch_times.append((item, monotonic()))
            return item

        items = list(range(6))
        await process_in_batches_with_errors(
            items, process_item, batch_size=2, delay_between_batches=0.02
        )

        batch2_start = min(t for i, t in batch_times if i in {2, 3})
        batch3_start = min(t for i, t in batch_times if i in {4, 5})

        assert batch2_start == 0.02
        assert batch3_start == 0.04

    async def test_error_context_function(self):
        """Test custom error context extraction."""
        # Track error contexts to ensure they are properly used

        async def process_item(item: dict[str, Any]) -> str:
            if item["fail"]:
                raise ValueError(f"Failed processing {item['id']}")
            return f"processed_{item['id']}"

        def get_error_context(item: dict[str, Any]) -> dict[str, Any]:
            return {"item_id": item["id"], "item_type": item["type"]}

        items = [
            {"id": 1, "type": "A", "fail": False},
            {"id": 2, "type": "B", "fail": True},
            {"id": 3, "type": "A", "fail": False},
        ]

        # Capture log output to verify context was used
        results = await process_in_batches_with_errors(
            items, process_item, error_context_func=get_error_context, item_description="test_item"
        )

        # Check results
        assert len(results) == 3
        assert results[0][1] == "processed_1"
        assert isinstance(results[1][1], ValueError)
        assert results[2][1] == "processed_3"

    async def test_empty_items_list(self):
        """Test processing empty list."""

        async def process_item(item: int) -> str:
            return f"processed_{item}"

        results = await process_in_batches_with_errors([], process_item, batch_size=3)

        assert results == []

    async def test_single_item(self):
        """Test processing single item."""

        async def process_item(item: str) -> str:
            return f"processed_{item}"

        results = await process_in_batches_with_errors(["test"], process_item, batch_size=10)

        assert len(results) == 1
        assert results[0] == ("test", "processed_test")

    async def test_on_error_sink_invoked_per_failure(self):
        """on_error is invoked exactly once per swallowed per-item exception.

        #621: per-item batch failures must be surfaced to the collector error
        counter. The sink fires once per failing item while partial results are
        still returned unchanged.
        """
        error_calls = 0

        seen_errors: list[Exception] = []

        def on_error(error: Exception) -> None:
            nonlocal error_calls
            error_calls += 1
            seen_errors.append(error)

        async def process_item(item: int) -> str:
            await asyncio.sleep(0.01)
            if item % 3 == 0:
                raise ValueError(f"Item {item} failed")
            return f"processed_{item}"

        items = list(range(9))
        results = await process_in_batches_with_errors(
            items,
            process_item,
            batch_size=3,
            item_description="number",
            on_error=on_error,
        )

        # Items 0, 3, 6 fail -> 3 sink invocations.
        assert error_calls == 3
        assert [str(error) for error in seen_errors] == [
            "Item 0 failed",
            "Item 3 failed",
            "Item 6 failed",
        ]

        # Partial results are still returned unchanged (control flow intact).
        assert len(results) == 9
        successful = [r for _, r in results if not isinstance(r, Exception)]
        failed = [r for _, r in results if isinstance(r, Exception)]
        assert len(successful) == 6
        assert len(failed) == 3

    async def test_on_error_sink_not_invoked_on_success(self):
        """on_error is never invoked when every item succeeds."""
        error_calls = 0

        def on_error(_error: Exception) -> None:
            nonlocal error_calls
            error_calls += 1

        async def process_item(item: int) -> str:
            return f"processed_{item}"

        results = await process_in_batches_with_errors(
            list(range(5)), process_item, batch_size=2, on_error=on_error
        )

        assert error_calls == 0
        assert len(results) == 5

    async def test_base_exception_filtering(self):
        """Test that non-Exception BaseExceptions are filtered out."""

        # Create custom BaseException for testing
        class CustomBaseException(BaseException):
            pass

        async def process_item(item: int) -> str:
            if item == 1:
                raise CustomBaseException("Not an Exception")  # BaseException but not Exception
            elif item == 2:
                raise ValueError("Regular exception")
            return f"processed_{item}"

        items = [0, 1, 2, 3]
        results = await process_in_batches_with_errors(items, process_item, batch_size=4)

        # CustomBaseException should be filtered out
        assert len(results) == 3
        assert results[0] == (0, "processed_0")
        # Item 1 with CustomBaseException is filtered out
        assert results[1][0] == 2
        assert isinstance(results[1][1], ValueError)
        assert results[2] == (3, "processed_3")

    async def test_max_concurrency_bounds_in_flight_items(self):
        """A batch of 30 with max_concurrency=5 never has more than 5 items in flight."""
        process_item, state = _in_flight_probe()

        items = list(range(30))
        results = await process_in_batches_with_errors(
            items,
            process_item,
            batch_size=30,
            delay_between_batches=0.0,
            max_concurrency=5,
        )

        assert state["peak"] == 5
        assert [item for item, _ in results] == items
        assert [result for _, result in results] == [f"processed_{i}" for i in items]

    async def test_max_concurrency_two_over_ten_items(self):
        """max_concurrency=2 over 10 items observes at most 2 in flight."""
        process_item, state = _in_flight_probe()

        results = await process_in_batches_with_errors(
            list(range(10)), process_item, batch_size=10, max_concurrency=2
        )

        assert state["peak"] == 2
        assert len(results) == 10

    async def test_max_concurrency_none_keeps_whole_batch_in_flight(self):
        """Without max_concurrency the whole batch still starts at once."""
        process_item, state = _in_flight_probe()

        await process_in_batches_with_errors(list(range(12)), process_item, batch_size=12)

        assert state["peak"] == 12

    async def test_max_concurrency_still_reports_item_errors(self):
        """A failing item still lands in the results and reaches on_error."""
        seen: list[Exception] = []

        async def process_item(item: int) -> str:
            await asyncio.sleep(0)
            if item == 3:
                raise ValueError("boom")
            return f"processed_{item}"

        results = await process_in_batches_with_errors(
            list(range(6)),
            process_item,
            batch_size=6,
            max_concurrency=2,
            on_error=seen.append,
        )

        assert [item for item, _ in results] == list(range(6))
        assert isinstance(results[3][1], ValueError)
        assert results[4] == (4, "processed_4")
        assert len(seen) == 1

    async def test_max_concurrency_must_be_positive(self):
        """A non-positive bound is a programming error, not a deadlock."""
        process_item, _ = _in_flight_probe()

        with pytest.raises(ValueError, match="max_concurrency"):
            await process_in_batches_with_errors([1], process_item, max_concurrency=0)


def _in_flight_probe() -> tuple[Any, dict[str, int]]:
    """Return an async item function and the counters it updates."""
    state = {"running": 0, "peak": 0}

    async def process_item(item: int) -> str:
        state["running"] += 1
        state["peak"] = max(state["peak"], state["running"])
        try:
            await asyncio.sleep(0.01)
        finally:
            state["running"] -= 1
        return f"processed_{item}"

    return process_item, state
