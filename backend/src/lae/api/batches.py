"""Batch edit endpoints (Phase 2 Step 2.8; ``lae.batch.service``).

- ``POST /api/batches/find-replace`` (``publish``): stage a find-and-replace over a selector
  (a Set, a search, an id list, or ``uses``: every record citing the old URI); ``kind``
  ``find_replace`` or ``vocab_migrate`` (the Vocabulary Manager's Replace Across Records).
  201 with the staged ``BatchView``.
- ``POST /api/batches/fill-down`` (``publish``): stage the Grid's fill-down; 201 ``BatchView``.
- ``POST /api/batches/{id}/commit`` (``publish``): ``CommitResult``.
- ``POST /api/batches/{id}/revert`` (``publish``): ``RevertResult``.
- ``GET /api/batches/{id}`` (signed in): ``BatchView``.
- ``POST /api/batches/selection`` (signed in): the record ids a selector names (the Grid's rows).

Every route releases the request session's connection once the caller is authenticated
(``lae.api.publish.session_factory``); the QLever client is the delete route's (``get_qlever``).
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.api.curation import get_qlever
from lae.api.publish import session_factory
from lae.app import get_app_settings
from lae.auth import CurrentUser, current_user, require
from lae.batch.operation import NewReference
from lae.batch.selection import BatchSelector
from lae.batch.service import (
    BATCH_PERMISSION,
    BatchView,
    CommitResult,
    RevertResult,
    commit,
    get_batch,
    revert,
    select_records,
    stage_fill_down,
    stage_find_replace,
)
from lae.crdt.client import CrdtWsClient, crdt_client
from lae.db.models import EditBatchKind
from lae.ops.maintenance import MaintenanceGate
from lae.settings import Settings
from lae.sync.qlever_client import QLeverClient

router = APIRouter(prefix="/api/batches", tags=["batches"])

STAGE_ERRORS: dict[int | str, dict[str, Any]] = {
    status.HTTP_409_CONFLICT: {"description": "LAE-BATCH-003"},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-BATCH-004, LAE-SEARCH-*"},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-BATCH-005"},
}
ACT_ERRORS: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"description": "LAE-BATCH-001"},
    status.HTTP_409_CONFLICT: {"description": "LAE-BATCH-002"},
}


class FindReplaceRequest(BaseModel):
    """Body of ``POST /api/batches/find-replace``."""

    selector: BatchSelector
    path: str | None = None
    """Property names joined by ``.`` (``classified_as``); ``null``: anywhere."""
    old_uri: str = Field(max_length=2000)
    new_uri: str = Field(max_length=2000)
    new_type: str | None = None
    """The class the replaced references get; ``null`` keeps theirs."""
    new_label: str | None = Field(default=None, max_length=2000)
    kind: EditBatchKind = EditBatchKind.FIND_REPLACE
    """``find_replace`` or ``vocab_migrate``."""


class FillDownRequest(BaseModel):
    """Body of ``POST /api/batches/fill-down``."""

    record_ids: list[UUID] = Field(min_length=1)
    path: str
    """One top-level property (the Grid column)."""
    value: NewReference
    replace: list[str] = []
    """The references the column showed in those rows (replaced by ``value``)."""


class SelectionRequest(BaseModel):
    """Body of ``POST /api/batches/selection``."""

    selector: BatchSelector
    old_uris: list[str] = []
    """For a ``uses`` selector: the URIs whose referrers are wanted."""


class SelectionResult(BaseModel):
    record_ids: list[UUID]
    """Ascending."""


@router.post(
    "/find-replace",
    status_code=status.HTTP_201_CREATED,
    responses=STAGE_ERRORS,
)
async def stage_find_replace_batch(
    body: FindReplaceRequest,
    user: Annotated[CurrentUser, Depends(require(BATCH_PERMISSION))],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    qlever: Annotated[QLeverClient | None, Depends(get_qlever)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> BatchView:
    """Stage a find-and-replace; nothing is written to any record until it is committed."""
    batch_id = await stage_find_replace(
        body.selector,
        body.path,
        body.old_uri,
        body.new_uri,
        user,
        new_type=body.new_type,
        new_label=body.new_label,
        kind=body.kind,
        sessions=sessions,
        qlever=qlever,
        settings=settings,
    )
    return await get_batch(batch_id, sessions=sessions)


@router.post("/fill-down", status_code=status.HTTP_201_CREATED, responses=STAGE_ERRORS)
async def stage_fill_down_batch(
    body: FillDownRequest,
    user: Annotated[CurrentUser, Depends(require(BATCH_PERMISSION))],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> BatchView:
    """Stage the Grid's fill-down of one reference into the selected rows."""
    batch_id = await stage_fill_down(
        body.record_ids,
        body.path,
        body.value,
        body.replace,
        user,
        sessions=sessions,
        settings=settings,
    )
    return await get_batch(batch_id, sessions=sessions)


@router.post("/selection", responses=STAGE_ERRORS)
async def selected_records(
    body: SelectionRequest,
    user: Annotated[CurrentUser, Depends(current_user)],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    qlever: Annotated[QLeverClient | None, Depends(get_qlever)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SelectionResult:
    """The records a selector names, ascending (nothing written)."""
    found = await select_records(
        body.selector,
        user,
        old_uris=body.old_uris,
        sessions=sessions,
        qlever=qlever,
        settings=settings,
    )
    return SelectionResult(record_ids=found)


@router.get("/{batch_id}", responses={status.HTTP_404_NOT_FOUND: {"description": "LAE-BATCH-001"}})
async def read_batch(
    batch_id: UUID,
    _user: Annotated[CurrentUser, Depends(current_user)],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
) -> BatchView:
    """The batch, its records and what its commit and revert did."""
    return await get_batch(batch_id, sessions=sessions)


@router.post("/{batch_id}/commit", responses=ACT_ERRORS)
async def commit_batch(
    batch_id: UUID,
    user: Annotated[CurrentUser, Depends(require(BATCH_PERMISSION))],
    _writes_open: MaintenanceGate,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> CommitResult:
    """Write the staged batch, 200 records per transaction; refused records are listed."""
    return await commit(batch_id, user, sessions=sessions, crdt=crdt, settings=settings)


@router.post("/{batch_id}/revert", responses=ACT_ERRORS)
async def revert_batch(
    batch_id: UUID,
    user: Annotated[CurrentUser, Depends(require(BATCH_PERMISSION))],
    _writes_open: MaintenanceGate,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> RevertResult:
    """Restore every record the commit wrote that nobody changed since; list the others."""
    return await revert(batch_id, user, sessions=sessions, crdt=crdt, settings=settings)
