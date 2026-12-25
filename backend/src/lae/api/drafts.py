"""Open drafts and their expiry (Phase 1, Step 1.15; decision B7).

- ``GET /api/drafts`` (``edit_draft``): the open drafts, the ones closest to expiry first. A
  caller who may ``publish`` (an Editor) sees every draft; anyone else (a Collaborator) sees the
  drafts they created or contributed to. Each entry has ``expires_at``, the moment the reaper
  (``lae.scheduler.reaper``) may discard the draft: ``last_activity_at + draft_ttl_days`` (the
  reaper runs hourly, so the discard happens within the hour after it).
- Step 2.9 (the Review Inbox; contract ``docs/contracts/2.9-collab-hooks.md`` §2.5, §3.3):
  every entry has ``validation``, the summary ``lae.collab.summary`` computed for the draft's
  **current** state, or ``null``. The join requires ``record_id``, ``draft_epoch`` **and**
  ``last_update_id`` to equal the draft row's, so a summary of another state of the draft is
  never shown: an edit makes the entry ``null`` until the next refresh. And the filters,
  **Editor-only** (``publish``; a caller without it who sends any of them gets 403
  ``LAE-AUTH-001``, never a silently unfiltered list), AND between parameters:
  ``contributor`` (``human`` or ``agent``: some contributor has that ``users.kind``; or a user
  id: the creator or a contributor), ``validation`` (repeatable, OR: ``ok``, ``warnings``,
  ``violations``, ``blocked``, ``unchecked`` = no current summary), ``expires_within`` (hours,
  ``1 … 24 * draft_ttl_days``: ``expires_at <= now() + hours``). A bad value is 422.
- ``POST /api/records/{id}/draft/extend`` (``edit_draft``): set the draft's
  ``last_activity_at`` to now, which postpones its expiry by a full TTL; answers with the
  draft's entry. 404 ``LAE-REC-001`` without such a record, 404 ``LAE-CRDT-003`` if the record
  has no draft.

``label`` is the record's label for the caller's ``Accept-Language``: from its ``entity_labels``
row (published records), else extracted from ``records.data`` (a never-published record's
template). It is not read from the live draft, which would take a projection in ``crdt-ws``
per draft. ``contributors`` are the users whose edits the draft contains (``crdt_drafts``).

Extending touches only the ``crdt_drafts`` row, in one statement, so it never holds a lock while
waiting for another (``lae.crdt.store``'s lock order is not at stake); it does not delete or
replace the draft, so ``draft_epoch`` is unchanged (ADR-0027).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from sqlalchemy import (
    ColumnElement,
    Interval,
    Uuid,
    and_,
    any_,
    case,
    exists,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.deps import locale_chain
from lae.api.errors import ApiError
from lae.api.records import get_record_or_404
from lae.app import get_app_settings
from lae.auth import CurrentUser, require
from lae.auth.errors import permission_denied
from lae.crdt import errors as crdt_errors
from lae.db.models import (
    CrdtDraft,
    DraftValidation,
    DraftValidationStatus,
    EntityLabel,
    Record,
    User,
    UserKind,
)
from lae.db.session import get_session
from lae.labels.extract import labels_from_record
from lae.labels.transclude import resolve_label
from lae.logging import bind_log_context, get_logger
from lae.ops.maintenance import get_settings_store
from lae.settings import Settings
from lae.settings_store import SettingsStore
from lae.vocab.equivalents import NOTHING_KNOWN, Equivalents
from lae.vocab.recognised import recognised_in

logger = get_logger(__name__)

router = APIRouter(prefix="/api", tags=["drafts"])

PUBLISH: Final = "publish"
"""Sees every draft, and may filter them (the Review Inbox)."""


class DraftContributor(BaseModel):
    """A user whose edits a draft contains."""

    id: UUID
    display_name: str | None
    """``None`` if there is no such user any more."""
    kind: UserKind | None
    """``human`` or ``agent`` (``None`` if there is no such user any more)."""


class DraftValidationSummary(BaseModel):
    """The validation summary of a draft's current state (``lae.collab.summary``)."""

    status: DraftValidationStatus
    violations: int
    """Violations over the whole bundle (the record and its dependent stubs)."""
    warnings: int
    code: str | None
    """For ``blocked``: why ``check_bundle`` refused (``LAE-PUB-001``, ``LAE-PUB-005``)."""
    checked_at: datetime


