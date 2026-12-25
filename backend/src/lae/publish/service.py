"""The publish transaction and draft discard (Phase 1 Step 1.10; spec §3.1-§3.3, §4.1).

``publish`` turns the live draft of a record into its next published version, together with
every never-published record the draft refers to (its **dependent stubs**, transitively), in one
PostgreSQL transaction. ``discard`` throws a draft away. Both are called by ``lae.api.publish``
and may be called by any other process that has a session factory and a ``CrdtWsClient``.

What ``publish`` does, in order:

0. **Require the validated state** (issue #214, ADR-0046). After the permission check, a call
   without ``draft_states`` (the states of the drafts the caller validated, from
   ``POST /api/records/{id}/draft/validate``) is refused with 428 ``LAE-PUB-008`` before
   anything is read.
1. **Collect** (``_collect``). The snapshot of the record's draft comes from ``crdt-ws``. Every
   reference in it whose ``id`` is a ``record_aliases.alias_uri`` is first rewritten to the URI
   of that record (``_resolve_aliases``, ADR-0030); then every reference to a merged record
   is rewritten to its merge end, except one whose end is the record itself (its own
   merged-in records, which its ``equivalent`` names: **kept**; ``lae.curation.resolve``,
   Step 2.6). The result is the document that is validated and stored; nothing in it moved,
   so diagnostic paths are the editor's. Every reference in it whose target is a ``records``
   row at ``version = 0`` names a dependent stub; its snapshot is fetched and resolved too, and
   so on until no new one turns up. The set is the **bundle**.
2. **Validate** (``_validate``). Each resolved snapshot goes through the pipeline of
   ``lae.validation.validate`` (rewriting an ``id`` moves no diagnostic, so codes and paths
   are the editor's). Steps 1 and 2 together are ``check_bundle``, which the draft validate
   endpoint calls too: for one state of the drafts and the database, the editor is shown
   exactly the members and diagnostics publish finds (ADR-0046). Publish then requires its
   own snapshots to be the states the caller validated, exactly (else 409 ``LAE-PUB-004``,
   before any answer about diagnostics). A violation anywhere refuses the whole bundle; every
   warning must be among the request's accepted ``(record, code, path)`` triples.
   ``check_new_bundle`` is the same two steps for records that do not exist yet (a batch import,
   Step 2.15, contract 2.15 §2.4): the documents given are the bundle, each resolved by the
   helper ``_collect`` uses (``_resolve``) and validated by ``_validate``. Publish itself only
   ever calls ``check_bundle``.
3. **Write** (``_write_bundle``), one transaction: lock every ``records`` row of the bundle
   ``FOR UPDATE`` and every row the bundle refers to ``FOR SHARE``, in one UUID order
   (``lae.db.locks.lock_records``); then, in the same order, require of every draft that it is
   still the snapshot that was validated; then re-check the referenced records under their
   locks (contract 2.5 §3.3: a deleted one is ``LAE-RULE-004``, a merged, new or
   never-published one ``LAE-PUB-007``, except a merged one a document keeps whose merge end,
   read again under the locks, is still that document); then write each record
   (``_write_record``): the
   revision of a bulk-loaded previous version if it has none, ``records``, the new revision,
   the outbox event, ``entity_labels`` (with the metatype harvest of ADR-0032), the
   resolution of the record's open ``LAE-SCHEMA-*`` QA findings (ADR-0030), and the deletion
   of the draft. Last, in the same transaction, the ``record_published`` notifications of
   every member (``lae.collab.notify.emit``, in a savepoint whose failure is only logged;
   contract 2.9 §3.1, ADR-0050): a retried attempt emits afresh, a rolled-back one leaves none.
4. **Close** the rooms in ``crdt-ws`` (best effort, after the commit).

``discard`` never discards a draft it was not asked about (issue #178). It reads
``records.draft_epoch`` first, which is the epoch of the record's draft if it has one, and asks
``crdt-ws`` to discard the draft of exactly that epoch. A caller that names the epoch it was
looking at (``draft_epoch``) is refused with 409 ``LAE-CRDT-007`` when the record has moved on
to another one, and so is any caller whose draft was published while the request was under way:
the draft somebody has opened since, with whatever was typed into it, is left alone.

Invariants, and where each one is enforced:

- **All or nothing.** Everything in step 3 is one transaction. Any exception rolls it back; the
  drafts, the records and every other table are then exactly as before.
- **Nothing is published that the caller did not see validated.** The caller's
  ``draft_states`` must equal publish's own snapshots (step 2), and
  ``lae.crdt.store.draft_unchanged`` compares each draft with its snapshot (``draft_epoch``
  and ``last_update_id``) *inside* the transaction and keeps the draft row locked, so no
  update can be appended before the commit. If a draft
  changed, was published or was discarded in between, the answer is 409 ``LAE-PUB-004`` and
  nothing is written; the edit that arrived is still in the draft. There is no automatic retry:
  a retry would publish content the caller has not seen diagnostics for.
- **No edit is lost.** A draft is deleted only after that check, and only through
  ``lae.crdt.store.delete_draft`` (ADR-0027). An update that arrives while the transaction holds
  its locks waits for the commit, finds its draft gone, and is refused to its client (close
  code 4409); it was never acknowledged.
- **Two publishes of one draft produce one version.** The second waits for the row lock, then
  finds the draft gone (or replaced by a draft of the next epoch) and gets ``LAE-PUB-004``.
- **One lock order: ``records`` rows in UUID order, then ``crdt_drafts`` rows in UUID order.**
  ``crdt-ws`` takes the ``records`` row before the draft row too (``lae.crdt.store``), and
  every transaction that locks several records uses ``lae.db.locks.lock_records`` (spec §3.4,
  ADR-0044), so publish can wait but cannot deadlock on those rows. The referenced records are
  locked ``FOR SHARE`` in the same order as the bundle, so two publishes that refer to each
  other's records queue instead of deadlocking, and edits of a referenced record (``FOR KEY
  SHARE``) are not blocked.
- **No reference to a deleted record is published** (issue #181). A delete locks its record
  ``FOR UPDATE`` while it decides (``lae.curation.delete``), so it commits before this
  transaction's locks, and is then seen by the re-check, or waits until this one has ended,
  and then sees the new referrer.
- **A deadlock on other rows costs nobody a publish** (issue #178). The transaction also writes
  ``entity_labels``: the row of each record it publishes and, in the metatype harvest, rows of
  concepts those records cite, which other publishes (of those concepts) and other writers of
  the table lock in no agreed order. PostgreSQL resolves such a cycle by aborting one
  transaction (SQLSTATE 40P01). That transaction has written nothing, so the write step is run
  again, ``WRITE_ATTEMPTS`` times in all: a fresh transaction that takes every lock and
  repeats every check, and therefore still publishes exactly the validated snapshot or
  refuses with the usual code.
- **A draft is published onto the version it was hydrated from.** ``records.version`` must
  equal the snapshot's ``base_version`` (409 ``LAE-PUB-006`` otherwise), with one exception: a
  merge (Step 2.6) rewrites the references of a referrer whose draft has edits and keeps the
  draft; versions made only by such rewrites (``kind = merge_referrer``, ``base_tolerated``)
  are tolerated, because collect resolves the draft's references the same way. The draft's
  epoch must always be the record's.
- **``draft_epoch`` goes up by exactly one per published record** (decision B6): publish
  increments it and ``delete_draft`` then finds it already beyond the deleted draft's epoch.
- **Every version from 1 to ``records.version`` has a ``record_revisions`` row once the record
  has been published here.** A bulk-loaded record has none for its loaded version (decision
  A9), so its first publish inserts that row as well, from the ``records.data`` it is about to
  replace: ``/id/{uuid}?version=1`` keeps resolving and the sync worker finds the previous
  JSON-LD and triples. That row has no publisher (``published_by`` is NULL, migration 0009)
  and the time the loaded version was written.
- **What is stored is what was expanded.** The N-Triples of a revision are expanded from the
  exact ``data`` written to ``records`` and to the revision's JSON-LD snapshot, after stub
  normalization, in the same step. ``records.etag`` and the snapshot are both made from
  ``canonical_json(data)``, so a version keeps its entity tag when it stops being current.

Outbox events (the contract with the sync worker, Step 1.11). One per published record:
``kind = 'publish'``, ``to_version`` the new version, ``from_version`` the previous one, or
**NULL for a first publish** (there is nothing in QLever to retract). ``payload`` is
``{"context_version": <of to_version>, "drift_check": bool}``. ``drift_check`` is true only for
the first edit of a bulk-loaded record whose triples in QLever may differ from the ones stored
for ``from_version`` (ADR-0007, decision A13): the index was built with another context or
expander version than the current ones, the build's versions are not recorded in
``sync_state``, or the previous JSON-LD cannot be expanded at all (the stored N-Triples of
``from_version`` are then empty). The worker must then retract with ``DELETE WHERE`` over
``owned_subjects`` of ``from_version``'s JSON-LD instead of a computed diff. Both revisions
always exist when the event is visible.

Things this module deliberately does not do:

- It never reads or writes ``crdt_drafts`` / ``crdt_updates`` itself (ADR-0027).
- It does not skip a publish whose content equals the published version: the caller asked for
  a version, and the worker's diff is then empty.
- It does not write QA findings for unresolved references (decision A11); the QA sweeper does.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Final, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Text, any_, bindparam, exists, func, select, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.aliases import resolve_aliases
from lae.api.errors import ApiError
from lae.api.records import RECORD_NOT_FOUND, record_etag
from lae.auth import CurrentUser
from lae.auth.errors import permission_denied
from lae.bootstrap.common import BOOTSTRAP_CONTEXT_VERSION, BOOTSTRAP_EXPANDER_VERSION
from lae.collab.notify import Notice, RecordPublished, emit, member_of_uris, record_targets
from lae.crdt import errors as crdt_errors
from lae.crdt import store
from lae.crdt.client import CrdtWsClient
from lae.crdt.rooms import Snapshot
from lae.curation.resolve import Resolved, merge_ends, resolve_document
from lae.db.locks import lock_records
from lae.db.models import (
    OutboxEvent,
    OutboxEventKind,
    QaFinding,
    QaFindingStatus,
    Record,
    RecordRevision,
    RecordStatus,
    RevisionKind,
    SyncState,
)
from lae.labels.normalize import known_reference_ids, normalize_refs
from lae.labels.refs import reference_ids, rewrite_references
from lae.labels.upsert import upsert_entity_labels_for_record
from lae.logging import bind_log_context, get_logger
from lae.projection import canonical_json
from lae.publish import errors
from lae.rdf import (
    EXPANDER_VERSION,
    ExpansionError,
    canonical_ntriples,
    compress,
    expand_to_ntriples,
)
from lae.scheduler.reaper import delete_unpublished_record
from lae.settings import Settings
from lae.validation import (
    Diagnostic,
    Diagnostics,
    load_reference_facts,
    validate_document,
    validate_rules,
)
from lae.validation.diagnostics import ordered
from lae.validation.engine import with_inline_metatypes
from lae.validation.expansion import expansion_diagnostic
from lae.validation.rules import RULE_DELETED_REFERENCE
from lae.validation.schema import SCHEMA_CODE_PREFIX
from lae.vocab.equivalents import NOTHING_KNOWN, Equivalents, with_stated_equivalents
from lae.vocab.recognised import recognised_in

PUBLISH_PERMISSION: Final = "publish"

WRITE_ATTEMPTS: Final = 3
"""How often ``publish`` runs its write transaction when PostgreSQL aborts it as a deadlock."""

DEADLOCK_DETECTED: Final = "40P01"
"""SQLSTATE of a transaction PostgreSQL aborted to break a lock cycle; nothing of it is kept."""

_UNPUBLISHED_TARGETS: Final = select(Record.id, Record.uri).where(
    Record.uri == any_(bindparam("uris", type_=ARRAY(Text))), Record.version == 0
)

_TARGET_ROWS: Final = select(Record.id, Record.status, Record.version).where(
    Record.uri == any_(bindparam("uris", type_=ARRAY(Text)))
)

_RESOLVABLE_FINDINGS: Final = (QaFindingStatus.OPEN, QaFindingStatus.CLAIMED)
"""``qa_findings.status`` values a publish resolves (for ``LAE-SCHEMA-*`` codes only)."""

logger = get_logger(__name__)


class AcceptedWarning(BaseModel):
    """One warning the caller has seen and accepts (decision C2): its ``code`` and ``path``.

    ``record_id`` names the record of the bundle the warning belongs to; ``None`` is the record
    being published. A path is a position in the document, so the same ``code`` and ``path``
    in a dependent stub is a different warning.
    """

    model_config = ConfigDict(frozen=True)

    code: str
    path: str
    record_id: UUID | None = None


class PublishResult(BaseModel):
    """What ``publish`` did."""

    version: int
    """The new ``records.version`` of the record that was published."""
    published: list[UUID]
    """Every record published by the transaction: the record itself, then its dependent stubs."""
    draft_epoch: int
    """The record's new ``records.draft_epoch``: the epoch its next draft will have."""


