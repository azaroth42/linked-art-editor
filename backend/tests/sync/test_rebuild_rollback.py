"""Rollback (Step 2.18, contract §5 tests 36-39; §2.5, §3.8 items 31-34)."""

from __future__ import annotations

import json
from typing import Any

import asyncpg
import pytest

from lae.bootstrap.common import (
    BOOTSTRAP_CONTEXT_VERSION,
    BOOTSTRAP_EXPANDER_VERSION,
    QLEVER_INDEX_WATERMARK,
    QLEVER_INDEX_WATERMARK_TIME,
)
from lae.rdf.search_form import SEARCH_VERSION
from lae.sync import qlever_cli, rebuild
from lae.sync.active import ACTIVE_KEY, PREVIOUS_KEY, parse_active, parse_previous
from lae.sync.rebuild import RebuildError, RebuildPhase, RebuildState
from tests.sync.conftest import insert_event, set_watermark, snapshot_tables
from tests.sync.rebuild_support import BLUE_PORT, World, outdated
from tests.sync.test_rebuild_no_loss import Held, across, connection


async def value(conn: asyncpg.Connection, key: str) -> Any:
    raw = await conn.fetchval("SELECT value::text FROM sync_state WHERE key = $1", key)
    return None if raw is None else json.loads(raw)


async def roll_back(world: World) -> Any:
    return await rebuild.rollback(
        world.conn, world.settings, world.control, actor=None, make_client=world.make
    )


async def replaying(world: World) -> RebuildState:
    state = await world.to_phase(RebuildPhase.REPLAYING)
    return await world.step(state)


async def test_rollback_restores_blue_without_losing_publishes_made_on_green(
    world: World, db_url: str
) -> None:
    records = [(await world.publish("Blue Before"))[0]]
    await world.sync()
    state = await replaying(world)
    horizon = await rebuild.settled_outbox_horizon(world.conn)
    async with connection(db_url) as probe:
        # An event that commits after the swap with an id below blue's watermark at the swap.
        held = Held(world, db_url)
        await held.start(records[0], "Blue Before Two", probe)
        held_id = await world.conn.fetchval(
            "SELECT last_value FROM pg_sequences WHERE sequencename LIKE 'outbox_events_id%'"
        )
        records.append((await world.publish("Done Above"))[0])
        await world.sync()
        blue_watermark = await value(world.conn, QLEVER_INDEX_WATERMARK)
        assert blue_watermark > held_id
        await across(
            held, rebuild.swap(world.conn, world.settings, state, rollback_horizon=horizon)
        )
    previous = parse_previous(await value(world.conn, PREVIOUS_KEY))
    assert previous.rollback_watermark is not None and previous.rollback_watermark < held_id
    # Publishes on green.
    await world.sync()
    records.append((await world.publish("Green Only"))[0])
    await world.edit(records[1], "Done Above Edited On Green")
    await world.sync()
    await world.assert_exact(await world.active_store(), records)
    restored = await roll_back(world)
    assert restored.generation == 2 and restored.port == BLUE_PORT
    assert await value(world.conn, QLEVER_INDEX_WATERMARK) == previous.rollback_watermark
    await world.sync()
    await world.assert_exact(world.blue, records)
    assert (await world.state()).phase == RebuildPhase.ROLLED_BACK
    assert state.dir is not None
    assert state.dir in world.control.built  # its directory stays (item 34)


async def _blue_lowest(world: World) -> int:
    # An id drawn and rolled back: the horizon (the sequence) is above blue's watermark.
    tx = world.conn.transaction()
    await tx.start()
    record = await world.conn.fetchval("SELECT id FROM records LIMIT 1")
    await insert_event(world.conn, record, "publish", None, 1)
    await tx.rollback()
    expected: int = await value(world.conn, QLEVER_INDEX_WATERMARK)
    return expected


async def _horizon_lowest(world: World) -> int:
    await world.publish("After Horizon")
    await world.sync()
    return world.horizon_for_swap


async def _pending_lowest(world: World) -> int:
    record, _ = await world.publish("Pending Low")
    pending: int = await world.conn.fetchval(
        "SELECT id FROM outbox_events WHERE record_id = $1", record
    )
    await set_watermark(world.conn, pending + 3)  # blue's watermark above a pending event
    return pending - 1


TERMS = {"blue_watermark": _blue_lowest, "horizon": _horizon_lowest, "pending": _pending_lowest}


@pytest.mark.parametrize("term", list(TERMS))
async def test_the_rollback_watermark_is_below_pending_and_unsettled_events(
    world: World, term: str
) -> None:
    await world.publish("Rollback Mark")
    await world.sync()
    state = await replaying(world)
    world.horizon_for_swap = await rebuild.settled_outbox_horizon(world.conn)
    expected = await TERMS[term](world)
    blue = await value(world.conn, QLEVER_INDEX_WATERMARK)
    horizon = (
        world.horizon_for_swap
        if term == "horizon"
        else await rebuild.settled_outbox_horizon(world.conn)
    )
    pending = await world.conn.fetchval(
        "SELECT min(id) FROM outbox_events WHERE status = 'pending'"
    )
    terms = [blue, horizon] + ([pending - 1] if pending is not None else [])
    assert sorted(terms).count(expected) == 1 and min(terms) == expected  # the only minimum
    await rebuild.swap(world.conn, world.settings, state, rollback_horizon=horizon)
    previous = parse_previous(await value(world.conn, PREVIOUS_KEY))
    assert previous.rollback_watermark == expected


