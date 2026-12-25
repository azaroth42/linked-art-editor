"""Manual merge and unmerge (Phase 2 Step 2.6; spec §3.4; contract 2.6; ADR-0045).

``plan_merge`` previews merging record **A** (the source) into record **B** (the target);
``execute_merge`` carries a plan out; ``unmerge`` undoes one merge batch. Phase 3 imports this
module (the path is fixed), so every function checks its permission itself and owns its
transactions, as ``lae.curation.delete.delete_record`` does.

**The merge transaction** (contract §3.2; READ COMMITTED; one transaction per attempt):

1. Before it, without locks: the candidate referrers ``C0`` (``list_referrers``, minus B) and
   ``T``, the rows the merged document cites outside ``{A, B} ∪ C0``.
2. **L1**, one ``lock_records`` call: A, B and ``C`` ``FOR UPDATE``, ``T`` ``FOR SHARE``. No
   ``records`` row is locked afterwards.
3. Re-checks under the locks: A and B active, published, at the plan's versions, of one class;
   every record the merged document cites still active (or merged into B, which ``equivalent``
   may name), and no cited row created since.
4. **L2**, one statement: the ``crdt_drafts`` rows of the ``FOR UPDATE`` set, in UUID order. A
   draft with edits on A or B refuses (``LAE-MERGE-001``); drafts without edits are discarded.
5. The exact referrers ``C'`` (``list_referrers`` under the locks). **Lock-set closure:** a
   referrer outside ``C`` can only have committed before A was locked (rule R, ADR-0044), so the
   transaction rolls back and starts again with ``C ∪ C'``; ``LOCK_SET_ATTEMPTS`` transactions
   in all, then ``LAE-MERGE-007``.
6. Back-fill of bulk-loaded versions; the batch row with its complete manifest; then the
   writes, referrers ascending, A's label row, B, A; the drafts; the audit entry.

Everything is one transaction: any exception rolls it all back. SQLSTATE ``40P01`` repeats it,
``WRITE_ATTEMPTS`` transactions in all. After the commit the rooms of discarded drafts are
closed (best effort).

**The referrer rewrite** (§3.3) is an id substitution: in R's current ``records.data``, every
reference whose ``id`` is A's URI or an alias gets B's URI and loses ``_label``; nothing else
changes (no ``normalize_refs``, no deduplication, no reordering).

**Unmerge** (§3.5) restores every record the merge wrote that nobody changed since to its exact
data before the merge, as new forward versions, and names what it leaves. Last in, first out per
target; B's own edits since the merge are undone only with ``discard_target_edits``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Final
from uuid import UUID

import orjson
from pydantic import BaseModel
from sqlalchemy import Text, Uuid, bindparam, delete, exists, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.admin.audit import write_admin_audit
from lae.api.errors import ApiError
from lae.api.records import not_found
from lae.auth import CurrentUser
from lae.auth.errors import permission_denied
from lae.collab.notify import Notice, RecordMerged, RecordUnmerged, emit, record_targets
from lae.crdt import store
from lae.crdt.client import CrdtWsClient
from lae.curation.delete import referrers_unavailable
from lae.curation.merge_document import (
    FieldChoice,
    FieldPlanError,
    effective_field_plan,
    merge_documents,
)
from lae.curation.merge_errors import (
    ACTIVE_DRAFT,
    DIFFERENT_CLASSES,
    IN_VALUE_SET,
    INVALID_MERGED_DOCUMENT,
    MERGE_CODES,
    NOT_MERGEABLE,
    TOO_MANY_REFERRERS,
    active_draft,
    already_undone,
    bad_field_plan,
    changed_since_plan,
    different_classes,
    in_value_set,
    later_merge,
    merge_error,
    not_mergeable,
    referrer_not_expandable,
    referrers_unstable,
    same_record,
    state_moved,
    target_edited,
    too_many_referrers,
    unknown_batch,
)
from lae.curation.referrers import ReferrersUnavailable, list_referrers
from lae.curation.resolve import MergeEnd, merge_ends, resolve_merged_references
from lae.db.locks import SharedRow, lock_records
from lae.db.models import (
    CrdtDraft,
    EntityLabel,
    MergeBatch,
    OutboxEvent,
    OutboxEventKind,
    Record,
    RecordAlias,
    RecordRevision,
    RecordStatus,
    RevisionKind,
)
from lae.ids import new_uuid7, node_iri
from lae.labels.normalize import known_reference_ids, normalize_refs
from lae.labels.refs import iter_reference_pointers, reference_ids, rewrite_references
from lae.labels.upsert import upsert_entity_labels_for_record
from lae.logging import bind_log_context, get_logger
from lae.projection import ProjectionError, canonical_json, hydrate
from lae.publish.service import (
    _insert_loaded_revision,
    _is_deadlock,
    _render,
    _render_loaded,
    _Rendered,
)
from lae.rdf import ExpansionError, canonical_ntriples, compress, decompress
from lae.settings import Settings
from lae.sync.active import IndexClients
from lae.validation import Diagnostic, load_reference_facts, validate_document
from lae.validation.diagnostics import ordered
from lae.validation.expansion import expansion_diagnostic
from lae.vocab.equivalents import Equivalents
from lae.vocab.recognised import recognised_in

MERGE_PERMISSION: Final = "merge"
UNMERGE_PERMISSION: Final = "unmerge"
WRITE_ATTEMPTS: Final = 3
"""Transactions in all on SQLSTATE 40P01, as publish and delete."""
LOCK_SET_ATTEMPTS: Final = 3
"""Transactions in all when the lock set grows under the locks (§3.1 item 2)."""
MANIFEST_FORMAT: Final = 1

REFERRER_SAMPLE: Final = 25
"""Referring record URIs a plan names."""

MERGE_ACTION: Final = "record.merge"
UNMERGE_ACTION: Final = "record.unmerge"

SUMMARIES: Final = {
    RevisionKind.MERGE_SOURCE: "merge:source",
    RevisionKind.MERGE_TARGET: "merge:target",
    RevisionKind.MERGE_REFERRER: "merge:referrer",
    RevisionKind.UNMERGE_SOURCE: "unmerge:source",
    RevisionKind.UNMERGE_TARGET: "unmerge:target",
    RevisionKind.UNMERGE_REFERRER: "unmerge:referrer",
}
"""``record_revisions.summary`` of each kind this module writes (the kind identifies it)."""

PLAN_ORDER: Final = (*MERGE_CODES, "LAE-REC-008")
"""The order of ``MergePlan.blocking`` (contract §2.7)."""

logger = get_logger(__name__)

__all__ = [
    "LOCK_SET_ATTEMPTS",
    "MANIFEST_FORMAT",
    "MERGE_PERMISSION",
    "UNMERGE_PERMISSION",
    "WRITE_ATTEMPTS",
    "DanglingReference",
    "FieldChoice",
    "LeftReason",
    "LeftReferrer",
    "MergePlan",
    "MergeResult",
    "PlanProblem",
    "ResolvedReference",
    "UnmergeResult",
    "execute_merge",
    "plan_merge",
    "rewrite_referrer",
    "unmerge",
]


# -- models ------------------------------------------------------------------------------------


class PlanProblem(BaseModel):
    """One reason the plan cannot be executed."""

    code: str
    """An ``LAE-MERGE-*`` code of contract §2.7, or ``LAE-REC-008``."""
    params: dict[str, Any]


class MergePlan(BaseModel):
    """What merging the source into the target would do (nothing written)."""

    source_id: UUID
    source_uri: str
    source_version: int
    target_id: UUID
    target_uri: str
    target_version: int
    type: str
    """``records.type`` of the target (and of the source, unless ``LAE-MERGE-003``)."""
    field_plan: dict[str, FieldChoice]
    """The effective choice for every property."""
    merged: dict[str, Any]
    """The target's next data, before ``normalize_refs``."""
    diagnostics: list[Diagnostic]
    """``validate_document(merged, target_uri, facts)``, ordered."""
    referrers: int
    """Referring records found (advisory: read without locks)."""
    referrer_sample: list[str]
    """Their first 25 URIs, ascending."""
    self_references: list[str]
    """JSON Pointers of references to the target in ``merged``."""
    value_set_warnings: list[str]
    """Ids of the Value Sets the source is in and the target is not."""
    blocking: list[PlanProblem]
    """In the order of contract §2.7; empty when the plan can be executed."""


