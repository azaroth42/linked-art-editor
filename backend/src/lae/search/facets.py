"""Faceted search over published records: ``GET /api/search`` (Phase 2 Step 2.7; spec §6.1).

``search(q, filters, page)`` answers one page of published records matching a text query and
filters, with a count for every value of every facet. QLever does the matching and the counting;
Postgres hydrates the page (record ids, labels in the caller's locale chain) and contributes the
draft/QA status facet.

**What is searched.** The subjects ``?s`` of an ``rdf:type`` triple of a record class
(``RECORD_TYPES``) in QLever's default graph, where every published record lives (sidecar
entities such as AAT terms are in named graphs), and whose IRI is not an internal or derived node
IRI (``/node/<uuid>``). References carry no ``rdf:type`` in the index (``lae.rdf.expand``), so
these are exactly the published records.

**Text.** ``q`` is split into words as QLever's text index splits literals (runs of letters and
digits, lower case; ``lae.search.autocomplete.query_words``). A record matches when one of its
texts, its ``rdfs:label`` or the ``content`` of something it is ``identified_by`` (names and
identifiers), has every word: ``?text ql:has-word "w"`` for each word but the last (the per-word
pattern of LUX's ``qleverlux/query/text.py``, without its ``<scope>Words`` views, which are LUX
index-time artifacts), and the last word as a prefix through the text index
(``?ctx ql:contains-entity ?text ; ql:contains-word "w*"``). A last word of one character is
matched whole instead. With words, results come best first: the shortest matching text, then by
URI; without, by URI. Like autocomplete's QLever half, this sees only what the index was built
from (Spike S1): a record published since the last build is found by its other words only once
the index is rebuilt (Step 2.18).

**Filters** (all must hold; the values of one filter are alternatives):

- ``classes``: the record's class (``rdf:type``);
- ``classified_as``, ``made_of``, ``language``: the record's own ``crm:P2_has_type``,
  ``crm:P45_consists_of``, ``crm:P72_has_language``;
- ``carried_out_by``: an agent who carried out the record itself (an activity) or its production
  or creation, or a part of either (``REFERENCE_FACETS``);
- ``has_iiif``: the record has a ``representation`` (``crm:P138i_has_representation``);
- ``date_from`` / ``date_to`` (years, inclusive): the record's span overlaps the range. Its start
  is the ``begin_of_the_begin`` of its own time-span or that of its production, creation, birth or
  formation (``BEGIN_PATHS``), its end the ``end_of_the_end`` of its own time-span or that of its
  production, creation, death or dissolution (``END_PATHS``). ``date_to`` needs a start no later
  than the end of that year, ``date_from`` an end no earlier than its first instant; a record
  without one is left out by that bound.

**Facet counts** follow LUX's ``translate_facet`` (``qleverlux/query/translator.py``): a
``SELECT DISTINCT ?s`` sub-query of the matching records, joined to the facet's path, then
``GROUP BY ?facet`` with ``COUNT(DISTINCT ?s)``. Each facet is counted with every filter except
its own, so the other values of a checkbox group keep their counts once one is ticked
(multi-select faceting); a facet with no value ticked therefore counts the results themselves.
At most ``FACET_LIMIT`` values per facet, most frequent first. ``has_iiif`` has one value,
``true``.

**Status** (signed-in callers only; never for anonymous ones, conventions §9): ``draft`` (the
record has a live draft, ``crdt_drafts``) and ``qa`` (it has an open or claimed ``qa_findings``
row). It comes from Postgres and is applied to the QLever page afterwards: its counts are those of
the page, and a status filter leaves out rows of the page instead of fetching more.

**Caching.** Answers to anonymous requests are cached per query text with the LRU pattern of
LUX's ``qleverlux/clients/qlever.py`` (successful answers only, ``CACHE_SIZE`` entries), for at
most ``CACHE_TTL_S`` seconds so that a publish shows within a minute. Signed-in requests always
ask QLever: an editor reads straight after a publish (Phase 1 guide, Common Mistakes).

Every value reaches SPARQL through ``iri()`` or ``string_literal()`` (``lae/sparql/README.md``);
the query shapes are built with the vendored builder.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Annotated, Any, Final
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.deps import locale_chain
from lae.api.errors import ApiError
from lae.api.records import RECORD_TYPES
from lae.app import get_app_settings, get_http_client
from lae.auth import CurrentUser, optional_user
from lae.auth.errors import NOT_AUTHENTICATED
from lae.db.models import CrdtDraft, QaFinding, QaFindingStatus
from lae.db.session import get_session, release_connection
from lae.labels.transclude import resolve_labels
from lae.logging import bind_log_context, get_logger
from lae.search.autocomplete import (
    INDEX_UNAVAILABLE,
    MAX_QUERY_LENGTH,
    NODE_IRI_PATTERN,
    QUERY_LENGTH,
    UNKNOWN_TYPE,
    active_record_ids,
    class_iris,
    normalize_query,
    qlever_client,
    query_words,
)
from lae.settings import Settings
from lae.sparql import (
    Filter,
    GraphPattern,
    GroupBy,
    OrderBy,
    Prefix,
    SelectQuery,
    Triple,
    Values,
    iri,
    string_literal,
)
from lae.sync.qlever_client import QLeverClient, QLeverError
from lae.vocab.usage import DEFAULT_GRAPH

PAGE_SIZE: Final = 20
"""Results per page."""

MAX_PAGE: Final = 500
"""Highest page number accepted (10,000 results deep)."""

MAX_WORDS: Final = 8
"""Words of ``q`` used; the rest are ignored."""

MIN_PREFIX: Final = 2
"""A last word shorter than this is matched whole rather than as a prefix."""

FACET_LIMIT: Final = 50
"""Values listed per facet, most frequent first."""

CACHE_SIZE: Final = 500
"""Query texts whose answers are kept for anonymous requests (LUX's ``alru_cache(maxsize=500)``)."""

CACHE_TTL_S: Final = 60.0
"""Seconds an answer is kept for anonymous requests."""

BAD_FACET_VALUE: Final = "LAE-SEARCH-004"
"""422: a filter value cannot be used (params ``facet``, ``value``)."""

FACET_CODES: Final = (BAD_FACET_VALUE,)
"""Codes this router emits besides autocomplete's (English text in ``errors.json``)."""

CLASS_FACET: Final = "class"
HAS_IIIF_FACET: Final = "has_iiif"
STATUS_FACET: Final = "status"
DRAFT_STATUS: Final = "draft"
QA_STATUS: Final = "qa"
STATUSES: Final = (DRAFT_STATUS, QA_STATUS)
"""Values of the status facet, in display order."""

OPEN_QA: Final = (QaFindingStatus.OPEN.value, QaFindingStatus.CLAIMED.value)
"""``qa_findings.status`` values that count as an open finding."""

REFERENCE_FACETS: Final[Mapping[str, tuple[str, ...]]] = {
    "classified_as": ("crm:P2_has_type",),
    "made_of": ("crm:P45_consists_of",),
    "carried_out_by": (
        "crm:P14_carried_out_by",
        "crm:P108i_was_produced_by/crm:P14_carried_out_by",
        "crm:P108i_was_produced_by/crm:P9_consists_of/crm:P14_carried_out_by",
        "crm:P94i_was_created_by/crm:P14_carried_out_by",
        "crm:P94i_was_created_by/crm:P9_consists_of/crm:P14_carried_out_by",
    ),
    "language": ("crm:P72_has_language",),
}
"""Facets whose values are the IRIs at the end of one of the property paths, from the record."""

FACET_ORDER: Final = (CLASS_FACET, *REFERENCE_FACETS, HAS_IIIF_FACET)
"""The QLever facets, in the order they are answered."""

REPRESENTATION: Final = "crm:P138i_has_representation"

BEGIN_PATHS: Final = (
    "crm:P4_has_time-span/crm:P82a_begin_of_the_begin",
    "crm:P108i_was_produced_by/crm:P4_has_time-span/crm:P82a_begin_of_the_begin",
    "crm:P94i_was_created_by/crm:P4_has_time-span/crm:P82a_begin_of_the_begin",
    "crm:P98i_was_born/crm:P4_has_time-span/crm:P82a_begin_of_the_begin",
    "crm:P95i_was_formed_by/crm:P4_has_time-span/crm:P82a_begin_of_the_begin",
)
END_PATHS: Final = (
    "crm:P4_has_time-span/crm:P82b_end_of_the_end",
    "crm:P108i_was_produced_by/crm:P4_has_time-span/crm:P82b_end_of_the_end",
    "crm:P94i_was_created_by/crm:P4_has_time-span/crm:P82b_end_of_the_end",
    "crm:P100i_died_in/crm:P4_has_time-span/crm:P82b_end_of_the_end",
    "crm:P99i_was_dissolved_by/crm:P4_has_time-span/crm:P82b_end_of_the_end",
)

XSD_DATE_TIME: Final = "http://www.w3.org/2001/XMLSchema#dateTime"
MIN_YEAR: Final = -9999
MAX_YEAR: Final = 9999

PREFIXES: Final = (
    Prefix("rdf", "http://www.w3.org/1999/02/22-rdf-syntax-ns#"),
    Prefix("rdfs", "http://www.w3.org/2000/01/rdf-schema#"),
    Prefix("crm", "http://www.cidoc-crm.org/cidoc-crm/"),
    Prefix("ql", "http://qlever.cs.uni-freiburg.de/builtin-functions/"),
)

logger = get_logger(__name__)

router = APIRouter(prefix="/api/search", tags=["search"])


# --- the answer ---------------------------------------------------------------------------------


class SearchHit(BaseModel):
    """One published record in a page of ``GET /api/search``."""

    uri: str
    """The record's URI."""

    id: UUID | None
    """Its ``records.id`` (open it at ``/edit/{id}``); ``None`` if no active record has the URI
    (deleted or merged since the index was updated)."""

    type: str
    """Its Linked Art class, e.g. ``HumanMadeObject``."""

    label: str
    """Its label in the caller's locale chain (``entity_labels``), else its ``rdfs:label`` in the
    index, else its URI."""

    has_draft: bool | None = None
    """It has a live draft; ``None`` for an anonymous caller."""

    has_qa_findings: bool | None = None
    """It has an open or claimed QA finding; ``None`` for an anonymous caller."""


class FacetValue(BaseModel):
    """One value of a facet and how many records have it."""

    value: str
    """An IRI; a class name for ``class``; ``true`` for ``has_iiif``; a status name for
    ``status``."""

    label: str | None
    """The IRI's label in the caller's locale chain, if it has an ``entity_labels`` row."""

    count: int
    selected: bool
    """The value is one of the request's filters."""


class Facet(BaseModel):
    """One facet: its values, most frequent first."""

    name: str
    """``class``, ``classified_as``, ``made_of``, ``carried_out_by``, ``language``,
    ``has_iiif`` or ``status``."""

    values: list[FacetValue]
    page_only: bool = False
    """The counts are of the page shown, not of every result (``status``)."""


class SearchResult(BaseModel):
    """Answer of ``GET /api/search``."""

    q: str
    """The text query, normalized."""

    page: int
    page_size: int
    total: int
    """Records matching the text and the QLever filters (before any status filter)."""

    results: list[SearchHit]
    facets: list[Facet]


@dataclass(frozen=True, slots=True)
class SearchFilters:
    """What ``search`` filters by; IRIs and class names as given (checked by ``search``)."""

    classes: tuple[str, ...] = ()
    classified_as: tuple[str, ...] = ()
    made_of: tuple[str, ...] = ()
    carried_out_by: tuple[str, ...] = ()
    language: tuple[str, ...] = ()
    has_iiif: bool = False
    date_from: int | None = None
    date_to: int | None = None
    status: tuple[str, ...] = ()

    def references(self, name: str) -> tuple[str, ...]:
        """The values of the reference facet ``name``."""
        values: tuple[str, ...] = getattr(self, name)
        return values

    def without(self, name: str) -> SearchFilters:
        """These filters without facet ``name``'s own (to count that facet)."""
        if name == CLASS_FACET:
            return replace(self, classes=())
        if name == HAS_IIIF_FACET:
            return replace(self, has_iiif=False)
        if name in REFERENCE_FACETS:
            cleared: dict[str, Any] = {name: ()}
            return replace(self, **cleared)
        raise ValueError(f"no facet {name!r}")


# --- the cache ----------------------------------------------------------------------------------


@dataclass(slots=True)
class QueryCache:
    """Successful QLever answers by query text, least recently used out first, with an age limit.

    LUX's client memoizes with ``alru_cache(maxsize=500)``; this is the same idea as a plain
    mapping, so that it can be cleared, aged and kept per application.
    """

    maxsize: int = CACHE_SIZE
    ttl: float = CACHE_TTL_S
    clock: Any = time.monotonic
    _entries: OrderedDict[str, tuple[float, list[dict[str, Any]]]] = field(
        default_factory=OrderedDict
    )
    hits: int = 0
    misses: int = 0

    def get(self, key: str) -> list[dict[str, Any]] | None:
        """The rows kept for ``key``, if there are and they are young enough."""
        entry = self._entries.get(key)
        if entry is None or self.clock() - entry[0] > self.ttl:
            if entry is not None:
                del self._entries[key]
            self.misses += 1
            return None
        self._entries.move_to_end(key)
        self.hits += 1
        return entry[1]

    def put(self, key: str, rows: list[dict[str, Any]]) -> None:
        """Keep ``rows`` for ``key``, dropping the least recently used entry when full."""
        self._entries[key] = (self.clock(), rows)
        self._entries.move_to_end(key)
        while len(self._entries) > self.maxsize:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        """Forget everything."""
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


SEARCH_CACHE_STATE: Final = "search_query_cache"
"""``app.state`` attribute holding the application's ``QueryCache``."""


def get_search_cache(request: Request) -> QueryCache:
    """FastAPI dependency: the application's cache of anonymous search answers."""
    cache = getattr(request.app.state, SEARCH_CACHE_STATE, None)
    if not isinstance(cache, QueryCache):
        cache = QueryCache()
        setattr(request.app.state, SEARCH_CACHE_STATE, cache)
    return cache


async def run_query(
    client: QLeverClient, sparql: str, cache: QueryCache | None
) -> list[dict[str, Any]]:
    """Ask QLever, through ``cache`` if one is given (failures are never cached)."""
    if cache is None:
        return await client.query(sparql)
    key = f"{client.base_url}\n{sparql}"
    rows = cache.get(key)
    if rows is None:
        rows = await client.query(sparql)
        cache.put(key, rows)
    return rows


# --- SPARQL -------------------------------------------------------------------------------------


def year_start(year: int) -> str:
    """The first instant of ``year`` as an ``xsd:dateTime`` literal (``-0479-01-01T00:00:00Z``)."""
    return _date_time(year, "01-01T00:00:00Z")


def year_end(year: int) -> str:
    """The last second of ``year`` as an ``xsd:dateTime`` literal."""
    return _date_time(year, "12-31T23:59:59Z")


def _date_time(year: int, rest: str) -> str:
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise ValueError(f"year {year} is out of range")
    lexical = f"{'-' if year < 0 else ''}{abs(year):04d}-{rest}"
    return f"{string_literal(lexical)}^^{iri(XSD_DATE_TIME)}"


def _paths(subject: str, paths: Sequence[str], obj: str) -> GraphPattern:
    """``subject`` reaches ``obj`` by one of ``paths``: a group, or a UNION of one group each."""
    if len(paths) == 1:
        return GraphPattern().add_triples(Triple(subject, paths[0], obj))
    group = GraphPattern()
    for index, path in enumerate(paths):
        group.add_nested_graph_pattern(
            GraphPattern(union=index > 0).add_triples(Triple(subject, path, obj))
        )
    return group


def _root(class_values: Iterable[str]) -> list[GraphPattern]:
    """``?s`` is a published record of one of ``class_values`` (class IRIs)."""
    in_default_graph = GraphPattern(graph_name=iri(DEFAULT_GRAPH)).add_triples(
        Triple("?s", "rdf:type", "?class")
    )
    in_default_graph.add_value(Values([iri(klass) for klass in sorted(class_values)], "?class"))
    return [in_default_graph]


def _text(words: Sequence[str]) -> GraphPattern:
    """``?s`` has a text (``?text``) with every one of ``words``, the last as a prefix."""
    pattern = GraphPattern()
    texts = GraphPattern()
    texts.add_nested_graph_pattern(GraphPattern().add_triples(Triple("?s", "rdfs:label", "?text")))
    texts.add_nested_graph_pattern(
        GraphPattern(union=True).add_triples(
            [
                Triple("?s", "crm:P1_is_identified_by", "?name"),
                Triple("?name", "crm:P190_has_symbolic_content", "?text"),
            ]
        )
    )
    pattern.add_nested_graph_pattern(texts)
    *whole, last = words
    if len(last) < MIN_PREFIX:
        whole, last = [*whole, last], ""
    for word in whole:
        pattern.add_triples(Triple("?text", "ql:has-word", string_literal(word)))
    if last:
        pattern.add_triples(
            [
                Triple("?ctx", "ql:contains-entity", "?text"),
                Triple("?ctx", "ql:contains-word", string_literal(f"{last}*")),
            ]
        )
    return pattern


def where_pattern(
    words: Sequence[str], filters: SearchFilters, all_classes: Iterable[str]
) -> GraphPattern:
    """The records matching ``words`` and ``filters`` (class IRIs in ``filters.classes``)."""
    where = GraphPattern()
    for part in _root(filters.classes or all_classes):
        where.add_nested_graph_pattern(part)
    where.add_filter(Filter(f"!REGEX(STR(?s), {string_literal(NODE_IRI_PATTERN)})"))
    if words:
        where.add_nested_graph_pattern(_text(words))
    for name, paths in REFERENCE_FACETS.items():
        values = filters.references(name)
        if values:
            variable = f"?f_{name}"
            group = _paths("?s", paths, variable)
            group.add_value(Values([iri(value) for value in sorted(values)], variable))
            where.add_nested_graph_pattern(group)
    if filters.has_iiif:
        where.add_triples(Triple("?s", REPRESENTATION, "?representation"))
    if filters.date_to is not None:
        group = _paths("?s", BEGIN_PATHS, "?begin")
        group.add_filter(Filter(f"?begin <= {year_end(filters.date_to)}"))
        where.add_nested_graph_pattern(group)
    if filters.date_from is not None:
        group = _paths("?s", END_PATHS, "?end")
        group.add_filter(Filter(f"?end >= {year_start(filters.date_from)}"))
        where.add_nested_graph_pattern(group)
    return where


def _select(*, distinct: bool = False, limit: int = 0, offset: int = 0) -> SelectQuery:
    return SelectQuery(distinct=distinct, limit=limit, offset=offset).add_prefixes(PREFIXES)


def build_page_query(
    words: Sequence[str],
    filters: SearchFilters,
    all_classes: Iterable[str],
    page: int,
    page_size: int = PAGE_SIZE,
) -> str:
    """One page of matching records: ``?s``, its ``?type`` (a class IRI) and a ``?label``."""
    where = where_pattern(words, filters, all_classes)
    where.add_nested_graph_pattern(
        GraphPattern(optional=True).add_triples(Triple("?s", "rdfs:label", "?label"))
    )
    query = _select(limit=page_size, offset=(page - 1) * page_size)
    query.add_variables(["?s", "(SAMPLE(?class) AS ?type)", "(SAMPLE(?label) AS ?lbl)"])
    if words:
        query.add_variables("(MIN(STRLEN(STR(?text))) AS ?rank)")
    query.set_where_pattern(where).add_group_by(GroupBy(["?s"]))
    if words:
        query.add_order_by(OrderBy(["?rank"]))
    query.add_order_by(OrderBy(["?s"]))
    return query.get_text()


def build_total_query(
    words: Sequence[str], filters: SearchFilters, all_classes: Iterable[str]
) -> str:
    """How many records match: ``?total``."""
    query = _select().add_variables("(COUNT(DISTINCT ?s) AS ?total)")
    return query.set_where_pattern(where_pattern(words, filters, all_classes)).get_text()


def _matching(words: Sequence[str], filters: SearchFilters, all_classes: Iterable[str]) -> Any:
    inner = SelectQuery(distinct=True).add_variables("?s")  # the outer query has the prefixes
    return inner.set_where_pattern(where_pattern(words, filters, all_classes))


def build_facet_query(
    name: str, words: Sequence[str], filters: SearchFilters, all_classes: Iterable[str]
) -> str:
    """Counts of facet ``name``'s values (``?facet``, ``?count``) over the records matching
    ``words`` and every filter but ``name``'s own: a ``SELECT DISTINCT ?s`` sub-query joined to
    the facet's path, grouped by ``?facet`` (LUX's ``translate_facet``)."""
    outer = GraphPattern().add_nested_select_query(
        _matching(words, filters.without(name), all_classes)
    )
    if name == HAS_IIIF_FACET:
        outer.add_triples(Triple("?s", REPRESENTATION, "?representation"))
        query = _select().add_variables("(COUNT(DISTINCT ?s) AS ?count)")
        return query.set_where_pattern(outer).get_text()
    if name == CLASS_FACET:
        typed = GraphPattern(graph_name=iri(DEFAULT_GRAPH)).add_triples(
            Triple("?s", "rdf:type", "?facet")
        )
        typed.add_value(Values([iri(klass) for klass in sorted(all_classes)], "?facet"))
        outer.add_nested_graph_pattern(typed)
    else:
        outer.add_nested_graph_pattern(_paths("?s", REFERENCE_FACETS[name], "?facet"))
        outer.add_filter(Filter("isIRI(?facet)"))
    query = _select(limit=FACET_LIMIT).add_variables(["?facet", "(COUNT(DISTINCT ?s) AS ?count)"])
    query.set_where_pattern(outer).add_group_by(GroupBy(["?facet"]))
    query.add_order_by(OrderBy(["?count"], descending=True)).add_order_by(OrderBy(["?facet"]))
    return query.get_text()


# --- validation ---------------------------------------------------------------------------------


def checked_filters(filters: SearchFilters, context_version: int) -> SearchFilters:
    """``filters`` with class names turned into class IRIs; 422 for a value that cannot be used."""
    by_name = class_iris(context_version)
    classes = []
    for name in dict.fromkeys(filters.classes):
        if name not in RECORD_TYPES or name not in by_name:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                UNKNOWN_TYPE,
                {"type": name, "allowed": sorted(RECORD_TYPES)},
            )
        classes.append(by_name[name])
    for name in REFERENCE_FACETS:
        for value in filters.references(name):
            try:
                iri(value)
            except ValueError:
                raise ApiError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    BAD_FACET_VALUE,
                    {"facet": name, "value": value},
                ) from None
    for value in filters.status:
        if value not in STATUSES:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                BAD_FACET_VALUE,
                {"facet": STATUS_FACET, "value": value},
            )
    for name, year in (("date_from", filters.date_from), ("date_to", filters.date_to)):
        if year is not None and not MIN_YEAR <= year <= MAX_YEAR:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                BAD_FACET_VALUE,
                {"facet": name, "value": str(year)},
            )
    deduplicated: dict[str, Any] = {
        name: tuple(dict.fromkeys(filters.references(name))) for name in REFERENCE_FACETS
    }
    return replace(filters, classes=tuple(classes), **deduplicated)


