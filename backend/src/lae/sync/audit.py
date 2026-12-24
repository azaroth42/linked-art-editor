"""The nightly QLever consistency audit (Step 2.18, contract §3.13 item 50; scaffolding).

``audit_index`` samples ``sample`` (500) active published records outside the referrer check's
unsynced set ``S`` (``lae.curation.referrers.unsynced_records``, read before any query, with the
active index it names) and compares, for each, as RDF terms (numeric literals by value; doubles
and decimals as QLever answers the double it holds, ``_BINARY`` and ``_answered``; an integer
QLever cannot hold likewise, by the double the index has for it, ``lae.rdf.index_form``):

- **found**: the triples of the active index in its default graph whose subject is the record URI
  or under ``<uri>/node/``; and the triples of the record URI in the graph of the search triples;
- **expected**: the stored lines of the record's latest revision when it has an outbox event
  above the active index's ``built_through`` (or ``built_through`` is unknown, a legacy index):
  those are the triples the worker sent; else the export's expansion of ``records.data``
  (``lae.bootstrap.export.expand_record``), which is what the build loaded. That second case is
  skipped (and counted) when the active index's ``expander_version`` is not ``EXPANDER_VERSION``.
  The search triples expected are those derived from the same lines (``lae.rdf.search_form``,
  ADR-0074). That part is skipped (and counted, ``skipped_search``) when the search version of
  the index is not the running code's: nothing is claimed about such an index.

Each record that differs gets one ``admin_audit_log`` entry ``qlever.audit`` (``after``: record
id, missing and extra counts, the first 20 of each). It writes nothing else and repairs nothing
(``qa_findings`` takes over in Phase 3). The job ``qlever_audit`` runs it daily; ``lae qlever
audit [--sample N]`` on demand.
"""

from __future__ import annotations

import math
import struct
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from uuid import UUID

import pyoxigraph
import zstandard
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.admin.audit import write_admin_audit
from lae.bootstrap.export import expand_record
from lae.curation.referrers import ReferrersUnavailable, unsynced_records
from lae.logging import get_logger
from lae.rdf import EXPANDER_VERSION, decompress
from lae.rdf.index_form import INTEGER_TYPES, fits_index, held_double
from lae.rdf.search_form import SEARCH_GRAPH, SEARCH_VERSION, search_triples
from lae.sparql import DEFAULT_GRAPH, iri
from lae.sync.active import IndexClients
from lae.sync.qlever_client import QLeverClient, parse_term
from lae.sync.search_graph import read_search_version

AUDIT_SAMPLE: Final = 500
"""Records compared per run."""
LISTED: Final = 20
"""Missing and extra triples named in one audit entry (each)."""
AUDIT_ACTION: Final = "qlever.audit"

logger = get_logger(__name__)

_XSD: Final = "http://www.w3.org/2001/XMLSchema#"
_NUMERIC: Final = INTEGER_TYPES | {_XSD + "decimal", _XSD + "double", _XSD + "float"}
_STRING: Final = _XSD + "string"
_DOUBLE: Final = _XSD + "double"
_FLOAT: Final = _XSD + "float"
_DECIMAL: Final = _XSD + "decimal"
_BINARY: Final = frozenset({_DOUBLE, _DECIMAL})
"""Datatypes QLever (0.6) holds as one double of 60 bits: it reads ``xsd:double`` and
``xsd:decimal`` (from its build input and from ``INSERT DATA`` alike) into the same value
(``lae.rdf.index_form.held_double``) and answers either as an ``xsd:decimal``, so both compare by
what it answers for that value (``_answered``; issues #294 and #293)."""
_ANSWERED_DIGITS: Final = 13
"""Significant digits in QLever's answer for a double that is not a whole number."""

_SAMPLE: Final = text(
    "SELECT id, uri, data::text AS data, context_version, version FROM records "
    "WHERE status = 'active' AND version >= 1 AND NOT (id = ANY(CAST(:unsynced AS uuid[]))) "
    "ORDER BY random() LIMIT :limit"
)
_CHANGED_SINCE_BUILD: Final = text(
    "SELECT EXISTS (SELECT 1 FROM outbox_events WHERE record_id = :id AND id > :built_through)"
)
_LATEST_LINES: Final = text(
    "SELECT ntriples_zstd FROM record_revisions WHERE record_id = :id AND version = :version"
)

Term = tuple[Any, ...]
"""A comparable RDF term: ``("iri", value)``, ``("number", Decimal)`` (a double, decimal or
float as QLever answers it, ``_answered``), or ``("literal", lexical, language, datatype)``."""
TripleKey = tuple[Term, Term, Term]


