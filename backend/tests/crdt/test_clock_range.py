"""Issue #345: updates with clocks yrs cannot hold, and the drafts that already store some.

Two updates of a client with ``edit_draft``, one struct at clock 2^32 - 1 and one at clock 0, were
both accepted, and yrs then panicked wherever the draft was encoded or loaded: nobody could open it
again. The room now refuses the first (contract 1.8b §3 item 14, ``lae.crdt.rooms`` invariant 13);
the walk over the bytes itself is tested in ``test_protocol.py``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import httpx
import pycrdt
import pytest
from pycrdt import Doc, Text, create_update_message
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.crdt import errors, rooms
from lae.crdt.client import CrdtWsError
from lae.crdt.protocol import YrsPanicError, decode_state_vector
from lae.crdt.rooms import (
    CLOSE_UNPROJECTABLE_UPDATE,
    FrozenDraftError,
    InMemoryRoomManager,
    Room,
    UnprojectableUpdateError,
    UnreadableDraftError,
    replay,
)
from lae.projection.project import record_map
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.crdt.helpers import (
    HOSTILE_CLIENT,
    STRING_OK,
    YClient,
    any_integer,
    assert_one_lineage,
    change,
    crafted_update,
    crash,
    crdt_settings,
    create_draft_from_state,
    create_record,
    draft_row,
    eventually,
    gc_block,
    load_fuzz_fixture,
    record_epoch,
    replica_of,
    root_item,
    running_server,
    section,
    settle,
    stored_lineage,
    subdocument,
    update_count,
    update_rows,
)
from tests.crdt.test_batching import Author, enqueue, feed, hold_first, holding, loop_turns, serving
from tests.crdt.test_protocol import SPLIT_PAIR
from tests.crdt.test_rooms import (
    add_name,
    append_rows,
    connection,
    events,
    manager_for,
    names,
    refuse_with,
    room_logs,
    step_2,
)
from tests.crdt.test_server import rpc, user_with_token

BASE: bytes = load_fuzz_fixture()["base"]
HIGH_CLOCKS = [2**31, 2**31 + 1, 2**32 - 2, 2**32 - 1, 2**32, 2**32 + 1]


@pytest.fixture
def logs(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    with room_logs(monkeypatch) as captured:
        yield captured


def at(clock: int, client: int = HOSTILE_CLIENT) -> bytes:
    """An update setting the root key ``dimension`` with one struct at ``clock``."""
    return crafted_update(section(client, clock, root_item("dimension", STRING_OK)))


HIGH, LOW = at(2**32 - 1), at(0)
POISONED_STATE = replay([BASE, HIGH]).get_update()
"""What a compaction before #345 made of ``HIGH`` on the base: still readable, but ``LOW`` on top
of it is not."""


# -- refused before anything sees them ----------------------------------------------------------


@pytest.mark.parametrize("clock", HIGH_CLOCKS)
async def test_the_room_refuses_a_clock_out_of_range(
    db_engine: AsyncEngine, clock: int, logs: list[dict[str, Any]]
) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        shadow = room._shadow
        for update in (at(clock), crafted_update(section(HOSTILE_CLIENT, 0, gc_block(clock)))):
            await refuse_with(manager, record_id, update, "clock-out-of-range")
        assert room._shadow is shadow, "nothing to rebuild: no document saw the update"
        assert (room.rows, await update_count(db_engine, record_id)) == (0, 0)
        assert [e["reason"] for e in events(logs, "update_refused")] == ["clock-out-of-range"] * 2
        await manager.apply_update(record_id, LOW, None)  # the same client, a clock it can have
        await assert_one_lineage(room, db_engine)


async def test_a_refused_clock_is_told_after_what_was_sent_before_is_stored(
    db_engine: AsyncEngine,
) -> None:
    """Contract 1.8d §3 item 7, for a refusal that never enters the queue."""
    record_id, _ = await create_record(db_engine)
    manager = manager_for(db_engine)
    (held,) = holding(manager, 1)
    async with manager:
        room = await manager.open(record_id)
        sender, peer = connection(), connection()
        async with serving(manager, room, sender, peer) as (served, _peer):
            first = await hold_first(room, held)
            author, other = Author(room, "Mine"), Author(room, "Other")
            good, never = author.updates(2)
            feed(sender, *(create_update_message(update) for update in (good, HIGH, never)))
            theirs = other.update()
            (written,) = await enqueue(room, (theirs, other.user_id))
            await eventually(lambda: sender.waiting == 1, what="the good one is read")
            await loop_turns()
            assert sender.close_code is None and not served.done()
            held.proceed.set()
            await asyncio.gather(first, written)
            await asyncio.wait_for(asyncio.shield(served), 10)
            assert (sender.close_code, sender.close_reason) == (
                CLOSE_UNPROJECTABLE_UPDATE,
                "unprojectable-update",
            )
            assert set((await update_rows(db_engine, record_id))[1:]) == {good, theirs}
            assert peer.close_code is None and not room.closed
            await assert_one_lineage(room, db_engine)


async def test_a_refused_clock_in_a_step_2_closes_with_4422(db_engine: AsyncEngine) -> None:
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        sender = connection()
        async with serving(manager, room, sender, synced=False) as (served,):
            feed(sender, step_2(HIGH))
            await asyncio.wait_for(asyncio.shield(served), 10)
            assert sender.close_code == CLOSE_UNPROJECTABLE_UPDATE
        assert await update_count(db_engine, record_id) == 0 and not room.closed


async def test_the_two_updates_of_the_issue_through_sockets_and_rpc(
    db_url: str, db_engine: AsyncEngine
) -> None:
    record_id, _ = await create_record(db_engine)
    _, alice_token = await user_with_token(db_engine, "Editor", "Alice")
    _, mallory_token = await user_with_token(db_engine, "Collaborator", "Mallory")
    async with running_server(crdt_settings(db_url)) as server, httpx.AsyncClient() as http:
        crdt = rpc(server, http)
        url = server.ws_url(record_id, token=mallory_token, epoch=0)
        async with YClient(server.ws_url(record_id, token=alice_token, epoch=0)) as alice:
            await alice.wait_synced()
            async with YClient(url) as mallory:
                await mallory.wait_synced()
                await mallory.send_raw(create_update_message(HIGH))
                assert await mallory.wait_closed() == (4422, "unprojectable-update")
            with pytest.raises(CrdtWsError) as refused:
                await crdt.apply_update(record_id, HIGH, None)
            assert (refused.value.status_code, refused.value.code, refused.value.params) == (
                422,
                errors.UNPROJECTABLE_UPDATE,
                {"record_id": str(record_id), "reason": "clock-out-of-range"},
            )
            assert await update_count(db_engine, record_id) == 0
            async with YClient(url) as mallory:
                await mallory.wait_synced()
                await mallory.send_raw(create_update_message(LOW))
                await eventually(
                    lambda: record_map(alice.doc).get("dimension") == "ok", what="alice has it"
                )
            add_name("Still editing")(alice.doc)
            await eventually(
                lambda: _has_rows(db_engine, record_id, 2), what="alice's edit is stored"
            )
            assert alice.close_code is None
        await crdt.close(record_id, discard=False)
        snapshot = await crdt.snapshot(record_id)
        assert names(snapshot.jsonld) == ["First name", "Still editing"]


async def _has_rows(engine: AsyncEngine, record_id: UUID, count: int) -> bool:
    return await update_count(engine, record_id) == count


async def test_an_update_that_leaves_the_document_unencodable_is_refused(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, logs: list[dict[str, Any]]
) -> None:
    """The second line of defence (``Room._encodable``), with the walk switched off: the pair of
    the issue is stopped at its second update, before it is stored."""
    record_id = await create_draft_from_state(db_engine, BASE)
    monkeypatch.setattr(rooms, "check_update", lambda update: None)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        await manager.apply_update(record_id, HIGH, None)
        await refuse_with(manager, record_id, LOW, "not-applicable")
        assert await update_rows(db_engine, record_id) == [HIGH]
        room.ydoc.get_update()
        assert not room.closed
        room.rows = 0  # nothing to compact at the end
    assert events(logs, "update_refused")


# -- drafts that already hold such rows ----------------------------------------------------------


async def test_a_stored_row_out_of_range_is_left_out_and_the_draft_is_frozen(
    db_engine: AsyncEngine, logs: list[dict[str, Any]]
) -> None:
    """The two rows of the issue, and an edit of somebody else after them."""
    record_id = await create_draft_from_state(db_engine, BASE)
    edit = change(replica_of(replay([BASE])), add_name("A co-editor's work"))
    await append_rows(db_engine, record_id, HIGH, LOW, edit)
    before = await update_rows(db_engine, record_id)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        assert room.frozen
        jsonld = room.snapshot(NOTHING_KNOWN).jsonld
        assert "A co-editor's work" in names(jsonld) and jsonld["dimension"] == "ok"
        room.ydoc.get_update()
        with pytest.raises(FrozenDraftError):
            await manager.apply_update(record_id, LOW, None)
        await manager.close(record_id, discard=False)
        assert await update_rows(db_engine, record_id) == before, "the evidence is kept"
        (refused,) = events(logs, "stored_update_refused")
        assert refused["record_id"] == str(record_id)
        assert [e["reason"] for e in events(logs, "draft_frozen")] == ["irregular"]

        await manager.close(record_id, discard=True)
        assert not (await manager.open(record_id)).frozen


UNREADABLE_IN_A_BROWSER = {
    "integer": crafted_update(
        section(HOSTILE_CLIENT, 0, root_item("dimension", any_integer(2**60 - 2)))
    ),
    "subdocument": crafted_update(section(HOSTILE_CLIENT, 0, subdocument(b"\x7e"))),
}
"""Issue #364: yrs reads both, Yjs throws."""


