"""``lae autocomplete build``: fill the names tables and index them (contract §2.5).

A build has two parts. **Fill** adds the missing ``autocomplete_entities`` rows, ``pending``; the
names come from the published document of a local record, from the dataset's source file for a
sidecar entity (``entity_labels`` holds one label per language only), else from the row's labels
(``labels_only``). **Index** computes the names and words of the pending rows.

**Incremental** mode does both with the read indexes in place, and the endpoint keeps working.
**Rebuild** mode sets ``sync_state.autocomplete`` to ``building`` (the endpoint answers 503),
waits ``DROP_DELAY_S`` until every ``api`` process has seen that, drops ``READ_INDEXES``, fills and
indexes in ``workers`` processes, builds the indexes with ``CREATE INDEX CONCURRENTLY`` (publishes
are not blocked), vacuums, catches up incrementally and sets ``ready``. ``choose_mode`` says which
one runs.

**Publishes go on meanwhile.** A batch of the fill locks the ``entity_labels`` rows (``_lock``)
and only then, in a statement of its own, reads the records (``_records``), as ``lae relabel``
does: a publish either committed before, and its version is read (or its entity is there and is
kept: ``ON CONFLICT DO NOTHING``), or it waits and writes its own names after the batch. Rows
another transaction holds are passed over and tried again, ``RETRY_PASSES`` times.

**Every step is found again from the database** (missing rows, pending rows, missing or invalid
indexes), so a build that was interrupted is simply run again; until then the state stays
``building``. One build at a time: the session advisory lock ``AUTOCOMPLETE_LOCK``.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import multiprocessing
import os
import sys
import time
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from typing import IO, Any, Final, NamedTuple

import asyncpg
import orjson

from lae.autocomplete.facts import EntityFacts, class_code, distinct_names, facts_of
from lae.autocomplete.fold import FOLD_VERSION
from lae.autocomplete.store import (
    BUILDING,
    INDEX_BATCH,
    READY,
    STATE_KEY,
    STATE_TTL_S,
    IndexState,
    index_pending,
    parents_json,
    read_state,
)
from lae.bootstrap.common import asyncpg_dsn, set_sync_state
from lae.bootstrap.sanitize import clean_ids
from lae.labels.defaults import LOCAL_SOURCE
from lae.sidecar.build import parse_line

AUTOCOMPLETE_LOCK: Final = 0x1AE0_0304
"""Session advisory lock: one build or repair at a time per database."""

REBUILD_THRESHOLD: Final = 100_000
"""Entities to do from which a build may drop and rebuild the read indexes. With them in place one
connection adds 260 to 1,300 entities a second (contract §0.2)."""

FILL_BATCH: Final = 1_000
"""``entity_labels`` rows, or lines of a source file, in one transaction."""
ONLINE_BATCH: Final = 200
"""Entities indexed in one transaction with the read indexes in place: a publish of one of them
waits that long."""
TASK_BATCHES: Final = 20
"""Transactions of ``index_pending`` in one task of a worker."""
RETRY_PASSES: Final = 5
"""Passes over the rows another transaction held."""
RETRY_PAUSE_SECONDS: Final = 2.0
PROGRESS_SECONDS: Final = 30.0
DROP_DELAY_S: Final = STATE_TTL_S + 1.0
"""Between ``building`` and the first change a search would notice: until then an ``api`` process
may still believe ``ready``. The last second is for requests that have just looked."""

READ_INDEXES: Final[dict[str, str]] = {
    "ix_autocomplete_names_start": "autocomplete_names (class, key, len, eid)",
    "ix_autocomplete_names_lexemes": (
        "autocomplete_names USING gin (lexemes) WITH (fastupdate = off)"
    ),
    "ix_autocomplete_words_word": "autocomplete_words (class, word, rank, eid)",
    "ix_autocomplete_words_l2": "autocomplete_words (class, left(word, 2), rank, eid)",
    "ix_autocomplete_words_l3": "autocomplete_words (class, left(word, 3), rank, eid)",
}
"""The indexes only searches use, as migration ``0020`` creates them."""

TABLES: Final = ("autocomplete_entities", "autocomplete_names", "autocomplete_words")

UNREADABLE: Final = (OSError, EOFError, UnicodeDecodeError, zlib.error)
"""What reading a missing, truncated or foreign source file raises."""

_PAGE: Final = """
WITH page AS MATERIALIZED (
    SELECT uri, source, status FROM entity_labels WHERE uri > $1 ORDER BY uri LIMIT $2
)
SELECT uri, source,
       status <> 'published'
       OR EXISTS (SELECT 1 FROM autocomplete_entities AS a WHERE a.uri = page.uri) AS done
