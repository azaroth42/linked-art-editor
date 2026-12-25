"""Batch import: staging, units, decisions and the one check (Step 2.15; contract 2.15 §3.1-§3.4).

An import is an ``edit_batches`` row of ``kind = import`` whose items are rows of
``edit_batch_items`` (migration ``0015``, ADR-0056). ``lae.batch.import_commit`` commits and
reverts it; this module stages it and keeps its items' diagnostics.

**Staging** (``stage_import``) reads the input under its limits (``lae.batch.sources``), builds
one item per input item, finds duplicate candidates, sets the default decisions, checks every
item that may be written, and then inserts the batch row and every item in **one** transaction;
before that it only reads, so an error leaves no row (§3.1 item 1). Each call is a new batch.

- A JSON-LD item must be an object with a string ``type`` that is a record class with a UI
  Profile (``LAE-IMPORT-010``, ``-014``), not nested deeper than ``MAX_DOCUMENT_DEPTH``, and
  storable (``lae.batch.sources.unstorable``: no U+0000, no number PostgreSQL would give back
  out of range; ``LAE-IMPORT-010``). Its root
  ``id`` decides its kind (§3.1 item 4): absent → create; an existing local record →
  ``jsonld_update``; a local-form URI without a record → ``local_id``; a node IRI →
  ``node_iri``; an alias (``record_aliases``) → a create fixed to ``link`` that record; any
  other URI → a create with that **source URI**, re-minted with ``lae.bootstrap.remint.remint``
  (node IRIs of the source namespace move, the source URI is appended to ``equivalent``).
- A CSV row (``lae.batch.mapping``): with a non-empty ``id`` cell an update of that record (its
  URI, an alias or its bare UUID; ``active``, published, of the mapping's class) at its current
  version, else a create from ``new_record_data``; the cells are placed through
  ``lae.projection.ops``.
- **Ids are minted here** (``new_uuid7``), never at commit (ADR-0056 item 1): every create's
  document carries its URI as ``id`` and its node IRIs in that namespace, then
  ``assign_node_iris``, ``with_derived_label`` and a ``hydrate`` check (``LAE-IMPORT-016``) make
  it a document the editor can open; at most ``import_max_record_bytes`` (``LAE-IMPORT-017``).
- An item whose update target or source URI is an earlier item's is ``LAE-IMPORT-013``.

**Batch-local resolution and units** (§3.2). ``R`` maps the source URI of each create item to its
URI when its decision is ``create`` and it has no item code but ``LAE-IMPORT-015``, to
``duplicate_of`` when ``link``; skipped items are not in ``R``, so a reference to one stays its
source URI. Every reference of a create or update document that is a key of ``R`` is rewritten
before any check (``lae.labels.refs.rewrite_references``; never the root ``id``, never
``access_point``, never an item's reference to its own source URI, which is its ``equivalent``).
A **unit** is a connected component of the graph whose nodes are the writable create items
and whose edges are their resolved references to each other; its key is its smallest ``seq``.
Units are derived, never stored as truth: computed at staging, after each decision change and at
the start of each commit. A unit of more than ``CHUNK_SIZE`` items gives each member
``LAE-IMPORT-015``.

**One check** (§3.3): ``check_items`` is the only source of the diagnostics stored at staging
and after decisions and of the ones commit decides with. A unit is checked as one bundle with
``lae.publish.service.check_new_bundle``; an update with batch's ``_check`` (publish's
``check_bundle`` through ``_OneDraft``), and when it has warnings ``_check`` of the record's
current data gives the warnings it already has (``baseline``). Items with an item code, and
skipped or linked items, are not checked.

**The review digest** (§3.4) is the SHA-256 of ``canonical_json`` of every item's ``seq``,
``kind``, ``record_id``, ``decision``, ``duplicate_of`` and ``diagnostics`` in ``seq`` order: what
the wizard showed. The commit must name it.
"""

from __future__ import annotations

import asyncio
import copy
import csv
import hashlib
import io
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal
from uuid import UUID

import orjson
from pydantic import BaseModel, Field
from sqlalchemy import Uuid, bindparam, insert, select, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.api.errors import ApiError
from lae.api.profiles import load_profiles
from lae.api.records import RECORD_TYPES, new_record_data
from lae.auth import CurrentUser
from lae.batch import errors
from lae.batch.duplicates import Candidate, find_candidates, item_label
from lae.batch.mapping import (
    CsvMapping,
    ImportSummary,
    ResolvedMapping,
    is_absolute_iri,
    load_cell_facts,
    load_mapping,
    place_cells,
    resolve_mapping,
)
from lae.batch.service import (
    CHUNK_SIZE,
    MANIFEST_FORMAT,
    RowOutcome,
    _Candidate,
    _check,
    _lock_batch,
    _require,
)
from lae.batch.sources import ImportFormat, ImportSource, read_csv, read_jsonld, unstorable
from lae.bootstrap.remint import local_record_id, remint
from lae.crdt.projectable import MAX_DOCUMENT_DEPTH, json_depth
from lae.db.models import (
    EditBatch,
    EditBatchItem,
    EditBatchItemDecision,
    EditBatchItemKind,
    EditBatchKind,
    EditBatchStatus,
    EntityLabel,
    Record,
    RecordAlias,
    RecordStatus,
)
from lae.ids import NODE_PATH, new_uuid7, record_uri
from lae.labels.derive import with_derived_label
from lae.labels.refs import rewrite_references
from lae.logging import bind_log_context, get_logger
from lae.projection import ProjectionError, assign_node_iris, canonical_json, hydrate
from lae.publish import errors as publish_errors
from lae.publish.service import NewDocument, _Document, check_new_bundle
from lae.settings import Settings
from lae.validation import Diagnostic
from lae.vocab.equivalents import Equivalents
from lae.vocab.recognised import recognised_in

ITEMS_PAGE_MAX: Final = 500
"""Largest page of ``GET /api/batches/{id}/items``."""

Decision = Literal["create", "skip", "link"]
Severity = Literal["violation", "warning", "info", "none"]

SEVERITY_ORDER: Final = ("violation", "warning", "info")

MESSAGES: Final[Mapping[str, str]] = {
    errors.ITEM_NOT_A_RECORD: "The item is not a record.",
    errors.ITEM_CELL: "A CSV cell cannot be placed in its slot.",
    errors.ITEM_BAD_ID: "The item's id names no record it may create or update.",
    errors.ITEM_REPEATED: "An earlier item has the same id.",
    errors.ITEM_UNKNOWN_CLASS: "The item's type is not a record class with a profile.",
    errors.ITEM_UNIT_TOO_LARGE: "The item refers to or is referred to by too many other items.",
    errors.ITEM_UNPROJECTABLE: "The item cannot be opened in the editor.",
    errors.ITEM_TOO_LARGE: "The item is too large or too deeply nested.",
    publish_errors.NO_DRAFT: "The record refers to a record that has never been published.",
    publish_errors.NOT_PUBLISHABLE: "The record is deleted or merged.",
    errors.CHANGED: "The record changed since the import was staged.",
    errors.NOT_ACTIVE: "The record was deleted or merged.",
}
"""``message_en`` of the diagnostics this module writes (codes the wizard shows from
``errors.json``; the English here is what an API client reads)."""