class MergeResult(BaseModel):
    """What ``execute_merge`` did."""

    merge_batch_id: UUID
    source_version: int
    target_version: int
    referrers: list[UUID]
    """Rewritten, ascending."""
    kept_drafts: list[UUID]
    """Referrers whose draft with edits was kept."""
    discarded_drafts: list[UUID]
    """Records whose draft without edits was discarded."""


class LeftReason(StrEnum):
    """Why an unmerge left a referrer pointing at the target."""

    CHANGED = "changed"
    EDITED_DRAFT = "edited_draft"
    NOT_ACTIVE = "not_active"


class LeftReferrer(BaseModel):
    id: UUID
    reason: LeftReason


class ResolvedReference(BaseModel):
    record_id: UUID
    uri: str
    now: str


class DanglingReference(BaseModel):
    record_id: UUID
    uri: str


class UnmergeResult(BaseModel):
    """What ``unmerge`` did (or, for a dry run, would do now)."""

    merge_batch_id: UUID
    reverted_at: datetime | None
    """``None`` for a dry run."""
    source_version: int
    target_version: int
    restored: list[UUID]
    """Referrers restored, ascending."""
    left: list[LeftReferrer]
    """Referrers left pointing at the target, ascending by id."""
    resolved: list[ResolvedReference]
    """References in restored data rewritten to a merge end."""
    dangling: list[DanglingReference]
    """References in restored data to records deleted since."""
    discarded_drafts: list[UUID]
    target_edits_discarded: bool


# -- shared helpers ----------------------------------------------------------------------------


def _require(user: CurrentUser, permission: str) -> None:
    if not user.has(permission):
        raise permission_denied([permission], [permission])


def problem_error(problem: PlanProblem) -> ApiError:
    """The error a blocking problem of a plan is raised as."""
    if problem.code == "LAE-REC-008":
        return referrers_unavailable(str(problem.params.get("reason")))
    return merge_error(problem.code, problem.params)


def rewrite_referrer(
    data: Mapping[str, Any], source_ids: Collection[str], target_uri: str
) -> tuple[dict[str, Any], list[str]]:
    """Return ``data`` with every reference to ``source_ids`` pointing at ``target_uri`` (and
    without its ``_label``), and the JSON Pointers of those references in document order.

    An id substitution and nothing else (contract §3.3): no other key or object changes, so
    the pointers are the same in the data before and after. ``data`` is not modified.
    """
    wanted = set(source_ids)
    paths = [pointer for pointer, ref in iter_reference_pointers(data) if ref["id"] in wanted]

    def to_target(reference: dict[str, Any]) -> dict[str, Any]:
        if reference["id"] in wanted:
            reference["id"] = target_uri
            reference.pop("_label", None)
        return reference

    return rewrite_references(data, to_target), paths


async def _aliases(session: AsyncSession, record_id: UUID) -> list[str]:
    rows = await session.scalars(
        select(RecordAlias.alias_uri).where(RecordAlias.record_id == record_id)
    )
    return sorted(rows)


async def _source_ids(session: AsyncSession, record: Record) -> set[str]:
    """E: the source's URI and its aliases."""
    return {record.uri, *(await _aliases(session, record.id))}


_ROWS_BY_URI: Final = text(
    "SELECT id, uri, status::text, version FROM records WHERE uri = ANY(:uris)"
).bindparams(bindparam("uris", type_=ARRAY(Text)))


async def _rows_by_uri(
    session: AsyncSession, uris: Collection[str]
) -> dict[UUID, tuple[str, RecordStatus, int]]:
    """``records.id`` → ``(uri, status, version)`` of the rows whose URI is in ``uris``."""
    if not uris:
        return {}
    rows = await session.execute(_ROWS_BY_URI, {"uris": sorted(uris)})
    return {row[0]: (row[1], RecordStatus(row[2]), row[3]) for row in rows}


@dataclass(frozen=True, slots=True)
class _Draft:
    record_id: UUID
    draft_epoch: int
    last_update_id: int

    @property
    def edited(self) -> bool:
        return self.last_update_id > 0


_LOCK_DRAFTS: Final = text(
    "SELECT record_id, draft_epoch, last_update_id FROM crdt_drafts "
    "WHERE record_id = ANY(:ids) ORDER BY record_id FOR UPDATE"
).bindparams(bindparam("ids", type_=ARRAY(Uuid)))


async def _lock_drafts(session: AsyncSession, ids: Collection[UUID]) -> dict[UUID, _Draft]:
    """L2: lock the ``crdt_drafts`` rows of ``ids`` in UUID order, in one statement."""
    rows = await session.execute(_LOCK_DRAFTS, {"ids": sorted(ids)})
    return {row[0]: _Draft(row[0], row[1], row[2]) for row in rows}


