"""``/api/admin/backups``: the Backups page's endpoints (Phase 2 Step 2.19; ``manage_backups``).

- ``GET  /api/admin/backups?limit=``: whether backups are configured, whether a run of this
  process is in progress, and the newest jobs (``backup_jobs``, newest first, without logs).
- ``GET  /api/admin/backups/{id}``: one job with its log; 404 ``LAE-OPS-014``.
- ``POST /api/admin/backups`` body ``{reason, type}``: an on-demand backup (``type`` ``incr``
  by default, ``diff`` or ``full``); 202 with the ``queued`` row; 409 ``LAE-OPS-012`` while
  another backup or verify runs, 409 ``LAE-OPS-013`` when ``LAE_BACKUP_STANZA`` is unset.
- ``POST /api/admin/backups/verify`` body ``{reason}``: restore the newest backup into a scratch
  cluster and check it (``lae.backup.jobs.execute_verify``); same answers.

Each ``POST`` writes the row and an ``admin_audit_log`` entry (``backup.run`` or
``backup.verify``, target the job id) in one transaction. Maintenance mode does not refuse
them (ADR-0063: a backup writes no record).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.api.errors import ApiError
from lae.auth import CurrentUser, require
from lae.backup import jobs
from lae.backup.runner import BackupRunner
from lae.db.models import BackupJob
from lae.logging import bind_log_context
from lae.ops import errors
from lae.ops.outbox import OpsActionError

PERMISSION: Final = "manage_backups"
BACKUPS_STATE: Final = "backup_runner"
MAX_REASON: Final = 500

router = APIRouter(prefix="/api/admin/backups", tags=["admin"])

BackupAdmin = Annotated[CurrentUser, Depends(require(PERMISSION))]


def get_backups(request: Request) -> BackupRunner:
    """FastAPI dependency: the process's ``BackupRunner`` (built by the lifespan)."""
    runner: BackupRunner = getattr(request.app.state, BACKUPS_STATE)
    return runner


def get_sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency: the application's session factory."""
    factory: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    return factory


class BackupJobOut(BaseModel):
    """One ``backup_jobs`` row as the Backups page shows it."""

    id: UUID
    kind: Literal["scheduled", "on_demand", "verify"]
    status: Literal["queued", "running", "succeeded", "failed"]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    location: str | None
    checksum: str | None
    reason: str | None
    details: dict[str, Any]
    """``lae.backup.jobs`` module docstring: trigger, requested type, label, counts, error."""


class BackupJobWithLog(BackupJobOut):
    """One row with its (redacted, bounded) log."""

    log: str | None


class BackupList(BaseModel):
    """Body of ``GET /api/admin/backups``."""

    configured: bool
    """``LAE_BACKUP_STANZA`` is set on this server."""
    running_here: bool
    """A run started by this ``api`` process is in progress."""
    jobs: list[BackupJobOut]


def _out(job: BackupJob) -> BackupJobOut:
    return BackupJobOut(
        id=job.id,
        kind=job.kind.value,
        status=job.status.value,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        location=job.location,
        checksum=job.checksum,
        reason=job.reason,
        details=job.details or {},
    )


class _Reason(BaseModel):
    reason: Annotated[str, Field(min_length=1, max_length=MAX_REASON)]
    """Why the run is wanted; stored on the row and in the audit log."""

    @field_validator("reason")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("reason must not be blank")
        return stripped


class BackupRequest(_Reason):
    """Body of ``POST /api/admin/backups``."""

    type: Literal["incr", "diff", "full"] = "incr"


class VerifyRequest(_Reason):
    """Body of ``POST /api/admin/backups/verify``."""


def _refused(exc: OpsActionError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.params)


@router.get("")
async def list_backups(
    _user: BackupAdmin,
    runner: Annotated[BackupRunner, Depends(get_backups)],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> BackupList:
    """The newest backup and verify jobs, newest first."""
    rows = await jobs.list_jobs(sessions, limit)
    return BackupList(
        configured=runner.configured,
        running_here=runner.running_here,
        jobs=[_out(row) for row in rows],
    )


@router.get(
    "/{job_id}",
    responses={status.HTTP_404_NOT_FOUND: {"description": "LAE-OPS-014"}},
)
async def get_backup(
    job_id: UUID,
    _user: BackupAdmin,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)],
) -> BackupJobWithLog:
    """One job with its log."""
    job = await jobs.load_job(sessions, job_id)
    if job is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, errors.BACKUP_JOB_NOT_FOUND, {"id": str(job_id)})
    return BackupJobWithLog(**_out(job).model_dump(), log=job.log)


_CONFLICTS: Final[dict[int | str, dict[str, Any]]] = {
    status.HTTP_409_CONFLICT: {"description": "LAE-OPS-012, LAE-OPS-013"}
}


@router.post("", status_code=status.HTTP_202_ACCEPTED, responses=_CONFLICTS)
async def start_backup(
    body: BackupRequest,
    user: BackupAdmin,
    runner: Annotated[BackupRunner, Depends(get_backups)],
) -> BackupJobOut:
    """Start an on-demand backup; answers at once with the ``queued`` row."""
    bind_log_context(user_id=user.id)
    try:
        job = await runner.start(
            "backup", reason=body.reason, actor_id=user.id, backup_type=body.type
        )
    except OpsActionError as exc:
        raise _refused(exc) from exc
    return _out(job)


@router.post("/verify", status_code=status.HTTP_202_ACCEPTED, responses=_CONFLICTS)
async def start_verify(
    body: VerifyRequest,
    user: BackupAdmin,
    runner: Annotated[BackupRunner, Depends(get_backups)],
) -> BackupJobOut:
    """Restore the newest backup into a scratch cluster and check it; answers at once."""
    bind_log_context(user_id=user.id)
    try:
        job = await runner.start("verify", reason=body.reason, actor_id=user.id)
    except OpsActionError as exc:
        raise _refused(exc) from exc
    return _out(job)