logger = get_logger(__name__)

__all__ = [
    "ITEMS_PAGE_MAX",
    "CheckedItem",
    "DecisionRequest",
    "ImportItem",
    "ImportSummary",
    "ItemFilter",
    "ItemPage",
    "check_items",
    "diagnostics_csv",
    "import_batch",
    "import_summary",
    "list_items",
    "review_digest",
    "set_decisions",
    "stage_import",
]


# -- models ------------------------------------------------------------------------------------


class ImportItem(BaseModel):
    """One ``edit_batch_items`` row, as the API shows it."""

    seq: int
    source: str
    kind: EditBatchItemKind
    record_id: UUID | None
    version_before: int | None
    source_uri: str | None
    record: dict[str, Any] | None
    diagnostics: list[Diagnostic]
    candidates: list[Candidate]
    duplicate_of: str | None
    decision: EditBatchItemDecision | None
    unit: int | None = None
    """The smallest ``seq`` of its unit (§3.2); ``None`` when it is in none."""
    commit_outcome: RowOutcome | None = None
    revert_outcome: RowOutcome | None = None


class DecisionRequest(BaseModel):
    """One entry of ``PUT /api/batches/{id}/decisions``."""

    seq: int
    decision: Decision
    duplicate_of: str | None = Field(default=None, max_length=2000)


class ItemPage(BaseModel):
    """``GET /api/batches/{id}/items``."""

    total: int
    items: list[ImportItem]


@dataclass(slots=True)
class CheckedItem:
    """What ``check_items`` found for one item it checked."""

    seq: int
    diagnostics: list[Diagnostic]
    """The check's diagnostics (without item codes), in the validation's order."""
    document: _Document | None
    """The validated document (``None`` when it has violations and is an update)."""
    warnings: frozenset[tuple[str, str]]
    """``W``: the warnings found, as ``(code, path)``."""
    baseline: frozenset[tuple[str, str]] = frozenset()
    """``B``: the warnings the update target's current data has (``∅`` for a create)."""
    candidate: _Candidate | None = None
    """An update's checked next version (batch's ``_check``)."""

    @property
    def ok(self) -> bool:
        return all(item.severity != "violation" for item in self.diagnostics)


# -- items in memory ---------------------------------------------------------------------------


@dataclass(slots=True)
class Entry:
    """One item as the algorithms of §3.2 see it; ``record`` is loaded only where needed."""

    seq: int
    source: str
    kind: EditBatchItemKind
    record_id: UUID | None
    version_before: int | None
    source_uri: str | None
    diagnostics: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    duplicate_of: str | None
    decision: EditBatchItemDecision | None
    refs: frozenset[str] = frozenset()
    """Every ``id`` in its document, at any depth (what ``$.**.id`` gives)."""
    record: dict[str, Any] | None = None
    commit_outcome: dict[str, Any] | None = None
    revert_outcome: dict[str, Any] | None = None

    @property
    def codes(self) -> list[str]:
        """The item codes among its diagnostics (they keep it from being written)."""
        return [d["code"] for d in self.diagnostics if d["code"] in errors.ITEM_CODES]

    @property
    def intrinsic_codes(self) -> list[str]:
        """Its item codes other than ``LAE-IMPORT-015`` (which units decide)."""
        return [code for code in self.codes if code != errors.ITEM_UNIT_TOO_LARGE]

    def uri(self, base_uri: str) -> str:
        assert self.record_id is not None
        return record_uri(self.record_id, base_uri=base_uri)

    def view(self, base_uri: str, unit: int | None) -> ImportItem:
        return ImportItem(
            seq=self.seq,
            source=self.source,
            kind=self.kind,
            record_id=self.record_id,
            version_before=self.version_before,
            source_uri=self.source_uri,
            record=self.record,
            diagnostics=[Diagnostic.model_validate(d) for d in self.diagnostics],
            candidates=[Candidate.model_validate(c) for c in self.candidates],
            duplicate_of=self.duplicate_of,
            decision=self.decision,
            unit=unit,
            commit_outcome=_outcome_of(self.commit_outcome),
            revert_outcome=_outcome_of(self.revert_outcome),
        )


def _outcome_of(stored: Mapping[str, Any] | None) -> RowOutcome | None:
    if stored is None:
        return None
    return RowOutcome.model_validate({k: v for k, v in stored.items() if k != "unit"})


def all_ids(value: Any) -> frozenset[str]:
    """Every string ``id`` in ``value`` at any depth (the root's too)."""
    found: set[str] = set()
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            identifier = current.get("id")
            if isinstance(identifier, str):
                found.add(identifier)
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return frozenset(found)


def item_diagnostic(code: str, params: Mapping[str, Any], path: str = "") -> dict[str, Any]:
    """An item code (or a raised check refusal) as a stored ``violation`` diagnostic."""
    return Diagnostic(
        code=code,
        path=path,
        severity="violation",
        params=dict(params),
        message_en=MESSAGES.get(code, "The item cannot be written."),
    ).model_dump(mode="json")


def _writable(entry: Entry) -> bool:
    """A create item that may be written: decision ``create``, no item code but ``-015``."""
    return (
        entry.kind is EditBatchItemKind.CREATE
        and entry.decision is EditBatchItemDecision.CREATE
        and not entry.intrinsic_codes
    )


def resolution(entries: Iterable[Entry], base_uri: str) -> dict[str, str]:
    """``R`` (§3.2 item 9): source URI → the URI references to it resolve to."""
    found: dict[str, str] = {}
    for entry in entries:
        if entry.kind is not EditBatchItemKind.CREATE or entry.source_uri is None:
            continue
        if _writable(entry):
            found[entry.source_uri] = entry.uri(base_uri)
        elif entry.decision is EditBatchItemDecision.LINK and entry.duplicate_of is not None:
            found[entry.source_uri] = entry.duplicate_of
    return found


def _restore_access_points(rewritten: Any, original: Any) -> None:
    """Put every ``access_point`` value of ``original`` back (it is an address, not a reference)."""
    if isinstance(rewritten, dict) and isinstance(original, dict):
        for key, value in rewritten.items():
            if key == "access_point":
                rewritten[key] = copy.deepcopy(original.get(key))
            else:
                _restore_access_points(value, original.get(key))
    elif isinstance(rewritten, list) and isinstance(original, list):
        for new, old in zip(rewritten, original, strict=False):
            _restore_access_points(new, old)


def resolve_record(entry: Entry, resolved_to: Mapping[str, str]) -> dict[str, Any]:
    """The entry's document with its references to other items resolved through ``R``."""
    assert entry.record is not None
    own = entry.source_uri
    if not any(ref in resolved_to and ref != own for ref in entry.refs):
        return entry.record

    def to_target(reference: dict[str, Any]) -> dict[str, Any]:
        target = resolved_to.get(reference["id"])
        if target is not None and reference["id"] != own:
            reference["id"] = target
        return reference

    out = rewrite_references(entry.record, to_target)
    _restore_access_points(out, entry.record)
    return out


