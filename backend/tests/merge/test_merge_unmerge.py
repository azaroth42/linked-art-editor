"""The guide's Verify for Step 2.6 (contract 2.6 §5 test 1; **QLever**).

A, B, R1, R2: R2 is published through the editor and cites A; R1 is bulk-loaded (published data
written without the editor, as ``lae bootstrap load`` writes it) and cites A directly and A's
alias in a reference nested in another reference. Merge A into B, then undo it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import pyoxigraph
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.bootstrap.export import export_nt
from lae.db.models import Record, RecordStatus
from lae.projection import assign_node_iris, canonical_json
from lae.settings import Settings
from lae.sync.qlever_client import QLeverClient
from tests.api.conftest import BASE_URI, id_of, new_uri
from tests.merge.conftest import (
    CONTEXT,
    Curated,
    IndexClient,
    StartQLever,
    add_alias,
    bulk_loaded,
    index_record,
    merged,
    published_person,
    published_referrer,
    subjects_of,
    sync,
    unmerge,
)
from tests.publish.conftest import Caller

pytestmark = pytest.mark.usefixtures("fresh_index")

EQUIVALENT = "https://linked.art/ns/terms/equivalent"


def path_of(uri: str) -> str:
    return f"/id/{id_of(uri)}"


def pointer_get(data: Any, pointer: str) -> Any:
    for token in pointer.lstrip("/").split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        data = data[int(token)] if isinstance(data, list) else data[token]
    return data


async def data_of(engine: AsyncEngine, record_id: UUID) -> Record:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        record = await session.get(Record, record_id)
        assert record is not None
        return record


async def exported(db_url: str, tmp_path: Path, name: str) -> pyoxigraph.Store:
    """The default-graph triples ``lae bootstrap export-nt`` writes for the database now."""
    out = tmp_path / f"{name}.nt"
    settings = Settings(database_url=db_url, base_uri=BASE_URI, context_version=1)
    await export_nt(out, settings=settings, workers=1)
    store = pyoxigraph.Store()
    store.load(input=out.read_bytes(), format=pyoxigraph.RdfFormat.N_QUADS)
    default = pyoxigraph.Store()
    default.extend(
        pyoxigraph.Quad(quad.subject, quad.predicate, quad.object)
        for quad in store
        if quad.graph_name == pyoxigraph.DefaultGraph()
    )
    return default


def restricted(store: pyoxigraph.Store, uris: list[str]) -> set[pyoxigraph.Triple]:
    """The triples of ``uris`` (subject a record or one of its nodes)."""
    return {
        quad.triple
        for quad in store
        if any(quad.subject.value == u or quad.subject.value.startswith(u + "/node/") for u in uris)
    }


async def record_triples(client: QLeverClient, uri: str) -> int:
    rows = await client.query(
        "SELECT (COUNT(*) AS ?c) WHERE { ?s ?p ?o "
        f'FILTER(?s = <{uri}> || STRSTARTS(STR(?s), "{uri}/node/")) }}'
    )
    count: int = rows[0]["c"]
    return count


async def links(client: QLeverClient, subject: str, obj: str) -> int:
    rows = await client.query(
        "SELECT (COUNT(*) AS ?c) WHERE { ?s ?p ?o "
        f'FILTER((?s = <{subject}> || STRSTARTS(STR(?s), "{subject}/")) && ?o = <{obj}>) }}'
    )
    count: int = rows[0]["c"]
    return count


async def agrees_with_export(
    client: QLeverClient, db_url: str, tmp_path: Path, name: str, uris: list[str]
) -> None:
    """The index holds exactly what an export of the database would give, for ``uris``."""
    expected = await exported(db_url, tmp_path, name)
    if isinstance(client, IndexClient):
        assert restricted(client.store, uris) == restricted(expected, uris)
        return
    for uri in uris:
        assert await record_triples(client, uri) == len(restricted(expected, [uri])), uri


async def test_merge_and_unmerge_with_two_referrers(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,
    tmp_path: Path,
    backend: StartQLever | None,
) -> None:
    if backend is not None:
        curated.qlever = (await backend()).client()
    client = curated.qlever
    assert client is not None
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta Ada")
    alias = f"https://old.example.org/person/{a_id}"
    await add_alias(db_engine, alias, a_id)
    r2_id, r2_uri = await published_referrer(curated, editor, a_uri, title="Second engine")
    r1_uri = new_uri()
    r1_data = {
        "@context": CONTEXT,
        "id": r1_uri,
        "type": "HumanMadeObject",
        "_label": "Difference engine",
        "produced_by": {
            "type": "Production",
            "carried_out_by": [{"id": a_uri, "type": "Person", "_label": "Ada"}],
        },
        "shows": [
            {
                "id": "https://example.org/visual/1",
                "type": "VisualItem",
                "represents": [{"id": alias, "type": "Person", "_label": "Ada (old)"}],
            }
        ],
    }
    r1_data = assign_node_iris(r1_data, r1_uri)
    r1_id = await bulk_loaded(db_engine, r1_data)
    await index_record(client, r1_data)
    await sync(conn, client)
    four = {a_id: a_uri, b_id: b_uri, r1_id: r1_uri, r2_id: r2_uri}
    before = {rid: await data_of(db_engine, rid) for rid in four}

    result = await merged(curated, editor, a_id, b_id)

    assert sorted(result["referrers"]) == sorted(str(r) for r in (r1_id, r2_id))
    async with AsyncSession(db_engine) as session:
        from lae.db.models import MergeBatch

        batch = await session.get(MergeBatch, UUID(result["merge_batch_id"]))
        assert batch is not None
        manifest = batch.manifest
    paths = {UUID(item["record_id"]): item["json_paths"] for item in manifest["referrers"]}
    # Document order of the stored data (jsonb orders keys by length, then bytes).
    assert paths[r1_id] == ["/shows/0/represents/0", "/produced_by/carried_out_by/0"]
    assert paths[r2_id] == ["/produced_by/carried_out_by/0"]
    for rid in (r1_id, r2_id):
        data = (await data_of(db_engine, rid)).data
        for pointer in paths[rid]:
            assert pointer_get(data, pointer)["id"] == b_uri
        text = canonical_json(data).decode()
        assert a_uri not in text and alias not in text

    redirect = await curated.client.get(path_of(a_uri))
    assert redirect.status_code == 301
    assert redirect.headers["location"] == b_uri
    assert redirect.headers["cache-control"] == "no-cache"

    await sync(conn, client)
    if isinstance(client, IndexClient):
        assert subjects_of(client.store, a_uri) == set()
        for referrer in (r1_uri, r2_uri):
            assert any(
                quad.object.value == b_uri
                and (quad.subject.value == referrer or quad.subject.value.startswith(referrer))
                for quad in client.store
            )
        assert any(
            quad.subject.value == b_uri
            and quad.predicate.value == EQUIVALENT
            and quad.object.value == a_uri
            for quad in client.store
        )
    else:
        assert await record_triples(client, a_uri) == 0
        assert await links(client, r1_uri, b_uri) >= 2
        assert await links(client, r2_uri, b_uri) >= 1
        assert await links(client, b_uri, a_uri) == 1
    await agrees_with_export(client, db_url, tmp_path, "merged", list(four.values()))

    response = await unmerge(curated, editor, result["merge_batch_id"])
    assert response.status_code == 200, response.text
    assert sorted(response.json()["restored"]) == sorted(str(r) for r in (r1_id, r2_id))
    for rid in four:
        after = await data_of(db_engine, rid)
        assert canonical_json(after.data) == canonical_json(before[rid].data), four[rid]
        assert after.version == before[rid].version + 2
        assert after.status is RecordStatus.ACTIVE
        assert after.merged_into is None
    await sync(conn, client)
    await agrees_with_export(client, db_url, tmp_path, "unmerged", list(four.values()))
    assert (await curated.client.get(path_of(a_uri))).status_code == 200
