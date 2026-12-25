"""The Backlinks panel: which published records point at a record, grouped by predicate (Step 2.5).

Contract ``docs/contracts/2.5-delete-protection.md`` §2.3. ``get_backlinks`` asks QLever only, in
its default graph (where every published record lives, as ``lae.vocab.usage`` does), for the
triples whose object is the record's URI or one of its aliases. Subjects are mapped to their
record by cutting before ``/node/`` (``record_of_subject``; this covers derived node IRIs too,
whose link to the record has the predicate ``la:equivalent``, ADR-0021), and the record itself is
left out. Queries:

- one grouped query, ``COUNT(DISTINCT ?r)`` per predicate;
- one total, distinct referring records over all predicates;
- one per predicate for its first ``limit_per_predicate`` records (``ORDER BY ?r``).

Counts are of records, not triples. Each item gets ``id`` and ``type`` from ``records`` (a node's
class is not its record's), its label from ``entity_labels`` for the caller's locale chain, and
``path``, the JSON Pointer of the first reference to the record in the referrer's current data
(the first ``LAE-RULE-004`` that ``validate_rules`` would report for it): the editor opens the
referrer at that slot (``?focus=``).

No database connection is held while QLever answers (``release_connection``, issue #306): the
session's transaction ends before the first query and a new one reads the items.

The panel is informational and lags the database by the sync latency. The delete decision never
uses it (``lae.curation.referrers``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import cache
from typing import Any, Final
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.curation.referrers import record_of_subject
from lae.db.models import Record, RecordAlias
from lae.db.session import release_connection
from lae.ids import NODE_PATH
from lae.labels.transclude import resolve_labels
from lae.rdf.context import load_context
from lae.sparql.graphs import DEFAULT_GRAPH
from lae.sparql.terms import iri, string_literal
from lae.sync.qlever_client import QLeverClient
from lae.validation import validate_rules
from lae.validation.rules import RULE_DELETED_REFERENCE
from lae.vocab.equivalents import NOTHING_KNOWN

DEFAULT_LIMIT_PER_PREDICATE: Final = 25


class BacklinkItem(BaseModel):
    """One record that refers to the record."""

    uri: str
    """The referring record's URI."""
    id: UUID | None
    """Its ``records.id``; ``None`` if no row has that URI."""
    type: str | None
    """Its ``records.type``."""
    label: str | None
    """Its label for the caller's locale chain (``entity_labels``)."""
    path: str | None
    """JSON Pointer of the first reference to the record in its current data; ``None``: none."""


class BacklinkPredicate(BaseModel):
    """The records that refer to the record through one predicate."""

    predicate: str
    """The predicate's full IRI."""
    term: str | None
    """The Linked Art JSON-LD key the pinned context maps to it, if any."""
    count: int
    """Distinct referring records through this predicate."""
    items: list[BacklinkItem]
    """At most ``limit_per_predicate`` of them, ascending by URI."""


class BacklinkSummary(BaseModel):
    """What ``GET /api/records/{id}/backlinks`` answers."""

    predicates: list[BacklinkPredicate]
    """By ``count`` descending, then predicate."""
    total: int
    """Distinct referring records over all predicates."""


def _expand(value: str, prefixes: Mapping[str, str]) -> str:
    prefix, colon, rest = value.partition(":")
    if colon and prefix in prefixes and not rest.startswith("//"):
        return prefixes[prefix] + rest
    return value


@cache
def predicate_terms(context_version: int) -> Mapping[str, str]:
    """Full predicate IRI → the JSON-LD key the pinned context maps to it (top level first)."""
    context = load_context(context_version)["@context"]
    prefixes = {
        key: value
        for key, value in context.items()
        if isinstance(value, str) and value.endswith(("/", "#"))
    }
    terms: dict[str, str] = {}
    scoped: list[Mapping[str, Any]] = []
    for key, value in context.items():
        if isinstance(value, Mapping):
            if isinstance(value.get("@id"), str) and not key[:1].isupper():
                terms.setdefault(_expand(value["@id"], prefixes), key)
            if isinstance(value.get("@context"), Mapping):
                scoped.append(value["@context"])
    while scoped:
        inner = scoped.pop(0)
        for key, value in inner.items():
            if isinstance(value, Mapping):
                if isinstance(value.get("@id"), str):
                    terms.setdefault(_expand(value["@id"], prefixes), key)
                if isinstance(value.get("@context"), Mapping):
                    scoped.append(value["@context"])
    return terms