class DiscardResult(BaseModel):
    """What ``discard`` did."""

    id: UUID
    deleted: bool
    """True when the record had never been published and its row is gone."""
    draft_epoch: int | None
    """``records.draft_epoch`` afterwards; ``None`` when the record was deleted."""


class DraftState(BaseModel):
    """The state of one bundle member's draft that was validated (issue #214, ADR-0046).

    ``(draft_epoch, last_update_id)`` names one content of a record's draft: every change
    appends an update and advances ``last_update_id`` (ADR-0027 item 5), and a new draft always
    has a new epoch. ``POST /api/records/{id}/draft/validate`` answers one per member; publish
    requires them back, unchanged.
    """

    model_config = ConfigDict(frozen=True)

    record_id: UUID
    draft_epoch: int
    """``Snapshot.draft_epoch``."""
    last_update_id: int
    """``Snapshot.last_update_id`` (``crdt_drafts.last_update_id``)."""


class SnapshotReader(Protocol):
    """Where the live drafts of the bundle are read from (``CrdtWsClient`` fits)."""

    async def snapshot(self, record_id: UUID) -> Snapshot | None:
        """Return the draft of ``record_id``; ``None`` when it has none."""
        ...


@dataclass(slots=True)
class _Document:
    """One record of the bundle: its snapshot, its resolved document and its diagnostics.

    ``jsonld`` is ``snapshot.jsonld`` with aliases resolved (``_resolve_aliases``): the
    document that is validated and, after stub normalization, stored.
    """

    record_id: UUID
    uri: str
    snapshot: Snapshot
    jsonld: dict[str, Any]
    diagnostics: Diagnostics | None = None
    kept: frozenset[str] = frozenset()
    """References to merged records left as they are: their merge end is this record (its own
    merged-in records, which its ``equivalent`` names; Step 2.6, ``lae.curation.resolve``)."""

    @property
    def warnings(self) -> list[Diagnostic]:
        assert self.diagnostics is not None
        return [item for item in self.diagnostics.items if item.severity == "warning"]


