"""Listing and unloading sidecar datasets; shared by ``lae sidecar`` and the admin API.

``list_datasets`` answers one ``SidecarDatasetView`` per dataset id, in
``SIDECAR_DATASET_IDS`` order, whether it has a row yet or not (a missing row is ``unloaded``).
``in_index`` says whether the live version is in the QLever index in use: its load wrote it there
(``manifest.graph_built``), or that index was built from an export taken after the load
(``sync_state.qlever_index_watermark_time``, which a swap, a rollback and ``build-index`` set).

``unload`` (under the dataset's advisory lock, ``LAE-SIDECAR-004`` if a load or unload holds it),
in one transaction: delete the dataset's ``entity_labels`` rows (``source = <id>``), set the row
to ``unloaded`` with no version or graph, refresh every ``rule`` Value Set, write the audit entry;
after the commit, drop the graph in QLever, and those that loads without QLever left there
(``manifest.index_graphs``); a failure is recorded as ``manifest.orphan_graph``.
Unloading a dataset that is not loaded changes nothing but the manifest's ``unloaded`` entry.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

import httpx
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from lae.admin.audit import write_admin_audit
from lae.bootstrap.common import QLEVER_INDEX_WATERMARK_TIME
from lae.db.models import SIDECAR_DATASET_IDS, SidecarDataset, SidecarDatasetStatus, SyncState
from lae.settings import Settings
from lae.sidecar.datasets import QLEVER_FAILED, SidecarError, check_dataset
from lae.sidecar.ingest import (
    dataset_row,
    drop_graphs,
    index_graphs,
    lock_dataset,
    qlever_for_updates,
    refuse_during_rebuild,
    rule_value_sets,
)
from lae.sync.qlever_client import QLeverClient, QLeverError
from lae.vocab.membership import refresh_membership

_DELETE_ROWS: Final = text("DELETE FROM entity_labels WHERE source = :source")


class SidecarDatasetView(BaseModel):
    """One sidecar dataset as the admin page shows it."""

    id: str
    version: str | None
    graph_iri: str | None
    entity_count: int
    loaded_at: datetime | None
    status: SidecarDatasetStatus
    manifest: dict[str, Any]
    in_index: bool | None
    """Whether the live version is in the QLever index; false: it waits for the next index
    rebuild. ``None`` when no version is live."""


async def index_built_from(session: AsyncSession) -> datetime | None:
    """When the export the index in use was built from was taken; ``None`` if not known."""
    value = await session.scalar(
        select(SyncState.value).where(SyncState.key == QLEVER_INDEX_WATERMARK_TIME)
    )
    return datetime.fromisoformat(value) if isinstance(value, str) else None


def in_index(row: SidecarDataset, built_from: datetime | None) -> bool | None:
    """Whether the live version of ``row`` is in the index (module docstring)."""
    if row.graph_iri is None:
        return None
    if row.manifest.get("graph_built") is True:
        return True
    return built_from is not None and row.loaded_at is not None and row.loaded_at <= built_from


def view(
    row: SidecarDataset | None, dataset_id: str, built_from: datetime | None = None
) -> SidecarDatasetView:
    """The view of ``row``, or of an unloaded dataset without one."""
    if row is None:
        return SidecarDatasetView(
            id=dataset_id,
            version=None,
            graph_iri=None,
            entity_count=0,
            loaded_at=None,
            status=SidecarDatasetStatus.UNLOADED,
            manifest={},
            in_index=None,
        )
    return SidecarDatasetView(
        id=row.id,
        version=row.version,
        graph_iri=row.graph_iri,
        entity_count=row.entity_count,
        loaded_at=row.loaded_at,
        status=row.status,
        manifest=row.manifest,
        in_index=in_index(row, built_from),
    )


async def list_datasets(session: AsyncSession) -> list[SidecarDatasetView]:
    """Every sidecar dataset, in ``SIDECAR_DATASET_IDS`` order."""
    rows = {row.id: row for row in await session.scalars(select(SidecarDataset))}
    built_from = await index_built_from(session)
    return [view(rows.get(item), item, built_from) for item in SIDECAR_DATASET_IDS]


async def get_dataset(session: AsyncSession, dataset_id: str) -> SidecarDatasetView:
    """One sidecar dataset (``LAE-SIDECAR-001`` for an unknown id)."""
    check_dataset(dataset_id)
    row = await session.get(SidecarDataset, dataset_id, populate_existing=True)
    return view(row, dataset_id, await index_built_from(session))


async def unload(
    conn: AsyncConnection,
    dataset_id: str,
    *,
    settings: Settings,
    qlever: QLeverClient | None = None,
    active_index: bool = False,
    http_client: httpx.AsyncClient | None = None,
    actor_id: UUID | None = None,
) -> SidecarDatasetView:
    """Unload ``dataset_id`` (module docstring); return its row afterwards.

    Under the dataset lock and before any QLever request it refuses while a rebuild is
    before its swap (``LAE-SIDECAR-015``, Step 2.18 §2.7). ``active_index``: the graph
    updates go to the active index, read under the lock (the CLI and the API); else to
    ``qlever`` (tests).
    """
    check_dataset(dataset_id)
    async with lock_dataset(conn, dataset_id):
        async with AsyncSession(bind=conn, expire_on_commit=False) as session:
            await refuse_during_rebuild(session)
            if active_index:
                qlever = await qlever_for_updates(session, settings, http_client)
            try:
                return await _unload(session, dataset_id, settings, qlever, actor_id)
            finally:
                if active_index and qlever is not None:
                    await qlever.aclose()


async def _unload(
    session: AsyncSession,
    dataset_id: str,
    settings: Settings,
    qlever: QLeverClient | None,
    actor_id: UUID | None,
) -> SidecarDatasetView:
    row = await dataset_row(session, dataset_id)
    graph = row.graph_iri
    graphs = list(dict.fromkeys([*([graph] if graph else []), *index_graphs(row.manifest)]))
    before = {"version": row.version, "graph_iri": graph, "status": row.status.value}
    result = await session.execute(_DELETE_ROWS, {"source": dataset_id})
    deleted = int(getattr(result, "rowcount", 0) or 0)
    memberships = {}
    try:
        for vocabulary_id in await rule_value_sets(session):
            memberships[vocabulary_id] = await refresh_membership(
                session,
                vocabulary_id,
                qlever=qlever,
                context_version=settings.context_version,
            )
    except QLeverError as error:
        await session.rollback()
        raise SidecarError(QLEVER_FAILED, {"dataset_id": dataset_id}) from error
    row.version = None
    row.graph_iri = None
    row.entity_count = 0
    row.status = SidecarDatasetStatus.UNLOADED
    row.manifest = {
        "unloaded": {
            "version": before["version"],
            "graph": graph,
            "rows_deleted": deleted,
            "at": datetime.now(UTC).isoformat(),
            "by": str(actor_id) if actor_id is not None else None,
            "memberships": memberships,
        }
    }
    await write_admin_audit(
        session,
        actor_id=actor_id,
        action="sidecar.unload",
        target=dataset_id,
        before=before,
        after={"status": SidecarDatasetStatus.UNLOADED.value, "rows_deleted": deleted},
    )
    await session.commit()
    if qlever is not None and (orphan := await drop_graphs(qlever, graphs)):
        row.manifest = {**row.manifest, "orphan_graph": orphan}
        await session.commit()
    return view(row, dataset_id)