@pytest.mark.parametrize("shape", UNREADABLE_IN_A_BROWSER)
async def test_what_a_browser_cannot_read_is_refused(
    db_url: str, db_engine: AsyncEngine, shape: str
) -> None:
    """Through a socket (final 4400) and the RPC (422 ``LAE-CRDT-006``); others notice nothing."""
    update = UNREADABLE_IN_A_BROWSER[shape]
    record_id, _ = await create_record(db_engine)
    _, alice_token = await user_with_token(db_engine, "Editor", "Alice")
    _, mallory_token = await user_with_token(db_engine, "Collaborator", "Mallory")
    async with running_server(crdt_settings(db_url)) as server, httpx.AsyncClient() as http:
        async with YClient(server.ws_url(record_id, token=alice_token, epoch=0)) as alice:
            await alice.wait_synced()
            async with YClient(server.ws_url(record_id, token=mallory_token, epoch=0)) as mallory:
                await mallory.wait_synced()
                await mallory.send_raw(create_update_message(update))
                assert await mallory.wait_closed() == (4400, "protocol-error")
            with pytest.raises(CrdtWsError) as refused:
                await rpc(server, http).apply_update(record_id, update, None)
            assert (refused.value.status_code, refused.value.code) == (422, errors.INVALID_UPDATE)
            add_name("Still editing")(alice.doc)
            await eventually(
                lambda: _has_rows(db_engine, record_id, 1), what="alice's edit is stored"
            )
            assert alice.close_code is None
            assert HOSTILE_CLIENT not in decode_state_vector(alice.doc.get_state())


