"""Backup and verify runs, each one ``backup_jobs`` row (Phase 2 Step 2.19, ADR-0063).

**One run at a time.** Every run, whoever starts it (the scheduler, Run Now, ``POST
/api/admin/backups``, ``lae backup``), holds the PostgreSQL advisory lock ``BACKUP_LOCK`` on a
connection of its own for its whole length (``lae.scheduler.jobs.job_lock``), so a backup and a
verify never overlap across processes; pgBackRest's own stanza lock is the second guard. A
request that finds the lock held is refused (409 ``LAE-OPS-012``); a scheduled run waits for it
up to ``LOCK_WAIT_SECONDS`` and is then skipped (its ``sync_state`` result says so).

**The row.** ``create_job`` inserts it ``queued`` (with the audit row of a request, in the same
transaction); the run sets ``running`` and ``started_at``, then ``succeeded`` or ``failed`` with
``finished_at``, the redacted and bounded log (``lae.backup.log``) and ``details``
(``BackupDetails``, JSON): what was asked (``trigger``, ``requested_type``, ``requested_by``),
what pgBackRest made (``label``, ``backup_type``, times, sizes, WAL range), the number of
``records`` and the schema revision right after the backup, and for a verify run what the
restored copy held. A failed run has ``details.error``, a code the Backups page translates
(``backup_failed``, ``timeout``, ``backup_not_found``, ``pgbackrest_missing``,
``pgbackrest_error``, ``no_backup``, ``port_in_use``, ``pg_binary_missing``, ``initdb_failed``,
``restore_failed``, ``start_failed``, ``check_failed``, ``schema_mismatch``,
``cleanup_incomplete``, ``interrupted``, ``internal_error``). A run cancelled at shutdown is
recorded ``failed`` / ``interrupted`` before the cancellation goes on.

**Backup.** ``pgbackrest backup --type=<type>`` annotated with the job id; then ``info`` finds
the backup by that annotation, ``repo-get`` hashes its manifest into ``checksum``
(``sha256:<hex>``; a failure here is logged and leaves ``checksum`` empty, the backup itself
having succeeded), ``location`` is ``repo<key>:<stanza>/<label>``, and the live database's
``records`` count and ``alembic_version`` are recorded.

**Verify.** Removes scratch clusters a killed run left behind (``lae.backup.scratch.sweep``);
takes the newest backup without an error from ``info``; makes a scratch cluster (refused on a
port in use), restores into it with ``--type=immediate``, starts it, and reads ``SELECT
COUNT(*) FROM records``, ``alembic_version`` and the public schema's columns. It succeeds when
the revision equals ``alembic heads`` of the running code and no table or column of the models
(``lae.db.models``) is missing. The restored count is compared with the count the backup's own
run recorded (``records_match``; a write during the backup can make them differ by a few, so a
difference is reported, not failed). The scratch cluster is stopped and removed in every case
(``details.cleanup``); a cluster that could not be removed fails the run.

**Maintenance mode** does not stop a backup or a verify: neither writes a record (only its own
``backup_jobs`` row and audit row, like the settings page), and a backup is what an operator
takes before maintenance work.
"""

from __future__ import annotations

import asyncio
import contextlib
import getpass
import time as monotonic_time
from collections.abc import Callable
from contextlib import AsyncExitStack
from datetime import UTC, datetime, time
from typing import Any, Final, Literal
from uuid import UUID

import asyncpg
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.admin.audit import write_admin_audit
from lae.backup.log import JobLog
from lae.backup.pgbackrest import ANNOTATION_KEY, BackupType, PgBackRest, PgBackRestError
from lae.backup.process import CommandNotFoundError, run_command
from lae.backup.scratch import ScratchCluster, ScratchError, sweep
from lae.db.models import BackupJob, BackupJobKind, BackupJobStatus, Base, Record
from lae.logging import get_logger
from lae.scheduler.jobs import DailyAt, Job, JobContext, WeeklyAt, job_lock
from lae.settings import Settings

