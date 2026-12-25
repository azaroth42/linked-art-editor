"""``lae relabel``: bring the stored labels to what this code would write (contract 1.19c §5).

For an upgrade that changes the rule of the labels (``LABELS_VERSION``), after
``LAE_LABEL_LANGUAGE`` was changed, and after a concept here became, or ceased to be, a language or
Primary Name (``deploy/README.md``, "Recomputing the stored labels"). Contracts
``docs/contracts/1.19b-relabel.md`` and ``1.19c-language-and-equivalents.md``; ADR-0038, ADR-0082.

**What a row becomes** (``labels`` and ``default_label`` of ``entity_labels``):

- **A record here:** ``labels_from_record`` of its published document, whatever its status: exactly
  what publish writes. A ``local`` row without a record is left alone (``no_record``).
- **An entity of a sidecar dataset:** what a load would store (``lae.sidecar.build.entity_labels``),
  from the file the dataset was loaded from (``manifest.source``). The row itself cannot say: it has
  one label per language, not which names there were nor which was primary. A file that cannot be
  read, or that is not the one that was loaded, fails the run for that dataset: its other rows are
  left as they are, the summary says why, the rest is done, and the run is not ``complete``. Rows
  of an earlier version that the file never had (``manifest.stale``) are ``not_in_file``.
- **Any other row** (the terms of ``lae bootstrap aat-labels``) keeps its labels; its default label
  follows the label language (``lae.labels.defaults``), or stays (``kept``).

**What it writes.** Those two columns, through one raw ``UPDATE`` (no ORM: ``updated_at`` must not
move, ``lae autocomplete repair --since`` takes it for the time of the last publish), and only where
they differ. Not ``records``, revisions, the outbox, drafts, the autocomplete tables or QLever:
published records keep their root ``_label`` until they are next published. A complete run also
writes ``sync_state.labels`` (``lae.labels.state``), and every run that reaches its end moves one
``vocabularies`` row's ``updated_at``, so that every ``api`` process rebuilds its bundle.

**Publishes go on meanwhile.** Each batch is one short transaction, and only for rows that differ:

1. ``_look`` reads rows and records in one statement, so in one snapshot, without a lock. A row that
   is right there needs nothing: whoever writes it later writes it right.
2. Those that differ are locked (``_lock``, ``FOR UPDATE SKIP LOCKED``) and only then, in a
   statement of its own, their records are read again (``_records``), the labels computed and
   written (``_apply``). A publish either committed before the lock, and its version is read, or it
   waits for this batch and then writes its own labels.

So the run waits for nobody, and a publish waits for at most one batch. Rows another transaction
held are tried again after a pause, up to ``retry_passes`` times; one still held is
``skipped_locked``. For a sidecar entity the batch also checks, under the lock, that the dataset is
still the version the file belongs to; if a load replaced it, the dataset is done again.

**Interrupting it is safe**, at any moment: each batch stands on its own, and there is nothing to
resume but to run it again, which passes over what is right. One run at a time
(``RELABEL_LOCK``), and none while a bulk load runs: that one writes by the concepts it knew when it
started.
"""

from __future__ import annotations

import asyncio
import contextlib
import getpass
import time
from collections.abc import AsyncIterator, Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO, Any, Final, NamedTuple
from uuid import UUID

import asyncpg
import orjson

from lae.admin.audit import write_admin_audit_conn
from lae.autocomplete.build import SourceUnreadable, lock_held, next_lines, open_source
from lae.bootstrap.common import LOAD_LOCK, asyncpg_dsn
from lae.bootstrap.sanitize import clean_ids
from lae.labels.defaults import LOCAL_SOURCE, SOURCE_LANGUAGES, default_label_from_labels
from lae.labels.extract import labels_from_record
from lae.labels.state import read_labels_state, wanted_state, write_labels_state
from lae.logging import get_logger
from lae.rdf.sanitize import clean_iri
from lae.sidecar.build import entity_labels, parse_line
from lae.sidecar.datasets import DUPLICATE_ID
from lae.vocab.equivalents import Equivalents
from lae.vocab.recognised import load_recognised

