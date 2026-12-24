"""The sidecar ingestion cascade: ``ingest(dataset_id, source_path, version)`` (ADR-0057).

The input is Linked Art JSON-LD, one record per line (``.jsonl`` or ``.jsonl.gz``; LUX's
``<identifier>\\t{"data": ...}`` export lines are read too), as the source adapters in
``lae.sidecar.sources`` write it. In order:

1. **Begin** (``begin_load``). Check the dataset id and version; take the dataset's advisory
   lock (``pg_try_advisory_lock(SIDECAR_LOCK, hashtext(id))``, held by the load's own database
   connection until it ends; ``LAE-SIDECAR-004`` if another load or unload holds it); refuse
   while a QLever rebuild is before its swap (``refuse_during_rebuild``: ``qlever_rebuild`` read
   ``FOR SHARE`` after the lock, ``LAE-SIDECAR-015``; Step 2.18 §2.7, the rebuild commits its
   phase before it looks for this lock, so one of the two always sees the other); refuse a
   version that is already live (``LAE-SIDECAR-005``); set ``sidecar_datasets.status`` to
   ``loading`` and commit, so the admin page shows the load at once. The live version, its
   graph and its ``entity_labels`` rows are untouched until step 4.
2. **Build** (``lae.sidecar.build``, in a process pool when ``workers > 1``, else in one
   thread beside the event loop): each record
   becomes N-Quads in the staging graph ``urn:graph:sidecar:<id>:<version>`` and one
   ``entity_labels`` row. Results are taken in file order, so of two lines with the same ``id``
   the first is kept (``LAE-SIDECAR-013``). Rejected lines go to ``<version>.report.jsonl``. Rows
   and metatype pairs are copied into temporary tables; the N-Quads are written to
   ``<version>.nq.gz`` (``lae.sidecar.datasets``), which a rebuilt index reads (``lae bootstrap
   export-nt``).
3. **Graph.** With QLever, the staging graph is emptied (``DROP SILENT GRAPH``) and filled with
   ``INSERT DATA { GRAPH <staging> { ... } }`` updates of ``QLEVER_CHUNK`` triples as batches
   come in. QLever's text index, which search uses, does not see these literals (Spike S1) until
   the next index build. With ``no_graph`` (``lae sidecar load --no-graph``, issue #311), or
   without any QLever, no request is made and the graph is left to the next index build
   (``manifest.graph_built`` is false), which reads the file of step 2. ``no_graph`` is the only
   way to leave a QLever out: after a blue/green rebuild the active index is the one in
   ``sync_state.qlever_active``, whether ``LAE_QLEVER_URL`` is set or not.
4. **Swap, in one Postgres transaction:** upsert the rows into ``entity_labels`` (``source =
   <id>``, ``status = published``; a row owned by another source is left alone and counted as a
   conflict; an unchanged row keeps its ``updated_at``); with ``prune``, delete this source's rows
   the new version lacks; write the facts autocomplete finds the entities by (``_FACTS``), and mark
   those whose names changed ``pending``; add the metatypes the records state (their own, and
   inline on referenced concepts) and those published records state inline on the new rows
   (``harvest_all_metatypes``, ADR-0032); point
   ``sidecar_datasets`` at the new version and graph (``status = active``, ``entity_count``,
   ``loaded_at``, ``manifest``); run ``refresh_membership`` for every ``rule`` Value Set (through
   QLever when there is one; with ``no_graph`` the members only QLever knows are kept and new ones
   are added from Postgres); write the audit entry. Then commit.
5. **Drop the previous graph** in QLever. Until then QLever holds both versions, so the
   membership refresh of step 4 sees their union: a concept the new version removed stays a
   member until the next refresh. A load that wrote no graph drops none either: it lists the
   graphs it replaced in ``manifest.index_graphs``, and the next load or unload that does write
   to QLever drops them too.
6. **Index the names** (``_index_names``) that step 4 left ``pending``, if they are at most
   ``INDEX_LIMIT``: until then a new entity is not suggested, and a changed one is found by its
   old names. More are left to the scheduler's job or ``lae autocomplete build
   --rebuild-indexes``. ``manifest.autocomplete`` has the number left. A failure is logged
   (``autocomplete_index_failed``) and does not fail the load.

**Failure.** Anything that fails before the commit drops the staging graph (best effort) and
deletes the unfinished N-Quads file; the row goes back to ``active`` if a version was live (the
old one still is) and to ``failed`` otherwise, with ``manifest.last_failure``. QLever failures are
``LAE-SIDECAR-006``.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import multiprocessing
import time
from collections import Counter, deque
from collections.abc import AsyncIterator, Iterator, Sequence
from concurrent.futures import Executor, ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Final
from uuid import UUID

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession
from sqlalchemy.ext.asyncio import create_async_engine as _create_async_engine
from sqlalchemy.pool import NullPool

from lae.admin.audit import write_admin_audit
from lae.autocomplete.build import ONLINE_BATCH, REBUILD_THRESHOLD, Runner, Tally, count_pending
from lae.autocomplete.build import index as index_names
from lae.autocomplete.facts import class_code
from lae.autocomplete.store import parents_json
from lae.db.models import SidecarDataset, SidecarDatasetStatus, Vocabulary, VocabularyMode
from lae.logging import get_logger
from lae.settings import Settings
from lae.sidecar.build import BuiltBatch, Rejected, build_batch
from lae.sidecar.datasets import (
    DATASET_BUSY,
    DUPLICATE_ID,
    NO_RECORDS,
    QLEVER_FAILED,
    REBUILD_RUNNING,
    SOURCE_UNREADABLE,
    VERSION_ACTIVE,
    SidecarError,
    check_dataset,
    check_version,
    nquads_path,
    report_path,
    version_graph,
)
from lae.sparql.updates import build_drop_graph, build_graph_insert
from lae.sync.active import REBUILD_KEY, ActiveIndexError, client_for, read_active_session
from lae.sync.qlever_client import QLeverClient, QLeverError
from lae.sync.rebuild import SIDECAR_BLOCKING
from lae.vocab.membership import refresh_membership
from lae.vocab.metatypes import harvest_all_metatypes

SIDECAR_LOCK: Final = 0x51DE_CA12
"""First key of the per-dataset advisory lock; the second is ``hashtext(<dataset id>)``."""

BATCH_LINES: Final = 200
"""Input lines per build task."""
QLEVER_CHUNK: Final = 20_000
"""Triples per ``INSERT DATA`` update."""
QLEVER_UPDATE_TIMEOUT_S: Final = 300.0
INDEX_LIMIT: Final = REBUILD_THRESHOLD
"""Pending names a load indexes itself: at 260 to 1,300 entities a second, a few minutes."""

logger = get_logger(__name__)

_STAGE_TABLES: Final = (
    "DROP TABLE IF EXISTS sidecar_stage",
    "DROP TABLE IF EXISTS sidecar_stage_metatypes",
    "CREATE TEMPORARY TABLE sidecar_stage (uri text PRIMARY KEY, type text, labels jsonb, "
    "default_label text, primary_classification text, class smallint, names text[], born text, "
    "died text, parents jsonb)",
    "CREATE TEMPORARY TABLE sidecar_stage_metatypes (uri text, metatype text)",
)
_DROP_STAGE: Final = (
    "DROP TABLE IF EXISTS sidecar_stage",
    "DROP TABLE IF EXISTS sidecar_stage_metatypes",
)

_CONFLICTS: Final = text(
    "SELECT count(*) FROM sidecar_stage AS s JOIN entity_labels AS e USING (uri) "
    "WHERE e.source <> :source"
)
_UPSERT: Final = text(
    """
