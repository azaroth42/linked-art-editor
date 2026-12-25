"""Rooms: the one live draft ``Doc`` per record, its persistence, and the ``RoomManager``.

``RoomManager`` is the narrow interface of decision B1: everything that reads or edits a live
draft goes through it, so a Yjs-wire-compatible sidecar could replace the implementation.
``InMemoryRoomManager`` implements it with ``pycrdt`` and runs only inside the single ``crdt-ws``
process (decision A4, ADR-0011); other processes call it through ``lae.crdt.client``.

Invariants (decisions B5 and B6, ADR-0027; ADR-0047; ADR-0070). A reviewer should be able to
check each one against the method named after it.

1. **One hydration per draft epoch** (``InMemoryRoomManager._load``). A draft is hydrated from
   ``records.data`` once, when its ``crdt_drafts`` row is inserted. Every later open of the
   same draft replays that row's ``state`` and the ``crdt_updates`` of the same epoch. The
   ``records`` row is locked ``FOR SHARE`` while that is decided, so a publish cannot commit
   between reading ``records.draft_epoch`` / ``data`` and reading (or inserting) the draft.
2. **Check, then persist, then apply, then broadcast** (``Room._write_batch``; ADR-0047,
   ADR-0075). This order holds per *batch* (invariant 12). Every update is validated (it
   decodes), then checked alone (``Room._check``: applied to the room's *shadow* ``Doc``, after
   the updates of the batch before it, and projected there with the very function
   ``Room.snapshot`` uses, ``lae.crdt.projectable``); then the whole batch is committed to
   ``crdt_updates`` in one transaction; then each update of it is applied to the ``Doc`` and
   appended to the room's lineage (invariant 10), in the same order; the broadcast is triggered
   by the ``Doc`` changing. An update that would leave the draft unprojectable is refused
   (``UnprojectableUpdateError``), and so is one that does not integrate completely
   (``IncompleteUpdateError``, invariant 9): nothing of it is persisted, applied or sent. So no
   persisted update leaves the draft unprojectable, and nothing a peer has seen can be missing
   from the database. A batch is written under the room lock by the room's own task, which no
   caller's cancellation reaches.
   **Memory never falls behind the database either:** if the commit fails (its outcome is then
   unknown: the acknowledgement of a commit can be lost) or an apply fails, the room is dropped
   (``RoomFailedError`` for the whole batch) and the next open rebuilds it from the rows.
   Otherwise a compaction at unload would delete a row the ``Doc`` does not contain.
3. **A superseded room writes nothing** (``lae.crdt.store.append_updates`` / ``compact``). Both
   statements only match a ``crdt_drafts`` row with the room's epoch. When the row is gone or
   has another epoch (the draft was published or discarded while this room was in memory), the
   batch and everything still waiting gets ``DraftSupersededError`` and the
   room is retired: every socket is closed with 4409 and the room is dropped without touching
   the database. ``open`` makes the same check before it returns a room that is in memory.
4. **Compaction is verified, and happens only at load and at unload** (``_load``,
   ``Room._compact``; contract 1.8c §2.3, §2.4). A live room never compacts. At load, inside
   the load's transaction (``records`` ``FOR SHARE``, the draft row ``FOR UPDATE``), and at
   unload (eviction, ``close(discard=False)``, ``stop``, the row bound), under the room lock and
   the manager's record lock, the candidate ``Doc.get_update()`` of the replayed document is
   written only if ``compaction_differs`` finds nothing: a ``Doc`` replayed from the candidate
   is regular and has the same state vector and the same projection. Otherwise nothing is
   written, the rows are kept (``compaction_refused``) and the room is not *compactable*. A
   room loaded from a verified compaction is built from the stored candidate. ``store.compact``
   leaves ``last_update_id`` and ``last_activity_at`` alone. A frozen room compacts nothing.
5. **No room is dropped while it has sockets** (``InMemoryRoomManager._retire``; S2 finding 3).
   Sockets are closed with an explicit code first: 4409 ``stale-epoch`` when the draft is gone,
   1012 ``room-closed`` when the room only leaves memory (the client reconnects and the room
   rehydrates), 4403 ``ejected`` for ``eject``. Idle eviction only takes rooms with no socket.
6. **Deleting a draft ends its epoch** (``close(discard=True)`` → ``store.delete_draft``).
7. **One process** (decision A4; ``lae.crdt.instance``). Two managers on one database would each
   compact away rows the other one's ``Doc`` does not contain. ``crdt-ws`` holds a PostgreSQL
   advisory lock for as long as it runs and a second process does not start.
8. **The shadow is a replay of the lineage** (``Room._rebuild_shadow``, ``Room._check``). It is
   built by ``replay`` of the lineage and of the members the batch in progress has accepted
   (``Room._checked``) at construction and after every refusal (a Yjs update
   cannot be undone), and changed otherwise only by the check of an incoming update. Whenever
   the room lock is free and the room is open, ``_checked`` is empty and the shadow is the same
   document as the ``Doc`` (invariant 10), so the check of the next update sees what the ``Doc``
   would hold after it. Nothing may apply an update to the ``Doc`` except ``Room._write_batch``.
9. **Only updates that integrate completely are accepted** (``Room._check``; issue #215
   review). yrs integrates a struct whose own client's earlier clocks are missing as soon as
   its origins are there (Yjs keeps it pending), and what the document then shows depends on
   the order and grouping of the updates. So an update is accepted only if it integrates
   completely in the shadow (``lae.crdt.protocol.is_integrated``): nothing is ever pending and
   nothing is ahead of its client's clock, so the room's document is one a browser agrees with
   for everything a browser sends. On a socket an incomplete update is dropped while the
   client's sync step 2 is outstanding (that step 2 carries it again), closes the socket with
   ``4100 resync`` after it (the client reconnects and its next step 2 carries it) and with
   final ``4422 incomplete-update`` if it is the step 2 itself. A draft stored before this rule
   whose rows do not replay completely, or one of whose rows no longer applies, is *frozen*
   (read-only, never compacted) until it is published or discarded; one whose rows replay to a
   regular document is served as replayed (``draft_integrated_late``) and compacted at load if
   verified.
10. **One lineage** (``replay``; contract 1.8c, ADR-0070). A ``Doc`` is what the calls that built
    it make it: crafted bytes that integrate completely can still resolve differently when a
    ``Doc`` is rebuilt from ``Doc.get_update()``. So the room's document, its shadow and every
    reload are made by the same calls in the same order: ``replay`` of the room's *lineage*
    (``Room._lineage``), which is the stored ``crdt_drafts.state`` (as loaded, or as compacted at
    load), then the epoch's ``crdt_updates`` rows by id, then every update the room accepted
    since, appended in ``Room._write_batch`` right after the ``Doc`` applied it. The members of
    a batch are never merged, neither as rows nor in one ``Doc`` transaction. A new draft's room is
    ``replay([state])`` of the state it stores. Nothing in use is ever built from, or brought
    up to date by, ``Doc.get_update()`` or ``merge_updates``; ``get_update()`` serves only the
    sync replies, the state a new draft stores, and the compaction candidate (invariant 4).
11. **The row bound** (``Room._extend_lineage``, ``InMemoryRoomManager._retire_at_bound``). A
    compactable room retires with ``1012 room-closed`` after the write that brings its lineage
    to ``retire_rows`` rows or ``retire_bytes`` bytes of updates (``RETIRE_ROWS``,
    ``RETIRE_BYTES``), compacting at unload; ``y-websocket`` reconnects and its sync step 2
    carries anything the new room lacks. A room that is not compactable retires at
    ``freeze_rows`` / ``freeze_bytes`` (``FREEZE_ROWS``, ``FREEZE_BYTES``) and is then loaded
    frozen. No write is refused because of a bound. The bound counts updates, not batches: the
    batch that reaches it ends with the update that reaches it, and a room past it writes one
    update per batch until the retirement has the lock.
12. **Batches** (``Room._drain``, ``Room._collect``, ``Room._write_batch``, ``Room._settle``;
    contract 1.8d, ADR-0075). Updates wait in the room's queue; one writer task, which exists only
    while something waits, takes what is there, up to ``BATCH_UPDATES``, ``BATCH_BYTES`` and
    ``BATCH_CHECK_SECONDS``. It waits for nothing more, so a lone update is written at once.

    - *One transaction, two statements, one row per update*, ids ascending in the order of the
      checks. A batch is stored whole or not at all. No ``await`` lies between the first apply of
      a batch and ``last_update_id``, so a snapshot, which takes no lock, never sees part of one.
    - *One share per user*, however many sockets: the writer takes one update of each waiting
      user in turn. A user's own updates keep their order.
    - *A refusal ends the batch.* What was accepted before it is committed; only then is its
      sender told (4422 makes the editor delete its local copy). What the closed socket sent
      after it is dropped unchecked; everybody else's updates go into the next batch.
    - *Every update is settled exactly once*, whatever happens: with the id of its row, its
      refusal, ``RoomFailedError`` (the batch failed: perhaps stored), ``RoomClosedError`` or
      ``DraftSupersededError`` (the room ended while it waited: not stored). A cancelled caller
      or a client that disconnects withdraws nothing.
    - *Sockets read ahead* (``Room._read``), up to ``CONNECTION_UPDATES`` and
      ``CONNECTION_BYTES``. A sync step 1 or 2, and a close by the reader itself, wait until the
      socket's earlier updates are settled, so the handshake is as sequential as without it, and
      the answer to a step 1 proves that everything the socket sent before it is stored and
      applied (the Publish dialog relies on that, issue #326).
      Awareness does not wait: a cursor may be ahead of its text while there is a backlog.

13. **Nothing reaches yrs that yrs cannot hold** (``Room._vet``; contract 1.8b §3 item 14, issue
    #345). ``lae.crdt.protocol.check_ranges`` walks the bytes of every update before any ``Doc``
    sees them. Clocks and ends beyond 2^31 - 1 are refused with ``UnprojectableUpdateError``
    (``"clock-out-of-range"``): yrs would integrate such a struct with a gap, report it as
    complete, and could panic at the next update. The bytes alone decide, so the update is never
    queued; its socket is closed (final ``4422``) once what it sent before is settled. Shapes that
    yrs reads differently from Yjs, or that corrupt it, are not an update (``4400``). What gets
    past that and still leaves a document yrs cannot encode is refused by the check
    (``Room._encodable``). At load (``_replay_stored``) a stored row the walk refuses is left out
    and the draft is frozen. If yrs panics all the same, ``open`` raises ``UnreadableDraftError``
    (``draft_unreadable``), no room is registered, and discarding the draft, which loads nothing,
    is the remedy. Outside the writer, which closes its room on any
    error, calls into yrs that could panic run in ``panics_raised``, so that a panic is an
    ``Exception`` and ends one socket or one call.

14. **A retirement is all or nothing, and stopping has a bound** (``_retire``, ``_within``; issue
    #363, ADR-0085). A retirement runs in a task of its own. A cancelled caller (the sweep, when
    the process stops) waits for it, still holding the record lock, and only then passes the
    cancellation on: the room is either as it was or gone, and never without somebody who ends its
    tasks. No wait for another task here hides the cancellation of the waiting one:
    ``asyncio.wait`` is used, not ``await task`` in a ``suppress(CancelledError)``. ``stop`` and
    ``abandon`` refuse new rooms and retire the ones there are. If that has not finished after
    ``STOP_SECONDS`` / ``ABANDON_SECONDS`` (a database that no longer answers), or if ``stop``
    itself is cancelled, what is left is dropped (``_drop_all``): rooms and sockets closed, every
    task cancelled, nothing compacted. That loses no accepted update, because an update is
    accepted once its batch is committed (invariant 2); one whose commit was cut off is answered
    ``RoomFailedError``, and its browser sends it again.

The derived root ``_label`` (Step 1.19a, ADR-0036). ``Room.snapshot`` returns the projection
with the root ``_label`` derived from the names in the room's ``label_language`` (the
``Settings.label_language`` the process was started with, given to every room by the manager).
Nothing is written for it: no update, no ``last_update_id``, no observer on the ``Doc``.

The first edit (Step 2.9, contract ``docs/contracts/2.9-collab-hooks.md`` §3.2, ADR-0050). The
*first edit* of a draft epoch is the first accepted update of the batch
``store.append_updates`` commits while the draft row's ``last_update_id`` is 0.
``Room._write_batch`` knows it without I/O: it reads ``self.last_update_id`` (a loaded room
carries the row's value, and only ``append_updates`` changes it) under the room lock before it
moves it. After the apply, and only then, it calls the
room's synchronous ``on_first_edit(FirstEdit(...))``, which the manager makes create a task and
return; the task (``crdt-ws``'s ``draft_started`` notification) runs on its own, in its own
transaction, never under the room lock. Nothing is added to the statements a batch issues,
and an open, a hydration, a snapshot, an extend, a compaction, an ``EMPTY_UPDATE``, a refused
update or a write that found its draft gone is not an edit. At most once per epoch; a crash
between the update's commit and the task's commit loses that one notification.

Maintenance mode (Step 2.17, ``lae.ops.maintenance``). The manager's ``write_gate`` is asked
in ``Room._handle_sync`` *before* a socket's update reaches ``Room.write``: a gate, nothing
inside the write changes. While it answers ``True`` the update is dropped (nothing persisted,
applied or sent), counted in ``Connection.maintenance_dropped``, and the socket receives the
typed message ``{"type": "maintenance"}`` once (``lae.crdt.protocol.MESSAGE_SYSTEM``). The
client still holds the update; when maintenance is over, the socket's next update, or the
broadcast that ends maintenance (``resume_after_maintenance``), closes it with ``4100 resync``
and the reconnect's sync step 2 carries every dropped update (invariant 9). An update already
in the room's queue when maintenance starts is persisted and broadcast normally. A gate that
fails (the settings cannot be read) lets the update through: the write itself needs the
database and fails on its own if it is down.

Presence (awareness). The server stamps ``user_id``, ``display_name``, ``kind`` (``"human"`` or
``"agent"``) and ``read_only`` on every state a socket publishes, so a client cannot pose as
someone else; states relayed for other clients are ignored. A joining socket receives every
current state at once, and the states a socket published are removed when it closes. The room's
own state is ``{"kind": "server", "draft_epoch", "base_version", "read_only": [user ids]}``:
a client whose user id is in ``read_only`` knows its edits are being dropped.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Final, Protocol
from uuid import UUID

from pycrdt import (
    Channel,
    Doc,
    YMessageType,
    YSyncMessageType,
    create_awareness_message,
    create_sync_message,
    handle_sync_message,
)
from pycrdt.websocket import YRoom
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.crdt import store
from lae.crdt.projectable import draft_jsonld, refusal_reason
from lae.crdt.protocol import (
    EMPTY_UPDATE,
    AwarenessEntry,
    ClockRangeError,
    ProtocolError,
    YrsPanicError,
    check_ranges,
    check_update,
    decode_awareness,
    decode_state_vector,
    encode_awareness,
    encode_system_message,
    frame_payload,
    is_integrated,
    panics_raised,
)
from lae.db.models import RecordStatus
from lae.labels.derive import DEFAULT_LABEL_LANGUAGE
from lae.logging import get_logger
from lae.projection import ProjectionError, hydrate, project
from lae.vocab.equivalents import Equivalents
from lae.vocab.recognised import recognised_in

RETIRE_ROWS: Final = 5_000
"""Rows in a compactable room's lineage before it retires with 1012 (invariant 11; owner B44)."""

