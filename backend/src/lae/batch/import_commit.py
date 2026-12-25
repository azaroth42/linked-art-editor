"""Commit and revert of a batch import (Step 2.15; contract 2.15 §3.4-§3.8, ADR-0049, ADR-0056).

**Commit** (``commit_import``) starts by pinning the review digest (§3.4): 428
``LAE-IMPORT-004`` without one, then under the batch row lock the batch must be a ``staged``
import and the digest the one already pinned (a resumed commit) or the current one (409
``LAE-IMPORT-005``); ``commit_report`` records it with ``accept_warnings``. From then on decisions
are refused, so every chunk works from the reviewed decisions.

It then plans **chunks** over the items without ``commit_outcome``, in ``seq`` order of each
entry's key (a unit's smallest ``seq``; any other item's own), each holding at most
``CHUNK_SIZE`` records to write; a unit is never split. Per chunk:

1. ``check_items`` (the one check, §3.3) in a read session, and the warning rule (§3.6 item 35);
2. one write transaction, repeated on ``40P01`` (``_retrying``): (L1) **one** ``lock_records``
   (update: the update targets; share: every existing row a checked document cites), (L3) the
   batch row (still ``staged``; items decided since are skipped), the re-checks under the locks
   (update targets at their checked version, batch's ``_recheck_targets`` for every document, no
   ``records`` row for a create id), (L2) ``_lock_drafts`` of the update targets, the writes, and
   every item's ``commit_outcome``;
3. the rooms of discarded drafts closed (``_close_rooms``, best effort).

An update is written by batch's ``_write_version``. A unit is written in a savepoint, whole or
not at all: for each member in ascending id its ``records`` row (version 1, ``draft_epoch`` 0),
revision 1 and a first-publish outbox event; then its source URIs as ``record_aliases`` (``source
= 'import'``, ``ON CONFLICT DO NOTHING``, ascending; the rows come after the records rows because
``record_aliases.record_id`` references ``records.id`` and the constraint is not deferrable); then
``entity_labels``. A refused member refuses its unit: it keeps its code, the others get
``LAE-IMPORT-022``. ``_finish`` marks the batch ``committed`` once every item has an outcome.

**Revert** (``revert_import``) reverts what the commit wrote, a commit unit (by the ``unit`` its
members' ``commit_outcome`` records) or an update at a time, in chunks of at most ``CHUNK_SIZE``
records: an update as Step 2.8 reverts a row (``_prepare_revert``, ``_write_version(revert=True)``);
a unit by tombstoning every member, only when every member is active, unchanged since revision 1
(merged references resolved), without an edited draft and cited by nobody outside the unit (no
record, no Value Set: ``list_uri_referrers`` under the locks). ``ReferrersUnavailable`` aborts the
call with 503 ``LAE-REC-008``; the chunks reverted before it stay.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import Uuid, bindparam, delete, select, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.api.records import RECORD_REFERENCED
from lae.auth import CurrentUser
from lae.auth.errors import permission_denied
from lae.batch import errors
from lae.batch.importing import (
    CheckedItem,
    Entry,
    check_items,
    digest_of,
    load_entries,
    load_records,
    resolution,
    units,
)
from lae.batch.service import (
    CHUNK_SIZE,
    CommitResult,
    Completion,
    RevertResult,
    RowOutcome,
    _Candidate,
    _finish,
    _lock_batch,
    _prepare_revert,
    _recheck_targets,
    _require,
    _violations,
    _write_version,
    summary_of,
)
from lae.crdt import store
from lae.crdt.client import CrdtWsClient
from lae.curation.delete import (
    DELETE_PERMISSION,
    _add_delete_event,
    _add_delete_revision,
    _drop_label,
    _tombstone,
    referrers_unavailable,
)
from lae.curation.merge import (
    _close_rooms,
    _Draft,
    _ended_epoch,
    _lock_drafts,
    _retrying,
    _revision_json,
    _unchanged,
)
from lae.curation.referrers import ReferrersUnavailable, list_uri_referrers
from lae.curation.resolve import merge_ends, resolve_merged_references
from lae.db.locks import lock_records
from lae.db.models import (
    EditBatch,
    EditBatchItem,
    EditBatchItemDecision,
    EditBatchItemKind,
    EditBatchKind,
    EditBatchStatus,
    OutboxEvent,
    OutboxEventKind,
    Record,
    RecordAlias,
    RecordRevision,
    RecordStatus,
    RevisionKind,
)
from lae.labels.normalize import known_reference_ids, normalize_refs
from lae.labels.refs import reference_ids
from lae.labels.upsert import upsert_entity_labels_for_record
from lae.logging import bind_log_context, get_logger
from lae.publish import errors as publish_errors
from lae.publish.service import _render, _target_rows
from lae.rdf import ExpansionError
from lae.settings import Settings
from lae.sync.active import IndexClients
from lae.validation.expansion import expansion_diagnostic
from lae.vocab.equivalents import Equivalents
from lae.vocab.recognised import recognised_in

IMPORT_ALIAS_SOURCE: Final = "import"
"""``record_aliases.source`` of the source URIs an import keeps (deleted by its revert)."""

ROOM_LOG_EVENT: Final = "room_not_closed_after_batch"

logger = get_logger(__name__)

__all__ = ["IMPORT_ALIAS_SOURCE", "commit_import", "revert_import"]


# -- helpers -----------------------------------------------------------------------------------


def _with_seq(outcome: RowOutcome, seq: int) -> RowOutcome:
    return outcome.model_copy(update={"params": {**outcome.params, "seq": seq}})


def _refusal(
    record_id: UUID | None, code: str, params: Mapping[str, Any], *, seq: int, version: int = 0
) -> RowOutcome:
    return RowOutcome(
        record_id=record_id, version_before=version, code=code, params={**params, "seq": seq}
    )


def _stored(outcome: RowOutcome, unit: int | None) -> dict[str, Any]:
    """An item's ``commit_outcome`` (``RowOutcome`` plus the unit it was written in)."""
    return {**outcome.model_dump(mode="json"), "unit": unit}