BACKUP_LOCK: Final = "backup_repository"
"""Name hashed into the advisory lock every backup and verify run holds."""

LOCK_WAIT_SECONDS: Final = 4 * 3600.0
LOCK_POLL_SECONDS: Final = 15.0
STATE_WRITE_SECONDS: Final = 10.0
CHECK_TIMEOUT_SECONDS: Final = 60.0
MAX_LISTED: Final = 50
"""At most this many missing or extra schema items are listed in ``details``."""

AUDIT_BACKUP: Final = "backup.run"
AUDIT_VERIFY: Final = "backup.verify"

INCREMENTAL_JOB: Final = "backup_incremental"
FULL_JOB: Final = "backup_full"
VERIFY_JOB: Final = "backup_verify"
INCREMENTAL_TIME: Final = time(2, 0)
"""Daily incremental backup, UTC."""
FULL_WEEKDAY: Final = 6
FULL_TIME: Final = time(1, 0)
"""Weekly full backup: Sunday 01:00 UTC (before that day's incremental)."""
VERIFY_WEEKDAY: Final = 6
VERIFY_TIME: Final = time(5, 0)
"""Weekly restore check: Sunday 05:00 UTC (after the full backup)."""

Trigger = Literal["schedule", "request", "cli"]

logger = get_logger(__name__)


