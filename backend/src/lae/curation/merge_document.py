"""The merged document of a merge: the target's next data (Phase 2 Step 2.6; contract 2.6 §2.2).

A pure function (no I/O): ``merge_documents(source, target, field_plan, ...)`` combines the
published data of the source ``A`` and of the target ``B`` into ``B``'s next version. Steps, in
this order:

- **M1. Properties and choices.** The properties are the top-level keys of either document
  except ``@context``, ``id``, ``type`` and ``_label``. The default is ``both`` for a key in both
  documents, otherwise the side that has it (``default_field_plan``). ``field_plan`` overrides
  per key; a key in neither document, or a value that is not a ``FieldChoice``, raises
  ``FieldPlanError`` (422 ``LAE-MERGE-015``, ``reason = "field_plan"``).
- **M2. Values.** ``target``: the target's value (absent if the target has none); ``source``:
  the source's; ``both``: the per-class rules below, with the target as LUX's ``rec``, so its
  scalars win; lists keep the target's items first, then the source's items that are not
  already there.
- **M3. Root.** ``@context``, ``id`` and ``type`` are the target's.
- **M4. Node IRIs.** Every ``id`` that is an internal node IRI of the source is replaced by
  ``mint()``, the same new IRI for every occurrence of one old IRI, so references between the
  source's own nodes survive. Nothing of the source's ``/node/`` namespace remains.
- **M5. References to the source** (its URI or an alias) get the target's URI and lose ``_label``.
- **M6. ``equivalent``** loses entries naming the target and gains ``{"id": <source URI>,
  "type", "_label": <source label>}`` once, whatever the field plan says for ``equivalent``.
- **M7.** ``self_references``: the JSON Pointers, in document order, of references to the target.
  They are reported, not removed.
- **M8.** The root ``_label`` is derived as a room's snapshot derives it (ADR-0036); without a
  usable name the target's ``_label`` stays, as it would in a room.

**The ``both`` rules** are vendored from LUX (below), adapted as the contract says: no
``configs``, ``idmap`` or sources, no LUX-specific name handling (primary / alternate / sort
name types and their re-classification) and no LC type handling (``merge_type``'s
``created_by.influenced_by``). What is kept:

- ``merge_common``: a property only the source has is copied; otherwise the values are merged
  per property. Names and identifiers in ``identified_by`` are the same when their ``type`` and
  their stripped, case-folded ``content`` are; the target's then gains the source's
  ``classified_as`` and ``language`` entries it lacks. Statements (``referred_to_by``) are the
  same when their stripped ``content`` is. Embedded events of the same class (``produced_by``,
  ``born``, ``created_by``, ...) are merged recursively, the target's node keeping its ``id``.
- ``merge_activity``'s timespan rule: of two timespans the narrower one (``end_of_the_end`` minus
  ``begin_of_the_begin``) is kept, the target's on a tie or when either cannot be read.
- The ``dimension`` rule of the per-class functions: two dimensions are the same when their
  unit, value and first classification are.
- Every other list: an item is the same as another when both are references with the same
  ``id`` (an ``id`` that is not an internal node IRI of either record); otherwise when their
  canonical JSON is equal once internal node IRIs are left out (two embedded nodes are never
  compared by their node IRIs, which always differ between two records).
- Every other pair of values: the target's.
"""

# Vendored from lux/data-pipeline/lux_pipeline/process/merger.py
# @ 13f7f4e65b37e43e961244d81d5630939b9d338b
# (RecordMerger.merge_common, merge_activity's timespan choice and the per-class dimension
# rule; adapted as the module docstring says. LUX is not modified.)

from __future__ import annotations

import copy
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

from lae.ids import is_internal_node_iri
from lae.labels.derive import with_derived_label
from lae.labels.refs import iter_reference_pointers, rewrite_references
from lae.projection import canonical_json
from lae.vocab.equivalents import Equivalents