async def _drafts(session: AsyncSession, ids: Collection[UUID]) -> dict[UUID, _Draft]:
    """The ``crdt_drafts`` rows of ``ids`` (no lock; advisory)."""
    rows = await session.execute(
        select(CrdtDraft.record_id, CrdtDraft.draft_epoch, CrdtDraft.last_update_id).where(
            CrdtDraft.record_id.in_(list(ids))
        )
    )
    return {row[0]: _Draft(row[0], row[1], row[2]) for row in rows}


async def _has_revision(session: AsyncSession, record: Record) -> bool:
    found = await session.scalar(
        select(
            exists().where(
                RecordRevision.record_id == record.id, RecordRevision.version == record.version
            )
        )
    )
    return bool(found)


async def _back_fill(session: AsyncSession, record: Record, context_version: int) -> bool:
    """Insert the revision of a bulk-loaded current version if it has none (decision A9);
    return the ``drift_check`` answer of that back-fill (``False`` when there was none)."""
    if await _has_revision(session, record):
        return False
    return await _insert_loaded_revision(session, record, record.updated_at, context_version)


async def _revision_json(session: AsyncSession, record_id: UUID, version: int) -> dict[str, Any]:
    blob = await session.scalar(
        select(RecordRevision.jsonld_zstd).where(
            RecordRevision.record_id == record_id, RecordRevision.version == version
        )
    )
    if blob is None:
        raise RuntimeError(f"{record_id}: revision {version} is missing")
    document: dict[str, Any] = orjson.loads(decompress(blob))
    return document


def _event(
    kind: OutboxEventKind,
    record: Record,
    previous: int,
    context_version: int,
    drift_check: bool,
    batch_id: UUID,
) -> OutboxEvent:
    """An outbox event from ``previous`` to ``record.version`` (written under the row lock)."""
    return OutboxEvent(
        kind=kind,
        record_id=record.id,
        from_version=previous,
        to_version=record.version,
        payload={
            "context_version": context_version,
            "drift_check": drift_check,
            "merge_batch_id": str(batch_id),
        },
    )


def _revision(
    record: Record,
    rendered: _Rendered,
    kind: RevisionKind,
    user: CurrentUser,
    batch_id: UUID,
    context_version: int,
    accepted_warnings: list[dict[str, str]] | None = None,
) -> RecordRevision:
    return RecordRevision(
        record_id=record.id,
        version=record.version,
        kind=kind,
        ntriples_zstd=rendered.ntriples_zstd,
        jsonld_zstd=rendered.jsonld_zstd,
        context_version=context_version,
        authors=[user.id],
        published_by=user.id,
        summary=SUMMARIES[kind],
        accepted_warnings=accepted_warnings or [],
        merge_batch_id=batch_id,
    )


async def _close_rooms(crdt: CrdtWsClient, discarded: Mapping[UUID, int], log_event: str) -> None:
    """After the commit: close the rooms of the discarded drafts (best effort)."""
    for record_id, epoch in sorted(discarded.items()):
        try:
            await crdt.close(record_id, discard=True, draft_epoch=epoch)
        except Exception as error:
            logger.warning(log_event, closed_record_id=str(record_id), error=repr(error))


class _LockSetGrew(Exception):  # noqa: N818  (control flow, not an error)
    """Under the locks, the transaction found rows it must hold and did not lock."""

    def __init__(self, missing: Collection[UUID]) -> None:
        super().__init__(len(missing))
        self.missing = frozenset(missing)


async def _retrying[R](
    sessions: async_sessionmaker[AsyncSession],
    work: Any,
    lock_set: set[UUID],
    *,
    deadlock_event: str,
) -> R:
    """Run ``work(session, lock_set)`` in a transaction until it commits (contract §3.1).

    ``_LockSetGrew`` rolls back and runs it again with the missing rows added, at most
    ``LOCK_SET_ATTEMPTS`` transactions (then 409 ``LAE-MERGE-007``); SQLSTATE ``40P01`` rolls
    back and runs it again, at most ``WRITE_ATTEMPTS`` transactions.
    """
    rounds = deadlocks = 0
    while True:
        try:
            async with sessions() as session, session.begin():
                result: R = await work(session, frozenset(lock_set))
            return result
        except _LockSetGrew as grew:
            rounds += 1
            logger.info("merge_lock_set_retried", round=rounds, added=len(grew.missing))
            if rounds >= LOCK_SET_ATTEMPTS:
                raise referrers_unstable(LOCK_SET_ATTEMPTS) from grew
            lock_set |= grew.missing
        except DBAPIError as error:
            deadlocks += 1
            if not _is_deadlock(error) or deadlocks >= WRITE_ATTEMPTS:
                raise
            logger.warning(deadlock_event, attempt=deadlocks)


# -- plan --------------------------------------------------------------------------------------


async def _label_of(session: AsyncSession, record: Record) -> str | None:
    """A's label for the ``equivalent`` entry: its label row, else its root ``_label``."""
    found = await session.scalar(
        select(EntityLabel.default_label).where(EntityLabel.uri == record.uri)
    )
    if isinstance(found, str) and found:
        return found
    label = record.data.get("_label")
    return label if isinstance(label, str) and label else None


async def _vocab_ids(session: AsyncSession, uri: str) -> set[str]:
    found = await session.scalar(select(EntityLabel.vocab_ids).where(EntityLabel.uri == uri))
    return set(found or ())


def _problem_order(problem: PlanProblem) -> int:
    return PLAN_ORDER.index(problem.code) if problem.code in PLAN_ORDER else len(PLAN_ORDER)


def _record_problem(record: Record) -> PlanProblem | None:
    if record.status is RecordStatus.ACTIVE and record.version >= 1:
        return None
    return PlanProblem(
        code=NOT_MERGEABLE,
        params={"id": str(record.id), "status": record.status.value, "version": record.version},
    )


def _merged_problems(
    merged: dict[str, Any], target_uri: str, diagnostics: list[Diagnostic]
) -> list[PlanProblem]:
    """``LAE-MERGE-008``: a violation, or a document a room cannot hydrate."""
    violations = [item for item in diagnostics if item.severity == "violation"]
    if violations:
        return [
            PlanProblem(
                code=INVALID_MERGED_DOCUMENT,
                params={"diagnostics": [item.model_dump(mode="json") for item in violations]},
            )
        ]
    try:
        hydrate(merged, target_uri)
    except ProjectionError as error:
        return [PlanProblem(code=INVALID_MERGED_DOCUMENT, params={"projection_code": error.code})]
    return []