FROM page ORDER BY uri
"""
_MISSING: Final = """
SELECT e.uri FROM entity_labels AS e
WHERE e.uri = ANY($1::text[]) AND e.status = 'published' AND ($2::text IS NULL OR e.source = $2)
  AND NOT EXISTS (SELECT 1 FROM autocomplete_entities AS a WHERE a.uri = e.uri)
"""
_LOCK: Final = """
SELECT uri, type, source, labels::text AS labels, default_label FROM entity_labels
WHERE uri = ANY($1::text[]) AND status = 'published' FOR NO KEY UPDATE SKIP LOCKED
"""
_RECORDS: Final = "SELECT uri, type, data::text AS data FROM records WHERE uri = ANY($1::text[])"
_ADD: Final = """
INSERT INTO autocomplete_entities (uri, class, names, born, died, parents, pending)
VALUES ($1, $2, $3, $4, $5, $6::jsonb, true) ON CONFLICT (uri) DO NOTHING
"""
_LIVE: Final = (
    "SELECT id, manifest ->> 'source' AS source FROM sidecar_datasets WHERE graph_iri IS NOT NULL"
)
_COUNT_MISSING: Final = """
SELECT count(*) FROM entity_labels AS e WHERE e.status = 'published'
  AND NOT EXISTS (SELECT 1 FROM autocomplete_entities AS a WHERE a.uri = e.uri)
"""
_COUNT_ENTITIES: Final = """
SELECT count(*) FILTER (WHERE pending) AS pending, count(*) FILTER (WHERE NOT pending) AS indexed
FROM autocomplete_entities
"""
_COUNT_PENDING: Final = "SELECT count(*) FROM autocomplete_entities WHERE pending"
_VALID_INDEXES: Final = """
SELECT c.relname, i.indisvalid FROM pg_index AS i JOIN pg_class AS c ON c.oid = i.indexrelid
WHERE c.relname = ANY($1::text[]) AND c.relnamespace = current_schema()::regnamespace
"""
_LOCK_HELD: Final = """
SELECT EXISTS (
    SELECT 1 FROM pg_locks
    WHERE locktype = 'advisory' AND granted AND objsubid = 1
      AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
      AND (classid::bigint << 32) + objid::bigint = $1
)
"""


class SourceUnreadable(Exception):
    """A sidecar dataset's source file cannot be read (to the end)."""


class BuildRunning(RuntimeError):
    """Another build or repair holds ``AUTOCOMPLETE_LOCK``."""

    def __init__(self) -> None:
        super().__init__("another lae autocomplete build or repair is running on this database")


# --- the lock -----------------------------------------------------------------------------------


@asynccontextmanager
async def build_lock(conn: asyncpg.Connection) -> AsyncIterator[None]:
    """Hold ``AUTOCOMPLETE_LOCK`` for the block, or raise ``BuildRunning``."""
    if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", AUTOCOMPLETE_LOCK):
        raise BuildRunning
    try:
        yield
    finally:
        if not conn.is_closed():
            await conn.execute("SELECT pg_advisory_unlock($1)", AUTOCOMPLETE_LOCK)


