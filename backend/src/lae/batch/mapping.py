"""The CSV mapping of a batch import and the placement of cell values (Step 2.15, §2.7).

**The mapping** is YAML (or JSON, which is YAML)::

    class: HumanMadeObject
    columns:
      Title: title
      Materials: {slot: materials, separator: "|"}

It is read with the profiles' strict loader (``lae.profiles.validation._StrictLoader``, a
``SafeLoader`` refusing duplicate and non-string keys) after anchors and aliases have been
refused on the token stream (no billion laughs), at most ``MAPPING_MAX_BYTES``; then a Pydantic
model with ``extra="forbid"``; then against the class's UI Profile and the CSV's header. Every
failure is 422 ``LAE-IMPORT-003`` with ``reason``, ``path`` (dotted, in the mapping) and
``value``.

**Placement** writes each cell through ``lae.projection.ops`` on the document hydrated with
``lae.projection.hydrate``, then projects it back (``lae.projection.project``): a value is what
the editor's write path (``frontend/src/crdt/paths.ts`` mirrors ``ops``) would have written at
that slot path. A cell is split by the column's ``separator``, each part trimmed; an empty cell
places nothing. In an update, every slot that gets a non-empty cell first loses its current
values, then the cells' values are added (a column replaces the slot; an empty cell leaves it).
When a ``classification`` slot shares its path with another slot of the profile (Person's
``occupation``, ``nationality`` and ``gender`` are all ``classified_as``), the slot's values are
the entries its Value Set claims (``entity_labels.vocab_ids``), as the editor routes them; only
those are replaced.

A cell that cannot be placed adds ``LAE-IMPORT-011`` to the item (path: the slot's JSON Pointer)
and places nothing; the other cells are placed. A cell is only ever string content, a URI
checked as an absolute IRI, a number or an EDTF string: never a path, a key, the record's ``id``
or ``type`` (the ops refuse those, ``LAE-PROJ-007``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import yaml
from pycrdt import Doc
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import Text, any_, bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.profiles import ProfileSlot, UiProfile, load_profiles
from lae.api.records import RECORD_TYPES
from lae.batch import errors
from lae.batch.sources import ImportFormat, unstorable
from lae.db.models import EntityLabel, Record, RecordAlias, RecordStatus
from lae.ids import NODE_PATH
from lae.labels.derive import normalize_label
from lae.profiles.event_parts import EventPart, event_parts
from lae.profiles.validation import _StrictLoader
from lae.projection import ProjectionError, hydrate, ops, project
from lae.sparql import iri
from lae.validation import Diagnostic
from lae.validation.edtf import is_edtf
from lae.validation.rules import EDTF_TYPE

MAPPING_MAX_BYTES: Final = 64 * 1024
"""Largest mapping (YAML or JSON) accepted."""

ID_HEADER: Final = "id"
"""The reserved CSV header naming the record to update (§3.1 item 7)."""

CELL_VALUE_CHARS: Final = 200
"""Characters of a cell kept in ``LAE-IMPORT-011``'s ``value``."""

UNSUPPORTED_WIDGETS: Final = frozenset(
    {
        "event",
        "digital_object",
        "publication",
        "language",
        "provenance",
        "professional_activity",
        "exhibition",
        "typical_member",
    }
)
"""Widgets no CSV column fills (an exhibition's concept and set are records of their own; a
typical member of a set is a whole embedded description). A
single event slot's date, place and agents are slots of their own (``lae.profiles.event_parts``),
which a column can fill."""

_OPTIONS_BY_WIDGET: Final[Mapping[str, frozenset[str]]] = {
    "text": frozenset(),
    "wkt": frozenset(),
    "langtext": frozenset({"language", "classified_as"}),
    "statement": frozenset({"language", "classified_as"}),
    "identifier": frozenset({"classified_as"}),
    "classification": frozenset(),
    "entity_ref": frozenset({"type"}),
    "edtf": frozenset(),
    "dimension": frozenset({"classified_as", "unit"}),
    "production": frozenset({"classified_as", "type"}),
}
"""The options of §2.7 each widget takes, besides ``separator`` (``multiple`` slots only)."""