async def plan_merge(
    source_id: UUID,
    target_id: UUID,
    field_plan: Mapping[str, FieldChoice] | None,
    user: CurrentUser,
    *,
    sessions: async_sessionmaker[AsyncSession],
    qlever: IndexClients | None,
    settings: Settings,
) -> MergePlan:
    """Preview merging ``source_id`` into ``target_id`` (read-only, no locks, one session, which
    holds no connection while QLever answers).

    Raises 403 ``LAE-AUTH-001`` without ``merge``, 404 ``LAE-REC-001`` (either id unknown) and
    422 ``LAE-MERGE-015`` (one record; a bad field plan). Every other reason not to merge is a
    ``PlanProblem`` in ``blocking``.
    """
    _require(user, MERGE_PERMISSION)
    bind_log_context(user_id=user.id, record_id=source_id)
    if source_id == target_id:
        raise same_record()
    async with sessions() as session:
        source = await session.get(Record, source_id)
        target = await session.get(Record, target_id)
        if source is None or target is None:
            raise not_found()
        try:
            effective = effective_field_plan(source.data, target.data, field_plan)
        except FieldPlanError as error:
            raise bad_field_plan(error.property) from error
        problems: list[PlanProblem] = []
        for record in (source, target):
            problem = _record_problem(record)
            if problem is not None:
                problems.append(problem)
        if source.type != target.type:
            problems.append(
                PlanProblem(
                    code=DIFFERENT_CLASSES,
                    params={"source_type": source.type, "target_type": target.type},
                )
            )
        drafts = await _drafts(session, (source.id, target.id))
        for record_id in (source.id, target.id):
            draft = drafts.get(record_id)
            if draft is not None and draft.edited:
                problems.append(
                    PlanProblem(
                        code=ACTIVE_DRAFT,
                        params={"record_id": str(record_id), "draft_epoch": draft.draft_epoch},
                    )
                )
        merged = merge_documents(
            source.data,
            target.data,
            effective,
            source_uri=source.uri,
            target_uri=target.uri,
            source_aliases=await _aliases(session, source.id),
            source_label=await _label_of(session, source),
            label_language=settings.label_language,
            known=await recognised_in(session),
            mint=lambda: node_iri(target.uri),
        )
        facts = await load_reference_facts(session, reference_ids(merged.data))
        diagnostics = ordered(
            (
                await asyncio.to_thread(
                    validate_document,
                    merged.data,
                    target.uri,
                    facts,
                    context_version=settings.context_version,
                )
            ).items
        )
        problems += await asyncio.to_thread(_merged_problems, merged.data, target.uri, diagnostics)
        referrers: list[str] = []
        session.expunge_all()  # the rows read above stay usable when the connection is released
        try:
            found = await list_referrers(
                session, source, qlever, limit=settings.merge_referrer_limit, unlocked=True
            )
        except ReferrersUnavailable as error:
            problems.append(PlanProblem(code="LAE-REC-008", params={"reason": error.reason}))
        else:
            referrers = [uri for uri in found.uris if uri != target.uri]
            if found.exceeded:
                problems.append(
                    PlanProblem(
                        code=TOO_MANY_REFERRERS, params={"limit": settings.merge_referrer_limit}
                    )
                )
            if found.vocabularies:
                problems.append(
                    PlanProblem(
                        code=IN_VALUE_SET, params={"vocabularies": list(found.vocabularies)}
                    )
                )
        warnings = sorted(
            await _vocab_ids(session, source.uri) - await _vocab_ids(session, target.uri)
        )
        return MergePlan(
            source_id=source.id,
            source_uri=source.uri,
            source_version=source.version,
            target_id=target.id,
            target_uri=target.uri,
            target_version=target.version,
            type=target.type,
            field_plan=effective,
            merged=merged.data,
            diagnostics=diagnostics,
            referrers=len(referrers),
            referrer_sample=referrers[:REFERRER_SAMPLE],
            self_references=list(merged.self_references),
            value_set_warnings=warnings,
            blocking=sorted(problems, key=_problem_order),
        )


# -- execute -----------------------------------------------------------------------------------


@dataclass(slots=True)
class _Rewrite:
    record: Record
    data: dict[str, Any]
    paths: list[str]
    previous: int


@dataclass(slots=True)
class _MergeDone:
    batch_id: UUID
    source_version: int
    target_version: int
    referrers: list[UUID]
    kept: list[UUID]
    discarded: dict[UUID, int] = field(default_factory=dict)
    """Record → the epoch of its discarded draft (for closing its room)."""


def _check_pair(source: Record | None, target: Record | None, plan: MergePlan) -> None:
    """Item 6: both exist, are active and published, at the plan's versions, of one class."""
    if source is None or target is None:
        raise not_found()
    for record in (source, target):
        if record.status is not RecordStatus.ACTIVE or record.version < 1:
            raise not_mergeable(record.id, record.status.value, record.version)
    for record, expected in ((source, plan.source_version), (target, plan.target_version)):
        if record.version != expected:
            raise changed_since_plan(record.id, record.status.value, record.version, expected)
    if source.type != target.type:
        raise different_classes(source.type, target.type)


async def _check_cited(
    session: AsyncSession,
    plan: MergePlan,
    locked: Mapping[UUID, Record],
    shared: Mapping[UUID, SharedRow],
) -> None:
    """Item 7: every row the merged document cites, other than A and B, read under its lock."""
    cited = reference_ids(plan.merged) - {plan.source_uri, plan.target_uri}
    rows = await _rows_by_uri(session, cited)
    held: dict[UUID, tuple[str, RecordStatus, int]] = {}
    for row_id, (_uri, row_status, version) in rows.items():
        if row_id in (plan.source_id, plan.target_id):
            continue
        if row_id in locked:
            record = locked[row_id]
            held[row_id] = (record.uri, record.status, record.version)
        elif row_id in shared:
            row = shared[row_id]
            held[row_id] = (row.uri, row.status, row.version)
        else:  # created since the lock set was computed
            raise changed_since_plan(row_id, row_status.value, version)
    merged_uris = [uri for uri, row_status, _ in held.values() if row_status is RecordStatus.MERGED]
    ends = await merge_ends(session, merged_uris)
    for row_id, (uri, row_status, version) in sorted(held.items()):
        if row_status is RecordStatus.DELETED or version == 0:
            raise changed_since_plan(row_id, row_status.value, version)
        if row_status is RecordStatus.MERGED:
            end = ends.get(uri)
            end_id = None if end is None else end.id
            if end_id == plan.source_id:  # A counted as merged into B
                end_id = plan.target_id
            if end_id != plan.target_id:
                raise changed_since_plan(row_id, row_status.value, version)


