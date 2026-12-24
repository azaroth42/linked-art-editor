"""The statements of autocomplete use the indexes made for them (contract 2.20c §7, 23 and 24).

Planned as a prepared statement kept for any parameters (``force_generic_plan``), which is what a
pooled connection ends up with.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import asyncpg
import pytest

from lae.autocomplete.facts import CLASS_CODES, EntityFacts
from lae.autocomplete.store import write_entity
from lae.search import autocomplete
from tests.autocomplete.support import connect

PERSON = CLASS_CODES["Person"]


@pytest.fixture
async def conn(db_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection in a transaction (rolled back) with 2,000 entities in the names tables."""
    async with connect(db_url) as connection:
        transaction = connection.transaction()
        await transaction.start()
        try:
            for n in range(2_000):
                uri, name = f"https://data.test/plan/{n}", f"Person {n:05} of {n % 97} plans"
                await connection.execute(
                    "INSERT INTO entity_labels (uri, type, labels, default_label, source, status) "
                    "VALUES ($1, 'Person', '{}', $2, 'local', 'published')",
                    uri,
                    name,
                )
                await write_entity(connection, uri, "Person", EntityFacts((name,)))
            for table in (
                "entity_labels",
                "autocomplete_entities",
                "autocomplete_names",
                "autocomplete_words",
            ):
                await connection.execute(f"ANALYZE {table}")
            await connection.execute("SET LOCAL enable_seqscan = off")
            await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
            yield connection
        finally:
            await transaction.rollback()


async def plan(conn: asyncpg.Connection, types: str, statement: str, args: str) -> dict[str, Any]:
    await conn.execute(f"PREPARE planned ({types}) AS {statement}")
    try:
        found = await conn.fetchval(f"EXPLAIN (FORMAT JSON) EXECUTE planned ({args})")
    finally:
        await conn.execute("DEALLOCATE planned")
    top: dict[str, Any] = json.loads(found)[0]["Plan"]
    return top


def nodes(top: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield top
    for below in top.get("Plans", ()):
        yield from nodes(below)


def indexes(top: dict[str, Any]) -> set[str]:
    return {node["Index Name"] for node in nodes(top) if "Index Name" in node}


@pytest.mark.parametrize(
    ("statement", "types", "text", "index"),
    [
        (autocomplete.WHOLE_WORD, ", text", "'p'", "ix_autocomplete_words_word"),
        (autocomplete.TWO_LETTERS, ", text", "'pe'", "ix_autocomplete_words_l2"),
        (autocomplete.THREE_LETTERS, ", text", "'per'", "ix_autocomplete_words_l3"),
        (autocomplete.WORD_START, ", text, text", "'pers', 'pert'", "ix_autocomplete_words_word"),
        (
            autocomplete.NAME_START,
            ", text, text",
            "'person 0', 'person 1'",
            "ix_autocomplete_names_start",
        ),
        (
            autocomplete.NAME_WORDS,
            ", text[]",
            "ARRAY['% 1%']",
            "ix_autocomplete_names_lexemes",
        ),
    ],
    ids=["word", "two", "three", "start", "name", "words"],
)
async def test_each_statement_uses_its_index(
    conn: asyncpg.Connection, statement: str, types: str, text: str, index: str
) -> None:
    first, of = f"ARRAY[{PERSON}]::smallint[]", "smallint[]"
    if statement == autocomplete.NAME_WORDS:
        first, of = f"'''person'':* & (''~{PERSON}'')'", "text"
    top = await plan(conn, f"{of}, bigint, bigint{types}", statement, f"{first}, 20, 60, {text}")
    assert indexes(top) == {index}
    if statement in (autocomplete.TWO_LETTERS, autocomplete.THREE_LETTERS, autocomplete.WHOLE_WORD):
        # The index is in rank order: the inner LIMIT reads its rows and no more.
        [inner] = [
            node
            for node in nodes(top)
            if node["Node Type"] == "Limit"
            and any(below.get("Index Name") for below in node["Plans"])
        ]
        assert "Sort" not in {node["Node Type"] for node in nodes(inner)}


async def test_label_join_uses_the_entity_labels_key(conn: asyncpg.Connection) -> None:
    """§0.2: a URI column of another collation than ``entity_labels.uri`` would read the table."""
    top = await plan(conn, "integer[]", autocomplete.LABELS, "ARRAY[1, 2, 3]")
    assert {"pk_autocomplete_entities", "pk_entity_labels"} <= indexes(top)
    assert "Seq Scan" not in {node["Node Type"] for node in nodes(top)}
    top = await plan(conn, "text[]", autocomplete.PARENTS, "ARRAY['urn:a', 'urn:b']")
    assert indexes(top) == {"pk_entity_labels"}
