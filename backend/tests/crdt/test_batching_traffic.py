"""Batched room writes under random traffic on several sockets (issue #179; added by the review
of PR #342).

``test_batching.py`` forces one interleaving per test and freezes the clock that times the checks.
Here the reader, the writer and the limits run together, from seeded traffic, with the real clock
or with one that makes every check slow, so that the writer yields inside its batches. What is
checked is what a client relies on: the answer to a sync step 1 holds everything its socket sent
before (contract 1.8d §2.5; ``RecordSession.whenSaved``, issue #326), and a refusal touches only
what its sender sent after it (§3 item 7).

CI runs a few seeds. Locally: ``LAE_BATCH_TRAFFIC_SEEDS=200``.
"""

from __future__ import annotations

import asyncio
import os
import random
import time
from typing import Any
from uuid import UUID

import pycrdt
import pytest
from pycrdt import Doc, YMessageType, YSyncMessageType, create_sync_message, create_update_message
from sqlalchemy.ext.asyncio import AsyncEngine
from uuid_utils.compat import uuid7

from lae.crdt import rooms
from lae.crdt.protocol import encode_awareness
from lae.crdt.rooms import (
    CLOSE_EJECTED,
    CLOSE_ROOM_CLOSED,
    CLOSE_UNPROJECTABLE_UPDATE,
    Connection,
    Room,
)
from lae.projection import project
from tests.crdt.helpers import (
    assert_one_lineage,
    bad_update,
    create_record,
    eventually,
    update_rows,
)
from tests.crdt.test_batching import (
    Author,
    feed,
    frames_of,
    hold_first,
    holding,
    loop_turns,
    outcomes,
    rows_with_ids,
    serving,
)
from tests.crdt.test_rooms import FakeChannel, connection, manager_for, names

SEEDS = range(int(os.environ.get("LAE_BATCH_TRAFFIC_SEEDS", "4")))
WAIT_SECONDS = 60.0
"""The test engine opens a connection per transaction, so a run of a hundred batches of one takes
seconds, more on a busy machine."""


class Witness(FakeChannel):
    """Records, for every answer to a sync step 1, what was stored and applied when it was sent."""

    def __init__(self, engine: AsyncEngine, record_id: UUID, room: Room) -> None:
        super().__init__()
        self.engine = engine
        self.record_id = record_id
        self.room = room
        self.answers: list[tuple[set[bytes], list[str], bytes]] = []

    async def send(self, message: bytes) -> None:
        if message[0] == YMessageType.SYNC and message[1] == YSyncMessageType.SYNC_STEP2:
            applied = names(project(self.room.ydoc))  # before any await: as the answer was made
            stored = set(await update_rows(self.engine, self.record_id))
            self.answers.append((stored, applied, message))
        await super().send(message)


async def all_read(room: Room, *sockets: Connection) -> None:
    """Wait until the sockets' frames are all read and nothing of them waits in the room."""

    def quiet() -> bool:
        return not room.unsettled() and all(
            s.waiting == 0 and s.channel.incoming.empty()  # type: ignore[attr-defined]
            for s in sockets
        )

    calm = 0
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        calm = calm + 1 if quiet() else 0
        if calm >= 5:  # a frame is between the queue and the room for one turn at most
            return
        await asyncio.sleep(0 if calm else 0.001)
    raise AssertionError("the sockets' frames were not all read")


def ticking(step: float) -> Any:
    """A clock for ``rooms._clock`` that advances by ``step`` at every reading: every check
    "takes" that long, whatever the machine does."""
    now = 0.0

    def clock() -> float:
        nonlocal now
        now += step
        return now

    return clock