@dataclass(frozen=True, slots=True)
class CheckedBundle:
    """What ``check_bundle`` found: the bundle of ``record_id``, every member validated."""

    record_id: UUID
    """The record asked for."""
    documents: Mapping[UUID, _Document]
    """Every member of the bundle (the record and its dependent stubs), diagnostics set."""

    def draft_states(self) -> list[DraftState]:
        """The state of every member's draft that was validated, ascending ``record_id``."""
        return [
            DraftState(
                record_id=member,
                draft_epoch=self.documents[member].snapshot.draft_epoch,
                last_update_id=self.documents[member].snapshot.last_update_id,
            )
            for member in sorted(self.documents)
        ]

    def diagnostics(self, member: UUID) -> Diagnostics:
        """The diagnostics of one member of the bundle."""
        found = self.documents[member].diagnostics
        assert found is not None
        return found


@dataclass(frozen=True, slots=True)
class _Rendered:
    """The stored forms of one version of a record."""

    jsonld_zstd: bytes
    ntriples_zstd: bytes
    etag: str


def _record_not_found() -> ApiError:
    return ApiError(404, RECORD_NOT_FOUND)


def draft_superseded(record_id: UUID) -> ApiError:
    """409 ``LAE-CRDT-007``: the draft the caller meant was published or discarded meanwhile.

    The answer of ``discard`` (and of revert, ``lae.api.revisions``) when acting would touch a
    draft other than the one the caller was looking at. Nothing was discarded by this request
    beyond, at most, the draft it named; the record's current draft is as it was.
    """
    return ApiError(409, crdt_errors.DRAFT_SUPERSEDED, {"record_id": str(record_id)})


async def _version_and_epoch(
    sessions: async_sessionmaker[AsyncSession], record_id: UUID
) -> tuple[int, int] | None:
    """Return ``(records.version, records.draft_epoch)`` as committed now; ``None``: no record."""
    async with sessions() as session:
        row = (
            await session.execute(
                select(Record.version, Record.draft_epoch).where(Record.id == record_id)
            )
        ).one_or_none()
    return None if row is None else (row[0], row[1])


def _require_publish(user: CurrentUser) -> None:
    if not user.has(PUBLISH_PERMISSION):
        raise permission_denied([PUBLISH_PERMISSION], [PUBLISH_PERMISSION])


# -- step 1: collect ---------------------------------------------------------------------------


async def _resolve_aliases(session: AsyncSession, jsonld: dict[str, Any]) -> dict[str, Any]:
    """Return ``jsonld`` with every reference to an alias pointing at its record's URI.

    ``record_aliases`` keeps the URIs records had before ``lae bootstrap load`` re-minted them
    (ADR-0030); a draft can still carry one (pasted, or from a template). Only references are
    rewritten (``lae.labels.refs``): the root ``id`` is never one. Returns ``jsonld`` itself
    when it refers to no alias.
    """
    found = await resolve_aliases(session, reference_ids(jsonld))
    if not found:
        return jsonld
    rows = await session.execute(
        select(Record.id, Record.uri).where(Record.id.in_(set(found.values())))
    )
    uri_of = {row[0]: row[1] for row in rows}
    targets = {alias: uri_of[target] for alias, target in found.items() if target in uri_of}

    def to_record(reference: dict[str, Any]) -> dict[str, Any]:
        target = targets.get(reference["id"])
        if target is not None:
            reference["id"] = target
        return reference

    return rewrite_references(jsonld, to_record)


