"""One concept under several addresses in a search (contract 1.19c §3.1 and §7.3; issue #368).

Records here are classified as AAT's drawings, as its ``https:`` address, or as local concepts
that name it. A StoreQLever holds their search triples, PostgreSQL the concepts.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.batch.selection import SearchSelector, build_selection_query
from lae.db.models import Record
from lae.search.concepts import MAX_ADDRESSES, SameConcepts, merged_values
from tests.api.conftest import insert_record, new_uri
from tests.search.conftest import put_label
from tests.search.support import (
    DUTCH,
    ENGLISH,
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
from tests.sync.conftest import solutions

SEARCH, FACETS = "/api/search", "/api/search/facets"


# -- the merging, as a function --------------------------------------------------------------------

A, B, C, D = (f"https://ex.org/{n}" for n in "abcd")
SAME = SameConcepts({A: {B, C}, B: {A}, C: {A}})
"""``A`` names ``B`` and ``C``, which are two concepts."""


def test_values_of_one_concept_are_one_with_the_sum() -> None:
    assert merged_values({A: 2, B: 5, D: 4}, (), SAME) == [(B, 7), (D, 4)]
    assert merged_values({A: 2, B: 2}, (), SAME) == [(A, 4)]  # the smallest of equal ones
    assert merged_values({A: 2, B: 5}, (A,), SAME) == [(A, 7)]  # the selected one


def test_a_concept_with_two_addresses_does_not_make_them_one() -> None:
    assert merged_values({A: 1, B: 5, C: 3}, (), SAME) == [(B, 6), (C, 3)]
    assert merged_values({A: 9, B: 5, C: 3}, (), SAME) == [(A, 17)]


def test_two_selected_addresses_of_one_concept_are_one_value() -> None:
    assert merged_values({A: 2, B: 5}, (A, B), SAME) == [(B, 7)]


def test_a_selected_value_that_nothing_has_is_not_listed() -> None:
    assert merged_values({D: 1}, (A,), SAME) == [(D, 1)]


def test_the_addresses_of_a_value() -> None:
    http = "http://ex.org/x"
    many = {f"https://ex.org/{n}" for n in range(100)}
    same = SameConcepts({http: {"aat:300033618", 'http://x.test/"> }', "no address"}, A: many})
    assert same.of(http) == (
        http,
        "http://vocab.getty.edu/aat/300033618",
        "https://ex.org/x",
        "https://vocab.getty.edu/aat/300033618",
    )
    assert len(same.of(A)) == MAX_ADDRESSES and same.of(A)[0] == A


# -- through the API -------------------------------------------------------------------------------


@dataclass
class World:
    local: str
    second: str
    dutch: str
    oil: str
    samples: Sequence[Sample]

    def qlever(self) -> StoreQLever:
        return StoreQLever(sample_store(self.samples))

    @property
    def drawings(self) -> set[str]:
        return {sample.uri for sample in self.samples[:4]}


async def concept(engine: AsyncEngine, kind: str, *addresses: str) -> str:
    uri = new_uri()
    stated = [{"id": address, "type": kind} for address in addresses]
    await insert_record(engine, {"id": uri, "type": kind, "equivalent": stated})
    return uri


@pytest.fixture
async def world(db_engine: AsyncEngine) -> World:
    local = await concept(db_engine, "Type", "not an address", PAINTING)
    secure = PAINTING.replace("http:", "https:")
    second = await concept(db_engine, "Type", secure)
    dutch = await concept(db_engine, "Language", DUTCH)
    oil = await concept(db_engine, "Material", OIL)
    samples = (
        Sample(0, OBJECT, "One", (), (PAINTING,), (OIL,), (REMBRANDT,), (DUTCH,), at=new_uri()),
        Sample(0, OBJECT, "Two", (), (PAINTING,), (oil,), (), (dutch,), at=new_uri()),
        Sample(0, OBJECT, "Three", (), (local,), (), (), (ENGLISH,), at=new_uri()),
        Sample(0, OBJECT, "Four", (), (second, PRINT), at=new_uri()),
        Sample(0, OBJECT, "Five", (), (PRINT,), at=new_uri()),
        Sample(0, PERSON, "Six", at=new_uri()),
    )
    for sample in samples:
        kind = "Person" if sample.klass == PERSON else "HumanMadeObject"
        await insert_record(db_engine, {"id": sample.uri, "type": kind})
    for uri, label in ((local, "our drawings"), (PAINTING, "drawings")):
        await put_label(db_engine, uri, "Type", label)
    return World(local, second, dutch, oil, samples)


def values(response: httpx.Response, name: str) -> list[tuple[str, int, bool]]:
    assert response.status_code == 200, response.text
    found: Any = next(facet for facet in response.json()["facets"] if facet["name"] == name)
    return [(value["value"], value["count"], value["selected"]) for value in found["values"]]


async def test_a_concept_and_its_local_copy_are_one_value(db_url: str, world: World) -> None:
    async with serve_search(db_url, world.qlever()) as app:
        found = await app.client.get(FACETS)
        assert values(found, "classified_as") == [(PAINTING, 4, False), (PRINT, 2, False)]
        assert values(found, "made_of") == [(min(OIL, world.oil), 2, False)]
        assert values(found, "language") == [
            (min(DUTCH, world.dutch), 2, False),
            (ENGLISH, 1, False),
        ]
        assert found.json()["facets"][1]["values"][0]["label"] == "drawings"
        # The selected address is the one shown, so that unticking it works.
        ticked = await app.client.get(FACETS, params={"facet.classified_as": world.local})
        first = ticked.json()["facets"][1]["values"][0]
        assert (first["value"], first["label"], first["count"], first["selected"]) == (
            world.local,
            "our drawings",
            4,
            True,
        )


async def test_either_address_finds_both(db_url: str, world: World) -> None:
    async with serve_search(db_url, world.qlever()) as app:
        for address in (PAINTING, world.local, world.second):
            page = await app.client.get(SEARCH, params={"facet.classified_as": address})
            assert page.json()["total"] == 4, address
            assert {hit["uri"] for hit in page.json()["results"]} == world.drawings
        for name, addresses in (("language", (DUTCH, world.dutch)), ("made_of", (OIL, world.oil))):
            for address in addresses:
                page = await app.client.get(SEARCH, params={f"facet.{name}": address})
                assert page.json()["total"] == 2, address
        people = await app.client.get(SEARCH, params={"facet.carried_out_by": REMBRANDT})
        assert people.json()["total"] == 1


async def test_the_count_of_a_value_is_what_its_filter_finds(db_url: str, world: World) -> None:
    async with serve_search(db_url, world.qlever()) as app:
        shown = values(await app.client.get(FACETS), "classified_as")
        for value, count, _ in shown:
            page = await app.client.get(SEARCH, params={"facet.classified_as": value})
            assert page.json()["total"] == count


async def test_open_in_grid_selects_the_same_records(db_engine: AsyncEngine, world: World) -> None:
    """``lae.batch.selection``: the grid and batches by a search."""
    qlever = world.qlever()
    async with AsyncSession(db_engine) as session:
        for address in (PAINTING, world.local):
            selector = SearchSelector.model_validate({"facet.classified_as": [address]})
            query = await build_selection_query(session, selector, 1, 100)
            assert query is not None
            found = solutions(qlever.store, query)
            assert {solution[0].value for solution in found} == world.drawings


async def test_an_edited_concept_needs_no_new_index(
    db_url: str, db_engine: AsyncEngine, world: World
) -> None:
    async with AsyncSession(db_engine) as session:
        record = (
            await session.execute(select(Record).where(Record.uri == world.local))
        ).scalar_one()
        record.data = {**record.data, "equivalent": [{"id": PRINT}]}
        await session.commit()
    async with serve_search(db_url, world.qlever()) as app:
        found = values(await app.client.get(FACETS), "classified_as")
    assert found == [(PAINTING, 3, False), (PRINT, 3, False)]
