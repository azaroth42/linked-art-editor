"""Is this record referenced? The referrer check of delete (Step 2.5) and merge (Step 2.6).

Contract ``docs/contracts/2.5-delete-protection.md`` §2.2 and §3.2; ADR-0044.

**Definition.** A record ``U`` is referenced when (a) some *other* record ``R`` with
``status = active`` and ``version >= 1`` has, in its current published data (``records.data``),
an object below the root whose ``id`` is one of ``U``'s targets (its URI and its aliases), or
(b) a Value Set lists one of the targets: a ``vocabulary_terms`` row, or a value in any list of
``vocabularies.rule``. Drafts do not count; ``vocabulary_membership`` does not count.

QLever lags PostgreSQL (decision A2). So ``find_referrers`` asks the index only about records
whose index state is known to be current and asks PostgreSQL about the rest, in this order,
inside the caller's transaction, which already holds ``U``'s row ``FOR UPDATE``
(``lae.db.locks``):

- **S1. Guard.** No QLever, an unfinished bulk load (``bootstrap_rewrite_since``), or a bulk
  load completed after the snapshot the index was built from (``bootstrap_loaded_at`` later
  than ``qlever_index_watermark_time``, or the latter absent) refuses.
- **S2. Unsynced set ``S``**, from PostgreSQL *before* any QLever query: the records with an
  outbox event above the watermark, or whose latest event is not ``done``. Every other record
  is in the index exactly at its current version (or not at all, if deleted or merged). More
  than ``UNSYNCED_LIMIT`` refuses.
- **S3. Targets:** ``U.uri`` and every ``record_aliases.alias_uri`` of ``U``.
- **S4. Index part** (QLever, default graph only): subjects of triples whose object is a
  target, cut before ``/node/``, without ``U`` and without the records of ``S``.
- **S5. Watermark re-read.** Lower than in S2, another watermark time, or another generation of
  the active index (``sync_state.qlever_active``, Step 2.18): the index was swapped during the
  check; S1-S5 run again, at most ``CHECK_ATTEMPTS`` times.
- **S6. PostgreSQL part:** the records of ``S`` other than ``U`` that are active, published and
  refer to a target in ``records.data``.
- **S7. Value Sets** that list a target.

Any doubt refuses with ``ReferrersUnavailable``; the check never answers "not referenced"
without having looked. It writes nothing and locks nothing.

**The index S4 asks** (Step 2.18, contract ``docs/contracts/2.18-qlever-blue-green.md`` §2.6).
The caller passes ``IndexClients`` (a factory), not a client. S2 reads the watermark, its time
and the active index descriptor in one statement (``SyncMark``); S4 queries the client of
*that* index (``clients.client(mark.index)``), so the index part and the unsynced set always
belong to the same generation, even when a swap commits between S2 and S4: S5 then sees the
new generation and the check runs again.

**``list_referrers``** (Step 2.6, contract 2.6 §2.3) runs the same steps S1-S7 (shared code)
for merge, which must rewrite every referrer: S4 runs only a listing query (``LIMIT limit + 1``,
no count), and the URIs it gives are mapped to the ``records.id`` of active, published rows (a
URI without one is dropped and logged ``referrer_without_active_row``). ``exceeded`` when the
two parts together have more than ``limit`` records, or when the listing filled its ``LIMIT``
(the index then has more than ``limit`` distinct referring URIs, so the set cannot be known
complete). ``find_referrers`` keeps its count query and its answers.

**``unlocked``** (``list_referrers``, ``list_uri_referrers``; issue #357): for a caller whose answer
is only a selection or a preview. The session gives its connection back before S4, so none is held
while QLever answers, and the query tells QLever when to stop (ADR-0071). The steps are the same:
under ``READ COMMITTED`` every statement sees its own snapshot with or without the release. Delete,
merge and the revert of an import hold row locks across S4 and must not use it (ADR-0044).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import Text, Uuid, bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from lae.bootstrap.common import (
    BOOTSTRAP_LOADED_AT,
    BOOTSTRAP_REWRITE_SINCE,
    QLEVER_INDEX_WATERMARK,
    QLEVER_INDEX_WATERMARK_TIME,
)
from lae.db.models import Record, RecordAlias, SyncState, Vocabulary, VocabularyTerm
from lae.db.session import release_connection
from lae.ids import NODE_PATH
from lae.labels.refs import reference_ids
from lae.logging import get_logger
from lae.sparql import DEFAULT_GRAPH, iri, string_literal
from lae.sync.active import ACTIVE_KEY, ActiveIndex, ActiveIndexError, IndexClients
from lae.sync.qlever_client import QLeverClient, QLeverError

REFERRERS_LISTED: Final = 25
"""Referring record URIs named in a refusal."""

UNSYNCED_LIMIT: Final = 5000
"""More unsynced records than this: the check refuses (503 ``sync_backlog``)."""

CHECK_ATTEMPTS: Final = 3
"""Runs of S1-S5 when the index changed during the check."""

QUERY_TIMEOUT_S: Final = 10.0
"""Seconds each QLever query of the check may take (the client is built with it)."""

UNLOCKED_QUERY_TIMEOUT_S: Final = 9.5
"""QLever's own limit for the query of an ``unlocked`` check: just under ``QUERY_TIMEOUT_S``, so
that QLever stops first (ADR-0071)."""

Reason = Literal[
    "qlever_not_configured",
    "qlever_unavailable",
    "index_behind_load",
    "sync_backlog",
    "index_changed",
]

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class SyncMark:
    """``(qlever_index_watermark, qlever_index_watermark_time, qlever_active)`` as read in one
    statement; ``None`` when absent.

    ``watermark`` is ``None`` also when the stored value is not an integer; ``time`` is the
    stored JSON value (an ISO 8601 string, or ``None``). ``generation`` is the active index's
    (0 without a ``qlever_active`` row) and ``index`` its descriptor (``None`` when read without
    ``IndexClients``).
    """

    watermark: int | None
    time: Any
    generation: int = 0
    index: ActiveIndex | None = None


@dataclass(frozen=True, slots=True)
class Referrers:
    """What refers to a record."""

    total: int
    """Distinct referring records (index part plus PostgreSQL part)."""
    records: tuple[str, ...]
    """Their URIs, ascending, at most ``REFERRERS_LISTED``."""
    vocabularies: tuple[str, ...]
    """Ids of the Value Sets that list the record, ascending."""

    @property
    def blocking(self) -> bool:
        """True when the record must not be deleted."""
        return self.total > 0 or bool(self.vocabularies)


@dataclass(frozen=True, slots=True)
class ReferrerSet:
    """Every record that refers to a record, up to a limit (``list_referrers``)."""

    records: frozenset[UUID]
    """Referring records (active, ``version >= 1``), never the record itself."""
    uris: tuple[str, ...]
    """Their URIs, ascending."""
    vocabularies: tuple[str, ...]
    """Value Sets that list the record (S7), ascending."""
    exceeded: bool
    """More than ``limit`` referring records: ``records`` is incomplete."""


class ReferrersUnavailable(Exception):  # noqa: N818  (the contract's name)
    """What refers to the record cannot be determined now; ``reason`` says why."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason: Reason = reason