_SCHEME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")

_LEVEL0_DATE: Final = re.compile(r"^(-?)([0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?$")

CELL_MESSAGE: Final = "A CSV cell cannot be placed in its slot."

AGENT_CLASSES: Final = frozenset({"Person", "Group"})


def is_absolute_iri(value: str) -> bool:
    """An absolute IRI: a scheme, and no character an IRI cannot hold (``lae.sparql.iri``)."""
    if not _SCHEME.match(value):
        return False
    try:
        iri(value)
    except ValueError:
        return False
    return True


def is_absolute_uri(value: str) -> bool:
    """An absolute IRI that is not a node of a record (what a cell may point at)."""
    return is_absolute_iri(value) and NODE_PATH not in value


# -- the mapping -------------------------------------------------------------------------------


class ColumnSpec(BaseModel):
    """One column of the mapping in its long form (``{slot: …, …options}``)."""

    model_config = ConfigDict(extra="forbid")

    slot: str
    separator: str | None = Field(default=None, min_length=1, max_length=3)
    language: str | None = None
    """URI of the ``language`` of a ``Name`` / ``LinguisticObject``."""
    classified_as: list[str] | None = None
    """URIs on the node created (a production's role)."""
    type: str | None = None
    """Record class of an ``entity_ref`` (or ``production``) reference whose class is unknown."""
    unit: str | None = None
    """URI of a ``dimension``'s unit (required there)."""

    @field_validator("language", "unit")
    @classmethod
    def _uri(cls, value: str | None) -> str | None:
        if value is not None and not is_absolute_uri(value):
            raise ValueError("not an absolute URI")
        return value

    @field_validator("classified_as")
    @classmethod
    def _uris(cls, value: list[str] | None) -> list[str] | None:
        for item in value or ():
            if not is_absolute_uri(item):
                raise ValueError("not an absolute URI")
        return value

    @field_validator("type")
    @classmethod
    def _record_class(cls, value: str | None) -> str | None:
        if value is not None and value not in RECORD_TYPES:
            raise ValueError("not a record class")
        return value


class CsvMapping(BaseModel):
    """A CSV mapping: the record class and, per CSV header, a slot of its UI Profile."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    record_class: str = Field(alias="class")
    columns: dict[str, str | ColumnSpec] = Field(min_length=1)

    def spec(self, header: str) -> ColumnSpec:
        found = self.columns[header]
        return ColumnSpec(slot=found) if isinstance(found, str) else found


def _refuse_aliases(raw: str) -> None:
    """Refuse anchors and aliases before anything is constructed (a billion-laughs document)."""
    try:
        for token in yaml.scan(raw, Loader=_StrictLoader):
            if isinstance(token, yaml.AnchorToken | yaml.AliasToken):
                raise errors.bad_mapping("alias", "", token.value[:CELL_VALUE_CHARS])
    except yaml.YAMLError as error:
        raise errors.bad_mapping("yaml", "", str(error)[:CELL_VALUE_CHARS]) from None


def _dotted(location: Iterable[int | str]) -> str:
    return ".".join(str(part) for part in location)


def load_mapping(raw: bytes) -> CsvMapping:
    """Parse and validate a mapping's shape (``LAE-IMPORT-003``; profile checks are separate)."""
    if len(raw) > MAPPING_MAX_BYTES:
        raise errors.bad_mapping("too_large", "", MAPPING_MAX_BYTES)
    try:
        source = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise errors.bad_mapping("yaml", "", "not UTF-8") from None
    _refuse_aliases(source)
    try:
        loaded = yaml.load(source, Loader=_StrictLoader)  # noqa: S506  (a SafeLoader)
    except yaml.YAMLError as error:
        raise errors.bad_mapping("yaml", "", str(error)[:CELL_VALUE_CHARS]) from None
    except RecursionError:  # PyYAML composes recursively: 64 KiB of "[" is deep enough
        raise errors.bad_mapping("yaml", "", "nested too deeply") from None
    if unstorable(loaded) is not None:  # "\0" in a quoted scalar: the mapping is stored as jsonb
        raise errors.bad_mapping("yaml", "", "a character or number that cannot be stored")
    try:
        return CsvMapping.model_validate(loaded)
    except ValidationError as error:
        first = error.errors()[0]
        value = first.get("input")
        shown = value if isinstance(value, str | int | float | bool) or value is None else None
        raise errors.bad_mapping("shape", _dotted(first["loc"]), shown) from None