@pytest.mark.parametrize("clock", ["real", "slow"])
@pytest.mark.parametrize("seed", SEEDS)
async def test_every_answer_to_a_step_1_holds_what_its_socket_sent_before(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, seed: int, clock: str
) -> None:
    """Contract 1.8d §2.5, with batches split by every limit, awareness in between, back-pressure,
    and (``slow``) the writer yielding after every check."""
    rng = random.Random(1790 + seed)
    monkeypatch.setattr(rooms, "BATCH_UPDATES", rng.choice([1, 2, 5, 128]))
    monkeypatch.setattr(rooms, "CONNECTION_UPDATES", rng.choice([1, 2, 7, 64]))
    if clock == "slow":  # each check 3 ms: a yield after each, a batch of at most nine
        monkeypatch.setattr(rooms, "_clock", ticking(0.003))
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        users = [uuid7(), uuid7()]
        sockets = [connection(users[n % 2]) for n in range(3)]
        for socket in sockets:
            socket.channel = Witness(db_engine, record_id, room)
        async with serving(manager, room, *sockets):
            authors = [Author(room, f"s{n}-", socket.user_id) for n, socket in enumerate(sockets)]
            sent: list[list[bytes]] = [[] for _ in sockets]
            asked: list[list[int]] = [[] for _ in sockets]  # updates sent before each step 1
            for _ in range(rng.randint(40, 120)):
                n = rng.randrange(len(sockets))
                choice = rng.random()
                if choice < 0.70:
                    update = authors[n].update()
                    sent[n].append(update)
                    feed(sockets[n], create_update_message(update))
                elif choice < 0.85:
                    asked[n].append(len(sent[n]))
                    feed(sockets[n], create_sync_message(Doc()))
                else:
                    state = encode_awareness([(1000 + n, rng.randrange(1, 1 << 20), {"c": 1})])
                    feed(
                        sockets[n],
                        bytes([YMessageType.AWARENESS]) + pycrdt.write_var_uint(len(state)) + state,
                    )
                if rng.random() < 0.3:
                    await asyncio.sleep(0)
            for n, socket in enumerate(sockets):  # a last one behind everything
                asked[n].append(len(sent[n]))
                feed(socket, create_sync_message(Doc()))
            await eventually(
                lambda: all(
                    len(s.channel.answers) == len(a)  # type: ignore[attr-defined]
                    for s, a in zip(sockets, asked, strict=True)
                ),
                seconds=WAIT_SECONDS,
                what="every step 1 answered",
            )
            assert all(s.close_code is None for s in sockets)
            for n, socket in enumerate(sockets):
                channel = socket.channel
                assert isinstance(channel, Witness)
                for before, (stored, applied, message) in zip(
                    asked[n], channel.answers, strict=True
                ):
                    mine = sent[n][:before]
                    assert set(mine) <= stored, "answered before its updates were stored"
                    expected = [f"s{n}-{k}" for k in range(1, before + 1)]
                    assert [x for x in applied if x.startswith(f"s{n}-")][:before] == expected
                    asking: Doc[Any] = Doc()
                    pycrdt.handle_sync_message(message[1:], asking)
                    shown = [x for x in names(project(asking)) if x.startswith(f"s{n}-")]
                    assert shown[:before] == expected, "the answer lacks an update sent before it"
            rows = [update for _id, update in await rows_with_ids(db_engine, record_id)]
            for mine in sent:  # each socket's updates in the order it sent them, none lost
                assert [update for update in rows if update in set(mine)] == mine
            assert len(rows) == sum(map(len, sent))
            await assert_one_lineage(room, db_engine)


