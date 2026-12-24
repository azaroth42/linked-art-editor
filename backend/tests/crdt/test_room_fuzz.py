"""Differential fuzz of the real ``Room`` (issue #215, contract 1.8b §6 test 33; issue #226,
contract 1.8c §6 test 14).

Re-creates the fuzz with which the review of PR #225 found that ``pycrdt``'s yrs integrates
incomplete updates out of order (``docs/questions.md``, Issue #215 item 8), extended with the
crafted updates of item 9. Per seeded run: a draft of the fuzz fixture's base; three replicas
edit it with ``lae.projection.ops``; their updates reach the room reordered, withheld, merged with
others, mutated, or as a whole sync step 2; replicas sync from the room now and then; a hostile
client sends **crafted** updates that integrate completely (its own client id, its clocks
contiguous): (a) one item whose left and right origin are existing item ids (the same id twice,
the item holding an entry's ``_order``, or any two), holding a float, a string or a nested
``Map``; (b) one update with two or three structs of the hostile client, setting root keys or entry
``_order``s; now and then as two or three sections of that client, later clocks first, which is not
an update since issue #345. (c) Clocks yrs cannot hold (issue #345, contract 1.8b §6 test 34): a
struct, an end, an origin or a delete range beyond 2^31 - 1, crafted (the hostile client's next
update then starts at its ordinary clock, the pair that made drafts unreadable) or an honest update
moved to such a clock. *Model:* (c) is always refused as ``"clock-out-of-range"``, (b) in several
sections always as invalid, before the update is queued. The room is unloaded (compacting at
unload), crashes and reloads at random, and retires at its row bound (``retire_rows`` drawn per
run, ``freeze_rows`` four times that); a retirement is handled as a reconnect.

A *divergence* (the test fails) is any of: after every write, the shadow, the live document and
``replay(room._lineage)`` are not one lineage (equal state vectors, projections, delete sets and
items; ``lae.crdt.rooms`` invariant 10), the live document is not regular or not
projectable, an accepted update was not appended to the lineage exactly once (or a refused one
was), or a model ``Doc`` that applied the base and then every accepted update in order has another
state vector, or another projection; after every reload or retirement, the documents of the room
that left memory placed an item, visible or deleted, differently from each other or from the
replay of its lineage (``tests.crdt.helpers.placement``), the new room and the replay of the
stored state and rows are not one lineage, or the projection or state vector changed.

Not divergences, but counted:

- ``merged_differently``: a replay with the same items and deletions whose ``get_update()`` bytes
  differ, because yrs merged other adjacent blocks (``tests/crdt/canonical.py``).
- ``rebuild_differs``: a write after which ``replay([live.get_update()])`` projects differently
  from the live document. That is the gap one lineage survives; the count shows the harness
  reaches it.
- ``model_differs_after_compaction``: the model's projection differs, after a verified
  compaction of a draft that already held a crafted update. A verified compaction keeps the
  state vector and the projection (contract 1.8c §2.3), not the internal structure, and a later
  update whose origins point into that structure (crafted, or honest from a replica synced since)
  can resolve differently against the model's uncompacted history. The room still equals its
  lineage and its reloads; this is the server/browser disagreement contract 1.8c §9 leaves out of
  scope. Without a crafted update before the compaction a differing model is a divergence.

*Honest* runs (added by the review of PR #308) send no crafted and no mutated update: only what
replicas produce, reordered, withheld, merged or as a step 2. In them the model must agree after
every write, compactions included, and each time the room leaves memory a ``Doc`` rebuilt from its
``get_update()`` must place every item as the room's document did. That is the evidence that a
verified compaction changes nothing for a draft no crafted update reached, i.e. that
``model_differs_after_compaction`` is bounded to crafted updates (contract 1.8c §10.1 item 2).

*Bursts* (issue #179, contract 1.8d §6 test 28; ``test_bursts_match_their_updates_one_by_one``):
2 to 40 updates of 1 to 4 users are enqueued before the writer runs, honest, mutated, crafted,
unprojectable and incomplete ones mixed (or honest ones only), with ``BATCH_UPDATES`` drawn from
1, 2, 7 and 128; now and then callers are cancelled, the room is closed underneath, or a
transaction fails, before its commit or after it. After every burst every member is settled, the
updates that were committed are exactly the ones the lineage gained, in the order of their ids,
each user's in the order they were enqueued, a failed batch is stored whole or not at all, and all
of the above holds, the stored rows included. *Differential:* the same updates written one at a
time into a second room, which starts from the same lineage, are all accepted and give the same
projection and state vector.

CI runs a few short runs. Locally, scale it (never in CI; it is the evidence of the PR):

    LAE_ROOM_FUZZ_RUNS=500 LAE_ROOM_FUZZ_UPDATES=500 \\
    LAE_ROOM_FUZZ_CRAFTED_RUNS=1500 LAE_ROOM_FUZZ_CRAFTED_UPDATES=60 \\
    LAE_ROOM_FUZZ_HONEST_RUNS=300 \\
    LAE_ROOM_FUZZ_BURST_RUNS=300 LAE_ROOM_FUZZ_BURST_UPDATES=500 \\
        uv run pytest -n 4 tests/crdt/test_room_fuzz.py

``LAE_ROOM_FUZZ_REPORT=<path>`` appends one JSON line of statistics per run.
``LAE_ROOM_FUZZ_ACCEPT_INCOMPLETE=1`` disables the completeness check, and
``LAE_ROOM_FUZZ_OLD_REBUILD=1`` restores the behaviour at ``850b643`` (the shadow rebuilt from
``get_update()``, compaction without verification); both show that the harness notices, and
those runs are expected to fail.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
from collections import Counter
from typing import Any
from uuid import UUID, uuid4

import pycrdt
import pytest
from pycrdt import Doc, Map, Text
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.crdt import rooms, store
from lae.crdt.projectable import refusal_reason
from lae.crdt.protocol import EMPTY_UPDATE, MAX_CLOCK, decode_state_vector, is_integrated
from lae.crdt.rooms import (
    CLOCK_OUT_OF_RANGE,
    IncompleteUpdateError,
    InMemoryRoomManager,
    InvalidUpdateError,
    PendingWrite,
    Room,
    RoomClosedError,
    RoomError,
    RoomFailedError,
    UnprojectableUpdateError,
    replay,
)
from lae.projection import ops
from lae.projection.project import record_map
from tests.crdt.helpers import (
    any_float,
    any_string,
    assert_one_lineage,
    copy_of,
    crafted_update,
    crash,
    create_draft_from_state,
    delete_set,
    gc_block,
    item_between,
    load_fuzz_fixture,
    map_between,
    placement,
    projection_or_code,
    root_item,
    section,
    sessions_of,
    settle,
    var_uint,
)

RUNS = int(os.environ.get("LAE_ROOM_FUZZ_RUNS", "4"))
UPDATES = int(os.environ.get("LAE_ROOM_FUZZ_UPDATES", "120"))
CRAFTED_RUNS = int(os.environ.get("LAE_ROOM_FUZZ_CRAFTED_RUNS", "2"))
CRAFTED_UPDATES = int(os.environ.get("LAE_ROOM_FUZZ_CRAFTED_UPDATES", "60"))
HONEST_RUNS = int(os.environ.get("LAE_ROOM_FUZZ_HONEST_RUNS", "2"))
BURST_RUNS = int(os.environ.get("LAE_ROOM_FUZZ_BURST_RUNS", "4"))
BURST_UPDATES = int(os.environ.get("LAE_ROOM_FUZZ_BURST_UPDATES", "120"))
FIRST_SEED = int(os.environ.get("LAE_ROOM_FUZZ_SEED", "0"))
ACCEPT_INCOMPLETE = os.environ.get("LAE_ROOM_FUZZ_ACCEPT_INCOMPLETE") == "1"
OLD_REBUILD = os.environ.get("LAE_ROOM_FUZZ_OLD_REBUILD") == "1"
REPORT = os.environ.get("LAE_ROOM_FUZZ_REPORT")
BASE: bytes = load_fuzz_fixture()["base"]
REPLICAS = 3
RETIRE_ROWS = [3, 7, 25, 5_000]
MIXED_CRAFTED_SHARE = 0.10
HEAVY_CRAFTED_SHARE = 0.50
HIGH_CLOCK_SHARE = 0.15
"""Of the hostile client's updates, and of the mutated honest ones."""
ALWAYS = {"crafted_high_clock": CLOCK_OUT_OF_RANGE, "crafted_twice": "invalid"}
"""What the room must answer to these kinds, whatever it holds."""
CRAFTED_SEED_OFFSET = 1_000_000
HONEST_SEED_OFFSET = 2_000_000
BURST_SEED_OFFSET = 3_000_000
BATCH_LIMITS = [1, 2, 7, 128]
USERS = 4