@dataclass(frozen=True, slots=True)
class MappedColumn:
    """A CSV column bound to a profile slot."""

    header: str
    index: int
    slot: ProfileSlot
    spec: ColumnSpec
    shared_path: bool
    """Another slot of the profile has the same path (§ module docstring)."""

    @property
    def pointer(self) -> str:
        """The slot's path as a JSON Pointer (class filters dropped)."""
        return slot_pointer(self.slot.path)


@dataclass(frozen=True, slots=True)
class ResolvedMapping:
    """A mapping checked against its profile and the CSV header."""

    mapping: CsvMapping
    profile: UiProfile
    columns: tuple[MappedColumn, ...]
    id_index: int | None
    unmapped: tuple[str, ...]


def slot_pointer(path: str) -> str:
    """``produced_by.timespan`` → ``/produced_by/timespan``; ``identified_by[Name]`` →
    ``/identified_by``."""
    parts = [part.split("[", 1)[0] for part in path.split(".")]
    return "/" + "/".join(part.replace("~", "~0").replace("/", "~1") for part in parts)


def _part_slot(slot: ProfileSlot, part: EventPart) -> ProfileSlot:
    return ProfileSlot(
        id=part.id,
        label={language: f"{text} ({part.field})" for language, text in slot.label.items()},
        path=part.path,
        widget="edtf" if part.widget == "edtf" else "entity_ref",
        allowed_classes=None if part.allowed_classes is None else list(part.allowed_classes),
        multiple=part.multiple,
        required=False,
        advanced=slot.advanced,
    )


def _profile_slots(profile: UiProfile) -> dict[str, ProfileSlot]:
    """The profile's slots by id, with the date, place and agents of its single event slots."""
    slots: dict[str, ProfileSlot] = {}
    for section in profile.sections:
        for slot in section.slots:
            slots[slot.id] = slot
            for part in event_parts(slot.id, slot.path, slot.widget, slot.multiple):
                slots[part.id] = _part_slot(slot, part)
    return slots


def resolve_mapping(mapping: CsvMapping, headers: Sequence[str]) -> ResolvedMapping:
    """Check ``mapping`` against its class's profile and ``headers`` (``LAE-IMPORT-003``)."""
    profile = load_profiles().get(mapping.record_class)
    if profile is None or mapping.record_class not in RECORD_TYPES:
        raise errors.bad_mapping("unknown_class", "class", mapping.record_class)
    slots = _profile_slots(profile)
    paths: dict[str, int] = {}
    for slot in slots.values():
        paths[slot.path] = paths.get(slot.path, 0) + 1
    positions = {header: index for index, header in enumerate(headers)}
    columns: list[MappedColumn] = []
    used: dict[str, str] = {}
    for header in mapping.columns:
        where = f"columns.{header}"
        if header == ID_HEADER:
            raise errors.bad_mapping("id_mapped", where, header)
        spec = mapping.spec(header)
        found = slots.get(spec.slot)
        if found is None:
            raise errors.bad_mapping("unknown_slot", where, spec.slot)
        slot = found
        if slot.widget in UNSUPPORTED_WIDGETS:
            raise errors.bad_mapping("unsupported_widget", where, slot.widget)
        allowed = _OPTIONS_BY_WIDGET[slot.widget]
        for option in ("language", "classified_as", "type", "unit"):
            if getattr(spec, option) is not None and option not in allowed:
                raise errors.bad_mapping("option_not_allowed", f"{where}.{option}", option)
        if spec.separator is not None and not slot.multiple:
            raise errors.bad_mapping("separator_on_single", f"{where}.separator", spec.separator)
        if slot.widget == "dimension" and spec.unit is None:
            raise errors.bad_mapping("shape", f"{where}.unit", None)
        if slot.id in used and not slot.multiple:
            raise errors.bad_mapping("slot_twice", where, slot.id)
        used[slot.id] = header
        if header not in positions:
            raise errors.bad_mapping("unknown_header", where, header)
        columns.append(
            MappedColumn(header, positions[header], slot, spec, shared_path=paths[slot.path] > 1)
        )
    unmapped = tuple(h for h in headers if h != ID_HEADER and h not in mapping.columns)
    return ResolvedMapping(mapping, profile, tuple(columns), positions.get(ID_HEADER), unmapped)


