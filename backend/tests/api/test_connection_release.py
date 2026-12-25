"""Backlinks, term usage and selection by a search hold no connection while QLever answers.

Issues #306 and #351, contract 2.20d §3.5 (test 27); the searches are in
``tests/search/test_connection_pool.py``. QLever is simulated in the application's outgoing
transport: it notes how many pooled connections are in use at each query.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import QueuePool

from lae.rdf.search_form import SEARCH_VERSION
from lae.sync.search_graph import VERSION_QUERY
from tests.api.conftest import (
    BASE_URI,
    CRDT_WS_URL,
    INTERNAL_TOKEN,
    Network,
    auth_headers,
    network,  # noqa: F401  (fixture)
)
from tests.auth.conftest import Served, serve_app
from tests.publish.conftest import caller, new_draft, person, publish
from tests.vocab.conftest import QLEVER_URL, int_cell, iri_cell, registry  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

POOL_SIZE = 3
WAITING = 12
CARRIED_OUT_BY = "http://www.cidoc-crm.org/cidoc-crm/P14_carried_out_by"
USAGE = "/api/vocab/vocab:gender/usage"
SELECTION = "/api/batches/selection"
RECORD_LIMIT = 5
QUERIES = {"backlinks": 3, "usage": 1, "selection": 2}
"""Queries of one request; the selection's first asks for the version of the search triples."""


class HeldQLever(httpx.AsyncBaseTransport):
    """``network``, with a QLever that answers once ``go`` is set."""

    def __init__(self, others: Network) -> None:
        self.others = others
        self.go = asyncio.Event()
        self.arrived = asyncio.Event()
        """Set by every query."""
        self.crowded = asyncio.Event()
        """Set once ``WAITING`` queries wait at the same time."""
        self.waiting = 0
        self.pool: QueuePool | None = None
        self.in_use: list[int] = []
        self.timeouts: list[str | None] = []
        """The ``timeout`` parameter of each query."""
        self.referrer = ""
        self.found = 1
        """How many rows a selection has."""

    def _answer(self, query: str) -> tuple[list[str], list[list[str]]]:
        if query == VERSION_QUERY:
            return ["?v"], [[f'"{SEARCH_VERSION}"']]
        if query.endswith(f"ORDER BY ?s LIMIT {RECORD_LIMIT + 1}"):
            return ["?s"], [[iri_cell(self.referrer)]] * self.found
        if "GROUP BY ?p" in query:
            return ["?p", "?n"], [[iri_cell(CARRIED_OUT_BY), int_cell(1)]]
        if "SELECT DISTINCT ?r" in query:
            return ["?r"], [[f'"{self.referrer}"']]
        if "AS ?n) WHERE" in query and "?uri" not in query:
            return ["?n"], [[int_cell(1)]]
        return ["?uri", "?n"], []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if not str(request.url).startswith(QLEVER_URL):
            return await self.others.handle_async_request(request)
        form = parse_qs((await request.aread()).decode())
        query = form["query"][0]
        self.timeouts.append(form.get("timeout", [None])[0])
        assert self.pool is not None
        self.in_use.append(self.pool.checkedout())
        self.waiting += 1
        self.arrived.set()
        if self.waiting >= WAITING:
            self.crowded.set()
        try:
            await self.go.wait()
        finally:
            self.waiting -= 1
        selected, rows = self._answer(query)
        return httpx.Response(200, json={"status": "OK", "selected": selected, "res": rows})


@pytest.fixture
def held(network: Network) -> HeldQLever:  # noqa: F811
    return HeldQLever(network)


@pytest.fixture
async def small(db_url: str, held: HeldQLever) -> AsyncIterator[Served]:
    """The application with a pool of ``POOL_SIZE`` connections and the held QLever."""
    async with serve_app(
        db_url,
        http_transport=held,
        base_uri=BASE_URI,
        internal_token=INTERNAL_TOKEN,
        crdt_ws_url=CRDT_WS_URL,
        qlever_url=QLEVER_URL,
        db_pool_size=POOL_SIZE,
        db_max_overflow=0,
        db_pool_timeout=5,
        batch_record_limit=RECORD_LIMIT,
    ) as running:
        pool = running.app.state.engine.sync_engine.pool
        assert isinstance(pool, QueuePool)
        held.pool = pool
        yield running