INSERT INTO entity_labels AS e
    (uri, type, labels, default_label, primary_classification, source, status)
SELECT s.uri, s.type, s.labels, s.default_label, s.primary_classification, :source, 'published'
FROM sidecar_stage AS s
ON CONFLICT (uri) DO UPDATE SET
    type = EXCLUDED.type,
    labels = EXCLUDED.labels,
    default_label = EXCLUDED.default_label,
    primary_classification = EXCLUDED.primary_classification,
    status = EXCLUDED.status,
    updated_at = now()
WHERE e.source = EXCLUDED.source
  AND (e.type, e.labels, e.default_label, e.primary_classification, e.status)
      IS DISTINCT FROM
      (EXCLUDED.type, EXCLUDED.labels, EXCLUDED.default_label, EXCLUDED.primary_classification,
       EXCLUDED.status)
RETURNING (xmax = 0) AS inserted
"""
)
_STALE: Final = (
    "FROM entity_labels AS e WHERE e.source = :source "
    "AND NOT EXISTS (SELECT 1 FROM sidecar_stage AS s WHERE s.uri = e.uri)"
)
_COUNT_STALE: Final = text(f"SELECT count(*) {_STALE}")
_PRUNE: Final = text(f"DELETE {_STALE}")
_FACTS: Final = text(
    """
