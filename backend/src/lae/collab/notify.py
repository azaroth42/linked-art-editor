"""Notifications: the typed events and ``emit``, which writes them in the writer's transaction.

Contract ``docs/contracts/2.9-collab-hooks.md`` §2.2, §3.1 and §3.4; ADR-0050.

**Where the rows are written.** ``emit(session, notices)`` inserts the notifications in the
caller's transaction: a write and its notifications commit together or not at all, and a write
that PostgreSQL rolls back (a refusal under the locks, ``40P01``, an exception, a killed
backend) leaves none. A retried attempt emits afresh, so a write that commits after ``k``
attempts has exactly one set. Each writer calls ``emit`` once per transaction, after its last
write and before its commit (the call sites are listed in ADR-0050):

- ``lae.publish.service.publish``: one ``RecordPublished`` per bundle member;
- ``lae.curation.delete``: ``RecordDeleted`` (tombstone version, or ``None`` for a record that
  was never published);
- ``lae.curation.merge``: ``RecordMerged`` / ``RecordUnmerged``;
- ``lae.batch.service._finish``: one ``BatchFinished`` per batch, never per record;
- ``lae.collab.threads``: ``Mentioned``, with the comment;
- ``crdt-ws`` (``lae.crdt.server``, after the update's commit): ``DraftStarted``;
- the ``expiring_soon`` job (``lae.scheduler.reaper``): ``DraftExpiring``.

**Cheap and constant.** ``emit`` issues ``SAVEPOINT``, **one** ``INSERT … SELECT`` that
computes every recipient of every notice, and ``RELEASE SAVEPOINT``, whatever the number of
notices, targets or recipients. It locks no ``records``, ``crdt_drafts``, ``edit_batches`` or
``merge_batches`` row: it only reads ``watchlists``, ``records`` (Set URIs to ids), ``users``,
``user_roles`` and ``roles``, and inserts ``notifications`` (whose foreign key takes ``FOR KEY
SHARE`` on ``users`` rows only). So it cannot join a lock cycle with ADR-0044's writers.

**Never fails the write.** The insert runs in ``session.begin_nested()``. Any
``SQLAlchemyError`` in it rolls back the savepoint only, is logged as ``notification_failed``
(error level, with the event types) and makes ``emit`` return 0; the writer commits as if
nobody were to be told. The writer's own pending changes are flushed *before* the savepoint,
so their errors stay the writer's. Cancellation is not caught.

**Recipients** (§3.4): the watchers of ``Notice.watched``, the watchers (kind ``set``) of the
Sets whose URIs are in ``Notice.member_of``, and ``Notice.users``; then only active human users
(agents get nothing in Phase 2), never the event's actor, each at most once per notice. The two
draft events also need ``edit_draft`` now (draft activity is not public). ``draft_started`` and
``draft_expiring`` rows are unique per user, record and draft epoch
(``ux_notifications_draft_once``; ``ON CONFLICT DO NOTHING``), so a repeated run adds nothing.

**Payloads** are exactly the event's fields (``model_dump(mode="json")``): UUIDs, integers,
booleans, enum values and timestamps. Never labels, comment text or names; the client renders
a notification from locale keys and resolves names and labels itself.

This module must stay light: ``crdt-ws`` imports it. Models and SQL only; never the validation
pipeline.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar, Final, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import CursorResult, bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from lae.db.models import EditBatchKind, WatchTargetKind
from lae.logging import get_logger

EDIT_DRAFT: Final = "edit_draft"
"""The permission a recipient of a draft event must hold now (conventions §9)."""

logger = get_logger(__name__)

WatchTarget = tuple[WatchTargetKind, str]
"""``(target_kind, target_id)`` of ``watchlists``."""


class Event(BaseModel):
    """What happened. One subclass per ``event_type``; its fields are the payload, exactly."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_type: ClassVar[str]
    draft_activity: ClassVar[bool] = False
    """True for the events about a draft: recipients must hold ``edit_draft`` now."""

    actor_id: UUID | None
    """Who acted; never notified. ``None``: the system (a scheduler job)."""

    def notification_type(self) -> str:
        """The ``notifications.event_type`` of this event."""
        return self.event_type