RETIRE_BYTES: Final = 16 * 1024 * 1024
"""Bytes of rows in a compactable room's lineage before it retires (invariant 11; owner B44)."""

FREEZE_ROWS: Final = 20_000
"""Rows in a room that cannot compact before it retires and reloads frozen (owner B44)."""

FREEZE_BYTES: Final = 64 * 1024 * 1024
"""Bytes of rows in a room that cannot compact before it retires and reloads frozen (B44)."""

BATCH_UPDATES: Final = 128
"""Most updates in one batch: the commit costs the same up to here (contract 1.8d §2.6)."""

BATCH_BYTES: Final = 1024 * 1024
"""Most bytes of updates in one batch; a single larger update is a batch of its own."""

BATCH_CHECK_SECONDS: Final = 0.025
"""A batch ends once its checks have taken this long, so that its commit is not kept waiting."""

YIELD_CHECK_SECONDS: Final = 0.002
"""After a check that took longer the event loop gets a turn before the next one."""

CONNECTION_UPDATES: Final = 64
"""Most updates of one socket in the room; its reader waits for a settlement beyond them."""

CONNECTION_BYTES: Final = 1024 * 1024
"""Most bytes of them (one update is always allowed)."""

_clock = time.perf_counter
"""Times the checks of a batch; a name of its own so that a test can replace it."""

IDLE_SECONDS: Final = 600.0
"""Default time without a socket or a write after which a room leaves memory (B5)."""

SWEEP_SECONDS: Final = 30.0
"""Default interval of the idle-eviction sweep."""

DRAIN_SECONDS: Final = 5.0
"""How long a retiring room waits for its sockets to finish closing before it stops anyway."""

STOP_SECONDS: Final = 30.0
"""How long ``stop`` retires rooms in order; what is left is then dropped (invariant 14)."""

ABANDON_SECONDS: Final = 10.0
"""The same for ``abandon``, which writes nothing: another process may serve the database soon."""

DROP_SECONDS: Final = 5.0
"""How long dropped rooms' cancelled tasks get to end before ``stop`` returns without them."""

CLOSE_STALE_EPOCH: Final = 4409
"""WebSocket close code: the client's draft epoch is not the room's (decision B6)."""

REASON_STALE_EPOCH: Final = "stale-epoch"

CLOSE_ROOM_CLOSED: Final = 1012
"""WebSocket close code ("service restart"): the room left memory; reconnecting reopens it."""

REASON_ROOM_CLOSED: Final = "room-closed"

CLOSE_EJECTED: Final = 4403
"""WebSocket close code: the user was ejected (``RoomManager.eject``)."""

REASON_EJECTED: Final = "ejected"

CLOSE_PROTOCOL_ERROR: Final = 4400
"""WebSocket close code: the client sent something that is not y-sync or awareness.

In y-websocket 3.1 a close code of 4400-4499 is final (no reconnect); every other code makes
the provider reconnect. A client that sent garbage would send it again, so this one is final.
"""

REASON_PROTOCOL_ERROR: Final = "protocol-error"

CLOSE_INTERNAL_ERROR: Final = 1011
"""WebSocket close code: an update could not be persisted; the client reconnects and resends."""

REASON_PERSIST_FAILED: Final = "persist-failed"

REASON_INTERNAL_ERROR: Final = "internal-error"

CLOSE_UNPROJECTABLE_UPDATE: Final = 4422
"""WebSocket close code: the socket sent an update that would leave the draft unprojectable.

Final (4400-4499): y-websocket must not reconnect, it would send the same update again. The
client's document already contains the refused update; it discards its local copy and reloads.
"""

REASON_UNPROJECTABLE_UPDATE: Final = "unprojectable-update"

REASON_INCOMPLETE_UPDATE: Final = "incomplete-update"
"""Reason sent with 4422 when a sync step 2 does not integrate completely (invariant 9).

A step 2 holds everything the client has beyond the server's state vector; if that does not
integrate, the client holds structs it cannot complete itself, and resending would fail again.
"""

CLOSE_RESYNC: Final = 4100
"""WebSocket close code: an update sent after the client's sync step 2 did not integrate.

Not final (outside 4400-4499): y-websocket reconnects, and the step 2 it sends on the new socket
carries the update together with what it depends on (invariant 9).
"""

REASON_RESYNC: Final = "resync"

NOT_APPLICABLE: Final = "not-applicable"
"""Refusal reason: the update decodes but applying it raises (it may have changed part of the
document before it raised)."""

CLOCK_OUT_OF_RANGE: Final = "clock-out-of-range"
"""Refusal reason: the update names a clock yrs cannot hold (``lae.crdt.protocol.MAX_CLOCK``;
invariant 13). Known from the bytes alone, so it is refused before it is queued."""

logger = get_logger(__name__)
_yroom_log = logging.getLogger("lae.crdt.yroom")


def replay(parts: Sequence[bytes]) -> Doc[Any]:
    """A new Doc with each part applied, in order, by Doc.apply_update. Nothing else.

    The only way a document in use is built (invariant 10).
    """
    doc: Doc[Any] = Doc()
    for part in parts:
        doc.apply_update(part)
    return doc


COMPACTION_ERROR: Final = "error"
COMPACTION_IRREGULAR: Final = "irregular"
COMPACTION_STATE: Final = "state"
COMPACTION_UNPROJECTABLE: Final = "unprojectable"
COMPACTION_PROJECTION: Final = "projection"


def compaction_differs(replayed: Doc[Any], candidate: bytes) -> str | None:
    """None if replay([candidate]) is the document `replayed` is, for everything the room uses;
    otherwise what differs. Never raises (KeyboardInterrupt, SystemExit excepted).

    First match wins (contract 1.8c §2.3): ``"error"`` (building the replay or a step below
    raised; logged), ``"irregular"`` (something of the candidate is pending in its replay),
    ``"state"`` (the state vectors differ), ``"unprojectable"`` (``replayed`` does not project:
    such a draft is never compacted), ``"projection"`` (the projections differ, internal node
    IRIs included, or the candidate's replay does not project at all).
    """
    try:
        rebuilt = replay([candidate])
        if not is_integrated(rebuilt, candidate):
            return COMPACTION_IRREGULAR
        if decode_state_vector(rebuilt.get_state()) != decode_state_vector(replayed.get_state()):
            return COMPACTION_STATE
        try:
            expected = project(replayed)
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException:
            return COMPACTION_UNPROJECTABLE
        try:
            shown = project(rebuilt)
        except (ProjectionError, RecursionError):
            # The replay of the candidate does not project while the draft does: the crafted
            # case of #215 item 9 (an entry loses its ``_order``). A projection that differs.
            return COMPACTION_PROJECTION
        if shown != expected:
            return COMPACTION_PROJECTION
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:  # a pyo3 PanicException is a BaseException; fail closed
        logger.error("compaction_check_failed", error=repr(exc))
        return COMPACTION_ERROR
    return None


class RoomError(Exception):
    """Base class of the errors a ``RoomManager`` raises."""


class RecordNotFoundError(RoomError):
    """There is no ``records`` row with this id."""


class DraftNotFoundError(RoomError):
    """The record has no draft (no room in memory and no ``crdt_drafts`` row)."""


class DraftExistsError(RoomError):
    """A draft already exists, so it cannot be created from the given content."""


class RecordNotEditableError(RoomError):
    """The record is deleted or merged; no draft can be opened for it."""


class InvalidUpdateError(RoomError):
    """The bytes are not a Yjs update; nothing was persisted or applied."""


class DraftSupersededError(RoomError):
    """The draft this room holds was published or discarded; the room has been retired."""


class RoomClosedError(RoomError):
    """The room has left memory; open it again. Nothing of the update was stored."""


class RoomFailedError(RoomError):
    """A write could not be completed and the room no longer vouches for its ``Doc``.

    Either the insert of its batch into ``crdt_updates`` failed (it may have been committed all
    the same) or a committed update of the batch could not be applied. The room is closed and is
    rebuilt from the database on the next open; clients reconnect and resend.
    """


class UnprojectableUpdateError(RoomError):
    """The update would leave the draft unprojectable; nothing was persisted, applied or sent."""

    def __init__(self, record_id: UUID, reason: str) -> None:
        super().__init__(f"{record_id}: update refused ({reason})")
        self.reason = reason
        """A value of ``lae.crdt.projectable.refusal_reason``, ``"not-applicable"`` or
        ``"clock-out-of-range"``."""


class IncompleteUpdateError(RoomError):
    """Part of the update depends on something the room does not have (invariant 9).

    Nothing was persisted, applied or sent. Sent again together with what it depends on (as the
    client's sync step 2 does), it is accepted.
    """


class FrozenDraftError(RoomError):
    """The draft is frozen: its room takes no update; publishing or discarding it ends the epoch.

    Either it was stored with updates that would be refused now (before issue #215, that do not
    replay completely, invariant 9; before issue #345, whose clocks are out of range, invariant
    13), or it cannot be compacted and reached the freeze bound (invariant 11, issue #226).
    """


class UnreadableDraftError(RoomError):
    """The stored draft cannot be opened: yrs panics on it or cannot read its state (issue #345).

    No room exists for it and nothing of it was changed. Discarding it (``close(discard=True)``,
    which loads nothing) is the remedy; the next draft is hydrated from the published record.
    """


class EpochMismatchError(RoomError):
    """The caller holds another draft epoch than the record's current one (decision B6)."""

    def __init__(self, record_id: UUID, current: int) -> None:
        super().__init__(f"{record_id}: the current draft epoch is {current}")
        self.current = current


class Snapshot(BaseModel):
    """The state of a draft at one moment, as ``RoomManager.snapshot`` returns it."""

    record_id: UUID
    jsonld: dict[str, Any]
    """The draft projected to JSON-LD, **with** internal node IRIs (``lae.projection.project``),
    and the root ``_label`` derived from its names in the room's label language
    (``lae.labels.derive.with_derived_label``, Step 1.19a). Nothing is written for the label."""
    contributors: list[UUID]
    """Users whose updates the draft contains, in no particular order."""
    draft_epoch: int
    base_version: int
    """``records.version`` when the draft was hydrated."""
    last_update_id: int
    """Id of the last update the snapshot contains (``crdt_drafts.last_update_id``; 0 if none).

    It is the draft's version: every write changes it, compaction and eviction do not. A publish
    that must not lose edits made after its snapshot calls, in its transaction,
    ``lae.crdt.store.draft_unchanged(session, record_id, draft_epoch, last_update_id)``.
    ``max(crdt_updates.id)`` is **not** a substitute: compaction deletes those rows.
    """


