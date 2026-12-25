"""Batched room writes (issue #179, contract 1.8d §6 tests 1 to 26; rooms invariant 12).

Interleavings are forced, never slept for. In a *held room* the first write waits in ``_persisted``
(committed, not applied) behind a ``Gate``, so that what is enqueued meanwhile forms the next
batch; ``GatedAppend`` holds a batch around its statement instead (checked, not committed).
"""

from __future__ import annotations

import asyncio
import gc
import traceback
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from uuid import UUID

import pycrdt
import pytest
import sqlalchemy
from pycrdt import Doc, YMessageType, YSyncMessageType, create_sync_message, create_update_message
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine
from uuid_utils.compat import uuid7

from lae.crdt import rooms, store
from lae.crdt.protocol import EMPTY_UPDATE, encode_awareness
from lae.crdt.rooms import (
    CLOSE_EJECTED,
    CLOSE_INTERNAL_ERROR,
    CLOSE_PROTOCOL_ERROR,
    CLOSE_RESYNC,
    CLOSE_ROOM_CLOSED,
    CLOSE_STALE_EPOCH,
    CLOSE_UNPROJECTABLE_UPDATE,
    Connection,
    DraftSupersededError,
    FirstEdit,
    IncompleteUpdateError,
    InMemoryRoomManager,
    Room,
    RoomClosedError,
    RoomError,
    RoomFailedError,
    UnprojectableUpdateError,
)
from lae.db.models import CrdtUpdate
from lae.projection import project
from lae.projection.project import record_map
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.auth.conftest import create_token, create_user
from tests.crdt.helpers import (
    YClient,
    assert_one_lineage,
    bad_update,
    change,
    crdt_settings,
    create_draft_from_state,
    create_record,
    draft_row,
    eventually,
    load_fuzz_fixture,
    replica_of,
    running_server,
    sessions_of,
    settle,
    update_count,
    update_rows,
)
from tests.crdt.test_rooms import (
    Counting,
    FakeChannel,
    Panic,
    add_name,
    connection,
    events,
    make_idle,
    manager_for,
    names,
    nest,
    offline_then_live,
    publish_behind_the_room,
    room_logs,
    statement_inserts,
    step_2,
    sync_messages,
)

GATE_SECONDS = 10.0


@pytest.fixture(autouse=True)
def checks_take_no_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Freeze the clock that times the checks: what a batch holds must not depend on how fast the
    machine is (``BATCH_CHECK_SECONDS``). The test of that limit sets a clock of its own."""
    monkeypatch.setattr(rooms, "_clock", lambda: 0.0)


class Gate:
    """Where a test holds the writer: ``reached`` when it arrives, ``proceed`` lets it go on.

    Both waits end after ``GATE_SECONDS``, so that a test that fails while it holds the writer
    fails instead of hanging in the manager's shutdown.
    """

    def __init__(self) -> None:
        self.reached = asyncio.Event()
        self.proceed = asyncio.Event()

    async def __call__(self) -> None:
        self.reached.set()
        await asyncio.wait_for(self.proceed.wait(), GATE_SECONDS)

    async def arrived(self) -> None:
        """Wait until the writer is held here."""
        await asyncio.wait_for(self.reached.wait(), GATE_SECONDS)


def holding(manager: InMemoryRoomManager, *batches: int) -> list[Gate]:
    """Make the rooms of ``manager`` hold the given batches (from 1) in ``_persisted``."""
    gates = {number: Gate() for number in batches}

    class Held(Room):
        async def _persisted(self, update_id: int) -> None:
            number = self.__dict__["persisted"] = self.__dict__.get("persisted", 0) + 1
            if number in gates:
                await gates[number]()

    manager.room_class = Held
    return list(gates.values())


class GatedAppend:
    """Replaces ``store.append_updates``: records the size of every batch and, for the given
    batch numbers (from 1), waits before the statements (``before``) or between them and the
    commit (``after``), or raises (``fail``), or commits elsewhere and then raises (``lost``)."""

    def __init__(self, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, **steps: int) -> None:
        self.real = store.append_updates
        self.engine = engine
        self.steps = steps
        self.gate = Gate()
        self.batches: list[list[bytes]] = []
        monkeypatch.setattr(store, "append_updates", self)

    @property
    def sizes(self) -> list[int]:
        return [len(batch) for batch in self.batches]

    async def __call__(self, session: Any, *args: Any) -> list[int] | None:
        self.batches.append(list(args[2]))
        number = len(self.batches)
        if self.steps.get("before") == number:
            await self.gate()
        if self.steps.get("fail") == number:
            raise OSError("database unreachable")
        if self.steps.get("lost") == number:
            async with sessions_of(self.engine)() as other, other.begin():
                await self.real(other, *args)
            raise OSError("connection lost after the commit")
        ids = await self.real(session, *args)
        if self.steps.get("after") == number:
            await self.gate()
        return ids


class Author:
    """One user's replica and its updates, each depending on the ones before it."""

    def __init__(self, room: Room, name: str, user_id: UUID | None = None) -> None:
        self.replica = replica_of(room.ydoc)
        self.name = name
        self.user_id = user_id or uuid7()
        self.count = 0

    def update(self) -> bytes:
        self.count += 1
        return change(self.replica, add_name(f"{self.name}{self.count}"))

    def updates(self, count: int) -> list[bytes]:
        return [self.update() for _ in range(count)]


Write = asyncio.Task[int]


async def enqueue(room: Room, *writes: tuple[bytes, UUID | None]) -> list[Write]:
    """Start one ``Room.write`` per pair, in order; returns once all are in the queue."""
    tasks = [asyncio.create_task(room.write(update, user_id)) for update, user_id in writes]
    waiting = len(room.unsettled())
    await asyncio.sleep(0)
    assert len(room.unsettled()) == waiting + len(writes)
    return tasks


async def hold_first(room: Room, gate: Gate) -> Write:
    """Write one update (user ``None``) and wait until its batch is held."""
    (first,) = await enqueue(room, (Author(room, "held").update(), None))
    await gate.arrived()
    return first


async def outcomes(tasks: list[Write]) -> list[int | BaseException]:
    return await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 20)


async def rows_with_ids(engine: AsyncEngine, record_id: UUID) -> list[tuple[int, bytes]]:
    async with sessions_of(engine)() as session:
        found = await session.execute(
            select(CrdtUpdate.id, CrdtUpdate.update)
            .where(CrdtUpdate.record_id == record_id)
            .order_by(CrdtUpdate.id)
        )
        return [(row[0], bytes(row[1])) for row in found]


def feed(socket: Connection, *frames: bytes | None) -> None:
    channel = socket.channel
    assert isinstance(channel, FakeChannel)
    for frame in frames:
        channel.incoming.put_nowait(frame)


def frames_of(updates: list[bytes]) -> list[bytes]:
    return [create_update_message(update) for update in updates]


def steps_2(socket: Connection) -> list[bytes]:
    """The answers to a sync step 1 that the socket was sent."""
    return [m for m in sync_messages(socket.channel) if m[1] == YSyncMessageType.SYNC_STEP2]


@asynccontextmanager
async def serving(
    manager: InMemoryRoomManager, room: Room, *sockets: Connection, synced: bool = True
) -> AsyncIterator[list[asyncio.Task[None]]]:
    """Serve ``sockets`` in ``room``, past their (empty) sync step 2 unless not ``synced``."""
    tasks = [asyncio.create_task(manager.serve(room, socket)) for socket in sockets]
    await eventually(lambda: all(s in room.connections for s in sockets), what="joined")
    if synced:
        for socket in sockets:
            feed(socket, step_2(EMPTY_UPDATE))
        await eventually(lambda: all(s.synced for s in sockets), what="synced")
    try:
        yield tasks
    finally:
        for socket in sockets:
            socket.close(CLOSE_ROOM_CLOSED, "test over")
        await asyncio.wait_for(asyncio.gather(*tasks), 20)