ROOT_KEYS: Final = ("@context", "id", "type", "_label")
"""Top-level keys that are not properties of the field plan."""

EQUIVALENT: Final = "equivalent"
LABEL: Final = "_label"

EVENT_KEYS: Final = frozenset(
    {
        "born",
        "died",
        "formed_by",
        "dissolved_by",
        "produced_by",
        "destroyed_by",
        "created_by",
        "removed_by",
        "encountered_by",
        "used_for",
        "carried_out",
        "timespan",
    }
)
"""Properties whose value is one embedded event (merged recursively when both have one)."""


class FieldChoice(StrEnum):
    """Which side's value of one property the merged document takes."""

    SOURCE = "source"
    TARGET = "target"
    BOTH = "both"


class FieldPlanError(ValueError):
    """The field plan names a property of neither document, or a choice that is not one."""

    def __init__(self, prop: str) -> None:
        super().__init__(prop)
        self.property = prop


@dataclass(frozen=True, slots=True)
class MergedDocument:
    """The target's next data and the pointers of its references to itself."""

    data: dict[str, Any]
    self_references: tuple[str, ...]


def _properties(source: Mapping[str, Any], target: Mapping[str, Any]) -> list[str]:
    """M1: the properties, the target's in its order, then the source's others."""
    keys = [key for key in target if key not in ROOT_KEYS]
    keys += [key for key in source if key not in ROOT_KEYS and key not in target]
    return keys


def default_field_plan(
    source: Mapping[str, Any], target: Mapping[str, Any]
) -> dict[str, FieldChoice]:
    """M1: ``both`` for a property of both documents, otherwise the side that has it."""
    plan: dict[str, FieldChoice] = {}
    for key in _properties(source, target):
        if key in source and key in target:
            plan[key] = FieldChoice.BOTH
        else:
            plan[key] = FieldChoice.TARGET if key in target else FieldChoice.SOURCE
    return plan


def effective_field_plan(
    source: Mapping[str, Any], target: Mapping[str, Any], field_plan: Mapping[str, Any] | None
) -> dict[str, FieldChoice]:
    """M1: the default plan with ``field_plan``'s choices; raises ``FieldPlanError``."""
    plan = default_field_plan(source, target)
    for key, choice in (field_plan or {}).items():
        if key not in plan:
            raise FieldPlanError(str(key))
        try:
            plan[key] = FieldChoice(choice)
        except ValueError as error:
            raise FieldPlanError(str(key)) from error
    return plan


# -- the vendored rules (M2, "both") -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Records:
    source_uri: str
    target_uri: str

    def is_node(self, value: Any) -> bool:
        """An internal node IRI of either record."""
        return is_internal_node_iri(value, self.source_uri) or is_internal_node_iri(
            value, self.target_uri
        )

    def without_node_ids(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: self.without_node_ids(item)
                for key, item in value.items()
                if not (key == "id" and self.is_node(item))
            }
        if isinstance(value, list):
            return [self.without_node_ids(item) for item in value]
        return value

    def same_key(self, item: Any) -> tuple[str, Any]:
        """The generic identity of a list item (module docstring)."""
        if isinstance(item, dict):
            item_id = item.get("id")
            if isinstance(item_id, str) and not self.is_node(item_id):
                return ("id", item_id)
        return ("json", canonical_json(self.without_node_ids(item)))


def _content_key(item: Any, *, fold: bool) -> str | None:
    if isinstance(item, dict) and isinstance(item.get("content"), str):
        content: str = item["content"].strip()
        if content:
            return content.lower() if fold else content
    return None


def _append_new(
    rec: list[Any], merge: list[Any], key: Callable[[Any], Any], same: Callable[[Any, Any], None]
) -> list[Any]:
    """``rec`` then the items of ``merge`` whose key is not there yet; ``same(rec_item,
    merge_item)`` is called for each item of ``merge`` that matched one of ``rec``."""
    seen: dict[Any, Any] = {}
    for item in rec:
        seen.setdefault(key(item), item)
    for item in merge:
        found = key(item)
        if found in seen:
            same(seen[found], item)
        else:
            rec.append(item)
            seen[found] = item
    return rec