async def lock_held(conn: asyncpg.Connection, key: int) -> bool:
    """Whether a session of this database holds the advisory lock ``key``."""
    return bool(await conn.fetchval(_LOCK_HELD, key))


async def build_running(conn: asyncpg.Connection) -> bool:
    """Whether a build or repair holds the lock (the scheduler's jobs then do nothing)."""
    return await lock_held(conn, AUTOCOMPLETE_LOCK)


# --- one batch of the fill ----------------------------------------------------------------------


class Filled(NamedTuple):
    """What one batch of the fill did."""

    added: int = 0
    labels_only: int = 0
    missed: Sequence[str] = ()
    """What to try again: URIs (``fill_labels``) or lines (``fill_lines``) whose row another
    transaction held."""


async def _lock(conn: asyncpg.Connection, uris: Sequence[str]) -> list[asyncpg.Record]:
    """Lock and read the published ``entity_labels`` rows of ``uris`` that nobody else holds."""
    rows: list[asyncpg.Record] = await conn.fetch(_LOCK, list(uris))
    return rows


async def _records(conn: asyncpg.Connection, uris: Sequence[str]) -> dict[str, asyncpg.Record]:
    """The records of ``uris``: a statement of its own, sent after ``_lock`` has returned."""
    return {row["uri"]: row for row in await conn.fetch(_RECORDS, list(uris))} if uris else {}


async def _missing(
    conn: asyncpg.Connection, uris: Sequence[str], source: str | None = None
) -> list[str]:
    return [row["uri"] for row in await conn.fetch(_MISSING, list(uris), source)]


def label_names(row: asyncpg.Record) -> tuple[str, ...]:
    """The names an ``entity_labels`` row itself knows: its labels and its default label (which
    is the entity's URI when it has no name)."""
    labels = orjson.loads(row["labels"])
    texts = [text for text in labels.values() if isinstance(text, str)]
    if row["default_label"] != row["uri"]:
        texts.append(row["default_label"])
    return distinct_names(texts)


_Entity = tuple[str, int, list[str], str | None, str | None, str | None]


def _entity(uri: str, type_name: str, facts: EntityFacts) -> _Entity:
    parents = parents_json(facts.parents)
    return uri, class_code(type_name), list(facts.names), facts.born, facts.died, parents


def _from_labels(
    rows: Sequence[asyncpg.Record], records: dict[str, asyncpg.Record]
) -> tuple[list[_Entity], int]:
    entities: list[_Entity] = []
    labels_only = 0
    for row in rows:
        record = records.get(row["uri"])
        if record is not None:
            type_name = record["type"]
            facts = facts_of(type_name, orjson.loads(record["data"]))
        else:
            type_name, facts = row["type"], EntityFacts(label_names(row))
            labels_only += 1
        entities.append(_entity(row["uri"], type_name, facts))
    return entities, labels_only


async def fill_labels(conn: asyncpg.Connection, uris: Sequence[str]) -> Filled:
    """Add the entities of those of ``uris`` that are missing: a local one from its record, any
    other from its labels."""
    async with conn.transaction():
        wanted = await _missing(conn, uris)
        if not wanted:
            return Filled()
        rows = await _lock(conn, wanted)
        records = await _records(conn, [r["uri"] for r in rows if r["source"] == LOCAL_SOURCE])
        entities, labels_only = await asyncio.to_thread(_from_labels, rows, records)
        await conn.executemany(_ADD, entities)
    held = set(wanted) - {row["uri"] for row in rows}
    return Filled(len(entities), labels_only, sorted(held))


def _parse(lines: Sequence[str]) -> dict[str, tuple[str, str, EntityFacts]]:
    """URI → ``(line, type, facts)`` of the records in ``lines``, as a sidecar load reads them."""
    found: dict[str, tuple[str, str, EntityFacts]] = {}
    for line in lines:
        document = parse_line(line)
        if document is None:
            continue
        cleaned = clean_ids(document)
        if cleaned.invalid:
            continue
        record = cleaned.document
        if record["id"] not in found:  # the first line with an id is the one that was loaded
            type_name = record["type"]
            found[record["id"]] = line, type_name, facts_of(type_name, record)
    return found


