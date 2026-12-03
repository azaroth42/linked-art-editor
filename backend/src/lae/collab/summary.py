"""Draft validation summaries for the Review Inbox: a scheduler job (Step 2.9, ADR-0050).

Contract ``docs/contracts/2.9-collab-hooks.md`` §2.4 and §3.3.

**Made stale by every save, refreshed out of band.** A ``draft_validations`` row is valid only
for the ``(draft_epoch, last_update_id)`` it names, and every save of a draft advances
``last_update_id``, so a save makes the summary stale at no cost (nothing is computed in
``crdt-ws`` or under a room lock). ``GET /api/drafts`` shows a summary only when its state is
the draft's current state (``lae.api.drafts``), so the inbox may lag but never labels a draft
with the result of another state of it.

**The job** ``refresh_draft_validations`` (every ``LAE_DRAFT_VALIDATION_INTERVAL_SECONDS``)
runs ``refresh``:

1. **Prune** ``draft_validations`` rows whose ``(record_id, draft_epoch)`` no ``crdt_drafts``
   row has (the draft was published, discarded, reaped).
2. **Select**, without any lock, at most ``LAE_DRAFT_VALIDATION_BATCH`` drafts: first those
   without a summary of their current state whose ``last_activity_at`` is older than the quiet
   period (``LAE_DRAFT_VALIDATION_QUIET_SECONDS``), then those whose current summary is older
   than ``LAE_DRAFT_VALIDATION_MAX_AGE_HOURS`` (facts about other records change); each group
   oldest ``last_activity_at`` first (closest to expiry: the inbox's order).
3. **Check** each, one at a time, with ``lae.publish.service.check_bundle`` (what validate and
   publish use, ADR-0046) and summarise the whole bundle: ``violations`` if any member has a
   violation, else ``warnings`` if any has a warning, else ``ok``; ``blocked`` with ``code``
   when ``check_bundle`` refuses with ``LAE-PUB-001`` (a stub without a draft) or
   ``LAE-PUB-005``. A draft that vanished (``LAE-REC-001``, or ``LAE-PUB-001`` naming the record
   itself) is skipped. ``CrdtWsUnavailableError`` ends the run; any other error is logged and
   counted, and the run goes on.
4. **Store** the row in a short transaction of its own, labelled with the state that was
   checked (the record's entry of ``checked.draft_states()``; for ``blocked``, which has no
   checked bundle, the state the selection read, which can only be older). The upsert replaces
   only a row whose ``(draft_epoch, last_update_id)`` is less than or equal to the new one, so
   an older check never overwrites a newer summary.

**It changes no draft.** It writes only ``draft_validations`` and never ``crdt_drafts`` (no TTL
is extended). The table has no foreign key, so its writes take no lock on ``records`` and the job
stays out of the record lock order (ADR-0044). It holds no lock while it calls ``crdt-ws``. Its
cost there is one snapshot RPC per bundle member of each draft it checks (a projection, up to
~9 ms on the largest records, which also loads an evicted room), issued only for drafts whose
state changed since their last summary, or once a day.

**Staleness bound.** A draft quiet for ``Q`` gets a current summary within ``Q + I`` (30 s +
60 s) plus one run's duration while at most ``BATCH`` drafts wait; beyond that, the drafts
nearest expiry first. A draft edited continuously stays unchecked until it pauses. The summary
gates nothing: Inspect & Publish validates afresh, and publish checks under its locks.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final
from uuid import UUID

from sqlalchemy import Interval, and_, case, delete, exists, func, literal, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.api.errors import ApiError
from lae.api.records import RECORD_NOT_FOUND
from lae.crdt.client import CrdtWsUnavailableError
from lae.db.models import CrdtDraft, DraftValidation, DraftValidationStatus
from lae.logging import get_logger
from lae.publish import errors as publish_errors
from lae.publish.service import CheckedBundle, SnapshotReader, check_bundle
from lae.scheduler.jobs import JobContext
from lae.settings import Settings

JOB_NAME: Final = "refresh_draft_validations"
"""The job's name; its ``sync_state`` record is ``job:refresh_draft_validations``."""

