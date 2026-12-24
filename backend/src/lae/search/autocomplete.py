"""Entity autocomplete: ``GET /api/search/autocomplete`` (Phase 1 Step 1.13; issue #304, ADR-0073).

``?q=&types=Person,Group&limit=20&locale=`` answers ``[{id, type, label, context, source,
record_id}]``: the published entities (local records and sidecar entities such as AAT terms) one of
whose names has, for every typed word, a word that starts with it, best first. Any signed-in user
may call it (``current_user``).

**PostgreSQL only.** The names tables (``lae.autocomplete``) are written with each publish, so a
record is found by all its names as soon as it is published, whatever QLever does. Contract
``docs/contracts/2.20c-postgres-autocomplete.md`` §2.6.

**A request**, in order:

1. *Gate.* ``AUTOCOMPLETE_SLOTS`` requests of a process run at a time, the others wait in the
   order they came. The connection pool does not serve in that order, and a request that waits
   here holds no connection.
2. *User, validation* (``LAE-SEARCH-001``, ``-002``) and *state*: while the tables are being built,
   or are folded by other rules, the answer is 503 ``LAE-SEARCH-005``.
3. *Search* (``search_entities``), within ``STATEMENT_TIMEOUT_MS`` a statement. The typed text is
   folded as the names were (``lae.autocomplete.fold``). One word is looked up in
   ``autocomplete_words``, whose indexes are in rank order. Several are looked up as the start of a
   name and, if that does not fill the list, as words of a name in any order; of these, a word of
   one or two letters is only checked, not looked up, because too many names have one.
4. *Labels*: the label for the caller's locale chain (``Accept-Language``, with ``locale`` put
   first), the dataset, the active record's id, and ``context``: birth and death years of a
   ``Person`` (``1606–1669``, ``1606–``, ``–1669``), the label of the parent of a ``Place``
   (``part_of``) or a concept (``broader``, ``part_of``).

**Order.** The best ``limit`` entities are those with a name that starts with the typed text, then
those with the shorter (folded) name, then the older entity. They are shown with the most used
(``entity_labels.usage_count``) first within the first two groups (``display_order``).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Final
from uuid import UUID

import asyncpg
import orjson
from fastapi import APIRouter, Depends, FastAPI, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.deps import locale_chain
from lae.api.errors import ApiError
from lae.api.records import RECORD_TYPES
from lae.auth import CurrentUser, current_user
from lae.autocomplete.facts import CLASS_CODES, NOT_AT_START, class_lexeme, life_dates
from lae.autocomplete.fold import MAX_KEY_CHARS, fold_words, name_key
from lae.autocomplete.store import STATE_KEY, driver_connection, index_state
from lae.db.models import SyncState
from lae.db.session import get_session
from lae.labels.transclude import resolve_label
from lae.logging import bind_log_context, get_logger
from lae.search.common import (
    MAX_QUERY_LENGTH,
    MIN_QUERY_LENGTH,
    QUERY_LENGTH,
    UNKNOWN_TYPE,
    LabelRow,
    normalize_query,
    parent_label,
    with_locale,
)

DEFAULT_LIMIT: Final = 20
MAX_LIMIT: Final = 100

AUTOCOMPLETE_SLOTS: Final = 8
"""Requests of one process that run at the same time."""
GATE_TIMEOUT_S: Final = 5.0
"""Longest wait for a slot."""
STATE_TTL_S: Final = 5.0
"""Seconds for which a process believes the state it read."""
STATEMENT_TIMEOUT_MS: Final = 2_000
WORK_MEM: Final = "64MB"
"""``work_mem`` of the search. A short beginning of a word (``joh``, ``com``) is found in tens of
thousands of names; with PostgreSQL's default of 4 MB their bitmap no longer fits and whole pages
of other names are checked too (measured at full size: 2.9 instead of 0.4 s, ``docs/perf``)."""

MIN_FETCH: Final = 60
"""Rows read for each class, at least; three times the limit when that is more."""
WIDE_FETCH: Final = 1_000
"""Rows read when the first ones were the many names of a few entities."""
MIN_LOOKUP: Final = 3
"""Of several words, a shorter one is checked against the name but not looked up."""

NOT_READY: Final = "LAE-SEARCH-005"
"""503: the names tables are being built, or are folded by other rules (``Retry-After``)."""
TOO_SLOW: Final = "LAE-SEARCH-006"
"""503: a statement or the wait for a slot took too long (``Retry-After``)."""
AUTOCOMPLETE_CODES: Final = (NOT_READY, TOO_SLOW)
"""The codes only this endpoint emits; also ``LAE-SEARCH-001`` and ``-002``."""

NOT_READY_RETRY_S: Final = 30
TOO_SLOW_RETRY_S: Final = 2

_TOP: Final = "\U0010ffff"
"""Sorts after every character of a folded word (``COLLATE "C"``)."""

_BEST: Final = """
SELECT h.eid, min(h.rank) AS best, (sum(count(*)) OVER ())::bigint AS read
FROM {rows} h GROUP BY h.eid ORDER BY best, h.eid LIMIT $2
"""
_SEARCH: Final = _BEST.format(
    rows="unnest(CAST($1 AS smallint[])) AS c(class) CROSS JOIN LATERAL ({inner})"
)
_BY_WORD: Final = (
    "SELECT w.eid, w.rank FROM autocomplete_words w WHERE w.class = c.class AND {match} "
    "ORDER BY w.rank, w.eid LIMIT $3"
)
WHOLE_WORD: Final = _SEARCH.format(inner=_BY_WORD.format(match="w.word = $4"))
TWO_LETTERS: Final = _SEARCH.format(inner=_BY_WORD.format(match="left(w.word, 2) = $4"))
THREE_LETTERS: Final = _SEARCH.format(inner=_BY_WORD.format(match="left(w.word, 3) = $4"))
WORD_START: Final = _SEARCH.format(inner=_BY_WORD.format(match="w.word >= $4 AND w.word < $5"))
NAME_START: Final = _SEARCH.format(
    inner="SELECT n.eid, n.len::integer AS rank FROM autocomplete_names n "
    "WHERE n.class = c.class AND n.key >= $4 AND n.key < $5 ORDER BY n.len, n.eid LIMIT $3"
)
NAME_WORDS: Final = _BEST.format(
    rows=f"(SELECT n.eid, {NOT_AT_START} + n.len AS rank FROM autocomplete_names n "
    "WHERE n.lexemes @@ CAST($1::text AS tsquery) "
    "AND (' ' || n.key) LIKE ALL (CAST($4 AS text[])) ORDER BY n.len, n.eid LIMIT $3)"
)
"""The statements of ``search_entities``: classes, limit, rows for each class, then the text.
``NAME_WORDS`` has the words and the classes in one ``tsquery`` (``_terms``) and reads the index
once: finding the words with a common beginning is the slow part, and would be done again for each
class."""

LABELS: Final = """
SELECT a.eid, a.uri, a.born, a.died, a.parents::text AS parents, e.type, e.labels::text AS labels,
       e.default_label, e.source, e.usage_count, r.id AS record_id
