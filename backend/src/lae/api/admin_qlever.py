"""``/api/admin/qlever``: blue/green QLever rebuilds on the Health dashboard (Step 2.18 §2.8).

All need ``manage_system`` (the System Admin role):

- ``POST /api/admin/qlever/rebuild`` (body ``{"reason": str | null}``): writes a rebuild in phase
  ``requested`` (``trigger = manual``; audit ``qlever.rebuild_requested``) and answers 202 with
  it; the scheduler's ``rebuild_if_needed`` carries it out (never this process). 409
  ``LAE-QLEVER-001`` while a rebuild is not terminal; 503 ``LAE-QLEVER-002`` when rebuilds are
  not configured.
- ``GET /api/admin/qlever``: the active index, the previous one, the current (or last) rebuild,
  and the last three finished rebuilds (``qlever.rebuild`` entries of ``admin_audit_log``).
- ``POST /api/admin/qlever/rollback``: ``lae.sync.rebuild.rollback``; 200 with the new active
  index; 409 ``LAE-QLEVER-014`` (``reason``) or ``-001``; audit ``qlever.rollback``.

The ``IndexControl`` of the rollback is ``get_index_control`` (``QLeverControl``; tests override
it); its client factory ``get_client_maker`` (``None``: ``client_for``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Final

import asyncpg
from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.app import get_app_settings
from lae.auth import CurrentUser, require
from lae.bootstrap.common import asyncpg_dsn
from lae.db.models import AdminAuditEntry
from lae.db.session import get_session
from lae.logging import bind_log_context, get_logger
from lae.settings import Settings
from lae.sync.active import ActiveIndex, ActiveIndexError, ClientMaker, PreviousIndex, read_active
from lae.sync.rebuild import (
    HTTP_STATUS,
    IndexControl,
    RebuildError,
    RebuildState,
    check_configured,
    read_previous,
    read_state,
    request_rebuild,
    rollback,
)

PERMISSION: Final = "manage_system"
RECENT: Final = 3
"""Finished rebuilds the panel lists."""

logger = get_logger(__name__)

router = APIRouter(prefix="/api/admin/qlever", tags=["admin"])

Admin = Annotated[CurrentUser, Depends(require(PERMISSION))]
AppSettings = Annotated[Settings, Depends(get_app_settings)]


def get_index_control(settings: AppSettings) -> IndexControl:
    """FastAPI dependency: the ``IndexControl`` of the rollback (503 ``-002`` if unusable)."""
    from lae.sync.control import QLeverControl

    try:
        return QLeverControl.create(settings)
    except RebuildError as error:
        raise _api_error(error) from error


def get_client_maker() -> ClientMaker | None:
    """FastAPI dependency: how the rollback asks an unmanaged previous index (tests)."""
    return None


async def _connection(settings: AppSettings) -> AsyncIterator[asyncpg.Connection]:
    conn: asyncpg.Connection = await asyncpg.connect(asyncpg_dsn(settings.database_url))
    try:
        yield conn
    finally:
        await conn.close()


Connection = Annotated[asyncpg.Connection, Depends(_connection)]


def _api_error(error: RebuildError) -> ApiError:
    return ApiError(
        HTTP_STATUS.get(error.code, status.HTTP_409_CONFLICT), error.code, error.as_json()["params"]
    )


class RebuildRequest(BaseModel):
    """Body of ``POST /api/admin/qlever/rebuild``."""

    reason: str | None = Field(default=None, max_length=500)


class RecentRebuild(BaseModel):
    """One finished rebuild (``qlever.rebuild`` in ``admin_audit_log``)."""

    at: datetime
    rebuild: dict[str, Any] | None
    """The final ``RebuildState``."""
    build: dict[str, Any] | None
    """The build summary (``qlever index`` time, triples, sizes)."""
    output_tail: str | None
    """The last 64 KiB of ``qlever index``'s output."""


class QLeverAdmin(BaseModel):
    """Body of ``GET /api/admin/qlever``."""

    active: ActiveIndex | None
    """``None`` when ``sync_state.qlever_active`` does not parse (``active_error``)."""
    active_error: str | None = None
    previous: PreviousIndex | None
    current: RebuildState | None
    recent: list[RecentRebuild]


_RESPONSES_REBUILD: Final[dict[int | str, dict[str, Any]]] = {
    status.HTTP_409_CONFLICT: {"description": "LAE-QLEVER-001"},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-QLEVER-002"},
}
_RESPONSES_ROLLBACK: Final[dict[int | str, dict[str, Any]]] = {
    status.HTTP_409_CONFLICT: {"description": "LAE-QLEVER-014, LAE-QLEVER-001"},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-QLEVER-002"},
}


@router.post("/rebuild", status_code=status.HTTP_202_ACCEPTED, responses=_RESPONSES_REBUILD)
async def request_qlever_rebuild(
    body: RebuildRequest, user: Admin, settings: AppSettings, conn: Connection
) -> RebuildState:
    """Request a blue/green rebuild; the scheduler runs it."""
    bind_log_context(user_id=user.id)
    try:
        check_configured(settings)
        return await request_rebuild(conn, trigger="manual", actor=user.id, reason=body.reason)
    except RebuildError as error:
        raise _api_error(error) from error


async def _recent(session: AsyncSession) -> list[RecentRebuild]:
    rows = await session.execute(
        select(AdminAuditEntry.created_at, AdminAuditEntry.after)
        .where(AdminAuditEntry.action == "qlever.rebuild")
        .order_by(AdminAuditEntry.id.desc())
        .limit(RECENT)
    )
    recent = []
    for created_at, after in rows:
        after = after if isinstance(after, dict) else {}
        recent.append(
            RecentRebuild(
                at=created_at,
                rebuild=after.get("state"),
                build=after.get("build"),
                output_tail=after.get("output_tail"),
            )
        )
    return recent


@router.get("")
async def qlever_admin(
    user: Admin,
    settings: AppSettings,
    conn: Connection,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> QLeverAdmin:
    """The active and previous index, the current rebuild and the last three finished ones."""
    bind_log_context(user_id=user.id)
    active: ActiveIndex | None = None
    active_error = None
    try:
        active = await read_active(conn, settings)
    except ActiveIndexError as error:
        logger.error("qlever_active_unreadable", error=str(error)[:500])
        active_error = str(error)[:500]
    return QLeverAdmin(
        active=active,
        active_error=active_error,
        previous=await read_previous(conn),
        current=await read_state(conn),
        recent=await _recent(session),
    )


@router.post("/rollback", responses=_RESPONSES_ROLLBACK)
async def rollback_qlever(
    user: Admin,
    settings: AppSettings,
    conn: Connection,
    control: Annotated[IndexControl, Depends(get_index_control)],
    make_client: Annotated[ClientMaker | None, Depends(get_client_maker)],
) -> ActiveIndex:
    """Make the previous index active again (only while it serves)."""
    bind_log_context(user_id=user.id)
    try:
        return await rollback(conn, settings, control, actor=user.id, make_client=make_client)
    except RebuildError as error:
        raise _api_error(error) from error
