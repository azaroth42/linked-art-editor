"""The sync queue as the operator sees it: counts, dead letters, Retry and Skip (Step 2.17).

**Counts** (``outbox_stats``): pending and failed events and the age of the oldest pending one,
read through ``ix_outbox_events_unsynced`` (``status <> 'done'``), the same numbers the sync
worker's own ``/metrics`` reports (contract 1.11 §2.3); and the **open** dead letters: failed,
still their record's latest event (nothing later heals it) and not acknowledged (Skip). Only
open dead letters make the ``sync`` component degraded, so a healed or acknowledged one does not
keep readiness degraded for ever.

**Dead letters** (``failed_events``): the ``failed`` rows with the cause from ``last_error``,
whether catch-up made them (``"catch_up": true`` in ``last_error``), whether an administrator
acknowledged them (Skip) and whether they are still the record's latest event.

**Retry** (``retry``, contract 1.11 §7.5): never sets the old row ``pending`` (an old event sent
on its own can undo a later one, contract 1.11 item 17). It enqueues one new event that makes
QLever hold the record's current version, under the record's row lock as every writer of an
event does (item 10):

- the dead letter must be the record's latest event (otherwise the later event heals the
  record, or is itself the dead letter to retry): 409 ``LAE-OPS-007``;
- an ``active`` record gets a ``publish`` event ``from_version = to_version = version`` with
  ``drift_check`` set, which the worker translates as ``REPLACE`` and, because the record's
  previous event is the ``failed`` one, over the wider range of the heal (item 5): every
  subject any version since the dead letter owned is retracted, then the current triples are
  inserted;
- a ``deleted`` or ``merged`` record gets a ``delete`` event ``from_version = to_version =
  version``, translated as ``RETRACT`` over the same range (the tombstone's revision keeps the
  last JSON-LD, so its owned subjects are covered);
- ``payload`` holds ``drift_check``, ``context_version`` of that revision and ``retry_of`` (the
  dead letter's id); one ``admin_audit_log`` row ``outbox.retry`` in the same transaction.

The dead letter itself stays ``failed`` (it is history); once the new event is ``done`` it is no
longer the record's latest event and the dashboard shows it as healed.

**Skip** (``skip``) is an acknowledgement: one ``admin_audit_log`` row ``outbox.skip`` and no
status change. The record stays behind in QLever until its next event or a rebuild.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from uuid import UUID

import orjson
from pydantic import BaseModel
from sqlalchemy import Text, cast, exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.admin.audit import write_admin_audit
from lae.db.models import (
    AdminAuditEntry,
    OutboxEvent,
    OutboxEventKind,
    OutboxEventStatus,
    Record,
    RecordRevision,
    RecordStatus,
)
from lae.ops import errors

RETRY_ACTION: Final = "outbox.retry"
SKIP_ACTION: Final = "outbox.skip"
FAILED_LIST_LIMIT: Final = 200
"""Most dead letters the dashboard lists (newest first)."""

_STATS: Final = text(
    """
    SELECT count(*) FILTER (WHERE status = 'pending') AS pending,
           count(*) FILTER (WHERE status = 'failed') AS failed,
           count(*) FILTER (
               WHERE status = 'failed'
                 AND NOT EXISTS (SELECT 1 FROM outbox_events later
                                 WHERE later.record_id = o.record_id AND later.id > o.id)
                 AND NOT EXISTS (SELECT 1 FROM admin_audit_log a
                                 WHERE a.action = 'outbox.skip' AND a.target = o.id::text)
           ) AS open_failed,
           coalesce(extract(epoch FROM now() - min(created_at) FILTER (WHERE status = 'pending')),
                    0) AS lag
    FROM outbox_events o WHERE status <> 'done'
    """
)


class OpsActionError(Exception):
    """An operator action was refused: HTTP ``status``, ``code`` and ``params``."""

    def __init__(self, status: int, code: str, params: dict[str, Any]) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.params = params


@dataclass(frozen=True)
class OutboxStats:
    """The sync queue in three numbers."""

    pending: int
    failed: int
    lag_seconds: float
    """Age of the oldest pending event (0 if none)."""
    open_failed: int = 0
    """Dead letters still their record's latest event and not acknowledged (Skip)."""


async def outbox_stats(session: AsyncSession) -> OutboxStats:
    """Count pending and failed events and measure the lag."""
    row = (await session.execute(_STATS)).one()
    return OutboxStats(
        int(row.pending), int(row.failed), max(0.0, float(row.lag)), int(row.open_failed)
    )


class FailedEvent(BaseModel):
    """One dead letter as the Health dashboard lists it."""

    id: int
    kind: str
    record_id: UUID
    from_version: int | None
    to_version: int | None
    attempts: int
    created_at: datetime
    processed_at: datetime | None
    last_error: str | None
    catch_up: bool
    """Made by catch-up after a rebuild or restore (contract 1.11 §7)."""
    skipped: bool
    """An administrator acknowledged it (Skip)."""
    latest: bool
    """It is still the record's latest event: Retry is possible."""


