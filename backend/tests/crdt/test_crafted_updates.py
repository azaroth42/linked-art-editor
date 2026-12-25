"""Issue #215, second review of PR #225: crafted updates that integrate completely.

The room accepts an update when it integrates completely in the shadow (invariant 9), and then
treats ``Doc.get_update()`` applied to a new ``Doc`` as the same document: the shadow rebuilt
after a refusal, the compacted state, the reload. That holds for what an honest Yjs client
encodes. It does not hold for every update that decodes and integrates completely:

- an item whose origins are not what an editor produces (here: left origin and right origin are
  the same item) is integrated by yrs one way when it arrives and another way when the whole
  document is integrated again from ``get_update()``;
- an update that lists one client twice, the later clocks first, is integrated by yrs in that
  order (``Update::decode`` appends the second section to the first), and ``get_update()``
  encodes the result in clock order. (Since issue #345 such an update is refused as not an update:
  if the two lists overlap, yrs writes one struct over another.)

Either makes the reloaded draft, and the shadow after any refusal, another document than the
live one. With the entry key ``_order`` the other document is unprojectable: the state #215
exists to prevent. Each update below is one a client with ``edit_draft`` can send as bytes; no
browser produces it. Recorded in ``docs/questions.md``, Issue #215 item 9.

These tests were ``xfail(strict=True)`` until issue #226 closed the finding (contract
``docs/contracts/1.8c-one-lineage.md``, ADR-0070): the room's document, its shadow and every
reload are now replays of one lineage (``lae.crdt.rooms`` invariant 10), never rebuilt from
``get_update()``, and a compaction (only at load and unload) is written only if a replay of it is
the same document. The only edit to tests 1 and 3 is the compaction call: a live room no longer
compacts, so ``room.compact()`` became the unload compaction, ``close(discard=False)``. The
builders of the crafted updates live in ``tests/crdt/helpers.py``; the fuzz uses them too.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pycrdt import Doc
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.crdt import projectable
from lae.crdt.protocol import is_integrated
from lae.crdt.rooms import CLOSE_ROOM_CLOSED, FrozenDraftError, InvalidUpdateError
from lae.projection.project import record_map
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.crdt.helpers import (
    HOSTILE_CLIENT,
    NO_DELETES,
    STRING_OK,
    assert_one_lineage,
    bad_update,
    crafted_update,
    crash,
    create_record,
    draft_row,
    eventually,
    order_between_itself,
    reorder_first_name,
    replica_of,
    root_item,
    section,
    settle,
    update_count,
    update_rows,
    var_uint,
)
from tests.crdt.test_rooms import (
    assert_in_step,
    connection,
    events,
    manager_for,
    refuse_with,
    room_logs,
)


async def test_a_crafted_item_does_not_change_the_draft_at_the_next_reload(
    db_engine: AsyncEngine,
) -> None:
    """Contract §3 item 3: the document rebuilt from the rows is the one the checks approved."""
    record_id, _ = await create_record(db_engine)
    first = manager_for(db_engine)
    await first.start()
    room = await first.open(record_id)
    crafted = order_between_itself(await reorder_first_name(first, record_id, room))

    await first.apply_update(record_id, crafted, None)  # complete and projectable: accepted
    assert await update_count(db_engine, record_id) == 3
    approved = room.snapshot(NOTHING_KNOWN).jsonld
    await first.close(record_id, discard=False)
    await crash(first)

    async with manager_for(db_engine) as second:
        reloaded = await second.open(record_id)
        # As the room is: the first name has no ``_order`` any more (LAE-PROJ-005).
        assert projectable.refusal_reason(reloaded.ydoc, "en") is None
        assert reloaded.snapshot(NOTHING_KNOWN).jsonld == approved


async def test_a_crafted_item_does_not_make_the_room_refuse_every_later_edit(
    db_engine: AsyncEngine,
) -> None:
    """Contract §3 item 4: the shadow rebuilt after a refusal is the live document."""
    record_id, _ = await create_record(db_engine)
    async with manager_for(db_engine) as manager:
        room = await manager.open(record_id)
        crafted = order_between_itself(await reorder_first_name(manager, record_id, room))
        await manager.apply_update(record_id, crafted, None)
        assert_in_step(room)

        await refuse_with(manager, record_id, bad_update(), "LAE-PROJ-005")  # rebuilds the shadow
        # The live document is projectable, so a harmless edit must be accepted. As the room
        # is, the rebuilt shadow has lost ``_order`` and every edit is refused (4422 on a
        # socket: each refused editor loses its unsent changes).
        assert projectable.refusal_reason(room.ydoc, "en") is None
        harmless: Doc[Any] = Doc()  # a root key needs no dependency
        record_map(harmless)["dimension"] = "plain"
        await manager.apply_update(record_id, harmless.get_update(), None)
        assert room.snapshot(NOTHING_KNOWN).jsonld["dimension"] == "plain"
        assert_in_step(room)


async def test_an_update_listing_a_client_twice_is_refused(db_engine: AsyncEngine) -> None:
    """No browser writes one, Yjs keeps only the second list, and yrs integrates the lists in their
    order, over each other if they overlap (issue #345: memory corruption). In one list, in the
    order of the clock, the same items are accepted and survive the reload."""
    record_id, _ = await create_record(db_engine)
    first = manager_for(db_engine)
    await first.start()
    room = await first.open(record_id)
    # The client's clock 1 first, then its clock 0: yrs integrates them in that order.
    twice = (
        var_uint(2)
        + section(HOSTILE_CLIENT, 1, root_item("dimension", STRING_OK))
        + section(HOSTILE_CLIENT, 0, root_item("dimension", STRING_OK))
        + NO_DELETES
    )
    probe: Doc[Any] = replica_of(room.ydoc)
    probe.apply_update(twice)
    assert is_integrated(probe, twice)  # so only the bytes tell
    with pytest.raises(InvalidUpdateError):
        await first.apply_update(record_id, twice, None)
    assert "dimension" not in room.snapshot(NOTHING_KNOWN).jsonld and room.rows == 0

    item = root_item("dimension", STRING_OK)
    await first.apply_update(
        record_id, crafted_update(section(HOSTILE_CLIENT, 0, item, item)), None
    )
    approved = room.snapshot(NOTHING_KNOWN).jsonld
    assert approved["dimension"] == "ok"
    await first.close(record_id, discard=False)
    await crash(first)

    async with manager_for(db_engine) as second:
        reloaded = await second.open(record_id)
        assert reloaded.snapshot(NOTHING_KNOWN).jsonld == approved


# -- contract 1.8c §6 tests 4 and 5: a compaction that would change the draft is refused --------


async def test_the_compaction_of_a_crafted_draft_is_refused_and_its_rows_kept(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    first = manager_for(db_engine)
    await first.start()
    room = await first.open(record_id)
    crafted = order_between_itself(await reorder_first_name(first, record_id, room))
    await first.apply_update(record_id, crafted, None)
    approved = room.snapshot(NOTHING_KNOWN).jsonld
    before = await draft_row(db_engine, record_id)
    rows = await update_rows(db_engine, record_id)
    assert before is not None and len(rows) == 3

    with room_logs(monkeypatch) as logs:
        await first.close(record_id, discard=False)  # the compaction at unload: refused
    (refused,) = events(logs, "compaction_refused")
    assert refused["log_level"] == "error"
    assert (refused["differs"], refused["when"], refused["rows"]) == ("projection", "unload", 3)
    assert (refused["record_id"], refused["draft_epoch"]) == (str(record_id), 0)
    assert await update_rows(db_engine, record_id) == rows
    after = await draft_row(db_engine, record_id)
    assert after is not None and after.state == before.state
    await first.stop()

    async with manager_for(db_engine) as second:
        with room_logs(monkeypatch) as logs:
            reloaded = await second.open(record_id)
        (refused,) = events(logs, "compaction_refused")
        assert (refused["differs"], refused["when"], refused["rows"]) == ("projection", "load", 3)
        assert not reloaded.compactable and not reloaded.frozen
        assert reloaded.rows == 3
        assert await update_rows(db_engine, record_id) == rows
        assert reloaded.snapshot(NOTHING_KNOWN).jsonld == approved
        await assert_one_lineage(reloaded, db_engine)


async def test_an_uncompactable_room_is_not_retired_before_the_freeze_bound(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await create_record(db_engine)
    with room_logs(monkeypatch) as logs:
        async with manager_for(db_engine, retire_rows=3, freeze_rows=8) as manager:
            room = await manager.open(record_id)
            assert room.compactable  # a new draft
            crafted = order_between_itself(await reorder_first_name(manager, record_id, room))
            await manager.apply_update(record_id, crafted, None)  # the third row: retires
            await settle(manager)
            assert room.closed
            assert [e["when"] for e in events(logs, "compaction_refused")] == ["unload"]
            assert await update_count(db_engine, record_id) == 3

            room = await manager.open(record_id)  # refused at load too: not compactable
            assert [e["when"] for e in events(logs, "compaction_refused")] == ["unload", "load"]
            assert not room.compactable and not room.frozen and room.rows == 3
            approved = room.snapshot(NOTHING_KNOWN).jsonld
            retiring = len(events(logs, "room_retiring"))
            socket = connection()
            serving = asyncio.create_task(manager.serve(room, socket))
            await eventually(lambda: socket in room.connections)

            for number in range(4, 8):  # harmless: a root key needs no dependency
                harmless: Doc[Any] = Doc()
                record_map(harmless)["dimension"] = f"plain {number}"
                await manager.apply_update(record_id, harmless.get_update(), None)
                await settle(manager)
                assert room.rows == number and not room.closed
                assert await manager.get(record_id) is room
            assert len(events(logs, "room_retiring")) == retiring
            await assert_one_lineage(room, db_engine)
            approved = room.snapshot(NOTHING_KNOWN).jsonld

            eighth: Doc[Any] = Doc()
            record_map(eighth)["dimension"] = "plain 8"
            await manager.apply_update(record_id, eighth.get_update(), None)  # 8 rows
            approved = room.snapshot(NOTHING_KNOWN).jsonld
            await asyncio.wait_for(serving, 10)
            await settle(manager)
            assert (socket.close_code, socket.close_reason) == (CLOSE_ROOM_CLOSED, "room-closed")
            (event,) = events(logs, "room_retiring")[retiring:]
            assert event["compactable"] is False and event["rows"] == 8
            rows = await update_rows(db_engine, record_id)
            assert len(rows) == 8  # nothing compacted

            frozen = await manager.open(record_id)
            assert frozen.frozen
            (event,) = [e for e in events(logs, "draft_frozen") if e["reason"] == "uncompactable"]
            assert (event["record_id"], event["draft_epoch"]) == (str(record_id), 0)
            assert frozen.snapshot(NOTHING_KNOWN).jsonld == approved
            late: Doc[Any] = Doc()
            record_map(late)["dimension"] = "too late"
            with pytest.raises(FrozenDraftError):
                await manager.apply_update(record_id, late.get_update(), None)
            assert await update_rows(db_engine, record_id) == rows

            await manager.close(record_id, discard=True)
            assert await draft_row(db_engine, record_id) is None
            fresh = await manager.open(record_id)  # a new epoch, hydrated
            assert not fresh.frozen and fresh.compactable and fresh.draft_epoch == 1
            assert fresh._lineage == [(await draft_row(db_engine, record_id)).state]  # type: ignore[union-attr]


async def test_an_uncompactable_room_freezes_at_the_byte_bound_too(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 1.8c §2.5: ``freeze_bytes`` retires an uncompactable room and freezes its reload
    like ``freeze_rows`` (added by the review of PR #308: without the byte bound at the load no
    other test failed, and the room would retire again after every write)."""
    record_id, _ = await create_record(db_engine)
    with room_logs(monkeypatch) as logs:
        async with manager_for(db_engine, freeze_bytes=2_000) as manager:
            room = await manager.open(record_id)
            crafted = order_between_itself(await reorder_first_name(manager, record_id, room))
            await manager.apply_update(record_id, crafted, None)
            await manager.close(record_id, discard=False)  # refused at unload
            room = await manager.open(record_id)  # and at load: not compactable
            assert not room.compactable and not room.frozen and room.rows == 3
            assert room.row_bytes < 2_000

            large: Doc[Any] = Doc()
            record_map(large)["dimension"] = "x" * 2_000
            await manager.apply_update(record_id, large.get_update(), None)  # not refused
            assert room.rows == 4 and room.row_bytes >= 2_000 and room.retiring
            approved = room.snapshot(NOTHING_KNOWN).jsonld
            await settle(manager)
            assert room.closed
            (event,) = events(logs, "room_retiring")
            assert event["compactable"] is False and event["row_bytes"] == room.row_bytes
            assert await update_count(db_engine, record_id) == 4  # nothing compacted

            frozen = await manager.open(record_id)
            assert frozen.frozen and frozen.snapshot(NOTHING_KNOWN).jsonld == approved
            (event,) = [e for e in events(logs, "draft_frozen") if e["reason"] == "uncompactable"]
            assert event["record_id"] == str(record_id)
            with pytest.raises(FrozenDraftError):
                await manager.apply_update(record_id, large.get_update(), None)
            assert await update_count(db_engine, record_id) == 4