class AcceptingIncomplete(Room):
    """The room without the completeness check (only with LAE_ROOM_FUZZ_ACCEPT_INCOMPLETE=1)."""

    def _integrated(self, update: bytes) -> bool:
        return True


class OldRebuild(Room):
    """The room at ``850b643`` (only with LAE_ROOM_FUZZ_OLD_REBUILD=1): the shadow rebuilt from
    ``get_update()``; compaction unverified (``compaction_differs`` is patched to agree)."""

    def _rebuild_shadow(self) -> None:
        shadow: Doc[Any] = Doc()
        shadow.apply_update(self.ydoc.get_update())
        self._shadow = shadow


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


def edit(rng: random.Random, replica: Doc[Any]) -> tuple[bytes, tuple[int, int] | None]:
    """One random edit of ``replica``: the update it produced (empty if it changed nothing), and
    the id of the item it made hold an entry's ``_order``, if that is what it did."""
    before = replica.get_state()
    order_item: tuple[int, int] | None = None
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
                clock = decode_state_vector(before).get(replica.client_id, 0)
                rng.choice(entries)[1]["_order"] = rng.uniform(-5, 5)
                order_item = (replica.client_id, clock)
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
    return replica.get_update(before), order_item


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


def high_clock(rng: random.Random) -> int:
    """A clock beyond the bound, at or after a power of two where yrs cuts, wraps or folds it."""
    return rng.choice([2**31, 2**32, 2**32, 2**33, 2**35, 2**53, 2**62]) + rng.choice(
        [0, 1, 2, rng.randrange(1000)] if rng.random() < 0.6 else [rng.randrange(2**30)]
    )