def units(
    entries: Sequence[Entry], resolved_to: Mapping[str, str], base_uri: str
) -> dict[int, int]:
    """``seq`` → the key (smallest ``seq``) of its unit, for every writable create item."""
    writable = [entry for entry in entries if _writable(entry)]
    by_uri = {entry.uri(base_uri): entry.seq for entry in writable}
    parent = {entry.seq: entry.seq for entry in writable}

    def find(seq: int) -> int:
        while parent[seq] != seq:
            parent[seq] = parent[parent[seq]]
            seq = parent[seq]
        return seq

    for entry in writable:
        for ref in entry.refs:
            if ref == entry.source_uri:
                continue
            other = by_uri.get(resolved_to.get(ref, ref))
            if other is not None:
                low, high = sorted((find(entry.seq), find(other)))
                parent[high] = low
    return {seq: find(seq) for seq in parent}


def members_of(unit_of: Mapping[int, int]) -> dict[int, list[int]]:
    """Unit key → its members' ``seq``, ascending."""
    found: dict[int, list[int]] = {}
    for seq, key in sorted(unit_of.items()):
        found.setdefault(key, []).append(seq)
    return found


# -- the one check -----------------------------------------------------------------------------


def _warning_keys(items: Iterable[Diagnostic]) -> frozenset[tuple[str, str]]:
    return frozenset((item.code, item.path) for item in items if item.severity == "warning")


def _diagnostics_of(outcome: RowOutcome, record_id: UUID) -> list[Diagnostic] | None:
    """The diagnostics of a ``LAE-PUB-003`` refusal from ``_check``; ``None`` for other codes."""
    if outcome.code != publish_errors.VALIDATION_FAILED:
        return None
    listed = outcome.params.get("records", {}).get(str(record_id), [])
    return [Diagnostic.model_validate(item) for item in listed]


async def _check_update(
    session: AsyncSession,
    item: ImportItem,
    data: dict[str, Any],
    record: Record | None,
    settings: Settings,
) -> CheckedItem | RowOutcome:
    assert item.record_id is not None and item.version_before is not None
    if record is None or record.status is not RecordStatus.ACTIVE:
        return RowOutcome(
            record_id=item.record_id,
            version_before=item.version_before,
            code=errors.NOT_ACTIVE,
            params={
                "record_id": str(item.record_id),
                "status": "missing" if record is None else record.status.value,
                "seq": item.seq,
            },
        )
    if record.version != item.version_before:
        return RowOutcome(
            record_id=item.record_id,
            version_before=item.version_before,
            code=errors.CHANGED,
            params={
                "record_id": str(item.record_id),
                "expected_version": item.version_before,
                "version": record.version,
                "seq": item.seq,
            },
        )
    checked = await _check(
        session,
        record,
        data,
        version_before=item.version_before,
        settings=settings,
        baseline=None,
    )
    if isinstance(checked, RowOutcome):
        found = _diagnostics_of(checked, record.id)
        if found is None:
            return checked.model_copy(update={"params": {**checked.params, "seq": item.seq}})
        return CheckedItem(item.seq, found, None, _warning_keys(found))
    diagnostics = checked.document.diagnostics
    assert diagnostics is not None
    warnings = _warning_keys(diagnostics.items)
    baseline: frozenset[tuple[str, str]] = frozenset()
    if warnings:
        # The warnings the record already has (§3.6 B): batch's _check of its current data.
        before = await _check(
            session,
            record,
            record.data,
            version_before=item.version_before,
            settings=settings,
            baseline=None,
        )
        if isinstance(before, RowOutcome):
            baseline = _warning_keys(_diagnostics_of(before, record.id) or [])
        else:
            assert before.document.diagnostics is not None
            baseline = _warning_keys(before.document.diagnostics.items)
    return CheckedItem(
        item.seq, list(diagnostics.items), checked.document, warnings, baseline, checked
    )


async def check_items(
    session: AsyncSession,
    items: Sequence[ImportItem],
    *,
    resolution: Mapping[str, str],
    settings: Settings,
) -> dict[int, CheckedItem | RowOutcome]:
    """Check ``items`` as staging and commit both do (§3.3); reads only, writes nothing.

    ``items`` must hold whole units. Items with an item code, skipped and linked items are not
    checked (absent from the answer). A unit is one ``check_new_bundle`` (a raised
    ``LAE-PUB-001`` becomes every member's ``RowOutcome``); an update is batch's ``_check`` of
    its document as the record's next version. For one state of the database, the items and
    ``resolution``, the answer is the same whenever it is called (§3.3 item 18).
    """
    entries = {
        item.seq: Entry(
            seq=item.seq,
            source=item.source,
            kind=item.kind,
            record_id=item.record_id,
            version_before=item.version_before,
            source_uri=item.source_uri,
            diagnostics=[d.model_dump(mode="json") for d in item.diagnostics],
            candidates=[],
            duplicate_of=item.duplicate_of,
            decision=item.decision,
            refs=all_ids(item.record) if item.record is not None else frozenset(),
            record=item.record,
        )
        for item in items
    }
    by_seq = {item.seq: item for item in items}
    found: dict[int, CheckedItem | RowOutcome] = {}
    unit_of = units(list(entries.values()), resolution, settings.base_uri)
    for key, members in members_of(unit_of).items():
        if any(entries[seq].codes for seq in members):
            continue  # LAE-IMPORT-015: never checked, never written
        documents = sorted(
            (
                NewDocument(
                    entries[seq].record_id,  # type: ignore[arg-type]
                    entries[seq].uri(settings.base_uri),
                    resolve_record(entries[seq], resolution),
                )
                for seq in members
            ),
            key=lambda document: document.record_id,
        )
        try:
            checked = await check_new_bundle(
                documents, session=session, context_version=settings.context_version
            )
        except ApiError as error:
            for seq in members:
                found[seq] = RowOutcome(
                    record_id=entries[seq].record_id,
                    version_before=0,
                    code=error.code,
                    params={**error.params, "seq": seq},
                )
            continue
        for seq in members:
            record_id = entries[seq].record_id
            assert record_id is not None
            diagnostics = list(checked.diagnostics(record_id).items)
            found[seq] = CheckedItem(
                seq, diagnostics, checked.documents[record_id], _warning_keys(diagnostics)
            )
        logger.debug("import_unit_checked", unit=key, members=len(members))
    updates = [
        entry
        for entry in entries.values()
        if entry.kind is EditBatchItemKind.UPDATE and not entry.codes
    ]
    if updates:
        records = {
            record.id: record
            for record in await session.scalars(
                select(Record).where(Record.id.in_([entry.record_id for entry in updates]))
            )
        }
        for entry in sorted(updates, key=lambda entry: entry.seq):
            assert entry.record_id is not None
            found[entry.seq] = await _check_update(
                session,
                by_seq[entry.seq],
                resolve_record(entry, resolution),
                records.get(entry.record_id),
                settings,
            )
    return found


