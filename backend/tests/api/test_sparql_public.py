"""``GET`` / ``POST /sparql``: the public read-only SPARQL proxy (Phase 2 Step 2.17).

QLever is an ``httpx.MockTransport`` that records what reaches it.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.api import sparql_public
from lae.db.models import SidecarDataset
from lae.rdf.search_form import SEARCH_GRAPH
from lae.sparql import DEFAULT_GRAPH, public
from tests.auth.conftest import Served, serve_app
from tests.ops.support import reset_settings, set_setting

QLEVER_URL = "http://qlever.test:7053"
UPDATE_URL = "http://qlever.test:7053/update"
ACCESS_TOKEN = "qlever-access-token-never-forwarded"
RESULT = {"head": {"vars": ["s"]}, "results": {"bindings": []}}

Handler = Callable[[httpx.Request], Awaitable[httpx.Response]]


class QLever:
    """A fake QLever: records every request, answers with ``handler``."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.handler: Handler = self.answer

    async def answer(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=RESULT, headers={"Content-Type": "application/sparql-results+json"}
        )

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        return await self.handler(request)

    def form(self, index: int = -1) -> dict[str, list[str]]:
        return parse_qs(self.seen[index].content.decode())


@asynccontextmanager
async def proxy(db_url: str, **overrides: Any) -> AsyncIterator[tuple[Served, QLever]]:
    qlever = QLever()
    values: dict[str, Any] = {
        "qlever_url": QLEVER_URL,
        "qlever_update_url": UPDATE_URL,
        "qlever_access_token": ACCESS_TOKEN,
    }
    values.update(overrides)
    async with serve_app(db_url, http_transport=httpx.MockTransport(qlever), **values) as served:
        yield served, qlever


@pytest.fixture
async def settings_reset(db_engine: AsyncEngine) -> AsyncIterator[None]:
    yield
    await reset_settings(db_engine)


SELECT = "SELECT ?s WHERE { ?s ?p ?o } LIMIT 1"
DATASETS = ("aat", "ulan", "tgn", "wikidata", "geonames")
KNOWN = [DEFAULT_GRAPH, *(f"urn:graph:sidecar:{dataset}" for dataset in DATASETS)]
"""The graphs the public may read when no sidecar dataset is loaded (contract 2.20d §2.11)."""
GRAPHS = {"default-graph-uri": KNOWN, "named-graph-uri": KNOWN}


async def test_get_and_post_forward_only_the_checked_query(db_url: str) -> None:
    async with proxy(db_url) as (served, qlever):
        got = await served.client.get(
            "/sparql",
            params={"query": SELECT, "cmd": "clear-cache", "access-token": "x", "timeout": "999s"},
            headers={"Cookie": "lae_session=abc", "Authorization": "Bearer user-token"},
        )
        posted = await served.client.post("/sparql", data={"query": SELECT, "cmd": "pin"})
        raw = await served.client.post(
            "/sparql", content=SELECT, headers={"Content-Type": "application/sparql-query"}
        )
    for response in (got, posted, raw):
        assert response.status_code == 200, response.text
        assert response.json() == RESULT
        assert response.headers["content-type"] == "application/sparql-results+json"
        assert response.headers["cache-control"] == "no-store"
    assert len(qlever.seen) == 3
    for index, request in enumerate(qlever.seen):
        assert request.method == "POST"
        assert str(request.url) == QLEVER_URL  # the query endpoint, never the update one
        assert qlever.form(index) == {"query": [SELECT], "timeout": ["30000ms"], **GRAPHS}
        assert ACCESS_TOKEN not in str(request.url) + request.content.decode()
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        assert request.headers["accept"] == "application/sparql-results+json"


@pytest.mark.parametrize(
    "send",
    [
        lambda c: c.get("/sparql", params={"query": "INSERT DATA { <a:a> <b:b> <c:c> }"}),
        lambda c: c.post("/sparql", data={"query": "insert data { <a:a> <b:b> <c:c> }"}),
        lambda c: c.post(
            "/sparql",
            content="INSERT DATA { <a:a> <b:b> <c:c> }",
            headers={"Content-Type": "application/sparql-query"},
        ),
        lambda c: c.post(
            "/sparql",
            content="INSERT DATA { <a:a> <b:b> <c:c> }",
            headers={"Content-Type": "application/sparql-update"},
        ),
        lambda c: c.post("/sparql", data={"update": "INSERT DATA { <a:a> <b:b> <c:c> }"}),
        lambda c: c.get("/sparql", params={"query": SELECT, "update": "CLEAR ALL"}),
    ],
)
async def test_updates_are_refused_with_403(db_url: str, send: Any) -> None:
    async with proxy(db_url) as (served, qlever):
        response = await send(served.client)
    assert response.status_code == 403
    assert response.json()["code"] == public.UPDATE_REFUSED
    assert qlever.seen == []