# -- EDTF level 0 ------------------------------------------------------------------------------


def _leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


_DAYS: Final = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _month_days(year: int, month: int) -> int:
    return 29 if month == 2 and _leap(year) else _DAYS[month - 1]


def _instant(year: int, month: int, day: int, end: bool) -> str:
    sign = "-" if year < 0 else ""
    clock = "23:59:59" if end else "00:00:00"
    return f"{sign}{abs(year):04d}-{month:02d}-{day:02d}T{clock}Z"


def _date_bounds(text: str) -> tuple[str, str] | None:
    """Bounds of one level 0 date (``YYYY``, ``YYYY-MM``, ``YYYY-MM-DD``, signed years)."""
    match = _LEVEL0_DATE.match(text)
    if match is None:
        return None
    sign, year_text, month_text, day_text = match.groups()
    year = -int(year_text) if sign else int(year_text)
    if sign and year == 0:
        return None
    if month_text is None:
        return _instant(year, 1, 1, False), _instant(year, 12, 31, True)
    month = int(month_text)
    if not 1 <= month <= 12:
        return None
    if day_text is None:
        last = _month_days(year, month)
        return _instant(year, month, 1, False), _instant(year, month, last, True)
    day = int(day_text)
    if not 1 <= day <= _month_days(year, month):
        return None
    return _instant(year, month, day, False), _instant(year, month, day, True)


def edtf_level0_bounds(text: str) -> tuple[str, str] | str:
    """``(begin_of_the_begin, end_of_the_end)`` of an EDTF level 0 string, as the editor's
    ``parseEdtf`` (``frontend/src/widgets/edtfBounds.ts``) gives them; else the reason
    (``edtf_unsupported``: valid EDTF beyond level 0; ``edtf_syntax``: not EDTF)."""
    first, slash, second = text.partition("/")
    if slash:
        start, end = _date_bounds(first), _date_bounds(second)
        if start is not None and end is not None:
            # edtf.js refuses an interval whose end does not start after its start begins
            # (``Interval``: ``upper <= lower`` compares the two dates' first instants).
            if _year_key(start[0]) < _year_key(end[0]):
                return start[0], end[1]
            return "edtf_syntax"
    else:
        bounds = _date_bounds(text)
        if bounds is not None:
            return bounds
    return "edtf_unsupported" if is_edtf(text) else "edtf_syntax"


def _year_key(instant: str) -> tuple[int, str]:
    """Sortable form of an instant with a signed year."""
    negative = instant.startswith("-")
    year_text, rest = instant.lstrip("-").split("-", 1)
    year = -int(year_text) if negative else int(year_text)
    return year, rest


# -- what placement needs from the database ----------------------------------------------------


@dataclass(slots=True)
class CellFacts:
    """Database facts the cells need, read before placement (placement itself is pure)."""

    types: dict[str, str] = field(default_factory=dict)
    """URI → record class: ``entity_labels.type``, or the record's ``type`` for a local URI."""
    local_ok: set[str] = field(default_factory=set)
    """Local-form URIs (and aliases) of active, published records."""
    terms: dict[tuple[str, str], list[tuple[str, str]]] = field(default_factory=dict)
    """``(value set, normalized label)`` → ``[(uri, type)]`` of the members whose default label
    equals it, ignoring case (``lower`` on both sides, in the database)."""
    vocab_ids: dict[str, set[str]] = field(default_factory=dict)
    """URI → the Value Sets it is a member of (shared-path classification slots)."""


