"""Merge and unmerge endpoints (Phase 2 Step 2.6; contract 2.6 §2.6; ADR-0045).

- ``POST /api/records/{id}/merge-into/{target_id}`` (``merge``), body ``MergeRequest``: runs
  ``plan_merge`` then ``execute_merge``; answers ``MergeResult``. With ``?plan=1`` it answers the
  ``MergePlan`` and writes nothing. When the body names versions (the ones of the plan the
  workbench previewed) and the new plan's differ, the answer is 409 ``LAE-MERGE-006`` before
  anything is locked.
- ``POST /api/merge-batches/{id}/unmerge`` (``unmerge``), body ``{discard_target_edits}``:
  ``unmerge``; with ``?plan=1`` a dry run (the result of the call as it would be now).
- ``GET /api/merge-batches?record_id=`` (signed in): the batches whose source or target is the
  record, newest first.

Every route releases the request session's connection once the caller is authenticated
(``lae.api.publish.session_factory``). The QLever client is the delete route's (``get_qlever``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.api.curation import get_qlever
from lae.api.publish import session_factory
from lae.app import get_app_settings
from lae.auth import CurrentUser, current_user, require
from lae.crdt.client import CrdtWsClient, crdt_client
from lae.curation.merge import (
    MERGE_PERMISSION,
    UNMERGE_PERMISSION,
    FieldChoice,
    MergePlan,
    MergeResult,
    UnmergeResult,
    execute_merge,
    plan_merge,
    unmerge,
)
from lae.curation.merge_errors import NOT_MERGEABLE, changed_since_plan
from lae.db.models import MergeBatch, Record, RecordStatus
from lae.logging import bind_log_context
from lae.ops.maintenance import MaintenanceGate
from lae.settings import Settings
from lae.sync.qlever_client import QLeverClient

records_router = APIRouter(prefix="/api/records", tags=["merge"])
batches_router = APIRouter(prefix="/api/merge-batches", tags=["merge"])

MERGE_ERRORS: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"description": "LAE-REC-001"},
    status.HTTP_409_CONFLICT: {"description": "LAE-MERGE-001 to LAE-MERGE-007"},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "description": "LAE-MERGE-008, LAE-MERGE-009, LAE-MERGE-015"
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-REC-008"},
}

UNMERGE_ERRORS: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"description": "LAE-MERGE-010"},
    status.HTTP_409_CONFLICT: {"description": "LAE-MERGE-001, LAE-MERGE-007, -011 to -014"},
}


class MergeRequest(BaseModel):
    """Body of ``POST /api/records/{id}/merge-into/{target_id}``."""

    field_plan: dict[str, FieldChoice] | None = None
    """Choices per top-level property; the default for every other one (contract §2.2 M1)."""
    source_version: int | None = None
    """The source's version in the plan the caller previewed."""
    target_version: int | None = None
    """The target's version in the plan the caller previewed."""


class UnmergeRequest(BaseModel):
    """Body of ``POST /api/merge-batches/{id}/unmerge``."""

    discard_target_edits: bool = False
    """Undo the target's edits made after the merge too (they stay in the history)."""


class MergeBatchSummary(BaseModel):
    """One entry of ``GET /api/merge-batches?record_id=``."""

    id: UUID
    source_record_id: UUID
    source_uri: str
    target_record_id: UUID
    target_uri: str
    executed_by: UUID
    executed_at: datetime
    reverted_at: datetime | None
    reverted_by: UUID | None
    referrers: int
    """Referrers the merge rewrote."""


@records_router.post(
    "/{record_id}/merge-into/{target_id}",
    responses=MERGE_ERRORS,
    response_model=MergeResult | MergePlan,
)
async def merge_into(
    record_id: UUID,
    target_id: UUID,
    user: Annotated[CurrentUser, Depends(require(MERGE_PERMISSION))],
    _writes_open: MaintenanceGate,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
    qlever: Annotated[QLeverClient | None, Depends(get_qlever)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    body: MergeRequest | None = None,
    plan: Annotated[bool, Query()] = False,
) -> MergeResult | MergePlan:
    """Merge the record into ``target_id`` (``?plan=1``: preview only, nothing written)."""
    request = body or MergeRequest()
    preview = await plan_merge(
        record_id,
        target_id,
        request.field_plan,
        user,
        sessions=sessions,
        qlever=qlever,
        settings=settings,
    )
    if plan:
        return preview
    statuses = {
        problem.params.get("id"): str(problem.params.get("status"))
        for problem in preview.blocking
        if problem.code == NOT_MERGEABLE
    }
    for found_id, expected, found in (
        (preview.source_id, request.source_version, preview.source_version),
        (preview.target_id, request.target_version, preview.target_version),
    ):
        if expected is not None and expected != found:
            found_status = statuses.get(str(found_id), RecordStatus.ACTIVE.value)
            raise changed_since_plan(found_id, found_status, found, expected)
    return await execute_merge(
        preview, user, sessions=sessions, crdt=crdt, qlever=qlever, settings=settings
    )


@batches_router.post("/{batch_id}/unmerge", responses=UNMERGE_ERRORS)
async def unmerge_batch(
    batch_id: UUID,
    user: Annotated[CurrentUser, Depends(require(UNMERGE_PERMISSION))],
    _writes_open: MaintenanceGate,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    body: UnmergeRequest | None = None,
    plan: Annotated[bool, Query()] = False,
) -> UnmergeResult:
    """Undo the merge batch (``?plan=1``: a dry run, nothing written)."""
    request = body or UnmergeRequest()
    return await unmerge(
        batch_id,
        user,
        discard_target_edits=request.discard_target_edits,
        dry_run=plan,
        sessions=sessions,
        crdt=crdt,
        settings=settings,
    )


@batches_router.get("")
async def list_merge_batches(
    user: Annotated[CurrentUser, Depends(current_user)],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    record_id: UUID,
) -> list[MergeBatchSummary]:
    """The merge batches whose source or target is ``record_id``, newest first."""
    bind_log_context(user_id=user.id, record_id=record_id)
    async with sessions() as session:
        batches = (
            await session.scalars(
                select(MergeBatch)
                .where(
                    or_(
                        MergeBatch.source_record_id == record_id,
                        MergeBatch.target_record_id == record_id,
                    )
                )
                .order_by(MergeBatch.executed_at.desc(), MergeBatch.id.desc())
            )
        ).all()
        ids = {batch.source_record_id for batch in batches} | {
            batch.target_record_id for batch in batches
        }
        uris = dict(
            (await session.execute(select(Record.id, Record.uri).where(Record.id.in_(ids)))).all()
        )
    return [
        MergeBatchSummary(
            id=batch.id,
            source_record_id=batch.source_record_id,
            source_uri=uris.get(batch.source_record_id, ""),
            target_record_id=batch.target_record_id,
            target_uri=uris.get(batch.target_record_id, ""),
            executed_by=batch.executed_by,
            executed_at=batch.executed_at,
            reverted_at=batch.reverted_at,
            reverted_by=batch.reverted_by,
            referrers=len(batch.manifest.get("referrers", [])),
        )
        for batch in batches
    ]