WITH s AS MATERIALIZED (
    SELECT s.uri, s.class, s.names, s.born, s.died, s.parents
    FROM sidecar_stage AS s JOIN entity_labels AS e USING (uri) WHERE e.source = :source
), changed AS (
    UPDATE autocomplete_entities AS a
    SET class = s.class, names = s.names, born = s.born, died = s.died, parents = s.parents,
        pending = a.pending OR (a.class, a.names) IS DISTINCT FROM (s.class, s.names)
    FROM s
    WHERE a.uri = s.uri AND (a.class, a.names, a.born, a.died, a.parents)
                            IS DISTINCT FROM (s.class, s.names, s.born, s.died, s.parents)
)
INSERT INTO autocomplete_entities (uri, class, names, born, died, parents, pending)
SELECT s.uri, s.class, s.names, s.born, s.died, s.parents, true FROM s
WHERE NOT EXISTS (SELECT 1 FROM autocomplete_entities AS a WHERE a.uri = s.uri)
"""
)
"""The facts of the staged entities this dataset owns. ``_UPSERT`` has locked their
``entity_labels`` rows, so no build or publish adds one of them meanwhile."""
_METATYPES: Final = text(
    """
WITH h AS (
    SELECT uri, array_agg(DISTINCT metatype) AS metatypes
    FROM sidecar_stage_metatypes GROUP BY uri
)
UPDATE entity_labels AS e
SET metatype_uris = ARRAY(SELECT DISTINCT m FROM unnest(e.metatype_uris || h.metatypes) AS m
                          ORDER BY m)
FROM h
WHERE e.uri = h.uri AND NOT e.metatype_uris @> h.metatypes
"""
)
_COUNT_SOURCE: Final = text("SELECT count(*) FROM entity_labels WHERE source = :source")


@dataclass
class LoadPlan:
    """A load that ``begin_load`` admitted; ``run_load`` carries it out."""

    dataset_id: str
    version: str
    source: Path
    graph: str
    prune: bool
    previous_version: str | None
    previous_graph: str | None
    previous_status: SidecarDatasetStatus
    started: float = field(default_factory=time.perf_counter)
    qlever: QLeverClient | None = None
    """The active index's client, when ``begin_load`` was asked to resolve it (``settings``);
    the caller closes it."""
    no_graph: bool = False
    """Asked to leave QLever out: no request at all (``ingest``)."""
    index_graphs: list[str] = field(default_factory=list)
    """Graphs of versions before ``previous_graph`` that a load without QLever left in the index."""


@dataclass
class _Progress:
    """Counts of one load, written to the manifest."""

    lines: int = 0
    entities: int = 0
    triples: int = 0
    rejected: Counter[str] = field(default_factory=Counter)
    metatype_pairs: int = 0
    cpu_s: float = 0.0
    graph_triples_sent: int = 0


def load_engine(settings: Settings) -> AsyncEngine:
    """An engine for one load: no pool, so its connection (lock, temp tables) ends with it."""
    return _create_async_engine(settings.database_url, poolclass=NullPool)


async def _lock(conn: AsyncConnection, dataset_id: str) -> bool:
    got = await conn.scalar(
        text("SELECT pg_try_advisory_lock(:key, hashtext(:id))"),
        {"key": SIDECAR_LOCK, "id": dataset_id},
    )
    await conn.commit()
    return bool(got)


async def unlock(conn: AsyncConnection, dataset_id: str) -> None:
    """Release the dataset's advisory lock taken by ``begin_load`` or ``lock_dataset``."""
    await conn.execute(
        text("SELECT pg_advisory_unlock(:key, hashtext(:id))"),
        {"key": SIDECAR_LOCK, "id": dataset_id},
    )
    await conn.commit()


@contextlib.asynccontextmanager
async def lock_dataset(conn: AsyncConnection, dataset_id: str) -> AsyncIterator[None]:
    """Hold the dataset's advisory lock for the block, or raise ``LAE-SIDECAR-004``."""
    if not await _lock(conn, dataset_id):
        raise SidecarError(DATASET_BUSY, {"dataset_id": dataset_id})
    try:
        yield
    finally:
        await unlock(conn, dataset_id)


