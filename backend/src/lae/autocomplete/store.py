"""Writing the names tables: one entity in a publish, many from their stored facts (contract §2.4).

**The rules.** An entity has a row in ``autocomplete_entities`` only while it has one in
``entity_labels`` (foreign key). With ``pending = false`` its rows in the other two tables are
exactly ``index_rows(names, class)``; they are written only while the transaction holds the
entity's row, so two writers of one entity never mix theirs.

**Locks.** Always ``records``, then ``entity_labels``, then ``autocomplete_entities``. A caller of
``write_entity`` has just written the entity's ``entity_labels`` row. ``index_pending`` takes
nothing but ``autocomplete_entities`` rows and never waits for one (``SKIP LOCKED``), so it cannot
be part of a deadlock.

The functions take an ``asyncpg`` connection, because the bulk loads have nothing else; a caller
with an ``AsyncSession`` passes ``driver_connection(session)``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final, NamedTuple

import asyncpg
from sqlalchemy.ext.asyncio import AsyncSession

from lae.autocomplete.facts import EntityFacts, NameRow, WordRow, class_code, index_rows
from lae.autocomplete.fold import FOLD_VERSION

STATE_KEY: Final = "autocomplete"
"""``sync_state`` key: ``{"state", "fold_version", "started_at", "finished_at"}``."""

BUILDING: Final = "building"
READY: Final = "ready"

STATE_TTL_S: Final = 5.0
"""Seconds for which an ``api`` process believes the state it read (``lae.search.autocomplete``)."""

INDEX_BATCH: Final = 1_000
"""Entities ``index_pending`` does in one transaction."""

COPY_FROM: Final = 500
"""Word rows from which ``COPY`` is used; it costs a round trip more than an ``INSERT``."""

_READ: Final = (
    "SELECT eid, class, names, born, died, parents::text AS parents, pending "
    "FROM autocomplete_entities WHERE uri = $1 FOR UPDATE"
)
_INSERT: Final = """
INSERT INTO autocomplete_entities (uri, class, names, born, died, parents, pending)
VALUES ($1, $2, $3, $4, $5, $6::jsonb, false)
ON CONFLICT (uri) DO NOTHING RETURNING eid
"""
_UPDATE: Final = """
UPDATE autocomplete_entities
SET class = $2, names = $3, born = $4, died = $5, parents = $6::jsonb, pending = false
WHERE eid = $1
"""
_PENDING: Final = """
SELECT eid, class, names FROM autocomplete_entities
WHERE pending ORDER BY eid LIMIT $1 FOR UPDATE SKIP LOCKED
"""
_INDEXED: Final = "UPDATE autocomplete_entities SET pending = false WHERE eid = ANY($1::integer[])"
_DELETE_NAMES: Final = "DELETE FROM autocomplete_names WHERE eid = ANY($1::integer[])"
_DELETE_WORDS: Final = "DELETE FROM autocomplete_words WHERE eid = ANY($1::integer[])"
_ADD_NAMES: Final = """
INSERT INTO autocomplete_names (eid, class, len, key, lexemes)
SELECT eid, class, len, key, lexemes::tsvector
FROM unnest($1::integer[], $2::smallint[], $3::smallint[], $4::text[], $5::text[])
     AS rows (eid, class, len, key, lexemes)
"""
_ADD_WORDS: Final = """
INSERT INTO autocomplete_words (eid, rank, class, word)
SELECT * FROM unnest($1::integer[], $2::integer[], $3::smallint[], $4::text[])
"""
_WORD_COLUMNS: Final = ("eid", "rank", "class", "word")
_FORGET: Final = "DELETE FROM autocomplete_entities WHERE uri = ANY($1::text[])"

Row = tuple[int, int, Sequence[str]]
"""``(eid, class, names)`` of an entity to index."""


class IndexState(NamedTuple):
    """The value of ``sync_state.autocomplete``; ``state`` is ``None`` when there is none."""

    state: str | None = None
    fold_version: int | None = None
    started_at: str | None = None

    @property
    def ready(self) -> bool:
        """Whether the tables are complete and folded as this code folds."""
        return self.state == READY and self.fold_version == FOLD_VERSION


def index_state(value: Any) -> IndexState:
    """``IndexState`` of the JSON value (``None`` or anything unreadable: no state)."""
    if not isinstance(value, Mapping):
        return IndexState()
    state, version, started = (value.get(k) for k in ("state", "fold_version", "started_at"))
    return IndexState(
        state if isinstance(state, str) else None,
        version if isinstance(version, int) else None,
        started if isinstance(started, str) else None,
    )


async def read_state(conn: asyncpg.Connection) -> IndexState:
    """The state of the names tables."""
    raw = await conn.fetchval("SELECT value::text FROM sync_state WHERE key = $1", STATE_KEY)
    return index_state(None if raw is None else json.loads(raw))


async def driver_connection(session: AsyncSession) -> asyncpg.Connection:
    """The ``asyncpg`` connection of ``session``'s transaction, with everything pending flushed."""
    await session.flush()
    raw = await (await session.connection()).get_raw_connection()
    assert raw.driver_connection is not None
    return raw.driver_connection