RELABEL_BATCH: Final = 500
"""Rows per batch (and at most per transaction)."""
RETRY_PASSES: Final = 5
"""Passes over the rows another transaction held, after the last page."""
RETRY_PAUSE_SECONDS: Final = 2.0
"""Pause before each retry pass."""
PROGRESS_SECONDS: Final = 10.0
"""``relabel_progress`` is logged this often."""
SINCE_MARGIN: Final = timedelta(minutes=10)
"""``since`` goes back this much further: ``updated_at`` is when a transaction began, and one that
began before the given time may have written its row after a run passed it."""
MAX_DEFERRED: Final = 100_000
"""Entities of one dataset kept in memory to be tried again; more are ``skipped_locked`` at once."""
DATASET_ATTEMPTS: Final = 3
"""How often a dataset is begun when loads keep replacing it."""

RELABEL_LOCK: Final = 0x1AE0_0368
"""Session advisory lock: one run at a time per database. Two could finish in the wrong order, and
the older one's concepts be taken for the state of the newer one's rows."""

_PAGE: Final = """
SELECT uri FROM entity_labels
WHERE uri > $1 AND source NOT IN (SELECT id FROM sidecar_datasets WHERE graph_iri IS NOT NULL)
ORDER BY uri LIMIT $2
"""
_SINCE: Final = (
    "SELECT uri, updated_at FROM entity_labels WHERE source = 'local' "
    "AND updated_at >= $1 AND (updated_at, uri) > ($1, $2) ORDER BY updated_at, uri LIMIT $3"
)
_LOOK: Final = """
SELECT e.uri, e.source, e.labels::text AS labels, e.default_label, r.data::text AS data
FROM entity_labels AS e LEFT JOIN records AS r ON r.uri = e.uri AND e.source = 'local'
WHERE e.uri = ANY($1::text[])
"""
_LOCK: Final = (
    "SELECT uri, source, labels::text AS labels, default_label "
    "FROM entity_labels WHERE uri = ANY($1::text[]) FOR UPDATE SKIP LOCKED"
)
_RECORDS: Final = "SELECT uri, data::text AS data FROM records WHERE uri = ANY($1::text[])"
_APPLY: Final = (
    "UPDATE entity_labels AS e SET labels = v.labels::jsonb, default_label = v.label "
    "FROM unnest($1::text[], $2::text[], $3::text[]) AS v(uri, labels, label) WHERE e.uri = v.uri"
)
_PRESENT: Final = "SELECT uri FROM entity_labels WHERE uri = ANY($1::text[])"
_DATASETS: Final = """
SELECT id, graph_iri, manifest ->> 'source' AS source,
       coalesce((manifest ->> 'stale')::bigint, 0) AS stale,
       coalesce(manifest -> 'rejected', '{}') ? $1 AS duplicates
FROM sidecar_datasets WHERE graph_iri IS NOT NULL ORDER BY id
"""
_VERSION: Final = "SELECT graph_iri FROM sidecar_datasets WHERE id = $1"
_COUNT_SOURCE: Final = "SELECT count(*) FROM entity_labels WHERE source = $1"
_TOTAL: Final = "SELECT reltuples::bigint FROM pg_class WHERE oid = 'entity_labels'::regclass"
_TOUCH_REGISTRY: Final = (
    "UPDATE vocabularies SET updated_at = clock_timestamp() "
    "WHERE id = (SELECT id FROM vocabularies ORDER BY id LIMIT 1)"
)

LOGGER_NAME: Final = "lae.labels.relabel"
"""The logger of the run (progress); the audit trail is the ``admin_audit_log`` row."""

AUDIT_ACTION: Final = "labels.relabel"
"""``admin_audit_log.action`` of a run that is not a dry run (Step 2.17)."""


class RelabelBusy(RuntimeError):
    """Another ``lae relabel``, or a bulk load, is running on this database."""


