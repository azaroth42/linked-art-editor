"""Deleting a record (Phase 2 Step 2.5; spec §3.4; contract 2.5 §2.1, §3.4, §3.5; ADR-0044).

``delete_record`` turns a published record into a tombstone, or removes a never-published one.
Called by ``DELETE /api/records/{id}`` and, later, by agents and chat tools without HTTP, so it
checks the ``delete`` permission itself and owns its transactions.

**A published record (``version = N >= 1``)**: one write transaction (READ COMMITTED):

1. Lock the row ``FOR UPDATE`` (``lae.db.locks.lock_records``, lock order L1). ``deleted`` →
   410 ``LAE-REC-002``; ``merged`` → 409 ``LAE-REC-009`` (never a 301).
2. The caller's draft epoch, if given, must be the record's (409 ``LAE-CRDT-007``).
3. ``lae.curation.referrers.find_referrers``: referenced → 409 ``LAE-REC-007``; cannot be
   checked → 503 ``LAE-REC-008``. Nothing is written before this.
4. Back-fill revision ``N`` of a bulk-loaded record (as publish does).
5. ``records``: ``status = deleted``, ``version = N + 1``, ``draft_epoch + 1``; the data stays.
6. The delete revision ``N + 1`` (``kind = delete``, summary ``deleted``): the JSON-LD bytes of
   ``N`` and **empty** N-Triples (the index holds nothing of the record at ``N + 1``).
7. The outbox event ``delete`` from ``N`` to ``N + 1`` (the sync worker retracts every owned
   subject, ADR-0034).
8. The record's ``entity_labels`` row is deleted (no autocomplete, no transclusion).
9. Its draft is deleted through ``lae.crdt.store.delete_draft`` (ADR-0027).
10. The audit entry ``record.delete``.
11. The ``record_deleted`` notifications (``lae.collab.notify.emit``, in a savepoint whose
    failure is only logged; contract 2.9 §3.1, ADR-0050).

Any exception rolls all of it back; a deadlock (``40P01``) repeats the whole transaction,
``WRITE_ATTEMPTS`` times in all. After the commit the room is closed (best effort).

**Rule R (ADR-0044).** A publish that refers to the record holds its row ``FOR SHARE`` while it
commits (``lae.publish.service._write_bundle``). Holding the row ``FOR UPDATE`` while it decides,
the delete either waits for such a publish, and then sees its new reference, or commits first,
and the publish then refuses with ``LAE-RULE-004``.

**A never-published record (``version = 0``)** has no URI anyone could have seen, no triples and
no revision; it is removed through the discard path (``_discard_draft``), with the ``delete``
permission instead of ``publish``.

There is no undelete in this step.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Final
from uuid import UUID

from fastapi import status
from pydantic import BaseModel
from sqlalchemy import delete, exists, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.admin.audit import write_admin_audit
from lae.api.errors import ApiError
from lae.api.records import (
    RECORD_DELETED,
    RECORD_MERGED_NOT_DELETABLE,
    RECORD_REFERENCED,
    REFERRERS_UNAVAILABLE,
    not_found,
)
from lae.auth import CurrentUser
from lae.auth.errors import permission_denied
from lae.collab.notify import Notice, RecordDeleted, emit, member_of_uris, record_targets
from lae.crdt import store
from lae.crdt.client import CrdtWsClient
from lae.curation.referrers import ReferrersUnavailable, find_referrers
from lae.db.locks import lock_records
from lae.db.models import (
    EntityLabel,
    OutboxEvent,
    OutboxEventKind,
    Record,
    RecordRevision,
    RecordStatus,
    RevisionKind,
)
from lae.logging import bind_log_context, get_logger
from lae.publish.service import (
    _discard_draft,
    _insert_loaded_revision,
    _is_deadlock,
    draft_superseded,
)
from lae.rdf import canonical_ntriples, compress
from lae.settings import Settings
from lae.sync.qlever_client import QLeverClient

DELETE_PERMISSION: Final = "delete"

DELETED_SUMMARY: Final = "deleted"
"""``record_revisions.summary`` of a delete revision (its ``kind`` is what identifies it)."""

WRITE_ATTEMPTS: Final = 3
"""Transactions in all when PostgreSQL aborts the delete as a deadlock (``40P01`` only)."""

AUDIT_ACTION: Final = "record.delete"

logger = get_logger(__name__)


class DeleteResult(BaseModel):
    """What ``delete_record`` did."""

    id: UUID
    tombstone: bool
    """True: the row stays with status ``deleted``; False: a never-published row was removed."""
    version: int | None
    """``records.version`` after the delete (the delete revision); ``None`` when removed."""


def _referenced(total: int, records: tuple[str, ...], vocabularies: tuple[str, ...]) -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        RECORD_REFERENCED,
        {"total": total, "records": list(records), "vocabularies": list(vocabularies)},
    )


def referrers_unavailable(reason: str) -> ApiError:
    """503 ``LAE-REC-008`` with ``reason`` (also the backlinks route's answer)."""
    return ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, REFERRERS_UNAVAILABLE, {"reason": reason})


