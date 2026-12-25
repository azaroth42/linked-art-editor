"""Batch edit endpoints (Phase 2 Step 2.8; ``lae.batch.service``).

- ``POST /api/batches/find-replace`` (``publish``): stage a find-and-replace over a selector
  (a Set, a search, an id list, or ``uses``: every record citing the old URI); ``kind``
  ``find_replace`` or ``vocab_migrate`` (the Vocabulary Manager's Replace Across Records).
  201 with the staged ``BatchView``.
- ``POST /api/batches/fill-down`` (``publish``): stage the Grid's fill-down; 201 ``BatchView``.
- ``POST /api/batches/import`` (``publish``): stage a batch import (Step 2.15, multipart ``file``,
  ``format``, ``mapping``); 201 ``BatchView``. ``POST /api/batches/import/inspect``
  (``publish``): a CSV's headers and first rows, nothing stored.
- ``GET /api/batches/{id}/items`` (signed in), ``PUT /api/batches/{id}/decisions``
  (``publish``), ``GET /api/batches/{id}/diagnostics.csv`` (signed in): an import's items, its
  decisions, its diagnostics as CSV (other kinds: 422 ``LAE-BATCH-004``, ``reason = kind``).
- ``POST /api/batches/{id}/commit`` (``publish``): ``CommitResult``; an import needs the body
  ``{review_digest, accept_warnings}`` (contract 2.15 §3.4).
- ``POST /api/batches/{id}/revert`` (``publish``; an import that created records also
  ``delete``): ``RevertResult``.
- ``GET /api/batches/{id}`` (signed in): ``BatchView``.
- ``POST /api/batches/selection`` (signed in): the record ids a selector names (the Grid's rows).

Every route releases the request session's connection once the caller is authenticated
(``lae.api.publish.session_factory``); the QLever client is the delete route's (``get_qlever``).
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.api.curation import get_qlever
from lae.api.deps import locale_chain
from lae.api.publish import session_factory
from lae.app import get_app_settings
from lae.auth import CurrentUser, current_user, require
from lae.batch.importing import (
    ITEMS_PAGE_MAX,
    Decision,
    DecisionRequest,
    ItemFilter,
    ItemPage,
    Severity,
    diagnostics_csv,
    import_batch,
    list_items,
    load_entries,
    set_decisions,
    stage_import,
)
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
from lae.batch.sources import ImportFormat, ImportSource, inspect_csv
from lae.crdt.client import CrdtWsClient, crdt_client
from lae.db.models import EditBatchKind
from lae.labels.transclude import resolve_labels
from lae.ops.maintenance import MaintenanceGate
from lae.settings import Settings
from lae.sync.active import IndexClients

router = APIRouter(prefix="/api/batches", tags=["batches"])

STAGE_ERRORS: dict[int | str, dict[str, Any]] = {
    status.HTTP_409_CONFLICT: {"description": "LAE-BATCH-003"},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-BATCH-004, LAE-SEARCH-*"},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-BATCH-005"},
}
ACT_ERRORS: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"description": "LAE-BATCH-001"},
    status.HTTP_409_CONFLICT: {"description": "LAE-BATCH-002, LAE-IMPORT-005"},
    status.HTTP_428_PRECONDITION_REQUIRED: {"description": "LAE-IMPORT-004"},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-REC-008 (an import's revert)"},
}
IMPORT_ERRORS: dict[int | str, dict[str, Any]] = {
    status.HTTP_409_CONFLICT: {"description": "LAE-BATCH-003"},
    status.HTTP_413_CONTENT_TOO_LARGE: {"description": "LAE-IMPORT-002"},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-IMPORT-001, LAE-IMPORT-003"},
}
ITEM_ERRORS: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"description": "LAE-BATCH-001"},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-BATCH-004 (not an import)"},
}
DECISION_ERRORS: dict[int | str, dict[str, Any]] = {
    **ITEM_ERRORS,
    status.HTTP_409_CONFLICT: {"description": "LAE-BATCH-002, LAE-IMPORT-007"},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-BATCH-004, LAE-IMPORT-006"},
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


class InspectResult(BaseModel):
    """``POST /api/batches/import/inspect``: a CSV's header and first data rows."""

    headers: list[str]
    rows: list[list[str]]


class DecisionsRequest(BaseModel):
    """Body of ``PUT /api/batches/{id}/decisions``."""

    decisions: list[DecisionRequest] = Field(min_length=1)


class CommitRequest(BaseModel):
    """Body of ``POST /api/batches/{id}/commit`` (required for an import, contract 2.15 §3.4)."""

    review_digest: str | None = Field(default=None, max_length=64)
    accept_warnings: bool = False


