"""The first-edit hook of ``Room._write`` (contract 2.9 §2.3, §3.2; tests 15-22).

The first accepted update of a draft epoch calls the room's synchronous hook once, after the
apply; the manager turns it into a task of its own. Nothing else is an edit, nothing is added
under the room lock, and neither a blocked nor a raising hook affects a write.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.crdt import rooms
from lae.crdt.protocol import EMPTY_UPDATE
from lae.crdt.rooms import (
    CLOSE_ROOM_CLOSED,
    DraftSupersededError,
    FirstEdit,
    InMemoryRoomManager,
    Room,
    UnprojectableUpdateError,
)
from lae.crdt.server import draft_started_notifier
from lae.db.models import Record
from lae.projection import project
from tests.auth.conftest import create_user
from tests.crdt.helpers import (
    bad_update,
    change,
    crash,
    create_record,
    draft_row,
    eventually,
    record_epoch,
    replica_of,
    sample_record,
    sessions_of,
    settle,
)
from tests.crdt.test_rooms import (
    add_name,
    age,
    connection,
    events,
    make_idle,
    publish_behind_the_room,
    room_logs,
    sync_messages,
)


class Recorder:
    """An ``on_first_edit`` coroutine that records what it was told."""

    def __init__(self) -> None:
        self.calls: list[FirstEdit] = []

    async def __call__(self, edit: FirstEdit) -> None:
        self.calls.append(edit)


def manager_with(
    engine: AsyncEngine, hook: Callable[[FirstEdit], Awaitable[None]] | None, **options: Any
) -> InMemoryRoomManager:
    return InMemoryRoomManager(sessions_of(engine), on_first_edit=hook, **options)


async def settled(manager: InMemoryRoomManager) -> None:
    """Wait for the first-edit tasks started so far."""
    await asyncio.gather(*list(manager._first_edit_tasks))


async def write(manager: InMemoryRoomManager, record_id: UUID, name: str, user: Any) -> int:
    """Add a name through the record's room; return the update id."""
    room = await manager.open(record_id)
    return await room.write(change(replica_of(room.ydoc), add_name(name)), user)


async def draft_record(engine: AsyncEngine, record_id: UUID) -> Record:
    async with AsyncSession(engine) as session:
        record = await session.get(Record, record_id)
    assert record is not None
    return record


# -- 15 ---------------------------------------------------------------------------------------


async def test_the_first_accepted_update_of_an_epoch_fires_once(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine, draft_epoch=3)
    alice = await create_user(db_engine, "Editor")
    bob = await create_user(db_engine, "Collaborator")
    told = Recorder()
    async with manager_with(db_engine, told, retire_rows=2) as manager:
        await manager.open(record_id, created_by=alice)
        await manager.snapshot(record_id)
        await make_idle(db_engine, record_id, days=1)  # what an extend changes: the row only
        await manager.apply_update(record_id, EMPTY_UPDATE, alice)
        await manager.close(record_id, discard=False)  # an unload compaction is not an edit
        await settled(manager)
        assert told.calls == []

        first = await write(manager, record_id, "First edit", alice)
        await settled(manager)
        assert told.calls == [FirstEdit(record_id, 3, first, alice)]

        await write(manager, record_id, "Second edit", bob)  # retire_rows=2: retires, compacts
        await settle(manager)
        await write(manager, record_id, "Third edit", bob)  # a load from the compacted state
        await manager.close(record_id, discard=False)
        await manager.snapshot(record_id)
        await settled(manager)
        assert len(told.calls) == 1


# -- 16 ---------------------------------------------------------------------------------------


