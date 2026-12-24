"""A QLever made of a ``pyoxigraph.Store`` for the search endpoints, and a small set of records
whose searches Python answers too (contract 2.20d §7, tests 18 to 26 and 32).

``Sample`` is a published record as its canonical lines and as plain values; ``expected_page``,
``expected_total`` and ``expected_facet`` say by evaluating the values what a search finds, without
SPARQL. ``searches`` lists every combination tested; ``compare`` asks them of any index.

``StoreQLever`` is the application's outgoing network: it answers queries at ``QLEVER_URL`` from
its store in QLever's result format, records them, and does what ``before`` says first (fail, or
take long).
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx
import pyoxigraph

from lae.autocomplete.fold import fold_words
from lae.rdf.canonical import XSD, escape_literal
from lae.rdf.search_form import SEARCH_NS, search_quads
from lae.search.index import (
    CLASS_FACET,
    FACET_LIMIT,
    FACET_ORDER,
    HAS_IIIF_FACET,
    MIN_PREFIX,
    SearchFilters,
    facet_query,
    page_query,
    search_words,
    total_query,
)
from tests.auth.conftest import Served, serve_app
from tests.search.conftest import AAT, QLEVER_URL
from tests.sync.conftest import current_store, solutions

CRM = "http://www.cidoc-crm.org/cidoc-crm/"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
OBJECT = f"{CRM}E22_Human-Made_Object"
PERSON = f"{CRM}E21_Person"
TEXT = f"{CRM}E33_Linguistic_Object"
PAINTING, PRINT = f"{AAT}300033618", f"{AAT}300041273"
OIL, PAPER = f"{AAT}300015050", f"{AAT}300014109"
ENGLISH, DUTCH = f"{AAT}300388277", f"{AAT}300388256"
REMBRANDT = "https://data.test/id/01900000-0000-7000-8000-0000000000f1"
HALS = "https://data.test/id/01900000-0000-7000-8000-0000000000f2"

Rows = list[dict[str, Any]]
Ask = Callable[[str], Awaitable[Rows]]


@dataclass(frozen=True)
class Sample:
    """One published record."""

    number: int
    klass: str = OBJECT
    label: str | None = None
    names: tuple[str, ...] = ()
    classified_as: tuple[str, ...] = ()
    made_of: tuple[str, ...] = ()
    carried_out_by: tuple[str, ...] = ()
    language: tuple[str, ...] = ()
    image: bool = False
    begin: str | None = None
    end: str | None = None
    at: str | None = None
    """Its URI, if not the one of ``number``."""

    @property
    def uri(self) -> str:
        return self.at or f"https://data.test/id/01900000-0000-7000-8000-{self.number:012x}"

    @property
    def words(self) -> set[str]:
        return {w for text in (self.label or "", *self.names) for w in fold_words(text)}

    @property
    def length(self) -> int | None:
        if self.label is not None:
            return len(self.label)
        return min(map(len, self.names), default=None)

    def values(self, facet: str) -> set[str]:
        if facet == CLASS_FACET:
            return {self.klass}
        if facet == HAS_IIIF_FACET:
            return {"true"} if self.image else set()
        return set(getattr(self, facet))

    def lines(self) -> list[str]:
        """Its canonical lines, as an expander would write them."""
        root, made = f"<{self.uri}>", f"<{self.uri}/node/made>"
        span = f"<{self.uri}/node/span>"
        lines = [f"{root} <{RDF_TYPE}> <{self.klass}> ."]
        if self.label is not None:
            lines.append(f'{root} <{RDFS_LABEL}> "{escape_literal(self.label)}" .')
        for k, name in enumerate(self.names):
            node = f"<{self.uri}/node/name{k}>"
            lines += [
                f"{root} <{CRM}P1_is_identified_by> {node} .",
                f'{node} <{CRM}P190_has_symbolic_content> "{escape_literal(name)}" .',
            ]
        lines += [f"{root} <{CRM}P2_has_type> <{v}> ." for v in self.classified_as]
        lines += [f"{root} <{CRM}P45_consists_of> <{v}> ." for v in self.made_of]
        lines += [f"{root} <{CRM}P72_has_language> <{v}> ." for v in self.language]
        lines.append(f"{root} <{CRM}P108i_was_produced_by> {made} .")
        lines += [f"{made} <{CRM}P14_carried_out_by> <{v}> ." for v in self.carried_out_by]
        lines.append(f"{made} <{CRM}P4_has_time-span> {span} .")
        for predicate, year, rest in (
            ("P82a_begin_of_the_begin", self.begin, "-01-01T00:00:00Z"),
            ("P82b_end_of_the_end", self.end, "-12-31T23:59:59Z"),
        ):
            if year is not None:
                lines.append(f'{span} <{CRM}{predicate}> "{year}{rest}"^^<{XSD}dateTime> .')
        if self.image:
            lines.append(f"{root} <{CRM}P138i_has_representation> <{self.uri}/node/image> .")
        return lines


SAMPLES = (
    Sample(
        1, OBJECT, "The Night Watch", ("De Nachtwacht", "Schutters"), (PAINTING,), (OIL,),
        (REMBRANDT,), (), True, "1640", "1642",
    ),
    Sample(
        2, OBJECT, "Night watch", (), (PAINTING, PRINT), (OIL, PAPER), (REMBRANDT, HALS), (),
        True, "1650", "1660",
    ),
    Sample(3, OBJECT, "Night", ("Study for the Wall",), (PRINT,), (PAPER,), (HALS,), (), False,
           "1599", "1601"),
    Sample(4, OBJECT, "Warriors at night", (), (PAINTING,), (), (REMBRANDT,), (), False, "1700"),
    Sample(5, OBJECT, "Wax tablet", (), (), (OIL,), (), (ENGLISH,), False, "-0479", "-0400"),
    Sample(6, OBJECT, "Vase of the night", (), (PRINT,), (OIL,), (HALS,), (), True, None, "-0100"),
    Sample(7, PERSON, "Rembrandt van Rijn", ("Night Painter",), (), (), (), (), True),
    Sample(8, PERSON, "Frans Hals", (), (), (), (), (), False, "1582", "1666"),
    Sample(9, TEXT, "About the Night Watch", ("Über die Nacht-Wache",), (PRINT,), (PAPER,),
           (HALS,), (ENGLISH, DUTCH), False, "1900", "1901"),
    Sample(10, TEXT, "Night watch", ("A second one of this name",), (PAINTING,), (PAPER,),
           (REMBRANDT,), (DUTCH,), True, "1642", "1642"),
    Sample(11, TEXT, "Élégie nocturne", ("Night-song W",), (), (), (), (DUTCH,)),
    Sample(12, TEXT, None, ("Nightly watch of an unlabelled text", "watched"), (PRINT,), (), (),
           (ENGLISH,), False, "0000", "0001"),
    Sample(13, OBJECT, None, (), (PAINTING,), (OIL,), (REMBRANDT,), (), True, "1642", "1700"),
    Sample(14, OBJECT, "?!", ("Night",), (PAINTING,), (OIL,), (), (), False, "1500"),
)  # fmt: skip


def quads(samples: Iterable[Sample] = SAMPLES) -> list[str]:
    """The search triples of ``samples``, as an export writes them."""
    return [quad for sample in samples for quad in search_quads(sample.uri, sample.lines())]


# -- what a search finds, without SPARQL ---------------------------------------------------------


def has_words(sample: Sample, words: Sequence[str]) -> bool:
    for position, word in enumerate(words, 1):
        if position == len(words) and len(word) >= MIN_PREFIX:
            if not any(own.startswith(word) for own in sample.words):
                return False
        elif word not in sample.words:
            return False
    return True


def matches(sample: Sample, words: Sequence[str], filters: SearchFilters) -> bool:
    wanted = {CLASS_FACET: filters.classes}
    for name in ("classified_as", "made_of", "carried_out_by", "language"):
        wanted[name] = filters.references(name)
    return (
        has_words(sample, words)
        and all(not values or sample.values(name) & {*values} for name, values in wanted.items())
        and (not filters.has_iiif or sample.image)
        and (
            filters.date_to is None
            or (sample.begin is not None and int(sample.begin) <= filters.date_to)
        )
        and (
            filters.date_from is None
            or (sample.end is not None and int(sample.end) >= filters.date_from)
        )
    )


def expected_total(words: Sequence[str], filters: SearchFilters) -> int:
    return sum(matches(sample, words, filters) for sample in SAMPLES)


def expected_page(words: Sequence[str], filters: SearchFilters, page: int, size: int) -> list[str]:
    found = [sample for sample in SAMPLES if matches(sample, words, filters)]
    if words:
        found = sorted(found, key=lambda s: (s.length or 0, s.uri))
    else:
        found = sorted(found, key=lambda s: s.uri)
    return [sample.uri for sample in found[(page - 1) * size : page * size]]


def expected_facet(
    name: str, words: Sequence[str], filters: SearchFilters
) -> list[tuple[str, int]]:
    """``(value, count)``, most frequent first; ``[("true", 0)]`` when no record has an image."""
    counted: Counter[str] = Counter()
    if name == HAS_IIIF_FACET:
        counted["true"] = 0
    for sample in SAMPLES:
        if matches(sample, words, filters.without(name)):
            counted.update(sample.values(name))
    return sorted(counted.items(), key=lambda item: (-item[1], item[0]))[:FACET_LIMIT]


QUERIES = ("", "night", "Night WA", "watch night", "w", "zebra", "elegie noc")
CLASSES = ((), (OBJECT,), (OBJECT, TEXT))
TYPES = ((), (PAINTING,), (PAINTING, PRINT))
MATERIALS = ((), (OIL,), (OIL, PAPER))
AGENTS = ((), (REMBRANDT,))
LANGUAGES = ((), (ENGLISH, DUTCH))
DATES = ((None, None), (1642, None), (None, -100), (0, 1642))


def searches() -> Iterator[tuple[str, SearchFilters]]:
    """Every combination of the words and the filter values above."""
    for q, classes, types, materials, agents, languages, image, (first, last) in itertools.product(
        QUERIES, CLASSES, TYPES, MATERIALS, AGENTS, LANGUAGES, (False, True), DATES
    ):
        yield (
            q,
            SearchFilters(
                classes, types, materials, agents, languages, image, date_from=first, date_to=last
            ),
        )


async def compare(ask: Ask, chosen: Iterable[tuple[str, SearchFilters]]) -> tuple[int, int]:
    """Assert that ``ask`` answers each search as Python does: page, total, order and every
    facet. How many searches were compared, and how many of them found something."""
    size = 3
    compared = found = 0
    for q, filters in chosen:
        words = search_words(q)
        case = (q, filters)
        [total] = await ask(total_query(words, filters))
        assert total == {"total": expected_total(words, filters)}, case
        for page in (1, 2):
            rows = await ask(page_query(words, filters, page, size))
            assert [row["s"] for row in rows] == expected_page(words, filters, page, size), case
        for name in FACET_ORDER:
            rows = await ask(facet_query(name, words, filters))
            values = [(row.get("facet", "true"), row["count"]) for row in rows]
            assert values == expected_facet(name, words, filters), (name, *case)
        compared += 1
        found += bool(total["total"])
    return compared, found


# -- QLever over a store -------------------------------------------------------------------------


def query_kind(sparql: str) -> str:
    """``version``, ``page``, ``total``, or the name of the facet a query counts."""
    if f"{SEARCH_NS}version" in sparql:
        return "version"
    if "AS ?total)" in sparql:
        return "total"
    if "AS ?count)" in sparql:
        match = re.search(r"\?s ix:(\w+) \?facet", sparql)
        if match is None:
            return HAS_IIIF_FACET
        return CLASS_FACET if match[1] == "record" else match[1]
    return "page"


def cell(term: Any) -> str | None:
    """A term as a cell of ``application/qlever-results+json``."""
    if term is None:
        return None
    if isinstance(term, pyoxigraph.Literal):
        plain = term.datatype.value == f"{XSD}string"
        return f'"{term.value}"' if plain else f'"{term.value}"^^<{term.datatype.value}>'
    return f"<{term.value}>"


Before = Callable[[str, str], Awaitable[httpx.Response | None]]
"""``await before(kind, sparql)``: an answer instead of the store's, or ``None``."""