def _ignore(_rec: Any, _merge: Any) -> None:
    return None


def _merge_identified_by(rec: list[Any], merge: list[Any], records: _Records) -> list[Any]:
    """Names and identifiers by type and folded content; the target's gains classifications
    and languages (LUX ``merge_common``, without its primary / alternate name handling)."""

    def key(item: Any) -> Any:
        content = _content_key(item, fold=True)
        if content is None:
            return records.same_key(item)
        return ("content", item.get("type"), content)

    def same(main: Any, other: Any) -> None:
        if not (isinstance(main, dict) and isinstance(other, dict)):
            return
        for prop in ("classified_as", "language"):
            theirs = other.get(prop)
            if not isinstance(theirs, list):
                continue
            mine = main.get(prop)
            if not isinstance(mine, list):
                main[prop] = theirs
            else:
                main[prop] = _append_new(mine, theirs, records.same_key, _ignore)

    return _append_new(rec, merge, key, same)


def _merge_referred_to_by(rec: list[Any], merge: list[Any], records: _Records) -> list[Any]:
    """Statements by stripped content, anything else by the generic identity."""

    def key(item: Any) -> Any:
        content = _content_key(item, fold=False)
        return records.same_key(item) if content is None else ("content", content)

    return _append_new(rec, merge, key, _ignore)


def _dimension_key(item: Any, records: _Records) -> Any:
    """LUX: dimensions are the same when unit, value and first classification are."""
    try:
        return ("dimension", item["unit"]["id"], item["value"], item["classified_as"][0]["id"])
    except (KeyError, IndexError, TypeError):
        return records.same_key(item)