@pytest.mark.parametrize("seed", SEEDS)
async def test_nothing_behind_a_refused_update_is_stored_or_answered(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """Invariant 7 from random traffic: one socket sends a bad update somewhere; what it sent
    before is stored, nothing it sent after is, no step 1 behind it is answered, and the other
    sockets lose nothing."""
    rng = random.Random(4422 + seed)
    monkeypatch.setattr(rooms, "BATCH_UPDATES", rng.choice([1, 3, 128]))
    monkeypatch.setattr(rooms, "CONNECTION_UPDATES", rng.choice([2, 64]))
    monkeypatch.setattr(rooms, "_clock", ticking(rng.choice([0.0, 0.003])))
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    held = rng.random() < 0.5
    gate = holding(manager, 1)[0] if held else None
    async with manager:
        room = await manager.open(record_id)
        same_user = uuid7()
        bad, twin, other = connection(same_user), connection(same_user), connection()
        for socket in (bad, twin, other):
            socket.channel = Witness(db_engine, record_id, room)
        async with serving(manager, room, bad, twin, other) as (served, *_rest):
            first = await hold_first(room, gate) if gate is not None else None
            authors = {
                s: Author(room, f"{label}-", s.user_id)
                for s, label in ((bad, "b"), (twin, "t"), (other, "o"))
            }
            sent: dict[Connection, list[bytes]] = {bad: [], twin: [], other: []}
            before_bad: list[bytes] = []
            refused_at = rng.randint(0, 12)
            asked_before = 0
            done = False
            for _ in range(30):
                socket = rng.choice([bad, twin, other])
                if socket is bad and not done and len(sent[bad]) == refused_at:
                    before_bad = list(sent[bad])
                    feed(bad, create_update_message(bad_update()))
                    done = True
                    continue
                if rng.random() < 0.2:
                    if socket is bad and not done:
                        asked_before += 1
                    feed(socket, create_sync_message(Doc()))
                    continue
                update = authors[socket].update()
                sent[socket].append(update)
                feed(socket, create_update_message(update))
                if rng.random() < 0.3:
                    await asyncio.sleep(0)
            if not done:
                before_bad = list(sent[bad])
                feed(bad, create_update_message(bad_update()))
            feed(bad, create_sync_message(Doc()))
            if first is not None and gate is not None:
                await loop_turns(30)
                assert bad.close_code is None  # nothing is told while the batch before it is held
                gate.proceed.set()
                await outcomes([first])
            await asyncio.wait_for(asyncio.shield(served), WAIT_SECONDS)
            assert bad.close_code == CLOSE_UNPROJECTABLE_UPDATE
            await all_read(room, twin, other)
            rows = [update for _id, update in await rows_with_ids(db_engine, record_id)]
            mine = [update for update in rows if update in set(sent[bad])]
            assert mine == before_bad, "what was sent before the refused update, and only that"
            for socket in (twin, other):
                assert [u for u in rows if u in set(sent[socket])] == sent[socket]
                assert socket.close_code is None
            channel = bad.channel
            assert isinstance(channel, Witness)
            assert len(channel.answers) == asked_before  # none behind the refused update
            assert not room.closed
            await assert_one_lineage(room, db_engine)


async def test_a_member_in_a_batch_survives_its_sockets_ejection_during_the_checks(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract §4, "eject": with slow checks the writer yields inside a batch; the members
    already checked are stored, the socket's later ones are dropped, and nothing is half done."""
    monkeypatch.setattr(rooms, "_clock", ticking(0.003))
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        ejected, stays = connection(), connection()
        async with serving(manager, room, ejected, stays) as (served, _other):
            gone = Author(room, "Gone", ejected.user_id).updates(6)
            kept = Author(room, "Kept", stays.user_id).updates(6)
            checked: list[bytes] = []
            in_batch: list[bytes] = []
            real = room._check

            def check(update: bytes) -> None:
                real(update)
                checked.append(update)
                if len(checked) == 3:  # the writer yields after this check; the batch goes on
                    in_batch.extend(m.update for m in room._batch)
                    ejected.close(CLOSE_EJECTED, "ejected")

            room._check = check  # type: ignore[method-assign]
            feed(ejected, *frames_of(gone))
            feed(stays, *frames_of(kept))
            await asyncio.wait_for(asyncio.shield(served), 10)
            await eventually(lambda: stays.waiting == 0 and not room.unsettled())
            assert ejected.close_code == CLOSE_EJECTED and stays.close_code is None
            rows = await update_rows(db_engine, record_id)
            assert [u for u in rows if u in set(kept)] == kept
            stored_gone = [u for u in rows if u in set(gone)]
            assert stored_gone == gone[: len(stored_gone)]  # a prefix, in order
            assert set(u for u in in_batch if u in set(gone)) <= set(stored_gone)
            assert len(stored_gone) < len(gone)  # the ones not checked yet were dropped
            await assert_one_lineage(room, db_engine)


async def test_a_retirement_between_the_updates_and_the_step_1_gives_no_answer(
    db_engine: AsyncEngine,
) -> None:
    """The room retires at its row bound between a socket's updates and its step 1: the socket is
    closed with 1012 and gets no answer that would claim its unsaved updates."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine, retire_rows=2) as manager:
        room = await manager.open(record_id)
        socket = connection()
        socket.channel = Witness(db_engine, record_id, room)
        async with serving(manager, room, socket) as (served,):
            updates = Author(room, "N", socket.user_id).updates(6)
            feed(socket, *frames_of(updates), create_sync_message(Doc()))
            await asyncio.wait_for(asyncio.shield(served), 20)
            assert socket.close_code == CLOSE_ROOM_CLOSED
            channel = socket.channel
            assert isinstance(channel, Witness)
            for stored, _applied, _message in channel.answers:
                assert set(updates) <= stored
        assert room.closed