@dataclass(slots=True)
class AuditSummary:
    """What one audit run found (the job's result)."""

    generation: int | None = None
    sampled: int = 0
    matched: int = 0
    mismatched: int = 0
    skipped_expander: int = 0
    """Records whose expected triples would be the build's expansion under another expander."""
    skipped_unexpandable: int = 0
    """Records whose expected triples cannot be had: the expansion fails, or the stored lines
    of the latest revision cannot be read."""
    skipped_search: int = 0
    """Records compared without their search triples: the index has none, or another version's."""
    unsynced: int = 0
    """Size of ``S`` (records left out because their events are not all in the index)."""
    seconds: float = 0.0
    records: list[str] = field(default_factory=list)
    """Ids of the records that differ."""

    def as_json(self) -> dict[str, Any]:
        return asdict(self)


def _answered(value: float) -> float:
    """The number QLever 0.6 answers for the double ``value`` it was given, measured on 0.6.0.

    It holds ``held_double(value)`` (the lowest four mantissa bits dropped). A whole number is
    answered with all its digits (``"12345678901234565120.0"``), any other with 13 significant
    digits (``"73.06411821064"`` for ``7.306411821064384E1``, ``"59.4"`` for ``5.94E1``, held as
    ``59.39999999999998``). An answer read back gives itself, so both sides of the comparison go
    through here. Two doubles that agree in those 13 digits cannot be told apart in the index.
    """
    held = held_double(value)
    if math.isinf(held) or held == math.floor(held):
        return held
    return float(f"{held:.{_ANSWERED_DIGITS}g}")


def _floating_term(lexical: str, datatype: str) -> Term | None:
    """An ``xsd:double``, ``xsd:decimal`` or ``xsd:float`` by the number QLever answers for it
    (``_answered``): the expander writes a double with 16 significant digits
    (``8.800000000000001E0``) and QLever answers ``"8.8"^^xsd:decimal`` for the double it holds,
    which differ as decimals (``_BINARY``)."""
    try:
        value = float(lexical.strip())
    except ValueError:
        return None
    if datatype == _FLOAT:
        value = struct.unpack("f", struct.pack("f", value))[0]
    if math.isnan(value):
        return ("number", "NaN")
    if math.isinf(value):
        return ("number", "INF" if value > 0 else "-INF")
    return ("number", Decimal(_answered(value)))


def _beyond_index(number: Decimal) -> bool:
    """An integer QLever cannot hold, which the index has as a double (``lae.rdf.index_form``)."""
    return number == number.to_integral_value() and not fits_index(int(number))


def _literal_term(lexical: str, language: str | None, datatype: str | None) -> Term:
    if language:
        return ("literal", lexical, language.lower(), None)
    datatype = datatype or _STRING
    if datatype in _BINARY or datatype == _FLOAT:
        term = _floating_term(lexical, datatype)
        if term is not None:
            return term
    elif datatype in _NUMERIC:
        try:
            number = Decimal(lexical.strip())
        except InvalidOperation:
            pass
        else:
            if datatype in INTEGER_TYPES and _beyond_index(number):
                # The index holds a double for it (lae.rdf.index_form, ADR-0069).
                return _floating_term(lexical, _DOUBLE) or ("number", number)
            return ("number", number)
    return ("literal", lexical, None, datatype)


def term_of(node: Any) -> Term:
    """A ``pyoxigraph`` term as a comparable ``Term``."""
    if isinstance(node, pyoxigraph.NamedNode):
        return ("iri", node.value)
    if isinstance(node, pyoxigraph.Literal):
        datatype = node.datatype.value if node.datatype is not None else None
        return _literal_term(node.value, node.language, datatype)
    return ("other", str(node))


def cell_term(cell: str | None) -> Term:
    """A QLever result cell as a comparable ``Term``."""
    if cell is None:
        return ("unbound",)
    kind, value, language, datatype = parse_term(cell)
    if kind == "iri":
        return ("iri", value)
    return _literal_term(value, language, datatype)


def triples_of(lines: Iterable[str]) -> dict[TripleKey, str]:
    """Canonical N-Triples lines → comparable triple → the line (for the report)."""
    found: dict[TripleKey, str] = {}
    for line in lines:
        for quad in pyoxigraph.parse(line.encode(), format=pyoxigraph.RdfFormat.N_TRIPLES):
            found[(term_of(quad.subject), term_of(quad.predicate), term_of(quad.object))] = line
    return found


def index_query(uri: str) -> str:
    """The triples of the default graph whose subject is ``uri`` or under ``<uri>/node/``.

    The nodes are a range of IRIs (``0`` is the character after ``/``), which QLever finds in its
    sorted vocabulary; ``STRSTARTS`` read every subject and timed out on 5M records.
    """
    triple = f"GRAPH {iri(DEFAULT_GRAPH)} {{ ?s ?p ?o }}"
    return (
        "SELECT ?s ?p ?o WHERE {\n"
        f"  {{ SELECT ?s ?p ?o WHERE {{ VALUES ?s {{ {iri(uri)} }} {triple} }} }}\n"
        "  UNION\n"
        f"  {{ SELECT ?s ?p ?o WHERE {{ {triple} "
        f"FILTER(?s >= {iri(uri + '/node/')} && ?s < {iri(uri + '/node0')}) }} }}\n"
        "}"
    )