async def dataset_row(session: AsyncSession, dataset_id: str) -> SidecarDataset:
    """The dataset's ``sidecar_datasets`` row, created (``unloaded``) if it has none."""
    row = await session.get(SidecarDataset, dataset_id, populate_existing=True)
    if row is None:
        row = SidecarDataset(
            id=dataset_id,
            status=SidecarDatasetStatus.UNLOADED,
            entity_count=0,
            manifest={},
        )
        session.add(row)
        await session.flush()
    return row


def index_graphs(manifest: dict[str, Any]) -> list[str]:
    """``manifest.index_graphs``: replaced versions' graphs that may still be in the index."""
    return list(manifest.get("index_graphs") or [])


def _now() -> str:
    return datetime.now(UTC).isoformat()


_REBUILD_ROW: Final = text("SELECT value FROM sync_state WHERE key = :key FOR SHARE")


async def refuse_during_rebuild(session: AsyncSession) -> None:
    """``LAE-SIDECAR-015`` while ``qlever_rebuild`` is in a phase before its swap that a sidecar
    graph update would miss (``exporting`` to ``replaying``, Step 2.18 §2.7).

    Called with the dataset's advisory lock held; the row is read ``FOR SHARE``, so a phase
    change waits for this transaction.
    """
    value = await session.scalar(_REBUILD_ROW, {"key": REBUILD_KEY})
    if not isinstance(value, dict):
        return
    phase = value.get("phase")
    if phase in SIDECAR_BLOCKING:
        raise SidecarError(REBUILD_RUNNING, {"rebuild_id": value.get("id"), "phase": phase})


async def qlever_for_updates(
    session: AsyncSession, settings: Settings, http_client: httpx.AsyncClient | None = None
) -> QLeverClient | None:
    """A client of the active index for graph updates, or ``None`` without QLever.

    Read with the dataset lock held and after ``refuse_during_rebuild``: no swap can come
    between the two before the load or unload ends. ``http_client`` is the api's shared internal
    client; without one the client opens its own (close it with ``aclose``). An unreadable
    ``qlever_active`` is ``LAE-SIDECAR-006``.
    """
    try:
        index = await read_active_session(session, settings)
    except ActiveIndexError as error:
        logger.error("qlever_active_unreadable", error=str(error)[:500])
        raise SidecarError(QLEVER_FAILED, {"reason": "qlever_active_unreadable"}) from error
    if not index.configured:
        return None
    return client_for(index, settings, http_client=http_client, timeout=QLEVER_UPDATE_TIMEOUT_S)


async def begin_load(
    conn: AsyncConnection,
    dataset_id: str,
    source_path: Path,
    version: str,
    *,
    prune: bool = False,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    no_graph: bool = False,
) -> LoadPlan:
    """Step 1 of the module docstring. On success the lock is held: call ``run_load`` next.

    With ``settings`` the plan carries the active index's client (``qlever_for_updates``, read
    under the lock after the rebuild interlock), unless ``no_graph``. Raises ``SidecarError``
    (``001``–``006``, ``015``) without holding the lock.
    """
    check_dataset(dataset_id)
    check_version(version)
    if not await asyncio.to_thread(source_path.is_file):
        raise SidecarError(SOURCE_UNREADABLE, {"path": str(source_path)})
    graph = version_graph(dataset_id, version)
    if not await _lock(conn, dataset_id):
        raise SidecarError(DATASET_BUSY, {"dataset_id": dataset_id})
    try:
        async with AsyncSession(bind=conn, expire_on_commit=False) as session:
            await refuse_during_rebuild(session)
            qlever = (
                None
                if settings is None or no_graph
                else await qlever_for_updates(session, settings, http_client)
            )
            row = await dataset_row(session, dataset_id)
            if row.status == SidecarDatasetStatus.ACTIVE and row.graph_iri == graph:
                if qlever is not None:
                    await qlever.aclose()
                raise SidecarError(VERSION_ACTIVE, {"dataset_id": dataset_id, "version": version})
            plan = LoadPlan(
                qlever=qlever,
                dataset_id=dataset_id,
                version=version,
                source=source_path,
                graph=graph,
                prune=prune,
                previous_version=row.version,
                previous_graph=row.graph_iri,
                previous_status=row.status,
                no_graph=no_graph,
                index_graphs=index_graphs(row.manifest),
            )
            row.status = SidecarDatasetStatus.LOADING
            row.manifest = {
                **row.manifest,
                "loading": {"version": version, "source": str(source_path), "started_at": _now()},
            }
            await session.commit()
    except BaseException:
        await unlock(conn, dataset_id)
        raise
    return plan