@pytest.mark.parametrize("what", [*QUERIES])
@pytest.mark.usefixtures("registry")
async def test_no_connection_is_held_while_qlever_answers(
    small: Served, held: HeldQLever, db_engine: AsyncEngine, what: str
) -> None:
    editor = await caller(db_engine)
    record_id, uri = await new_draft(small, editor, "Person", person("Linked Linnell"))
    held.go.set()
    assert (await publish(small, editor, record_id)).status_code == 200
    held.referrer = uri
    if what == "backlinks":
        path, headers = f"/api/records/{record_id}/backlinks", editor.headers
    elif what == "selection":
        path, headers = SELECTION, editor.headers
    else:
        path = USAGE
        headers = await auth_headers(db_engine, "Vocabulary Admin", "manage_vocabularies")

    async def ask() -> httpx.Response:
        if what == "selection":
            body = {
                "selector": {
                    "search": {
                        "q": "linnell",
                        "facet.classified_as": ["http://vocab.getty.edu/aat/300033618"],
                    }
                }
            }
            return await small.client.post(path, json=body, headers=headers)
        return await small.client.get(path, headers=headers)

    # Alone: every query of the request finds the whole pool free.
    held.in_use.clear()
    held.timeouts.clear()
    alone = await ask()
    assert alone.status_code == 200, alone.text
    assert held.in_use == [0] * QUERIES[what]
    if what == "backlinks":  # it reads the items after QLever answered
        (predicate,) = alone.json()["predicates"]
        assert [item["id"] for item in predicate["items"]] == [str(record_id)]
    if what == "selection":  # it reads the ids after QLever answered
        assert alone.json() == {"record_ids": [str(record_id)]}
        assert held.timeouts == ["9500ms"] * 2  # ADR-0071

    # Four times as many as the pool has connections wait, and a publish still gets one.
    other, _ = await new_draft(small, editor, "Person", person("Pooled Palmer"))
    held.go.clear()
    waiting = [asyncio.create_task(ask()) for _ in range(WAITING)]
    await asyncio.wait_for(held.crowded.wait(), 20)
    published = await publish(small, editor, other)
    assert held.waiting == WAITING
    held.go.set()
    answers = await asyncio.gather(*waiting)
    assert published.status_code == 200, published.text
    assert [answer.json() for answer in answers] == [alone.json()] * WAITING


@pytest.mark.usefixtures("registry")
async def test_a_selection_answers_for_the_records_as_they_are_after_the_wait(
    small: Served, held: HeldQLever, db_engine: AsyncEngine
) -> None:
    """Nothing read before QLever answers is used after it: a record deleted meanwhile is not
    selected. Too many rows are refused as before."""
    editor = await caller(db_engine)
    record_id, held.referrer = await new_draft(small, editor, "Person", person("Gone Gower"))
    held.go.set()
    assert (await publish(small, editor, record_id)).status_code == 200
    body = {"selector": {"search": {"q": "gower"}}}

    async def select() -> httpx.Response:
        return await small.client.post(SELECTION, json=body, headers=editor.headers)

    assert (await select()).json() == {"record_ids": [str(record_id)]}
    held.go.clear()
    held.arrived.clear()
    selecting = asyncio.create_task(select())
    await asyncio.wait_for(held.arrived.wait(), 20)
    async with db_engine.begin() as conn:
        await conn.execute(
            text("UPDATE records SET status = 'deleted' WHERE id = :id"), {"id": record_id}
        )
    held.go.set()
    assert (await selecting).json() == {"record_ids": []}

    held.found = RECORD_LIMIT + 1
    refused = await select()
    assert refused.status_code == 409 and refused.json()["code"] == "LAE-BATCH-003"
