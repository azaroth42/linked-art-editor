"""The queries of ``lae.search.index`` (contract 2.20d §2.6, tests 18 to 20)."""

from __future__ import annotations

import itertools
import re
from typing import Any

import pyoxigraph
import pytest
import rdflib.plugins.sparql
from hypothesis import given
from hypothesis import strategies as st

from lae.search.index import (
    CLASS_FACET,
    FACET_ORDER,
    MAX_WORDS,
    SearchFilters,
    conditions,
    facet_query,
    page_query,
    search_words,
    selection_query,
    total_query,
)
from tests.search.support import compare, sample_store, searches
from tests.sync.conftest import rows_of, solutions

A, B = "https://x.test/a", "https://x.test/b"

ALONE: dict[str, tuple[list[str], SearchFilters, list[str]]] = {
    "whole word": (["a"], SearchFilters(), ['?s ix:word "a" .']),
    "unfinished word": (
        ["wat"],
        SearchFilters(),
        [
            "{ SELECT DISTINCT ?s WHERE { { SELECT ?w WHERE { ?x ix:word ?w . "
            'FILTER(?w >= "wat" && ?w < "wat\uffff") } GROUP BY ?w } ?s ix:word ?w } }'
        ],
    ),
    "class": ([], SearchFilters(classes=(A,)), [f"?s ix:record <{A}> ."]),
    "classes": (
        [],
        SearchFilters(classes=(B, A)),
        [f"{{ SELECT DISTINCT ?s WHERE {{ VALUES ?x {{ <{A}> <{B}> }} ?s ix:record ?x }} }}"],
    ),
    "value": ([], SearchFilters(made_of=(A,)), [f"?s ix:made_of <{A}> ."]),
    "values": (
        [],
        SearchFilters(carried_out_by=(A, B)),
        [
            f"{{ SELECT DISTINCT ?s WHERE {{ VALUES ?x {{ <{A}> <{B}> }} "
            "?s ix:carried_out_by ?x } }"
        ],
    ),
    "images": ([], SearchFilters(has_iiif=True), ["?s ix:has_iiif true ."]),
    "to": (
        [],
        SearchFilters(date_to=-479),
        ["{ SELECT DISTINCT ?s WHERE { ?s ix:begin ?b . FILTER(?b <= -479) } }"],
    ),
    "from": (
        [],
        SearchFilters(date_from=0),
        ["{ SELECT DISTINCT ?s WHERE { ?s ix:end ?e . FILTER(?e >= 0) } }"],
    ),
}
ALL_WORDS = ["night", "watch", "rem"]
ALL_FILTERS = SearchFilters((A, B), (A,), (A, B), (B,), (A,), True, -500, 1700)


def queries(words: list[str], filters: SearchFilters) -> list[str]:
    return [
        page_query(words, filters, 3),
        total_query(words, filters),
        selection_query(words, filters, 250),
        *(facet_query(name, words, filters) for name in FACET_ORDER),
    ]


def merged(names: tuple[str, ...]) -> tuple[list[str], SearchFilters]:
    words: list[str] = []
    fields: dict[str, Any] = {}
    for name in names:
        more, filters, _ = ALONE[name]
        words += more
        for key in SearchFilters.__slots__:
            if value := getattr(filters, key):
                fields[key] = value
            elif value == 0 and value is not False:
                fields[key] = value
    return words, SearchFilters(**fields)


CASES = [
    *([name] for name in ALONE),
    *(list(pair) for pair in itertools.combinations(ALONE, 2) if set(pair) != {"class", "classes"}),
]


@pytest.mark.parametrize("name", ALONE)
def test_query_texts(name: str) -> None:
    words, filters, texts = ALONE[name]
    assert conditions(words, filters) == texts


def test_the_texts_of_each_query() -> None:
    words, filters = ["a"], SearchFilters(made_of=(A,), has_iiif=True)
    matching = f'?s ix:word "a" . ?s ix:made_of <{A}> . ?s ix:has_iiif true .'
    ix = "PREFIX ix: <urn:lae:search:>\n"
    assert page_query(words, filters, 3) == (
        f"{ix}SELECT ?s WHERE {{ {matching} ?s ix:len ?len }} ORDER BY ?len ?s LIMIT 20 OFFSET 40"
    )
    assert page_query([], SearchFilters(), 1) == (
        f"{ix}SELECT ?s WHERE {{ ?s ix:record ?c . }} ORDER BY ?s LIMIT 20 OFFSET 0"
    )
    assert total_query(words, filters) == (
        f"{ix}SELECT (COUNT(?s) AS ?total) WHERE {{ {matching} }}"
    )
    assert selection_query(words, filters, 250) == (
        f"{ix}SELECT ?s WHERE {{ {matching} }} ORDER BY ?s LIMIT 251"
    )
    assert facet_query("made_of", words, filters) == (
        f'{ix}SELECT ?facet (COUNT(?s) AS ?count) WHERE {{ ?s ix:word "a" . '
        "?s ix:has_iiif true . ?s ix:made_of ?facet } "
        "GROUP BY ?facet ORDER BY DESC(?count) ?facet LIMIT 50"
    )
    assert facet_query("has_iiif", words, filters) == (
        f'{ix}SELECT (COUNT(?s) AS ?count) WHERE {{ ?s ix:word "a" . ?s ix:made_of <{A}> . '
        "?s ix:has_iiif true }"
    )
    assert facet_query(CLASS_FACET, [], SearchFilters()) == (
        f"{ix}SELECT ?facet (COUNT(?s) AS ?count) WHERE {{ ?s ix:record ?facet }} "
        "GROUP BY ?facet ORDER BY DESC(?count) ?facet LIMIT 50"
    )


