"""Fixtures and helpers for the batch find-and-replace tests (Step 2.8).

The stack is the merge tests' (``tests.merge.conftest``): the real ``api`` and an in-process real
``crdt-ws`` on the test database; the index is the store-backed ``IndexClient`` fed by the
worker's ``process_batch`` (``sync``), or a real QLever for the tests parametrized with
``backend`` when ``LAE_TEST_QLEVER_PORT`` is set (locally only, never in CI).
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.api.records import record_etag
from lae.db.models import Record
from lae.projection import assign_node_iris
from lae.rdf import expand_to_ntriples
from lae.sync.events import Mode, build_event_update
from lae.sync.qlever_client import QLeverClient
from tests.api.conftest import id_of, new_uri
from tests.merge.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    CONTEXT,
    Curated,
    IndexClient,
    StartQLever,
    backend_fixture,
    conn,
    curated_fixture,
    editor,
    fresh_index_fixture,
    index_fixture,
    network,
    qlever_server_fixture,
    served,
    sync,
)
from tests.publish.conftest import Caller

AAT = "http://vocab.getty.edu/aat/"
PAINTING = f"{AAT}300033618"
SCULPTURE = f"{AAT}300047090"
PRINT = f"{AAT}300041273"


def thing(uri: str, title: str, *, types: list[str], sets: tuple[str, ...] = ()) -> dict[str, Any]:
    """A bulk-loaded ``HumanMadeObject`` classified as ``types``, member of ``sets``."""
    data: dict[str, Any] = {
        "@context": CONTEXT,
        "id": uri,
        "type": "HumanMadeObject",
        "_label": title,
        "identified_by": [{"type": "Name", "content": title}],
        "classified_as": [{"id": t, "type": "Type", "_label": "a type"} for t in types],
    }
    if sets:
        data["member_of"] = [{"id": s, "type": "Set"} for s in sets]
    return assign_node_iris(data, uri)


def a_set(uri: str, title: str) -> dict[str, Any]:
    return assign_node_iris(
        {
            "@context": CONTEXT,
            "id": uri,
            "type": "Set",
            "_label": title,
            "identified_by": [{"type": "Name", "content": title}],
        },
        uri,
    )


async def bulk_load(engine: AsyncEngine, documents: list[dict[str, Any]]) -> list[UUID]:
    """Insert bulk-loaded records (version 1, no revision, no event) in one transaction."""
    async with AsyncSession(engine) as session:
        for data in documents:
            session.add(
                Record(
                    id=id_of(data["id"]),
                    uri=data["id"],
                    type=data["type"],
                    version=1,
                    etag=record_etag(data),
                    data=data,
                    context_version=1,
                )
            )
        await session.commit()
    return [id_of(data["id"]) for data in documents]


async def index_all(client: QLeverClient, documents: list[dict[str, Any]]) -> None:
    """Put the records' triples into the index, as ``build-index`` would have (one update)."""
    lines: set[str] = set()
    for data in documents:
        lines |= set(expand_to_ntriples(data, 1, record_uri=data["id"]))
    await client.update(
        build_event_update(
            Mode.INSERT, old_lines=frozenset(), new_lines=frozenset(lines), retract_subjects=()
        )
    )


async def stage(app: Curated, who: Caller, body: dict[str, Any]) -> httpx.Response:
    return await app.client.post("/api/batches/find-replace", json=body, headers=who.headers)


async def act(app: Curated, who: Caller, batch_id: str | UUID, action: str) -> httpx.Response:
    return await app.client.post(f"/api/batches/{batch_id}/{action}", headers=who.headers)


async def typed(client: QLeverClient, uri: str) -> int:
    """How many records of the index are classified as ``uri`` (``crm:P2_has_type``)."""
    rows = await client.query(
        "SELECT (COUNT(DISTINCT ?s) AS ?c) WHERE { "
        f"?s <http://www.cidoc-crm.org/cidoc-crm/P2_has_type> <{uri}> }}"
    )
    count: int = rows[0]["c"]
    return count


