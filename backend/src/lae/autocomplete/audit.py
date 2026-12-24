"""``lae autocomplete audit`` and ``repair``: are the names tables what they should be (§3.5)?

``audit`` reads entities in batches, each in one ``REPEATABLE READ`` transaction, so that a
publish that commits meanwhile is seen whole or not at all. Findings, by entity:

- ``missing``: a published ``entity_labels`` row without an entity;
- ``facts_differ``: a local entity's names, class, years or parents are not those of its record;
- ``labels_missing``: a sidecar entity's names lack one of its labels, or its class differs. Its
  other names cannot be checked: only the dataset's source file has them;
- ``rows_differ``: its names and words are not ``index_rows(names, class)``;
- ``pending``: not indexed yet, which is not an error.

A sample is a simple random one (``_SAMPLE``): ``min(sample, published rows)`` entities, whatever
the size of the table. The summary says how many were ``drawn`` and how many ``checked`` (fewer when
some were unpublished in between); an audit that checked none of those it drew is not ``complete``.

With ``repair`` each is put right: the facts are written again under the row lock, and what is
then missing or pending is filled and indexed. Another transaction's
rows are passed over and tried again (``_all``), so a repair cannot deadlock with a merge.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

import asyncpg
import orjson

from lae.autocomplete.build import (
    RETRY_PASSES,
    RETRY_PAUSE_SECONDS,
    Tally,
    _lock,
    _records,
    build_lock,
    catch_up,
    label_names,
)
from lae.autocomplete.facts import EntityFacts, class_code, facts_of, index_rows
from lae.autocomplete.store import forget, write_entity
from lae.bootstrap.common import asyncpg_dsn
from lae.labels.defaults import LOCAL_SOURCE

AUDIT_BATCH: Final = 1_000
DEFAULT_SAMPLE: Final = 10_000
"""Entities of ``lae autocomplete audit`` without ``--all``, and of the daily job."""
MAX_URIS: Final = 20
"""URIs listed for each finding."""

MISSING: Final = "missing"
FACTS_DIFFER: Final = "facts_differ"
LABELS_MISSING: Final = "labels_missing"
ROWS_DIFFER: Final = "rows_differ"
PENDING: Final = "pending"
FINDINGS: Final = (MISSING, FACTS_DIFFER, LABELS_MISSING, ROWS_DIFFER, PENDING)

_ENTITIES: Final = """
SELECT e.uri, e.type, e.source, e.labels::text AS labels, e.default_label,
       a.eid, a.class, a.names, a.born, a.died, a.parents::text AS parents, a.pending
