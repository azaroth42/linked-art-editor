"""Differential fuzz of the real ``Room`` (issue #215, contract 1.8b §6 test 33).

Re-creates the fuzz with which the review of PR #225 found that ``pycrdt``'s yrs integrates
incomplete updates out of order, so that a room accepting them no longer equalled its own
rebuilds (``docs/questions.md``, Issue #215 item 8). Per seeded run: a draft of the fuzz
fixture's base; three replicas edit it with ``lae.projection.ops``; their updates reach the room
reordered, withheld, merged with others, mutated, or as a whole sync step 2; replicas sync from
the room now and then; the room compacts, and the process "crashes" and reloads, at random.

After every write the room must equal its rebuilds (a *divergence* otherwise): the shadow is the
live document (state vector and projection), the live document is regular
(``is_integrated(doc, doc.get_update())``) and projectable, a ``Doc`` built from its
``get_update()`` has the same state vector and projection, and a model that applies the accepted
updates in order projects the same. After every compaction or reload the reloaded room projects
what the room did before.

CI runs a few short runs. Locally, scale it (never in CI; it is the evidence of the PR):

    LAE_ROOM_FUZZ_RUNS=500 LAE_ROOM_FUZZ_UPDATES=500 uv run pytest -n 6 tests/crdt/test_room_fuzz.py

``LAE_ROOM_FUZZ_ACCEPT_INCOMPLETE=1`` disables the completeness check (the behaviour the review
found broken) to show that the harness notices; those runs are expected to fail.
"""

from __future__ import annotations

import os
import random
from collections import Counter
from typing import Any
from uuid import UUID

import pycrdt
import pytest
from pycrdt import Doc, Map, Text
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.crdt.projectable import refusal_reason
from lae.crdt.protocol import decode_state_vector, is_integrated
from lae.crdt.rooms import (
    IncompleteUpdateError,
    InMemoryRoomManager,
    InvalidUpdateError,
    Room,
    UnprojectableUpdateError,
)
from lae.projection import ops, project
from lae.projection.project import record_map
from tests.crdt.helpers import (
    copy_of,
    crash,
    create_draft_from_state,
    load_fuzz_fixture,
    sessions_of,
)

RUNS = int(os.environ.get("LAE_ROOM_FUZZ_RUNS", "4"))
UPDATES = int(os.environ.get("LAE_ROOM_FUZZ_UPDATES", "120"))
FIRST_SEED = int(os.environ.get("LAE_ROOM_FUZZ_SEED", "0"))
ACCEPT_INCOMPLETE = os.environ.get("LAE_ROOM_FUZZ_ACCEPT_INCOMPLETE") == "1"
BASE: bytes = load_fuzz_fixture()["base"]
REPLICAS = 3


class AcceptingIncomplete(Room):
    """The room without the completeness check (only with LAE_ROOM_FUZZ_ACCEPT_INCOMPLETE=1)."""

    def _integrated(self, update: bytes) -> bool:
        return True


def state_vector(doc: Doc[Any]) -> dict[int, int]:
    return decode_state_vector(doc.get_state())


def texts(doc: Doc[Any]) -> list[Text]:
    """Every ``Text`` among the record's properties and entries (one level down)."""
    found: list[Text] = []
    for value in record_map(doc).values():
        if isinstance(value, Text):
            found.append(value)
        elif isinstance(value, Map):
            found.extend(v for v in value.values() if isinstance(v, Text))
    return found