@dataclass(frozen=True, slots=True)
class FirstEdit:
    """The first accepted update of a draft epoch (module docstring, "The first edit")."""

    record_id: UUID
    draft_epoch: int
    update_id: int
    """The update that made the draft edited."""
    user_id: UUID | None


FirstEditHook = Callable[[FirstEdit], None]
"""Called by ``Room._write_batch`` after the first edit is applied: synchronous, must not block."""

RowBoundHook = Callable[["Room"], None]
"""Called by ``Room._write_batch``, once, when the room reached its row bound (invariant 11):
synchronous, must not block; the manager only schedules the retirement."""

WriteGate = Callable[[], Awaitable[bool]]
"""Answers whether socket writes are paused now (maintenance mode, Step 2.17); see the module
docstring, "Maintenance mode"."""

MAINTENANCE_MESSAGE: Final = {"type": "maintenance"}
"""The typed message a socket receives when an update of its was dropped for maintenance."""


class RoomInfo(BaseModel):
    """One entry of ``RoomManager.list_rooms``."""

    record_id: UUID
    draft_epoch: int
    base_version: int
    connections: int
    contributors: list[UUID]
    idle_seconds: float
    """Seconds since the last write, connect or disconnect."""


class Actor(Protocol):
    """Who performs a server-side edit: a ``lae.auth.CurrentUser`` or anything shaped like one."""

    @property
    def id(self) -> UUID: ...

    @property
    def display_name(self) -> str: ...

    @property
    def kind(self) -> str: ...


@dataclass(eq=False)
class Connection:
    """One authenticated socket in a room."""

    channel: Channel
    user_id: UUID
    display_name: str
    kind: str
    """``"human"`` or ``"agent"`` (``users.kind``)."""
    read_only: bool
    """True without ``edit_draft``: document updates from this socket are dropped."""
    close_code: int | None = None
    close_reason: str = ""
    dropped_updates: int = 0
    """Document updates dropped because the connection is read-only."""
    maintenance_dropped: int = 0
    """Document updates dropped because maintenance mode was on (Step 2.17). Once it is off, the
    socket's next update closes it with ``4100 resync``: the reconnect's step 2 carries them."""
    synced: bool = False
    """True once a sync step 2 of this socket has been processed (invariant 9): until then an
    incomplete update is dropped without closing, because that step 2 carries it again."""
    waiting: int = 0
    """Updates of this socket in the room that are not settled yet (invariant 12)."""
    waiting_bytes: int = 0
    settled: asyncio.Event = field(default_factory=asyncio.Event)
    """Set whenever one of them is settled (``Room._until``)."""
    failure: RoomError | None = None
    """The end of the room, as an update of this socket met it; ``Room.attend`` raises it."""
    closing: asyncio.Event = field(default_factory=asyncio.Event)
    awareness_ids: set[int] = field(default_factory=set)

    def close(self, code: int, reason: str) -> None:
        """Ask the serving loop to stop; the transport then closes the socket with ``code``."""
        if self.close_code is None:
            self.close_code = code
            self.close_reason = reason
        self.closing.set()


@dataclass(eq=False)
class PendingWrite:
    """One update waiting in a room, or in the batch being written (a *member*; invariant 12)."""

    update: bytes
    """``Room._vet`` has passed it; not ``EMPTY_UPDATE``."""
    user_id: UUID | None
    connection: Connection | None
    """The socket that sent it as a sync update; ``None`` for ``Room.write`` (RPC, step 2)."""
    future: asyncio.Future[int]
    """The id of its row (0 if it was dropped with its socket), or the ``RoomError``."""
    queued_at: float = field(default_factory=time.monotonic)


@dataclass
class WriteCounters:
    """What the rooms of one manager have written, those that left memory included."""

    updates_written: int = 0
    batches_written: int = 0


def _yroom_exception_handler(exception: Exception, log: logging.Logger) -> bool:
    """Log an exception raised by a room's background tasks; the room keeps running."""
    logger.error("room_task_failed", error=repr(exception))
    return True


