"""The search triples of a record (contract 2.20d §2.1, tests 1-5; ADR-0074)."""

from __future__ import annotations

import random

import pytest
from hypothesis import given
from hypothesis import strategies as st

from lae.autocomplete.fold import FOLD_VERSION, MAX_WORD_CHARS
from lae.rdf.canonical import XSD, check_lines, escape_literal, is_canonical_line
from lae.rdf.index_form import QLEVER_INT_MAX, index_lines
from lae.rdf.search_form import (
    BEGIN_PATHS,
    END_PATHS,
    MAX_LENGTH,
    MAX_RECORD_WORDS,
    REFERENCE_FACETS,
    SEARCH_FORM,
    SEARCH_GRAPH,
    SEARCH_NS,
    VERSION_LINE,
    in_search_graph,
    search_quads,
    search_triples,
)

URI = "https://data.test/id/01900000-0000-7000-8000-000000000001"
CRM = "http://www.cidoc-crm.org/cidoc-crm/"
TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
OBJECT = f"{CRM}E22_Human-Made_Object"
NAME = f"{URI}/node/name"
TYPED = f"<{URI}> <{TYPE}> <{OBJECT}> ."
RECORD = f"<{URI}> <{SEARCH_NS}record> <{OBJECT}> ."


def literal(text: str, suffix: str = "") -> str:
    return f'"{escape_literal(text)}"{suffix}'


def dated(text: str) -> str:
    return literal(text, f"^^<{XSD}dateTime>")


def path_lines(path: str, end: str, tag: str = "n") -> list[str]:
    """The lines of one ``crm:a/crm:b`` path from the record to the term ``end``."""
    steps = path.split("/")
    at, lines = URI, []
    for index, step in enumerate(steps):
        node = f"{URI}/node/{tag}{index}"
        value = end if index == len(steps) - 1 else f"<{node}>"
        lines.append(f"<{at}> <{CRM}{step.removeprefix('crm:')}> {value} .")
        at = node
    return lines


def label(text: str, suffix: str = "") -> str:
    return f"<{URI}> <{LABEL}> {literal(text, suffix)} ."


def content(text: str, node: str = NAME, suffix: str = "") -> list[str]:
    return [
        f"<{URI}> <{CRM}P1_is_identified_by> <{node}> .",
        f"<{node}> <{CRM}P190_has_symbolic_content> {literal(text, suffix)} .",
    ]


def found(*lines: str) -> dict[str, list[str]]:
    """The objects by predicate of the search triples of a typed record, without its class."""
    triples = search_triples(URI, [TYPED, *lines])
    assert RECORD in triples
    objects: dict[str, list[str]] = {}
    for line in triples:
        subject, predicate, rest = line.split(" ", 2)
        assert subject == f"<{URI}>"
        if line != RECORD:
            objects.setdefault(predicate[len(SEARCH_NS) + 1 : -1], []).append(rest[:-2])
    return objects


def integer(value: int) -> str:
    return f'"{value}"^^<{XSD}integer>'


# -- 1: every path, pinned ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("facet", "path"),
    [(facet, path) for facet, paths in REFERENCE_FACETS.items() for path in paths],
)
def test_a_reference_facet_has_the_ends_of_each_of_its_paths(facet: str, path: str) -> None:
    lines = path_lines(path, "<https://x.test/one>", "a") + path_lines(
        path, "<https://x.test/two>", "b"
    )
    assert found(*lines) == {facet: ["<https://x.test/one>", "<https://x.test/two>"]}


@pytest.mark.parametrize("path", BEGIN_PATHS)
def test_begin_comes_from_each_begin_path(path: str) -> None:
    assert found(*path_lines(path, dated("1642-06-01T00:00:00Z"))) == {"begin": [integer(1642)]}


@pytest.mark.parametrize("path", END_PATHS)
def test_end_comes_from_each_end_path(path: str) -> None:
    assert found(*path_lines(path, dated("1642-12-31T23:59:59Z"))) == {"end": [integer(1642)]}


def test_the_paths_are_those_of_the_contract() -> None:
    """The paths the facets and the date filter always had: a changed list is a new form."""
    assert SEARCH_FORM == 1
    assert {name: len(paths) for name, paths in REFERENCE_FACETS.items()} == {
        "classified_as": 1,
        "made_of": 1,
        "carried_out_by": 5,
        "language": 1,
    }
    assert (len(BEGIN_PATHS), len(END_PATHS)) == (5, 5)