class RecordPublished(Event):
    """A version of a record was published (each bundle member gets one)."""

    event_type: ClassVar[str] = "record_published"

    record_id: UUID
    version: int


class RecordDeleted(Event):
    """A record was deleted: a tombstone at ``version``, or ``None`` if never published."""

    event_type: ClassVar[str] = "record_deleted"

    record_id: UUID
    version: int | None


class RecordMerged(Event):
    """``record_id`` was merged into ``target_id``."""

    event_type: ClassVar[str] = "record_merged"

    record_id: UUID
    target_id: UUID
    merge_batch_id: UUID


class RecordUnmerged(Event):
    """The merge of ``record_id`` into ``target_id`` was undone."""

    event_type: ClassVar[str] = "record_unmerged"

    record_id: UUID
    target_id: UUID
    merge_batch_id: UUID


class BatchFinished(Event):
    """A batch edit was committed (``batch_committed``) or reverted (``batch_reverted``)."""

    event_type: ClassVar[str] = "batch_committed"
    reverted_type: ClassVar[str] = "batch_reverted"

    batch_id: UUID
    batch_kind: EditBatchKind
    reverted: bool
    written: int
    """Records the commit (or revert) wrote a version of."""

    def notification_type(self) -> str:
        """``batch_reverted`` for a revert, else ``batch_committed``."""
        return self.reverted_type if self.reverted else self.event_type


class Mentioned(Event):
    """A comment mentions the recipient."""

    event_type: ClassVar[str] = "mention"

    record_id: UUID
    thread_id: UUID
    comment_id: UUID


class DraftStarted(Event):
    """The first accepted update of a draft epoch was persisted (``crdt-ws``)."""

    event_type: ClassVar[str] = "draft_started"
    draft_activity: ClassVar[bool] = True

    record_id: UUID
    draft_epoch: int


class DraftExpiring(Event):
    """The draft reaper may discard this draft from ``expires_at`` on."""

    event_type: ClassVar[str] = "draft_expiring"
    draft_activity: ClassVar[bool] = True

    record_id: UUID
    draft_epoch: int
    expires_at: datetime


EVENT_CLASSES: Final[tuple[type[Event], ...]] = (
    RecordPublished,
    RecordDeleted,
    RecordMerged,
    RecordUnmerged,
    BatchFinished,
    Mentioned,
    DraftStarted,
    DraftExpiring,
)
"""Every event class."""

EVENT_TYPES: Final[tuple[str, ...]] = (
    "record_published",
    "record_deleted",
    "record_merged",
    "record_unmerged",
    "batch_committed",
    "batch_reverted",
    "mention",
    "draft_started",
    "draft_expiring",
)
"""Every ``notifications.event_type``."""


@dataclass(frozen=True, slots=True)
class Notice:
    """One event and who should hear of it (the recipient rules of contract §3.4 item 18)."""

    event: Event
    watched: Collection[WatchTarget] = ()
    """Their watchers receive it."""
    member_of: Collection[str] = ()
    """Set URIs: the watchers (kind ``set``) of those Sets receive it."""
    users: Collection[UUID] = ()
    """Receive it directly (contributors, mentioned users)."""


def record_targets(record_id: UUID) -> tuple[WatchTarget, WatchTarget]:
    """The watch targets of a record itself: as a record and, if it is a Set, as a Set.

    A ``set`` watch covers the Set record itself and the records that name it in ``member_of``
    (``docs/questions.md`` Step 2.9 item 8); a ``set`` watch exists only on a Set.
    """
    return (WatchTargetKind.RECORD, str(record_id)), (WatchTargetKind.SET, str(record_id))