BLOCKING_CODES: Final = frozenset({publish_errors.NO_DRAFT, publish_errors.NOT_PUBLISHABLE})
"""Refusals of ``check_bundle`` summarised as ``blocked`` (with the code)."""

logger = get_logger(__name__)


def _never() -> bool:
    return False


@dataclass(frozen=True, slots=True)
class _Due:
    """A draft the selection found in need of a check, with the state it read."""

    record_id: UUID
    draft_epoch: int
    last_update_id: int


@dataclass(slots=True)
class RefreshResult:
    """What one run did."""

    checked: int = 0
    """Summaries written (``blocked`` included)."""
    failed: int = 0
    skipped: int = 0
    """Drafts gone by the time they were reached."""
    pruned: int = 0
    interrupted: bool = False
    """``crdt-ws`` was unreachable or the process began stopping; the rest waits."""

    def summary(self) -> dict[str, Any]:
        """The job's result (``sync_state``)."""
        return {"checked": self.checked, "failed": self.failed, "pruned": self.pruned}


@dataclass(frozen=True, slots=True)
class _Summary:
    status: DraftValidationStatus
    violations: int = 0
    warnings: int = 0
    code: str | None = None


def summarise(checked: CheckedBundle) -> _Summary:
    """The summary of a checked bundle; counts are over every member."""
    items = [item for member in checked.documents for item in checked.diagnostics(member).items]
    violations = sum(1 for item in items if item.severity == "violation")
    warnings = sum(1 for item in items if item.severity == "warning")
    if violations:
        status = DraftValidationStatus.VIOLATIONS
    elif warnings:
        status = DraftValidationStatus.WARNINGS
    else:
        status = DraftValidationStatus.OK
    return _Summary(status, violations, warnings)


async def prune(sessions: async_sessionmaker[AsyncSession]) -> int:
    """Delete summaries of draft epochs that no longer exist; return how many."""
    statement = delete(DraftValidation).where(
        ~exists().where(
            CrdtDraft.record_id == DraftValidation.record_id,
            CrdtDraft.draft_epoch == DraftValidation.draft_epoch,
        )
    )
    async with sessions() as session, session.begin():
        result = await session.execute(statement)
    return int(getattr(result, "rowcount", 0) or 0)


async def _due(
    sessions: async_sessionmaker[AsyncSession], *, limit: int, quiet: timedelta, max_age: timedelta
) -> list[_Due]:
    """The drafts to check (module docstring, step 2); a plain read, no lock."""
    current = and_(
        DraftValidation.draft_epoch == CrdtDraft.draft_epoch,
        DraftValidation.last_update_id == CrdtDraft.last_update_id,
    )
    stale = and_(
        or_(DraftValidation.record_id.is_(None), ~current),
        CrdtDraft.last_activity_at < func.now() - literal(quiet, Interval),
    )
    old = and_(current, DraftValidation.checked_at < func.now() - literal(max_age, Interval))
    statement = (
        select(CrdtDraft.record_id, CrdtDraft.draft_epoch, CrdtDraft.last_update_id)
        .outerjoin(DraftValidation, DraftValidation.record_id == CrdtDraft.record_id)
        .where(or_(stale, old))
        .order_by(case((stale, 0), else_=1), CrdtDraft.last_activity_at, CrdtDraft.record_id)
        .limit(limit)
    )
    async with sessions() as session:
        rows = await session.execute(statement)
        return [_Due(record_id, epoch, update_id) for record_id, epoch, update_id in rows]


async def _stored(session: AsyncSession) -> None:
    """Hook between the upsert and its commit. Does nothing; tests park here."""


