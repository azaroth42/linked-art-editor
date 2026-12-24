"""Delete and backlinks endpoints (Phase 2 Step 2.5; contract 2.5 §2.6; ADR-0044).

- ``DELETE /api/records/{id}?draft_epoch=N`` (``delete``): ``lae.curation.delete.delete_record``.
  ``draft_epoch`` is the epoch of the draft the caller's editor is connected with (a query
  parameter: some clients and proxies drop the body of a ``DELETE``). Answers
  ``{id, tombstone, version}``. Refusals: 409 ``LAE-REC-007`` (referenced; ``total``,
  ``records``, ``vocabularies``), 503 ``LAE-REC-008`` (``reason``), 409 ``LAE-REC-009``
  (merged), 410 ``LAE-REC-002`` (already deleted), 409 ``LAE-CRDT-007`` (the named draft is no
  longer the record's).
- ``GET /api/records/{id}/backlinks?limit_per_predicate=25`` (signed in):
  ``lae.sparql.backlinks.get_backlinks``, for a record row of any status and version (empty for
  a never-published record); 404 only without a row; 503 ``LAE-REC-008`` without a working
  QLever.

Both release the request session's connection once the caller is authenticated
(``lae.api.publish.session_factory``). Their QLever clients come from ``get_qlever``: an
``IndexClients`` factory over the settings and the application's shared ``httpx.AsyncClient``
with ``QUERY_TIMEOUT_S``, which resolves the active index (``sync_state.qlever_active``, Step
2.18) per request, never once per process; tests override that one dependency.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.api.deps import locale_chain
from lae.api.publish import session_factory
from lae.api.records import not_found
from lae.app import get_app_settings, get_http_client
from lae.auth import CurrentUser, current_user, require
from lae.crdt.client import CrdtWsClient, crdt_client
from lae.curation.delete import DeleteResult, delete_record, referrers_unavailable
from lae.curation.referrers import QUERY_TIMEOUT_S
from lae.db.models import Record
from lae.logging import bind_log_context, get_logger
from lae.ops.maintenance import MaintenanceGate
from lae.search.facets import SearchState, get_search_state
from lae.settings import Settings
from lae.sparql.backlinks import (
    DEFAULT_LIMIT_PER_PREDICATE,
    BacklinkSummary,
    get_backlinks,
)
from lae.sync.active import ActiveIndexError, IndexClients
from lae.sync.qlever_client import QLeverError

MAX_LIMIT_PER_PREDICATE = 100

logger = get_logger(__name__)

router = APIRouter(prefix="/api/records", tags=["curation"])


def get_qlever(
    settings: Annotated[Settings, Depends(get_app_settings)],
    http: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    search: Annotated[SearchState, Depends(get_search_state)],
) -> IndexClients | None:
    """FastAPI dependency: the client factory of the referrer check and the panel (the active
    index is read per request; without it and without ``LAE_QLEVER_URL`` there is no QLever).
    Batch selection by a search shares faceted search's client and what it knows of the index."""
    return IndexClients(
        settings,
        http_client=http,
        timeout=QUERY_TIMEOUT_S,
        search_transport=search.transport,
        search_versions=search.versions,
    )


@router.delete(
    "/{record_id}",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-REC-001"},
        status.HTTP_409_CONFLICT: {"description": "LAE-REC-007, LAE-REC-009, LAE-CRDT-007"},
        status.HTTP_410_GONE: {"description": "LAE-REC-002"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-REC-008, LAE-CRDT-009"},
    },
)
async def delete_record_route(
    record_id: UUID,
    user: Annotated[CurrentUser, Depends(require("delete"))],
    _writes_open: MaintenanceGate,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
    qlever: Annotated[IndexClients | None, Depends(get_qlever)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    draft_epoch: int | None = None,
) -> DeleteResult:
    """Delete the record: a tombstone if it was published, removed if it never was.

    Refused while a published record or a Value Set refers to it (409 ``LAE-REC-007``; the
    backlinks panel shows which), and while that cannot be checked (503 ``LAE-REC-008``). The
    draft named by ``draft_epoch`` is discarded with it.
    """
    return await delete_record(
        record_id,
        user,
        sessions=sessions,
        crdt=crdt,
        qlever=qlever,
        settings=settings,
        draft_epoch=draft_epoch,
    )


@router.get(
    "/{record_id}/backlinks",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-REC-001"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-REC-008"},
    },
)
async def get_record_backlinks(
    record_id: UUID,
    user: Annotated[CurrentUser, Depends(current_user)],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)],
    qlever: Annotated[IndexClients | None, Depends(get_qlever)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    chain: Annotated[list[str], Depends(locale_chain)],
    limit_per_predicate: Annotated[
        int, Query(ge=1, le=MAX_LIMIT_PER_PREDICATE)
    ] = DEFAULT_LIMIT_PER_PREDICATE,
) -> BacklinkSummary:
    """The published records that refer to this one, grouped by predicate (from QLever)."""
    bind_log_context(user_id=user.id, record_id=record_id)
    async with sessions() as session:
        row = (
            await session.execute(select(Record.uri, Record.version).where(Record.id == record_id))
        ).one_or_none()
        if row is None:
            raise not_found()
        uri, version = row
        if version == 0:  # never published: nobody outside can refer to it
            return BacklinkSummary(predicates=[], total=0)
        try:
            client = None if qlever is None else await qlever.current(session)
        except ActiveIndexError as error:
            raise referrers_unavailable("qlever_unavailable") from error
        if client is None:
            raise referrers_unavailable("qlever_not_configured")
        try:
            return await get_backlinks(
                uri,
                limit_per_predicate,
                qlever=client,
                session=session,
                chain=chain,
                context_version=settings.context_version,
            )
        except QLeverError as error:
            logger.warning("backlinks_qlever_failed", error=str(error)[:500])
            raise referrers_unavailable("qlever_unavailable") from error
