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
  encodes the result in clock order.

Either makes the reloaded draft, and the shadow after any refusal, another document than the
live one. With the entry key ``_order`` the other document is unprojectable: the state #215
exists to prevent. Each update below is one a client with ``edit_draft`` can send as bytes; no
browser produces it. Recorded in ``docs/questions.md``, Issue #215 item 9.

The tests are ``xfail(strict=True)``: they fail as the room is, and must be turned into plain
tests by the change that closes the finding.
"""

from __future__ import annotations

from typing import Any

import pycrdt
import pytest
from pycrdt import Doc
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.crdt import projectable
from lae.crdt.protocol import decode_state_vector, is_integrated
from lae.crdt.rooms import Room
from lae.projection import ops
from lae.projection.project import record_map
from tests.crdt.helpers import bad_update, crash, create_record, replica_of, update_count
from tests.crdt.test_rooms import assert_in_step, manager_for, refuse_with

HOSTILE_CLIENT = 4242
FLOAT32_THREE = bytes([0x7C, 0x40, 0x40, 0x00, 0x00])  # lib0 "any": float32 3.0
STRING_OK = bytes([0x77, 0x02]) + b"ok"  # lib0 "any": the string "ok"
NO_DELETES = b"\x00"

FINDING = "docs/questions.md, Issue #215 item 9: a rebuild is not the live document"


def var_uint(value: int) -> bytes:
    return pycrdt.write_var_uint(value)


def var_string(text: str) -> bytes:
    data = text.encode()
    return var_uint(len(data)) + data


def section(client: int, clock: int, *structs: bytes) -> bytes:
    """One client's structs in a Yjs v1 update, the first at ``clock``."""
    return var_uint(len(structs)) + var_uint(client) + var_uint(clock) + b"".join(structs)


def item_between(origin: tuple[int, int], right_origin: tuple[int, int], value: bytes) -> bytes:
    """An item holding one "any" value, with both origins given (so no parent is encoded)."""
    info = 0x08 | 0x80 | 0x40  # content "any", has origin, has right origin
    ids = b"".join(var_uint(part) for part in (*origin, *right_origin))
    return bytes([info]) + ids + var_uint(1) + value


def root_item(key: str, value: bytes) -> bytes:
    """An item setting ``key`` of the root map ``record`` to one "any" value, without origins."""
    info = 0x08 | 0x20  # content "any", has a parent key
    return bytes([info, 0x01]) + var_string("record") + var_string(key) + var_uint(1) + value


async def reorder_first_name(manager: Any, record_id: Any, room: Room) -> tuple[int, int]:
    """Two ordinary edits, accepted: move the first name twice. Returns the id of the item
    that holds its ``_order`` now (the second one; the first is its left origin)."""
    replica = replica_of(room.ydoc)
    _key, entry = ops.list_entries(replica, "identified_by")[0]
    clock = 0
    for order in (5.0, 6.0):
        before = replica.get_state()
        clock = decode_state_vector(before).get(replica.client_id, 0)
        entry["_order"] = order
        await manager.apply_update(record_id, replica.get_update(before), None)
        assert decode_state_vector(replica.get_state())[replica.client_id] == clock + 1
    return replica.client_id, clock


def order_between_itself(order_item: tuple[int, int]) -> bytes:
    """One complete update: a new ``_order`` whose left and right origin are the current one."""
    return (
        var_uint(1)
        + section(HOSTILE_CLIENT, 0, item_between(order_item, order_item, FLOAT32_THREE))
        + NO_DELETES
    )


@pytest.mark.xfail(strict=True, reason=FINDING)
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
    approved = room.snapshot().jsonld
    await room.compact()
    await crash(first)

    async with manager_for(db_engine) as second:
        reloaded = await second.open(record_id)
        # As the room is: the first name has no ``_order`` any more (LAE-PROJ-005).
        assert projectable.refusal_reason(reloaded.ydoc, "en") is None
        assert reloaded.snapshot().jsonld == approved


@pytest.mark.xfail(strict=True, reason=FINDING)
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
        assert room.snapshot().jsonld["dimension"] == "plain"
        assert_in_step(room)


@pytest.mark.xfail(strict=True, reason=FINDING)
async def test_an_update_listing_a_client_twice_does_not_change_the_draft_at_the_next_reload(
    db_engine: AsyncEngine,
) -> None:
    """Invariant 9: an accepted update was integrated in the order of its client's clock."""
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
    assert is_integrated(probe, twice)  # so the room accepts it

    await first.apply_update(record_id, twice, None)
    approved = room.snapshot().jsonld
    assert approved["dimension"] == "ok"
    await room.compact()
    await crash(first)

    async with manager_for(db_engine) as second:
        reloaded = await second.open(record_id)
        # As the room is: the reloaded draft has no ``dimension`` at all.
        assert reloaded.snapshot().jsonld == approved