def moved_to_a_high_clock(rng: random.Random, update: bytes) -> bytes | None:
    """An honest update with the clock of its first section replaced; ``None`` if it has none."""

    def read(pos: int) -> tuple[int, int]:
        value = shift = 0
        while True:
            value |= (update[pos] & 0x7F) << shift
            shift, pos = shift + 7, pos + 1
            if update[pos - 1] < 0x80:
                return value, pos

    sections, pos = read(0)
    if not sections:
        return None
    _structs, pos = read(pos)
    _client, pos = read(pos)
    _clock, end = read(pos)
    return update[:pos] + var_uint(high_clock(rng)) + update[end:]


def item_after(origin: tuple[int, int], value: bytes) -> bytes:
    """An item holding one "any" value with only a left origin: it takes the origin's parent and
    key (an entry's ``_order`` when the origin is an ``_order`` item)."""
    info = 0x08 | 0x80  # content "any", has origin
    return bytes([info]) + var_uint(origin[0]) + var_uint(origin[1]) + var_uint(1) + value


class Hostile:
    """A client with ``edit_draft`` that sends crafted bytes (contract 1.8c §6 test 14)."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.client = 10_000_000 + rng.randrange(1_000_000)

    def existing_id(self, live: Doc[Any]) -> tuple[int, int]:
        clients = [(client, clock) for client, clock in state_vector(live).items() if clock > 0]
        client, clock = self.rng.choice(clients)
        return client, self.rng.randrange(clock)

    def value(self) -> bytes:
        choice = self.rng.random()
        if choice < 0.6:
            return any_float(self.rng.uniform(-5, 5))
        return any_string(self.rng.choice(["ok", "x", ""]))

    def update(self, live: Doc[Any], order_items: list[tuple[int, int]]) -> tuple[str, bytes]:
        """``(kind, update)``: one crafted update against the room's document ``live``."""
        clock = state_vector(live).get(self.client, 0)  # contiguous: the room's own clock
        if self.rng.random() < HIGH_CLOCK_SHARE:
            return "crafted_high_clock", self.high_clock(live, clock)
        if self.rng.random() < 0.5:
            choice = self.rng.random()
            known = [item for item in order_items if state_vector(live).get(item[0], 0) > item[1]]
            if choice < 0.4 and known:
                left = right = self.rng.choice(known)  # the same id twice
            elif choice < 0.7 and known:
                left, right = self.rng.choice(known), self.existing_id(live)
            elif choice < 0.8:
                left = right = self.existing_id(live)
            else:
                left, right = self.existing_id(live), self.existing_id(live)
            if self.rng.random() < 0.2:
                struct = map_between(left, right)  # a nested Map
            else:
                struct = item_between(left, right, self.value())
            return "crafted_origins", crafted_update(section(self.client, clock, struct))
        count = self.rng.choice([2, 3])
        known = [item for item in order_items if state_vector(live).get(item[0], 0) > item[1]]
        structs = []
        for _ in range(count):
            if known and self.rng.random() < 0.5:
                structs.append(
                    item_after(self.rng.choice(known), any_float(self.rng.uniform(-5, 5)))
                )
            else:
                key = self.rng.choice(["dimension", "note_marker", "_label"])
                structs.append(root_item(key, self.value()))
        if self.rng.random() < 0.8:
            return "crafted_several", crafted_update(section(self.client, clock, *structs))
        sections = [section(self.client, clock + n, structs[n]) for n in range(count)]
        return "crafted_twice", crafted_update(*reversed(sections))  # later clocks first

    def high_clock(self, live: Doc[Any], clock: int) -> bytes:
        """One update that names a clock beyond ``MAX_CLOCK`` in one of the places that hold one."""
        high = high_clock(self.rng)
        item = root_item(self.rng.choice(["dimension", "note_marker"]), self.value())
        existing = self.existing_id(live)
        choice = self.rng.randrange(7)
        if choice <= 1:  # the pair of the issue: the client's next update has an ordinary clock
            return crafted_update(section(self.client, high, item))
        if choice == 2:  # another client's clock
            return crafted_update(section(existing[0], high, item))
        if choice == 3:  # the end of a range that begins at an ordinary clock
            return crafted_update(section(self.client, clock, gc_block(MAX_CLOCK + 1 - clock)))
        if choice == 4:  # the clock itself is still in range, the next one is not
            return crafted_update(section(self.client, MAX_CLOCK, item))
        if choice == 5:
            origins = [existing, (existing[0], high)]
            self.rng.shuffle(origins)
            return crafted_update(
                section(self.client, clock, item_between(origins[0], origins[1], self.value()))
            )
        deletes = self.rng.choice([(high, 1), (existing[1], high), (MAX_CLOCK, 1)])
        return var_uint(0) + delete_set(existing[0], deletes)