async def test_refused_and_superseded_updates_do_not_fire(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    user = await create_user(db_engine, "Editor")
    told = Recorder()
    async with manager_with(db_engine, told) as manager:
        await manager.open(record_id)
        with pytest.raises(UnprojectableUpdateError):
            await manager.apply_update(record_id, bad_update(), user)
        await settled(manager)
        assert told.calls == []
        accepted = await write(manager, record_id, "Accepted", user)
        await settled(manager)
        assert told.calls == [FirstEdit(record_id, 0, accepted, user)]

        # A new epoch whose draft is published away before its first write reaches it.
        await publish_behind_the_room(db_engine, record_id)
        fresh = await manager.open(record_id)
        assert (fresh.draft_epoch, fresh.last_update_id) == (1, 0)
        await publish_behind_the_room(db_engine, record_id)
        with pytest.raises(DraftSupersededError):
            await fresh.write(change(replica_of(fresh.ydoc), add_name("Late")), user)
        await settled(manager)
        assert len(told.calls) == 1


# -- 17 ---------------------------------------------------------------------------------------


async def test_eviction_reload_and_restart_do_not_fire_again(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    user = await create_user(db_engine, "Editor")
    told = Recorder()
    async with manager_with(db_engine, told, idle_seconds=3600.0) as manager:
        await write(manager, record_id, "One", user)
        room = await manager.open(record_id)
        age(room, 3601)
        assert await manager.evict_idle() == [record_id]
        await write(manager, record_id, "Two", user)  # a reloaded room
        await manager.close(record_id, discard=False)
        await write(manager, record_id, "Three", user)
        await settled(manager)
        assert len(told.calls) == 1

    again = Recorder()
    restarted = manager_with(db_engine, again)
    await restarted.start()
    await write(restarted, record_id, "Four", user)
    await settled(restarted)
    await crash(restarted)  # and once more, after a crash
    async with manager_with(db_engine, again) as last:
        await write(last, record_id, "Five", user)
        await settled(last)
    assert again.calls == []


# -- 18 ---------------------------------------------------------------------------------------


async def end_by_publish(
    manager: InMemoryRoomManager, engine: AsyncEngine, record_id: UUID
) -> None:
    await publish_behind_the_room(engine, record_id)
    await manager.open(record_id)


async def end_by_discard(
    manager: InMemoryRoomManager, engine: AsyncEngine, record_id: UUID
) -> None:
    await manager.close(record_id, discard=True)
    await manager.open(record_id)


async def end_by_reaper(manager: InMemoryRoomManager, engine: AsyncEngine, record_id: UUID) -> None:
    epoch = await record_epoch(engine, record_id)
    await make_idle(engine, record_id, days=6)
    await manager.close(record_id, discard=True, draft_epoch=epoch, idle_for=timedelta(days=5))
    assert await draft_row(engine, record_id) is None
    await manager.open(record_id)


async def end_by_revert(manager: InMemoryRoomManager, engine: AsyncEngine, record_id: UUID) -> None:
    epoch = await record_epoch(engine, record_id)
    assert epoch is not None
    record = await draft_record(engine, record_id)
    await manager.close(record_id, discard=True, draft_epoch=epoch)
    reverted = await manager.open(record_id, content=sample_record(record.uri))
    assert reverted.draft_epoch == epoch + 1


@pytest.mark.parametrize(
    "end", [end_by_publish, end_by_discard, end_by_reaper, end_by_revert], ids=lambda f: f.__name__
)
async def test_a_new_epoch_fires_again(
    db_engine: AsyncEngine,
    end: Callable[[InMemoryRoomManager, AsyncEngine, UUID], Awaitable[None]],
) -> None:
    record_id, _ = await create_record(db_engine, draft_epoch=2)
    user = await create_user(db_engine, "Editor")
    told = Recorder()
    async with manager_with(db_engine, told) as manager:
        await write(manager, record_id, "Old epoch", user)
        await settled(manager)
        assert [call.draft_epoch for call in told.calls] == [2]

        await end(manager, db_engine, record_id)
        await settled(manager)
        assert len(told.calls) == 1  # the new epoch's opening (hydration included) is no edit

        update_id = await write(manager, record_id, "New epoch", user)
        await write(manager, record_id, "And again", user)
        await settled(manager)
        assert told.calls[1:] == [FirstEdit(record_id, 3, update_id, user)]
        assert await record_epoch(db_engine, record_id) == 3


# -- 19 ---------------------------------------------------------------------------------------


async def test_first_edit_adds_no_statement_under_the_room_lock(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    user = await create_user(db_engine, "Editor")
    async with manager_with(db_engine, draft_started_notifier(sessions_of(db_engine))) as manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        seen: list[str] = []

        def under_lock(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
            if room.lock.locked():
                seen.append(statement)

        event.listen(db_engine.sync_engine, "before_cursor_execute", under_lock)
        try:
            await room.write(change(replica, add_name("First")), user)
            first = list(seen)
            await settled(manager)  # the hook's own statements run after, outside the lock
            seen.clear()
            await room.write(change(replica, add_name("Second")), user)
            second = list(seen)
        finally:
            event.remove(db_engine.sync_engine, "before_cursor_execute", under_lock)
        assert first == second and first != []


# -- 20 ---------------------------------------------------------------------------------------


async def test_a_blocked_hook_does_not_delay_writes(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    user = await create_user(db_engine, "Editor")
    release, finished = asyncio.Event(), asyncio.Event()

    async def blocked(edit: FirstEdit) -> None:
        await release.wait()
        finished.set()

    async with manager_with(db_engine, blocked) as manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        peer = connection()
        serving = asyncio.create_task(manager.serve(room, peer))
        await eventually(lambda: peer in room.connections)
        await eventually(lambda: len(sync_messages(peer.channel)) >= 1, what="sync step 1")
        before = len(sync_messages(peer.channel))

        await room.write(change(replica, add_name("One")), user)
        await eventually(lambda: len(sync_messages(peer.channel)) > before, what="broadcast")
        await room.write(change(replica, add_name("Two")), user)
        await room.write(change(replica, add_name("Three")), user)
        assert not release.is_set() and not finished.is_set()
        assert len(manager._first_edit_tasks) == 1
        assert project(room.ydoc) == project(replica)

        release.set()
        await settled(manager)
        assert finished.is_set()
        peer.close(CLOSE_ROOM_CLOSED, "test")
        await serving


# -- 21 ---------------------------------------------------------------------------------------


async def test_a_raising_hook_does_not_fail_the_write(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    user = await create_user(db_engine, "Editor")

    def raising(edit: FirstEdit) -> None:
        raise RuntimeError("hook broke")

    async with manager_with(db_engine, None) as manager:
        room: Room = await manager.open(record_id)
        room.on_first_edit = raising
        with room_logs(monkeypatch) as logs:
            update_id = await room.write(change(replica_of(room.ydoc), add_name("Kept")), user)
        assert update_id > 0 and room.last_update_id == update_id
        row = await draft_row(db_engine, record_id)
        assert row is not None and row.last_update_id == update_id
        (failed,) = events(logs, "first_edit_hook_failed")
        assert failed["log_level"] == "error"
        assert (failed["record_id"], failed["draft_epoch"]) == (str(record_id), 0)
        assert "hook broke" in failed["error"]


# -- 22 ---------------------------------------------------------------------------------------


async def test_stop_drains_pending_first_edit_tasks(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    slow_id, _ = await create_record(db_engine)
    stuck_id, _ = await create_record(db_engine)
    user = await create_user(db_engine, "Editor")
    started: list[UUID] = []
    done: list[UUID] = []
    cancelled: list[UUID] = []
    never = asyncio.Event()

    async def hook(edit: FirstEdit) -> None:
        started.append(edit.record_id)
        try:
            if edit.record_id == slow_id:
                await asyncio.sleep(0.05)  # finishes within the drain
            else:
                await never.wait()  # never finishes: cancelled after the drain
        except asyncio.CancelledError:
            cancelled.append(edit.record_id)
            raise
        done.append(edit.record_id)

    monkeypatch.setattr(rooms, "DRAIN_SECONDS", 0.5)
    manager = manager_with(db_engine, hook)
    await manager.start()
    await write(manager, slow_id, "Slow", user)
    await write(manager, stuck_id, "Stuck", user)
    await eventually(lambda: len(started) == 2, what="both tasks started")
    with room_logs(monkeypatch) as logs:
        await manager.stop()
    assert (done, cancelled) == ([slow_id], [stuck_id])
    assert manager._first_edit_tasks == set()
    (warning,) = events(logs, "first_edit_tasks_cancelled")
    assert warning["count"] == 1
