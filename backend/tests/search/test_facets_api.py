"""``GET /api/search`` and ``GET /api/search/facets`` over a store that stands in for QLever
(contract 2.20d §2.7 to §2.12, tests 21 to 26).

The records, labels, drafts and QA findings are real rows; the index holds the records' search
triples (``tests.search.support``). The answers of the queries themselves are compared with
Python in ``test_index_queries.py``, and on a real QLever in ``tests/sync/test_search_qlever.py``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pyoxigraph
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.db.models import QaFinding, QaFindingSeverity, QaFindingStatus, Record, RecordStatus
from lae.rdf.search_form import SEARCH_GRAPH, VERSION_LINE, in_search_graph
from lae.search import facets
from lae.search.facets import PAGE_SIZE
from lae.search.index import FACET_ORDER
from lae.sync import search_graph
from tests.api.conftest import auth_headers, insert_draft, insert_record, new_uri
from tests.search.conftest import put_label
from tests.search.support import (
    DUTCH,
    OBJECT,
    OIL,
    PAINTING,
    PERSON,
    PRINT,
    REMBRANDT,
    Sample,
    StoreQLever,
    sample_store,
    serve_search,
)

pytestmark = pytest.mark.integration

SEARCH = "/api/search"
FACETS = "/api/search/facets"
JSON_TOO_LONG = {"status": "ERROR", "exception": "Operation timed out."}


@dataclass
class World:
    """Three records and their index; ``gone`` is still in the index and no longer active."""

    painting: Sample
    sketch: Sample
    painter: Sample
    gone: Sample
    ids: dict[str, str]

    def qlever(self) -> StoreQLever:
        return StoreQLever(sample_store((self.painting, self.sketch, self.painter, self.gone)))


@pytest.fixture
async def world(db_engine: AsyncEngine) -> World:
    painting = Sample(
        0, OBJECT, "Night Watch", ("De Nachtwacht",), (PAINTING,), (OIL,), (REMBRANDT,), (),
        True, "1640", "1642", new_uri(),
    )  # fmt: skip
    sketch = Sample(
        0, OBJECT, "Night sketch", (), (PAINTING, PRINT), (), (), (DUTCH,), at=new_uri()
    )
    painter = Sample(0, PERSON, "A painter of the night", at=new_uri())
    gone = Sample(0, OBJECT, "Night", (), (PRINT,), at=new_uri())
    names = {OBJECT: "HumanMadeObject", PERSON: "Person"}
    ids = {}
    for sample in (painting, sketch, painter, gone):
        row = await insert_record(db_engine, {"id": sample.uri, "type": names[sample.klass]})
        ids[sample.uri] = str(row.id)
        if sample is painting:
            await insert_draft(db_engine, row.id)
        if sample is sketch:
            finding = row.id
    async with AsyncSession(db_engine) as session:
        await session.execute(
            update(Record).where(Record.uri == gone.uri).values(status=RecordStatus.DELETED)
        )
        session.add(
            QaFinding(
                code="LAE-QA-001",
                severity=QaFindingSeverity.WARNING,
                record_id=finding,
                sweep_run_id=uuid7(),
            )
        )
        session.add(
            QaFinding(
                code="LAE-QA-002",
                severity=QaFindingSeverity.WARNING,
                record_id=ids[painting.uri],
                sweep_run_id=uuid7(),
                status=QaFindingStatus.RESOLVED,
            )
        )
        await session.commit()
    for uri, type_name, label, labels, source in (
        (painting.uri, "HumanMadeObject", "Night Watch", {"en": "Night Watch", "fr": "Ronde"}, ""),
        (sketch.uri, "HumanMadeObject", "Night sketch", {"en": "Night sketch"}, ""),
        (PAINTING, "Type", "paintings", {"en": "paintings", "fr": "peintures"}, "aat"),
    ):
        await put_label(db_engine, uri, type_name, label, labels=labels, source=source or "local")
    return World(painting, sketch, painter, gone, ids)


def by_name(body: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    return {facet["name"]: facet["values"] for facet in body["facets"]}


def counts(body: dict[str, Any], name: str) -> dict[str, int]:
    return {value["value"]: value["count"] for value in by_name(body)[name]}


def failing(kinds: set[str], response: Callable[[], httpx.Response]) -> Any:
    """``StoreQLever.before``: ``response`` for queries of ``kinds``."""

    async def before(kind: str, _: str) -> httpx.Response | None:
        return response() if kind in kinds else None

    return before


def too_slow() -> httpx.Response:
    return httpx.Response(429, json=JSON_TOO_LONG)


def broken() -> httpx.Response:
    return httpx.Response(500, json={"status": "ERROR", "exception": "out of memory"})


def unreachable() -> httpx.Response:
    raise httpx.ConnectError("connection refused")


def no_answer() -> httpx.Response:
    raise httpx.ReadTimeout("too long")


# -- 21: the page ------------------------------------------------------------------------------


async def test_search_answers_without_counts(
    db_url: str, db_engine: AsyncEngine, world: World
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    qlever = world.qlever()
    async with serve_search(db_url, qlever) as app:
        response = await app.client.get(
            SEARCH, params={"q": " The  Night"}, headers={**headers, "Accept-Language": "fr"}
        )
        assert response.json()["total"] == 1
        response = await app.client.get(
            SEARCH, params={"q": "nig"}, headers={**headers, "Accept-Language": "fr"}
        )
    assert response.status_code == 200, response.text
    assert sorted(qlever.kinds()) == ["page", "page", "total", "total"]
    body = response.json()
    assert (body["q"], body["page"], body["page_size"]) == ("nig", 1, PAGE_SIZE)
    # The deleted record is left out of the page (it would be the first: the shortest label);
    # the total is QLever's.
    assert body["total"] == 4
    assert body["results"] == [
        {
            "uri": world.painting.uri,
            "id": world.ids[world.painting.uri],
            "type": "HumanMadeObject",
            "label": "Ronde",
            "has_draft": True,
            "has_qa_findings": False,
        },
        {
            "uri": world.sketch.uri,
            "id": world.ids[world.sketch.uri],
            "type": "HumanMadeObject",
            "label": "Night sketch",
            "has_draft": False,
            "has_qa_findings": True,
        },
        {
            "uri": world.painter.uri,
            "id": world.ids[world.painter.uri],
            "type": "Person",
            "label": world.painter.uri,  # no label row
            "has_draft": False,
            "has_qa_findings": False,
        },
    ]
    assert body["facets"] == [
        {
            "name": "status",
            "values": [
                {"value": "draft", "label": None, "count": 1, "selected": False},
                {"value": "qa", "label": None, "count": 1, "selected": False},
            ],
            "page_only": True,
        }
    ]


async def test_the_status_filter_applies_to_the_page(
    db_url: str, db_engine: AsyncEngine, world: World
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    async with serve_search(db_url, world.qlever()) as app:
        drafts = await app.client.get(SEARCH, params={"facet.status": "draft"}, headers=headers)
        both = await app.client.get(
            SEARCH, params={"facet.status": ["draft", "qa"]}, headers=headers
        )
    assert [hit["uri"] for hit in drafts.json()["results"]] == [world.painting.uri]
    assert drafts.json()["total"] == 4
    assert by_name(drafts.json())["status"][0]["selected"] is True
    assert [hit["uri"] for hit in both.json()["results"]] == [world.painting.uri, world.sketch.uri]


async def test_anonymous_callers_see_no_status(db_url: str, world: World) -> None:
    """The permission failure: draft status is not public (conventions §9)."""
    qlever = world.qlever()
    async with serve_search(db_url, qlever) as app:
        refused = await app.client.get(SEARCH, params={"facet.status": "draft"})
        assert refused.status_code == 401
        assert refused.json()["code"] == "LAE-AUTH-002"
        assert qlever.asked == []
        body = (await app.client.get(SEARCH, params={"q": "night"})).json()
    assert body["facets"] == []
    assert [(hit["has_draft"], hit["has_qa_findings"]) for hit in body["results"]] == [
        (None, None)
    ] * 3


async def test_every_filter_reaches_the_page_and_the_counts(
    db_url: str, db_engine: AsyncEngine, world: World
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    qlever = world.qlever()
    params: dict[str, Any] = {
        "q": "night",
        "class": "HumanMadeObject",
        "facet.classified_as": [PAINTING, PRINT, PAINTING],
        "facet.made_of": OIL,
        "facet.carried_out_by": REMBRANDT,
        "facet.has_iiif": "true",
        "facet.date_from": "-480",
        "facet.date_to": "1700",
    }
    async with serve_search(db_url, qlever) as app:
        page = await app.client.get(SEARCH, params=params, headers=headers)
        third = await app.client.get(SEARCH, params={**params, "page": "3"}, headers=headers)
        body = (await app.client.get(FACETS, params=params, headers=headers)).json()
        dutch = await app.client.get(SEARCH, params={"facet.language": DUTCH}, headers=headers)
    assert [hit["uri"] for hit in page.json()["results"]] == [world.painting.uri]
    assert third.json()["results"] == [] and third.json()["total"] == 1
    assert "OFFSET 40" in [text for kind, text in qlever.asked if kind == "page"][1]
    assert [hit["uri"] for hit in dutch.json()["results"]] == [world.sketch.uri]
    assert counts(body, "classified_as") == {PAINTING: 1}
    assert by_name(body)["has_iiif"][0]["selected"] is True


# -- 22: the counts ----------------------------------------------------------------------------


async def test_facets_endpoint(db_url: str, world: World) -> None:
    qlever = world.qlever()
    params = {"q": "night", "class": "HumanMadeObject", "facet.classified_as": PAINTING}
    async with serve_search(db_url, qlever) as app:
        response = await app.client.get(FACETS, params=params, headers={"Accept-Language": "fr"})
        assert response.status_code == 200, response.text
        body = response.json()
        english = await app.client.get(
            FACETS, params={**params, "locale": "en"}, headers={"Accept-Language": "fr"}
        )
    assert body["missing"] == []
    assert [facet["name"] for facet in body["facets"]] == list(FACET_ORDER)
    assert not any(facet["page_only"] for facet in body["facets"])
    found = by_name(body)
    # Each facet without its own filter: people are still offered, and prints.
    assert found["class"] == [
        {"value": "HumanMadeObject", "label": None, "count": 2, "selected": True}
    ]
    assert found["classified_as"] == [
        {"value": PAINTING, "label": "peintures", "count": 2, "selected": True},
        {"value": PRINT, "label": None, "count": 2, "selected": False},
    ]
    assert found["made_of"] == [{"value": OIL, "label": None, "count": 1, "selected": False}]
    assert found["language"] == [{"value": DUTCH, "label": None, "count": 1, "selected": False}]
    assert found["has_iiif"] == [{"value": "true", "label": None, "count": 1, "selected": False}]
    assert by_name(english.json())["classified_as"][0]["label"] == "paintings"
    assert sorted(qlever.kinds()) == sorted(FACET_ORDER)


async def test_a_text_without_words_finds_nothing_and_asks_nothing(
    db_url: str, world: World
) -> None:
    qlever = world.qlever()
    async with serve_search(db_url, qlever) as app:
        page = await app.client.get(SEARCH, params={"q": "?!"})
        body = (await app.client.get(FACETS, params={"q": "?!"})).json()
    assert page.status_code == 200
    assert page.json()["total"] == 0 and page.json()["results"] == []
    assert body == {
        "facets": [{"name": name, "values": [], "page_only": False} for name in FACET_ORDER],
        "missing": [],
    }
    assert qlever.asked == []


@pytest.mark.parametrize("path", [SEARCH, FACETS])
@pytest.mark.parametrize(
    ("params", "code", "expected"),
    [
        ({"class": "Unicorn"}, "LAE-SEARCH-002", {"type": "Unicorn"}),
        (
            {"facet.classified_as": "http://x.test/a b"},
            "LAE-SEARCH-004",
            {"facet": "classified_as", "value": "http://x.test/a b"},
        ),
        (
            {"facet.carried_out_by": 'http://x.test/"> } DROP ALL'},
            "LAE-SEARCH-004",
            {"facet": "carried_out_by"},
        ),
        ({"facet.date_to": "12000"}, "LAE-SEARCH-004", {"facet": "date_to", "value": "12000"}),
        ({"q": "x" * 201}, "LAE-SEARCH-001", {"min_length": 0, "max_length": 200}),
    ],
)
async def test_unusable_values_are_refused(
    db_url: str, path: str, params: dict[str, str], code: str, expected: dict[str, Any]
) -> None:
    qlever = StoreQLever()
    async with serve_search(db_url, qlever) as app:
        response = await app.client.get(path, params=params)
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == code
    assert expected.items() <= body["params"].items()
    assert qlever.asked == []


async def test_an_unknown_status_and_page_501_are_refused(
    db_url: str, db_engine: AsyncEngine
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    async with serve_search(db_url, StoreQLever()) as app:
        lost = await app.client.get(SEARCH, params={"facet.status": "lost"}, headers=headers)
        page = await app.client.get(SEARCH, params={"page": "501"}, headers=headers)
    assert (lost.status_code, lost.json()["code"]) == (422, "LAE-SEARCH-004")
    assert page.status_code == 422


# -- 23: late and failed counts ----------------------------------------------------------------


@pytest.mark.parametrize("answer", [too_slow, broken, unreachable, no_answer])
async def test_late_and_failed_facets_are_missing(
    db_url: str, world: World, answer: Callable[[], httpx.Response]
) -> None:
    qlever = world.qlever()
    qlever.before = failing({"made_of", "language"}, answer)
    async with serve_search(db_url, qlever) as app:
        response = await app.client.get(FACETS, params={"q": "night"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["missing"] == ["made_of", "language"]
        assert [facet["name"] for facet in body["facets"]] == [
            name for name in FACET_ORDER if name not in ("made_of", "language")
        ]
        # Not remembered: asked again, and only they.
        qlever.before = None
        qlever.asked.clear()
        again = (await app.client.get(FACETS, params={"q": "night"})).json()
    assert again["missing"] == [] and len(again["facets"]) == len(FACET_ORDER)
    assert sorted(qlever.kinds()) == ["language", "made_of"]
    # QLever is told to stop a count after 2 s.
    assert {form["timeout"][0] for form in qlever.forms} <= {"2000ms"}


async def test_all_counts_missing_is_an_answer(db_url: str, world: World) -> None:
    qlever = world.qlever()
    qlever.before = failing(set(FACET_ORDER), too_slow)
    async with serve_search(db_url, qlever) as app:
        response = await app.client.get(FACETS)
    assert response.status_code == 200
    assert response.json() == {"facets": [], "missing": list(FACET_ORDER)}


@pytest.mark.parametrize("kinds", [set(FACET_ORDER), {"version"}], ids=["counts", "version"])
async def test_counts_without_qlever_are_unavailable(
    db_url: str, world: World, kinds: set[str]
) -> None:
    qlever = world.qlever()
    qlever.before = failing(kinds, unreachable)
    async with serve_search(db_url, qlever) as app:
        response = await app.client.get(FACETS)
        page = await app.client.get(SEARCH)
    assert response.status_code == 503
    assert response.json()["code"] == "LAE-SEARCH-003"
    assert page.status_code == (503 if kinds == {"version"} else 200)


@pytest.mark.parametrize("late", ["made_of", "version"])
async def test_the_counts_end_at_the_deadline(
    db_url: str, world: World, monkeypatch: pytest.MonkeyPatch, late: str
) -> None:
    monkeypatch.setattr(facets, "FACETS_DEADLINE_S", 0.4)
    released = asyncio.Event()

    async def before(kind: str, _: str) -> None:
        if kind == late:
            await released.wait()

    qlever = world.qlever()
    qlever.before = before
    async with serve_search(db_url, qlever) as app:
        async with asyncio.timeout(3):
            response = await app.client.get(FACETS)
        released.set()
    assert response.status_code == 200
    expected = ["made_of"] if late == "made_of" else list(FACET_ORDER)
    assert response.json()["missing"] == expected


async def test_without_qlever_search_is_unavailable(db_url: str) -> None:
    async with serve_search(db_url, None) as app:
        for path in (SEARCH, FACETS):
            response = await app.client.get(path, params={"q": "night"})
            assert response.status_code == 503
            assert response.json()["code"] == "LAE-SEARCH-003"
            bad = await app.client.get(path, params={"class": "Unicorn"})
            assert bad.status_code == 422  # values are checked first


# -- 24: the gate ------------------------------------------------------------------------------


async def test_gate(db_url: str, db_engine: AsyncEngine, world: World) -> None:
    """Never more counts at once than slots; the page and the total do not wait for one."""
    headers = await auth_headers(db_engine, "Viewer")
    released, full = asyncio.Event(), asyncio.Event()
    running = most = 0

    async def before(kind: str, _: str) -> None:
        nonlocal running, most
        if kind in FACET_ORDER:
            running += 1
            most = max(most, running)
            if running == 2:
                full.set()
            await released.wait()
            running -= 1

    qlever = world.qlever()
    qlever.before = before
    async with serve_search(db_url, qlever, search_facet_slots=2) as app:
        waiting = [
            asyncio.ensure_future(app.client.get(FACETS, params={"q": q}))
            for q in ("night", "watch")
        ]
        await asyncio.wait_for(full.wait(), 3)
        async with asyncio.timeout(3):
            page = await app.client.get(SEARCH, params={"q": "night"}, headers=headers)
        assert page.status_code == 200 and page.json()["total"] == 4
        assert not any(task.done() for task in waiting)
        released.set()
        answers = await asyncio.gather(*waiting)
    assert most == 2
    assert [answer.json()["missing"] for answer in answers] == [[], []]


async def test_a_caller_that_has_gone_frees_its_place(
    db_url: str, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The endpoint asks Starlette whether its caller is still there."""

    async def disconnected(_: Any) -> bool:
        return True

    monkeypatch.setattr("starlette.requests.Request.is_disconnected", disconnected)
    qlever = world.qlever()
    async with serve_search(db_url, qlever) as app:
        body = (await app.client.get(FACETS)).json()
        page = await app.client.get(SEARCH)
    assert body["missing"] == list(FACET_ORDER)
    assert page.json()["total"] == 4
    assert sorted(qlever.kinds()) == ["page", "total"]