class ValidationFilter(StrEnum):
    """A value of ``?validation=``: a summary status, or ``unchecked`` (no current summary)."""

    OK = "ok"
    WARNINGS = "warnings"
    VIOLATIONS = "violations"
    BLOCKED = "blocked"
    UNCHECKED = "unchecked"


class ContributorKind(StrEnum):
    """``?contributor=human`` / ``agent``: some contributor of that ``users.kind``."""

    HUMAN = "human"
    AGENT = "agent"


@dataclass(frozen=True, slots=True)
class DraftFilters:
    """The Review Inbox filters of ``GET /api/drafts`` (AND between them)."""

    contributor: ContributorKind | UUID | None = None
    validation: frozenset[ValidationFilter] = frozenset()
    """OR between the values; empty: no filter."""
    expires_within: int | None = None
    """Hours."""

    @property
    def given(self) -> bool:
        """Whether any filter is set."""
        return (
            self.contributor is not None or bool(self.validation) or self.expires_within is not None
        )


class DraftSummary(BaseModel):
    """One open draft (an entry of ``GET /api/drafts``)."""

    record_id: UUID
    uri: str
    type: str
    label: str
    """The record's label for the caller's languages (see the module docstring)."""
    version: int
    """The record's published version; 0 if it was never published (the reaper deletes it)."""
    draft_epoch: int
    base_version: int
    created_by: UUID | None
    contributors: list[DraftContributor]
    last_activity_at: datetime
    expires_at: datetime
    """``last_activity_at + draft_ttl_days``: from then on the hourly reaper discards it."""
    validation: DraftValidationSummary | None = None
    """The summary of the draft's current state; ``null``: none yet (``unchecked``)."""


_CURRENT_SUMMARY: Final = and_(
    DraftValidation.record_id == CrdtDraft.record_id,
    DraftValidation.draft_epoch == CrdtDraft.draft_epoch,
    DraftValidation.last_update_id == CrdtDraft.last_update_id,
)
"""A summary is shown only for the state it was computed for (contract 2.9 §3.3 item 14)."""

DRAFTS_QUERY: Final = (
    select(
        CrdtDraft.record_id,
        Record.uri,
        Record.type,
        Record.version,
        CrdtDraft.draft_epoch,
        CrdtDraft.base_version,
        CrdtDraft.created_by,
        CrdtDraft.contributors,
        CrdtDraft.last_activity_at,
        EntityLabel.labels,
        EntityLabel.default_label,
        # The record's JSON only where there is no label row to read the label from.
        case((EntityLabel.uri.is_(None), Record.data), else_=None).label("data"),
        DraftValidation.record_id.label("checked_record_id"),
        DraftValidation.status.label("validation_status"),
        DraftValidation.violations.label("validation_violations"),
        DraftValidation.warnings.label("validation_warnings"),
        DraftValidation.code.label("validation_code"),
        DraftValidation.checked_at.label("validation_checked_at"),
    )
    .join(Record, Record.id == CrdtDraft.record_id)
    .outerjoin(EntityLabel, EntityLabel.uri == Record.uri)
    .outerjoin(DraftValidation, _CURRENT_SUMMARY)
    .order_by(CrdtDraft.last_activity_at, CrdtDraft.record_id)
)
"""Every open draft with its record, label row and current summary, closest to expiry first."""


