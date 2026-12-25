"""Batch find-and-replace: stage, commit and revert edits of many records (Phase 2 Step 2.8).

A batch writes new published versions without the editor. It therefore goes through the
machinery that already does that for publish (``lae.publish.service``) and merge
(``lae.curation.merge``), and adds no write path of its own:

- **Validation is publish's.** Every record's next data is checked with
  ``lae.publish.service.check_bundle`` (alias and merge resolution, the validation pipeline with
  the bundle rules; issue #214, docs/questions.md "Issue #214" item 4), fed the new data as the
  record's only draft (``_OneDraft``). The resolved document it returns is what is stored, after
  ``normalize_refs``, exactly as ``_write_record`` stores a draft. A record whose new data has a
  violation, refers to a never-published record (``LAE-PUB-001``), or gains a warning its current
  data does not have (``LAE-BATCH-009``) is **refused and reported per row, never written**.
- **Locks are merge's** (ADR-0044, contract 2.6 §3.1): one ``lock_records`` call per
  transaction, the chunk's records ``FOR UPDATE`` and every record their new data cites
  ``FOR SHARE`` (rule R); then their ``crdt_drafts`` rows in one statement (``_lock_drafts``);
  then the ``edit_batches`` row and the other tables (L3). SQLSTATE ``40P01`` repeats the
  transaction (``_retrying``, ``WRITE_ATTEMPTS``). Under the locks every record is checked again
  (still active, still at the version that was validated) and every cited record too, as
  publish's ``_write_bundle`` does (deleted: ``LAE-PUB-003`` with ``LAE-RULE-004``; merged, new or
  never published: ``LAE-PUB-007``).
- **Drafts are merge's referrer rule** (contract 2.6 §3.2 items 8 and 14): a record with a draft
  that has edits is refused (``LAE-BATCH-006``) and listed; a draft without edits is discarded
  (``store.delete_draft(only_epoch=…)``) and its room closed after the commit.
- **A version is written as merge writes a referrer's**: the bulk-loaded back-fill
  (``_back_fill``), ``_render``, the revision (kind ``publish``, ``summary = "batch:<id>"``,
  ``published_by`` and ``authors`` the committer, the warnings found as ``accepted_warnings``),
  an outbox ``publish`` event with ``payload.edit_batch_id``, ``upsert_entity_labels_for_record``
  and, as publish does for a validated version, the record's open ``LAE-SCHEMA-*`` findings
  resolved. The sync worker, the QLever overlay, ``_label`` and ``entity_labels`` follow from the
  outbox row and the label upsert, as for any publish.

**Commit** (``commit``) applies the staged operation to each record in ascending id order, in
chunks of ``CHUNK_SIZE``, one transaction per chunk. A record is written only at the version it
was staged against (``version_before``); one that changed since is refused (``LAE-BATCH-007``),
so the batch never overwrites an edit it did not see and revert can restore ``version_before``.
Each chunk's transaction also adds its rows' outcomes to ``edit_batches.commit_report``, so a
commit that stops half way (a crash, a 500) resumes where it stopped when called again; the
batch becomes ``committed`` once every record has an outcome. That status change (``_finish``,
one transaction, run once) also writes the batch's one ``batch_committed`` (or
``batch_reverted``) notification per recipient; the chunks notify nothing, and batch versions
never produce ``record_published`` (contract 2.9 §3.1 item 5, ADR-0050).

**Revert** (``revert``) restores ``version_before`` of every record the commit wrote, as a new
forward version, following unmerge's rule (contract 2.6 §3.5 item 31): a record is restored only
if nobody changed it since the commit, that is, its data equals the committed version with
references to merged records resolved (so a later merge's rewrite does not count as a change);
otherwise it is left as it is and reported (``LAE-BATCH-007``). A record with an edited draft
(``LAE-BATCH-006``), deleted or merged (``LAE-BATCH-008``), or whose restored data no longer
validates (``LAE-PUB-003`` and the other codes of commit) is left and reported too. The restored
data is the stored JSON of ``version_before`` (after alias and merge resolution, through
``check_bundle``); warnings it has were accepted when that version was published.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.admin.audit import write_admin_audit
from lae.api.errors import ApiError
from lae.auth import CurrentUser
from lae.auth.errors import permission_denied
from lae.batch import errors
from lae.batch.mapping import ImportSummary
from lae.batch.operation import NewReference, Operation, apply_operation
from lae.batch.selection import BatchSelector, is_member, resolve_selector
from lae.collab.notify import BatchFinished, Notice, WatchTarget, emit, record_targets
from lae.crdt.client import CrdtWsClient
from lae.crdt.rooms import Snapshot
from lae.curation.merge import (
    _back_fill,
    _close_rooms,
    _Draft,
    _ended_epoch,
    _lock_drafts,
    _retrying,
    _revision_json,
    _unchanged,
)
from lae.curation.resolve import merge_ends, resolve_merged_references
from lae.db.locks import SharedRow, lock_records
from lae.db.models import (
    CrdtDraft,
    EditBatch,
    EditBatchKind,
    EditBatchStatus,
    OutboxEvent,
    OutboxEventKind,
    Record,
    RecordRevision,
    RecordStatus,
    RevisionKind,
    WatchTargetKind,
)
from lae.ids import NODE_PATH
from lae.labels.normalize import known_reference_ids, normalize_refs
from lae.labels.refs import reference_ids
from lae.labels.upsert import upsert_entity_labels_for_record
from lae.logging import bind_log_context, get_logger
from lae.publish import errors as publish_errors
from lae.publish.service import (
    _deleted_target_diagnostics,
    _Document,
    _render,
    _resolve_schema_findings,
    _target_rows,
    check_bundle,
)
from lae.rdf import ExpansionError
from lae.settings import Settings
from lae.sparql import iri
from lae.sync.active import IndexClients
from lae.validation import Diagnostic
from lae.validation.expansion import expansion_diagnostic
from lae.vocab.equivalents import Equivalents
from lae.vocab.recognised import recognised_in

BATCH_PERMISSION: Final = "publish"
"""Staging, committing and reverting a batch publish versions: the ``publish`` permission."""

CHUNK_SIZE: Final = 200
"""Records per commit or revert transaction."""

MANIFEST_FORMAT: Final = 1

COMMIT_ACTION: Final = "batch.commit"
REVERT_ACTION: Final = "batch.revert"

logger = get_logger(__name__)

__all__ = [
    "BATCH_PERMISSION",
    "CHUNK_SIZE",
    "BatchRecord",
    "BatchView",
    "CommitResult",
    "RevertResult",
    "RowOutcome",
    "commit",
    "get_batch",
    "revert",
    "select_records",
    "stage_fill_down",
    "stage_find_replace",
    "summary_of",
]


# -- models ------------------------------------------------------------------------------------


class BatchRecord(BaseModel):
    """One record of a staged batch (an entry of the manifest)."""

    record_id: UUID
    version_before: int
    paths: list[str]
    """JSON Pointers of what the operation changes, in document order (``operation``)."""


class RowOutcome(BaseModel):
    """What a commit or a revert did with one record (or one import item)."""

    record_id: UUID | None
    """``None`` only for an ``invalid`` import item; a find-and-replace row always has one."""
    version_before: int
    """The version the row was about: staged (commit) or current before the revert."""
    version_after: int | None = None
    """The version written; ``None``: not written (``code`` says why)."""
    code: str | None = None
    params: dict[str, Any] = {}


class BatchView(BaseModel):
    """``GET /api/batches/{id}``: the batch, its records, and what was done with it."""

    id: UUID
    kind: EditBatchKind
    status: EditBatchStatus
    created_by: UUID
    created_at: datetime
    committed_at: datetime | None
    reverted_at: datetime | None
    operation: Operation | None
    """``None`` for an import (its items are read through ``GET …/items``)."""
    records: list[BatchRecord]
    selected: int
    """Records the selector named."""
    active_drafts: list[UUID]
    """Records of the batch that have a draft with edits now (they will be refused)."""
    committed: list[RowOutcome]
    """The commit's outcome per record (empty while staged)."""
    reverted: list[RowOutcome]
    """The revert's outcome per record (empty until reverted)."""
    import_summary: ImportSummary | None = None
    """An import's counts (``lae.batch.importing``); ``None`` for other kinds."""
    review_digest: str | None = None
    """An import's review digest, read now (contract 2.15 §3.4); ``None`` for other kinds."""