def search_words(q: str) -> list[str]:
    """The words of ``q`` QLever is asked for: each once, at most ``MAX_WORDS``."""
    return list(dict.fromkeys(query_words(q)))[:MAX_WORDS]


# --- Postgres -----------------------------------------------------------------------------------


async def record_statuses(session: AsyncSession, ids: Sequence[UUID]) -> dict[UUID, set[str]]:
    """The statuses (``draft``, ``qa``) of each of ``ids`` that has one."""
    found: dict[UUID, set[str]] = {}
    if not ids:
        return found
    for record_id in await session.scalars(
        select(CrdtDraft.record_id).where(CrdtDraft.record_id.in_(ids))
    ):
        found.setdefault(record_id, set()).add(DRAFT_STATUS)
    for record_id in await session.scalars(
        select(QaFinding.record_id)
        .where(QaFinding.record_id.in_(ids), QaFinding.status.in_(OPEN_QA))
        .distinct()
    ):
        found.setdefault(record_id, set()).add(QA_STATUS)
    return found


# --- search -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Answers:
    page: list[dict[str, Any]]
    total: int
    facets: dict[str, list[dict[str, Any]]]


async def _ask(
    client: QLeverClient,
    words: Sequence[str],
    filters: SearchFilters,
    all_classes: Sequence[str],
    page: int,
    cache: QueryCache | None,
) -> _Answers:
    queries = [
        build_page_query(words, filters, all_classes, page),
        build_total_query(words, filters, all_classes),
        *(build_facet_query(name, words, filters, all_classes) for name in FACET_ORDER),
    ]
    page_rows, total_rows, *facet_rows = await asyncio.gather(
        *(run_query(client, sparql, cache) for sparql in queries)
    )
    total = total_rows[0].get("total") if total_rows else 0
    return _Answers(
        page_rows,
        total if isinstance(total, int) else 0,
        dict(zip(FACET_ORDER, facet_rows, strict=True)),
    )


