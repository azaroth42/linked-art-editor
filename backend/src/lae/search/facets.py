"""Faceted search over published records: ``GET /api/search`` and ``GET /api/search/facets``
(Phase 2 Step 2.7; redesigned by ADR-0074, contract 2.20d §2.6 to §2.8).

**Two requests.** ``/api/search`` answers one page of the published records that match a text
query and filters, and how many there are; ``/api/search/facets`` counts, for the same search,
every value of every facet. The page never waits for a count. QLever does the matching and the
counting, over the search triples (``lae.search.index`` has the queries and says what matches);
PostgreSQL hydrates: ids, classes, labels in the caller's locale chain, and the status facet.
Neither holds a database connection while it waits for QLever (issue #303).

**The page** is live: a record is found as soon as the sync worker has sent it. With words the
shortest labels come first, then by URI; without, by URI. A hit without an active record (deleted
or merged a moment ago) is left out; ``total`` stays QLever's.

**Facet counts.** Each facet is counted with every filter except its own, so the other values of a
checkbox group keep their counts once one is ticked (multi-select faceting). At most
``FACET_LIMIT`` values per facet, most frequent first. ``has_iiif`` has one value, ``true``. A
count is worth less than a page, so it has limits of its own:

- at most ``Settings.search_facet_slots`` count queries of this process run at once, in arrival
  order; the others wait. This keeps QLever's threads free for pages and updates. A query whose
  callers have all gone is dropped when its turn comes;
- QLever stops one after ``FACET_TIMEOUT_S``, and the request answers after ``FACETS_DEADLINE_S``
  with what is there. Facets that are late or failed are named in ``missing``;
- a count is kept for ``CACHE_TTL_S`` for every caller (it may be a minute old, B47).

**Concepts.** A selected type, material or language finds every address of the same concept, and
values that are one concept are one value (``lae.search.concepts``). PostgreSQL says which, before
and after QLever is asked.

**Status** (signed-in callers only; never for anonymous ones, conventions §9): ``draft`` (the
record has a live draft, ``crdt_drafts``) and ``qa`` (it has an open or claimed ``qa_findings``
row). It comes from PostgreSQL and is applied to the QLever page afterwards: its counts are those
of the page, and a status filter leaves out rows of the page instead of fetching more. So it is
the one facet ``/api/search`` itself answers.

**Caching** (``SharedQueries``). Successful answers only, by index generation, URL and query text,
so a swap asks anew. Callers that miss the same key at the same time wait for one query. Counts are
shared by all callers, page and total by anonymous ones; a signed-in caller's page always asks
QLever, because an editor reads straight after a publish.

**The index must have the search triples of this code** (``lae.sync.search_graph``): otherwise
both answer 503 ``LAE-SEARCH-007`` until a rebuild. There is no other way of searching to fall back
to. QLever unreachable, or an error: 503 ``LAE-SEARCH-003``; a page or total that takes too long:
503 ``LAE-SEARCH-008``.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Annotated, Any, Final
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import Text, any_, bindparam, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.deps import locale_chain
from lae.api.errors import ApiError
from lae.api.records import RECORD_TYPES
from lae.app import get_app_settings, get_http_client
from lae.auth import CurrentUser, optional_user
from lae.auth.errors import NOT_AUTHENTICATED
from lae.db.models import CrdtDraft, QaFinding, QaFindingStatus, Record, RecordStatus
from lae.db.session import get_session, release_connection
from lae.labels.transclude import resolve_labels
from lae.logging import bind_log_context, get_logger
from lae.rdf.search_form import REFERENCE_FACETS
from lae.search.common import (
    INDEX_UNAVAILABLE,
    MAX_QUERY_LENGTH,
    QLEVER_QUERY_TIMEOUT_S,
    QLEVER_TIMEOUT_S,
    QUERY_LENGTH,
    UNKNOWN_TYPE,
    class_iris,
    normalize_query,
    with_locale,
)
from lae.search.concepts import (
    CONCEPT_FACETS,
    SameConcepts,
    expanded_filters,
    load_same_concepts,
    merged_values,
)
from lae.search.index import (
    CLASS_FACET,
    FACET_ORDER,
    HAS_IIIF_FACET,
    PAGE_SIZE,
    SearchFilters,
    facet_query,
    page_query,
    search_words,
    total_query,
)
from lae.settings import Settings
from lae.sparql import iri
from lae.sync.active import ActiveIndex, ActiveIndexError, client_for, read_active_session
from lae.sync.qlever_client import (
    AiohttpTransport,
    HttpxTransport,
    QLeverClient,
    QLeverError,
    QueryTransport,
    timed_out,
)
from lae.sync.search_graph import SearchVersions

MAX_PAGE: Final = 500
"""Highest page number accepted (10,000 results deep)."""

FACET_TIMEOUT_S: Final = 2.0
"""QLever's own limit for one count."""

