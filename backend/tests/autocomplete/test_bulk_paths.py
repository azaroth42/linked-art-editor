"""The bulk write paths of the names tables: the bootstrap's and the sidecars' (contract 2.20c
§3.3, §3.4, §7 tests 32 to 35)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

import lae.sidecar.ingest as ingest_module
from lae.autocomplete import jobs
from lae.autocomplete.facts import facts_of
from lae.bootstrap.aat import load_aat_labels
from lae.bootstrap.load import load
from lae.bootstrap.rewrite import rewrite_refs
from lae.settings import Settings
from lae.sidecar.ingest import ingest, load_engine
from lae.sidecar.service import unload
from tests.api.conftest import auth_headers
from tests.autocomplete.support import (
    ask,
    assert_audited,
    assert_current,
    assert_gone,
    assert_rows,
    connect,
    found_uris,
    stored,
)
from tests.search.conftest import put_label, serve, word
from tests.sidecar.conftest import AAT, TGN, ULAN, concept, dataset, person, place, write_jsonl

CONTEXT = "https://linked.art/ns/v1/linked-art.json"


def document(uri: str, type_name: str, *names: str, **more: Any) -> dict[str, Any]:
    return {
        "@context": CONTEXT,
        "id": uri,
        "type": type_name,
        "_label": names[0],
        "identified_by": [{"type": "Name", "content": name} for name in names],
        **more,
    }


# --- 32, 33: the bootstrap -----------------------------------------------------------------------


async def test_bootstrap_load(
    bootstrap_settings: Settings, db_url: str, db_engine: AsyncEngine, tmp_path: Path
) -> None:
    """A parent that gets a new URI, and a seeded AAT row that a record supersedes."""
    csv = tmp_path / "aat.csv"
    csv.write_text("aat_code,preferred_name\n300033618,paintings\n300015050,oil paint\n")
    seeded = await load_aat_labels(
        csv, settings=bootstrap_settings, report_path=tmp_path / "aat.report"
    )
    assert seeded["autocomplete"]["complete"] is True
    seed = await stored(db_url, f"{AAT}300033618")
    assert seed is not None and seed.facts.names == ("paintings",)

    parent, child = "https://data.test/place/parent", "https://data.test/place/child"
    source = write_jsonl(
        tmp_path / "in.jsonl",
        document(child, "Place", "Leiden", "Leyden", part_of=[{"id": parent, "type": "Place"}]),
        document(parent, "Place", "Holland"),
        document(f"{AAT}300033618", "Type", "paintings", "schilderijen"),
    )
    summary = await load(
        source, settings=bootstrap_settings, report_path=tmp_path / "load.report", workers=1
    )
    assert summary["autocomplete"]["complete"] is True

    async with connect(db_url) as conn:
        rows = await conn.fetch(
            "SELECT a.alias_uri, r.uri FROM record_aliases a JOIN records r ON r.id = a.record_id"
        )
    uris = {row["alias_uri"]: row["uri"] for row in rows}
    assert set(uris) == {child, parent, f"{AAT}300033618"}
    await assert_current(db_url, *uris.values())
    found = await stored(db_url, uris[child])
    assert found is not None and found.facts.parents == {uris[parent]: None}
    await assert_gone(db_url, f"{AAT}300033618")  # superseded
    await assert_audited(db_url, f"{AAT}300015050")

    headers = await auth_headers(db_engine, "Viewer")
    async with serve(db_url) as client:
        [hit] = await ask(client, headers, "leyden")
        assert (hit["id"], hit["context"]) == (uris[child], "Holland")
        assert await found_uris(client, headers, "schilderijen") == [uris[f"{AAT}300033618"]]
        assert await found_uris(client, headers, "oil paint") == [f"{AAT}300015050"]


async def test_rewrite_refs_writes_the_new_parents(
    bootstrap_settings: Settings, db_url: str, tmp_path: Path
) -> None:
    """The parent is loaded after its child: the child's reference changes, and its facts."""
    parent, child = "https://data.test/place/late", "https://data.test/place/early"
    report = tmp_path / "report"
    first = document(child, "Place", "Early", part_of=[{"id": parent, "type": "Place"}])
    await load(
        write_jsonl(tmp_path / "1.jsonl", first),
        settings=bootstrap_settings,
        report_path=report,
        workers=1,
    )
    async with connect(db_url) as conn:
        uri = await conn.fetchval("SELECT uri FROM records")
    before = await stored(db_url, uri)
    assert before is not None and before.facts.parents == {parent: None}
    await load(
        write_jsonl(tmp_path / "2.jsonl", document(parent, "Place", "Late")),
        settings=bootstrap_settings,
        report_path=report,
        workers=1,
    )
    summary = await rewrite_refs(settings=bootstrap_settings, workers=1)
    assert summary["changed"] == 1 and summary["autocomplete"]["filled"] == 1
    await assert_current(db_url, uri)
    after = await stored(db_url, uri)
    assert after is not None and after.facts.parents != before.facts.parents