def _filtered(statement: Any, filters: DraftFilters, ttl_days: int) -> Any:
    """``statement`` with the Review Inbox filters applied (AND between them)."""
    conditions: list[ColumnElement[bool]] = []
    contributor = filters.contributor
    if isinstance(contributor, ContributorKind):
        conditions.append(
            exists().where(
                User.id == any_(CrdtDraft.contributors), User.kind == UserKind(contributor.value)
            )
        )
    elif contributor is not None:
        conditions.append(
            or_(
                CrdtDraft.created_by == contributor,
                literal(contributor, Uuid) == any_(CrdtDraft.contributors),
            )
        )
    if filters.validation:
        wanted = [
            DraftValidationStatus(value.value)
            for value in sorted(filters.validation)
            if value is not ValidationFilter.UNCHECKED
        ]
        either: list[ColumnElement[bool]] = []
        if wanted:
            either.append(DraftValidation.status.in_(wanted))
        if ValidationFilter.UNCHECKED in filters.validation:
            either.append(DraftValidation.record_id.is_(None))
        conditions.append(or_(*either))
    if filters.expires_within is not None:
        horizon = timedelta(days=ttl_days) - timedelta(hours=filters.expires_within)
        # expires_at = last_activity_at + ttl <= now() + hours
        conditions.append(CrdtDraft.last_activity_at <= func.now() - literal(horizon, Interval))
    return statement.where(*conditions) if conditions else statement


def _label(
    labels: dict[str, str] | None,
    default_label: str | None,
    data: dict[str, Any] | None,
    chain: Sequence[str],
    uri: str,
    label_language: str,
    known: Equivalents,
) -> str:
    if labels is None or default_label is None:
        if data is None:
            return uri
        labels, default_label = labels_from_record(data, label_language, known)
    return resolve_label(labels, default_label, chain)


async def _contributors(session: AsyncSession, ids: set[UUID]) -> dict[UUID, tuple[str, UserKind]]:
    if not ids:
        return {}
    rows = await session.execute(
        select(User.id, User.display_name, User.kind).where(User.id.in_(sorted(ids)))
    )
    return {user_id: (name, kind) for user_id, name, kind in rows}


async def load_drafts(
    session: AsyncSession,
    *,
    ttl_days: int,
    chain: Sequence[str],
    label_language: str,
    visible_to: UUID | None = None,
    record_id: UUID | None = None,
    filters: DraftFilters | None = None,
) -> list[DraftSummary]:
    """Return open drafts as ``DraftSummary``, closest to expiry first.

    ``visible_to`` limits them to the drafts that user created or contributed to; ``record_id``
    to one record's draft; ``filters`` are the Review Inbox's (the caller checks who may use
    them). ``label_language`` (``Settings.label_language``) chooses the default label of a
    record that has no ``entity_labels`` row yet.
    """
    statement = DRAFTS_QUERY
    if filters is not None:
        statement = _filtered(statement, filters, ttl_days)
    if visible_to is not None:
        statement = statement.where(
            or_(
                CrdtDraft.created_by == visible_to,
                literal(visible_to, Uuid) == any_(CrdtDraft.contributors),
            )
        )
    if record_id is not None:
        statement = statement.where(CrdtDraft.record_id == record_id)
    rows = (await session.execute(statement)).all()
    users = await _contributors(session, {user for row in rows for user in row.contributors})
    ttl = timedelta(days=ttl_days)
    unpublished = any(row.labels is None for row in rows)
    known = await recognised_in(session) if unpublished else NOTHING_KNOWN
    drafts = []
    for row in rows:
        drafts.append(
            DraftSummary(
                record_id=row.record_id,
                uri=row.uri,
                type=row.type,
                label=_label(
                    row.labels,
                    row.default_label,
                    row.data,
                    chain,
                    row.uri,
                    label_language,
                    known,
                ),
                version=row.version,
                draft_epoch=row.draft_epoch,
                base_version=row.base_version,
                created_by=row.created_by,
                contributors=[
                    DraftContributor(
                        id=user,
                        display_name=users[user][0] if user in users else None,
                        kind=users[user][1] if user in users else None,
                    )
                    for user in row.contributors
                ],
                last_activity_at=row.last_activity_at,
                expires_at=row.last_activity_at + ttl,
                validation=None
                if row.checked_record_id is None
                else DraftValidationSummary(
                    status=row.validation_status,
                    violations=row.validation_violations,
                    warnings=row.validation_warnings,
                    code=row.validation_code,
                    checked_at=row.validation_checked_at,
                ),
            )
        )
    return drafts