FACETS_DEADLINE_S: Final = 5.0
"""Seconds after which ``/api/search/facets`` answers with the counts it has."""

CACHE_SIZE: Final = 2_000
"""Answers kept, least recently used out first (a search has one per facet)."""

CACHE_TTL_S: Final = 60.0
"""Seconds an answer is kept."""

BAD_FACET_VALUE: Final = "LAE-SEARCH-004"
"""422: a filter value cannot be used (params ``facet``, ``value``)."""

INDEX_OUTDATED: Final = "LAE-SEARCH-007"
"""503: the index has no search triples, or those of another version, until it is rebuilt."""

SEARCH_TOO_SLOW: Final = "LAE-SEARCH-008"
"""503: the page or the total took longer than its limit."""

FACET_CODES: Final = (BAD_FACET_VALUE, INDEX_OUTDATED, SEARCH_TOO_SLOW)
"""Codes this router emits besides those the searches share (English text in ``errors.json``)."""

STATUS_FACET: Final = "status"
DRAFT_STATUS: Final = "draft"
QA_STATUS: Final = "qa"
STATUSES: Final = (DRAFT_STATUS, QA_STATUS)
"""Values of the status facet, in display order."""

OPEN_QA: Final = (QaFindingStatus.OPEN.value, QaFindingStatus.CLAIMED.value)
"""``qa_findings.status`` values that count as an open finding."""

MIN_YEAR: Final = -9999
MAX_YEAR: Final = 9999

Rows = list[dict[str, Any]]

logger = get_logger(__name__)

router = APIRouter(prefix="/api/search", tags=["search"])


# --- the answers --------------------------------------------------------------------------------


class SearchHit(BaseModel):
    """One published record in a page of ``GET /api/search``."""

    uri: str
    """The record's URI."""

    id: UUID
    """Its ``records.id`` (open it at ``/edit/{id}``)."""

    type: str
    """Its Linked Art class, e.g. ``HumanMadeObject``."""

    label: str
    """Its label in the caller's locale chain (``entity_labels``), else its URI."""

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
    """Records matching the text and the filters (before any status filter)."""

    results: list[SearchHit]
    facets: list[Facet]
    """The ``status`` facet of this page for a signed-in caller, else empty; the others are
    ``GET /api/search/facets``'s."""


class SearchFacets(BaseModel):
    """Answer of ``GET /api/search/facets``."""

    facets: list[Facet]
    """The facets that were counted, in the order they are shown."""

    missing: list[str]
    """Names of the facets whose count took too long or failed; normally empty."""


# --- asking QLever ------------------------------------------------------------------------------


@dataclass(slots=True)
class QueryCache:
    """Successful QLever answers by key, least recently used out first, with an age limit."""

    maxsize: int = CACHE_SIZE
    ttl: float = CACHE_TTL_S
    clock: Callable[[], float] = time.monotonic
    _entries: OrderedDict[str, tuple[float, Rows]] = field(default_factory=OrderedDict)

    def get(self, key: str) -> Rows | None:
        """The rows kept for ``key``, if there are and they are young enough."""
        entry = self._entries.get(key)
        if entry is None:
            return None
        if self.clock() - entry[0] > self.ttl:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return entry[1]

    def put(self, key: str, rows: Rows) -> None:
        """Keep ``rows`` for ``key``, dropping the least recently used entry when full."""
        self._entries[key] = (self.clock(), rows)
        self._entries.move_to_end(key)
        while len(self._entries) > self.maxsize:
            self._entries.popitem(last=False)

    def __len__(self) -> int:
        return len(self._entries)


Gone = Callable[[], Awaitable[bool]]
"""Whether a caller has gone (``Request.is_disconnected``)."""


class NobodyWaitsError(Exception):
    """A count was not asked: every caller had gone when its turn came."""


@dataclass(slots=True, eq=False)
class _Flight:
    """One query being asked, and the callers waiting for it."""

    waiting: list[Gone]
    task: asyncio.Task[Rows] | None = None