def _row_outcome(stored: Mapping[str, Any]) -> RowOutcome:
    return RowOutcome.model_validate({k: v for k, v in stored.items() if k != "unit"})


def _not_written(entry: Entry) -> RowOutcome | None:
    """The outcome of an item the commit never writes; ``None`` for one it may write."""
    if entry.kind is EditBatchItemKind.INVALID or entry.codes:
        return _refusal(
            entry.record_id,
            errors.OUTCOME_INVALID,
            {"codes": entry.codes},
            seq=entry.seq,
            version=entry.version_before or 0,
        )
    if entry.decision is EditBatchItemDecision.SKIP:
        return _refusal(entry.record_id, errors.OUTCOME_SKIPPED, {}, seq=entry.seq)
    if entry.decision is EditBatchItemDecision.LINK:
        return _refusal(
            entry.record_id,
            errors.OUTCOME_LINKED,
            {"duplicate_of": entry.duplicate_of},
            seq=entry.seq,
        )
    return None


def _warnings_of(diagnostics: Iterable[Mapping[str, Any]]) -> frozenset[tuple[str, str]]:
    return frozenset(
        (str(d["code"]), str(d.get("path", "")))
        for d in diagnostics
        if d.get("severity") == "warning"
    )


def _warning_rule(entry: Entry, checked: CheckedItem, accept_warnings: bool) -> RowOutcome | None:
    """§3.6 item 35: ``None`` when the item may be written, else its refusal."""
    assert entry.record_id is not None
    found = checked.warnings
    staged = _warnings_of(entry.diagnostics)
    baseline = checked.baseline
    version = entry.version_before or 0
    if not found <= staged | baseline:
        new = [
            item
            for item in checked.diagnostics
            if item.severity == "warning" and (item.code, item.path) not in staged | baseline
        ]
        return _refusal(
            entry.record_id,
            errors.NEW_WARNINGS,
            {
                "record_id": str(entry.record_id),
                "warnings": [item.model_dump(mode="json") for item in new],
            },
            seq=entry.seq,
            version=version,
        )
    if found <= baseline or accept_warnings:
        return None
    unaccepted = [
        item
        for item in checked.diagnostics
        if item.severity == "warning" and (item.code, item.path) not in baseline
    ]
    refusal = publish_errors.warnings_not_accepted(
        {entry.record_id: unaccepted},
        [(entry.record_id, item.code, item.path) for item in unaccepted],
    )
    return _refusal(entry.record_id, refusal.code, refusal.params, seq=entry.seq, version=version)


def _accepted(checked: CheckedItem) -> list[dict[str, str]]:
    """``accepted_warnings`` of the revision: ``W`` as ``{code, path}``."""
    return [
        {"code": code, "path": path} for path, code in sorted((p, c) for c, p in checked.warnings)
    ]


_OUTCOMES: Final = (
    text(
        "SELECT seq, commit_outcome, revert_outcome FROM edit_batch_items "
        "WHERE batch_id = :batch_id AND seq = ANY(:seqs)"
    )
    .bindparams(
        bindparam("batch_id", type_=Uuid),
        bindparam("seqs"),
    )
    .columns(commit_outcome=JSONB, revert_outcome=JSONB)
)


async def _decided(
    session: AsyncSession, batch_id: UUID, seqs: Iterable[int], *, revert: bool
) -> set[int]:
    """The items of ``seqs`` that have their outcome already (read under the batch lock)."""
    rows = await session.execute(_OUTCOMES, {"batch_id": batch_id, "seqs": sorted(set(seqs))})
    return {
        row.seq
        for row in rows
        if (row.revert_outcome if revert else row.commit_outcome) is not None
    }


async def _store_outcomes(
    session: AsyncSession, batch_id: UUID, outcomes: Mapping[int, dict[str, Any]], *, revert: bool
) -> None:
    if not outcomes:
        return
    column = "revert_outcome" if revert else "commit_outcome"
    await session.execute(
        update(EditBatchItem),
        [
            {"batch_id": batch_id, "seq": seq, column: outcome}
            for seq, outcome in sorted(outcomes.items())
        ],
    )


def _pack[T](groups: Sequence[tuple[T, int]]) -> list[list[T]]:
    """Chunks of ``groups`` in order, each of at most ``CHUNK_SIZE`` weight; a group is whole."""
    chunks: list[list[T]] = []
    current: list[T] = []
    weight = 0
    for group, size in groups:
        if current and weight + size > CHUNK_SIZE:
            chunks.append(current)
            current, weight = [], 0
        current.append(group)
        weight += size
    if current:
        chunks.append(current)
    return chunks


# -- commit: the digest ------------------------------------------------------------------------


async def _pin(
    sessions: async_sessionmaker[AsyncSession],
    batch_id: UUID,
    user: CurrentUser,
    *,
    review_digest: str,
    accept_warnings: bool,
) -> bool:
    """§3.4 item 22 under the batch row lock; return the ``accept_warnings`` the commit uses."""
    async with sessions() as session, session.begin():
        batch = await _lock_batch(session, batch_id)
        if batch.kind is not EditBatchKind.IMPORT:
            raise errors.invalid_request("kind", batch.kind.value)
        if batch.status is not EditBatchStatus.STAGED:
            raise errors.wrong_status(batch.status.value, EditBatchStatus.STAGED.value)
        report = dict(batch.commit_report or {})
        pinned = report.get("review_digest")
        if pinned is not None:
            if review_digest != pinned:
                raise errors.digest_stale(str(pinned))
            return bool(report.get("accept_warnings", False))
        current = digest_of(await load_entries(session, batch_id))
        if review_digest != current:
            raise errors.digest_stale(current)
        batch.commit_report = {
            "review_digest": current,
            "accept_warnings": accept_warnings,
            "started_by": str(user.id),
            "started_at": datetime.now(UTC).isoformat(),
        }
    return accept_warnings


