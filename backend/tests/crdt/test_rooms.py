"""``InMemoryRoomManager`` against PostgreSQL: hydration, persistence order, compaction, epochs."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from uuid import UUID

import pycrdt
import pytest
import sqlalchemy
import structlog
from pycrdt import Doc, Map, Text, YMessageType, create_update_message
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.crdt import projectable, rooms, store
from lae.crdt.projectable import MAX_DOCUMENT_DEPTH
from lae.crdt.protocol import EMPTY_UPDATE, decode_state_vector, is_integrated
from lae.crdt.rooms import (
    CLOSE_EJECTED,
    CLOSE_RESYNC,
    CLOSE_ROOM_CLOSED,
    CLOSE_STALE_EPOCH,
    CLOSE_UNPROJECTABLE_UPDATE,
    Connection,
    DraftExistsError,
    DraftNotFoundError,
    DraftSupersededError,
    FrozenDraftError,
    IncompleteUpdateError,
    InMemoryRoomManager,
    InvalidUpdateError,
    RecordNotEditableError,
    RecordNotFoundError,
    Room,
    RoomClosedError,
    RoomFailedError,
    RoomManager,
    UnprojectableUpdateError,
)
from lae.db.models import CrdtDraft, CrdtUpdate, Record, RecordStatus
from lae.ids import is_internal_node_iri
from lae.labels.derive import with_derived_label
from lae.projection import ProjectionError, ops, project
from lae.projection.project import record_map
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.auth.conftest import create_user
from tests.crdt.canonical import canonical
from tests.crdt.helpers import (
    HOSTILE_CLIENT,
    STRING_OK,
    apply_case,
    assert_one_lineage,
    bad_update,
    bilingual_record,
    change,
    copy_of,
    crafted_update,
    crash,
    create_draft_from_state,
    create_record,
    draft_row,
    eventually,
    load_fuzz_fixture,
    order_between_itself,
    record_epoch,
    reorder_first_name,
    replica_of,
    root_item,
    sample_record,
    section,
    sessions_of,
    settle,
    update_count,
    update_rows,
)


def manager_for(engine: AsyncEngine, **options: Any) -> InMemoryRoomManager:
    return InMemoryRoomManager(sessions_of(engine), **options)


def add_name(content: str) -> Any:
    """An edit adding a ``Name`` with ``content`` to ``identified_by``."""
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


def names(jsonld: dict[str, Any]) -> list[str]:
    return [name["content"] for name in jsonld["identified_by"]]


class FakeChannel:
    """A ``pycrdt.Channel`` fed from a queue; records what the room sends."""

    def __init__(self) -> None:
        self.path = "/fake"
        self.sent: list[bytes] = []
        self.incoming: asyncio.Queue[bytes | None] = asyncio.Queue()

    def __aiter__(self) -> FakeChannel:
        return self

    async def __anext__(self) -> bytes:
        return await self.recv()

    async def send(self, message: bytes) -> None:
        self.sent.append(message)

    async def recv(self) -> bytes:
        message = await self.incoming.get()
        if message is None:
            raise StopAsyncIteration
        return message


def connection(user_id: UUID | None = None, *, read_only: bool = False) -> Connection:
    return Connection(
        channel=FakeChannel(),
        user_id=user_id or uuid7(),
        display_name="Tester",
        kind="human",
        read_only=read_only,
    )


def test_in_memory_manager_satisfies_the_protocol() -> None:
    manager: RoomManager = InMemoryRoomManager.__new__(InMemoryRoomManager)
    assert manager is not None


async def test_open_hydrates_once_and_inserts_the_draft_row(db_engine: AsyncEngine) -> None:
    record_id, uri = await create_record(db_engine, version=3, draft_epoch=2)
    user_id = await create_user(db_engine, "Editor")
    async with manager_for(db_engine) as manager:
        assert not await manager.is_open(record_id)
        assert await manager.get(record_id) is None
        room = await manager.open(record_id, created_by=user_id)
        assert await manager.is_open(record_id)
        assert await manager.get(record_id) is room
        assert await manager.open(record_id) is room

        snapshot = await manager.snapshot(record_id)
        assert (snapshot.draft_epoch, snapshot.base_version) == (2, 3)
        assert snapshot.contributors == []
        assert snapshot.last_update_id == 0
        # The projection keeps the internal node IRIs hydration assigned.
        name = snapshot.jsonld["identified_by"][0]
        assert is_internal_node_iri(name["id"], uri)
        expected = sample_record(uri)
        expected["identified_by"][0]["id"] = name["id"]
        expected["referred_to_by"][0]["id"] = snapshot.jsonld["referred_to_by"][0]["id"]
        assert snapshot.jsonld == expected

        row = await draft_row(db_engine, record_id)
        assert row is not None
        assert (row.draft_epoch, row.base_version, row.created_by) == (2, 3, user_id)
        assert row.contributors == []
        stored: Doc[Any] = Doc()
        stored.apply_update(row.state)
        assert project(stored) == snapshot.jsonld
        assert [info.record_id for info in await manager.list_rooms()] == [record_id]


async def test_concurrent_opens_share_one_room_and_one_hydration(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        rooms = await asyncio.gather(*(manager.open(record_id) for _ in range(8)))
        assert len({id(room) for room in rooms}) == 1


async def test_write_is_persisted_and_the_snapshot_reflects_it(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    alice = await create_user(db_engine, "Editor")
    bob = await create_user(db_engine, "Collaborator")
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        before = await draft_row(db_engine, record_id)
        assert before is not None
        replica = replica_of(room.ydoc)

        first = change(replica, add_name("Second name"))
        await manager.apply_update(record_id, first, alice)
        await manager.apply_update(record_id, change(replica, add_name("Third name")), bob)
        await manager.apply_update(record_id, change(replica, add_name("Fourth name")), alice)
        await manager.apply_update(record_id, b"\x00\x00", bob)  # an empty update is not stored

        snapshot = await manager.snapshot(record_id)
        assert names(snapshot.jsonld) == ["First name", "Second name", "Third name", "Fourth name"]
        assert snapshot.jsonld == project(replica)
        assert set(snapshot.contributors) == {alice, bob}

        rows = await update_rows(db_engine, record_id)
        assert len(rows) == 3
        assert rows[0] == first
        after = await draft_row(db_engine, record_id)
        assert after is not None
        assert after.contributors == [alice, bob]  # each user once, in order of first write
        assert after.last_activity_at > before.last_activity_at
        assert after.state == before.state  # nothing compacted yet
        assert snapshot.last_update_id > 0


async def test_restart_rehydrates_from_draft_state_and_update_log(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    user_id = await create_user(db_engine, "Editor")
    first = manager_for(db_engine, retire_rows=3)
    await first.start()
    room = await first.open(record_id)
    replica = replica_of(room.ydoc)
    for number in range(5):  # the third retires the room (compacted); two stay in crdt_updates
        await first.apply_update(record_id, change(replica, add_name(f"Name {number}")), user_id)
        await settle(first)
    before = (await first.snapshot(record_id)).jsonld
    assert await update_count(db_engine, record_id) == 2
    await crash(first)  # no clean shutdown: nothing is compacted on the way out

    async with manager_for(db_engine) as second:
        assert not await second.is_open(record_id)
        snapshot = await second.snapshot(record_id)  # loads the room; never creates a draft
        assert snapshot.jsonld == before == project(replica)
        assert await update_count(db_engine, record_id) == 0  # compacted at load
        assert snapshot.contributors == [user_id]
        assert (snapshot.draft_epoch, snapshot.base_version) == (0, 1)
        # The rehydrated document is the same Yjs history, so the old replica still merges.
        await second.apply_update(record_id, change(replica, add_name("After restart")), user_id)
        assert (await second.snapshot(record_id)).jsonld == project(replica)
        assert names(project(replica))[-1] == "After restart"


async def test_a_retirement_at_the_row_bound_replaces_the_rows(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine, retire_rows=5) as manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        initial = await draft_row(db_engine, record_id)
        assert initial is not None
        for number in range(12):
            await manager.apply_update(record_id, change(replica, add_name(f"N{number}")), None)
            await settle(manager)
        assert await update_count(db_engine, record_id) == 2  # 12 = 5 + 5 + 2
        row = await draft_row(db_engine, record_id)
        assert row is not None and row.state != initial.state
        assert row.last_activity_at > initial.last_activity_at
        compacted: Doc[Any] = Doc()
        compacted.apply_update(row.state)
        assert len(names(project(compacted))) == 11  # the state holds the first ten
        for payload in await update_rows(db_engine, record_id):
            compacted.apply_update(payload)
        assert project(compacted) == project(replica) == (await manager.snapshot(record_id)).jsonld


async def test_compaction_does_not_count_as_activity(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        await manager.apply_update(record_id, change(replica_of(room.ydoc), add_name("X")), None)
        before = await draft_row(db_engine, record_id)
        await manager.close(record_id, discard=False)  # the compaction at unload
        after = await draft_row(db_engine, record_id)
        assert before is not None and after is not None
        assert after.last_activity_at == before.last_activity_at
        assert after.state != before.state
        assert await update_count(db_engine, record_id) == 0


async def append_rows(engine: AsyncEngine, record_id: UUID, *updates: bytes) -> None:
    """Persist ``updates`` as a room before #215 did: unchecked, complete or not."""
    async with sessions_of(engine)() as session, session.begin():
        for update in updates:
            assert await store.append_update(session, record_id, 0, update, None) is not None


def offline_then_live(doc: Doc[Any]) -> tuple[Doc[Any], bytes, bytes]:
    """A replica's offline edit O (a new Name) and a live edit L that depends on it."""
    replica = replica_of(doc)
    key = ""

    def add(d: Doc[Any]) -> None:
        nonlocal key
        key = add_name("Offline")(d)

    offline = change(replica, add)
    content = ops.get_entry(replica, "identified_by", key)["content"]
    assert isinstance(content, Text)
    live = change(replica, lambda d: content.insert(0, "Live "))
    return replica, offline, live


