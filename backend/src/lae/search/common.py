"""What the searches share: query text, labels, record ids, and the QLever client.

Used by faceted search, the gazetteer and the batch selection, which ask QLever, and by
autocomplete, which does not (ADR-0073).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any, Final
from uuid import UUID

import httpx
from fastapi import status
from sqlalchemy import Text, any_, bindparam, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.api.records import RECORD_TYPES
from lae.autocomplete.facts import NOT_AT_START
from lae.bootstrap.export import class_iri
from lae.db.models import EntityLabel, Record, RecordStatus
from lae.labels.langtags import normalize_tag
from lae.labels.transclude import resolve_label
from lae.settings import Settings
from lae.sync.active import ActiveIndexError, active_client
from lae.sync.qlever_client import QLeverClient

MIN_QUERY_LENGTH: Final = 2
"""Shortest ``q`` accepted, after trimming (Step 1.13)."""

MAX_QUERY_LENGTH: Final = 200
"""Longest ``q`` accepted; nobody types more into an autocomplete field."""

QLEVER_TIMEOUT_S: Final = 10.0
"""Time one QLever query may take before the request fails (``LAE-SEARCH-003`` of the gazetteer,
``LAE-SEARCH-008`` of faceted search)."""

QLEVER_QUERY_TIMEOUT_S: Final = 9.5
"""QLever's own limit for the same query (its ``timeout`` parameter): just under
``QLEVER_TIMEOUT_S``, so that QLever stops the query and answers before the API gives up, and an
abandoned query does not keep a query thread (issue #306)."""

QUERY_LENGTH: Final = "LAE-SEARCH-001"
"""422: ``q`` is shorter than ``min_length`` or longer than ``max_length`` (params)."""

UNKNOWN_TYPE: Final = "LAE-SEARCH-002"
"""422: ``types`` names a class that is not a record class; params ``type``, ``allowed``."""

INDEX_UNAVAILABLE: Final = "LAE-SEARCH-003"
"""503: the search index (QLever) did not answer."""

SEARCH_CODES: Final = (QUERY_LENGTH, UNKNOWN_TYPE, INDEX_UNAVAILABLE)
"""The codes the searches share (English text in ``frontend/public/locales/en/errors.json``)."""

PREFIXES: Final = (
    "PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>\n"
    "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
    "PREFIX crm: <http://www.cidoc-crm.org/cidoc-crm/>\n"
    "PREFIX skos: <http://www.w3.org/2004/02/skos/core#>\n"
    "PREFIX ql: <http://qlever.cs.uni-freiburg.de/builtin-functions/>\n"
)

_WORD: Final = re.compile(r"[^\W_]+")
"""A run of letters and digits: what QLever's text index treated as one word."""

_LIKE_SPECIAL: Final = re.compile(r"([\\%_])")


def normalize_query(q: str) -> str:
    """``q`` trimmed, with runs of whitespace made single spaces."""
    return " ".join(q.split())


def query_words(q: str) -> list[str]:
    """The words of ``q`` as QLever's text index split them, lower case. No search uses it since
    ADR-0073 and ADR-0074 (``lae.autocomplete.fold``); the scripts that compare with the old ones do
    (``scripts/perf/*_equivalence.py``)."""
    return _WORD.findall(q.lower())


def rank_key(label: str, prefix: str) -> int:
    """Rank of a matching label: shorter is better, and starting with ``prefix`` beats all else.

    ``prefix`` is the normalized query in lower case.
    """
    return (0 if label.lower().startswith(prefix) else NOT_AT_START) + len(label)


def like_escape(text: str) -> str:
    """Escape ``%``, ``_`` and the escape character itself for ``LIKE ... ESCAPE '\\'``."""
    return _LIKE_SPECIAL.sub(r"\\\1", text)


@cache
def class_iris(context_version: int) -> dict[str, str]:
    """Class IRI of every record class (``RECORD_TYPES``) in the pinned context."""
    found: dict[str, str] = {}
    for type_name in sorted(RECORD_TYPES):
        klass = class_iri(type_name, context_version)
        if klass is not None:
            found[type_name] = klass
    return found


@dataclass(slots=True)
class Context:
    """What the context query found for one entity (``collect_context``)."""

    births: set[str]
    deaths: set[str]
    parents: dict[str, str | None]
    """Parent URI → its ``rdfs:label`` in QLever (``None`` if it has none)."""


def collect_context(rows: Iterable[Mapping[str, Any]]) -> dict[str, Context]:
    """Group the rows of the context query by entity."""
    found: dict[str, Context] = {}
    for row in rows:
        entity = row.get("entity")
        if not isinstance(entity, str):
            continue
        context = found.setdefault(entity, Context(set(), set(), {}))
        if isinstance(row.get("birth"), str):
            context.births.add(row["birth"])
        if isinstance(row.get("death"), str):
            context.deaths.add(row["death"])
        parent = row.get("parent")
        if isinstance(parent, str):
            label = row.get("parentLabel")
            if context.parents.get(parent) is None:
                context.parents[parent] = label if isinstance(label, str) else None
    return found


@dataclass(frozen=True, slots=True)
class LabelRow:
    """The ``entity_labels`` columns the searches read."""

    uri: str
    type: str
    labels: dict[str, str]
    default_label: str
    source: str
    usage_count: int


async def active_record_ids(session: AsyncSession, uris: Iterable[str]) -> dict[str, UUID]:
    """``records.id`` of each of ``uris`` that is an active record (one query)."""
    wanted = sorted(set(uris))
    if not wanted:
        return {}
    rows = await session.execute(
        select(Record.uri, Record.id).where(
            Record.uri == any_(bindparam("uris", wanted, type_=ARRAY(Text))),
            Record.status == RecordStatus.ACTIVE,
        )
    )
    return {uri: record_id for uri, record_id in rows}


async def label_rows(session: AsyncSession, uris: Iterable[str]) -> dict[str, LabelRow]:
    """The ``entity_labels`` rows of ``uris`` (one query), by URI."""
    wanted = sorted(set(uris))
    if not wanted:
        return {}
    rows = await session.execute(
        select(
            EntityLabel.uri,
            EntityLabel.type,
            EntityLabel.labels,
            EntityLabel.default_label,
            EntityLabel.source,
            EntityLabel.usage_count,
        ).where(EntityLabel.uri == any_(bindparam("uris", wanted, type_=ARRAY(Text))))
    )
    return {row.uri: LabelRow(*row) for row in rows}


def with_locale(chain: Sequence[str], locale: str | None) -> list[str]:
    """``chain`` with ``locale`` (a BCP 47 tag) moved to the front; a malformed one is ignored."""
    tag = normalize_tag(locale) if locale else None
    if tag is None:
        return list(chain)
    return [tag, *(item for item in chain if item != tag)]


async def qlever_client(
    session: AsyncSession, settings: Settings, http_client: httpx.AsyncClient
) -> QLeverClient | None:
    """A client of the active index (``sync_state.qlever_active``, read for this request; Step
    2.18), sharing the app's connection pool; ``None`` without QLever. An unreadable
    ``qlever_active`` row answers 503 ``LAE-SEARCH-003``, as an unavailable index."""
    try:
        return await active_client(
            session,
            settings,
            http_client,
            timeout=QLEVER_TIMEOUT_S,
            query_timeout=QLEVER_QUERY_TIMEOUT_S,
        )
    except ActiveIndexError as error:
        raise ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, INDEX_UNAVAILABLE) from error


def parent_label(
    parents: Mapping[str, str | None], rows: Mapping[str, LabelRow], chain: Sequence[str]
) -> str | None:
    """The label of a parent for ``chain``: the first in alphabetical order of several.

    A parent that is an entity here (it has a row) comes before one that is only named in the
    document, whose given label counts when no parent has a row. Otherwise a guide term of the AAT,
    which is no entity here and is written ``<paintings by material or technique>``, would stand
    before every concept, and a place would be told apart by a region nobody can open.
    """
    known, given = [], []
    for parent, fallback in parents.items():
        row = rows.get(parent)
        if row is not None:
            known.append(resolve_label(row.labels, row.default_label, chain))
        elif fallback:
            given.append(fallback)
    labels = [label for label in known if label] or given
    return min(labels) if labels else None