def record_of_subject(subject: str) -> str:
    """The record URI a triple subject belongs to: ``subject`` cut before its first ``/node/``."""
    record, separator, _ = subject.partition(NODE_PATH)
    return record if separator else subject


# -- sync_state --------------------------------------------------------------------------------


async def _sync_state(session: AsyncSession, keys: Iterable[str]) -> dict[str, Any]:
    rows = await session.execute(
        select(SyncState.key, SyncState.value).where(SyncState.key.in_(list(keys)))
    )
    return {row[0]: row[1] for row in rows}


def _mark(state: Mapping[str, Any], clients: IndexClients | None = None) -> SyncMark:
    """The mark of one read; an unreadable ``qlever_active`` is ``qlever_unavailable``."""
    watermark = state.get(QLEVER_INDEX_WATERMARK)
    if isinstance(watermark, bool) or not isinstance(watermark, int):
        watermark = None
    raw = state.get(ACTIVE_KEY)
    generation = raw.get("generation") if isinstance(raw, dict) else 0
    index = None
    if clients is not None:
        try:
            index = clients.index_of(raw)
        except ActiveIndexError as error:
            logger.error("qlever_active_unreadable", error=str(error)[:500])
            raise ReferrersUnavailable("qlever_unavailable") from error
        generation = index.generation
    if isinstance(generation, bool) or not isinstance(generation, int):
        generation = -1  # unreadable: never equal to a readable one
    return SyncMark(watermark, state.get(QLEVER_INDEX_WATERMARK_TIME), generation, index)