async def fill_lines(conn: asyncpg.Connection, dataset_id: str, lines: Sequence[str]) -> Filled:
    """Add the missing entities of a sidecar dataset that ``lines`` of its source file describe.

    The labels of the row are among the names in any case: the file may have changed since.
    """
    found = await asyncio.to_thread(_parse, lines)
    async with conn.transaction():
        wanted = await _missing(conn, list(found), dataset_id)
        if not wanted:
            return Filled()
        rows = await _lock(conn, wanted)
        entities = []
        for row in rows:
            facts = found[row["uri"]][2]
            names = distinct_names((*facts.names, *label_names(row)))
            entities.append(_entity(row["uri"], row["type"], facts._replace(names=names)))
        await conn.executemany(_ADD, entities)
    held = set(wanted) - {row["uri"] for row in rows}
    return Filled(len(entities), 0, [found[uri][0] for uri in sorted(held)])


async def index_batches(conn: asyncpg.Connection, limit: int, batches: int) -> int:
    """``index_pending`` up to ``batches`` times; the entities done (0: none could be had)."""
    done = 0
    for _ in range(batches):
        count = await index_pending(conn, limit=limit)
        done += count
        if count == 0:
            break
    return done


# --- running batches here or in processes -------------------------------------------------------

_Task = Callable[..., Awaitable[Any]]
_WORKER: tuple[asyncio.AbstractEventLoop, asyncpg.Connection] | None = None


async def bulk_connection(dsn: str) -> asyncpg.Connection:
    """A connection for the batches of a rebuild. The tables grow from nothing under it, so no
    plan made for an empty table may be kept; a lost commit is found again by the next build."""
    return await asyncpg.connect(
        dsn,
        server_settings={
            "plan_cache_mode": "force_custom_plan",
            "enable_seqscan": "off",
            "synchronous_commit": "off",
        },
    )


def _init_worker(dsn: str) -> None:
    global _WORKER
    loop = asyncio.new_event_loop()
    _WORKER = loop, loop.run_until_complete(bulk_connection(dsn))


def _run_task(task: _Task, args: tuple[Any, ...]) -> Any:
    assert _WORKER is not None, "this function runs in a pool started with _init_worker"
    loop, conn = _WORKER
    return loop.run_until_complete(task(conn, *args))


class Runner:
    """Runs batch functions ``task(conn, *args)`` on ``conn``, or in ``workers`` processes."""

    def __init__(self, conn: asyncpg.Connection, dsn: str, workers: int = 1) -> None:
        self.conn = conn
        self.workers = workers
        self._pool = (
            ProcessPoolExecutor(
                workers,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=_init_worker,
                initargs=(dsn,),
            )
            if workers > 1
            else None
        )

    async def run(self, jobs: AsyncIterator[tuple[Any, ...]]) -> AsyncIterator[Any]:
        """The result of each ``(task, *args)`` of ``jobs``, in any order; ``jobs`` may use
        ``conn``."""
        if self._pool is None:
            async for task, *args in jobs:
                yield await task(self.conn, *args)
            return
        loop = asyncio.get_running_loop()
        pending: set[asyncio.Future[Any]] = set()
        async for task, *args in jobs:
            pending.add(loop.run_in_executor(self._pool, _run_task, task, tuple(args)))
            if len(pending) > 2 * self.workers:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for future in done:
                    yield future.result()
        for future in asyncio.as_completed(pending):
            yield await future

    def close(self) -> None:
        """Stop the processes."""
        if self._pool is not None:
            self._pool.shutdown(cancel_futures=True)


# --- fill and index -----------------------------------------------------------------------------