async def _write_referrer(
    session: AsyncSession,
    rewrite: _Rewrite,
    *,
    user: CurrentUser,
    batch_id: UUID,
    drift_check: bool,
    settings: Settings,
    known: Equivalents,
) -> None:
    """Item 13: R's next version, its ``merge_referrer`` revision, its event, its label row."""
    record = rewrite.record
    try:
        rendered = await asyncio.to_thread(
            _render, rewrite.data, record.uri, settings.context_version
        )
    except ExpansionError as error:
        raise referrer_not_expandable(record.id) from error
    record.data = rewrite.data
    record.version = rewrite.previous + 1
    record.etag = rendered.etag
    record.context_version = settings.context_version
    session.add(
        _revision(
            record,
            rendered,
            RevisionKind.MERGE_REFERRER,
            user,
            batch_id,
            settings.context_version,
        )
    )
    session.add(
        _event(
            OutboxEventKind.PUBLISH,
            record,
            rewrite.previous,
            settings.context_version,
            drift_check,
            batch_id,
        )
    )
    await session.flush()
    await upsert_entity_labels_for_record(session, record, settings.label_language, known)


async def _drop_label(session: AsyncSession, uri: str) -> None:
    """A's ``entity_labels`` row is deleted before B's data is normalized (ADR-0006)."""
    await session.execute(delete(EntityLabel).where(EntityLabel.uri == uri))


async def _write_target(
    session: AsyncSession,
    target: Record,
    plan: MergePlan,
    *,
    user: CurrentUser,
    batch_id: UUID,
    drift_check: bool,
    settings: Settings,
    known: Equivalents,
) -> None:
    """Item 13: B's next version from the plan, as publish's ``_write_record`` writes it."""
    data = normalize_refs(plan.merged, await known_reference_ids(session, plan.merged))
    try:
        rendered = await asyncio.to_thread(_render, data, target.uri, settings.context_version)
    except ExpansionError as error:
        raise merge_error(
            INVALID_MERGED_DOCUMENT,
            {
                "diagnostics": [
                    expansion_diagnostic(error, data, target.uri).model_dump(mode="json")
                ]
            },
        ) from error
    previous = target.version
    target.data = data
    target.version = previous + 1
    target.etag = rendered.etag
    target.context_version = settings.context_version
    target.draft_epoch += 1
    warnings = [
        {"code": code, "path": path}
        for path, code in sorted(
            {(item.path, item.code) for item in plan.diagnostics if item.severity == "warning"}
        )
    ]
    session.add(
        _revision(
            target,
            rendered,
            RevisionKind.MERGE_TARGET,
            user,
            batch_id,
            settings.context_version,
            warnings,
        )
    )
    session.add(
        _event(
            OutboxEventKind.PUBLISH,
            target,
            previous,
            settings.context_version,
            drift_check,
            batch_id,
        )
    )
    await session.flush()
    await upsert_entity_labels_for_record(session, target, settings.label_language, known)


async def _write_source(
    session: AsyncSession,
    source: Record,
    target_id: UUID,
    *,
    user: CurrentUser,
    batch_id: UUID,
    drift_check: bool,
) -> None:
    """Item 13: A merged into B at ``N + 1``, a tombstone-like revision and a ``delete`` event."""
    previous = source.version
    jsonld_zstd, context_version = (
        await session.execute(
            select(RecordRevision.jsonld_zstd, RecordRevision.context_version).where(
                RecordRevision.record_id == source.id, RecordRevision.version == previous
            )
        )
    ).one()
    source.status = RecordStatus.MERGED
    source.merged_into = target_id
    source.version = previous + 1
    source.draft_epoch += 1
    session.add(
        RecordRevision(
            record_id=source.id,
            version=source.version,
            kind=RevisionKind.MERGE_SOURCE,
            # What the index holds of the record at this version: nothing.
            ntriples_zstd=compress(canonical_ntriples(())),
            jsonld_zstd=jsonld_zstd,
            context_version=context_version,
            authors=[user.id],
            published_by=user.id,
            summary=SUMMARIES[RevisionKind.MERGE_SOURCE],
            accepted_warnings=[],
            merge_batch_id=batch_id,
        )
    )
    session.add(
        _event(OutboxEventKind.DELETE, source, previous, context_version, drift_check, batch_id)
    )
    await session.flush()


async def _insert_batch(session: AsyncSession, batch: MergeBatch) -> None:
    """Item 12: the batch row with its complete manifest."""
    session.add(batch)
    await session.flush()


async def _ended_epoch(session: AsyncSession, record: Record, only_epoch: int | None) -> int:
    """Delete a draft through ``store.delete_draft``; return the record's epoch afterwards."""
    ended = await store.delete_draft(session, record.id, only_epoch=only_epoch)
    if ended is None:
        raise RuntimeError(f"{record.id}: no record row while its draft was deleted")
    return ended