async def _read_mark(session: AsyncSession, clients: IndexClients | None = None) -> SyncMark:
    """The watermark, its time and the active index, in one statement."""
    keys = (QLEVER_INDEX_WATERMARK, QLEVER_INDEX_WATERMARK_TIME, ACTIVE_KEY)
    return _mark(await _sync_state(session, keys), clients)


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


async def _guard(session: AsyncSession) -> None:
    """S1 (after the QLever check): refuse while the index can lack bulk-loaded records."""
    state = await _sync_state(
        session, (BOOTSTRAP_REWRITE_SINCE, BOOTSTRAP_LOADED_AT, QLEVER_INDEX_WATERMARK_TIME)
    )
    if BOOTSTRAP_REWRITE_SINCE in state:
        raise ReferrersUnavailable("index_behind_load")
    if BOOTSTRAP_LOADED_AT in state:
        loaded_at = _instant(state[BOOTSTRAP_LOADED_AT])
        snapshot_at = _instant(state.get(QLEVER_INDEX_WATERMARK_TIME))
        # An unreadable value is a doubt, and a doubt refuses.
        if loaded_at is None or snapshot_at is None or snapshot_at < loaded_at:
            raise ReferrersUnavailable("index_behind_load")


# -- S2: the unsynced set ----------------------------------------------------------------------

_UNSYNCED: Final = text(
    """
    SELECT record_id FROM outbox_events WHERE id > :watermark
    UNION
    SELECT e.record_id FROM outbox_events AS e
    WHERE e.status <> 'done'
      AND NOT EXISTS (
        SELECT 1 FROM outbox_events AS later WHERE later.record_id = e.record_id AND later.id > e.id
      )
    LIMIT :limit
    """
)


async def unsynced_records(
    session: AsyncSession, clients: IndexClients | None = None
) -> tuple[frozenset[UUID], SyncMark]:
    """Return ``S`` (step S2) and the ``SyncMark`` it was read against.

    ``S`` = every ``record_id`` with an outbox event whose id is above the watermark (absent: 0),
    or whose event with the highest id is not ``done``. A dead letter followed by a ``done``
    event leaves the record outside ``S``: that event replaced its triples. At most
    ``UNSYNCED_LIMIT + 1`` ids are read: more than ``UNSYNCED_LIMIT`` means the check refuses.
    """
    mark = await _read_mark(session, clients)
    rows = await session.execute(
        _UNSYNCED, {"watermark": mark.watermark or 0, "limit": UNSYNCED_LIMIT + 1}
    )
    return frozenset(row[0] for row in rows), mark


_IS_UNSYNCED: Final = text(
    """
    SELECT EXISTS (
      SELECT 1 FROM outbox_events AS e
      WHERE e.record_id = :id AND (
        e.id > coalesce(
          (SELECT CASE WHEN jsonb_typeof(value) = 'number' THEN value::bigint END
           FROM sync_state WHERE key = :watermark_key),
          0)
        OR (e.status <> 'done' AND NOT EXISTS (
          SELECT 1 FROM outbox_events AS later
          WHERE later.record_id = e.record_id AND later.id > e.id))
      )
    )
    """
)