class RunError(Exception):
    """A run failed in a known way: ``code`` goes to ``details.error``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def utcnow() -> datetime:
    """The current time, timezone-aware UTC."""
    return datetime.now(UTC)


def database_secrets(settings: Settings) -> tuple[str, ...]:
    """The values the job log must never contain: the database password, if any."""
    password = make_url(settings.database_url).password
    return (str(password),) if password else ()


def scheduler_jobs(settings: Settings) -> list[Job]:
    """The three scheduled jobs, or none while ``LAE_BACKUP_STANZA`` is unset."""
    if not settings.backup_stanza:
        return []
    return [
        Job(INCREMENTAL_JOB, scheduled_incremental, DailyAt(INCREMENTAL_TIME)),
        Job(FULL_JOB, scheduled_full, WeeklyAt(FULL_WEEKDAY, FULL_TIME)),
        Job(VERIFY_JOB, scheduled_verify, WeeklyAt(VERIFY_WEEKDAY, VERIFY_TIME)),
    ]


# --- the lock -----------------------------------------------------------------------------------


async def try_backup_lock(engine: AsyncEngine) -> AsyncExitStack | None:
    """The backup lock, held until the returned stack is closed; ``None`` when held elsewhere."""
    stack = AsyncExitStack()
    try:
        acquired = await stack.enter_async_context(job_lock(engine, BACKUP_LOCK))
    except BaseException:
        await stack.aclose()
        raise
    if acquired:
        return stack
    await stack.aclose()
    return None


async def wait_for_backup_lock(
    engine: AsyncEngine,
    should_stop: Callable[[], bool],
    *,
    wait_seconds: float = LOCK_WAIT_SECONDS,
    poll_seconds: float = LOCK_POLL_SECONDS,
) -> AsyncExitStack | None:
    """``try_backup_lock`` until it succeeds, the process stops, or ``wait_seconds`` pass."""
    deadline = monotonic_time.monotonic() + wait_seconds
    while True:
        stack = await try_backup_lock(engine)
        if stack is not None:
            return stack
        if should_stop() or monotonic_time.monotonic() >= deadline:
            return None
        await asyncio.sleep(poll_seconds)


# --- rows ---------------------------------------------------------------------------------------


async def create_job(
    sessions: async_sessionmaker[AsyncSession],
    *,
    kind: BackupJobKind,
    reason: str | None,
    details: dict[str, Any],
    actor_id: UUID | None = None,
    audit_action: str | None = None,
) -> BackupJob:
    """Insert a ``queued`` row (and, for a request, its audit row in the same transaction)."""
    async with sessions() as session, session.begin():
        job = BackupJob(kind=kind, status=BackupJobStatus.QUEUED, reason=reason, details=details)
        session.add(job)
        await session.flush()
        if audit_action is not None:
            await write_admin_audit(
                session,
                actor_id=actor_id,
                action=audit_action,
                target=str(job.id),
                before=None,
                after={"kind": kind.value, "reason": reason, **details},
            )
    return job


async def _update(sessions: async_sessionmaker[AsyncSession], job_id: UUID, **values: Any) -> None:
    async with sessions() as session, session.begin():
        await session.execute(update(BackupJob).where(BackupJob.id == job_id).values(**values))


async def load_job(sessions: async_sessionmaker[AsyncSession], job_id: UUID) -> BackupJob | None:
    """One row, or ``None``."""
    async with sessions() as session:
        return await session.get(BackupJob, job_id)


async def list_jobs(sessions: async_sessionmaker[AsyncSession], limit: int) -> list[BackupJob]:
    """The newest ``limit`` rows, newest first."""
    async with sessions() as session:
        rows = await session.scalars(
            select(BackupJob)
            .order_by(BackupJob.created_at.desc(), BackupJob.id.desc())
            .limit(limit)
        )
        return list(rows.all())


async def _finish(
    sessions: async_sessionmaker[AsyncSession],
    job_id: UUID,
    log: JobLog,
    details: dict[str, Any],
    *,
    succeeded: bool,
    **values: Any,
) -> BackupJob:
    status = BackupJobStatus.SUCCEEDED if succeeded else BackupJobStatus.FAILED
    log.note(f"finished: {status.value}")
    await _update(
        sessions,
        job_id,
        status=status,
        finished_at=utcnow(),
        log=log.text(),
        details=details,
        **values,
    )
    job = await load_job(sessions, job_id)
    assert job is not None
    return job


async def _record_interrupted(
    sessions: async_sessionmaker[AsyncSession], job_id: UUID, log: JobLog, details: dict[str, Any]
) -> None:
    details["error"] = "interrupted"
    log.note("cancelled: the process is stopping")
    with contextlib.suppress(Exception):
        await asyncio.wait_for(
            asyncio.shield(_finish(sessions, job_id, log, details, succeeded=False)),
            STATE_WRITE_SECONDS,
        )


async def _live_facts(sessions: async_sessionmaker[AsyncSession]) -> tuple[int, list[str]]:
    """``SELECT COUNT(*) FROM records`` and ``alembic_version`` of the live database."""
    async with sessions() as session:
        count = int(await session.scalar(select(func.count()).select_from(Record)) or 0)
        revisions = [str(row[0]) for row in await session.execute(text(_REVISION_SQL))]
    return count, sorted(revisions)


_REVISION_SQL: Final = "SELECT version_num FROM alembic_version"


# --- backup -------------------------------------------------------------------------------------


async def execute_backup(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    job_id: UUID,
    backup_type: BackupType,
) -> BackupJob:
    """Run one backup for the ``queued`` row ``job_id`` (the caller holds the backup lock)."""
    log = JobLog(database_secrets(settings))
    job = await load_job(sessions, job_id)
    details: dict[str, Any] = dict(job.details or {}) if job is not None else {}
    await _update(sessions, job_id, status=BackupJobStatus.RUNNING, started_at=utcnow())
    try:
        pgbackrest = PgBackRest(settings)
        log.note(f"{backup_type} backup of stanza {pgbackrest.stanza} (job {job_id})")
        result = await pgbackrest.backup(
            backup_type, str(job_id), log=log, seconds=settings.backup_timeout_seconds
        )
        if result.timed_out:
            raise RunError("timeout", "pgbackrest backup ran out of time")
        if not result.ok:
            raise RunError("backup_failed", "pgbackrest backup failed")
        backups = await pgbackrest.info(log=log)
        mine = [item for item in backups if item.annotation.get(ANNOTATION_KEY) == str(job_id)]
        if not mine:
            raise RunError(
                "backup_not_found", f"pgbackrest info lists no backup annotated with {job_id}"
            )
        info = mine[-1]
        details.update(info.facts())
        log.note(f"backup {info.label} ({info.type})")
        checksum: str | None = None
        try:
            checksum = await pgbackrest.manifest_checksum(info.label, log=log)
        except (PgBackRestError, CommandNotFoundError) as error:
            details["checksum_error"] = "repo_get_failed"
            log.note(f"no checksum: {error}")
        records, revisions = await _live_facts(sessions)
        details["records"] = records
        details["schema_revision"] = revisions
        log.note(f"{records} records, schema revision {', '.join(revisions) or 'none'}")
        return await _finish(
            sessions,
            job_id,
            log,
            details,
            succeeded=True,
            location=pgbackrest.location(info),
            checksum=checksum,
        )
    except asyncio.CancelledError:
        await _record_interrupted(sessions, job_id, log, details)
        raise
    except Exception as error:
        details["error"] = _error_code(error)
        log.note(f"failed: {error}")
        if details["error"] == "internal_error":
            logger.exception("backup_failed", job_id=str(job_id))
        return await _finish(sessions, job_id, log, details, succeeded=False)


def _error_code(error: Exception) -> str:
    if isinstance(error, RunError):
        return error.code
    if isinstance(error, ScratchError):
        return error.code
    if isinstance(error, CommandNotFoundError):
        return "pgbackrest_missing"
    if isinstance(error, PgBackRestError):
        return "pgbackrest_error"
    return "internal_error"


# --- verify -------------------------------------------------------------------------------------


def alembic_heads() -> list[str]:
    """``alembic heads`` of the running code."""
    from alembic.script import ScriptDirectory

    from lae.db.migrate import alembic_config

    return sorted(ScriptDirectory.from_config(alembic_config()).get_heads())


def model_columns() -> dict[str, set[str]]:
    """Every table of ``lae.db.models`` with its column names."""
    return {
        name: {column.name for column in table.columns}
        for name, table in Base.metadata.tables.items()
    }


def schema_difference(
    found: dict[str, set[str]], expected: dict[str, set[str]]
) -> tuple[list[str], list[str]]:
    """``(missing, extra)``: ``table`` or ``table.column`` names, sorted."""
    missing: list[str] = []
    extra: list[str] = []
    for table, columns in sorted(expected.items()):
        if table not in found:
            missing.append(table)
            continue
        missing.extend(f"{table}.{column}" for column in sorted(columns - found[table]))
        extra.extend(f"{table}.{column}" for column in sorted(found[table] - columns))
    extra.extend(
        table for table in sorted(set(found) - set(expected)) if table != "alembic_version"
    )
    return missing, extra


async def _expected_records(sessions: async_sessionmaker[AsyncSession], label: str) -> int | None:
    """The ``records`` count the run that made backup ``label`` recorded, if one did."""
    async with sessions() as session:
        value = await session.scalar(
            select(BackupJob.details["records"].astext)
            .where(
                BackupJob.status == BackupJobStatus.SUCCEEDED,
                BackupJob.details["label"].astext == label,
            )
            .order_by(BackupJob.created_at.desc())
            .limit(1)
        )
    return int(value) if value is not None and value.isdigit() else None


async def inspect_restored(cluster: ScratchCluster) -> dict[str, Any]:
    """``records`` count, ``alembic_version`` and the public schema's columns of the copy."""
    connection = await asyncpg.connect(
        host=str(cluster.socket_dir),
        port=cluster.port,
        user=cluster.user,
        database=cluster.database,
        timeout=CHECK_TIMEOUT_SECONDS,
    )
    try:
        count = await connection.fetchval("SELECT COUNT(*) FROM records")
        revisions = sorted(row[0] for row in await connection.fetch(_REVISION_SQL))
        columns: dict[str, set[str]] = {}
        for row in await connection.fetch(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public'"
        ):
            columns.setdefault(row[0], set()).add(row[1])
    finally:
        await connection.close()
    return {"records": int(count), "revisions": revisions, "columns": columns}