class Run:
    """One seeded run against one draft."""

    def __init__(self, engine: AsyncEngine, rng: random.Random) -> None:
        self.engine = engine
        self.rng = rng
        self.retire_rows = rng.choice(RETIRE_ROWS)
        self.freeze_rows = 4 * self.retire_rows
        self.record_id: UUID | None = None
        self.manager: InMemoryRoomManager | None = None
        self.room: Room | None = None
        self.model: Doc[Any] = copy_of(BASE)
        """The base, then every accepted update in order (contract 1.8c §6 test 14)."""
        self.seen_compactions = COMPACTIONS[0]
        self.crafted_in_model = False
        """A crafted update was accepted since the base."""
        self.compacted_after_crafted = False
        """... and a verified compaction followed it: the model may differ from then on."""
        self.honest = False
        """An honest run: a rebuild from ``get_update()`` must be the room's document."""
        self.stats: Counter[str] = Counter()

    async def start(self) -> Room:
        """A new draft of the base (also after a draft froze at the freeze bound)."""
        self.record_id = await create_draft_from_state(self.engine, BASE)
        self.model = copy_of(BASE)
        self.seen_compactions = COMPACTIONS[0]
        self.crafted_in_model = self.compacted_after_crafted = False
        return await self.open()

    async def open(self) -> Room:
        assert self.record_id is not None
        manager = InMemoryRoomManager(
            sessions_of(self.engine), retire_rows=self.retire_rows, freeze_rows=self.freeze_rows
        )
        if ACCEPT_INCOMPLETE:
            manager.room_class = AcceptingIncomplete
        if OLD_REBUILD:
            manager.room_class = OldRebuild
        await manager.start()
        self.manager = manager
        self.room = await manager.open(self.record_id)
        return self.room

    async def write(self, update: bytes, kind: str = "honest") -> str:
        """Write ``update``; return ``accepted``, ``incomplete``, ``invalid`` or the reason."""
        assert self.room is not None and self.manager is not None
        room, lineage = self.room, len(self.room._lineage)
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
            self.crafted_in_model = self.crafted_in_model or kind != "honest"
        assert outcome == ALWAYS.get(kind, outcome), f"{kind}: {outcome}"
        if outcome == "accepted" and update != EMPTY_UPDATE:  # appended once, as applied
            assert len(room._lineage) == lineage + 1 and room._lineage[-1] == update, "lineage"
        else:  # refused, or the empty update: nothing (contract 1.8c §3 item 3)
            assert len(room._lineage) == lineage, "lineage after a refusal"
        self.stats["writes"] += 1
        self.stats[outcome] += 1
        self.stats[f"{kind}_{outcome}"] += 1
        if kind != "honest":
            self.stats["crafted"] += 1
        before = self.shown()
        await settle(self.manager)  # a retirement at the row bound holds the room lock
        await self.check("write", retired=self.room.closed)
        if self.room.closed:  # retired at the row bound: the client reconnects
            self.stats["retirements"] += 1
            await self.reopen(before, "retirement")
        return outcome

    def shown(self) -> tuple[object, dict[int, int]]:
        assert self.room is not None
        return projection_or_code(self.room.ydoc), state_vector(self.room.ydoc)

    async def check(self, when: str, *, retired: bool = False) -> None:
        """One lineage, regular, projectable, and the model; AssertionError (a divergence)."""
        room = self.room
        assert room is not None and (retired or not room.closed), when
        live = room.ydoc
        shown = projection_or_code(live)
        self.count_merged(await assert_one_lineage(room, retired=retired))
        assert max(state_vector(live).values()) <= MAX_CLOCK, f"{when}: a clock out of range"
        # Without the completeness check the document is irregular by construction.
        assert ACCEPT_INCOMPLETE or is_integrated(live, live.get_update()), f"{when}: not regular"
        assert refusal_reason(live, "en") is None, f"{when}: unprojectable"
        assert state_vector(self.model) == state_vector(live), f"{when}: model state"
        if COMPACTIONS[0] > self.seen_compactions:
            self.seen_compactions = COMPACTIONS[0]
            self.compacted_after_crafted = self.compacted_after_crafted or self.crafted_in_model
        if projection_or_code(self.model) != shown:
            # A verified compaction keeps the state vector and the projection, not the internal
            # structure; an update after it whose origins point into that structure can resolve
            # differently against the uncompacted history the model has. Only after a crafted
            # update (contract 1.8c deviation, see the PR); otherwise a divergence.
            assert self.compacted_after_crafted, f"{when}: the accepted updates in order"
            self.stats["model_differs_after_compaction"] += 1
        if projection_or_code(replay([live.get_update()])) != shown:
            self.stats["rebuild_differs"] += 1  # the gap: not a divergence

    def count_merged(self, count: int) -> None:
        if count:
            self.stats["merged_differently"] += count

    async def reopen(self, before: tuple[object, dict[int, int]], what: str) -> None:
        """The room after an unload, a crash or a retirement: one lineage with the rows."""
        assert self.manager is not None and self.room is not None
        await crash(self.manager)
        gone = self.room  # out of memory, so its documents can be written to
        rebuilt = replay([gone.ydoc.get_update()]) if self.honest else None
        placed = placement(gone.ydoc)
        assert placement(gone._shadow) == placed, f"{what}: shadow: placement"
        assert placement(replay(gone._lineage)) == placed, f"{what}: lineage: placement"
        if rebuilt is not None:  # what a compaction would store, and what a new client holds
            assert placement(rebuilt) == placed, f"{what}: rebuild: placement"
            self.stats["rebuilds_placed_alike"] += 1
        room = await self.open()
        if room.frozen:  # an uncompactable draft at the freeze bound (owner B44 default)
            self.stats["frozen"] += 1
            assert self.shown() == before, f"{what}: frozen reload"
            await crash(self.manager)
            await self.start()
            return
        if not room.compactable:
            self.stats["uncompactable_loads"] += 1
        assert self.shown() == before, what
        self.count_merged(await assert_one_lineage(room, self.engine))
        await self.check(what)

    async def unload(self) -> None:
        """``close(discard=False)``: the compaction at unload, then a reload."""
        assert self.manager is not None and self.record_id is not None
        before = self.shown()
        await self.manager.close(self.record_id, discard=False)
        self.stats["unloads"] += 1
        await self.reopen(before, "unload")

    async def reload(self) -> None:
        self.stats["reloads"] += 1
        await self.reopen(self.shown(), "reload")

    async def close(self) -> None:
        if self.manager is not None:
            await crash(self.manager)