def _where(targets: Sequence[str], uri: str, predicate: str = "?p") -> str:
    values = " ".join(iri(target) for target in targets)
    node = string_literal(NODE_PATH)
    return (
        "WHERE {\n"
        f"  GRAPH {iri(DEFAULT_GRAPH)} {{ VALUES ?o {{ {values} }} ?s {predicate} ?o }}\n"
        f"  BIND(IF(CONTAINS(STR(?s), {node}), STRBEFORE(STR(?s), {node}), STR(?s)) AS ?r)\n"
        f"  FILTER(?r != {string_literal(uri)})\n"
        "}"
    )


def build_backlink_queries(targets: Sequence[str], uri: str) -> tuple[str, str]:
    """The grouped query and the total query (module docstring)."""
    where = _where(targets, uri)
    grouped = f"SELECT ?p (COUNT(DISTINCT ?r) AS ?n) {where}\nGROUP BY ?p"
    total = f"SELECT (COUNT(DISTINCT ?r) AS ?n) {where}"
    return grouped, total


def build_predicate_query(targets: Sequence[str], uri: str, predicate: str, limit: int) -> str:
    """The first ``limit`` referring records through ``predicate``, ascending."""
    return f"SELECT DISTINCT ?r {_where(targets, uri, iri(predicate))}\nORDER BY ?r\nLIMIT {limit}"


async def _targets(session: AsyncSession, uri: str) -> list[str]:
    aliases = await session.scalars(
        select(RecordAlias.alias_uri)
        .join(Record, Record.id == RecordAlias.record_id)
        .where(Record.uri == uri)
    )
    return [uri, *sorted(set(aliases) - {uri})]


def _first_reference(data: Any, targets: Sequence[str]) -> str | None:
    if not isinstance(data, dict):
        return None
    for item in validate_rules(data, NOTHING_KNOWN, targets):
        if item.code == RULE_DELETED_REFERENCE:
            return item.path
    return None


async def _items(
    session: AsyncSession, uris: Sequence[str], targets: Sequence[str], chain: Sequence[str]
) -> dict[str, BacklinkItem]:
    rows = await session.execute(
        select(Record.uri, Record.id, Record.type, Record.data).where(Record.uri.in_(list(uris)))
    )
    found = {row[0]: row for row in rows}
    labels = await resolve_labels(uris, chain, session)
    items: dict[str, BacklinkItem] = {}
    for uri in uris:
        row = found.get(uri)
        items[uri] = BacklinkItem(
            uri=uri,
            id=None if row is None else row[1],
            type=None if row is None else row[2],
            label=labels.get(uri),
            path=None if row is None else _first_reference(row[3], targets),
        )
    return items


async def get_backlinks(
    uri: str,
    limit_per_predicate: int = DEFAULT_LIMIT_PER_PREDICATE,
    *,
    qlever: QLeverClient,
    session: AsyncSession,
    chain: Sequence[str],
    context_version: int = 1,
) -> BacklinkSummary:
    """Return the records that refer to ``uri`` in QLever's default graph (module docstring).

    ``session`` must have nothing uncommitted: it is rolled back before QLever is asked. Raises
    ``QLeverError`` when QLever fails.
    """
    targets = await _targets(session, uri)
    await release_connection(session)
    grouped_query, total_query = build_backlink_queries(targets, uri)
    grouped = await qlever.query(grouped_query)
    counts = {
        row["p"]: row["n"]
        for row in grouped
        if isinstance(row.get("p"), str) and isinstance(row.get("n"), int) and row["n"] > 0
    }
    if not counts:
        return BacklinkSummary(predicates=[], total=0)
    totals = await qlever.query(total_query)
    total = totals[0].get("n") if totals else 0
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    listed: dict[str, list[str]] = {}
    for predicate, _ in ordered:
        rows = await qlever.query(
            build_predicate_query(targets, uri, predicate, limit_per_predicate)
        )
        listed[predicate] = sorted(
            {record_of_subject(row["r"]) for row in rows if isinstance(row.get("r"), str)}
        )
    every = sorted({item for items in listed.values() for item in items})
    items = await _items(session, every, targets, chain)
    terms = predicate_terms(context_version)
    return BacklinkSummary(
        predicates=[
            BacklinkPredicate(
                predicate=predicate,
                term=terms.get(predicate),
                count=count,
                items=[items[item] for item in listed[predicate]],
            )
            for predicate, count in ordered
        ],
        total=total if isinstance(total, int) else 0,
    )