def test_search_triples_of_a_whole_record() -> None:
    lines = [
        TYPED,
        label("The Night Watch", "@en"),
        *content("De Nachtwacht", suffix="@nl"),
        *path_lines("crm:P2_has_type", "<http://vocab.getty.edu/aat/300033618>"),
        *path_lines(REFERENCE_FACETS["carried_out_by"][1], "<https://data.test/id/rembrandt>"),
        *path_lines(BEGIN_PATHS[1], dated("1640-01-01T00:00:00Z")),
        *path_lines(END_PATHS[1], dated("1642-12-31T00:00:00Z")),
        f"<{URI}> <{CRM}P138i_has_representation> <{URI}/node/image> .",
        f"<{URI}> <{CRM}P3_has_note> {literal('Not searched')} .",
        f"<{NAME}> <{CRM}P2_has_type> <https://x.test/not-the-record's> .",
        f"<{NAME}> <{LABEL}> {literal('not the record')} .",
    ]
    ix = f"<{URI}> <{SEARCH_NS}"
    expected = [
        f'{ix}begin> "1640"^^<{XSD}integer> .',
        f"{ix}carried_out_by> <https://data.test/id/rembrandt> .",
        f"{ix}classified_as> <http://vocab.getty.edu/aat/300033618> .",
        f'{ix}end> "1642"^^<{XSD}integer> .',
        f'{ix}has_iiif> "true"^^<{XSD}boolean> .',
        f'{ix}len> "15"^^<{XSD}integer> .',
        f"{ix}record> <{OBJECT}> .",
        f'{ix}word> "de" .',
        f'{ix}word> "nachtwacht" .',
        f'{ix}word> "night" .',
        f'{ix}word> "the" .',
        f'{ix}word> "watch" .',
    ]
    assert search_triples(URI, lines) == expected
    assert search_quads(URI, lines) == [
        f"{line[:-2]} <{SEARCH_GRAPH}> ." for line in search_triples(URI, lines)
    ]


# -- 2: years -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("begins", "year"),
    [
        (["-0479-01-01T00:00:00Z"], -479),
        (["-12000-01-01T00:00:00Z"], -12000),
        (["12026-01-01T00:00:00Z"], 12026),
        (["1700-01-01", "1650-01-01"], 1650),
        (["0100-01-01", "-0100-01-01"], -100),
        (["1642"], 1642),
        (["0000-01-01"], 0),
        (["999999999-01-01"], 999_999_999),
        (["1000000000-01-01"], None),
        (["123456789012-01-01"], None),
        (["123456789012-01-01", "1700-01-01"], 1700),
        (["about 1642"], None),
        (["164"], None),
        (["+1642-01-01"], None),
        ([""], None),
        (["١٦٤٢"], None),  # digits, but not [0-9]
    ],
)
def test_the_first_year(begins: list[str], year: int | None) -> None:
    lines = [
        line for i, b in enumerate(begins) for line in path_lines(BEGIN_PATHS[0], dated(b), f"n{i}")
    ]
    assert found(*lines) == ({} if year is None else {"begin": [integer(year)]})


def test_the_last_year_is_the_largest_over_all_paths() -> None:
    ends = [
        line
        for i, path in enumerate(END_PATHS)
        for line in path_lines(path, dated(f"-{i + 1:04d}-01-01"), f"n{i}")
    ]
    begins = [
        line
        for i, path in enumerate(BEGIN_PATHS)
        for line in path_lines(path, dated(f"{i + 1:04d}-01-01"), f"b{i}")
    ]
    assert found(*ends, *begins) == {"end": [integer(-1)], "begin": [integer(1)]}


def test_a_year_that_is_an_iri_does_not_count() -> None:
    assert found(*path_lines(BEGIN_PATHS[0], "<https://x.test/1642>")) == {}


# -- 3: words and length ------------------------------------------------------------------------


def words(*lines: str) -> list[str]:
    return [value.strip('"') for value in found(*lines).get("word", [])]


def test_words_come_from_labels_names_and_identifiers_once_each() -> None:
    lines = [
        label("Café au lait"),
        *content("CAFE noir", f"{URI}/node/n1"),
        *content("SK-C-5", f"{URI}/node/n2"),
    ]
    assert found(*lines) == {
        "word": [f'"{w}"' for w in ("5", "au", "c", "cafe", "lait", "noir", "sk")],
        "len": [integer(len("Café au lait"))],
    }


def test_the_length_is_of_the_shortest_label_else_of_the_shortest_other_text() -> None:
    assert found(label("abcdef"), label("xyz", "@en"), *content("a"))["len"] == [integer(3)]
    assert found(*content("abcdef", f"{URI}/node/1"), *content("wxyz", f"{URI}/node/2"))["len"] == [
        integer(4)
    ]
    # Characters as written, not the escapes of the line, and not UTF-16 units or bytes.
    assert found(label('a"\n\\\U0001f5bc'))["len"] == [integer(5)]


def test_a_record_without_text_has_no_words_and_no_length() -> None:
    assert found() == {}
    assert found(f"<{URI}> <{LABEL}> <https://x.test/label> .") == {}
    assert found(label("—… ?!")) == {"len": [integer(5)]}
    assert found(label("")) == {"len": [integer(0)]}


def test_escapes_are_read_before_folding() -> None:
    assert words(label("one\ttwo\nthree\\four")) == ["four", "one", "three", "two"]
    assert words(label("o\u0000ne")) == ["ne", "o"]


def test_no_more_than_the_words_of_a_record_are_kept_the_labels_first() -> None:
    ours = [f"z{i:05d}" for i in range(3_000)]
    others = [f"a{i:05d}" for i in range(6_000)]
    kept = words(label(" ".join(ours)), *content(" ".join(others)))
    assert len(kept) == MAX_RECORD_WORDS == 5_000
    assert kept == others[:2_000] + ours


