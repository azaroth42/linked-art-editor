"""Step 2.17 hooks in existing jobs: ``lae labels relabel`` audits; the reaper pauses."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from uuid_utils.compat import uuid7

from lae.db.models import AdminAuditEntry
from lae.labels.relabel import AUDIT_ACTION
from lae.scheduler import reaper
from lae.scheduler.jobs import JobContext
from tests.labels.relabel_support import run
from tests.ops.support import reset_settings, set_setting


async def relabel_rows(engine: AsyncEngine, actor: object) -> list[AdminAuditEntry]:
    async with AsyncSession(engine) as session:
        return list(
            (
                await session.scalars(
                    select(AdminAuditEntry)
                    .where(AdminAuditEntry.action == AUDIT_ACTION)
                    .where(AdminAuditEntry.actor_id == actor)
                )
            ).all()
        )


async def test_a_relabel_run_writes_one_audit_row_and_a_dry_run_none(
    db_url: str, db_engine: AsyncEngine
) -> None:
    actor = uuid7()
    await run(db_url, "fr", dry_run=True, actor_id=actor)
    assert await relabel_rows(db_engine, actor) == []
    summary = await run(db_url, "fr", actor_id=actor)
    [row] = await relabel_rows(db_engine, actor)
    assert row.action == "labels.relabel"
    assert row.target == "fr"
    assert row.after is not None
    assert row.after["changed_total"] == summary["changed_total"]
    assert "operator" in row.after
    await run(db_url, "en", actor_id=actor)  # back to the default language


@pytest.fixture
async def settings_reset(db_engine: AsyncEngine) -> AsyncIterator[None]:
    yield
    await reset_settings(db_engine)


@pytest.mark.usefixtures("settings_reset")
async def test_the_reaper_does_not_run_in_maintenance(db_url: str, db_engine: AsyncEngine) -> None:
    from lae.settings import Settings

    await set_setting(db_engine, "maintenance_mode", True)

    async def no_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the reaper must not call crdt-ws in maintenance")

    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    async with httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as http:
        ctx = JobContext(
            settings=Settings(database_url=db_url),
            engine=db_engine,
            sessions=sessions,
            http=http,
        )
        assert await reaper.run(ctx) == {"skipped": "maintenance"}