class Room(YRoom):
    """The live draft of one record: a ``pycrdt.websocket.YRoom`` that persists before it applies.

    Created and owned by ``InMemoryRoomManager``. ``YRoom`` contributes the broadcast of
    ``Doc`` changes to every socket and the server's awareness renewal; this class replaces its
    message loop (``attend`` instead of ``serve``) and adds persistence.
    """

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        record_id: UUID,
        record_uri: str,
        doc: Doc[Any],
        draft_epoch: int,
        base_version: int,
        contributors: set[UUID],
        last_update_id: int = 0,
        lineage: Sequence[bytes] = (),
        compactable: bool = True,
        frozen: bool = False,
        retire_rows: int = RETIRE_ROWS,
        retire_bytes: int = RETIRE_BYTES,
        freeze_rows: int = FREEZE_ROWS,
        freeze_bytes: int = FREEZE_BYTES,
        label_language: str = DEFAULT_LABEL_LANGUAGE,
        on_first_edit: FirstEditHook | None = None,
        on_row_bound: RowBoundHook | None = None,
        write_gate: WriteGate | None = None,
        counters: WriteCounters | None = None,
    ) -> None:
        """``doc`` must be ``replay(lineage)`` (invariant 10); a frozen room has no lineage."""
        super().__init__(
            ready=True, ydoc=doc, log=_yroom_log, exception_handler=_yroom_exception_handler
        )
        self._sessions = sessions
        self.record_id = record_id
        self.record_uri = record_uri
        self.draft_epoch = draft_epoch
        self.base_version = base_version
        self.contributors = contributors
        self.last_update_id = last_update_id
        self._lineage: list[bytes] = [] if frozen else list(lineage)
        """The bytes ``self.ydoc`` was built from, in the order they were applied (invariant
        10): the stored state, then the rows, then every update accepted since."""
        self.rows = max(len(self._lineage) - 1, 0)
        """``crdt_updates`` rows in the lineage (everything after the stored state)."""
        self.row_bytes = sum(len(part) for part in self._lineage[1:])
        """Their total size in bytes (the state is not counted)."""
        self.compactable = compactable
        """False when the load's compaction was refused (``compaction_differs``): the room is not
        retired at ``retire_rows`` and does not compact at unload (invariant 11)."""
        self.frozen = frozen
        """The stored draft did not replay completely (invariant 9), or could not compact and
        reached the freeze bound (invariant 11): read-only, never compacted."""
        self.retire_rows = retire_rows
        self.retire_bytes = retire_bytes
        self.freeze_rows = freeze_rows
        self.freeze_bytes = freeze_bytes
        self.retiring = False
        """Set once the room reached its row bound and the manager was told (invariant 11)."""
        self.on_row_bound = on_row_bound
        """Told, once, that the room reached its row bound; only schedules the retirement."""
        self.label_language = label_language
        """Language of the derived root ``_label`` (``Settings.label_language``, Step 1.19a)."""
        self.on_first_edit = on_first_edit
        """Told of the epoch's first edit after it is applied (module docstring)."""
        self.write_gate = write_gate
        """Asked before a socket's update is written; ``True`` drops it (maintenance mode)."""
        self.connections: set[Connection] = set()
        self.lock = asyncio.Lock()
        """Serialises check-persist-apply (one batch) and the compaction at unload."""
        self.counters = counters if counters is not None else WriteCounters()
        """What the rooms of the process have written (shared by the manager's rooms)."""
        self._waiting: OrderedDict[UUID | None, deque[PendingWrite]] = OrderedDict()
        """The updates nobody has checked yet, per user, the users in rotation (invariant 12);
        no queue in it is empty."""
        self._writer: asyncio.Task[None] | None = None
        """The task that writes them; ``None`` when nothing waits."""
        self._batch: list[PendingWrite] = []
        """The members of the batch being written, a refused one last."""
        self._checked: list[bytes] = []
        """The bytes of the batch's accepted members: on the shadow, not in the lineage yet."""
        self.closed = False
        self.superseded = False
        """True once a write or a compaction found the draft row gone (published, discarded)."""
        self.last_activity = time.monotonic()
        self._owners: dict[int, Connection] = {}
        self._empty = asyncio.Event()
        self._empty.set()
        self._runner: asyncio.Task[None] | None = None
        self._shadow: Doc[Any] = Doc()
        """A second replay of the lineage (invariant 8); a frozen room checks nothing and keeps
        it empty."""
        if not frozen:
            self._rebuild_shadow()

    # -- lifecycle ---------------------------------------------------------------------------

    async def run(self) -> None:
        """Start the room's background tasks (broadcast, awareness renewal)."""
        self._runner = asyncio.create_task(self.start(), name=f"room-{self.record_id}")
        await self.started.wait()
        # Until the Doc is observed a change would not be broadcast.
        await self.ydoc_observed.wait()
        self._publish_server_state()

    async def shutdown(self) -> None:
        """Stop the background tasks. The caller has closed the sockets first."""
        runner = self._runner
        if runner is None:
            return
        await self.end_tasks()
        await asyncio.wait({runner})  # a cancellation that arrives here is the caller's
        self._runner = None
        if not runner.cancelled() and (error := runner.exception()) is not None:
            logger.error("room_task_failed", record_id=str(self.record_id), error=repr(error))

    async def end_tasks(self) -> None:
        """Tell the background tasks to end, without waiting for them. Never suspends."""
        with contextlib.suppress(RuntimeError):  # not running
            await self.stop()
        self._task_group = None  # ``stop`` raises before this if only the awareness has ended
        if self._runner is not None:
            self._runner.cancel()

    async def writer_ended(self) -> None:
        """Wait for the writer task of a closed room, which has at most one step left to take."""
        if self._writer is not None:
            await asyncio.wait({self._writer})

    def tasks(self) -> set[asyncio.Task[None]]:
        """The room's own tasks that have not ended: its background tasks and its writer."""
        return {
            task for task in (self._runner, self._writer) if task is not None and not task.done()
        }

    async def wait_empty(self, seconds: float) -> bool:
        """Wait until no socket is being served; ``False`` if that takes longer than ``seconds``."""
        try:
            async with asyncio.timeout(seconds):
                await self._empty.wait()
        except TimeoutError:
            return False
        return True

    def touch(self) -> None:
        """Record activity, postponing idle eviction."""
        self.last_activity = time.monotonic()

    # -- reading -----------------------------------------------------------------------------

    def snapshot(self, known: Equivalents) -> Snapshot:
        """Project the draft as it is now, with its derived root ``_label`` (Step 1.19a).

        ``known`` is what the concept records here state; the caller has loaded it, as nothing
        is awaited here."""
        with panics_raised():
            jsonld = draft_jsonld(self.ydoc, self.label_language, known)
        return Snapshot(
            record_id=self.record_id,
            jsonld=jsonld,
            contributors=sorted(self.contributors),
            draft_epoch=self.draft_epoch,
            base_version=self.base_version,
            last_update_id=self.last_update_id,
        )

    def info(self) -> RoomInfo:
        """Describe the room for ``list_rooms``."""
        return RoomInfo(
            record_id=self.record_id,
            draft_epoch=self.draft_epoch,
            base_version=self.base_version,
            connections=len(self.connections),
            contributors=sorted(self.contributors),
            idle_seconds=round(time.monotonic() - self.last_activity, 3),
        )

    # -- writing (invariants 2, 3, 4) --------------------------------------------------------

    async def write(self, update: bytes, user_id: UUID | None) -> int:
        """Check ``update``, then persist it, then apply it to the ``Doc`` (which broadcasts it).

        The update waits in the room's queue and is written with whatever else waits (invariant
        12). Returns the id of its own ``crdt_updates`` row (``last_update_id`` for an empty
        update, which is not stored). Raises ``InvalidUpdateError`` (nothing happened),
        ``UnprojectableUpdateError`` (the update would leave the draft unprojectable; nothing
        happened and the room stays open), ``IncompleteUpdateError`` (part of the update depends
        on something the room does not have; likewise), ``FrozenDraftError`` (the room takes no
        update; likewise), ``DraftSupersededError`` or ``RoomClosedError``
        (nothing happened, the room is gone), or ``RoomFailedError`` (the update may or may not be
        in the database, and the room is closed so that it is rebuilt from there). If the caller
        is cancelled the update is written all the same.
        """
        self._vet(update, user_id)
        if update == EMPTY_UPDATE:
            return self.last_update_id
        if self.frozen:
            raise FrozenDraftError(str(self.record_id))
        if self.closed:
            raise RoomClosedError(str(self.record_id))
        return await asyncio.shield(self._enqueue(update, user_id, None).future)

    def _vet(self, update: bytes, user_id: UUID | None) -> None:
        """Refuse what the bytes alone rule out, before the update is queued (invariant 13).

        ``InvalidUpdateError`` for bytes that are not an update, ``UnprojectableUpdateError``
        (``CLOCK_OUT_OF_RANGE``) for clocks yrs cannot hold. No document has seen the update, so
        there is nothing to rebuild and no batch to end.
        """
        try:
            check_update(update)
        except ClockRangeError as exc:
            self._log_refused(user_id, CLOCK_OUT_OF_RANGE, update)
            raise UnprojectableUpdateError(self.record_id, CLOCK_OUT_OF_RANGE) from exc
        except ProtocolError as exc:
            raise InvalidUpdateError(str(exc)) from exc

    def _log_refused(self, user_id: UUID | None, reason: str, update: bytes) -> None:
        logger.warning(
            "update_refused",
            record_id=str(self.record_id),
            user_id=None if user_id is None else str(user_id),
            reason=reason,
            size=len(update),
        )

    # The queue and the writer (invariant 12).

    def _enqueue(
        self, update: bytes, user_id: UUID | None, connection: Connection | None
    ) -> PendingWrite:
        """Queue an update behind its user's earlier ones; start the writer if none runs."""
        member = PendingWrite(
            update, user_id, connection, asyncio.get_running_loop().create_future()
        )
        if connection is not None:
            connection.waiting += 1
            connection.waiting_bytes += len(update)
        self._waiting.setdefault(user_id, deque()).append(member)
        if self._writer is None:
            self._writer = asyncio.create_task(self._drain(), name=f"room-writer-{self.record_id}")
            self._writer.add_done_callback(self._writer_ended)
        return member

    def _peek(self) -> PendingWrite | None:
        """The member ``_next`` would take. Settles as dropped, unchecked, the members before it
        whose socket the server has closed; they do not cost their user a turn."""
        while self._waiting:
            user_id, queue = next(iter(self._waiting.items()))
            while queue:
                member = queue[0]
                if member.connection is None or member.connection.close_code is None:
                    return member
                self._settle(queue.popleft(), None)
            del self._waiting[user_id]
        return None

    def _next(self) -> PendingWrite | None:
        """Take the oldest member of the first user, who moves to the end of the rotation (or out
        of it, if nothing of theirs waits)."""
        member = self._peek()
        if member is None:
            return None
        queue = self._waiting[member.user_id]
        queue.popleft()
        if queue:
            self._waiting.move_to_end(member.user_id)
        else:
            del self._waiting[member.user_id]
        return member

    async def _drain(self) -> None:
        """The writer: write batches until nothing waits. One task at a time (``_writer``).

        The lock is released, and the loop yields, between two batches: ``asyncio.Lock`` is fair,
        so a retirement that waits for it gets it before the next batch. Whatever happens, every
        member is settled when the task ends.
        """
        fatal: BaseException | None = None
        try:
            while self._waiting and not self.closed:
                async with self.lock:
                    if self.closed:
                        break
                    try:
                        await self._write_batch()
                    except BaseException:
                        self.closed = True  # before the lock is free
                        raise
                if not self.closed:
                    await asyncio.sleep(0)
        except BaseException as exc:
            self.closed = True
            logger.error("room_writer_failed", record_id=str(self.record_id), error=repr(exc))
            if isinstance(exc, KeyboardInterrupt | SystemExit | asyncio.CancelledError):
                fatal = exc
            self._fail_batch(exc)
        # No await from here on: nothing can be enqueued between "nothing waits" and "no writer".
        self._leave()
        if fatal is not None:
            raise fatal

    def _leave(self) -> None:
        """The writer's last step: settle what still waits, then there is no writer.

        Something waits here only in a closed room; nothing was attempted for it.
        """
        error = DraftSupersededError if self.superseded else RoomClosedError
        while self._waiting:  # taken one by one: an error here leaves the rest to be found
            user_id, queue = next(iter(self._waiting.items()))
            while queue:
                self._settle(queue.popleft(), error(str(self.record_id)))
            del self._waiting[user_id]
        self._writer = None

    def _writer_ended(self, writer: asyncio.Task[None]) -> None:
        """Called when a writer task is done. ``_drain`` ends with ``_leave``, so there is nothing
        to do, unless the task was cancelled before its first step (no line of ``_drain`` ran) or
        ``_leave`` itself raised: its updates would wait for ever, and so would every later one,
        because the room would still have a writer (invariant 12)."""
        if self._writer is not writer:
            return
        self.closed = True
        cause = None if writer.cancelled() else writer.exception()
        logger.error(
            "room_writer_failed",
            record_id=str(self.record_id),
            error="cancelled before its first step" if cause is None else repr(cause),
        )
        self._fail_batch(None)
        self._leave()

    async def _collect(self) -> tuple[PendingWrite, RoomError] | None:
        """Check waiting members one by one on the shadow and gather the accepted ones in
        ``_batch`` and their bytes in ``_checked``; the refused member, which ends the batch.

        The batch also ends when nothing waits, at ``BATCH_UPDATES``, ``BATCH_BYTES`` or
        ``BATCH_CHECK_SECONDS``, and with the member that brings the room to its row bound. Its
        first member is taken whatever its size.
        """
        size, spent = 0, 0.0
        while (head := self._peek()) is not None:
            if self._batch and size + len(head.update) > BATCH_BYTES:
                return None
            member = self._next()
            assert member is head
            self._batch.append(member)  # from now on the batch's to settle
            started = _clock()
            try:
                self._check(member.update)  # synchronous, on the members accepted before it
            except RoomError as exc:
                if isinstance(exc, UnprojectableUpdateError):
                    self._log_refused(member.user_id, exc.reason, member.update)
                return member, exc
            took = _clock() - started
            self._checked.append(member.update)
            size += len(member.update)
            spent += took
            if (
                len(self._batch) >= BATCH_UPDATES
                or size >= BATCH_BYTES
                or spent >= BATCH_CHECK_SECONDS
                or self._bound_reached(self.rows + len(self._batch), self.row_bytes + size)
            ):
                return None
            if took > YIELD_CHECK_SECONDS:
                await asyncio.sleep(0)  # other rooms wait for one check at most
        return None

    async def _write_batch(self) -> None:
        """Check, persist, apply and settle one batch (invariants 2 and 12). Holds the lock.

        Returns with the room closed, and the batch settled with the error, if it failed or found
        its draft gone.
        """
        refused = await self._collect()
        if self.closed:  # the shadow could not be rebuilt after a refusal
            self._fail_batch(None if refused is None else refused[1])
            return
        accepted = self._batch if refused is None else self._batch[:-1]
        bound = False
        ids: list[int] = []
        if accepted:
            users = [member.user_id for member in accepted if member.user_id is not None]
            try:
                async with self._sessions() as session:
                    async with session.begin():
                        appended = await store.append_updates(
                            session,
                            self.record_id,
                            self.draft_epoch,
                            self._checked,
                            list(dict.fromkeys(users)),
                        )
            except Exception as exc:
                # Not known to be persisted, so not applied and not broadcast. Not known to be
                # absent either: the rows are there if only the commit's answer was lost. The Doc
                # can no longer be trusted to contain every row, so the room goes.
                self.closed = True
                logger.error("update_not_persisted", record_id=str(self.record_id), error=repr(exc))
                self._fail_batch(exc)
                return
            if appended is None:
                self.closed = self.superseded = True
                batch, self._batch = self._batch, []
                for member in batch:
                    self._settle(member, DraftSupersededError(str(self.record_id)))
                return
            # Committed. From here on the batch survives a crash (replayed on the next open).
            ids = appended
            await self._persisted(ids[-1])
            # The first edit of the epoch, known without I/O: only append_updates changes the
            # row's last_update_id, and this room carries it (contract 2.9 §3.2 item 8).
            first = self.last_update_id == 0
            # Invariant 12: no await until last_update_id names what the Doc holds.
            for update_id, member in zip(ids, accepted, strict=True):
                try:
                    # A call of its own per member: observers queue one broadcast for each.
                    self.ydoc.apply_update(member.update)
                except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
                    raise
                except BaseException as exc:
                    # The shadow applied it, so only a defence (ADR-0027 item 8); a pyo3
                    # PanicException is a BaseException and must close the room all the same.
                    self.closed = True
                    logger.error(
                        "update_not_applied",
                        record_id=str(self.record_id),
                        update_id=update_id,
                        error=repr(exc),
                    )
                    self._fail_batch(exc)
                    return
                # Invariant 10: the Doc changed by exactly this call, so the lineage records it.
                bound = self._extend_lineage(member.update)
                if member.user_id is not None:
                    self.contributors.add(member.user_id)
            self.last_update_id = ids[-1]
            self._checked = []
            self.touch()
            self.counters.updates_written += len(ids)
            self.counters.batches_written += 1
            if first:
                self._first_edit(ids[0], accepted[0].user_id)
        for update_id, member in zip(ids, accepted, strict=True):
            self._settle(member, update_id)
        if refused is not None:  # told only now, when what it rests on is stored
            self._settle(*refused)
        self._batch = []
        if bound:
            self._reach_row_bound()

    def _fail_batch(self, cause: BaseException | None) -> None:
        """Settle what is left of the batch with ``RoomFailedError``: perhaps stored."""
        batch, self._batch = self._batch, []
        for member in batch:
            error = RoomFailedError(str(self.record_id))
            error.__cause__ = cause
            self._settle(member, error)

    def _settle(self, member: PendingWrite, result: int | RoomError | None) -> None:
        """Tell a member's writer what became of it: the id of its row, an error, or ``None``
        for a member dropped because its socket had been closed.

        Synchronous, so a socket that must close is closed before the next member is taken
        (invariant 12), and at most once per member.
        """
        if member.future.done():
            return
        if isinstance(result, RoomError):
            member.future.set_exception(result)
            member.future.exception()  # nobody may be waiting for it: not "never retrieved"
        else:
            member.future.set_result(result or 0)
        connection = member.connection
        if connection is None:
            return
        connection.waiting -= 1
        connection.waiting_bytes -= len(member.update)
        connection.settled.set()
        if isinstance(result, UnprojectableUpdateError):
            # The room is healthy and is not retired. What this socket sent after the refused
            # update is dropped (``_peek``).
            connection.close(CLOSE_UNPROJECTABLE_UPDATE, REASON_UNPROJECTABLE_UPDATE)
        elif isinstance(result, IncompleteUpdateError):
            self._incomplete(connection, member.update, step_2=False)
        elif isinstance(result, RoomError):
            self._close_for(connection, result)
            connection.failure = connection.failure or result

    @staticmethod
    def _close_for(connection: Connection, error: RoomError) -> None:
        """Close a socket whose update met the end of the room."""
        if isinstance(error, DraftSupersededError):
            connection.close(CLOSE_STALE_EPOCH, REASON_STALE_EPOCH)
        elif isinstance(error, RoomClosedError):
            # The room left memory while the update waited; the client reconnects and resends
            # (and meets the epoch guard if the draft is gone).
            connection.close(CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED)
        else:  # RoomFailedError: the client resends on reconnect
            connection.close(CLOSE_INTERNAL_ERROR, REASON_PERSIST_FAILED)

    def unsettled(self) -> list[PendingWrite]:
        """Every member not settled yet, those of the batch being written included."""
        return self._batch + [member for queue in self._waiting.values() for member in queue]

    def _extend_lineage(self, update: bytes) -> bool:
        """Append an applied update to the lineage; whether the room has now reached its bound.

        One ``list.append``, two additions and one comparison (contract 1.8c §3 item 8). The
        caller holds the lock and has just applied ``update`` to the ``Doc``.
        """
        self._lineage.append(update)
        self.rows += 1
        self.row_bytes += len(update)
        return self._bound_reached(self.rows, self.row_bytes)

    def _bound_reached(self, rows: int, row_bytes: int) -> bool:
        """Whether a lineage of ``rows`` rows and ``row_bytes`` bytes is at the bound."""
        if self.compactable:
            return rows >= self.retire_rows or row_bytes >= self.retire_bytes
        return rows >= self.freeze_rows or row_bytes >= self.freeze_bytes

    def _reach_row_bound(self) -> None:
        """Tell the manager, once, that the room should retire (invariant 11); never raises."""
        if self.retiring:
            return
        self.retiring = True
        if self.on_row_bound is None:
            return
        try:
            self.on_row_bound(self)
        except Exception as exc:
            logger.error("row_bound_hook_failed", record_id=str(self.record_id), error=repr(exc))

    def _first_edit(self, update_id: int, user_id: UUID | None) -> None:
        """Tell ``on_first_edit``; never raises (the write has succeeded whatever it does)."""
        if self.on_first_edit is None:
            return
        try:
            self.on_first_edit(FirstEdit(self.record_id, self.draft_epoch, update_id, user_id))
        except Exception as exc:
            logger.error(
                "first_edit_hook_failed",
                record_id=str(self.record_id),
                draft_epoch=self.draft_epoch,
                error=repr(exc),
            )

    def _check(self, update: bytes) -> None:
        """Refuse ``update`` unless the draft stays regular and projectable (invariants 2, 8, 9).

        Applies ``update`` to the shadow, then, first match wins: the apply raised →
        ``UnprojectableUpdateError("not-applicable")``; something of the update did not integrate
        (``is_integrated``) → ``IncompleteUpdateError`` (what yrs shows of an incomplete update is
        not what a Yjs client shows, so it is not projected); the shadow can no longer be encoded →
        ``"not-applicable"`` again (``_encodable``); the shadow does not project as
        ``Room.snapshot`` would (``lae.crdt.projectable.refusal_reason``) →
        ``UnprojectableUpdateError(reason)``. Before raising, the shadow is rebuilt; if that
        fails the room is closed (``RoomFailedError``) rather than checking with a dirty shadow.
        On success the shadow stays ahead of the ``Doc`` until ``_write_batch`` applies the
        same update there. Synchronous: touches neither the database, nor the ``Doc``, nor a
        socket. The caller holds the lock.
        """
        refusal: RoomError
        try:
            self._shadow.apply_update(update)
        except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
            raise
        except BaseException as exc:  # pyo3 turns a Rust panic into a BaseException
            # The failed apply may have changed the shadow part-way (#215 finding 1).
            logger.warning("update_not_applicable", record_id=str(self.record_id), error=repr(exc))
            refusal = UnprojectableUpdateError(self.record_id, NOT_APPLICABLE)
        else:
            if not self._integrated(update):
                refusal = IncompleteUpdateError(str(self.record_id))
            elif not self._encodable():
                refusal = UnprojectableUpdateError(self.record_id, NOT_APPLICABLE)
            else:
                reason = refusal_reason(self._shadow, self.label_language)
                if reason is None:
                    return
                refusal = UnprojectableUpdateError(self.record_id, reason)
        try:
            self._rebuild_shadow()
        except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
            raise
        except BaseException as exc:
            # The shadow still holds the refused update and cannot be replaced, so the room can
            # no longer check anything: it goes, and is rebuilt from the rows (nothing of the
            # refused update is there).
            self.closed = True
            logger.error("shadow_not_rebuilt", record_id=str(self.record_id), error=repr(exc))
            raise RoomFailedError(str(self.record_id)) from exc
        raise refusal

    def _integrated(self, update: bytes) -> bool:
        """Whether the shadow holds all of ``update``; ``False`` if that cannot be told (a pyo3
        panic is a ``BaseException``), so that the refusal still rebuilds the shadow."""
        try:
            return is_integrated(self._shadow, update)
        except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
            raise
        except BaseException as exc:
            logger.error("integration_unknown", record_id=str(self.record_id), error=repr(exc))
            return False

    def _encodable(self) -> bool:
        """Whether ``get_update()`` still works on the shadow (invariant 13).

        Crafted bytes with ordinary clocks can also leave a document on which it panics (issue
        #345: a deleted parent whose child was deleted in part), and a draft that cannot be
        encoded cannot be synced to a browser, compacted or loaded again.
        """
        try:
            self._shadow.get_update()
        except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
            raise
        except BaseException as exc:
            logger.warning("update_not_encodable", record_id=str(self.record_id), error=repr(exc))
            return False
        return True

    def _rebuild_shadow(self) -> None:
        """Make the shadow the replay of the lineage, the very calls that built the ``Doc``, and
        of the members the batch in progress has accepted.

        Never from ``Doc.get_update()``: a crafted update can integrate completely and still be
        resolved differently in a ``Doc`` rebuilt from it (invariant 10).
        """
        self._shadow = replay([*self._lineage, *self._checked])

    async def _persisted(self, update_id: int) -> None:
        """Hook between the commit of a batch and its apply, given the last id. Does nothing; the
        crash test overrides it."""

    async def _compact(self) -> None:
        """The compaction at unload (invariant 4). The caller holds the room lock and the
        manager's record lock, and drops the room afterwards.

        Only for an open, compactable, not frozen room with rows. The candidate is the ``Doc``'s
        ``get_update()``; it is written (``store.compact``, one transaction) only if
        ``compaction_differs`` finds nothing, else ``compaction_refused`` is logged and nothing is
        written. Raises ``DraftSupersededError`` if the draft is gone.
        """
        if self.closed or self.frozen or not self.compactable or self.rows == 0:
            return
        with panics_raised():
            candidate = self.ydoc.get_update()
        differs = compaction_differs(self.ydoc, candidate)
        if differs is not None:
            logger.error(
                "compaction_refused",
                record_id=str(self.record_id),
                draft_epoch=self.draft_epoch,
                rows=self.rows,
                differs=differs,
                when="unload",
            )
            return
        await self._compaction_verified()
        async with self._sessions() as session:
            async with session.begin():
                current = await store.compact(
                    session, self.record_id, self.draft_epoch, candidate, self.last_update_id
                )
        if not current:
            self.closed = self.superseded = True
            raise DraftSupersededError(str(self.record_id))

    async def _compaction_verified(self) -> None:
        """Hook between an unload compaction's verification and its transaction; does nothing
        (tests override it to hold a retirement there)."""

    # -- sockets -----------------------------------------------------------------------------

    async def serve(self, channel: Channel) -> None:
        """Not available: a socket needs an authenticated ``Connection`` (use ``attend``)."""
        raise NotImplementedError("use InMemoryRoomManager.serve(room, connection)")

    async def attend(self, connection: Connection) -> None:
        """Serve one socket until it disconnects or ``connection.close`` is called.

        Returns normally in both cases; the transport closes the socket with
        ``connection.close_code`` if one was set.
        """
        if self.closed:
            connection.close(CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED)
            return
        if self.frozen:
            # Invariant 9: listed as read-only in the server state, so the editor says so.
            connection.read_only = True
        channel = connection.channel
        self.clients.add(channel)
        self.connections.add(connection)
        self._empty.clear()
        self.touch()
        self._publish_server_state()
        try:
            try:
                await channel.send(create_sync_message(self.ydoc))
                # y-websocket servers send the known presence on connect; YRoom does not (S2
                # finding 4).
                states = self.awareness.encode_awareness_update(list(self.awareness.states))
                await channel.send(create_awareness_message(states))
                await self._read(connection)
            except Exception:
                await self._until_settled(connection)
                raise
            # What the socket sent before it went is still in the queue. If this wait is
            # cancelled, it is written all the same.
            await self._until_settled(connection)
            if connection.failure is not None:
                raise connection.failure
        finally:
            self.clients.discard(channel)
            self.connections.discard(connection)
            self._forget_presence(connection)
            self._publish_server_state()
            self.touch()
            if not self.connections:
                self._empty.set()

    async def _read(self, connection: Connection) -> None:
        """Handle the socket's frames in order until it disconnects or is closed.

        Reads ahead (invariant 12): a sync update is queued and the next frame is read while it
        waits to be written.
        """
        channel = connection.channel
        closing = asyncio.ensure_future(connection.closing.wait())
        receiving: asyncio.Future[bytes] | None = None
        try:
            while connection.close_code is None:
                receiving = asyncio.ensure_future(channel.__anext__())
                await asyncio.wait({receiving, closing}, return_when=asyncio.FIRST_COMPLETED)
                if not receiving.done():
                    receiving.cancel()
                    # Not ``await receiving``: that would take this task's own cancellation for
                    # the one just asked for (invariant 14).
                    await asyncio.wait({receiving})
                    if not receiving.cancelled():
                        receiving.exception()  # the socket is closed anyway
                    break
                try:
                    message = receiving.result()
                except StopAsyncIteration:
                    break
                if connection.close_code is not None:
                    break  # closed, by the writer perhaps, while the frame arrived
                if message:
                    await self._handle(connection, message)
        finally:
            closing.cancel()
            if receiving is not None:
                receiving.cancel()  # nothing if it is done

    async def _until(self, connection: Connection, holds: Callable[[], bool]) -> None:
        """Wait until ``holds()``, which only a settlement of this socket's members can change.

        Only the socket's own reader waits here. The writer runs while anything is unsettled.
        """
        while not holds():
            connection.settled.clear()
            await connection.settled.wait()

    async def _until_settled(self, connection: Connection) -> None:
        """Wait until nothing of the socket is in the queue or in a batch."""
        await self._until(connection, lambda: connection.waiting == 0)

    async def _handle(self, connection: Connection, message: bytes) -> None:
        """Process one frame; a failure closes this socket only, and only after the updates it
        sent before that frame are settled."""
        try:
            with panics_raised():
                kind = message[0]
                if kind == YMessageType.SYNC:
                    await self._handle_sync(connection, message)
                elif kind == YMessageType.AWARENESS:
                    self._handle_awareness(connection, frame_payload(message[1:]))
            # Other message types (y-websocket auth, query-awareness) have no meaning here.
        except (ProtocolError, InvalidUpdateError, IndexError) as exc:
            logger.warning("protocol_error", record_id=str(self.record_id), error=str(exc))
            await self._until_settled(connection)
            connection.close(CLOSE_PROTOCOL_ERROR, REASON_PROTOCOL_ERROR)
        except UnprojectableUpdateError:  # refused by ``_vet``, or a sync step 2
            await self._until_settled(connection)  # told only when what it sent before is stored
            connection.close(CLOSE_UNPROJECTABLE_UPDATE, REASON_UNPROJECTABLE_UPDATE)
        except (DraftSupersededError, RoomClosedError, RoomFailedError) as exc:
            self._close_for(connection, exc)
            raise
        except Exception as exc:
            logger.error("message_failed", record_id=str(self.record_id), error=repr(exc))
            await self._until_settled(connection)
            connection.close(CLOSE_INTERNAL_ERROR, REASON_INTERNAL_ERROR)

    async def _handle_sync(self, connection: Connection, message: bytes) -> None:
        """A sync update is queued; the two sync steps wait for the updates before them."""
        step = message[1]
        if step == YSyncMessageType.SYNC_UPDATE:
            await self._handle_update(connection, frame_payload(message[2:]))
            return
        if step not in (YSyncMessageType.SYNC_STEP1, YSyncMessageType.SYNC_STEP2):
            raise ProtocolError(f"unknown sync message type {step}")
        await self._until_settled(connection)
        if connection.close_code is not None:
            return  # an update before it was refused, or the server closed the socket
        payload = frame_payload(message[2:])  # rejects a truncated one before pycrdt asserts
        if step == YSyncMessageType.SYNC_STEP1:
            try:
                with panics_raised():
                    reply = handle_sync_message(message[1:], self.ydoc)
            except Exception as exc:
                raise ProtocolError(f"bad state vector: {exc}") from exc
            if reply is not None:
                await connection.channel.send(reply)
            return
        try:
            if await self._takes(connection, payload):
                await self.write(payload, connection.user_id)
        except IncompleteUpdateError:
            self._incomplete(connection, payload, step_2=True)
        finally:
            connection.synced = True

    async def _handle_update(self, connection: Connection, update: bytes) -> None:
        """Queue a sync update; wait first if the socket has as much in the room as it may."""
        if not await self._takes(connection, update):
            return
        self._vet(update, connection.user_id)
        await self._until(
            connection,
            lambda: (
                connection.waiting == 0
                or (
                    connection.waiting < CONNECTION_UPDATES
                    and connection.waiting_bytes + len(update) <= CONNECTION_BYTES
                )
            ),
        )
        if connection.close_code is None:
            self._enqueue(update, connection.user_id, connection)

    async def _takes(self, connection: Connection, update: bytes) -> bool:
        """The gates before a socket's update is written: empty, read-only, maintenance."""
        if update == EMPTY_UPDATE:
            return False
        if connection.read_only:
            connection.dropped_updates += 1
            return False
        if await self._writes_paused():
            await self._drop_for_maintenance(connection)
            return False
        if connection.maintenance_dropped:
            # Maintenance is over and this socket's dropped updates are only in its own
            # document: the reconnect's sync step 2 carries them (invariant 9).
            await self._until_settled(connection)
            connection.close(CLOSE_RESYNC, REASON_RESYNC)
            return False
        return True

    async def _writes_paused(self) -> bool:
        """The write gate's answer; a gate that fails lets the write through (logged)."""
        if self.write_gate is None:
            return False
        try:
            return await self.write_gate()
        except Exception as exc:
            logger.warning("write_gate_failed", record_id=str(self.record_id), error=repr(exc))
            return False

    async def _drop_for_maintenance(self, connection: Connection) -> None:
        """Drop a socket's update during maintenance; tell the socket the first time."""
        connection.maintenance_dropped += 1
        if connection.maintenance_dropped == 1:
            logger.info(
                "update_dropped_maintenance",
                record_id=str(self.record_id),
                user_id=str(connection.user_id),
            )
            await connection.channel.send(encode_system_message(MAINTENANCE_MESSAGE))

    def _incomplete(self, connection: Connection, update: bytes, *, step_2: bool) -> None:
        """Handle an update of this socket that did not integrate completely (invariant 9).

        Nothing of it was persisted, applied or sent. Before the client's sync step 2 it is
        dropped: that step 2 carries it again with what it depends on (the honest reconnect,
        y-websocket sends a live edit before it answers the server's step 1). After it, the
        socket is closed with ``4100 resync`` so that y-websocket reconnects and sends a full
        step 2. A step 2 that does not integrate cannot be completed by resending it: final 4422.
        """
        if step_2:
            action = "refused"
            connection.close(CLOSE_UNPROJECTABLE_UPDATE, REASON_INCOMPLETE_UPDATE)
        elif connection.synced:
            action = "resync"
            connection.close(CLOSE_RESYNC, REASON_RESYNC)
        else:
            action = "dropped"
        logger.warning(
            "update_incomplete",
            record_id=str(self.record_id),
            user_id=str(connection.user_id),
            size=len(update),
            action=action,
        )

    # -- presence ----------------------------------------------------------------------------

    def _server_state(self) -> dict[str, Any]:
        return {
            "kind": "server",
            "draft_epoch": self.draft_epoch,
            "base_version": self.base_version,
            "read_only": sorted({str(c.user_id) for c in self.connections if c.read_only}),
        }

    def _publish_server_state(self) -> None:
        """Set the room's own awareness state if it changed (broadcast by ``YRoom``)."""
        state = self._server_state()
        if self._task_group is not None and self.awareness.get_local_state() != state:
            self.awareness.set_local_state(state)

    def _known_clock(self, client_id: int) -> int:
        # An unknown client counts as clock 0, as in y-protocols and pycrdt: a first state must
        # carry a clock of at least 1 (every client's constructor has already used 0).
        meta = self.awareness.meta.get(client_id)
        return 0 if meta is None else int(meta["clock"])

    def _handle_awareness(self, connection: Connection, payload: bytes) -> None:
        """Stamp, apply and broadcast the presence states this socket publishes.

        Only entries newer than what the room knows are taken, which drops the echoes
        y-websocket sends for other clients' states. An entry for a client id that another
        user's socket published is dropped as well.
        """
        accepted: list[AwarenessEntry] = []
        for client_id, clock, state in decode_awareness(payload):
            if client_id == self.awareness.client_id:
                continue
            known = self._known_clock(client_id)
            present = client_id in self.awareness.states
            if not (clock > known or (clock == known and state is None and present)):
                continue
            owner = self._owners.get(client_id)
            if owner is not None and owner is not connection:
                if owner.user_id != connection.user_id:
                    continue
                owner.awareness_ids.discard(client_id)  # the same user moved to a new socket
            if state is None:
                self._owners.pop(client_id, None)
                connection.awareness_ids.discard(client_id)
            else:
                state = {
                    **state,
                    "user_id": str(connection.user_id),
                    "display_name": connection.display_name,
                    "kind": connection.kind,
                    "read_only": connection.read_only,
                }
                self._owners[client_id] = connection
                connection.awareness_ids.add(client_id)
            accepted.append((client_id, clock, state))
        self._spread_awareness(accepted, connection)

    def _forget_presence(self, connection: Connection) -> None:
        """Remove the states a closed socket published (S2 finding 5)."""
        gone: list[AwarenessEntry] = []
        for client_id in connection.awareness_ids:
            if self._owners.get(client_id) is connection:
                del self._owners[client_id]
                if client_id in self.awareness.states:
                    gone.append((client_id, self._known_clock(client_id) + 1, None))
        connection.awareness_ids.clear()
        self._spread_awareness(gone, connection)

    def _spread_awareness(self, entries: list[AwarenessEntry], origin: Connection) -> None:
        if not entries:
            return
        update = encode_awareness(entries)
        self.awareness.apply_awareness_update(update, origin)
        if self._task_group is None:
            return
        message = create_awareness_message(update)
        for client in list(self.clients):
            # The sender gets its own states back (same clock, so it ignores them): y-websocket
            # counts any message as a sign of life.
            self._task_group.start_soon(self._send_to_client, client, message)