@router.post(
    "/find-replace",
    status_code=status.HTTP_201_CREATED,
    responses=STAGE_ERRORS,
)
async def stage_find_replace_batch(
    body: FindReplaceRequest,
    user: Annotated[CurrentUser, Depends(require(BATCH_PERMISSION))],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    qlever: Annotated[IndexClients | None, Depends(get_qlever)],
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


@router.post("/import", status_code=status.HTTP_201_CREATED, responses=IMPORT_ERRORS)
async def stage_import_batch(
    file: Annotated[UploadFile, File(description="One .json, .jsonl, .ndjson or .csv (.gz ok)")],
    format: Annotated[ImportFormat, Form()],  # noqa: A002  (the contract's field name)
    user: Annotated[CurrentUser, Depends(require(BATCH_PERMISSION))],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    mapping: Annotated[str | None, Form(description="The CSV mapping (YAML or JSON)")] = None,
) -> BatchView:
    """Stage an import: nothing outside the batch is written until it is committed."""
    batch_id = await stage_import(
        format,
        ImportSource.from_stream(file.filename or "upload", file.file),
        user,
        mapping=None if mapping is None else mapping.encode("utf-8"),
        sessions=sessions,
        settings=settings,
    )
    return await get_batch(batch_id, sessions=sessions)


@router.post("/import/inspect", responses=IMPORT_ERRORS)
async def inspect_import_csv(
    file: Annotated[UploadFile, File(description="A .csv (.gz ok)")],
    _user: Annotated[CurrentUser, Depends(require(BATCH_PERMISSION))],
    _sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> InspectResult:
    """A CSV's header and its first five data rows (for the mapping step); nothing stored."""
    headers, rows = await asyncio.to_thread(
        inspect_csv,
        ImportSource.from_stream(file.filename or "upload.csv", file.file),
        settings.import_max_bytes,
    )
    return InspectResult(headers=headers, rows=rows)


@router.post("/selection", responses=STAGE_ERRORS)
async def selected_records(
    body: SelectionRequest,
    user: Annotated[CurrentUser, Depends(current_user)],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    qlever: Annotated[IndexClients | None, Depends(get_qlever)],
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


@router.get("/{batch_id}/items", responses=ITEM_ERRORS)
async def read_import_items(
    batch_id: UUID,
    _user: Annotated[CurrentUser, Depends(current_user)],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    chain: Annotated[list[str], Depends(locale_chain)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=ITEMS_PAGE_MAX)] = 100,
    severity: Severity | None = None,
    code: Annotated[str | None, Query(max_length=40)] = None,
    decision: Decision | None = None,
    duplicates: bool | None = None,
    outcome: Annotated[str | None, Query(max_length=40)] = None,
) -> ItemPage:
    """A page of an import's items in ``seq`` order, filtered. A duplicate candidate has its label
    for the caller, as in any list; the one kept with the batch if it is gone since."""
    async with sessions() as session:
        await import_batch(session, batch_id)
        page = await list_items(
            session,
            batch_id,
            offset=offset,
            limit=limit,
            where=ItemFilter(
                severity=severity,
                code=code,
                decision=decision,
                duplicates=duplicates,
                outcome=outcome,
            ),
            settings=settings,
        )
        candidates = [candidate for item in page.items for candidate in item.candidates]
        labels = await resolve_labels({c.uri for c in candidates}, chain, session)
        for candidate in candidates:
            candidate.label = labels.get(candidate.uri, candidate.label)
        return page


@router.put("/{batch_id}/decisions", responses=DECISION_ERRORS)
async def put_import_decisions(
    batch_id: UUID,
    body: DecisionsRequest,
    user: Annotated[CurrentUser, Depends(require(BATCH_PERMISSION))],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> BatchView:
    """Change what the commit does with create items; the answer has the new review digest."""
    async with sessions() as session:
        await import_batch(session, batch_id)
    await set_decisions(batch_id, body.decisions, user, sessions=sessions, settings=settings)
    return await get_batch(batch_id, sessions=sessions)


@router.get(
    "/{batch_id}/diagnostics.csv",
    response_class=Response,
    responses={
        **ITEM_ERRORS,
        status.HTTP_200_OK: {"content": {"text/csv": {}}, "description": "One row per finding"},
    },
)
async def read_import_diagnostics(
    batch_id: UUID,
    _user: Annotated[CurrentUser, Depends(current_user)],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
) -> Response:
    """Every diagnostic and outcome of an import as CSV (formula-neutralized, §3.10)."""
    async with sessions() as session:
        await import_batch(session, batch_id)
        entries = await load_entries(session, batch_id)
    return Response(
        content=diagnostics_csv(entries).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="import-{batch_id}.csv"'},
    )


@router.post("/{batch_id}/commit", responses=ACT_ERRORS)
async def commit_batch(
    batch_id: UUID,
    user: Annotated[CurrentUser, Depends(require(BATCH_PERMISSION))],
    _writes_open: MaintenanceGate,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    body: Annotated[CommitRequest | None, Body()] = None,
) -> CommitResult:
    """Write the staged batch, 200 records per transaction; refused records are listed."""
    request = body or CommitRequest()
    return await commit(
        batch_id,
        user,
        sessions=sessions,
        crdt=crdt,
        settings=settings,
        review_digest=request.review_digest,
        accept_warnings=request.accept_warnings,
    )


@router.post("/{batch_id}/revert", responses=ACT_ERRORS)
async def revert_batch(
    batch_id: UUID,
    user: Annotated[CurrentUser, Depends(require(BATCH_PERMISSION))],
    _writes_open: MaintenanceGate,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
    qlever: Annotated[IndexClients | None, Depends(get_qlever)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> RevertResult:
    """Restore every record the commit wrote that nobody changed since; list the others."""
    return await revert(
        batch_id, user, sessions=sessions, crdt=crdt, settings=settings, qlever=qlever
    )