async def _merge_transaction(
    session: AsyncSession,
    lock_set: frozenset[UUID],
    *,
    plan: MergePlan,
    share: frozenset[UUID],
    user: CurrentUser,
    qlever: IndexClients | None,
    settings: Settings,
) -> _MergeDone:
    """Items 5-15 of contract §3.2 in the caller's transaction (``lock_set`` is ``C``)."""
    pair = {plan.source_id, plan.target_id}
    update = pair | lock_set
    records, shared = await lock_records(session, update=update, share=share - update)  # 5
    source, target = records.get(plan.source_id), records.get(plan.target_id)
    _check_pair(source, target, plan)  # 6
    assert source is not None and target is not None
    await _check_cited(session, plan, records, shared)  # 7
    drafts = await _lock_drafts(session, update)  # 8
    for record_id in sorted(pair):
        draft = drafts.get(record_id)
        if draft is not None and draft.edited:
            raise active_draft(record_id, draft.draft_epoch)
    try:  # 9
        found = await list_referrers(session, source, qlever, limit=settings.merge_referrer_limit)
    except ReferrersUnavailable as error:
        raise referrers_unavailable(error.reason) from error
    if found.exceeded:
        raise too_many_referrers(settings.merge_referrer_limit)
    if found.vocabularies:
        raise in_value_set(found.vocabularies)
    exact = set(found.records) - {plan.target_id}
    if not exact <= lock_set:
        raise _LockSetGrew(exact - lock_set)

    source_ids = await _source_ids(session, source)
    rewrites: list[_Rewrite] = []
    for record_id in sorted(exact):
        referrer = records[record_id]
        data, paths = rewrite_referrer(referrer.data, source_ids, target.uri)
        if paths:
            rewrites.append(_Rewrite(referrer, data, paths, referrer.version))

    drift = {}  # 11
    for record in (source, target, *(records[record_id] for record_id in sorted(exact))):
        drift[record.id] = await _back_fill(session, record, settings.context_version)

    batch_id = new_uuid7()  # 12
    kept = [r.record.id for r in rewrites if r.record.id in drafts and drafts[r.record.id].edited]
    pristine = [
        (record_id, drafts[record_id].draft_epoch)
        for record_id in sorted(pair | {r.record.id for r in rewrites})
        if record_id in drafts and not drafts[record_id].edited
    ]
    manifest = {
        "format": MANIFEST_FORMAT,
        "source": {
            "id": str(source.id),
            "uri": source.uri,
            "version_before": source.version,
            "version_after": source.version + 1,
        },
        "target": {
            "id": str(target.id),
            "uri": target.uri,
            "version_before": target.version,
            "version_after": target.version + 1,
        },
        "field_plan": {key: choice.value for key, choice in plan.field_plan.items()},
        "source_record": source.data,
        "target_record_before": target.data,
        "referrers": [
            {
                "record_id": str(r.record.id),
                "version_before": r.previous,
                "version_after": r.previous + 1,
                "json_paths": r.paths,
            }
            for r in rewrites
        ],
        "kept_drafts": [
            {"record_id": str(record_id), "draft_epoch": drafts[record_id].draft_epoch}
            for record_id in kept
        ],
        "discarded_drafts": [
            {"record_id": str(record_id), "draft_epoch": epoch} for record_id, epoch in pristine
        ],
        "accepted_warnings": [
            {"code": item.code, "path": item.path}
            for item in plan.diagnostics
            if item.severity == "warning"
        ],
    }
    before = {
        "source": {"id": str(source.id), "uri": source.uri, "version": source.version},
        "target": {"id": str(target.id), "uri": target.uri, "version": target.version},
    }
    await _insert_batch(
        session,
        MergeBatch(
            id=batch_id,
            source_record_id=source.id,
            target_record_id=target.id,
            executed_by=user.id,
            manifest=manifest,
        ),
    )
    known = await recognised_in(session, [plan.merged])  # for the labels of all it writes
    for rewrite in rewrites:  # 13, referrers ascending
        await _write_referrer(
            session,
            rewrite,
            user=user,
            batch_id=batch_id,
            drift_check=drift[rewrite.record.id],
            settings=settings,
            known=known,
        )
    await _drop_label(session, source.uri)
    await _write_target(
        session,
        target,
        plan,
        user=user,
        batch_id=batch_id,
        drift_check=drift[target.id],
        settings=settings,
        known=known,
    )
    await _write_source(
        session, source, target.id, user=user, batch_id=batch_id, drift_check=drift[source.id]
    )
    discarded: dict[UUID, int] = {}  # 14
    for record in (source, target):
        ended = await _ended_epoch(session, record, None)
        if ended != record.draft_epoch:
            raise RuntimeError(
                f"{record.id}: draft_epoch is {ended} after the draft was deleted, "
                f"expected {record.draft_epoch}"
            )
        if record.id in drafts:
            discarded[record.id] = drafts[record.id].draft_epoch
    for rewrite in rewrites:
        draft = drafts.get(rewrite.record.id)
        if draft is not None and not draft.edited:
            await _ended_epoch(session, rewrite.record, draft.draft_epoch)
            discarded[rewrite.record.id] = draft.draft_epoch
    await write_admin_audit(  # 15
        session,
        actor_id=user.id,
        action=MERGE_ACTION,
        target=str(batch_id),
        before=before,
        after={
            "source_version": source.version,
            "target_version": target.version,
            "referrers": len(rewrites),
        },
    )
    # Last, in the merge's transaction: committed with it or not at all; a retried round emits
    # afresh (contract 2.9 §3.1 item 4). Source and target watchers only, not referrers'.
    await emit(
        session,
        [
            Notice(
                RecordMerged(
                    actor_id=user.id,
                    record_id=source.id,
                    target_id=target.id,
                    merge_batch_id=batch_id,
                ),
                watched=(*record_targets(source.id), *record_targets(target.id)),
            )
        ],
    )
    return _MergeDone(
        batch_id=batch_id,
        source_version=source.version,
        target_version=target.version,
        referrers=[rewrite.record.id for rewrite in rewrites],
        kept=kept,
        discarded=discarded,
    )


async def execute_merge(
    plan: MergePlan,
    user: CurrentUser,
    *,
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    qlever: IndexClients | None,
    settings: Settings,
) -> MergeResult:
    """Carry out ``plan`` (module docstring; contract §3.2).

    Raises 403 without ``merge``; the first problem of ``plan.blocking`` if there is one;
    otherwise 404 ``LAE-REC-001``, 409 ``LAE-MERGE-001``-``007``, 422 ``LAE-MERGE-008``/``009``,
    503 ``LAE-REC-008`` when a precondition no longer holds under the locks. After any of them
    nothing was written.
    """
    _require(user, MERGE_PERMISSION)
    bind_log_context(user_id=user.id, record_id=plan.source_id)
    if plan.blocking:
        raise problem_error(plan.blocking[0])
    async with sessions() as session:  # C0 and T, without locks
        source = await session.get(Record, plan.source_id)
        if source is None:
            raise not_found()
        try:
            found = await list_referrers(
                session, source, qlever, limit=settings.merge_referrer_limit
            )
        except ReferrersUnavailable as error:
            raise referrers_unavailable(error.reason) from error
        if found.exceeded:
            raise too_many_referrers(settings.merge_referrer_limit)
        candidates = set(found.records) - {plan.target_id}
        cited = await _rows_by_uri(session, reference_ids(plan.merged))
    share = frozenset(cited) - {plan.source_id, plan.target_id} - candidates

    async def work(session: AsyncSession, lock_set: frozenset[UUID]) -> _MergeDone:
        return await _merge_transaction(
            session,
            lock_set,
            plan=plan,
            share=share - lock_set,
            user=user,
            qlever=qlever,
            settings=settings,
        )

    done: _MergeDone = await _retrying(
        sessions, work, candidates, deadlock_event="merge_deadlock_retried"
    )
    await _close_rooms(crdt, done.discarded, "room_not_closed_after_merge")
    logger.info(
        "record_merged",
        merge_batch_id=str(done.batch_id),
        referrers=len(done.referrers),
        kept_drafts=len(done.kept),
        discarded_drafts=len(done.discarded),
    )
    return MergeResult(
        merge_batch_id=done.batch_id,
        source_version=done.source_version,
        target_version=done.target_version,
        referrers=done.referrers,
        kept_drafts=sorted(done.kept),
        discarded_drafts=sorted(done.discarded),
    )


