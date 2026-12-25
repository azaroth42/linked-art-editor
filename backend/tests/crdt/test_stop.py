"""Issue #363: stopping always ends, whatever is going on, and loses nothing that was accepted.

``InMemoryRoomManager.stop`` cancelled the sweep once. If the sweep was just evicting a room, the
cancellation was swallowed where the eviction waits for the room's tasks, the sweep went on, and
``stop`` waited for ever. ``lae.crdt.rooms`` invariant 14 is what holds now. The tests hold each
step with an event; the only clocks are the bounds themselves, set low where a test runs into them.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import pytest
from pycrdt import create_update_message
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.crdt import rooms, store
from lae.crdt.rooms import (
    CLOSE_ROOM_CLOSED,
    InMemoryRoomManager,
    Room,
    RoomClosedError,
    RoomFailedError,
)
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.crdt.helpers import (
    assert_one_lineage,
    change,
    create_record,
    draft_row,
    eventually,
    replica_of,
    update_count,
)
from tests.crdt.test_batching import Author, Gate, GatedAppend, enqueue
from tests.crdt.test_rooms import (
    FakeChannel,
    add_name,
    connection,
    events,
    manager_for,
    names,
    room_logs,
)

SECONDS = 10.0
"""What "for ever" is here: nothing below waits for a clock this long."""


def own_tasks() -> set[asyncio.Task[Any]]:
    """The tasks of the rooms and of the manager that have not ended."""
    prefixes = ("room", "retire", "first-edit")
    return {task for task in asyncio.all_tasks() if task.get_name().startswith(prefixes)}


class HeldRoom(Room):
    """A room that waits at ``step`` of its retirement for ``gate``."""

    step: str
    gate: Gate

    async def _compaction_verified(self) -> None:
        if self.step == "compaction":
            await self.gate()

    async def wait_empty(self, seconds: float) -> bool:
        if self.step == "sockets":
            await self.gate()
        return await super().wait_empty(seconds)

    async def start(self, **options: Any) -> None:
        try:
            await super().start(**options)
        finally:
            if self.step == "tasks":  # ``Room.shutdown`` waits for this task
                await self.gate()


def holding_at(manager: InMemoryRoomManager, held_step: str) -> Gate:
    class Held(HeldRoom):
        step = held_step
        gate = Gate()

    manager.room_class = Held
    return Held.gate


@pytest.fixture
def logs(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    with room_logs(monkeypatch) as captured:
        yield captured


@pytest.fixture
def short_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rooms, "STOP_SECONDS", 0.2)
    monkeypatch.setattr(rooms, "ABANDON_SECONDS", 0.2)


@asynccontextmanager
async def edited_room(
    engine: AsyncEngine, manager: InMemoryRoomManager
) -> AsyncIterator[tuple[UUID, Room]]:
    """A room with two stored updates; the test stops the manager itself."""
    record_id, _ = await create_record(engine)
    await manager.start()
    room = await manager.open(record_id)
    replica = replica_of(room.ydoc)
    for content in ("A", "B"):
        await room.write(change(replica, add_name(content)), None)
    try:
        yield record_id, room
    finally:
        await asyncio.wait_for(manager.stop(), SECONDS)
        assert own_tasks() == set()


async def assert_nothing_lost(engine: AsyncEngine, record_id: UUID, *more: str) -> None:
    """Another process opens the draft with everything that was accepted."""
    async with manager_for(engine) as manager:
        room = await manager.open(record_id)
        assert names(room.snapshot(NOTHING_KNOWN).jsonld) == ["First name", "A", "B", *more]
        await assert_one_lineage(room, engine)


@pytest.mark.parametrize("step", ["compaction", "sockets", "tasks"])
async def test_a_stop_during_an_eviction_returns(db_engine: AsyncEngine, step: str) -> None:
    """The issue is ``tasks``: on ``main`` ``stop`` never returns. At the other two steps ``main``
    drops the room with the compaction still running, or with the room's tasks still running."""
    manager = manager_for(db_engine, sweep_seconds=0.0, idle_seconds=10_000)
    gate = holding_at(manager, step)
    async with edited_room(db_engine, manager) as (record_id, room):
        sweeper = manager._sweeper
        assert sweeper is not None
        manager.idle_seconds = 0
        await gate.arrived()  # the sweep is evicting the room
        stopping = asyncio.create_task(manager.stop())
        await eventually(lambda: sweeper.cancelling() > 0, what="the sweep is cancelled")
        for _ in range(10):
            await asyncio.sleep(0)
        assert not stopping.done() and not sweeper.done()
        lock, _users = manager._locks[record_id]
        assert lock.locked()  # nobody can open the record while the eviction is under way
        gate.proceed.set()
        await asyncio.wait_for(stopping, SECONDS)
        assert sweeper.cancelled() and room.closed and room.tasks() == set()
        assert await manager.get(record_id) is None and manager._locks == {}
        assert own_tasks() == set()
        assert await update_count(db_engine, record_id) == 0  # fully evicted: compacted too
    await assert_nothing_lost(db_engine, record_id)