async def _no_previous(world: World) -> None:
    await world.conn.execute("DELETE FROM sync_state WHERE key = $1", PREVIOUS_KEY)


async def _stopped(world: World) -> None:
    await world.retire_previous()


async def _not_serving(world: World) -> None:
    del world.control.stores[BLUE_PORT]  # blue does not answer


async def _sidecars_changed(world: World) -> None:
    world.sidecar_rows = await world.conn.fetch("SELECT * FROM sidecar_datasets WHERE id = 'tgn'")
    await world.conn.execute(
        "INSERT INTO sidecar_datasets (id, version, status) VALUES ('tgn', 'changed', 'active') "
        "ON CONFLICT (id) DO UPDATE SET version = 'changed'"
    )


async def _no_watermark(world: World) -> None:
    await roll_back(world)  # the rolled-back-from index has no roll-forward


CASES = {
    "no_previous": _no_previous,
    "stopped": _stopped,
    "not_serving": _not_serving,
    "sidecars_changed": _sidecars_changed,
    "no_watermark": _no_watermark,
}


@pytest.mark.parametrize("case", list(CASES))
async def test_rollback_is_refused_when_it_cannot_be_exact(world: World, case: str) -> None:
    await world.publish("Refused Roll")
    await world.sync()
    assert (await world.rebuild()).phase == RebuildPhase.SWAPPED
    world.sidecar_rows = None
    try:
        await CASES[case](world)
        before = await snapshot_tables(world.conn)
        audits = len(await world.audits("qlever.rollback"))
        with pytest.raises(RebuildError) as raised:
            await roll_back(world)
        assert raised.value.code == rebuild.NO_ROLLBACK
        assert raised.value.params["reason"] == case
        assert rebuild.HTTP_STATUS[raised.value.code] == 409
        assert await snapshot_tables(world.conn) == before
        assert len(await world.audits("qlever.rollback")) == audits
    finally:
        if case == "sidecars_changed":
            await world.conn.execute("DELETE FROM sidecar_datasets WHERE id = 'tgn'")
            for row in world.sidecar_rows or []:
                await world.conn.execute(
                    "INSERT INTO sidecar_datasets (id, version, graph_iri, entity_count, "
                    "loaded_at, status, manifest) VALUES ($1, $2, $3, $4, $5, $6, $7)",
                    *row.values(),
                )


async def test_rollback_uses_blues_built_through_and_times(world: World) -> None:
    edited, uri = await world.publish("Times Thorpe")
    await world.sync()
    before = {
        key: await value(world.conn, key)
        for key in (
            QLEVER_INDEX_WATERMARK_TIME,
            BOOTSTRAP_CONTEXT_VERSION,
            BOOTSTRAP_EXPANDER_VERSION,
        )
    }
    blue_index = await world.active()
    assert (await world.rebuild()).phase == RebuildPhase.SWAPPED
    green = parse_active(await value(world.conn, ACTIVE_KEY))
    assert green.built_through is not None
    assert await value(world.conn, QLEVER_INDEX_WATERMARK_TIME) == green.snapshot_at
    await world.sync()
    restored = await roll_back(world)
    assert restored.built_through is None and restored.url == blue_index.url
    assert restored.generation == 2 and not restored.managed
    for key, stored in before.items():
        assert await value(world.conn, key) == stored, key
    replaced = parse_previous(await value(world.conn, PREVIOUS_KEY))
    assert replaced.generation == 1 and replaced.rollback_watermark is None
    assert replaced.stopped_at is None and replaced.stop_after
    target = await world.target()
    assert target.built_through is None
    # Translation is blue's again: an edit is a diff, not a first-touch replace.
    blue = world.client(BLUE_PORT)
    sent = len(blue.sent)
    await world.edit(edited, "Times Thorpe II")
    await world.sync()
    mine = [update for update in blue.sent[sent:] if f"<{uri}>" in update]
    assert mine and all("} WHERE {" not in update for update in mine)
    await world.assert_exact(world.blue, [edited])


async def test_the_command_says_what_a_rollback_does_to_search(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Contract 2.20d §5: a previous index of older code is still rolled back to, and
    ``lae qlever rollback`` says before it acts that search will not answer."""
    monkeypatch.setattr(qlever_cli, "client_for", lambda index, _: world.make(index))
    monkeypatch.setattr(qlever_cli, "_control", lambda _: world.control)
    monkeypatch.setattr(rebuild, "client_for", lambda index, _: world.make(index))
    assert await qlever_cli.search_warning(world.conn, world.settings) is None  # no previous
    outdated(world.store(BLUE_PORT))
    await world.publish("Older Oliver")
    await world.sync()
    await world.rebuild()
    assert await qlever_cli._rollback(world.settings) == 0
    warned = capsys.readouterr().err
    assert "search version (none)" in warned and SEARCH_VERSION in warned
    assert "LAE-SEARCH-007" in warned
    assert (await world.active()).port == BLUE_PORT
    # Back again: the index rolled back from is current, so there is nothing to say.
    assert await qlever_cli.search_warning(world.conn, world.settings) is None