def _database(settings: Settings) -> tuple[str, str]:
    """``(user, database)`` of ``LAE_DATABASE_URL``; the restored copy has both."""
    url = make_url(settings.database_url)
    user = url.username or getpass.getuser()
    return user, url.database or user


async def execute_verify(
    settings: Settings, sessions: async_sessionmaker[AsyncSession], job_id: UUID
) -> BackupJob:
    """Restore the newest backup into a scratch cluster and check it (caller holds the lock)."""
    log = JobLog(database_secrets(settings))
    job = await load_job(sessions, job_id)
    details: dict[str, Any] = dict(job.details or {}) if job is not None else {}
    await _update(sessions, job_id, status=BackupJobStatus.RUNNING, started_at=utcnow())
    cluster: ScratchCluster | None = None
    try:
        pgbackrest = PgBackRest(settings)
        details["port"] = settings.backup_verify_port
        await sweep(settings, stanza=pgbackrest.stanza, log=log)
        backups = [item for item in await pgbackrest.info(log=log) if not item.error]
        if not backups:
            raise RunError("no_backup", f"stanza {pgbackrest.stanza} has no backup to restore")
        info = backups[-1]
        details.update(info.facts())
        details["location"] = pgbackrest.location(info)
        log.note(f"restoring {info.label} ({info.type})")
        user, database = _database(settings)
        cluster = await ScratchCluster.create(
            settings, stanza=pgbackrest.stanza, user=user, database=database, log=log
        )
        restore = await run_command(
            pgbackrest.restore_argv(info.label, cluster.root, cluster.data),
            log=log,
            seconds=settings.backup_verify_timeout_seconds,
        )
        if not restore.ok:
            raise RunError("timeout" if restore.timed_out else "restore_failed", "restore failed")
        await cluster.start(log=log, seconds=settings.backup_verify_timeout_seconds)
        try:
            found = await inspect_restored(cluster)
        except (OSError, asyncpg.PostgresError, TimeoutError) as error:
            raise RunError(
                "check_failed", f"the restored copy could not be read: {error}"
            ) from error
        heads = alembic_heads()
        missing, extra = schema_difference(found["columns"], model_columns())
        expected = await _expected_records(sessions, info.label)
        details.update(
            {
                "restored_records": found["records"],
                "expected_records": expected,
                "records_match": None if expected is None else expected == found["records"],
                "schema_revision": found["revisions"],
                "alembic_heads": heads,
                "revision_matches": found["revisions"] == heads,
                "missing": missing[:MAX_LISTED],
                "extra": extra[:MAX_LISTED],
            }
        )
        log.note(
            f"restored copy: {found['records']} records (the backup's run recorded "
            f"{'nothing' if expected is None else expected}); revision "
            f"{', '.join(found['revisions']) or 'none'}, alembic heads {', '.join(heads)}"
        )
        if found["revisions"] != heads or missing:
            raise RunError(
                "schema_mismatch",
                f"schema differs: revision {found['revisions']} vs heads {heads}, "
                f"{len(missing)} missing tables or columns",
            )
        succeeded = True
    except asyncio.CancelledError:
        if cluster is not None:
            details["cleanup"] = "removed" if await cluster.cleanup(log) else "incomplete"
        await _record_interrupted(sessions, job_id, log, details)
        raise
    except Exception as error:
        details["error"] = _error_code(error)
        log.note(f"failed: {error}")
        if details["error"] == "internal_error":
            logger.exception("verify_failed", job_id=str(job_id))
        succeeded = False
    if cluster is not None:
        if cluster.started and not succeeded:
            cluster.log_server_tail(log)
        cleaned = await cluster.cleanup(log)
        details["cleanup"] = "removed" if cleaned else "incomplete"
        if not cleaned and succeeded:
            details["error"] = "cleanup_incomplete"
            succeeded = False
    else:
        details["cleanup"] = "nothing_created"
    return await _finish(sessions, job_id, log, details, succeeded=succeeded)