# -- unmerge -----------------------------------------------------------------------------------


def _uuid(value: Any) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


@dataclass(frozen=True, slots=True)
class _Manifest:
    """The parts of a format-1 manifest an unmerge reads."""

    source_id: UUID
    target_id: UUID
    source_after: int
    target_after: int
    source_record: dict[str, Any]
    target_before: dict[str, Any]
    referrers: tuple[tuple[UUID, int, int], ...]
    """``(record_id, version_before, version_after)``, ascending by id."""

    @classmethod
    def read(cls, manifest: Mapping[str, Any]) -> _Manifest:
        return cls(
            source_id=_uuid(manifest["source"]["id"]),
            target_id=_uuid(manifest["target"]["id"]),
            source_after=int(manifest["source"]["version_after"]),
            target_after=int(manifest["target"]["version_after"]),
            source_record=manifest["source_record"],
            target_before=manifest["target_record_before"],
            referrers=tuple(
                sorted(
                    (
                        _uuid(item["record_id"]),
                        int(item["version_before"]),
                        int(item["version_after"]),
                    )
                    for item in manifest["referrers"]
                )
            ),
        )


async def _restored_ends(
    session: AsyncSession, manifest: _Manifest
) -> tuple[dict[str, MergeEnd], set[UUID]]:
    """Item 37: the merge ends of the references of A's and B's restored data (A treated as
    active) and the ids of every row they cite or resolve to."""
    cited = reference_ids(manifest.source_record) | reference_ids(manifest.target_before)
    ends = await merge_ends(session, cited, treat_as_active=(manifest.source_id,))
    rows = await _rows_by_uri(session, cited)
    return ends, set(rows) | {end.id for end in ends.values()}


@dataclass(slots=True)
class _Restore:
    record: Record
    data: dict[str, Any]
    kind: RevisionKind


def _unchanged(current: Mapping[str, Any], resolved: Mapping[str, Any]) -> bool:
    return canonical_json(dict(current)) == canonical_json(dict(resolved))


def _resolved_references(record_id: UUID, rewritten: Mapping[str, str]) -> list[ResolvedReference]:
    return [
        ResolvedReference(record_id=record_id, uri=uri, now=now)
        for uri, now in sorted(rewritten.items())
    ]


class _DryRun(Exception):  # noqa: N818  (control flow: roll the transaction back)
    def __init__(self, result: UnmergeResult) -> None:
        super().__init__("dry run")
        self.result = result


@dataclass(slots=True)
class _UnmergeDone:
    result: UnmergeResult
    discarded: dict[UUID, int]