@dataclass
class Tally:
    """The counts of one build or repair."""

    filled: int = 0
    labels_only: int = 0
    indexed: int = 0
    left_locked: int = 0
    """Missing or pending entities that could not be done because their rows stayed locked."""
    unreadable: dict[str, str] = field(default_factory=dict)
    """Sidecar dataset → why its source file could not be read."""
    started: float = field(default_factory=time.monotonic)
    _reported: float = field(default_factory=time.monotonic)

    def progress(self) -> None:
        """Say where the build is, on stderr, every ``PROGRESS_SECONDS``."""
        now = time.monotonic()
        if now - self._reported >= PROGRESS_SECONDS:
            self._reported = now
            print(
                f"autocomplete: {self.filled} entities filled, {self.indexed} indexed, "
                f"{now - self.started:.0f} s",
                file=sys.stderr,
            )

    def add(self, filled: Filled) -> None:
        self.filled += filled.added
        self.labels_only += filled.labels_only
        self.progress()

    @property
    def complete(self) -> bool:
        """Whether nothing was left undone (the exit code)."""
        return not self.left_locked and not self.unreadable


async def _settle(runner: Runner, tally: Tally, task: _Task, *args: Any) -> None:
    """Repeat a fill batch on what it missed; count what is still held at the end. The last
    argument is the list of URIs or lines."""
    *fixed, items = args
    for _ in range(RETRY_PASSES):
        if not items:
            return
        await asyncio.sleep(RETRY_PAUSE_SECONDS)
        missed: list[str] = []
        for start in range(0, len(items), FILL_BATCH):
            result = await task(runner.conn, *fixed, items[start : start + FILL_BATCH])
            tally.add(result)
            missed.extend(result.missed)
        items = missed
    tally.left_locked += len(items)


def open_source(source: str | None) -> IO[str]:
    """Open a dataset's source file, compressed or not; ``SourceUnreadable`` if it cannot be."""
    if not source:
        raise SourceUnreadable("the dataset's manifest names no source file")
    path = Path(source)
    try:
        with path.open("rb") as probe:
            compressed = probe.read(2) == b"\x1f\x8b"
        if compressed:
            return gzip.open(path, "rt", encoding="utf-8")
        return path.open("r", encoding="utf-8")
    except UNREADABLE as error:
        raise SourceUnreadable(f"{type(error).__name__}: {error}") from error


def next_lines(handle: IO[str]) -> list[str]:
    """Up to ``FILL_BATCH`` more lines (none at the end); ``SourceUnreadable`` as above."""
    try:
        return list(islice(handle, FILL_BATCH))
    except UNREADABLE as error:
        raise SourceUnreadable(f"{type(error).__name__}: {error}") from error


async def _fill_source(runner: Runner, tally: Tally, dataset_id: str, source: str | None) -> None:
    """Add a live dataset's missing entities from its source file, as far as it can be read."""
    missed: list[str] = []

    async def jobs() -> AsyncIterator[tuple[Any, ...]]:
        with await asyncio.to_thread(open_source, source) as handle:
            while lines := await asyncio.to_thread(next_lines, handle):
                yield fill_lines, dataset_id, lines

    try:
        async for result in runner.run(jobs()):
            tally.add(result)
            missed.extend(result.missed)
    except SourceUnreadable as error:
        tally.unreadable[dataset_id] = f"{source}: {error}"[:500]
    await _settle(runner, tally, fill_lines, dataset_id, missed)