def _open_source(path: Path) -> IO[str]:
    with path.open("rb") as probe:
        magic = probe.read(2)
    if magic == b"\x1f\x8b":
        return gzip.open(path, "rt", encoding="utf-8")
    return path.open("r", encoding="utf-8")


def _batches(handle: IO[str]) -> Iterator[list[tuple[int, str]]]:
    batch: list[tuple[int, str]] = []
    for number, line in enumerate(handle, start=1):
        if not line.strip():
            continue
        batch.append((number, line))
        if len(batch) >= BATCH_LINES:
            yield batch
            batch = []
    if batch:
        yield batch


class _GraphWriter:
    """Sends a version's triples to QLever in ``QLEVER_CHUNK`` updates."""

    def __init__(self, qlever: QLeverClient | None, graph: str) -> None:
        self.qlever = qlever
        self.graph = graph
        self.suffix = f" <{graph}> ."
        self.pending: list[str] = []
        self.sent = 0

    async def start(self) -> None:
        if self.qlever is not None:
            await self.qlever.update(build_drop_graph(self.graph))

    async def add(self, nquads: str) -> None:
        if self.qlever is None:
            return
        for quad in nquads.splitlines():
            self.pending.append(quad[: -len(self.suffix)] + " .")
        if len(self.pending) >= QLEVER_CHUNK:
            await self.flush()

    async def flush(self) -> None:
        if self.qlever is None or not self.pending:
            return
        update = build_graph_insert(self.graph, self.pending)
        self.sent += len(self.pending)
        self.pending = []
        await self.qlever.update(update)


async def _copy(conn: AsyncConnection, table: str, rows: list[tuple[Any, ...]], *cols: str) -> None:
    if not rows:
        return
    raw = await conn.get_raw_connection()
    driver = raw.driver_connection
    assert driver is not None
    await driver.copy_records_to_table(table, records=rows, columns=list(cols))


async def _build(
    conn: AsyncConnection,
    plan: LoadPlan,
    *,
    settings: Settings,
    graph: _GraphWriter,
    workers: int,
    nquads_tmp: Path,
    report: Path,
) -> _Progress:
    """Step 2 and 3: build every record, stage the rows, write the files, fill the graph."""
    progress = _Progress()
    for statement in _STAGE_TABLES:
        await conn.execute(text(statement))
    await conn.commit()
    seen: set[str] = set()
    executor: Executor = (
        ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"))
        if workers > 1
        # One worker: a thread, so that the event loop (the api's, for an admin load) runs on.
        else ThreadPoolExecutor(1, thread_name_prefix="sidecar-build")
    )
    loop = asyncio.get_running_loop()
    inflight: deque[asyncio.Future[BuiltBatch]] = deque()

    async def collect(batch: BuiltBatch) -> None:
        rows: list[tuple[Any, ...]] = []
        pairs: list[tuple[str, str]] = []
        rejected = list(batch.rejected)
        quads: list[str] = []
        for entity in batch.entities:
            if entity.uri in seen:
                rejected.append(Rejected(0, DUPLICATE_ID, entity.uri, []))
                continue
            seen.add(entity.uri)
            rows.append(
                (
                    entity.uri,
                    entity.type,
                    entity.labels,
                    entity.default_label,
                    entity.primary_classification,
                    class_code(entity.type),
                    list(entity.facts.names),
                    entity.facts.born,
                    entity.facts.died,
                    parents_json(entity.facts.parents),
                )
            )
            pairs.extend(entity.metatypes)
            quads.append(entity.nquads)
            progress.entities += 1
            progress.triples += entity.triples
        await _copy(
            conn,
            "sidecar_stage",
            rows,
            "uri",
            "type",
            "labels",
            "default_label",
            "primary_classification",
            "class",
            "names",
            "born",
            "died",
            "parents",
        )
        await _copy(conn, "sidecar_stage_metatypes", pairs, "uri", "metatype")
        await conn.commit()
        progress.metatype_pairs += len(pairs)
        progress.cpu_s += batch.cpu_s
        text_out = "".join(quads)
        if text_out:
            nquads_out.write(text_out.encode("utf-8"))
        for item in rejected:
            progress.rejected[item.code] += 1
            report_out.write(json.dumps(item._asdict(), ensure_ascii=False) + "\n")
        for chunk in quads:
            await graph.add(chunk)

    try:
        with (
            _open_source(plan.source) as source,
            gzip.open(nquads_tmp, "wb", compresslevel=1) as nquads_out,
            report.open("w", encoding="utf-8") as report_out,
        ):
            await graph.start()
            for batch in _batches(source):
                progress.lines += len(batch)
                inflight.append(
                    asyncio.wrap_future(
                        executor.submit(
                            build_batch,
                            batch,
                            plan.dataset_id,
                            plan.graph,
                            settings.context_version,
                            settings.label_language,
                        ),
                        loop=loop,
                    )
                )
                if len(inflight) >= 2 * max(workers, 1):
                    await collect(await inflight.popleft())
            while inflight:
                await collect(await inflight.popleft())
            await graph.flush()
    finally:
        for pending in inflight:
            pending.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
    progress.graph_triples_sent = graph.sent
    return progress