async def store_summary(
    sessions: async_sessionmaker[AsyncSession],
    record_id: UUID,
    draft_epoch: int,
    last_update_id: int,
    summary: _Summary,
) -> None:
    """Upsert the summary of ``(draft_epoch, last_update_id)``, never over a newer one."""
    statement = insert(DraftValidation).values(
        record_id=record_id,
        draft_epoch=draft_epoch,
        last_update_id=last_update_id,
        status=summary.status,
        violations=summary.violations,
        warnings=summary.warnings,
        code=summary.code,
        checked_at=func.now(),
    )
    statement = statement.on_conflict_do_update(
        index_elements=[DraftValidation.record_id],
        set_={
            "draft_epoch": statement.excluded.draft_epoch,
            "last_update_id": statement.excluded.last_update_id,
            "status": statement.excluded.status,
            "violations": statement.excluded.violations,
            "warnings": statement.excluded.warnings,
            "code": statement.excluded.code,
            "checked_at": statement.excluded.checked_at,
        },
        # An older check never replaces a newer summary (contract 2.9 §3.3 item 13).
        where=tuple_(DraftValidation.draft_epoch, DraftValidation.last_update_id)
        <= tuple_(statement.excluded.draft_epoch, statement.excluded.last_update_id),
    )
    async with sessions() as session, session.begin():
        await session.execute(statement)
        await _stored(session)


def _vanished(error: ApiError, record_id: UUID) -> bool:
    """``check_bundle`` refused because the record or its own draft is gone."""
    return error.code == RECORD_NOT_FOUND or (
        error.code == publish_errors.NO_DRAFT and error.params.get("id") == str(record_id)
    )


async def refresh_one(
    sessions: async_sessionmaker[AsyncSession],
    crdt: SnapshotReader,
    settings: Settings,
    due: _Due,
) -> bool:
    """Check one draft and store its summary; ``False`` if it is gone (nothing stored).

    Raises ``CrdtWsUnavailableError`` and any error other than a refusal of ``check_bundle``.
    """
    try:
        async with sessions() as session:
            checked = await check_bundle(
                due.record_id,
                session=session,
                snapshots=crdt,
                context_version=settings.context_version,
            )
    except CrdtWsUnavailableError:
        raise
    except ApiError as error:
        if _vanished(error, due.record_id):
            return False
        if error.code not in BLOCKING_CODES:
            raise
        # No checked bundle: the state the selection read, never newer than the one refused.
        await store_summary(
            sessions,
            due.record_id,
            due.draft_epoch,
            due.last_update_id,
            _Summary(DraftValidationStatus.BLOCKED, code=error.code),
        )
        return True
    state = next(item for item in checked.draft_states() if item.record_id == due.record_id)
    await store_summary(
        sessions, due.record_id, state.draft_epoch, state.last_update_id, summarise(checked)
    )
    return True


async def refresh(
    sessions: async_sessionmaker[AsyncSession],
    crdt: SnapshotReader,
    settings: Settings,
    *,
    limit: int,
    quiet: timedelta,
    should_stop: Callable[[], bool] = _never,
) -> RefreshResult:
    """One run: prune, select, check and store (module docstring)."""
    result = RefreshResult(pruned=await prune(sessions))
    max_age = timedelta(hours=settings.draft_validation_max_age_hours)
    for due in await _due(sessions, limit=limit, quiet=quiet, max_age=max_age):
        if should_stop():
            result.interrupted = True
            break
        try:
            stored = await refresh_one(sessions, crdt, settings, due)
        except CrdtWsUnavailableError as error:
            logger.warning("draft_validation_interrupted", error=repr(error))
            result.interrupted = True
            break
        except Exception as error:
            logger.error("draft_validation_failed", record_id=str(due.record_id), error=repr(error))
            result.failed += 1
            continue
        if stored:
            result.checked += 1
        else:
            result.skipped += 1
    return result


async def run(ctx: JobContext) -> Mapping[str, Any]:
    """The ``refresh_draft_validations`` job: one run with the settings."""
    settings = ctx.settings
    result = await refresh(
        ctx.sessions,
        ctx.crdt(),
        settings,
        limit=settings.draft_validation_batch,
        quiet=timedelta(seconds=settings.draft_validation_quiet_seconds),
        should_stop=ctx.should_stop,
    )
    return result.summary()