def _bad_query(name: str, value: str, message: str) -> RequestValidationError:
    """A 422 in FastAPI's own shape, for a value a ``Query`` type cannot check by itself."""
    return RequestValidationError(
        [{"type": "value_error", "loc": ("query", name), "msg": message, "input": value}]
    )


def _contributor(value: str | None) -> ContributorKind | UUID | None:
    if value is None:
        return None
    if value in {kind.value for kind in ContributorKind}:
        return ContributorKind(value)
    try:
        return UUID(value)
    except ValueError:
        raise _bad_query("contributor", value, "human, agent or a user id") from None


async def draft_ttl_days(
    store: Annotated[SettingsStore, Depends(get_settings_store)],
) -> int:
    """FastAPI dependency: the ``draft_ttl_days`` system setting (Step 2.17)."""
    return await store.draft_ttl_days()


@router.get(
    "/drafts",
    responses={status.HTTP_403_FORBIDDEN: {"description": "LAE-AUTH-001 (filters need publish)"}},
)
async def list_drafts(
    user: Annotated[CurrentUser, Depends(require("edit_draft"))],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    ttl_days: Annotated[int, Depends(draft_ttl_days)],
    chain: Annotated[list[str], Depends(locale_chain)],
    contributor: Annotated[
        str | None, Query(description="human, agent, or a user id (Editor-only)")
    ] = None,
    validation: Annotated[
        list[ValidationFilter] | None,
        Query(description="Repeatable; OR between the values (Editor-only)"),
    ] = None,
    expires_within: Annotated[
        int | None, Query(ge=1, description="Hours, at most 24 * draft_ttl_days (Editor-only)")
    ] = None,
) -> list[DraftSummary]:
    """List open drafts with their expiry: all for an Editor, one's own for a Collaborator."""
    bind_log_context(user_id=user.id)
    filters = DraftFilters(
        contributor=_contributor(contributor),
        validation=frozenset(validation or ()),
        expires_within=expires_within,
    )
    if expires_within is not None and expires_within > 24 * ttl_days:
        raise _bad_query("expires_within", str(expires_within), f"at most {24 * ttl_days}")
    editor = user.has(PUBLISH)
    if filters.given and not editor:
        raise permission_denied([PUBLISH], [PUBLISH])
    return await load_drafts(
        session,
        ttl_days=ttl_days,
        chain=chain,
        label_language=settings.label_language,
        visible_to=None if editor else user.id,
        filters=filters if filters.given else None,
    )


@router.post(
    "/records/{record_id}/draft/extend",
    responses={status.HTTP_404_NOT_FOUND: {"description": "LAE-REC-001, LAE-CRDT-003"}},
)
async def extend_draft(
    record_id: UUID,
    user: Annotated[CurrentUser, Depends(require("edit_draft"))],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    ttl_days: Annotated[int, Depends(draft_ttl_days)],
    chain: Annotated[list[str], Depends(locale_chain)],
) -> DraftSummary:
    """Reset the draft's ``last_activity_at`` to now, postponing its expiry by a full TTL."""
    bind_log_context(user_id=user.id, record_id=record_id)
    touched = await session.scalar(
        update(CrdtDraft)
        .where(CrdtDraft.record_id == record_id)
        .values(last_activity_at=func.now())
        .returning(CrdtDraft.record_id)
    )
    await session.commit()
    if touched is None:
        await get_record_or_404(session, record_id)
        raise ApiError(status.HTTP_404_NOT_FOUND, crdt_errors.DRAFT_NOT_FOUND)
    found = await load_drafts(
        session,
        ttl_days=ttl_days,
        chain=chain,
        label_language=settings.label_language,
        record_id=record_id,
    )
    if not found:  # published or discarded in between
        raise ApiError(status.HTTP_404_NOT_FOUND, crdt_errors.DRAFT_NOT_FOUND)
    logger.info("draft_extended", expires_at=found[0].expires_at.isoformat())
    return found[0]
