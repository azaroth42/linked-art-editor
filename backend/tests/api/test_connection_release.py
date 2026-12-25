"""No request that only reads holds a connection while QLever (or a remote server) answers.

Issues #306, #351 and #357, contract 2.20d §3.5 (test 27); the searches are in
``tests/search/test_connection_pool.py``. QLever is simulated in the application's outgoing
transport: it notes how many pooled connections are in use at each query.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, NoReturn
from urllib.parse import parse_qs
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import QueuePool

from lae.introspect.service import INTRO_CODES, IntrospectionError
from lae.rdf.search_form import SEARCH_VERSION
from lae.sync.search_graph import VERSION_QUERY
from tests.api.conftest import (
    BASE_URI,
    CRDT_WS_URL,
    INTERNAL_TOKEN,
    Network,
    auth_headers,
    id_of,
    network,  # noqa: F401  (fixture)
)
from tests.auth.conftest import Served, serve_app
from tests.publish.conftest import (
    NO_PRIMARY_NAME,
    Caller,
    caller,
    new_draft,
    painting,
    person,
    publish,
)
from tests.vocab.conftest import QLEVER_URL, int_cell, iri_cell, registry  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

POOL_SIZE = 3
WAITING = 12
CARRIED_OUT_BY = "http://www.cidoc-crm.org/cidoc-crm/P14_carried_out_by"
USAGE = "/api/vocab/vocab:gender/usage"
SELECTION = "/api/batches/selection"
RECORD_LIMIT = 5
REFRESH = "/api/vocab/vocab:gender/refresh"
QUERIES = {"backlinks": 3, "usage": 1, "search": 2, "set": 1, "uses": 1, "merge plan": 1}
"""Queries of one request; the search selector's first asks for the version of the search triples.
``search``, ``set`` and ``uses`` are the selectors of a batch."""
SELECTORS = ("search", "set", "uses")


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
        if request.url.path.endswith("/metrics"):
            return httpx.Response(404)
        form = parse_qs((await request.aread() or request.url.query).decode())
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


async def new_set(app: Served, who: Caller) -> dict[str, str]:
    """A published Set, as a reference to it."""
    set_id, uri = await new_draft(app, who, "Set", person("Held Set"))
    assert (await publish(app, who, set_id)).status_code == 200
    return {"id": uri, "type": "Set"}


async def published_painting(
    app: Served, who: Caller, title: str, member_of: dict[str, str]
) -> tuple[UUID, str]:
    """A published object that is a member of the Set ``member_of``; its id and URI."""
    template = painting(title) | {"member_of": [member_of]}
    record_id, uri = await new_draft(app, who, "HumanMadeObject", template)
    published = await publish(app, who, record_id, NO_PRIMARY_NAME)
    assert published.status_code == 200, published.text
    return record_id, uri


def selection_of(selector: str, member_of: str, word: str) -> dict[str, Any]:
    """The body of a selection by ``selector``; ``member_of`` is the URI of a Set."""
    if selector == "search":  # a facet: the concepts of its value are read before QLever is asked
        facet = {"facet.classified_as": ["http://vocab.getty.edu/aat/300033618"]}
        return {"selector": {"search": {"q": word} | facet}}
    if selector == "set":
        return {"selector": {"set": str(id_of(member_of))}}
    return {"selector": {"uses": True}, "old_uris": [member_of]}


@pytest.mark.parametrize("what", [*QUERIES])
@pytest.mark.usefixtures("registry")
async def test_no_connection_is_held_while_qlever_answers(
    small: Served, held: HeldQLever, db_engine: AsyncEngine, what: str
) -> None:
    editor = await caller(db_engine)
    held.go.set()
    belongs = await new_set(small, editor)
    record_id, uri = await published_painting(small, editor, "Linked Linnell", belongs)
    held.referrer = uri
    if what == "backlinks":
        path, headers = f"/api/records/{record_id}/backlinks", editor.headers
    elif what in SELECTORS:
        path, headers = SELECTION, editor.headers
        body = selection_of(what, belongs["id"], "linnell")
    elif what == "merge plan":
        target, _ = await published_painting(small, editor, "Merged Morland", belongs)
        path, headers = f"/api/records/{record_id}/merge-into/{target}?plan=1", editor.headers
        body = {}
    else:
        path = USAGE
        headers = await auth_headers(db_engine, "Vocabulary Admin", "manage_vocabularies")

    async def ask() -> httpx.Response:
        if what in SELECTORS or what == "merge plan":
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
    if what in SELECTORS:  # it reads the ids after QLever answered
        assert alone.json() == {"record_ids": [str(record_id)]}
    if what in SELECTORS or what == "merge plan":
        assert held.timeouts == ["9500ms"] * QUERIES[what]  # ADR-0071
    if what == "merge plan":  # it uses the rows it read before
        assert alone.json()["source_uri"] == uri
        assert alone.json()["blocking"] == []

    # Four times as many as the pool has connections wait, and a publish still gets one.
    other, _ = await new_draft(small, editor, "Person", person("Pooled Palmer"))
    held.go.clear()
    async with asyncio.TaskGroup() as group:  # ends the requests when an assertion fails
        waiting = [group.create_task(ask()) for _ in range(WAITING)]
        await asyncio.wait_for(held.crowded.wait(), 20)
        published = await publish(small, editor, other)
        assert held.waiting == WAITING
        held.go.set()
    answers = [task.result() for task in waiting]
    assert published.status_code == 200, published.text
    if what == "merge plan":  # the merged document has new node IRIs each time
        assert [answer.json()["referrers"] for answer in answers] == [0] * WAITING
    else:
        assert [answer.json() for answer in answers] == [alone.json()] * WAITING


@pytest.mark.parametrize("selector", SELECTORS)
@pytest.mark.usefixtures("registry")
async def test_a_selection_answers_for_the_records_as_they_are_after_the_wait(
    small: Served, held: HeldQLever, db_engine: AsyncEngine, selector: str
) -> None:
    """Nothing read before QLever answers is used after it: a record deleted meanwhile is not
    selected. Too many rows are refused as before."""
    editor = await caller(db_engine)
    held.go.set()
    belongs = await new_set(small, editor)
    record_id, held.referrer = await published_painting(small, editor, "Gone Gower", belongs)
    body = selection_of(selector, belongs["id"], "gower")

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
    if selector == "search":
        assert refused.status_code == 409 and refused.json()["code"] == "LAE-BATCH-003"


async def all_returned(pool: QueuePool | None) -> bool:
    """Whether every connection comes back to the pool within a second."""
    assert pool is not None
    for _ in range(100):
        if pool.checkedout() == 0:
            return True
        await asyncio.sleep(0.01)
    return False


@pytest.mark.usefixtures("registry")
async def test_refreshes_of_a_value_set_hold_no_connection(
    small: Served, held: HeldQLever, db_engine: AsyncEngine
) -> None:
    """One refresh waits for QLever and the others for their turn: none holds a connection."""
    editor = await caller(db_engine)
    admin = await auth_headers(db_engine, "Vocabulary Admin", "manage_vocabularies")
    other, _ = await new_draft(small, editor, "Person", person("Refreshed Rigaud"))
    async with asyncio.TaskGroup() as group:
        refreshes = [
            group.create_task(small.client.post(REFRESH, headers=admin)) for _ in range(WAITING)
        ]
        await asyncio.wait_for(held.arrived.wait(), 20)
        assert await all_returned(held.pool)
        published = await publish(small, editor, other)
        held.go.set()
    answers = [task.result() for task in refreshes]
    assert published.status_code == 200, published.text
    assert [answer.status_code for answer in answers] == [200] * WAITING
    assert {answer.json()["count"] for answer in answers} == {2}


async def test_the_health_page_holds_no_connection_while_qlever_answers(
    small: Served, held: HeldQLever, db_engine: AsyncEngine
) -> None:
    admin = await auth_headers(db_engine, "System Admin", "manage_system")
    async with asyncio.TaskGroup() as group:
        asking = group.create_task(small.client.get("/api/admin/health", headers=admin))
        await asyncio.wait_for(held.arrived.wait(), 20)
        assert await all_returned(held.pool)
        held.go.set()
    assert asking.result().status_code == 200


async def test_introspection_holds_no_connection_while_the_remote_answers(
    small: Served, held: HeldQLever, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    in_use: list[int] = []

    async def remote(*_: object) -> NoReturn:
        assert held.pool is not None
        in_use.append(held.pool.checkedout())
        raise IntrospectionError(INTRO_CODES[0], {})

    monkeypatch.setattr("lae.api.introspect.introspect", remote)
    editor = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await small.client.post(
        "/api/introspect", json={"url": "https://public.test/"}, headers=editor
    )
    assert response.status_code == 502, response.text
    assert in_use == [0]