async def test_a_stored_draft_whose_rows_integrated_late_is_served_as_replayed_and_compacted(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invariant 9 (contract §3 item 13): L stored before the step 2 that carried O and L."""
    record_id, _ = await create_record(db_engine)
    first = manager_for(db_engine)
    await first.start()
    replica, offline, live = offline_then_live((await first.open(record_id)).ydoc)
    await crash(first)
    await append_rows(db_engine, record_id, live, pycrdt.merge_updates(offline, live))

    async with manager_for(db_engine) as second:
        with room_logs(monkeypatch) as logs:
            room = await second.open(record_id)
        (event,) = events(logs, "draft_integrated_late")
        assert (event["record_id"], event["draft_epoch"]) == (str(record_id), 0)
        assert event["log_level"] == "warning" and not events(logs, "draft_rebuilt")
        assert not events(logs, "draft_frozen") and not room.frozen
        assert not events(logs, "compaction_refused") and room.compactable
        assert await update_count(db_engine, record_id) == 0  # verified, compacted at load
        assert_in_step(room)
        assert room.snapshot(NOTHING_KNOWN).jsonld == with_derived_label(
            project(replica), "en", NOTHING_KNOWN
        )
        await second.apply_update(record_id, change(replica, add_name("After")), None)
        rebuilt = room.snapshot(NOTHING_KNOWN).jsonld
        await crash(second)
    async with manager_for(db_engine) as third:
        assert (await third.snapshot(record_id)).jsonld == rebuilt
        assert_in_step(await third.open(record_id))


async def test_a_stored_draft_that_does_not_replay_completely_is_frozen(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invariant 9 (contract §3 item 13): L stored, the step 2 carrying O never came."""
    record_id, _ = await create_record(db_engine)
    first = manager_for(db_engine)
    await first.start()
    room = await first.open(record_id)
    replica = replica_of(room.ydoc)
    record_map(replica)["scratch"] = Text("")  # withheld: the client's clock 0
    out_of_order = change(replica, lambda d: record_map(d).update({"_label": "Out of order"}))
    await crash(first)
    await append_rows(db_engine, record_id, out_of_order)

    second = manager_for(db_engine)
    await second.start()
    with room_logs(monkeypatch) as logs:
        room = await second.open(record_id)
    (event,) = events(logs, "draft_frozen")
    assert event["log_level"] == "error" and event["draft_epoch"] == 0
    assert event["reason"] == "irregular"
    assert room.frozen
    shown = room.snapshot(NOTHING_KNOWN).jsonld  # what yrs shows; publish and validate read this
    good = change(replica_of(room.ydoc), add_name("Good"))
    with pytest.raises(FrozenDraftError):
        await second.apply_update(record_id, good, None)
    assert await update_count(db_engine, record_id) == 1

    editor = connection()
    serving = asyncio.create_task(second.serve(room, editor))
    await eventually(lambda: editor in room.connections)
    assert editor.read_only
    assert room.awareness.get_local_state()["read_only"] == [str(editor.user_id)]  # type: ignore[index]
    editor.channel.incoming.put_nowait(create_update_message(good))  # type: ignore[attr-defined]
    await eventually(lambda: editor.dropped_updates == 1)
    editor.channel.incoming.put_nowait(None)  # type: ignore[attr-defined]
    await asyncio.wait_for(serving, 10)

    await second.close(record_id, discard=False)  # compacts on the way out: writes nothing
    assert await update_count(db_engine, record_id) == 1
    await second.stop()
    async with manager_for(db_engine) as third:
        again = await third.open(record_id)
        assert again.frozen and again.snapshot(NOTHING_KNOWN).jsonld == shown
        await third.close(record_id, discard=True)
        assert await draft_row(db_engine, record_id) is None
        fresh = await third.open(record_id)  # a new epoch, hydrated: not frozen
        assert not fresh.frozen and fresh.draft_epoch == 1


async def test_persist_happens_before_apply_and_broadcast(db_engine: AsyncEngine) -> None:
    """Invariant 2, observed from the hook between the commit and the apply."""
    record_id, _ = await create_record(db_engine)
    seen: dict[str, Any] = {}

    class ObservingRoom(Room):
        async def _persisted(self, update_id: int) -> None:
            seen["rows"] = await update_rows(db_engine, record_id)
            seen["names"] = names(project(self.ydoc))
            seen["sent"] = len(peer.channel.sent)  # type: ignore[attr-defined]

    manager = manager_for(db_engine)
    manager.room_class = ObservingRoom
    async with manager:
        room = await manager.open(record_id)
        peer = connection()
        serving = asyncio.create_task(manager.serve(room, peer))
        await eventually(lambda: len(peer.channel.sent) >= 2, what="sync step 1 + presence")  # type: ignore[attr-defined]
        payload = change(replica_of(room.ydoc), add_name("Durable"))
        await manager.apply_update(record_id, payload, None)
        assert seen["rows"] == [payload], "the row is committed when the hook runs"
        assert seen["names"] == ["First name"], "and the Doc has not changed yet"
        sent_before = seen["sent"]
        await eventually(
            lambda: len(peer.channel.sent) > sent_before,  # type: ignore[attr-defined]
            what="the update is broadcast after the apply",
        )
        assert names(project(room.ydoc)) == ["First name", "Durable"]
        peer.close(CLOSE_ROOM_CLOSED, "test")
        await serving


async def test_an_update_that_cannot_be_persisted_is_not_applied(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)

        async def failing(*args: Any, **kwargs: Any) -> int:
            raise OSError("database unreachable")

        monkeypatch.setattr(store, "append_updates", failing)
        with pytest.raises(RoomFailedError) as failure:
            await manager.apply_update(
                record_id, change(replica_of(room.ydoc), add_name("Lost")), None
            )
        assert isinstance(failure.value.__cause__, OSError)
        monkeypatch.undo()
        assert names(project(room.ydoc)) == ["First name"]
        assert await update_count(db_engine, record_id) == 0
        assert room.last_update_id == 0
        # The room no longer vouches for its Doc: it is dropped and rebuilt from the rows.
        assert room.closed
        assert await manager.get(record_id) is None
        reopened = await manager.open(record_id)
        assert reopened is not room
        assert names(project(reopened.ydoc)) == ["First name"]


async def test_a_commit_whose_answer_was_lost_is_not_compacted_away(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The insert is committed but the room is told it failed (the connection broke after it).

    The room must not go on with a ``Doc`` that lacks the row: its next compaction would delete
    the row and the edit with it. It is dropped; the reopened room has replayed the row.
    """
    record_id, _ = await create_record(db_engine)
    sessions = sessions_of(db_engine)
    real_append = store.append_updates
    async with manager_for(db_engine, retire_rows=2) as manager:
        room = await manager.open(record_id)

        async def commits_then_breaks(session: Any, *args: Any) -> int:
            async with sessions() as other, other.begin():
                await real_append(other, *args)
            raise OSError("connection lost after the commit")

        monkeypatch.setattr(store, "append_updates", commits_then_breaks)
        with pytest.raises(RoomFailedError):
            await room.write(change(replica_of(room.ydoc), add_name("Committed")), None)
        monkeypatch.undo()
        assert await update_count(db_engine, record_id) == 1
        assert names(project(room.ydoc)) == ["First name"]  # not applied, not broadcast
        with pytest.raises(RoomClosedError):
            await room.write(change(replica_of(room.ydoc), add_name("Too late")), None)

        reopened = await manager.open(record_id)
        assert names(project(reopened.ydoc)) == ["First name", "Committed"]
        assert await update_count(db_engine, record_id) == 0  # verified, compacted at load
        await manager.apply_update(
            record_id, change(replica_of(reopened.ydoc), add_name("Next")), None
        )
        await manager.close(record_id, discard=False)  # the compaction at unload
        assert await update_count(db_engine, record_id) == 0
    async with manager_for(db_engine) as restarted:
        assert names((await restarted.snapshot(record_id)).jsonld) == [
            "First name",
            "Committed",
            "Next",
        ]


async def test_a_cancelled_caller_does_not_leave_a_write_half_done(
    db_engine: AsyncEngine,
) -> None:
    record_id, _ = await create_record(db_engine)
    reached = asyncio.Event()
    proceed = asyncio.Event()

    class SlowRoom(Room):
        async def _persisted(self, update_id: int) -> None:
            reached.set()
            await proceed.wait()

    manager = manager_for(db_engine)
    manager.room_class = SlowRoom
    async with manager:
        room = await manager.open(record_id)
        payload = change(replica_of(room.ydoc), add_name("Committed"))
        writer = asyncio.create_task(manager.apply_update(record_id, payload, None))
        await reached.wait()  # committed, not yet applied
        writer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await writer
        assert names(project(room.ydoc)) == ["First name"]
        proceed.set()
        await eventually(lambda: names(project(room.ydoc)) == ["First name", "Committed"])
        assert await update_rows(db_engine, record_id) == [payload]


async def test_invalid_update_is_rejected_before_anything_is_stored(
    db_engine: AsyncEngine,
) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        for garbage in (b"", b"\x01", b"definitely not yjs"):
            with pytest.raises(InvalidUpdateError):
                await manager.apply_update(record_id, garbage, None)
        assert await update_count(db_engine, record_id) == 0
        assert names(project(room.ydoc)) == ["First name"]


def age(room: Room, seconds: float) -> None:
    """Make ``room`` look as if nothing had happened in it for ``seconds``."""
    room.last_activity -= seconds


async def test_idle_rooms_are_compacted_and_evicted_but_the_draft_persists(
    db_engine: AsyncEngine,
) -> None:
    # No sleeping against a short ``idle_seconds`` here: with 0.2 s, three database round trips
    # in a loaded test run were enough for ``busy`` (no socket yet) to be evicted by the first
    # ``evict_idle`` (core review A, finding 3). The rooms are aged explicitly instead.
    idle_seconds = 3600.0
    busy_id, _ = await create_record(db_engine)
    idle_id, _ = await create_record(db_engine)
    user_id = await create_user(db_engine, "Editor")
    async with manager_for(db_engine, idle_seconds=idle_seconds) as manager:
        busy = await manager.open(busy_id)
        idle = await manager.open(idle_id)
        replica = replica_of(idle.ydoc)
        age(idle, idle_seconds + 1)
        await manager.apply_update(idle_id, change(replica, add_name("Kept")), user_id)
        assert await manager.evict_idle() == []  # the write counts as activity

        peer = connection()
        serving = asyncio.create_task(manager.serve(busy, peer))
        await eventually(lambda: peer in busy.connections)
        age(busy, idle_seconds + 1)
        age(idle, idle_seconds - 60)
        assert await manager.evict_idle() == []  # not long enough yet
        age(idle, 61)
        assert await manager.evict_idle() == [idle_id]  # a room with a socket is never evicted
        assert await manager.is_open(busy_id) and not await manager.is_open(idle_id)

        assert await update_count(db_engine, idle_id) == 0  # compacted on the way out
        row = await draft_row(db_engine, idle_id)
        assert row is not None and row.contributors == [user_id]
        reopened = await manager.open(idle_id)
        assert reopened is not idle
        assert project(reopened.ydoc) == project(replica)

        peer.close(CLOSE_ROOM_CLOSED, "test")
        await serving
        assert await manager.evict_idle() == []  # the socket leaving counts as activity
        age(busy, idle_seconds + 1)
        assert await manager.evict_idle() == [busy_id]


async def test_a_write_whose_room_is_evicted_under_it_lands_in_the_next_room(
    db_engine: AsyncEngine,
) -> None:
    # What the test above used to trip over, as the behaviour it is: opening a room is not a
    # claim on it. A socket is attached to the room it opened before anything else can run
    # (``serve_room``); ``apply_update`` retries when its room was evicted between its open
    # and its write. Either way nothing is lost.
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine, idle_seconds=3600.0) as manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        age(room, 3601)
        assert await manager.open(record_id) is room  # opening again is not activity
        writing = asyncio.create_task(
            manager.apply_update(record_id, change(replica, add_name("Through")), None)
        )
        assert await manager.evict_idle() == [record_id]
        await writing
        assert room.closed
        current = await manager.get(record_id)
        assert current is not None and current is not room
        assert names(project(current.ydoc)) == ["First name", "Through"]
        row = await draft_row(db_engine, record_id)
        assert row is not None and row.last_update_id == current.last_update_id > 0


async def test_the_sweeper_evicts_without_being_asked(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine, idle_seconds=0.05, sweep_seconds=0.05) as manager:
        await manager.open(record_id)
        await eventually(lambda: record_id not in manager._rooms, what="swept")
        assert await draft_row(db_engine, record_id) is not None


async def test_close_without_discard_compacts_and_keeps_the_draft(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        await manager.apply_update(record_id, change(replica, add_name("Kept")), None)
        peer = connection()
        serving = asyncio.create_task(manager.serve(room, peer))
        await eventually(lambda: peer in room.connections)

        await manager.close(record_id, discard=False)
        await serving
        assert (peer.close_code, peer.close_reason) == (CLOSE_ROOM_CLOSED, "room-closed")
        assert not await manager.is_open(record_id)
        assert await update_count(db_engine, record_id) == 0
        assert await record_epoch(db_engine, record_id) == 0
        assert (await manager.snapshot(record_id)).jsonld == project(replica)
        await manager.close(uuid7(), discard=False)  # unknown record: nothing to do


async def test_discard_deletes_the_draft_closes_sockets_and_ends_the_epoch(
    db_engine: AsyncEngine,
) -> None:
    record_id, _ = await create_record(db_engine, draft_epoch=4)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        await manager.apply_update(record_id, change(replica, add_name("Discarded")), None)
        peer = connection()
        serving = asyncio.create_task(manager.serve(room, peer))
        await eventually(lambda: peer in room.connections)

        await manager.close(record_id, discard=True)
        await serving
        assert (peer.close_code, peer.close_reason) == (CLOSE_STALE_EPOCH, "stale-epoch")
        assert await draft_row(db_engine, record_id) is None
        assert await update_count(db_engine, record_id) == 0
        assert await record_epoch(db_engine, record_id) == 5

        with pytest.raises(DraftNotFoundError):
            await manager.snapshot(record_id)
        assert await draft_row(db_engine, record_id) is None  # snapshot never creates a draft

        fresh = await manager.open(record_id)
        assert fresh.draft_epoch == 5
        assert names(project(fresh.ydoc)) == ["First name"]
        await manager.close(record_id, discard=True)
        assert await record_epoch(db_engine, record_id) == 6
        await manager.close(record_id, discard=True)  # no draft: the epoch stays
        assert await record_epoch(db_engine, record_id) == 6
        await manager.close(uuid7(), discard=True)  # unknown record: nothing to do


async def make_idle(engine: AsyncEngine, record_id: UUID, days: float) -> None:
    """Move the draft's ``last_activity_at`` ``days`` into the past."""
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(
            text(
                "UPDATE crdt_drafts SET last_activity_at = now() - make_interval(secs => :s) "
                "WHERE record_id = :id"
            ),
            {"s": days * 86400, "id": record_id},
        )


async def test_a_conditional_discard_leaves_an_active_draft_its_room_and_its_sockets(
    db_engine: AsyncEngine,
) -> None:
    # Core review A, finding 1 (#178): the reaper's discard is conditional on idleness, and
    # crdt-ws lets the database decide.
    record_id, _ = await create_record(db_engine, draft_epoch=4)
    ttl = timedelta(days=5)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        await make_idle(db_engine, record_id, days=6)
        await manager.apply_update(record_id, change(replica, add_name("Recent")), None)
        peer = connection()
        serving = asyncio.create_task(manager.serve(room, peer))
        await eventually(lambda: peer in room.connections)

        await manager.close(record_id, discard=True, draft_epoch=4, idle_for=ttl)
        assert await manager.get(record_id) is room and not room.closed
        assert peer.close_code is None and peer in room.connections
        assert await record_epoch(db_engine, record_id) == 4
        assert await update_count(db_engine, record_id) == 1
        # ... and the room still takes writes.
        await manager.apply_update(record_id, change(replica, add_name("Later")), None)
        assert names((await manager.snapshot(record_id)).jsonld)[1:] == ["Recent", "Later"]

        await make_idle(db_engine, record_id, days=6)
        await manager.close(record_id, discard=True, draft_epoch=3, idle_for=ttl)  # another epoch
        assert await draft_row(db_engine, record_id) is not None and not room.closed

        await manager.close(record_id, discard=True, draft_epoch=4, idle_for=ttl)
        await serving
        assert (peer.close_code, peer.close_reason) == (CLOSE_STALE_EPOCH, "stale-epoch")
        assert await draft_row(db_engine, record_id) is None
        assert await update_count(db_engine, record_id) == 0
        assert await record_epoch(db_engine, record_id) == 5
        assert await manager.get(record_id) is None

        # Without a room in memory the rows decide alone.
        await manager.open(record_id)
        await manager.close(record_id, discard=False)
        await manager.close(record_id, discard=True, idle_for=ttl)
        assert await draft_row(db_engine, record_id) is not None
        await make_idle(db_engine, record_id, days=6)
        await manager.close(record_id, discard=True, idle_for=ttl)
        assert await draft_row(db_engine, record_id) is None
        assert await record_epoch(db_engine, record_id) == 6
        await manager.close(uuid7(), discard=True, idle_for=ttl)  # unknown record


async def test_a_conditional_delete_waits_for_a_write_in_flight_and_then_sees_it(
    db_engine: AsyncEngine,
) -> None:
    # The window itself: the update is inserted but not yet committed when the delete looks.
    record_id, _ = await create_record(db_engine)
    sessions = sessions_of(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        payload = change(replica_of(room.ydoc), add_name("In flight"))
    await make_idle(db_engine, record_id, days=6)

    async def conditional_delete() -> int | None:
        async with sessions() as session, session.begin():
            return await store.delete_draft(
                session, record_id, only_epoch=0, idle_for=timedelta(days=5)
            )

    async with sessions() as writer:
        await writer.begin()
        assert await store.append_update(writer, record_id, 0, payload, None) is not None
        deleting = asyncio.create_task(conditional_delete())
        await asyncio.sleep(0.3)
        assert not deleting.done()  # queued behind the writer's lock on the draft row
        await writer.commit()
    assert await deleting == 0  # the epoch did not end
    assert await draft_row(db_engine, record_id) is not None
    assert await update_rows(db_engine, record_id) == [payload]

    # The other order: the delete commits first and the write finds its draft gone.
    await make_idle(db_engine, record_id, days=6)
    assert await conditional_delete() == 1
    async with sessions() as session, session.begin():
        assert await store.append_update(session, record_id, 0, payload, None) is None
    assert await update_count(db_engine, record_id) == 0


async def publish_behind_the_room(engine: AsyncEngine, record_id: UUID) -> None:
    """What the publish transaction (Step 1.10) does to the draft: bump the epoch, delete it."""
    async with AsyncSession(engine) as session:
        await session.execute(
            update(Record)
            .where(Record.id == record_id)
            .values(draft_epoch=Record.draft_epoch + 1, version=Record.version + 1)
        )
        await store.delete_draft(session, record_id)
        await session.commit()


async def test_close_after_a_publish_does_not_bump_the_epoch_again(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine, version=1, draft_epoch=0)
    async with manager_for(db_engine) as manager:
        await manager.open(record_id)
        await publish_behind_the_room(db_engine, record_id)
        assert await record_epoch(db_engine, record_id) == 1
        await manager.close(record_id, discard=True)
        assert await record_epoch(db_engine, record_id) == 1
        assert not await manager.is_open(record_id)
        room = await manager.open(record_id)
        assert (room.draft_epoch, room.base_version) == (1, 2)


async def test_a_room_whose_draft_was_published_writes_nothing(db_engine: AsyncEngine) -> None:
    """Invariant 3: the publish's best-effort ``close`` never arrived."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine, retire_rows=1) as manager:
        stale = await manager.open(record_id)
        replica = replica_of(stale.ydoc)
        peer = connection()
        serving = asyncio.create_task(manager.serve(stale, peer))
        await eventually(lambda: peer in stale.connections)
        await publish_behind_the_room(db_engine, record_id)

        with pytest.raises(DraftSupersededError):
            await stale.write(change(replica, add_name("Too late")), None)
        assert await update_count(db_engine, record_id) == 0
        assert await draft_row(db_engine, record_id) is None  # nothing was resurrected
        assert stale.closed

        # Every entry point notices: open() retires the stale room and hydrates the new draft.
        fresh = await manager.open(record_id)
        await serving
        assert (peer.close_code, peer.close_reason) == (CLOSE_STALE_EPOCH, "stale-epoch")
        assert fresh is not stale and fresh.draft_epoch == 1
        assert names(project(fresh.ydoc)) == ["First name"]


async def test_open_notices_a_published_draft_without_a_write(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        stale = await manager.open(record_id)
        await publish_behind_the_room(db_engine, record_id)
        with pytest.raises(DraftNotFoundError):
            await manager.snapshot(record_id)  # not the stale room's content
        assert stale.closed and not await manager.is_open(record_id)


async def test_a_socket_write_into_a_superseded_room_closes_everyone_with_4409(
    db_engine: AsyncEngine,
) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        writer, reader = connection(), connection()
        tasks = [
            asyncio.create_task(manager.serve(room, writer)),
            asyncio.create_task(manager.serve(room, reader)),
        ]
        await eventually(lambda: len(room.connections) == 2)
        await publish_behind_the_room(db_engine, record_id)
        payload = change(replica_of(room.ydoc), add_name("Too late"))
        writer.channel.incoming.put_nowait(create_update_message(payload))  # type: ignore[attr-defined]
        await asyncio.gather(*tasks)
        assert writer.close_code == reader.close_code == CLOSE_STALE_EPOCH
        assert not await manager.is_open(record_id)
        assert await update_count(db_engine, record_id) == 0


async def test_stale_draft_row_is_replaced_by_a_fresh_hydration(db_engine: AsyncEngine) -> None:
    """A draft row left at an old epoch (it should not exist) is never replayed."""
    record_id, _ = await create_record(db_engine, draft_epoch=0)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        await manager.apply_update(record_id, change(replica_of(room.ydoc), add_name("Old")), None)
        await crash(manager)
    async with AsyncSession(db_engine) as session:
        await session.execute(update(Record).where(Record.id == record_id).values(draft_epoch=3))
        await session.commit()
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        assert room.draft_epoch == 3
        assert names(project(room.ydoc)) == ["First name"]
        assert await update_count(db_engine, record_id) == 0


async def test_open_with_content_hydrates_a_new_draft_from_it(db_engine: AsyncEngine) -> None:
    record_id, uri = await create_record(db_engine)
    historical = sample_record(uri)
    historical["identified_by"][0]["content"] = "Historical name"
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id, content=historical)
        assert names(project(room.ydoc)) == ["Historical name"]
        with pytest.raises(DraftExistsError):
            await manager.open(record_id, content=historical)
        await manager.close(record_id, discard=False)
        with pytest.raises(DraftExistsError):  # the draft exists even when the room is not loaded
            await manager.open(record_id, content=historical)
        # Revert (Step 1.14): discard, then open with the revision's content.
        await manager.close(record_id, discard=True)
        room = await manager.open(record_id, content=sample_record(uri))
        assert names(project(room.ydoc)) == ["First name"] and room.draft_epoch == 1


async def test_open_errors(db_engine: AsyncEngine) -> None:
    deleted_id, _ = await create_record(db_engine, status=RecordStatus.DELETED)
    record_id, uri = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        with pytest.raises(RecordNotFoundError):
            await manager.open(uuid7())
        with pytest.raises(RecordNotFoundError):
            await manager.snapshot(uuid7())
        with pytest.raises(RecordNotEditableError):
            await manager.open(deleted_id)
        with pytest.raises(DraftNotFoundError):
            await manager.open(record_id, create=False)
        with pytest.raises(ProjectionError):
            await manager.open(record_id, content={"id": uri, "type": "Person", "_order": 1})
        assert await draft_row(db_engine, record_id) is None
        assert await draft_row(db_engine, deleted_id) is None
        assert await manager.list_rooms() == []


async def test_eject_closes_only_that_users_sockets(db_engine: AsyncEngine) -> None:
    first_id, _ = await create_record(db_engine)
    second_id, _ = await create_record(db_engine)
    suspended, other = uuid7(), uuid7()
    async with manager_for(db_engine) as manager:
        first, second = await manager.open(first_id), await manager.open(second_id)
        targets = [connection(suspended), connection(suspended)]
        bystander = connection(other)
        tasks = [
            asyncio.create_task(manager.serve(first, targets[0])),
            asyncio.create_task(manager.serve(second, targets[1])),
            asyncio.create_task(manager.serve(first, bystander)),
        ]
        await eventually(lambda: len(first.connections) == 2 and len(second.connections) == 1)
        assert await manager.eject(suspended) == 2
        await asyncio.gather(*tasks[:2])
        assert [c.close_code for c in targets] == [CLOSE_EJECTED, CLOSE_EJECTED]
        assert bystander.close_code is None and bystander in first.connections
        assert await manager.eject(suspended) == 0
        bystander.close(CLOSE_ROOM_CLOSED, "test")
        await tasks[2]


async def test_read_only_connection_updates_are_dropped(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        viewer = connection(read_only=True)
        serving = asyncio.create_task(manager.serve(room, viewer))
        await eventually(lambda: viewer in room.connections)
        payload = change(replica_of(room.ydoc), add_name("Not allowed"))
        step2 = bytes([0, 1]) + create_update_message(payload)[2:]
        for frame in (step2, create_update_message(payload)):
            viewer.channel.incoming.put_nowait(frame)  # type: ignore[attr-defined]
        await eventually(lambda: viewer.dropped_updates == 2)
        assert names(project(room.ydoc)) == ["First name"]
        assert await update_count(db_engine, record_id) == 0
        assert room.awareness.get_local_state() == {
            "kind": "server",
            "draft_epoch": 0,
            "base_version": 1,
            "read_only": [str(viewer.user_id)],
        }
        viewer.channel.incoming.put_nowait(None)  # type: ignore[attr-defined]
        await serving
        assert room.awareness.get_local_state()["read_only"] == []  # type: ignore[index]


async def test_garbage_frames_close_only_that_socket(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        for frame in (
            b"\x00\x02\x05ab",
            b"\x00\x02\x03abc",
            b"\x00\x09\x00",
            b"\x01\x05{",
            b"\x00",
        ):
            bad, good = connection(), connection()
            tasks = [
                asyncio.create_task(manager.serve(room, bad)),
                asyncio.create_task(manager.serve(room, good)),
            ]
            await eventually(lambda: len(room.connections) == 2)
            bad.channel.incoming.put_nowait(frame)  # type: ignore[attr-defined]
            await tasks[0]
            assert (bad.close_code, bad.close_reason) == (4400, "protocol-error"), frame
            assert good.close_code is None
            good.close(CLOSE_ROOM_CLOSED, "test")
            await tasks[1]
        assert await update_count(db_engine, record_id) == 0
        assert await manager.is_open(record_id)


async def test_transact_and_revert_are_declared_for_phase_3(db_engine: AsyncEngine) -> None:
    manager = manager_for(db_engine)
    with pytest.raises(NotImplementedError):
        await manager.transact(uuid7(), None, lambda doc: None)  # type: ignore[arg-type]
    with pytest.raises(NotImplementedError):
        await manager.revert(uuid7(), [])


async def test_stop_compacts_every_room(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        await manager.apply_update(record_id, change(replica, add_name("Kept")), None)
    assert await update_count(db_engine, record_id) == 0
    row = await draft_row(db_engine, record_id)
    assert row is not None
    restored: Doc[Any] = Doc()
    restored.apply_update(row.state)
    assert project(restored) == project(replica)


async def test_store_guards_match_only_the_current_epoch(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    sessions = sessions_of(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        payload = change(replica_of(room.ydoc), add_name("X"))
    async with sessions() as session, session.begin():
        assert await store.append_update(session, record_id, 7, payload, None) is None
        assert not await store.compact(session, record_id, 7, b"state", 10**9)
        assert await store.append_update(session, uuid7(), 0, payload, None) is None
    assert await update_count(db_engine, record_id) == 0
    async with sessions() as session, session.begin():
        assert await store.append_update(session, record_id, 0, payload, None) is not None
        assert await store.draft_is_current(session, record_id, 0)
        assert not await store.draft_is_current(session, record_id, 1)
    assert await update_count(db_engine, record_id) == 1


async def test_delete_draft_leaves_updated_at_alone(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    sessions = sessions_of(db_engine)
    async with sessions() as session:
        before = await session.scalar(select(Record.updated_at).where(Record.id == record_id))
    async with manager_for(db_engine) as manager:
        await manager.open(record_id)
        await manager.close(record_id, discard=True)
    async with sessions() as session:
        after = await session.scalar(select(Record.updated_at).where(Record.id == record_id))
        assert after == before
        assert await store.delete_draft(session, uuid7()) is None
        leftovers = await session.scalar(
            select(CrdtDraft.record_id).where(CrdtDraft.record_id == record_id)
        )
        assert leftovers is None
        await session.execute(delete(CrdtUpdate).where(CrdtUpdate.record_id == record_id))


async def test_record_map_is_the_only_root(db_engine: AsyncEngine) -> None:
    """The draft state stores exactly what ``lae.projection.hydrate`` builds (one root map)."""
    record_id, uri = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        assert record_map(room.ydoc)["id"] == uri


# --- the derived root _label (Step 1.19a, contract 1.19a §5 tests 11-13a) ----------------------


def retitle(index: int, insert: str, at: int = 0) -> Any:
    """An edit inserting ``insert`` at ``at`` into the content of the ``index``-th Name."""

    def edit(doc: Doc[Any]) -> None:
        entry = ops.list_entries(doc, "identified_by")[index][1]
        ops.splice_text(doc, "content", at, 0, insert, base=entry)

    return edit


async def test_snapshot_carries_the_derived_label(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine, data=bilingual_record)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        # Hydrated with a stale _label: the snapshot has the English primary name instead.
        assert record_map(room.ydoc)["_label"] == "Stale label"
        snapshot = await manager.snapshot(record_id)
        assert snapshot.jsonld["_label"] == "The Night Watch"
        assert snapshot.jsonld == with_derived_label(project(room.ydoc), "en", NOTHING_KNOWN)

        # It follows an edit of the name made through a replica, as a socket's update is.
        replica = replica_of(room.ydoc)
        await manager.apply_update(record_id, change(replica, retitle(0, "  Corporal  ")), None)
        snapshot = await manager.snapshot(record_id)
        assert snapshot.jsonld["identified_by"][0]["content"] == "  Corporal  The Night Watch"
        assert snapshot.jsonld["_label"] == "Corporal The Night Watch"
        assert snapshot.jsonld == with_derived_label(project(replica), "en", NOTHING_KNOWN)
        # The Doc itself still holds the stale label: nothing was written for it.
        assert record_map(room.ydoc)["_label"] == "Stale label"

        # Without a usable name the document's own label is kept.
        def blank_every_name(doc: Doc[Any]) -> None:
            for _, entry in ops.list_entries(doc, "identified_by"):
                ops.set_scalar(doc, "content", " ", base=entry)

        await manager.apply_update(record_id, change(replica, blank_every_name), None)
        assert (await manager.snapshot(record_id)).jsonld["_label"] == "Stale label"


async def test_deriving_writes_nothing(db_engine: AsyncEngine) -> None:
    """Invariant 6: no crdt_updates row, no last_update_id, no Doc transaction for the label."""
    record_id, _ = await create_record(db_engine, data=bilingual_record)
    user_id = await create_user(db_engine, "Editor")
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        transactions: list[Any] = []
        subscription = room.ydoc.observe(transactions.append)
        replica = replica_of(room.ydoc)
        for number in range(3):
            state = room.ydoc.get_state()
            last_update_id = room.last_update_id
            rows = await update_count(db_engine, record_id)
            row = await draft_row(db_engine, record_id)
            seen = len(transactions)
            for _ in range(3):
                assert (await manager.snapshot(record_id)).jsonld["_label"]
                assert room.snapshot(NOTHING_KNOWN).jsonld["_label"]
            assert room.ydoc.get_state() == state
            assert room.last_update_id == last_update_id
            assert await update_count(db_engine, record_id) == rows == number
            after = await draft_row(db_engine, record_id)
            assert row is not None and after is not None
            assert (after.state, after.contributors, after.last_update_id) == (
                row.state,
                row.contributors,
                row.last_update_id,
            )
            assert len(transactions) == seen
            # One client update: exactly one row appended, one transaction.
            await manager.apply_update(record_id, change(replica, retitle(0, "x")), user_id)
            assert await update_count(db_engine, record_id) == number + 1
            assert len(transactions) == seen + 1
        room.ydoc.unobserve(subscription)


async def test_concurrent_name_edits_give_one_label_in_either_order(
    db_engine: AsyncEngine,
) -> None:
    labels = []
    for first_is_a in (True, False):
        record_id, _ = await create_record(db_engine, data=bilingual_record)
        async with manager_for(db_engine) as manager:
            room = await manager.open(record_id)
            a, b = replica_of(room.ydoc), replica_of(room.ydoc)
            from_a = change(a, retitle(0, " (A)", at=len("The Night Watch")))
            from_b = change(b, retitle(0, "B: "))
            order = (from_a, from_b) if first_is_a else (from_b, from_a)
            for update in order:
                await manager.apply_update(record_id, update, None)
            a.apply_update(from_b)
            b.apply_update(from_a)
            snapshot = await manager.snapshot(record_id)
            for replica in (a, b):
                assert snapshot.jsonld == with_derived_label(project(replica), "en", NOTHING_KNOWN)
            labels.append(snapshot.jsonld["_label"])
    assert labels == ["B: The Night Watch (A)", "B: The Night Watch (A)"]


async def test_a_room_derives_in_its_managers_label_language(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine, data=bilingual_record)
    async with manager_for(db_engine, label_language="fr") as manager:
        room = await manager.open(record_id)
        assert room.label_language == "fr"
        assert (await manager.snapshot(record_id)).jsonld["_label"] == "La Ronde de nuit"
        await manager.close(record_id, discard=False)
        # A room rebuilt from the rows gets the manager's language too.
        assert (await manager.snapshot(record_id)).jsonld["_label"] == "La Ronde de nuit"
    async with manager_for(db_engine) as manager:
        assert (await manager.snapshot(record_id)).jsonld["_label"] == "The Night Watch"


# -- issue #215: check, then persist, then apply ----------------------------------------------


@contextlib.contextmanager
def room_logs(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    """Capture what ``lae.crdt.rooms`` logs (a fresh logger: a cached one escapes capture)."""
    monkeypatch.setattr(rooms, "logger", structlog.stdlib.get_logger(rooms.__name__))
    with structlog.testing.capture_logs() as logs:
        yield logs


def events(logs: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [log for log in logs if log["event"] == name]


def sync_messages(channel: Any) -> list[bytes]:
    """The y-sync frames a ``FakeChannel`` was sent (presence frames left out)."""
    return [message for message in channel.sent if message[0] == YMessageType.SYNC]


def state_vector(doc: Doc[Any]) -> dict[int, int]:
    """The decoded state vector (its encoding does not order the clients)."""
    return decode_state_vector(doc.get_state())


def assert_in_step(room: Room) -> None:
    """Contract §3 item 4 (invariant 8), while the lock is free and the room is open."""
    assert not room.lock.locked() and not room.closed
    assert state_vector(room._shadow) == state_vector(room.ydoc)
    assert project(room._shadow) == project(room.ydoc)
    assert_regular(room.ydoc)
    assert_regular(room._shadow)


def assert_regular(doc: Doc[Any]) -> None:
    """Invariant 9: nothing pending, nothing ahead of its client's clock."""
    assert is_integrated(doc, doc.get_update())


def nest(levels: int) -> Any:
    """An edit nesting ``levels`` maps under the root property ``part``."""

    def edit(doc: Doc[Any]) -> None:
        node = record_map(doc)
        for _ in range(levels):
            node["part"] = Map()
            node = node["part"]

    return edit


async def refuse_with(
    manager: InMemoryRoomManager, record_id: UUID, update: bytes, reason: str
) -> None:
    with pytest.raises(UnprojectableUpdateError) as refused:
        await manager.apply_update(record_id, update, None)
    assert refused.value.reason == reason


async def test_a_refused_update_is_neither_persisted_nor_applied_nor_broadcast(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    persisted: list[int] = []

    class RecordingRoom(Room):
        async def _persisted(self, update_id: int) -> None:
            persisted.append(update_id)

    manager = manager_for(db_engine)
    manager.room_class = RecordingRoom
    user_id = await create_user(db_engine, "Editor")
    async with manager:
        room = await manager.open(record_id)
        peer = connection()
        serving = asyncio.create_task(manager.serve(room, peer))
        await eventually(lambda: len(peer.channel.sent) >= 2, what="sync step 1 + presence")  # type: ignore[attr-defined]
        row_before = await draft_row(db_engine, record_id)
        assert row_before is not None
        state_before, projection_before = room.ydoc.get_state(), project(room.ydoc)
        activity_before = room.last_activity
        sync_before = len(sync_messages(peer.channel))
        bad = bad_update()

        with room_logs(monkeypatch) as logs, pytest.raises(UnprojectableUpdateError) as refused:
            await manager.apply_update(record_id, bad, user_id)
        assert refused.value.reason == "LAE-PROJ-005"
        assert persisted == []
        assert await update_count(db_engine, record_id) == 0
        row_after = await draft_row(db_engine, record_id)
        assert row_after is not None
        assert (row_after.last_update_id, row_after.last_activity_at, row_after.contributors) == (
            row_before.last_update_id,
            row_before.last_activity_at,
            row_before.contributors,
        )
        assert room.ydoc.get_state() == state_before
        assert project(room.ydoc) == projection_before
        assert (room.last_update_id, room.rows, room._lineage) == (0, 0, [row_before.state])
        assert room.contributors == set() and room.last_activity == activity_before
        assert not room.closed and await manager.get(record_id) is room
        (event,) = events(logs, "update_refused")
        assert event["log_level"] == "warning"
        assert event["reason"] == "LAE-PROJ-005" and "released_pending" not in event
        assert (event["record_id"], event["user_id"]) == (str(record_id), str(user_id))
        assert event["size"] == len(bad)
        assert_in_step(room)

        # The next accepted update is the only document change the peer receives.
        good = change(replica_of(room.ydoc), add_name("Good"))
        await manager.apply_update(record_id, good, None)
        assert len(persisted) == 1
        await eventually(
            lambda: len(sync_messages(peer.channel)) > sync_before, what="the good update"
        )
        await asyncio.sleep(0.05)  # anything else queued for the peer would go out now
        received = sync_messages(peer.channel)[sync_before:]
        assert len(received) == 1 and b"[bad" not in received[0]
        peer.close(CLOSE_ROOM_CLOSED, "test")
        await serving


async def test_the_shadow_stays_in_step_with_the_document(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = load_fuzz_fixture()
    base: bytes = fixture["base"]
    not_applicable = next(c for c in fixture["cases"] if c["expect"] == "not-applicable")
    record_id = await create_draft_from_state(db_engine, base)
    first = manager_for(db_engine, retire_rows=2)
    await first.start()
    room = await first.open(record_id)
    assert_in_step(room)
    replica = replica_of(room.ydoc)

    async def accept(update: bytes) -> None:
        nonlocal room
        await first.apply_update(record_id, update, None)
        await settle(first)  # a retirement at the row bound
        room = await first.open(record_id)
        assert_in_step(room)

    async def refuse(update: bytes, reason: str) -> None:
        await refuse_with(first, record_id, update, reason)
        assert_in_step(room)

    await accept(change(replica, add_name("One")))
    statement = ops.get_path(replica, "referred_to_by.content")[0]
    assert isinstance(statement, Text)
    insert_x = change(replica, lambda d: statement.insert(0, "X"))
    insert_y = change(replica, lambda d: statement.insert(1, "Y"))  # depends on X
    with pytest.raises(IncompleteUpdateError):
        await first.apply_update(record_id, insert_y, None)  # depends on X: not stored
    assert_in_step(room)
    assert await update_count(db_engine, record_id) == 1
    await refuse(bad_update(), "LAE-PROJ-005")
    await refuse(change(replica_of(room.ydoc), nest(MAX_DOCUMENT_DEPTH)), "too-deep")
    await refuse(not_applicable["update"], "not-applicable")

    def explode(doc: Doc[Any], language: str) -> dict[str, Any]:
        raise TypeError("unexpected")

    with monkeypatch.context() as patched:
        patched.setattr(projectable, "draft_jsonld", explode)
        await refuse(change(replica_of(room.ydoc), add_name("Unlucky")), "projection-failed")
    retired = room
    await accept(insert_x)  # the second row: the room retires and compacts
    assert retired.closed and room is not retired and room.rows == 0
    assert await update_count(db_engine, record_id) == 0
    await accept(insert_y)  # complete now
    assert project(room.ydoc)["referred_to_by"][0]["content"].startswith("XY")
    await accept(change(replica, add_name("Two")))  # retires and compacts
    assert await update_count(db_engine, record_id) == 0
    await crash(first)

    async with manager_for(db_engine, retire_rows=2) as second:
        room = await second.open(record_id)
        assert_in_step(room)
        await refuse_with(second, record_id, bad_update(), "LAE-PROJ-005")
        assert_in_step(room)
        await second.apply_update(record_id, change(replica, add_name("Three")), None)
        assert_in_step(room)
        assert (await second.snapshot(record_id)).jsonld == with_derived_label(
            project(replica), "en", NOTHING_KNOWN
        )


async def test_an_update_that_fails_to_apply_is_refused_before_it_is_persisted(
    db_engine: AsyncEngine,
) -> None:
    fixture = load_fuzz_fixture()
    base: bytes = fixture["base"]

    def changes_a_copy(update: bytes) -> bool:
        doc, applied = apply_case(base, update)
        return not applied and canonical(doc.get_update()) != canonical(copy_of(base).get_update())

    case = next(
        c
        for c in fixture["cases"]
        if c["expect"] == "not-applicable" and changes_a_copy(c["update"])
    )
    record_id = await create_draft_from_state(db_engine, base)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        state, full, projection = room.ydoc.get_state(), room.ydoc.get_update(), project(room.ydoc)
        await refuse_with(manager, record_id, case["update"], "not-applicable")
        assert await update_count(db_engine, record_id) == 0
        assert (room.ydoc.get_state(), room.ydoc.get_update()) == (state, full)
        assert project(room.ydoc) == projection
        assert not room.closed and await manager.get(record_id) is room
        assert_in_step(room)
        good = change(replica_of(room.ydoc), add_name("Good"))
        await manager.apply_update(record_id, good, None)
        assert await update_rows(db_engine, record_id) == [good]


async def test_an_update_that_depends_on_a_missing_one_is_not_stored(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract §3 item 6 (amended): nothing is pending in a room, ever."""
    record_id, _ = await create_record(db_engine)
    first = manager_for(db_engine)
    await first.start()
    room = await first.open(record_id)
    snapshot = room.snapshot(NOTHING_KNOWN).jsonld
    replica = replica_of(room.ydoc)
    key = ""

    def add(doc: Doc[Any]) -> None:
        nonlocal key
        key = add_name("Second")(doc)

    dependency = change(replica, add)  # D: a new entry map E
    entry = ops.get_entry(replica, "identified_by", key)
    poisoned = change(replica, lambda d: entry.__setitem__("_order", "bad"))  # U: depends on D

    state, full = room.ydoc.get_state(), room.ydoc.get_update()
    with room_logs(monkeypatch) as logs, pytest.raises(IncompleteUpdateError):
        await first.apply_update(record_id, poisoned, None)
    assert not events(logs, "update_refused")
    assert await update_count(db_engine, record_id) == 0
    assert (room.ydoc.get_state(), room.ydoc.get_update()) == (state, full)
    assert room.snapshot(NOTHING_KNOWN).jsonld == snapshot
    assert_in_step(room)

    await first.apply_update(record_id, dependency, None)  # D on its own: harmless
    await refuse_with(first, record_id, poisoned, "LAE-PROJ-005")  # U integrates now: refused
    assert await update_rows(db_engine, record_id) == [dependency]
    assert_in_step(room)
    with_d = room.snapshot(NOTHING_KNOWN).jsonld
    assert names(with_d) == ["First name", "Second"]
    await crash(first)

    async with manager_for(db_engine) as second:
        room = await second.open(record_id)  # verified, compacted at load
        assert await update_count(db_engine, record_id) == 0
        assert room.snapshot(NOTHING_KNOWN).jsonld == with_d
        assert_in_step(room)


async def test_an_update_that_arrives_before_its_own_dependency_is_accepted_with_it(
    db_engine: AsyncEngine,
) -> None:
    """The honest reconnect through the RPC: L before the step 2 that carries O and L."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        replica, offline, live = offline_then_live(room.ydoc)
        with pytest.raises(IncompleteUpdateError):
            await manager.apply_update(record_id, live, None)
        assert await update_count(db_engine, record_id) == 0
        assert_in_step(room)
        await manager.apply_update(record_id, pycrdt.merge_updates(offline, live), None)
        assert await update_count(db_engine, record_id) == 1
        snapshot = await manager.snapshot(record_id)
        assert snapshot.jsonld == with_derived_label(project(replica), "en", NOTHING_KNOWN)
        assert names(snapshot.jsonld) == ["First name", "Live Offline"]
        assert_in_step(room)


def step_2(update: bytes) -> bytes:
    """A y-sync step 2 frame carrying ``update``."""
    return bytes([YMessageType.SYNC, 1]) + create_update_message(update)[2:]


async def test_an_incomplete_update_before_the_step_2_is_dropped_and_the_step_2_brings_it(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract §2.3 and §3 item 12: what y-websocket sends when it reconnects with edits."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        replica, offline, live = offline_then_live(room.ydoc)
        client = connection()
        serving = asyncio.create_task(manager.serve(room, client))
        await eventually(lambda: len(client.channel.sent) >= 2, what="the server's step 1")  # type: ignore[attr-defined]
        incoming = client.channel.incoming  # type: ignore[attr-defined]
        with room_logs(monkeypatch) as logs:
            incoming.put_nowait(create_update_message(live))  # L, before the step 2
            await eventually(lambda: events(logs, "update_incomplete"), what="L dropped")
        (event,) = events(logs, "update_incomplete")
        assert (event["action"], event["size"]) == ("dropped", len(live))
        assert client.close_code is None and not client.synced
        assert await update_count(db_engine, record_id) == 0
        assert_in_step(room)

        incoming.put_nowait(step_2(pycrdt.merge_updates(offline, live)))
        await eventually(lambda: client.synced, what="the step 2")
        assert await update_count(db_engine, record_id) == 1
        assert names(room.snapshot(NOTHING_KNOWN).jsonld) == ["First name", "Live Offline"]
        incoming.put_nowait(create_update_message(change(replica, add_name("Later"))))
        await eventually(lambda: room.rows == 2, what="the later edit")
        assert client.close_code is None
        assert room.snapshot(NOTHING_KNOWN).jsonld == with_derived_label(
            project(replica), "en", NOTHING_KNOWN
        )
        assert_in_step(room)
        incoming.put_nowait(None)
        await asyncio.wait_for(serving, 10)


async def test_an_incomplete_update_after_the_step_2_closes_with_resync(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        _replica, _offline, live = offline_then_live(room.ydoc)
        client, other = connection(), connection()
        tasks = [
            asyncio.create_task(manager.serve(room, client)),
            asyncio.create_task(manager.serve(room, other)),
        ]
        await eventually(lambda: len(room.connections) == 2)
        client.channel.incoming.put_nowait(step_2(EMPTY_UPDATE))  # type: ignore[attr-defined]
        await eventually(lambda: client.synced, what="the (empty) step 2")
        with room_logs(monkeypatch) as logs:
            client.channel.incoming.put_nowait(create_update_message(live))  # type: ignore[attr-defined]
            await asyncio.wait_for(tasks[0], 10)
        assert (client.close_code, client.close_reason) == (CLOSE_RESYNC, "resync")
        assert events(logs, "update_incomplete")[0]["action"] == "resync"
        assert await update_count(db_engine, record_id) == 0
        assert other.close_code is None and not room.closed
        assert await manager.get(record_id) is room
        assert_in_step(room)
        other.close(CLOSE_ROOM_CLOSED, "test")
        await asyncio.wait_for(tasks[1], 10)


async def test_an_incomplete_step_2_closes_with_4422(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        _replica, _offline, live = offline_then_live(room.ydoc)
        client = connection()
        serving = asyncio.create_task(manager.serve(room, client))
        await eventually(lambda: client in room.connections)
        with room_logs(monkeypatch) as logs:
            client.channel.incoming.put_nowait(step_2(live))  # type: ignore[attr-defined]
            await asyncio.wait_for(serving, 10)
        assert (client.close_code, client.close_reason) == (
            CLOSE_UNPROJECTABLE_UPDATE,
            "incomplete-update",
        )
        assert events(logs, "update_incomplete")[0]["action"] == "refused"
        assert await update_count(db_engine, record_id) == 0
        assert not room.closed
        assert_in_step(room)


async def test_a_draft_that_is_already_unprojectable_accepts_only_repairs(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    first = manager_for(db_engine)
    await first.start()
    await first.open(record_id)
    await crash(first)
    # As a room before #215 would have done: the bad update is persisted.
    async with sessions_of(db_engine)() as session, session.begin():
        assert await store.append_update(session, record_id, 0, bad_update(), None) is not None

    async with manager_for(db_engine) as second:
        with room_logs(monkeypatch) as logs:
            room = await second.open(record_id)
        (event,) = events(logs, "draft_unprojectable")
        assert event["log_level"] == "error"
        assert (event["record_id"], event["draft_epoch"]) == (str(record_id), 0)
        assert event["reason"] == "LAE-PROJ-005"
        with pytest.raises(ProjectionError):
            room.snapshot(NOTHING_KNOWN)
        ordinary = change(replica_of(room.ydoc), lambda d: record_map(d).update({"_label": "X"}))
        await refuse_with(second, record_id, ordinary, "LAE-PROJ-005")
        assert await update_count(db_engine, record_id) == 1
        repair = change(replica_of(room.ydoc), lambda d: record_map(d).pop("[bad"))
        await second.apply_update(record_id, repair, None)
        assert names((await second.snapshot(record_id)).jsonld) == ["First name"]
        assert_in_step(room)


async def test_writes_after_a_refusal_see_the_unchanged_document(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        first, second = change(replica, add_name("A")), change(replica, add_name("B"))
        results = await asyncio.gather(
            manager.apply_update(record_id, first, None),
            manager.apply_update(record_id, bad_update(), None),
            manager.apply_update(record_id, second, None),
            return_exceptions=True,
        )
        assert results[0] is None and results[2] is None
        assert isinstance(results[1], UnprojectableUpdateError)
        assert await update_rows(db_engine, record_id) == [first, second]
        assert names((await manager.snapshot(record_id)).jsonld) == ["First name", "A", "B"]
        assert_in_step(room)


# -- issue #215 review: a refusal always ends with a clean shadow or a closed room -------------


class Panic(BaseException):
    """Stands in for pyo3's ``PanicException``, which is a ``BaseException`` too."""


async def test_a_refusal_rebuilds_the_shadow_even_if_the_shadow_cannot_answer(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If ``is_integrated`` panics after the apply, the update is refused (fail closed) and the
    shadow is rebuilt all the same."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)

        def panic(doc: Doc[Any], update: bytes) -> bool:
            raise Panic("the document is poisoned")

        unlucky = change(replica_of(room.ydoc), add_name("Unlucky"))
        with monkeypatch.context() as patched, room_logs(monkeypatch) as logs:
            patched.setattr(rooms, "is_integrated", panic)
            with pytest.raises(IncompleteUpdateError):
                await manager.apply_update(record_id, unlucky, None)
        assert events(logs, "integration_unknown")
        assert not room.closed
        assert await update_count(db_engine, record_id) == 0
        assert_in_step(room)
        good = change(replica_of(room.ydoc), add_name("Good"))
        await manager.apply_update(record_id, good, None)
        assert names(room.snapshot(NOTHING_KNOWN).jsonld) == ["First name", "Good"]


async def test_a_shadow_that_cannot_be_rebuilt_closes_the_room(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)

        def panic(self: Room) -> None:
            raise Panic("get_update panicked")

        with monkeypatch.context() as patched:
            patched.setattr(Room, "_rebuild_shadow", panic)
            with pytest.raises(RoomFailedError):
                await manager.apply_update(record_id, bad_update(), None)
        # The shadow still holds the refused update: the room must not check with it again.
        assert room.closed
        assert await update_count(db_engine, record_id) == 0
        good = change(replica_of(room.ydoc), add_name("Good"))
        await manager.apply_update(record_id, good, None)  # a new room, rebuilt from the rows
        reopened = await manager.open(record_id)
        assert reopened is not room
        assert names(reopened.snapshot(NOTHING_KNOWN).jsonld) == ["First name", "Good"]
        assert_in_step(reopened)


async def test_a_panic_in_the_live_apply_closes_the_room(db_engine: AsyncEngine) -> None:
    """Invariant 2: a committed update that is not applied must not leave the room open."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        good = change(replica_of(room.ydoc), add_name("Good"))

        def panic(update: bytes) -> None:
            raise Panic("apply_update panicked")

        room.ydoc.apply_update = panic  # type: ignore[method-assign]
        with pytest.raises(RoomFailedError):
            await manager.apply_update(record_id, good, None)
        assert room.closed
        assert await update_rows(db_engine, record_id) == [good]
        reopened = await manager.open(record_id)
        assert reopened is not room
        assert names(reopened.snapshot(NOTHING_KNOWN).jsonld) == ["First name", "Good"]


# -- issue #215 review: updates that integrate out of order ------------------------------------
#
# yrs (pycrdt 0.14.13) integrates a struct whose own client's earlier clocks are missing as soon
# as its origins and parent are there (Yjs keeps it pending), and what it then shows depends on
# the order and grouping in which the updates were applied, not only on the set of updates. The
# first version accepted such updates, and its rebuilt shadow and compacted state were not the
# live ``Doc``. Since the review, only updates that integrate completely are accepted
# (invariant 9), and these tests pass.


def withheld_then(room: Room) -> tuple[Doc[Any], bytes]:
    """A replica whose first edit never reaches the room, and an update that waits for it."""
    replica = replica_of(room.ydoc)
    record_map(replica)["scratch"] = Text("")  # withheld: the client's clock 0
    scratch = record_map(replica)["scratch"]
    assert isinstance(scratch, Text)
    return replica, change(replica, lambda d: scratch.insert(0, "p"))


async def test_a_reload_after_compaction_shows_what_the_checks_approved(
    db_engine: AsyncEngine,
) -> None:
    """Contract §3 item 3: the document rebuilt from the rows is the one the checks approved."""
    record_id, _ = await create_record(db_engine)
    first = manager_for(db_engine)
    await first.start()
    room = await first.open(record_id)
    replica, waiting = withheld_then(room)
    _key, entry = ops.list_entries(replica, "identified_by")[0]
    reorder = change(replica, lambda d: entry.__setitem__("_order", 5.0))

    for early in (reorder, waiting):  # both come after the withheld edit: neither is stored
        with pytest.raises(IncompleteUpdateError):
            await first.apply_update(record_id, early, None)
    assert await update_count(db_engine, record_id) == 0
    assert_in_step(room)
    # What the replica's sync step 2 would carry: everything, the withheld edit included.
    await first.apply_update(record_id, replica.get_update(room.ydoc.get_state()), None)
    approved = room.snapshot(NOTHING_KNOWN).jsonld
    assert approved == with_derived_label(project(replica), "en", NOTHING_KNOWN)
    assert_in_step(room)
    await first.close(record_id, discard=False)  # the compaction at unload
    await crash(first)

    async with manager_for(db_engine) as second:
        reloaded = await second.open(record_id)
        assert projectable.refusal_reason(reloaded.ydoc, "en") is None
        assert reloaded.snapshot(NOTHING_KNOWN).jsonld == approved
        assert_in_step(reloaded)


async def test_the_shadow_rebuilt_after_a_refusal_is_the_live_document(
    db_engine: AsyncEngine,
) -> None:
    """Contract §3 item 4: after a refusal the next harmless edit is accepted."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        replica, waiting = withheld_then(room)
        key = ""

        def add(doc: Doc[Any]) -> None:
            nonlocal key
            key = add_name("Later")(doc)

        name = change(replica, add)
        content = ops.get_entry(replica, "identified_by", key)["content"]
        assert isinstance(content, Text)

        def poison(doc: Doc[Any]) -> None:
            content.insert(0, "x")  # depends on the name
            record_map(doc)["[bad"] = 1

        poisoned = change(replica, poison)
        for update in (waiting, poisoned, name):  # each waits for the withheld edit
            with pytest.raises(IncompleteUpdateError):
                await manager.apply_update(record_id, update, None)
            assert_in_step(room)
        assert await update_count(db_engine, record_id) == 0
        assert "[bad" not in record_map(room.ydoc)

        await refuse_with(manager, record_id, bad_update(), "LAE-PROJ-005")  # rebuilds the shadow
        assert_in_step(room)
        # The live document is projectable, so a harmless edit must be accepted.
        good = change(replica_of(room.ydoc), add_name("Good"))
        await manager.apply_update(record_id, good, None)
        assert names(room.snapshot(NOTHING_KNOWN).jsonld) == ["First name", "Good"]
        # The replica's whole diff, complete now, still carries "[bad": refused as a whole.
        everything = replica.get_update(room.ydoc.get_state())
        await refuse_with(manager, record_id, everything, "LAE-PROJ-005")
        assert_in_step(room)


# -- contract 1.8c (issue #226): one lineage ----------------------------------------------------


class HeldRoom(Room):
    """A room whose compaction at unload waits between its verification and its transaction."""

    held: asyncio.Event
    proceed: asyncio.Event

    async def _compaction_verified(self) -> None:
        type(self).held.set()
        await type(self).proceed.wait()


def held_room_class() -> type[HeldRoom]:
    """A fresh ``HeldRoom`` subclass with its own events."""

    class Held(HeldRoom):
        held = asyncio.Event()
        proceed = asyncio.Event()

    return Held


def test_compaction_differs_names_what_differs() -> None:
    """Contract 1.8c §2.3: each outcome, first match wins; it never raises."""
    honest = copy_of(load_fuzz_fixture()["base"])
    ops.add_node(honest, "identified_by", {"type": "Name", "content": "Second"})
    assert rooms.compaction_differs(honest, honest.get_update()) is None

    larger = replica_of(honest)  # another client set: the state vectors differ
    record_map(larger)["dimension"] = "more"
    assert rooms.compaction_differs(honest, larger.get_update()) == "state"

    typed: Doc[Any] = Doc()
    text = typed.get("t", type=Text)
    parts: list[bytes] = []
    typed.observe(lambda event: parts.append(event.update))
    text += "a"
    text += "b"
    assert rooms.compaction_differs(honest, parts[1]) == "irregular"  # "b" waits for "a"

    unprojectable = replica_of(honest)
    unprojectable.apply_update(bad_update())
    assert rooms.compaction_differs(unprojectable, unprojectable.get_update()) == "unprojectable"

    assert rooms.compaction_differs(honest, b"not an update") == "error"


async def test_a_new_draft_is_built_from_its_stored_state(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 1.8c §2.2: never the ``Doc`` that ``hydrate`` returned."""
    hydrated: list[Doc[Any]] = []
    real_hydrate = rooms.hydrate

    def recording(data: dict[str, Any], uri: str) -> Doc[Any]:
        doc = real_hydrate(data, uri)
        hydrated.append(doc)
        return doc

    monkeypatch.setattr(rooms, "hydrate", recording)
    record_id, _ = await create_record(db_engine)
    reverted_id, reverted_uri = await create_record(db_engine)
    broken_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        row = await draft_row(db_engine, record_id)
        assert row is not None and len(hydrated) == 1
        assert room.ydoc is not hydrated[0]
        assert room._lineage == [row.state] and (room.rows, room.row_bytes) == (0, 0)
        assert room.compactable and project(room.ydoc) == project(hydrated[0])
        await assert_one_lineage(room, db_engine)

        content = sample_record(reverted_uri)  # the revert path (Step 1.14)
        content["identified_by"][0]["content"] = "Reverted name"
        reverted = await manager.open(reverted_id, content=content)
        row = await draft_row(db_engine, reverted_id)
        assert row is not None and reverted.ydoc is not hydrated[-1]
        assert reverted._lineage == [row.state]
        assert project(reverted.ydoc) == project(hydrated[-1])
        assert names(reverted.snapshot(NOTHING_KNOWN).jsonld) == ["Reverted name"]
        await assert_one_lineage(reverted, db_engine)

        real_replay = rooms.replay
        calls = 0

        def skewed(parts: Any) -> Doc[Any]:
            nonlocal calls
            calls += 1
            doc = real_replay(parts)
            if calls == 1:
                record_map(doc)["dimension"] = "not what hydrate made"
            return doc

        monkeypatch.setattr(rooms, "replay", skewed)
        with room_logs(monkeypatch) as logs, pytest.raises(RoomFailedError):
            await manager.open(broken_id)
        (event,) = events(logs, "hydration_not_replayable")
        assert event["log_level"] == "error" and event["record_id"] == str(broken_id)
        assert await draft_row(db_engine, broken_id) is None
        assert not await manager.is_open(broken_id)


async def test_the_document_the_shadow_and_the_rows_are_one_lineage(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 1.8c §3 item 1 after every step: accepted, refused, incomplete and crafted
    updates, a retirement, a crash and a reload."""
    fixture = load_fuzz_fixture()
    not_applicable = next(c for c in fixture["cases"] if c["expect"] == "not-applicable")
    record_id = await create_draft_from_state(db_engine, fixture["base"])
    first = manager_for(db_engine, retire_rows=6)
    await first.start()
    manager = first
    room = await first.open(record_id)
    await assert_one_lineage(room, db_engine)
    replica = replica_of(room.ydoc)

    async def step() -> None:
        nonlocal room
        await settle(manager)
        room = await manager.open(record_id)
        await assert_one_lineage(room, db_engine)

    async def accept(update: bytes) -> None:
        await manager.apply_update(record_id, update, None)
        await step()

    async def refuse(update: bytes, reason: str) -> None:
        await refuse_with(manager, record_id, update, reason)
        await step()

    key = ""

    def add(doc: Doc[Any]) -> None:
        nonlocal key
        key = add_name("One")(doc)

    await accept(change(replica, add))
    statement = ops.get_path(replica, "referred_to_by.content")[0]
    assert isinstance(statement, Text)
    await accept(change(replica, lambda d: statement.insert(0, "X")))
    await accept(
        change(replica, lambda d: ops.get_entry(d, "identified_by", key).update({"_order": -3.5}))
    )
    await accept(change(replica, lambda d: ops.remove_entry(d, "identified_by", key)))
    await refuse(bad_update(), "LAE-PROJ-005")
    await refuse(change(replica_of(room.ydoc), nest(MAX_DOCUMENT_DEPTH)), "too-deep")
    await refuse(not_applicable["update"], "not-applicable")

    def explode(doc: Doc[Any], language: str) -> dict[str, Any]:
        raise TypeError("unexpected")

    with monkeypatch.context() as patched:
        patched.setattr(projectable, "draft_jsonld", explode)
        await refuse(change(replica_of(room.ydoc), add_name("Unlucky")), "projection-failed")
    _offline_replica, _offline, live = offline_then_live(room.ydoc)
    with pytest.raises(IncompleteUpdateError):
        await manager.apply_update(record_id, live, None)
    await step()

    retired = room
    await accept(change(replica, add_name("Five")))
    await accept(change(replica, add_name("Six")))  # the sixth row: retired, compacted
    assert retired.closed and room is not retired and room.rows == 0
    assert await update_count(db_engine, record_id) == 0

    order_item = await reorder_first_name(manager, record_id, room)
    await step()
    await accept(order_between_itself(order_item))
    item = root_item("dimension", STRING_OK)
    await accept(crafted_update(section(HOSTILE_CLIENT + 1, 0, item, item)))
    await refuse(bad_update(), "LAE-PROJ-005")  # the shadow is replayed after a crafted row
    harmless: Doc[Any] = Doc()
    record_map(harmless)["note_marker"] = "after"
    await accept(harmless.get_update())
    approved = room.snapshot(NOTHING_KNOWN).jsonld

    await crash(first)
    second = manager_for(db_engine)
    await second.start()
    manager = second
    room = await second.open(record_id)  # compaction refused at load: crafted rows
    assert not room.compactable and room.snapshot(NOTHING_KNOWN).jsonld == approved
    await assert_one_lineage(room, db_engine)
    await refuse(bad_update(), "LAE-PROJ-005")
    # Not a replica of ``get_update()``: for this draft that is the other document (#215 item 9).
    later: Doc[Any] = Doc()
    record_map(later)["note_marker"] = "after the reload"
    await accept(later.get_update())
    await second.stop()


def statement_inserts(room: Room, count: int, *, size: int = 1) -> list[bytes]:
    """``count`` updates, each inserting ``size`` characters at the start of the statement."""
    replica = replica_of(room.ydoc)
    statement = ops.get_path(replica, "referred_to_by.content")[0]
    assert isinstance(statement, Text)
    return [change(replica, lambda d: statement.insert(0, "x" * size)) for _ in range(count)]


class Counting:
    """Wraps a function and counts its calls."""

    def __init__(self, function: Any) -> None:
        self.function = function
        self.calls = 0

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        return self.function(*args, **kwargs)


async def test_no_compaction_happens_while_a_room_is_live(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    compactions = Counting(store.compact)
    monkeypatch.setattr(store, "compact", compactions)
    async with manager_for(db_engine, retire_rows=10_000) as manager:
        room = await manager.open(record_id)
        initial = await draft_row(db_engine, record_id)
        assert initial is not None
        for update in statement_inserts(room, 1000):
            await room.write(update, None)
        row = await draft_row(db_engine, record_id)
        assert row is not None and row.state == initial.state
        assert await update_count(db_engine, record_id) == 1000
        assert compactions.calls == 0 and room.rows == 1000 and not room.retiring
        expected = room.ydoc.get_update()
        await manager.close(record_id, discard=False)
        assert compactions.calls == 1
        assert await update_count(db_engine, record_id) == 0
        row = await draft_row(db_engine, record_id)
        assert row is not None and row.state == expected


async def test_a_load_compacts_only_what_it_has_verified_and_in_its_own_transaction(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    real_compact = store.compact
    locked: list[bool] = []

    async def compact_while_the_draft_is_locked(
        session: AsyncSession, *args: Any, **kw: Any
    ) -> bool:
        # The load's transaction holds the draft row FOR UPDATE: another one cannot take it.
        async with AsyncSession(db_engine) as other, other.begin():
            try:
                await other.execute(
                    text("SELECT 1 FROM crdt_drafts WHERE record_id = :id FOR UPDATE NOWAIT"),
                    {"id": record_id},
                )
            except DBAPIError:
                locked.append(True)
            else:
                locked.append(False)
        return await real_compact(session, *args, **kw)

    async def write_then_crash(*contents: str) -> dict[str, Any]:
        manager = manager_for(db_engine)
        await manager.start()
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        for content in contents:
            await room.write(change(replica, add_name(content)), None)
        snapshot = room.snapshot(NOTHING_KNOWN).jsonld
        await crash(manager)
        return snapshot

    before = await write_then_crash("A", "B", "C")
    stored = await draft_row(db_engine, record_id)
    assert stored is not None and await update_count(db_engine, record_id) == 3
    monkeypatch.setattr(store, "compact", compact_while_the_draft_is_locked)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        assert locked == [True]
        assert await update_count(db_engine, record_id) == 0
        row = await draft_row(db_engine, record_id)
        assert row is not None and row.state != stored.state
        assert row.last_update_id == stored.last_update_id  # the draft's version is kept
        assert room._lineage == [row.state] and room.rows == 0 and room.compactable
        assert room.snapshot(NOTHING_KNOWN).jsonld == before
        await assert_one_lineage(room, db_engine)
        await crash(manager)

    before = await write_then_crash("D", "E")
    stored = await draft_row(db_engine, record_id)
    rows = await update_rows(db_engine, record_id)
    failures = 0

    async def fails_once(session: AsyncSession, *args: Any, **kw: Any) -> bool:
        nonlocal failures
        if failures == 0:
            failures += 1
            raise OSError("connection lost")
        return await real_compact(session, *args, **kw)

    monkeypatch.setattr(store, "compact", fails_once)
    async with manager_for(db_engine) as manager:
        with room_logs(monkeypatch) as logs, pytest.raises(RoomFailedError):
            await manager.open(record_id)
        assert events(logs, "compaction_failed")
        assert not await manager.is_open(record_id) and record_id not in manager._rooms
        after = await draft_row(db_engine, record_id)
        assert stored is not None and after is not None and after.state == stored.state
        assert await update_rows(db_engine, record_id) == rows
        room = await manager.open(record_id)  # the next open succeeds
        assert await update_count(db_engine, record_id) == 0
        assert room.snapshot(NOTHING_KNOWN).jsonld == before
        await crash(manager)

    before = await write_then_crash("F")
    stored = await draft_row(db_engine, record_id)
    rows = await update_rows(db_engine, record_id)
    monkeypatch.setattr(store, "compact", real_compact)
    monkeypatch.setattr(rooms, "compaction_differs", lambda replayed, candidate: "projection")
    async with manager_for(db_engine) as manager:
        with room_logs(monkeypatch) as logs:
            room = await manager.open(record_id)
        (event,) = events(logs, "compaction_refused")
        assert (event["differs"], event["when"], event["rows"]) == ("projection", "load", 1)
        assert not room.compactable and room.rows == 1 and not room.frozen
        assert await update_rows(db_engine, record_id) == rows
        after = await draft_row(db_engine, record_id)
        assert stored is not None and after is not None and after.state == stored.state
        assert room._lineage == [stored.state, *rows]
        assert room.snapshot(NOTHING_KNOWN).jsonld == before
        await assert_one_lineage(room, db_engine)


async def test_an_accepted_write_costs_no_more_than_before(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 1.8c §5, deterministic part: the statements of ``append_update``, no replay,
    no compaction, no ``Doc`` built, one ``get_update()`` (of the shadow: ``Room._encodable``,
    issue #345); the lineage grows by the bytes."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        updates = statement_inserts(room, 300)
        statements: list[str] = []

        def listener(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
            statements.append(statement)

        replays = Counting(rooms.replay)
        compactions = Counting(store.compact)
        docs = Counting(rooms.Doc)
        real_get_update = pycrdt.Doc.get_update
        encoded: list[Any] = []

        def get_update(doc: Any, *args: Any) -> bytes:
            encoded.append(doc)
            return real_get_update(doc, *args)

        monkeypatch.setattr(rooms, "replay", replays)
        monkeypatch.setattr(store, "compact", compactions)
        monkeypatch.setattr(rooms, "Doc", docs)
        monkeypatch.setattr(pycrdt.Doc, "get_update", get_update)
        sqlalchemy.event.listen(db_engine.sync_engine, "before_cursor_execute", listener)
        try:
            per_write = []
            for update in updates:
                before = len(statements)
                await room.write(update, None)
                per_write.append(len(statements) - before)
        finally:
            sqlalchemy.event.remove(db_engine.sync_engine, "before_cursor_execute", listener)
            monkeypatch.undo()
        assert per_write[0] >= 2 and set(per_write) == {per_write[0]}
        assert (replays.calls, compactions.calls, docs.calls) == (0, 0, 0)
        assert len(encoded) == 300 and all(doc is room._shadow for doc in encoded)
        assert room._lineage[1:] == updates
        assert (room.rows, room.row_bytes) == (300, sum(len(update) for update in updates))
        await assert_one_lineage(room, db_engine)


async def test_a_room_at_the_row_bound_retires_with_1012_and_compacts(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    held = held_room_class()
    manager = manager_for(db_engine, retire_rows=5)
    manager.room_class = held
    async with manager:
        room = await manager.open(record_id)
        sockets = [connection(), connection()]
        serving = [asyncio.create_task(manager.serve(room, s)) for s in sockets]
        await eventually(lambda: len(room.connections) == 2)
        replica = replica_of(room.ydoc)
        with room_logs(monkeypatch) as logs:
            for number in range(4):
                await manager.apply_update(record_id, change(replica, add_name(f"N{number}")), None)
                assert not room.retiring
            fifth = await room.write(change(replica, add_name("N4")), None)  # returns normally
            assert fifth == room.last_update_id and room.retiring and not room.closed
            await held.held.wait()  # verified, not yet written
            uncompacted = await draft_row(db_engine, record_id)
            candidate = room.ydoc.get_update()
            late = change(replica, add_name("Late"))
            writing = asyncio.create_task(manager.apply_update(record_id, late, None))
            await asyncio.sleep(0)
            assert not writing.done()
            held.proceed.set()
            await writing
            await asyncio.gather(*serving)
            await settle(manager)
        for socket in sockets:
            assert (socket.close_code, socket.close_reason) == (CLOSE_ROOM_CLOSED, "room-closed")
        (event,) = events(logs, "room_retiring")
        assert event["log_level"] == "info" and event["compactable"] is True
        assert (event["rows"], event["record_id"]) == (5, str(record_id))
        assert room.closed and await manager.get(record_id) is not room
        row = await draft_row(db_engine, record_id)
        assert row is not None and uncompacted is not None and row.state == candidate
        assert row.last_activity_at > uncompacted.last_activity_at  # the late write, not ...
        assert await update_rows(db_engine, record_id) == [late]  # ... the compaction
        current = await manager.get(record_id)
        assert current is not None and names(current.snapshot(NOTHING_KNOWN).jsonld)[-1] == "Late"
        await assert_one_lineage(current, db_engine)

    # A bound in bytes; and the compaction leaves the draft's version and activity alone.
    record_id, _ = await create_record(db_engine)
    held = held_room_class()
    manager = manager_for(db_engine, retire_bytes=1_000)
    manager.room_class = held
    async with manager:
        room = await manager.open(record_id)
        (big,) = statement_inserts(room, 1, size=2_000)
        assert len(big) > 2_000
        await room.write(big, None)
        assert room.retiring and room.rows == 1
        await held.held.wait()
        uncompacted = await draft_row(db_engine, record_id)
        held.proceed.set()
        await settle(manager)
        assert room.closed
        row = await draft_row(db_engine, record_id)
        assert row is not None and uncompacted is not None
        assert await update_count(db_engine, record_id) == 0 and row.state != uncompacted.state
        assert (row.last_update_id, row.last_activity_at) == (
            uncompacted.last_update_id,
            uncompacted.last_activity_at,
        )


async def test_an_open_during_a_retirement_waits_and_loads_the_compacted_lineage(
    db_engine: AsyncEngine,
) -> None:
    record_id, _ = await create_record(db_engine)
    held = held_room_class()
    manager = manager_for(db_engine)
    manager.room_class = held
    async with manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        for content in ("A", "B"):
            await room.write(change(replica, add_name(content)), None)
        closing = asyncio.create_task(manager.close(record_id, discard=False))
        await held.held.wait()  # between the verification and the commit
        opening = asyncio.create_task(manager.open(record_id))
        await asyncio.sleep(0)
        assert not opening.done()
        lock, users = manager._locks[record_id]
        assert lock.locked() and users == 2  # the open waits for the record lock
        assert await update_count(db_engine, record_id) == 2
        held.proceed.set()
        await closing
        reopened = await opening
        row = await draft_row(db_engine, record_id)
        assert row is not None and reopened is not room
        assert reopened._lineage == [row.state] and reopened.rows == 0
        assert await update_count(db_engine, record_id) == 0
        assert names(reopened.snapshot(NOTHING_KNOWN).jsonld) == ["First name", "A", "B"]
        await assert_one_lineage(reopened, db_engine)


@pytest.mark.parametrize("unload", ["bound", "stop"])
async def test_an_open_waits_for_every_unload_compaction(
    db_engine: AsyncEngine, unload: str
) -> None:
    """Contract 1.8c §2.4: the retirement at the row bound and ``stop`` compact under the record
    lock too, so an ``open`` waits for the commit and loads the compacted lineage (added by the
    review of PR #308: without the lock in either place no other test failed)."""
    record_id, _ = await create_record(db_engine)
    held = held_room_class()
    manager = manager_for(db_engine, retire_rows=2 if unload == "bound" else 5_000)
    manager.room_class = held
    await manager.start()
    try:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        for content in ("A", "B"):  # the second write reaches the bound of the "bound" case
            await room.write(change(replica, add_name(content)), None)
        stopping = asyncio.create_task(manager.stop()) if unload == "stop" else None
        await held.held.wait()  # between the verification and the commit
        opening = asyncio.create_task(manager.open(record_id))
        await asyncio.sleep(0)
        assert not opening.done()
        lock, users = manager._locks[record_id]
        assert lock.locked() and users == 2  # the unload holds the record lock; the open waits
        assert await update_count(db_engine, record_id) == 2
        assert not opening.done()
        held.proceed.set()
        if stopping is not None:
            await stopping
            with pytest.raises(RoomFailedError):  # a manager that stops opens no room (#363)
                await opening
            await manager.start()
            opening = asyncio.create_task(manager.open(record_id))
        reopened = await opening
        await settle(manager)
        row = await draft_row(db_engine, record_id)
        assert row is not None and room.closed and reopened is not room
        assert reopened._lineage == [row.state] and reopened.rows == 0
        assert await update_count(db_engine, record_id) == 0
        assert names(reopened.snapshot(NOTHING_KNOWN).jsonld) == ["First name", "A", "B"]
        await assert_one_lineage(reopened, db_engine)
    finally:
        held.proceed.set()
        await manager.stop()


async def test_the_lineage_grows_only_after_the_apply(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 1.8c §3 item 3: the lineage is appended after the ``Doc`` applied the update, not
    before the persist, and not when the persist fails (added by the review of PR #308)."""
    record_id, _ = await create_record(db_engine)
    seen: list[tuple[int, int, int]] = []

    class Watching(Room):
        async def _persisted(self, update_id: int) -> None:  # committed, not yet applied
            seen.append((len(self._lineage), self.rows, self.row_bytes))

    manager = manager_for(db_engine)
    manager.room_class = Watching
    async with manager:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        first = change(replica, add_name("A"))
        await room.write(first, None)
        assert seen == [(1, 0, 0)]  # at the commit the lineage is still the Doc's: the state
        assert room._lineage[1:] == [first] and (room.rows, room.row_bytes) == (1, len(first))

        async def failing(*args: Any, **kwargs: Any) -> int:
            raise OSError("database unreachable")

        lineage = list(room._lineage)
        monkeypatch.setattr(store, "append_updates", failing)
        with pytest.raises(RoomFailedError):
            await room.write(change(replica, add_name("Lost")), None)
        monkeypatch.undo()
        assert room.closed and room._lineage == lineage
        assert (room.rows, room.row_bytes) == (1, len(first))


async def test_a_frozen_draft_whose_row_is_pending_is_never_compacted(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 1.8c §2.4 step 1, 1.8b §3 item 13: a frozen draft stops before the compaction.

    Here the verification would not save it: ``get_update()`` leaves a pending struct out, so the
    candidate replays to the same state vector and projection, and writing it would delete the
    row that holds the pending edit (added by the review of PR #308: compacting a frozen draft
    at load failed no other test)."""
    record_id, _ = await create_record(db_engine)
    first = manager_for(db_engine)
    await first.start()
    _replica, _offline, live = offline_then_live((await first.open(record_id)).ydoc)
    await crash(first)
    await append_rows(db_engine, record_id, live)  # O never came: L waits for it for good
    before = await draft_row(db_engine, record_id)
    assert before is not None

    async with manager_for(db_engine) as second:
        with room_logs(monkeypatch) as logs:
            room = await second.open(record_id)
        assert room.frozen
        assert [event["reason"] for event in events(logs, "draft_frozen")] == ["irregular"]
        assert not events(logs, "compaction_refused")  # not even tried
        assert rooms.compaction_differs(room.ydoc, room.ydoc.get_update()) is None
        for _ in range(2):  # after the load, and after the unload
            assert await update_rows(db_engine, record_id) == [live]
            after = await draft_row(db_engine, record_id)
            assert after is not None and after.state == before.state
            await second.close(record_id, discard=False)


async def test_a_stored_row_that_no_longer_applies_freezes_the_draft(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 1.8c §10.1 item 3: a lineage with a row that raises cannot be replayed again (the
    shadow's replay would raise), and one without it is not the calls that built the document. So
    the draft is frozen, and the row is kept (added by the review of PR #308: serving such a
    draft without the row, and compacting the row away, failed no other test)."""
    fixture = load_fuzz_fixture()
    not_applicable = next(c for c in fixture["cases"] if c["expect"] == "not-applicable")
    record_id = await create_draft_from_state(db_engine, fixture["base"])
    good: Doc[Any] = Doc()
    record_map(good)["dimension"] = "kept"
    rows = [good.get_update(), not_applicable["update"]]
    with pytest.raises(RuntimeError, match="Cannot apply update"):
        rooms.replay([fixture["base"], *rows])
    await append_rows(db_engine, record_id, *rows)

    async with manager_for(db_engine) as manager:
        with room_logs(monkeypatch) as logs:
            room = await manager.open(record_id)
        assert len(events(logs, "update_not_replayed")) == 1
        assert [event["reason"] for event in events(logs, "draft_frozen")] == ["irregular"]
        assert room.frozen and not events(logs, "compaction_refused")
        assert await update_rows(db_engine, record_id) == rows
        with pytest.raises(FrozenDraftError):
            await manager.apply_update(record_id, good.get_update(), None)
        await manager.close(record_id, discard=False)
        assert await update_rows(db_engine, record_id) == rows


async def test_an_abandoned_manager_compacts_nothing_at_the_row_bound(
    db_engine: AsyncEngine,
) -> None:
    """ADR-0027 item 9, contract 1.8c §4: a process that lost its instance lock abandons its
    rooms without compacting. A retirement at the row bound (or an eviction) that runs after
    ``abandon`` began must not compact either (added by the review of PR #308)."""
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine, retire_rows=2)
    await manager.start()
    try:
        room = await manager.open(record_id)
        replica = replica_of(room.ydoc)
        first = change(replica, add_name("A"))
        await room.write(first, None)
        before = await draft_row(db_engine, record_id)
        manager._abandoned = True  # abandon() has begun; this room is not retired yet
        second = change(replica, add_name("B"))
        await room.write(second, None)  # reaches the bound: the retirement is scheduled
        await settle(manager)
        assert room.closed and await manager.get(record_id) is None
        assert await update_rows(db_engine, record_id) == [first, second]
        after = await draft_row(db_engine, record_id)
        assert before is not None and after is not None and after.state == before.state
    finally:
        await manager.abandon()
        await manager.stop()
