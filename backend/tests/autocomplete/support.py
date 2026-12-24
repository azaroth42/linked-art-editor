"""Helpers for the tests of the names tables: their state, their rows, and what they should be.

``assert_current`` compares an entity's rows with a computation from its published document, and
then lets ``lae autocomplete audit`` judge them too.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import asyncpg
import httpx

from lae.autocomplete.audit import Findings, audit_batch
from lae.autocomplete.facts import EntityFacts, class_code, facts_of, index_rows
from lae.autocomplete.fold import FOLD_VERSION
from lae.autocomplete.store import READY, STATE_KEY
from lae.bootstrap.common import asyncpg_dsn

PATH = "/api/search/autocomplete"


@asynccontextmanager
async def connect(db_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        yield conn
    finally:
        await conn.close()


async def set_state(
    db_url: str, state: str | None = READY, *, fold_version: int = FOLD_VERSION
) -> None:
    """Set ``sync_state.autocomplete`` (``None`` removes it). Modules that empty ``sync_state``
    leave no state, which the endpoint answers with 503: a test that asks it calls this first."""
    async with connect(db_url) as conn:
        if state is None:
            await conn.execute("DELETE FROM sync_state WHERE key = $1", STATE_KEY)
            return
        value = {
            "state": state,
            "fold_version": fold_version,
            "started_at": "2026-12-01T00:00:00+00:00",
            "finished_at": None,
        }
        await conn.execute(
            "INSERT INTO sync_state (key, value) VALUES ($1, $2::jsonb) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            STATE_KEY,
            json.dumps(value),
        )


@dataclass(frozen=True)
class Stored:
    """The rows of one entity in the three tables."""

    eid: int
    class_code: int
    facts: EntityFacts
    pending: bool
    names: Counter[tuple[Any, ...]]
    words: Counter[tuple[Any, ...]]


async def read(conn: asyncpg.Connection, uri: str) -> Stored | None:
    row = await conn.fetchrow(
        "SELECT eid, class, names, born, died, parents::text AS parents, pending "
        "FROM autocomplete_entities WHERE uri = $1",
        uri,
    )
    if row is None:
        return None
    names = await conn.fetch(
        "SELECT class, len, key, tsvector_to_array(lexemes) AS lexemes FROM autocomplete_names "
        "WHERE eid = $1",
        row["eid"],
    )
    words = await conn.fetch(
        "SELECT class, rank, word FROM autocomplete_words WHERE eid = $1", row["eid"]
    )
    parents = None if row["parents"] is None else json.loads(row["parents"])
    return Stored(
        row["eid"],
        row["class"],
        EntityFacts(tuple(row["names"]), row["born"], row["died"], parents),
        row["pending"],
        Counter((n["class"], n["len"], n["key"], frozenset(n["lexemes"])) for n in names),
        Counter((w["class"], w["rank"], w["word"]) for w in words),
    )


async def stored(db_url: str, uri: str) -> Stored | None:
    async with connect(db_url) as conn:
        return await read(conn, uri)


def assert_rows(found: Stored | None, type_name: str, facts: EntityFacts) -> None:
    """``found`` is indexed, and is what ``facts`` give for the class."""
    assert found is not None
    code = class_code(type_name)
    assert (found.class_code, found.facts, found.pending) == (code, facts, False)
    names, words = index_rows(facts.names, code)
    assert found.names == Counter(
        (n.class_code, n.len, n.key, frozenset(x.strip("'") for x in n.lexemes.split()))
        for n in names
    )
    assert found.words == Counter((w.class_code, w.rank, w.word) for w in words)


async def assert_current(db_url: str, *uris: str) -> None:
    """The rows of the published records ``uris`` are those of their data now; the audit agrees."""
    async with connect(db_url) as conn:
        for uri in uris:
            record = await conn.fetchrow(
                "SELECT type, data::text AS data FROM records WHERE uri = $1", uri
            )
            assert record is not None
            facts = facts_of(record["type"], json.loads(record["data"]))
            assert_rows(await read(conn, uri), record["type"], facts)
    await assert_audited(db_url, *uris)


async def assert_audited(db_url: str, *uris: str) -> None:
    """The audit finds nothing wrong with ``uris``."""
    async with connect(db_url) as conn:
        found = Findings()
        await audit_batch(conn, uris, found)
        assert dict(found.counts) == {}


async def assert_gone(db_url: str, *uris: str) -> None:
    """No entity for ``uris``, and no name or word without an entity in the whole database."""
    async with connect(db_url) as conn:
        for uri in uris:
            assert await read(conn, uri) is None
        for table in ("autocomplete_names", "autocomplete_words"):
            orphans = await conn.fetchval(
                f"SELECT count(*) FROM {table} WHERE eid NOT IN "
                "(SELECT eid FROM autocomplete_entities)"
            )
            assert orphans == 0


async def ask(
    client: httpx.AsyncClient, headers: Mapping[str, str], q: str, **params: Any
) -> list[dict[str, Any]]:
    """The answer of the endpoint (asserts 200)."""
    response = await client.get(PATH, params={"q": q, **params}, headers=dict(headers))
    assert response.status_code == 200, response.text
    found: list[dict[str, Any]] = response.json()
    return found


async def found_uris(
    client: httpx.AsyncClient, headers: Mapping[str, str], q: str, **params: Any
) -> list[str]:
    return [hit["id"] for hit in await ask(client, headers, q, **params)]


async def tables(conn: asyncpg.Connection) -> dict[str, tuple[Any, ...]]:
    """Every entity's rows by URI, without ``eid``, to compare two builds."""
    uris: Sequence[str] = [
        row["uri"] for row in await conn.fetch("SELECT uri FROM autocomplete_entities")
    ]
    found = {}
    for uri in uris:
        entity = await read(conn, uri)
        assert entity is not None
        found[uri] = (
            entity.class_code,
            entity.facts,
            entity.pending,
            entity.names,
            entity.words,
        )
    return found