async def _first_read(
    sessions: async_sessionmaker[AsyncSession], record_id: UUID
) -> tuple[str, int, int, list[str]] | None:
    """``(uri, version, draft_epoch, member_of)`` as committed now (no lock); ``None``: no row.

    ``member_of`` are the Set URIs of ``records.data`` (``lae.collab.notify.member_of_uris``),
    the Sets whose watchers a delete of a never-published record tells.
    """
    async with sessions() as session:
        row = (
            await session.execute(
                select(
                    Record.uri,
                    Record.version,
                    Record.draft_epoch,
                    Record.data["member_of"].label("member_of"),
                ).where(Record.id == record_id)
            )
        ).one_or_none()
    if row is None:
        return None
    return row[0], row[1], row[2], member_of_uris({"member_of": row[3]})


async def _refuse_status(session: AsyncSession, record: Record) -> None:
    """410 for a deleted record, 409 ``LAE-REC-009`` for a merged one (as ``check_status``)."""
    if record.status is RecordStatus.DELETED or (
        record.status is RecordStatus.MERGED and record.merged_into is None
    ):
        raise ApiError(status.HTTP_410_GONE, RECORD_DELETED)
    if record.status is RecordStatus.MERGED:
        target = await session.scalar(select(Record.uri).where(Record.id == record.merged_into))
        raise ApiError(
            status.HTTP_409_CONFLICT, RECORD_MERGED_NOT_DELETABLE, {"merged_into": target}
        )


async def _back_fill(session: AsyncSession, record: Record, context_version: int) -> None:
    """Insert revision ``N`` of a bulk-loaded record that has none (decision A9)."""
    has_revision = await session.scalar(
        select(
            exists().where(
                RecordRevision.record_id == record.id, RecordRevision.version == record.version
            )
        )
    )
    if not has_revision:
        # Its drift_check answer only matters to a publish event; a delete always retracts.
        await _insert_loaded_revision(session, record, record.updated_at, context_version)


def _tombstone(record: Record) -> None:
    """``records``: deleted at the next version, the draft's epoch ended; the data stays."""
    record.status = RecordStatus.DELETED
    record.version += 1
    record.draft_epoch += 1  # updated_at: its onupdate default (now()) fires with the flush


async def _add_delete_revision(
    session: AsyncSession,
    record: Record,
    previous: int,
    user: CurrentUser,
    *,
    summary: str = DELETED_SUMMARY,
) -> int:
    """Insert revision ``previous + 1``; return the context version of revision ``previous``.

    ``summary``: the revision's ``summary`` (a batch import's revert passes its own, contract
    2.15 §3.8 item 46)."""
    jsonld_zstd, context_version = (
        await session.execute(
            select(RecordRevision.jsonld_zstd, RecordRevision.context_version).where(
                RecordRevision.record_id == record.id, RecordRevision.version == previous
            )
        )
    ).one()
    session.add(
        RecordRevision(
            record_id=record.id,
            version=previous + 1,
            kind=RevisionKind.DELETE,
            # What the index holds of the record at this version: nothing.
            ntriples_zstd=compress(canonical_ntriples(())),
            jsonld_zstd=jsonld_zstd,
            context_version=context_version,
            authors=[],
            published_by=user.id,
            summary=summary,
            accepted_warnings=[],
        )
    )
    return int(context_version)


def _add_delete_event(
    record: Record,
    previous: int,
    context_version: int,
    *,
    payload_extra: Mapping[str, Any] = MappingProxyType({}),
) -> OutboxEvent:
    """The outbox event of the delete (written under the row lock: the record's commit order).

    ``payload_extra`` is added to the payload (a batch import's revert: ``edit_batch_id``)."""
    return OutboxEvent(
        kind=OutboxEventKind.DELETE,
        record_id=record.id,
        from_version=previous,
        to_version=previous + 1,
        payload={"context_version": context_version, **payload_extra},
    )


async def _drop_label(session: AsyncSession, uri: str) -> None:
    """Delete the record's ``entity_labels`` row (its aliases and findings are left alone)."""
    await session.execute(delete(EntityLabel).where(EntityLabel.uri == uri))