def _catch_up(last_error: str | None) -> bool:
    if not last_error:
        return False
    _, _, params = last_error.partition(" ")
    try:
        parsed = orjson.loads(params)
    except orjson.JSONDecodeError:
        return False
    return isinstance(parsed, dict) and parsed.get("catch_up") is True


async def failed_events(session: AsyncSession, limit: int = FAILED_LIST_LIMIT) -> list[FailedEvent]:
    """The newest dead letters, with their acknowledgement and whether they are still latest."""
    newer = OutboxEvent.__table__.alias("newer")
    skipped = (
        exists()
        .where(AdminAuditEntry.action == SKIP_ACTION)
        .where(AdminAuditEntry.target == cast(OutboxEvent.id, Text))
    )
    has_newer = (
        exists()
        .where(newer.c.record_id == OutboxEvent.record_id)
        .where(newer.c.id > OutboxEvent.id)
    )
    rows = (
        await session.execute(
            select(OutboxEvent, skipped.label("skipped"), has_newer.label("has_newer"))
            .where(OutboxEvent.status == OutboxEventStatus.FAILED)
            .order_by(OutboxEvent.id.desc())
            .limit(limit)
        )
    ).all()
    return [
        FailedEvent(
            id=event.id,
            kind=event.kind.value,
            record_id=event.record_id,
            from_version=event.from_version,
            to_version=event.to_version,
            attempts=event.attempts,
            created_at=event.created_at,
            processed_at=event.processed_at,
            last_error=event.last_error,
            catch_up=_catch_up(event.last_error),
            skipped=bool(is_skipped),
            latest=not bool(newer_exists),
        )
        for event, is_skipped, newer_exists in rows
    ]


async def _failed(session: AsyncSession, event_id: int) -> OutboxEvent:
    event = await session.get(OutboxEvent, event_id)
    if event is None:
        raise OpsActionError(404, errors.OUTBOX_EVENT_NOT_FOUND, {"id": event_id})
    if event.status is not OutboxEventStatus.FAILED:
        raise OpsActionError(
            409, errors.OUTBOX_EVENT_NOT_FAILED, {"id": event_id, "status": event.status.value}
        )
    return event


class RetryResult(BaseModel):
    """Answer of ``POST /api/admin/outbox/{id}/retry``."""

    retried: int
    """The dead letter's id."""
    event_id: int
    """The new event that brings QLever to the record's current version."""
    kind: str
    version: int


async def retry(
    sessions: async_sessionmaker[AsyncSession], event_id: int, actor: UUID
) -> RetryResult:
    """Enqueue the event that heals the dead letter's record (module docstring)."""
    async with sessions() as session, session.begin():
        dead = await _failed(session, event_id)
        # The record's row lock first, as every writer of an event (contract 1.11 item 10);
        # the "latest event" check below is made under it, so no event can be added meanwhile.
        record = await session.scalar(
            select(Record).where(Record.id == dead.record_id).with_for_update()
        )
        if record is None or record.version < 1:
            raise OpsActionError(409, errors.OUTBOX_RECORD_GONE, {"id": event_id})
        later = await session.scalar(
            select(func.max(OutboxEvent.id)).where(
                OutboxEvent.record_id == dead.record_id, OutboxEvent.id > dead.id
            )
        )
        if later is not None:
            raise OpsActionError(
                409, errors.OUTBOX_EVENT_SUPERSEDED, {"id": event_id, "later": int(later)}
            )
        context_version = await session.scalar(
            select(RecordRevision.context_version).where(
                RecordRevision.record_id == record.id, RecordRevision.version == record.version
            )
        )
        if context_version is None:
            raise OpsActionError(409, errors.OUTBOX_RECORD_GONE, {"id": event_id})
        kind = (
            OutboxEventKind.PUBLISH
            if record.status is RecordStatus.ACTIVE
            else OutboxEventKind.DELETE
        )
        event = OutboxEvent(
            kind=kind,
            record_id=record.id,
            from_version=record.version,
            to_version=record.version,
            payload={
                "context_version": int(context_version),
                "drift_check": True,
                "retry_of": dead.id,
            },
        )
        session.add(event)
        await session.flush()
        await write_admin_audit(
            session,
            actor_id=actor,
            action=RETRY_ACTION,
            target=str(dead.id),
            before={"record_id": record.id, "status": "failed"},
            after={"event_id": event.id, "kind": kind.value, "version": record.version},
        )
        return RetryResult(
            retried=dead.id, event_id=event.id, kind=kind.value, version=record.version
        )


class SkipResult(BaseModel):
    """Answer of ``POST /api/admin/outbox/{id}/skip``."""

    skipped: int


async def skip(
    sessions: async_sessionmaker[AsyncSession], event_id: int, actor: UUID
) -> SkipResult:
    """Acknowledge a dead letter: an audit row, no status change."""
    async with sessions() as session, session.begin():
        dead = await _failed(session, event_id)
        await write_admin_audit(
            session,
            actor_id=actor,
            action=SKIP_ACTION,
            target=str(dead.id),
            before=None,
            after={"record_id": dead.record_id, "last_error": dead.last_error},
        )
    return SkipResult(skipped=event_id)