# -- batch import (Step 2.15) --------------------------------------------------------------------


def jsonl(*documents: dict[str, Any]) -> bytes:
    """JSON Lines of ``documents``."""
    return b"".join(json.dumps(document).encode() + b"\n" for document in documents)


def person_doc(name: str, uri: str | None = None, **more: Any) -> dict[str, Any]:
    """A JSON-LD ``Person`` item that validates without a diagnostic (``id`` only when given)."""
    document: dict[str, Any] = {
        "@context": CONTEXT,
        "type": "Person",
        "_label": name,
        "identified_by": [{"type": "Name", "content": name}],
        **more,
    }
    if uri is not None:
        document["id"] = uri
    return document


async def upload(
    app: Curated,
    who: Caller,
    content: bytes,
    *,
    fmt: str = "jsonld",
    name: str | None = None,
    mapping: str | None = None,
) -> httpx.Response:
    """``POST /api/batches/import`` (multipart)."""
    data: dict[str, str] = {"format": fmt}
    if mapping is not None:
        data["mapping"] = mapping
    filename = name or ("items.jsonl" if fmt == "jsonld" else "items.csv")
    return await app.client.post(
        "/api/batches/import",
        files={"file": (filename, content, "application/octet-stream")},
        data=data,
        headers=who.headers,
    )


async def staged_import(
    app: Curated, who: Caller, content: bytes, **options: Any
) -> dict[str, Any]:
    """Stage an import and return its ``BatchView`` (asserts 201)."""
    response = await upload(app, who, content, **options)
    assert response.status_code == 201, response.text
    view: dict[str, Any] = response.json()
    return view


async def batch_view(app: Curated, who: Caller, batch_id: str | UUID) -> dict[str, Any]:
    response = await app.client.get(f"/api/batches/{batch_id}", headers=who.headers)
    assert response.status_code == 200, response.text
    view: dict[str, Any] = response.json()
    return view


async def import_items(
    app: Curated, who: Caller, batch_id: str | UUID, **params: Any
) -> list[dict[str, Any]]:
    """Every item of the import (``GET …/items``, paged), in ``seq`` order."""
    found: list[dict[str, Any]] = []
    while True:
        response = await app.client.get(
            f"/api/batches/{batch_id}/items",
            params={**params, "offset": len(found), "limit": 500},
            headers=who.headers,
        )
        assert response.status_code == 200, response.text
        page = response.json()
        found.extend(page["items"])
        if len(found) >= page["total"] or not page["items"]:
            return found


async def decide(
    app: Curated, who: Caller, batch_id: str | UUID, *decisions: dict[str, Any]
) -> httpx.Response:
    return await app.client.put(
        f"/api/batches/{batch_id}/decisions",
        json={"decisions": list(decisions)},
        headers=who.headers,
    )


async def commit_with(
    app: Curated,
    who: Caller,
    batch_id: str | UUID,
    digest: str | None,
    *,
    accept_warnings: bool = False,
) -> httpx.Response:
    """``POST /api/batches/{id}/commit`` with ``{review_digest, accept_warnings}``."""
    return await app.client.post(
        f"/api/batches/{batch_id}/commit",
        json={"review_digest": digest, "accept_warnings": accept_warnings},
        headers=who.headers,
    )


async def commit_reviewed(
    app: Curated, who: Caller, batch_id: str | UUID, *, accept_warnings: bool = False
) -> dict[str, Any]:
    """Commit with the digest of the current view (asserts 200)."""
    digest = (await batch_view(app, who, batch_id))["review_digest"]
    response = await commit_with(app, who, batch_id, digest, accept_warnings=accept_warnings)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def codes(item: dict[str, Any]) -> list[str]:
    return [diagnostic["code"] for diagnostic in item["diagnostics"]]


__all__ = ["IndexClient", "StartQLever", "new_uri", "sync"]