async def fill(runner: Runner, tally: Tally) -> None:
    """Add every missing entity, ``pending`` (module docstring)."""
    live = {row["id"]: row["source"] for row in await runner.conn.fetch(_LIVE)}
    from_file: set[str] = set()
    missed: list[str] = []

    async def pages(skip: Callable[[str], bool]) -> AsyncIterator[tuple[Any, ...]]:
        after = ""
        uris: list[str] = []
        while page := await runner.conn.fetch(_PAGE, after, FILL_BATCH):
            after = page[-1]["uri"]
            uris.extend(r["uri"] for r in page if not r["done"] and not skip(r["source"]))
            if len(uris) >= FILL_BATCH:
                yield fill_labels, uris
                uris = []
        if uris:
            yield fill_labels, uris

    def of_a_file(source: str) -> bool:
        if source in live:
            from_file.add(source)
        return source in live

    async for result in runner.run(pages(of_a_file)):
        tally.add(result)
        missed.extend(result.missed)
    await _settle(runner, tally, fill_labels, missed)
    if from_file:
        held = tally.left_locked
        for dataset_id in sorted(from_file):
            await _fill_source(runner, tally, dataset_id, live[dataset_id])
        if tally.left_locked > held:
            return  # a held row may be in the file: the next fill decides about the rest
        # Members the file does not have (a refresh without --prune), or all if it is unreadable.
        missed = []
        async for result in runner.run(pages(lambda source: source not in from_file)):
            tally.add(result)
            missed.extend(result.missed)
        await _settle(runner, tally, fill_labels, missed)


async def _index_free(runner: Runner, tally: Tally, limit: int) -> None:
    """Index pending entities until a batch finds none that it could have."""
    exhausted = False

    async def jobs() -> AsyncIterator[tuple[Any, ...]]:
        while not exhausted:
            yield index_batches, limit, TASK_BATCHES

    async for done in runner.run(jobs()):
        tally.indexed += done
        exhausted = exhausted or done == 0
        tally.progress()


async def index(runner: Runner, tally: Tally, *, limit: int = INDEX_BATCH) -> None:
    """Index every pending entity; those another transaction holds are tried again."""
    for attempt in range(RETRY_PASSES + 1):
        if attempt:
            await asyncio.sleep(RETRY_PAUSE_SECONDS)
        await _index_free(runner, tally, limit)
        left = await count_pending(runner.conn)
        if not left:
            return
    tally.left_locked += left


# --- the build ----------------------------------------------------------------------------------


class Counts(NamedTuple):
    """How far the tables are."""

    missing: int
    pending: int
    indexed: int

    @property
    def todo(self) -> int:
        return self.missing + self.pending


async def read_counts(conn: asyncpg.Connection) -> Counts:
    """Missing, pending and indexed entities (reads two whole indexes)."""
    row = await conn.fetchrow(_COUNT_ENTITIES)
    return Counts(await conn.fetchval(_COUNT_MISSING), row["pending"], row["indexed"])


async def count_pending(conn: asyncpg.Connection) -> int:
    """Entities whose names are not indexed yet (a small index has them)."""
    return int(await conn.fetchval(_COUNT_PENDING))


async def read_indexes(conn: asyncpg.Connection) -> dict[str, bool]:
    """Read index → whether it is valid; one that does not exist is absent."""
    rows = await conn.fetch(_VALID_INDEXES, list(READ_INDEXES))
    return {row["relname"]: row["indisvalid"] for row in rows}


class Mode(NamedTuple):
    """How a build runs (``choose_mode``)."""

    rebuild: bool
    truncate: bool
    drop_indexes: bool