class SharedQueries:
    """The cache, the one query at a time per key, and the gate of the counts (module docstring).

    One per application. The query of a flight runs in a task of its own, so a caller that gives
    up neither stops it for the others nor frees its slot while QLever still works on it.
    """

    def __init__(self, slots: int, cache: QueryCache | None = None) -> None:
        self.cache = QueryCache() if cache is None else cache
        self._gate = asyncio.Semaphore(slots)  # first come, first served
        self._flights: dict[str, _Flight] = {}

    async def ask(
        self, client: QLeverClient, generation: int, sparql: str, gone: Gone, *, gated: bool
    ) -> Rows:
        """The answer to ``sparql``: kept, or being asked, or asked now (``gated``: in turn).

        Raises the ``QLeverError`` of the query, or ``NobodyWaitsError``; neither is kept.
        """
        key = f"{generation}\n{client.base_url}\n{sparql}"
        rows = self.cache.get(key)
        if rows is not None:
            return rows
        flight = self._flights.get(key)
        if flight is None:
            flight = self._flights[key] = _Flight([])
            flight.task = asyncio.create_task(self._fly(flight, key, client, sparql, gated))
            flight.task.add_done_callback(_taken)
        assert flight.task is not None
        flight.waiting.append(gone)
        try:
            return await asyncio.shield(flight.task)
        finally:
            flight.waiting.remove(gone)

    async def _fly(
        self, flight: _Flight, key: str, client: QLeverClient, sparql: str, gated: bool
    ) -> Rows:
        try:
            if gated:
                async with self._gate:
                    if await self._deserted(flight):
                        raise NobodyWaitsError
                    rows = await client.query(sparql)
            else:
                rows = await client.query(sparql)
            self.cache.put(key, rows)
            return rows
        finally:
            del self._flights[key]

    @staticmethod
    async def _deserted(flight: _Flight) -> bool:
        """Whether nobody waits any more. Callers may join while others are asked, so it ends
        only when all who wait have been asked; nothing is awaited after that."""
        asked: list[Gone] = []
        while left := [gone for gone in flight.waiting if gone not in asked]:
            if not await left[0]():
                return False
            asked.append(left[0])
        return True

    async def aclose(self) -> None:
        """Stop what is still being asked (the application ends)."""
        tasks = [flight.task for flight in self._flights.values() if flight.task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _taken(task: asyncio.Task[Rows]) -> None:
    """Take a flight's error in case every caller has given up (asyncio would log it)."""
    if not task.cancelled():
        task.exception()


@dataclass(slots=True)
class SearchState:
    """What faceted search keeps per application; opened and closed by its lifespan."""

    transport: QueryTransport
    queries: SharedQueries
    versions: SearchVersions

    @classmethod
    def open(cls, settings: Settings, replaced: httpx.AsyncClient | None) -> SearchState:
        """``replaced``: a test's client, whose network answers instead of ``aiohttp``'s."""
        return cls(
            transport=AiohttpTransport() if replaced is None else HttpxTransport(replaced),
            queries=SharedQueries(settings.search_facet_slots),
            versions=SearchVersions(),
        )

    async def aclose(self) -> None:
        await self.queries.aclose()
        if isinstance(self.transport, AiohttpTransport):
            await self.transport.aclose()


SEARCH_STATE: Final = "search"
"""``app.state`` attribute holding the application's ``SearchState``."""


def get_search_state(request: Request) -> SearchState:
    """FastAPI dependency: the application's ``SearchState``."""
    state: SearchState = getattr(request.app.state, SEARCH_STATE)
    return state


@dataclass(frozen=True, slots=True)
class LiveIndex:
    """The active index as one request resolved it."""

    index: ActiveIndex
    settings: Settings
    http_client: httpx.AsyncClient
    state: SearchState

    def client(self, *, timeout: float, query_timeout: float) -> QLeverClient:
        """A client of the index over the search's transport."""
        return client_for(
            self.index,
            self.settings,
            http_client=self.http_client,
            timeout=timeout,
            query_timeout=query_timeout,
            transport=self.state.transport,
        )

    async def require_current(self, client: QLeverClient) -> None:
        """503 ``LAE-SEARCH-007`` unless the index has this code's search triples."""
        if not await self.state.versions.is_current(client, self.index.generation):
            raise ApiError(
                status.HTTP_503_SERVICE_UNAVAILABLE, INDEX_OUTDATED, headers={"Retry-After": "60"}
            )


async def get_live_index(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    http_client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    state: Annotated[SearchState, Depends(get_search_state)],
) -> LiveIndex:
    """FastAPI dependency: the active index, read for this request (Step 2.18). An unreadable
    ``qlever_active`` row answers 503 ``LAE-SEARCH-003``."""
    try:
        index = await read_active_session(session, settings)
    except ActiveIndexError as error:
        logger.error("qlever_active_unreadable", error=str(error)[:500])
        raise _unavailable() from error
    return LiveIndex(index, settings, http_client, state)


def _unavailable() -> ApiError:
    return ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, INDEX_UNAVAILABLE)