async def _delete_published(
    session: AsyncSession,
    record_id: UUID,
    user: CurrentUser,
    *,
    qlever: QLeverClient | None,
    settings: Settings,
    draft_epoch: int | None,
) -> tuple[int, int]:
    """The delete transaction (module docstring); return ``(new version, ended draft epoch)``."""
    records, _ = await lock_records(session, update={record_id})
    record = records.get(record_id)
    if record is None:
        raise not_found()
    await _refuse_status(session, record)
    previous, epoch = record.version, record.draft_epoch
    if draft_epoch is not None and draft_epoch != epoch:
        raise draft_superseded(record_id)
    try:
        referrers = await find_referrers(session, record, qlever)
    except ReferrersUnavailable as error:
        raise referrers_unavailable(error.reason) from error
    if referrers.blocking:
        raise _referenced(referrers.total, referrers.records, referrers.vocabularies)

    await _back_fill(session, record, settings.context_version)
    _tombstone(record)
    context_version = await _add_delete_revision(session, record, previous, user)
    session.add(_add_delete_event(record, previous, context_version))
    await _drop_label(session, record.uri)
    await session.flush()
    ended = await store.delete_draft(session, record_id)
    if ended != epoch + 1:
        raise RuntimeError(
            f"{record_id}: draft_epoch is {ended} after the draft was deleted, expected {epoch + 1}"
        )
    await write_admin_audit(
        session,
        actor_id=user.id,
        action=AUDIT_ACTION,
        target=str(record_id),
        before={"uri": record.uri, "version": previous, "status": RecordStatus.ACTIVE.value},
        after={"version": previous + 1, "status": RecordStatus.DELETED.value},
    )
    # Last, in the delete's transaction (contract 2.9 §3.1 item 4; a failure only logs).
    await emit(
        session,
        [
            Notice(
                RecordDeleted(actor_id=user.id, record_id=record_id, version=previous + 1),
                watched=record_targets(record_id),
                member_of=member_of_uris(record.data),
            )
        ],
    )
    return previous + 1, epoch


async def _delete_never_published(
    record_id: UUID,
    uri: str,
    epoch: int,
    user: CurrentUser,
    *,
    member_of: list[str],
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    draft_epoch: int | None,
) -> DeleteResult:
    """§3.5: remove a ``version = 0`` record through the discard path."""
    # Without a caller's epoch, the one just read: a publish in between moves it, and the
    # discard then refuses rather than throw away a draft nobody named.
    result = await _discard_draft(
        record_id,
        sessions=sessions,
        crdt=crdt,
        draft_epoch=epoch if draft_epoch is None else draft_epoch,
    )
    if not result.deleted:
        # Somebody opened a new draft of it between the close and the delete.
        raise draft_superseded(record_id)
    async with sessions() as session, session.begin():
        await write_admin_audit(
            session,
            actor_id=user.id,
            action=AUDIT_ACTION,
            target=str(record_id),
            before={"uri": uri, "version": 0},
            after=None,
        )
        # The record row is gone already: the notice shares the audit entry's transaction
        # (contract 2.9 §3.1 item 6).
        await emit(
            session,
            [
                Notice(
                    RecordDeleted(actor_id=user.id, record_id=record_id, version=None),
                    watched=record_targets(record_id),
                    member_of=member_of,
                )
            ],
        )
    logger.info("record_deleted", version=None, tombstone=False)
    return DeleteResult(id=record_id, tombstone=False, version=None)


async def delete_record(
    record_id: UUID,
    user: CurrentUser,
    *,
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    qlever: QLeverClient | None,
    settings: Settings,
    draft_epoch: int | None = None,
) -> DeleteResult:
    """Delete ``record_id`` (module docstring).

    ``draft_epoch`` is the epoch of the draft the caller's editor is connected with; the delete
    discards that draft, and is refused (409 ``LAE-CRDT-007``) if the record has moved on to
    another one. A caller not acting for a person looking at a draft may omit it.

    Raises 403 ``LAE-AUTH-001`` without ``delete``, 404 ``LAE-REC-001``, 410 ``LAE-REC-002``,
    409 ``LAE-REC-007`` / ``LAE-REC-009`` / ``LAE-CRDT-007``, 503 ``LAE-REC-008``, and
    ``lae.crdt.client.CrdtWsError`` for a never-published record while ``crdt-ws`` is down.
    After any of them nothing was deleted.
    """
    if not user.has(DELETE_PERMISSION):
        raise permission_denied([DELETE_PERMISSION], [DELETE_PERMISSION])
    bind_log_context(user_id=user.id, record_id=record_id)
    found = await _first_read(sessions, record_id)
    if found is None:
        raise not_found()
    uri, version, epoch, member_of = found
    if version == 0:
        return await _delete_never_published(
            record_id,
            uri,
            epoch,
            user,
            member_of=member_of,
            sessions=sessions,
            crdt=crdt,
            draft_epoch=draft_epoch,
        )
    for attempt in range(1, WRITE_ATTEMPTS + 1):
        try:
            async with sessions() as session, session.begin():
                new_version, ended_epoch = await _delete_published(
                    session,
                    record_id,
                    user,
                    qlever=qlever,
                    settings=settings,
                    draft_epoch=draft_epoch,
                )
            break
        except DBAPIError as error:
            # Rolled back whole; the next attempt locks and checks everything again.
            if not _is_deadlock(error) or attempt == WRITE_ATTEMPTS:
                raise
            logger.warning("delete_deadlock_retried", attempt=attempt)
    try:
        # Sockets are told the draft is gone; a room that survives cannot write (its draft row
        # is gone) and cannot be reopened (crdt-ws refuses a record that is not active).
        await crdt.close(record_id, discard=True, draft_epoch=ended_epoch)
    except Exception as error:
        logger.warning("room_not_closed_after_delete", error=repr(error))
    logger.info("record_deleted", version=new_version, tombstone=True)
    return DeleteResult(id=record_id, tombstone=True, version=new_version)
