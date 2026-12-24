"""A load with ``no_graph`` (``lae sidecar load --no-graph``, issue #311): PostgreSQL only.

It sends QLever nothing, whether the active index is the one of ``LAE_QLEVER_URL``, a managed
one (``sync_state.qlever_active``, there after the first blue/green rebuild) or none; the
dataset is listed as not in the index until an index is built from a later export. QLever is
``FakeGraphStore``, reached through the client ``lae.sidecar.ingest`` makes of the active index.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.bootstrap.common import QLEVER_INDEX_WATERMARK_TIME
from lae.db.models import VocabularyMembership
from lae.settings import Settings
from lae.sidecar import ingest as ingest_module
from lae.sidecar.datasets import QLEVER_FAILED, SidecarError, version_graph
from lae.sidecar.ingest import ingest, load_engine
from lae.sidecar.service import SidecarDatasetView, list_datasets, unload
from lae.sync.active import ACTIVE_KEY, ActiveIndex, legacy_index
from lae.vocab.loader import ImportSummary
from tests.sidecar.conftest import (
    AAT,
    NATIONALITY,
    QLEVER_URL,
    ULAN,
    FakeGraphStore,
    concept,
    label_row,
    person,
    write_jsonl,
)

MANAGED_URL = "http://managed.test:7311"
KEYS = [ACTIVE_KEY, QLEVER_INDEX_WATERMARK_TIME]


async def put_state(engine: AsyncEngine, key: str, value: Any) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM sync_state WHERE key = :key"), {"key": key})
        if value is not None:
            await conn.execute(
                text("INSERT INTO sync_state (key, value) VALUES (:key, CAST(:value AS jsonb))"),
                {"key": key, "value": json.dumps(value)},
            )


@pytest.fixture(autouse=True)
async def sync_state(db_engine: AsyncEngine, clean_sidecars: None) -> AsyncIterator[None]:
    """No active index and no watermark time before the test; what was there is put back."""
    async with db_engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT key, value FROM sync_state WHERE key = ANY(:keys)"), {"keys": KEYS}
        )
        before = {row.key: row.value for row in rows}
    for key in KEYS:
        await put_state(db_engine, key, None)
    try:
        yield
    finally:
        for key in KEYS:
            await put_state(db_engine, key, before.get(key))


@pytest.fixture
def clients(monkeypatch: pytest.MonkeyPatch, graph_store: FakeGraphStore) -> list[str]:
    """Every index a client was made of (its URL); the clients talk to ``graph_store``."""
    made: list[str] = []

    def client_for(index: ActiveIndex, *_: Any, **__: Any) -> Any:
        made.append(index.url)
        return graph_store.client()

    monkeypatch.setattr(ingest_module, "client_for", client_for)
    return made


async def set_index(engine: AsyncEngine, settings: Settings, index: str) -> Settings:
    """``settings`` for an installation with a ``managed``, ``legacy`` or ``no`` index."""
    if index == "managed":  # LAE_QLEVER_URL is not set: the row alone names the index
        value = legacy_index(settings).as_json() | {
            "generation": 1,
            "url": MANAGED_URL,
            "update_url": MANAGED_URL,
            "name": "lae-r1",
            "port": 7311,
            "managed": True,
        }
        await put_state(engine, ACTIVE_KEY, value)
    if index == "legacy":
        return settings.model_copy(update={"qlever_url": QLEVER_URL})
    return settings


async def ulan_view(engine: AsyncEngine) -> SidecarDatasetView:
    async with AsyncSession(engine) as session:
        return next(row for row in await list_datasets(session) if row.id == "ulan")


@pytest.mark.parametrize("index", ["managed", "legacy", "no"])
async def test_a_no_graph_load_sends_qlever_nothing(
    db_engine: AsyncEngine,
    sidecar_settings: Settings,
    graph_store: FakeGraphStore,
    clients: list[str],
    registry: ImportSummary,  # rule Value Sets: their refresh queries QLever by default
    tmp_path: Path,
    index: str,
) -> None:
    settings = await set_index(db_engine, sidecar_settings, index)
    graph_store.down = True  # a stopped QLever does not matter either
    source = write_jsonl(tmp_path / "ulan.jsonl", person("1", "One"), person("2", "Two"))

    manifest = await ingest(
        "ulan", source, "v1", settings=settings, active_index=True, no_graph=True
    )

    assert clients == [] and graph_store.updates == [] and graph_store.queries == []
    assert manifest["entities"] == 2 and manifest["graph_built"] is False
    assert Path(manifest["nquads"]).is_file()  # what the rebuild reads  # noqa: ASYNC240
    assert await label_row(db_engine, f"{ULAN}1") is not None
    assert manifest["autocomplete"]["pending"] == 0  # the names are indexed in PostgreSQL
    row = await ulan_view(db_engine)
    assert (row.status.value, row.version, row.in_index) == ("active", "v1", False)


@pytest.mark.parametrize(("index", "url"), [("managed", MANAGED_URL), ("legacy", QLEVER_URL)])
async def test_a_load_writes_to_the_active_index_by_default(
    db_engine: AsyncEngine,
    sidecar_settings: Settings,
    graph_store: FakeGraphStore,
    clients: list[str],
    tmp_path: Path,
    index: str,
    url: str,
) -> None:
    settings = await set_index(db_engine, sidecar_settings, index)
    source = write_jsonl(tmp_path / "ulan.jsonl", person("1", "One"))

    manifest = await ingest("ulan", source, "v1", settings=settings, active_index=True)

    graph = version_graph("ulan", "v1")
    assert clients == [url]
    assert graph_store.drops() == [graph] and graph_store.inserted_graphs() == [graph]
    assert manifest["graph_built"] is True and "index_graphs" not in manifest
    assert (await ulan_view(db_engine)).in_index is True

    graph_store.down = True
    with pytest.raises(SidecarError) as failure:
        await ingest("ulan", source, "v2", settings=settings, active_index=True)
    assert failure.value.code == QLEVER_FAILED


async def test_the_dataset_is_in_the_index_once_one_is_built_from_a_later_export(
    db_engine: AsyncEngine, sidecar_settings: Settings, tmp_path: Path
) -> None:
    assert (await ulan_view(db_engine)).in_index is None
    source = write_jsonl(tmp_path / "ulan.jsonl", person("1", "One"))
    await ingest("ulan", source, "v1", settings=sidecar_settings, no_graph=True)
    now = datetime.now(UTC)
    for built_from, expected in (
        (now - timedelta(hours=1), False),  # the index in use, or one rolled back to
        (now, True),
    ):
        await put_state(db_engine, QLEVER_INDEX_WATERMARK_TIME, built_from.isoformat())
        assert (await ulan_view(db_engine)).in_index is expected


@pytest.mark.parametrize("then", ["load", "unload"])
async def test_graphs_a_no_graph_load_left_in_the_index_are_dropped_later(
    db_engine: AsyncEngine,
    sidecar_settings: Settings,
    graph_store: FakeGraphStore,
    clients: list[str],
    tmp_path: Path,
    then: str,
) -> None:
    settings = await set_index(db_engine, sidecar_settings, "managed")
    source = write_jsonl(tmp_path / "ulan.jsonl", person("1", "One"))
    v1, v2, v3, v4 = (version_graph("ulan", version) for version in ("v1", "v2", "v3", "v4"))

    async def load(version: str, *, no_graph: bool = False) -> dict[str, Any]:
        return await ingest(
            "ulan", source, version, settings=settings, active_index=True, no_graph=no_graph
        )

    await load("v1")
    graph_store.updates.clear()
    assert (await load("v2", no_graph=True))["index_graphs"] == [v1]
    assert (await load("v3", no_graph=True))["index_graphs"] == [v2, v1]
    assert graph_store.updates == []
    if then == "load":
        manifest = await load("v4")
        assert graph_store.drops() == [v4, v3, v2, v1]
        assert "index_graphs" not in manifest
        return
    engine = load_engine(settings)
    try:
        async with engine.connect() as conn:
            await unload(conn, "ulan", settings=settings, active_index=True)
    finally:
        await engine.dispose()
    assert graph_store.drops() == [v3, v2, v1]


async def test_a_no_graph_load_keeps_the_members_only_qlever_knows(
    db_engine: AsyncEngine,
    sidecar_settings: Settings,
    registry: ImportSummary,
    tmp_path: Path,
) -> None:
    known, new = f"{AAT}300999311", f"{AAT}300999312"
    member = {"vid": "vocab:nationality", "uri": known}
    async with db_engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO vocabulary_membership (vocabulary_id, uri) VALUES (:vid, :uri)"),
            member,
        )
    try:
        source = write_jsonl(
            tmp_path / "aat.jsonl", concept("300999312", "New", metatype=NATIONALITY)
        )
        await ingest("aat", source, "v1", settings=sidecar_settings, no_graph=True)
        async with AsyncSession(db_engine) as session:
            members = set(
                await session.scalars(
                    select(VocabularyMembership.uri).where(
                        VocabularyMembership.vocabulary_id == "vocab:nationality"
                    )
                )
            )
        assert {known, new} <= members
    finally:
        async with db_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM vocabulary_membership WHERE vocabulary_id = :vid AND uri = :uri"),
                member,
            )
