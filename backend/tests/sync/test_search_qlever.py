"""Faceted search against a real QLever (contract 2.20d §7, tests 32, 33 and 36).

Marked ``integration``; run locally only, never in CI (fixtures and variables of
``tests/sync/test_qlever_integration.py``)::

    LAE_TEST_QLEVER_PORT=<your slot's> LAE_REQUIRE_QLEVER=1 \\
        uv run pytest tests/sync/test_search_qlever.py -q -s

``LAE_TEST_SEARCH_STRIDE`` chooses every n-th combination of ``tests.search.support.searches``
(default 20; 1 for all 6,048).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.app import create_app
from lae.autocomplete.fold import fold_words
from lae.bootstrap.index import start_qlever as start_server
from lae.bootstrap.index import stop_command
from lae.rdf.canonical import escape_literal
from lae.rdf.search_form import SEARCH_NS, VERSION_LINE, in_search_graph, search_triples
from lae.search.index import SearchFilters, page_query, total_query
from lae.settings import Settings
from lae.sync import worker
from lae.sync.events import IndexUpdate, render
from lae.sync.qlever_client import AiohttpTransport, QLeverClient
from tests.api.conftest import BASE_URI, Network
from tests.auth.conftest import API_BASE_URL, Served, make_settings
from tests.publish.conftest import Caller
from tests.search.support import SAMPLES, compare, quads, searches
from tests.sync.conftest import person, publish_edit, publish_new, rename
from tests.sync.test_qlever_integration import Server, Start, start_qlever  # noqa: F401  (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("queue")]

STRIDE = int(os.environ.get("LAE_TEST_SEARCH_STRIDE", "20"))
INTEGER = "http://www.w3.org/2001/XMLSchema#integer"
VERSION_QUAD = in_search_graph(VERSION_LINE)


@asynccontextmanager
async def searching(server: Server) -> AsyncIterator[QLeverClient]:
    """The client of faceted search: over ``aiohttp``."""
    transport = AiohttpTransport()
    try:
        async with QLeverClient(server.url, transport=transport, query_timeout=9.5) as client:
            yield client
    finally:
        await transport.aclose()


# -- 32 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("written", ["built", "by updates"])
async def test_search_on_qlever(start_qlever: Start, written: str) -> None:  # noqa: F811
    """The records and combinations of ``test_search_against_a_store``: QLever answers as Python
    does, whether the triples were built into the index or written by updates only."""
    own = [line for sample in SAMPLES for line in sample.lines()]
    if written == "built":
        server = await start_qlever(own, quads=[VERSION_QUAD, *quads()])
    else:
        server = await start_qlever(quads=[VERSION_QUAD])
        async with server.client() as client:
            for sample in SAMPLES:
                # Written, taken away and written again, as an index's life goes.
                lines = frozenset(sample.lines())
                search = frozenset(search_triples(sample.uri, sample.lines()))
                insert = render(IndexUpdate(insert=lines, insert_search=search))
                gone = frozenset({sample.uri})
                await client.update(insert)
                if sample.number % 2:
                    await client.update(render(IndexUpdate(retract=gone, retract_search=gone)))
                    await client.update(insert)
    chosen = list(searches())[::STRIDE]
    async with searching(server) as client:
        started = time.monotonic()
        compared, found = await compare(client.query, chosen)
    assert compared == len(chosen) and found > compared / 12
    print(
        f"{written}: {compared} searches, {found} with results, {compared * 9} queries "
        f"in {time.monotonic() - started:.1f} s"
    )


# -- 33: the test of issue #318 -------------------------------------------------------------------


@asynccontextmanager
async def api(db_url: str, server: Server) -> AsyncIterator[httpx.AsyncClient]:
    """The application with its real transports."""
    settings = make_settings(
        db_url,
        base_uri=BASE_URI,
        qlever_url=server.url,
        qlever_update_url=server.url,
        qlever_access_token=SecretStr(server.token),
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=API_BASE_URL) as client:
            yield client


async def test_new_word_is_found_at_once(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    db_url: str,
    start_qlever: Start,  # noqa: F811
    tmp_path: Path,
) -> None:
    """A word no index was built with is found right after its record is published, whole and
    unfinished, also after a restart of QLever, and no longer once it is edited away."""
    server = await start_qlever(quads=[VERSION_QUAD])
    settings = Settings(
        database_url=db_url,
        qlever_url=server.url,
        qlever_update_url=server.url,
        qlever_access_token=SecretStr(server.token),
        sync_metrics_port=None,
    )
    stop = asyncio.Event()
    running = asyncio.create_task(worker.run(settings, stop=stop))
    try:
        async with api(db_url, server) as client:

            async def found(q: str, **params: Any) -> list[str]:
                response = await client.get(
                    "/api/search", params={"q": q, **params}, headers=editor.headers
                )
                assert response.status_code == 200, response.text
                return [hit["uri"] for hit in response.json()["results"]]

            async def until(q: str, wanted: list[str], within: float) -> float:
                started = time.monotonic()
                while await found(q) != wanted:
                    assert time.monotonic() - started < within, (q, await found(q))
                    await asyncio.sleep(0.02)
                return time.monotonic() - started

            assert await found("Zwolfenstein") == []
            await asyncio.sleep(0.5)  # the loop is idle, waiting for a notification
            record_id, uri = await publish_new(served, editor, person("Quilla Zwölfenstein"))
            elapsed = await until("zwolfenstein", [uri], within=1.5)
            print(f"published to found by /api/search: {elapsed:.3f} s")
            assert await found("quilla ZWÖLF", **{"class": "Person"}) == [uri]
            assert await found("quil") == [uri]
            assert await found("quilla", **{"class": "HumanMadeObject"}) == []
            counts = await client.get("/api/search/facets", params={"q": "zwolf"})
            assert counts.json()["missing"] == []
            assert counts.json()["facets"][0]["values"] == [
                {"value": "Person", "label": None, "count": 1, "selected": False}
            ]

            name = f"lae_sync_test_{server.port}"
            index_dir = tmp_path / "qlever0" / "index"
            await asyncio.to_thread(
                subprocess.run, stop_command(name, server.port), cwd=index_dir, check=True,
                capture_output=True,
            )  # fmt: skip
            down = await client.get("/api/search", params={"q": "quilla"}, headers=editor.headers)
            assert (down.status_code, down.json()["code"]) == (503, "LAE-SEARCH-003")
            await asyncio.to_thread(
                start_server, index_dir, name, server.port, access_token=server.token,
                ready_timeout_s=60,
            )  # fmt: skip
            assert await found("zwolfenst") == [uri]

            await publish_edit(
                served, network, editor, db_engine, record_id, rename("Quilla Achtstein")
            )
            await until("achtstein", [uri], within=10)
            assert await found("zwolfenstein") == [] and await found("zwolf") == []
            assert await found("quilla") == [uri]
    finally:
        stop.set()
        assert await asyncio.wait_for(running, timeout=10) == 0


# -- 36 ------------------------------------------------------------------------------------------

WORDS_BY_SCRIPT = {
    "Latin": "Nachtwacht Nächte Straße Æthelred Łódź Ångström naïve Ōkyo 1642 Đặng",
    "Cyrillic": "Рембрандт Репин Репина Ёлка Київ Йорданс",
    "Greek": "Ρέμπραντ Ελλάδα Ἑλλάς Οδυσσέας οδός Ωμέγα",
    "Arabic": "محمد مُحَمَّد القاهرة كتاب كتابة فارسی",
    "Hebrew": "ירושלים ירוש שָׁלוֹם שלום ספר",
    "Devanagari": "महाभारत महाराष्ट्र हिन्दी हिंदी कृष्ण",
    "Hangul": "한국어 한국 서울 서예 김홍도",
    "kana": "うきよえ ウキヨエ がっこう カタカナ ひらがな キャンバス",
    "CJK": "浮世絵 浮世繪 北京 北京市 葛飾北斎 毛筆",
}
THAI = {"กรุงเทพ": ("กร", "กรุ", "กรุง"), "เชียงใหม่": ("เช", "เชีย", "เชียง"), "พระพุทธ": ("พร", "พระ")}
"""Prefixes that end after a whole vowel: in Thai and seven more scripts others miss some words
(contract 2.20d §8.1 class 6), as the text index did. Folding drops the vowels that are marks."""


async def test_prefix_ranges_by_script(start_qlever: Start) -> None:  # noqa: F811
    """The range of a prefix holds every word that begins with it (a few more are allowed),
    whether a word was built into the index or came with an update."""
    known = {w for text in WORDS_BY_SCRIPT.values() for w in fold_words(text)}
    prefixes = {word[:end] for word in known for end in range(2, len(word) + 1)}
    prefixes |= {folded for chosen in THAI.values() for p in chosen for folded in fold_words(p)}
    words = sorted({*known, *(folded for text in THAI for folded in fold_words(text))})

    def lines(number: int, word: str) -> list[str]:
        record = f"<https://data.test/id/{number}>"
        return [
            f'{record} <{SEARCH_NS}word> "{escape_literal(word)}" .',
            f'{record} <{SEARCH_NS}len> "1"^^<http://www.w3.org/2001/XMLSchema#integer> .',
        ]

    numbered = list(enumerate(words))
    server = await start_qlever(
        quads=[in_search_graph(line) for n, word in numbered[::2] for line in lines(n, word)]
    )
    async with server.client() as client:
        added = frozenset(line for n, word in numbered[1::2] for line in lines(n, word))
        await client.update(render(IndexUpdate(insert_search=added)))
    more = 0
    async with searching(server) as client:
        for prefix in sorted(prefixes):
            rows = await client.query(page_query([prefix], SearchFilters(), 1, len(words)))
            found = {words[int(row["s"].rsplit("/", 1)[1])] for row in rows}
            wanted = {word for word in words if word.startswith(prefix)}
            assert found >= wanted, (prefix, wanted - found)
            more += len(found - wanted)
    print(f"{len(prefixes)} prefixes of {len(words)} words: {more} words more than expected")


async def test_a_prefix_is_fast_on_a_small_index(start_qlever: Start) -> None:  # noqa: F811
    """Some thousand records, as a new installation has them. Asked for the records of a range
    of words at once, QLever 0.7.0 reads so small an index by subject and compares every word of
    every record as text: 0.7 to 1.8 s for each new prefix, with 4 to 8 thousand records (review
    of PR #331). ``lae.search.index`` asks for the words of the range first: milliseconds."""
    records, each = 6_000, 12

    def word(record: int, position: int) -> str:
        return f"w{(record * each + position) * 7919 % 50021:05d}"

    owned = [{word(record, position) for position in range(each)} for record in range(records)]
    lines = [
        line
        for record, words in enumerate(owned)
        for line in (
            f'<https://data.test/id/{record}> <{SEARCH_NS}len> "1"^^<{INTEGER}> .',
            *(f'<https://data.test/id/{record}> <{SEARCH_NS}word> "{w}" .' for w in sorted(words)),
        )
    ]
    server = await start_qlever(quads=[in_search_graph(line) for line in lines])
    slowest = 0.0
    async with searching(server) as client:
        for prefix in ("w0", "w123", "w4999", "w50021", "zz"):
            started = time.perf_counter()
            [total] = await client.query(total_query([prefix], SearchFilters()))
            rows = await client.query(page_query([prefix], SearchFilters(), 1))
            slowest = max(slowest, time.perf_counter() - started)
            wanted = sum(any(w.startswith(prefix) for w in words) for words in owned)
            assert (total["total"], len(rows)) == (wanted, min(wanted, 20)), prefix
    assert slowest < 0.3, slowest
