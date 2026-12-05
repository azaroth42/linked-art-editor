"""The events of a merge and an unmerge, as the unchanged worker applies them (contract 2.6
§3.7; tests 32, 34, 35)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import pyoxigraph
import pytest
from uuid_utils.compat import uuid7

from lae.bootstrap.common import QLEVER_INDEX_WATERMARK
from lae.bootstrap.export import export_nt
from lae.db.models import OutboxEventKind
from lae.ids import NODE_PATH
from lae.settings import Settings
from lae.sync.events import translate_event
from lae.sync.worker import catch_up
from tests.api.conftest import BASE_URI
from tests.curation.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    IndexClient,
    curated_fixture,
    fresh_index_fixture,
    index_fixture,
    sync,
)
from tests.merge.conftest import merge, merged, unmerge
from tests.publish.conftest import Caller
from tests.sync.conftest import (
    RecordingClient,
    copy_store,
    operations,
    pending_events,
    publish_new,
    set_watermark,
    target_of,
)

pytestmark = pytest.mark.usefixtures("fresh_index")

NAME_ID = "https://museum.example.org/name/"


def subjects_in(store: pyoxigraph.Store, uri: str) -> set[str]:
    return {
        quad.subject.value
        for quad in store
        if quad.subject.value == uri or quad.subject.value.startswith(uri + NODE_PATH)
    }


async def person_with_derived_node(curated: Curated, who: Caller, name: str) -> tuple[UUID, str]:
    template = {
        "_label": name,
        "identified_by": [
            {"type": "Name", "content": name},
            {"id": f"{NAME_ID}{uuid7()}", "type": "Name", "content": f"{name} (museum)"},
        ],
    }
    return await publish_new(curated.served, who, template)


async def referrer(curated: Curated, who: Caller, target: str) -> tuple[UUID, str]:
    return await publish_new(
        curated.served,
        who,
        {
            "_label": "Engine",
            "identified_by": [{"type": "Name", "content": "Engine"}],
            "produced_by": {
                "type": "Production",
                "carried_out_by": [{"id": target, "type": "Person"}],
            },
        },
        "HumanMadeObject",
    )


async def export_store(db_url: str, tmp_path: Path, name: str) -> tuple[pyoxigraph.Store, str]:
    out = tmp_path / f"{name}.nt"
    settings = Settings(database_url=db_url, base_uri=BASE_URI, context_version=1)
    await export_nt(out, settings=settings, workers=1)
    store = pyoxigraph.Store()
    store.load(input=out.read_bytes(), format=pyoxigraph.RdfFormat.N_QUADS)
    default = pyoxigraph.Store()
    default.extend(
        pyoxigraph.Quad(q.subject, q.predicate, q.object)
        for q in store
        if q.graph_name == pyoxigraph.DefaultGraph()
    )
    return default, out.read_text()


def triples_of(store: pyoxigraph.Store, uris: list[str]) -> set[Any]:
    return {
        q.triple
        for q in store
        if any(q.subject.value == u or q.subject.value.startswith(u + NODE_PATH) for u in uris)
    }


async def kinds_and_modes(conn: asyncpg.Connection) -> dict[UUID, tuple[OutboxEventKind, str]]:
    found: dict[UUID, tuple[OutboxEventKind, str]] = {}
    for event in await pending_events(conn):
        update = await translate_event(conn, event)
        parts = operations(update)
        if parts and all(p.startswith("DELETE WHERE") for p in parts):
            mode = "retract"
        elif parts and parts[0].startswith("DELETE WHERE"):
            mode = "replace"
        else:
            mode = "diff"
        found[event.record_id] = (event.kind, mode)
    return found


# -- 32: the events translate -------------------------------------------------------------------


async def test_merge_and_unmerge_events_translate(
    curated: Curated, editor: Caller, conn: asyncpg.Connection, db_url: str, tmp_path: Path
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    a_id, a_uri = await person_with_derived_node(curated, editor, "Ada")
    b_id, b_uri = await person_with_derived_node(curated, editor, "Augusta")
    r_id, r_uri = await referrer(curated, editor, a_uri)
    await sync(conn, index)
    held = subjects_in(index.store, a_uri)
    assert any(s.startswith(a_uri + NODE_PATH) for s in held)
    result = await merged(curated, editor, a_id, b_id)

    modes = await kinds_and_modes(conn)
    assert modes == {
        a_id: (OutboxEventKind.DELETE, "retract"),
        b_id: (OutboxEventKind.PUBLISH, "diff"),
        r_id: (OutboxEventKind.PUBLISH, "diff"),
    }
    (delete_event,) = [e for e in await pending_events(conn) if e.record_id == a_id]
    retracted = await translate_event(conn, delete_event)
    for subject in held:
        assert f"<{subject}> ?p ?o" in retracted
    await sync(conn, index)
    assert subjects_in(index.store, a_uri) == set()
    expected, _ = await export_store(db_url, tmp_path, "merged")
    uris = [a_uri, b_uri, r_uri]
    assert triples_of(index.store, uris) == triples_of(expected, uris)

    assert (await unmerge(curated, editor, result["merge_batch_id"])).status_code == 200
    modes = await kinds_and_modes(conn)
    assert modes[a_id] == (OutboxEventKind.PUBLISH, "replace")
    assert modes[b_id] == modes[r_id] == (OutboxEventKind.PUBLISH, "diff")
    await sync(conn, index)
    expected, _ = await export_store(db_url, tmp_path, "unmerged")
    assert triples_of(index.store, uris) == triples_of(expected, uris)
    assert subjects_in(index.store, a_uri) == held


# -- 34: a rebuild after a merge and after an unmerge -------------------------------------------


async def test_a_rebuild_after_a_merge_and_after_an_unmerge(
    curated: Curated, editor: Caller, conn: asyncpg.Connection, db_url: str, tmp_path: Path
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    a_id, a_uri = await person_with_derived_node(curated, editor, "Ada")
    b_id, b_uri = await person_with_derived_node(curated, editor, "Augusta")
    await sync(conn, index)
    old_index = copy_store(index.store)  # an index built before the merge
    result = await merged(curated, editor, a_id, b_id)
    merge_events = [e.id for e in await pending_events(conn)]
    await sync(conn, index)

    _, text = await export_store(db_url, tmp_path, "after-merge")
    assert not any(line.startswith(f"<{a_uri}") for line in text.splitlines())
    assert f"<{b_uri}> <https://linked.art/ns/terms/equivalent> <{a_uri}>" in text

    # catch_up from a watermark below the merge's events, into a store holding A
    await set_watermark(conn, min(merge_events) - 1)
    restored = RecordingClient(old_index)
    assert subjects_in(restored.store, a_uri)
    assert await catch_up(conn, target_of(restored)) >= 1
    assert subjects_in(restored.store, a_uri) == set()
    assert await conn.fetchval(
        "SELECT value::text::bigint FROM sync_state WHERE key = $1", QLEVER_INDEX_WATERMARK
    ) >= max(merge_events)

    assert (await unmerge(curated, editor, result["merge_batch_id"])).status_code == 200
    _, text = await export_store(db_url, tmp_path, "after-unmerge")
    assert any(line.startswith(f"<{a_uri}> ") for line in text.splitlines())
    assert f"<{b_uri}> <https://linked.art/ns/terms/equivalent> <{a_uri}>" not in text


# -- 35: a dead-lettered merge event ------------------------------------------------------------


async def test_a_dead_lettered_merge_event_heals(
    curated: Curated, editor: Caller, conn: asyncpg.Connection, db_url: str, tmp_path: Path
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    group_id, group_uri = await publish_new(
        curated.served,
        editor,
        {"_label": "Society", "identified_by": [{"type": "Name", "content": "Society"}]},
        "Group",
    )
    a_id, a_uri = await publish_new(
        curated.served,
        editor,
        {
            "_label": "Ada",
            "identified_by": [{"type": "Name", "content": "Ada"}],
            "member_of": [{"id": group_uri, "type": "Group"}],
        },
    )
    b_id, b_uri = await person_with_derived_node(curated, editor, "Augusta")
    _, r_uri = await referrer(curated, editor, a_uri)
    await sync(conn, index)
    a_triples = triples_of(index.store, [a_uri])
    response = await merge(curated, editor, a_id, b_id, field_plan={"member_of": "target"})
    assert response.status_code == 200, response.text
    result = response.json()
    (dead,) = [e for e in await pending_events(conn) if e.record_id == a_id]
    await conn.execute(
        "UPDATE outbox_events SET status = 'failed', attempts = 5 WHERE id = $1", dead.id
    )
    await sync(conn, index)
    assert triples_of(index.store, [a_uri]) == a_triples  # A's triples stay

    # A never counts as a referrer: its ghost in the index still cites the group, but A is in
    # the unsynced set (a dead letter) and merged, so the group can be deleted.
    response = await curated.client.delete(f"/api/records/{group_id}", headers=editor.headers)
    assert response.status_code == 200, response.text

    assert (await unmerge(curated, editor, result["merge_batch_id"])).status_code == 200
    (replace,) = [e for e in await pending_events(conn) if e.record_id == a_id]
    update = await translate_event(conn, replace)
    assert operations(update)[0].startswith("DELETE WHERE")
    await sync(conn, index)
    expected, _ = await export_store(db_url, tmp_path, "healed")
    uris = [a_uri, b_uri, r_uri]
    assert triples_of(index.store, uris) == triples_of(expected, uris)
    assert triples_of(index.store, [a_uri]) == a_triples
