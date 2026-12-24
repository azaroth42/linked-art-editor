"""The worker across a swap (Step 2.18, contract §5 tests 28-33; §3.5 items 22-24)."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import asyncpg
import pytest

from lae.bootstrap.common import QLEVER_INDEX_WATERMARK, asyncpg_dsn
from lae.sync import metrics as sync_metrics
from lae.sync import rebuild, worker
from lae.sync.active import ACTIVE_KEY, legacy_index
from lae.sync.qlever_client import QLeverError
from lae.sync.rebuild import RebuildPhase, RebuildState
from lae.sync.worker import PROBE_UPDATE, TargetChanged, catch_up, process_batch
from tests.sync.conftest import operations, snapshot_tables
from tests.sync.rebuild_support import BLUE_PORT, GREEN_PORTS, World
from tests.sync.test_rebuild_build import until_waiting


async def until(condition: Callable[[], Awaitable[bool]], what: str) -> None:
    """Until ``condition()`` holds (checked between event-loop turns; 30 s at most)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 30
    while not await condition():
        if loop.time() > deadline:
            raise AssertionError(f"never: {what}")
        await asyncio.sleep(0.01)


@contextlib.asynccontextmanager
async def worker_conn(db_url: str) -> AsyncIterator[asyncpg.Connection]:
    connection = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        yield connection
    finally:
        await connection.close()


@dataclasses.dataclass
class Running:
    follow: Any
    stop: asyncio.Event
    task: asyncio.Task[None]


@contextlib.asynccontextmanager
async def running_worker(world: World, db_url: str) -> AsyncIterator[Running]:
    """The worker's own loop (``_serve`` without the lock and the metrics port)."""
    async with worker_conn(db_url) as connection:
        follow = worker._Follow(connection, world.settings, world.make)
        stop = asyncio.Event()
        metrics = sync_metrics.Metrics()
        follow.metrics = metrics

        async def serve() -> None:
            await follow.resolve()
            await worker._catch_up_until_done(connection, follow, stop, metrics)
            await worker._loop(connection, follow, stop, metrics)

        task = asyncio.ensure_future(serve())
        try:
            yield Running(follow, stop, task)
        finally:
            stop.set()
            await asyncio.wait_for(task, timeout=30)


async def ready(world: World) -> RebuildState:
    """Blue synced; a rebuild in ``replaying`` after one pass (``R`` = blue's watermark)."""
    await world.publish("Worker Wyatt")
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)
    return await world.step(state)


async def status_of(conn: asyncpg.Connection, record_id: Any) -> list[str]:
    rows = await conn.fetch(
        "SELECT status::text FROM outbox_events WHERE record_id = $1 ORDER BY id", record_id
    )
    return [row[0] for row in rows]


async def test_a_batch_sent_to_blue_during_the_swap_is_not_recorded(
    world: World, db_url: str
) -> None:
    state = await ready(world)
    blue_mark = await world.conn.fetchval(
        "SELECT value::text FROM sync_state WHERE key = $1", QLEVER_INDEX_WATERMARK
    )
    assert json.loads(blue_mark) == state.replayed_through  # the swap writes the same value
    record, uri = await world.publish("In Flight")
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        entered.set()
        await release.wait()

    world.control.update_faults[BLUE_PORT] = lambda sparql: hold()
    async with worker_conn(db_url) as connection:
        target = await world.target()
        assert target.generation == 0
        sending = asyncio.ensure_future(process_batch(connection, target))
        await entered.wait()
        await world.swap(state)  # commits while blue's update is in flight
        release.set()
        result = await sending
    del world.control.update_faults[BLUE_PORT]
    assert result.outcome == "target_changed" and result.done == ()
    assert await status_of(world.conn, record) == ["pending"]
    assert any(f"<{uri}>" in update for update in world.client(BLUE_PORT).acknowledged)
    assert await world.conn.fetchval(
        "SELECT value::text FROM sync_state WHERE key = $1", QLEVER_INDEX_WATERMARK
    ) == str(state.replayed_through)
    await world.sync()
    assert await status_of(world.conn, record) == ["done"]
    await world.assert_exact(await world.active_store(), [record])