async def is_unsynced(session: AsyncSession, record_id: UUID) -> bool:
    """Whether the record is in ``S`` (step S2) now, in one statement.

    The answer lasts as long as the caller holds the record's row lock: every writer of an event
    takes it (contract 1.11 item 10).
    """
    return bool(
        await session.scalar(
            _IS_UNSYNCED, {"id": record_id, "watermark_key": QLEVER_INDEX_WATERMARK}
        )
    )


def _swapped(before: SyncMark, after: SyncMark) -> bool:
    """S5: the watermark went down, the watermark time changed, or the active index's generation
    changed (a swap or a rollback, Step 2.18); a higher watermark is fine."""
    return (
        (after.watermark or 0) < (before.watermark or 0)
        or after.time != before.time
        or after.generation != before.generation
    )


# -- S3: targets -------------------------------------------------------------------------------


async def _targets(session: AsyncSession, record: Record) -> list[str]:
    aliases = await session.scalars(
        select(RecordAlias.alias_uri).where(RecordAlias.record_id == record.id)
    )
    return [record.uri, *sorted(set(aliases) - {record.uri})]


# -- S4: the index part ------------------------------------------------------------------------


def _sparql_iris(targets: Iterable[str]) -> list[str]:
    """The targets that can be written as IRIs (one that cannot is not in the index either)."""
    written: list[str] = []
    for target in targets:
        try:
            written.append(iri(target))
        except ValueError:
            logger.warning("referrer_target_not_an_iri", target=target)
    return written


def _where(targets: Iterable[str], excluded: Iterable[str]) -> str:
    """The ``WHERE`` clause of step S4 (every value through ``iri`` or ``string_literal``)."""
    values = " ".join(_sparql_iris(targets))
    node = string_literal(NODE_PATH)
    not_in = ", ".join(string_literal(uri) for uri in sorted(set(excluded)))
    # Nothing excluded (``list_uri_referrers`` with an empty unsynced set): no filter.
    keep = f"  FILTER(?r NOT IN ({not_in}))\n" if not_in else ""
    return (
        "WHERE {\n"
        f"  GRAPH {iri(DEFAULT_GRAPH)} {{ VALUES ?o {{ {values} }} ?s ?p ?o }}\n"
        f"  BIND(IF(CONTAINS(STR(?s), {node}), STRBEFORE(STR(?s), {node}), STR(?s)) AS ?r)\n"
        f"{keep}"
        "}"
    )


def build_listing_query(targets: Iterable[str], excluded: Iterable[str], limit: int) -> str:
    """The listing query of step S4: distinct referring record URIs, ascending, ``LIMIT limit``."""
    return f"SELECT DISTINCT ?r {_where(targets, excluded)}\nORDER BY ?r\nLIMIT {int(limit)}"


def build_referrer_queries(targets: Iterable[str], excluded: Iterable[str]) -> tuple[str, str]:
    """The count query and the listing query of step S4.

    ``targets`` are the record's URI and aliases; ``excluded`` the record URIs that do not
    count (the record itself and the records of ``S``). Every value goes through ``iri`` or
    ``string_literal``.
    """
    count = f"SELECT (COUNT(DISTINCT ?r) AS ?n) {_where(targets, excluded)}"
    return count, build_listing_query(targets, excluded, REFERRERS_LISTED)


async def _query(qlever: QLeverClient, sparql: str) -> list[dict[str, Any]]:
    """Run one query of step S4; a ``QLeverError`` is ``qlever_unavailable``."""
    try:
        return await qlever.query(sparql)
    except QLeverError as error:
        logger.warning("referrer_check_qlever_failed", error=str(error)[:500])
        raise ReferrersUnavailable("qlever_unavailable") from error