def report(seed: int, retire_rows: int, stats: dict[str, int]) -> None:
    """Append one run's statistics to ``LAE_ROOM_FUZZ_REPORT`` (one JSON object per line)."""
    if REPORT:
        with open(REPORT, "a") as out:
            out.write(json.dumps({"seed": seed, "retire_rows": retire_rows, **stats}) + "\n")


async def fuzz_run(
    engine: AsyncEngine, seed: int, updates: int, crafted_share: float, *, honest: bool = False
) -> None:
    """``honest``: no crafted update (``crafted_share`` 0) and no mutated one either."""
    rng = random.Random(seed)
    fuzz = Run(engine, rng)
    fuzz.honest = honest
    hostile = Hostile(rng)
    await fuzz.start()
    replicas = [copy_of(BASE) for _ in range(REPLICAS)]
    outbox: list[list[bytes]] = [[] for _ in range(REPLICAS)]
    order_items: list[tuple[int, int]] = []

    def reset(r: int) -> None:
        """Replace replica ``r`` by a new client synced from the room (contract 1.8b §3 item 9)."""
        assert fuzz.room is not None
        replicas[r] = Doc()
        replicas[r].apply_update(fuzz.room.ydoc.get_update())
        outbox[r].clear()
        fuzz.stats["resets"] += 1

    restarts = 0
    try:
        for _ in range(updates):
            room = fuzz.room
            assert room is not None
            if fuzz.stats["frozen"] > restarts:  # a new draft: new replicas
                restarts = fuzz.stats["frozen"]
                replicas = [copy_of(BASE) for _ in range(REPLICAS)]
                outbox = [[] for _ in range(REPLICAS)]
                order_items.clear()
            # Ahead of the share by the replicas' final reconnects, which are honest writes.
            if fuzz.stats["crafted"] < crafted_share * (fuzz.stats["writes"] + 1 + REPLICAS):
                kind, crafted = hostile.update(room.ydoc, order_items)
                await fuzz.write(crafted, kind)
                continue
            r = rng.randrange(REPLICAS)
            replica = replicas[r]
            update, order_item = edit(rng, replica)
            if order_item is not None:
                order_items.append(order_item)
            if update and update != b"\x00\x00":
                outbox[r].append(update)
            action = rng.random()
            if action < 0.5 and outbox[r]:
                # One pending update, not necessarily the oldest (reordered), sometimes merged
                # with others of the same replica, sometimes mutated, sometimes lost for good.
                picked = outbox[r].pop(rng.randrange(len(outbox[r])))
                if outbox[r] and rng.random() < 0.2:
                    picked = pycrdt.merge_updates(picked, outbox[r].pop(0))
                if rng.random() < 0.05:
                    continue  # withheld: only a later step 2 brings it
                mutated = rng.random() < 0.1 and not honest
                if mutated and rng.random() < HIGH_CLOCK_SHARE:
                    moved = moved_to_a_high_clock(rng, picked)
                    if moved is not None:
                        await fuzz.write(moved, "crafted_high_clock")
                        continue
                outcome = await fuzz.write(mutate(rng, picked) if mutated else picked)
                if not mutated and outcome not in ("accepted", "incomplete"):
                    reset(r)  # the editor discards its copy after a 4422 (§3 item 9)
            elif action < 0.65:
                # The replica's sync step 2: everything it has that the room lacks.
                assert fuzz.room is not None
                outcome = await fuzz.write(replica.get_update(fuzz.room.ydoc.get_state()))
                outbox[r].clear()
                if outcome != "accepted":
                    reset(r)
            elif action < 0.8:
                # The replica syncs from the room (what the server broadcast or sent it).
                assert fuzz.room is not None
                replica.apply_update(fuzz.room.ydoc.get_update(replica.get_state()))
            elif action < 0.9:
                await fuzz.unload()
            else:
                await fuzz.reload()
        for replica in replicas:  # every replica reconnects at the end
            assert fuzz.room is not None
            await fuzz.write(replica.get_update(fuzz.room.ydoc.get_state()))
        await fuzz.reload()
        share = fuzz.stats["crafted"] / fuzz.stats["writes"]
        assert share >= crafted_share, f"crafted share {share:.2f} < {crafted_share}"
        if honest:
            assert not fuzz.stats["crafted"] and not fuzz.stats["model_differs_after_compaction"]
            assert not fuzz.stats["rebuild_differs"], "a rebuild of an honest draft differs"
    finally:
        stats = dict(sorted(fuzz.stats.items()))
        print(f"seed {seed}: retire_rows={fuzz.retire_rows} {stats}")
        report(seed, fuzz.retire_rows, stats)
        await fuzz.close()