# --- the request --------------------------------------------------------------------------------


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


def checked_query(q: str) -> str:
    """``q`` normalized; 422 ``LAE-SEARCH-001`` when it is too long."""
    q = normalize_query(q)
    if len(q) > MAX_QUERY_LENGTH:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            QUERY_LENGTH,
            {"min_length": 0, "max_length": MAX_QUERY_LENGTH},
        )
    return q


def request_filters(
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
) -> SearchFilters:
    """FastAPI dependency: the filters both endpoints take, as given."""
    return SearchFilters(
        classes=tuple(classes),
        classified_as=tuple(classified_as),
        made_of=tuple(made_of),
        carried_out_by=tuple(carried_out_by),
        language=tuple(language),
        has_iiif=has_iiif,
        date_from=date_from,
        date_to=date_to,
    )


SearchText = Annotated[str, Query(description="Words to find; the last one is a prefix.")]


# --- PostgreSQL ---------------------------------------------------------------------------------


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


async def active_records(session: AsyncSession, uris: Sequence[str]) -> dict[str, tuple[UUID, str]]:
    """The id and the class of each of ``uris`` that is an active record (one query)."""
    if not uris:
        return {}
    rows = await session.execute(
        select(Record.uri, Record.id, Record.type).where(
            Record.uri == any_(bindparam("uris", list(uris), type_=ARRAY(Text))),
            Record.status == RecordStatus.ACTIVE,
        )
    )
    return {uri: (record_id, type_name) for uri, record_id, type_name in rows}


# --- the page -----------------------------------------------------------------------------------


async def _page_and_total(
    live: LiveIndex,
    words: Sequence[str],
    checked: SearchFilters,
    page: int,
    *,
    shared: bool,
    gone: Gone,
) -> tuple[list[str], int]:
    """The URIs of one page and the total, asked at the same time, without the gate.

    ``shared`` (anonymous callers): through the cache. Raises ``ApiError`` 503.
    """
    client = live.client(timeout=QLEVER_TIMEOUT_S, query_timeout=QLEVER_QUERY_TIMEOUT_S)

    async def ask(sparql: str) -> Rows:
        if not shared:
            return await client.query(sparql)
        generation = live.index.generation
        return await live.state.queries.ask(client, generation, sparql, gone, gated=False)

    try:
        await live.require_current(client)
        page_rows, total_rows = await asyncio.gather(
            ask(page_query(words, checked, page)), ask(total_query(words, checked))
        )
    except QLeverError as error:
        logger.warning("search_index_unavailable", error=str(error)[:500])
        if timed_out(error):
            raise ApiError(
                status.HTTP_503_SERVICE_UNAVAILABLE, SEARCH_TOO_SLOW, headers={"Retry-After": "2"}
            ) from error
        raise _unavailable() from error
    total = total_rows[0].get("total") if total_rows else 0
    return (
        [row["s"] for row in page_rows if isinstance(row.get("s"), str)],
        total if isinstance(total, int) else 0,
    )


def _has_status(hit: SearchHit, value: str) -> bool:
    return bool(hit.has_draft) if value == DRAFT_STATUS else bool(hit.has_qa_findings)


def _status_facet(hits: Sequence[SearchHit], selected: Sequence[str]) -> Facet:
    return Facet(
        name=STATUS_FACET,
        values=[
            FacetValue(
                value=value,
                label=None,
                count=sum(1 for hit in hits if _has_status(hit, value)),
                selected=value in selected,
            )
            for value in STATUSES
        ],
        page_only=True,
    )


async def _hits(
    session: AsyncSession, uris: Sequence[str], chain: Sequence[str], *, with_status: bool
) -> list[SearchHit]:
    """``uris`` that are active records, in their order (module docstring)."""
    records = await active_records(session, uris)
    labels = await resolve_labels(records.keys(), chain, session)
    statuses: dict[UUID, set[str]] = {}
    if with_status:
        statuses = await record_statuses(session, [record_id for record_id, _ in records.values()])
    hits = []
    for uri in uris:
        if uri not in records:
            continue
        record_id, type_name = records[uri]
        found = statuses.get(record_id, set())
        hits.append(
            SearchHit(
                uri=uri,
                id=record_id,
                type=type_name,
                label=labels.get(uri) or uri,
                has_draft=DRAFT_STATUS in found if with_status else None,
                has_qa_findings=QA_STATUS in found if with_status else None,
            )
        )
    return hits