def _listed_uris(rows: Iterable[Mapping[str, Any]]) -> list[str]:
    return sorted({row["r"] for row in rows if isinstance(row.get("r"), str)})


async def _index_part(
    qlever: QLeverClient, targets: list[str], excluded: Collection[str]
) -> tuple[int, list[str]]:
    count_query, list_query = build_referrer_queries(targets, excluded)
    counted = await _query(qlever, count_query)
    listed = await _query(qlever, list_query)
    n = counted[0].get("n") if len(counted) == 1 else None
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        # A COUNT always answers one row with an integer. Anything else is not an answer to
        # the question (another service at the URL, a cut-off body): a doubt, and a doubt
        # refuses. It is never read as "no referrer".
        logger.warning("referrer_check_count_unreadable", rows=len(counted), value=repr(n)[:100])
        raise ReferrersUnavailable("qlever_unavailable")
    return n, _listed_uris(listed)


def _index_listing(limit: int) -> IndexQuery[list[str]]:
    """S4 of ``list_referrers``: the listing query alone, ``LIMIT limit + 1``."""

    async def listing(
        qlever: QLeverClient, targets: list[str], excluded: Collection[str]
    ) -> list[str]:
        return _listed_uris(await _query(qlever, build_listing_query(targets, excluded, limit + 1)))

    return listing


async def _uris_of(session: AsyncSession, ids: Collection[UUID]) -> set[str]:
    if not ids:
        return set()
    rows = await session.scalars(
        select(Record.uri).where(Record.id == bindparam("ids", type_=ARRAY(Uuid)).any_()),
        {"ids": sorted(ids)},
    )
    return set(rows)


# -- S6: the PostgreSQL part -------------------------------------------------------------------

_UNSYNCED_REFERRERS: Final = text(
    """
    SELECT id, uri, data FROM records
    WHERE id = ANY(:ids) AND id <> :self AND status = 'active' AND version >= 1
      AND jsonb_path_exists(data, '$.**.id ? (@ == $t[*])', jsonb_build_object('t', :targets))
    """
).bindparams(
    bindparam("ids", type_=ARRAY(Uuid)),
    bindparam("self", type_=Uuid),
    bindparam("targets", type_=JSONB),
)
"""Candidates of ``S``: any ``id`` member equal to a target (the root's too, so a superset)."""


async def _postgres_rows(
    session: AsyncSession, record: Record, unsynced: Collection[UUID], targets: list[str]
) -> list[tuple[UUID, str]]:
    """S6: ``(id, uri)`` of the records of ``S`` that refer to a target, ascending by URI."""
    return await _postgres_rows_except(session, record.id, unsynced, targets)


async def _postgres_rows_except(
    session: AsyncSession, self_id: UUID | None, unsynced: Collection[UUID], targets: list[str]
) -> list[tuple[UUID, str]]:
    """S6 without the record ``self_id`` (``None``: every record of ``S`` is a candidate)."""
    candidates = sorted(set(unsynced) - ({self_id} if self_id is not None else set()))
    if not candidates:
        return []
    rows = await session.execute(
        _UNSYNCED_REFERRERS,
        {"ids": candidates, "self": self_id or _NO_RECORD, "targets": targets},
    )
    wanted = set(targets)
    # The exact test: an object below the root, outside @context (lae.labels.refs).
    return sorted(
        ((row_id, uri) for row_id, uri, data in rows if reference_ids(data) & wanted),
        key=lambda pair: pair[1],
    )


async def _postgres_part(
    session: AsyncSession, record: Record, unsynced: Collection[UUID], targets: list[str]
) -> list[str]:
    return [uri for _, uri in await _postgres_rows(session, record, unsynced, targets)]


# -- S7: Value Sets ----------------------------------------------------------------------------