async def test_an_eviction_that_waits_for_a_write_is_finished_after_it(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = manager_for(db_engine, idle_seconds=10_000, sweep_seconds=0.0)
    async with edited_room(db_engine, manager) as (record_id, room):
        appends = GatedAppend(db_engine, monkeypatch, after=1)
        (write,) = await enqueue(room, (Author(room, "C").update(), None))
        await appends.gate.arrived()  # inserted, not committed
        manager.idle_seconds = 0
        await eventually(lambda: bool(room.lock._waiters), what="the eviction waits")
        stopping = asyncio.create_task(manager.stop())
        await asyncio.sleep(0)
        assert not stopping.done()
        appends.gate.proceed.set()
        await asyncio.wait_for(stopping, SECONDS)
        assert write.done() and write.result() > 0  # accepted, and stored before stop returned
        assert own_tasks() == set()
    await assert_nothing_lost(db_engine, record_id, "C1")


@pytest.mark.parametrize("step", ["compaction", "sockets", "tasks"])
async def test_a_cancelled_close_finishes_the_eviction_and_is_cancelled(
    db_engine: AsyncEngine, step: str
) -> None:
    """Every caller of a retirement, not only the sweep; cancelled more than once."""
    manager = manager_for(db_engine)
    gate = holding_at(manager, step)
    async with edited_room(db_engine, manager) as (record_id, room):
        closing = asyncio.create_task(manager.close(record_id, discard=False))
        await gate.arrived()
        for _ in range(3):
            closing.cancel()
            await asyncio.sleep(0)
        assert not closing.done() and manager._locks[record_id][0].locked()
        gate.proceed.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(closing, SECONDS)
        assert room.closed and room.tasks() == set() and manager._rooms == {}
        assert await update_count(db_engine, record_id) == 0
        assert (await manager.open(record_id)) is not room  # and the record is usable
    await assert_nothing_lost(db_engine, record_id)


async def test_a_stop_ends_when_the_database_does_not_answer_a_write(
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    short_bounds: None,
    logs: list[dict[str, Any]],
) -> None:
    """The writer holds the room's lock for ever. What was accepted is stored; the update that
    was not is answered with an error, never with an id."""
    manager = manager_for(db_engine)
    other_id, _ = await create_record(db_engine)
    async with edited_room(db_engine, manager) as (record_id, room):
        other = await manager.open(other_id)  # comes after the one that hangs
        appends = GatedAppend(db_engine, monkeypatch, before=1)
        author = Author(room, "C")
        hung, waiting = await enqueue(
            room, (author.update(), author.user_id), (author.update(), None)
        )
        await appends.gate.arrived()
        await asyncio.wait_for(manager.stop(), SECONDS)
        assert own_tasks() == set() and room.closed and other.closed
        assert isinstance(hung.exception(), RoomFailedError)
        assert isinstance(waiting.exception(), RoomFailedError | RoomClosedError)
        (dropped,) = events(logs, "rooms_dropped")
        assert dropped["during"] == "stop" and dropped["rooms"] == 2
        assert events(logs, "room_tasks_not_ended") == []
        assert manager._rooms == {} and manager._running == set() and manager._locks == {}
    await assert_nothing_lost(db_engine, record_id)


async def test_a_stop_ends_when_the_database_does_not_answer_a_compaction(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, short_bounds: None
) -> None:
    real = store.compact
    never = asyncio.Event()

    async def hanging(*args: Any, **kwargs: Any) -> bool:
        done: bool = await real(*args, **kwargs)
        await never.wait()  # the statements have run, the commit has not
        return done

    manager = manager_for(db_engine)
    async with edited_room(db_engine, manager) as (record_id, room):
        before = await draft_row(db_engine, record_id)
        monkeypatch.setattr(store, "compact", hanging)
        await asyncio.wait_for(manager.stop(), SECONDS)
        assert own_tasks() == set() and room.closed
        after = await draft_row(db_engine, record_id)
        assert before is not None and after is not None and before.state == after.state
        assert await update_count(db_engine, record_id) == 2
    monkeypatch.setattr(store, "compact", real)
    await assert_nothing_lost(db_engine, record_id)


async def test_a_cancelled_stop_leaves_nothing_running_and_is_cancelled(
    db_engine: AsyncEngine,
) -> None:
    manager = manager_for(db_engine)
    gate = holding_at(manager, "compaction")
    async with edited_room(db_engine, manager) as (record_id, room):
        stopping = asyncio.create_task(manager.stop())
        await gate.arrived()
        stopping.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(stopping, SECONDS)
        assert own_tasks() == set() and room.closed and manager._rooms == {}
        assert await update_count(db_engine, record_id) == 2
    await assert_nothing_lost(db_engine, record_id)


async def test_abandon_ends_when_the_database_does_not_answer(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, short_bounds: None
) -> None:
    """``abandon`` is what a lost database connection leads to, so a write that hangs is likely."""
    manager = manager_for(db_engine)
    async with edited_room(db_engine, manager) as (record_id, room):
        appends = GatedAppend(db_engine, monkeypatch, before=1)
        (hung,) = await enqueue(room, (Author(room, "C").update(), None))
        await appends.gate.arrived()
        await asyncio.wait_for(manager.abandon(), SECONDS)
        assert isinstance(hung.exception(), RoomFailedError) and room.tasks() == set()
        with pytest.raises(RoomFailedError):
            await manager.open(record_id)
        assert await update_count(db_engine, record_id) == 2  # nothing was compacted
    await assert_nothing_lost(db_engine, record_id)


async def test_sockets_of_dropped_rooms_are_closed(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, short_bounds: None
) -> None:
    manager = manager_for(db_engine)
    async with edited_room(db_engine, manager) as (_record_id, room):
        appends = GatedAppend(db_engine, monkeypatch, before=1)
        sender, reader = connection(), connection()
        serving = [asyncio.create_task(manager.serve(room, c)) for c in (sender, reader)]
        assert isinstance(sender.channel, FakeChannel)
        sender.channel.incoming.put_nowait(create_update_message(Author(room, "C").update()))
        await appends.gate.arrived()
        await asyncio.wait_for(manager.stop(), SECONDS)
        await asyncio.wait_for(asyncio.gather(*serving), SECONDS)
        assert reader.close_code == sender.close_code == CLOSE_ROOM_CLOSED
        assert room.connections == set()


async def test_a_room_cannot_be_opened_while_or_after_the_manager_stops(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also not by an ``open`` that was loading when ``stop`` began: its room would run on."""
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    await manager.start()
    gate, real = Gate(), store.load_record

    async def held(*args: Any, **kwargs: Any) -> Any:
        record = await real(*args, **kwargs)
        await gate()
        return record

    monkeypatch.setattr(store, "load_record", held)
    opening = asyncio.create_task(manager.open(record_id))
    await gate.arrived()
    await asyncio.wait_for(manager.stop(), SECONDS)
    gate.proceed.set()
    with pytest.raises(RoomFailedError):
        await opening
    with pytest.raises(RoomFailedError):
        await manager.open(record_id)
    assert manager._rooms == {} and own_tasks() == set()
    async with manager:  # started again, it serves again
        assert (await manager.open(record_id)).tasks() != set()


async def test_one_room_that_fails_to_retire_does_not_keep_the_others(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, logs: list[dict[str, Any]]
) -> None:
    manager = manager_for(db_engine)
    other_id, _ = await create_record(db_engine)
    async with edited_room(db_engine, manager) as (record_id, room):
        other = await manager.open(other_id)

        async def broken(seconds: float) -> bool:
            raise OSError("broken")

        monkeypatch.setattr(room, "wait_empty", broken)
        await asyncio.wait_for(manager.stop(), SECONDS)
        assert other.closed and room.closed and own_tasks() == set()
        assert events(logs, "room_retirement_failed")
    await assert_nothing_lost(db_engine, record_id)


class SlowToLeave(FakeChannel):
    """A channel whose ``recv`` takes a moment to end when it is cancelled."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = Gate()

    async def __anext__(self) -> bytes:
        try:
            return await super().__anext__()
        except asyncio.CancelledError:
            await self.gate()
            raise


async def test_a_cancelled_reader_is_cancelled(db_engine: AsyncEngine) -> None:
    """The same shape as the issue, in ``Room._read``: a socket that is being closed waits for
    its cancelled ``recv``, and took its own cancellation for that one."""
    manager = manager_for(db_engine)
    async with edited_room(db_engine, manager) as (_record_id, room):
        socket = connection()
        socket.channel = channel = SlowToLeave()
        reading = asyncio.create_task(room._read(socket))
        await asyncio.sleep(0)
        socket.close(CLOSE_ROOM_CLOSED, "test")
        await channel.gate.arrived()
        reading.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(reading, SECONDS)
        channel.gate.proceed.set()


async def test_a_cancelled_reader_leaves_no_task(db_engine: AsyncEngine) -> None:
    manager = manager_for(db_engine)
    async with edited_room(db_engine, manager) as (_record_id, room):
        before = asyncio.all_tasks()
        serving = asyncio.create_task(manager.serve(room, connection()))
        await eventually(lambda: len(asyncio.all_tasks() - before) >= 3, what="reading")
        serving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await serving
        await eventually(lambda: asyncio.all_tasks() <= before, what="no task is left")