@router.get(
    "",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "LAE-AUTH-002 (facet.status, anonymous)"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "LAE-SEARCH-001, LAE-SEARCH-002, LAE-SEARCH-004"
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "description": "LAE-SEARCH-003, LAE-SEARCH-007, LAE-SEARCH-008"
        },
    },
)
async def search_records(
    request: Request,
    user: Annotated[CurrentUser | None, Depends(optional_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    live: Annotated[LiveIndex, Depends(get_live_index)],
    chain: Annotated[list[str], Depends(locale_chain)],
    filters: Annotated[SearchFilters, Depends(request_filters)],
    q: SearchText = "",
    statuses: Annotated[
        list[str],
        Query(alias="facet.status", description="draft, qa (signed-in callers; this page only)."),
    ] = [],  # noqa: B006 - FastAPI copies the default
    page: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 1,
) -> SearchResult:
    """Published records matching ``q`` and the filters, a page at a time, and how many match.

    Anyone may search; anonymous answers are cached for a minute and have no status facet, and
    ``facet.status`` needs a signed-in caller (401 ``LAE-AUTH-002``). The counts of the other
    facets are ``GET /api/search/facets``. See ``lae.search.facets``.
    """
    started = time.perf_counter()
    if user is not None:
        bind_log_context(user_id=user.id)
    elif statuses:
        raise ApiError(status.HTTP_401_UNAUTHORIZED, NOT_AUTHENTICATED)
    q = checked_query(q)
    checked = checked_filters(
        replace(filters, status=tuple(statuses)), live.settings.context_version
    )
    if not live.index.configured:
        raise _unavailable()
    words = search_words(q)
    uris: list[str] = []
    total = 0
    if words or not q:
        asked = await expanded_filters(session, checked)
        await release_connection(session)  # not held while QLever works (issue #303)
        uris, total = await _page_and_total(
            live, words, asked, page, shared=user is None, gone=request.is_disconnected
        )
    hits = await _hits(session, uris, chain, with_status=user is not None)
    facets = [] if user is None else [_status_facet(hits, checked.status)]
    if checked.status:
        hits = [hit for hit in hits if any(_has_status(hit, value) for value in checked.status)]
    logger.debug(
        "search",
        q_length=len(q),
        page=page,
        total=total,
        results=len(hits),
        anonymous=user is None,
        ms=round((time.perf_counter() - started) * 1000, 1),
    )
    return SearchResult(
        q=q, page=page, page_size=PAGE_SIZE, total=total, results=hits, facets=facets
    )


# --- the counts ---------------------------------------------------------------------------------


async def _counts(
    live: LiveIndex,
    words: Sequence[str],
    checked: SearchFilters,
    *,
    deadline: float,
    gone: Gone,
) -> dict[str, Rows]:
    """The counts of every facet that is there by ``deadline`` (the event loop's time).

    A count that is late or fails is left out. ``ApiError`` 503 only when QLever cannot be reached
    (and no count was kept from before) or the index is outdated.
    """
    client = live.client(timeout=FACETS_DEADLINE_S, query_timeout=FACET_TIMEOUT_S)
    generation = live.index.generation
    try:
        async with asyncio.timeout_at(deadline):
            await live.require_current(client)
    except TimeoutError:
        return {}
    except QLeverError as error:
        if timed_out(error):
            return {}
        logger.warning("search_index_unavailable", error=str(error)[:500])
        raise _unavailable() from error

    tasks = {
        name: asyncio.create_task(
            live.state.queries.ask(
                client, generation, facet_query(name, words, checked), gone, gated=True
            )
        )
        for name in FACET_ORDER
    }
    try:
        left = max(0.0, deadline - asyncio.get_running_loop().time())
        await asyncio.wait(tasks.values(), timeout=left)
    finally:
        for task in tasks.values():
            task.cancel()  # of one that is done: nothing
    found: dict[str, Rows] = {}
    unreachable: QLeverError | None = None
    for name, task in tasks.items():
        if not task.done():
            continue
        failure = None if task.cancelled() else task.exception()
        if task.cancelled() or isinstance(failure, NobodyWaitsError):
            continue
        if failure is None:
            found[name] = task.result()
        elif isinstance(failure, QLeverError):
            logger.warning("search_facet_failed", facet=name, error=str(failure)[:500])
            if failure.status is None and not timed_out(failure):
                unreachable = failure
        else:
            raise failure
    if unreachable is not None and not found:
        raise _unavailable() from unreachable
    return found


def _counted(name: str, rows: Iterable[Mapping[str, Any]]) -> list[tuple[str, int]]:
    """``(value, count)`` of each row of a count, in its order; ``has_iiif``'s value is ``true``."""
    found = []
    for row in rows:
        value = "true" if name == HAS_IIIF_FACET else row.get("facet")
        count = row.get("count")
        if isinstance(value, str) and isinstance(count, int) and count > 0:
            found.append((value, count))
    return found


async def _facets(
    session: AsyncSession,
    counts: Mapping[str, Rows],
    filters: SearchFilters,
    checked: SearchFilters,
    chain: Sequence[str],
    context_version: int,
) -> list[Facet]:
    """``counts`` as facets, in ``FACET_ORDER``, one value per concept, with the labels of the
    values. ``checked`` are the filters as selected."""
    class_names = {iri: name for name, iri in class_iris(context_version).items()}
    counted = {name: _counted(name, rows) for name, rows in counts.items()}
    concepts = {
        value
        for name in CONCEPT_FACETS
        if counted.get(name)
        for value in (*(value for value, _ in counted[name]), *checked.references(name))
    }
    same = await load_same_concepts(session, concepts) if concepts else SameConcepts()
    for name in CONCEPT_FACETS:
        if name in counted:
            counted[name] = merged_values(dict(counted[name]), checked.references(name), same)
    counted[CLASS_FACET] = [
        (class_names[value], count)
        for value, count in counted.get(CLASS_FACET, ())
        if value in class_names
    ]
    shown = {value for name in REFERENCE_FACETS for value, _ in counted.get(name, ())}
    labels = await resolve_labels(shown, chain, session)
    selected: dict[str, Sequence[str]] = {
        CLASS_FACET: filters.classes,
        HAS_IIIF_FACET: ["true"] if checked.has_iiif else [],
        **{name: checked.references(name) for name in REFERENCE_FACETS},
    }
    return [
        Facet(
            name=name,
            values=[
                FacetValue(
                    value=value,
                    label=labels.get(value) if name in REFERENCE_FACETS else None,
                    count=count,
                    selected=value in selected[name],
                )
                for value, count in counted[name]
            ],
        )
        for name in FACET_ORDER
        if name in counts
    ]


@router.get(
    "/facets",
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "LAE-SEARCH-001, LAE-SEARCH-002, LAE-SEARCH-004"
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-SEARCH-003, LAE-SEARCH-007"},
    },
)
async def search_facets(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    live: Annotated[LiveIndex, Depends(get_live_index)],
    chain: Annotated[list[str], Depends(locale_chain)],
    filters: Annotated[SearchFilters, Depends(request_filters)],
    q: SearchText = "",
    locale: Annotated[
        str | None, Query(description="BCP 47 tag tried before Accept-Language.")
    ] = None,
) -> SearchFacets:
    """How many records of the search ``q`` and the filters have each value of each facet.

    Anyone may ask; the counts may be a minute old. A facet that took too long is in ``missing``
    instead of ``facets``, and may be asked for again. See ``lae.search.facets``.
    """
    started = time.perf_counter()
    deadline = asyncio.get_running_loop().time() + FACETS_DEADLINE_S
    q = checked_query(q)
    context_version = live.settings.context_version
    checked = checked_filters(filters, context_version)
    if not live.index.configured:
        raise _unavailable()
    words = search_words(q)
    counts: dict[str, Rows] = {name: [] for name in FACET_ORDER}
    if words or not q:
        asked = await expanded_filters(session, checked)
        await release_connection(session)  # not held while QLever works (issue #303)
        counts = await _counts(live, words, asked, deadline=deadline, gone=request.is_disconnected)
    facets = await _facets(
        session, counts, filters, checked, with_locale(chain, locale), context_version
    )
    missing = [name for name in FACET_ORDER if name not in counts]
    logger.debug(
        "search_facets",
        q_length=len(q),
        missing=missing,
        ms=round((time.perf_counter() - started) * 1000, 1),
    )
    return SearchFacets(facets=facets, missing=missing)