def stored_diagnostics(
    entry: Entry, result: CheckedItem | RowOutcome | None, unit_size: int | None
) -> list[dict[str, Any]]:
    """What is stored for ``entry``: its item codes, then its check's diagnostics (§2.1)."""
    kept = [d for d in entry.diagnostics if d["code"] in errors.ITEM_CODES]
    kept = [d for d in kept if d["code"] != errors.ITEM_UNIT_TOO_LARGE]
    if unit_size is not None and unit_size > CHUNK_SIZE:
        kept.append(
            item_diagnostic(errors.ITEM_UNIT_TOO_LARGE, {"size": unit_size, "limit": CHUNK_SIZE})
        )
    if isinstance(result, CheckedItem):
        kept.extend(d.model_dump(mode="json") for d in result.diagnostics)
    elif isinstance(result, RowOutcome):
        assert result.code is not None
        params = {k: v for k, v in result.params.items() if k != "seq"}
        kept.append(item_diagnostic(result.code, params))
    return kept


async def recheck(
    session: AsyncSession,
    entries: Sequence[Entry],
    affected: set[int] | None,
    settings: Settings,
) -> dict[int, list[dict[str, Any]]]:
    """New stored diagnostics of the ``affected`` items (``None``: all), whole units checked.

    ``entries`` are every item of the batch; those to check must have ``record`` loaded.
    """
    resolved_to = resolution(entries, settings.base_uri)
    unit_of = units(entries, resolved_to, settings.base_uri)
    members = members_of(unit_of)
    by_seq = {entry.seq: entry for entry in entries}
    wanted = set(by_seq) if affected is None else set(affected)
    for seq in list(wanted):
        if seq in unit_of:
            wanted |= set(members[unit_of[seq]])
    sized: dict[int, int] = {}
    for seq in wanted:
        if seq in unit_of:
            sized[seq] = len(members[unit_of[seq]])
    # LAE-IMPORT-015 first, so that check_items skips the members of a unit that is too large.
    for seq in wanted:
        entry = by_seq[seq]
        entry.diagnostics = stored_diagnostics(entry, None, sized.get(seq))
    to_check = [
        by_seq[seq].view(settings.base_uri, unit_of.get(seq))
        for seq in sorted(wanted)
        if by_seq[seq].kind is not EditBatchItemKind.INVALID
    ]
    results = await check_items(session, to_check, resolution=resolved_to, settings=settings)
    return {
        seq: stored_diagnostics(by_seq[seq], results.get(seq), sized.get(seq))
        for seq in sorted(wanted)
    }


# -- building items ----------------------------------------------------------------------------


def _profile_classes() -> frozenset[str]:
    return frozenset(RECORD_TYPES & set(load_profiles()))


def _invalid(seq: int, source: str, code: str, params: Mapping[str, Any]) -> Entry:
    return Entry(
        seq=seq,
        source=source,
        kind=EditBatchItemKind.INVALID,
        record_id=None,
        version_before=None,
        source_uri=None,
        diagnostics=[item_diagnostic(code, params)],
        candidates=[],
        duplicate_of=None,
        decision=None,
    )


def _finish_create(
    entry: Entry, data: dict[str, Any], settings: Settings, known: Equivalents
) -> Entry:
    """Derive the label, check projection and size (§3.1 items 3, 5); invalid if they fail."""
    assert entry.record_id is not None
    uri = entry.uri(settings.base_uri)
    data = with_derived_label(data, settings.label_language, known)
    try:
        hydrate(data, uri)
    except ProjectionError as error:
        return _invalid(entry.seq, entry.source, errors.ITEM_UNPROJECTABLE, {"reason": error.code})
    except RecursionError:
        return _invalid(entry.seq, entry.source, errors.ITEM_UNPROJECTABLE, {"reason": "too-deep"})
    return _sized(entry, data, settings)


def _sized(entry: Entry, data: dict[str, Any], settings: Settings) -> Entry:
    if (unfit := unstorable(data)) is not None:  # e.g. a CSV dimension of 1e30
        return _invalid(entry.seq, entry.source, errors.ITEM_NOT_A_RECORD, {"reason": unfit})
    if json_depth(data) > MAX_DOCUMENT_DEPTH:
        return _invalid(
            entry.seq, entry.source, errors.ITEM_TOO_LARGE, {"max_depth": MAX_DOCUMENT_DEPTH}
        )
    if len(canonical_json(data)) > settings.import_max_record_bytes:
        return _invalid(
            entry.seq,
            entry.source,
            errors.ITEM_TOO_LARGE,
            {"max_bytes": settings.import_max_record_bytes},
        )
    entry.record = data
    entry.refs = all_ids(data)
    return entry


@dataclass(slots=True)
class _IdFacts:
    """What the root ``id`` of JSON-LD items name in the database."""

    local: set[str] = field(default_factory=set)
    """Local record URIs with a ``records`` row."""
    aliases: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    """Alias URI → ``(record URI, record type, label)``."""


async def _id_facts(session: AsyncSession, ids: Sequence[str]) -> _IdFacts:
    facts = _IdFacts()
    for start in range(0, len(ids), 1000):
        part = ids[start : start + 1000]
        facts.local |= set(await session.scalars(select(Record.uri).where(Record.uri.in_(part))))
        rows = await session.execute(
            select(RecordAlias.alias_uri, Record.uri, Record.type, EntityLabel.default_label)
            .join(Record, Record.id == RecordAlias.record_id)
            .outerjoin(EntityLabel, EntityLabel.uri == Record.uri)
            .where(RecordAlias.alias_uri.in_(part))
        )
        for alias, uri, kind, label in rows:
            facts.aliases[alias] = (uri, kind, label or "")
    return facts