# -- 25: what is kept --------------------------------------------------------------------------


async def test_count_cache(db_url: str, db_engine: AsyncEngine, world: World) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    qlever = world.qlever()
    async with serve_search(db_url, qlever) as app:

        async def asked(path: str, params: dict[str, Any], who: dict[str, str]) -> list[str]:
            qlever.asked.clear()
            response = await app.client.get(path, params=params, headers=who)
            assert response.status_code == 200, response.text
            return sorted(qlever.kinds())

        night = {"q": "night"}
        # Counts are shared by everyone.
        assert await asked(FACETS, night, headers) == sorted(FACET_ORDER)
        assert await asked(FACETS, night, headers) == []
        assert await asked(FACETS, night, {}) == []
        # Ticking a value counts the others again, not its own facet.
        ticked = {**night, "facet.made_of": OIL}
        assert await asked(FACETS, ticked, {}) == sorted(set(FACET_ORDER) - {"made_of"})
        # The page and the total are kept for anonymous callers only.
        assert await asked(SEARCH, night, {}) == ["page", "total"]
        assert await asked(SEARCH, night, {}) == []
        for _ in range(2):
            assert await asked(SEARCH, night, headers) == ["page", "total"]
        assert await asked(SEARCH, {**night, "page": 2}, {}) == ["page"]


