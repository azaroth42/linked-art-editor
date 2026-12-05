"""On-demand backup and verify runs of the ``api`` process (``POST /api/admin/backups``).

``start`` takes the backup lock first (409 ``LAE-OPS-012`` when another run holds it, 409
``LAE-OPS-013`` when backups are not configured), inserts the ``queued`` row with its audit row,
and runs the job in a task of this process that holds the lock until the run ends; the request
answers 202 with the row at once. ``stop`` (the ``api`` lifespan's end) cancels running tasks:
pgBackRest gets ``SIGTERM``, a scratch cluster is removed, and the row is recorded ``failed`` /
``interrupted``; it waits up to ``STOP_SECONDS`` for that.
"""

from __future__ import annotations

import asyncio
import contextlib
from contextlib import AsyncExitStack
from typing import Final, Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.backup import jobs
from lae.backup.pgbackrest import BackupType
from lae.db.models import BackupJob, BackupJobKind
from lae.logging import get_logger
from lae.ops import errors
from lae.ops.outbox import OpsActionError
from lae.settings import Settings

STOP_SECONDS: Final = 60.0

RunKind = Literal["backup", "verify"]

logger = get_logger(__name__)


class BackupRunner:
    """The on-demand runs of this process."""

    def __init__(
        self,
        settings: Settings,
        *,
        engine: AsyncEngine,
        sessions: async_sessionmaker[AsyncSession],
    ) -> None:
        self.settings = settings
        self.engine = engine
        self.sessions = sessions
        self._tasks: set[asyncio.Task[BackupJob]] = set()

    @property
    def configured(self) -> bool:
        """Whether ``LAE_BACKUP_STANZA`` is set."""
        return bool(self.settings.backup_stanza)

    @property
    def running_here(self) -> bool:
        """Whether a run of this process is in progress."""
        return bool(self._tasks)

    async def start(
        self,
        run: RunKind,
        *,
        reason: str,
        actor_id: UUID,
        backup_type: BackupType = "incr",
    ) -> BackupJob:
        """Take the lock, insert the audited ``queued`` row, start the run; return the row."""
        if not self.configured:
            raise OpsActionError(409, errors.BACKUPS_NOT_CONFIGURED, {})
        lock = await jobs.try_backup_lock(self.engine)
        if lock is None:
            raise OpsActionError(409, errors.BACKUP_RUNNING, {})
        try:
            details: dict[str, object] = {"trigger": "request", "requested_by": str(actor_id)}
            if run == "backup":
                details["requested_type"] = backup_type
            job = await jobs.create_job(
                self.sessions,
                kind=BackupJobKind.ON_DEMAND if run == "backup" else BackupJobKind.VERIFY,
                reason=reason,
                details=details,
                actor_id=actor_id,
                audit_action=jobs.AUDIT_BACKUP if run == "backup" else jobs.AUDIT_VERIFY,
            )
        except BaseException:
            await lock.aclose()
            raise
        task = asyncio.create_task(
            self._run(lock, run, job.id, backup_type), name=f"backup:{job.id}"
        )
        self._tasks.add(task)
        task.add_done_callback(self._finished)
        return job

    async def _run(
        self, lock: AsyncExitStack, run: RunKind, job_id: UUID, backup_type: BackupType
    ) -> BackupJob:
        async with lock:
            if run == "backup":
                return await jobs.execute_backup(self.settings, self.sessions, job_id, backup_type)
            return await jobs.execute_verify(self.settings, self.sessions, job_id)

    def _finished(self, task: asyncio.Task[BackupJob]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("backup_run_failed", error=repr(task.exception()))

    async def wait(self) -> None:
        """Wait for every run of this process (tests)."""
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def stop(self) -> None:
        """Cancel running runs and wait up to ``STOP_SECONDS`` for them to record it."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            with contextlib.suppress(Exception):
                await asyncio.wait(tasks, timeout=STOP_SECONDS)