# -- commit: one chunk -------------------------------------------------------------------------


@dataclass(slots=True)
class _Unit:
    """A unit to write: its key, its members (ascending ``seq``) and their checks."""

    key: int
    members: list[Entry]
    checked: dict[int, CheckedItem] = field(default_factory=dict)


@dataclass(slots=True)
class _Update:
    entry: Entry
    candidate: _Candidate


@dataclass(slots=True)
class _Plan:
    """What one chunk does, decided before the locks."""

    early: dict[int, RowOutcome] = field(default_factory=dict)
    """Items decided by the check (and items never written), by ``seq``."""
    unit_of: dict[int, int] = field(default_factory=dict)
    units: list[_Unit] = field(default_factory=list)
    updates: list[_Update] = field(default_factory=list)

    @property
    def seqs(self) -> list[int]:
        found = set(self.early)
        found |= {member.seq for unit in self.units for member in unit.members}
        found |= {item.entry.seq for item in self.updates}
        return sorted(found)


def _refuse_unit(
    members: Sequence[Entry], refused: Mapping[int, RowOutcome]
) -> dict[int, RowOutcome]:
    """Every member's outcome when ``refused`` (some members' own codes) refuses the unit."""
    by_seq = min(refused)
    return {
        member.seq: refused.get(member.seq)
        or _refusal(
            member.record_id, errors.OUTCOME_UNIT_REFUSED, {"by_seq": by_seq}, seq=member.seq
        )
        for member in members
    }


async def _plan_chunk(
    session: AsyncSession,
    batch_id: UUID,
    chunk: Sequence[Entry],
    *,
    unit_of: Mapping[int, int],
    resolved_to: Mapping[str, str],
    accept_warnings: bool,
    settings: Settings,
) -> _Plan:
    """§3.5 item 24: the check before the locks (a read session, no lock)."""
    plan = _Plan(unit_of={seq: key for seq, key in unit_of.items()})
    to_check: list[Entry] = []
    for entry in chunk:
        never = _not_written(entry)
        if never is not None:
            plan.early[entry.seq] = never
        else:
            to_check.append(entry)
    by_seq = {entry.seq: entry for entry in to_check}
    await load_records(session, batch_id, by_seq, by_seq)
    results = await check_items(
        session,
        [entry.view(settings.base_uri, unit_of.get(entry.seq)) for entry in to_check],
        resolution=resolved_to,
        settings=settings,
    )
    groups: dict[int, list[Entry]] = {}
    for entry in to_check:
        if entry.kind is EditBatchItemKind.CREATE:
            groups.setdefault(unit_of[entry.seq], []).append(entry)
            continue
        result = results[entry.seq]
        if isinstance(result, RowOutcome):
            plan.early[entry.seq] = _with_seq(result, entry.seq)
        elif not result.ok or result.candidate is None:
            assert entry.record_id is not None
            plan.early[entry.seq] = _with_seq(
                _violations(entry.record_id, entry.version_before or 0, result.diagnostics),
                entry.seq,
            )
        elif (refused := _warning_rule(entry, result, accept_warnings)) is not None:
            plan.early[entry.seq] = refused
        else:
            plan.updates.append(_Update(entry, result.candidate))
    for key, members in sorted(groups.items()):
        unit = _Unit(key, sorted(members, key=lambda member: member.seq))
        unit_refused: dict[int, RowOutcome] = {}
        for member in unit.members:
            assert member.record_id is not None
            result = results[member.seq]
            if isinstance(result, RowOutcome):
                unit_refused[member.seq] = _with_seq(result, member.seq)
            elif not result.ok:
                unit_refused[member.seq] = _with_seq(
                    _violations(member.record_id, 0, result.diagnostics), member.seq
                )
            elif (bad := _warning_rule(member, result, accept_warnings)) is not None:
                unit_refused[member.seq] = bad
            else:
                unit.checked[member.seq] = result
        if unit_refused:
            plan.early.update(_refuse_unit(unit.members, unit_refused))
        else:
            plan.units.append(unit)
    return plan


@dataclass(slots=True)
class _ChunkDone:
    outcomes: dict[int, RowOutcome] = field(default_factory=dict)
    discarded: dict[UUID, int] = field(default_factory=dict)


class _UnitRefused(Exception):  # noqa: N818  (control flow: roll the savepoint back)
    def __init__(self, refused: Mapping[int, RowOutcome]) -> None:
        super().__init__(len(refused))
        self.refused = dict(refused)


def _unit_candidate(member: Entry, checked: CheckedItem) -> _Candidate:
    assert member.record_id is not None and checked.document is not None
    return _Candidate(
        record_id=member.record_id,
        expected_version=0,
        version_before=0,
        document=checked.document,
        warnings=_accepted(checked),
    )