async def _resolve(session: AsyncSession, jsonld: dict[str, Any], record_id: UUID) -> Resolved:
    """The document a record's draft is validated and stored as (step 1, for one document).

    Every reference to an alias becomes its record's URI (``_resolve_aliases``), then every
    reference to a merged record its merge end, except the record's own merged-in records
    (``resolve_document``: **kept**). ``_collect`` and ``check_new_bundle`` resolve every
    document through this one function.
    """
    return await resolve_document(session, await _resolve_aliases(session, jsonld), record_id)


async def _collect(
    record_id: UUID, session: AsyncSession, crdt: SnapshotReader
) -> dict[UUID, _Document]:
    """Return the bundle: the record's draft and the drafts of its dependent stubs, transitively.

    Raises 404 for an unknown record, ``LAE-PUB-005`` for a deleted or merged one and
    ``LAE-PUB-001`` (naming the record) for the record or a dependent stub without a draft.
    """
    row = (
        await session.execute(select(Record.uri, Record.status).where(Record.id == record_id))
    ).one_or_none()
    if row is None:
        raise _record_not_found()
    uri, status = row
    if status is not RecordStatus.ACTIVE:
        raise errors.not_publishable(record_id, status.value)
    snapshot = await crdt.snapshot(record_id)
    if snapshot is None:
        raise errors.no_draft(record_id)
    resolved = await _resolve(session, snapshot.jsonld, record_id)
    jsonld = resolved.document
    bundle = {record_id: _Document(record_id, uri, snapshot, jsonld, kept=resolved.kept)}
    seen: set[str] = {uri}
    pending = [jsonld]
    while pending:
        targets = reference_ids(pending.pop()) - seen
        seen |= targets
        if not targets:
            continue
        rows = await session.execute(_UNPUBLISHED_TARGETS, {"uris": sorted(targets)})
        for stub_id, stub_uri in sorted((row[0], row[1]) for row in rows):
            if stub_id in bundle:
                continue
            stub_snapshot = await crdt.snapshot(stub_id)
            if stub_snapshot is None:
                raise errors.no_draft(stub_id)
            stub_resolved = await _resolve(session, stub_snapshot.jsonld, stub_id)
            stub_jsonld = stub_resolved.document
            bundle[stub_id] = _Document(
                stub_id, stub_uri, stub_snapshot, stub_jsonld, kept=stub_resolved.kept
            )
            pending.append(stub_jsonld)
    return bundle


# -- step 2: validate --------------------------------------------------------------------------


async def _validate(
    bundle: Mapping[UUID, _Document], session: AsyncSession, context_version: int
) -> None:
    """Validate every document of the bundle and store its diagnostics on it.

    The pipeline is ``lae.validation.validate``'s. Two things differ from validating a draft on
    its own: the class of a bundle member is the ``type`` of its draft, not what a reference to
    it claims, because that is what ``entity_labels`` will say once the bundle is published; and
    the metatypes any bundle member states inline count for every member's Value Set claims
    (``lae.validation.vocab_rules``), as they will once the publish harvests them.
    """
    targets: set[str] = set()
    for document in bundle.values():
        targets |= reference_ids(document.jsonld)
    known = await load_reference_facts(session, targets)
    types = dict(known.types)
    for document in bundle.values():
        declared = document.jsonld.get("type")
        if isinstance(declared, str):
            types[document.uri] = declared
    # Likewise a concept the bundle publishes has the metatypes its own draft states.
    metatypes = with_inline_metatypes(known.metatypes, [doc.jsonld for doc in bundle.values()])
    # And the equivalents its own draft gives (``LAE-RULE-006``).
    equivalents = with_stated_equivalents(
        known.equivalents, [doc.jsonld for doc in bundle.values()]
    )
    facts = replace(known, types=types, metatypes=metatypes, equivalents=equivalents)
    for document in bundle.values():
        document.diagnostics = await asyncio.to_thread(
            validate_document,
            document.jsonld,
            document.uri,
            facts,
            context_version=context_version,
        )


async def check_bundle(
    record_id: UUID, *, session: AsyncSession, snapshots: SnapshotReader, context_version: int
) -> CheckedBundle:
    """Collect the bundle of ``record_id`` and validate every member (steps 1 and 2).

    The one way both ``POST /api/records/{id}/draft/validate`` and ``publish`` obtain a bundle
    and its diagnostics (ADR-0046), so that for one state of the drafts and the database they
    report the same members and, per member, the same diagnostics in the same order. It writes
    nothing and takes no lock.

    Raises 404 ``LAE-REC-001``, 409 ``LAE-PUB-005``, 409 ``LAE-PUB-001`` (naming the record or a
    stub) and ``lae.crdt.client.CrdtWsError``.
    """
    bundle = await _collect(record_id, session, snapshots)
    await _validate(bundle, session, context_version)
    return CheckedBundle(record_id, bundle)


@dataclass(frozen=True, slots=True)
class NewDocument:
    """A record that does not exist yet, as an import would publish it (Step 2.15).

    ``jsonld`` is the document with the batch's own references already resolved (contract 2.15
    §3.2 item 9); its root ``id`` is ``uri``.
    """

    record_id: UUID
    uri: str
    jsonld: dict[str, Any]