@dataclass
class StoreQLever(httpx.AsyncBaseTransport):
    """See the module docstring."""

    store: pyoxigraph.Store = field(default_factory=current_store)
    others: httpx.AsyncBaseTransport | None = None
    before: Before | None = None
    asked: list[tuple[str, str]] = field(default_factory=list)
    """``(kind, sparql)`` of each query that arrived."""
    forms: list[dict[str, list[str]]] = field(default_factory=list)

    def kinds(self) -> list[str]:
        """The kinds of the queries that arrived, without the version's."""
        return [kind for kind, _ in self.asked if kind != "version"]

    def text(self, kind: str) -> str:
        """The last query of ``kind``."""
        return next(sparql for asked, sparql in reversed(self.asked) if asked == kind)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if not str(request.url).startswith(QLEVER_URL):
            if self.others is None:
                return httpx.Response(404)
            return await self.others.handle_async_request(request)
        form = parse_qs((await request.aread()).decode())
        sparql = form["query"][0]
        kind = query_kind(sparql)
        self.forms.append(form)
        self.asked.append((kind, sparql))
        if self.before is not None and (answer := await self.before(kind, sparql)) is not None:
            return answer
        found = solutions(self.store, sparql)
        names = [variable.value for variable in found.variables]
        rows = [[cell(solution[name]) for name in names] for solution in found]
        selected = [f"?{name}" for name in names]
        return httpx.Response(200, json={"status": "OK", "selected": selected, "res": rows})


def sample_store(samples: Iterable[Sample] = SAMPLES) -> pyoxigraph.Store:
    """An index of ``samples``: their own triples and their search triples."""
    kept = list(samples)
    store = current_store(line for sample in kept for line in sample.lines())
    text = "".join(f"{quad}\n" for quad in quads(kept))
    store.load(input=text.encode(), format=pyoxigraph.RdfFormat.N_QUADS)
    return store


@asynccontextmanager
async def serve_search(
    db_url: str, qlever: StoreQLever | None, **overrides: Any
) -> AsyncIterator[Served]:
    """The application with ``qlever`` as its QLever (``None``: none is configured)."""
    async with serve_app(
        db_url,
        http_transport=qlever or StoreQLever(),
        qlever_url=QLEVER_URL if qlever is not None else None,
        **overrides,
    ) as running:
        yield running