async def _value_sets(session: AsyncSession, targets: list[str]) -> list[str]:
    found = set(
        await session.scalars(
            select(VocabularyTerm.vocabulary_id).where(
                VocabularyTerm.uri == bindparam("targets", type_=ARRAY(Text)).any_()
            ),
            {"targets": targets},
        )
    )
    wanted = set(targets)
    rules = await session.execute(
        select(Vocabulary.id, Vocabulary.rule).where(Vocabulary.rule.is_not(None))
    )
    for vocabulary_id, rule in rules:
        listed = (
            value
            for values in (rule.values() if isinstance(rule, Mapping) else ())
            if isinstance(values, list)
            for value in values
        )
        if any(isinstance(value, str) and value in wanted for value in listed):
            found.add(vocabulary_id)
    return sorted(found)


# -- the check ---------------------------------------------------------------------------------

type IndexQuery[T] = Callable[[QLeverClient, list[str], Collection[str]], Awaitable[T]]
"""Step S4: ``(qlever, targets, excluded)`` → what the index says."""


async def _indexed[T](
    session: AsyncSession,
    record: Record,
    qlever: IndexClients | None,
    index: IndexQuery[T],
    *,
    unlocked: bool = False,
) -> tuple[T, frozenset[UUID], list[str]]:
    """Steps S1-S5; return the index part, the unsynced set ``S`` and the targets."""

    async def targets_of() -> list[str]:
        return await _targets(session, record)

    return await _indexed_for(session, record.uri, targets_of, qlever, index, unlocked=unlocked)


async def _indexed_for[T](
    session: AsyncSession,
    self_uri: str | None,
    targets_of: Callable[[], Awaitable[list[str]]],
    qlever: IndexClients | None,
    index: IndexQuery[T],
    *,
    unlocked: bool = False,
) -> tuple[T, frozenset[UUID], list[str]]:
    """Steps S1-S5 for the targets ``targets_of()`` gives (S3), without ``self_uri``.

    S4 asks the index named by the mark S2 read (``qlever.client(mark.index)``), never the
    active index read anew.
    """
    if qlever is None:
        raise ReferrersUnavailable("qlever_not_configured")
    for _ in range(CHECK_ATTEMPTS):
        await _guard(session)  # S1
        unsynced, mark = await unsynced_records(session, qlever)  # S2: before any QLever query
        assert mark.index is not None
        client = qlever.client(
            mark.index, query_timeout=UNLOCKED_QUERY_TIMEOUT_S if unlocked else None
        )
        if client is None:
            raise ReferrersUnavailable("qlever_not_configured")
        if len(unsynced) > UNSYNCED_LIMIT:
            raise ReferrersUnavailable("sync_backlog")
        targets = await targets_of()  # S3
        excluded = {*(await _uris_of(session, unsynced))}
        if self_uri is not None:
            excluded.add(self_uri)
        if unlocked:
            await release_connection(session)  # not held while QLever works
        found = await index(client, targets, excluded)  # S4: the index of S2's mark
        if not _swapped(mark, await _read_mark(session, qlever)):  # S5
            return found, unsynced, targets
        logger.info("referrer_check_index_changed", watermark=mark.watermark)
    raise ReferrersUnavailable("index_changed")


async def find_referrers(
    session: AsyncSession, record: Record, qlever: IndexClients | None
) -> Referrers:
    """Return what refers to ``record`` (steps S1-S7 of the module docstring).

    Precondition: the caller's transaction holds ``record``'s row ``FOR UPDATE``. Nothing is
    locked, written or committed here. Raises ``ReferrersUnavailable``.
    """
    (indexed, listed), unsynced, targets = await _indexed(session, record, qlever, _index_part)
    pending = await _postgres_part(session, record, unsynced, targets)  # S6
    vocabularies = await _value_sets(session, targets)  # S7
    return Referrers(
        total=indexed + len(pending),
        records=tuple(sorted({*listed, *pending})[:REFERRERS_LISTED]),
        vocabularies=tuple(vocabularies),
    )