async def test_a_signed_in_caller_sees_the_index_as_it_is(
    db_url: str, db_engine: AsyncEngine, world: World
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    qlever = world.qlever()
    async with serve_search(db_url, qlever) as app:

        async def total(who: dict[str, str]) -> int:
            answer: int = (await app.client.get(SEARCH, headers=who)).json()["total"]
            return answer

        assert (await total({}), await total(headers)) == (4, 4)
        graph = pyoxigraph.NamedNode(SEARCH_GRAPH)
        subject = pyoxigraph.NamedNode(world.sketch.uri)
        for quad in list(qlever.store.quads_for_pattern(subject, None, None, graph)):
            qlever.store.remove(quad)
        assert (await total({}), await total(headers)) == (4, 3)


async def test_failures_are_not_kept(db_url: str, world: World) -> None:
    qlever = world.qlever()
    qlever.before = failing({"total"}, broken)
    async with serve_search(db_url, qlever) as app:
        failed = await app.client.get(SEARCH)
        assert failed.status_code == 503
        assert failed.json()["code"] == "LAE-SEARCH-003"
        qlever.before = None
        answered = await app.client.get(SEARCH)
    assert answered.status_code == 200 and answered.json()["total"] == 4


# -- 26: the index's version, and time ----------------------------------------------------------


@pytest.mark.parametrize("version", [None, "0.9"])
async def test_outdated_index_is_503(
    db_url: str, world: World, monkeypatch: pytest.MonkeyPatch, version: str | None
) -> None:
    """Both endpoints; asked again after 5 s, and after a minute once it is current."""
    now = 1000.0
    clock = lambda: now  # noqa: E731
    monkeypatch.setattr(facets, "SearchVersions", lambda: search_graph.SearchVersions(clock))
    qlever = world.qlever()
    current = in_search_graph(VERSION_LINE)
    [quad] = pyoxigraph.parse(current.encode(), format=pyoxigraph.RdfFormat.N_QUADS)
    qlever.store.remove(quad)  # type: ignore[arg-type]
    if version is not None:
        old = pyoxigraph.Quad(
            quad.subject,  # type: ignore[union-attr]
            quad.predicate,  # type: ignore[union-attr]
            pyoxigraph.Literal(version),
            pyoxigraph.NamedNode(SEARCH_GRAPH),
        )
        qlever.store.add(old)
    async with serve_search(db_url, qlever) as app:

        async def status(path: str) -> int:
            response = await app.client.get(path, params={"q": "night"})
            if response.status_code == 503:
                assert response.json()["code"] == "LAE-SEARCH-007"
                assert response.headers["retry-after"] == "60"
            return response.status_code

        assert [await status(SEARCH), await status(FACETS)] == [503, 503]
        assert [kind for kind, _ in qlever.asked] == ["version"]
        if version is not None:
            qlever.store.remove(old)
        qlever.store.add(quad)  # type: ignore[arg-type]
        now += 4.9
        assert await status(SEARCH) == 503
        now += 0.2
        assert [await status(SEARCH), await status(FACETS)] == [200, 200]
        qlever.store.remove(quad)  # type: ignore[arg-type]
        now += 59
        assert await status(SEARCH) == 200
        now += 2
        assert await status(SEARCH) == 503


@pytest.mark.parametrize("answer", [too_slow, no_answer])
@pytest.mark.parametrize("kind", ["page", "total", "version"])
async def test_search_timeouts_are_008(
    db_url: str,
    db_engine: AsyncEngine,
    world: World,
    kind: str,
    answer: Callable[[], httpx.Response],
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    qlever = world.qlever()
    qlever.before = failing({kind}, answer)
    async with serve_search(db_url, qlever) as app:
        for who in ({}, headers):
            response = await app.client.get(SEARCH, headers=who)
            assert response.status_code == 503
            assert response.json()["code"] == "LAE-SEARCH-008"
            assert response.headers["retry-after"] == "2"
