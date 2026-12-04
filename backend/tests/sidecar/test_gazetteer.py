"""``GET /api/search/gazetteer`` (Step 2.14): TGN and GeoNames places with their geometry."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.db.models import EntityLabel, SidecarDataset, SidecarDatasetStatus
from lae.search.gazetteer import build_geometry_query
from lae.sidecar.datasets import version_graph
from tests.api.conftest import auth_headers
from tests.auth.conftest import Served, serve_app
from tests.sidecar.conftest import QLEVER_URL, FakeGraphStore

pytestmark = pytest.mark.usefixtures("clean_sidecars")

PATH = "/api/search/gazetteer"
GEONAMES = "https://sws.geonames.org/"
AMSTERDAM, AMSTELVEEN, NETHERLANDS = (
    f"{GEONAMES}2759794",
    f"{GEONAMES}2759661",
    f"{GEONAMES}2750405",
)
WKT = "http://www.opengis.net/ont/geosparql#wktLiteral"


def answer(query: str) -> tuple[list[str], list[list[str | None]]]:
    rows: list[list[str | None]] = []
    if f"<{AMSTERDAM}>" in query:
        rows.append(
            [f"<{AMSTERDAM}>", f'"POINT(4.88969 52.37403)"^^<{WKT}>', f"<{NETHERLANDS}>", None]
        )
    return ["?entity", "?wkt", "?parent", "?parentLabel"], rows


@pytest.fixture
def graph_store() -> FakeGraphStore:
    return FakeGraphStore(answer=answer)


@pytest.fixture
async def served(db_url: str, graph_store: FakeGraphStore) -> AsyncIterator[Served]:
    async with serve_app(
        db_url, qlever_url=QLEVER_URL, http_transport=httpx.MockTransport(graph_store.handle)
    ) as running:
        yield running


@pytest.fixture
async def offline(db_url: str) -> AsyncIterator[Served]:
    async with serve_app(db_url) as running:
        yield running


@pytest.fixture
async def viewer(db_engine: AsyncEngine) -> dict[str, str]:
    return await auth_headers(db_engine, "Editor", "edit_draft")


async def load_geonames(engine: AsyncEngine) -> None:
    async with AsyncSession(engine) as session:
        session.add(
            SidecarDataset(
                id="geonames",
                version="t1",
                graph_iri=version_graph("geonames", "t1"),
                entity_count=3,
                status=SidecarDatasetStatus.ACTIVE,
                manifest={},
            )
        )
        for uri, name in (
            (AMSTERDAM, "Amsterdam"),
            (AMSTELVEEN, "Amstelveen"),
            (NETHERLANDS, "Netherlands"),
        ):
            session.add(
                EntityLabel(
                    uri=uri,
                    type="Place",
                    labels={"en": name},
                    default_label=name,
                    source="geonames",
                )
            )
        await session.commit()


async def test_the_gazetteer_needs_a_signed_in_user(served: Served) -> None:
    assert (await served.client.get(PATH)).status_code == 401


async def test_without_a_loaded_gazetteer_it_is_unavailable(
    served: Served, offline: Served, viewer: dict[str, str], db_engine: AsyncEngine
) -> None:
    response = await served.client.get(PATH, headers=viewer)
    assert response.json() == {"available": False, "results": []}
    await load_geonames(db_engine)
    # Loaded, but without QLever there is no geometry to copy.
    response = await offline.client.get(PATH, params={"q": "Amst"}, headers=viewer)
    assert response.json() == {"available": False, "results": []}


async def test_places_with_a_geometry_are_found_by_name(
    served: Served, viewer: dict[str, str], db_engine: AsyncEngine, graph_store: FakeGraphStore
) -> None:
    await load_geonames(db_engine)
    probe = await served.client.get(PATH, headers=viewer)
    assert probe.json() == {"available": True, "results": []}
    assert graph_store.queries == []

    response = await served.client.get(PATH, params={"q": "amst"}, headers=viewer)
    assert response.status_code == 200
    # Amstelveen has no geometry in the graph, so it is left out.
    assert response.json() == {
        "available": True,
        "results": [
            {
                "id": AMSTERDAM,
                "label": "Amsterdam",
                "context": "Netherlands",
                "source": "geonames",
                "wkt": "POINT(4.88969 52.37403)",
            }
        ],
    }


async def test_a_short_query_and_a_qlever_failure_have_codes(
    served: Served, viewer: dict[str, str], db_engine: AsyncEngine, graph_store: FakeGraphStore
) -> None:
    await load_geonames(db_engine)
    short = await served.client.get(PATH, params={"q": "A"}, headers=viewer)
    assert short.status_code == 422 and short.json()["code"] == "LAE-SEARCH-001"

    graph_store.down = True
    failed = await served.client.get(PATH, params={"q": "Amst"}, headers=viewer)
    assert failed.status_code == 503 and failed.json()["code"] == "LAE-SEARCH-003"


def test_the_geometry_query_lists_the_places() -> None:
    assert build_geometry_query([]) is None
    query = build_geometry_query([AMSTERDAM, AMSTERDAM])
    assert query is not None
    assert query.count(f"<{AMSTERDAM}>") == 1
    assert "crm:P168_place_is_defined_by" in query and "crm:P89_falls_within" in query