FROM autocomplete_entities a
JOIN entity_labels e ON e.uri = a.uri AND e.status = 'published'
LEFT JOIN records r ON r.uri = a.uri AND r.status = 'active'
WHERE a.eid = ANY(CAST($1 AS integer[]))
"""
PARENTS: Final = """
SELECT uri, type, labels::text AS labels, default_label, source, usage_count
FROM entity_labels WHERE uri = ANY(CAST($1 AS text[]))
"""
_LIMITS: Final = text(
    f"SELECT set_config('statement_timeout', '{STATEMENT_TIMEOUT_MS}', true), "
    f"set_config('jit', 'off', true), set_config('work_mem', '{WORK_MEM}', true)"
)

logger = get_logger(__name__)

router = APIRouter(prefix="/api/search", tags=["search"])


class AutocompleteResult(BaseModel):
    """One entity in the answer of ``GET /api/search/autocomplete``."""

    id: str
    """The entity's URI."""

    type: str
    """Its Linked Art class, e.g. ``Person``."""

    label: str
    """Its label in the caller's locale chain."""

    context: str | None
    """Disambiguation: ``1606–1669`` for a person, the parent's label for a place or concept."""

    source: str
    """``entity_labels.source``: ``local`` for this installation's records, else the dataset."""

    record_id: UUID | None = None
    """The ``records.id`` of the active record with this URI (open it at ``/edit/{id}``), else
    ``None`` (sidecar entities, external URIs). Added by Step 2.7 for the command palette."""


@dataclass(frozen=True, slots=True)
class Hit:
    """A matching entity, as ``display_order`` sorts it."""

    uri: str
    type: str
    rank: int


# --- the gate and the state ---------------------------------------------------------------------