async def _to_the_end(task: asyncio.Task[None]) -> None:
    """Wait until ``task`` is done, whatever happens to the waiting task, and raise its error.

    A cancellation of the waiting task is passed on once ``task`` is done, never dropped. Only for
    a task that ends by itself, or that somebody else cancels (``_drop_all``).
    """
    cancelled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as exc:
            cancelled = exc
    if cancelled is None:
        if task.cancelled():  # by ``_drop_all``; nobody has cancelled the caller
            raise RoomFailedError("the room was dropped: this crdt-ws process is shutting down")
        task.result()
        return
    if not task.cancelled() and (error := task.exception()) is not None:
        logger.error("room_retirement_failed", task=task.get_name(), error=repr(error))
    raise cancelled


class RoomManager(Protocol):
    """Everything that may be done to live drafts (decision B1). Later phases add, never reshape."""

    async def open(self, record_id: UUID) -> Room:
        """Return the record's room, loading or creating its draft if necessary."""
        ...

    async def get(self, record_id: UUID) -> Room | None:
        """Return the record's room if it is in memory, without loading anything."""
        ...

    async def is_open(self, record_id: UUID) -> bool:
        """Return whether the record's room is in memory."""
        ...

    async def snapshot(self, record_id: UUID) -> Snapshot:
        """Project the record's draft; raise ``DraftNotFoundError`` if it has none."""
        ...

    async def close(
        self,
        record_id: UUID,
        *,
        discard: bool,
        draft_epoch: int | None = None,
        idle_for: timedelta | None = None,
    ) -> None:
        """Drop the room from memory; with ``discard`` also delete the draft and end its epoch.

        ``draft_epoch`` limits a discard to the draft of that epoch, ``idle_for`` to a draft
        without activity for that long. A draft that does not qualify is left as it is.
        """
        ...

    async def apply_update(self, record_id: UUID, update: bytes, user_id: UUID | None) -> None:
        """Persist, apply and broadcast a Yjs update on behalf of ``user_id``."""
        ...

    async def list_rooms(self) -> list[RoomInfo]:
        """Describe every room in memory."""
        ...

    async def eject(self, user_id: UUID) -> int:
        """Disconnect every socket of a user; return how many were closed."""
        ...

    async def transact(self, record_id: UUID, actor: Actor, fn: Callable[[Doc[Any]], None]) -> str:
        """Apply ``fn(doc)`` as one Yjs transaction tagged with ``actor``; return its id.

        Phase 3 Step 3.6 implements this.
        """
        raise NotImplementedError

    async def revert(self, record_id: UUID, transaction_ids: Sequence[str]) -> None:
        """Undo the given ``transact`` transactions (decision B11).

        Phase 3 Step 3.6 implements this.
        """
        raise NotImplementedError