async def rule_value_sets(session: AsyncSession) -> list[str]:
    """The ids of every ``rule`` Value Set, sorted."""
    return list(
        await session.scalars(
            select(Vocabulary.id)
            .where(Vocabulary.mode == VocabularyMode.RULE)
            .order_by(Vocabulary.id)
        )
    )


async def _swap(
    conn: AsyncConnection,
    plan: LoadPlan,
    progress: _Progress,
    *,
    settings: Settings,
    qlever: QLeverClient | None,
    actor_id: UUID | None,
    files: dict[str, str],
) -> dict[str, Any]:
    """Step 4: the one transaction that makes the new version live."""
    source = {"source": plan.dataset_id}
    async with AsyncSession(bind=conn, expire_on_commit=False) as session:
        conflicts = int(await session.scalar(_CONFLICTS, source) or 0)
        upserted = list(await session.execute(_UPSERT, source))
        inserted = sum(1 for row in upserted if row.inserted)
        stale = int(await session.scalar(_COUNT_STALE, source) or 0)
        pruned = 0
        if plan.prune and stale:
            await session.execute(_PRUNE, source)
            pruned, stale = stale, 0
        await session.execute(_FACTS, source)
        metatype_rows = int(getattr(await session.execute(_METATYPES), "rowcount", 0) or 0)
        raw = await (await session.connection()).get_raw_connection()
        assert raw.driver_connection is not None
        harvested = await harvest_all_metatypes(raw.driver_connection)
        count = int(await session.scalar(_COUNT_SOURCE, source) or 0)
        memberships = {}
        for vocabulary_id in await rule_value_sets(session):
            memberships[vocabulary_id] = await refresh_membership(
                session,
                vocabulary_id,
                qlever=qlever,
                context_version=settings.context_version,
                keep=plan.no_graph,
            )
        manifest: dict[str, Any] = {
            "version": plan.version,
            "graph": plan.graph,
            "graph_built": qlever is not None,
            "source": str(plan.source),
            **files,
            "lines": progress.lines,
            "entities": progress.entities,
            "triples": progress.triples,
            "rejected": dict(sorted(progress.rejected.items())),
            "inserted": inserted,
            "updated": len(upserted) - inserted,
            "unchanged": progress.entities - len(upserted) - conflicts,
            "conflicts": conflicts,
            "stale": stale,
            "pruned": pruned,
            "metatype_pairs": progress.metatype_pairs,
            "metatype_rows": metatype_rows,
            "metatypes_harvested": harvested,
            "memberships": memberships,
            "previous_version": plan.previous_version,
            "loaded_by": str(actor_id) if actor_id is not None else None,
            "seconds": round(time.perf_counter() - plan.started, 2),
            "worker_cpu_s": round(progress.cpu_s, 2),
        }
        if qlever is None and (replaced := _replaced_graphs(plan)):
            manifest["index_graphs"] = replaced
        row = await dataset_row(session, plan.dataset_id)
        before = {"version": row.version, "graph_iri": row.graph_iri, "status": row.status.value}
        row.version = plan.version
        row.graph_iri = plan.graph
        row.entity_count = count
        row.loaded_at = datetime.now(UTC)
        row.status = SidecarDatasetStatus.ACTIVE
        row.manifest = manifest
        await write_admin_audit(
            session,
            actor_id=actor_id,
            action="sidecar.load",
            target=plan.dataset_id,
            before=before,
            after={"version": plan.version, "graph_iri": plan.graph, "entity_count": count},
        )
        await session.commit()
    return manifest


