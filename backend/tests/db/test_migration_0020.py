"""Migration 0020, the names tables of autocomplete (issue #304, contract 2.20c §7 test 45)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import asyncpg
import pytest
from sqlalchemy.engine import URL, make_url

from lae.autocomplete.build import READ_INDEXES, TABLES
from lae.autocomplete.fold import FOLD_VERSION
from lae.autocomplete.store import STATE_KEY
from lae.db.migrate import downgrade, upgrade
from tests.conftest import _asyncpg_dsn, _create_database, _drop_database


def test_up_down_up_and_the_state(db_url: str) -> None:
    url = make_url(db_url)
    assert url.database is not None
    empty: URL = url.set(database=url.database.removesuffix("_test") + "_m0020_test")
    empty_url = empty.render_as_string(hide_password=False)

    def run(action: Callable[[asyncpg.Connection], Awaitable[Any]]) -> Any:
        async def connected() -> Any:
            conn = await asyncpg.connect(_asyncpg_dsn(empty))
            try:
                return await action(conn)
            finally:
                await conn.close()

        return asyncio.run(connected())

    async def state(conn: asyncpg.Connection) -> Any:
        found = await conn.fetchval("SELECT value::text FROM sync_state WHERE key = $1", STATE_KEY)
        return None if found is None else json.loads(found)

    async def existing(conn: asyncpg.Connection) -> set[str]:
        rows = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE tablename = ANY($1::text[])", list(TABLES)
        )
        return {row["tablename"] for row in rows}

    async def definitions(conn: asyncpg.Connection) -> dict[str, str]:
        rows = await conn.fetch(
            "SELECT indexname, indexdef FROM pg_indexes WHERE indexname = ANY($1::text[])",
            list(READ_INDEXES),
        )
        return {row["indexname"]: row["indexdef"] for row in rows}

    async def rebuilt(conn: asyncpg.Connection) -> dict[str, str]:
        for name, definition in READ_INDEXES.items():
            await conn.execute(f"DROP INDEX {name}")
            await conn.execute(f"CREATE INDEX {name} ON {definition}")
        return await definitions(conn)

    async def add_label(conn: asyncpg.Connection) -> None:
        await conn.execute(
            "INSERT INTO entity_labels (uri, type, labels, default_label, source, status) "
            "VALUES ('urn:a', 'Type', '{}', 'A', 'aat', 'published')"
        )

    asyncio.run(_drop_database(empty))
    asyncio.run(_create_database(empty))
    try:
        upgrade("0020", database_url=empty_url)
        first = run(state)
        assert (first["state"], first["fold_version"]) == ("ready", FOLD_VERSION)
        assert first["finished_at"] is not None
        assert run(existing) == set(TABLES)
        # A rebuild drops the read indexes and creates the same ones.
        made = run(definitions)
        assert set(made) == set(READ_INDEXES) and run(rebuilt) == made

        downgrade("0019", database_url=empty_url)
        assert run(existing) == set() and run(state) is None

        run(add_label)
        upgrade("0020", database_url=empty_url)
        second = run(state)
        assert (second["state"], second["finished_at"]) == ("building", None)
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            run(
                lambda conn: conn.execute(
                    "INSERT INTO autocomplete_entities (uri, class, names) "
                    "VALUES ('urn:b', 1, '{}')"
                )
            )
    finally:
        asyncio.run(_drop_database(empty))