async def check_new_bundle(
    documents: Sequence[NewDocument], *, session: AsyncSession, context_version: int
) -> CheckedBundle:
    """Resolve and validate records that do not exist yet as one bundle (contract 2.15 §2.4).

    The variant of ``check_bundle`` that ``docs/questions.md`` "Issue #214" item 4 allows: the
    members are ``documents``, by definition (whether a ``records`` row exists for one does not
    matter); each is resolved by ``_resolve``, as ``_collect`` resolves a draft, and the bundle
    is validated by ``_validate``, unchanged. A reference to a ``version = 0`` record that is not
    a member raises 409 ``LAE-PUB-001`` naming the smallest such record: an import never
    publishes somebody else's unpublished record (ADR-0049 item 2). Returns the bundle keyed by
    member id, ``record_id`` the smallest member. Writes nothing, locks nothing.
    """
    if not documents:
        raise ValueError("check_new_bundle needs at least one document")
    bundle: dict[UUID, _Document] = {}
    for document in documents:
        resolved = await _resolve(session, document.jsonld, document.record_id)
        snapshot = Snapshot(
            record_id=document.record_id,
            jsonld=document.jsonld,
            contributors=[],
            draft_epoch=0,
            base_version=0,
            last_update_id=0,
        )
        bundle[document.record_id] = _Document(
            document.record_id, document.uri, snapshot, resolved.document, kept=resolved.kept
        )
    members = {member.uri for member in bundle.values()}
    targets: set[str] = set()
    for member in bundle.values():
        targets |= reference_ids(member.jsonld)
    targets -= members
    if targets:
        rows = await session.execute(_UNPUBLISHED_TARGETS, {"uris": sorted(targets)})
        unpublished = sorted(row[0] for row in rows if row[0] not in bundle)
        if unpublished:
            raise errors.no_draft(unpublished[0])
    await _validate(bundle, session, context_version)
    return CheckedBundle(min(bundle), bundle)


def _require_validated_state(checked: CheckedBundle, given: Collection[DraftState]) -> None:
    """Raise 409 ``LAE-PUB-004`` unless ``given`` names exactly the drafts publish validated.

    The match succeeds iff both name the same records, each once, with equal ``draft_epoch``
    and ``last_update_id``. Otherwise the error names the smallest record that differs (in one
    list and not the other, listed twice, or with other values); an empty list names the
    record asked for.
    """
    found = {state.record_id: state for state in checked.draft_states()}
    listed = Counter(state.record_id for state in given)
    differ: set[UUID] = set(found) - set(listed)
    for state in given:
        mine = found.get(state.record_id)
        if (
            listed[state.record_id] > 1
            or mine is None
            or (mine.draft_epoch, mine.last_update_id) != (state.draft_epoch, state.last_update_id)
        ):
            differ.add(state.record_id)
    if not differ:
        return
    named = checked.record_id if not given else min(differ)
    logger.info(
        "draft_state_mismatch",
        given=[state.model_dump(mode="json") for state in given],
        found=[state.model_dump(mode="json") for state in found.values()],
        differ=str(named),
    )
    raise errors.draft_changed(named)


def _check_diagnostics(
    record_id: UUID, bundle: Mapping[UUID, _Document], accepted: Collection[AcceptedWarning]
) -> None:
    """Raise ``LAE-PUB-003`` for a violation, else ``LAE-PUB-002`` for an unaccepted warning."""
    violations: dict[UUID, list[Diagnostic]] = {}
    for document in bundle.values():
        assert document.diagnostics is not None
        if not document.diagnostics.ok:
            violations[document.record_id] = document.diagnostics.items
    if violations:
        raise errors.validation_failed(violations)
    accepted_keys = {(item.record_id or record_id, item.code, item.path) for item in accepted}
    warnings = {doc.record_id: doc.warnings for doc in bundle.values() if doc.warnings}
    unaccepted = sorted(
        {
            (found_in, item.code, item.path)
            for found_in, items in warnings.items()
            for item in items
            if (found_in, item.code, item.path) not in accepted_keys
        }
    )
    if unaccepted:
        raise errors.warnings_not_accepted(warnings, unaccepted)


# -- step 3: write -----------------------------------------------------------------------------


def _render(data: dict[str, Any], uri: str, context_version: int) -> _Rendered:
    """Return the stored forms of ``data``; raises ``ExpansionError`` (CPU-bound, synchronous)."""
    canonical = canonical_json(data)
    triples = expand_to_ntriples(data, context_version, record_uri=uri)
    return _Rendered(
        jsonld_zstd=compress(canonical),
        ntriples_zstd=compress(canonical_ntriples(triples)),
        etag=record_etag(data),
    )


def _render_loaded(data: dict[str, Any], uri: str, context_version: int) -> tuple[_Rendered, bool]:
    """Return the stored forms of a bulk-loaded version and whether it could be expanded.

    A record that cannot be expanded has no triples in an index built by this expander; its
    revision then stores no triples, and the caller sets ``drift_check``.
    """
    try:
        return _render(data, uri, context_version), True
    except ValueError:  # ExpansionError, or a line that is not canonical N-Triples
        empty = compress(canonical_ntriples(()))
        return _Rendered(compress(canonical_json(data)), empty, record_etag(data)), False


async def _index_matches(session: AsyncSession, context_versions: Collection[int]) -> bool:
    """Return whether the QLever index was built with exactly these context and expander versions.

    ``sync_state`` holds what the last bulk build used (``lae.bootstrap``); a missing key means
    nobody knows, which counts as a difference (ADR-0007).
    """
    rows = await session.execute(
        select(SyncState.key, SyncState.value).where(
            SyncState.key.in_((BOOTSTRAP_CONTEXT_VERSION, BOOTSTRAP_EXPANDER_VERSION))
        )
    )
    state: dict[str, Any] = {row[0]: row[1] for row in rows}
    built_with = state.get(BOOTSTRAP_CONTEXT_VERSION)
    return (
        built_with is not None
        and all(version == built_with for version in context_versions)
        and state.get(BOOTSTRAP_EXPANDER_VERSION) == EXPANDER_VERSION
    )


async def _insert_loaded_revision(
    session: AsyncSession, record: Record, loaded_at: datetime, current_context_version: int
) -> bool:
    """Insert the revision of the bulk-loaded version ``record`` is at; return ``drift_check``.

    Called with the row still holding the loaded ``data``. The revision stores that JSON-LD and
    its triples under the context version it was loaded with.
    """
    rendered, expanded = await asyncio.to_thread(
        _render_loaded, record.data, record.uri, record.context_version
    )
    session.add(
        RecordRevision(
            record_id=record.id,
            version=record.version,
            ntriples_zstd=rendered.ntriples_zstd,
            jsonld_zstd=rendered.jsonld_zstd,
            context_version=record.context_version,
            authors=[],
            published_by=None,
            summary="",
            accepted_warnings=[],
            created_at=loaded_at,
        )
    )
    await session.flush()
    exact = expanded and await _index_matches(
        session, (record.context_version, current_context_version)
    )
    return not exact