async def _build_jsonld(
    session: AsyncSession, raw: Sequence[tuple[str, bytes]], settings: Settings
) -> list[Entry]:
    classes = _profile_classes()
    parsed: list[tuple[int, str, dict[str, Any]] | Entry] = []
    for seq, (source, text_bytes) in enumerate(raw):
        try:
            document = orjson.loads(text_bytes)
        except orjson.JSONDecodeError:
            parsed.append(_invalid(seq, source, errors.ITEM_NOT_A_RECORD, {"reason": "json"}))
            continue
        if not isinstance(document, dict):
            parsed.append(_invalid(seq, source, errors.ITEM_NOT_A_RECORD, {"reason": "not_object"}))
            continue
        kind = document.get("type")
        if not isinstance(kind, str):
            parsed.append(_invalid(seq, source, errors.ITEM_NOT_A_RECORD, {"reason": "no_type"}))
            continue
        if kind not in classes:
            parsed.append(_invalid(seq, source, errors.ITEM_UNKNOWN_CLASS, {"type": kind}))
            continue
        if json_depth(document) > MAX_DOCUMENT_DEPTH:
            parsed.append(
                _invalid(seq, source, errors.ITEM_TOO_LARGE, {"max_depth": MAX_DOCUMENT_DEPTH})
            )
            continue
        if (unfit := unstorable(document)) is not None:
            # Before any query: PostgreSQL refuses U+0000 in a parameter too.
            parsed.append(_invalid(seq, source, errors.ITEM_NOT_A_RECORD, {"reason": unfit}))
            continue
        parsed.append((seq, source, document))
    ids = sorted(
        {
            item[2]["id"]
            for item in parsed
            if isinstance(item, tuple) and isinstance(item[2].get("id"), str)
        }
    )
    facts = await _id_facts(session, ids)
    # The concepts of the file itself count, at the addresses it gives them.
    known = await recognised_in(session, [item[2] for item in parsed if isinstance(item, tuple)])
    base = settings.base_uri
    first_seen: dict[str, int] = {}
    built: list[Entry] = []
    for item in parsed:
        if isinstance(item, Entry):
            built.append(item)
            continue
        seq, source, document = item
        given = document.get("id")
        if given is not None and (not isinstance(given, str) or not given):
            built.append(
                _invalid(seq, source, errors.ITEM_BAD_ID, {"id": str(given), "reason": "not_found"})
            )
            continue
        if isinstance(given, str) and not is_absolute_iri(given):
            built.append(
                _invalid(seq, source, errors.ITEM_BAD_ID, {"id": given, "reason": "not_found"})
            )
            continue
        if isinstance(given, str) and given.startswith(base):
            if NODE_PATH in given[len(base) :]:
                reason = "node_iri"
            elif local_record_id(given, base) is not None and given in facts.local:
                reason = "jsonld_update"
            else:
                reason = "local_id"
            built.append(_invalid(seq, source, errors.ITEM_BAD_ID, {"id": given, "reason": reason}))
            continue
        if isinstance(given, str):
            if given in first_seen:
                built.append(
                    _invalid(
                        seq,
                        source,
                        errors.ITEM_REPEATED,
                        {"id": given, "first_seq": first_seen[given]},
                    )
                )
                continue
            first_seen[given] = seq
        record_id = new_uuid7()
        uri = record_uri(record_id, base_uri=base)
        entry = Entry(
            seq=seq,
            source=source,
            kind=EditBatchItemKind.CREATE,
            record_id=record_id,
            version_before=0,
            source_uri=given if isinstance(given, str) else None,
            diagnostics=[],
            candidates=[],
            duplicate_of=None,
            decision=EditBatchItemDecision.CREATE,
        )
        if isinstance(given, str):
            data = remint(document, given, uri)
        else:
            data = {**document, "id": uri}
        if isinstance(given, str) and given in facts.aliases:
            target, target_type, label = facts.aliases[given]
            entry.candidates = [
                Candidate(
                    uri=target, type=target_type, label=label, source="local", reason="alias"
                ).model_dump(mode="json")
            ]
            entry.duplicate_of = target
            entry.decision = EditBatchItemDecision.LINK
        built.append(_finish_create(entry, assign_node_iris(data, uri), settings, known))
    return built


@dataclass(slots=True)
class _Target:
    id: UUID
    uri: str
    type: str
    status: RecordStatus
    version: int
    data: dict[str, Any]


def _uuid_or_none(value: str) -> UUID | None:
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    return parsed if str(parsed) == value.lower() else None


async def _targets(session: AsyncSession, cells: Sequence[str]) -> dict[str, _Target]:
    """CSV ``id`` cell → the record it names (by id, URI or alias)."""
    found: dict[str, _Target] = {}
    for start in range(0, len(cells), 1000):
        part = cells[start : start + 1000]
        uuids = [u for u in (_uuid_or_none(cell) for cell in part) if u is not None]
        rows = await session.scalars(
            select(Record).where(Record.id.in_(uuids) | Record.uri.in_(part))
        )
        by_id: dict[UUID, Record] = {}
        for record in rows:
            by_id[record.id] = record
        aliased = dict(
            (
                await session.execute(
                    select(RecordAlias.alias_uri, RecordAlias.record_id).where(
                        RecordAlias.alias_uri.in_(part)
                    )
                )
            ).all()
        )
        missing = set(aliased.values()) - set(by_id)
        if missing:
            for record in await session.scalars(select(Record).where(Record.id.in_(missing))):
                by_id[record.id] = record
        by_uri = {record.uri: record for record in by_id.values()}
        for cell in part:
            parsed = _uuid_or_none(cell)
            named: Record | None = (
                (by_id.get(parsed) if parsed is not None else None)
                or by_uri.get(cell)
                or (by_id.get(aliased[cell]) if cell in aliased else None)
            )
            if named is not None:
                found[cell] = _Target(
                    named.id,
                    named.uri,
                    named.type,
                    named.status,
                    named.version,
                    copy.deepcopy(named.data),
                )
    return found


async def _build_csv(
    session: AsyncSession,
    rows: Sequence[Any],
    resolved: ResolvedMapping,
    settings: Settings,
) -> list[Entry]:
    base = settings.base_uri
    record_class = resolved.mapping.record_class
    id_cells = sorted(
        {
            row.cells[resolved.id_index].strip()
            for row in rows
            if row.problem is None
            and resolved.id_index is not None
            and row.cells[resolved.id_index].strip()
        }
    )
    targets = await _targets(session, id_cells)
    known = await recognised_in(session)
    shared_ids: set[str] = set()
    for target in targets.values():
        for column in resolved.columns:
            if column.shared_path:
                shared_ids |= {
                    ref["id"]
                    for ref in target.data.get(column.slot.path, [])
                    if isinstance(ref, dict) and isinstance(ref.get("id"), str)
                }
    facts = await load_cell_facts(
        session,
        resolved.columns,
        [row.cells for row in rows if row.problem is None],
        base_uri=base,
        current_ids=shared_ids,
    )
    built: list[Entry] = []
    first_seen: dict[UUID, int] = {}
    for seq, row in enumerate(rows):
        if row.problem is not None:
            built.append(
                _invalid(seq, row.source, errors.ITEM_NOT_A_RECORD, {"reason": row.problem})
            )
            continue
        cell = row.cells[resolved.id_index].strip() if resolved.id_index is not None else ""
        if cell:
            named_target = targets.get(cell)
            reason = None
            if named_target is None:
                reason = "not_found"
            elif named_target.status is RecordStatus.DELETED:
                reason = "deleted"
            elif named_target.status is RecordStatus.MERGED:
                reason = "merged"
            elif named_target.version < 1:
                reason = "unpublished"
            elif named_target.type != record_class:
                reason = "wrong_class"
            if reason is not None or named_target is None:
                built.append(
                    _invalid(seq, row.source, errors.ITEM_BAD_ID, {"id": cell, "reason": reason})
                )
                continue
            target = named_target
            if target.id in first_seen:
                built.append(
                    _invalid(
                        seq,
                        row.source,
                        errors.ITEM_REPEATED,
                        {"id": cell, "first_seq": first_seen[target.id]},
                    )
                )
                continue
            first_seen[target.id] = seq
            entry = Entry(
                seq=seq,
                source=row.source,
                kind=EditBatchItemKind.UPDATE,
                record_id=target.id,
                version_before=target.version,
                source_uri=None,
                diagnostics=[],
                candidates=[],
                duplicate_of=None,
                decision=None,
            )
            data, uri = target.data, target.uri
        else:
            record_id = new_uuid7()
            uri = record_uri(record_id, base_uri=base)
            entry = Entry(
                seq=seq,
                source=row.source,
                kind=EditBatchItemKind.CREATE,
                record_id=record_id,
                version_before=0,
                source_uri=None,
                diagnostics=[],
                candidates=[],
                duplicate_of=None,
                decision=EditBatchItemDecision.CREATE,
            )
            data = new_record_data(
                record_class,
                uri,
                settings.context_version,
                label_language=settings.label_language,
                known=known,
            )
        try:
            placed, cell_problems = place_cells(
                data,
                uri,
                resolved.columns,
                row.cells,
                facts,
                update=entry.kind is EditBatchItemKind.UPDATE,
                base_uri=base,
            )
        except ProjectionError as error:
            built.append(
                _invalid(seq, row.source, errors.ITEM_UNPROJECTABLE, {"reason": error.code})
            )
            continue
        entry.diagnostics = [problem.model_dump(mode="json") for problem in cell_problems]
        if entry.kind is EditBatchItemKind.CREATE:
            built.append(_finish_create(entry, placed, settings, known))
        else:
            built.append(
                _sized(entry, with_derived_label(placed, settings.label_language, known), settings)
            )
    return built