class InMemoryRoomManager:
    """``RoomManager`` keeping ``Room`` objects in this process, persisted by ``lae.crdt.store``.

    Use as ``async with InMemoryRoomManager(sessionmaker) as manager`` or call ``start`` /
    ``stop``. Exactly one instance may serve a database (decision A4).
    """

    room_class: type[Room] = Room

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        idle_seconds: float = IDLE_SECONDS,
        retire_rows: int = RETIRE_ROWS,
        retire_bytes: int = RETIRE_BYTES,
        freeze_rows: int = FREEZE_ROWS,
        freeze_bytes: int = FREEZE_BYTES,
        sweep_seconds: float = SWEEP_SECONDS,
        label_language: str = DEFAULT_LABEL_LANGUAGE,
        on_first_edit: Callable[[FirstEdit], Awaitable[None]] | None = None,
        write_gate: WriteGate | None = None,
    ) -> None:
        self._sessions = sessions
        self.write_gate = write_gate
        """Given to every room: whether socket writes are paused (``crdt-ws``: maintenance)."""
        self.idle_seconds = idle_seconds
        self.retire_rows = retire_rows
        """A compactable room retires after the write that brings it to this many rows."""
        self.retire_bytes = retire_bytes
        """... or to this many bytes of rows."""
        self.freeze_rows = freeze_rows
        """A room that cannot compact retires at this many rows and reloads frozen."""
        self.freeze_bytes = freeze_bytes
        """... or at this many bytes of rows."""
        self.sweep_seconds = sweep_seconds
        self.label_language = label_language
        """Given to every room this manager opens (``create_crdt_app``: the setting)."""
        self.counters = WriteCounters()
        """Totals of every room this manager has opened (``GET /internal/system/stats``)."""
        self._rooms: dict[UUID, Room] = {}
        self._locks: dict[UUID, tuple[asyncio.Lock, int]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._running: set[Room] = set()
        """Every room whose tasks may be running, those no longer in ``_rooms`` included."""
        self._retiring: set[asyncio.Task[None]] = set()
        """The retirements in progress (invariant 14)."""
        self._sweeper: asyncio.Task[None] | None = None
        self._abandoned = False
        self._stopping = False
        """Set by ``stop``: no room is opened any more (until ``start``)."""
        self.on_first_edit = on_first_edit
        """Run in a task of its own for the first edit of every draft epoch (``crdt-ws``: the
        ``draft_started`` notification); never awaited by a write."""
        self._first_edit_tasks: set[asyncio.Task[None]] = set()
        """The pending ``on_first_edit`` tasks (also in ``_tasks``); ``stop`` drains them."""

    # -- lifecycle ---------------------------------------------------------------------------

    async def start(self) -> None:
        """Start the idle-eviction sweep."""
        self._stopping = False
        if self._sweeper is None:
            self._sweeper = asyncio.create_task(self._sweep(), name="room-sweeper")

    async def stop(self) -> None:
        """Compact and drop every room, closing its sockets with 1012 so that clients reconnect.

        Each room is retired under its record lock (invariant 4), like an eviction. An eviction
        in progress is finished first. No room can be opened meanwhile (``RoomFailedError``).
        Always returns, about ``STOP_SECONDS`` + ``DROP_SECONDS`` later at most, and leaves no task
        running that can be ended (invariant 14).
        """
        self._stopping = True
        await self._within(STOP_SECONDS, self._retire_all(), "stop")

    async def _retire_all(self) -> None:
        """The orderly part of ``stop``."""
        if self._sweeper is not None:
            self._sweeper.cancel()
            await asyncio.wait({self._sweeper})
            self._sweeper = None
        for record_id, room in list(self._rooms.items()):
            async with self._record_lock(record_id):
                if self._rooms.get(record_id) is room:
                    try:
                        await self._retire(
                            room, CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED, compact=True
                        )
                    except Exception as exc:  # the other rooms still have to go
                        logger.error(
                            "room_retirement_failed", record_id=str(record_id), error=repr(exc)
                        )
        await self._drain_first_edits()
        while self._tasks:  # a socket that ended may have started another retirement
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _within(self, seconds: float, work: Coroutine[Any, Any, None], what: str) -> None:
        """Run ``work``, which retires rooms, for at most ``seconds``; then drop what is left.

        The same if the caller is cancelled meanwhile; the cancellation is then passed on.
        """
        task = asyncio.create_task(work, name=f"rooms-{what}")
        try:
            await asyncio.wait({task}, timeout=seconds)
        finally:
            if not task.done() or any(room.tasks() for room in self._running):
                await self._drop_all(task, what)
        if task.done() and not task.cancelled():
            task.result()

    async def _drop_all(self, work: asyncio.Task[None], what: str) -> None:
        """End every room at once, without compaction and without waiting for the database.

        What was accepted is in ``crdt_updates``; the next load compacts it (invariant 14).
        """
        logger.error("rooms_dropped", during=what, rooms=len(self._running))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + DROP_SECONDS
        while True:
            for room in list(self._running):
                room.closed = True  # before its writer or a retirement gets the lock again
                for connection in list(room.connections):
                    connection.close(CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED)
                await room.end_tasks()
            tasks = {work, *self._tasks, *self._retiring}
            tasks |= {task for room in self._running for task in room.tasks()}
            if self._sweeper is not None:
                tasks.add(self._sweeper)
            tasks = {task for task in tasks if not task.done()}
            left = deadline - loop.time()
            if not tasks or left <= 0:
                break
            for task in tasks:
                task.cancel()
            # Again after a while: a task may meet the cancellation while it cleans up.
            await asyncio.wait(tasks, timeout=min(left, 1.0))
        if tasks:
            logger.error("room_tasks_not_ended", tasks=sorted(task.get_name() for task in tasks))
        self._rooms.clear()
        self._running.clear()
        self._sweeper = None

    async def _drain_first_edits(self) -> None:
        """Give pending first-edit tasks ``DRAIN_SECONDS`` to finish, then cancel them (lost)."""
        pending = set(self._first_edit_tasks)
        if not pending:
            return
        _, late = await asyncio.wait(pending, timeout=DRAIN_SECONDS)
        for task in late:
            task.cancel()
        if late:
            logger.warning("first_edit_tasks_cancelled", count=len(late))

    def _room_first_edit_hook(self) -> FirstEditHook | None:
        """The rooms' synchronous hook: it only starts a task running ``on_first_edit``."""
        handler = self.on_first_edit
        if handler is None:
            return None

        async def run(event: FirstEdit) -> None:
            try:
                await handler(event)
            except Exception as exc:
                logger.error(
                    "first_edit_notification_failed",
                    record_id=str(event.record_id),
                    draft_epoch=event.draft_epoch,
                    error=repr(exc),
                )

        def schedule(event: FirstEdit) -> None:
            task = asyncio.create_task(run(event), name=f"first-edit-{event.record_id}")
            self._tasks.add(task)
            self._first_edit_tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            task.add_done_callback(self._first_edit_tasks.discard)

        return schedule

    def _room_row_bound_hook(self) -> RowBoundHook:
        """The rooms' synchronous row-bound hook: it only starts the retirement task."""

        def schedule(room: Room) -> None:
            task = asyncio.create_task(
                self._retire_at_bound(room), name=f"retire-at-bound-{room.record_id}"
            )
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        return schedule

    async def _retire_at_bound(self, room: Room) -> None:
        """Retire a room that reached its row bound with 1012, compacting it (invariant 11).

        Unlike ``_retire_soon`` the room stays registered until the record lock is held, so an
        ``open`` of the record waits for the compaction rather than reading the rows under it.
        """
        logger.info(
            "room_retiring",
            record_id=str(room.record_id),
            rows=room.rows,
            row_bytes=room.row_bytes,
            compactable=room.compactable,
        )
        try:
            async with self._record_lock(room.record_id):
                if self._rooms.get(room.record_id) is room:
                    await self._retire(room, CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED, compact=True)
        except Exception as exc:
            logger.error("room_retirement_failed", record_id=str(room.record_id), error=repr(exc))

    def _new_room(
        self,
        record: store.RecordRow,
        doc: Doc[Any],
        *,
        draft_epoch: int,
        base_version: int,
        contributors: set[UUID],
        last_update_id: int = 0,
        lineage: Sequence[bytes] = (),
        compactable: bool = True,
        frozen: bool = False,
    ) -> Room:
        return self.room_class(
            self._sessions,
            record_id=record.id,
            record_uri=record.uri,
            doc=doc,
            draft_epoch=draft_epoch,
            base_version=base_version,
            contributors=contributors,
            last_update_id=last_update_id,
            lineage=lineage,
            compactable=compactable,
            frozen=frozen,
            retire_rows=self.retire_rows,
            retire_bytes=self.retire_bytes,
            freeze_rows=self.freeze_rows,
            freeze_bytes=self.freeze_bytes,
            label_language=self.label_language,
            on_first_edit=self._room_first_edit_hook(),
            on_row_bound=self._room_row_bound_hook(),
            write_gate=self.write_gate,
            counters=self.counters,
        )

    async def abandon(self) -> None:
        """Drop every room **without writing anything** and refuse to open rooms from now on.

        For a process that may no longer be the only ``crdt-ws`` on its database
        (``lae.crdt.instance``): its ``Doc`` objects must not be compacted over what another
        process has written. Sockets are closed with 1012; nothing is lost, because every
        update a room accepted is in ``crdt_updates`` already. Returns within ``ABANDON_SECONDS`` +
        ``DROP_SECONDS``, also if the database that was lost no longer answers (invariant 14).
        """
        self._abandoned = True
        await self._within(ABANDON_SECONDS, self._abandon_all(), "abandon")

    async def _abandon_all(self) -> None:
        """The orderly part of ``abandon``."""
        for room in list(self._rooms.values()):
            await self._retire(room, CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED)
        while self._retiring:  # begun before; a room may have left ``_rooms`` already
            await asyncio.wait(self._retiring)

    async def __aenter__(self) -> InMemoryRoomManager:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.stop()

    @contextlib.asynccontextmanager
    async def _record_lock(self, record_id: UUID) -> AsyncIterator[None]:
        """Serialise open, close and eviction of one record's room."""
        lock, users = self._locks.get(record_id, (asyncio.Lock(), 0))
        self._locks[record_id] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            lock, users = self._locks[record_id]
            if users <= 1:
                del self._locks[record_id]
            else:
                self._locks[record_id] = (lock, users - 1)

    # -- RoomManager -------------------------------------------------------------------------

    async def open(
        self,
        record_id: UUID,
        *,
        content: dict[str, Any] | None = None,
        created_by: UUID | None = None,
        create: bool = True,
        expected_epoch: int | None = None,
    ) -> Room:
        """Return the record's room, loading its draft or creating one from ``records.data``.

        ``content`` replaces ``records.data`` as the JSON-LD a **new** draft is hydrated from
        (revert to a revision, Step 1.14; templates); with an existing draft it raises
        ``DraftExistsError``. ``created_by`` is stored on a new draft. With ``create=False`` a
        record without a draft raises ``DraftNotFoundError`` instead of getting one.

        ``expected_epoch`` is the draft epoch the caller holds (a socket's ``?epoch=``). If it
        is not the record's current one, ``EpochMismatchError`` is raised and **no draft is
        created**: a stale browser tab must not leave a new draft behind on a record that was
        just published.

        Also raises ``RecordNotFoundError``, ``RecordNotEditableError`` (deleted or merged),
        ``UnreadableDraftError`` (yrs panics on the stored draft; no room is registered and nothing
        is written) and ``lae.projection.ProjectionError`` (content that cannot be hydrated).
        """
        async with self._record_lock(record_id):
            self._refuse_when_ending()
            room = self._rooms.get(record_id)
            if room is not None and not room.closed:
                async with self._sessions() as session:
                    current = await store.draft_is_current(session, record_id, room.draft_epoch)
                if current:
                    if expected_epoch is not None and expected_epoch != room.draft_epoch:
                        raise EpochMismatchError(record_id, room.draft_epoch)
                    if content is not None:
                        raise DraftExistsError(str(record_id))
                    return room
                logger.warning("room_superseded", record_id=str(record_id), via="open")
                await self._retire(room, CLOSE_STALE_EPOCH, REASON_STALE_EPOCH)
            elif room is not None and room.superseded:
                await self._retire(room, CLOSE_STALE_EPOCH, REASON_STALE_EPOCH)
            elif room is not None:
                # Closed by a failed write and not yet retired; its sockets reconnect.
                await self._retire(room, CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED)
            try:
                with panics_raised():
                    room = await self._load(record_id, content, created_by, create, expected_epoch)
            except YrsPanicError as exc:
                logger.error("draft_unreadable", record_id=str(record_id), error=str(exc))
                raise UnreadableDraftError(str(record_id)) from exc
            self._refuse_when_ending()  # ``stop`` may have begun, and would not know this room
            self._rooms[record_id] = room
            self._running.add(room)
            await room.run()
            return room

    def _refuse_when_ending(self) -> None:
        if self._abandoned or self._stopping:
            raise RoomFailedError("this crdt-ws process is shutting down")

    async def _load(
        self,
        record_id: UUID,
        content: dict[str, Any] | None,
        created_by: UUID | None,
        create: bool,
        expected_epoch: int | None = None,
    ) -> Room:
        """Build the room from the draft rows, or hydrate a new draft (invariants 1, 4, 10).

        Everything happens in one transaction that holds ``records`` ``FOR SHARE`` and the draft
        row ``FOR UPDATE``: the replay, the verification and the compaction at load. If the
        compaction's statements or the commit fail, ``RoomFailedError`` (nothing registered;
        what is stored is the old lineage or the new one, whole).
        """
        compacting = False
        try:
            async with self._sessions() as session:
                async with session.begin():
                    # Locked against a concurrent publish until the draft is read or inserted.
                    record = await store.load_record(session, record_id, for_share=True)
                    if record is None:
                        raise RecordNotFoundError(str(record_id))
                    epoch = record.draft_epoch
                    draft = await store.load_draft(session, record_id, for_update=True)
                    if draft is not None and draft.draft_epoch != epoch:
                        # Cannot happen while every deletion goes through store.delete_draft.
                        logger.error(
                            "stale_draft_deleted",
                            record_id=str(record_id),
                            draft_epoch=draft.draft_epoch,
                            record_epoch=epoch,
                        )
                        new_epoch = await store.delete_draft(session, record_id)
                        assert new_epoch is not None
                        epoch, draft = new_epoch, None
                    if expected_epoch is not None and expected_epoch != epoch:
                        raise EpochMismatchError(record_id, epoch)
                    if draft is None:
                        if not create:
                            raise DraftNotFoundError(str(record_id))
                        if record.status is not RecordStatus.ACTIVE:
                            raise RecordNotEditableError(str(record_id))
                        return await self._hydrate(session, record, epoch, content, created_by)
                    if content is not None:
                        raise DraftExistsError(str(record_id))
                    updates = await store.load_updates(session, record_id, draft.draft_epoch)
                    doc, lineage, frozen = self._replay_stored(record_id, draft, updates)
                    compactable = True
                    if not frozen and updates:
                        candidate = doc.get_update()
                        differs = compaction_differs(doc, candidate)
                        rows = len(updates)
                        row_bytes = sum(len(update) for _id, update in updates)
                        if differs is None:
                            compacting = True
                            if not await store.compact(
                                session,
                                record_id,
                                draft.draft_epoch,
                                candidate,
                                through_update_id=updates[-1][0],
                            ):
                                # Cannot happen: the row is locked with this very epoch.
                                raise RoomFailedError(str(record_id))
                            # Built from the stored candidate, not kept from the replay.
                            lineage = [candidate]
                            doc = replay(lineage)
                        else:
                            compactable = False
                            logger.error(
                                "compaction_refused",
                                record_id=str(record_id),
                                draft_epoch=draft.draft_epoch,
                                rows=rows,
                                differs=differs,
                                when="load",
                            )
                            if rows >= self.freeze_rows or row_bytes >= self.freeze_bytes:
                                frozen = True
                                logger.error(
                                    "draft_frozen",
                                    record_id=str(record_id),
                                    draft_epoch=draft.draft_epoch,
                                    reason="uncompactable",
                                )
        except RoomError:
            raise
        except Exception as exc:
            if not compacting:
                raise
            logger.error("compaction_failed", record_id=str(record_id), error=repr(exc))
            raise RoomFailedError(str(record_id)) from exc
        return self._loaded(
            self._new_room(
                record,
                doc,
                draft_epoch=draft.draft_epoch,
                base_version=draft.base_version,
                contributors=set(draft.contributors),
                last_update_id=draft.last_update_id,
                lineage=lineage,
                compactable=compactable,
                frozen=frozen,
            )
        )

    async def _hydrate(
        self,
        session: AsyncSession,
        record: store.RecordRow,
        epoch: int,
        content: dict[str, Any] | None,
        created_by: UUID | None,
    ) -> Room:
        """A new draft: its room is the replay of the state it stores (contract 1.8c §2.2)."""
        hydrated = hydrate(record.data if content is None else content, record.uri)
        state = hydrated.get_update()
        doc = replay([state])
        if project(doc) != project(hydrated):  # cannot happen for what hydrate makes
            logger.error("hydration_not_replayable", record_id=str(record.id))
            raise RoomFailedError(str(record.id))
        await store.insert_draft(
            session,
            record.id,
            draft_epoch=epoch,
            base_version=record.version,
            state=state,
            created_by=created_by,
        )
        return self._new_room(
            record,
            doc,
            draft_epoch=epoch,
            base_version=record.version,
            contributors=set(),
            lineage=[state],
        )

    @staticmethod
    def _replay_stored(
        record_id: UUID, draft: store.DraftRow, updates: list[tuple[int, bytes]]
    ) -> tuple[Doc[Any], list[bytes], bool]:
        """``(document, lineage, frozen)``: the stored state and rows replayed in order.

        The replay of ``replay``, with the bookkeeping of contract 1.8b §3 item 13 read between
        its calls: whether each part integrated completely when it was applied. A draft stored
        before #215 whose rows integrated late but replay to a regular document is served as
        replayed (``draft_integrated_late``); one that is not regular, or one of whose rows no
        longer applies (its lineage could not be replayed again), is frozen (``draft_frozen``).
        So is one with a row that ``check_ranges`` refuses, stored before #345. That row is left
        out: yrs may panic or crash on it, no browser made it, and without it the draft shows
        everything that does not rest on it (a later row that names one of its structs is refused
        with it; one that rests on that row stays pending in yrs and is not shown either). A
        *state* it refuses is applied all the same (yrs wrote it, and there is no draft without
        it); it is walked as yrs writes it (``written_by_yrs``). A state that does not apply
        raises ``UnreadableDraftError``; a panic is left to ``open``.
        """
        doc: Doc[Any] = Doc()
        try:
            doc.apply_update(draft.state)
        except Exception as exc:
            logger.error("draft_unreadable", record_id=str(record_id), error=repr(exc))
            raise UnreadableDraftError(str(record_id)) from exc
        applies = InMemoryRoomManager._in_range(record_id, 0, draft.state, state=True)
        in_order = is_integrated(doc, draft.state)
        lineage = [draft.state]
        for update_id, update in updates:
            if not InMemoryRoomManager._in_range(record_id, update_id, update):
                applies = False
                continue
            try:
                doc.apply_update(update)
            except Exception as exc:  # only rows persisted before #215 (checked since)
                applies = False
                logger.error(
                    "update_not_replayed",
                    record_id=str(record_id),
                    update_id=update_id,
                    error=repr(exc),
                )
            else:
                # Every update accepted since #215 integrated completely when it was checked
                # against this very sequence of calls (invariants 9, 10), so it does so again.
                in_order = in_order and is_integrated(doc, update)
                lineage.append(update)
        if in_order and applies:
            return doc, lineage, False
        # What every socket is sent, also of a frozen room: if yrs panics here, nobody can open the
        # draft, and ``open`` says so.
        encoded = doc.get_update()
        # The regularity test of contract 1.8b §3 item 13. ``get_update()`` is only read here,
        # never applied: the room is the replay above, whichever branch is taken.
        if (
            applies
            and is_integrated(doc, encoded)
            and all(is_integrated(doc, part) for part in lineage)
        ):
            logger.warning(
                "draft_integrated_late", record_id=str(record_id), draft_epoch=draft.draft_epoch
            )
            return doc, lineage, False
        logger.error(
            "draft_frozen",
            record_id=str(record_id),
            draft_epoch=draft.draft_epoch,
            reason="irregular",
        )
        return doc, [], True

    @staticmethod
    def _in_range(record_id: UUID, update_id: int, part: bytes, *, state: bool = False) -> bool:
        """Whether a stored part (the state is 0) would pass ``check_ranges`` today; logs if not.

        The ``state`` is judged as what yrs wrote, not as what a client may send: yrs writes an
        empty string where a client cut a surrogate pair, and that must not freeze the draft.
        """
        try:
            check_ranges(part, written_by_yrs=state)
        except ProtocolError as exc:
            logger.error(
                "stored_update_refused",
                record_id=str(record_id),
                update_id=update_id,
                error=str(exc),
            )
            return False
        return True

    @staticmethod
    def _loaded(room: Room) -> Room:
        """Log a draft that is unprojectable already (made before #215); no migration.

        Such a draft accepts only an update that makes it projectable again; its snapshot keeps
        answering 422 and discarding it stays the remedy.
        """
        reason = refusal_reason(room.ydoc, room.label_language)
        if reason is not None:
            logger.error(
                "draft_unprojectable",
                record_id=str(room.record_id),
                draft_epoch=room.draft_epoch,
                reason=reason,
            )
        return room

    async def get(self, record_id: UUID) -> Room | None:
        """Return the record's room if it is in memory, without loading anything."""
        room = self._rooms.get(record_id)
        return None if room is None or room.closed else room

    async def is_open(self, record_id: UUID) -> bool:
        """Return whether the record's room is in memory."""
        return await self.get(record_id) is not None

    async def snapshot(self, record_id: UUID) -> Snapshot:
        """Project the record's draft, loading the room if needed; never creates a draft."""
        async with self._sessions() as session:  # before the room: nothing is awaited after it
            known = await recognised_in(session)
        room = await self.open(record_id, create=False)
        return room.snapshot(known)

    async def close(
        self,
        record_id: UUID,
        *,
        discard: bool,
        draft_epoch: int | None = None,
        idle_for: timedelta | None = None,
    ) -> None:
        """Drop the room from memory, closing its sockets first.

        ``discard=False`` compacts the draft and closes sockets with 1012 (they reconnect and
        the room rehydrates). ``discard=True`` closes them with 4409, deletes the draft rows and
        ends the draft's epoch (``store.delete_draft``); it is safe to call after a publish has
        already deleted the rows, and for a record that has no draft or does not exist.

        ``draft_epoch`` (with ``discard``) names the draft that is meant: a room or a draft row
        of another epoch is left alone. Publish passes the epoch of the draft it published, so
        that its close, arriving late, cannot discard the draft somebody has opened since.

        ``idle_for`` (with ``discard``; the draft reaper passes its TTL) makes the discard
        conditional on the draft having had no activity for that long
        (``crdt_drafts.last_activity_at``, database clock). The database decides, in the
        statement that locks the draft row (``store.delete_draft``), so an edit or an extend
        that lands while this call is on its way is not lost with the draft: if it committed
        first, the draft, the room and its sockets are left exactly as they are. The room is
        retired only once its rows are gone; a write arriving after that finds its draft
        superseded, as after a publish (invariant 3).
        """
        async with self._record_lock(record_id):
            room = self._rooms.get(record_id)
            if not discard:
                if room is not None:
                    await self._retire(room, CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED, compact=True)
                return
            if idle_for is not None:
                async with self._sessions() as session:
                    async with session.begin():
                        await store.delete_draft(
                            session, record_id, only_epoch=draft_epoch, idle_for=idle_for
                        )
                        kept = room is not None and await store.draft_is_current(
                            session, record_id, room.draft_epoch
                        )
                if room is not None and not kept:
                    await self._retire(room, CLOSE_STALE_EPOCH, REASON_STALE_EPOCH)
                return
            if room is not None and draft_epoch in (None, room.draft_epoch):
                await self._retire(room, CLOSE_STALE_EPOCH, REASON_STALE_EPOCH)
            async with self._sessions() as session:
                async with session.begin():
                    await store.delete_draft(session, record_id, only_epoch=draft_epoch)

    async def apply_update(self, record_id: UUID, update: bytes, user_id: UUID | None) -> None:
        """Check, persist, apply and broadcast a Yjs update on behalf of ``user_id``.

        Opens the room (creating the draft) if needed. Raises ``InvalidUpdateError`` for bytes
        that are not an update, ``UnprojectableUpdateError`` for one that would leave the draft
        unprojectable (nothing happened; the room stays open), ``IncompleteUpdateError`` for one
        that depends on something the room does not have (likewise), ``FrozenDraftError`` for a
        draft that takes no update (invariant 9), ``DraftSupersededError`` if the draft was
        published or discarded underneath the room, and ``RoomFailedError`` if the update could
        not be persisted.
        """
        for attempt in (1, 2):
            room = await self.open(record_id)
            try:
                await room.write(update, user_id)
            except DraftSupersededError:
                self._retire_soon(room, CLOSE_STALE_EPOCH, REASON_STALE_EPOCH)
                raise
            except RoomFailedError:
                self._retire_soon(room, CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED)
                raise
            except RoomClosedError:
                # The room left memory (eviction, a failed write) between open and write.
                if attempt == 2:
                    raise
            else:
                return

    async def list_rooms(self) -> list[RoomInfo]:
        """Describe every room in memory."""
        return [room.info() for room in self._rooms.values() if not room.closed]

    def resume_after_maintenance(self) -> int:
        """Close with ``4100 resync`` every socket whose updates maintenance dropped.

        Called by ``crdt-ws`` when ``api`` broadcasts that maintenance mode is off, so that the
        dropped edits come back at once (the reconnect's step 2) rather than with the socket's
        next update. Returns how many sockets were closed.
        """
        closed = 0
        for room in self._rooms.values():
            for connection in list(room.connections):
                if connection.maintenance_dropped:
                    connection.close(CLOSE_RESYNC, REASON_RESYNC)
                    closed += 1
        return closed

    def socket_count(self) -> int:
        """Sockets served by the rooms in memory."""
        return sum(len(room.connections) for room in self._rooms.values() if not room.closed)

    def backlog(self) -> tuple[int, float]:
        """``(updates, seconds)``: updates in the rooms' queues and unfinished batches, and how
        long the oldest of them has waited (0 if there is none)."""
        queued = [m.queued_at for room in self._rooms.values() for m in room.unsettled()]
        return len(queued), max(time.monotonic() - min(queued), 0.0) if queued else 0.0

    async def eject(self, user_id: UUID) -> int:
        """Disconnect every socket of a user with 4403; return how many were closed."""
        closed = 0
        for room in self._rooms.values():
            for connection in list(room.connections):
                if connection.user_id == user_id:
                    connection.close(CLOSE_EJECTED, REASON_EJECTED)
                    closed += 1
        return closed

    async def transact(self, record_id: UUID, actor: Actor, fn: Callable[[Doc[Any]], None]) -> str:
        """Not implemented before Phase 3 Step 3.6 (see ``revert``)."""
        raise NotImplementedError("RoomManager.transact arrives with Phase 3 Step 3.6")

    async def revert(self, record_id: UUID, transaction_ids: Sequence[str]) -> None:
        """Not implemented before Phase 3 Step 3.6.

        What that step has to respect: ``fn`` must not run in a transaction on the live ``Doc``,
        because the broadcast is triggered by the ``Doc`` changing and would precede the insert
        into ``crdt_updates`` (invariant 2). Run ``fn`` (and each undo) on a private replica
        that is synced from the room, take the resulting update, and pass it to ``Room.write``,
        and so through the lineage (invariant 10; contract 1.8c §7 for batching). An
        ``UndoManager`` on that replica gives ``revert``; its stack lives in memory only, so
        the step also has to decide what a transaction id means after eviction or a restart.
        Presence for an actor without a socket needs a server-side awareness state as well.
        """
        raise NotImplementedError("RoomManager.revert arrives with Phase 3 Step 3.6")

    # -- sockets -----------------------------------------------------------------------------

    async def serve(self, room: Room, connection: Connection) -> None:
        """Serve one authenticated socket in ``room`` until it closes (see ``Room.attend``)."""
        try:
            await room.attend(connection)
        except DraftSupersededError:
            self._retire_soon(room, CLOSE_STALE_EPOCH, REASON_STALE_EPOCH)
        except (RoomFailedError, RoomClosedError):
            self._retire_soon(room, CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED)

    # -- eviction and retirement (invariant 5) -----------------------------------------------

    async def evict_idle(self) -> list[UUID]:
        """Compact and drop every room without sockets that has been idle for ``idle_seconds``."""
        evicted: list[UUID] = []
        for record_id, room in list(self._rooms.items()):
            if not self._is_idle(room):
                continue
            async with self._record_lock(record_id):
                if self._rooms.get(record_id) is room and self._is_idle(room):
                    await self._retire(room, CLOSE_ROOM_CLOSED, REASON_ROOM_CLOSED, compact=True)
                    evicted.append(record_id)
        return evicted

    def _is_idle(self, room: Room) -> bool:
        idle = time.monotonic() - room.last_activity
        return room.closed or (not room.connections and idle >= self.idle_seconds)

    async def _sweep(self) -> None:
        while True:
            await asyncio.sleep(self.sweep_seconds)
            try:
                evicted = await self.evict_idle()
            except Exception as exc:
                logger.error("idle_eviction_failed", error=repr(exc))
            else:
                if evicted:
                    logger.info("rooms_evicted", count=len(evicted))

    def _retire_soon(self, room: Room, code: int, reason: str) -> None:
        """Retire a superseded or failed room from inside one of its own sockets' tasks."""
        if self._rooms.get(room.record_id) is room:
            del self._rooms[room.record_id]
        task = asyncio.create_task(
            self._retire(room, code, reason), name=f"retire-soon-{room.record_id}"
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _retire(self, room: Room, code: int, reason: str, *, compact: bool = False) -> None:
        """Take a room out of service: finish the write in flight, close sockets, stop it.

        With ``compact`` the room is compacted at unload first (``Room._compact``, verified;
        invariant 4); the caller holds the record lock. A failure there loses nothing, because
        the updates stay in ``crdt_updates``. A manager that abandoned its rooms compacts nothing.

        All or nothing (invariant 14): if the caller is cancelled, the retirement is finished,
        while the caller holds its locks, and the cancellation raised after it.
        """
        # Started eagerly, so that it queues for the room's lock now, ahead of the next batch.
        task = asyncio.Task(
            self._retire_now(room, code, reason, compact=compact),
            loop=asyncio.get_running_loop(),
            name=f"retire-{room.record_id}",
            eager_start=True,
        )
        self._retiring.add(task)
        task.add_done_callback(self._retiring.discard)
        await _to_the_end(task)

    async def _retire_now(self, room: Room, code: int, reason: str, *, compact: bool) -> None:
        """The steps of ``_retire``. Only ``_drop_all`` cancels it, and ends the room itself."""
        async with room.lock:  # waits for a write between its commit and its apply
            if compact and not room.closed and not self._abandoned:
                try:
                    await room._compact()
                except DraftSupersededError:
                    code, reason = CLOSE_STALE_EPOCH, REASON_STALE_EPOCH
                except Exception as exc:
                    logger.error(
                        "compaction_failed", record_id=str(room.record_id), error=repr(exc)
                    )
            room.closed = True
        if self._rooms.get(room.record_id) is room:
            del self._rooms[room.record_id]
        for connection in list(room.connections):
            connection.close(code, reason)
        if not await room.wait_empty(DRAIN_SECONDS):
            logger.warning("room_sockets_not_drained", record_id=str(room.record_id))
        await room.writer_ended()
        await room.shutdown()
        self._running.discard(room)