class _Stopped(Exception):
    """The caller asked the run to end."""


class _Replaced(Exception):
    """A load made another version of the dataset live."""


# --- the sidecar datasets ------------------------------------------------------------------------


class LiveDataset(NamedTuple):
    """A live sidecar dataset."""

    id: str
    graph_iri: str
    source: str | None
    stale: int
    """Rows its load left that are not in its file (``manifest.stale``)."""
    duplicates: bool
    """Its load met an id twice."""


async def live_datasets(conn: asyncpg.Connection) -> list[LiveDataset]:
    """The sidecar datasets whose rows come from a file."""
    return [LiveDataset(**dict(row)) for row in await conn.fetch(_DATASETS, DUPLICATE_ID)]


# --- the rule ------------------------------------------------------------------------------------


class Label(NamedTuple):
    """The two columns."""

    labels: Any
    """``{tag: label}``; whatever JSON a stored row holds."""
    default_label: str


def stored_label(row: Mapping[str, Any]) -> Label:
    """What a row of ``_LOOK`` or ``_LOCK`` holds."""
    return Label(orjson.loads(row["labels"]), row["default_label"])


def rule_label(
    source: str, stored: Label, data: str | None, label_language: str, known: Equivalents
) -> Label | None:
    """What a row that no dataset's file describes must hold; ``None``: it is left alone.

    ``data`` is the document of the record with its URI (``local`` rows only).
    """
    if source == LOCAL_SOURCE:
        if data is None:
            return None
        return Label(*labels_from_record(orjson.loads(data), label_language, known))
    labels = stored.labels if isinstance(stored.labels, dict) else {}
    found = default_label_from_labels(labels, label_language, SOURCE_LANGUAGES.get(source))
    return None if found is None else Label(stored.labels, found)


def file_labels(
    lines: Sequence[str],
    dataset_id: str,
    label_language: str,
    wanted: Collection[str] | None = None,
) -> dict[str, Label]:
    """URI → what a load of ``lines`` of a dataset's file stores, of all entities or those
    ``wanted``; the first line of a URI counts. A line a load refuses is passed over."""
    found: dict[str, Label] = {}
    for line in lines:
        document = parse_line(line)
        if document is None or (wanted is not None and clean_iri(document["id"]) not in wanted):
            continue
        try:
            cleaned = clean_ids(document)
            uri = cleaned.document["id"]
            if not cleaned.invalid and uri not in found:
                found[uri] = Label(*entity_labels(cleaned.document, dataset_id, label_language))
        except Exception:  # noqa: BLE001 - a load rejects such a record too (build_batch)
            continue
    return found


async def file_batches(
    dataset: LiveDataset, label_language: str, wanted: set[str] | None = None
) -> AsyncIterator[dict[str, Label]]:
    """``file_labels`` of the file of ``dataset``, some lines at a time. ``wanted`` is emptied as
    its entities are found, and the file is read no further than the last of them.

    Raises ``SourceUnreadable``, perhaps after some batches.
    """
    # Memory grows with the file only if its load says that there is a reason.
    seen: set[str] | None = set() if dataset.duplicates and wanted is None else None
    with await asyncio.to_thread(open_source, dataset.source) as handle:
        while (wanted is None or wanted) and (lines := await asyncio.to_thread(next_lines, handle)):
            found = await asyncio.to_thread(file_labels, lines, dataset.id, label_language, wanted)
            if seen is not None:
                found = {uri: label for uri, label in found.items() if uri not in seen}
                seen.update(found)
            if wanted is not None:
                wanted.difference_update(found)
            yield found


# --- the steps of one batch (tests park a run between them) --------------------------------------


async def _page(conn: asyncpg.Connection, after: str, limit: int) -> list[str]:
    """The next ``limit`` URIs of ``entity_labels`` after ``after``, in index order (no lock),
    without those of live sidecar datasets."""
    rows = await conn.fetch(_PAGE, after, limit)
    return [row["uri"] for row in rows]