# --- starting a run -----------------------------------------------------------------------------


def summary(job: BackupJob) -> dict[str, Any]:
    """The scheduler's ``result`` of a run: the row's id, status and key facts."""
    details = job.details or {}
    return {
        "job_id": str(job.id),
        "status": job.status.value,
        **{
            key: details[key]
            for key in ("label", "error", "records", "restored_records", "records_match")
            if key in details
        },
    }


async def run_backup(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    *,
    kind: BackupJobKind,
    backup_type: BackupType,
    reason: str | None,
    trigger: Trigger,
    actor_id: UUID | None = None,
    operator: str | None = None,
) -> BackupJob:
    """Insert the row (audited unless scheduled) and run the backup; caller holds the lock."""
    details: dict[str, Any] = {"trigger": trigger, "requested_type": backup_type}
    if actor_id is not None:
        details["requested_by"] = str(actor_id)
    if operator is not None:
        details["operator"] = operator
    job = await create_job(
        sessions,
        kind=kind,
        reason=reason,
        details=details,
        actor_id=actor_id,
        audit_action=None if trigger == "schedule" else AUDIT_BACKUP,
    )
    return await execute_backup(settings, sessions, job.id, backup_type)


async def run_verify(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    *,
    reason: str | None,
    trigger: Trigger,
    actor_id: UUID | None = None,
    operator: str | None = None,
) -> BackupJob:
    """Insert the ``verify`` row (audited unless scheduled) and run it; caller holds the lock."""
    details: dict[str, Any] = {"trigger": trigger}
    if actor_id is not None:
        details["requested_by"] = str(actor_id)
    if operator is not None:
        details["operator"] = operator
    job = await create_job(
        sessions,
        kind=BackupJobKind.VERIFY,
        reason=reason,
        details=details,
        actor_id=actor_id,
        audit_action=None if trigger == "schedule" else AUDIT_VERIFY,
    )
    return await execute_verify(settings, sessions, job.id)