@pytest.mark.parametrize("shape", UNREADABLE_IN_A_BROWSER)
async def test_a_stored_row_a_browser_cannot_read_is_left_out(
    db_engine: AsyncEngine, logs: list[dict[str, Any]], shape: str
) -> None:
    """A row accepted before issue #364 is handled like the rows of issue #345: the draft opens
    read-only without it. Once compacted, yrs has written the value in a form a browser reads."""
    update = UNREADABLE_IN_A_BROWSER[shape]
    edit = change(replica_of(replay([BASE])), add_name("A co-editor's work"))
    compacted = await create_draft_from_state(db_engine, replay([BASE, update]).get_update())
    record_id = await create_draft_from_state(db_engine, BASE)
    await append_rows(db_engine, record_id, update, edit)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        assert room.frozen and "A co-editor's work" in names(room.snapshot(NOTHING_KNOWN).jsonld)
        assert HOSTILE_CLIENT not in decode_state_vector(room.ydoc.get_state())
        assert len(events(logs, "stored_update_refused")) == 1
        assert not (await manager.open(compacted)).frozen


async def test_work_that_rests_on_a_row_left_out_is_not_shown_either(
    db_engine: AsyncEngine, logs: list[dict[str, Any]]
) -> None:
    """What "everything else" means (contract 1.8b §3 item 15). A co-editor's row that names a
    struct of the refused row (here: a value set over the refused one) holds the same clock and is
    left out with it. A row that rests on *that* one passes the walk but cannot integrate: yrs
    keeps it pending, and neither the snapshot nor what a browser is sent shows it. Work that does
    not touch any of them is kept."""
    record_id = await create_draft_from_state(db_engine, BASE)

    def set_dimension(value: str) -> Any:
        return lambda doc: record_map(doc).__setitem__("dimension", value)

    replica = replica_of(replay([BASE, HIGH]))
    on_top = change(replica, set_dimension("set over the refused value"))
    on_that = change(replica, set_dimension("set over a co-editor's value"))
    apart = change(replica_of(replay([BASE])), add_name("A co-editor's work"))
    await append_rows(db_engine, record_id, HIGH, on_top, on_that, apart)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        assert room.frozen
        for doc in (room.ydoc, replay([room.ydoc.get_update()])):
            assert "dimension" not in record_map(doc)
        jsonld = room.snapshot(NOTHING_KNOWN).jsonld
        assert "dimension" not in jsonld and "A co-editor's work" in names(jsonld)
        await manager.close(record_id, discard=False)
        assert await update_rows(db_engine, record_id) == [HIGH, on_top, on_that, apart]
    assert [e["error"] for e in events(logs, "stored_update_refused")] == [
        f"clock {2**32 - 1}",
        f"origin {2**32 - 1}",
    ]