def _facet(
    name: str,
    rows: Iterable[Mapping[str, Any]],
    selected: Iterable[str],
    labels: Mapping[str, str],
    class_names: Mapping[str, str],
) -> Facet:
    chosen = set(selected)
    values = []
    for row in rows:
        count = row.get("count")
        if not isinstance(count, int) or count <= 0:
            continue
        if name == HAS_IIIF_FACET:
            values.append(FacetValue(value="true", label=None, count=count, selected=bool(chosen)))
            continue
        value = row.get("facet")
        if not isinstance(value, str):
            continue
        if name == CLASS_FACET:
            klass = class_names.get(value)
            if klass is not None:
                values.append(
                    FacetValue(value=klass, label=None, count=count, selected=klass in chosen)
                )
            continue
        values.append(
            FacetValue(value=value, label=labels.get(value), count=count, selected=value in chosen)
        )
    return Facet(name=name, values=values)


async def search(
    q: str,
    filters: SearchFilters,
    page: int,
    *,
    client: QLeverClient,
    session: AsyncSession,
    chain: Sequence[str],
    context_version: int,
    cache: QueryCache | None = None,
    with_status: bool = False,
) -> SearchResult:
    """One page of published records matching ``q`` and ``filters``, with facet counts.

    See the module docstring. ``filters`` names classes (``HumanMadeObject``); a value that cannot
    be used raises ``ApiError`` 422 (``LAE-SEARCH-002``, ``LAE-SEARCH-004``). ``cache`` is given
    only for anonymous requests; ``with_status`` only for signed-in ones. Raises ``QLeverError``
    when QLever fails.
    """
    q = normalize_query(q)
    checked = checked_filters(filters, context_version)
    by_name = class_iris(context_version)
    class_names = {klass: name for name, klass in by_name.items() if name in RECORD_TYPES}
    all_classes = sorted(class_names)
    words = search_words(q)
    if q and not words:
        answers = _Answers([], 0, {})
    else:
        answers = await _ask(client, words, checked, all_classes, page, cache)

    uris = [row["s"] for row in answers.page if isinstance(row.get("s"), str)]
    facet_uris = {
        row["facet"]
        for name in REFERENCE_FACETS
        for row in answers.facets.get(name, [])
        if isinstance(row.get("facet"), str)
    }
    labels = await resolve_labels({*uris, *facet_uris}, chain, session)
    ids = await active_record_ids(session, uris)
    statuses = await record_statuses(session, list(ids.values())) if with_status else {}

    hits = []
    for row in answers.page:
        uri = row.get("s")
        if not isinstance(uri, str):
            continue
        record_id = ids.get(uri)
        found = statuses.get(record_id, set()) if record_id is not None else set()
        fallback = row.get("lbl")
        hits.append(
            SearchHit(
                uri=uri,
                id=record_id,
                type=class_names.get(row.get("type") or "", ""),
                label=labels.get(uri) or (fallback if isinstance(fallback, str) else uri),
                has_draft=DRAFT_STATUS in found if with_status else None,
                has_qa_findings=QA_STATUS in found if with_status else None,
            )
        )

    facets = [
        _facet(CLASS_FACET, answers.facets.get(CLASS_FACET, []), filters.classes, {}, class_names)
    ]
    for name in REFERENCE_FACETS:
        rows = answers.facets.get(name, [])
        facets.append(_facet(name, rows, checked.references(name), labels, class_names))
    facets.append(
        _facet(
            HAS_IIIF_FACET,
            answers.facets.get(HAS_IIIF_FACET, []),
            ["true"] if checked.has_iiif else [],
            {},
            class_names,
        )
    )
    if with_status:
        counts = {value: sum(1 for hit in hits if _has_status(hit, value)) for value in STATUSES}
        facets.append(
            Facet(
                name=STATUS_FACET,
                values=[
                    FacetValue(
                        value=value,
                        label=None,
                        count=counts[value],
                        selected=value in checked.status,
                    )
                    for value in STATUSES
                ],
                page_only=True,
            )
        )
        if checked.status:
            hits = [hit for hit in hits if any(_has_status(hit, value) for value in checked.status)]

    return SearchResult(
        q=q,
        page=page,
        page_size=PAGE_SIZE,
        total=answers.total,
        results=hits,
        facets=facets,
    )


