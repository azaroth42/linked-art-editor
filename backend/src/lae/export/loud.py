"""``lae export loud --out <dir>``: every published record as JSON-LD and N-Triples (Step 2.19).

A preservation download of the public data, in four files (ADR-0063):

- ``records.jsonl.gz``: one JSON-LD document per line, each the record exactly as ``/id/{uuid}``
  serves it as ``application/ld+json`` minus the transcluded labels: the stored current version
  after ``strip_internal_iris`` (applied here and nowhere else on this path, conventions §4), so
  every embedded node has **no ``id``** (it is anonymous), an embedded node that came with an
  ``id`` of its own keeps it, and ``_label`` appears only where storage has it (unresolved
  references). ``@context`` is the record's pinned context URL. Labels of referenced entities
  are not transcluded: they depend on the reader's language, and each local entity is in the
  export with all of its names.
- ``records.nt.gz``: the RDF of exactly those documents (``lae.rdf.expand.rdf_triples`` on the
  stripped document, as the public Turtle is made), N-Triples. The anonymous nodes are **blank
  nodes**, labelled ``_:r<record uuid hex>b<n>`` so that labels never collide between records
  and are the same in every export. No derived node IRI (ADR-0021) and no ``/node/`` IRI of a
  record appears. A record that cannot be written as RDF stays in the JSON-LD file and is
  listed in the manifest's ``failures``.
- ``tombstones.jsonl.gz``: one line per record that was published and is now gone:
  ``{"id": uri, "status": "deleted"}`` or ``{"id": uri, "status": "merged", "merged_into":
  uri}``. Their data is **not** exported (``/id/`` answers 410 or 301 for them); the list
  lets a consumer of an older export remove or redirect what it holds.
- ``manifest.json``: counts, the SHA-256 and size of each file, the snapshot time, the schema
  revision, the expander and context versions, the batch size, and the failures.

**What is published.** ``records`` rows with ``status = 'active'`` and ``version >= 1``: the
current published version (``records.data``). Drafts live in ``crdt_drafts`` and are never
read; a record never published (``version = 0``) is not exported (the fix Step 2.18 made to the
rebuild export, ADR-0059 §10).

**One snapshot.** Everything is read in one ``REPEATABLE READ READ ONLY`` transaction, records
through a server-side cursor in ``uri`` order.

**Bounded memory.** Batches of ``batch`` records go to a process pool, at most ``inflight`` at a
time, and are written in the order they were read; each batch becomes one gzip member per
file (concatenated members are one valid gzip file).

**Deterministic.** Records in ``uri`` order, each record's triples sorted, JSON keys in
storage order, blank node labels from the record id, gzip without a timestamp or a file name:
the same database exported twice with the same ``batch`` gives the same three data files byte
for byte. Only ``manifest.json`` (its snapshot time) differs.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import multiprocessing
import os
import re
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Final, NamedTuple

import asyncpg
import orjson

from lae.bootstrap.common import asyncpg_dsn
from lae.projection import strip_internal_iris
from lae.rdf import EXPANDER_VERSION, ExpansionError
from lae.rdf.canonical import escape_literal
from lae.rdf.context import CONTEXT_URLS
from lae.rdf.expand import literal_parts, rdf_triples
from lae.settings import Settings

FORMAT: Final = "lae-loud-export/1"
RECORDS_FILE: Final = "records.jsonl.gz"
TRIPLES_FILE: Final = "records.nt.gz"
TOMBSTONES_FILE: Final = "tombstones.jsonl.gz"
MANIFEST_FILE: Final = "manifest.json"
DEFAULT_BATCH: Final = 500
GZIP_LEVEL: Final = 6

RECORDS_SQL: Final = (
    "SELECT id, uri, data::text, context_version FROM records "
    "WHERE status = 'active' AND version >= 1 ORDER BY uri"
)
TOMBSTONES_SQL: Final = (
    "SELECT r.uri, r.status::text, t.uri FROM records r "
    "LEFT JOIN records t ON t.id = r.merged_into "
    "WHERE r.status <> 'active' AND r.version >= 1 ORDER BY r.uri"
)
REVISION_SQL: Final = "SELECT version_num FROM alembic_version ORDER BY 1"

_CONTEXT_BY_VERSION: Final = {version: url for url, version in CONTEXT_URLS.items()}


class Failure(NamedTuple):
    """A record left out of the N-Triples file, or kept with a warning."""

    uri: str
    code: str
    message: str


class RenderedBatch(NamedTuple):
    """What a worker returns for one batch: gzip members and counts."""

    jsonl: bytes
    ntriples: bytes
    records: int
    triples: int
    failures: list[Failure]


def node_iri_pattern(base_uri: str) -> re.Pattern[str]:
    """Matches a ``/node/`` IRI of any local record (``<base_uri><uuid>/node/``)."""
    return re.compile(re.escape(base_uri) + r"[0-9a-f-]{36}/node/")


def _subject(term: dict[str, Any], prefix: str) -> str:
    value: str = term["value"]
    if term["type"] == "blank node":
        return f"_:{prefix}{value.removeprefix('_:')}"
    return f"<{value}>"


def _object(term: dict[str, Any], prefix: str) -> str:
    if term["type"] != "literal":
        return _subject(term, prefix)
    lexical, datatype, language = literal_parts(term)
    text = f'"{escape_literal(lexical)}"'
    if language is not None:
        return f"{text}@{language}"
    if datatype is not None:
        return f"{text}^^<{datatype}>"
    return text


def ntriples(document: dict[str, Any], context_version: int, record_hex: str) -> list[str]:
    """The sorted N-Triples lines of a public document; blank nodes ``_:r<hex>b<n>``.

    Raises ``ExpansionError`` (a ``ValueError``) when the document cannot be written as RDF.
    """
    prefix = f"r{record_hex}"
    lines = {
        f"{_subject(t['subject'], prefix)} <{t['predicate']['value']}> "
        f"{_object(t['object'], prefix)} ."
        for t in rdf_triples(document, context_version, allow_blank_nodes=True)
    }
    return sorted(lines)


def public_document(data: dict[str, Any], uri: str, context_version: int) -> dict[str, Any]:
    """The stored record without its internal node IRIs, with ``@context`` first."""
    stripped = strip_internal_iris(data, uri)
    context = stripped.pop("@context", None) or _CONTEXT_BY_VERSION.get(context_version)
    return {"@context": context, **stripped} if context is not None else stripped


def render_batch(
    rows: list[tuple[str, str, str, int]], base_uri: str, compress: bool = True
) -> RenderedBatch:
    """Worker entry point: ``(id hex, uri, data, context_version)`` rows into gzip members."""
    leftover = node_iri_pattern(base_uri)
    json_lines: list[bytes] = []
    nt_lines: list[str] = []
    failures: list[Failure] = []
    triples = 0
    for record_hex, uri, text, context_version in rows:
        document = public_document(orjson.loads(text), uri, context_version)
        line = orjson.dumps(document)
        json_lines.append(line + b"\n")
        if leftover.search(line.decode("utf-8")):
            failures.append(Failure(uri, "node_iri_reference", "a /node/ IRI of a record remains"))
        try:
            lines = ntriples(document, context_version, record_hex)
        except (ExpansionError, ValueError) as error:
            failures.append(Failure(uri, "not_rdf", f"{type(error).__name__}: {error}"[:500]))
            continue
        nt_lines.extend(lines)
        triples += len(lines)
    jsonl = b"".join(json_lines)
    nt = "".join(f"{line}\n" for line in nt_lines).encode("utf-8")
    if compress:
        jsonl = _gzip(jsonl)
        nt = _gzip(nt)
    return RenderedBatch(jsonl, nt, len(rows), triples, failures)


def _gzip(data: bytes) -> bytes:
    return gzip.compress(data, compresslevel=GZIP_LEVEL, mtime=0) if data else b""


@dataclass
class _Output:
    """One output file: written under a temporary name, hashed as it is written."""

    path: Path
    handle: IO[bytes] = field(init=False)
    sha256: Any = field(default_factory=hashlib.sha256)
    size: int = 0

    def __post_init__(self) -> None:
        self.handle = self.partial.open("wb")

    @property
    def partial(self) -> Path:
        return self.path.with_name(self.path.name + ".partial")

    def write(self, data: bytes) -> None:
        if data:
            self.handle.write(data)
            self.sha256.update(data)
            self.size += len(data)

    def close(self, *, keep: bool) -> None:
        if keep and self.size == 0:
            # Nothing to write (no tombstones): an empty gzip member, so the file is valid gzip.
            self.write(gzip.compress(b"", compresslevel=GZIP_LEVEL, mtime=0))
        self.handle.close()
        if keep:
            self.partial.replace(self.path)
        else:
            self.partial.unlink(missing_ok=True)

    def describe(self) -> dict[str, Any]:
        return {"sha256": self.sha256.hexdigest(), "bytes": self.size}


@dataclass
class _Totals:
    records: int = 0
    triples: int = 0
    failures: list[Failure] = field(default_factory=list)


def _write(batch: RenderedBatch, records: _Output, triples: _Output, totals: _Totals) -> None:
    records.write(batch.jsonl)
    triples.write(batch.ntriples)
    totals.records += batch.records
    totals.triples += batch.triples
    totals.failures.extend(batch.failures)


async def _export_records(
    conn: asyncpg.Connection,
    records: _Output,
    triples: _Output,
    totals: _Totals,
    *,
    base_uri: str,
    batch: int,
    workers: int,
) -> None:
    cursor = await conn.cursor(RECORDS_SQL)
    if workers <= 0:  # in this process (tests, tiny databases)
        while rows := await cursor.fetch(batch):
            items = [(row[0].hex, row[1], row[2], row[3]) for row in rows]
            _write(render_batch(items, base_uri), records, triples, totals)
        return
    inflight = 2 * workers
    loop = asyncio.get_running_loop()
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        pending: deque[asyncio.Future[RenderedBatch]] = deque()
        while rows := await cursor.fetch(batch):
            items = [(row[0].hex, row[1], row[2], row[3]) for row in rows]
            pending.append(loop.run_in_executor(pool, render_batch, items, base_uri))
            while len(pending) >= inflight:
                _write(await pending.popleft(), records, triples, totals)
        while pending:
            _write(await pending.popleft(), records, triples, totals)


async def _export_tombstones(conn: asyncpg.Connection, out: _Output) -> dict[str, int]:
    counts = {"deleted": 0, "merged": 0}
    cursor = await conn.cursor(TOMBSTONES_SQL)
    while rows := await cursor.fetch(1000):
        lines = []
        for uri, status, merged_into in rows:
            entry: dict[str, Any] = {"id": uri, "status": status}
            if status == "merged":
                entry["merged_into"] = merged_into
            counts[status] = counts.get(status, 0) + 1
            lines.append(orjson.dumps(entry) + b"\n")
        out.write(_gzip(b"".join(lines)))
    return counts


async def export_loud(
    out: Path,
    *,
    settings: Settings,
    workers: int | None = None,
    batch: int = DEFAULT_BATCH,
) -> dict[str, Any]:
    """Write the export into ``out`` (created if missing) and return its manifest."""
    if batch < 1:
        raise ValueError("batch must be at least 1")
    if workers is None:
        workers = os.cpu_count() or 1
    await asyncio.to_thread(out.mkdir, parents=True, exist_ok=True)
    outputs = {name: _Output(out / name) for name in (RECORDS_FILE, TRIPLES_FILE, TOMBSTONES_FILE)}
    totals = _Totals()
    finished = False
    conn = await asyncpg.connect(asyncpg_dsn(settings.database_url))
    try:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            snapshot_at = await conn.fetchval("SELECT now()")
            revisions = [row[0] for row in await conn.fetch(REVISION_SQL)]
            context_versions = sorted(
                row[0]
                for row in await conn.fetch(
                    "SELECT DISTINCT context_version FROM records "
                    "WHERE status = 'active' AND version >= 1"
                )
            )
            await _export_records(
                conn,
                outputs[RECORDS_FILE],
                outputs[TRIPLES_FILE],
                totals,
                base_uri=settings.base_uri,
                batch=batch,
                workers=workers,
            )
            tombstones = await _export_tombstones(conn, outputs[TOMBSTONES_FILE])
        finished = True
    finally:
        await conn.close()
        for output in outputs.values():
            output.close(keep=finished)
    not_rdf = [f for f in totals.failures if f.code == "not_rdf"]
    manifest: dict[str, Any] = {
        "format": FORMAT,
        "snapshot_at": snapshot_at.isoformat(),
        "base_uri": settings.base_uri,
        "schema_revision": revisions,
        "expander_version": EXPANDER_VERSION,
        "context_versions": context_versions,
        "batch": batch,
        "records": totals.records,
        "records_in_ntriples": totals.records - len(not_rdf),
        "triples": totals.triples,
        "tombstones": tombstones,
        "files": {name: output.describe() for name, output in outputs.items()},
        "failures": [failure._asdict() for failure in totals.failures],
        "notes": {
            "published_only": "status = active and version >= 1; drafts are never read",
            "node_iris": "internal /node/ ids removed: anonymous nodes in JSON-LD, blank nodes "
            "_:r<record uuid hex>b<n> in N-Triples",
            "tombstones": "deleted and merged records are listed in tombstones.jsonl.gz, "
            "their data is not exported",
            "labels": "labels of referenced entities are not transcluded",
        },
    }
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    await asyncio.to_thread((out / MANIFEST_FILE).write_text, text, "utf-8")
    return manifest
