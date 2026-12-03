"""Fixtures and helpers for the batch find-and-replace tests (Step 2.8).

The stack is the merge tests' (``tests.merge.conftest``): the real ``api`` and an in-process real
``crdt-ws`` on the test database; the index is the store-backed ``IndexClient`` fed by the
worker's ``process_batch`` (``sync``), or a real QLever for the tests parametrized with
``backend`` when ``LAE_TEST_QLEVER_PORT`` is set (locally only, never in CI).
"""

from __future__ import annotations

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


__all__ = ["IndexClient", "StartQLever", "new_uri", "sync"]