async def test_request_refusals(db_url: str) -> None:
    async with proxy(db_url) as (served, qlever):
        client = served.client
        missing = await client.get("/sparql")
        several = await client.get("/sparql?query=ASK%7B%7D&query=ASK%7B%7D")
        media = await client.post("/sparql", content="ASK {}", headers={"Content-Type": "text/x"})
        service = await client.get(
            "/sparql", params={"query": "SELECT * { SERVICE <http://e.test/> { ?s ?p ?o } }"}
        )
        malformed = await client.get("/sparql", params={"query": "SELECT nonsense"})
        too_large = await client.post(
            "/sparql",
            content="ASK {} #" + "x" * public.MAX_QUERY_BYTES,
            headers={"Content-Type": "application/sparql-query"},
        )
    assert (missing.status_code, missing.json()["code"]) == (400, public.QUERY_MISSING)
    assert (several.status_code, several.json()["code"]) == (400, public.QUERY_MISSING)
    assert (media.status_code, media.json()["code"]) == (415, public.UNSUPPORTED_MEDIA_TYPE)
    assert (service.status_code, service.json()["code"]) == (403, public.SERVICE_REFUSED)
    assert (malformed.status_code, malformed.json()["code"]) == (400, public.MALFORMED_QUERY)
    assert (too_large.status_code, too_large.json()["code"]) == (413, public.QUERY_TOO_LARGE)
    assert qlever.seen == []


async def test_construct_asks_for_a_graph_type(db_url: str) -> None:
    async with proxy(db_url) as (served, qlever):

        async def turtle(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="", headers={"Content-Type": "text/turtle"})

        qlever.handler = turtle
        response = await served.client.get(
            "/sparql",
            params={"query": "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o } LIMIT 1"},
            headers={"Accept": "application/n-triples, text/turtle;q=0.9"},
        )
    assert response.status_code == 200
    assert qlever.seen[0].headers["accept"] == "application/n-triples"