async def test_a_record_replaces_the_names_of_the_row_it_takes_over(
    bootstrap_settings: Settings, db_url: str, db_engine: AsyncEngine, tmp_path: Path
) -> None:
    """``_LABEL_UPSERT`` overwrites a row another source had written under the record's URI."""
    uri = f"{bootstrap_settings.base_uri}01938c7e-0000-7000-8000-00000000beef"
    await put_label(db_engine, uri, "Type", "a seed's name", source="aat")
    source = write_jsonl(tmp_path / "in.jsonl", document(uri, "Type", "the record's name"))
    await load(source, settings=bootstrap_settings, report_path=tmp_path / "r", workers=1)
    await assert_current(db_url, uri)


async def test_aat_seed_twice_with_a_changed_name(
    bootstrap_settings: Settings, db_url: str, tmp_path: Path
) -> None:
    csv = tmp_path / "aat.csv"
    for names in (("paintings", "oil paint"), ("painted works", "oil paint")):
        csv.write_text(f"aat_code,preferred_name\n300033618,{names[0]}\n300015050,{names[1]}\n")
        await load_aat_labels(csv, settings=bootstrap_settings, report_path=tmp_path / "r")
        for number, name in zip(("300033618", "300015050"), names, strict=True):
            found = await stored(db_url, f"{AAT}{number}")
            assert found is not None and found.facts.names == (name,)
            assert_rows(found, "Type", found.facts)
        await assert_audited(db_url, f"{AAT}300033618", f"{AAT}300015050")


# --- 34, 35: sidecars ----------------------------------------------------------------------------


@pytest.mark.usefixtures("clean_sidecars", "ready")
async def test_sidecar_load_refresh_prune_and_unload(
    sidecar_settings: Settings, db_url: str, db_engine: AsyncEngine, tmp_path: Path
) -> None:
    same, old, new, gone, own = (word() for _ in range(5))
    first = [
        person("1", same),
        person("2", old),
        person("3", gone),
        person("4", own),
    ]
    # A row that another source owns: the load leaves it, and its names, alone.
    await put_label(db_engine, f"{ULAN}4", "Person", f"{own} elsewhere", source="local")
    conflict = await stored(db_url, f"{ULAN}4")
    source = write_jsonl(tmp_path / "1.jsonl", *first)
    manifest = await ingest("ulan", source, "v1", settings=sidecar_settings)
    assert manifest["conflicts"] == 1
    assert manifest["autocomplete"]["pending"] == 0
    row = await dataset(db_engine, "ulan")
    assert row is not None and row.manifest["autocomplete"] == manifest["autocomplete"]
    for record in first[:3]:
        assert_rows(await stored(db_url, record["id"]), "Person", facts_of("Person", record))
    assert await stored(db_url, f"{ULAN}4") == conflict
    unchanged = await stored(db_url, f"{ULAN}1")

    headers = await auth_headers(db_engine, "Viewer")
    async with serve(db_url) as client:
        # Every name is found, not only those entity_labels has (one per language).
        [hit] = await ask(client, headers, f"{old} nl")
        assert (hit["id"], hit["context"], hit["source"]) == (f"{ULAN}2", "1606–1669", "ulan")

        second = [person("1", same), person("2", new, born="1607"), person("5", f"{new} two")]
        source = write_jsonl(tmp_path / "2.jsonl", *second)
        await ingest("ulan", source, "v2", settings=sidecar_settings, prune=True)
        for record in second:
            assert_rows(await stored(db_url, record["id"]), "Person", facts_of("Person", record))
        assert await stored(db_url, f"{ULAN}1") == unchanged
        await assert_gone(db_url, f"{ULAN}3")
        await assert_audited(db_url, *(record["id"] for record in second))
        assert await found_uris(client, headers, old) == []
        assert await found_uris(client, headers, gone) == []
        assert await found_uris(client, headers, new) == [f"{ULAN}2", f"{ULAN}5"]

        engine = load_engine(sidecar_settings)
        try:
            async with engine.connect() as conn:
                await unload(conn, "ulan", settings=sidecar_settings)
        finally:
            await engine.dispose()
        await assert_gone(db_url, *(record["id"] for record in second))
        assert await found_uris(client, headers, new) == []
    assert await stored(db_url, f"{ULAN}4") == conflict