async def _unmerge_transaction(
    session: AsyncSession,
    lock_set: frozenset[UUID],
    *,
    batch_id: UUID,
    manifest: _Manifest,
    user: CurrentUser,
    discard_target_edits: bool,
    dry_run: bool,
    settings: Settings,
) -> _UnmergeDone:
    """Items 26-36 of contract §3.5 in the caller's transaction (``lock_set`` is ``S``)."""
    source_id, target_id = manifest.source_id, manifest.target_id
    referrer_ids = [record_id for record_id, _, _ in manifest.referrers]
    update = {source_id, target_id, *referrer_ids}
    records, shared = await lock_records(session, update=update, share=lock_set - update)  # 26
    batch = await session.scalar(
        select(MergeBatch)
        .where(MergeBatch.id == batch_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if batch is None:
        raise unknown_batch(batch_id)
    if batch.reverted_at is not None:
        raise already_undone(batch.reverted_at.isoformat())
    source, target = records[source_id], records[target_id]
    if not (  # 27
        source.status is RecordStatus.MERGED
        and source.merged_into == target_id
        and source.version == manifest.source_after
    ):
        raise state_moved(source.id, source.status.value, source.version)
    if target.status is not RecordStatus.ACTIVE:
        raise state_moved(target.id, target.status.value, target.version)
    later = (  # 28
        await session.scalars(
            select(MergeBatch.id)
            .where(
                MergeBatch.target_record_id == target_id,
                MergeBatch.id != batch_id,
                MergeBatch.reverted_at.is_(None),
                MergeBatch.manifest["target"]["version_after"].as_integer() > manifest.target_after,
            )
            .order_by(MergeBatch.id)
        )
    ).all()
    if later:
        raise later_merge(list(later))
    ends, required = await _restored_ends(session, manifest)  # 37, under the locks
    missing = required - update - set(shared)
    if missing:
        raise _LockSetGrew(missing)
    drafts = await _lock_drafts(session, {target_id, *referrer_ids})  # 29 (L2)
    target_draft = drafts.get(target_id)
    if target_draft is not None and target_draft.edited:
        raise active_draft(target_id, target_draft.draft_epoch)
    merged_target = await _revision_json(session, target_id, manifest.target_after)  # 30
    after = resolve_merged_references(
        merged_target, await merge_ends(session, reference_ids(merged_target)), target_id
    ).document
    target_changed = not _unchanged(target.data, after)
    if target_changed and not discard_target_edits:
        raise target_edited(manifest.target_after, target.version)

    restores: list[_Restore] = []  # 31
    left: list[LeftReferrer] = []
    resolved: list[ResolvedReference] = []
    for record_id, version_before, version_after in manifest.referrers:
        referrer = records[record_id]
        draft = drafts.get(record_id)
        if referrer.status is not RecordStatus.ACTIVE:
            left.append(LeftReferrer(id=record_id, reason=LeftReason.NOT_ACTIVE))
            continue
        if draft is not None and draft.edited:
            left.append(LeftReferrer(id=record_id, reason=LeftReason.EDITED_DRAFT))
            continue
        merged_version = await _revision_json(session, record_id, version_after)
        now = resolve_merged_references(
            merged_version, await merge_ends(session, reference_ids(merged_version)), record_id
        ).document
        if not _unchanged(referrer.data, now):
            left.append(LeftReferrer(id=record_id, reason=LeftReason.CHANGED))
            continue
        before = await _revision_json(session, record_id, version_before)
        back = resolve_merged_references(
            before,
            await merge_ends(session, reference_ids(before), treat_as_active=(source_id,)),
            record_id,
        )
        restores.append(_Restore(referrer, back.document, RevisionKind.UNMERGE_REFERRER))
        resolved += _resolved_references(record_id, back.rewritten)
    target_back = resolve_merged_references(manifest.target_before, ends, target_id)
    source_back = resolve_merged_references(manifest.source_record, ends, source_id)
    restores.append(_Restore(target, target_back.document, RevisionKind.UNMERGE_TARGET))
    restores.append(_Restore(source, source_back.document, RevisionKind.UNMERGE_SOURCE))
    resolved += _resolved_references(target_id, target_back.rewritten)
    resolved += _resolved_references(source_id, source_back.rewritten)
    dangling = await _dangling(
        session, ((target_id, target_back.document), (source_id, source_back.document))
    )
    restored_ids = [r.record.id for r in restores if r.kind is RevisionKind.UNMERGE_REFERRER]
    to_discard = {
        record_id: drafts[record_id].draft_epoch
        for record_id in (target_id, *restored_ids)
        if record_id in drafts and not drafts[record_id].edited
    }
    reverted_at: datetime | None = None
    if not dry_run:
        reverted_at = await session.scalar(select(func.now()))
    result = UnmergeResult(
        merge_batch_id=batch_id,
        reverted_at=reverted_at,
        source_version=source.version + 1,
        target_version=target.version + 1,
        restored=sorted(restored_ids),
        left=sorted(left, key=lambda item: item.id),
        resolved=resolved,
        dangling=dangling,
        discarded_drafts=sorted(to_discard),
        target_edits_discarded=target_changed,
    )
    if dry_run:
        raise _DryRun(result)  # 38: rolls everything back

    previous = {r.record.id: r.record.version for r in restores}
    known = await recognised_in(session, [restore.data for restore in restores])
    for restore in restores:  # 33: referrers ascending, then B, then A
        await _write_restored(
            session,
            restore,
            previous[restore.record.id],
            user=user,
            batch_id=batch_id,
            settings=settings,
            known=known,
        )
    for record_id, epoch in sorted(to_discard.items()):  # 35
        record = records[record_id]
        await _ended_epoch(session, record, None if record_id == target_id else epoch)
    batch.reverted_at = reverted_at
    batch.reverted_by = user.id
    batch.unmerge_report = result.model_dump(mode="json", exclude={"reverted_at"})
    await session.flush()
    await write_admin_audit(  # 36
        session,
        actor_id=user.id,
        action=UNMERGE_ACTION,
        target=str(batch_id),
        before={"source_version": previous[source_id], "target_version": previous[target_id]},
        after={
            "source_version": source.version,
            "target_version": target.version,
            "restored": len(restored_ids),
            "left": len(left),
        },
    )
    await emit(  # last, in the unmerge's transaction (contract 2.9 §3.1 item 4)
        session,
        [
            Notice(
                RecordUnmerged(
                    actor_id=user.id,
                    record_id=source_id,
                    target_id=target_id,
                    merge_batch_id=batch_id,
                ),
                watched=(*record_targets(source_id), *record_targets(target_id)),
            )
        ],
    )
    return _UnmergeDone(result=result, discarded=to_discard)


async def _dangling(
    session: AsyncSession, documents: Iterable[tuple[UUID, Mapping[str, Any]]]
) -> list[DanglingReference]:
    """Item 34: references in restored A and B data to records deleted since."""
    found: list[DanglingReference] = []
    for record_id, document in documents:
        rows = await _rows_by_uri(session, reference_ids(document))
        found += [
            DanglingReference(record_id=record_id, uri=uri)
            for uri, row_status, _ in sorted(rows.values())
            if row_status is RecordStatus.DELETED
        ]
    return found


async def _write_restored(
    session: AsyncSession,
    restore: _Restore,
    previous: int,
    *,
    user: CurrentUser,
    batch_id: UUID,
    settings: Settings,
    known: Equivalents,
) -> None:
    """Item 33: one restored record's next version, revision, event and label row."""
    record = restore.record
    rendered, expanded = await asyncio.to_thread(
        _render_loaded, restore.data, record.uri, settings.context_version
    )
    record.data = restore.data
    record.version = previous + 1
    record.etag = rendered.etag
    record.context_version = settings.context_version
    if restore.kind is RevisionKind.UNMERGE_TARGET:
        record.draft_epoch += 1
    if restore.kind is RevisionKind.UNMERGE_SOURCE:
        record.status = RecordStatus.ACTIVE
        record.merged_into = None
    session.add(_revision(record, rendered, restore.kind, user, batch_id, settings.context_version))
    session.add(
        _event(
            OutboxEventKind.PUBLISH,
            record,
            previous,
            settings.context_version,
            not expanded,
            batch_id,
        )
    )
    await session.flush()
    await upsert_entity_labels_for_record(session, record, settings.label_language, known)


async def unmerge(
    merge_batch_id: UUID,
    user: CurrentUser,
    *,
    discard_target_edits: bool = False,
    dry_run: bool = False,
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    settings: Settings,
) -> UnmergeResult:
    """Undo one merge batch (module docstring; contract §3.5).

    ``dry_run`` runs the transaction up to its last check, computes the result and rolls back:
    the preview is what the real call would do at that moment. Raises 403 without
    ``unmerge``, 404 ``LAE-MERGE-010``, 409 ``LAE-MERGE-001``/``011``-``014``/``007``. After any
    of them nothing was written.
    """
    _require(user, UNMERGE_PERMISSION)
    bind_log_context(user_id=user.id)
    async with sessions() as session:
        batch = await session.get(MergeBatch, merge_batch_id)
        if batch is None:
            raise unknown_batch(merge_batch_id)
        manifest = _Manifest.read(batch.manifest)
        _, required = await _restored_ends(session, manifest)
    update = {manifest.source_id, manifest.target_id, *(r for r, _, _ in manifest.referrers)}

    async def work(session: AsyncSession, lock_set: frozenset[UUID]) -> _UnmergeDone:
        return await _unmerge_transaction(
            session,
            lock_set,
            batch_id=merge_batch_id,
            manifest=manifest,
            user=user,
            discard_target_edits=discard_target_edits,
            dry_run=dry_run,
            settings=settings,
        )

    try:
        done: _UnmergeDone = await _retrying(
            sessions, work, set(required) - update, deadlock_event="unmerge_deadlock_retried"
        )
    except _DryRun as preview:
        return preview.result
    await _close_rooms(crdt, done.discarded, "room_not_closed_after_unmerge")
    logger.info(
        "record_unmerged",
        merge_batch_id=str(merge_batch_id),
        restored=len(done.result.restored),
        left=len(done.result.left),
    )
    return done.result
