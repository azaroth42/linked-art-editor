"""Searches do not hold a database connection while they wait for QLever (issue #303, ADR-0071).

The application has a pool much smaller than the number of slow searches in flight. QLever is
simulated in the application's outgoing transport with a fixed delay; ``crdt-ws`` is a real
application in this process.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.db.session import create_engine
from lae.ops.errors import DATABASE_BUSY
from tests.api.conftest import (
    BASE_URI,
    CRDT_WS_URL,
    INTERNAL_TOKEN,
    Network,
    network,  # noqa: F401  (fixture)
)
from tests.auth.conftest import Served, make_settings, serve_app
from tests.publish.conftest import caller, new_draft, person, publish
from tests.search.conftest import QLEVER_URL
from tests.search.support import StoreQLever

pytestmark = pytest.mark.integration

POOL_SIZE = 3
POOL_TIMEOUT_S = 1.5
QLEVER_DELAY_S = 1.0
SEARCHES = 24
"""With a connection held during the wait, they would need 8 rounds of the pool (8 s)."""


class SlowQLever(StoreQLever):
    """An empty index that answers searches and counts ``QLEVER_DELAY_S`` late."""

    def __init__(self, others: Network) -> None:
        super().__init__(others=others, before=self.wait)
        self.waiting = 0
        self.most_waiting = 0
        self.crowded = asyncio.Event()
        """Set once more requests than the pool has connections wait at the same time."""

    async def wait(self, kind: str, _: str) -> None:
        if kind == "version":
            return
        self.waiting += 1
        self.most_waiting = max(self.most_waiting, self.waiting)
        if self.waiting > POOL_SIZE:
            self.crowded.set()
        try:
            await asyncio.sleep(QLEVER_DELAY_S)
        finally:
            self.waiting -= 1


@pytest.fixture
def slow(network: Network) -> SlowQLever:  # noqa: F811
    return SlowQLever(network)


@pytest.fixture
async def small(db_url: str, slow: SlowQLever) -> AsyncIterator[Served]:
    """The application with a pool of ``POOL_SIZE`` connections and the slow QLever."""
    async with serve_app(
        db_url,
        http_transport=slow,
        base_uri=BASE_URI,
        internal_token=INTERNAL_TOKEN,
        crdt_ws_url=CRDT_WS_URL,
        qlever_url=QLEVER_URL,
        db_pool_size=POOL_SIZE,
        db_max_overflow=0,
        db_pool_timeout=POOL_TIMEOUT_S,
    ) as running:
        yield running


CONCEPT = "facet.classified_as=http://vocab.getty.edu/aat/300033618"
"""A filter whose other addresses are asked of PostgreSQL first (contract 1.19c §3.1)."""


@pytest.mark.parametrize(
    "path",
    [
        "/api/search?q=night",
        "/api/search/facets?q=night",
        f"/api/search?q=night&{CONCEPT}",
        f"/api/search/facets?q=night&{CONCEPT}",
    ],
)
async def test_slow_searches_leave_connections_for_a_publish(
    small: Served, slow: SlowQLever, db_engine: AsyncEngine, path: str
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await new_draft(small, editor, "Person", person("Pool Poole"))

    async def get(path: str) -> httpx.Response:
        return await small.client.get(path, headers=editor.headers)

    searches = [asyncio.create_task(get(path)) for _ in range(SEARCHES)]
    # Not reached when every waiting search holds a connection: the statuses below then say so.
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(slow.crowded.wait(), QLEVER_DELAY_S * 3)
    published = await publish(small, editor, record_id)
    answers = await asyncio.gather(*searches)

    assert published.status_code == 200, published.text
    assert [answer.status_code for answer in answers] == [200] * SEARCHES
    assert slow.most_waiting > POOL_SIZE  # they really waited at the same time
    # Every query tells QLever when to stop (issue #306): a page just before the API's own 10 s.
    limits = {"9500ms", "2000ms"} if path.startswith("/api/search/facets") else {"9500ms"}
    assert {form["timeout"][0] for form in slow.forms} <= limits


async def test_an_exhausted_pool_is_a_structured_503(small: Served, db_engine: AsyncEngine) -> None:
    editor = await caller(db_engine)
    engine: AsyncEngine = small.app.state.engine
    held = [await engine.connect() for _ in range(POOL_SIZE)]
    try:
        response = await small.client.get("/api/search?q=night", headers=editor.headers)
    finally:
        for connection in held:
            await connection.close()
    assert response.status_code == 503
    assert response.json() == {"code": DATABASE_BUSY, "path": "/api/search", "params": {}}
    assert response.headers["retry-after"] == "5"
    after = await small.client.get("/api/search?q=night", headers=editor.headers)
    assert after.status_code == 200


def test_crdt_ws_answers_an_exhausted_pool_the_same_way(network: Network) -> None:  # noqa: F811
    assert PoolTimeoutError in network.crdt_app.exception_handlers


async def test_the_pool_has_the_size_of_the_settings(db_url: str) -> None:
    engine = create_engine(make_settings(db_url, db_pool_size=2, db_max_overflow=1))
    try:
        assert engine.pool.size() == 2  # type: ignore[attr-defined]
        assert engine.pool._max_overflow == 1  # type: ignore[attr-defined]
    finally:
        await engine.dispose()