def test_a_name_of_a_megabyte() -> None:
    name = "word" * 250_000
    assert found(label(name)) == {
        "word": [f'"{name[:MAX_WORD_CHARS]}"'],
        "len": [integer(MAX_LENGTH)],
    }


# -- 4: one class, and only IRIs ----------------------------------------------------------------


def test_one_class_the_first_in_string_order() -> None:
    # Compared as IRIs: with the brackets, "<a-b>" would sort before "<a>".
    classes = ["https://x.test/a", "https://x.test/a-b", "https://x.test/b"]
    lines = [f"<{URI}> <{TYPE}> <{c}> ." for c in classes]
    for _ in range(5):
        random.Random(1).shuffle(lines)
        assert search_triples(URI, lines) == [f"<{URI}> <{SEARCH_NS}record> <{classes[0]}> ."]


def test_no_type_gives_nothing() -> None:
    lines = [label("A label"), *content("A name"), f"<{NAME}> <{TYPE}> <{OBJECT}> ."]
    assert search_triples(URI, lines) == []
    assert search_triples(URI, [*lines, f"<{URI}> <{TYPE}> {literal('a literal')} ."]) == []
    assert search_triples(URI, []) == []


@pytest.mark.parametrize("facet", REFERENCE_FACETS)
def test_literal_values_are_left_out(facet: str) -> None:
    for path in REFERENCE_FACETS[facet]:
        lines = path_lines(path, literal("painting"), "a")
        assert found(*lines) == {}
        assert found(*lines, *path_lines(path, "<https://x.test/o>", "b")) == {
            facet: ["<https://x.test/o>"]
        }


# -- the canonical lines, not their index form --------------------------------------------------


def test_the_triples_are_those_of_the_canonical_lines_not_of_the_index_form() -> None:
    """An identifier typed as an integer keeps its digits as written (``007`` is not ``7``); the
    index form of the lines writes some numbers in another way (ADR-0069)."""
    typed = f"^^<{XSD}integer>"
    big = str(QLEVER_INT_MAX + 1)
    lines = [TYPED, *content(f"+{big}", f"{URI}/node/1", typed), *content("007", NAME, typed)]
    assert set(index_lines(check_lines(lines))) != set(lines)
    objects = found(*lines)
    assert objects == {"word": ['"007"', f'"{big}"'], "len": [integer(3)]}


# -- 5: total, canonical, a function of the set --------------------------------------------------

IRIS = st.sampled_from([URI, NAME, f"{URI}/node/2", "https://x.test/o", OBJECT])
PREDICATES = st.sampled_from(
    sorted(
        {TYPE, LABEL, f"{CRM}P190_has_symbolic_content", f"{CRM}P1_is_identified_by"}
        | {f"{CRM}P138i_has_representation", "https://x.test/p"}
        | {
            f"{CRM}{step.removeprefix('crm:')}"
            for path in (*sum(REFERENCE_FACETS.values(), ()), *BEGIN_PATHS, *END_PATHS)
            for step in path.split("/")
        }
    )
)
TEXTS = st.one_of(
    st.text(max_size=20),
    st.from_regex(r"-?[0-9]{1,12}(-[0-9]{2})?", fullmatch=True),
    st.sampled_from(["1642-01-01T00:00:00Z", '"', "\\", "\\u0041", "\U0001f5bc", " ."]),
)
SUFFIXES = st.sampled_from(["", "@en", "@pt-br", f"^^<{XSD}dateTime>", f"^^<{XSD}integer>"])


@st.composite
def canonical_line(draw: st.DrawFn) -> str:
    end = draw(
        st.one_of(IRIS.map(lambda iri: f"<{iri}>"), st.builds(literal, TEXTS, SUFFIXES)),
    )
    return f"<{draw(IRIS)}> <{draw(PREDICATES)}> {end} ."


@given(
    lines=st.lists(canonical_line().filter(is_canonical_line), max_size=30),
    typed=st.booleans(),
    seed=st.integers(),
)
def test_search_triples_never_raise_and_are_canonical(
    lines: list[str], typed: bool, seed: int
) -> None:
    lines = [*lines, TYPED] if typed else lines
    triples = search_triples(URI, lines)
    assert check_lines(triples) == triples
    assert triples == sorted(set(triples))
    assert len([t for t in triples if f"<{SEARCH_NS}record>" in t]) == bool(triples)
    again = [*lines, *lines]
    random.Random(seed).shuffle(again)
    assert search_triples(URI, again) == triples
    assert index_lines(triples) == triples  # no search triple changes in its index form


def test_the_version_line() -> None:
    assert check_lines([VERSION_LINE]) == [VERSION_LINE]
    assert VERSION_LINE == (
        f'<urn:lae:search> <urn:lae:search:version> "{SEARCH_FORM}.{FOLD_VERSION}" .'
    )
    assert in_search_graph(VERSION_LINE).endswith(" <urn:graph:search> .")