async def _look(conn: asyncpg.Connection, uris: Sequence[str]) -> list[asyncpg.Record]:
    """The rows of ``uris`` and their records, in one snapshot (no lock)."""
    rows: list[asyncpg.Record] = await conn.fetch(_LOOK, list(uris))
    return rows


async def _lock(conn: asyncpg.Connection, uris: Sequence[str]) -> list[asyncpg.Record]:
    """Lock and read the rows of ``uris`` that no other transaction holds."""
    rows: list[asyncpg.Record] = await conn.fetch(_LOCK, list(uris))
    return rows


async def _records(conn: asyncpg.Connection, uris: Sequence[str]) -> dict[str, str]:
    """``uri → records.data`` (JSON text, whole) of the records of ``uris``.

    A statement of its own, sent after ``_lock`` has returned.
    """
    if not uris:
        return {}
    rows = await conn.fetch(_RECORDS, list(uris))
    return {row["uri"]: row["data"] for row in rows}


class Change(NamedTuple):
    """One row to write."""

    uri: str
    source: str
    old: Label
    new: Label


async def _apply(conn: asyncpg.Connection, changes: Sequence[Change]) -> None:
    """Write the two columns of each row of ``changes``: the only write to ``entity_labels``."""
    if changes:
        await conn.execute(
            _APPLY,
            [change.uri for change in changes],
            [
                orjson.dumps(change.new.labels, option=orjson.OPT_SORT_KEYS).decode()
                for change in changes
            ],
            [change.new.default_label for change in changes],
        )


# --- counting ------------------------------------------------------------------------------------


@dataclass
class _Tally:
    """The counts of one run, or of a part of it."""

    rows: int = 0
    changed: dict[str, int] = field(default_factory=dict)
    changed_labels: int = 0
    changed_default: int = 0
    unchanged: int = 0
    no_record: int = 0
    kept: int = 0
    retried: int = 0
    skipped_locked: int = 0
    gone: int = 0
    not_in_file: int = 0
    unread: int = 0
    sidecars: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def changed_total(self) -> int:
        return sum(self.changed.values())

    def change(self, change: Change) -> None:
        self.changed[change.source] = self.changed.get(change.source, 0) + 1
        self.changed_labels += change.old.labels != change.new.labels
        self.changed_default += change.old.default_label != change.new.default_label

    def add(self, other: _Tally) -> None:
        for name, value in vars(other).items():
            if isinstance(value, int):
                setattr(self, name, getattr(self, name) + value)
        for source, count in other.changed.items():
            self.changed[source] = self.changed.get(source, 0) + count
        self.sidecars.update(other.sidecars)

    @property
    def complete(self) -> bool:
        """Whether every row this run is about is now by the rule."""
        failed = any("error" in dataset for dataset in self.sidecars.values())
        return not self.skipped_locked and not failed