def parents_json(parents: Mapping[str, str | None] | None) -> str | None:
    """``EntityFacts.parents`` as the text of its ``jsonb`` column."""
    return None if parents is None else json.dumps(parents, ensure_ascii=False)


async def write_entity(
    conn: asyncpg.Connection, uri: str, type_name: str, facts: EntityFacts
) -> bool:
    """Make the entity's rows those of ``facts``, in the caller's transaction; whether any changed.

    The caller has written the ``entity_labels`` row before. An entity whose facts are stored
    already is not touched; one whose names and class are the same keeps its names and words. The
    row is looked for first, so that writing an entity again does not use up an ``eid``.
    """
    code, names = class_code(type_name), list(facts.names)
    parents = parents_json(facts.parents)
    row = await conn.fetchrow(_READ, uri)
    while row is None:
        eid = await conn.fetchval(_INSERT, uri, code, names, facts.born, facts.died, parents)
        if eid is not None:
            await _add_rows(conn, _rows_of([(eid, code, names)]))
            return True
        row = await conn.fetchrow(_READ, uri)  # another transaction inserted it meanwhile
    stored = None if row["parents"] is None else json.loads(row["parents"])
    same_rows = not row["pending"] and row["class"] == code and row["names"] == names
    if same_rows and (row["born"], row["died"], stored) == (facts.born, facts.died, facts.parents):
        return False
    await conn.execute(_UPDATE, row["eid"], code, names, facts.born, facts.died, parents)
    if not same_rows:
        await _replace_rows(conn, [row["eid"]], _rows_of([(row["eid"], code, names)]))
    return True


async def index_pending(conn: asyncpg.Connection, *, limit: int = INDEX_BATCH) -> int:
    """Index up to ``limit`` pending entities in one transaction; return how many.

    Their names and words are computed from the stored row alone. Entities another transaction
    holds are passed over, so 0 means "none that could be had", not "none left".
    """
    async with conn.transaction():
        found = await conn.fetch(_PENDING, limit)
        if not found:
            return 0
        entities: list[Row] = [(row["eid"], row["class"], row["names"]) for row in found]
        rows = await asyncio.to_thread(_rows_of, entities)
        eids = [eid for eid, _, _ in entities]
        await _replace_rows(conn, eids, rows)
        await conn.execute(_INDEXED, eids)
    return len(entities)


async def forget(conn: asyncpg.Connection, uris: Sequence[str]) -> None:
    """Delete the entities ``uris`` (their names and words go by cascade); a fill adds them anew."""
    if uris:
        await conn.execute(_FORGET, list(uris))


# --- rows ---------------------------------------------------------------------------------------

_Rows = tuple[list[tuple[int, NameRow]], list[tuple[int, WordRow]]]


def _rows_of(entities: Iterable[Row]) -> _Rows:
    names: list[tuple[int, NameRow]] = []
    words: list[tuple[int, WordRow]] = []
    for eid, code, texts in entities:
        name_rows, word_rows = index_rows(texts, code)
        names.extend((eid, row) for row in name_rows)
        words.extend((eid, row) for row in word_rows)
    return names, words


async def _replace_rows(conn: asyncpg.Connection, eids: list[int], rows: _Rows) -> None:
    await conn.execute(_DELETE_NAMES, eids)
    await conn.execute(_DELETE_WORDS, eids)
    await _add_rows(conn, rows)


async def _add_rows(conn: asyncpg.Connection, rows: _Rows) -> None:
    names, words = rows
    if names:
        await conn.execute(
            _ADD_NAMES,
            [eid for eid, _ in names],
            [row.class_code for _, row in names],
            [row.len for _, row in names],
            [row.key for _, row in names],
            [row.lexemes for _, row in names],
        )
    if len(words) >= COPY_FROM:
        await conn.copy_records_to_table(
            "autocomplete_words",
            records=[(eid, row.rank, row.class_code, row.word) for eid, row in words],
            columns=_WORD_COLUMNS,
        )
    elif words:
        await conn.execute(
            _ADD_WORDS,
            [eid for eid, _ in words],
            [row.rank for _, row in words],
            [row.class_code for _, row in words],
            [row.word for _, row in words],
        )
