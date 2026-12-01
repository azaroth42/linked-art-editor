"""Migration checks: single head, models match the migrations, lz4, NOTIFY, round trip."""

import asyncio
from datetime import UTC, datetime

import asyncpg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.cli import main
from lae.db.migrate import alembic_config, downgrade, upgrade
from lae.db.models import Base
from lae.settings import get_settings

CORE_TABLES = {
    "records",
    "record_revisions",
    "entity_labels",
    "crdt_drafts",
    "crdt_updates",
    "outbox_events",
    "sync_state",
    "users",
    "roles",
    "user_roles",
    "api_tokens",
    "record_aliases",
    "qa_findings",
}
CORE_ENUMS = {
    "records_status",
    "entity_labels_status",
    "outbox_events_kind",
    "outbox_events_status",
    "users_kind",
    "qa_findings_severity",
    "qa_findings_status",
}


def asyncpg_dsn(database_url: str) -> str:
    return make_url(database_url).set(drivername="postgresql").render_as_string(False)


def test_migrations_have_a_single_head() -> None:
    heads = ScriptDirectory.from_config(alembic_config()).get_heads()
    assert len(heads) == 1, f"several Alembic heads {heads}: rebase (docs/agent-workflow.md §4)"


async def test_models_match_migrations(db_engine: AsyncEngine) -> None:
    def diff(connection: Connection) -> list[object]:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        return list(compare_metadata(context, Base.metadata))

    async with db_engine.connect() as connection:
        assert await connection.run_sync(diff) == []


async def test_records_data_uses_lz4(db_session: AsyncSession) -> None:
    compression = await db_session.scalar(
        text(
            "SELECT attcompression::text FROM pg_attribute "
            "WHERE attrelid = 'records'::regclass AND attname = 'data'"
        )
    )
    assert compression == "l"


async def test_outbox_insert_notifies_with_the_event_id(db_url: str) -> None:
    dsn = asyncpg_dsn(db_url)
    received: asyncio.Queue[str] = asyncio.Queue()
    listener = await asyncpg.connect(dsn)
    writer = await asyncpg.connect(dsn)
    try:
        await listener.add_listener("outbox", lambda *args: received.put_nowait(args[3]))
        async with writer.transaction():
            event_id = await writer.fetchval(
                "INSERT INTO outbox_events (kind, record_id) VALUES ('publish', $1) RETURNING id",
                uuid7(),
            )
        assert await asyncio.wait_for(received.get(), timeout=5) == str(event_id)
    finally:
        await writer.execute("DELETE FROM outbox_events")
        await writer.close()
        await listener.close()


async def _schema_objects(database_url: str) -> tuple[set[str], set[str]]:
    connection = await asyncpg.connect(asyncpg_dsn(database_url))
    try:
        tables = await connection.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        )
        enums = await connection.fetch(
            "SELECT t.typname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
            "WHERE n.nspname = 'public' AND t.typtype = 'e'"
        )
    finally:
        await connection.close()
    return {row[0] for row in tables}, {row[0] for row in enums}


async def _drop_merge_history(database_url: str) -> None:
    connection = await asyncpg.connect(asyncpg_dsn(database_url))
    try:
        await connection.execute(
            "DELETE FROM record_revisions WHERE kind::text NOT IN ('publish', 'delete')"
        )
    finally:
        await connection.close()