def edit(rng: random.Random, replica: Doc[Any]) -> bytes:
    """One random edit of ``replica``; the update it produced (empty if it changed nothing)."""
    before = replica.get_state()
    choice = rng.random()
    try:
        if choice < 0.25:
            ops.add_node(
                replica, "identified_by", {"type": "Name", "content": f"N{rng.randrange(99)}"}
            )
        elif choice < 0.45 and (targets := texts(replica)):
            target = rng.choice(targets)
            target.insert(rng.randrange(len(str(target)) + 1), rng.choice("abcxyz"))
        elif choice < 0.55:
            entries = ops.list_entries(replica, "identified_by")
            if len(entries) > 1:
                ops.remove_entry(replica, "identified_by", rng.choice(entries)[0])
        elif choice < 0.65:
            entries = ops.list_entries(replica, "identified_by")
            if entries:
                rng.choice(entries)[1]["_order"] = rng.uniform(-5, 5)
        elif choice < 0.75:
            ops.add_reference(
                replica,
                "classified_as",
                f"http://vocab.getty.edu/aat/3000{rng.randrange(10000, 99999)}",
                "Type",
            )
        elif choice < 0.85:
            record_map(replica)["dimension"] = f"plain {rng.randrange(99)}"
        elif choice < 0.88:
            record_map(replica)["[bad"] = 1  # unprojectable: refused if it reaches the room
        elif choice < 0.91:
            entries = ops.list_entries(replica, "identified_by")
            if entries:
                rng.choice(entries)[1]["_order"] = "bad"  # unprojectable as well
        else:
            record_map(replica)["note"] = Text("note")
    except Exception:  # an op that does not apply to this replica's state: no edit
        pass
    return replica.get_update(before)


def mutate(rng: random.Random, data: bytes) -> bytes:
    """Change 1 to 3 bytes of ``data`` (the mutations of ``scripts/crdt/fuzz_updates.py``)."""
    out = bytearray(data)
    for _ in range(rng.randint(1, 3)):
        if not out:
            break
        i = rng.randrange(len(out))
        op = rng.randrange(4)
        if op == 0:
            out[i] ^= 1 << rng.randrange(8)
        elif op == 1:
            out[i] = rng.randrange(256)
        elif op == 2:
            out.insert(i, rng.randrange(256))
        else:
            del out[i]
    return bytes(out)


class Run:
    """One seeded run against one draft."""

    def __init__(self, engine: AsyncEngine, record_id: UUID, rng: random.Random) -> None:
        self.engine = engine
        self.record_id = record_id
        self.rng = rng
        self.compact_every = rng.choice([3, 7, 25, 200])
        self.manager: InMemoryRoomManager | None = None
        self.room: Room | None = None
        self.model: Doc[Any] = copy_of(BASE)
        self.stats: Counter[str] = Counter()

    async def open(self) -> Room:
        manager = InMemoryRoomManager(sessions_of(self.engine), compact_every=self.compact_every)
        if ACCEPT_INCOMPLETE:
            manager.room_class = AcceptingIncomplete
        await manager.start()
        self.manager = manager
        self.room = await manager.open(self.record_id)
        return self.room

    async def write(self, update: bytes) -> str:
        """Write ``update``; return ``accepted``, ``incomplete``, ``invalid`` or the reason."""
        assert self.room is not None
        try:
            await self.room.write(update, None)
        except IncompleteUpdateError:
            outcome = "incomplete"
        except UnprojectableUpdateError as exc:
            outcome = exc.reason
        except InvalidUpdateError:
            outcome = "invalid"
        else:
            outcome = "accepted"
            self.model.apply_update(update)
        self.stats[outcome] += 1
        self.check("write")
        return outcome

    def check(self, when: str) -> None:
        """The room equals its rebuilds; raises AssertionError (a divergence) otherwise."""
        room = self.room
        assert room is not None and not room.closed, when
        live = room.ydoc
        shown = project(live)
        assert state_vector(room._shadow) == state_vector(live), f"{when}: shadow state"
        assert project(room._shadow) == shown, f"{when}: shadow projection"
        full = live.get_update()
        # Without the completeness check the document is irregular by construction; the
        # harness then shows that the rebuilds below diverge, as the review found.
        assert ACCEPT_INCOMPLETE or is_integrated(live, full), f"{when}: not regular"
        assert refusal_reason(live, "en") is None, f"{when}: unprojectable"
        rebuilt: Doc[Any] = Doc()
        rebuilt.apply_update(full)
        assert state_vector(rebuilt) == state_vector(live), f"{when}: get_update state"
        assert project(rebuilt) == shown, f"{when}: get_update projection"
        assert project(self.model) == shown, f"{when}: the accepted updates in order"

    async def compact(self) -> None:
        assert self.room is not None
        before = project(self.room.ydoc), state_vector(self.room.ydoc)
        await self.room.compact()
        self.stats["compactions"] += 1
        await self.reload(before)

    async def reload(self, before: tuple[dict[str, Any], dict[int, int]] | None = None) -> None:
        assert self.manager is not None and self.room is not None
        before = before or (project(self.room.ydoc), state_vector(self.room.ydoc))
        await crash(self.manager)
        room = await self.open()
        self.stats["reloads"] += 1
        assert (project(room.ydoc), state_vector(room.ydoc)) == before, "reload"
        self.check("reload")

    async def close(self) -> None:
        if self.manager is not None:
            await crash(self.manager)