async def _swap_generation(world: World) -> None:
    """What a swap does to the generation (a new ``qlever_active`` row, generation 1)."""
    url = f"http://localhost:{GREEN_PORTS[0]}"
    index = dataclasses.replace(
        legacy_index(world.settings),
        generation=(await world.active()).generation + 1,
        url=url,
        update_url=url,
        port=GREEN_PORTS[0],
    )
    await world.conn.execute(
        "INSERT INTO sync_state (key, value) VALUES ($1, $2::jsonb) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        ACTIVE_KEY,
        json.dumps(index.as_json()),
    )


def _swapping(world: World, *, reject: bool) -> Callable[[str], Awaitable[None]]:
    async def fault(sparql: str) -> None:
        if sparql == PROBE_UPDATE:
            return
        if (await world.active()).generation == 0:
            await _swap_generation(world)
        if reject:
            raise QLeverError("QLever refused", status=400, body="Invalid SPARQL")

    return fault


RECORDERS = ["_record_done", "_count_attempt", "_CatchUp.acknowledged", "_dead_letter_done"]


@pytest.mark.parametrize("recorder", RECORDERS)
async def test_every_recording_transaction_checks_the_generation(
    world: World, db_url: str, recorder: str
) -> None:
    first, _ = await world.publish("Recorded Rowe")
    await world.sync()
    live = recorder in ("_record_done", "_count_attempt")
    record, _ = await world.publish("Recorded Later")
    if not live:
        await world.sync()  # done on blue; then the watermark is lowered: catch-up replays it
        lowered = await world.conn.fetchval(
            "SELECT max(id) FROM outbox_events WHERE record_id = $1", first
        )
        await world.conn.execute(
            "UPDATE sync_state SET value = $2::jsonb WHERE key = $1",
            QLEVER_INDEX_WATERMARK,
            json.dumps(lowered),
        )
    reject = recorder in ("_count_attempt", "_dead_letter_done")
    world.control.update_faults[BLUE_PORT] = _swapping(world, reject=reject)
    before = await snapshot_tables(world.conn)
    async with worker_conn(db_url) as connection:
        target = await world.target()
        assert target.generation == 0
        if live:
            result = await process_batch(connection, target)
            assert result.outcome == "target_changed"
        else:
            with pytest.raises(TargetChanged):
                await catch_up(connection, target)
    assert (await world.active()).generation == 1  # the fault's swap committed
    events_after, state_after = await snapshot_tables(world.conn)
    assert events_after == before[0]  # no event row changed: not done, no attempt, no dead letter
    unchanged = [row for row in before[1] if row[0] != ACTIVE_KEY]
    assert [row for row in state_after if row[0] != ACTIVE_KEY] == unchanged


async def test_every_recording_transaction_checks_the_generation_during_a_swap(
    world: World, db_url: str
) -> None:
    """``_count_attempt`` (test 29): its new watermark lock makes it wait for a swap that is
    under way, so it sees the new generation once the swap commits and counts nothing."""
    state = await ready(world)
    record, _ = await world.publish("Rejected Ryder")
    swapping: list[asyncio.Future[Any]] = []
    releasing: list[asyncio.Future[None]] = []
    async with worker_conn(db_url) as holder, worker_conn(db_url) as probe:
        holder_tx = holder.transaction()
        await holder_tx.start()
        # The request endpoint's lock: the swap takes the watermark row, then waits here.
        await holder.execute("SELECT 1 FROM sync_state WHERE key = 'qlever_rebuild' FOR UPDATE")

        async def release_when_recorder_waits() -> None:
            with contextlib.suppress(AssertionError):
                await until_waiting(probe, 2)  # the swap and the recording transaction
            await holder_tx.rollback()

        async def fault(sparql: str) -> None:
            if sparql == PROBE_UPDATE:
                return
            if not swapping:
                swapping.append(asyncio.ensure_future(world.swap(state)))
                await until_waiting(probe, 1)
                releasing.append(asyncio.ensure_future(release_when_recorder_waits()))
            raise QLeverError("QLever refused", status=400, body="Invalid SPARQL")

        world.control.update_faults[BLUE_PORT] = fault
        async with worker_conn(db_url) as connection:
            target = await world.target()
            result = await process_batch(connection, target)
        await releasing[0]
        await swapping[0]
    del world.control.update_faults[BLUE_PORT]
    assert result.outcome == "target_changed"
    row = await world.conn.fetchrow(
        "SELECT status::text AS status, attempts, last_error FROM outbox_events "
        "WHERE record_id = $1",
        record,
    )
    assert row is not None
    assert (row["status"], row["attempts"], row["last_error"]) == ("pending", 0, None)
    assert (await world.active()).generation == 1