async def test_a_draft_whose_state_yrs_wrote_with_an_empty_string_is_not_frozen(
    db_engine: AsyncEngine, logs: list[dict[str, Any]]
) -> None:
    """Three updates of a real Yjs client that inserts inside a surrogate pair. All are accepted;
    the state yrs writes of them at unload holds an empty string, which the walk refuses in an
    update. The draft must stay editable through every reload."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        for update in SPLIT_PAIR:
            await manager.apply_update(record_id, update, None)
        for _ in range(2):
            await manager.close(record_id, discard=False)  # compacts: the state is yrs's own
            assert await update_count(db_engine, record_id) == 0
            room = await manager.open(record_id)
            assert not room.frozen and room.compactable
            await manager.apply_update(
                record_id, change(replica_of(room.ydoc), add_name("Still editable")), None
            )
        assert names(room.snapshot(NOTHING_KNOWN).jsonld).count("Still editable") == 2
        # Not ``assert_one_lineage``: its canonical form refuses the empty string as well.
        stored = replay(await stored_lineage(db_engine, record_id))
        for doc in (stored, room._shadow):
            assert decode_state_vector(doc.get_state()) == decode_state_vector(
                room.ydoc.get_state()
            )
            assert str(doc.get("t", type=Text)) == str(room.ydoc.get("t", type=Text))
    assert not events(logs, "stored_update_refused") and not events(logs, "draft_frozen")


async def unreadable_draft(engine: AsyncEngine) -> UUID:
    record_id = await create_draft_from_state(engine, POISONED_STATE)
    await append_rows(engine, record_id, LOW)
    with pytest.raises(BaseException, match="panic|called") as panicked:  # what yrs makes of it
        replay([POISONED_STATE, LOW]).get_update()
    assert not isinstance(panicked.value, Exception)
    return record_id


async def test_a_state_out_of_range_that_yrs_still_reads_opens_frozen(
    db_engine: AsyncEngine,
) -> None:
    record_id = await create_draft_from_state(db_engine, POISONED_STATE)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        assert room.frozen
        assert names(room.snapshot(NOTHING_KNOWN).jsonld)


async def test_an_unreadable_draft_is_an_error_and_discarding_it_the_remedy(
    db_engine: AsyncEngine, logs: list[dict[str, Any]]
) -> None:
    other_id, _ = await create_record(db_engine)
    record_id = await unreadable_draft(db_engine)
    stored = await draft_row(db_engine, record_id)
    assert stored is not None
    async with manager_for(db_engine) as manager:
        other = await manager.open(other_id)
        for _ in range(2):  # and again: no lock is held, no room left behind
            with pytest.raises(UnreadableDraftError):
                await manager.open(record_id)
            with pytest.raises(UnreadableDraftError):
                await manager.snapshot(record_id)
            with pytest.raises(UnreadableDraftError):
                await manager.apply_update(record_id, LOW, None)
        assert await manager.get(record_id) is None and not manager._tasks
        assert {e["record_id"] for e in events(logs, "draft_unreadable")} == {str(record_id)}
        row = await draft_row(db_engine, record_id)
        assert row is not None and row.state == stored.state  # nothing was changed
        assert await update_rows(db_engine, record_id) == [LOW]

        edit = change(replica_of(other.ydoc), add_name("Unaffected"))
        await manager.apply_update(other_id, edit, None)
        assert await manager.evict_idle() == [] and not other.closed

        await manager.close(record_id, discard=True)
        assert await draft_row(db_engine, record_id) is None
        room = await manager.open(record_id)
        assert not room.frozen and room.draft_epoch == await record_epoch(db_engine, record_id)
        await manager.apply_update(record_id, LOW, None)
        await assert_one_lineage(room, db_engine)


async def test_a_state_that_is_not_an_update_is_unreadable(
    db_engine: AsyncEngine, logs: list[dict[str, Any]]
) -> None:
    record_id = await create_draft_from_state(db_engine, b"\xff\xff\xff")
    async with manager_for(db_engine) as manager:
        with pytest.raises(UnreadableDraftError):
            await manager.open(record_id)
        assert events(logs, "draft_unreadable")
        await manager.close(record_id, discard=True)
        await manager.open(record_id)


async def test_what_a_client_of_an_unreadable_draft_is_told(
    db_url: str, db_engine: AsyncEngine
) -> None:
    record_id = await unreadable_draft(db_engine)
    _, token = await user_with_token(db_engine, "Editor")
    async with running_server(crdt_settings(db_url)) as server, httpx.AsyncClient() as http:
        crdt = rpc(server, http)
        async with YClient(server.ws_url(record_id, token=token, epoch=0)) as alice:
            assert await alice.wait_closed() == (4423, "unreadable-draft")
        for call in (
            crdt.open(record_id),
            crdt.snapshot(record_id),
            crdt.apply_update(record_id, LOW, None),
        ):
            with pytest.raises(CrdtWsError) as refused:
                await call
            assert (refused.value.status_code, refused.value.code, refused.value.params) == (
                409,
                errors.UNREADABLE_DRAFT,
                {"record_id": str(record_id)},
            )
        await crdt.close(record_id, discard=True)
        epoch = await record_epoch(db_engine, record_id)
        async with YClient(server.ws_url(record_id, token=token, epoch=epoch)) as alice:
            await alice.wait_synced()
            assert names(alice.project()) == ["First name"]


# -- a panic in a room in memory -----------------------------------------------------------------


async def panicking_room(manager: InMemoryRoomManager, engine: AsyncEngine) -> Room:
    """A room whose document yrs cannot encode: not reachable by an update any more, so its
    documents are written to behind its back."""
    room = await manager.open(await create_draft_from_state(engine, BASE))
    await manager.apply_update(room.record_id, at(0, client=77), None)  # a row to compact
    for update in (HIGH, LOW):
        for doc in (room.ydoc, room._shadow):
            try:
                doc.apply_update(update)
            except BaseException as exc:
                assert not isinstance(exc, Exception)
    return room


async def test_a_panic_at_the_unload_compaction_keeps_the_rows_and_ends_the_room(
    db_engine: AsyncEngine, logs: list[dict[str, Any]]
) -> None:
    manager = manager_for(db_engine, sweep_seconds=0.02)
    async with manager:
        room = await panicking_room(manager, db_engine)
        manager.idle_seconds = 0.0
        await eventually(lambda: room.closed and not manager._rooms, what="the sweep evicts it")
        assert events(logs, "compaction_failed")
        assert manager._sweeper is not None and not manager._sweeper.done()
        assert await update_count(db_engine, room.record_id) == 1
        again = await manager.open(room.record_id)  # what is stored was never affected
        assert decode_state_vector(again.ydoc.get_state())[77] == 1


async def test_a_panic_while_a_socket_is_served_ends_that_socket_only(
    db_engine: AsyncEngine,
) -> None:
    async with manager_for(db_engine) as manager:
        fine = await manager.open((await create_record(db_engine))[0])
        room = await panicking_room(manager, db_engine)
        sender = connection()
        served = asyncio.create_task(manager.serve(room, sender))
        await eventually(lambda: sender in room.connections, what="joined")
        empty: Doc[Any] = Doc()
        feed(sender, pycrdt.create_sync_message(empty))  # its answer is the whole document
        await asyncio.wait_for(served, 10)
        assert sender.close_code is not None
        with pytest.raises((*RoomErrors, UnprojectableUpdateError)):
            await room.write(at(0, client=78), None)
        await settle(manager)
        await manager.apply_update(fine.record_id, LOW, None)
        await assert_one_lineage(fine, db_engine)
        await crash(manager)


RoomErrors = (rooms.RoomFailedError, rooms.RoomClosedError, YrsPanicError)