async def _write_unit(
    session: AsyncSession,
    unit: _Unit,
    *,
    user: CurrentUser,
    batch_id: UUID,
    settings: Settings,
    recognised: Equivalents,
) -> dict[int, RowOutcome]:
    """§3.5 item 28: the unit's records, revisions, events, aliases and labels (in the caller's
    savepoint); raises ``_UnitRefused`` when the unit cannot be written."""
    members = sorted(unit.members, key=lambda member: str(member.record_id))
    unit_uris = {unit.checked[member.seq].document.uri for member in members}  # type: ignore[union-attr]
    written: list[Record] = []
    for member in members:
        checked = unit.checked[member.seq]
        document = checked.document
        assert document is not None and member.record_id is not None
        known = await known_reference_ids(session, document.jsonld) | unit_uris
        data = normalize_refs(document.jsonld, known)
        try:
            rendered = await asyncio.to_thread(
                _render, data, document.uri, settings.context_version
            )
        except ExpansionError as error:
            culprit = _violations(
                member.record_id, 0, [expansion_diagnostic(error, data, document.uri)]
            )
            raise _UnitRefused({member.seq: _with_seq(culprit, member.seq)}) from error
        record = Record(
            id=member.record_id,
            uri=document.uri,
            type=str(data["type"]),
            status=RecordStatus.ACTIVE,
            version=1,
            etag=rendered.etag,
            data=data,
            context_version=settings.context_version,
            draft_epoch=0,
        )
        session.add(record)
        session.add(
            RecordRevision(
                record_id=member.record_id,
                version=1,
                kind=RevisionKind.PUBLISH,
                ntriples_zstd=rendered.ntriples_zstd,
                jsonld_zstd=rendered.jsonld_zstd,
                context_version=settings.context_version,
                authors=[user.id],
                published_by=user.id,
                summary=summary_of(batch_id),
                accepted_warnings=_accepted(checked),
            )
        )
        session.add(
            OutboxEvent(
                kind=OutboxEventKind.PUBLISH,
                record_id=member.record_id,
                from_version=None,
                to_version=1,
                payload={
                    "context_version": settings.context_version,
                    "drift_check": False,
                    "edit_batch_id": str(batch_id),
                },
            )
        )
        written.append(record)
    await session.flush()
    aliases = sorted(
        (member.source_uri, member) for member in members if member.source_uri is not None
    )
    for alias_uri, member in aliases:
        inserted = await session.scalar(
            pg_insert(RecordAlias)
            .values(alias_uri=alias_uri, record_id=member.record_id, source=IMPORT_ALIAS_SOURCE)
            .on_conflict_do_nothing(index_elements=["alias_uri"])
            .returning(RecordAlias.alias_uri)
        )
        if inserted is None:
            holder = await session.scalar(
                select(RecordAlias.record_id).where(RecordAlias.alias_uri == alias_uri)
            )
            taken = _refusal(
                member.record_id,
                errors.OUTCOME_ALIAS_TAKEN,
                {"alias_uri": alias_uri, "record_id": None if holder is None else str(holder)},
                seq=member.seq,
            )
            raise _UnitRefused({member.seq: taken})
    for record in written:
        await upsert_entity_labels_for_record(session, record, settings.label_language, recognised)
    return {
        member.seq: RowOutcome(
            record_id=member.record_id,
            version_before=0,
            version_after=1,
            params={"seq": member.seq},
        )
        for member in members
    }


async def _write_chunk(
    session: AsyncSession,
    plan: _Plan,
    *,
    batch_id: UUID,
    user: CurrentUser,
    settings: Settings,
) -> _ChunkDone:
    """One transaction: L1, the batch row, the re-checks, L2, the writes, the outcomes."""
    update_ids = [item.candidate.record_id for item in plan.updates]
    own_uris = {item.candidate.document.uri for item in plan.updates}
    documents = [item.candidate.document for item in plan.updates]
    for unit in plan.units:
        for checked in unit.checked.values():
            assert checked.document is not None
            own_uris.add(checked.document.uri)
            documents.append(checked.document)
    cited: set[str] = set()
    for document in documents:
        cited |= reference_ids(document.jsonld)
    share = set(await _target_rows(session, cited - own_uris)) - set(update_ids)
    records, shared = await lock_records(session, update=update_ids, share=share)  # L1
    batch = await _lock_batch(session, batch_id)  # L3
    if batch.status is not EditBatchStatus.STAGED:
        raise errors.wrong_status(batch.status.value, EditBatchStatus.STAGED.value)
    decided = await _decided(session, batch_id, plan.seqs, revert=False)
    done = _ChunkDone()
    for seq, outcome in plan.early.items():
        if seq not in decided:
            done.outcomes[seq] = outcome
    # Re-checks under the locks (§3.5 item 26).
    updates: list[_Update] = []
    for item in plan.updates:
        seq, candidate = item.entry.seq, item.candidate
        if seq in decided:
            continue
        record = records.get(candidate.record_id)
        if record is None or record.status is not RecordStatus.ACTIVE:
            done.outcomes[seq] = _refusal(
                candidate.record_id,
                errors.NOT_ACTIVE,
                {
                    "record_id": str(candidate.record_id),
                    "status": "missing" if record is None else record.status.value,
                },
                seq=seq,
                version=candidate.version_before,
            )
        elif record.version != candidate.expected_version:
            done.outcomes[seq] = _refusal(
                candidate.record_id,
                errors.CHANGED,
                {
                    "record_id": str(candidate.record_id),
                    "expected_version": candidate.expected_version,
                    "version": record.version,
                },
                seq=seq,
                version=candidate.version_before,
            )
        elif (refused := await _recheck_targets(session, candidate, records, shared)) is not None:
            done.outcomes[seq] = _with_seq(refused, seq)
        else:
            updates.append(item)
    units: list[_Unit] = []
    for unit in plan.units:
        if any(member.seq in decided for member in unit.members):
            continue  # an earlier call wrote (or refused) this unit whole
        existing = await session.scalars(
            select(Record.id).where(Record.id.in_([member.record_id for member in unit.members]))
        )
        if found := list(existing):
            raise RuntimeError(f"import {batch_id}: minted ids already have rows: {found}")
        refused_members: dict[int, RowOutcome] = {}
        for member in unit.members:
            candidate = _unit_candidate(member, unit.checked[member.seq])
            refused = await _recheck_targets(session, candidate, records, shared)
            if refused is not None:
                refused_members[member.seq] = _with_seq(refused, member.seq)
        if refused_members:
            done.outcomes.update(_refuse_unit(unit.members, refused_members))
        else:
            units.append(unit)
    drafts: dict[UUID, _Draft] = await _lock_drafts(  # L2
        session, [item.candidate.record_id for item in updates]
    )
    # Once for the chunk, whose own concepts count, for the labels of all it writes.
    recognised = await recognised_in(
        session,
        [
            *(item.candidate.document.jsonld for item in updates),
            *(
                checked.document.jsonld
                for unit in units
                for checked in unit.checked.values()
                if checked.document is not None
            ),
        ],
    )
    for item in updates:
        seq, candidate = item.entry.seq, item.candidate
        draft = drafts.get(candidate.record_id)
        if draft is not None and draft.edited:
            done.outcomes[seq] = _refusal(
                candidate.record_id,
                errors.ACTIVE_DRAFT,
                {"record_id": str(candidate.record_id), "draft_epoch": draft.draft_epoch},
                seq=seq,
                version=candidate.version_before,
            )
            continue
        record = records[candidate.record_id]
        outcome = await _write_version(
            session,
            record,
            candidate,
            user=user,
            batch_id=batch_id,
            revert=False,
            settings=settings,
            recognised=recognised,
        )
        done.outcomes[seq] = _with_seq(outcome, seq)
        if outcome.version_after is not None and draft is not None:
            await _ended_epoch(session, record, draft.draft_epoch)
            done.discarded[candidate.record_id] = draft.draft_epoch
    for unit in units:
        savepoint = await session.begin_nested()
        try:
            written = await _write_unit(
                session,
                unit,
                user=user,
                batch_id=batch_id,
                settings=settings,
                recognised=recognised,
            )
        except _UnitRefused as refusal:
            await savepoint.rollback()
            done.outcomes.update(_refuse_unit(unit.members, refusal.refused))
            continue
        await savepoint.commit()
        done.outcomes.update(written)
    await _store_outcomes(
        session,
        batch_id,
        {seq: _stored(outcome, plan.unit_of.get(seq)) for seq, outcome in done.outcomes.items()},
        revert=False,
    )
    await session.flush()
    return done


