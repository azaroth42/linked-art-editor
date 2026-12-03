"""``GET /api/search`` with a scripted QLever (Phase 2 Step 2.7).

``FakeSearchQLever`` answers the page, total and facet queries of ``lae.search.facets`` over
``httpx.MockTransport`` (no network) and records them. Records, labels, drafts and QA findings are
real rows in the test database. The counts themselves are checked against a real index in
``test_facets_qlever.py``.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.app import create_app
from lae.db.models import QaFinding, QaFindingSeverity, QaFindingStatus
from lae.search.facets import CACHE_SIZE, PAGE_SIZE
from tests.api.conftest import (
    auth_headers,
    insert_draft,
    insert_record,
    new_uri,
    titled_record,
)
from tests.auth.conftest import API_BASE_URL, make_settings
from tests.search.conftest import QLEVER_URL, iri_cell, put_label

pytestmark = pytest.mark.integration

PATH = "/api/search"
CRM = "http://www.cidoc-crm.org/cidoc-crm/"
XSD = "http://www.w3.org/2001/XMLSchema#"
AAT = "http://vocab.getty.edu/aat/"
PAINTINGS = f"{AAT}300033618"
OIL = f"{AAT}300015050"
HMO = f"{CRM}E22_Human-Made_Object"
PERSON = f"{CRM}E21_Person"


def int_cell(value: int) -> str:
    return f'"{value}"^^<{XSD}int>'


def facet_of(query: str) -> str | None:
    """Which facet a facet query counts (``None`` for the page and total queries)."""
    if "AS ?count)" not in query:
        return None
    if "?representation" in query and "?facet" not in query:
        return "has_iiif"
    for name, marker in (
        ("class", "rdf:type ?facet"),
        ("classified_as", "crm:P2_has_type ?facet"),
        ("made_of", "crm:P45_consists_of ?facet"),
        ("carried_out_by", "crm:P14_carried_out_by ?facet"),
        ("language", "crm:P72_has_language ?facet"),
    ):
        if marker in query:
            return name
    raise AssertionError(f"unrecognised facet query:\n{query}")


@dataclass
class FakeSearchQLever:
    """A scripted QLever that answers ``lae.search.facets``'s queries and records them."""

    page: list[tuple[str, str, str]] = field(default_factory=list)
    """``(uri, class IRI, rdfs:label)`` rows of the page query."""
    total: int = 0
    facets: dict[str, list[tuple[str | None, int]]] = field(default_factory=dict)
    """Facet name → ``(value, count)`` rows; ``has_iiif`` has one row with value ``None``."""
    fail: bool = False
    queries: list[str] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if not str(request.url).startswith(QLEVER_URL):
            return httpx.Response(404)
        query = parse_qs(request.content.decode())["query"][0]
        self.queries.append(query)
        if self.fail:
            return httpx.Response(500, json={"status": "ERROR", "exception": "out of memory"})
        facet = facet_of(query)
        if facet == "has_iiif":
            selected = ["?count"]
            rows: list[list[str | None]] = [
                [int_cell(count)] for _, count in self.facets.get(facet, [])
            ]
        elif facet is not None:
            selected = ["?facet", "?count"]
            rows = [
                [iri_cell(value) if value else None, int_cell(count)]
                for value, count in self.facets.get(facet, [])
            ]
        elif "AS ?total)" in query:
            selected, rows = ["?total"], [[int_cell(self.total)]]
        else:
            selected = ["?s", "?type", "?lbl"]
            rows = [[iri_cell(s), iri_cell(t), f'"{label}"'] for s, t, label in self.page]
        return httpx.Response(200, json={"status": "OK", "selected": selected, "res": rows})

    def facet_query(self, name: str) -> str:
        return next(query for query in self.queries if facet_of(query) == name)

    @property
    def page_queries(self) -> list[str]:
        return [q for q in self.queries if facet_of(q) is None and "AS ?total)" not in q]


