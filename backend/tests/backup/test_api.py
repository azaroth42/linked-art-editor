"""``/api/admin/backups`` (Step 2.19): ``manage_backups``, audited requests, the lock, the list."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.api.backups import BACKUPS_STATE
from lae.backup import jobs
from lae.backup.runner import BackupRunner
from lae.db.models import AdminAuditEntry, BackupJob
from lae.ops import errors
from tests.api.conftest import auth_headers
from tests.auth.conftest import Served, serve_app
from tests.backup.conftest import Fake, backup_settings
from tests.ops.support import reset_settings, set_setting


def backup_overrides(db_url: str, scratch: Path) -> dict[str, Any]:
    settings = backup_settings(db_url, scratch)
    return {
        key: getattr(settings, key)
        for key in (
            "backup_stanza",
            "backup_command",
            "backup_scratch_dir",
            "backup_verify_port",
            "backup_verify_timeout_seconds",
        )
    }


@pytest.fixture
async def served(db_url: str, fake: Fake, scratch_base: Path) -> AsyncIterator[Served]:
    async with serve_app(db_url, **backup_overrides(db_url, scratch_base)) as running:
        yield running


def runner_of(served: Served) -> BackupRunner:
    runner: BackupRunner = getattr(served.app.state, BACKUPS_STATE)
    return runner


async def backup_admin(engine: AsyncEngine) -> dict[str, str]:
    return await auth_headers(engine, "System Admin", "manage_backups")


async def audit(engine: AsyncEngine, action: str, target: str) -> list[AdminAuditEntry]:
    async with AsyncSession(engine) as session:
        rows = await session.scalars(
            select(AdminAuditEntry).where(
                AdminAuditEntry.action == action, AdminAuditEntry.target == target
            )
        )
        return list(rows.all())


CALLS = [
    ("GET", "/api/admin/backups", None),
    ("GET", f"/api/admin/backups/{uuid7()}", None),
    ("POST", "/api/admin/backups", {"reason": "before the upgrade"}),
    ("POST", "/api/admin/backups/verify", {"reason": "weekly check"}),
]


async def test_backup_endpoints_need_manage_backups(served: Served, db_engine: AsyncEngine) -> None:
    editor = await auth_headers(db_engine, "Editor")
    system_only = await auth_headers(db_engine, "System Admin", "manage_system")
    for method, path, body in CALLS:
        unsigned = await served.client.request(method, path, json=body)
        assert unsigned.status_code == 401, path
        for headers in (editor, system_only):
            refused = await served.client.request(method, path, json=body, headers=headers)
            assert (refused.status_code, refused.json()["code"]) == (403, "LAE-AUTH-001"), path


async def test_an_on_demand_backup_is_audited_listed_and_finishes(
    served: Served, db_engine: AsyncEngine, fake: Fake
) -> None:
    headers = await backup_admin(db_engine)
    started = await served.client.post(
        "/api/admin/backups",
        json={"reason": "  before the upgrade  ", "type": "full"},
        headers=headers,
    )
    assert started.status_code == 202, started.text
    body = started.json()
    assert (body["kind"], body["status"], body["reason"]) == (
        "on_demand",
        "queued",
        "before the upgrade",
    )
    assert body["details"]["requested_type"] == "full"
    [entry] = await audit(db_engine, jobs.AUDIT_BACKUP, body["id"])
    assert entry.after is not None and entry.after["reason"] == "before the upgrade"
    assert str(entry.actor_id) == body["details"]["requested_by"]

    await runner_of(served).wait()
    one = await served.client.get(f"/api/admin/backups/{body['id']}", headers=headers)
    assert one.status_code == 200, one.text
    finished = one.json()
    assert finished["status"] == "succeeded", finished["log"]
    assert finished["checksum"].startswith("sha256:")
    assert finished["location"].startswith("repo1:")
    assert "backup command end" in finished["log"]

    listed = await served.client.get("/api/admin/backups", headers=headers)
    assert listed.status_code == 200
    data = listed.json()
    assert data["configured"] is True and data["running_here"] is False
    assert data["jobs"][0]["id"] == body["id"]
    assert "log" not in data["jobs"][0]


async def test_a_verify_request_is_audited(
    served: Served, db_engine: AsyncEngine, fake: Fake
) -> None:
    headers = await backup_admin(db_engine)
    started = await served.client.post(
        "/api/admin/backups/verify", json={"reason": "weekly check"}, headers=headers
    )
    assert started.status_code == 202, started.text
    body = started.json()
    assert body["kind"] == "verify"
    assert len(await audit(db_engine, jobs.AUDIT_VERIFY, body["id"])) == 1
    await runner_of(served).wait()
    finished = (await served.client.get(f"/api/admin/backups/{body['id']}", headers=headers)).json()
    # The fake repository is empty: the run fails with a code the page translates.
    assert (finished["status"], finished["details"]["error"]) == ("failed", "no_backup")


async def test_a_running_backup_refuses_another(served: Served, db_engine: AsyncEngine) -> None:
    headers = await backup_admin(db_engine)
    lock = await jobs.try_backup_lock(db_engine)
    assert lock is not None
    try:
        for path in ("/api/admin/backups", "/api/admin/backups/verify"):
            refused = await served.client.post(path, json={"reason": "again"}, headers=headers)
            assert (refused.status_code, refused.json()["code"]) == (409, errors.BACKUP_RUNNING)
    finally:
        await lock.aclose()


async def test_a_reason_is_required(served: Served, db_engine: AsyncEngine) -> None:
    headers = await backup_admin(db_engine)
    for body in ({}, {"reason": ""}, {"reason": "   "}, {"reason": "x", "type": "weekly"}):
        refused = await served.client.post("/api/admin/backups", json=body, headers=headers)
        assert refused.status_code == 422, body


async def test_backups_are_allowed_in_maintenance_mode(
    served: Served, db_engine: AsyncEngine, fake: Fake
) -> None:
    headers = await backup_admin(db_engine)
    await set_setting(db_engine, "maintenance_mode", True)
    try:
        started = await served.client.post(
            "/api/admin/backups", json={"reason": "before maintenance"}, headers=headers
        )
        assert started.status_code == 202, started.text
        await runner_of(served).wait()
    finally:
        await reset_settings(db_engine)


async def test_an_unknown_job_is_404(served: Served, db_engine: AsyncEngine) -> None:
    headers = await backup_admin(db_engine)
    missing = uuid7()
    answer = await served.client.get(f"/api/admin/backups/{missing}", headers=headers)
    assert (answer.status_code, answer.json()["code"]) == (404, errors.BACKUP_JOB_NOT_FOUND)
    assert answer.json()["params"] == {"id": str(missing)}


async def test_backups_not_configured(db_url: str, db_engine: AsyncEngine) -> None:
    async with serve_app(db_url, backup_stanza=None) as served:
        headers = await backup_admin(db_engine)
        listed = await served.client.get("/api/admin/backups", headers=headers)
        assert listed.json()["configured"] is False
        refused = await served.client.post(
            "/api/admin/backups", json={"reason": "now"}, headers=headers
        )
        assert (refused.status_code, refused.json()["code"]) == (409, errors.BACKUPS_NOT_CONFIGURED)


async def test_stopping_the_api_interrupts_a_running_backup(
    db_url: str,
    db_engine: AsyncEngine,
    fake: Fake,
    scratch_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAKE_PGBACKREST_SLEEP", "backup:60")
    headers = await backup_admin(db_engine)
    async with serve_app(db_url, **backup_overrides(db_url, scratch_base)) as served:
        started = await served.client.post(
            "/api/admin/backups", json={"reason": "r"}, headers=headers
        )
        assert started.status_code == 202
        job_id = UUID(started.json()["id"])
        for _ in range(200):
            if any(call[-1] == "backup" for call in fake.calls()):
                break
            await asyncio.sleep(0.05)
    async with AsyncSession(db_engine) as session:
        row = await session.get(BackupJob, job_id)
    assert row is not None
    assert row.status.value == "failed"
    assert (row.details or {})["error"] == "interrupted"
