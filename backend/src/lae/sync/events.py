"""Translation of outbox events into the SPARQL Update that applies them (Step 1.11 contract §2.1).

An event says that a record went from ``from_version`` to ``to_version``. Its update is built
**only from ``record_revisions``** (the stored canonical N-Triples and JSON-LD of those versions)
and ``records.uri``: ``records.data`` is never read and nothing is expanded, so the translation
of an event is the same whenever it is made, however many versions were published since
(contract §3 item 1). The worker trusts ``payload.drift_check`` as publish computed it.

``translate_event`` gives an ``IndexUpdate``: what the event does to the two graphs the worker
writes, the default graph (the record's own triples) and ``SEARCH_GRAPH`` (its search triples,
``lae.rdf.search_form``, ADR-0074), as sets. ``combine`` merges the updates of a batch and
``render`` writes one as SPARQL, in at most four operations.

There are four modes (``choose_mode``, item 2), with ``S(l)`` the search triples of the lines ``l``:

- ``INSERT``: a first publish (``from_version`` NULL). ``INSERT DATA`` of every line of
  ``to_version`` and of their search triples; no revision 0 is looked up.
- ``DIFF``: ``DELETE DATA (old - new) ; INSERT DATA (new - old)`` between the stored lines of
  ``from_version`` and ``to_version``, and the same between ``S(old)`` and ``S(new)``. Valid only
  when QLever holds exactly the lines of ``from_version`` (item 6); an empty diff renders as
  ``""``, nothing to send.
- ``REPLACE``: every triple of every subject the record may have in the default graph is deleted,
  and every triple of the record's URI in the search graph; then ``INSERT DATA`` of every line of
  ``to_version`` and ``S`` of them. Chosen when ``drift_check`` is set,
  when the stored lines of ``from_version`` are empty (a bulk-loaded version that could not be
  expanded), or when the record's previous event is a dead letter (``unhealed``, item 5).
- ``RETRACT``: the deletions of ``REPLACE`` alone, for a ``delete`` event.

**The last event on a triple decides** (``combine``; contract 2.20d §2.3, ADR-0074 item 7). The
events of a batch become one update in which each triple is retracted, deleted or inserted as the
last event that touches it says. That is not a net difference between the first and the last
version, which contract 1.11 item 9 forbids: no deletion is dropped because a later one makes it
unnecessary, no insertion because the triple is "already there". So the combined update has the
effect of the separate ones **from any state of the index**, and repeating a batch, or sending
one again that was applied in part, converges as before (item 17). One harmless exception: when
two different lines are one value to QLever (``"1.0"`` and ``"1.00"`` as ``xsd:double``), the
combined update can keep a triple the separate ones would have lost although the record has it.

**The target must have search triples** (``with_search``; ``lae.sync.search_graph``): the worker
passes ``True`` only for an index whose search version is the running code's; ``False`` leaves the
three search fields empty.

The subjects retracted (item 4) are the union, over every revision ``v`` with
``lo <= v <= from_version``, of ``owned_subjects(jsonld_v, uri)`` and the subjects of the stored
lines of ``v``. ``lo`` is ``from_version``, lowered to the smallest
``coalesce(from_version, to_version)`` of the run of ``failed`` events of the record directly
before this one: those were never applied, so QLever may still hold any version from ``lo`` on.
The subjects never come from ``to_version`` alone or from the current data, so a node the edit
removed is still retracted.

**After a rebuild** (Step 2.18, ``docs/contracts/2.18-qlever-blue-green.md`` §3.3, ADR-0059).
``translate_event`` takes the target index's ``built_through`` (``lae.sync.active``: the export
watermark the index was built from; ``None`` for the legacy index, which keeps the translation
above exactly). With an integer ``B``, a record's first event above ``B`` is a ``REPLACE`` (item
13: the index holds the export's re-expansion of the record, which need not equal the stored
lines of ``from_version``), and only dead letters above ``B`` widen the replace or make an event
``unhealed`` (item 14: the build already holds the record's data at ``B``).

``translate_event`` raises ``EventError`` (``lae.sync.errors``) with ``LAE-SYNC-001`` (a revision
or the record row is missing), ``-002`` (stored bytes unreadable, a subject not an IRI) or
``-003`` (an event this step cannot translate).
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final
from uuid import UUID

import asyncpg
import orjson
import zstandard

from lae.db.models import OutboxEventKind
from lae.rdf import decompress, diff_triples, owned_subjects, parse_ntriples
from lae.rdf.canonical import check_lines
from lae.rdf.index_form import index_lines
from lae.rdf.search_form import search_triples
from lae.sparql.terms import iri
from lae.sparql.updates import render_update
from lae.sync.errors import REVISION_MISSING, UNREADABLE, UNTRANSLATABLE, EventError

UPDATE_SEPARATOR: Final = " ;\n"
"""Between two operations of one update."""

EVENT_COLUMNS: Final = (
    "id, kind::text AS kind, record_id, from_version, to_version, payload::text AS payload, "
    "attempts, created_at"
)
"""The ``outbox_events`` columns ``event_from_row`` reads."""

_DETAIL_CHARS: Final = 500


class Mode(StrEnum):
    """How one event is applied to QLever."""

    INSERT = "insert"  # insert every to_version triple
    DIFF = "diff"  # delete (old - new), insert (new - old)
    REPLACE = "replace"  # retract the subjects, insert every to_version triple
    RETRACT = "retract"  # retract the subjects


@dataclass(frozen=True, slots=True)
class Event:
    """One ``outbox_events`` row, as read."""

    id: int
    kind: OutboxEventKind
    record_id: UUID
    from_version: int | None
    to_version: int | None
    drift_check: bool  # payload.get("drift_check") is True
    attempts: int
    created_at: datetime


def event_from_row(row: Mapping[str, Any]) -> Event:
    """Build an ``Event`` from a row selected with ``EVENT_COLUMNS``."""
    payload = json.loads(row["payload"]) if row["payload"] is not None else {}
    drift_check = isinstance(payload, dict) and payload.get("drift_check") is True
    return Event(
        id=row["id"],
        kind=OutboxEventKind(row["kind"]),
        record_id=row["record_id"],
        from_version=row["from_version"],
        to_version=row["to_version"],
        drift_check=drift_check,
        attempts=row["attempts"],
        created_at=row["created_at"],
    )


def _untranslatable(event: Event) -> EventError:
    return EventError(UNTRANSLATABLE, event=event.id, kind=event.kind.value)


def check_translatable(event: Event) -> None:
    """Raise ``LAE-SYNC-003`` for an event this step cannot translate (before any read)."""
    if event.kind == OutboxEventKind.PUBLISH and event.to_version is None:
        raise _untranslatable(event)
    if event.kind == OutboxEventKind.DELETE and event.from_version is None:
        raise _untranslatable(event)
    if event.kind not in (OutboxEventKind.PUBLISH, OutboxEventKind.DELETE):
        raise _untranslatable(event)


def choose_mode(
    event: Event, *, unhealed: bool, old_lines_empty: bool, first_touch: bool = False
) -> Mode:
    """Return the mode of ``event`` (contract §3 item 2); ``LAE-SYNC-003`` if there is none.

    ``unhealed``: the record's previous event is a dead letter (item 5). ``old_lines_empty``:
    the stored N-Triples of ``from_version`` are empty. ``first_touch``: the record's first
    event after the build of the target index (contract 2.18 §3.3 item 13). Each is ignored
    where it cannot matter (a first publish has nothing to retract; a delete always retracts).
    """
    check_translatable(event)
    if event.kind == OutboxEventKind.DELETE:
        return Mode.RETRACT
    if event.from_version is None:
        return Mode.INSERT
    if event.drift_check or unhealed or old_lines_empty or first_touch:
        return Mode.REPLACE
    return Mode.DIFF


def _subject(line: str) -> str:
    return line[1 : line.index(">")]


def subjects_of(lines: Iterable[str]) -> set[str]:
    """Return the subject IRI of each canonical N-Triples line (``<s> <p> <o> .``)."""
    return {_subject(line) for line in lines}


_NONE: Final[frozenset[str]] = frozenset()


@dataclass(frozen=True, slots=True)
class IndexUpdate:
    """What one event, or a batch of them, does to the index: retract, then delete, then insert.

    Lines are canonical and in their index form (``lae.rdf.index_form``). No line is in both the
    delete and the insert set of a graph.
    """

    retract: frozenset[str] = _NONE
    """Subjects: all their triples in the default graph go."""
    retract_search: frozenset[str] = _NONE
    """Record URIs: all their triples in ``SEARCH_GRAPH`` go."""
    delete: frozenset[str] = _NONE
    insert: frozenset[str] = _NONE
    delete_search: frozenset[str] = _NONE
    insert_search: frozenset[str] = _NONE


def _index_form(lines: Iterable[str]) -> frozenset[str]:
    return frozenset(index_lines(check_lines(lines)))


def build_index_update(
    mode: Mode,
    *,
    uri: str,
    old_lines: Collection[str],
    new_lines: Collection[str],
    retract_subjects: Iterable[str],
    with_search: bool,
) -> IndexUpdate:
    """The update of one event of the record ``uri`` (module docstring).

    ``old_lines`` is used by ``DIFF`` only, ``new_lines`` by every mode but ``RETRACT``,
    ``retract_subjects`` by ``REPLACE`` and ``RETRACT``. The search triples are derived from the
    canonical lines, not from their index form. Raises ``ValueError`` for a line that is not
    canonical or a subject that is not a writable IRI.
    """

    def search(lines: Iterable[str]) -> frozenset[str]:
        return _index_form(search_triples(uri, lines)) if with_search else _NONE

    if mode == Mode.INSERT:
        return IndexUpdate(insert=_index_form(new_lines), insert_search=search(new_lines))
    if mode == Mode.DIFF:
        # Compared in index form: two lines the index holds as one triple are one triple here.
        delete, insert = diff_triples(_index_form(old_lines), _index_form(new_lines))
        delete_search, insert_search = diff_triples(search(old_lines), search(new_lines))
        return IndexUpdate(
            delete=delete,
            insert=insert,
            delete_search=delete_search,
            insert_search=insert_search,
        )
    retract = frozenset(retract_subjects)
    retract_search = frozenset({uri}) if with_search else _NONE
    for subject in retract | retract_search:
        iri(subject)
    if mode == Mode.RETRACT:
        return IndexUpdate(retract=retract, retract_search=retract_search)
    return IndexUpdate(
        retract=retract,
        retract_search=retract_search,
        insert=_index_form(new_lines),
        insert_search=search(new_lines),
    )


class _Graph:
    """The three sets of one graph while ``combine`` builds them."""

    def __init__(self) -> None:
        self.retract: set[str] = set()
        self.delete: set[str] = set()
        self.insert: dict[str, set[str]] = {}  # by subject, so that a retraction finds its lines

    def add(self, retract: frozenset[str], delete: frozenset[str], insert: frozenset[str]) -> None:
        for subject in retract:
            self.insert.pop(subject, None)
        self.retract |= retract
        for line in delete:
            self.insert.get(_subject(line), set()).discard(line)
        self.delete |= delete
        self.delete -= insert
        for line in insert:
            self.insert.setdefault(_subject(line), set()).add(line)

    def inserted(self) -> frozenset[str]:
        return frozenset(line for lines in self.insert.values() for line in lines)


def combine(updates: Iterable[IndexUpdate]) -> IndexUpdate:
    """One update with the effect of ``updates`` one after the other, from any state of the index.

    The last word on each triple wins (module docstring). For each update in turn, in each graph:
    *retract* ``R`` removes the lines of the subjects in ``R`` from ``insert`` and adds ``R`` to
    ``retract``; *delete* ``D`` removes ``D`` from ``insert`` and adds it to ``delete``; *insert*
    ``I`` removes ``I`` from ``delete`` and adds it to ``insert``.
    """
    own, search = _Graph(), _Graph()
    for update in updates:
        own.add(update.retract, update.delete, update.insert)
        search.add(update.retract_search, update.delete_search, update.insert_search)
    return IndexUpdate(
        retract=frozenset(own.retract),
        retract_search=frozenset(search.retract),
        delete=frozenset(own.delete),
        insert=own.inserted(),
        delete_search=frozenset(search.delete),
        insert_search=search.inserted(),
    )


def render(update: IndexUpdate) -> str:
    """``update`` as SPARQL, at most four operations; ``""`` when there is nothing to send."""
    return render_update(
        retract=update.retract,
        retract_search=update.retract_search,
        delete=update.delete,
        insert=update.insert,
        delete_search=update.delete_search,
        insert_search=update.insert_search,
    )


# -- reading Postgres ---------------------------------------------------------------------------


def _unreadable(event: Event, version: int | None, error: Exception) -> EventError:
    return EventError(
        UNREADABLE,
        event=event.id,
        record_id=event.record_id,
        version=version,
        detail=f"{type(error).__name__}: {error}"[:_DETAIL_CHARS],
    )


def _missing(event: Event, version: int | None) -> EventError:
    return EventError(REVISION_MISSING, event=event.id, record_id=event.record_id, version=version)


def _read_lines(event: Event, version: int, blob: bytes) -> frozenset[str]:
    try:
        return parse_ntriples(decompress(blob))
    except (zstandard.ZstdError, ValueError) as error:  # UnicodeDecodeError is a ValueError
        raise _unreadable(event, version, error) from error


def _read_jsonld(event: Event, version: int, blob: bytes) -> dict[str, Any]:
    try:
        document = orjson.loads(decompress(blob))
    except (zstandard.ZstdError, ValueError) as error:  # orjson.JSONDecodeError is a ValueError
        raise _unreadable(event, version, error) from error
    if not isinstance(document, dict):
        raise _unreadable(event, version, ValueError("the JSON-LD is not an object"))
    return document


async def _record_uri(conn: asyncpg.Connection, event: Event) -> str:
    uri: str | None = await conn.fetchval("SELECT uri FROM records WHERE id = $1", event.record_id)
    if uri is None:
        raise _missing(event, None)
    return uri


async def _lines_of(conn: asyncpg.Connection, event: Event, version: int) -> frozenset[str]:
    blob = await conn.fetchval(
        "SELECT ntriples_zstd FROM record_revisions WHERE record_id = $1 AND version = $2",
        event.record_id,
        version,
    )
    if blob is None:
        raise _missing(event, version)
    return _read_lines(event, version, blob)


async def _dead_letter_floor(
    conn: asyncpg.Connection, event: Event, built_through: int | None = None
) -> int | None:
    """``None`` unless the record's previous event is ``failed`` (the event is ``unhealed``).

    Otherwise the smallest ``coalesce(from_version, to_version)`` of the run of ``failed`` events
    of the record directly before this one, i.e. of those after its last event in any other
    status (contract §3 items 4 and 5). With ``built_through`` (``B``), only ``failed`` events
    with ``id > B`` count: the index was built from data that already holds every event at or
    below ``B``, so a dead letter there is covered by the build (contract 2.18 §3.3 item 14).
    """
    row = await conn.fetchrow(
        """
        SELECT count(*) AS failed, min(coalesce(from_version, to_version)) AS floor
        FROM outbox_events
        WHERE record_id = $1 AND id < $2 AND status = 'failed'
          AND id > coalesce(
            (SELECT max(id) FROM outbox_events
             WHERE record_id = $1 AND id < $2 AND status <> 'failed'),
            0)
          AND ($3::bigint IS NULL OR id > $3)
        """,
        event.record_id,
        event.id,
        built_through,
    )
    if row is None or row["failed"] == 0:
        return None
    floor: int | None = row["floor"]
    return floor


async def _retract_subjects(
    conn: asyncpg.Connection, event: Event, uri: str, low: int, high: int
) -> set[str]:
    """Every subject of revisions ``low..high`` (owned subjects of the JSON-LD, line subjects)."""
    rows = await conn.fetch(
        "SELECT version, ntriples_zstd, jsonld_zstd FROM record_revisions "
        "WHERE record_id = $1 AND version BETWEEN $2 AND $3 ORDER BY version",
        event.record_id,
        low,
        high,
    )
    found = {row["version"] for row in rows}
    for version in range(low, high + 1):
        if version not in found:
            raise _missing(event, version)
    subjects: set[str] = set()
    for row in rows:
        version = row["version"]
        of_version = owned_subjects(_read_jsonld(event, version, row["jsonld_zstd"]), uri)
        of_version |= subjects_of(_read_lines(event, version, row["ntriples_zstd"]))
        for subject in of_version:
            try:
                iri(subject)
            except ValueError as error:
                raise _unreadable(event, version, error) from error
        subjects |= of_version
    return subjects


async def _first_touch(conn: asyncpg.Connection, event: Event, built_through: int) -> bool:
    """Whether the record has no event with ``built_through < id < event.id`` (any status)."""
    earlier: bool = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM outbox_events WHERE record_id = $1 AND id > $2 AND id < $3)",
        event.record_id,
        built_through,
        event.id,
    )
    return not earlier


async def translate_event(
    conn: asyncpg.Connection,
    event: Event,
    *,
    with_search: bool,
    built_through: int | None = None,
) -> IndexUpdate:
    """Return the ``IndexUpdate`` of ``event`` (an empty one if there is nothing to send).

    Only reads Postgres (``records.uri``, ``record_revisions``, earlier ``outbox_events`` of the
    record). Raises ``EventError``.

    ``built_through`` is the target index's ``built_through`` (``lae.sync.active``): the export
    watermark it was built from. ``None`` (a legacy index) is today's translation exactly. With
    an integer ``B`` (contract 2.18 §3.3): a record's first event above ``B`` is a ``REPLACE``
    (``RETRACT`` for a delete), because the index holds the export's re-expansion of the record,
    which need not be the stored lines of ``from_version``; and dead letters at or below ``B``
    are covered by the build (``_dead_letter_floor``).

    ``with_search``: the target index has current search triples (module docstring).
    """
    check_translatable(event)
    uri = await _record_uri(conn, event)
    floor = None
    first_touch = False
    if event.from_version is not None:
        floor = await _dead_letter_floor(conn, event, built_through)
        if built_through is not None:
            first_touch = await _first_touch(conn, event, built_through)
    new_lines: frozenset[str] = frozenset()
    if event.kind == OutboxEventKind.PUBLISH:
        assert event.to_version is not None  # check_translatable
        new_lines = await _lines_of(conn, event, event.to_version)
    old_lines: frozenset[str] = frozenset()
    if event.kind == OutboxEventKind.PUBLISH and event.from_version is not None:
        old_lines = await _lines_of(conn, event, event.from_version)
    mode = choose_mode(
        event, unhealed=floor is not None, old_lines_empty=not old_lines, first_touch=first_touch
    )
    subjects: set[str] = set()
    if mode in (Mode.REPLACE, Mode.RETRACT):
        assert event.from_version is not None  # REPLACE and RETRACT need a previous version
        low = event.from_version if floor is None else min(event.from_version, floor)
        subjects = await _retract_subjects(conn, event, uri, low, event.from_version)
    try:
        return build_index_update(
            mode,
            uri=uri,
            old_lines=old_lines,
            new_lines=new_lines,
            retract_subjects=subjects,
            with_search=with_search,
        )
    except ValueError as error:  # already checked; kept as a diagnostic rather than a crash
        raise _unreadable(event, event.to_version, error) from error