COMPACTIONS = [0]
"""Compactions ``store.compact`` has written in this process (counted by ``old_rebuild``)."""


@pytest.fixture
def old_rebuild(monkeypatch: pytest.MonkeyPatch) -> None:
    """Counts compactions. With LAE_ROOM_FUZZ_OLD_REBUILD=1: compaction without verification,
    as at ``850b643``."""
    real = store.compact

    async def counted(*args: Any, **kwargs: Any) -> bool:
        COMPACTIONS[0] += 1
        return await real(*args, **kwargs)

    monkeypatch.setattr(store, "compact", counted)
    if OLD_REBUILD:
        monkeypatch.setattr(rooms, "compaction_differs", lambda replayed, candidate: None)


CASES = (
    [("mixed", run) for run in range(RUNS)]
    + [("crafted", run) for run in range(CRAFTED_RUNS)]
    + [("honest", run) for run in range(HONEST_RUNS)]
)


@pytest.mark.parametrize(("traffic", "run"), CASES)
async def test_the_room_matches_its_lineage_under_fuzzed_traffic(
    db_engine: AsyncEngine, traffic: str, run: int, old_rebuild: None
) -> None:
    """Mixed runs: at least 10 % crafted updates; crafted-heavy runs: at least 50 %; honest
    runs: none, and nothing mutated."""
    if traffic == "mixed":
        await fuzz_run(db_engine, FIRST_SEED + run, UPDATES, MIXED_CRAFTED_SHARE)
    elif traffic == "honest":
        seed = HONEST_SEED_OFFSET + FIRST_SEED + run
        await fuzz_run(db_engine, seed, UPDATES, 0.0, honest=True)
    else:
        seed = CRAFTED_SEED_OFFSET + FIRST_SEED + run
        await fuzz_run(db_engine, seed, CRAFTED_UPDATES, HEAVY_CRAFTED_SHARE)


# -- bursts (issue #179) -----------------------------------------------------------------------


class RecordingRoom(Room):
    """Keeps every member of its queue, so that cancelled callers' ones can be followed too."""

    def _enqueue(self, *args: Any) -> PendingWrite:
        member = super()._enqueue(*args)
        self.__dict__.setdefault("members", []).append(member)
        return member


