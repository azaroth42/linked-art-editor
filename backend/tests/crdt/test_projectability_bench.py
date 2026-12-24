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

It also prints what issue #345 added to a write (contract 1.8b §3 item 14): ``Room._vet`` (the walk
over the bytes, and pycrdt's own decoding as before; not part of T1) and ``Room._encodable`` (part
of T1).

Issue #226 (contract 1.8c §5) adds, on the same two records:

- T3, one lineage costs nothing per write: the lineage bookkeeping of ``Room._write_batch``
  (``Room._extend_lineage``, timed inside it) over 1,000 one-character writes, p99 <= 0.02 ms on
  both; the write p50/p95/p99 are reported (no compaction every 200 updates any more);
- T4, a refusal at the row bound: ``Room._rebuild_shadow`` (the replay of the state and 5,000
  one-character rows) p95 <= 40 ms on the largest LUX record;
- T5, a load at the row bound: ``open`` of a draft with 5,000 one-character rows (read, replay,
  verify, compact, commit, build the room) p95 <= 250 ms on both
  records (owner decision 2026-12-23; first set at 150 ms on the largest).

Report the machine's load average (``uptime``) next to every figure.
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
from lae.crdt import rooms, store
from lae.crdt.rooms import InMemoryRoomManager, Room
from lae.projection.project import record_map
from tests.crdt.helpers import crash, create_record, sample_record, sessions_of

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

    def _vet(self, update: bytes, user_id: UUID | None) -> None:
        start = time.perf_counter()
        super()._vet(update, user_id)
        self.__dict__.setdefault("vet_ms", []).append((time.perf_counter() - start) * 1000)

    def _encodable(self) -> bool:
        start = time.perf_counter()
        encodable = super()._encodable()
        self.__dict__.setdefault("encodable_ms", []).append((time.perf_counter() - start) * 1000)
        return encodable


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
) -> tuple[list[float], float, dict[str, list[float]]]:
    """``(write ms, updates per second, ms of each part TimedRoom times)`` of ``WRITES`` inserts on
    a new draft."""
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
        return (
            writes,
            per_second,
            {part: room.__dict__.get(part, []) for part in ("check_ms", "vet_ms", "encodable_ms")},
        )


@pytest.mark.parametrize("which", list(RECORDS))
async def test_the_check_meets_its_cost_threshold(db_engine: AsyncEngine, which: str) -> None:
    data = RECORDS[which]
    today, today_rate, _ = await run(db_engine, data, TodayRoom)
    checked, checked_rate, parts = await run(db_engine, data, TimedRoom)
    check = parts["check_ms"]
    assert len(check) == WRITES
    check_p50, check_p95 = statistics.median(check), percentile(check, 0.95)
    share = checked_rate / today_rate
    print(
        f"\n{which}: today write p50 {statistics.median(today):.2f} ms "
        f"p95 {percentile(today, 0.95):.2f} ms, {today_rate:.0f} updates/s"
        f"\n{which}: check write p50 {statistics.median(checked):.2f} ms "
        f"p95 {percentile(checked, 0.95):.2f} ms, {checked_rate:.0f} updates/s ({share:.0%})"
        f"\n{which}: check alone p50 {check_p50:.3f} ms p95 {check_p95:.3f} ms"
        f"\n{which}: vet p50 {statistics.median(parts['vet_ms']) * 1000:.1f} us, encodable p50 "
        f"{statistics.median(parts['encodable_ms']) * 1000:.1f} us"
    )
    max_p50, max_p95, min_share = THRESHOLDS[which]
    assert check_p50 <= max_p50, f"T1: check p50 {check_p50:.3f} ms > {max_p50} ms"
    if max_p95 is not None:
        assert check_p95 <= max_p95, f"T1: check p95 {check_p95:.3f} ms > {max_p95} ms"
    assert share >= min_share, f"T2: {share:.0%} of today's updates per second < {min_share:.0%}"


# -- issue #226, contract 1.8c §5: T3, T4, T5 ---------------------------------------------------

LINEAGE_P99_MS = 0.02  # T3, both records
REBUILD_P95_MS = {"largest-lux": 40.0}  # T4
LOAD_P95_MS = 250.0  # T5, both records
BOUND_ROWS = 5_000
REPEATS = 20


class LineageTimedRoom(Room):
    """The room, with the lineage bookkeeping of ``_write_batch`` timed inside it."""

    lineage_ns: list[int]

    def _extend_lineage(self, update: bytes) -> bool:
        start = time.perf_counter_ns()
        try:
            return super()._extend_lineage(update)
        finally:
            self.__dict__.setdefault("lineage_ns", []).append(time.perf_counter_ns() - start)