FROM entity_labels AS e LEFT JOIN autocomplete_entities AS a ON a.uri = e.uri
WHERE e.uri = ANY($1::text[]) AND e.status = 'published'
"""
_NAMES: Final = (
    "SELECT eid, class, len, key, lexemes::text AS lexemes FROM autocomplete_names "
    "WHERE eid = ANY($1::integer[])"
)
_WORDS: Final = (
    "SELECT eid, rank, class, word FROM autocomplete_words WHERE eid = ANY($1::integer[])"
)
_URIS: Final = """
SELECT uri FROM entity_labels WHERE uri > $1 AND status = 'published' ORDER BY uri LIMIT $2
"""
_SAMPLE: Final = """
SELECT uri FROM entity_labels WHERE status = 'published' ORDER BY random() LIMIT $1
"""
"""Reads the whole table, as the sample of ``lae.sync.audit`` does: 2 to 3 s at 8.8M entities.
``TABLESAMPLE`` takes milliseconds, but draws pages, and may draw none (issue #341)."""
_FREE: Final = """
SELECT uri FROM autocomplete_entities WHERE uri = ANY($1::text[]) FOR UPDATE SKIP LOCKED
"""
_HELD: Final = """
SELECT uri FROM autocomplete_entities WHERE uri = ANY($1::text[]) AND uri <> ALL ($2::text[])
"""
_SET_PENDING: Final = "UPDATE autocomplete_entities SET pending = true WHERE uri = ANY($1::text[])"
_SINCE: Final = """
SELECT uri, updated_at FROM entity_labels
WHERE source = 'local' AND status = 'published' AND (updated_at, uri) > ($1, $2)
ORDER BY updated_at, uri LIMIT $3
"""


@dataclass
class Findings:
    """What an audit found: entities by finding."""

    drawn: int = 0
    """Entities chosen to be checked."""
    checked: int = 0
    counts: Counter[str] = field(default_factory=Counter)
    uris: dict[str, list[str]] = field(default_factory=dict)
    """The first ``MAX_URIS`` of each finding, or all of them for a repair."""
    keep_all: bool = False

    def add(self, finding: str, uri: str) -> None:
        self.counts[finding] += 1
        listed = self.uris.setdefault(finding, [])
        if self.keep_all or len(listed) < MAX_URIS:
            listed.append(uri)

    @property
    def looked(self) -> bool:
        """Something was checked, unless there was nothing to check."""
        return self.checked > 0 or self.drawn == 0

    @property
    def errors(self) -> int:
        """Findings that are errors: all but ``pending``."""
        return sum(count for finding, count in self.counts.items() if finding != PENDING)

    def report(self) -> dict[str, Any]:
        return {
            "drawn": self.drawn,
            "checked": self.checked,
            "findings": {finding: self.counts[finding] for finding in FINDINGS},
            "uris": {finding: uris[:MAX_URIS] for finding, uris in sorted(self.uris.items())},
        }


async def audit_batch(conn: asyncpg.Connection, uris: Sequence[str], found: Findings) -> None:
    """Check the entities ``uris`` in one snapshot."""
    async with conn.transaction(isolation="repeatable_read", readonly=True):
        rows = await conn.fetch(_ENTITIES, list(uris))
        records = await _records(conn, [r["uri"] for r in rows if r["source"] == LOCAL_SOURCE])
        eids = [row["eid"] for row in rows if row["eid"] is not None and not row["pending"]]
        names = await conn.fetch(_NAMES, eids)
        words = await conn.fetch(_WORDS, eids)
    await asyncio.to_thread(_compare, rows, records, names, words, found)


def _compare(
    rows: Sequence[asyncpg.Record],
    records: dict[str, asyncpg.Record],
    names: Sequence[asyncpg.Record],
    words: Sequence[asyncpg.Record],
    found: Findings,
) -> None:
    stored: dict[int, Counter[tuple[Any, ...]]] = {}
    for row in names:
        name = (row["class"], row["len"], row["key"], frozenset(row["lexemes"].split()))
        stored.setdefault(row["eid"], Counter())[name] += 1
    for row in words:
        word = (row["rank"], row["class"], row["word"])
        stored.setdefault(row["eid"], Counter())[word] += 1
    for row in rows:
        found.checked += 1
        uri = row["uri"]
        if row["eid"] is None:
            found.add(MISSING, uri)
            continue
        record = records.get(uri)
        if record is not None:
            facts = facts_of(record["type"], orjson.loads(record["data"]))
            if _facts(row) != facts or row["class"] != class_code(record["type"]):
                found.add(FACTS_DIFFER, uri)
        elif not set(label_names(row)) <= set(row["names"]) or row["class"] != class_code(
            row["type"]
        ):
            found.add(LABELS_MISSING, uri)
        if row["pending"]:
            found.add(PENDING, uri)
        elif stored.get(row["eid"], Counter()) != _expected(row["names"], row["class"]):
            found.add(ROWS_DIFFER, uri)


def _facts(row: asyncpg.Record) -> EntityFacts:
    parents = None if row["parents"] is None else json.loads(row["parents"])
    return EntityFacts(tuple(row["names"]), row["born"], row["died"], parents)


def _expected(names: Sequence[str], code: int) -> Counter[tuple[Any, ...]]:
    name_rows, word_rows = index_rows(names, code)
    expected: Counter[tuple[Any, ...]] = Counter(tuple(row) for row in word_rows)
    expected.update(
        (row.class_code, row.len, row.key, frozenset(row.lexemes.split())) for row in name_rows
    )
    return expected


async def _pages(conn: asyncpg.Connection, sample: int | None) -> AsyncIterator[list[str]]:
    """The URIs to check: ``min(sample, published rows)`` drawn at random, or all."""
    if sample is not None:
        uris = [row["uri"] for row in await conn.fetch(_SAMPLE, sample)]
        for start in range(0, len(uris), AUDIT_BATCH):
            yield uris[start : start + AUDIT_BATCH]
        return
    after = ""
    while uris := [row["uri"] for row in await conn.fetch(_URIS, after, AUDIT_BATCH)]:
        after = uris[-1]
        yield uris


async def check(
    conn: asyncpg.Connection,
    *,
    sample: int | None = DEFAULT_SAMPLE,
    keep_all: bool = False,
    stop: Any = None,
) -> Findings:
    """Audit ``sample`` entities (``None``: all). ``stop()`` is asked between batches."""
    found = Findings(keep_all=keep_all)
    async for uris in _pages(conn, sample):
        if stop is not None and await stop():
            break
        found.drawn += len(uris)
        await audit_batch(conn, uris, found)
    return found


async def _write_again(conn: asyncpg.Connection, uris: Sequence[str]) -> list[str]:
    """``write_entity`` for the local records ``uris``, each row locked before its record is read;
    return those another transaction holds."""
    async with conn.transaction():
        rows = await _lock(conn, uris)
        records = await _records(conn, [r["uri"] for r in rows if r["source"] == LOCAL_SOURCE])
        for uri in sorted(records):
            record = records[uri]
            facts = facts_of(record["type"], orjson.loads(record["data"]))
            await write_entity(conn, uri, record["type"], facts)
    obtained = {row["uri"] for row in rows}
    return [uri for uri in uris if uri not in obtained]


async def _free(conn: asyncpg.Connection, uris: Sequence[str]) -> tuple[list[str], list[str]]:
    """Lock the entities of ``uris`` that no other transaction holds; return them and the others.

    A merge or a sidecar load writes several entities in one transaction, in an order of its own.
    This never waits for one, as ``index_pending``, so it cannot be part of a deadlock with them.
    """
    free = [row["uri"] for row in await conn.fetch(_FREE, list(uris))]
    held = [row["uri"] for row in await conn.fetch(_HELD, list(uris), free)]
    return free, held


async def _set_pending(conn: asyncpg.Connection, uris: Sequence[str]) -> list[str]:
    """Have the entities ``uris`` indexed again; return those another transaction holds."""
    async with conn.transaction():
        free, held = await _free(conn, uris)
        await conn.execute(_SET_PENDING, free)
    return held


async def _forget_free(conn: asyncpg.Connection, uris: Sequence[str]) -> list[str]:
    """``forget`` the entities ``uris``; return those another transaction holds."""
    async with conn.transaction():
        free, held = await _free(conn, uris)
        await forget(conn, free)
    return held


async def _present(conn: asyncpg.Connection, uris: Sequence[str]) -> list[str]:
    rows = await conn.fetch(
        "SELECT uri FROM entity_labels WHERE uri = ANY($1::text[]) AND status = 'published'",
        list(uris),
    )
    return [row["uri"] for row in rows]


_Batch = Callable[[asyncpg.Connection, Sequence[str]], Awaitable[list[str]]]


async def _all(conn: asyncpg.Connection, batch: _Batch, uris: Sequence[str], tally: Tally) -> None:
    """``batch`` for all of ``uris``, and again for those it returns: another transaction held
    them. What is still held at the end is counted."""
    held: list[str] = []
    for start in range(0, len(uris), AUDIT_BATCH):
        held.extend(await batch(conn, uris[start : start + AUDIT_BATCH]))
    for _ in range(RETRY_PASSES):
        held = await _present(conn, held) if held else []
        if not held:
            return
        await asyncio.sleep(RETRY_PAUSE_SECONDS)
        held = await batch(conn, held)
    tally.left_locked += len(held)


async def _repair(conn: asyncpg.Connection, dsn: str, found: Findings) -> Tally:
    tally = Tally()
    await _all(conn, _write_again, found.uris.get(FACTS_DIFFER, []), tally)
    await _all(conn, _forget_free, found.uris.get(LABELS_MISSING, []), tally)
    await _all(conn, _set_pending, found.uris.get(ROWS_DIFFER, []), tally)
    if found.counts:
        await catch_up(conn, dsn, tally)
    return tally


def _outcome(tally: Tally) -> dict[str, Any]:
    return {
        "filled": tally.filled,
        "labels_only": tally.labels_only,
        "indexed": tally.indexed,
        "left_locked": tally.left_locked,
        "unreadable_sources": tally.unreadable,
    }


async def audit(
    database_url: str, *, sample: int | None = DEFAULT_SAMPLE, repair: bool = False
) -> dict[str, Any]:
    """``lae autocomplete audit``: the summary; ``complete`` is false when differences were found
    and not repaired. A repair holds the build lock (``BuildRunning``)."""
    dsn = asyncpg_dsn(database_url)
    started = time.monotonic()
    conn = await asyncpg.connect(dsn)
    summary: dict[str, Any] = {"command": "autocomplete audit", "sample": sample}
    try:
        if repair:
            async with build_lock(conn):
                found = await check(conn, sample=sample, keep_all=True)
                tally = await _repair(conn, dsn, found)
            complete = tally.complete and found.looked
            summary |= {**found.report(), "repair": _outcome(tally), "complete": complete}
        else:
            found = await check(conn, sample=sample)
            summary |= {**found.report(), "complete": found.errors == 0 and found.looked}
    finally:
        await conn.close()
    return {**summary, "seconds": round(time.monotonic() - started, 2)}


async def repair_since(database_url: str, since: datetime) -> dict[str, Any]:
    """``lae autocomplete repair --since``: write the facts of every local row updated since.

    For the records the previous version of the code published while the tables were being filled
    (``deploy/README.md``, "Names index of autocomplete").
    """
    dsn = asyncpg_dsn(database_url)
    started, tally, rows = time.monotonic(), Tally(), 0
    conn = await asyncpg.connect(dsn)
    try:
        async with build_lock(conn):
            after: tuple[datetime, str] = (since, "")
            while page := await conn.fetch(_SINCE, *after, AUDIT_BATCH):
                after = page[-1]["updated_at"], page[-1]["uri"]
                rows += len(page)
                await _all(conn, _write_again, [row["uri"] for row in page], tally)
    finally:
        await conn.close()
    return {
        "command": "autocomplete repair",
        "since": since.isoformat(),
        "rows": rows,
        "left_locked": tally.left_locked,
        "complete": tally.complete,
        "seconds": round(time.monotonic() - started, 2),
    }