async def _run_chunk(
    sessions: async_sessionmaker[AsyncSession],
    plan: _Plan,
    *,
    batch_id: UUID,
    user: CurrentUser,
    settings: Settings,
) -> _ChunkDone:
    async def work(session: AsyncSession, _unused: frozenset[UUID]) -> _ChunkDone:
        return await _write_chunk(session, plan, batch_id=batch_id, user=user, settings=settings)

    done: _ChunkDone = await _retrying(
        sessions, work, set(), deadlock_event="import_deadlock_retried"
    )
    return done


# -- commit ------------------------------------------------------------------------------------


_ALL_OUTCOMES: Final = (
    text(
        "SELECT seq, commit_outcome, revert_outcome FROM edit_batch_items "
        "WHERE batch_id = :batch_id ORDER BY seq"
    )
    .bindparams(bindparam("batch_id", type_=Uuid))
    .columns(commit_outcome=JSONB, revert_outcome=JSONB)
)


def _commit_counts(outcomes: Iterable[RowOutcome]) -> dict[str, int]:
    counts = {"written": 0, "refused": 0, "skipped": 0, "linked": 0, "invalid": 0}
    for outcome in outcomes:
        if outcome.version_after is not None:
            counts["written"] += 1
        elif outcome.code == errors.OUTCOME_SKIPPED:
            counts["skipped"] += 1
        elif outcome.code == errors.OUTCOME_LINKED:
            counts["linked"] += 1
        elif outcome.code == errors.OUTCOME_INVALID:
            counts["invalid"] += 1
        else:
            counts["refused"] += 1
    return counts


async def _commit_complete(session: AsyncSession, batch: EditBatch) -> Completion:
    """Every item has its ``commit_outcome``."""
    rows = list(await session.execute(_ALL_OUTCOMES, {"batch_id": batch.id}))
    outcomes = [_row_outcome(row.commit_outcome) for row in rows if row.commit_outcome]
    complete = all(row.commit_outcome is not None for row in rows)
    return Completion(complete, outcomes, _commit_counts(outcomes))


async def _revert_complete(session: AsyncSession, batch: EditBatch) -> Completion:
    """Every item the commit wrote has its ``revert_outcome``."""
    rows = list(await session.execute(_ALL_OUTCOMES, {"batch_id": batch.id}))
    written = [row for row in rows if (row.commit_outcome or {}).get("version_after") is not None]
    outcomes = [_row_outcome(row.revert_outcome) for row in written if row.revert_outcome]
    complete = all(row.revert_outcome is not None for row in written)
    restored = sum(1 for outcome in outcomes if outcome.version_after is not None)
    return Completion(complete, outcomes, {"restored": restored, "left": len(outcomes) - restored})


def _plan_commit(pending: Sequence[Entry], unit_of: Mapping[int, int]) -> list[list[Entry]]:
    """§3.5 item 23: chunks in ``seq`` order of each entry's key, units whole."""
    groups: dict[int, list[Entry]] = {}
    for entry in pending:
        groups.setdefault(unit_of.get(entry.seq, entry.seq), []).append(entry)
    weighted: list[tuple[list[Entry], int]] = []
    for _key, members in sorted(groups.items()):
        weight = sum(1 for member in members if _not_written(member) is None)
        weighted.append((members, weight))
    return [[entry for group in chunk for entry in group] for chunk in _pack(weighted)]