def inserts(doc: Doc[Any], count: int) -> tuple[Doc[Any], list[bytes]]:
    """A replica of ``doc`` and ``count`` one-character inserts into its first ``Text``."""
    replica: Doc[Any] = Doc()
    replica.apply_update(doc.get_update())
    return replica, more_inserts(replica, count)


def more_inserts(replica: Doc[Any], count: int) -> list[bytes]:
    text = first_text(record_map(replica))
    assert text is not None
    updates = []
    for _ in range(count):
        before = replica.get_state()
        text.insert(0, "x")
        updates.append(replica.get_update(before))
    return updates


async def store_rows(engine: AsyncEngine, record_id: UUID, updates: list[bytes]) -> None:
    """Append ``updates`` as rows of the draft (epoch 0) in one transaction, as rooms would."""
    async with sessions_of(engine)() as session, session.begin():
        for update in updates:
            assert await store.append_update(session, record_id, 0, update, None) is not None


@pytest.mark.parametrize("which", list(RECORDS))
async def test_one_lineage_costs_nothing_per_write(db_engine: AsyncEngine, which: str) -> None:
    """T3."""
    record_id, _ = await create_record(db_engine, data=RECORDS[which])
    manager = InMemoryRoomManager(sessions_of(db_engine))
    manager.room_class = LineageTimedRoom
    async with manager:
        room = await manager.open(record_id)
        _replica, updates = inserts(room.ydoc, WRITES)
        writes: list[float] = []
        for update in updates:
            start = time.perf_counter()
            await room.write(update, None)
            writes.append((time.perf_counter() - start) * 1000)
        lineage_ms = [ns / 1e6 for ns in room.__dict__["lineage_ns"]]
    assert len(lineage_ms) == WRITES
    p99 = percentile(lineage_ms, 0.99)
    print(
        f"\n{which}: T3 lineage bookkeeping p50 {statistics.median(lineage_ms) * 1000:.2f} us "
        f"p99 {p99 * 1000:.2f} us; write p50 {statistics.median(writes):.2f} ms "
        f"p95 {percentile(writes, 0.95):.2f} ms p99 {percentile(writes, 0.99):.2f} ms "
        f"max {max(writes):.2f} ms"
    )
    assert p99 <= LINEAGE_P99_MS, f"T3: lineage bookkeeping p99 {p99:.4f} ms > {LINEAGE_P99_MS}"


@pytest.mark.parametrize("which", list(RECORDS))
async def test_a_refusal_and_a_load_at_the_row_bound(
    db_engine: AsyncEngine, which: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T4 and T5, with 5,000 one-character rows."""
    record_id, _ = await create_record(db_engine, data=RECORDS[which])
    sessions = sessions_of(db_engine)
    manager = InMemoryRoomManager(sessions)
    room = await manager.open(record_id)
    replica, updates = inserts(room.ydoc, BOUND_ROWS)
    await crash(manager)

    loads: list[float] = []
    for _ in range(REPEATS):  # T5: each load reads, replays, verifies and compacts 5,000 rows
        await store_rows(db_engine, record_id, updates)
        manager = InMemoryRoomManager(sessions)
        start = time.perf_counter()
        room = await manager.open(record_id)
        loads.append((time.perf_counter() - start) * 1000)
        assert room.rows == 0 and room.compactable
        await crash(manager)
        updates = more_inserts(replica, BOUND_ROWS)

    # T4: a room whose lineage holds 5,000 rows (its load-time compaction is refused here, so
    # that the rows stay in the lineage), and the replay a refusal costs.
    await store_rows(db_engine, record_id, updates)
    monkeypatch.setattr(rooms, "compaction_differs", lambda replayed, candidate: "projection")
    manager = InMemoryRoomManager(sessions)
    room = await manager.open(record_id)
    assert room.rows == BOUND_ROWS
    rebuilds: list[float] = []
    for _ in range(REPEATS):
        start = time.perf_counter()
        room._rebuild_shadow()
        rebuilds.append((time.perf_counter() - start) * 1000)
    await crash(manager)

    load_p95, rebuild_p95 = percentile(loads, 0.95), percentile(rebuilds, 0.95)
    print(
        f"\n{which}: T4 _rebuild_shadow ({BOUND_ROWS} rows) p50 "
        f"{statistics.median(rebuilds):.1f} ms p95 {rebuild_p95:.1f} ms"
        f"\n{which}: T5 load ({BOUND_ROWS} rows) p50 {statistics.median(loads):.1f} ms "
        f"p95 {load_p95:.1f} ms"
    )
    if which in REBUILD_P95_MS:
        limit = REBUILD_P95_MS[which]
        assert rebuild_p95 <= limit, f"T4: _rebuild_shadow p95 {rebuild_p95:.1f} ms > {limit}"
    assert load_p95 <= LOAD_P95_MS, f"T5: load p95 {load_p95:.1f} ms > {LOAD_P95_MS} ms"