def search_query(uri: str) -> str:
    """The search triples of the record ``uri`` in the index."""
    return (
        f"SELECT ?s ?p ?o WHERE {{ VALUES ?s {{ {iri(uri)} }} "
        f"GRAPH {iri(SEARCH_GRAPH)} {{ ?s ?p ?o }} }}"
    )


def _cell_line(row: dict[str, str | None]) -> str:
    return " ".join(str(row.get(name)) for name in ("s", "p", "o")) + " ."


async def found_triples(client: QLeverClient, query: str) -> dict[TripleKey, str]:
    """The triples ``query`` finds in the index, as comparable triples (→ a printable line)."""
    rows = await client.query_cells(query)
    return {
        (cell_term(row.get("s")), cell_term(row.get("p")), cell_term(row.get("o"))): _cell_line(row)
        for row in rows
    }


async def _expected_lines(
    session: AsyncSession, row: Any, built_through: int | None, expander_version: int | None
) -> list[str] | None:
    """The lines the index should hold for ``row``; ``None``: skipped (another expander)."""
    changed = built_through is None or bool(
        await session.scalar(_CHANGED_SINCE_BUILD, {"id": row.id, "built_through": built_through})
    )
    if changed:
        blob = await session.scalar(_LATEST_LINES, {"id": row.id, "version": row.version})
        if blob is None:
            return []
        return [line for line in decompress(blob).decode().splitlines() if line]
    if expander_version != EXPANDER_VERSION:
        return None
    lines, _ = expand_record(row.uri, row.data, row.context_version)
    return lines


async def audit_index(
    sessions: async_sessionmaker[AsyncSession],
    clients: IndexClients,
    *,
    sample: int = AUDIT_SAMPLE,
) -> AuditSummary:
    """Run the audit (module docstring); return its summary. Raises ``QLeverError`` when the index
    cannot be asked and ``ReferrersUnavailable`` when the active index cannot be read."""
    started = time.perf_counter()
    summary = AuditSummary()
    async with sessions() as session:
        unsynced, mark = await unsynced_records(session, clients)  # before any query
        assert mark.index is not None
        index = mark.index
        client = clients.client(index)
        if client is None:
            raise ReferrersUnavailable("qlever_not_configured")
        summary.generation = index.generation
        summary.unsynced = len(unsynced)
        rows = (await session.execute(_SAMPLE, {"unsynced": list(unsynced), "limit": sample})).all()
        await session.rollback()
        try:
            with_search = await read_search_version(client) == SEARCH_VERSION
            for row in rows:
                summary.sampled += 1
                try:
                    lines = await _expected_lines(
                        session, row, index.built_through, index.expander_version
                    )
                except (ValueError, RuntimeError, zstandard.ZstdError) as error:
                    # Also a stored revision that cannot be read: one record must not end
                    # the audit of the others.
                    logger.warning(
                        "qlever_audit_unexpandable", record_id=str(row.id), error=str(error)[:300]
                    )
                    summary.skipped_unexpandable += 1
                    continue
                if lines is None:
                    summary.skipped_expander += 1
                    continue
                expected = triples_of(lines)
                found = await found_triples(client, index_query(row.uri))
                if with_search:
                    expected |= triples_of(search_triples(row.uri, lines))
                    found |= await found_triples(client, search_query(row.uri))
                else:
                    summary.skipped_search += 1
                missing = sorted(expected[key] for key in expected.keys() - found.keys())
                extra = sorted(found[key] for key in found.keys() - expected.keys())
                if not missing and not extra:
                    summary.matched += 1
                    continue
                summary.mismatched += 1
                summary.records.append(str(row.id))
                await _report(session, row.id, row.uri, index.generation, missing, extra)
        finally:
            await client.aclose()
    summary.seconds = round(time.perf_counter() - started, 2)
    logger.info("qlever_audit", **{k: v for k, v in summary.as_json().items() if k != "records"})
    return summary


async def _report(
    session: AsyncSession,
    record_id: UUID,
    uri: str,
    generation: int,
    missing: list[str],
    extra: list[str],
) -> None:
    await write_admin_audit(
        session,
        actor_id=None,
        action=AUDIT_ACTION,
        target=str(record_id),
        after={
            "record_id": str(record_id),
            "uri": uri,
            "generation": generation,
            "missing_count": len(missing),
            "extra_count": len(extra),
            "missing": missing[:LISTED],
            "extra": extra[:LISTED],
        },
    )
    await session.commit()
