"""``system_settings`` through ``SettingsStore`` and the append-only ``admin_audit_log`` (2.17)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import asyncpg
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from uuid_utils.compat import uuid7

from lae.admin.audit import write_admin_audit
from lae.db.models import AdminAuditEntry
from lae.settings import Settings
from lae.settings_store import (
    INVALID_VALUE,
    SPECS,
    UNKNOWN_SETTING,
    VERSION_CONFLICT,
    SettingError,
    SettingsStore,
    SettingValue,
)
from tests.ops.support import reset_settings


@pytest.fixture
async def store(db_engine: AsyncEngine) -> AsyncIterator[SettingsStore]:
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    yield SettingsStore(sessions, Settings(draft_ttl_days=45, egress_deny=["env.example"]))
    await reset_settings(db_engine)


async def test_defaults_come_from_the_environment_until_a_row_exists(
    store: SettingsStore,
) -> None:
    values = await store.values(fresh=True)
    assert list(values) == list(SPECS)
    assert values["draft_ttl_days"].value == 45
    assert values["draft_ttl_days"].version == 0
    assert values["draft_ttl_days"].is_default
    assert await store.egress_deny() == ["env.example"]
    assert await store.maintenance_mode() is False
    assert await store.maintenance_banner() == {}


async def test_set_bumps_the_version_and_audits(
    store: SettingsStore, db_engine: AsyncEngine
) -> None:
    actor = uuid7()
    first = await store.set("draft_ttl_days", 10, actor, expected_version=0)
    second = await store.set("draft_ttl_days", 12, actor, expected_version=1)
    assert (first.version, second.version) == (1, 2)
    assert second.updated_by == actor and second.updated_at is not None
    assert await store.draft_ttl_days() == 12  # the writer's own cache was dropped
    with pytest.raises(SettingError) as conflict:
        await store.set("draft_ttl_days", 99, actor, expected_version=1)
    assert (conflict.value.code, conflict.value.params) == (
        VERSION_CONFLICT,
        {"key": "draft_ttl_days", "version": 2},
    )
    async with AsyncSession(db_engine) as session:
        rows = (
            await session.scalars(
                select(AdminAuditEntry)
                .where(AdminAuditEntry.action == "settings.update")
                .where(AdminAuditEntry.actor_id == actor)
                .order_by(AdminAuditEntry.id)
            )
        ).all()
    assert [(row.before, row.after) for row in rows] == [
        ({"value": 45, "version": 0}, {"value": 10, "version": 1}),
        ({"value": 10, "version": 1}, {"value": 12, "version": 2}),
    ]


async def test_banner_tags_are_normalised(store: SettingsStore) -> None:
    written = await store.set("maintenance_banner", {"EN-gb": "Back soon", "fr": "Bientôt"}, None)
    assert written.value == {"en-GB": "Back soon", "fr": "Bientôt"}


async def test_unknown_and_invalid(store: SettingsStore) -> None:
    with pytest.raises(SettingError) as unknown:
        await store.set("nope", 1, None)
    assert unknown.value.code == UNKNOWN_SETTING
    with pytest.raises(SettingError) as invalid:
        await store.set("qlever_rebuild_threshold", -1, None)
    assert invalid.value.code == INVALID_VALUE


async def test_concurrent_first_writes_conflict_instead_of_both_winning(
    store: SettingsStore,
) -> None:
    results = await asyncio.gather(
        *(
            store.set("sparql_public_rate_limit", 10 + n, None, expected_version=0)
            for n in range(4)
        ),
        return_exceptions=True,
    )
    winners = [r for r in results if not isinstance(r, BaseException)]
    losers = [r for r in results if isinstance(r, SettingError)]
    assert len(winners) == 1 and len(losers) == 3
    assert all(loser.code == VERSION_CONFLICT for loser in losers)


async def test_the_cache_serves_reads_until_it_expires_or_is_dropped(
    db_engine: AsyncEngine,
) -> None:
    now = [0.0]
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    reader = SettingsStore(sessions, Settings(), clock=lambda: now[0])
    writer = SettingsStore(sessions, Settings())
    try:
        assert await reader.maintenance_mode() is False
        await writer.set("maintenance_mode", True, None)
        assert await reader.maintenance_mode() is False  # another process's cache
        assert await reader.maintenance_mode(fresh=True) is True
        await writer.set("maintenance_mode", False, None)
        now[0] += 0.5
        assert await reader.maintenance_mode() is True
        now[0] += 0.6  # past CACHE_SECONDS
        assert await reader.maintenance_mode() is False
        await writer.set("maintenance_mode", True, None)
        reader.invalidate()  # what crdt-ws does on api's broadcast
        assert await reader.maintenance_mode() is True
    finally:
        await reset_settings(db_engine)


async def test_a_bad_row_falls_back_to_the_default(db_engine: AsyncEngine) -> None:
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    store = SettingsStore(sessions, Settings())
    try:
        async with AsyncSession(db_engine) as session, session.begin():
            await session.execute(
                text(
                    "INSERT INTO system_settings (key, value) VALUES "
                    "('maintenance_mode', '\"yes\"'), ('from_a_later_release', '1')"
                )
            )
        values = await store.values(fresh=True)
        assert values["maintenance_mode"].value is False
        assert "from_a_later_release" not in values
        # Found in review: the bad row was reported with version 0, which ``set`` then refused
        # for ever (the row has version 1): only SQL could repair the setting.
        assert values["maintenance_mode"].version == 1
        written = await store.set("maintenance_mode", True, None, expected_version=1)
        assert (written.value, written.version) == (True, 2)
    finally:
        await reset_settings(db_engine)


async def test_a_read_that_began_before_the_snapshot_was_dropped_is_not_kept(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Found in review: a read under way while another task wrote (or crdt-ws got the
    # broadcast) stored its older answer after ``invalidate``: the process then served the
    # old value for another CACHE_SECONDS, although "a write is visible at once".
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    store = SettingsStore(sessions, Settings(), cache_seconds=60.0)
    reading = asyncio.Event()
    go_on = asyncio.Event()
    real_read = store.read

    async def slow_read(session: AsyncSession) -> dict[str, SettingValue]:
        values = await real_read(session)
        reading.set()
        await go_on.wait()
        return values

    try:
        monkeypatch.setattr(store, "read", slow_read)
        early = asyncio.create_task(store.values())
        await asyncio.wait_for(reading.wait(), 5)
        monkeypatch.setattr(store, "read", real_read)
        writer = SettingsStore(sessions, Settings())
        await writer.set("maintenance_mode", True, None)
        store.invalidate()  # the broadcast, or this process's own write
        go_on.set()
        assert (await early)["maintenance_mode"].value is False  # read before the write
        assert await store.maintenance_mode() is True  # not served from that read
        assert await store.maintenance_mode() is True  # and now cached
    finally:
        await reset_settings(db_engine)


# --- admin_audit_log is append-only -------------------------------------------------------------


async def a_row(engine: AsyncEngine) -> int:
    async with AsyncSession(engine) as session, session.begin():
        await write_admin_audit(
            session, actor_id=None, action="test.append_only", target="t", after={"n": 1}
        )
        row_id = await session.scalar(
            select(AdminAuditEntry.id).order_by(AdminAuditEntry.id.desc()).limit(1)
        )
    assert row_id is not None
    return int(row_id)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE admin_audit_log SET action = 'forged' WHERE id = :id",
        "DELETE FROM admin_audit_log WHERE id = :id",
        "TRUNCATE admin_audit_log",
    ],
)
async def test_the_audit_log_refuses_update_delete_and_truncate(
    db_engine: AsyncEngine, statement: str
) -> None:
    row_id = await a_row(db_engine)
    with pytest.raises(DBAPIError) as refused:
        async with AsyncSession(db_engine) as session, session.begin():
            await session.execute(text(statement), {"id": row_id})
    cause = refused.value.orig.__cause__  # type: ignore[union-attr]
    assert isinstance(cause, asyncpg.exceptions.InsufficientPrivilegeError)
    async with AsyncSession(db_engine) as session:
        row = await session.get(AdminAuditEntry, row_id)
    assert row is not None and row.action == "test.append_only"


async def test_the_application_role_has_no_update_or_delete_grant(db_engine: AsyncEngine) -> None:
    async with AsyncSession(db_engine) as session:
        privileges = set(
            (
                await session.scalars(
                    text(
                        "SELECT privilege_type FROM information_schema.role_table_grants "
                        "WHERE table_name = 'admin_audit_log' AND grantee IN "
                        "(current_user, 'PUBLIC')"
                    )
                )
            ).all()
        )
    assert {"UPDATE", "DELETE", "TRUNCATE"}.isdisjoint(privileges)
    assert {"INSERT", "SELECT"} <= privileges
