"""Listing and unloading sidecar datasets; shared by ``lae sidecar`` and the admin API.

``list_datasets`` answers one ``SidecarDatasetView`` per dataset id, in
``SIDECAR_DATASET_IDS`` order, whether it has a row yet or not (a missing row is ``unloaded``).

``unload`` (under the dataset's advisory lock, ``LAE-SIDECAR-004`` if a load or unload holds it),
in one transaction: delete the dataset's ``entity_labels`` rows (``source = <id>``), set the row
to ``unloaded`` with no version or graph, refresh every ``rule`` Value Set, write the audit entry;
after the commit, drop the graph in QLever (a failure is recorded as ``manifest.orphan_graph``).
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
from lae.db.models import SIDECAR_DATASET_IDS, SidecarDataset, SidecarDatasetStatus
from lae.logging import get_logger
from lae.settings import Settings
from lae.sidecar.datasets import QLEVER_FAILED, SidecarError, check_dataset
from lae.sidecar.ingest import (
    dataset_row,
    lock_dataset,
    qlever_for_updates,
    refuse_during_rebuild,
    rule_value_sets,
)
from lae.sparql.updates import build_drop_graph
from lae.sync.qlever_client import QLeverClient, QLeverError
from lae.vocab.membership import refresh_membership

logger = get_logger(__name__)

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


def view(row: SidecarDataset | None, dataset_id: str) -> SidecarDatasetView:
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
        )
    return SidecarDatasetView(
        id=row.id,
        version=row.version,
        graph_iri=row.graph_iri,
        entity_count=row.entity_count,
        loaded_at=row.loaded_at,
        status=row.status,
        manifest=row.manifest,
    )


async def list_datasets(session: AsyncSession) -> list[SidecarDatasetView]:
    """Every sidecar dataset, in ``SIDECAR_DATASET_IDS`` order."""
    rows = {row.id: row for row in await session.scalars(select(SidecarDataset))}
    return [view(rows.get(dataset_id), dataset_id) for dataset_id in SIDECAR_DATASET_IDS]


async def get_dataset(session: AsyncSession, dataset_id: str) -> SidecarDatasetView:
    """One sidecar dataset (``LAE-SIDECAR-001`` for an unknown id)."""
    check_dataset(dataset_id)
    row = await session.get(SidecarDataset, dataset_id, populate_existing=True)
    return view(row, dataset_id)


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
    if graph is not None and qlever is not None:
        try:
            await qlever.update(build_drop_graph(graph))
        except QLeverError as error:
            logger.error("sidecar_drop_graph_failed", graph=graph, error=str(error)[:500])
            row.manifest = {**row.manifest, "orphan_graph": graph}
            await session.commit()
    return view(row, dataset_id)