def _has_status(hit: SearchHit, value: str) -> bool:
    return bool(hit.has_draft) if value == DRAFT_STATUS else bool(hit.has_qa_findings)


# --- the endpoint -------------------------------------------------------------------------------


@router.get(
    "",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "LAE-AUTH-002 (facet.status, anonymous)"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "LAE-SEARCH-001, LAE-SEARCH-002, LAE-SEARCH-004"
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-SEARCH-003"},
    },
)
async def search_records(
    user: Annotated[CurrentUser | None, Depends(optional_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    http_client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    chain: Annotated[list[str], Depends(locale_chain)],
    cache: Annotated[QueryCache, Depends(get_search_cache)],
    q: Annotated[str, Query(description="Words to find; the last one is a prefix.")] = "",
    classes: Annotated[
        list[str], Query(alias="class", description="Record classes (any of them).")
    ] = [],  # noqa: B006 - FastAPI copies the default
    classified_as: Annotated[
        list[str], Query(alias="facet.classified_as", description="Type IRIs (any of them).")
    ] = [],  # noqa: B006
    made_of: Annotated[
        list[str], Query(alias="facet.made_of", description="Material IRIs (any of them).")
    ] = [],  # noqa: B006
    carried_out_by: Annotated[
        list[str], Query(alias="facet.carried_out_by", description="Agent IRIs (any of them).")
    ] = [],  # noqa: B006
    language: Annotated[
        list[str], Query(alias="facet.language", description="Language IRIs (any of them).")
    ] = [],  # noqa: B006
    has_iiif: Annotated[
        bool, Query(alias="facet.has_iiif", description="Only records with a representation.")
    ] = False,
    date_from: Annotated[
        int | None, Query(alias="facet.date_from", description="First year (inclusive).")
    ] = None,
    date_to: Annotated[
        int | None, Query(alias="facet.date_to", description="Last year (inclusive).")
    ] = None,
    statuses: Annotated[
        list[str],
        Query(alias="facet.status", description="draft, qa (signed-in callers; this page only)."),
    ] = [],  # noqa: B006
    page: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 1,
) -> SearchResult:
    """Published records matching ``q`` and the filters, a page at a time, with facet counts.

    Anyone may search; anonymous answers are cached for a minute and have no status facet, and
    ``facet.status`` needs a signed-in caller (401 ``LAE-AUTH-002``). See ``lae.search.facets``.
    """
    started = time.perf_counter()
    if user is not None:
        bind_log_context(user_id=user.id)
    elif statuses:
        raise ApiError(status.HTTP_401_UNAUTHORIZED, NOT_AUTHENTICATED)
    if len(normalize_query(q)) > MAX_QUERY_LENGTH:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            QUERY_LENGTH,
            {"min_length": 0, "max_length": MAX_QUERY_LENGTH},
        )
    filters = SearchFilters(
        classes=tuple(classes),
        classified_as=tuple(classified_as),
        made_of=tuple(made_of),
        carried_out_by=tuple(carried_out_by),
        language=tuple(language),
        has_iiif=has_iiif,
        date_from=date_from,
        date_to=date_to,
        status=tuple(statuses),
    )
    client = await qlever_client(session, settings, http_client)
    if client is None:
        checked_filters(filters, settings.context_version)
        raise ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, INDEX_UNAVAILABLE)
    await release_connection(session)  # not held while QLever works (issue #303)
    try:
        result = await search(
            q,
            filters,
            page,
            client=client,
            session=session,
            chain=chain,
            context_version=settings.context_version,
            cache=cache if user is None else None,
            with_status=user is not None,
        )
    except QLeverError as error:
        logger.warning("search_index_unavailable", error=str(error)[:500])
        raise ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, INDEX_UNAVAILABLE) from error
    logger.debug(
        "search",
        q_length=len(result.q),
        page=page,
        total=result.total,
        results=len(result.results),
        anonymous=user is None,
        ms=round((time.perf_counter() - started) * 1000, 1),
    )
    return result