class CommitResult(BaseModel):
    """What ``commit`` did."""

    batch_id: UUID
    status: EditBatchStatus
    committed_at: datetime | None
    written: list[UUID]
    """Records given a new version, ascending."""
    refused: list[RowOutcome]
    """Records not written, ascending, each with its reason."""
    chunks: int
    """Transactions this call committed."""


class RevertResult(BaseModel):
    """What ``revert`` did."""

    batch_id: UUID
    status: EditBatchStatus
    reverted_at: datetime | None
    restored: list[UUID]
    left: list[RowOutcome]
    chunks: int


@dataclass(frozen=True, slots=True)
class _Manifest:
    operation: Operation
    records: tuple[BatchRecord, ...]
    selected: int

    @classmethod
    def read(cls, manifest: Mapping[str, Any]) -> _Manifest:
        return cls(
            operation=Operation.model_validate(manifest["operation"]),
            records=tuple(
                sorted(
                    (BatchRecord.model_validate(item) for item in manifest["records"]),
                    key=lambda item: item.record_id,
                )
            ),
            selected=int(manifest.get("selected", 0)),
        )


def summary_of(batch_id: UUID, *, revert: bool = False) -> str:
    """``record_revisions.summary`` of a version written by the batch (or by its revert)."""
    return f"{'batch_revert' if revert else 'batch'}:{batch_id}"


def _require(user: CurrentUser) -> None:
    if not user.has(BATCH_PERMISSION):
        raise permission_denied([BATCH_PERMISSION], [BATCH_PERMISSION])


def _report_rows(report: Mapping[str, Any] | None) -> dict[UUID, RowOutcome]:
    rows = (report or {}).get("rows", {})
    return {UUID(key): RowOutcome.model_validate(value) for key, value in rows.items()}


def _report(rows: Mapping[UUID, RowOutcome]) -> dict[str, Any]:
    return {
        "rows": {
            str(record_id): rows[record_id].model_dump(mode="json") for record_id in sorted(rows)
        }
    }