async def commit_import(
    batch_id: UUID,
    user: CurrentUser,
    *,
    review_digest: str | None,
    accept_warnings: bool,
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    settings: Settings,
) -> CommitResult:
    """Commit a staged import (module docstring).

    Raises 403 without ``publish``; 428 ``LAE-IMPORT-004`` without ``review_digest``; 409
    ``LAE-BATCH-002`` when the batch is not ``staged``; 409 ``LAE-IMPORT-005`` for another
    digest. Items not written are listed in ``refused`` with their code.
    """
    _require(user)
    bind_log_context(user_id=user.id)
    if review_digest is None:
        raise errors.digest_missing()
    accept = await _pin(
        sessions, batch_id, user, review_digest=review_digest, accept_warnings=accept_warnings
    )
    async with sessions() as session:
        entries = await load_entries(session, batch_id)
    resolved_to = resolution(entries, settings.base_uri)
    unit_of = units(entries, resolved_to, settings.base_uri)
    pending = [entry for entry in entries if entry.commit_outcome is None]
    chunks = 0
    for chunk in _plan_commit(pending, unit_of):
        async with sessions() as session:
            plan = await _plan_chunk(
                session,
                batch_id,
                chunk,
                unit_of=unit_of,
                resolved_to=resolved_to,
                accept_warnings=accept,
                settings=settings,
            )
        done = await _run_chunk(sessions, plan, batch_id=batch_id, user=user, settings=settings)
        chunks += 1
        await _close_rooms(crdt, done.discarded, ROOM_LOG_EVENT)
    finished = await _finish(sessions, batch_id, user, revert=False, completeness=_commit_complete)
    async with sessions() as session:
        rows = list(await session.execute(_ALL_OUTCOMES, {"batch_id": batch_id}))
    outcomes = [_row_outcome(row.commit_outcome) for row in rows if row.commit_outcome]
    written = sorted(
        outcome.record_id
        for outcome in outcomes
        if outcome.version_after is not None and outcome.record_id is not None
    )
    refused = [outcome for outcome in outcomes if outcome.code is not None]
    logger.info("import_committed", written=len(written), refused=len(refused), chunks=chunks)
    return CommitResult(
        batch_id=batch_id,
        status=finished.status,
        committed_at=finished.committed_at,
        written=written,
        refused=refused,
        chunks=chunks,
    )


# -- revert ------------------------------------------------------------------------------------


@dataclass(slots=True)
class _RevertUnit:
    key: int
    members: list[Entry]


@dataclass(slots=True)
class _RevertPlan:
    units: list[_RevertUnit] = field(default_factory=list)
    updates: dict[UUID, Entry] = field(default_factory=dict)
    """Update items by record id."""
    candidates: list[_Candidate] = field(default_factory=list)
    early: dict[UUID, RowOutcome] = field(default_factory=dict)

    @property
    def seqs(self) -> list[int]:
        found = {member.seq for unit in self.units for member in unit.members}
        return sorted(found | {entry.seq for entry in self.updates.values()})


def _written_outcome(entry: Entry) -> RowOutcome:
    assert entry.commit_outcome is not None
    return _row_outcome(entry.commit_outcome)


async def _plan_revert(
    session: AsyncSession, chunk: Sequence[_RevertUnit | Entry], settings: Settings
) -> _RevertPlan:
    """Before the locks: each update's restored version, checked (``_prepare_revert``)."""
    plan = _RevertPlan()
    rows: list[RowOutcome] = []
    for part in chunk:
        if isinstance(part, _RevertUnit):
            plan.units.append(part)
        else:
            assert part.record_id is not None
            plan.updates[part.record_id] = part
            rows.append(_written_outcome(part))
    if rows:
        plan.candidates, plan.early = await _prepare_revert(session, rows, settings)
    return plan


async def _unit_left(
    session: AsyncSession,
    unit: _RevertUnit,
    records: Mapping[UUID, Record],
    *,
    qlever: IndexClients | None,
) -> dict[int, RowOutcome] | None:
    """§3.8 items 41-42 under the locks: the unit's outcomes when it is left, else ``None``."""
    for member in unit.members:
        assert member.record_id is not None
        record = records.get(member.record_id)
        written = _written_outcome(member)
        assert written.version_after is not None
        if record is None or record.status is not RecordStatus.ACTIVE:
            return _refuse_unit(
                unit.members,
                {
                    member.seq: _refusal(
                        member.record_id,
                        errors.NOT_ACTIVE,
                        {
                            "record_id": str(member.record_id),
                            "status": "missing" if record is None else record.status.value,
                        },
                        seq=member.seq,
                        version=written.version_after if record is None else record.version,
                    )
                },
            )
        committed = await _revision_json(session, member.record_id, written.version_after)
        now = resolve_merged_references(
            committed, await merge_ends(session, reference_ids(committed)), member.record_id
        ).document
        if not _unchanged(record.data, now):
            return _refuse_unit(
                unit.members,
                {
                    member.seq: _refusal(
                        member.record_id,
                        errors.CHANGED,
                        {
                            "record_id": str(member.record_id),
                            "expected_version": written.version_after,
                            "version": record.version,
                        },
                        seq=member.seq,
                        version=record.version,
                    )
                },
            )
    ids = [member.record_id for member in unit.members if member.record_id is not None]
    uris = {records[record_id].uri for record_id in ids}
    aliases = await session.scalars(
        select(RecordAlias.alias_uri).where(RecordAlias.record_id.in_(ids))
    )
    try:
        found = await list_uri_referrers(
            session, uris | set(aliases), qlever, limit=len(unit.members) + CHUNK_SIZE
        )
    except ReferrersUnavailable as error:
        raise referrers_unavailable(error.reason) from error
    outside_ids = set(found.records) - set(ids)
    outside = sorted((await _uris_of(session, outside_ids)).values())
    if outside or found.vocabularies or found.exceeded:
        first = unit.members[0]
        assert first.record_id is not None
        return _refuse_unit(
            unit.members,
            {
                first.seq: _refusal(
                    first.record_id,
                    RECORD_REFERENCED,
                    {
                        "total": len(outside),
                        "records": outside,
                        "vocabularies": list(found.vocabularies),
                        "exceeded": found.exceeded,
                    },
                    seq=first.seq,
                    version=records[first.record_id].version,
                )
            },
        )
    return None