def member_of_uris(data: Mapping[str, Any] | None) -> list[str]:
    """The ``id`` of every Set the record's top-level ``member_of`` names."""
    if not data:
        return []
    found = data.get("member_of")
    items = found if isinstance(found, list) else [found]
    return sorted(
        {
            item["id"]
            for item in items
            if isinstance(item, Mapping) and isinstance(item.get("id"), str)
        }
    )


INSERT_SQL: Final = """
WITH notice AS (
    SELECT src.*
    FROM jsonb_to_recordset(:notices) AS src(
        position integer,
        event_type text,
        actor_id uuid,
        payload jsonb,
        draft_activity boolean,
        watched jsonb,
        member_of jsonb,
        users jsonb
    )
),
recipient AS (
    SELECT notice.position, watcher.user_id
    FROM notice
    CROSS JOIN LATERAL jsonb_to_recordset(notice.watched) AS target(kind watch_target_kind, id text)
    JOIN watchlists AS watcher
        ON watcher.target_kind = target.kind AND watcher.target_id = target.id
    UNION ALL
    SELECT notice.position, watcher.user_id
    FROM notice
    CROSS JOIN LATERAL jsonb_array_elements_text(notice.member_of) AS member(uri)
    JOIN records AS collection ON collection.uri = member.uri
    JOIN watchlists AS watcher
        ON watcher.target_kind = 'set' AND watcher.target_id = collection.id::text
    UNION ALL
    SELECT notice.position, direct.id::uuid
    FROM notice
    CROSS JOIN LATERAL jsonb_array_elements_text(notice.users) AS direct(id)
)
INSERT INTO notifications (user_id, event_type, payload)
SELECT DISTINCT ON (recipient.position, recipient.user_id)
    recipient.user_id, notice.event_type, notice.payload
FROM recipient
JOIN notice ON notice.position = recipient.position
JOIN users ON users.id = recipient.user_id
WHERE users.is_active
    AND users.kind = 'human'
    AND recipient.user_id IS DISTINCT FROM notice.actor_id
    AND (
        NOT notice.draft_activity
        OR EXISTS (
            SELECT 1
            FROM user_roles JOIN roles ON roles.id = user_roles.role_id
            WHERE user_roles.user_id = recipient.user_id
                AND :edit_draft = ANY(roles.permissions)
        )
    )
ORDER BY recipient.position, recipient.user_id
ON CONFLICT (user_id, event_type, (payload ->> 'record_id'), (payload ->> 'draft_epoch'))
    WHERE event_type IN ('draft_started', 'draft_expiring')
DO NOTHING
"""
"""The one statement of ``emit``: every recipient of every notice, inserted at once."""

_INSERT: Final = text(INSERT_SQL).bindparams(bindparam("notices", type_=JSONB))


def _row(position: int, notice: Notice) -> dict[str, Any]:
    event = notice.event
    return {
        "position": position,
        "event_type": event.notification_type(),
        "actor_id": None if event.actor_id is None else str(event.actor_id),
        "payload": event.model_dump(mode="json"),
        "draft_activity": event.draft_activity,
        "watched": [{"kind": kind.value, "id": target_id} for kind, target_id in notice.watched],
        "member_of": list(notice.member_of),
        "users": [str(user) for user in notice.users],
    }


async def emit(session: AsyncSession, notices: Sequence[Notice]) -> int:
    """Insert the notifications of ``notices`` in the caller's transaction; return how many.

    Never raises a database error: a failure rolls back its savepoint, is logged as
    ``notification_failed`` and returns 0 (module docstring).
    """
    if not notices:
        return 0
    rows = [_row(position, notice) for position, notice in enumerate(notices)]
    # The writer's own pending changes: their errors are the writer's, outside the savepoint.
    await session.flush()
    try:
        async with session.begin_nested():
            result = await session.execute(_INSERT, {"notices": rows, "edit_draft": EDIT_DRAFT})
    except SQLAlchemyError as error:
        logger.error(
            "notification_failed",
            event_types=sorted({row["event_type"] for row in rows}),
            error=repr(error),
        )
        return 0
    return int(cast(CursorResult[Any], result).rowcount)