async def test_a_rollback_to_the_same_url_is_still_a_new_target(world: World) -> None:
    first, _ = await world.publish("Same Url")
    await world.sync()
    blue_target = await world.target()
    assert (await world.rebuild()).phase == RebuildPhase.SWAPPED
    await world.sync()
    green_target = await world.target(blue_target)
    assert green_target.generation == 1
    restored = await rebuild.rollback(
        world.conn, world.settings, world.control, actor=None, make_client=world.make
    )
    assert restored.generation == 2 and restored.url == blue_target.index.url
    record, _ = await world.publish("After Rollback")
    blue = world.client(BLUE_PORT)
    sent = len(blue.sent)
    for target in (blue_target, green_target):  # generation 0 (same URL) and 1: both refused
        result = await process_batch(world.conn, target)
        assert result.outcome == "target_changed"
        with pytest.raises(TargetChanged):
            await catch_up(world.conn, target)
    assert len(blue.sent) == sent
    assert await status_of(world.conn, record) == ["pending"]
    again = await world.target(blue_target)
    assert again is not blue_target and again.generation == 2
    await world.sync()
    await world.assert_exact(world.blue, [first, record])


async def test_a_batch_in_flight_across_a_swap_and_a_rollback_to_its_url_is_not_recorded(
    world: World, db_url: str
) -> None:
    """Items 19 and 23 together (review of #279): blue's update is in flight while a swap and
    then a rollback commit, so the active index has blue's URL again and the watermark is the
    value the worker read, but another generation. The recording transaction compares
    generations: nothing is recorded, and the batch is sent again to generation 2. (A check
    that compared URLs inside the recording transaction passed tests 28-30.)"""
    state = await ready(world)
    record, _ = await world.publish("In Flight Twice")
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        entered.set()
        await release.wait()

    world.control.update_faults[BLUE_PORT] = lambda sparql: hold()
    async with worker_conn(db_url) as connection:
        target = await world.target()
        assert target.generation == 0
        watermark = await connection.fetchval(
            "SELECT value::text FROM sync_state WHERE key = $1", QLEVER_INDEX_WATERMARK
        )
        sending = asyncio.ensure_future(process_batch(connection, target))
        await entered.wait()
        await world.swap(state)
        restored = await rebuild.rollback(
            world.conn, world.settings, world.control, actor=None, make_client=world.make
        )
        assert restored.generation == 2 and restored.url == target.index.url
        # The case a comparison of URLs and watermarks cannot tell from "nothing happened".
        assert watermark == await world.conn.fetchval(
            "SELECT value::text FROM sync_state WHERE key = $1", QLEVER_INDEX_WATERMARK
        )
        release.set()
        result = await sending
    del world.control.update_faults[BLUE_PORT]
    assert result.outcome == "target_changed" and result.done == ()
    assert await status_of(world.conn, record) == ["pending"]
    await world.sync()
    assert await status_of(world.conn, record) == ["done"]
    await world.assert_exact(world.blue, [record])