def _span(timespan: Any) -> float | None:
    """Seconds between ``begin_of_the_begin`` and ``end_of_the_end``; ``None`` if unreadable."""
    if not isinstance(timespan, dict):
        return None
    try:
        begin = datetime.fromisoformat(str(timespan["begin_of_the_begin"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(timespan["end_of_the_end"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    return (end - begin).total_seconds()


def _pick_timespan(rec: Any, merge: Any) -> Any:
    """LUX ``merge_activity``: the narrower timespan; the target's on a tie or a doubt."""
    mine, theirs = _span(rec), _span(merge)
    if mine is not None and theirs is not None and theirs < mine:
        return merge
    return rec


def _is_embedded(value: Any, records: _Records) -> bool:
    if not isinstance(value, dict):
        return False
    value_id = value.get("id")
    return value_id is None or records.is_node(value_id)


def _merge_list(prop: str, rec: list[Any], merge: list[Any], records: _Records) -> list[Any]:
    if prop == "identified_by":
        return _merge_identified_by(rec, merge, records)
    if prop == "referred_to_by":
        return _merge_referred_to_by(rec, merge, records)
    if prop == "dimension":
        return _append_new(rec, merge, lambda item: _dimension_key(item, records), _ignore)
    return _append_new(rec, merge, records.same_key, _ignore)


def _merge_value(prop: str, rec: Any, merge: Any, records: _Records) -> Any:
    """The merged value of one property both sides have (``rec`` is the target's)."""
    if isinstance(rec, list) and isinstance(merge, list):
        return _merge_list(prop, rec, merge, records)
    if prop == "timespan":
        return _pick_timespan(rec, merge)
    if (
        prop in EVENT_KEYS
        and _is_embedded(rec, records)
        and _is_embedded(merge, records)
        and rec.get("type") == merge.get("type")
    ):
        merge_common(rec, merge, records)
        return rec
    return rec


def merge_common(rec: dict[str, Any], merge: Mapping[str, Any], records: _Records) -> None:
    """LUX ``merge_common``: ``rec`` (the target's node) gains what ``merge`` has (in place)."""
    for prop, value in merge.items():
        if prop in ("id", "type", "@context"):
            continue
        if prop not in rec:
            rec[prop] = value
        else:
            rec[prop] = _merge_value(prop, rec[prop], value, records)


# -- the merged document -----------------------------------------------------------------------


def _remint(value: Any, source_uri: str, mint: Callable[[], str], minted: dict[str, str]) -> Any:
    """M4: every ``id`` that is an internal node IRI of the source gets a minted one."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key == "@context":
                out[key] = item
            elif key == "id" and is_internal_node_iri(item, source_uri):
                if item not in minted:
                    minted[item] = mint()
                out[key] = minted[item]
            else:
                out[key] = _remint(item, source_uri, mint, minted)
        return out
    if isinstance(value, list):
        return [_remint(item, source_uri, mint, minted) for item in value]
    return value


def _equivalent(
    data: dict[str, Any], source_uri: str, target_uri: str, label: str | None
) -> list[Any]:
    """M6: ``equivalent`` without the target, with the source once."""
    current = data.get(EQUIVALENT)
    entries: list[Any] = current if isinstance(current, list) else []
    if isinstance(current, dict):
        entries = [current]
    kept = [
        entry
        for entry in entries
        if not (isinstance(entry, dict) and entry.get("id") == target_uri)
    ]
    if not any(isinstance(entry, dict) and entry.get("id") == source_uri for entry in kept):
        entry: dict[str, Any] = {"id": source_uri, "type": data.get("type")}
        if label is not None:
            entry[LABEL] = label
        kept.append(entry)
    return kept


def merge_documents(
    source: Mapping[str, Any],
    target: Mapping[str, Any],
    field_plan: Mapping[str, Any] | None,
    *,
    source_uri: str,
    target_uri: str,
    source_aliases: Collection[str],
    source_label: str | None,
    label_language: str,
    known: Equivalents,
    mint: Callable[[], str],
) -> MergedDocument:
    """Return the merged document (steps M1-M8 of the module docstring).

    ``known`` is what the concept records here state (``lae.vocab.recognised``), for the label.
    ``mint`` is ``lambda: node_iri(target_uri)`` in production. Neither input is modified.
    Raises ``FieldPlanError``.
    """
    plan = effective_field_plan(source, target, field_plan)  # M1
    records = _Records(source_uri, target_uri)
    mine, theirs = copy.deepcopy(dict(target)), copy.deepcopy(dict(source))
    body: dict[str, Any] = {}
    for prop, choice in plan.items():  # M2
        if choice is FieldChoice.TARGET:
            if prop in mine:
                body[prop] = mine[prop]
        elif choice is FieldChoice.SOURCE:
            if prop in theirs:
                body[prop] = theirs[prop]
        elif prop in mine and prop in theirs:
            body[prop] = _merge_value(prop, mine[prop], theirs[prop], records)
        else:
            body[prop] = mine[prop] if prop in mine else theirs[prop]
    # M3; the target's _label too, which M8 replaces whenever a name gives one (as a room does).
    root = {key: target[key] for key in ROOT_KEYS if key in target}
    data: dict[str, Any] = {**copy.deepcopy(root), **body}
    data = _remint(data, source_uri, mint, {})  # M4

    source_ids = {source_uri, *source_aliases}

    def to_target(reference: dict[str, Any]) -> dict[str, Any]:  # M5
        if reference["id"] in source_ids:
            reference["id"] = target_uri
            reference.pop(LABEL, None)
        return reference

    data = rewrite_references(data, to_target)
    data[EQUIVALENT] = _equivalent(data, source_uri, target_uri, source_label)  # M6
    self_references = tuple(  # M7
        pointer
        for pointer, reference in iter_reference_pointers(data)
        if reference["id"] == target_uri
    )
    return MergedDocument(with_derived_label(data, label_language, known), self_references)  # M8