_ACTIVE_LOCAL: Final = select(Record.uri, Record.type).where(
    Record.uri == any_(bindparam("uris", type_=ARRAY(Text))),
    Record.status == RecordStatus.ACTIVE,
    Record.version >= 1,
)

_ACTIVE_ALIASES: Final = (
    select(RecordAlias.alias_uri, Record.type)
    .join(Record, Record.id == RecordAlias.record_id)
    .where(
        RecordAlias.alias_uri == any_(bindparam("uris", type_=ARRAY(Text))),
        Record.status == RecordStatus.ACTIVE,
        Record.version >= 1,
    )
)

_TERMS: Final = text(
    """
    SELECT q.vid, q.label, e.uri, e.type
    FROM unnest(CAST(:vids AS text[]), CAST(:labels AS text[])) AS q(vid, label)
    JOIN entity_labels AS e
      ON e.vocab_ids @> ARRAY[q.vid] AND lower(e.default_label) = lower(q.label)
    WHERE e.status = 'published'
    ORDER BY e.uri
    """
)


def _cell_values(cell: str, spec: ColumnSpec) -> list[str]:
    stripped = cell.strip()
    if not stripped:
        return []
    if spec.separator is None:
        return [stripped]
    return [part.strip() for part in stripped.split(spec.separator) if part.strip()]


async def load_cell_facts(
    session: AsyncSession,
    columns: Sequence[MappedColumn],
    rows: Iterable[Sequence[str]],
    *,
    base_uri: str,
    current_ids: Iterable[str] = (),
) -> CellFacts:
    """Read what ``place_cells`` needs for ``rows`` (no lock, nothing written)."""
    facts = CellFacts()
    uris: set[str] = set()
    labels: set[tuple[str, str]] = set()
    for cells in rows:
        for column in columns:
            if column.index >= len(cells):
                continue
            for value in _cell_values(cells[column.index], column.spec):
                if is_absolute_uri(value):
                    uris.add(value)
                elif column.slot.widget == "classification" and column.slot.value_set:
                    labels.add((column.slot.value_set, normalize_label(value)))
    found = sorted(uris)
    for start in range(0, len(found), 1000):
        part = found[start : start + 1000]
        rows_found = await session.execute(
            select(EntityLabel.uri, EntityLabel.type).where(EntityLabel.uri.in_(part))
        )
        facts.types.update({uri: kind for uri, kind in rows_found})
        local = [uri for uri in part if uri.startswith(base_uri)]
        candidates = local + [uri for uri in part if not uri.startswith(base_uri)]
        for statement in (_ACTIVE_LOCAL, _ACTIVE_ALIASES):
            for uri, kind in await session.execute(statement, {"uris": candidates}):
                facts.local_ok.add(uri)
                facts.types.setdefault(uri, kind)
    pairs = sorted(labels)
    for start in range(0, len(pairs), 1000):
        chunk = pairs[start : start + 1000]
        result = await session.execute(
            _TERMS, {"vids": [vid for vid, _ in chunk], "labels": [label for _, label in chunk]}
        )
        for vid, label, uri, kind in result:
            facts.terms.setdefault((vid, label), []).append((uri, kind))
    wanted = sorted(set(current_ids))
    for start in range(0, len(wanted), 1000):
        part = wanted[start : start + 1000]
        result = await session.execute(
            select(EntityLabel.uri, EntityLabel.vocab_ids).where(EntityLabel.uri.in_(part))
        )
        facts.vocab_ids.update({uri: set(ids) for uri, ids in result})
    return facts


# -- placement ---------------------------------------------------------------------------------


class _Unplaceable(Exception):  # noqa: N818  (control flow: the reason of LAE-IMPORT-011)
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def cell_diagnostic(column: MappedColumn, value: str, reason: str) -> Diagnostic:
    """``LAE-IMPORT-011`` for one cell."""
    return Diagnostic(
        code=errors.ITEM_CELL,
        path=column.pointer,
        severity="violation",
        params={
            "column": column.header,
            "slot": column.slot.id,
            "value": value[:CELL_VALUE_CHARS],
            "reason": reason,
        },
        message_en=CELL_MESSAGE,
    )