@pytest.mark.parametrize("names", CASES, ids="+".join)
def test_every_pair_of_conditions_parses(names: list[str]) -> None:
    words, filters = merged(tuple(names))
    assert len(conditions(words, filters)) == len(names)
    parse_all(queries(words, filters))


def test_all_conditions_together_parse() -> None:
    assert len(conditions(ALL_WORDS, ALL_FILTERS)) == 11
    parse_all(queries(ALL_WORDS, ALL_FILTERS))


def parse_all(texts: list[str]) -> None:
    for text in texts:
        rdflib.plugins.sparql.prepareQuery(text)
        list(pyoxigraph.Store().query(text))  # type: ignore[arg-type]


WORDS_IN_RANGE = r"\{ SELECT \?w WHERE \{ \?x ix:word \?w \. FILTER\([^{}]*\) \} GROUP BY \?w \}"
SUB_SELECT = r"\{ SELECT DISTINCT \?s WHERE \{ (?:" + WORDS_IN_RANGE + r"|[^{}]|\{[^{}]*\})* \} \}"


def without_sub_selects(text: str) -> str:
    return re.sub(SUB_SELECT, "", text)


@pytest.mark.parametrize("words", [[], ["w"], ALL_WORDS])
@pytest.mark.parametrize("filters", [SearchFilters(), ALL_FILTERS], ids=["none", "all"])
def test_query_rules(words: list[str], filters: SearchFilters) -> None:
    """The rules the spike measured (module docstring of ``lae.search.index``)."""
    for text in queries(words, filters):
        assert not re.search(r"STRSTARTS|REGEX|CONTAINS|ql:|COUNT\(DISTINCT", text), text
        outer = without_sub_selects(text)
        assert "FILTER" not in outer and "VALUES" not in outer, text
        for sub in re.findall(SUB_SELECT, text):
            assert sub.count("FILTER") + sub.count("VALUES") == 1, sub
            # The range of a prefix gives its words first (rule 2): asked for the records at
            # once, QLever reads a small index by subject and takes a second.
            if "ix:word" in sub:
                assert re.fullmatch(
                    r"\{ SELECT DISTINCT \?s WHERE \{ "
                    + WORDS_IN_RANGE
                    + r" \?s ix:word \?w \} \}",
                    sub,
                ), sub
        if "ORDER BY" in text:
            assert re.search(r"ORDER BY (\?len )?\?s LIMIT|ORDER BY DESC\(\?count\) \?facet ", text)


@pytest.mark.parametrize("name", FACET_ORDER)
def test_a_facet_is_counted_without_its_own_filter(name: str) -> None:
    own = conditions([], SearchFilters(**{field_of(name): getattr(ALL_FILTERS, field_of(name))}))
    text = facet_query(name, ALL_WORDS, ALL_FILTERS)
    others = [c for c in conditions(ALL_WORDS, ALL_FILTERS) if c not in own]
    assert len(own) == 1 and len(others) == 10
    assert all(other in text for other in others)
    assert own[0] not in text


def field_of(facet: str) -> str:
    return "classes" if facet == CLASS_FACET else facet


def test_the_status_is_no_facet_of_the_index() -> None:
    with pytest.raises(ValueError, match="status"):
        SearchFilters().without("status")


def test_search_words_are_the_index_words() -> None:
    assert search_words("Rembrandt's  NIGHT-watch night") == ["rembrandt", "s", "night", "watch"]
    assert search_words("Élégie") == ["elegie"]
    assert search_words(" ".join("abcdefghij")) == list("abcdefghij")[:MAX_WORDS]
    assert search_words("?!") == []


@given(st.text(max_size=60))
def test_no_text_of_a_user_ends_a_literal(q: str) -> None:
    words = search_words(q)
    for text in (page_query(words, SearchFilters(), 1), facet_query("made_of", words, ALL_FILTERS)):
        list(pyoxigraph.Store().query(text))  # type: ignore[arg-type]


async def test_search_against_a_store() -> None:
    """Page, total, order and facets of every combination equal a direct evaluation in Python."""
    store = sample_store()

    async def ask(sparql: str) -> list[dict[str, Any]]:
        return rows_of(solutions(store, sparql))

    chosen = list(searches())
    compared, found = await compare(ask, chosen)
    assert compared == len(chosen) == 7 * 3 * 3 * 3 * 2 * 2 * 2 * 4
    assert found > 700, found