def test_downgrade_base_then_lae_migrate(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # Migration 0011 refuses to downgrade over merge history (test_migration_0011); merge tests
    # that ran earlier on this database leave some.
    asyncio.run(_drop_merge_history(db_url))
    downgrade("base", database_url=db_url)
    tables, enums = asyncio.run(_schema_objects(db_url))
    assert tables == {"alembic_version"}
    assert enums == set()

    # `lae migrate` reads LAE_DATABASE_URL through the settings.
    monkeypatch.setenv("LAE_DATABASE_URL", db_url)
    get_settings.cache_clear()
    try:
        assert main(["migrate"]) == 0
    finally:
        get_settings.cache_clear()
    tables, enums = asyncio.run(_schema_objects(db_url))
    assert tables >= CORE_TABLES | {"alembic_version"}
    assert enums >= CORE_ENUMS


async def test_qa_findings_are_keyed_by_code_record_and_node(db_session: AsyncSession) -> None:
    """Phase 3 Step 3.10 upserts on ``(code, record_id, node_id)``; a missing node id is a value."""
    record_id, run_id = uuid7(), uuid7()
    await db_session.execute(
        text(
            "INSERT INTO records (id, uri, type, etag, data, context_version) "
            "VALUES (:id, :uri, 'Type', 'x', '{}', 1)"
        ),
        {"id": record_id, "uri": f"urn:test:{record_id}"},
    )
    insert = text(
        "INSERT INTO qa_findings (id, code, severity, record_id, node_id, sweep_run_id) "
        "VALUES (:id, :code, 'error', :record_id, :node_id, :run_id)"
    )
    values = {"code": "ref.unresolved_target", "record_id": record_id, "run_id": run_id}
    await db_session.execute(insert, {**values, "id": uuid7(), "node_id": None})
    await db_session.execute(insert, {**values, "id": uuid7(), "node_id": "n1"})
    row = (
        await db_session.execute(
            text("SELECT status::text, params::text, claimed_by FROM qa_findings LIMIT 1")
        )
    ).one()
    assert tuple(row) == ("open", "{}", None)
    for node_id in (None, "n1"):
        async with db_session.begin_nested() as savepoint:
            with pytest.raises(IntegrityError):
                await db_session.execute(insert, {**values, "id": uuid7(), "node_id": node_id})
            await savepoint.rollback()
    # Findings and aliases go with their record.
    await db_session.execute(
        text(
            "INSERT INTO record_aliases (alias_uri, record_id, source) VALUES ('urn:a', :id, 't')"
        ),
        {"id": record_id},
    )
    await db_session.execute(text("DELETE FROM records WHERE id = :id"), {"id": record_id})
    counts = await db_session.execute(
        text("SELECT (SELECT count(*) FROM qa_findings), (SELECT count(*) FROM record_aliases)")
    )
    assert tuple(counts.one()) == (0, 0)


# -- Step 2.6: migration 0011 (contract 2.6 §2.8, test 38) --------------------------------------

MERGE_KINDS = [
    "merge_source",
    "merge_target",
    "merge_referrer",
    "unmerge_source",
    "unmerge_target",
    "unmerge_referrer",
]


async def _kinds(connection: asyncpg.Connection) -> list[str]:
    rows = await connection.fetch(
        "SELECT unnest(enum_range(NULL::record_revisions_kind))::text AS kind"
    )
    return [row["kind"] for row in rows]


async def _merge_batches_shape(connection: asyncpg.Connection) -> dict[str, object]:
    columns = await connection.fetch(
        "SELECT column_name, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'merge_batches' ORDER BY ordinal_position"
    )
    checks = await connection.fetch(
        "SELECT conname, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
        "WHERE conrelid = 'merge_batches'::regclass AND contype IN ('c', 'f') ORDER BY conname"
    )
    indexes = await connection.fetch(
        "SELECT indexname FROM pg_indexes WHERE tablename = 'merge_batches' ORDER BY indexname"
    )
    return {
        "columns": [(row["column_name"], row["is_nullable"]) for row in columns],
        "constraints": {row["conname"]: row["definition"] for row in checks},
        "indexes": [row["indexname"] for row in indexes],
    }


def test_migration_0011(db_url: str) -> None:
    """Upgrade and downgrade on an empty database; the downgrade refuses merge history."""
    from tests.conftest import _create_database, _drop_database

    url = make_url(db_url)
    assert url.database is not None
    empty = url.set(database=url.database.removesuffix("_test") + "_m0011_test")
    empty_url = empty.render_as_string(hide_password=False)
    asyncio.run(_drop_database(empty))
    asyncio.run(_create_database(empty))
    try:
        upgrade("head", database_url=empty_url)

        async def inspect_head() -> None:
            connection = await asyncpg.connect(asyncpg_dsn(empty_url))
            try:
                assert await _kinds(connection) == ["publish", "delete", *MERGE_KINDS]
                shape = await _merge_batches_shape(connection)
                assert shape["columns"] == [
                    ("id", "NO"),
                    ("source_record_id", "NO"),
                    ("target_record_id", "NO"),
                    ("executed_by", "NO"),
                    ("executed_at", "NO"),
                    ("manifest", "NO"),
                    ("reverted_at", "YES"),
                    ("reverted_by", "YES"),
                    ("unmerge_report", "YES"),
                ]
                constraints = shape["constraints"]
                assert isinstance(constraints, dict)
                assert constraints["ck_merge_batches_source_is_not_target"] == (
                    "CHECK ((source_record_id <> target_record_id))"
                )
                assert constraints["ck_merge_batches_reverted_together"] == (
                    "CHECK (((reverted_at IS NULL) = (reverted_by IS NULL)))"
                )
                assert {
                    "fk_merge_batches_source_record_id_records",
                    "fk_merge_batches_target_record_id_records",
                } <= set(constraints)
                assert shape["indexes"] == [
                    "ix_merge_batches_source_record_id",
                    "ix_merge_batches_target_record_id",
                    "pk_merge_batches",
                ]
                # The checks hold.
                record_id = uuid7()
                await connection.execute(
                    "INSERT INTO records (id, uri, type, etag, data, context_version) "
                    "VALUES ($1, $2, 'Type', 'x', '{}', 1)",
                    record_id,
                    f"urn:test:{record_id}",
                )
                other_id = uuid7()
                await connection.execute(
                    "INSERT INTO records (id, uri, type, etag, data, context_version) "
                    "VALUES ($1, $2, 'Type', 'x', '{}', 1)",
                    other_id,
                    f"urn:test:{other_id}",
                )
                insert_batch = (
                    "INSERT INTO merge_batches (id, source_record_id, target_record_id, "
                    "executed_by, manifest, reverted_at, reverted_by) "
                    "VALUES ($1, $2, $3, $4, '{}', $5, $6)"
                )
                now = datetime.now(UTC)
                for constraint, target, reverted_at, reverted_by in (
                    ("ck_merge_batches_source_is_not_target", record_id, None, None),
                    ("ck_merge_batches_reverted_together", other_id, None, uuid7()),
                    ("ck_merge_batches_reverted_together", other_id, now, None),
                ):
                    with pytest.raises(asyncpg.CheckViolationError) as violated:
                        await connection.execute(
                            insert_batch,
                            uuid7(),
                            record_id,
                            target,
                            uuid7(),
                            reverted_at,
                            reverted_by,
                        )
                    assert violated.value.constraint_name == constraint
                # Two different records, reverted fields together: accepted.
                for reverted_at, reverted_by in ((None, None), (now, uuid7())):
                    await connection.execute(
                        insert_batch,
                        uuid7(),
                        record_id,
                        other_id,
                        uuid7(),
                        reverted_at,
                        reverted_by,
                    )
                await connection.execute("DELETE FROM merge_batches")
                # A revision of a new kind makes the downgrade refuse.
                await connection.execute(
                    "INSERT INTO record_revisions (record_id, version, ntriples_zstd, "
                    "jsonld_zstd, context_version, kind) "
                    "VALUES ($1, 1, '', '', 1, 'merge_source')",
                    record_id,
                )
            finally:
                await connection.close()

        asyncio.run(inspect_head())
        with pytest.raises(RuntimeError, match="merge_source"):
            downgrade("0017", database_url=empty_url)

        async def forget_history() -> None:
            connection = await asyncpg.connect(asyncpg_dsn(empty_url))
            try:
                assert await _kinds(connection) == ["publish", "delete", *MERGE_KINDS]
                await connection.execute("DELETE FROM record_revisions")
            finally:
                await connection.close()

        asyncio.run(forget_history())
        downgrade("0017", database_url=empty_url)

        async def inspect_0017() -> None:
            connection = await asyncpg.connect(asyncpg_dsn(empty_url))
            try:
                assert await _kinds(connection) == ["publish", "delete"]
                tables, _ = await _schema_objects(empty_url)
                assert "merge_batches" not in tables
                default = await connection.fetchval(
                    "SELECT column_default FROM information_schema.columns "
                    "WHERE table_name = 'record_revisions' AND column_name = 'kind'"
                )
                assert default == "'publish'::record_revisions_kind"
            finally:
                await connection.close()

        asyncio.run(inspect_0017())
        upgrade("head", database_url=empty_url)
        asyncio.run(forget_history())
    finally:
        asyncio.run(_drop_database(empty))