def _references(ids: Iterable[str], kind: str) -> list[dict[str, Any]]:
    return [{"id": uri, "type": kind} for uri in ids]


def _activity_class(path: str) -> str:
    """``Creation`` for a ``created_by`` activity, else ``Production`` (``production.ts``)."""
    last = path.split(".")[-1].split("[", 1)[0]
    return "Creation" if last == "created_by" else "Production"


def _node_class(path: str) -> str | None:
    """The class filter of a path's last segment (``identified_by[Name]`` → ``Name``)."""
    last = path.split(".")[-1]
    if "[" in last:
        return last.split("[", 1)[1].rstrip("]")
    return None


@dataclass(frozen=True, slots=True)
class _Placer:
    doc: Doc[Any]
    facts: CellFacts
    base_uri: str

    def _uri(self, value: str) -> str:
        if not is_absolute_uri(value):
            raise _Unplaceable("not_uri")
        if value.startswith(self.base_uri) and value not in self.facts.local_ok:
            raise _Unplaceable("unknown_record")
        return value

    def _entity_type(self, uri: str, column: MappedColumn) -> str:
        known = self.facts.types.get(uri)
        if known is not None:
            return known
        allowed = column.slot.allowed_classes or []
        if len(allowed) == 1:
            return allowed[0]
        if column.spec.type is not None:
            return column.spec.type
        raise _Unplaceable("unknown_type")

    def place(self, column: MappedColumn, value: str) -> None:
        slot, spec, path = column.slot, column.spec, column.slot.path
        widget = slot.widget
        if widget in ("text", "wkt"):
            ops.set_scalar(self.doc, path, value)
        elif widget in ("langtext", "statement", "identifier"):
            node: dict[str, Any] = {"content": value}
            kind = _node_class(path) or ("Identifier" if widget == "identifier" else None)
            if kind is not None:
                node["type"] = kind
            if spec.language is not None:
                node["language"] = _references([spec.language], "Language")
            if spec.classified_as:
                node["classified_as"] = _references(spec.classified_as, "Type")
            ops.add_node(self.doc, path, node)
        elif widget == "classification":
            uri, kind = self._term(column, value)
            ops.add_reference(self.doc, path, uri, kind)
        elif widget == "entity_ref":
            uri = self._uri(value)
            kind = self._entity_type(uri, column)
            if slot.multiple or ops.list_entries(self.doc, path):
                ops.add_reference(self.doc, path, uri, kind)
            else:
                ops.set_object(self.doc, path, {"id": uri, "type": kind})
        elif widget == "edtf":
            bounds = edtf_level0_bounds(value)
            if isinstance(bounds, str):
                raise _Unplaceable(bounds)
            ops.set_object(
                self.doc,
                path,
                {
                    "type": "TimeSpan",
                    "begin_of_the_begin": bounds[0],
                    "end_of_the_end": bounds[1],
                    "identified_by": [
                        {
                            "type": "Name",
                            "content": value,
                            "classified_as": [{"id": EDTF_TYPE, "type": "Type"}],
                        }
                    ],
                },
            )
        elif widget == "dimension":
            number = _number(value)
            dimension: dict[str, Any] = {"type": "Dimension", "value": number}
            assert spec.unit is not None  # resolve_mapping requires it
            dimension["unit"] = {"id": spec.unit, "type": "MeasurementUnit"}
            if spec.classified_as:
                dimension["classified_as"] = _references(spec.classified_as, "Type")
            ops.add_node(self.doc, path, dimension)
        elif widget == "production":
            uri = self._uri(value)
            kind = self.facts.types.get(uri) or spec.type
            if kind not in AGENT_CLASSES:
                raise _Unplaceable("unknown_type")
            activity = _activity_class(path)
            part: dict[str, Any] = {
                "type": activity,
                "carried_out_by": [{"id": uri, "type": kind}],
            }
            if spec.classified_as:
                part["classified_as"] = _references(spec.classified_as, "Type")
            ops.add_node(self.doc, f"{path}.part", part)
        else:  # pragma: no cover - refused by resolve_mapping
            raise _Unplaceable("projection")

    def _term(self, column: MappedColumn, value: str) -> tuple[str, str]:
        if is_absolute_uri(value):
            return value, self.facts.types.get(value, "Type")
        value_set = column.slot.value_set
        if value_set is None:
            raise _Unplaceable("unknown_term")
        members = sorted(set(self.facts.terms.get((value_set, normalize_label(value)), [])))
        if not members:
            raise _Unplaceable("unknown_term")
        if len(members) > 1:
            raise _Unplaceable("ambiguous_term")
        return members[0]

    def clear(self, column: MappedColumn) -> None:
        """Remove what the slot holds (an update, before its cells are added)."""
        slot, path = column.slot, column.slot.path
        if slot.widget in ("text", "wkt", "edtf"):
            ops.remove_value(self.doc, path)
            return
        if slot.widget == "production":
            for key, _ in ops.list_entries(self.doc, f"{path}.part"):
                ops.remove_entry(self.doc, f"{path}.part", key)
            if ops.list_entries(self.doc, f"{path}.carried_out_by"):
                for key, _ in ops.list_entries(self.doc, f"{path}.carried_out_by"):
                    ops.remove_entry(self.doc, f"{path}.carried_out_by", key)
            else:
                ops.remove_value(self.doc, f"{path}.carried_out_by")
            return
        entries = ops.list_entries(self.doc, path)
        if not entries:
            ops.remove_value(self.doc, path)
            return
        for key, entry in entries:
            if column.shared_path and slot.value_set is not None:
                target = entry.get("id")
                if not isinstance(target, str) or slot.value_set not in self.facts.vocab_ids.get(
                    target, set()
                ):
                    continue
            ops.remove_entry(self.doc, path, key)