async def _resolve_schema_findings(session: AsyncSession, record_id: UUID, user_id: UUID) -> None:
    """Resolve the record's open or claimed ``LAE-SCHEMA-*`` findings (ADR-0030).

    A bulk load records the JSON Schema failures of the records it loads anyway
    (``lae.bootstrap.findings``). A published version has passed the schema, so those findings
    are settled. Findings with other codes belong to the QA sweeps and are left alone.
    """
    await session.execute(
        update(QaFinding)
        .where(
            QaFinding.record_id == record_id,
            QaFinding.status.in_(_RESOLVABLE_FINDINGS),
            QaFinding.code.startswith(SCHEMA_CODE_PREFIX, autoescape=True),
        )
        .values(status=QaFindingStatus.RESOLVED, resolved_by=user_id, updated_at=func.now())
        .execution_options(synchronize_session=False)
    )


async def _write_record(
    session: AsyncSession,
    record: Record,
    document: _Document,
    *,
    user: CurrentUser,
    summary: str,
    bundle_uris: set[str],
    context_version: int,
    label_language: str,
    recognised: Equivalents,
) -> None:
    """Write the next version of one locked record from its validated snapshot.

    ``record`` is locked ``FOR UPDATE`` and its draft was found unchanged in this transaction.
    ``label_language`` (``Settings.label_language``) chooses the ``entity_labels`` default label;
    ``recognised`` is what the concept records say with this bundle published.
    """
    snapshot = document.snapshot
    previous_version = record.version
    # Every member of the bundle has an entity_labels row when this transaction commits.
    known = await known_reference_ids(session, document.jsonld) | bundle_uris
    data = normalize_refs(document.jsonld, known)
    try:
        rendered = await asyncio.to_thread(_render, data, record.uri, context_version)
    except ExpansionError as error:
        # Validation expanded the same document; kept as an answer rather than a 500.
        raise errors.validation_failed(
            {record.id: [expansion_diagnostic(error, data, record.uri)]}
        ) from error

    drift_check = False
    if previous_version >= 1:
        has_revision = await session.scalar(
            select(
                exists().where(
                    RecordRevision.record_id == record.id,
                    RecordRevision.version == previous_version,
                )
            )
        )
        if not has_revision:
            drift_check = await _insert_loaded_revision(
                session, record, record.updated_at, context_version
            )

    new_type = data.get("type")
    if isinstance(new_type, str):
        record.type = new_type  # a reclassified draft (Phase 4); the schema checked the value
    record.data = data
    record.version = previous_version + 1
    record.etag = rendered.etag
    record.context_version = context_version
    record.draft_epoch = snapshot.draft_epoch + 1
    session.add(
        RecordRevision(
            record_id=record.id,
            version=record.version,
            ntriples_zstd=rendered.ntriples_zstd,
            jsonld_zstd=rendered.jsonld_zstd,
            context_version=context_version,
            authors=sorted({*snapshot.contributors, user.id}),
            published_by=user.id,
            summary=summary,
            accepted_warnings=[
                {"code": code, "path": path}
                for path, code in sorted({(item.path, item.code) for item in document.warnings})
            ],
        )
    )
    session.add(
        OutboxEvent(
            kind=OutboxEventKind.PUBLISH,
            record_id=record.id,
            from_version=previous_version or None,
            to_version=record.version,
            payload={"context_version": context_version, "drift_check": drift_check},
        )
    )
    await session.flush()
    # Also harvests the metatypes of inline Type references onto existing rows (ADR-0032).
    await upsert_entity_labels_for_record(session, record, label_language, recognised)
    await _resolve_schema_findings(session, record.id, user.id)
    epoch = await store.delete_draft(session, record.id)
    if epoch != record.draft_epoch:
        raise RuntimeError(
            f"{record.id}: draft_epoch is {epoch} after the draft was deleted, "
            f"expected {record.draft_epoch}"
        )


async def _target_rows(
    session: AsyncSession, targets: Collection[str]
) -> dict[UUID, tuple[RecordStatus, int]]:
    """``records.id`` → ``(status, version)`` of the rows whose URI is in ``targets`` (no lock)."""
    if not targets:
        return {}
    rows = await session.execute(_TARGET_ROWS, {"uris": sorted(targets)})
    return {row[0]: (row[1], row[2]) for row in rows}


def _deleted_target_diagnostics(
    bundle: Mapping[UUID, _Document], gone: Collection[str]
) -> dict[UUID, list[Diagnostic]]:
    """Each document's diagnostics plus the ``LAE-RULE-004`` the deleted targets ``gone`` add.

    Only documents that refer to one of ``gone`` are returned. The new diagnostics are the ones
    validation would have given (same paths, same ``{uri}``) had it seen the deletion.
    """
    refused: dict[UUID, list[Diagnostic]] = {}
    for record_id in sorted(bundle):
        document = bundle[record_id]
        new = [
            item
            for item in validate_rules(document.jsonld, NOTHING_KNOWN, gone)
            if item.code == RULE_DELETED_REFERENCE
        ]
        if new:
            assert document.diagnostics is not None
            refused[record_id] = ordered([*document.diagnostics.items, *new])
    return refused