@asynccontextmanager
async def serve(
    db_url: str, qlever: FakeSearchQLever | None = None
) -> AsyncIterator[httpx.AsyncClient]:
    """The application with ``qlever`` as its QLever (none configured if ``None``)."""
    fake = qlever or FakeSearchQLever()
    settings = make_settings(db_url, qlever_url=QLEVER_URL if qlever is not None else None)
    app = create_app(settings, http_transport=httpx.MockTransport(fake.handle))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=API_BASE_URL) as client:
            yield client


@dataclass
class Seeded:
    painting: str
    sketch: str
    painting_id: str
    sketch_id: str
    gone: str


@pytest.fixture
async def seeded(db_engine: AsyncEngine) -> Seeded:
    """Two records (the painting has a draft, the sketch an open QA finding), and labels."""
    painting, sketch = new_uri(), new_uri()
    painting_row = await insert_record(
        db_engine, titled_record(painting, "Night Watch", "La Ronde de nuit", PAINTINGS)
    )
    sketch_row = await insert_record(
        db_engine, titled_record(sketch, "Night sketch", "Esquisse", PAINTINGS)
    )
    await insert_draft(db_engine, painting_row.id)
    await put_label(
        db_engine,
        painting,
        "HumanMadeObject",
        "Night Watch",
        labels={"en": "Night Watch", "fr": "La Ronde de nuit"},
    )
    await put_label(
        db_engine,
        PAINTINGS,
        "Type",
        "paintings",
        labels={"en": "paintings", "fr": "peintures"},
        source="aat",
    )
    async with AsyncSession(db_engine) as session:
        session.add_all(
            [
                QaFinding(
                    code="LAE-QA-001",
                    severity=QaFindingSeverity.WARNING,
                    record_id=sketch_row.id,
                    sweep_run_id=uuid7(),
                ),
                QaFinding(
                    code="LAE-QA-002",
                    severity=QaFindingSeverity.WARNING,
                    record_id=painting_row.id,
                    sweep_run_id=uuid7(),
                    status=QaFindingStatus.RESOLVED,
                ),
            ]
        )
        await session.commit()
    return Seeded(painting, sketch, str(painting_row.id), str(sketch_row.id), new_uri())


def scripted(seeded: Seeded) -> FakeSearchQLever:
    return FakeSearchQLever(
        page=[
            (seeded.painting, HMO, "Night Watch"),
            (seeded.sketch, HMO, "Night sketch (index)"),
            (seeded.gone, PERSON, "Gone"),
        ],
        total=3,
        facets={
            "class": [(HMO, 2), (PERSON, 1), ("https://example.org/NotAClass", 4)],
            "classified_as": [(PAINTINGS, 2), (OIL, 1)],
            "made_of": [],
            "carried_out_by": [],
            "language": [],
            "has_iiif": [(None, 1)],
        },
    )