def _number(value: str) -> int | float:
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise _Unplaceable("not_number") from None
    if not number.is_finite():
        raise _Unplaceable("not_number")
    if number == number.to_integral_value() and "." not in value and "e" not in value.lower():
        return int(number)
    return float(number)


def place_cells(
    document: dict[str, Any],
    uri: str,
    columns: Sequence[MappedColumn],
    cells: Sequence[str],
    facts: CellFacts,
    *,
    update: bool,
    base_uri: str,
) -> tuple[dict[str, Any], list[Diagnostic]]:
    """``document`` with the row's cells placed (module docstring), and its ``LAE-IMPORT-011``s.

    Raises ``ProjectionError`` only if ``document`` itself cannot be hydrated.
    """
    doc = hydrate(document, uri)
    placer = _Placer(doc, facts, base_uri)
    found: list[Diagnostic] = []
    values = [(column, _cell_values(cells[column.index], column.spec)) for column in columns]
    if update:
        cleared: set[str] = set()
        for column, parts in values:
            if parts and column.slot.id not in cleared:
                cleared.add(column.slot.id)
                try:
                    placer.clear(column)
                except ProjectionError:
                    found.append(cell_diagnostic(column, cells[column.index], "projection"))
    for column, parts in values:
        for part in parts:
            try:
                placer.place(column, part)
            except _Unplaceable as unplaceable:
                found.append(cell_diagnostic(column, part, unplaceable.reason))
            except ProjectionError:
                found.append(cell_diagnostic(column, part, "projection"))
    return project(doc), found


# -- the summary of an import (here so that lae.batch.service can name it) --------------------


class ImportSummary(BaseModel):
    """What ``GET /api/batches/{id}`` says about an import (SQL aggregates over its items)."""

    format: ImportFormat
    source_name: str
    source_sha256: str
    source_bytes: int
    mapping: CsvMapping | None
    items: int
    by_kind: dict[str, int]
    by_decision: dict[str, int]
    by_severity: dict[str, int]
    """Items whose worst diagnostic is ``violation`` / ``warning`` / ``info`` / ``none``."""
    by_code: dict[str, int]
    """Items per diagnostic code."""
    duplicates: int
    """Items with duplicate candidates."""
    unmapped_headers: list[str]
    """CSV headers neither mapped nor ``id``."""