class _Process:
    """What the endpoint keeps for one application: its slots, and the state last read."""

    def __init__(self) -> None:
        self.slots = asyncio.Semaphore(AUTOCOMPLETE_SLOTS)  # wakes waiters in arrival order
        self.ready = False
        self.read_at: float | None = None


def _process(app: FastAPI) -> _Process:
    kept = getattr(app.state, "autocomplete", None)
    if not isinstance(kept, _Process):
        kept = app.state.autocomplete = _Process()
    return kept


def _too_slow() -> ApiError:
    return ApiError(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        TOO_SLOW,
        headers={"Retry-After": str(TOO_SLOW_RETRY_S)},
    )


async def autocomplete_slot(request: Request) -> AsyncIterator[None]:
    """FastAPI dependency: one of the process's slots, for the rest of the request. The first of
    the endpoint, so that a request waiting for it holds no database connection."""
    slots = _process(request.app).slots
    try:
        async with asyncio.timeout(GATE_TIMEOUT_S):
            await slots.acquire()
    except TimeoutError:
        logger.warning("autocomplete_gate_timeout")
        raise _too_slow() from None
    try:
        yield
    finally:
        slots.release()


async def _require_ready(app: FastAPI, session: AsyncSession) -> None:
    """503 ``LAE-SEARCH-005`` unless the names tables are ready for this code's folding."""
    process, now = _process(app), time.monotonic()
    if process.read_at is None or now - process.read_at >= STATE_TTL_S:
        value = await session.scalar(select(SyncState.value).where(SyncState.key == STATE_KEY))
        process.ready, process.read_at = index_state(value).ready, now
    if not process.ready:
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            NOT_READY,
            headers={"Retry-After": str(NOT_READY_RETRY_S)},
        )


# --- the search ---------------------------------------------------------------------------------


async def _ranks(
    conn: asyncpg.Connection, statement: str, where: Sequence[int] | str, limit: int, *args: Any
) -> dict[int, int]:
    """Entity → best rank, of the best ``limit``; ``where`` is the statement's first argument. Asks
    again for more rows when the rows read were the many names of too few entities."""
    fetch = max(3 * limit, MIN_FETCH)
    rows = await conn.fetch(statement, where, limit, fetch, *args)
    if rows and len(rows) < limit and rows[0]["read"] >= fetch:
        rows = await conn.fetch(statement, where, limit, WIDE_FETCH, *args)
    return {row["eid"]: row["best"] for row in rows}


def _terms(words: Iterable[str], classes: Sequence[int]) -> str:
    """The ``tsquery`` for names of ``classes`` in which each of ``words`` starts a word."""
    terms = " & ".join(f"'{word}':*" for word in words)
    if set(classes) >= set(CLASS_CODES.values()):
        return terms  # every name has a class
    marks = " | ".join(f"'{class_lexeme(code)}'" for code in classes)
    return f"{terms} & ({marks})"


async def search_entities(
    conn: asyncpg.Connection, words: Sequence[str], classes: Sequence[int], limit: int
) -> list[tuple[int, int]]:
    """``(eid, rank)`` of the best ``limit`` entities of ``classes`` (``CLASS_CODES``) with a name
    in which every one of the folded ``words`` starts a word; best first."""
    # Folding leaves nothing that is special in a tsquery or a LIKE pattern.
    assert all(word.isprintable() and not set(word) & set("'\\%_&|!:*~ ") for word in words)
    if not words:
        return []
    if len(words) == 1:
        [word] = words
        if len(word) == 1:
            found = await _ranks(conn, WHOLE_WORD, classes, limit, word)
        elif len(word) == 2:
            found = await _ranks(conn, TWO_LETTERS, classes, limit, word)
        elif len(word) == 3:
            found = await _ranks(conn, THREE_LETTERS, classes, limit, word)
        else:
            found = await _ranks(conn, WORD_START, classes, limit, word, word + _TOP)
    else:
        key = name_key(words)[:MAX_KEY_CHARS]
        found = await _ranks(conn, NAME_START, classes, limit, key, key + _TOP)
        long = [word for word in words if len(word) >= MIN_LOOKUP]
        if len(found) < limit and long:
            short = [f"% {word}%" for word in words if len(word) < MIN_LOOKUP]
            by_words = await _ranks(conn, NAME_WORDS, _terms(long, classes), limit, short)
            found = by_words | found  # the rank of the first step stands
    return sorted(found.items(), key=lambda hit: (hit[1], hit[0]))[:limit]