async def _write_bundle(
    session: AsyncSession,
    bundle: Mapping[UUID, _Document],
    *,
    user: CurrentUser,
    summary: str,
    context_version: int,
    label_language: str,
) -> dict[UUID, Record]:
    """Lock, re-check and write the whole bundle; the caller's transaction makes it atomic.

    Lock order L1 (``lae.db.locks``): the bundle's rows ``FOR UPDATE`` and the rows of the
    records it refers to ``FOR SHARE``, in one UUID order; then the drafts (L2). The reference
    targets are re-checked under those locks (contract 2.5 §3.3, issue #181): a target created
    since it was first read, merged, or never published is ``LAE-PUB-007``; a deleted one is
    ``LAE-PUB-003`` with ``LAE-RULE-004``. A delete of a target therefore either commits before
    these locks (and is seen here) or waits until this transaction ends.
    """
    order = sorted(bundle)
    bundle_uris = {document.uri for document in bundle.values()}
    targets: set[str] = set()
    for document in bundle.values():
        targets |= reference_ids(document.jsonld)
    targets -= bundle_uris
    target_ids = set(await _target_rows(session, targets))
    records, shared = await lock_records(session, update=order, share=target_ids)
    for record_id in order:
        record = records.get(record_id)
        if record is None:
            # A never-published record whose draft was discarded since the snapshot.
            raise errors.draft_changed(record_id)
        if record.status is not RecordStatus.ACTIVE:
            raise errors.not_publishable(record_id, record.status.value)
    for record_id in order:  # then drafts, in the same order
        snapshot = bundle[record_id].snapshot
        if not await store.draft_unchanged(
            session, record_id, snapshot.draft_epoch, snapshot.last_update_id
        ):
            raise errors.draft_changed(record_id)
        record = records[record_id]
        if record.draft_epoch != snapshot.draft_epoch or (
            record.version != snapshot.base_version
            and not await base_tolerated(session, record_id, snapshot.base_version, record.version)
        ):
            raise errors.stale_base(record_id, snapshot.base_version, record.version)
    # A target row created after the first read is not locked; refuse rather than publish a
    # reference to a record whose state was never checked. One created after this statement
    # is equivalent to one created after the commit.
    for target_id, (target_status, target_version) in sorted(
        (await _target_rows(session, targets)).items()
    ):
        if target_id not in target_ids:
            raise errors.target_changed(target_id, target_status.value, target_version)
    # A merged target is accepted only where a document keeps it (its own merged-in record,
    # Step 2.6) and its merge end, read again now that it is locked, is still that document.
    keeping: dict[str, set[UUID]] = {}
    for document in bundle.values():
        for kept_uri in document.kept:
            keeping.setdefault(kept_uri, set()).add(document.record_id)
    merged_kept = {
        row.uri
        for row in shared.values()
        if row.status is RecordStatus.MERGED and row.uri in keeping
    }
    ends = await merge_ends(session, merged_kept) if merged_kept else {}
    gone: set[str] = set()
    for target_id in sorted(shared):
        row = shared[target_id]
        if row.status is RecordStatus.MERGED:
            end = ends.get(row.uri)
            if end is None or end.id not in keeping.get(row.uri, ()):
                raise errors.target_changed(target_id, row.status.value, row.version)
        elif row.status is RecordStatus.ACTIVE and row.version == 0:
            raise errors.target_changed(target_id, row.status.value, row.version)
        if row.status is RecordStatus.DELETED:
            gone.add(row.uri)
    if gone:
        raise errors.validation_failed(_deleted_target_diagnostics(bundle, gone))
    # Once for the bundle, whose own concepts count: a language published with a name in it.
    recognised = await recognised_in(session, [doc.jsonld for doc in bundle.values()])
    for record_id in order:
        await _write_record(
            session,
            records[record_id],
            bundle[record_id],
            user=user,
            summary=summary,
            bundle_uris=bundle_uris,
            context_version=context_version,
            label_language=label_language,
            recognised=recognised,
        )
    return records


async def base_tolerated(
    session: AsyncSession, record_id: UUID, base_version: int, version: int
) -> bool:
    """True iff ``base_version < version`` and every revision ``base_version + 1 … version`` of
    the record exists with ``kind = 'merge_referrer'``.

    A merge rewrites the references of a referrer whose draft has edits and keeps that draft
    (Step 2.6, contract 2.6 §3.4 item 23). Collect resolves the draft's references to the
    merged record as the rewrite did, so publishing the draft over those versions loses no
    change; no other kind of revision is tolerated.
    """
    if base_version >= version:
        return False
    kinds = (
        await session.execute(
            select(RecordRevision.version, RecordRevision.kind).where(
                RecordRevision.record_id == record_id,
                RecordRevision.version > base_version,
                RecordRevision.version <= version,
            )
        )
    ).all()
    return len(kinds) == version - base_version and all(
        kind is RevisionKind.MERGE_REFERRER for _, kind in kinds
    )


def _published_notices(
    bundle: Mapping[UUID, _Document], records: Mapping[UUID, Record], user: CurrentUser
) -> list[Notice]:
    """One ``record_published`` per bundle member: its watchers, the watchers of the Sets its
    published data is a member of, and the draft's contributors (contract 2.9 §3.4)."""
    return [
        Notice(
            RecordPublished(actor_id=user.id, record_id=member, version=records[member].version),
            watched=record_targets(member),
            member_of=member_of_uris(records[member].data),
            users=bundle[member].snapshot.contributors,
        )
        for member in sorted(bundle)
    ]


def _is_deadlock(error: DBAPIError) -> bool:
    return getattr(error.orig, "sqlstate", None) == DEADLOCK_DETECTED


# -- the entry points --------------------------------------------------------------------------


