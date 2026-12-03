"""Units of ``lae.search.facets`` that need neither Postgres nor QLever (Phase 2 Step 2.7)."""

from __future__ import annotations

from typing import Any

import pyoxigraph as ox
import pytest

from lae.search.facets import (
    FACET_LIMIT,
    FACET_ORDER,
    QueryCache,
    SearchFilters,
    build_facet_query,
    build_page_query,
    build_total_query,
    run_query,
    search_words,
    where_pattern,
    year_end,
    year_start,
)
from lae.sync.qlever_client import QLeverError

XSD_DATE_TIME = "<http://www.w3.org/2001/XMLSchema#dateTime>"
CLASSES = ["http://www.cidoc-crm.org/cidoc-crm/E21_Person"]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_the_cache_drops_the_least_recently_used_entry() -> None:
    cache = QueryCache(maxsize=2)
    cache.put("a", [{"n": 1}])
    cache.put("b", [{"n": 2}])
    assert cache.get("a") == [{"n": 1}]  # "a" is now the most recent
    cache.put("c", [{"n": 3}])
    assert cache.get("b") is None
    assert cache.get("a") == [{"n": 1}] and cache.get("c") == [{"n": 3}]
    assert len(cache) == 2


def test_cache_entries_expire() -> None:
    clock = Clock()
    cache = QueryCache(ttl=60, clock=clock)
    cache.put("a", [])
    clock.now = 60
    assert cache.get("a") == []
    clock.now = 60.5
    assert cache.get("a") is None
    assert len(cache) == 0


class Client:
    base_url = "http://qlever.test"

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.asked = 0

    async def query(self, sparql: str) -> list[dict[str, Any]]:
        self.asked += 1
        if self.fail:
            raise QLeverError("down")
        return [{"q": sparql}]


async def test_run_query_caches_answers_but_not_failures() -> None:
    cache = QueryCache()
    failing = Client(fail=True)
    with pytest.raises(QLeverError):
        await run_query(failing, "SELECT 1", cache)  # type: ignore[arg-type]
    assert len(cache) == 0
    client = Client()
    assert await run_query(client, "SELECT 1", cache) == [{"q": "SELECT 1"}]  # type: ignore[arg-type]
    assert await run_query(client, "SELECT 1", cache) == [{"q": "SELECT 1"}]  # type: ignore[arg-type]
    assert client.asked == 1
    await run_query(client, "SELECT 1", None)  # type: ignore[arg-type]
    assert client.asked == 2


@pytest.mark.parametrize(
    ("year", "start", "end"),
    [
        (1642, "1642-01-01T00:00:00Z", "1642-12-31T23:59:59Z"),
        (33, "0033-01-01T00:00:00Z", "0033-12-31T23:59:59Z"),
        (0, "0000-01-01T00:00:00Z", "0000-12-31T23:59:59Z"),
        (-479, "-0479-01-01T00:00:00Z", "-0479-12-31T23:59:59Z"),
    ],
)
def test_years_become_date_time_literals(year: int, start: str, end: str) -> None:
    assert year_start(year) == f'"{start}"^^{XSD_DATE_TIME}'
    assert year_end(year) == f'"{end}"^^{XSD_DATE_TIME}'


def test_years_out_of_range_are_refused() -> None:
    with pytest.raises(ValueError):
        year_start(10_000)


def test_search_words_split_as_the_index_does() -> None:
    assert search_words("Rembrandt's  NIGHT-watch night") == ["rembrandt", "s", "night", "watch"]
    assert search_words("a b c d e f g h i j") == ["a", "b", "c", "d", "e", "f", "g", "h"]
    assert search_words("?!") == []


def test_every_word_but_the_last_is_whole_and_the_last_a_prefix() -> None:
    text = where_pattern(["night", "watch", "rem"], SearchFilters(), CLASSES).get_text()
    assert 'ql:has-word "night"' in text and 'ql:has-word "watch"' in text
    assert '?ctx ql:contains-word "rem*"' in text
    assert 'ql:has-word "rem"' not in text and 'contains-word "night' not in text


def test_a_last_word_of_one_letter_is_whole() -> None:
    text = where_pattern(["night", "w"], SearchFilters(), CLASSES).get_text()
    assert 'ql:has-word "w"' in text
    assert "contains-word" not in text


def test_without_words_there_is_no_text_pattern() -> None:
    text = build_page_query([], SearchFilters(), CLASSES, 1)
    assert "ql:" not in text.split("WHERE", 1)[1]
    assert "ORDER BY ASC(?s)" in text and "?rank" not in text


def test_a_facet_query_counts_distinct_records_without_its_own_filter() -> None:
    filters = SearchFilters(made_of=("http://m.test/oil",), language=("http://l.test/en",))
    text = build_facet_query("made_of", ["oil"], filters, CLASSES)
    assert text.count("PREFIX ") == 4  # only on the outer query
    assert "SELECT DISTINCT ?s" in text
    assert "(COUNT(DISTINCT ?s) AS ?count)" in text
    assert "GROUP BY ?facet" in text and "ORDER BY DESC(?count) ASC(?facet)" in text
    assert f"LIMIT {FACET_LIMIT}" in text
    assert "<http://m.test/oil>" not in text and "<http://l.test/en>" in text


def test_every_facet_has_a_query() -> None:
    for name in FACET_ORDER:
        assert "?count" in build_facet_query(name, [], SearchFilters(), CLASSES)
    with pytest.raises(ValueError):
        SearchFilters().without("status")


def test_the_total_counts_distinct_records() -> None:
    text = build_total_query(["x"], SearchFilters(has_iiif=True), CLASSES)
    assert "(COUNT(DISTINCT ?s) AS ?total)" in text
    assert "crm:P138i_has_representation ?representation" in text


@pytest.mark.parametrize(
    "filters",
    [
        SearchFilters(),
        SearchFilters(
            classes=tuple(CLASSES),
            classified_as=("http://t.test/a", "http://t.test/b"),
            carried_out_by=("http://p.test/a",),
            has_iiif=True,
            date_from=-500,
            date_to=1700,
        ),
    ],
)
def test_every_query_is_valid_sparql(filters: SearchFilters) -> None:
    """Parsed by Oxigraph (QLever's ``ql:`` predicates are ordinary IRIs there)."""
    for words in ([], ["night"], ["night", "wa"]):
        queries = [
            build_page_query(words, filters, CLASSES, 2),
            build_total_query(words, filters, CLASSES),
            *(build_facet_query(name, words, filters, CLASSES) for name in FACET_ORDER),
        ]
        for query in queries:
            list(ox.Store().query(query))  # type: ignore[arg-type]
