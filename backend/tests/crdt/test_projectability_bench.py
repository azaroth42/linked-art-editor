"""What the projectability check of issue #215 costs a room (contract §5.2; never in CI).

Run on the development machine with the slot database:

    LAE_BENCH=1 LAE_TEST_DATABASE_URL=... \
        uv run pytest -s -q -p no:xdist tests/crdt/test_projectability_bench.py

For a small record and the largest LUX record (860 maps), 1,000 one-character ``Text`` inserts
are written in sequence through ``Room.write``, once on today's path (``_check`` does nothing)
and once with the check. Prints the write p50/p95, updates per second and the check's own
p50/p95 (timed inside ``_check``), and asserts the thresholds:

- T1, the check alone: largest LUX record p50 <= 12 ms and p95 <= 20 ms; small record p50 <=
  0.5 ms;
- T2, the room's ceiling: small record >= 90 % of today's updates per second; largest LUX
  record >= 50 %.
"""

from __future__ import annotations

import os
import statistics
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from pycrdt import Doc, Map, Text
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.corpus import CORPUS_DIR, load_record
from lae.crdt.rooms import InMemoryRoomManager, Room
from lae.projection.project import record_map
from tests.crdt.helpers import create_record, sample_record, sessions_of

pytestmark = pytest.mark.skipif(
    os.environ.get("LAE_BENCH") != "1", reason="benchmark: set LAE_BENCH=1 (never in CI)"
)

LARGEST_LUX = CORPUS_DIR / "lux" / "person-2107305b-7a4c-4af8-9d02-7a75bb1b2a4e.json"
WRITES = 1000

# (check p50 ms, check p95 ms or None, share of today's updates per second)
THRESHOLDS: dict[str, tuple[float, float | None, float]] = {
    "small": (0.5, None, 0.90),
    "largest-lux": (12.0, 20.0, 0.50),
}


def largest_lux(uri: str) -> dict[str, Any]:
    record = load_record(LARGEST_LUX)
    record["id"] = uri
    return record


RECORDS: dict[str, Callable[[str], dict[str, Any]]] = {
    "small": sample_record,
    "largest-lux": largest_lux,
}


class TodayRoom(Room):
    """Today's path: no check."""

    def _check(self, update: bytes) -> None:
        return None


class TimedRoom(Room):
    """The new path, with the check's own time recorded."""

    check_ms: list[float]

    def _check(self, update: bytes) -> None:
        start = time.perf_counter()
        try:
            super()._check(update)
        finally:
            self.__dict__.setdefault("check_ms", []).append((time.perf_counter() - start) * 1000)


def first_text(node: Map[Any]) -> Text | None:
    for _key, value in node.items():
        if isinstance(value, Text):
            return value
        if isinstance(value, Map):
            found = first_text(value)
            if found is not None:
                return found
    return None


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))]


async def run(
    engine: AsyncEngine, data: Callable[[str], dict[str, Any]], room_class: type[Room]
) -> tuple[list[float], float, list[float]]:
    """``(write ms, updates per second, check ms)`` of ``WRITES`` inserts on a new draft."""
    record_id: UUID
    record_id, _ = await create_record(engine, data=data)
    manager = InMemoryRoomManager(sessions_of(engine))
    manager.room_class = room_class
    async with manager:
        room = await manager.open(record_id)
        replica: Doc[Any] = Doc()
        replica.apply_update(room.ydoc.get_update())
        text = first_text(record_map(replica))
        assert text is not None
        updates = []
        for _ in range(WRITES):
            before = replica.get_state()
            text.insert(0, "x")
            updates.append(replica.get_update(before))
        writes: list[float] = []
        started = time.perf_counter()
        for update in updates:
            start = time.perf_counter()
            await room.write(update, None)
            writes.append((time.perf_counter() - start) * 1000)
        per_second = WRITES / (time.perf_counter() - started)
        return writes, per_second, list(getattr(room, "check_ms", []))


@pytest.mark.parametrize("which", list(RECORDS))
async def test_the_check_meets_its_cost_threshold(db_engine: AsyncEngine, which: str) -> None:
    data = RECORDS[which]
    today, today_rate, _ = await run(db_engine, data, TodayRoom)
    checked, checked_rate, check = await run(db_engine, data, TimedRoom)
    assert len(check) == WRITES
    check_p50, check_p95 = statistics.median(check), percentile(check, 0.95)
    share = checked_rate / today_rate
    print(
        f"\n{which}: today write p50 {statistics.median(today):.2f} ms "
        f"p95 {percentile(today, 0.95):.2f} ms, {today_rate:.0f} updates/s"
        f"\n{which}: check write p50 {statistics.median(checked):.2f} ms "
        f"p95 {percentile(checked, 0.95):.2f} ms, {checked_rate:.0f} updates/s ({share:.0%})"
        f"\n{which}: check alone p50 {check_p50:.3f} ms p95 {check_p95:.3f} ms"
    )
    max_p50, max_p95, min_share = THRESHOLDS[which]
    assert check_p50 <= max_p50, f"T1: check p50 {check_p50:.3f} ms > {max_p50} ms"
    if max_p95 is not None:
        assert check_p95 <= max_p95, f"T1: check p95 {check_p95:.3f} ms > {max_p95} ms"
    assert share >= min_share, f"T2: {share:.0%} of today's updates per second < {min_share:.0%}"