async def test_qlever_errors(db_url: str) -> None:
    async with proxy(db_url) as (served, qlever):

        async def refuses(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"exception": "Unknown prefix ex"})

        async def breaks(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="boom")

        async def unreachable(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        async def huge(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"x" * (16 * 1024 * 1024 + 1))

        answers = []
        for handler in (refuses, breaks, unreachable, huge):
            qlever.handler = handler
            answers.append(await served.client.get("/sparql", params={"query": SELECT}))
    assert answers[0].status_code == 400
    assert answers[0].json()["code"] == public.QLEVER_ERROR
    assert answers[0].json()["params"] == {"status": 400, "detail": "Unknown prefix ex"}
    assert (answers[1].status_code, answers[1].json()["code"]) == (502, public.QLEVER_ERROR)
    assert (answers[2].status_code, answers[2].json()["code"]) == (503, public.QLEVER_UNAVAILABLE)
    assert (answers[3].status_code, answers[3].json()["code"]) == (502, public.RESPONSE_TOO_LARGE)


async def test_not_configured_is_503(db_url: str) -> None:
    async with proxy(db_url, qlever_url=None) as (served, _):
        response = await served.client.get("/sparql", params={"query": SELECT})
    assert (response.status_code, response.json()["code"]) == (503, public.QLEVER_UNAVAILABLE)


@pytest.mark.usefixtures("settings_reset")
async def test_our_own_timeout(db_url: str, db_engine: AsyncEngine) -> None:
    await set_setting(db_engine, "sparql_public_timeout_s", 1)
    async with proxy(db_url) as (served, qlever):

        async def hangs(request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(30)
            return httpx.Response(200)

        qlever.handler = hangs
        response = await asyncio.wait_for(
            served.client.get("/sparql", params={"query": SELECT}), 10
        )
    assert response.status_code == 504
    assert response.json() == {
        "code": public.TIMED_OUT,
        "path": "/sparql",
        "params": {"seconds": 1},
    }
    assert qlever.form() == {"query": [SELECT], "timeout": ["1000ms"], **GRAPHS}


@pytest.mark.usefixtures("settings_reset")
async def test_sparql_time_left(
    db_url: str, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wait for a slot counts (contract 2.20d §2.11, test 29): QLever gets the time that is
    left, and a query with less than ``MIN_LEFT_S`` left is not sent."""
    monkeypatch.setattr(sparql_public, "MAX_CONCURRENT", 1)
    monkeypatch.setattr(sparql_public, "MIN_LEFT_S", 2.0)
    await set_setting(db_engine, "sparql_public_timeout_s", 4)
    async with proxy(db_url) as (served, qlever):
        asked = asyncio.Event()
        free = asyncio.Event()

        async def until_free(request: httpx.Request) -> httpx.Response:
            asked.set()
            await free.wait()
            return await qlever.answer(request)

        qlever.handler = until_free

        async def ask() -> httpx.Response:
            return await served.client.get("/sparql", params={"query": SELECT})

        async def with_one_waiting(seconds: float) -> tuple[httpx.Response, httpx.Response]:
            asked.clear()
            free.clear()
            first = asyncio.create_task(ask())
            await asyncio.wait_for(asked.wait(), 10)
            second = asyncio.create_task(ask())
            await asyncio.sleep(seconds)
            free.set()
            return await first, await second

        first, waited = await with_one_waiting(1.0)
        assert (first.status_code, waited.status_code) == (200, 200), waited.text
        times = [int(qlever.form(index)["timeout"][0].removesuffix("ms")) for index in (0, 1)]
        assert times[0] == 4000
        assert 2000 <= times[1] <= 3300
        assert qlever.seen[1].extensions["timeout"]["read"] == pytest.approx(
            times[1] / 1000, abs=0.01
        )

        first, late = await with_one_waiting(2.6)
        assert first.status_code == 200
        assert (late.status_code, late.json()["code"]) == (504, public.TIMED_OUT)
        assert late.json()["params"] == {"seconds": 4}
        assert len(qlever.seen) == 3  # not the late one
        # Its slot is free again, and a query that need not wait has the whole time.
        assert (await ask()).status_code == 200
        assert qlever.form()["timeout"] == ["4000ms"]


@pytest.mark.usefixtures("settings_reset")
async def test_rate_limit_per_address(db_url: str, db_engine: AsyncEngine) -> None:
    await set_setting(db_engine, "sparql_public_rate_limit", 2)
    async with proxy(db_url) as (served, qlever):
        statuses = [
            (await served.client.get("/sparql", params={"query": "ASK {}"})).status_code
            for _ in range(3)
        ]
        limited = await served.client.get("/sparql", params={"query": "ASK {}"})
        # Without trusted proxies a forged X-Forwarded-For does not buy a new bucket.
        forged = await served.client.get(
            "/sparql", params={"query": "ASK {}"}, headers={"X-Forwarded-For": "198.51.100.7"}
        )
    assert statuses == [200, 200, 429]
    assert limited.json()["code"] == public.RATE_LIMITED
    assert int(limited.headers["retry-after"]) >= 1
    assert forged.status_code == 429
    assert len(qlever.seen) == 2


@pytest.mark.usefixtures("settings_reset")
async def test_behind_a_trusted_proxy_each_client_has_its_bucket(
    db_url: str, db_engine: AsyncEngine
) -> None:
    await set_setting(db_engine, "sparql_public_rate_limit", 1)
    async with proxy(db_url, trusted_proxies=["127.0.0.1/32"]) as (served, _):

        async def ask(client_ip: str) -> int:
            response = await served.client.get(
                "/sparql", params={"query": "ASK {}"}, headers={"X-Forwarded-For": client_ip}
            )
            return response.status_code

        assert [await ask("198.51.100.1"), await ask("198.51.100.1")] == [200, 429]
        assert await ask("198.51.100.2") == 200
        # The client's own claim left of the real address does not help.
        assert await ask("6.6.6.6, 198.51.100.1") == 429


async def test_the_proxy_needs_no_authentication_and_survives_maintenance(
    db_url: str, db_engine: AsyncEngine
) -> None:
    await set_setting(db_engine, "maintenance_mode", True)
    try:
        async with proxy(db_url) as (served, _):
            response = await served.client.get("/sparql", params={"query": SELECT})
        assert response.status_code == 200
    finally:
        await reset_settings(db_engine)


# --- found in review ----------------------------------------------------------------------------


async def test_a_service_behind_a_carriage_return_never_reaches_qlever(db_url: str) -> None:
    # rdflib read "#c\r SERVICE ... \n" as one comment; QLever ends the comment at the CR.
    smuggled = "SELECT * WHERE { ?s ?p ?o #c\r SERVICE <http://10.0.0.1/> { ?a ?b ?c }\n }"
    async with proxy(db_url) as (served, qlever):
        got = await served.client.get("/sparql", params={"query": smuggled})
        raw = await served.client.post(
            "/sparql", content=smuggled, headers={"Content-Type": "application/sparql-query"}
        )
        harmless = await served.client.get(
            "/sparql", params={"query": "SELECT * WHERE { ?s ?p ?o #c\r }\n"}
        )
    for response in (got, raw):
        assert (response.status_code, response.json()["code"]) == (403, public.SERVICE_REFUSED)
    assert harmless.status_code == 200
    # What QLever gets is what was parsed: the lone CR as a line feed.
    assert len(qlever.seen) == 1
    assert qlever.form()["query"] == ["SELECT * WHERE { ?s ?p ?o #c\n }\n"]


async def test_bad_requests_are_400_not_500(db_url: str) -> None:
    fields = "&".join(f"f{number}=1" for number in range(60)) + "&query=ASK%7B%7D"
    async with proxy(db_url) as (served, qlever):
        many = await served.client.post(
            "/sparql", content=fields, headers={"Content-Type": "application/x-www-form-urlencoded"}
        )
        surrogate = await served.client.get(
            "/sparql", params={"query": "SELECT * WHERE { ?s ?p '\\uD800' }"}
        )
    assert (many.status_code, many.json()["code"]) == (400, public.QUERY_MISSING)
    assert (surrogate.status_code, surrogate.json()["code"]) == (400, public.MALFORMED_QUERY)
    assert qlever.seen == []


@pytest.mark.usefixtures("settings_reset")
async def test_a_timeout_qlever_refuses_is_sent_again_without_it(
    db_url: str, db_engine: AsyncEngine
) -> None:
    # QLever answers 403 to a timeout above its default-query-timeout from a caller without the
    # access token (seen against a real QLever: "User submitted timeout was higher than what is
    # currently allowed by this instance (30s)"): with sparql_public_timeout_s above it, every
    # public query failed.
    await set_setting(db_engine, "sparql_public_timeout_s", 120)
    async with proxy(db_url) as (served, qlever):

        async def default_is_30s(request: httpx.Request) -> httpx.Response:
            if "timeout" in parse_qs(request.content.decode()):
                return httpx.Response(403, json={"exception": "User submitted timeout was higher"})
            return await qlever.answer(request)

        qlever.handler = default_is_30s
        response = await served.client.get("/sparql", params={"query": SELECT})

        async def refuses_everything(request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, json={"exception": "no"})

        qlever.handler = refuses_everything
        refused = await served.client.get("/sparql", params={"query": SELECT})
    assert response.status_code == 200, response.text
    assert response.json() == RESULT
    assert [qlever.form(index) for index in range(2)] == [
        {"query": [SELECT], "timeout": ["120000ms"], **GRAPHS},
        {"query": [SELECT], **GRAPHS},  # hidden the second time too
    ]
    for request in qlever.seen:
        assert "authorization" not in request.headers
        assert ACCESS_TOKEN not in str(request.url) + request.content.decode()
    # Sent again once only; a second 403 is QLever's answer.
    assert len(qlever.seen) == 4
    assert (refused.status_code, refused.json()["code"]) == (400, public.QLEVER_ERROR)


@pytest.mark.usefixtures("settings_reset")
async def test_a_slow_parse_costs_the_callers_bucket(
    db_url: str, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One parser thread, and a 64 KiB "1+1+..." keeps it about 7 s: without the charge, one
    # address within its rate limit kept the parser busy and every other caller timed out.
    await set_setting(db_engine, "sparql_public_rate_limit", 5)
    real = public.classify_sync

    def slow(raw: str) -> public.CheckedQuery:
        if "slow" in raw:
            time.sleep(public.PARSE_FREE_SECONDS + 5 * public.PARSE_SECONDS_PER_TOKEN)
        return real(raw)

    monkeypatch.setattr(public, "classify_sync", slow)
    async with proxy(db_url, trusted_proxies=["127.0.0.1/32"]) as (served, _):

        async def ask(client_ip: str, query: str) -> int:
            response = await served.client.get(
                "/sparql", params={"query": query}, headers={"X-Forwarded-For": client_ip}
            )
            return response.status_code

        assert await ask("198.51.100.1", "ASK {} # slow") == 200
        await asyncio.sleep(0.05)  # the charge arrives on the event loop
        # 5 tokens: one for the request, five more for the parse; the next request waits.
        assert await ask("198.51.100.1", "ASK {}") == 429
        # Another address is not charged, and a fast parse costs its one token only.
        assert [await ask("198.51.100.2", "ASK {}") for _ in range(6)] == [200] * 5 + [429]


# -- the search graph is hidden (contract 2.20d §2.11, test 29) ----------------------------------


@pytest.fixture
async def sidecars(db_engine: AsyncEngine) -> AsyncIterator[Callable[..., Awaitable[None]]]:
    """``await sidecars(aat="v2", tgn=None)``: rows of datasets with the version loaded, if any."""

    async def clear() -> None:
        async with AsyncSession(db_engine) as session:
            await session.execute(delete(SidecarDataset))
            await session.commit()

    async def load(**versions: str | None) -> None:
        async with AsyncSession(db_engine) as session:
            for dataset, version in versions.items():
                iri = None if version is None else f"urn:graph:sidecar:{dataset}:{version}"
                session.add(SidecarDataset(id=dataset, version=version, graph_iri=iri))
            await session.commit()

    await clear()
    yield load
    await clear()


@pytest.mark.parametrize(
    ("loaded", "more"),
    [
        ({}, []),
        ({"aat": None}, []),
        ({"tgn": "2026-01"}, ["urn:graph:sidecar:tgn:2026-01"]),
        (
            {"ulan": "2026-02", "aat": "2026-01", "tgn": None},
            ["urn:graph:sidecar:aat:2026-01", "urn:graph:sidecar:ulan:2026-02"],
        ),
    ],
    ids=["no row", "not loaded", "one", "several"],
)
async def test_sparql_hides_the_search_graph(
    db_url: str,
    sidecars: Callable[..., Awaitable[None]],
    loaded: dict[str, str | None],
    more: list[str],
) -> None:
    await sidecars(**loaded)
    async with proxy(db_url) as (served, qlever):
        response = await served.client.get(
            "/sparql",
            params={"query": SELECT, "default-graph-uri": SEARCH_GRAPH, "named-graph-uri": "x:y"},
        )
    assert response.status_code == 200, response.text
    form = qlever.form()
    assert form["default-graph-uri"] == form["named-graph-uri"] == [*KNOWN, *more]
    assert SEARCH_GRAPH not in qlever.seen[0].content.decode().replace("%3A", ":")


@pytest.mark.parametrize(
    ("query", "own"),
    [
        (f"SELECT * FROM <{SEARCH_GRAPH}> WHERE {{ ?s ?p ?o }}", True),
        (f"SELECT * FROM NAMED <{SEARCH_GRAPH}> WHERE {{ GRAPH ?g {{ ?s ?p ?o }} }}", True),
        ("ask from <urn:g> { ?s ?p ?o }", True),
        ("CONSTRUCT { ?s ?p ?o } FROM <urn:g> WHERE { ?s ?p ?o }", True),
        ("DESCRIBE <urn:x> FROM <urn:g>", True),
        ('SELECT * WHERE { ?s ?p "FROM <urn:g> of old" }', False),
        ("SELECT * # FROM <urn:g>\nWHERE { ?s ?p ?o }", False),
        ("SELECT ?from { ?from <urn:FROM> ?named }", False),
        (f"SELECT * WHERE {{ GRAPH <{SEARCH_GRAPH}> {{ ?s ?p ?o }} }}", False),
    ],
)
async def test_a_query_with_its_own_dataset_keeps_it(
    db_url: str, sidecars: Callable[..., Awaitable[None]], query: str, own: bool
) -> None:
    """In QLever the parameters override the query's ``FROM``, so neither is sent beside one; the
    word in a string, a comment or a name is not one."""
    async with proxy(db_url) as (served, qlever):
        response = await served.client.post("/sparql", data={"query": query})
    assert response.status_code == 200, response.text
    assert qlever.form() == {
        "query": [query],
        "timeout": ["30000ms"],
        **({} if own else GRAPHS),
    }