async def loop_turns(count: int = 20) -> None:
    """Let everything that can run without I/O run."""
    for _ in range(count):
        await asyncio.sleep(0)


# -- 1 to 4: one transaction, one statement ----------------------------------------------------


async def test_waiting_updates_are_written_in_one_transaction(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        first = await hold_first(room, gate)
        author = Author(room, "N")
        updates = author.updates(50)
        tasks = await enqueue(room, *((update, author.user_id) for update in updates))
        statements: list[str] = []
        commits: list[object] = []

        def on_statement(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
            statements.append(statement)

        def on_commit(conn: Any) -> None:
            commits.append(conn)

        sync_engine = db_engine.sync_engine
        sqlalchemy.event.listen(sync_engine, "before_cursor_execute", on_statement)
        sqlalchemy.event.listen(sync_engine, "commit", on_commit)
        try:
            gate.proceed.set()
            ids = await outcomes([first, *tasks])
        finally:
            sqlalchemy.event.remove(sync_engine, "before_cursor_execute", on_statement)
            sqlalchemy.event.remove(sync_engine, "commit", on_commit)
        assert len(commits) == 1  # the held batch had committed before
        assert len(statements) == 2, statements
        assert ids == sorted(set(ids))  # type: ignore[type-var]
        rows = await rows_with_ids(db_engine, record_id)
        assert rows[1:] == list(zip(ids[1:], updates, strict=True))
        assert ids[0] == rows[0][0] and room.last_update_id == ids[-1]
        row = await draft_row(db_engine, record_id)
        assert row is not None and row.last_update_id == ids[-1]
        assert row.contributors == [author.user_id] and room.contributors == {author.user_id}
        assert (room.counters.updates_written, room.counters.batches_written) == (51, 2)
        assert manager.counters is room.counters and manager.backlog() == (0, 0.0)
        await assert_one_lineage(room, db_engine)


async def test_a_lone_update_is_a_batch_of_one(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        appended = GatedAppend(db_engine, monkeypatch)
        slept: list[float] = []
        timers: list[str] = []
        real_sleep = asyncio.sleep
        loop = asyncio.get_running_loop()
        real_call_at = loop.call_at

        async def sleep(delay: float, *args: Any) -> Any:
            slept.append(delay)
            return await real_sleep(delay, *args)

        def call_at(*args: Any, **kwargs: Any) -> Any:  # call_later ends here too
            frames = [f for f in traceback.extract_stack()[:-1] if "/asyncio/" not in f.filename]
            if frames[-1].filename == rooms.__file__:  # not the database driver's timeouts
                timers.append(frames[-1].name)
            return real_call_at(*args, **kwargs)

        monkeypatch.setattr(asyncio, "sleep", sleep)
        monkeypatch.setattr(loop, "call_at", call_at, raising=False)
        for update in Author(room, "N").updates(10):
            await room.write(update, None)
            assert not room.unsettled()
        monkeypatch.undo()
        assert appended.sizes == [1] * 10
        assert set(slept) <= {0} and timers == []
        await eventually(lambda: room._writer is None, what="no writer while nothing waits")


async def test_nothing_of_a_batch_is_applied_or_sent_before_its_commit(
    db_engine: AsyncEngine,
) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    first_gate, second_gate = holding(manager, 1, 2)
    async with manager:
        room = await manager.open(record_id)
        peer = connection()
        async with serving(manager, room, peer):
            first = await hold_first(room, first_gate)
            author = Author(room, "N")
            updates = author.updates(5)
            tasks = await enqueue(room, *((update, author.user_id) for update in updates))
            first_gate.proceed.set()
            await second_gate.arrived()
            await loop_turns()
            before = len(sync_messages(peer.channel))
            lineage, id_before = list(room._lineage), room.last_update_id
            assert (await update_rows(db_engine, record_id))[1:] == updates  # committed
            assert names(project(room.ydoc)) == ["First name", "held1"]
            assert len(lineage) == 2 and id_before == await first
            assert not any(task.done() for task in tasks)
            second_gate.proceed.set()
            await outcomes(tasks)
            await eventually(lambda: len(sync_messages(peer.channel)) >= before + 5)
            await loop_turns()
            sent = sync_messages(peer.channel)[before:]
            assert len(sent) == 5  # one message each, in order
            seen = replica_of(pycrdt_doc(lineage))
            for number, message in enumerate(sent, start=1):
                pycrdt.handle_sync_message(message[1:], seen)
                assert names(project(seen))[2:] == [f"N{n}" for n in range(1, number + 1)]
            assert room._lineage == [*lineage, *updates]


def pycrdt_doc(parts: list[bytes]) -> Doc[Any]:
    return rooms.replay(parts)


async def test_append_updates_stores_in_order(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    users = [uuid7() for _ in range(4)]
    async with manager_for(db_engine) as manager:
        await manager.open(record_id)
    updates = [f"update {n}".encode() for n in range(1000)]
    async with sessions_of(db_engine)() as session, session.begin():
        one = await store.append_update(session, record_id, 0, b"zero", users[2])
        ids = await store.append_updates(
            session, record_id, 0, updates, [users[3], users[2], users[0], users[1]]
        )
        more = await store.append_update(session, record_id, 0, b"last", None)
    assert one is not None and ids is not None and more is not None
    assert ids == sorted(set(ids)) and len(ids) == 1000 and one < ids[0] and ids[-1] < more
    assert await rows_with_ids(db_engine, record_id) == [
        (one, b"zero"),
        *zip(ids, updates, strict=True),
        (more, b"last"),
    ]
    row = await draft_row(db_engine, record_id)
    assert row is not None and row.last_update_id == more
    assert row.contributors == [users[2], users[3], users[0], users[1]]

    async with sessions_of(db_engine)() as session, session.begin():
        assert await store.append_updates(session, record_id, 7, updates, users) is None
        assert await store.append_updates(session, uuid7(), 0, updates, users) is None
        assert await store.append_update(session, record_id, 7, b"x", None) is None
        with pytest.raises(ValueError):
            await store.append_updates(session, record_id, 0, [], [])
    assert await update_count(db_engine, record_id) == 1002
    after = await draft_row(db_engine, record_id)
    assert after is not None and after.last_update_id == more


async def test_append_updates_after_waiting_for_another_writer_of_the_row(
    db_engine: AsyncEngine,
) -> None:
    """The ``UPDATE`` waits for the row's lock (an extend, say) and is then evaluated again on
    the new row: ``last_update_id`` must still name the last id that was inserted."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        await manager.open(record_id)
    sessions = sessions_of(db_engine)
    known, new = uuid7(), uuid7()

    async def append() -> list[int] | None:
        async with sessions() as session, session.begin():
            pid.set_result(await session.scalar(text("SELECT pg_backend_pid()")))
            return await store.append_updates(
                session, record_id, 0, [b"a", b"b", b"c"], [known, new]
            )

    pid: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
    async with sessions() as other, other.begin():
        await other.execute(
            text("UPDATE crdt_drafts SET contributors = ARRAY[:u] WHERE record_id = :r").bindparams(
                sqlalchemy.bindparam("u", type_=sqlalchemy.Uuid), r=record_id
            ),
            {"u": known},
        )
        appending = asyncio.create_task(append())
        await waits_for_a_lock(db_engine, await pid)
    ids = await appending
    rows = await rows_with_ids(db_engine, record_id)
    row = await draft_row(db_engine, record_id)
    assert ids is not None and [r[0] for r in rows] == ids
    assert [r[1] for r in rows] == [b"a", b"b", b"c"]
    assert row is not None and row.last_update_id == ids[-1] and row.contributors == [known, new]


async def waits_for_a_lock(engine: AsyncEngine, pid: int) -> None:
    """Wait until the backend ``pid`` is blocked by another transaction."""

    async def blocked() -> bool:
        async with sessions_of(engine)() as session:
            found = await session.scalar(
                text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), {"pid": pid}
            )
            return bool(found)

    await eventually(blocked, what="waiting for a lock")


# -- 5 to 7: refusals --------------------------------------------------------------------------


def withheld(room: Room) -> bytes:
    """An update that depends on one the room never gets."""
    author = Author(room, "Withheld")
    author.update()
    return change(author.replica, lambda d: record_map(d).update({"late": 1}))


REFUSALS = ["LAE-PROJ-005", "too-deep", "not-applicable", "projection-failed", "incomplete"]


@pytest.mark.parametrize("by", ["rpc", "socket"])
@pytest.mark.parametrize("reason", REFUSALS)
async def test_a_refused_member_leaves_the_others(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, reason: str, by: str
) -> None:
    fixture = load_fuzz_fixture()
    not_applicable = next(c for c in fixture["cases"] if c["expect"] == "not-applicable")
    real_reason = rooms.refusal_reason
    monkeypatch.setattr(
        rooms,
        "refusal_reason",
        lambda doc, language: (
            "projection-failed" if "explode" in record_map(doc) else real_reason(doc, language)
        ),
    )
    for position in (0, 2, 4):  # the first, a middle and the last of five
        record_id = await create_draft_from_state(db_engine, fixture["base"])
        manager = manager_for(db_engine)
        (gate,) = holding(manager, 1)
        async with manager:
            room = await manager.open(record_id)
            sender, peer = connection(), connection()
            async with serving(manager, room, sender, peer):
                first = await hold_first(room, gate)
                await loop_turns()
                sent_before = len(sync_messages(peer.channel))
                replica = replica_of(room.ydoc)
                refused = {
                    "LAE-PROJ-005": bad_update,
                    "too-deep": lambda r=replica: change(r, nest(70)),
                    "not-applicable": lambda: not_applicable["update"],
                    "projection-failed": lambda r=replica: change(
                        r, lambda d: record_map(d).update({"explode": 1})
                    ),
                    "incomplete": lambda r=room: withheld(r),
                }[reason]()
                goods = [Author(room, name) for name in "ABCD"]
                updates = [author.update() for author in goods]
                writes = list(zip(updates, [a.user_id for a in goods], strict=True))
                tasks = await enqueue(room, *writes[:position])
                failing: list[Write] = []
                if by == "rpc":
                    failing = await enqueue(room, (refused, sender.user_id))
                else:
                    feed(sender, create_update_message(refused))
                    await eventually(lambda s=sender: s.waiting == 1)
                tasks += await enqueue(room, *writes[position:])
                gate.proceed.set()
                ids = await outcomes([first, *tasks])
                if by == "rpc":
                    (error,) = await outcomes(failing)
                    if reason == "incomplete":
                        assert isinstance(error, IncompleteUpdateError)
                    else:
                        assert isinstance(error, UnprojectableUpdateError)
                        assert error.reason == reason
                    assert sender.close_code is None
                else:
                    await eventually(lambda s=sender: s.close_code is not None)
                    expected = (
                        CLOSE_RESYNC if reason == "incomplete" else CLOSE_UNPROJECTABLE_UPDATE
                    )
                    assert sender.close_code == expected
                assert peer.close_code is None and not room.closed
                rows = await rows_with_ids(db_engine, record_id)
                assert rows[1:] == list(zip(ids[1:], updates, strict=True)), position
                assert room._lineage[2:] == updates
                assert room.contributors == {author.user_id for author in goods}
                await eventually(
                    lambda p=peer, n=sent_before: len(sync_messages(p.channel)) >= n + 5
                )
                await loop_turns()
                assert len(sync_messages(peer.channel)) == sent_before + 5  # with the held one
                await assert_one_lineage(room, db_engine)


@pytest.mark.parametrize("commits", [True, False])
async def test_a_refusal_is_told_after_the_commit(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, commits: bool
) -> None:
    """4422 makes the editor delete its local copy: not while what it sent before is unsaved."""
    record_id, _ = await create_record(db_engine)
    steps = {"before": 2} if commits else {"before": 2, "fail": 2}
    appended = GatedAppend(db_engine, monkeypatch, **steps)
    manager = manager_for(db_engine)
    (held,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        sender = connection()
        async with serving(manager, room, sender) as (served,):
            await hold_first(room, held)
            good = Author(room, "Good").update()
            feed(sender, create_update_message(good), create_update_message(bad_update()))
            await eventually(lambda: sender.waiting == 2, what="both read")
            held.proceed.set()
            await appended.gate.arrived()  # both checked in one batch, nothing committed
            await loop_turns()
            assert appended.sizes == [1, 1] and len(room._batch) == 2 and sender.waiting == 2
            assert sender.close_code is None and not served.done()
            appended.gate.proceed.set()
            await asyncio.wait_for(asyncio.shield(served), 10)
            stored = (await update_rows(db_engine, record_id))[1:]
        if commits:
            assert stored == [good] and not room.closed
            assert (sender.close_code, sender.close_reason) == (
                CLOSE_UNPROJECTABLE_UPDATE,
                "unprojectable-update",
            )
        else:
            assert stored == [] and room.closed
            assert (sender.close_code, sender.close_reason) == (
                CLOSE_INTERNAL_ERROR,
                "persist-failed",
            )


async def test_frames_read_behind_a_refused_one_are_dropped(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        sender = connection()
        async with serving(manager, room, sender) as (served,):
            first = await hold_first(room, gate)
            author, other = Author(room, "Mine"), Author(room, "Other")
            one, two, three = author.updates(3)
            feed(sender, *frames_of([one, bad_update(), two, three]))
            await eventually(lambda: sender.waiting == 4, what="all four read")
            theirs = other.update()
            (written,) = await enqueue(room, (theirs, other.user_id))
            checks = Counting(room._check)
            room._check = checks  # type: ignore[method-assign]
            gate.proceed.set()
            await outcomes([first, written])
            await asyncio.wait_for(asyncio.shield(served), 10)
            assert sender.close_code == CLOSE_UNPROJECTABLE_UPDATE
            assert (sender.waiting, sender.waiting_bytes) == (0, 0)
            assert set((await update_rows(db_engine, record_id))[1:]) == {one, theirs}
            assert checks.calls == 3  # one, the bad one, theirs: the dropped ones not at all
            assert not room.closed
            await assert_one_lineage(room, db_engine)


# -- 8 to 11: batches that fail ----------------------------------------------------------------


async def test_a_failed_batch_fails_its_members_and_closes_the_room(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rooms, "BATCH_UPDATES", 3)
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        member, waiting, peer = connection(), connection(), connection()
        async with serving(manager, room, member, waiting, peer):
            appended = GatedAppend(db_engine, monkeypatch, fail=2)
            first = await hold_first(room, gate)
            await loop_turns()
            sent = len(sync_messages(peer.channel))
            authors = [Author(room, name) for name in "ABCDE"]
            tasks = await enqueue(room, *((a.update(), a.user_id) for a in authors[:2]))
            feed(member, create_update_message(authors[2].update()))
            await eventually(lambda: member.waiting == 1)
            feed(waiting, create_update_message(authors[3].update()))
            await eventually(lambda: waiting.waiting == 1)
            late = authors[4].update()
            (direct,) = await enqueue(room, (late, authors[4].user_id))
            retried_update = Author(room, "Retried").update()
            retried = asyncio.create_task(manager.apply_update(record_id, retried_update, None))
            await eventually(lambda: len(room.unsettled()) == 7, what="the RPC writer waits")
            lineage = list(room._lineage)
            held_update = room._batch[0].update
            gate.proceed.set()
            assert isinstance((await outcomes([first]))[0], int)
            failed = await outcomes(tasks)
            assert [type(error) for error in failed] == [RoomFailedError, RoomFailedError]
            assert all(isinstance(e.__cause__, OSError) for e in failed)  # type: ignore[union-attr]
            assert isinstance((await outcomes([direct]))[0], RoomClosedError)
            await asyncio.wait_for(retried, 10)  # on the new room
            await eventually(lambda: peer.close_code is not None)
            assert (member.close_code, member.close_reason) == (1011, "persist-failed")
            assert (waiting.close_code, waiting.close_reason) == (1012, "room-closed")
            assert peer.close_code == CLOSE_ROOM_CLOSED
            assert room.closed and not room.superseded
            assert room._lineage == [*lineage, held_update]
            assert names(project(room.ydoc)) == ["First name", "held1"]
            assert len(sync_messages(peer.channel)) == sent + 1  # the held one
        assert appended.sizes[:2] == [1, 3]
        reopened = await manager.open(record_id)
        assert reopened is not room
        assert names(project(reopened.ydoc)) == ["First name", "held1", "Retried1"]


async def test_a_failed_batch_of_sockets_alone_retires_the_room(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No RPC writer is there to retire the room: the socket whose update failed does it
    (``Room.attend`` raises what its update met), so a socket that sent nothing is not left in a
    closed room, where it would see no further edit."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        member, peer = connection(), connection()
        async with serving(manager, room, member, peer):
            GatedAppend(db_engine, monkeypatch, fail=1)
            feed(member, create_update_message(Author(room, "N").update()))
            await eventually(lambda: peer.close_code is not None, what="the room is retired")
            assert (member.close_code, member.close_reason) == (1011, "persist-failed")
            assert (peer.close_code, peer.close_reason) == (CLOSE_ROOM_CLOSED, "room-closed")
            assert room.closed and await manager.get(record_id) is None


async def test_a_batch_whose_acknowledgement_was_lost_is_replayed(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    GatedAppend(db_engine, monkeypatch, lost=1)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        author = Author(room, "N")
        tasks = await enqueue(room, *((u, author.user_id) for u in author.updates(4)))
        assert {type(error) for error in await outcomes(tasks)} == {RoomFailedError}
        assert room.closed and names(project(room.ydoc)) == ["First name"]
        assert room.last_update_id == 0
        reopened = await manager.open(record_id)
        assert project(reopened.ydoc) == project(author.replica)
        assert reopened.last_update_id > 0


async def test_a_batch_whose_apply_fails_closes_the_room(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        author = Author(room, "N")
        updates = author.updates(5)
        real = room.ydoc.apply_update

        def third_panics(update: bytes) -> None:
            if update == updates[2]:
                raise Panic("apply_update panicked")
            real(update)

        room.ydoc.apply_update = third_panics  # type: ignore[method-assign]
        tasks = await enqueue(room, *((u, author.user_id) for u in updates))
        assert {type(error) for error in await outcomes(tasks)} == {RoomFailedError}
        assert room.closed and room.last_update_id == 0
        assert await update_rows(db_engine, record_id) == updates
        reopened = await manager.open(record_id)
        assert project(reopened.ydoc) == project(author.replica)


@pytest.mark.parametrize("how", ["publish", "reaper"])
async def test_a_superseded_batch_writes_nothing(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    monkeypatch.setattr(rooms, "BATCH_UPDATES", 3)
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        member, refused, waiting, idle = (connection() for _ in range(4))
        async with serving(manager, room, member, refused, waiting, idle):
            appended = GatedAppend(db_engine, monkeypatch, before=1)
            authors = [Author(room, name) for name in "ABCDE"]
            tasks = await enqueue(room, (authors[0].update(), authors[0].user_id))
            feed(member, create_update_message(authors[1].update()))
            feed(refused, create_update_message(bad_update()))
            await appended.gate.arrived()
            feed(waiting, create_update_message(authors[2].update()))
            await eventually(lambda: waiting.waiting == 1)
            tasks += await enqueue(room, (authors[3].update(), authors[3].user_id))
            rpc = asyncio.create_task(manager.apply_update(record_id, authors[4].update(), None))
            in_queue = len(room.unsettled())
            await eventually(lambda: len(room.unsettled()) == in_queue + 1)
            closing: asyncio.Task[None] | None = None
            if how == "publish":
                await publish_behind_the_room(db_engine, record_id)
            else:
                await make_idle(db_engine, record_id, days=6)
                closing = asyncio.create_task(
                    manager.close(record_id, discard=True, idle_for=timedelta(days=5))
                )
                await eventually(lambda: bool(room.lock._waiters), what="_retire waits")
                assert await draft_row(db_engine, record_id) is None
            appended.gate.proceed.set()
            assert {type(e) for e in await outcomes(tasks)} == {DraftSupersededError}
            with pytest.raises(DraftSupersededError):
                await asyncio.wait_for(rpc, 10)
            if closing is not None:
                await asyncio.wait_for(closing, 10)
            sockets = (member, refused, waiting, idle)
            await eventually(lambda: all(s.close_code is not None for s in sockets))
            assert {(s.close_code, s.close_reason) for s in sockets} == {
                (CLOSE_STALE_EPOCH, "stale-epoch")
            }
        assert room.closed and room.superseded
        await settle(manager)
        assert await update_count(db_engine, record_id) == 0
        assert await draft_row(db_engine, record_id) is None  # nobody made a new draft
        assert names(project(room.ydoc)) == ["First name"]


async def test_a_member_refused_in_a_superseded_batch_is_superseded(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        appended = GatedAppend(db_engine, monkeypatch, before=1)
        good, other = Author(room, "Good"), uuid7()
        tasks = await enqueue(room, (good.update(), good.user_id), (bad_update(), other))
        await appended.gate.arrived()
        await publish_behind_the_room(db_engine, record_id)
        appended.gate.proceed.set()
        assert [type(e) for e in await outcomes(tasks)] == [DraftSupersededError] * 2


async def test_a_shadow_that_cannot_be_rebuilt_fails_the_batch(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 1.8d §4: nothing of the batch is stored; the refused member's error too."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)

        def panic(self: Room) -> None:
            raise Panic("replay panicked")

        monkeypatch.setattr(Room, "_rebuild_shadow", panic)
        authors = [Author(room, name) for name in "ABC"]
        tasks = await enqueue(
            room,
            (authors[0].update(), authors[0].user_id),
            (bad_update(), authors[1].user_id),
            (authors[2].update(), authors[2].user_id),
        )
        failed = await outcomes(tasks)
        assert [type(e) for e in failed] == [RoomFailedError, RoomFailedError, RoomClosedError]
        assert room.closed and await update_count(db_engine, record_id) == 0


# -- 12: publish and snapshots -----------------------------------------------------------------


async def test_a_publish_waits_for_a_batch_and_sees_it(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        appended = GatedAppend(db_engine, monkeypatch, after=1)  # written, not committed
        author = Author(room, "N")
        checked = room.snapshot(NOTHING_KNOWN)
        tasks = await enqueue(room, *((u, author.user_id) for u in author.updates(5)))
        await appended.gate.arrived()
        pid: asyncio.Future[Any] = asyncio.get_running_loop().create_future()

        async def unchanged() -> bool:
            async with sessions_of(db_engine)() as session, session.begin():
                pid.set_result(await session.scalar(text("SELECT pg_backend_pid()")))
                return await store.draft_unchanged(
                    session, record_id, checked.draft_epoch, checked.last_update_id
                )

        publishing = asyncio.create_task(unchanged())
        await waits_for_a_lock(db_engine, await pid)
        assert not publishing.done()
        assert room.snapshot(NOTHING_KNOWN) == checked
        appended.gate.proceed.set()
        assert await publishing is False
        await outcomes(tasks)


async def test_a_snapshot_names_its_content_at_any_point(db_engine: AsyncEngine) -> None:
    """Invariant 12: a snapshot takes no lock and never sees part of a batch."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        author = Author(room, "N")
        updates = author.updates(40)
        seen: dict[int, set[int]] = {}
        done = False

        async def sample() -> None:
            while not done:  # at every turn of the event loop
                snapshot = room.snapshot(NOTHING_KNOWN)
                shown = len(names(snapshot.jsonld))
                seen.setdefault(snapshot.last_update_id, set()).add(shown)
                await asyncio.sleep(0)

        sampling = asyncio.create_task(sample())
        for start in range(0, 40, 8):
            tasks = await enqueue(room, *((u, author.user_id) for u in updates[start : start + 8]))
            await outcomes(tasks)
        done = True
        await sampling
        ids = [row_id for row_id, _update in await rows_with_ids(db_engine, record_id)]
        assert len(seen) >= 6
        for last, counts in seen.items():
            assert counts == {1 + sum(row_id <= last for row_id in ids)}, last


# -- 13 to 15: cancellation, disconnects, ejection ---------------------------------------------


async def test_cancelled_writers_are_still_written(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    complaints: list[dict[str, Any]] = []
    asyncio.get_running_loop().set_exception_handler(
        lambda loop, context: complaints.append(context)
    )
    async with manager:
        room = await manager.open(record_id)
        appended = GatedAppend(db_engine, monkeypatch, fail=3)
        first = await hold_first(room, gate)
        author = Author(room, "N")
        updates = author.updates(10)
        tasks = await enqueue(room, *((u, author.user_id) for u in updates))
        for task in tasks[::2]:
            task.cancel()
        await loop_turns()
        assert all(task.cancelled() for task in tasks[::2])
        gate.proceed.set()
        assert all(isinstance(result, int) for result in await outcomes([first, *tasks[1::2]]))
        assert (await update_rows(db_engine, record_id))[1:] == updates
        await assert_one_lineage(room, db_engine)

        lost = await enqueue(room, *((u, author.user_id) for u in author.updates(4)))
        for task in lost:
            task.cancel()
        await asyncio.gather(*lost, return_exceptions=True)
        await eventually(lambda: room.closed and room._writer is None, what="the batch failed")
        assert appended.sizes == [1, 10, 4]
        del lost, tasks, first, task
        gc.collect()
        await loop_turns()
    assert complaints == []


async def test_a_client_that_disconnects_leaves_what_it_sent(
    db_url: str, db_engine: AsyncEngine
) -> None:
    record_id, _ = await create_record(db_engine)
    user_id = await create_user(db_engine, "Editor")
    token, _ = await create_token(db_engine, user_id, "edit_draft")
    async with running_server(crdt_settings(db_url)) as server:
        (gate,) = holding(server.manager, 1)
        client = YClient(server.ws_url(record_id, token=token, epoch=0))
        await client.connect()
        await client.wait_synced()
        room = await server.manager.open(record_id)
        await eventually(lambda: all(c.synced for c in room.connections))
        await client.set_presence({"cursor": 1})
        await eventually(lambda: client.doc.client_id in room.awareness.states)
        first = await hold_first(room, gate)
        updates = Author(room, "N").updates(40)
        for frame in frames_of(updates):
            await client.send_raw(frame)
        (socket,) = room.connections
        await eventually(lambda: socket.waiting == 40, what="40 frames read")
        await client.abort()
        await loop_turns()
        gate.proceed.set()
        await outcomes([first])
        await eventually(lambda: not room.connections, what="the socket left")
        assert (await update_rows(db_engine, record_id))[1:] == updates
        assert client.doc.client_id not in room.awareness.states


async def test_a_socket_whose_serving_is_cancelled_leaves_what_it_sent(
    db_engine: AsyncEngine,
) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        socket = connection()
        served = asyncio.create_task(manager.serve(room, socket))
        await eventually(lambda: socket in room.connections)
        first = await hold_first(room, gate)
        updates = Author(room, "N").updates(3)
        feed(socket, *frames_of(updates), None)
        await eventually(lambda: socket.waiting == 3)
        await loop_turns()
        assert socket in room.connections  # it waits for its updates
        served.cancel()
        await asyncio.gather(served, return_exceptions=True)
        assert served.cancelled() and socket not in room.connections
        gate.proceed.set()
        await outcomes([first])
        await eventually(lambda: not room.unsettled())
        assert (await update_rows(db_engine, record_id))[1:] == updates


async def test_an_ejected_users_waiting_updates_are_dropped(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        ejected, stays = connection(), connection()
        async with serving(manager, room, ejected, stays) as (served, _other):
            first = await hold_first(room, gate)
            feed(ejected, *frames_of(Author(room, "Gone").updates(3)))
            await eventually(lambda: ejected.waiting == 3)
            kept = Author(room, "Kept").updates(2)
            feed(stays, *frames_of(kept))
            await eventually(lambda: stays.waiting == 2)
            assert await manager.eject(ejected.user_id) == 1
            gate.proceed.set()
            await outcomes([first])
            await asyncio.wait_for(asyncio.shield(served), 10)
            await eventually(lambda: stays.waiting == 0)
            assert ejected.close_code == CLOSE_EJECTED and stays.close_code is None
            assert (await update_rows(db_engine, record_id))[1:] == kept
            await assert_one_lineage(room, db_engine)


# -- 16 to 19: fairness and limits -------------------------------------------------------------


async def test_one_user_cannot_starve_another(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        flooder = uuid7()
        sockets = [connection(flooder) for _ in range(3)]
        async with serving(manager, room, *sockets):
            first = await hold_first(room, gate)
            for number, socket in enumerate(sockets):
                feed(socket, *frames_of(Author(room, f"S{number}-").updates(60)))
            await eventually(lambda: sum(s.waiting for s in sockets) == 180)
            rpc = Author(room, "R").updates(320)
            tasks = await enqueue(room, *((update, flooder) for update in rpc))
            assert len(room.unsettled()) == 501
            person = Author(room, "Person")
            typed = person.update()
            (written,) = await enqueue(room, (typed, person.user_id))
            gate.proceed.set()
            await outcomes([first, written])
            rows = await update_rows(db_engine, record_id)
            assert typed in rows[1:3]
            await outcomes(tasks)
            await eventually(lambda: not room.unsettled())
            assert await update_count(db_engine, record_id) == 502

    monkeypatch.setattr(rooms, "BATCH_UPDATES", 2)
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        appended = GatedAppend(db_engine, monkeypatch)
        first = await hold_first(room, gate)
        a, b, c = (Author(room, name) for name in "ABC")
        sent = {f"{x.name}{n}": x.update() for x, k in ((a, 4), (b, 2), (c, 2)) for n in range(k)}
        users = {"A": a.user_id, "B": b.user_id, "C": c.user_id}
        tasks = await enqueue(room, *((u, users[key[0]]) for key, u in sent.items()))
        gate.proceed.set()
        await outcomes([first, *tasks])
        labels = {update: key for key, update in sent.items()}
        order = [[labels[update] for update in batch] for batch in appended.batches[1:]]
        assert order == [["A0", "B0"], ["C0", "A1"], ["B1", "C1"], ["A2", "A3"]]


async def test_dropped_updates_do_not_cost_their_user_a_turn(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a closed socket left in the queue is discarded while the writer looks for the next
    update; its user's other socket still has the turn (PR #342, deviation 2)."""
    monkeypatch.setattr(rooms, "BATCH_UPDATES", 1)
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        user = uuid7()
        closed, open_tab, other = connection(user), connection(user), connection()
        async with serving(manager, room, closed, open_tab, other):
            appended = GatedAppend(db_engine, monkeypatch)
            first = await hold_first(room, gate)
            feed(closed, *frames_of(Author(room, "Gone").updates(3)))
            await eventually(lambda: closed.waiting == 3)
            mine, theirs = Author(room, "Mine").update(), Author(room, "Theirs").update()
            feed(open_tab, create_update_message(mine))
            await eventually(lambda: open_tab.waiting == 1)
            feed(other, create_update_message(theirs))
            await eventually(lambda: other.waiting == 1)
            closed.close(CLOSE_EJECTED, "ejected")
            gate.proceed.set()
            await outcomes([first])
            await eventually(lambda: not room.unsettled())
            assert appended.batches[1:] == [[mine], [theirs]]  # the user who waited first


async def batch_sizes(
    engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    make: Callable[[Room], list[bytes]],
    room_class: Callable[[type[Room]], type[Room]] = lambda base: base,
) -> list[int]:
    """The sizes of the batches that updates of one user, waiting together, are written in."""
    record_id, _ = await create_record(engine)
    manager = manager_for(engine)
    (gate,) = holding(manager, 1)
    manager.room_class = room_class(manager.room_class)
    async with manager:
        room = await manager.open(record_id)
        with monkeypatch.context() as patched:
            appended = GatedAppend(engine, patched)
            first = await hold_first(room, gate)
            updates = make(room)
            tasks = await enqueue(room, *((update, None) for update in updates))
            gate.proceed.set()
            assert all(isinstance(r, int) for r in await outcomes([first, *tasks]))
        assert (await update_rows(engine, record_id))[1:] == updates
        await assert_one_lineage(room, engine)
        return appended.sizes[1:]


async def test_a_batch_stops_at_its_limits(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patched:
        patched.setattr(rooms, "BATCH_UPDATES", 3)
        sizes = await batch_sizes(db_engine, monkeypatch, lambda room: statement_inserts(room, 7))
        assert sizes == [3, 3, 1]

    def big_ones(room: Room) -> list[bytes]:
        return statement_inserts(room, 5, size=1_000)

    with monkeypatch.context() as patched:
        patched.setattr(rooms, "BATCH_BYTES", 2_500)  # two fit, a third does not
        assert await batch_sizes(db_engine, monkeypatch, big_ones) == [2, 2, 1]
        patched.setattr(rooms, "BATCH_BYTES", 500)  # each is larger than a batch may be
        assert await batch_sizes(db_engine, monkeypatch, big_ones) == [1] * 5

    now = 0.0

    def slow_checks(base: type[Room]) -> type[Room]:
        class Slow(base):  # type: ignore[valid-type, misc]
            def _check(self, update: bytes) -> None:
                nonlocal now
                now += 0.010
                super()._check(update)

        return Slow

    with monkeypatch.context() as patched:
        patched.setattr(rooms, "_clock", lambda: now)
        sizes = await batch_sizes(
            db_engine, monkeypatch, lambda room: statement_inserts(room, 7), slow_checks
        )
        assert sizes == [3, 3, 1]  # 25 ms are reached with the third check of 10


@pytest.mark.parametrize("slow", [True, False])
async def test_the_writer_yields_after_a_slow_check(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, slow: bool
) -> None:
    """Contract 1.8d §2.3 step 1: after a check of more than 2 ms the event loop gets a turn
    before the next one, so that other rooms wait for one check at most; the batch stays one."""
    now, turn, done = 0.0, 0, False
    turns: list[int] = []

    def checks(base: type[Room]) -> type[Room]:
        class Timed(base):  # type: ignore[valid-type, misc]
            def _check(self, update: bytes) -> None:
                nonlocal now
                now += 0.003 if slow else 0.001
                turns.append(turn)
                super()._check(update)

        return Timed

    async def count_turns() -> None:
        nonlocal turn
        while not done:
            turn += 1
            await asyncio.sleep(0)

    counting = asyncio.create_task(count_turns())
    with monkeypatch.context() as patched:
        patched.setattr(rooms, "_clock", lambda: now)
        sizes = await batch_sizes(
            db_engine, monkeypatch, lambda room: statement_inserts(room, 6), checks
        )
    done = True
    await counting
    assert sizes == [6]
    assert len(set(turns[1:])) == (6 if slow else 1)  # turns[0] is the held update's check


@pytest.mark.parametrize("bound", ["rows", "bytes"])
async def test_the_row_bound_is_exact_with_batches(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, bound: str
) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    compacted: list[int] = []
    real_compact = store.compact

    async def compact(session: Any, *args: Any) -> bool:
        compacted.append(await update_count(db_engine, record_id))
        return await real_compact(session, *args)

    async with manager:
        room = await manager.open(record_id)
        appended = GatedAppend(db_engine, monkeypatch)
        monkeypatch.setattr(store, "compact", compact)
        first = await hold_first(room, gate)
        author = Author(room, "N")
        updates = author.updates(20)
        if bound == "rows":
            room.retire_rows = 5
        else:  # reached by the held update and the next four, not by three
            room.retire_bytes = len(room._batch[0].update) + sum(map(len, updates[:4])) - 1
        tasks = await enqueue(room, *((u, author.user_id) for u in updates))
        gate.proceed.set()
        results = await outcomes([first, *tasks])
        await settle(manager)
        assert room.closed and room.retiring
        assert appended.sizes[:2] == [1, 4]  # the batch ends with the row that reaches the bound
        assert set(appended.sizes[2:]) <= {1}  # past it, one row per batch
        assert compacted == [sum(appended.sizes)] == [5]  # the retirement had the lock next
        stored = [r for r in results if isinstance(r, int)]
        assert len(stored) == 5 and results[:5] == stored
        assert {type(r) for r in results[5:]} == {RoomClosedError}
        # The rest comes with the client's sync step 2, as after any retirement.
        reopened = await manager.open(record_id)
        assert reopened._lineage[1:] == []
        await reopened.write(author.replica.get_update(reopened.ydoc.get_state()), author.user_id)
        assert len(names(project(reopened.ydoc))) == 22


async def test_past_the_row_bound_a_batch_is_one_update(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the retirement waits for the record lock the room goes on, one row per batch."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine, retire_rows=2) as manager:
        room = await manager.open(record_id)
        appended = GatedAppend(db_engine, monkeypatch)
        async with manager._record_lock(record_id):
            author = Author(room, "N")
            tasks = await enqueue(room, *((u, author.user_id) for u in author.updates(6)))
            assert all(isinstance(result, int) for result in await outcomes(tasks))
            assert appended.sizes == [2, 1, 1, 1, 1]
        await settle(manager)
        assert room.closed and await update_count(db_engine, record_id) == 0


async def test_a_retirement_does_not_wait_for_the_whole_queue(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rooms, "BATCH_UPDATES", 2)
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        socket = connection()
        async with serving(manager, room, socket):
            first = await hold_first(room, gate)
            author = Author(room, "N")
            tasks = await enqueue(room, *((u, author.user_id) for u in author.updates(6)))
            feed(socket, create_update_message(Author(room, "S").update()))
            await eventually(lambda: socket.waiting == 1)
            closing = asyncio.create_task(manager.close(record_id, discard=False))
            await eventually(lambda: bool(room.lock._waiters), what="_retire waits for the lock")
            gate.proceed.set()
            assert isinstance((await outcomes([first]))[0], int)
            assert {type(r) for r in await outcomes(tasks)} == {RoomClosedError}
            await asyncio.wait_for(closing, 10)
            assert (socket.close_code, socket.close_reason) == (CLOSE_ROOM_CLOSED, "room-closed")
        assert names((await manager.snapshot(record_id)).jsonld) == ["First name", "held1"]


# -- 20 to 23: sockets read ahead --------------------------------------------------------------


@pytest.mark.parametrize("where", ["before the commit", "after the commit"])
async def test_a_step_1_answers_after_the_updates_before_it(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """The answer to a step 1 proves that what the socket sent before it is stored *and* applied.
    ``RecordSession.whenSaved`` (the Publish dialog, issue #326) and
    ``scripts/load/publish_storm.py`` rely on it."""
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    if where == "before the commit":
        gate = GatedAppend(db_engine, monkeypatch, before=1).gate
    else:
        (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        socket = connection()
        answered: list[tuple[int, int]] = []

        class Watching(FakeChannel):
            async def send(self, message: bytes) -> None:
                if message[0] == YMessageType.SYNC and message[1] == YSyncMessageType.SYNC_STEP2:
                    answered.append((await update_count(db_engine, record_id), room.rows))
                await super().send(message)

        socket.channel = Watching()
        async with serving(manager, room, socket):
            author = Author(room, "N")
            updates = author.updates(3)
            asking: Doc[Any] = Doc()  # knows nothing, so the answer is the whole document
            feed(socket, *frames_of(updates), create_sync_message(asking))
            await gate.arrived()
            await eventually(lambda: socket.waiting == 3, what="three updates read")
            await loop_turns(50)
            assert steps_2(socket) == [], "answered before the updates were saved"
            gate.proceed.set()
            await eventually(lambda: len(steps_2(socket)) == 1, what="the answer")
            assert answered == [(3, 3)]  # rows committed, updates applied when it was sent
            pycrdt.handle_sync_message(steps_2(socket)[0][1:], asking)
            assert project(asking) == project(author.replica)


async def test_a_step_1_behind_a_refused_update_is_not_answered(db_engine: AsyncEngine) -> None:
    """No answer may claim that a refused update, or one dropped behind it, was saved."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        socket = connection()
        async with serving(manager, room, socket) as (served,):
            later = Author(room, "Later").update()
            feed(socket, create_update_message(bad_update()), create_update_message(later))
            feed(socket, create_sync_message(Doc()))
            await asyncio.wait_for(asyncio.shield(served), 10)
            assert socket.close_code == CLOSE_UNPROJECTABLE_UPDATE
            assert steps_2(socket) == []
            assert await update_count(db_engine, record_id) == 0


async def test_an_update_before_the_step_2_is_still_dropped_without_closing(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 1.8b §2.3 with every frame read ahead: the step 2 is a barrier, so L meets
    ``synced`` false although the step 2 that sets it arrived before L was checked."""
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        socket = connection()
        async with serving(manager, room, socket, synced=False):
            replica, offline, live = offline_then_live(room.ydoc)
            first = await hold_first(room, gate)
            later = change(replica, add_name("Later"))
            both = pycrdt.merge_updates(offline, live)
            with room_logs(monkeypatch) as logs:
                feed(socket, create_update_message(live), step_2(both))
                feed(socket, create_update_message(later))
                await eventually(lambda: socket.waiting == 1)
                await loop_turns()
                assert socket.waiting == 1 and not socket.synced  # the step 2 waits for L
                gate.proceed.set()
                await outcomes([first])
                await eventually(lambda: room.rows == 3, what="the step 2 and the later edit")
            assert [e["action"] for e in events(logs, "update_incomplete")] == ["dropped"]
            assert socket.close_code is None and socket.synced
            assert (await update_rows(db_engine, record_id))[1:] == [both, later]
            await assert_one_lineage(room, db_engine)


@pytest.mark.parametrize("before", ["incomplete", "unprojectable"])
async def test_a_step_2_waits_for_what_became_of_the_updates_before_it(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    """Read while they wait: an empty step 2 does not make the incomplete update before it a
    reason to close, and a step 2 behind a refused update is not written."""
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        socket = connection()
        async with serving(manager, room, socket, synced=False):
            _replica, _offline, live = offline_then_live(room.ydoc)
            first = await hold_first(room, gate)
            with room_logs(monkeypatch) as logs:
                if before == "incomplete":
                    feed(socket, create_update_message(live), step_2(EMPTY_UPDATE))
                else:
                    mine = Author(room, "Mine").update()
                    feed(socket, create_update_message(bad_update()), step_2(mine))
                await eventually(lambda: socket.waiting == 1)
                await loop_turns()
                assert not socket.synced
                gate.proceed.set()
                await outcomes([first])
                if before == "incomplete":
                    await eventually(lambda: socket.synced)
                    assert [e["action"] for e in events(logs, "update_incomplete")] == ["dropped"]
                    assert socket.close_code is None
                else:
                    await eventually(lambda: socket not in room.connections)
                    assert socket.close_code == CLOSE_UNPROJECTABLE_UPDATE
            await eventually(lambda: not room.unsettled())
            assert await update_count(db_engine, record_id) == 1  # the held one
            await assert_one_lineage(room, db_engine)


async def test_updates_before_a_malformed_frame_are_written(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    gates = holding(manager, 1, 3, 5)
    async with manager:
        room = await manager.open(record_id)
        malformed = [b"\x00\x09\x00", create_update_message(b"not yjs"), b"\x01\x05{"]
        stored = 0
        for gate, frame in zip(gates, malformed, strict=True):
            socket = connection()
            async with serving(manager, room, socket) as (served,):
                first = await hold_first(room, gate)
                feed(socket, *frames_of(Author(room, "N").updates(2)), frame)
                await eventually(lambda s=socket: s.waiting == 2)
                await loop_turns()
                assert socket.close_code is None  # not before they are settled
                gate.proceed.set()
                await outcomes([first])
                await asyncio.wait_for(asyncio.shield(served), 10)
                assert (socket.close_code, socket.close_reason) == (
                    CLOSE_PROTOCOL_ERROR,
                    "protocol-error",
                )
            stored += 3
            assert await update_count(db_engine, record_id) == stored
        assert not room.closed


@pytest.mark.parametrize("limit", ["updates", "bytes"])
async def test_the_reader_stops_at_the_connections_limits(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        socket = connection()
        async with serving(manager, room, socket):
            first = await hold_first(room, gate)
            updates = statement_inserts(room, 10, size=1_000)
            allowed = 4
            if limit == "updates":
                monkeypatch.setattr(rooms, "CONNECTION_UPDATES", allowed)
            else:
                most = sum(map(len, updates[:allowed]))
                monkeypatch.setattr(rooms, "CONNECTION_BYTES", most)
            feed(socket, *frames_of(updates))
            await eventually(lambda: socket.waiting == allowed)
            await loop_turns(50)
            assert socket.waiting == allowed
            assert socket.waiting_bytes == sum(map(len, updates[:allowed]))
            assert socket.channel.incoming.qsize() == 10 - allowed - 1  # type: ignore[attr-defined]
            gate.proceed.set()
            await outcomes([first])
            await eventually(lambda: room.rows == 11, what="it goes on")
            assert (await update_rows(db_engine, record_id))[1:] == updates
            # One update is always allowed, however large.
            monkeypatch.setattr(rooms, "CONNECTION_BYTES", 10)
            feed(socket, create_update_message(Author(room, "Large").update()))
            await eventually(lambda: room.rows == 12)


async def test_awareness_does_not_wait_for_the_writer(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        typist, peer = connection(), connection()
        async with serving(manager, room, typist, peer):
            first = await hold_first(room, gate)
            feed(typist, create_update_message(Author(room, "N").update()))
            state = encode_awareness([(77, 1, {"cursor": "here"})])
            feed(typist, pycrdt.create_awareness_message(state))
            channel = peer.channel
            assert isinstance(channel, FakeChannel)
            await eventually(lambda: any(b'"here"' in message for message in channel.sent))
            assert typist.waiting == 1 and not first.done()
            gate.proceed.set()
            await outcomes([first])
            await eventually(lambda: typist.waiting == 0)


# -- 24 to 26 ----------------------------------------------------------------------------------


async def test_the_first_edit_of_a_batch_fires_once(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    edits: list[FirstEdit] = []

    async def record(edit: FirstEdit) -> None:
        edits.append(edit)

    async with manager_for(db_engine, on_first_edit=record) as manager:
        room = await manager.open(record_id)
        a, b = Author(room, "A"), Author(room, "B")
        tasks = await enqueue(
            room, *((x.update(), x.user_id) for x in (a, b, a, b)), (a.update(), a.user_id)
        )
        ids = await outcomes(tasks)
        assert room.counters.batches_written == 1
        await room.write(b.update(), b.user_id)
        await settle(manager)
        assert edits == [FirstEdit(record_id, 0, ids[0], a.user_id)]  # type: ignore[arg-type]


@pytest.mark.parametrize("where", ["_next", "_extend_lineage", "_persisted", "cancelled"])
async def test_an_unexpected_error_in_the_writer_settles_everyone(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    monkeypatch.setattr(rooms, "BATCH_UPDATES", 3)
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        sockets = [connection(), connection()]
        async with serving(manager, room, *sockets):
            first = await hold_first(room, gate)
            authors = [Author(room, name) for name in "ABCD"]
            tasks = await enqueue(room, *((a.update(), a.user_id) for a in authors[:2]))
            for socket, author in zip(sockets, authors[2:], strict=True):
                feed(socket, create_update_message(author.update()))
                await eventually(lambda s=socket: s.waiting == 1)
            tasks += await enqueue(room, (Author(room, "E").update(), uuid7()))
            writer = room._writer
            assert writer is not None
            calls = 0

            def panics(*args: Any) -> Any:
                nonlocal calls
                calls += 1
                if calls == 3:  # with two members in the batch
                    raise Panic("unexpected")
                return real(*args)

            if where == "cancelled":
                in_batch = GatedAppend(db_engine, monkeypatch, before=1).gate
            elif where == "_persisted":

                async def fails(update_id: int) -> None:
                    raise ValueError("unexpected")

                in_batch = None
                room._persisted = fails  # type: ignore[method-assign]
            else:
                in_batch = None
                real = getattr(room, where)
                if where == "_extend_lineage":
                    calls = -1  # the held batch, then the second member of the next
                setattr(room, where, panics)
            with room_logs(monkeypatch) as logs:
                gate.proceed.set()
                if in_batch is not None:
                    await in_batch.arrived()
                    writer.cancel()
                results = await outcomes([first, *tasks])
                await eventually(lambda: all(s.close_code is not None for s in sockets))
            assert isinstance(results[0], int)
            assert all(isinstance(r, RoomError) for r in results[1:]), results
            assert [type(r) for r in results[1:3]] == [RoomFailedError] * 2
            assert isinstance(results[3], RoomClosedError)
            in_the_batch = where != "_next"  # there the third member was not taken yet
            assert sockets[0].close_code == (1011 if in_the_batch else 1012)
            assert sockets[1].close_code == 1012
            (event,) = events(logs, "room_writer_failed")
            assert event["log_level"] == "error"
            assert room.closed and not room.unsettled() and room._writer is None
            assert writer.done()
        # Stored whole or not at all, and the next room serves exactly the rows.
        await settle(manager)
        stored = where in ("_extend_lineage", "_persisted")
        assert len(names((await manager.snapshot(record_id)).jsonld)) == (5 if stored else 2)


@pytest.mark.parametrize("how", ["cancelled before it starts", "its last step raises"])
async def test_a_writer_that_ends_without_settling_leaves_nobody_waiting(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """Invariant 13, "whatever happens" (review of PR #342): a task cancelled before its first
    step runs no line of ``_drain``. Its updates, and every later one of the room, waited for
    ever, because the room still had a writer."""
    record_id, _ = await create_record(db_engine)
    complaints: list[dict[str, Any]] = []
    asyncio.get_running_loop().set_exception_handler(
        lambda loop, context: complaints.append(context)
    )
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        socket = connection()
        async with serving(manager, room, socket) as (served,):
            authors = [Author(room, name) for name in "ABC"]
            if how == "its last step raises":
                real, calls = room._settle, 0

                def settle_fails_once(member: Any, result: Any) -> None:
                    nonlocal calls
                    calls += 1
                    real(member, result)
                    if calls == 1:
                        raise Panic("unexpected")

                monkeypatch.setattr(room, "_settle", settle_fails_once)
                room.closed = True  # what waits is settled by the writer's last step
            with room_logs(monkeypatch) as logs:
                # As the reader and ``Room.write`` do, without a turn of the loop in between.
                members = [room._enqueue(authors[0].update(), socket.user_id, socket)]
                members += [room._enqueue(a.update(), a.user_id, None) for a in authors[1:]]
                futures = [member.future for member in members[1:]]
                writer = room._writer
                assert writer is not None and not writer.done() and socket.waiting == 1
                if how == "cancelled before it starts":
                    writer.cancel()
                results = await asyncio.wait_for(
                    asyncio.gather(*futures, return_exceptions=True), 10
                )
                await asyncio.wait_for(asyncio.shield(served), 10)
            assert [type(result) for result in results] == [RoomClosedError] * 2
            assert (socket.close_code, socket.close_reason) == (CLOSE_ROOM_CLOSED, "room-closed")
            assert room.closed and room._writer is None and not room.unsettled()
            assert [e["log_level"] for e in events(logs, "room_writer_failed")] == ["error"]
            assert await update_count(db_engine, record_id) == 0  # nothing was attempted
            with pytest.raises(RoomClosedError):  # a later write does not wait for a writer
                await asyncio.wait_for(room.write(authors[1].update(), None), 10)
        # The room is rebuilt, and what the writers still hold is written there.
        await settle(manager)
        await manager.apply_update(record_id, authors[2].replica.get_update(), authors[2].user_id)
        assert "C1" in names((await manager.snapshot(record_id)).jsonld)
    del writer
    gc.collect()
    await loop_turns()
    assert complaints == []  # the writer's exception was read, and logged


async def test_maintenance_with_frames_read_ahead(db_engine: AsyncEngine) -> None:
    paused = False

    async def gate_is_closed() -> bool:
        return paused

    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine, write_gate=gate_is_closed)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        socket = connection()
        async with serving(manager, room, socket) as (served,):
            first = await hold_first(room, gate)
            author = Author(room, "N")
            before, during = author.updates(2), author.updates(2)
            feed(socket, *frames_of(before))
            await eventually(lambda: socket.waiting == 2)
            paused = True
            feed(socket, *frames_of(during))
            await eventually(lambda: socket.maintenance_dropped == 2)
            assert socket.waiting == 2
            gate.proceed.set()
            await outcomes([first])
            await eventually(lambda: socket.waiting == 0)
            assert (await update_rows(db_engine, record_id))[1:] == before
            paused = False
            feed(socket, create_update_message(author.update()))
            await asyncio.wait_for(asyncio.shield(served), 10)
            assert (socket.close_code, socket.close_reason) == (CLOSE_RESYNC, "resync")
        assert await update_count(db_engine, record_id) == 3
        again = connection()
        async with serving(manager, room, again, synced=False):
            feed(again, step_2(author.replica.get_update(room.ydoc.get_state())))
            await eventually(lambda: again.synced)
            assert names(project(room.ydoc))[2:] == ["N1", "N2", "N3", "N4", "N5"]


async def test_the_reader_waits_before_it_closes_with_resync(db_engine: AsyncEngine) -> None:
    """Contract 1.8d §2.5: the 4100 after maintenance closes the socket only when the updates
    read before it are settled (a dropped one may never skip the queue)."""
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        socket = connection()
        async with serving(manager, room, socket) as (served,):
            first = await hold_first(room, gate)
            author = Author(room, "N")
            kept = author.updates(2)
            feed(socket, *frames_of(kept))
            await eventually(lambda: socket.waiting == 2)
            socket.maintenance_dropped = 1
            feed(socket, create_update_message(author.update()))
            await loop_turns()
            assert socket.close_code is None
            gate.proceed.set()
            await outcomes([first])
            await asyncio.wait_for(asyncio.shield(served), 10)
            assert socket.close_code == CLOSE_RESYNC
        assert (await update_rows(db_engine, record_id))[1:] == kept


async def test_the_backlog_is_counted(db_engine: AsyncEngine) -> None:
    """The numbers of ``GET /internal/system/stats`` (contract 1.8d §2.7)."""
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (gate,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        first = await hold_first(room, gate)
        author = Author(room, "N")
        tasks = await enqueue(room, *((u, author.user_id) for u in author.updates(3)))
        waiting, oldest = manager.backlog()
        assert waiting == 4 and oldest > 0
        assert room.unsettled()[0].queued_at <= min(m.queued_at for m in room.unsettled())
        gate.proceed.set()
        await outcomes([first, *tasks])
        assert manager.backlog() == (0, 0.0)
        await manager.close(record_id, discard=False)  # the totals outlive the room
        assert (manager.counters.updates_written, manager.counters.batches_written) == (4, 2)
