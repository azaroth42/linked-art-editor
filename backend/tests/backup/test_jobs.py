"""Backup and verify runs against the fake ``pgbackrest`` (Step 2.19).

The backup tests check the row's transitions and facts, the checksum, the redaction of secrets
and every failure path. The verify tests restore ``template_cluster`` into a real scratch
cluster (``initdb``, ``pg_ctl``), query it, and check that the cluster is stopped and its
directory removed after success, failure and cancellation, and that a busy port is refused
before anything is created.
"""

from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.backup import jobs
from lae.backup.scratch import MARKER, PREFIX
from lae.db.models import BackupJob, BackupJobKind, BackupJobStatus, Record
from lae.scheduler.jobs import JobContext, run_job
from tests.backup.conftest import (
    SECRET_ECHO,
    STANZA,
    TEMPLATE_RECORDS,
    Fake,
    backup_settings,
)
from tests.ops.support import reset_settings, set_setting


def sessions_of(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def record_count(engine: AsyncEngine) -> int:
    async with AsyncSession(engine) as session:
        return int(await session.scalar(select(func.count()).select_from(Record)) or 0)


async def backup(
    settings: Any, engine: AsyncEngine, backup_type: Any = "incr", **kwargs: Any
) -> BackupJob:
    return await jobs.run_backup(
        settings,
        sessions_of(engine),
        kind=BackupJobKind.ON_DEMAND,
        backup_type=backup_type,
        reason="test",
        trigger="cli",
        **kwargs,
    )


def scratch_entries(base: Path) -> list[Path]:
    return sorted(base.glob(PREFIX + "*")) if base.exists() else []


# --- backup -------------------------------------------------------------------------------------


async def test_a_backup_records_its_label_checksum_and_counts(
    db_url: str, db_engine: AsyncEngine, fake: Fake, scratch_base: Path
) -> None:
    settings = backup_settings(db_url, scratch_base)
    job = await backup(settings, db_engine, "incr", operator="tester")
    assert job.status is BackupJobStatus.SUCCEEDED, job.log
    assert job.kind is BackupJobKind.ON_DEMAND
    assert job.started_at is not None and job.finished_at is not None
    assert job.finished_at >= job.started_at
    [made] = fake.backups()
    details = job.details or {}
    # The fake (like pgBackRest) makes the first incremental a full one.
    assert details["requested_type"] == "incr"
    assert (details["label"], details["backup_type"]) == (made["label"], "full")
    assert made["annotation"] == {"lae-job": str(job.id)}
    assert job.location == f"repo1:{STANZA}/{made['label']}"
    assert job.checksum is not None and job.checksum.startswith("sha256:")
    assert len(job.checksum) == len("sha256:") + 64
    assert details["records"] == await record_count(db_engine)
    assert details["schema_revision"] == jobs.alembic_heads()
    assert details["operator"] == "tester"
    assert "backup command end: completed successfully" in (job.log or "")
    backup_call = next(call for call in fake.calls() if call[-1] == "backup")
    assert f"--stanza={STANZA}" in backup_call and "--type=incr" in backup_call

    second = await backup(settings, db_engine, "incr")
    assert (second.details or {})["backup_type"] == "incr"
    assert second.checksum != job.checksum


async def test_the_log_never_holds_a_secret(
    db_url: str,
    db_engine: AsyncEngine,
    fake: Fake,
    scratch_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAKE_PGBACKREST_ECHO", SECRET_ECHO)
    job = await backup(backup_settings(db_url, scratch_base), db_engine, "full")
    assert job.status is BackupJobStatus.SUCCEEDED
    assert job.log is not None
    assert SECRET_ECHO not in job.log
    assert "<redacted>" in job.log
    assert SECRET_ECHO not in json.dumps(job.details)


@pytest.mark.parametrize(
    ("fail", "code"),
    [("backup", "backup_failed"), ("info", "pgbackrest_error")],
)
async def test_a_failing_pgbackrest_fails_the_job(
    db_url: str,
    db_engine: AsyncEngine,
    fake: Fake,
    scratch_base: Path,
    monkeypatch: pytest.MonkeyPatch,
    fail: str,
    code: str,
) -> None:
    monkeypatch.setenv("FAKE_PGBACKREST_FAIL", fail)
    job = await backup(backup_settings(db_url, scratch_base), db_engine)
    assert job.status is BackupJobStatus.FAILED
    assert (job.details or {})["error"] == code
    assert job.finished_at is not None
    assert "simulated" in (job.log or "")
    assert job.location is None and job.checksum is None


async def test_a_failing_manifest_read_leaves_the_checksum_empty(
    db_url: str,
    db_engine: AsyncEngine,
    fake: Fake,
    scratch_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAKE_PGBACKREST_FAIL", "repo-get")
    job = await backup(backup_settings(db_url, scratch_base), db_engine)
    assert job.status is BackupJobStatus.SUCCEEDED
    assert job.checksum is None
    assert (job.details or {})["checksum_error"] == "repo_get_failed"


async def test_a_missing_pgbackrest_fails_the_job(
    db_url: str, db_engine: AsyncEngine, scratch_base: Path
) -> None:
    settings = backup_settings(db_url, scratch_base, backup_command="/nonexistent/pgbackrest")
    job = await backup(settings, db_engine)
    assert job.status is BackupJobStatus.FAILED
    assert (job.details or {})["error"] == "pgbackrest_missing"


async def test_a_backup_past_its_deadline_fails(
    db_url: str,
    db_engine: AsyncEngine,
    fake: Fake,
    scratch_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAKE_PGBACKREST_SLEEP", "backup:30")
    settings = backup_settings(db_url, scratch_base)
    object.__setattr__(settings, "backup_timeout_seconds", 1)
    job = await backup(settings, db_engine)
    assert job.status is BackupJobStatus.FAILED
    assert (job.details or {})["error"] == "timeout"


async def test_a_cancelled_backup_is_recorded_interrupted(
    db_url: str,
    db_engine: AsyncEngine,
    fake: Fake,
    scratch_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAKE_PGBACKREST_SLEEP", "backup:30")
    sessions = sessions_of(db_engine)
    job = await jobs.create_job(
        sessions, kind=BackupJobKind.ON_DEMAND, reason="cancel me", details={}
    )
    task = asyncio.create_task(
        jobs.execute_backup(backup_settings(db_url, scratch_base), sessions, job.id, "full")
    )
    await wait_for(lambda: any(call[-1] == "backup" for call in fake.calls()))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    row = await jobs.load_job(sessions, job.id)
    assert row is not None
    assert row.status is BackupJobStatus.FAILED
    assert (row.details or {})["error"] == "interrupted"


async def test_backups_run_in_maintenance_mode(
    db_url: str, db_engine: AsyncEngine, fake: Fake, scratch_base: Path
) -> None:
    await set_setting(db_engine, "maintenance_mode", True)
    try:
        job = await backup(backup_settings(db_url, scratch_base), db_engine)
    finally:
        await reset_settings(db_engine)
    assert job.status is BackupJobStatus.SUCCEEDED


async def test_the_scheduled_job_writes_a_row_and_its_result(
    db_url: str, db_engine: AsyncEngine, fake: Fake, scratch_base: Path
) -> None:
    settings = backup_settings(db_url, scratch_base)
    [incremental] = [
        job for job in jobs.scheduler_jobs(settings) if job.name == jobs.INCREMENTAL_JOB
    ]
    async with httpx.AsyncClient() as http:
        ctx = JobContext(
            settings=settings, engine=db_engine, sessions=sessions_of(db_engine), http=http
        )
        state = await run_job(incremental, ctx)
    assert state is not None and state.last_status == "ok", state
    assert state.result is not None
    row = await jobs.load_job(sessions_of(db_engine), UUID(state.result["job_id"]))
    assert row is not None
    assert row.kind is BackupJobKind.SCHEDULED
    assert row.status is BackupJobStatus.SUCCEEDED
    assert (row.details or {})["trigger"] == "schedule"


async def test_a_held_lock_skips_the_scheduled_job(
    db_url: str, db_engine: AsyncEngine, fake: Fake, scratch_base: Path
) -> None:
    lock = await jobs.try_backup_lock(db_engine)
    assert lock is not None
    try:
        assert await jobs.try_backup_lock(db_engine) is None
        stack = await jobs.wait_for_backup_lock(
            db_engine, lambda: False, wait_seconds=0.2, poll_seconds=0.05
        )
        assert stack is None
    finally:
        await lock.aclose()
    again = await jobs.try_backup_lock(db_engine)
    assert again is not None
    await again.aclose()


# --- verify -------------------------------------------------------------------------------------


async def wait_for(condition: Any, seconds: float = 30.0) -> None:
    for _ in range(int(seconds / 0.05)):
        if condition():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met in time")


async def verify(settings: Any, engine: AsyncEngine) -> BackupJob:
    return await jobs.run_verify(settings, sessions_of(engine), reason="test", trigger="cli")


@pytest.fixture
def restorable(fake: Fake, template_cluster: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    """The fake's restore copies the template cluster."""
    monkeypatch.setenv("FAKE_PGBACKREST_TEMPLATE", str(template_cluster))
    return fake


async def test_verify_restores_checks_and_removes_the_scratch_cluster(
    db_url: str, db_engine: AsyncEngine, restorable: Fake, scratch_base: Path
) -> None:
    label = "20261206-010000F"
    restorable.seed(label)
    # The run that made the backup recorded the template's count.
    async with sessions_of(db_engine)() as session, session.begin():
        session.add(
            BackupJob(
                kind=BackupJobKind.SCHEDULED,
                status=BackupJobStatus.SUCCEEDED,
                details={"label": label, "records": TEMPLATE_RECORDS},
            )
        )
    settings = backup_settings(db_url, scratch_base)
    job = await verify(settings, db_engine)
    details = job.details or {}
    assert job.status is BackupJobStatus.SUCCEEDED, job.log
    assert job.kind is BackupJobKind.VERIFY
    assert details["label"] == label
    assert details["restored_records"] == TEMPLATE_RECORDS
    assert details["expected_records"] == TEMPLATE_RECORDS
    assert details["records_match"] is True
    assert details["schema_revision"] == details["alembic_heads"] == jobs.alembic_heads()
    assert details["revision_matches"] is True
    assert details["missing"] == []
    assert details["cleanup"] == "removed"
    assert details["port"] == settings.backup_verify_port
    assert scratch_entries(scratch_base) == []
    restore_call = next(call for call in restorable.calls() if call[-1] == "restore")
    [target] = [arg for arg in restore_call if arg.startswith("--pg1-path=")]
    assert target.startswith(f"--pg1-path={scratch_base}/{PREFIX}")
    assert "--archive-mode=off" in restore_call and f"--set={label}" in restore_call
    assert "scratch server stopped" in (job.log or "")


async def test_verify_takes_the_newest_backup_without_an_error(
    db_url: str, db_engine: AsyncEngine, restorable: Fake, scratch_base: Path
) -> None:
    restorable.seed("20261129-010000F")
    restorable.seed("20261206-010000F", error=True)
    job = await verify(backup_settings(db_url, scratch_base), db_engine)
    assert job.status is BackupJobStatus.SUCCEEDED, job.log
    assert (job.details or {})["label"] == "20261129-010000F"
    assert (job.details or {})["records_match"] is None  # no run of ours recorded a count


async def test_verify_refuses_a_port_in_use_and_creates_nothing(
    db_url: str, db_engine: AsyncEngine, restorable: Fake, scratch_base: Path
) -> None:
    restorable.seed("20261206-010000F")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        job = await verify(
            backup_settings(db_url, scratch_base, backup_verify_port=port), db_engine
        )
    assert job.status is BackupJobStatus.FAILED
    assert (job.details or {})["error"] == "port_in_use"
    assert (job.details or {})["cleanup"] == "nothing_created"
    assert scratch_entries(scratch_base) == []
    assert not any(call[-1] == "restore" for call in restorable.calls())


async def test_verify_without_a_backup_fails(
    db_url: str, db_engine: AsyncEngine, restorable: Fake, scratch_base: Path
) -> None:
    job = await verify(backup_settings(db_url, scratch_base), db_engine)
    assert job.status is BackupJobStatus.FAILED
    assert (job.details or {})["error"] == "no_backup"


async def test_a_failed_restore_still_removes_the_scratch_cluster(
    db_url: str,
    db_engine: AsyncEngine,
    restorable: Fake,
    scratch_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    restorable.seed("20261206-010000F")
    monkeypatch.setenv("FAKE_PGBACKREST_FAIL", "restore")
    job = await verify(backup_settings(db_url, scratch_base), db_engine)
    assert job.status is BackupJobStatus.FAILED
    assert (job.details or {})["error"] == "restore_failed"
    assert (job.details or {})["cleanup"] == "removed"
    assert scratch_entries(scratch_base) == []


async def test_a_restore_that_does_not_start_is_cleaned_up(
    db_url: str,
    db_engine: AsyncEngine,
    fake: Fake,
    scratch_base: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "PG_VERSION").write_text("7\n")  # not a cluster this server can start
    monkeypatch.setenv("FAKE_PGBACKREST_TEMPLATE", str(broken))
    fake.seed("20261206-010000F")
    job = await verify(backup_settings(db_url, scratch_base), db_engine)
    assert job.status is BackupJobStatus.FAILED
    assert (job.details or {})["error"] == "start_failed"
    assert (job.details or {})["cleanup"] == "removed"
    assert scratch_entries(scratch_base) == []


async def test_a_schema_mismatch_fails_and_cleans_up(
    db_url: str,
    db_engine: AsyncEngine,
    restorable: Fake,
    scratch_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    restorable.seed("20261206-010000F")
    monkeypatch.setattr(jobs, "alembic_heads", lambda: ["9999"])
    job = await verify(backup_settings(db_url, scratch_base), db_engine)
    assert job.status is BackupJobStatus.FAILED
    assert (job.details or {})["error"] == "schema_mismatch"
    assert (job.details or {})["revision_matches"] is False
    assert (job.details or {})["cleanup"] == "removed"
    assert scratch_entries(scratch_base) == []


async def test_a_verify_cancelled_while_its_cluster_runs_stops_and_removes_it(
    db_url: str,
    db_engine: AsyncEngine,
    restorable: Fake,
    scratch_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    restorable.seed("20261206-010000F")
    running = asyncio.Event()

    async def hang(cluster: Any) -> dict[str, Any]:
        assert (cluster.data / "postmaster.pid").exists()
        running.set()
        await asyncio.sleep(3600)
        raise AssertionError("not reached")

    monkeypatch.setattr(jobs, "inspect_restored", hang)
    sessions = sessions_of(db_engine)
    job = await jobs.create_job(sessions, kind=BackupJobKind.VERIFY, reason="cancel", details={})
    task = asyncio.create_task(
        jobs.execute_verify(backup_settings(db_url, scratch_base), sessions, job.id)
    )
    await asyncio.wait_for(running.wait(), 60)
    [root] = scratch_entries(scratch_base)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not root.exists()
    row = await jobs.load_job(sessions, job.id)
    assert row is not None
    assert row.status is BackupJobStatus.FAILED
    assert (row.details or {})["error"] == "interrupted"
    assert (row.details or {})["cleanup"] == "removed"


async def test_verify_sweeps_clusters_a_killed_run_left_behind(
    db_url: str, db_engine: AsyncEngine, restorable: Fake, scratch_base: Path
) -> None:
    restorable.seed("20261206-010000F")
    ours = scratch_base / f"{PREFIX}leftover"
    (ours / "data").mkdir(parents=True)
    (ours / MARKER).write_text(json.dumps({"stanza": STANZA}))
    other_stanza = scratch_base / f"{PREFIX}other"
    other_stanza.mkdir()
    (other_stanza / MARKER).write_text(json.dumps({"stanza": "someone-else"}))
    unmarked = scratch_base / f"{PREFIX}unmarked"
    unmarked.mkdir()
    job = await verify(backup_settings(db_url, scratch_base), db_engine)
    assert job.status is BackupJobStatus.SUCCEEDED, job.log
    assert not ours.exists()
    assert other_stanza.exists() and unmarked.exists()
    assert "left behind by an earlier run" in (job.log or "")