def _chunks[T](items: Sequence[T], size: int) -> Iterable[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


# -- staging -----------------------------------------------------------------------------------


def _check_uri(value: str) -> None:
    try:
        iri(value)
    except ValueError:
        raise errors.invalid_request("uri", value) from None
    if NODE_PATH in value:  # an embedded node of some record is not something to point at
        raise errors.invalid_request("uri", value)


def _check_path(path: str | None, *, top_level: bool) -> str | None:
    if path is None or path == "":
        if top_level:
            raise errors.invalid_request("path", path)
        return None
    names = path.split(".")
    if any(not name or name.startswith(("@", "_")) or name in ("id", "type") for name in names):
        raise errors.invalid_request("path", path)
    if top_level and len(names) != 1:
        raise errors.invalid_request("path", path)
    return path


async def _stage(
    kind: EditBatchKind,
    operation: Operation,
    selector: BatchSelector,
    user: CurrentUser,
    *,
    sessions: async_sessionmaker[AsyncSession],
    qlever: IndexClients | None,
    settings: Settings,
) -> UUID:
    """Resolve ``selector``, apply ``operation`` to each record's current data, store the batch."""
    async with sessions() as session:
        selection = await resolve_selector(
            session, selector, old_uris=operation.old_uris, qlever=qlever, settings=settings
        )
        entries: list[BatchRecord] = []
        for chunk in _chunks(selection.record_ids, CHUNK_SIZE):
            rows = await session.execute(
                select(Record.id, Record.status, Record.version, Record.data)
                .where(Record.id.in_(list(chunk)))
                .order_by(Record.id)
            )
            for record_id, record_status, version, data in rows:
                if record_status is not RecordStatus.ACTIVE or version < 1:
                    continue
                if selection.member_of is not None and not is_member(data, selection.member_of):
                    continue
                _, paths = apply_operation(data, operation)
                if paths:
                    entries.append(
                        BatchRecord(record_id=record_id, version_before=version, paths=paths)
                    )
        batch = EditBatch(
            kind=kind,
            created_by=user.id,
            status=EditBatchStatus.STAGED,
            manifest={
                "format": MANIFEST_FORMAT,
                "operation": operation.model_dump(mode="json"),
                "selector": selector.model_dump(mode="json", by_alias=True, exclude_none=True),
                "selected": len(selection.record_ids),
                "records": [entry.model_dump(mode="json") for entry in entries],
            },
        )
        session.add(batch)
        await session.commit()
        logger.info(
            "batch_staged",
            batch_id=str(batch.id),
            kind=kind.value,
            selected=len(selection.record_ids),
            records=len(entries),
        )
        return batch.id


async def stage_find_replace(
    selector: BatchSelector,
    path: str | None,
    old_uri: str,
    new_uri: str,
    user: CurrentUser,
    *,
    new_type: str | None = None,
    new_label: str | None = None,
    kind: EditBatchKind = EditBatchKind.FIND_REPLACE,
    sessions: async_sessionmaker[AsyncSession],
    qlever: IndexClients | None,
    settings: Settings,
) -> UUID:
    """Stage replacing every reference to ``old_uri`` at ``path`` by ``new_uri``; return its id.

    ``path`` is property names joined by ``.`` (``None``: anywhere; ``lae.batch.operation``).
    The selector is resolved (``lae.batch.selection``, QLever for a Set, a search or ``uses``),
    and the manifest lists every active, published record whose current data the replacement
    changes, with its ``version_before`` and the pointers it changes. Nothing else is written.

    Raises 403 without ``publish``; 422 ``LAE-BATCH-004``; 409 ``LAE-BATCH-003``; 503
    ``LAE-BATCH-005``.
    """
    _require(user)
    bind_log_context(user_id=user.id)
    if kind is EditBatchKind.IMPORT:
        raise errors.invalid_request("kind", kind.value)
    _check_uri(old_uri)
    _check_uri(new_uri)
    if old_uri == new_uri:
        raise errors.invalid_request("same_uri", new_uri)
    operation = Operation(
        path=_check_path(path, top_level=False),
        old_uris=(old_uri,),
        new=NewReference(id=new_uri, type=new_type, label=new_label),
    )
    return await _stage(
        kind, operation, selector, user, sessions=sessions, qlever=qlever, settings=settings
    )


async def stage_fill_down(
    record_ids: Collection[UUID],
    path: str,
    value: NewReference,
    replace: Collection[str],
    user: CurrentUser,
    *,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> UUID:
    """Stage the Grid's fill-down: make ``value`` the reference of ``path`` in each record.

    ``path`` is one top-level property (a column of the Grid). In each record, references at
    ``path`` to one of ``replace`` (what the column showed in the selected rows) are replaced by
    ``value``, and ``value`` is appended when the property does not cite it then. A
    ``find_replace`` batch over an explicit id list; staged and committed like any other.
    """
    _require(user)
    bind_log_context(user_id=user.id)
    _check_uri(value.id)
    for uri in replace:
        _check_uri(uri)
    if value.type is None:
        raise errors.invalid_request("value", value.id)
    operation = Operation(
        path=_check_path(path, top_level=True),
        old_uris=tuple(sorted(set(replace) - {value.id})),
        new=value,
        add_missing=True,
    )
    return await _stage(
        EditBatchKind.FIND_REPLACE,
        operation,
        BatchSelector(ids=sorted(set(record_ids))),
        user,
        sessions=sessions,
        qlever=None,
        settings=settings,
    )


async def select_records(
    selector: BatchSelector,
    user: CurrentUser,
    *,
    old_uris: Collection[str] = (),
    sessions: async_sessionmaker[AsyncSession],
    qlever: IndexClients | None,
    settings: Settings,
) -> list[UUID]:
    """The records ``selector`` names (the Grid's rows), ascending; nothing is written."""
    bind_log_context(user_id=user.id)
    async with sessions() as session:
        selection = await resolve_selector(
            session, selector, old_uris=old_uris, qlever=qlever, settings=settings
        )
        if selection.member_of is None:
            return list(selection.record_ids)
        rows = await session.execute(
            select(Record.id, Record.data).where(Record.id.in_(list(selection.record_ids)))
        )
        member_of = selection.member_of
        return sorted(record_id for record_id, data in rows if is_member(data, member_of))


async def _edited_drafts(session: AsyncSession, ids: Collection[UUID]) -> list[UUID]:
    if not ids:
        return []
    rows = await session.scalars(
        select(CrdtDraft.record_id).where(
            CrdtDraft.record_id.in_(list(ids)), CrdtDraft.last_update_id > 0
        )
    )
    return sorted(rows)


async def get_batch(batch_id: UUID, *, sessions: async_sessionmaker[AsyncSession]) -> BatchView:
    """The batch, its records and its outcomes (404 ``LAE-BATCH-001``)."""
    async with sessions() as session:
        batch = await session.get(EditBatch, batch_id)
        if batch is None:
            raise errors.unknown_batch(batch_id)
        if batch.kind is EditBatchKind.IMPORT:
            from lae.batch import importing  # imports this module

            summary = await importing.import_summary(session, batch)
            return BatchView(
                id=batch.id,
                kind=batch.kind,
                status=batch.status,
                created_by=batch.created_by,
                created_at=batch.created_at,
                committed_at=batch.committed_at,
                reverted_at=batch.reverted_at,
                operation=None,
                records=[],
                selected=summary.items,
                active_drafts=await importing.edited_update_targets(session, batch.id),
                committed=[],
                reverted=[],
                import_summary=summary,
                review_digest=await importing.review_digest(session, batch.id),
            )
        manifest = _Manifest.read(batch.manifest)
        drafts = await _edited_drafts(session, [entry.record_id for entry in manifest.records])
        return BatchView(
            id=batch.id,
            kind=batch.kind,
            status=batch.status,
            created_by=batch.created_by,
            created_at=batch.created_at,
            committed_at=batch.committed_at,
            reverted_at=batch.reverted_at,
            operation=manifest.operation,
            records=list(manifest.records),
            selected=manifest.selected,
            active_drafts=drafts,
            committed=list(_report_rows(batch.commit_report).values()),
            reverted=list(_report_rows(batch.revert_report).values()),
        )


# -- checking a record's next data -------------------------------------------------------------


class _OneDraft:
    """A ``SnapshotReader`` that knows one draft: the data a batch would publish for a record.

    Every other record has no draft, so a reference to a never-published record is
    ``LAE-PUB-001`` (a batch never publishes a stub).
    """

    def __init__(self, snapshot: Snapshot) -> None:
        self._snapshot = snapshot

    async def snapshot(self, record_id: UUID) -> Snapshot | None:
        return self._snapshot if record_id == self._snapshot.record_id else None


@dataclass(slots=True)
class _Candidate:
    """A record whose next data passed the check before the locks."""

    record_id: UUID
    expected_version: int
    """``records.version`` the data was computed from; required again under the lock."""
    version_before: int
    document: _Document
    warnings: list[dict[str, str]]


def _outcome(
    record_id: UUID, version: int, code: str, params: Mapping[str, Any] | None = None
) -> RowOutcome:
    return RowOutcome(
        record_id=record_id, version_before=version, code=code, params=dict(params or {})
    )


def _violations(record_id: UUID, version: int, items: list[Diagnostic]) -> RowOutcome:
    """A row refused with ``LAE-PUB-003``, with the params publish gives that code (``records``:
    record id → the record's diagnostics), so one reader shows both."""
    refusal = publish_errors.validation_failed({record_id: items})
    return _outcome(record_id, version, refusal.code, refusal.params)


def _warning_keys(items: Iterable[Diagnostic]) -> set[tuple[str, str]]:
    return {(item.code, item.path) for item in items if item.severity == "warning"}


async def _check(
    session: AsyncSession,
    record: Record,
    data: dict[str, Any],
    *,
    version_before: int,
    settings: Settings,
    baseline: dict[str, Any] | None,
) -> _Candidate | RowOutcome:
    """Check ``data`` as ``record``'s next version with publish's ``check_bundle``.

    ``baseline``: the data whose warnings are accepted (commit: the current data); a warning of
    ``data`` not among them refuses (``LAE-BATCH-009``). ``None`` accepts every warning
    (revert: the restored version's warnings were accepted when it was published).
    """
    snapshot = Snapshot(
        record_id=record.id,
        jsonld=data,
        contributors=[],
        draft_epoch=record.draft_epoch,
        base_version=record.version,
        last_update_id=0,
    )
    try:
        checked = await check_bundle(
            record.id,
            session=session,
            snapshots=_OneDraft(snapshot),
            context_version=settings.context_version,
        )
    except ApiError as error:  # LAE-PUB-001 (a never-published target), -005, LAE-REC-001
        return _outcome(record.id, version_before, error.code, error.params)
    diagnostics = checked.diagnostics(record.id)
    if not diagnostics.ok:
        return _violations(record.id, version_before, diagnostics.items)
    found = _warning_keys(diagnostics.items)
    if found and baseline is not None:
        try:
            before = await check_bundle(
                record.id,
                session=session,
                snapshots=_OneDraft(snapshot.model_copy(update={"jsonld": baseline})),
                context_version=settings.context_version,
            )
            accepted = _warning_keys(before.diagnostics(record.id).items)
        except ApiError:
            accepted = set()
        new = [
            item
            for item in diagnostics.items
            if item.severity == "warning" and (item.code, item.path) not in accepted
        ]
        if new:
            return _outcome(
                record.id,
                version_before,
                errors.NEW_WARNINGS,
                {
                    "record_id": str(record.id),
                    "warnings": [item.model_dump(mode="json") for item in new],
                },
            )
    return _Candidate(
        record_id=record.id,
        expected_version=record.version,
        version_before=version_before,
        document=checked.documents[record.id],
        warnings=[{"code": code, "path": path} for path, code in sorted((p, c) for c, p in found)],
    )


async def _recheck_targets(
    session: AsyncSession,
    candidate: _Candidate,
    locked: Mapping[UUID, Record],
    shared: Mapping[UUID, SharedRow],
) -> RowOutcome | None:
    """Publish's target re-check (``_write_bundle``) for one record, under the locks."""
    document = candidate.document
    targets = reference_ids(document.jsonld) - {document.uri}
    rows = await _target_rows(session, targets)
    gone: set[str] = set()
    for target_id, (target_status, target_version) in sorted(rows.items()):
        if target_id in locked:
            row_status, row_version, row_uri = (
                locked[target_id].status,
                locked[target_id].version,
                locked[target_id].uri,
            )
        elif target_id in shared:
            row_status, row_version, row_uri = (
                shared[target_id].status,
                shared[target_id].version,
                shared[target_id].uri,
            )
        else:  # created since the lock set was computed: its state was never checked
            return _outcome(
                candidate.record_id,
                candidate.version_before,
                publish_errors.TARGET_CHANGED,
                {"id": str(target_id), "status": target_status.value, "version": target_version},
            )
        if row_status is RecordStatus.MERGED:
            end = (await merge_ends(session, [row_uri])).get(row_uri)
            if row_uri not in document.kept or end is None or end.id != candidate.record_id:
                return _outcome(
                    candidate.record_id,
                    candidate.version_before,
                    publish_errors.TARGET_CHANGED,
                    {"id": str(target_id), "status": row_status.value, "version": row_version},
                )
        elif row_status is RecordStatus.ACTIVE and row_version == 0:
            return _outcome(
                candidate.record_id,
                candidate.version_before,
                publish_errors.TARGET_CHANGED,
                {"id": str(target_id), "status": row_status.value, "version": row_version},
            )
        elif row_status is RecordStatus.DELETED:
            gone.add(row_uri)
    if gone:
        refused = _deleted_target_diagnostics({candidate.record_id: document}, gone)
        return _violations(
            candidate.record_id, candidate.version_before, refused[candidate.record_id]
        )
    return None


# -- the write transaction of one chunk --------------------------------------------------------


@dataclass(slots=True)
class _ChunkDone:
    outcomes: dict[UUID, RowOutcome] = field(default_factory=dict)
    discarded: dict[UUID, int] = field(default_factory=dict)


async def _write_version(
    session: AsyncSession,
    record: Record,
    candidate: _Candidate,
    *,
    user: CurrentUser,
    batch_id: UUID,
    revert: bool,
    settings: Settings,
    recognised: Equivalents,
) -> RowOutcome:
    """Write ``record``'s next version from the checked document (``record`` is locked).
    ``recognised`` is what the concept records say with the chunk written, for its label."""
    document = candidate.document
    if revert:  # the stored JSON of version_before, as unmerge restores (no normalize_refs)
        data = document.jsonld
    else:  # as publish's _write_record stores a draft
        known = await known_reference_ids(session, document.jsonld) | {record.uri}
        data = normalize_refs(document.jsonld, known)
    try:
        rendered = await asyncio.to_thread(_render, data, record.uri, settings.context_version)
    except ExpansionError as error:
        return _violations(
            record.id, candidate.version_before, [expansion_diagnostic(error, data, record.uri)]
        )
    drift_check = await _back_fill(session, record, settings.context_version)
    previous = record.version
    record.data = data
    record.version = previous + 1
    record.etag = rendered.etag
    record.context_version = settings.context_version
    session.add(
        RecordRevision(
            record_id=record.id,
            version=record.version,
            kind=RevisionKind.PUBLISH,
            ntriples_zstd=rendered.ntriples_zstd,
            jsonld_zstd=rendered.jsonld_zstd,
            context_version=settings.context_version,
            authors=[user.id],
            published_by=user.id,
            summary=summary_of(batch_id, revert=revert),
            accepted_warnings=candidate.warnings,
        )
    )
    session.add(
        OutboxEvent(
            kind=OutboxEventKind.PUBLISH,
            record_id=record.id,
            from_version=previous,
            to_version=record.version,
            payload={
                "context_version": settings.context_version,
                "drift_check": drift_check,
                "edit_batch_id": str(batch_id),
            },
        )
    )
    await session.flush()
    await upsert_entity_labels_for_record(session, record, settings.label_language, recognised)
    await _resolve_schema_findings(session, record.id, user.id)
    return RowOutcome(
        record_id=record.id,
        version_before=candidate.version_before,
        version_after=record.version,
    )


async def _lock_batch(session: AsyncSession, batch_id: UUID) -> EditBatch:
    batch = await session.scalar(
        select(EditBatch)
        .where(EditBatch.id == batch_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if batch is None:
        raise errors.unknown_batch(batch_id)
    return batch


async def _write_chunk(
    session: AsyncSession,
    *,
    batch_id: UUID,
    candidates: Sequence[_Candidate],
    early: Mapping[UUID, RowOutcome],
    user: CurrentUser,
    revert: bool,
    settings: Settings,
) -> _ChunkDone:
    """One transaction: L1, the batch row, the re-checks, L2, the writes, the report."""
    ids = [candidate.record_id for candidate in candidates]
    uris = {candidate.document.uri for candidate in candidates}
    cited: set[str] = set()
    for candidate in candidates:
        cited |= reference_ids(candidate.document.jsonld)
    share = set(await _target_rows(session, cited - uris)) - set(ids)
    records, shared = await lock_records(session, update=ids, share=share)  # L1
    batch = await _lock_batch(session, batch_id)  # L3
    expected = EditBatchStatus.COMMITTED if revert else EditBatchStatus.STAGED
    if batch.status is not expected:
        raise errors.wrong_status(batch.status.value, expected.value)
    report = _report_rows(batch.revert_report if revert else batch.commit_report)
    done = _ChunkDone()
    for record_id, outcome in early.items():
        if record_id not in report:
            done.outcomes[record_id] = outcome
    pending: list[_Candidate] = []
    for candidate in candidates:
        if candidate.record_id in report:  # an earlier call already did this record
            continue
        record = records.get(candidate.record_id)
        if record is None or record.status is not RecordStatus.ACTIVE:
            done.outcomes[candidate.record_id] = _outcome(
                candidate.record_id,
                candidate.version_before,
                errors.NOT_ACTIVE,
                {
                    "record_id": str(candidate.record_id),
                    "status": "missing" if record is None else record.status.value,
                },
            )
            continue
        if record.version != candidate.expected_version:
            done.outcomes[candidate.record_id] = _changed(candidate, record.version)
            continue
        refused = await _recheck_targets(session, candidate, records, shared)
        if refused is not None:
            done.outcomes[candidate.record_id] = refused
            continue
        pending.append(candidate)
    drafts: dict[UUID, _Draft] = await _lock_drafts(  # L2
        session, [candidate.record_id for candidate in pending]
    )
    recognised = await recognised_in(session, [item.document.jsonld for item in pending])
    for candidate in pending:
        draft = drafts.get(candidate.record_id)
        if draft is not None and draft.edited:
            done.outcomes[candidate.record_id] = _outcome(
                candidate.record_id,
                candidate.version_before,
                errors.ACTIVE_DRAFT,
                {"record_id": str(candidate.record_id), "draft_epoch": draft.draft_epoch},
            )
            continue
        record = records[candidate.record_id]
        outcome = await _write_version(
            session,
            record,
            candidate,
            user=user,
            batch_id=batch_id,
            revert=revert,
            settings=settings,
            recognised=recognised,
        )
        done.outcomes[candidate.record_id] = outcome
        if outcome.version_after is not None and draft is not None:
            # A draft without edits: discarded as merge discards a referrer's (its epoch + 1).
            await _ended_epoch(session, record, draft.draft_epoch)
            done.discarded[candidate.record_id] = draft.draft_epoch
    merged = {**report, **done.outcomes}
    if revert:
        batch.revert_report = _report(merged)
    else:
        batch.commit_report = _report(merged)
    await session.flush()
    return done


def _changed(candidate: _Candidate, version: int) -> RowOutcome:
    return _outcome(
        candidate.record_id,
        candidate.version_before,
        errors.CHANGED,
        {
            "record_id": str(candidate.record_id),
            "expected_version": candidate.expected_version,
            "version": version,
        },
    )


async def _run_chunk(
    sessions: async_sessionmaker[AsyncSession],
    *,
    batch_id: UUID,
    candidates: Sequence[_Candidate],
    early: Mapping[UUID, RowOutcome],
    user: CurrentUser,
    revert: bool,
    settings: Settings,
) -> _ChunkDone:
    async def work(session: AsyncSession, _unused: frozenset[UUID]) -> _ChunkDone:
        return await _write_chunk(
            session,
            batch_id=batch_id,
            candidates=candidates,
            early=early,
            user=user,
            revert=revert,
            settings=settings,
        )

    done: _ChunkDone = await _retrying(
        sessions, work, set(), deadlock_event="batch_deadlock_retried"
    )
    return done


# -- commit ------------------------------------------------------------------------------------


async def _read_batch(
    sessions: async_sessionmaker[AsyncSession], batch_id: UUID
) -> tuple[EditBatch, _Manifest]:
    async with sessions() as session:
        batch = await session.get(EditBatch, batch_id)
        if batch is None:
            raise errors.unknown_batch(batch_id)
        return batch, _Manifest.read(batch.manifest)


async def _prepare_commit(
    session: AsyncSession,
    entries: Sequence[BatchRecord],
    operation: Operation,
    settings: Settings,
) -> tuple[list[_Candidate], dict[UUID, RowOutcome]]:
    """Before the locks: each record's next data, checked; or the reason it is not written."""
    candidates: list[_Candidate] = []
    early: dict[UUID, RowOutcome] = {}
    found = {
        record.id: record
        for record in await session.scalars(
            select(Record).where(Record.id.in_([entry.record_id for entry in entries]))
        )
    }
    for entry in entries:
        record = found.get(entry.record_id)
        if record is None or record.status is not RecordStatus.ACTIVE:
            early[entry.record_id] = _outcome(
                entry.record_id,
                entry.version_before,
                errors.NOT_ACTIVE,
                {
                    "record_id": str(entry.record_id),
                    "status": "missing" if record is None else record.status.value,
                },
            )
            continue
        if record.version != entry.version_before:
            early[entry.record_id] = _outcome(
                entry.record_id,
                entry.version_before,
                errors.CHANGED,
                {
                    "record_id": str(entry.record_id),
                    "expected_version": entry.version_before,
                    "version": record.version,
                },
            )
            continue
        data, paths = apply_operation(record.data, operation)
        if not paths:  # cannot happen at the staged version; kept as a refusal, not a write
            early[entry.record_id] = _outcome(
                entry.record_id,
                entry.version_before,
                errors.CHANGED,
                {
                    "record_id": str(entry.record_id),
                    "expected_version": entry.version_before,
                    "version": record.version,
                },
            )
            continue
        checked = await _check(
            session,
            record,
            data,
            version_before=entry.version_before,
            settings=settings,
            baseline=record.data,
        )
        if isinstance(checked, RowOutcome):
            early[entry.record_id] = checked
        else:
            candidates.append(checked)
    return candidates, early


def _finished_notice(
    batch: EditBatch, user: CurrentUser, *, revert: bool, outcomes: Sequence[RowOutcome]
) -> Notice:
    """``batch_committed`` / ``batch_reverted``: the watchers of every record written and of
    the Set of a ``set`` selector (contract 2.9 §3.4)."""
    written = sorted(
        row.record_id
        for row in outcomes
        if row.version_after is not None and row.record_id is not None
    )
    watched: list[WatchTarget] = [
        target for record_id in written for target in record_targets(record_id)
    ]
    selected_set = batch.manifest.get("selector", {}).get("set")
    if isinstance(selected_set, str):
        watched.append((WatchTargetKind.SET, selected_set))
    return Notice(
        BatchFinished(
            actor_id=user.id,
            batch_id=batch.id,
            batch_kind=batch.kind,
            reverted=revert,
            written=len(written),
        ),
        watched=watched,
    )


@dataclass(frozen=True, slots=True)
class Completion:
    """What ``_finish`` needs to know about a batch, read under its row lock."""

    complete: bool
    """Every row (item) the commit or revert must decide has its outcome."""
    outcomes: list[RowOutcome]
    """Every outcome so far (the audit entry's counts, the notice's records)."""
    report: Mapping[str, Any] = field(default_factory=dict)
    """Added to ``commit_report`` / ``revert_report`` when the status changes."""


Completeness = Callable[[AsyncSession, EditBatch], Awaitable[Completion]]
"""``_finish``'s completeness test, given the session and the locked batch row."""


def _rows_complete(expected_rows: Collection[UUID], *, revert: bool) -> Completeness:
    """A find-and-replace batch: every expected record has a row in the report."""

    async def check(_session: AsyncSession, batch: EditBatch) -> Completion:
        report = _report_rows(batch.revert_report if revert else batch.commit_report)
        return Completion(set(expected_rows) <= set(report), list(report.values()))

    return check


async def _finish(
    sessions: async_sessionmaker[AsyncSession],
    batch_id: UUID,
    user: CurrentUser,
    *,
    revert: bool,
    completeness: Completeness,
) -> EditBatch:
    """Mark the batch committed (or reverted) once ``completeness`` says it is complete."""
    async with sessions() as session, session.begin():
        batch = await _lock_batch(session, batch_id)
        found = await completeness(session, batch)
        complete = found.complete
        before = batch.status
        if revert and batch.status is EditBatchStatus.COMMITTED and complete:
            batch.status = EditBatchStatus.REVERTED
            batch.reverted_at = await session.scalar(select(func.now()))
            batch.reverted_by = user.id
        elif not revert and batch.status is EditBatchStatus.STAGED and complete:
            batch.status = EditBatchStatus.COMMITTED
            batch.committed_at = await session.scalar(select(func.now()))
            batch.committed_by = user.id
        if batch.status is not before:
            if found.report:
                if revert:
                    batch.revert_report = {**(batch.revert_report or {}), **found.report}
                else:
                    batch.commit_report = {**(batch.commit_report or {}), **found.report}
            written = sum(1 for row in found.outcomes if row.version_after is not None)
            await write_admin_audit(
                session,
                actor_id=user.id,
                action=REVERT_ACTION if revert else COMMIT_ACTION,
                target=str(batch_id),
                before={"status": before.value},
                after={
                    "status": batch.status.value,
                    "written": written,
                    "refused": len(found.outcomes) - written,
                },
            )
            # Once per batch, in the one transaction that flips its status: a resumed commit
            # or revert still notifies once; the chunks notify nothing (contract 2.9 §3.1).
            await emit(
                session,
                [_finished_notice(batch, user, revert=revert, outcomes=found.outcomes)],
            )
        await session.flush()
        session.expunge(batch)
        return batch


async def _kind(sessions: async_sessionmaker[AsyncSession], batch_id: UUID) -> EditBatchKind:
    """The batch's ``kind``, read without a lock (404 ``LAE-BATCH-001``)."""
    async with sessions() as session:
        kind = await session.scalar(select(EditBatch.kind).where(EditBatch.id == batch_id))
    if kind is None:
        raise errors.unknown_batch(batch_id)
    return kind


async def commit(
    batch_id: UUID,
    user: CurrentUser,
    *,
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    settings: Settings,
    review_digest: str | None = None,
    accept_warnings: bool = False,
) -> CommitResult:
    """Apply a staged batch, ``CHUNK_SIZE`` records per transaction (module docstring).

    An import (``kind = import``) is committed by ``lae.batch.import_commit.commit_import`` with
    ``review_digest`` and ``accept_warnings``; every other kind ignores them.

    Raises 403 without ``publish``, 404 ``LAE-BATCH-001``, 409 ``LAE-BATCH-002`` when the batch
    is not ``staged``. Records that are not written are listed in ``refused`` with their code.
    """
    _require(user)
    bind_log_context(user_id=user.id)
    if await _kind(sessions, batch_id) is EditBatchKind.IMPORT:
        from lae.batch.import_commit import commit_import  # imports this module

        return await commit_import(
            batch_id,
            user,
            review_digest=review_digest,
            accept_warnings=accept_warnings,
            sessions=sessions,
            crdt=crdt,
            settings=settings,
        )
    batch, manifest = await _read_batch(sessions, batch_id)
    if batch.status is not EditBatchStatus.STAGED:
        raise errors.wrong_status(batch.status.value, EditBatchStatus.STAGED.value)
    done_before = _report_rows(batch.commit_report)
    todo = [entry for entry in manifest.records if entry.record_id not in done_before]
    chunks = 0
    for chunk in _chunks(todo, CHUNK_SIZE):
        async with sessions() as session:
            candidates, early = await _prepare_commit(session, chunk, manifest.operation, settings)
        done = await _run_chunk(
            sessions,
            batch_id=batch_id,
            candidates=candidates,
            early=early,
            user=user,
            revert=False,
            settings=settings,
        )
        chunks += 1
        await _close_rooms(crdt, done.discarded, "room_not_closed_after_batch")
    finished = await _finish(
        sessions,
        batch_id,
        user,
        revert=False,
        completeness=_rows_complete([entry.record_id for entry in manifest.records], revert=False),
    )
    rows = _report_rows(finished.commit_report)
    written = sorted(record_id for record_id, row in rows.items() if row.version_after is not None)
    refused = [rows[record_id] for record_id in sorted(rows) if rows[record_id].code is not None]
    logger.info(
        "batch_committed",
        batch_id=str(batch_id),
        written=len(written),
        refused=len(refused),
        chunks=chunks,
    )
    return CommitResult(
        batch_id=batch_id,
        status=finished.status,
        committed_at=finished.committed_at,
        written=written,
        refused=refused,
        chunks=chunks,
    )


# -- revert ------------------------------------------------------------------------------------


async def _prepare_revert(
    session: AsyncSession, rows: Sequence[RowOutcome], settings: Settings
) -> tuple[list[_Candidate], dict[UUID, RowOutcome]]:
    """Before the locks: what each written record would be restored to, checked; or why not."""
    candidates: list[_Candidate] = []
    early: dict[UUID, RowOutcome] = {}
    ids = [row.record_id for row in rows if row.record_id is not None]
    found = {
        record.id: record
        for record in await session.scalars(select(Record).where(Record.id.in_(ids)))
    }
    drafts = set(await _edited_drafts(session, ids))
    for row in rows:
        assert row.version_after is not None and row.record_id is not None
        record = found.get(row.record_id)
        if record is None or record.status is not RecordStatus.ACTIVE:
            early[row.record_id] = _outcome(
                row.record_id,
                row.version_after,
                errors.NOT_ACTIVE,
                {
                    "record_id": str(row.record_id),
                    "status": "missing" if record is None else record.status.value,
                },
            )
            continue
        if row.record_id in drafts:  # advisory; decided again under the lock
            early[row.record_id] = _outcome(
                row.record_id,
                record.version,
                errors.ACTIVE_DRAFT,
                {"record_id": str(row.record_id), "draft_epoch": record.draft_epoch},
            )
            continue
        committed = await _revision_json(session, row.record_id, row.version_after)
        now = resolve_merged_references(
            committed, await merge_ends(session, reference_ids(committed)), row.record_id
        ).document
        if not _unchanged(record.data, now):
            early[row.record_id] = _outcome(
                row.record_id,
                record.version,
                errors.CHANGED,
                {
                    "record_id": str(row.record_id),
                    "expected_version": row.version_after,
                    "version": record.version,
                },
            )
            continue
        restored = await _revision_json(session, row.record_id, row.version_before)
        checked = await _check(
            session,
            record,
            restored,
            version_before=record.version,
            settings=settings,
            baseline=None,
        )
        if isinstance(checked, RowOutcome):
            early[row.record_id] = checked
        else:
            candidates.append(checked)
    return candidates, early


async def revert(
    batch_id: UUID,
    user: CurrentUser,
    *,
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    settings: Settings,
    qlever: IndexClients | None = None,
) -> RevertResult:
    """Restore ``version_before`` of every record the commit wrote, as forward versions.

    Records changed since the commit, with an edited draft, deleted or merged, or whose
    restored data no longer validates are left as they are and listed in ``left`` (module
    docstring). Raises 403 without ``publish``, 404 ``LAE-BATCH-001``, 409 ``LAE-BATCH-002``
    when the batch is not ``committed``. An import is reverted by
    ``lae.batch.import_commit.revert_import`` (which needs ``qlever`` for its referrer check).
    """
    _require(user)
    bind_log_context(user_id=user.id)
    if await _kind(sessions, batch_id) is EditBatchKind.IMPORT:
        from lae.batch.import_commit import revert_import  # imports this module

        return await revert_import(
            batch_id, user, sessions=sessions, crdt=crdt, qlever=qlever, settings=settings
        )
    batch, _ = await _read_batch(sessions, batch_id)
    if batch.status is not EditBatchStatus.COMMITTED:
        raise errors.wrong_status(batch.status.value, EditBatchStatus.COMMITTED.value)
    written = [
        row for _, row in sorted(_report_rows(batch.commit_report).items()) if row.version_after
    ]
    done_before = _report_rows(batch.revert_report)
    todo = [row for row in written if row.record_id not in done_before]
    chunks = 0
    for chunk in _chunks(todo, CHUNK_SIZE):
        async with sessions() as session:
            candidates, early = await _prepare_revert(session, chunk, settings)
        done = await _run_chunk(
            sessions,
            batch_id=batch_id,
            candidates=candidates,
            early=early,
            user=user,
            revert=True,
            settings=settings,
        )
        chunks += 1
        await _close_rooms(crdt, done.discarded, "room_not_closed_after_batch")
    finished = await _finish(
        sessions,
        batch_id,
        user,
        revert=True,
        completeness=_rows_complete(
            [row.record_id for row in written if row.record_id is not None], revert=True
        ),
    )
    rows = _report_rows(finished.revert_report)
    restored = sorted(record_id for record_id, row in rows.items() if row.version_after is not None)
    left = [rows[record_id] for record_id in sorted(rows) if rows[record_id].code is not None]
    logger.info(
        "batch_reverted",
        batch_id=str(batch_id),
        restored=len(restored),
        left=len(left),
        chunks=chunks,
    )
    return RevertResult(
        batch_id=batch_id,
        status=finished.status,
        reverted_at=finished.reverted_at,
        restored=restored,
        left=left,
        chunks=chunks,
    )