_NO_RECORD: Final = UUID(int=0)
"""Stands for "no record to leave out" in ``_UNSYNCED_REFERRERS`` (no row has this id)."""

_ACTIVE_ROWS: Final = text(
    """
    SELECT id, uri FROM records
    WHERE uri = ANY(:uris) AND status = 'active' AND version >= 1
    """
).bindparams(bindparam("uris", type_=ARRAY(Text)))


async def _active_ids(session: AsyncSession, uris: Collection[str]) -> dict[str, UUID]:
    """URI → ``records.id`` of the active, published rows among ``uris``."""
    if not uris:
        return {}
    rows = await session.execute(_ACTIVE_ROWS, {"uris": sorted(uris)})
    return {row[1]: row[0] for row in rows}


async def list_referrers(
    session: AsyncSession,
    record: Record,
    qlever: IndexClients | None,
    *,
    limit: int,
    unlocked: bool = False,
) -> ReferrerSet:
    """Return every record that refers to ``record``, up to ``limit`` (module docstring).

    The steps and the definition are ``find_referrers``'. Precondition, when the answer decides
    something: the caller's transaction holds ``record``'s row ``FOR UPDATE``. Without a lock
    (a merge plan) the answer is advisory. With ``unlocked`` (module docstring) ``session`` must
    have nothing uncommitted and ``record`` must be detached from it: it is rolled back before
    QLever is asked. Raises ``ReferrersUnavailable``.
    """
    listed, unsynced, targets = await _indexed(
        session, record, qlever, _index_listing(limit), unlocked=unlocked
    )
    found = await _active_ids(session, listed)
    for uri in sorted(set(listed) - set(found)):
        logger.warning("referrer_without_active_row", uri=uri)
    pending = await _postgres_rows(session, record, unsynced, targets)  # S6
    vocabularies = await _value_sets(session, targets)  # S7
    by_id = {record_id: uri for uri, record_id in found.items()}
    by_id.update(pending)
    by_id.pop(record.id, None)
    return ReferrerSet(
        records=frozenset(by_id),
        uris=tuple(sorted(by_id.values())),
        vocabularies=tuple(vocabularies),
        exceeded=len(listed) > limit or len(by_id) > limit,
    )


async def list_uri_referrers(
    session: AsyncSession,
    targets: Collection[str],
    qlever: IndexClients | None,
    *,
    limit: int,
    unlocked: bool = False,
) -> ReferrerSet:
    """Return every record that refers to one of ``targets`` (any URIs), up to ``limit``.

    ``list_referrers``' steps S1-S7 with the targets given instead of a record's URI and
    aliases, and no record left out: the batch find-and-replace (Step 2.8) uses it to find
    every record that cites a term, or a Set, whether or not the target is a record. Without a
    lock the answer is a selection, not a guarantee (the caller reads each record again).
    With ``unlocked`` (module docstring) ``session`` must have nothing uncommitted: it is rolled
    back before QLever is asked. Raises ``ReferrersUnavailable``.
    """
    wanted = sorted(set(targets))

    async def targets_of() -> list[str]:
        return wanted

    listed, unsynced, _ = await _indexed_for(
        session, None, targets_of, qlever, _index_listing(limit), unlocked=unlocked
    )
    found = await _active_ids(session, listed)
    for uri in sorted(set(listed) - set(found)):
        logger.warning("referrer_without_active_row", uri=uri)
    pending = await _postgres_rows_except(session, None, unsynced, wanted)  # S6
    vocabularies = await _value_sets(session, wanted)  # S7
    by_id = {record_id: uri for uri, record_id in found.items()}
    by_id.update(pending)
    return ReferrerSet(
        records=frozenset(by_id),
        uris=tuple(sorted(by_id.values())),
        vocabularies=tuple(vocabularies),
        exceeded=len(listed) > limit or len(by_id) > limit,
    )