# --- scheduled jobs -----------------------------------------------------------------------------


async def _scheduled(ctx: JobContext, backup_type: BackupType | None) -> dict[str, Any]:
    lock = await wait_for_backup_lock(ctx.engine, ctx.should_stop)
    if lock is None:
        return {"skipped": "stopping" if ctx.should_stop() else "busy"}
    async with lock:
        if backup_type is None:
            job = await run_verify(ctx.settings, ctx.sessions, reason=None, trigger="schedule")
        else:
            job = await run_backup(
                ctx.settings,
                ctx.sessions,
                kind=BackupJobKind.SCHEDULED,
                backup_type=backup_type,
                reason=None,
                trigger="schedule",
            )
    if job.status is not BackupJobStatus.SUCCEEDED:
        raise RunError(
            str((job.details or {}).get("error", "failed")), f"backup job {job.id} failed"
        )
    return summary(job)


async def scheduled_incremental(ctx: JobContext) -> dict[str, Any]:
    """``backup_incremental``: the daily incremental backup."""
    return await _scheduled(ctx, "incr")


async def scheduled_full(ctx: JobContext) -> dict[str, Any]:
    """``backup_full``: the weekly full backup."""
    return await _scheduled(ctx, "full")


async def scheduled_verify(ctx: JobContext) -> dict[str, Any]:
    """``backup_verify``: the weekly restore of the newest backup into a scratch cluster."""
    return await _scheduled(ctx, None)