@pytest.mark.parametrize("run", range(RUNS))
async def test_the_room_matches_its_rebuilds_under_fuzzed_traffic(
    db_engine: AsyncEngine, run: int
) -> None:
    seed = FIRST_SEED + run
    rng = random.Random(seed)
    record_id = await create_draft_from_state(db_engine, BASE)
    fuzz = Run(db_engine, record_id, rng)
    room = await fuzz.open()
    replicas = [copy_of(BASE) for _ in range(REPLICAS)]
    outbox: list[list[bytes]] = [[] for _ in range(REPLICAS)]

    def reset(r: int) -> None:
        """Replace replica ``r`` by a new client synced from the room (contract §3 item 9)."""
        assert fuzz.room is not None
        replicas[r] = Doc()
        replicas[r].apply_update(fuzz.room.ydoc.get_update())
        outbox[r].clear()
        fuzz.stats["resets"] += 1

    try:
        for _ in range(UPDATES):
            r = rng.randrange(REPLICAS)
            replica = replicas[r]
            update = edit(rng, replica)
            if update and update != b"\x00\x00":
                outbox[r].append(update)
            room = fuzz.room
            assert room is not None
            action = rng.random()
            if action < 0.55 and outbox[r]:
                # One pending update, not necessarily the oldest (reordered), sometimes merged
                # with others of the same replica, sometimes mutated, sometimes lost for good.
                picked = outbox[r].pop(rng.randrange(len(outbox[r])))
                if outbox[r] and rng.random() < 0.2:
                    picked = pycrdt.merge_updates(picked, outbox[r].pop(0))
                if rng.random() < 0.05:
                    continue  # withheld: only a later step 2 brings it
                mutated = rng.random() < 0.1
                outcome = await fuzz.write(mutate(rng, picked) if mutated else picked)
                if not mutated and outcome not in ("accepted", "incomplete"):
                    reset(r)  # the editor discards its copy after a 4422 (§3 item 9)
            elif action < 0.7:
                # The replica's sync step 2: everything it has that the room lacks.
                outcome = await fuzz.write(replica.get_update(room.ydoc.get_state()))
                outbox[r].clear()
                if outcome != "accepted":
                    reset(r)
            elif action < 0.85:
                # The replica syncs from the room (what the server broadcast or sent it).
                replica.apply_update(room.ydoc.get_update(replica.get_state()))
            elif action < 0.93:
                await fuzz.compact()
            else:
                await fuzz.reload()
        for replica in replicas:  # every replica reconnects at the end
            assert fuzz.room is not None
            await fuzz.write(replica.get_update(fuzz.room.ydoc.get_state()))
        await fuzz.reload()
    finally:
        print(f"seed {seed}: compact_every={fuzz.compact_every} {dict(sorted(fuzz.stats.items()))}")
        await fuzz.close()