async def _uris_of(session: AsyncSession, ids: Iterable[UUID]) -> dict[UUID, str]:
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(select(Record.id, Record.uri).where(Record.id.in_(wanted)))
    return {row[0]: row[1] for row in rows}


async def _tombstone_unit(
    session: AsyncSession,
    unit: _RevertUnit,
    records: Mapping[UUID, Record],
    *,
    user: CurrentUser,
    batch_id: UUID,
) -> dict[int, RowOutcome]:
    """§3.8 item 45: tombstone every member, in ascending id order."""
    found: dict[int, RowOutcome] = {}
    members = sorted(unit.members, key=lambda member: str(member.record_id))
    for member in members:
        assert member.record_id is not None
        record = records[member.record_id]
        previous, epoch = record.version, record.draft_epoch
        _tombstone(record)
        context_version = await _add_delete_revision(
            session, record, previous, user, summary=summary_of(batch_id, revert=True)
        )
        session.add(
            _add_delete_event(
                record, previous, context_version, payload_extra={"edit_batch_id": str(batch_id)}
            )
        )
        await _drop_label(session, record.uri)
        await session.flush()
        ended = await store.delete_draft(session, record.id)
        if ended != epoch + 1:
            raise RuntimeError(
                f"{record.id}: draft_epoch is {ended} after the draft was deleted, "
                f"expected {epoch + 1}"
            )
        found[member.seq] = RowOutcome(
            record_id=record.id,
            version_before=previous,
            version_after=previous + 1,
            params={"seq": member.seq},
        )
    await session.execute(
        delete(RecordAlias).where(
            RecordAlias.record_id.in_([member.record_id for member in members]),
            RecordAlias.source == IMPORT_ALIAS_SOURCE,
        )
    )
    return found


async def _revert_chunk(
    session: AsyncSession,
    plan: _RevertPlan,
    *,
    batch_id: UUID,
    user: CurrentUser,
    qlever: IndexClients | None,
    settings: Settings,
) -> _ChunkDone:
    """One revert transaction (§3.8 item 43): L1, the batch row, the re-checks (the referrer
    check among them), L2, the writes, the outcomes."""
    member_ids = [
        member.record_id
        for unit in plan.units
        for member in unit.members
        if member.record_id is not None
    ]
    update_ids = list(plan.updates)
    restored_uris = {candidate.document.uri for candidate in plan.candidates}
    cited: set[str] = set()
    for candidate in plan.candidates:
        cited |= reference_ids(candidate.document.jsonld)
    locked_ids = set(member_ids) | set(update_ids)
    share = set(await _target_rows(session, cited - restored_uris)) - locked_ids
    records, shared = await lock_records(session, update=locked_ids, share=share)  # L1
    batch = await _lock_batch(session, batch_id)  # L3
    if batch.status is not EditBatchStatus.COMMITTED:
        raise errors.wrong_status(batch.status.value, EditBatchStatus.COMMITTED.value)
    decided = await _decided(session, batch_id, plan.seqs, revert=True)
    done = _ChunkDone()
    for record_id, outcome in plan.early.items():
        entry = plan.updates[record_id]
        if entry.seq not in decided:
            done.outcomes[entry.seq] = _with_seq(outcome, entry.seq)
    updates: list[_Candidate] = []
    for candidate in plan.candidates:
        entry = plan.updates[candidate.record_id]
        if entry.seq in decided:
            continue
        record = records.get(candidate.record_id)
        if record is None or record.status is not RecordStatus.ACTIVE:
            done.outcomes[entry.seq] = _refusal(
                candidate.record_id,
                errors.NOT_ACTIVE,
                {
                    "record_id": str(candidate.record_id),
                    "status": "missing" if record is None else record.status.value,
                },
                seq=entry.seq,
                version=candidate.version_before,
            )
        elif record.version != candidate.expected_version:
            done.outcomes[entry.seq] = _refusal(
                candidate.record_id,
                errors.CHANGED,
                {
                    "record_id": str(candidate.record_id),
                    "expected_version": candidate.expected_version,
                    "version": record.version,
                },
                seq=entry.seq,
                version=candidate.version_before,
            )
        elif (refused := await _recheck_targets(session, candidate, records, shared)) is not None:
            done.outcomes[entry.seq] = _with_seq(refused, entry.seq)
        else:
            updates.append(candidate)
    units: list[_RevertUnit] = []
    for unit in plan.units:
        if any(member.seq in decided for member in unit.members):
            continue
        left = await _unit_left(session, unit, records, qlever=qlever)
        if left is not None:
            done.outcomes.update(left)
        else:
            units.append(unit)
    drafts: dict[UUID, _Draft] = await _lock_drafts(  # L2
        session,
        [candidate.record_id for candidate in updates]
        + [member.record_id for unit in units for member in unit.members if member.record_id],
    )
    for unit in units:
        edited = [
            member
            for member in unit.members
            if member.record_id in drafts and drafts[member.record_id].edited
        ]
        if edited:
            member = edited[0]
            assert member.record_id is not None
            edited_draft = drafts[member.record_id]
            done.outcomes.update(
                _refuse_unit(
                    unit.members,
                    {
                        member.seq: _refusal(
                            member.record_id,
                            errors.ACTIVE_DRAFT,
                            {
                                "record_id": str(member.record_id),
                                "draft_epoch": edited_draft.draft_epoch,
                            },
                            seq=member.seq,
                            version=records[member.record_id].version,
                        )
                    },
                )
            )
            continue
        for member in unit.members:
            if member.record_id is not None and member.record_id in drafts:
                done.discarded[member.record_id] = drafts[member.record_id].draft_epoch
        done.outcomes.update(
            await _tombstone_unit(session, unit, records, user=user, batch_id=batch_id)
        )
    recognised = await recognised_in(session, [item.document.jsonld for item in updates])
    for candidate in updates:
        entry = plan.updates[candidate.record_id]
        draft = drafts.get(candidate.record_id)
        if draft is not None and draft.edited:
            done.outcomes[entry.seq] = _refusal(
                candidate.record_id,
                errors.ACTIVE_DRAFT,
                {"record_id": str(candidate.record_id), "draft_epoch": draft.draft_epoch},
                seq=entry.seq,
                version=candidate.version_before,
            )
            continue
        record = records[candidate.record_id]
        outcome = await _write_version(
            session,
            record,
            candidate,
            user=user,
            batch_id=batch_id,
            revert=True,
            settings=settings,
            recognised=recognised,
        )
        done.outcomes[entry.seq] = _with_seq(outcome, entry.seq)
        if outcome.version_after is not None and draft is not None:
            await _ended_epoch(session, record, draft.draft_epoch)
            done.discarded[candidate.record_id] = draft.draft_epoch
    await _store_outcomes(
        session,
        batch_id,
        {seq: outcome.model_dump(mode="json") for seq, outcome in done.outcomes.items()},
        revert=True,
    )
    await session.flush()
    return done


