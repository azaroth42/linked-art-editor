"""The swap (Step 2.18, contract §5 tests 23-27; §2.5, §3.4 items 16-20)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from typing import Any

import asyncpg
import pytest

from lae.bootstrap.common import (
    BOOTSTRAP_CONTEXT_VERSION,
    BOOTSTRAP_EXPANDER_VERSION,
    BOOTSTRAP_LOADED_AT,
    BOOTSTRAP_REWRITE_SINCE,
    QLEVER_INDEX_WATERMARK,
    QLEVER_INDEX_WATERMARK_TIME,
    asyncpg_dsn,
)
from lae.rdf import EXPANDER_VERSION
from lae.sync import rebuild
from lae.sync.active import ACTIVE_KEY, PREVIOUS_KEY, REBUILD_KEY, parse_active, parse_previous
from lae.sync.rebuild import RebuildError, RebuildPhase, RebuildState
from tests.sync.conftest import snapshot_tables
from tests.sync.rebuild_support import BLUE_URL, World
from tests.sync.test_rebuild_build import until_waiting

SWAP_KEYS = (
    QLEVER_INDEX_WATERMARK,
    QLEVER_INDEX_WATERMARK_TIME,
    BOOTSTRAP_CONTEXT_VERSION,
    BOOTSTRAP_EXPANDER_VERSION,
    ACTIVE_KEY,
    PREVIOUS_KEY,
    REBUILD_KEY,
)


async def value(conn: asyncpg.Connection, key: str) -> Any:
    raw = await conn.fetchval("SELECT value::text FROM sync_state WHERE key = $1", key)
    return None if raw is None else json.loads(raw)


async def ready(world: World) -> RebuildState:
    """A rebuild in ``replaying`` after one pass, with blue synced."""
    await world.publish("Swap Sutton")
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)
    return await world.step(state)


WRITES = list(range(1, 8))


@pytest.mark.parametrize("fail_after", [*WRITES, "audit"])
async def test_the_swap_writes_every_key_in_one_transaction(
    world: World, monkeypatch: pytest.MonkeyPatch, fail_after: Any
) -> None:
    state = await ready(world)
    _, before = await snapshot_tables(world.conn)
    real_put = rebuild._put
    real_audit = rebuild.write_admin_audit_conn
    writes: list[str] = []

    async def put(conn: asyncpg.Connection, key: str, stored: Any) -> None:
        await real_put(conn, key, stored)
        writes.append(key)
        if len(writes) == fail_after:
            raise RuntimeError(f"injected after writing {key}")

    async def audit(*args: Any, **kwargs: Any) -> None:
        await real_audit(*args, **kwargs)
        raise RuntimeError("injected after the audit entry")

    monkeypatch.setattr(rebuild, "_put", put)
    if fail_after == "audit":
        monkeypatch.setattr(rebuild, "write_admin_audit_conn", audit)
    with pytest.raises(RuntimeError, match="injected"):
        await world.swap(state)
    _, after = await snapshot_tables(world.conn)
    assert after == before
    assert await world.audits("qlever.swap") == []
    if fail_after == "audit":
        assert sorted(writes) == sorted(SWAP_KEYS)

    monkeypatch.setattr(rebuild, "_put", real_put)
    monkeypatch.setattr(rebuild, "write_admin_audit_conn", real_audit)
    blue_watermark = await value(world.conn, QLEVER_INDEX_WATERMARK)
    blue_time = await value(world.conn, QLEVER_INDEX_WATERMARK_TIME)
    green = await world.swap(state)
    assert state.export is not None
    assert await value(world.conn, QLEVER_INDEX_WATERMARK) == state.replayed_through
    assert await value(world.conn, QLEVER_INDEX_WATERMARK_TIME) == state.export["snapshot_at"]
    assert await value(world.conn, BOOTSTRAP_CONTEXT_VERSION) == state.export["context_version"]
    assert await value(world.conn, BOOTSTRAP_EXPANDER_VERSION) == EXPANDER_VERSION
    active = parse_active(await value(world.conn, ACTIVE_KEY))
    assert active == green
    assert active.generation == 1 and active.managed and active.built_through == state.watermark
    assert active.port == state.port and active.name == state.name
    assert active.rebuild_id == state.id and active.swapped_at is not None
    previous = parse_previous(await value(world.conn, PREVIOUS_KEY))
    assert previous.generation == 0 and previous.url == BLUE_URL and not previous.managed
    assert previous.rollback_watermark is not None
    assert previous.rollback_watermark <= blue_watermark
    assert previous.rollback_watermark_time == blue_time
    assert previous.stopped_at is None and previous.stop_after > active.swapped_at
    sidecars = await world.conn.fetch(
        "SELECT id, version, status::text FROM sidecar_datasets ORDER BY id"
    )
    assert [tuple(row) for row in previous.sidecars] == [tuple(row) for row in sidecars]
    assert (await world.state()).phase == RebuildPhase.SWAPPED
    assert len(await world.audits("qlever.swap")) == 1


async def test_the_swap_takes_the_locks_in_order(world: World, db_url: str) -> None:
    # A first rebuild, so qlever_active and qlever_previous are rows that can be locked.
    await world.publish("Order Ochs")
    await world.sync()
    assert (await world.rebuild()).phase == RebuildPhase.SWAPPED
    await world.retire_previous()
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)
    state = await world.step(state)
    holder = await asyncpg.connect(asyncpg_dsn(db_url))
    probe = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        # 1. The watermark row is held: the swap waits and has locked nothing else.
        async with holder.transaction():
            await holder.execute(
                "SELECT 1 FROM sync_state WHERE key = $1 FOR UPDATE", QLEVER_INDEX_WATERMARK
            )
            swapping = asyncio.ensure_future(world.swap(state))
            await until_waiting(probe, 1)
            async with probe.transaction():
                locked = await probe.fetch(
                    "SELECT key FROM sync_state WHERE key = ANY($1::text[]) FOR UPDATE NOWAIT",
                    [ACTIVE_KEY, PREVIOUS_KEY, REBUILD_KEY],
                )
                assert {row[0] for row in locked} == {ACTIVE_KEY, PREVIOUS_KEY, REBUILD_KEY}
            assert not swapping.done()
        await swapping
        assert parse_active(await value(world.conn, ACTIVE_KEY)).generation == 2
        await world.retire_previous()
        await world.sync()
        # 2. The request endpoint's transaction holds qlever_rebuild (and only it): the swap
        # takes the three rows before it, waits on the last, and goes on once it commits.
        state = await world.to_phase(RebuildPhase.REPLAYING)
        state = await world.step(state)
        async with holder.transaction():
            await holder.execute("SELECT 1 FROM sync_state WHERE key = $1 FOR UPDATE", REBUILD_KEY)
            swapping = asyncio.ensure_future(world.swap(state))
            await until_waiting(probe, 1)
            async with probe.transaction():
                with pytest.raises(asyncpg.LockNotAvailableError):
                    await probe.execute(
                        "SELECT 1 FROM sync_state WHERE key = $1 FOR UPDATE NOWAIT", ACTIVE_KEY
                    )
            stored = await holder.fetchval(
                "SELECT value->>'phase' FROM sync_state WHERE key = $1", REBUILD_KEY
            )
            assert stored == "replaying"
        await asyncio.wait_for(swapping, timeout=30)
        assert parse_active(await value(world.conn, ACTIVE_KEY)).generation == 3
    finally:
        await holder.close()
        await probe.close()


async def test_a_swap_retried_after_its_commit_writes_nothing(world: World) -> None:
    state = await ready(world)
    green = await world.swap(state)
    events, stored = await snapshot_tables(world.conn)
    again = await world.swap(state)
    assert again == green
    assert await snapshot_tables(world.conn) == (events, stored)
    assert len(await world.audits("qlever.swap")) == 1


def _stale(state: RebuildState) -> RebuildState:
    return dataclasses.replace(state, from_generation=state.from_generation + 1)


def _versions(state: RebuildState) -> RebuildState:
    assert state.export is not None
    return dataclasses.replace(state, export={**state.export, "expander_version": 999})


async def _previous_serving(world: World) -> None:
    await world.conn.execute(
        "INSERT INTO sync_state (key, value) VALUES ($1, $2::jsonb)",
        PREVIOUS_KEY,
        json.dumps({"url": "http://localhost:7999", "stopped_at": None}),
    )


async def _rewriting(world: World) -> None:
    await world.conn.execute(
        "INSERT INTO sync_state (key, value) VALUES ($1, to_jsonb(now()::text)) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        BOOTSTRAP_REWRITE_SINCE,
    )


async def _loaded_later(world: World) -> None:
    await world.conn.execute(
        "INSERT INTO sync_state (key, value) VALUES ($1, to_jsonb((now() + interval '1 hour')))"
        " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        BOOTSTRAP_LOADED_AT,
    )


async def _another_phase(world: World) -> None:
    await world.conn.execute(
        "UPDATE sync_state SET value = jsonb_set(value, '{phase}', '\"starting\"') WHERE key = $1",
        REBUILD_KEY,
    )


REFUSALS = {
    "stale_generation": (None, _stale, rebuild.GENERATION_CHANGED),
    "previous_serving": (_previous_serving, None, rebuild.BUSY),
    "another_phase": (_another_phase, None, rebuild.BUSY),
    "rewrite_running": (_rewriting, None, rebuild.BULK_LOAD),
    "loaded_after_snapshot": (_loaded_later, None, rebuild.BULK_LOAD),
    "versions": (None, _versions, rebuild.VERSION_CHANGED),
}


@pytest.mark.parametrize("case", list(REFUSALS))
async def test_the_swap_refuses_a_stale_generation_a_serving_previous_or_a_load(
    world: World, case: str
) -> None:
    prepare, change, code = REFUSALS[case]
    state = await ready(world)
    try:
        if prepare is not None:
            await prepare(world)
        if change is not None:
            state = change(state)
        before = await snapshot_tables(world.conn)
        with pytest.raises(RebuildError) as raised:
            await world.swap(state)
        assert raised.value.code == code
        assert await snapshot_tables(world.conn) == before
        assert await world.audits("qlever.swap") == []
    finally:
        await world.conn.execute(
            "DELETE FROM sync_state WHERE key = ANY($1::text[])",
            [BOOTSTRAP_REWRITE_SINCE, BOOTSTRAP_LOADED_AT],
        )


@pytest.mark.parametrize("relation", ["lower", "higher"])
async def test_the_watermark_after_the_swap_is_replayed_through(
    world: World, relation: str
) -> None:
    first, _ = await world.publish("Mark Mann")
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)
    records = [first]
    if relation == "higher":
        # Pending at the replay, not on blue: R is above blue's watermark.
        records.append((await world.publish("Mark Higher"))[0])
        state = await world.step(state)
    else:
        state = await world.step(state)
        # Done on blue after the pass: blue's watermark is above R.
        records.append((await world.publish("Mark Lower"))[0])
        await world.sync()
    blue_watermark = await value(world.conn, QLEVER_INDEX_WATERMARK)
    assert state.replayed_through is not None
    if relation == "higher":
        assert state.replayed_through > blue_watermark
    else:
        assert state.replayed_through < blue_watermark
    await world.swap(state)
    assert await value(world.conn, QLEVER_INDEX_WATERMARK) == state.replayed_through
    await world.sync()
    await world.assert_exact(await world.active_store(), records)
    highest = await world.conn.fetchval("SELECT max(id) FROM outbox_events")
    assert await value(world.conn, QLEVER_INDEX_WATERMARK) == highest