class Transactions:
    """``store.append_updates`` for the fuzzed draft: records what was committed and fails the
    ``fail_at``-th batch of a burst, before the commit or (``lost``) after it."""

    def __init__(self, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> None:
        self.real = store.append_updates
        self.engine = engine
        self.record_id: UUID | None = None
        self.batches: list[list[bytes]] = []
        self.committed: list[tuple[int, bytes]] = []
        self.fail_at = 0
        self.lost = False
        monkeypatch.setattr(store, "append_updates", self)

    def start(self, record_id: UUID | None, fail_at: int, lost: bool) -> None:
        self.record_id, self.fail_at, self.lost = record_id, fail_at, lost
        self.batches, self.committed = [], []

    async def __call__(self, session: Any, record_id: UUID, *args: Any) -> list[int] | None:
        if record_id != self.record_id:  # the second room
            return await self.real(session, record_id, *args)
        updates = list(args[1])
        self.batches.append(updates)
        failing = len(self.batches) == self.fail_at
        if failing and not self.lost:
            await self.real(session, record_id, *args)  # rolled back
            raise OSError("connection lost before the commit")
        if failing:
            async with sessions_of(self.engine)() as other, other.begin():
                ids = await self.real(other, record_id, *args)
        else:
            ids = await self.real(session, record_id, *args)
        assert ids is not None
        self.committed += zip(ids, updates, strict=True)
        if failing:
            raise OSError("connection lost after the commit")
        return ids


class OneByOne:
    """The second room: the lineage of the first as it was opened, then every update alone."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.manager = InMemoryRoomManager(sessions_of(engine))
        self.engine = engine
        self.room: Room | None = None

    async def restart(self, first: Room) -> None:
        await crash(self.manager)
        state, *rows = first._lineage
        self.room = await self.manager.open(await create_draft_from_state(self.engine, state))
        for row in rows:
            await self.room.write(row, None)

    async def follow(self, updates: list[bytes], shown: tuple[object, dict[int, int]]) -> None:
        assert self.room is not None
        for update in updates:
            await self.room.write(update, None)  # raises if it is not accepted
        doc = self.room.ydoc
        assert (projection_or_code(doc), state_vector(doc)) == shown, "one by one"


async def burst_run(
    engine: AsyncEngine,
    seed: int,
    updates: int,
    monkeypatch: pytest.MonkeyPatch,
    *,
    honest: bool,
) -> None:
    rng = random.Random(seed)
    transactions = Transactions(engine, monkeypatch)
    monkeypatch.setattr(InMemoryRoomManager, "room_class", RecordingRoom)
    fuzz = Run(engine, rng)
    fuzz.honest = honest
    room = await fuzz.start()
    second = OneByOne(engine)
    await second.restart(room)
    users: list[UUID | None] = [None, *(uuid4() for _ in range(USERS - 1))]
    replicas = [copy_of(BASE) for _ in users]
    order_items: list[tuple[int, int]] = []
    behind: set[int] = set()  # users whose server copy misses something: they reconnect
    stats = fuzz.stats

    def item(u: int, live: Doc[Any]) -> tuple[str, bytes]:
        """One update of user ``u``: its kind and bytes (empty if there is nothing to send)."""
        choice = rng.random()
        if u in behind:
            behind.remove(u)
            return "honest", replicas[u].get_update(live.get_state())
        if not honest and choice < 0.15:  # a client id of its own: its first clocks
            return Hostile(rng).update(live, order_items)
        if choice < 0.25:  # the replica's sync step 2: also what earlier bursts lost
            return "honest", replicas[u].get_update(live.get_state())
        update, order_item = edit(rng, replicas[u])
        if order_item is not None:
            order_items.append(order_item)
        if choice < 0.30:
            return "withheld", EMPTY_UPDATE  # the user's next edits may be incomplete
        if not honest and choice < 0.36:
            if update and rng.random() < HIGH_CLOCK_SHARE:
                moved = moved_to_a_high_clock(rng, update)
                if moved is not None:
                    return "crafted_high_clock", moved
            return "mutated", mutate(rng, update)
        return "honest", update

    try:
        while stats["enqueued"] < updates:
            assert fuzz.room is not None and fuzz.manager is not None
            room = fuzz.room
            monkeypatch.setattr(rooms, "BATCH_UPDATES", rng.choice(BATCH_LIMITS))
            fail_at = rng.randint(1, 3) if rng.random() < 0.08 else 0
            transactions.start(fuzz.record_id, fail_at, rng.random() < 0.5)
            active = rng.sample(range(USERS), rng.randint(1, USERS))
            sent: list[tuple[int, str, bytes]] = []
            for _ in range(rng.randint(2, 40)):
                u = rng.choice(active)
                kind, update = item(u, room.ydoc)
                if update and update != EMPTY_UPDATE:
                    sent.append((u, kind, update))
            members: list[PendingWrite] = room.__dict__.setdefault("members", [])
            members.clear()
            lineage = len(room._lineage)
            tasks = [asyncio.create_task(room.write(update, users[u])) for u, _kind, update in sent]
            await asyncio.sleep(0)  # all are enqueued, or refused as not an update
            enqueued = list(members)
            assert len(transactions.batches) == 0
            stats["bursts"] += 1
            stats["enqueued"] += len(enqueued)
            if rng.random() < 0.15:
                for task in rng.sample(tasks, len(tasks) // 2):
                    if task.cancel():
                        stats["cancelled"] += 1
            closing: asyncio.Task[None] | None = None
            if rng.random() < 0.08:
                for _ in range(rng.randrange(6)):
                    await asyncio.sleep(0)
                assert fuzz.record_id is not None
                closing = asyncio.create_task(fuzz.manager.close(fuzz.record_id, discard=False))
                stats["closed_underneath"] += 1
            results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 60)
            # Cancelled callers do not wait for their members; the futures do.
            await asyncio.wait_for(
                asyncio.gather(*(m.future for m in enqueued), return_exceptions=True), 60
            )
            if closing is not None:
                await closing
            await settle(fuzz.manager)
            assert not room.unsettled() and not room.lock.locked()

            # What each member was told is what happened to it.
            failed = any(isinstance(m.future.exception(), RoomFailedError) for m in enqueued)
            told: list[tuple[int, PendingWrite]] = []
            for member in enqueued:
                error = member.future.exception()
                if error is None:
                    told.append((member.future.result(), member))
                    continue
                assert isinstance(error, RoomError), error
                stats[type(error).__name__] += 1
                if isinstance(error, RoomClosedError):
                    assert room.closed
            queued = {m.update for m in enqueued}
            for (_u, kind, update), result in zip(sent, results, strict=True):
                if kind in ALWAYS:  # refused from the bytes alone: never enqueued
                    assert update not in queued, kind
                    stats[f"{kind}_refused"] += 1
                if isinstance(result, InvalidUpdateError):
                    assert ALWAYS.get(kind, "invalid") == "invalid", kind
                    stats["invalid"] += 1
                elif isinstance(result, UnprojectableUpdateError) and update not in queued:
                    assert result.reason == ALWAYS.get(kind, CLOCK_OUT_OF_RANGE), kind
                    stats[CLOCK_OUT_OF_RANGE] += 1
                elif isinstance(result, int):
                    assert (result, update) in transactions.committed
            told.sort(key=lambda pair: pair[0])
            committed = transactions.committed
            assert [i for i, _ in committed] == sorted({i for i, _ in committed}), "ids"
            applied = committed if not failed else committed[: len(told)]
            assert [(i, m.update) for i, m in told] == applied, "told and committed differ"
            assert room._lineage[lineage:] == [update for _id, update in applied], "lineage"
            for user in users:  # each user's in the order they were enqueued
                ids = [i for i, m in told if m.user_id == user]
                in_order = [
                    m for m in enqueued if m.user_id == user and m.future.exception() is None
                ]
                assert ids == [m.future.result() for m in in_order], "order per user"
            if failed:  # the last batch alone, stored whole or not at all
                assert fail_at and room.closed
                lost = transactions.batches[-1] if transactions.lost else []
                assert [update for _id, update in committed[len(told) :]] == lost
                stats["failed_batches"] += 1
            else:
                assert not any(room._checked), "_checked"

            # The model, the second room, the rows.
            kinds = {update: kind for _u, kind, update in sent}
            for _id, update in committed:
                fuzz.model.apply_update(update)
                stats["accepted"] += 1
                stats[f"{kinds[update]}_accepted"] += 1
                if kinds[update] != "honest":
                    fuzz.crafted_in_model = True
            for batch in transactions.batches:
                stats["batches"] += 1
                stats["written"] += len(batch)
                stats["in_batches_of_two_or_more"] += len(batch) if len(batch) > 1 else 0
                stats["largest_batch"] = max(stats["largest_batch"], len(batch))
            model = projection_or_code(fuzz.model), state_vector(fuzz.model)
            frozen = stats["frozen"]
            if not failed:
                before = fuzz.shown()
                await second.follow([update for _id, update in committed], before)
                await fuzz.check("burst", retired=room.closed)
                if room.closed:
                    stats["retirements"] += 1
                    await fuzz.reopen(before, "retirement")
                else:
                    fuzz.count_merged(await assert_one_lineage(room, engine))
                    if rng.random() < 0.05:
                        await fuzz.reload()
            else:
                await second.follow(
                    [update for _id, update in committed],
                    (projection_or_code(replay([*room._lineage, *lost])), model[1]),
                )
                await crash(fuzz.manager)
                reopened = await fuzz.open()  # serves what was committed, applied or not
                if reopened.frozen:
                    stats["frozen"] += 1
                    await crash(fuzz.manager)
                    await fuzz.start()
                else:
                    assert fuzz.shown()[1] == model[1], "after a failed batch"
                    fuzz.count_merged(await assert_one_lineage(reopened, engine))
                    await fuzz.check("failed batch")
            assert fuzz.room is not None
            if stats["frozen"] > frozen:  # a new draft: new replicas
                replicas = [copy_of(BASE) for _ in users]
                order_items.clear()
            if fuzz.room is not room:
                await second.restart(fuzz.room)
            refused = {
                m.user_id
                for m in enqueued
                if isinstance(m.future.exception(), UnprojectableUpdateError)
                and kinds[m.update] == "honest"
            }
            unsaved = {
                m.user_id
                for m in enqueued
                if m.future.exception() is not None and kinds[m.update] == "honest"
            }
            for u, user in enumerate(users):
                live = fuzz.room.ydoc
                if user in unsaved and rng.random() < 0.8:
                    behind.add(u)
                if user in refused:  # the editor discards its copy after a 4422
                    replicas[u] = copy_of(live.get_update())
                    stats["resets"] += 1
                elif rng.random() < 0.5:  # it receives the broadcasts
                    replicas[u].apply_update(live.get_update(replicas[u].get_state()))
        if honest:
            assert not stats["model_differs_after_compaction"] and not stats["rebuild_differs"]
        assert stats["accepted"] > 0
    finally:
        result = dict(sorted(stats.items()))
        print(f"burst seed {seed}: retire_rows={fuzz.retire_rows} {result}")
        report(seed, fuzz.retire_rows, {"burst": 1, "honest_run": int(honest), **result})
        await fuzz.close()
        await crash(second.manager)


@pytest.mark.parametrize("run", range(BURST_RUNS))
async def test_bursts_match_their_updates_one_by_one(
    db_engine: AsyncEngine, run: int, old_rebuild: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every fourth run is honest: no crafted and no mutated update, and the model must agree
    across every compaction."""
    seed = BURST_SEED_OFFSET + FIRST_SEED + run
    await burst_run(db_engine, seed, BURST_UPDATES, monkeypatch, honest=run % 4 == 3)
