"""``write_entity`` on rows a build or a sidecar load left behind (contract 2.20c §2.4).

The paths through a publish are in ``test_write_paths.py``. These are the cases a publish reaches
only after another writer: a row that is still ``pending``, and one whose class changes while its
names stay.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import asyncpg
import pytest

from lae.autocomplete.facts import EntityFacts
from lae.autocomplete.store import write_entity
from tests.autocomplete.support import assert_rows, connect, read

URI = "https://data.test/store/one"
NAMES = ("Anna Store", "Store, Anna")


@pytest.fixture
async def conn(db_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection in a transaction (rolled back) with the ``entity_labels`` row of ``URI``."""
    async with connect(db_url) as connection:
        transaction = connection.transaction()
        await transaction.start()
        try:
            await connection.execute(
                "INSERT INTO entity_labels (uri, type, labels, default_label, source, status) "
                "VALUES ($1, 'Person', '{}', $2, 'local', 'published')",
                URI,
                NAMES[0],
            )
            yield connection
        finally:
            await transaction.rollback()


async def left_pending(conn: asyncpg.Connection, facts: EntityFacts) -> None:
    """The row as a fill or a sidecar swap leaves it: the facts, no names or words yet."""
    await conn.execute(
        "INSERT INTO autocomplete_entities (uri, class, names, born, died, pending) "
        "VALUES ($1, 2, $2, $3, $4, true)",
        URI,
        list(facts.names),
        facts.born,
        facts.died,
    )


@pytest.mark.parametrize("context", ["same", "changed"])
async def test_a_pending_row_is_indexed_by_a_publish_of_the_same_names(
    conn: asyncpg.Connection, context: str
) -> None:
    """``pending`` says the names and words are not those of ``names``: a write that finds the
    same names must still write them, or the entity would be marked indexed with no rows."""
    await left_pending(conn, EntityFacts(NAMES, "1901"))
    facts = EntityFacts(NAMES, "1901" if context == "same" else "1902")
    assert await write_entity(conn, URI, "Person", facts) is True
    assert_rows(await read(conn, URI), "Person", facts)
    assert await write_entity(conn, URI, "Person", facts) is False


async def test_a_new_class_with_the_same_names_writes_the_rows_again(
    conn: asyncpg.Connection,
) -> None:
    """Every name and word row carries the class, so the class alone changes all of them."""
    facts = EntityFacts(NAMES)
    assert await write_entity(conn, URI, "Person", facts) is True
    assert_rows(await read(conn, URI), "Person", facts)
    assert await write_entity(conn, URI, "Group", facts) is True
    assert_rows(await read(conn, URI), "Group", facts)
    # A class that is no record class has no rows at all.
    assert await write_entity(conn, URI, "Name", facts) is True
    assert_rows(await read(conn, URI), "Name", facts)
    found = await read(conn, URI)
    assert found is not None and not found.names and not found.words