async def _fail(
    conn: AsyncConnection, plan: LoadPlan, error: BaseException, actor_id: UUID | None
) -> None:
    """Put the row back (``active`` if a version is live, else ``failed``) with the failure."""
    with contextlib.suppress(Exception):
        await conn.rollback()
    code = error.code if isinstance(error, SidecarError) else type(error).__name__
    async with AsyncSession(bind=conn, expire_on_commit=False) as session:
        row = await dataset_row(session, plan.dataset_id)
        live = plan.previous_status == SidecarDatasetStatus.ACTIVE
        row.status = SidecarDatasetStatus.ACTIVE if live else SidecarDatasetStatus.FAILED
        manifest = {key: value for key, value in row.manifest.items() if key != "loading"}
        manifest["last_failure"] = {
            "version": plan.version,
            "code": code,
            "detail": str(error)[:500],
            "at": _now(),
            "by": str(actor_id) if actor_id is not None else None,
        }
        row.manifest = manifest
        await session.commit()


async def run_load(
    conn: AsyncConnection,
    plan: LoadPlan,
    *,
    settings: Settings,
    qlever: QLeverClient | None = None,
    workers: int = 1,
    actor_id: UUID | None = None,
) -> dict[str, Any]:
    """Steps 2–6 of the module docstring for an admitted ``plan``; return the manifest.

    Releases the dataset lock whatever happens. Raises ``SidecarError`` (``LAE-SIDECAR-006``
    when QLever fails, ``LAE-SIDECAR-007`` when no record could be loaded) after putting the
    row back.
    """
    target = nquads_path(settings, plan.dataset_id, plan.version)
    report = report_path(settings, plan.dataset_id, plan.version)
    target.parent.mkdir(parents=True, exist_ok=True)
    nquads_tmp = target.with_name(target.name + ".tmp")
    graph = _GraphWriter(qlever, plan.graph)
    try:
        try:
            progress = await _build(
                conn,
                plan,
                settings=settings,
                graph=graph,
                workers=workers,
                nquads_tmp=nquads_tmp,
                report=report,
            )
            if progress.entities == 0:
                raise SidecarError(
                    NO_RECORDS,
                    {"read": progress.lines, "rejected": sum(progress.rejected.values())},
                )
            nquads_tmp.replace(target)
            manifest = await _swap(
                conn,
                plan,
                progress,
                settings=settings,
                qlever=qlever,
                actor_id=actor_id,
                files={"nquads": str(target), "report": str(report)},
            )
        except QLeverError as error:
            failure = SidecarError(QLEVER_FAILED, {"dataset_id": plan.dataset_id})
            await _abandon(conn, plan, failure, qlever, nquads_tmp, actor_id)
            raise failure from error
        except BaseException as error:
            await _abandon(conn, plan, error, qlever, nquads_tmp, actor_id)
            raise
        await _drop_previous(conn, plan, qlever, manifest)
        await _index_names(conn, plan, manifest)
        logger.info(
            "sidecar_loaded",
            dataset_id=plan.dataset_id,
            version=plan.version,
            entities=manifest["entities"],
            seconds=manifest["seconds"],
        )
        return manifest
    finally:
        with contextlib.suppress(Exception):
            for statement in _DROP_STAGE:
                await conn.execute(text(statement))
            await conn.commit()
        with contextlib.suppress(Exception):
            await unlock(conn, plan.dataset_id)


async def _abandon(
    conn: AsyncConnection,
    plan: LoadPlan,
    error: BaseException,
    qlever: QLeverClient | None,
    nquads_tmp: Path,
    actor_id: UUID | None,
) -> None:
    logger.warning(
        "sidecar_load_failed",
        dataset_id=plan.dataset_id,
        version=plan.version,
        error=f"{type(error).__name__}: {error}"[:500],
    )
    if qlever is not None and plan.graph != plan.previous_graph:
        with contextlib.suppress(Exception):
            await qlever.update(build_drop_graph(plan.graph))
    await asyncio.to_thread(nquads_tmp.unlink, missing_ok=True)
    with contextlib.suppress(Exception):
        await _fail(conn, plan, error, actor_id)