async def _set_duplicates(session: AsyncSession, entries: Sequence[Entry], base_uri: str) -> None:
    """Candidates and the default decision of every create item not fixed to ``link``."""
    minted = {entry.uri(base_uri) for entry in entries if entry.kind is EditBatchItemKind.CREATE}
    wanted: list[tuple[Entry, tuple[str, str]]] = []
    for entry in entries:
        if entry.kind is not EditBatchItemKind.CREATE or (
            entry.decision is EditBatchItemDecision.LINK
        ):
            continue
        assert entry.record is not None
        label = item_label(entry.record)
        kind = entry.record.get("type")
        if label is not None and isinstance(kind, str):
            wanted.append((entry, (kind, label)))
    found = await find_candidates(session, [pair for _, pair in wanted], minted=minted)
    for (entry, _), candidates in zip(wanted, found, strict=True):
        if candidates:
            entry.candidates = [candidate.model_dump(mode="json") for candidate in candidates]
            entry.duplicate_of = candidates[0].uri
            entry.decision = EditBatchItemDecision.SKIP


# -- staging -----------------------------------------------------------------------------------


def _check_format(fmt: str, mapping: bytes | None) -> None:
    if fmt not in ("jsonld", "csv"):
        raise errors.import_unreadable("format", str(fmt))
    if fmt == "jsonld" and mapping is not None:
        raise errors.import_unreadable("format", "a mapping is only for csv")
    if fmt == "csv" and mapping is None:
        raise errors.import_unreadable("format", "csv needs a mapping")