@pytest.mark.usefixtures("clean_sidecars", "ready")
async def test_sidecar_context_alone_does_not_index_again(
    sidecar_settings: Settings, db_url: str, tmp_path: Path
) -> None:
    uri = f"{TGN}7006952"
    source = write_jsonl(tmp_path / "1.jsonl", place(uri, "Leiden", parent=f"{TGN}1"))
    await ingest("tgn", source, "v1", settings=sidecar_settings)
    async with connect(db_url) as conn:
        query = (
            "SELECT array_agg(w.xmin::text) FROM autocomplete_words w "
            "JOIN autocomplete_entities e USING (eid) WHERE e.uri = $1"
        )
        before = await conn.fetchval(query, uri)
        source = write_jsonl(tmp_path / "2.jsonl", place(uri, "Leiden", parent=f"{TGN}2"))
        await ingest("tgn", source, "v2", settings=sidecar_settings)
        assert await conn.fetchval(query, uri) == before
    found = await stored(db_url, uri)
    assert found is not None and not found.pending and found.facts.parents == {f"{TGN}2": None}


class Context:
    """As much of the scheduler's ``JobContext`` as the jobs use."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def should_stop(self) -> bool:
        return False


@pytest.mark.usefixtures("clean_sidecars", "ready")
async def test_a_load_over_the_limit_leaves_the_names_to_the_job(
    sidecar_settings: Settings,
    db_url: str,
    db_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with connect(db_url) as conn:  # nothing pending from other tests
        await conn.execute("DELETE FROM autocomplete_entities WHERE pending")
    monkeypatch.setattr(ingest_module, "INDEX_LIMIT", 2)
    keys = [word() for _ in range(3)]
    records = [concept(str(n), key) for n, key in enumerate(keys)]
    source = write_jsonl(tmp_path / "1.jsonl", *records)
    manifest = await ingest("aat", source, "v1", settings=sidecar_settings)
    assert manifest["autocomplete"]["pending"] == 3
    entity = await stored(db_url, f"{AAT}0")
    assert entity is not None and entity.pending and not entity.words
    context: Any = Context(sidecar_settings)
    assert await jobs.index_job(context) == {"indexed": 3, "pending": 0}
    for record in records:
        assert_rows(await stored(db_url, record["id"]), "Type", facts_of("Type", record))
    headers = await auth_headers(db_engine, "Viewer")
    async with serve(db_url) as client:
        assert await found_uris(client, headers, keys[1]) == [f"{AAT}1"]


@pytest.mark.usefixtures("clean_sidecars", "ready")
async def test_a_failure_to_index_does_not_fail_the_load(
    sidecar_settings: Settings,
    db_url: str,
    db_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("no space left")

    monkeypatch.setattr(ingest_module, "index_names", broken)
    source = write_jsonl(tmp_path / "1.jsonl", concept("7", word()))
    manifest = await ingest("aat", source, "v1", settings=sidecar_settings)
    assert manifest["autocomplete"]["pending"] >= 1
    assert "no space left" in manifest["autocomplete"]["error"]
    row = await dataset(db_engine, "aat")
    assert row is not None and row.version == "v1"
    assert json.loads(json.dumps(row.manifest))["autocomplete"] == manifest["autocomplete"]
    entity = await stored(db_url, f"{AAT}7")
    assert entity is not None and entity.pending
