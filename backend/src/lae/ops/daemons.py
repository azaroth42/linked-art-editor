"""The scheduler's jobs on the Health dashboard: last run, next run, Run Now (Step 2.17).

The jobs are ``lae.scheduler.main.registered_jobs``; their state is the ``sync_state`` row
``job:<name>`` that ``lae.scheduler.jobs.run_job`` keeps (``last_run``, ``last_status``,
``duration``, ``last_error``, ``result``, ``next_run``).

**Run Now** (``POST /api/admin/daemons/{name}/run``) runs the job in the ``api`` process, in a
task of its own, through the same ``run_job``: it takes the job's advisory lock (so it never
overlaps a run of the scheduler or another Run Now; a held lock is 409 ``LAE-OPS-009``) and
records the run in the job's ``sync_state`` row like a scheduled one. The scheduler keeps its
own timetable (its next run is not moved). The request answers 202 as soon as the task holds
the lock. Tasks still running when ``api`` stops are cancelled and recorded ``interrupted``.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final

import httpx
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.logging import get_logger
from lae.ops import errors
from lae.ops.outbox import OpsActionError
from lae.scheduler.jobs import Job, JobContext, JobState, read_job_state, run_job, utcnow
from lae.settings import Settings

RUN_ACTION: Final = "daemon.run"
STOP_SECONDS: Final = 10.0
"""How long ``stop`` lets a running job finish before it is cancelled."""

logger = get_logger(__name__)


class Daemon(BaseModel):
    """One scheduler job as the dashboard shows it."""

    name: str
    last_run: datetime | None
    last_status: str | None
    duration: float | None
    last_error: str | None
    result: dict[str, Any] | None
    next_run: datetime | None
    """The scheduler's plan (written after a run), else computed from the schedule."""
    running_here: bool
    """A Run Now of this ``api`` process is in progress."""


class DaemonRunner:
    """The jobs this ``api`` process may run on demand, and the tasks running them."""

    def __init__(
        self,
        jobs: Sequence[Job],
        *,
        settings: Settings,
        engine: AsyncEngine,
        sessions: async_sessionmaker[AsyncSession],
        http: httpx.AsyncClient,
    ) -> None:
        self.jobs = {job.name: job for job in jobs}
        self._ctx = JobContext(
            settings=settings,
            engine=engine,
            sessions=sessions,
            http=http,
            stopping=asyncio.Event(),
            in_api=True,
        )
        self._tasks: dict[str, asyncio.Task[JobState | None]] = {}

    async def list(self) -> list[Daemon]:
        """Every job with its recorded state."""
        now = utcnow()
        daemons = []
        for name, job in self.jobs.items():
            state = await read_job_state(self._ctx.sessions, name)
            daemons.append(
                Daemon(
                    name=name,
                    last_run=state.last_run,
                    last_status=state.last_status,
                    duration=state.duration,
                    last_error=state.last_error,
                    result=state.result,
                    next_run=state.next_run or job.schedule.next_run(state.last_run, now),
                    running_here=name in self._tasks,
                )
            )
        return daemons

    async def run_now(self, name: str) -> None:
        """Start ``name`` in a task; return once it holds the lock (409 if another run does)."""
        job = self.jobs.get(name)
        if job is None:
            raise OpsActionError(404, errors.DAEMON_NOT_FOUND, {"name": name})
        if name in self._tasks:
            raise OpsActionError(409, errors.DAEMON_RUNNING, {"name": name})
        started = asyncio.Event()

        async def run_and_signal(ctx: JobContext) -> Any:
            started.set()
            return await job.run(ctx)

        wrapped = Job(job.name, run_and_signal, job.schedule)
        task = asyncio.create_task(run_job(wrapped, self._ctx), name=f"run-now:{name}")
        self._tasks[name] = task
        task.add_done_callback(lambda done: self._finished(name, done))
        waiter = asyncio.ensure_future(started.wait())
        await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        waiter.cancel()
        if started.is_set():
            return
        # The task ended before the job started: the lock was held elsewhere, or it failed.
        result = task.result()  # raises the database error, if that was it
        if result is None:
            raise OpsActionError(409, errors.DAEMON_RUNNING, {"name": name})

    def _finished(self, name: str, task: asyncio.Task[JobState | None]) -> None:
        if self._tasks.get(name) is task:
            del self._tasks[name]
        if not task.cancelled() and task.exception() is not None:
            logger.error("run_now_failed", job=name, error=repr(task.exception()))

    async def stop(self) -> None:
        """Ask running jobs to stop, wait ``STOP_SECONDS``, then cancel them."""
        self._ctx.stopping.set()
        tasks = list(self._tasks.values())
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=STOP_SECONDS)
        for task in pending:
            task.cancel()
        with contextlib.suppress(Exception):
            await asyncio.gather(*tasks, return_exceptions=True)
