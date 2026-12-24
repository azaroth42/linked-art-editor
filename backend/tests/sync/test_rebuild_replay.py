"""The replay into green (Step 2.18, contract §5 tests 6-16; §3.2 items 6-11)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pyoxigraph
import pytest

from lae.bootstrap.common import asyncpg_dsn
from lae.rdf.search_form import SEARCH_GRAPH, SEARCH_NS
from lae.sync import rebuild
from lae.sync.active import ACTIVE_KEY
from lae.sync.qlever_client import QLeverError
from lae.sync.rebuild import HorizonTimeoutError, RebuildPhase, settled_outbox_horizon
from lae.sync.search_graph import VERSION_UPDATE
from lae.sync.worker import PROBE_UPDATE, stored_generation
from tests.sync.conftest import (
    copy_store,
    insert_event,
    localized,
    search_of,
    snapshot_tables,
    triples_of,
)
from tests.sync.rebuild_support import QueryFault, World, is_current, outdated


async def ticks(count: int = 50) -> None:
    """Let the event loop run other tasks ``count`` times (no wall-clock sleep)."""
    for _ in range(count):
        await asyncio.sleep(0)


class OpenInsert:
    """An ``outbox_events`` insert held open on a connection of its own."""

    def __init__(self, connection: asyncpg.Connection, tx: Any, event_id: int) -> None:
        self.connection = connection
        self.tx = tx
        self.id = event_id

    async def commit(self) -> None:
        await self.tx.commit()

    async def rollback(self) -> None:
        await self.tx.rollback()


@pytest.fixture
async def open_insert(world: World, db_url: str) -> AsyncIterator[Any]:
    connections: list[asyncpg.Connection] = []

    async def start(record_id: Any) -> OpenInsert:
        connection = await asyncpg.connect(asyncpg_dsn(db_url))
        connections.append(connection)
        tx = connection.transaction()
        await tx.start()
        event_id = await insert_event(connection, record_id, "publish", 1, 1)
        return OpenInsert(connection, tx, event_id)

    yield start
    for connection in connections:
        await connection.close()


@pytest.mark.parametrize("ending", ["commit", "rollback"])
async def test_the_horizon_stops_below_an_open_insert(
    world: World, open_insert: Any, ending: str
) -> None:
    record, _ = await world.publish("Open Olsen")
    held = await open_insert(record)
    later, _ = await world.publish("Later Lamb")  # a higher id commits meanwhile
    highest = await world.conn.fetchval("SELECT max(id) FROM outbox_events")
    assert highest > held.id
    with pytest.raises(HorizonTimeoutError):
        await settled_outbox_horizon(world.conn, timeout_s=0.05)
    waiting = asyncio.ensure_future(settled_outbox_horizon(world.conn, timeout_s=30))
    await ticks()
    assert not waiting.done()
    await (held.commit() if ending == "commit" else held.rollback())
    horizon = await waiting
    assert horizon >= highest > held.id
    # Without a writer it answers at once, and the answer covers every committed id.
    assert await settled_outbox_horizon(world.conn, timeout_s=0.05) >= highest


async def test_the_horizon_does_not_block_publishing(world: World, open_insert: Any) -> None:
    record, _ = await world.publish("Waiting Wren")
    held = await open_insert(record)
    waiting = asyncio.ensure_future(settled_outbox_horizon(world.conn, timeout_s=30))
    await ticks()
    assert not waiting.done()
    other, _ = await asyncio.wait_for(world.publish("Unblocked Ure"), timeout=30)
    assert not waiting.done()
    await held.rollback()
    assert await waiting >= held.id  # the sequence value read when it started
    # Read only now: the waiting horizon polls on world.conn, which serves one query at a time.
    committed = await world.conn.fetchval(
        "SELECT max(id) FROM outbox_events WHERE record_id = $1", other
    )
    assert committed > held.id


async def test_replay_applies_pending_and_done_and_skips_failed_in_id_order(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rebuild, "BATCH_SIZE", 1)  # one update per event shows their order
    base, _ = await world.publish("Base Bates")
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)
    first, first_uri = await world.publish("Done Dale")
    await world.sync()  # done on blue
    failing, failing_uri = await world.publish("Failed Fay")
    failed_event = await world.conn.fetchval(
        "SELECT max(id) FROM outbox_events WHERE record_id = $1", failing
    )
    await world.conn.execute(
        "UPDATE outbox_events SET status = 'failed', attempts = 5, last_error = 'x' WHERE id = $1",
        failed_event,
    )
    pending, pending_uri = await world.publish("Pending Pye")
    assert await world.edit(failing, "Fixed Fay") == 2  # pending; above the failed event
    green = world.green(state)
    state = await world.step(state)
    sent = "\n".join(green.sent)
    assert "Failed Fay" not in sent  # the failed event's insert is never replayed
    positions = [sent.index(f"<{first_uri}>"), sent.index(f"<{pending_uri}>")]
    positions.append(sent.index("Fixed Fay"))
    assert positions == sorted(positions)
    assert len([update for update in green.sent if update != VERSION_UPDATE]) == 3
    # The event after the failed one is a replace of every subject the record had.
    fixed = next(update for update in green.sent if "Fixed Fay" in update)
    assert "DELETE" in fixed and f"<{failing_uri}>" in fixed
    assert state.replayed_through == await world.conn.fetchval("SELECT max(id) FROM outbox_events")
    await world.assert_exact(world.green_store(state), [base, first, failing, pending])


async def test_an_event_pending_at_replay_and_done_on_blue_before_the_swap_is_in_green(
    world: World,
) -> None:
    await world.publish("Early Earl")
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)
    late, _ = await world.publish("Late Lark")  # pending when the replay reads it
    state = await world.step(state)
    await world.sync()  # done on blue before the swap
    assert (
        await world.conn.fetchval(
            "SELECT status::text FROM outbox_events WHERE record_id = $1", late
        )
        == "done"
    )
    await world.swap(state)
    await world.sync()
    await world.assert_exact(await world.active_store(), [late])


async def test_replayed_through_moves_only_after_acknowledgement(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rebuild, "BATCH_SIZE", 2)
    await world.publish("Settled Sims")
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)
    records = [(await world.publish(f"Replay Number{n}"))[0] for n in range(5)]
    ids = [
        row[0]
        for row in await world.conn.fetch(
            "SELECT id FROM outbox_events WHERE id > $1 ORDER BY id", state.watermark
        )
    ]
    assert len(ids) == 5
    calls = 0

    def fail_second(sparql: str) -> None:
        nonlocal calls
        if sparql == PROBE_UPDATE:
            return
        calls += 1
        if calls == 2:
            raise QLeverError("QLever failed", body="ConnectError()")

    assert state.port is not None
    world.control.update_faults[state.port] = fail_second
    with pytest.raises(QLeverError):
        await world.step(state)
    stored = await world.state()
    assert stored.replayed_through == ids[1]  # the first batch of two, acknowledged
    del world.control.update_faults[state.port]
    state = await world.step(stored)
    await world.swap(state)
    await world.sync()
    await world.assert_exact(await world.active_store(), records)


async def test_a_resumed_replay_from_w_is_also_exact(world: World) -> None:
    edited, _ = await world.publish("Resumed Rand")
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)
    for n, name in enumerate(("Resumed Rand Two", "Resumed Rand Three", "Resumed Rand Four")):
        assert await world.edit(edited, name) == n + 2
    added, _ = await world.publish("Added Abel")
    state = await world.step(state)
    green = world.green_store(state)
    await world.assert_exact(green, [edited, added])
    # replayed_through back to W with green ahead of it: the pass replays every event again.
    state = await rebuild._commit_phase(world.conn, state, replayed_through=state.watermark)
    state = await world.step(state)
    await world.assert_exact(green, [edited, added])
    await world.swap(state)
    await world.sync()
    await world.assert_exact(await world.active_store(), [edited, added])


def _reject(uri: str) -> Any:
    def fault(sparql: str) -> None:
        if f"<{uri}>" in sparql:
            raise QLeverError("QLever refused", status=400, body="Invalid SPARQL")

    return fault


@pytest.mark.parametrize("status", ["pending", "done"])
async def test_a_rejected_event_stops_the_replay_below_it_and_the_worker_takes_it_on_green(
    world: World, status: str
) -> None:
    await world.publish("Before Boyd")
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)
    good, _ = await world.publish("Good Gale")
    bad, bad_uri = await world.publish("Bad Bell")
    after, _ = await world.publish("After Abbot")
    if status == "done":
        await world.sync()
    bad_event = await world.conn.fetchval("SELECT id FROM outbox_events WHERE record_id = $1", bad)
    assert state.port is not None
    world.control.update_faults[state.port] = _reject(bad_uri)
    events_before, _ = await snapshot_tables(world.conn)
    green = world.green(state)
    state = await world.step(state)
    alone = [update for update in green.sent if f"<{bad_uri}>" in update or update == PROBE_UPDATE]
    assert alone[-3:-2] and alone[-2] == PROBE_UPDATE
    assert alone[-1] == alone[-3] and f"<{bad_uri}>" in alone[-1]
    assert state.blocked_at == bad_event and state.replayed_through == bad_event - 1
    assert state.blocked_since is not None
    # Not yet: the replay waits BLOCKED_SWAP_AFTER_S for the event to become takeable.
    world.clock.advance(rebuild.BLOCKED_SWAP_AFTER_S + 1)
    state = await world.run()
    assert state.phase == RebuildPhase.SWAPPED
    assert await world.conn.fetchval(
        "SELECT value::text FROM sync_state WHERE key = 'qlever_index_watermark'"
    ) == str(bad_event - 1)
    events_after, _ = await snapshot_tables(world.conn)
    assert events_after == events_before  # the rebuild changed no outbox_events row
    await world.sync()
    row = await world.conn.fetchrow(
        "SELECT status::text AS status, attempts, last_error FROM outbox_events WHERE id = $1",
        bad_event,
    )
    assert row is not None
    if status == "done":
        assert row["status"] == "failed" and '"catch_up": true' in row["last_error"]
    else:
        assert row["attempts"] >= 1 and "LAE-SYNC-004" in row["last_error"]
        assert '"catch_up"' not in row["last_error"]
    await world.assert_exact(await world.active_store(), [good, after])


async def test_an_untranslatable_event_stops_the_replay_without_a_probe(world: World) -> None:
    await world.publish("Fine Ford")
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)
    record, _ = await world.publish("Broken Bay")
    broken = await insert_event(world.conn, record, "publish", 1, 99)  # no revision 99
    green = world.green(state)
    state = await world.step(state)
    assert state.blocked_at == broken and state.replayed_through == broken - 1
    assert PROBE_UPDATE not in green.sent
    # The pass stops there each time; nothing is sent for it.
    sent = len(green.sent)
    state = await world.step(state)
    assert state.blocked_at == broken and len(green.sent) == sent


@pytest.mark.parametrize("status", [404, 405, 400])
async def test_a_green_that_refuses_the_probe_is_never_swapped_in(
    world: World, status: int
) -> None:
    first, _ = await world.publish("Refused Reed")
    await world.sync()
    state = await world.to_phase(RebuildPhase.STARTING)
    later, _ = await world.publish("Refused Later")

    def refuse(sparql: str) -> None:
        raise QLeverError("QLever refused", status=status, body="updates are not allowed")

    assert state.port is not None
    world.control.update_faults[state.port] = refuse
    blue_before = triples_of(copy_store(world.blue))
    state = await world.run()
    assert state.phase == RebuildPhase.FAILED
    assert state.error is not None and state.error["code"] == rebuild.PROBE_REFUSED
    assert state.error["params"]["status"] == status
    # The replay stopped at the refused probe: green's checks never ran.
    green = world.green(state)
    assert green.sent[-1] == PROBE_UPDATE
    assert rebuild.ASK_QUERY not in green.queries
    assert await world.conn.fetchval("SELECT 1 FROM sync_state WHERE key = $1", ACTIVE_KEY) is None
    assert await stored_generation(world.conn) == 0
    assert triples_of(world.blue) == blue_before
    assert world.control.stops() == [("stop", state.name, state.port)]
    await world.sync()
    await world.assert_exact(world.blue, [first, later])


@pytest.mark.parametrize("outage", ["connect", "503"])
async def test_an_unavailable_green_backs_off_then_fails(
    world: World, monkeypatch: pytest.MonkeyPatch, outage: str
) -> None:
    first, _ = await world.publish("Outage Orr")
    await world.sync()
    state = await world.to_phase(RebuildPhase.STARTING)
    later, _ = await world.publish("Outage Later")

    def down(sparql: str) -> None:
        if outage == "connect":
            raise QLeverError("QLever failed", body="ConnectError()")
        raise QLeverError("QLever refused", status=503, body="busy")

    assert state.port is not None
    world.control.update_faults[state.port] = down
    pauses: list[float] = []

    async def advancing(seconds: float) -> None:
        pauses.append(seconds)
        world.clock.advance(seconds)

    monkeypatch.setattr(rebuild, "pause", advancing)
    blue_before = triples_of(copy_store(world.blue))
    state = await world.run()
    assert state.phase == RebuildPhase.FAILED
    assert state.error is not None and state.error["code"] == rebuild.GREEN_UNAVAILABLE
    assert pauses[:7] == [1, 2, 4, 8, 16, 30, 30]
    assert sum(pauses) >= rebuild.REPLAY_BUDGET_S
    assert sum(pauses[:-1]) <= rebuild.REPLAY_BUDGET_S
    assert await stored_generation(world.conn) == 0
    assert triples_of(world.blue) == blue_before
    await world.sync()
    await world.assert_exact(world.blue, [first, later])


async def test_green_checks_refuse_a_textless_index(world: World) -> None:
    await world.publish("Checked Cole")
    await world.sync()
    state = await world.to_phase(RebuildPhase.STARTING)
    assert state.export is not None and state.export["records"] > 0
    assert state.port is not None
    world.control.query_faults[state.port] = refusing("ql:contains-word")
    await assert_not_ready(world, "text")


def refusing(part: str) -> QueryFault:
    def fault(sparql: str) -> QLeverError | None:
        return QLeverError("refused", status=400, body="no") if part in sparql else None

    return fault


async def assert_not_ready(world: World, check: str) -> str:
    """The rebuild fails at ``check`` and nothing was swapped; returns the detail."""
    state = await world.run()
    assert state.phase == RebuildPhase.FAILED
    assert state.error is not None and state.error["code"] == rebuild.GREEN_NOT_READY
    assert state.error["params"]["check"] == check
    assert await stored_generation(world.conn) == 0
    return str(state.error["params"]["detail"])


# -- the search triples of the new index (contract 2.20d §3.3, test 14) ---------------------------

SEARCH_NAME = pyoxigraph.NamedNode(SEARCH_GRAPH)
VERSION = pyoxigraph.NamedNode(f"{SEARCH_NS}version")
RECORD = pyoxigraph.NamedNode(f"{SEARCH_NS}record")


def drop(store: pyoxigraph.Store, predicate: pyoxigraph.NamedNode) -> pyoxigraph.Quad:
    quad = next(store.quads_for_pattern(None, predicate, None, SEARCH_NAME))
    store.remove(quad)
    return quad


@pytest.mark.parametrize("damage", ["version missing", "version different", "refused range"])
async def test_check_green_search(world: World, damage: str) -> None:
    await world.publish("Checked Cole")
    await world.sync()
    state = await world.to_phase(RebuildPhase.STARTING)
    assert state.dir is not None and state.port is not None
    store = world.control.built[state.dir]
    if damage == "refused range":
        world.control.query_faults[state.port] = refusing(f"<{SEARCH_NS}word>")
    else:
        quad = drop(store, VERSION)
        if damage == "version different":
            store.add(
                pyoxigraph.Quad(quad.subject, VERSION, pyoxigraph.Literal("0.9"), SEARCH_NAME)
            )
    detail = await assert_not_ready(world, "search")
    assert ("search version" in detail) == (damage != "refused range")


@pytest.mark.parametrize("damage", ["one missing", "one too many", "empty"])
async def test_an_index_with_another_number_of_search_records_is_refused(
    world: World, damage: str
) -> None:
    """Counted before the replay, which adds and removes records."""
    await world.publish("Counted Cole")
    await world.sync()
    state = await world.to_phase(RebuildPhase.STARTING)
    assert state.export is not None and state.dir is not None
    assert state.export["search_records"] == state.export["records"] > 0
    if damage == "empty":
        world.control.built[state.dir] = pyoxigraph.Store()
    else:
        quad = drop(world.control.built[state.dir], RECORD)
        if damage == "one too many":
            for name in ("urn:one", "urn:two"):
                world.control.built[state.dir].add(
                    pyoxigraph.Quad(pyoxigraph.NamedNode(name), RECORD, quad.object, SEARCH_NAME)
                )
    assert "records have search triples" in await assert_not_ready(world, "search")


async def test_records_published_and_deleted_during_a_rebuild_do_not_stop_it(world: World) -> None:
    """The replay changes the number of records before ``check_green``: it must not count again."""
    first, _ = await world.publish("First Finch")
    await world.sync()
    await world.to_phase(RebuildPhase.BUILDING)
    late = [(await world.publish(f"Late Lark {k}"))[0] for k in range(3)]
    state = await world.run()
    assert state.phase == RebuildPhase.SWAPPED
    await world.sync()
    await world.assert_exact(await world.active_store(), [first, *late])


async def test_the_triple_count_of_green(world: World) -> None:
    await world.publish("Counted Crane")
    await world.sync()
    state = await world.to_phase(RebuildPhase.STARTING)
    state = await world.step(state)
    assert state.port is not None
    empty = pyoxigraph.Store()
    empty.update(localized(VERSION_UPDATE))
    world.control.stores[state.port] = empty
    green = world.green(state)
    with pytest.raises(rebuild.RebuildError) as raised:
        await rebuild.check_green(green, state)
    assert raised.value.code == rebuild.GREEN_NOT_READY
    assert raised.value.params["check"] == "count"


async def test_replay_uses_the_version_of_its_target(world: World) -> None:
    """Test 12: the live index was built by older code and gets no search triple, the new one has
    all of them, replayed events included; also when the swap comes back (contract §3.1)."""
    outdated(world.blue)
    kept, _ = await world.publish("Kept Knot")
    edited, _ = await world.publish("Edited Eagle")
    await world.sync()
    assert search_of(world.blue) == set() and triples_of(world.blue)
    state = await world.to_phase(RebuildPhase.REPLAYING)
    assert await world.edit(edited, "Edited Egret") == 2
    late, _ = await world.publish("Late Lapwing")
    await world.sync()  # done on blue, without search triples
    assert search_of(world.blue) == set()
    state = await world.run()
    assert state.phase == RebuildPhase.SWAPPED
    await world.sync()
    green = await world.active_store()
    assert is_current(green) and search_of(green)
    await world.assert_exact(green, [kept, edited, late])
    await world.assert_exact(world.blue, [kept, edited, late])