def _replaced_graphs(plan: LoadPlan) -> list[str]:
    """The graphs of replaced versions the index may still hold, the previous one first."""
    graphs = [graph for graph in (plan.previous_graph, *plan.index_graphs) if graph is not None]
    return [graph for graph in dict.fromkeys(graphs) if graph != plan.graph]


async def _drop_previous(
    conn: AsyncConnection,
    plan: LoadPlan,
    qlever: QLeverClient | None,
    manifest: dict[str, Any],
) -> None:
    """Step 5; a failure is recorded in the manifest (``orphan_graph``, the first graph that is
    left) and logged."""
    if qlever is None:
        return
    if orphan := await drop_graphs(qlever, _replaced_graphs(plan)):
        manifest["orphan_graph"] = orphan
        async with AsyncSession(bind=conn, expire_on_commit=False) as session:
            row = await dataset_row(session, plan.dataset_id)
            row.manifest = {**row.manifest, "orphan_graph": orphan}
            await session.commit()


async def drop_graphs(qlever: QLeverClient, graphs: Sequence[str]) -> str | None:
    """Drop each graph; log the failures and return the first graph that was not dropped."""
    orphan: str | None = None
    for graph in graphs:
        try:
            await qlever.update(build_drop_graph(graph))
        except QLeverError as error:
            logger.error("sidecar_drop_graph_failed", graph=graph, error=str(error)[:500])
            orphan = orphan or graph
    return orphan


async def _index_names(conn: AsyncConnection, plan: LoadPlan, manifest: dict[str, Any]) -> None:
    """Step 6."""
    started = time.monotonic()
    pending: int | None = None
    error: str | None = None
    try:
        driver = (await conn.get_raw_connection()).driver_connection
        assert driver is not None
        pending = await count_pending(driver)
        if 0 < pending <= INDEX_LIMIT:
            await index_names(Runner(driver, ""), Tally(), limit=ONLINE_BATCH)
            pending = await count_pending(driver)
    except Exception as failure:  # noqa: BLE001 - the version is live; the names stay pending
        error = f"{type(failure).__name__}: {failure}"[:500]
        logger.error("autocomplete_index_failed", dataset_id=plan.dataset_id, error=error)
    outcome: dict[str, Any] = {
        "pending": pending,
        "seconds": round(time.monotonic() - started, 2),
    }
    if error is not None:
        outcome["error"] = error
    manifest["autocomplete"] = outcome
    with contextlib.suppress(Exception):
        async with AsyncSession(bind=conn, expire_on_commit=False) as session:
            row = await dataset_row(session, plan.dataset_id)
            row.manifest = {**row.manifest, "autocomplete": outcome}
            await session.commit()


async def ingest(
    dataset_id: str,
    source_path: Path,
    version: str,
    *,
    settings: Settings,
    qlever: QLeverClient | None = None,
    active_index: bool = False,
    no_graph: bool = False,
    workers: int = 1,
    prune: bool = False,
    actor_id: UUID | None = None,
) -> dict[str, Any]:
    """Load ``source_path`` as ``version`` of ``dataset_id`` (the module docstring); return the
    manifest. ``lae sidecar load`` and the admin API both end here.

    ``active_index``: send the graph to the active index (``begin_load`` resolves it under the
    lock; ``lae sidecar load``); else to ``qlever`` (tests). ``no_graph``: to neither; QLever gets
    no request, and the version is in the index after the next rebuild.
    """
    if no_graph:
        qlever = None
    engine = load_engine(settings)
    try:
        async with engine.connect() as conn:
            plan = await begin_load(
                conn,
                dataset_id,
                source_path,
                version,
                prune=prune,
                settings=settings if active_index else None,
                no_graph=no_graph,
            )
            try:
                return await run_load(
                    conn,
                    plan,
                    settings=settings,
                    qlever=plan.qlever if active_index else qlever,
                    workers=workers,
                    actor_id=actor_id,
                )
            finally:
                if plan.qlever is not None:
                    await plan.qlever.aclose()
    finally:
        await engine.dispose()