@pytest.mark.parametrize("wake", ["notify", "poll", "busy"])
async def test_an_idle_worker_switches_within_one_poll(
    world: World, db_url: str, monkeypatch: pytest.MonkeyPatch, wake: str
) -> None:
    """Idle: on the ``NOTIFY`` of the swap, or at the next poll. ``busy``: the worker is
    sending a batch to blue when the swap commits; after ``target_changed`` it follows."""
    state = await ready(world)
    monkeypatch.setattr(worker, "POLL_INTERVAL_S", 0.05 if wake == "poll" else 3600)
    async with running_worker(world, db_url) as running:
        await until(lambda: _generation_is(running, 0), "the worker resolved blue at its start")
        if wake == "busy":
            entered, release = asyncio.Event(), asyncio.Event()

            async def hold() -> None:
                entered.set()
                await release.wait()

            world.control.update_faults[BLUE_PORT] = lambda sparql: hold()
            in_flight, in_flight_uri = await world.publish("Busy Bligh")
            await entered.wait()
            await world.swap(state)
            del world.control.update_faults[BLUE_PORT]
            release.set()
        elif wake == "notify":
            await world.swap(state)  # NOTIFY outbox; no poll would come within the test
        else:
            # The row alone, without a notification: the next idle poll sees it.
            green = rebuild.green_index(state, world.settings)
            await world.conn.execute(
                "INSERT INTO sync_state (key, value) VALUES ($1, $2::jsonb)",
                ACTIVE_KEY,
                json.dumps(green.as_json()),
            )
        await until(lambda: _generation_is(running, 1), "the idle worker switched to green")
        record, uri = await world.publish("Switched Sloane")
        green_client = world.green(state)

        async def sent_to_green() -> bool:
            return any(f"<{uri}>" in update for update in green_client.acknowledged)

        await until(sent_to_green, "the next event went to green")
        if wake == "busy":

            async def in_flight_done() -> bool:
                return await status_of(world.conn, in_flight) == ["done"]

            await until(in_flight_done, "the batch blue took during the swap went to green")
            assert any(f"<{in_flight_uri}>" in u for u in green_client.acknowledged)
    assert not any(f"<{uri}>" in update for update in world.client(BLUE_PORT).sent)
    await world.assert_exact(await world.active_store(), [record])


async def _generation_is(running: Running, generation: int) -> bool:
    return running.follow.target is not None and running.follow.target.generation == generation


async def test_catch_up_after_the_swap_goes_to_green(world: World, db_url: str) -> None:
    state = await ready(world)
    late, uri = await world.publish("Caught Up")
    await world.sync()  # done on blue, above R
    blue = world.client(BLUE_PORT)
    green = world.green(state)
    async with running_worker(world, db_url) as running:
        await until(lambda: _generation_is(running, 0), "the worker started on blue")
        sent_to_blue = len(blue.sent)
        await world.swap(state)
        highest = await world.conn.fetchval("SELECT max(id) FROM outbox_events")

        async def caught_up() -> bool:
            mark = await world.conn.fetchval(
                "SELECT value::text FROM sync_state WHERE key = $1", QLEVER_INDEX_WATERMARK
            )
            return int(mark) == highest

        await until(caught_up, "the worker's catch-up on green")
    assert len(blue.sent) == sent_to_blue
    assert any(f"<{uri}>" in update for update in green.acknowledged)
    await world.assert_exact(await world.active_store(), [late])


def retracts(update: str, uri: str) -> bool:
    """Whether the first operation of ``update`` removes everything of the subject ``uri``."""
    first = operations(update)[0]
    return first.startswith("DELETE { ?s ?p ?o } WHERE") and f"<{uri}>" in first


async def test_the_worker_translates_with_the_targets_built_through(world: World) -> None:
    untouched, uri = await world.publish("Untouched Upton")
    caught, caught_uri = await world.publish("Caught Carr")
    await world.sync()
    # On blue (built_through None) an edit is a diff.
    assert await world.edit(caught, "Caught Carr II") == 2
    await world.sync()
    blue = world.client(BLUE_PORT)
    assert not any("} WHERE {" in u and f"<{caught_uri}>" in u for u in blue.sent)
    state = await world.to_phase(RebuildPhase.REPLAYING)
    state = await world.step(state)
    assert await world.edit(caught, "Caught Carr III") == 3
    await world.sync()  # done on blue above R: the catch-up on green replays it
    await world.swap(state)
    await world.sync()
    green = world.green(state)
    assert any(retracts(update, caught_uri) for update in green.acknowledged)
    sent = len(green.sent)
    # Live path: the first touch of an untouched record is a replace, the next a diff.
    assert await world.edit(untouched, "Untouched Upton II") == 2
    await world.sync()
    first_touch = [u for u in green.sent[sent:] if f"<{uri}>" in u]
    assert first_touch and retracts(first_touch[0], uri)
    sent = len(green.sent)
    assert await world.edit(untouched, "Untouched Upton III") == 3
    await world.sync()
    later = [u for u in green.sent[sent:] if f"<{uri}>" in u]
    assert later and "} WHERE {" not in later[0]
    await world.assert_exact(await world.active_store(), [untouched, caught])