async def publish(
    record_id: UUID,
    user: CurrentUser,
    summary: str,
    accepted_warnings: Collection[AcceptedWarning],
    *,
    draft_states: Collection[DraftState] | None,
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    settings: Settings,
) -> PublishResult:
    """Publish the draft of ``record_id`` and its dependent stubs in one transaction.

    ``draft_states`` are the states of the bundle's drafts the caller validated: the
    ``draft_states`` of the ``POST /api/records/{id}/draft/validate`` answer whose diagnostics
    it showed. ``None`` is refused (428 ``LAE-PUB-008``) before anything is read. Publish
    collects and validates the bundle again (``check_bundle``) and requires its own snapshots
    to be exactly those states (409 ``LAE-PUB-004`` otherwise), before it answers about
    violations or warnings. ``accepted_warnings`` are the warnings the caller was shown and
    accepts; every warning found must be among them, by record, code and exact path.

    Raises ``lae.publish.errors.PublishError`` (``LAE-PUB-001`` to ``-008``), 403
    ``LAE-AUTH-001`` without the ``publish`` permission, 404 ``LAE-REC-001``, and
    ``lae.crdt.client.CrdtWsError`` when the draft cannot be read. After any of them nothing
    has been written and the draft is unchanged.
    """
    _require_publish(user)
    if draft_states is None:
        raise errors.draft_state_missing()
    bind_log_context(user_id=user.id, record_id=record_id)
    async with sessions() as session:
        checked = await check_bundle(
            record_id, session=session, snapshots=crdt, context_version=settings.context_version
        )
    # The diagnostics below belong to these snapshots; they are the ones the caller saw only if
    # the states match (contract 1.10b item 7). draft_unchanged then ties the committed drafts
    # to the same snapshots under the locks (item 9).
    _require_validated_state(checked, draft_states)
    bundle = checked.documents
    _check_diagnostics(record_id, bundle, accepted_warnings)

    for attempt in range(1, WRITE_ATTEMPTS + 1):
        try:
            async with sessions() as session, session.begin():
                records = await _write_bundle(
                    session,
                    bundle,
                    user=user,
                    summary=summary,
                    context_version=settings.context_version,
                    label_language=settings.label_language,
                )
                # In this attempt's transaction, after its last write: committed with the
                # versions or with nothing (contract 2.9 §3.1; a failure only logs).
                await emit(session, _published_notices(bundle, records, user))
                version = records[record_id].version
                draft_epoch = records[record_id].draft_epoch
            break
        except DBAPIError as error:
            # Rolled back whole by PostgreSQL. The next attempt locks and checks everything
            # again, so it publishes the validated snapshot or fails like a first attempt.
            if not _is_deadlock(error) or attempt == WRITE_ATTEMPTS:
                raise
            logger.warning("publish_deadlock_retried", attempt=attempt)
    # Committed. The rooms are closed on a best-effort basis: a room that outlives its draft
    # can no longer write (its draft row is gone) and is retired at its next write or open.
    for document in bundle.values():
        try:
            await crdt.close(
                document.record_id, discard=True, draft_epoch=document.snapshot.draft_epoch
            )
        except Exception as error:
            logger.warning(
                "room_not_closed_after_publish",
                closed_record_id=str(document.record_id),
                error=repr(error),
            )
    stubs = sorted(other for other in bundle if other != record_id)
    logger.info("record_published", version=version, stubs=[str(stub) for stub in stubs])
    return PublishResult(version=version, published=[record_id, *stubs], draft_epoch=draft_epoch)


async def discard(
    record_id: UUID,
    user: CurrentUser,
    *,
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    draft_epoch: int | None = None,
) -> DiscardResult:
    """Throw the record's draft away; delete the record itself if it was never published.

    ``draft_epoch`` is the epoch of the draft the caller means (what the editor is connected
    with). Give it whenever the request comes from a person looking at a draft: if the record
    has moved on to another epoch (that draft was published or discarded), the answer is 409
    ``LAE-CRDT-007`` and nothing is touched. Without it, the draft meant is the one the record
    has when the call starts.

    Either way ``crdt-ws`` is asked to discard the draft of exactly that epoch
    (``close(discard=True, draft_epoch=...)``: sockets get 4409, the rows go,
    ``records.draft_epoch`` moves on; ADR-0027), so a draft opened after a publish that
    overtook this call survives it. Such a publish is reported as 409 ``LAE-CRDT-007`` too:
    the draft was not discarded, it was published. A record at ``version = 0`` exists only as
    its draft, so its row is deleted afterwards, unless somebody has opened a new draft of it
    in the meantime. Discarding a record that has no draft is not an error.

    Raises 403 ``LAE-AUTH-001`` without ``publish``, 404 ``LAE-REC-001``, 409 ``LAE-CRDT-007``
    and ``lae.crdt.client.CrdtWsError`` (nothing is deleted while ``crdt-ws`` cannot be
    reached).
    """
    _require_publish(user)
    bind_log_context(user_id=user.id, record_id=record_id)
    return await _discard_draft(record_id, sessions=sessions, crdt=crdt, draft_epoch=draft_epoch)


async def _discard_draft(
    record_id: UUID,
    *,
    sessions: async_sessionmaker[AsyncSession],
    crdt: CrdtWsClient,
    draft_epoch: int | None,
) -> DiscardResult:
    """The work of ``discard`` after its permission check (shared with ``lae.curation.delete``).

    Raises 404 ``LAE-REC-001``, 409 ``LAE-CRDT-007`` and ``lae.crdt.client.CrdtWsError``.
    """
    found = await _version_and_epoch(sessions, record_id)
    if found is None:
        raise _record_not_found()
    version, current_epoch = found
    # A live draft has the epoch of its record (``lae.crdt.store``), so this is also "the
    # draft the caller named is the one there is, if there is one".
    if draft_epoch is not None and draft_epoch != current_epoch:
        raise draft_superseded(record_id)
    await crdt.close(record_id, discard=True, draft_epoch=current_epoch)
    # The same delete as the draft reaper's: the record row is locked FOR UPDATE, which keeps
    # crdt-ws from creating a draft (it locks the row FOR SHARE first) between the check for a
    # draft and the delete, which would cascade to that draft.
    if await delete_unpublished_record(sessions, record_id):
        logger.info("unpublished_record_deleted")
        return DiscardResult(id=record_id, deleted=True, draft_epoch=None)
    after = await _version_and_epoch(sessions, record_id)
    if after is None:  # deleted meanwhile (by the reaper or another discard)
        return DiscardResult(id=record_id, deleted=True, draft_epoch=None)
    if after[0] != version:
        # A publish overtook the close: the draft became a version instead of being discarded,
        # and the close, limited to its epoch, left whatever draft has been opened since.
        logger.info("discard_overtaken_by_publish", version=after[0])
        raise draft_superseded(record_id)
    logger.info("draft_discarded", draft_epoch=after[1])
    return DiscardResult(id=record_id, deleted=False, draft_epoch=after[1])