async def stage_import(
    fmt: ImportFormat,
    source: ImportSource,
    user: CurrentUser,
    *,
    mapping: bytes | None,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> UUID:
    """Stage an import of ``source`` (module docstring); return the new batch's id.

    Raises 403 without ``publish``; 422 ``LAE-IMPORT-001`` / ``-003``; 413 ``LAE-IMPORT-002``;
    409 ``LAE-BATCH-003``. After any of them nothing was stored.
    """
    _require(user)
    bind_log_context(user_id=user.id)
    _check_format(fmt, mapping)
    resolved: ResolvedMapping | None = None
    if fmt == "csv":
        assert mapping is not None
        parsed_mapping = load_mapping(mapping)
        read = await asyncio.to_thread(read_csv, source, settings.import_max_bytes)
        resolved = resolve_mapping(parsed_mapping, read.headers)
        count = len(read.rows)
        if count == 0:  # a header and no data row: nothing to stage, as for JSON-LD
            raise errors.import_unreadable("empty", source.name)
    else:
        read = await asyncio.to_thread(read_jsonld, source, settings.import_max_bytes)
        count = len(read.items)
    if count > settings.batch_record_limit:
        raise errors.too_many_records(settings.batch_record_limit)
    async with sessions() as session:
        if resolved is not None:
            entries = await _build_csv(session, read.rows, resolved, settings)
        else:
            entries = await _build_jsonld(
                session, [(item.source, item.text) for item in read.items], settings
            )
        await _set_duplicates(session, entries, settings.base_uri)
        new = await recheck(session, entries, None, settings)
        for entry in entries:
            entry.diagnostics = new[entry.seq]
    manifest = {
        "format": MANIFEST_FORMAT,
        "selected": len(entries),
        "records": [],
        "import": {
            "format": fmt,
            "source_name": source.name,
            "source_sha256": read.sha256,
            "source_bytes": read.total_bytes,
            "mapping": None
            if resolved is None
            else resolved.mapping.model_dump(mode="json", by_alias=True, exclude_none=True),
            "unmapped_headers": [] if resolved is None else list(resolved.unmapped),
        },
    }
    async with sessions() as session, session.begin():
        batch = EditBatch(
            kind=EditBatchKind.IMPORT,
            created_by=user.id,
            status=EditBatchStatus.STAGED,
            manifest=manifest,
        )
        session.add(batch)
        await session.flush()
        rows = [_row(batch.id, entry) for entry in entries]
        for start in range(0, len(rows), 1000):
            await session.execute(insert(EditBatchItem), rows[start : start + 1000])
        batch_id = batch.id
    logger.info(
        "import_staged",
        batch_id=str(batch_id),
        format=fmt,
        items=len(entries),
        by_kind=dict(Counter(entry.kind.value for entry in entries)),
    )
    return batch_id


def _row(batch_id: UUID, entry: Entry) -> dict[str, Any]:
    return {
        "batch_id": batch_id,
        "seq": entry.seq,
        "source": entry.source,
        "kind": entry.kind,
        "record_id": entry.record_id,
        "version_before": entry.version_before,
        "source_uri": entry.source_uri,
        "record": entry.record,
        "diagnostics": entry.diagnostics,
        "candidates": entry.candidates,
        "duplicate_of": entry.duplicate_of,
        "decision": entry.decision,
    }


# -- reading items -----------------------------------------------------------------------------

_LIGHT: Final = (
    text(
        """
    SELECT seq, source, kind::text, record_id, version_before, source_uri, diagnostics,
           candidates, duplicate_of, decision::text, commit_outcome, revert_outcome,
           CASE WHEN record IS NULL THEN '[]'::jsonb
                ELSE jsonb_path_query_array(record, 'lax $.**.id') END AS refs
    FROM edit_batch_items WHERE batch_id = :batch_id ORDER BY seq
    """
    )
    .bindparams(bindparam("batch_id", type_=Uuid))
    .columns(
        record_id=Uuid,
        diagnostics=JSONB,
        candidates=JSONB,
        commit_outcome=JSONB,
        revert_outcome=JSONB,
        refs=JSONB,
    )
)


async def load_entries(session: AsyncSession, batch_id: UUID) -> list[Entry]:
    """Every item of the batch, without its document (``refs`` from the database)."""
    rows = await session.execute(_LIGHT, {"batch_id": batch_id})
    return [
        Entry(
            seq=row.seq,
            source=row.source,
            kind=EditBatchItemKind(row.kind),
            record_id=row.record_id,
            version_before=row.version_before,
            source_uri=row.source_uri,
            diagnostics=list(row.diagnostics),
            candidates=list(row.candidates),
            duplicate_of=row.duplicate_of,
            decision=None if row.decision is None else EditBatchItemDecision(row.decision),
            refs=frozenset(ref for ref in row.refs if isinstance(ref, str)),
            commit_outcome=row.commit_outcome,
            revert_outcome=row.revert_outcome,
        )
        for row in rows
    ]


async def load_records(
    session: AsyncSession, batch_id: UUID, entries: Mapping[int, Entry], seqs: Iterable[int]
) -> None:
    """Fill ``record`` of the entries ``seqs``."""
    wanted = sorted(set(seqs))
    for start in range(0, len(wanted), 1000):
        part = wanted[start : start + 1000]
        rows = await session.execute(
            select(EditBatchItem.seq, EditBatchItem.record).where(
                EditBatchItem.batch_id == batch_id, EditBatchItem.seq.in_(part)
            )
        )
        for seq, record in rows:
            entries[seq].record = record


def digest_of(entries: Iterable[Entry]) -> str:
    """``review_digest`` of the items (§3.4 item 21)."""
    listed = [
        {
            "seq": entry.seq,
            "kind": entry.kind.value,
            "record_id": None if entry.record_id is None else str(entry.record_id),
            "decision": None if entry.decision is None else entry.decision.value,
            "duplicate_of": entry.duplicate_of,
            "diagnostics": entry.diagnostics,
        }
        for entry in sorted(entries, key=lambda entry: entry.seq)
    ]
    return hashlib.sha256(canonical_json(listed)).hexdigest()


async def review_digest(session: AsyncSession, batch_id: UUID) -> str:
    """The batch's review digest, read now (hex SHA-256, §3.4)."""
    return digest_of(await load_entries(session, batch_id))


# -- decisions ---------------------------------------------------------------------------------


def _is_alias_item(entry: Entry) -> bool:
    return any(candidate.get("reason") == "alias" for candidate in entry.candidates)


def _apply(entry: Entry, request: DecisionRequest) -> None:
    """Check one decision against ``entry`` (``LAE-IMPORT-006``) and apply it to ``entry``."""
    if entry.kind is not EditBatchItemKind.CREATE:
        raise errors.bad_decision(request.seq, request.decision, "not_create")
    uris = [candidate["uri"] for candidate in entry.candidates]
    if _is_alias_item(entry) and request.decision != "link":
        raise errors.bad_decision(request.seq, request.decision, "alias")
    if request.decision == "link":
        if not uris:
            raise errors.bad_decision(request.seq, request.decision, "no_candidates")
        chosen = request.duplicate_of if request.duplicate_of is not None else uris[0]
        if chosen not in uris:
            raise errors.bad_decision(request.seq, request.decision, "not_candidate")
        entry.duplicate_of = chosen
    elif request.duplicate_of is not None:
        if request.duplicate_of not in uris:
            raise errors.bad_decision(request.seq, request.decision, "not_candidate")
        entry.duplicate_of = request.duplicate_of
    entry.decision = EditBatchItemDecision(request.decision)


def _signature(
    entry: Entry, resolved_to: Mapping[str, str], unit_of: Mapping[int, int], groups: Any
) -> tuple[Any, ...]:
    """What an item's check depends on in the batch: its decision, how its references
    resolve, and its unit's members."""
    refs = tuple(
        sorted(
            (ref, resolved_to.get(ref, ref))
            for ref in entry.refs
            if ref != entry.source_uri and ref in resolved_to
        )
    )
    unit = tuple(groups[unit_of[entry.seq]]) if entry.seq in unit_of else ()
    return (entry.decision, entry.duplicate_of, refs, unit)


async def set_decisions(
    batch_id: UUID,
    decisions: Sequence[DecisionRequest],
    user: CurrentUser,
    *,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    """Change what the commit does with create items (§3.2 item 16); all entries or none.

    One transaction holding the batch row ``FOR UPDATE``: the batch must be ``staged``
    (``LAE-BATCH-002``) and its commit not begun (``LAE-IMPORT-007``); each entry is checked
    (``LAE-IMPORT-006``); then every item whose resolution or unit changed is checked again
    (whole units, ``check_items``) and its diagnostics replaced.
    """
    _require(user)
    bind_log_context(user_id=user.id)
    if not decisions or len(decisions) > settings.batch_record_limit:
        raise errors.invalid_request("decisions", len(decisions))
    async with sessions() as session, session.begin():
        batch = await _lock_batch(session, batch_id)
        if batch.kind is not EditBatchKind.IMPORT:
            raise errors.invalid_request("kind", batch.kind.value)
        if batch.status is not EditBatchStatus.STAGED:
            raise errors.wrong_status(batch.status.value, EditBatchStatus.STAGED.value)
        if (batch.commit_report or {}).get("review_digest") is not None:
            raise errors.commit_began()
        entries = await load_entries(session, batch_id)
        if any(entry.commit_outcome is not None for entry in entries):
            raise errors.commit_began()
        by_seq = {entry.seq: entry for entry in entries}
        before_to = resolution(entries, settings.base_uri)
        before_units = units(entries, before_to, settings.base_uri)
        before_groups = members_of(before_units)
        before = {
            entry.seq: _signature(entry, before_to, before_units, before_groups)
            for entry in entries
        }
        changed: set[int] = set()
        for request in decisions:
            entry = by_seq.get(request.seq)
            if entry is None:
                raise errors.bad_decision(request.seq, request.decision, "unknown_seq")
            _apply(entry, request)
            changed.add(entry.seq)
        after_to = resolution(entries, settings.base_uri)
        after_units = units(entries, after_to, settings.base_uri)
        after_groups = members_of(after_units)
        affected = {
            entry.seq
            for entry in entries
            if _signature(entry, after_to, after_units, after_groups) != before[entry.seq]
        }
        for seq in list(affected):  # the old units of the changed items too
            if seq in before_units:
                affected |= set(before_groups[before_units[seq]])
        affected |= changed
        wanted = set(affected)
        for seq in list(wanted):
            if seq in after_units:
                wanted |= set(after_groups[after_units[seq]])
        await load_records(session, batch_id, by_seq, wanted)
        new = await recheck(session, entries, affected, settings)
        await session.execute(
            update(EditBatchItem),
            [
                {
                    "batch_id": batch_id,
                    "seq": entry.seq,
                    "decision": entry.decision,
                    "duplicate_of": entry.duplicate_of,
                    "diagnostics": new.get(entry.seq, entry.diagnostics),
                }
                for entry in entries
                if entry.seq in changed or entry.seq in new
            ],
        )
    logger.info(
        "import_decisions_set", batch_id=str(batch_id), changed=len(changed), rechecked=len(new)
    )


# -- reading a batch ---------------------------------------------------------------------------

_SUMMARY: Final = text(
    """
    WITH items AS (
        SELECT seq, kind::text AS kind, decision::text AS decision, diagnostics,
               jsonb_array_length(candidates) > 0 AS duplicate,
               CASE
                 WHEN diagnostics @> '[{"severity": "violation"}]' THEN 'violation'
                 WHEN diagnostics @> '[{"severity": "warning"}]' THEN 'warning'
                 WHEN diagnostics @> '[{"severity": "info"}]' THEN 'info'
                 ELSE 'none'
               END AS severity
        FROM edit_batch_items WHERE batch_id = :batch_id
    )
    SELECT 'kind' AS axis, kind AS value, count(*) AS n FROM items GROUP BY kind
    UNION ALL
    SELECT 'decision', coalesce(decision, 'none'), count(*) FROM items GROUP BY decision
    UNION ALL
    SELECT 'severity', severity, count(*) FROM items GROUP BY severity
    UNION ALL
    SELECT 'duplicates', 'duplicates', count(*) FROM items WHERE duplicate
    UNION ALL
    SELECT 'code', d.code, count(DISTINCT i.seq)
    FROM items AS i, jsonb_to_recordset(i.diagnostics) AS d(code text)
    GROUP BY d.code
    """
).bindparams(bindparam("batch_id", type_=Uuid))


async def import_batch(session: AsyncSession, batch_id: UUID) -> EditBatch:
    """The batch, which must be an import: 404 ``LAE-BATCH-001``; 422 ``LAE-BATCH-004``
    (``reason = kind``) for another kind (§2.5)."""
    batch = await session.get(EditBatch, batch_id)
    if batch is None:
        raise errors.unknown_batch(batch_id)
    if batch.kind is not EditBatchKind.IMPORT:
        raise errors.invalid_request("kind", batch.kind.value)
    return batch


async def import_summary(session: AsyncSession, batch: EditBatch) -> ImportSummary:
    """``ImportSummary`` from SQL aggregates (cheap for 10,000 items)."""
    stored = batch.manifest.get("import", {})
    found: dict[str, dict[str, int]] = {
        "kind": {},
        "decision": {},
        "severity": {},
        "duplicates": {},
        "code": {},
    }
    for axis, value, count in await session.execute(_SUMMARY, {"batch_id": batch.id}):
        found[axis][value] = int(count)
    mapping = stored.get("mapping")
    return ImportSummary(
        format=stored.get("format", "jsonld"),
        source_name=stored.get("source_name", ""),
        source_sha256=stored.get("source_sha256", ""),
        source_bytes=int(stored.get("source_bytes", 0)),
        mapping=None if mapping is None else CsvMapping.model_validate(mapping),
        items=sum(found["kind"].values()),
        by_kind=found["kind"],
        by_decision={k: v for k, v in found["decision"].items() if k != "none"},
        by_severity=found["severity"],
        by_code=dict(sorted(found["code"].items())),
        duplicates=found["duplicates"].get("duplicates", 0),
        unmapped_headers=list(stored.get("unmapped_headers", [])),
    )


def _worst(diagnostics: Sequence[Mapping[str, Any]]) -> Severity:
    severities = {d.get("severity") for d in diagnostics}
    for severity in SEVERITY_ORDER:
        if severity in severities:
            return severity
    return "none"


@dataclass(frozen=True, slots=True)
class ItemFilter:
    """The filters of ``GET /api/batches/{id}/items``."""

    severity: Severity | None = None
    code: str | None = None
    decision: Decision | None = None
    duplicates: bool | None = None
    outcome: str | None = None
    """A code of ``commit_outcome`` or ``revert_outcome``; ``written`` / ``restored``."""

    def keeps(self, entry: Entry) -> bool:
        if self.severity is not None and _worst(entry.diagnostics) != self.severity:
            return False
        if self.code is not None and all(d["code"] != self.code for d in entry.diagnostics):
            return False
        if self.decision is not None and (
            entry.decision is None or entry.decision.value != self.decision
        ):
            return False
        if self.duplicates is not None and bool(entry.candidates) != self.duplicates:
            return False
        if self.outcome is not None:
            commit, revert = entry.commit_outcome or {}, entry.revert_outcome or {}
            names = {
                commit.get("code"),
                revert.get("code"),
                "written" if commit.get("version_after") else None,
                "restored" if revert.get("version_after") else None,
            }
            if self.outcome not in names:
                return False
        return True


async def list_items(
    session: AsyncSession,
    batch_id: UUID,
    *,
    offset: int,
    limit: int,
    where: ItemFilter,
    settings: Settings,
) -> ItemPage:
    """A page of items in ``seq`` order, with their units (§2.5)."""
    entries = await load_entries(session, batch_id)
    kept = [entry for entry in entries if where.keeps(entry)]
    page = kept[offset : offset + min(limit, ITEMS_PAGE_MAX)]
    resolved_to = resolution(entries, settings.base_uri)
    unit_of = units(entries, resolved_to, settings.base_uri)
    by_seq = {entry.seq: entry for entry in entries}
    await load_records(session, batch_id, by_seq, [entry.seq for entry in page])
    views = []
    for entry in page:
        unit = unit_of.get(entry.seq)
        if entry.commit_outcome is not None:
            unit = entry.commit_outcome.get("unit")
        views.append(entry.view(settings.base_uri, unit))
    return ItemPage(total=len(kept), items=views)


async def edited_update_targets(session: AsyncSession, batch_id: UUID) -> list[UUID]:
    """Update targets of the batch that have a draft with edits now (``active_drafts``)."""
    rows = await session.scalars(
        text(
            """
            SELECT d.record_id FROM crdt_drafts AS d
            JOIN edit_batch_items AS i ON i.record_id = d.record_id
            WHERE i.batch_id = :batch_id AND i.kind = 'update' AND d.last_update_id > 0
            ORDER BY d.record_id
            """
        ).bindparams(bindparam("batch_id", type_=Uuid)),
        {"batch_id": batch_id},
    )
    return list(rows)


# -- the diagnostics export --------------------------------------------------------------------

CSV_COLUMNS: Final = (
    "seq",
    "source",
    "kind",
    "record_id",
    "decision",
    "duplicate_of",
    "severity",
    "code",
    "path",
    "params_json",
    "outcome_code",
)

_FORMULA_STARTS: Final = frozenset("=+-@\t\r\n＝＋－＠")
"""First characters a spreadsheet may read as a formula (OWASP CSV injection), with the
full-width forms."""


def neutralize(value: str) -> str:
    """``value`` with ``'`` in front when a spreadsheet could read it as a formula."""
    return "'" + value if value and value[0] in _FORMULA_STARTS else value


def _json(value: Any) -> str:
    return orjson.dumps(value, option=orjson.OPT_SORT_KEYS).decode()


def diagnostics_csv(entries: Sequence[Entry]) -> str:
    """One row per diagnostic and per outcome (§3.10 item 58); every field neutralized."""
    out = io.StringIO()
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)

    def emit(entry: Entry, fields: Sequence[str]) -> None:
        base = [
            str(entry.seq),
            entry.source,
            entry.kind.value,
            "" if entry.record_id is None else str(entry.record_id),
            "" if entry.decision is None else entry.decision.value,
            entry.duplicate_of or "",
        ]
        writer.writerow([neutralize(value) for value in (*base, *fields)])

    for entry in entries:
        for diagnostic in entry.diagnostics:
            emit(
                entry,
                (
                    str(diagnostic.get("severity", "")),
                    str(diagnostic.get("code", "")),
                    str(diagnostic.get("path", "")),
                    _json(diagnostic.get("params", {})),
                    "",
                ),
            )
        for prefix, outcome in (("", entry.commit_outcome), ("revert:", entry.revert_outcome)):
            if outcome is None:
                continue
            code = outcome.get("code") or ("written" if not prefix else "restored")
            params = dict(outcome.get("params") or {})
            if outcome.get("version_after") is not None:
                params["version_after"] = outcome["version_after"]
            emit(entry, ("", "", "", _json(params), prefix + code))
    return out.getvalue()
