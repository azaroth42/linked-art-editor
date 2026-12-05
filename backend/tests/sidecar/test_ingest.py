"""The ingestion cascade (``lae.sidecar.ingest``) and unload, against the test database.

QLever is ``FakeGraphStore``: the tests check which graphs are dropped and filled, and in which
order, and that a QLever failure leaves the live version as it was.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.db.models import EntityLabel, SidecarDatasetStatus, VocabularyMembership
from lae.settings import Settings
from lae.sidecar.datasets import (
    DATASET_BUSY,
    DUPLICATE_ID,
    INVALID_VERSION,
    NO_RECORDS,
    NOT_A_RECORD,
    QLEVER_FAILED,
    SOURCE_UNREADABLE,
    UNKNOWN_DATASET,
    VERSION_ACTIVE,
    SidecarError,
    nquads_path,
    report_path,
    version_graph,
)
from lae.sidecar.ingest import SIDECAR_LOCK, ingest
from lae.sidecar.service import list_datasets, unload
from lae.vocab.loader import ImportSummary
from tests.sidecar.conftest import (
    AAT,
    DUTCH,
    NATIONALITY,
    ULAN,
    FakeGraphStore,
    concept,
    dataset,
    label_row,
    person,
    write_jsonl,
)

pytestmark = pytest.mark.usefixtures("clean_sidecars")


async def load(
    settings: Settings,
    store: FakeGraphStore | None,
    dataset_id: str,
    path: Path,
    version: str,
    **kwargs: Any,
) -> dict[str, Any]:
    client = store.client() if store is not None else None
    try:
        return await ingest(dataset_id, path, version, settings=settings, qlever=client, **kwargs)
    finally:
        if client is not None:
            await client.aclose()


async def test_a_load_writes_labels_graph_files_and_manifest(
    db_engine: AsyncEngine,
    sidecar_settings: Settings,
    graph_store: FakeGraphStore,
    tmp_path: Path,
) -> None:
    source = write_jsonl(
        tmp_path / "ulan.jsonl",
        person("500011051", "Rembrandt"),
        "not a record",
        person("500011051", "Rembrandt again"),
        person("500115493", "Vermeer", born="1632", died="1675"),
    )
    manifest = await load(sidecar_settings, graph_store, "ulan", source, "2026-12")

    graph = version_graph("ulan", "2026-12")
    assert manifest["entities"] == 2 and manifest["lines"] == 4
    assert manifest["rejected"] == {DUPLICATE_ID: 1, NOT_A_RECORD: 1}
    assert manifest["inserted"] == 2 and manifest["updated"] == 0
    assert manifest["graph"] == graph and manifest["graph_built"] is True
    assert manifest["previous_version"] is None
    # The staging graph is dropped first (a rerun after a crash), then filled.
    assert graph_store.drops() == [graph]
    assert set(graph_store.inserted_graphs()) == {graph}
    assert graph_store.updates[0].startswith("DROP SILENT GRAPH")

    row = await dataset(db_engine, "ulan")
    assert row is not None
    assert row.status == SidecarDatasetStatus.ACTIVE
    assert (row.version, row.graph_iri, row.entity_count) == ("2026-12", graph, 2)
    assert row.loaded_at is not None

    rembrandt = await label_row(db_engine, f"{ULAN}500011051")
    assert rembrandt is not None
    assert (rembrandt.source, rembrandt.type, rembrandt.default_label) == (
        "ulan",
        "Person",
        "Rembrandt",
    )

    with gzip.open(nquads_path(sidecar_settings, "ulan", "2026-12"), "rt") as handle:
        quads = handle.read().splitlines()
    assert len(quads) == manifest["triples"]
    assert all(quad.endswith(f" <{graph}> .") for quad in quads)
    report = [
        json.loads(line)
        for line in report_path(sidecar_settings, "ulan", "2026-12").read_text().splitlines()
    ]
    assert sorted(item["code"] for item in report) == [NOT_A_RECORD, DUPLICATE_ID]


async def test_inline_metatypes_reach_the_concepts_rows(
    db_engine: AsyncEngine, sidecar_settings: Settings, tmp_path: Path
) -> None:
    # A concept no other record names (#281): Dutch is a nationality in corpus records other
    # tests publish into the same database, and the load harvests those records' metatypes too.
    culture = f"{AAT}300999281"
    aat = write_jsonl(tmp_path / "aat.jsonl", concept("300999281", "Dutch"))
    await load(sidecar_settings, None, "aat", aat, "v1")
    dutch = await label_row(db_engine, culture)
    assert dutch is not None and dutch.metatype_uris == []

    ulan = write_jsonl(
        tmp_path / "ulan.jsonl", person("500011051", "Rembrandt", nationality=culture)
    )
    manifest = await load(sidecar_settings, None, "ulan", ulan, "v1")
    assert manifest["metatype_pairs"] == 1 and manifest["graph_built"] is False
    dutch = await label_row(db_engine, culture)
    assert dutch is not None and dutch.metatype_uris == [NATIONALITY]


async def test_rule_value_sets_are_refreshed_in_the_swap(
    db_engine: AsyncEngine,
    sidecar_settings: Settings,
    tmp_path: Path,
    registry: ImportSummary,
) -> None:
    source = write_jsonl(
        tmp_path / "aat.jsonl",
        concept("300111175", "Dutch", metatype=NATIONALITY),
        concept("300111159", "Flemish", metatype=NATIONALITY),
    )
    manifest = await load(sidecar_settings, None, "aat", source, "v1")
    assert manifest["memberships"]["vocab:nationality"] >= 2
    async with AsyncSession(db_engine) as session:
        members = set(
            await session.scalars(
                select(VocabularyMembership.uri).where(
                    VocabularyMembership.vocabulary_id == "vocab:nationality"
                )
            )
        )
    assert {DUTCH, f"{AAT}300111159"} <= members


async def test_a_new_version_replaces_the_old_and_drops_its_graph(
    db_engine: AsyncEngine,
    sidecar_settings: Settings,
    graph_store: FakeGraphStore,
    tmp_path: Path,
) -> None:
    first = write_jsonl(
        tmp_path / "v1.jsonl", person("1", "One"), person("2", "Two"), person("3", "Three")
    )
    await load(sidecar_settings, graph_store, "ulan", first, "v1")
    graph_store.updates.clear()

    second = write_jsonl(tmp_path / "v2.jsonl", person("1", "One"), person("2", "Two renamed"))
    manifest = await load(sidecar_settings, graph_store, "ulan", second, "v2")
    assert (manifest["inserted"], manifest["updated"], manifest["unchanged"]) == (0, 1, 1)
    assert manifest["stale"] == 1 and manifest["pruned"] == 0
    assert manifest["previous_version"] == "v1"
    # Drop the staging graph, fill it, and only after the swap drop the old version's graph.
    assert graph_store.drops() == [version_graph("ulan", "v2"), version_graph("ulan", "v1")]
    assert graph_store.updates[-1] == f"DROP SILENT GRAPH <{version_graph('ulan', 'v1')}>"
    # Without prune the entity the new version lacks stays.
    assert await label_row(db_engine, f"{ULAN}3") is not None
    renamed = await label_row(db_engine, f"{ULAN}2")
    assert renamed is not None and renamed.default_label == "Two renamed"

    third = write_jsonl(tmp_path / "v3.jsonl", person("1", "One"))
    manifest = await load(sidecar_settings, graph_store, "ulan", third, "v3", prune=True)
    assert manifest["pruned"] == 2 and manifest["stale"] == 0
    assert await label_row(db_engine, f"{ULAN}3") is None
    row = await dataset(db_engine, "ulan")
    assert row is not None and row.entity_count == 1


async def test_a_row_of_another_source_is_not_overwritten(
    db_engine: AsyncEngine, sidecar_settings: Settings, tmp_path: Path
) -> None:
    uri = f"{ULAN}77"
    async with AsyncSession(db_engine) as session:
        session.add(
            EntityLabel(
                uri=uri,
                type="Person",
                labels={"en": "Local"},
                default_label="Local",
                source="local",
            )
        )
        await session.commit()
    try:
        source = write_jsonl(tmp_path / "ulan.jsonl", person("77", "Getty"), person("78", "B"))
        manifest = await load(sidecar_settings, None, "ulan", source, "v1")
        assert manifest["conflicts"] == 1 and manifest["inserted"] == 1
        kept = await label_row(db_engine, uri)
        assert kept is not None and (kept.source, kept.default_label) == ("local", "Local")
    finally:
        async with AsyncSession(db_engine) as session:
            await session.execute(text("DELETE FROM entity_labels WHERE uri = :u"), {"u": uri})
            await session.commit()


async def test_a_qlever_failure_keeps_the_live_version(
    db_engine: AsyncEngine,
    sidecar_settings: Settings,
    graph_store: FakeGraphStore,
    tmp_path: Path,
) -> None:
    first = write_jsonl(tmp_path / "v1.jsonl", person("1", "One"))
    await load(sidecar_settings, graph_store, "ulan", first, "v1")
    graph_store.updates.clear()
    graph_store.fail_update = lambda update: update.startswith("INSERT DATA")
    second = write_jsonl(tmp_path / "v2.jsonl", person("1", "One changed"))

    with pytest.raises(SidecarError) as failure:
        await load(sidecar_settings, graph_store, "ulan", second, "v2")

    assert failure.value.code == QLEVER_FAILED
    row = await dataset(db_engine, "ulan")
    assert row is not None
    assert (row.status, row.version) == (SidecarDatasetStatus.ACTIVE, "v1")
    assert row.manifest["last_failure"]["code"] == QLEVER_FAILED
    assert row.manifest["last_failure"]["version"] == "v2"
    assert "loading" not in row.manifest
    # The half-filled staging graph is dropped; the live one is not.
    assert graph_store.drops()[-1] == version_graph("ulan", "v2")
    assert version_graph("ulan", "v1") not in graph_store.drops()
    one = await label_row(db_engine, f"{ULAN}1")
    assert one is not None and one.default_label == "One"
    assert not nquads_path(sidecar_settings, "ulan", "v2").exists()
    # The lock was released: the next load runs.
    graph_store.fail_update = lambda update: False
    manifest = await load(sidecar_settings, graph_store, "ulan", second, "v2")
    assert manifest["updated"] == 1


async def test_a_file_without_records_fails_the_load(
    db_engine: AsyncEngine, sidecar_settings: Settings, tmp_path: Path
) -> None:
    source = write_jsonl(tmp_path / "junk.jsonl", "nothing", "here")
    with pytest.raises(SidecarError) as failure:
        await load(sidecar_settings, None, "tgn", source, "v1")
    assert failure.value.code == NO_RECORDS
    row = await dataset(db_engine, "tgn")
    assert row is not None and row.status == SidecarDatasetStatus.FAILED
    assert row.manifest["last_failure"]["code"] == NO_RECORDS


async def test_requests_that_cannot_start_are_refused(
    db_engine: AsyncEngine, sidecar_settings: Settings, tmp_path: Path
) -> None:
    source = write_jsonl(tmp_path / "ulan.jsonl", person("1", "One"))

    async def code(*args: Any, **kwargs: Any) -> str:
        with pytest.raises(SidecarError) as failure:
            await load(sidecar_settings, None, *args, **kwargs)
        return failure.value.code

    assert await code("viaf", source, "v1") == UNKNOWN_DATASET
    assert await code("ulan", source, "../v1") == INVALID_VERSION
    assert await code("ulan", tmp_path / "missing.jsonl", "v1") == SOURCE_UNREADABLE

    await load(sidecar_settings, None, "ulan", source, "v1")
    assert await code("ulan", source, "v1") == VERSION_ACTIVE

    async with db_engine.connect() as other:
        await other.execute(
            text("SELECT pg_advisory_lock(:key, hashtext('ulan'))"), {"key": SIDECAR_LOCK}
        )
        assert await code("ulan", source, "v2") == DATASET_BUSY
        await other.execute(text("SELECT pg_advisory_unlock_all()"))
    row = await dataset(db_engine, "ulan")
    assert row is not None and (row.status, row.version) == (SidecarDatasetStatus.ACTIVE, "v1")


async def test_unload_removes_the_rows_and_the_graph(
    db_engine: AsyncEngine,
    sidecar_settings: Settings,
    graph_store: FakeGraphStore,
    tmp_path: Path,
) -> None:
    source = write_jsonl(tmp_path / "ulan.jsonl", person("1", "One"), person("2", "Two"))
    await load(sidecar_settings, graph_store, "ulan", source, "v1")
    graph_store.updates.clear()

    async with db_engine.connect() as conn:
        client = graph_store.client()
        try:
            after = await unload(conn, "ulan", settings=sidecar_settings, qlever=client)
        finally:
            await client.aclose()

    assert after.status == SidecarDatasetStatus.UNLOADED
    assert after.version is None and after.entity_count == 0
    assert after.manifest["unloaded"]["rows_deleted"] == 2
    assert graph_store.updates == [f"DROP SILENT GRAPH <{version_graph('ulan', 'v1')}>"]
    assert await label_row(db_engine, f"{ULAN}1") is None

    async with AsyncSession(db_engine) as session:
        views = await list_datasets(session)
    assert [view.id for view in views] == ["aat", "ulan", "tgn", "wikidata", "geonames"]
    assert all(view.status == SidecarDatasetStatus.UNLOADED for view in views)


async def test_a_gzipped_lux_export_loads_with_workers(
    db_engine: AsyncEngine, sidecar_settings: Settings, tmp_path: Path
) -> None:
    source = tmp_path / "ulan.jsonl.gz"
    with gzip.open(source, "wt") as handle:
        for number in range(1, 6):
            handle.write(f"{number}\t{json.dumps({'data': person(str(number), f'P{number}')})}\n")
    manifest = await load(sidecar_settings, None, "ulan", source, "v1", workers=2)
    assert manifest["entities"] == 5 and manifest["rejected"] == {}
    row = await dataset(db_engine, "ulan")
    assert row is not None and row.entity_count == 5