def _plan_reverts(pending: Sequence[Entry]) -> list[list[_RevertUnit | Entry]]:
    """Revert entries (a commit unit, or an update), packed in chunks of ``CHUNK_SIZE``."""
    groups: dict[int, list[Entry]] = {}
    parts: list[tuple[int, _RevertUnit | Entry]] = []
    for entry in pending:
        if entry.kind is EditBatchItemKind.CREATE:
            stored = entry.commit_outcome or {}
            key = stored.get("unit")
            groups.setdefault(entry.seq if key is None else int(key), []).append(entry)
        else:
            parts.append((entry.seq, entry))
    for key, members in groups.items():
        parts.append((key, _RevertUnit(key, sorted(members, key=lambda member: member.seq))))
    weighted = [
        (part, len(part.members) if isinstance(part, _RevertUnit) else 1)
        for _key, part in sorted(parts, key=lambda pair: pair[0])
    ]
    return _pack(weighted)


async def revert_import(
    batch_id: UUID,
    user: CurrentUser,
    *,
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    qlever: IndexClients | None,
    settings: Settings,
) -> RevertResult:
    """Revert a committed import (module docstring).

    Raises 403 without ``publish`` (and without ``delete`` when records were created), 409
    ``LAE-BATCH-002`` when the batch is not ``committed``, 503 ``LAE-REC-008`` when the
    referrer check is unavailable (the chunks before it stay reverted; calling again resumes).
    """
    _require(user)
    bind_log_context(user_id=user.id)
    async with sessions() as session:
        batch = await session.get(EditBatch, batch_id)
        if batch is None:
            raise errors.unknown_batch(batch_id)
        if batch.status is not EditBatchStatus.COMMITTED:
            raise errors.wrong_status(batch.status.value, EditBatchStatus.COMMITTED.value)
        entries = await load_entries(session, batch_id)
    written = [
        entry
        for entry in entries
        if entry.commit_outcome is not None
        and entry.commit_outcome.get("version_after") is not None
    ]
    if any(entry.kind is EditBatchItemKind.CREATE for entry in written) and not user.has(
        DELETE_PERMISSION
    ):
        raise permission_denied([DELETE_PERMISSION], [DELETE_PERMISSION])
    pending = [entry for entry in written if entry.revert_outcome is None]
    chunks = 0
    for chunk in _plan_reverts(pending):
        async with sessions() as session:
            plan = await _plan_revert(session, chunk, settings)

        async def work(
            session: AsyncSession, _unused: frozenset[UUID], plan: _RevertPlan = plan
        ) -> _ChunkDone:
            return await _revert_chunk(
                session,
                plan,
                batch_id=batch_id,
                user=user,
                qlever=qlever,
                settings=settings,
            )

        done: _ChunkDone = await _retrying(
            sessions, work, set(), deadlock_event="import_deadlock_retried"
        )
        chunks += 1
        await _close_rooms(crdt, done.discarded, ROOM_LOG_EVENT)
    finished = await _finish(sessions, batch_id, user, revert=True, completeness=_revert_complete)
    async with sessions() as session:
        rows = list(await session.execute(_ALL_OUTCOMES, {"batch_id": batch_id}))
    outcomes = [_row_outcome(row.revert_outcome) for row in rows if row.revert_outcome]
    restored = sorted(
        outcome.record_id
        for outcome in outcomes
        if outcome.version_after is not None and outcome.record_id is not None
    )
    left = [outcome for outcome in outcomes if outcome.code is not None]
    logger.info("import_reverted", restored=len(restored), left=len(left), chunks=chunks)
    return RevertResult(
        batch_id=batch_id,
        status=finished.status,
        reverted_at=finished.reverted_at,
        restored=restored,
        left=left,
        chunks=chunks,
    )