def choose_mode(
    state: IndexState, counts: Counts, *, rebuild_indexes: bool = False, full: bool = False
) -> Mode:
    """The mode for the state and what there is to do.

    ``truncate`` when asked for (``--full``), and always when the rows are folded by another
    ``FOLD_VERSION``. Rebuild mode then, when asked for, when the tables are not ready, or when at
    least ``REBUILD_THRESHOLD`` entities are to be done and as many as are done. The indexes that
    exist are kept when an interrupted rebuild had little but the others left to do.
    """
    truncate = full or state.fold_version not in (None, FOLD_VERSION)
    large = counts.todo >= REBUILD_THRESHOLD and counts.todo >= counts.indexed
    asked = rebuild_indexes or truncate
    rebuild = asked or large or not state.ready
    drop = asked or (rebuild and counts.todo > counts.indexed // 10)
    return Mode(rebuild, truncate, drop)


def _now() -> str:
    return datetime.now(UTC).isoformat()


async def _begin_rebuild(conn: asyncpg.Connection, state: IndexState, mode: Mode) -> str:
    """Set ``building``, and truncate if asked; return ``started_at``.

    Before the indexes go or the tables are emptied, wait until no ``api`` process believes
    ``ready`` any more (issue #325). Also when the state is ``building`` already: the build that set
    it may have been interrupted in this wait. Until the tables are emptied the state keeps the
    ``fold_version`` of their rows, by which the next build knows that they must be.

    A rebuild that continues an interrupted one keeps its ``started_at``: ``repair --since`` that
    time covers whatever was published since the first batch was read.
    """
    resumed = state.state == BUILDING and not mode.truncate
    started_at = (state.started_at if resumed else None) or _now()
    if mode.drop_indexes and state.state is not None:
        await _write_state(conn, BUILDING, started_at, None, fold_version=state.fold_version)
        await asyncio.sleep(DROP_DELAY_S)
    async with conn.transaction():
        await _write_state(conn, BUILDING, started_at, None)
        if mode.truncate:
            await conn.execute(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY")
    return started_at


async def _write_state(
    conn: asyncpg.Connection,
    state: str,
    started_at: str,
    finished_at: str | None,
    *,
    fold_version: int | None = None,
) -> None:
    value = {
        "state": state,
        "fold_version": FOLD_VERSION if fold_version is None else fold_version,
        "started_at": started_at,
        "finished_at": finished_at,
    }
    await set_sync_state(conn, {STATE_KEY: value})


async def _drop_indexes(conn: asyncpg.Connection, *, only_invalid: bool) -> None:
    for name, valid in (await read_indexes(conn)).items():
        if not (only_invalid and valid):
            await conn.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")


async def _create_indexes(conn: asyncpg.Connection) -> dict[str, float]:
    """Create the read indexes that do not exist; seconds for each."""
    seconds = {}
    present = await read_indexes(conn)
    await conn.execute("SET maintenance_work_mem = '512MB'")
    for name, definition in READ_INDEXES.items():
        if name not in present:
            started = time.monotonic()
            await conn.execute(f"CREATE INDEX CONCURRENTLY {name} ON {definition}")
            seconds[name] = round(time.monotonic() - started, 1)
    await conn.execute("RESET maintenance_work_mem")
    return seconds


def default_workers() -> int:
    """Half the CPUs."""
    return max((os.cpu_count() or 2) // 2, 1)


async def build(
    database_url: str,
    *,
    rebuild_indexes: bool = False,
    full: bool = False,
    workers: int | None = None,
) -> dict[str, Any]:
    """Fill and index the names tables; return the summary (``complete``: nothing left undone).

    Raises ``BuildRunning`` when another build or repair holds the lock.
    """
    dsn = asyncpg_dsn(database_url)
    conn = await asyncpg.connect(dsn)
    try:
        async with build_lock(conn):
            state, counts = await read_state(conn), await read_counts(conn)
            mode = choose_mode(state, counts, rebuild_indexes=rebuild_indexes, full=full)
            if mode.rebuild:
                summary = await _rebuild(conn, dsn, state, counts, mode, workers)
            else:
                summary = await _incremental(conn, dsn)
            after = await conn.fetchrow(_COUNT_ENTITIES)
    finally:
        await conn.close()
    return {**summary, "entities": after["indexed"], "pending": after["pending"]}


def _summary(mode: str, tally: Tally, started_at: str) -> dict[str, Any]:
    return {
        "command": "autocomplete build",
        "mode": mode,
        "started_at": started_at,
        "filled": tally.filled,
        "labels_only": tally.labels_only,
        "indexed": tally.indexed,
        "left_locked": tally.left_locked,
        "unreadable_sources": tally.unreadable,
        "complete": tally.complete,
        "seconds": round(time.monotonic() - tally.started, 2),
    }


async def catch_up(conn: asyncpg.Connection, dsn: str, tally: Tally) -> None:
    """Fill and index what is missing or pending, with the read indexes in place."""
    runner = Runner(conn, dsn)
    await fill(runner, tally)
    await index(runner, tally, limit=ONLINE_BATCH)


async def _incremental(conn: asyncpg.Connection, dsn: str) -> dict[str, Any]:
    started_at, tally = _now(), Tally()
    await catch_up(conn, dsn, tally)
    return _summary("incremental", tally, started_at)


async def _rebuild(
    conn: asyncpg.Connection,
    dsn: str,
    state: IndexState,
    counts: Counts,
    mode: Mode,
    workers: int | None,
) -> dict[str, Any]:
    todo = counts.missing + counts.pending + (counts.indexed if mode.truncate else 0)
    print(
        f"autocomplete: rebuilding the names index ({todo} entities to do); "
        "suggestions answer 503 until it is finished",
        file=sys.stderr,
    )
    tally, phases = Tally(), {}
    mark = time.monotonic()

    def phase(name: str) -> None:
        nonlocal mark
        phases[name] = round(time.monotonic() - mark, 1)
        mark = time.monotonic()

    started_at = await _begin_rebuild(conn, state, mode)
    await _drop_indexes(conn, only_invalid=not mode.drop_indexes)
    # No more processes than there is work for: starting one costs about a second.
    count = min(workers or default_workers(), todo // (2 * FILL_BATCH) + 1)
    bulk = await bulk_connection(dsn)
    runner = Runner(bulk, dsn, count)
    try:
        await fill(runner, tally)
        phase("fill")
        await index(runner, tally)
        phase("index")
    finally:
        await asyncio.to_thread(runner.close)
        await bulk.close()
    indexes = await _create_indexes(conn)
    phase("create_indexes")
    for table in TABLES:
        await conn.execute(f"VACUUM (ANALYZE) {table}")
    phase("vacuum")
    # What was published, loaded or locked meanwhile; only what is still held now counts as left.
    tally.left_locked = 0
    await catch_up(conn, dsn, tally)
    phase("catch_up")
    await _write_state(conn, READY, started_at, _now())
    return {
        **_summary("rebuild", tally, started_at),
        "workers": count,
        "truncated": mode.truncate,
        "phase_seconds": phases,
        "index_seconds": indexes,
    }


async def status(database_url: str) -> dict[str, Any]:
    """The state, the counts, the indexes and the sizes of the names tables."""
    conn = await asyncpg.connect(asyncpg_dsn(database_url))
    try:
        raw = await conn.fetchval("SELECT value::text FROM sync_state WHERE key = $1", STATE_KEY)
        state = await read_state(conn)
        counts = await read_counts(conn)
        indexes = await read_indexes(conn)
        sizes = await conn.fetch(
            "SELECT relname, pg_table_size(oid) AS rows, pg_indexes_size(oid) AS indexes "
            "FROM pg_class WHERE relname = ANY($1::text[]) "
            "AND relnamespace = current_schema()::regnamespace ORDER BY relname",
            list(TABLES),
        )
        running = await build_running(conn)
    finally:
        await conn.close()
    return {
        "command": "autocomplete status",
        "ready": state.ready,
        "state": None if raw is None else json.loads(raw),
        "fold_version": FOLD_VERSION,
        "build_running": running,
        **counts._asdict(),
        "indexes": {name: indexes.get(name) for name in READ_INDEXES},
        "bytes": {
            row["relname"]: {"table": row["rows"], "indexes": row["indexes"]} for row in sizes
        },
        "note": "The names of a sidecar entity are checked against its labels only, not against "
        "every name in the dataset's source file.",
    }