def _chunks(items: Sequence[Any], size: int) -> Iterator[Sequence[Any]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


# --- a run ---------------------------------------------------------------------------------------


@dataclass
class _Run:
    """What every part of one run uses."""

    conn: asyncpg.Connection
    label_language: str
    known: Equivalents
    dry_run: bool
    batch: int
    retry_passes: int
    retry_pause: float
    report: IO[bytes] | None
    stop: Callable[[], bool] | None
    total: int = 0
    tally: _Tally = field(default_factory=_Tally)
    started: float = field(default_factory=time.monotonic)
    reported: float = field(default_factory=time.monotonic)

    def check_stop(self) -> None:
        if self.stop is not None and self.stop():
            raise _Stopped

    def progress(self, tally: _Tally, **where: Any) -> None:
        """Log where the run is, every ``PROGRESS_SECONDS``. ``tally``: of the part under way."""
        now = time.monotonic()
        if now - self.reported < PROGRESS_SECONDS:
            return
        self.reported = now
        parts = (tally,) if tally is self.tally else (self.tally, tally)
        rows = sum(part.rows for part in parts)
        get_logger(LOGGER_NAME).info(
            "relabel_progress",
            rows=rows,
            of_about=self.total,
            changed_total=sum(part.changed_total for part in parts),
            rows_per_s=round(rows / max(now - self.started, 1e-9)),
            **where,
        )

    def write_lines(self, changes: Sequence[Change]) -> None:
        if self.report is None or not changes:
            return
        for change in sorted(changes, key=lambda change: change.uri):
            line = {
                "uri": change.uri,
                "source": change.source,
                "old": change.old.default_label,
                "new": change.new.default_label,
                "old_labels": change.old.labels,
                "new_labels": change.new.labels,
            }
            self.report.write(orjson.dumps(line, option=orjson.OPT_SORT_KEYS) + b"\n")
        self.report.flush()

    # --- records here, and rows without a file ---

    def _compute(
        self, rows: Sequence[Any], records: Mapping[str, str | None], tally: _Tally
    ) -> list[Change]:
        changes: list[Change] = []
        for row in rows:
            uri, source, old = row["uri"], row["source"], stored_label(row)
            new = rule_label(source, old, records.get(uri), self.label_language, self.known)
            if new is None:
                if source == LOCAL_SOURCE:
                    tally.no_record += 1
                else:
                    tally.kept += 1
            elif new == old:
                tally.unchanged += 1
            else:
                changes.append(Change(uri, source, old, new))
        return changes

    async def _write_rows(self, uris: Sequence[str], tally: _Tally) -> list[str]:
        """Lock, read again, compute, write; the URIs that were not obtained."""
        found = _Tally()
        async with self.conn.transaction(isolation="read_committed"):
            rows = await _lock(self.conn, uris)
            local = [row["uri"] for row in rows if row["source"] == LOCAL_SOURCE]
            changes = self._compute(rows, await _records(self.conn, local), found)
            await _apply(self.conn, changes)
        self._written(changes, found, tally)
        obtained = {row["uri"] for row in rows}
        return [uri for uri in uris if uri not in obtained]

    def _written(self, changes: Sequence[Change], found: _Tally, tally: _Tally) -> None:
        for change in changes:
            found.change(change)
        tally.add(found)
        self.write_lines(changes)

    async def rows(self, uris: Sequence[str], tally: _Tally) -> list[str]:
        """Relabel the rows of ``uris``; return those another transaction holds."""
        tally.rows += len(uris)
        found = _Tally()
        rows = await _look(self.conn, uris)
        records = {row["uri"]: row["data"] for row in rows}
        changes = await asyncio.to_thread(self._compute, rows, records, found)
        found.gone += len(uris) - len(rows)
        if self.dry_run:
            self._written(changes, found, tally)
            return []
        tally.add(found)
        if not changes:
            return []
        return await self._write_rows([change.uri for change in changes], tally)

    async def pages(self, pages: AsyncIterator[list[str]]) -> None:
        """Relabel every row of ``pages``, then those that were held."""
        deferred: list[str] = []
        async for uris in pages:
            self.check_stop()
            deferred.extend(await self.rows(uris, self.tally))
            self.progress(self.tally, deferred=len(deferred), last_uri=uris[-1])
        await self._settle(deferred, self._write_rows, self.tally)

    async def _settle(self, deferred: list[Any], write: Any, tally: _Tally) -> None:
        """``write`` again what was held, ``retry_passes`` times; count what still is."""
        for _ in range(self.retry_passes):
            if not deferred:
                return
            await asyncio.sleep(self.retry_pause)
            still: list[Any] = []
            for chunk in _chunks(deferred, self.batch):
                self.check_stop()
                missed = await write(chunk, tally)
                tally.retried += len(chunk) - len(missed)
                still.extend(missed)
            deferred = still
        await self._give_up(deferred, tally)

    async def _give_up(self, held: Sequence[Any], tally: _Tally) -> None:
        uris = [item if isinstance(item, str) else item[0] for item in held]
        present = len(await self.conn.fetch(_PRESENT, uris)) if uris else 0
        tally.skipped_locked += present
        tally.gone += len(uris) - present

    # --- the entities of a sidecar dataset ---

    async def dataset(self, dataset: LiveDataset) -> None:
        """Relabel a live dataset from its file; begin again if a load replaces it meanwhile."""
        current: LiveDataset | None = dataset
        for _ in range(DATASET_ATTEMPTS):
            if current is None:
                return  # unloaded: its rows are gone
            tally = _Tally()
            try:
                await self._dataset(current, tally)
            except _Replaced:
                live = await live_datasets(self.conn)
                current = next((d for d in live if d.id == dataset.id), None)
                continue
            except _Stopped:
                self.tally.add(tally)
                raise
            self.tally.add(tally)
            return
        rows = await self.conn.fetchval(_COUNT_SOURCE, dataset.id)
        error = "loads replaced the dataset while it was relabelled"
        self.tally.add(
            _Tally(rows=rows, unread=rows, sidecars={dataset.id: {"rows": rows, "error": error}})
        )

    async def _dataset(self, dataset: LiveDataset, tally: _Tally) -> None:
        logger = get_logger(LOGGER_NAME)
        deferred: list[tuple[str, Label]] = []
        error: str | None = None

        async def write(entries: Sequence[tuple[str, Label]], into: _Tally) -> Any:
            return await self._write_entities(dataset, entries, into)

        try:
            async for found in file_batches(dataset, self.label_language):
                for entries in _chunks(list(found.items()), self.batch):
                    self.check_stop()
                    deferred.extend(await self._entities(dataset, entries, tally))
                if len(deferred) > MAX_DEFERRED:
                    await self._give_up(deferred, tally)
                    deferred = []
                self.progress(tally, deferred=len(deferred), dataset=dataset.id)
        except SourceUnreadable as problem:
            error = str(problem)[:500]
        await self._settle(deferred, write, tally)
        rows = await self.conn.fetchval(_COUNT_SOURCE, dataset.id)
        if await self.conn.fetchval(_VERSION, dataset.id) != dataset.graph_iri:
            raise _Replaced
        missing = max(rows - (tally.rows - tally.gone), 0)
        tally.rows += missing
        outcome: dict[str, Any] = {"source": dataset.source, "rows": rows}
        if error is not None:
            tally.unread += missing
            outcome |= {"unread": missing, "error": error}
        else:
            tally.not_in_file += missing
            outcome["not_in_file"] = missing
            if missing > dataset.stale:
                outcome["error"] = (
                    f"{missing} entities are not in the file, and its load left {dataset.stale}: "
                    "it is not the file the dataset was loaded from"
                )
        if "error" in outcome:
            logger.error("relabel_dataset_failed", dataset=dataset.id, **outcome)
        tally.sidecars[dataset.id] = outcome

    def _compare(
        self, dataset: LiveDataset, rows: Sequence[Any], wanted: Mapping[str, Label], tally: _Tally
    ) -> list[Change]:
        changes = []
        for row in rows:
            old, new = stored_label(row), wanted[row["uri"]]
            if old == new:
                tally.unchanged += 1
            else:
                changes.append(Change(row["uri"], dataset.id, old, new))
        return changes

    async def _entities(
        self, dataset: LiveDataset, entries: Sequence[tuple[str, Label]], tally: _Tally
    ) -> list[tuple[str, Label]]:
        """Relabel the dataset's rows among ``entries``; return those another transaction holds."""
        wanted = dict(entries)
        found = _Tally()
        rows = [r for r in await _look(self.conn, list(wanted)) if r["source"] == dataset.id]
        found.rows = len(rows)
        changes = self._compare(dataset, rows, wanted, found)
        if self.dry_run:
            self._written(changes, found, tally)
            return []
        tally.add(found)
        if not changes:
            return []
        return await self._write_entities(dataset, [(c.uri, c.new) for c in changes], tally)

    async def _write_entities(
        self, dataset: LiveDataset, entries: Sequence[tuple[str, Label]], tally: _Tally
    ) -> list[tuple[str, Label]]:
        wanted = dict(entries)
        found = _Tally()
        async with self.conn.transaction(isolation="read_committed"):
            rows = await _lock(self.conn, list(wanted))
            if await self.conn.fetchval(_VERSION, dataset.id) != dataset.graph_iri:
                raise _Replaced
            mine = [row for row in rows if row["source"] == dataset.id]
            changes = self._compare(dataset, mine, wanted, found)
            await _apply(self.conn, changes)
        found.gone += len(rows) - len(mine)  # another source took it over
        self._written(changes, found, tally)
        obtained = {row["uri"] for row in rows}
        return [entry for entry in entries if entry[0] not in obtained]


# --- which rows ----------------------------------------------------------------------------------


async def all_pages(conn: asyncpg.Connection, batch: int) -> AsyncIterator[list[str]]:
    """Every row that no dataset's file describes, ``batch`` URIs at a time."""
    after = ""
    while uris := await _page(conn, after, batch):
        after = uris[-1]
        yield uris


async def _pages_since(
    conn: asyncpg.Connection, batch: int, since: datetime
) -> AsyncIterator[list[str]]:
    after: tuple[datetime, str] = (since - SINCE_MARGIN, "")
    while rows := await conn.fetch(_SINCE, *after, batch):
        after = rows[-1]["updated_at"], rows[-1]["uri"]
        yield [row["uri"] for row in rows]


@contextlib.asynccontextmanager
async def _exclusive(conn: asyncpg.Connection) -> AsyncIterator[None]:
    """Hold ``RELABEL_LOCK`` (until the connection ends), or raise ``RelabelBusy``."""
    if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", RELABEL_LOCK):
        raise RelabelBusy("another lae relabel is running on this database")
    if await lock_held(conn, LOAD_LOCK):
        raise RelabelBusy("lae bootstrap load or rewrite-refs is running on this database")
    yield


def _operator() -> str | None:
    try:
        return getpass.getuser()
    except Exception:  # no user name in the environment or the password database
        return None


async def relabel(
    database_url: str,
    label_language: str,
    *,
    dry_run: bool = False,
    since: datetime | None = None,
    if_stale: bool = False,
    batch: int = RELABEL_BATCH,
    report_path: Path | None = None,
    retry_passes: int = RETRY_PASSES,
    retry_pause: float = RETRY_PAUSE_SECONDS,
    actor_id: UUID | None = None,
    stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Recompute the stored labels under ``label_language``; return the summary.

    ``label_language`` is ``Settings.label_language``. With ``dry_run`` nothing is written, no
    lock is taken and the registry is not touched; the counts and report lines are those a real
    run would give on the same data. ``report_path`` receives one JSON line per row changed.

    ``since``: only records whose row was written at or after it (and ``SINCE_MARGIN`` before),
    and ``sync_state.labels`` is left as it is. ``if_stale``: nothing, if that state is up to date
    (``up_to_date``); and no dataset's file is read if only the concepts here changed, because
    these files use the addresses of their authority. ``stop`` is asked between batches
    (``stopped``).

    ``complete`` is false when something is left undone: rows that stayed locked, a dataset whose
    file could not be used, or a run that was stopped. Raises ``RelabelBusy``.

    A run that is not a dry run writes one ``admin_audit_log`` row (Step 2.17): ``action``
    ``labels.relabel``, ``target`` the label language, ``actor_id`` (``None`` from the command
    line, where ``after.operator`` is the login name), ``after`` the summary, or
    ``{"failed": <exception type>, "operator"}`` when the run failed (best effort then).
    """
    if batch < 1:
        raise ValueError("batch must be at least 1")
    started = time.perf_counter()
    operator = _operator()
    options = {
        "label_language": label_language,
        "dry_run": dry_run,
        "since": since.isoformat() if since is not None else None,
        "batch": batch,
    }
    get_logger(LOGGER_NAME).info("relabel_started", **options, operator=operator)
    try:
        conn = await asyncpg.connect(
            asyncpg_dsn(database_url),
            # A lost commit is found by the next run; the state is written after all of them.
            server_settings={"synchronous_commit": "off"},
        )
        try:
            async with contextlib.nullcontext() if dry_run else _exclusive(conn):
                recognised = await load_recognised(conn)
                now = wanted_state(recognised.label_digest, label_language)
                before = await read_labels_state(conn)
                tally = _Tally()
                outcome = {"up_to_date": if_stale and before == now, "stopped": False}
                outcome |= {"registry_touched": False, "state_written": False}
                started_at = (await conn.fetchval("SELECT now()")).isoformat()

                def summary() -> dict[str, Any]:
                    return {
                        "command": "relabel",
                        **options,
                        "started_at": started_at,
                        "rows": tally.rows,
                        "changed": dict(sorted(tally.changed.items())),
                        "changed_total": tally.changed_total,
                        "changed_labels": tally.changed_labels,
                        "changed_default_label": tally.changed_default,
                        "unchanged": tally.unchanged,
                        "no_record": tally.no_record,
                        "kept": tally.kept,
                        "not_in_file": tally.not_in_file,
                        "unread": tally.unread,
                        "retried": tally.retried,
                        "skipped_locked": tally.skipped_locked,
                        "gone": tally.gone,
                        "sidecars": tally.sidecars,
                        **outcome,
                        "complete": tally.complete and not outcome["stopped"],
                        "report": str(report_path) if report_path is not None else None,
                        "seconds": round(time.perf_counter() - started, 2),
                    }

                if outcome["up_to_date"]:
                    get_logger(LOGGER_NAME).info("relabel_up_to_date", operator=operator)
                    return summary()
                only_concepts = before is not None and before._replace(concepts=now.concepts) == now
                files = since is None and not (if_stale and only_concepts)
                with report_path.open("wb") if report_path else contextlib.nullcontext() as report:
                    run = _Run(
                        conn,
                        label_language,
                        recognised.known,
                        dry_run=dry_run,
                        batch=batch,
                        retry_passes=retry_passes,
                        retry_pause=retry_pause,
                        report=report,
                        stop=stop,
                        total=await conn.fetchval(_TOTAL),
                        tally=tally,
                    )
                    try:
                        await _run(run, since, files=files)
                    except _Stopped:
                        outcome["stopped"] = True
                    except Exception as error:
                        if not dry_run:
                            with contextlib.suppress(Exception):
                                await write_admin_audit_conn(
                                    conn,
                                    actor_id=actor_id,
                                    action=AUDIT_ACTION,
                                    target=label_language,
                                    after={"failed": type(error).__name__, "operator": operator},
                                )
                        raise
                if not dry_run:
                    async with conn.transaction():
                        if not outcome["stopped"]:
                            touched = await conn.execute(_TOUCH_REGISTRY)
                            outcome["registry_touched"] = touched != "UPDATE 0"
                            if tally.complete and since is None:
                                await write_labels_state(conn, now)
                                outcome["state_written"] = True
                        await write_admin_audit_conn(
                            conn,
                            actor_id=actor_id,
                            action=AUDIT_ACTION,
                            target=label_language,
                            after={**summary(), "operator": operator},
                        )
                result = summary()
        finally:
            await conn.close()
    except BaseException as error:
        get_logger(LOGGER_NAME).error(
            "relabel_failed", error=type(error).__name__, operator=operator
        )
        raise
    get_logger(LOGGER_NAME).info("relabel_finished", **result, operator=operator)
    return result


async def _run(run: _Run, since: datetime | None, *, files: bool) -> None:
    if since is not None:
        await run.pages(_pages_since(run.conn, run.batch, since))
        return
    if files:
        for dataset in await live_datasets(run.conn):  # first: a missing file is known at once
            await run.dataset(dataset)
    await run.pages(all_pages(run.conn, run.batch))