def facets_by_name(body: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    return {facet["name"]: facet["values"] for facet in body["facets"]}


async def test_a_signed_in_search_hydrates_the_page_and_adds_the_status_facet(
    db_url: str, db_engine: AsyncEngine, seeded: Seeded
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    qlever = scripted(seeded)
    async with serve(db_url, qlever) as client:
        response = await client.get(
            PATH,
            params={
                "q": "Night  wat",
                "class": "HumanMadeObject",
                "facet.classified_as": PAINTINGS,
            },
            headers={**headers, "Accept-Language": "fr"},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["q"] == "Night wat"
    assert (body["page"], body["page_size"], body["total"]) == (1, PAGE_SIZE, 3)
    assert body["results"] == [
        {
            "uri": seeded.painting,
            "id": seeded.painting_id,
            "type": "HumanMadeObject",
            "label": "La Ronde de nuit",
            "has_draft": True,
            "has_qa_findings": False,
        },
        {
            "uri": seeded.sketch,
            "id": seeded.sketch_id,
            "type": "HumanMadeObject",
            "label": "Night sketch (index)",
            "has_draft": False,
            "has_qa_findings": True,
        },
        {
            "uri": seeded.gone,
            "id": None,
            "type": "Person",
            "label": "Gone",
            "has_draft": False,
            "has_qa_findings": False,
        },
    ]
    facets = facets_by_name(body)
    assert list(facets) == [
        "class",
        "classified_as",
        "made_of",
        "carried_out_by",
        "language",
        "has_iiif",
        "status",
    ]
    assert facets["class"] == [
        {"value": "HumanMadeObject", "label": None, "count": 2, "selected": True},
        {"value": "Person", "label": None, "count": 1, "selected": False},
    ]
    assert facets["classified_as"] == [
        {"value": PAINTINGS, "label": "peintures", "count": 2, "selected": True},
        {"value": OIL, "label": None, "count": 1, "selected": False},
    ]
    assert facets["has_iiif"] == [{"value": "true", "label": None, "count": 1, "selected": False}]
    assert facets["status"] == [
        {"value": "draft", "label": None, "count": 1, "selected": False},
        {"value": "qa", "label": None, "count": 1, "selected": False},
    ]
    assert [f["page_only"] for f in body["facets"]] == [False] * 6 + [True]

    # 1 page + 1 total + 6 facets. The words reach QLever as the guide says, and each facet is
    # counted without its own filter.
    assert len(qlever.queries) == 8
    [page] = qlever.page_queries
    assert 'ql:has-word "night"' in page
    assert 'ql:contains-word "wat*"' in page
    assert f"<{PAINTINGS}>" in page and f"<{HMO}>" in page
    assert "LIMIT 20" in page
    class_query = qlever.facet_query("class")
    assert "SELECT DISTINCT ?s" in class_query and "GROUP BY ?facet" in class_query
    assert class_query.count("PREFIX crm:") == 1
    assert f"<{PAINTINGS}>" in class_query
    assert f"VALUES ?class {{<{HMO}>}}" not in class_query
    assert f"<{PAINTINGS}>" not in qlever.facet_query("classified_as")


async def test_the_status_filter_applies_to_the_page(
    db_url: str, db_engine: AsyncEngine, seeded: Seeded
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    async with serve(db_url, scripted(seeded)) as client:
        drafts = await client.get(PATH, params={"facet.status": "draft"}, headers=headers)
        both = await client.get(PATH, params={"facet.status": ["draft", "qa"]}, headers=headers)
    assert [hit["uri"] for hit in drafts.json()["results"]] == [seeded.painting]
    assert drafts.json()["total"] == 3
    status_facet = facets_by_name(drafts.json())["status"]
    assert status_facet[0] == {"value": "draft", "label": None, "count": 1, "selected": True}
    assert [hit["uri"] for hit in both.json()["results"]] == [seeded.painting, seeded.sketch]


async def test_an_anonymous_status_filter_is_refused(db_url: str, seeded: Seeded) -> None:
    """The permission failure: draft status is not public (conventions §9)."""
    qlever = scripted(seeded)
    async with serve(db_url, qlever) as client:
        response = await client.get(PATH, params={"facet.status": "draft"})
    assert response.status_code == 401
    assert response.json()["code"] == "LAE-AUTH-002"
    assert qlever.queries == []


async def test_anonymous_answers_are_cached_and_signed_in_ones_are_not(
    db_url: str, db_engine: AsyncEngine, seeded: Seeded
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    qlever = scripted(seeded)
    async with serve(db_url, qlever) as client:
        first = await client.get(PATH, params={"q": "night"})
        assert first.status_code == 200, first.text
        assert len(qlever.queries) == 8
        second = await client.get(PATH, params={"q": "night"})
        assert len(qlever.queries) == 8
        assert second.json() == first.json()
        body = first.json()
        assert all(hit["has_draft"] is None for hit in body["results"])
        assert all(hit["has_qa_findings"] is None for hit in body["results"])
        assert "status" not in facets_by_name(body)
        # Signed in: QLever is asked every time.
        await client.get(PATH, params={"q": "night"}, headers=headers)
        await client.get(PATH, params={"q": "night"}, headers=headers)
        assert len(qlever.queries) == 24
        # Another query is another cache entry.
        await client.get(PATH, params={"q": "watch"})
        assert len(qlever.queries) == 32


async def test_failures_are_not_cached(db_url: str, seeded: Seeded) -> None:
    qlever = scripted(seeded)
    qlever.fail = True
    async with serve(db_url, qlever) as client:
        failed = await client.get(PATH, params={"q": "night"})
        assert failed.status_code == 503
        assert failed.json()["code"] == "LAE-SEARCH-003"
        qlever.fail = False
        answered = await client.get(PATH, params={"q": "night"})
    assert answered.status_code == 200
    assert answered.json()["total"] == 3


async def test_without_qlever_search_is_unavailable(db_url: str, db_engine: AsyncEngine) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    async with serve(db_url) as client:
        response = await client.get(PATH, params={"q": "night"}, headers=headers)
        bad = await client.get(PATH, params={"class": "Unicorn"}, headers=headers)
    assert response.status_code == 503
    assert response.json()["code"] == "LAE-SEARCH-003"
    assert bad.status_code == 422  # values are checked first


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
        ({"facet.status": "lost"}, "LAE-SEARCH-004", {"facet": "status", "value": "lost"}),
        ({"facet.date_to": "12000"}, "LAE-SEARCH-004", {"facet": "date_to", "value": "12000"}),
        ({"q": "x" * 201}, "LAE-SEARCH-001", {"min_length": 0, "max_length": 200}),
    ],
)
async def test_unusable_values_are_refused(
    db_url: str,
    db_engine: AsyncEngine,
    seeded: Seeded,
    params: dict[str, str],
    code: str,
    expected: dict[str, Any],
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    qlever = scripted(seeded)
    async with serve(db_url, qlever) as client:
        response = await client.get(PATH, params=params, headers=headers)
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == code
    assert expected.items() <= body["params"].items()
    assert qlever.queries == []


async def test_a_query_without_words_finds_nothing_without_asking(
    db_url: str, db_engine: AsyncEngine, seeded: Seeded
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    qlever = scripted(seeded)
    async with serve(db_url, qlever) as client:
        response = await client.get(PATH, params={"q": "?!"}, headers=headers)
    assert response.status_code == 200
    assert response.json()["total"] == 0 and response.json()["results"] == []
    assert qlever.queries == []


async def test_dates_and_images_reach_the_query(
    db_url: str, db_engine: AsyncEngine, seeded: Seeded
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    qlever = scripted(seeded)
    params = {"facet.date_from": "-480", "facet.date_to": "1700", "facet.has_iiif": "true"}
    async with serve(db_url, qlever) as client:
        response = await client.get(PATH, params={**params, "page": "3"}, headers=headers)
    assert response.status_code == 200, response.text
    [page] = qlever.page_queries
    assert f'?begin <= "1700-12-31T23:59:59Z"^^<{XSD}dateTime>' in page
    assert f'?end >= "-0480-01-01T00:00:00Z"^^<{XSD}dateTime>' in page
    assert "crm:P138i_has_representation ?representation" in page
    assert re.search(r"OFFSET 40\b", page)
    iiif = qlever.facet_query("has_iiif")
    inner = iiif.split("SELECT DISTINCT ?s", 1)[1].split("}   }", 1)[0]
    assert "?representation" not in inner and "?begin <=" in inner
    assert facets_by_name(response.json())["has_iiif"][0]["selected"] is True


async def test_the_page_number_is_bounded(db_url: str, db_engine: AsyncEngine) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    async with serve(db_url, FakeSearchQLever()) as client:
        response = await client.get(PATH, params={"page": "501"}, headers=headers)
    assert response.status_code == 422


def test_the_cache_holds_as_many_entries_as_luxs() -> None:
    assert CACHE_SIZE == 500