def display_order(hits: Iterable[Hit], usage: Mapping[str, int]) -> list[Hit]:
    """``hits`` with those starting with ``q`` first, then most used, then by rank and URI."""
    return sorted(
        hits,
        key=lambda hit: (hit.rank >= NOT_AT_START, -usage.get(hit.uri, 0), hit.rank, hit.uri),
    )


# --- the answer ---------------------------------------------------------------------------------


def _label_row(row: asyncpg.Record) -> LabelRow:
    return LabelRow(
        row["uri"],
        row["type"],
        orjson.loads(row["labels"]),
        row["default_label"],
        row["source"],
        row["usage_count"],
    )


async def _results(
    conn: asyncpg.Connection, found: Sequence[tuple[int, int]], chain: Sequence[str]
) -> list[AutocompleteResult]:
    """The entities ``found``, in display order, with label, context, source and record id."""
    if not found:
        return []
    ranks = dict(found)
    rows = {row["uri"]: row for row in await conn.fetch(LABELS, list(ranks))}
    parents: dict[str, dict[str, str | None]] = {
        uri: orjson.loads(row["parents"]) for uri, row in rows.items() if row["parents"]
    }
    wanted = {parent for of_one in parents.values() for parent in of_one}
    parent_rows = await conn.fetch(PARENTS, sorted(wanted)) if wanted else []
    parent_labels = {row["uri"]: _label_row(row) for row in parent_rows}
    hits = display_order(
        (Hit(uri, row["type"], ranks[row["eid"]]) for uri, row in rows.items()),
        {uri: row["usage_count"] for uri, row in rows.items()},
    )
    results = []
    for hit in hits:
        row = rows[hit.uri]
        context = life_dates(row["born"], row["died"])
        if hit.uri in parents:
            context = parent_label(parents[hit.uri], parent_labels, chain)
        results.append(
            AutocompleteResult(
                id=hit.uri,
                type=hit.type,
                label=resolve_label(orjson.loads(row["labels"]), row["default_label"], chain),
                context=context,
                source=row["source"],
                record_id=row["record_id"],
            )
        )
    return results


def requested_types(types: str | None) -> list[str]:
    """The record classes named in ``types`` (comma-separated), or all of them; else 422."""
    if types is None or not types.strip():
        return sorted(RECORD_TYPES)
    names: list[str] = []
    for name in (part.strip() for part in types.split(",")):
        if not name or name in names:
            continue
        if name not in RECORD_TYPES:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                UNKNOWN_TYPE,
                {"type": name, "allowed": sorted(RECORD_TYPES)},
            )
        names.append(name)
    return names


@router.get(
    "/autocomplete",
    dependencies=[Depends(autocomplete_slot)],  # solved before the endpoint's own
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-SEARCH-001, LAE-SEARCH-002"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-SEARCH-005, LAE-SEARCH-006"},
    },
)
async def autocomplete(
    request: Request,
    user: Annotated[CurrentUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    chain: Annotated[list[str], Depends(locale_chain)],
    q: Annotated[str, Query(description="What was typed; at least 2 characters.")] = "",
    types: Annotated[
        str | None, Query(description="Record classes, comma-separated (default: all).")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    locale: Annotated[
        str | None, Query(description="BCP 47 tag tried before Accept-Language.")
    ] = None,
) -> list[AutocompleteResult]:
    """Published entities with a name that matches ``q``, best first (see the module docstring)."""
    started = time.perf_counter()
    bind_log_context(user_id=user.id)
    q = normalize_query(q)
    if not MIN_QUERY_LENGTH <= len(q) <= MAX_QUERY_LENGTH:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            QUERY_LENGTH,
            {"min_length": MIN_QUERY_LENGTH, "max_length": MAX_QUERY_LENGTH},
        )
    names = requested_types(types)
    chain = with_locale(chain, locale)
    await _require_ready(request.app, session)
    words = fold_words(q)
    # Opens the transaction the limits hold for; the statements below run in it.
    await session.execute(_LIMITS)
    conn = await driver_connection(session)
    try:
        found = await search_entities(conn, words, [CLASS_CODES[name] for name in names], limit)
        results = await _results(conn, found, chain)
    except asyncpg.QueryCanceledError:
        logger.warning("autocomplete_too_slow", q_length=len(q), words=len(words))
        raise _too_slow() from None
    logger.debug(
        "autocomplete",
        q_length=len(q),
        types=len(names),
        results=len(results),
        ms=round((time.perf_counter() - started) * 1000, 1),
    )
    return results
