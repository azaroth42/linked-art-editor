"""The fuzz corpus of issue #215 against the room: what broke the projection is now refused.

``fixtures/fuzz_updates.json`` is written by ``scripts/crdt/fuzz_updates.py`` (mutated Yjs
updates of a hydrated draft). Every draft here is loaded from the fixture's stored ``base``
state, never hydrated again: hydration draws a random client id, and the cases would all be
pending against another hydration.

``expect`` is what the checks of #215 make of a case; the bytes and it are kept. Since issue #345
``check_update`` refuses many of them before any document sees them (``VETTED``).
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.crdt.projectable import refusal_reason
from lae.crdt.protocol import ClockRangeError, ProtocolError, check_update, is_integrated
from lae.crdt.rooms import (
    IncompleteUpdateError,
    InMemoryRoomManager,
    InvalidUpdateError,
    UnprojectableUpdateError,
)
from lae.labels.derive import with_derived_label
from lae.projection import project
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.crdt.helpers import (
    apply_case,
    copy_of,
    crash,
    create_draft_from_state,
    draft_row,
    load_fuzz_fixture,
    sessions_of,
    update_count,
)

FIXTURE = load_fuzz_fixture()
BASE: bytes = FIXTURE["base"]
REFUSED = [case for case in FIXTURE["cases"] if case["expect"] != "accept"]


def vetted(update: bytes) -> str | None:
    """What ``Room._vet`` refuses ``update`` with from its bytes alone, if it does."""
    try:
        check_update(update)
    except ClockRangeError:
        return "clock-out-of-range"
    except ProtocolError:
        return "invalid"
    return None


VETTED = [vetted(case["update"]) for case in FIXTURE["cases"]]
ACCEPTED = [
    case
    for case, refusal in zip(FIXTURE["cases"], VETTED, strict=True)
    if case["expect"] == "accept" and refusal is None
]


def snapshot_of(state: bytes, *updates: bytes) -> dict[str, Any]:
    doc = copy_of(state)
    for update in updates:
        doc.apply_update(update)
    return with_derived_label(project(doc), "en", NOTHING_KNOWN)


def classify(update: bytes) -> str:
    """What ``Room._check`` makes of ``update`` on the base (contract 1.8b §2.2, amended)."""
    doc, applied = apply_case(BASE, update)
    if not applied:
        return "not-applicable"
    if not is_integrated(doc, update):
        return "incomplete"
    return refusal_reason(doc, "en") or "accept"


def test_the_fixture_is_classified_as_recorded() -> None:
    assert {case["expect"] for case in REFUSED} == {"not-applicable", "incomplete", "LAE-PROJ-005"}
    for case in FIXTURE["cases"]:
        assert case["pending"] == (case["expect"] == "incomplete"), case
        assert classify(case["update"]) == case["expect"], case


def test_what_the_walk_over_the_bytes_refuses_of_the_fixture() -> None:
    """Issue #345. The "accept" cases among them have trailing bytes, a client id beyond 2^53 or a
    clock beyond 2^31: no browser writes any of these."""
    found = Counter(
        (case["expect"], refusal)
        for case, refusal in zip(FIXTURE["cases"], VETTED, strict=True)
        if refusal is not None
    )
    assert found == {
        ("LAE-PROJ-005", "clock-out-of-range"): 107,
        ("LAE-PROJ-005", "invalid"): 2,
        ("incomplete", "invalid"): 37,
        ("not-applicable", "clock-out-of-range"): 1,
        ("not-applicable", "invalid"): 4,
        ("accept", "clock-out-of-range"): 1,
        ("accept", "invalid"): 6,
    }


async def test_every_fuzz_update_that_broke_projection_is_refused(db_engine: AsyncEngine) -> None:
    record_id = await create_draft_from_state(db_engine, BASE)
    expected = snapshot_of(BASE)
    async with InMemoryRoomManager(sessions_of(db_engine)) as manager:
        room = await manager.open(record_id)
        assert room.snapshot(NOTHING_KNOWN).jsonld == expected
        for number, case in enumerate(REFUSED, start=1):
            refusal = vetted(case["update"])
            if refusal == "invalid":
                with pytest.raises(InvalidUpdateError):
                    await manager.apply_update(record_id, case["update"], None)
            elif refusal is None and case["expect"] == "incomplete":
                with pytest.raises(IncompleteUpdateError):
                    await manager.apply_update(record_id, case["update"], None)
            else:
                with pytest.raises(UnprojectableUpdateError) as refused:
                    await manager.apply_update(record_id, case["update"], None)
                assert refused.value.reason == (refusal or case["expect"]), case
            assert await update_count(db_engine, record_id) == 0
            assert room.last_update_id == 0
            assert not room.closed
            assert await manager.get(record_id) is room
            if number % 25 == 0 or number == len(REFUSED):
                assert room.snapshot(NOTHING_KNOWN).jsonld == expected
        row = await draft_row(db_engine, record_id)
        assert row is not None and row.last_update_id == 0
        await crash(manager)
    async with InMemoryRoomManager(sessions_of(db_engine)) as restarted:
        assert (await restarted.snapshot(record_id)).jsonld == expected


@pytest.mark.parametrize("index", range(len(ACCEPTED)))
async def test_fuzz_updates_that_keep_the_draft_projectable_are_accepted(
    db_engine: AsyncEngine, index: int
) -> None:
    case = ACCEPTED[index]
    record_id = await create_draft_from_state(db_engine, BASE)
    async with InMemoryRoomManager(sessions_of(db_engine)) as manager:
        await manager.apply_update(record_id, case["update"], None)
        assert await update_count(db_engine, record_id) == 1
        snapshot = await manager.snapshot(record_id)
        assert snapshot.jsonld == snapshot_of(BASE, case["update"])
        assert snapshot.last_update_id > 0
        room = await manager.open(record_id)
        assert is_integrated(room.ydoc, room.ydoc.get_update())  # regular (invariant 9)
