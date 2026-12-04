"""Generate the SHACL shapes in ``profiles/shapes`` from the JSON Schema and the ontology.

Issue #217 (owner decision B4); ADR-0053. ``scripts/generate_shapes.py`` runs ``generate`` and
writes its files; ``backend/tests/validation/test_shapegen.py`` fails when the committed files are
not what the inputs generate.

**Inputs** (all in the repository, so the output is reproducible offline):

- the vendored Linked Art JSON Schema, ``profiles/schema/`` (``SchemaModel``);
- the ontology, ``profiles/ontology/``: ``crm_vocab.tsv`` (classes with their superclasses,
  properties with their domain and range) and ``crm-profile.json`` (which properties Linked Art
  uses, and whether more than one value is allowed), vendored from ``crom`` (``Ontology``);
- the pinned ``@context``, for the class IRI of a ``type`` and the predicate of a key on a node of
  a class (type-scoped terms such as ``part`` differ by class);
- ``profiles/shapes/source/``: ``codes.json``, the code ledger, and one Turtle file per class for
  the recommendations no schema states (a Name, a Primary Name, both ends of a TimeSpan), which
  are copied into that class's output file.

**Model.** RDF has no positions, so a shape constrains every node of a class wherever it occurs.
For each class, every definition of the JSON Schema that describes an embedded node (or a record)
of that class is merged: a property is in the class's model if any definition allows it, has at
most one value if every definition says so, is required if every definition requires it, and
refers to the union of the classes the definitions allow (no class constraint if any definition
leaves it open). References (definitions that require an ``id``) are not nodes of the record and
contribute only the classes a property may refer to.

**Constraints.** For each class and property:

- the JSON Schema's constraints are violations: the classes it allows (``class``), at most one
  value (``maxCount``), required (``minCount``), and a number (``datatype``). They are what
  publish accepts; JSON Schema has already checked the *declared* ``type`` of each reference,
  so on schema-valid data the ``class`` shapes fire on what ``entity_labels`` knows about a
  reference. Not generated: a class constraint that allows every record class (``AnyRef``: only
  an embedded node could fail it, and the schema requires an ``id`` there), and any constraint
  on a ``date-time`` string (README rule 8: rdflib cannot hold BCE dates);
- the ontology's constraints are warnings, and only where they are stricter than the schema
  (JSON Schema wins for what publish accepts): the range of the property (``ontologyClass``)
  and one value only (``ontologyMaxCount``). Every disagreement is listed by
  ``mismatch_report`` for ``docs/upstream/schema-ontology-mismatches.md``.

**Shapes.** pyshacl's cost grows with the number of shapes, not of constraints, so a constraint
that several classes share is one shape: one ``sh:PropertyShape`` per predicate, kind and value
(the allowed classes), targeted with ``sh:targetSubjectsOf`` the predicate when every class that
has the property shares it (and it is about values, so a node without the property passes), else
with ``sh:targetClass`` for each class that has it. A ``(class, property)`` with a code of its own
in the ledger (the codes from before #217, such as ``LAE-SHACL-006`` for ``made_of``) is one
shape with that code and the kinds the ledger lists. Every other shape has the code of its kind,
which several shapes share (declared with ``lae:sharedCode``), and ``lae:params`` with the
property and the expected classes, which the validator passes on as the diagnostic's ``params``.

**Files.** ``common.ttl`` (declarations), ``shared.ttl`` (shapes that target more than one class)
and one ``<Class>.ttl`` per class of the model: its hand-written recommendations, the shapes that
target only that class, and a comment listing every shape that applies to it.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from lae.rdf.context import load_context
from lae.validation.schema_map import PROVENANCE_SCHEMA, SCHEMA_BY_TYPE, SCHEMA_DIR
from lae.validation.shacl import SHAPES_DIR, _predicate_keys, class_iri

ONTOLOGY_DIR: Final = SCHEMA_DIR.parent / "ontology"
SOURCE_DIR: Final = SHAPES_DIR / "source"
SHAPES_PATH: Final = "profiles/shapes/"
REPORT_PATH: Final = "docs/upstream/schema-ontology-mismatches.md"

CONTEXT_VERSION: Final = 1
SKIPPED_KEYS: Final = frozenset({"@context", "id", "type", "_label"})
"""Keys that are not properties of the node (``_label`` is ``rdfs:label``, free text)."""

XSD: Final = "http://www.w3.org/2001/XMLSchema#"
NUMERIC: Final = (XSD + "integer", XSD + "decimal", XSD + "double")
RDFS_LITERAL: Final = "http://www.w3.org/2000/01/rdf-schema#Literal"
ROOT_CLASS: Final = "http://www.cidoc-crm.org/cidoc-crm/E1_CRM_Entity"
DATE_TIME: Final = "date-time"
OWN_CLASS_KEY: Final = "equivalent"
"""A record may refer to a record of its own class here, whatever the schema says (ADR-0030 §6)."""

KINDS: Final = ("class", "maxCount", "minCount", "datatype", "ontologyClass", "ontologyMaxCount")
VALUE_KINDS: Final = frozenset(KINDS) - {"minCount"}
"""Kinds a node without the property always passes, so ``sh:targetSubjectsOf`` can select."""

PREFIXES: Final[Mapping[str, str]] = {
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "owl": "http://www.w3.org/2002/07/owl#",
    "xsd": XSD,
    "sh": "http://www.w3.org/ns/shacl#",
    "crm": "http://www.cidoc-crm.org/cidoc-crm/",
    "la": "https://linked.art/ns/terms/",
    "sci": "http://www.ics.forth.gr/isl/CRMsci/",
    "dig": "http://www.ics.forth.gr/isl/CRMdig/",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "aat": "http://vocab.getty.edu/aat/",
    "lae": "urn:lae:ns:",
    "laes": "urn:lae:shape:",
}


class GenerationError(ValueError):
    """The inputs cannot be turned into shapes (a ledger entry matches nothing, for example)."""


# --------------------------------------------------------------------------------------------
# JSON Schema
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Occurrence:
    """What one schema definition says about one property of a node."""

    single: bool
    required: bool
    classes: frozenset[str] | None
    """The classes a value may have; ``None`` when the definition does not constrain it."""
    literal: str | None
    """A literal value's JSON type (``string``, ``number``; ``date-time`` for that string
    format); ``None`` for nodes."""
    definition: str


@dataclass
class ClassModel:
    """Every schema definition of one class, merged (module docstring, "Model")."""

    name: str
    definitions: set[str] = field(default_factory=set)
    files: set[str] = field(default_factory=set)
    record: bool = False
    occurrences: dict[str, list[Occurrence]] = field(default_factory=dict)

    def single(self, key: str) -> bool:
        """True if every definition that allows ``key`` allows at most one value."""
        return all(item.single for item in self.occurrences[key])

    def required(self, key: str) -> bool:
        """True if every definition of the class requires ``key``."""
        required = {item.definition for item in self.occurrences[key] if item.required}
        return required == self.definitions

    def classes(self, key: str) -> frozenset[str] | None:
        """The union of the classes the definitions allow; ``None`` if one leaves it open."""
        found: set[str] = set()
        for item in self.occurrences[key]:
            if item.literal is not None:
                continue
            if item.classes is None:
                return None
            found |= item.classes
        return frozenset(found) if found else None

    def literal(self, key: str) -> str | None:
        """The literal JSON type, if every definition agrees on one."""
        kinds = {item.literal for item in self.occurrences[key]}
        return next(iter(kinds)) if len(kinds) == 1 else None


@dataclass(frozen=True)
class _Value:
    """What a property's schema allows as one value."""

    array: bool
    classes: frozenset[str] | None
    literal: str | None
    nodes: tuple[tuple[Mapping[str, Any], str], ...]
    """Embedded node definitions (not references) with their file, to visit."""


def _type_names(node: Mapping[str, Any]) -> frozenset[str] | None:
    """The ``const`` or ``enum`` of a definition's ``type`` property (through ``allOf``)."""
    spec = node.get("properties", {}).get("type")
    if not isinstance(spec, Mapping):
        return None
    names: set[str] = set()
    for part in [spec, *spec.get("allOf", [])]:
        if "const" in part:
            names.add(part["const"])
        names.update(part.get("enum", []))
    return frozenset(names) if names else None


class SchemaModel:
    """The JSON Schema as one ``ClassModel`` per class (module docstring, "Model")."""

    def __init__(self, schema_dir: Path = SCHEMA_DIR) -> None:
        self.files = {
            path.name: json.loads(path.read_bytes()) for path in sorted(schema_dir.glob("*.json"))
        }
        self.classes: dict[str, ClassModel] = {}
        self.unresolved: set[str] = set()
        self._seen: dict[tuple[str, int], str] = {}
        for name in sorted({*SCHEMA_BY_TYPE.values(), PROVENANCE_SCHEMA}):
            self._visit(self.files[name], name, record=True)

    def _resolve(self, node: Mapping[str, Any], file: str) -> tuple[Mapping[str, Any] | None, str]:
        while "$ref" in node:
            target, _, pointer = node["$ref"].partition("#")
            file = target or file
            found: Any = self.files.get(file)
            for part in [p for p in pointer.split("/") if p]:
                found = found.get(part) if isinstance(found, Mapping) else None
            if not isinstance(found, Mapping):
                self.unresolved.add(f"{file}#{pointer}")
                return None, file
            node = found
        return node, file

    def _value(self, spec: Mapping[str, Any], file: str) -> _Value:
        resolved, file = self._resolve(spec, file)
        if resolved is None:
            return _Value(False, None, None, ())
        spec = resolved
        if "allOf" in spec:
            parts = [self._value(part, file) for part in spec["allOf"]]
            constrained = [part.classes for part in parts if part.classes is not None]
            classes = frozenset.intersection(*constrained) if constrained else None
            literal = next((part.literal for part in parts if part.literal), None)
            return _Value(any(p.array for p in parts), classes, literal, parts[-1].nodes)
        for keyword in ("anyOf", "oneOf"):
            if keyword in spec:
                parts = [self._value(part, file) for part in spec[keyword]]
                open_ended = any(p.classes is None and p.literal is None for p in parts)
                union = frozenset().union(*(p.classes or frozenset() for p in parts))
                literal = next((part.literal for part in parts if part.literal), None)
                nodes = tuple(node for part in parts for node in part.nodes)
                classes = None if open_ended or not union else union
                return _Value(any(p.array for p in parts), classes, literal, nodes)
        if spec.get("type") == "array":
            items = spec.get("items")
            if not isinstance(items, Mapping):
                return _Value(True, None, None, ())
            inner = self._value(items, file)
            return _Value(True, inner.classes, inner.literal, inner.nodes)
        if spec.get("type") == "object" or "properties" in spec:
            reference = "id" in spec.get("required", [])
            return _Value(False, _type_names(spec), None, () if reference else ((spec, file),))
        json_type = spec.get("type")
        if isinstance(json_type, str):
            literal = DATE_TIME if spec.get("format") == DATE_TIME else json_type
            return _Value(False, None, literal, ())
        # No type at all ("*", e.g. AttributeAssignment ``assigned``): anything, any number.
        return _Value(True, None, None, ())

    def _visit(self, node: Mapping[str, Any], file: str, *, record: bool = False) -> None:
        if (file, id(node)) in self._seen:
            return
        definition = f"{file}#{len(self._seen)}"
        self._seen[(file, id(node))] = definition
        names = _type_names(node) or frozenset()
        required = set(node.get("required", []))
        for name in sorted(names):
            model = self.classes.setdefault(name, ClassModel(name))
            model.definitions.add(definition)
            model.files.add(file)
            model.record = model.record or record
        children: list[tuple[Mapping[str, Any], str]] = []
        for key, spec in node.get("properties", {}).items():
            if key in SKIPPED_KEYS or not isinstance(spec, Mapping):
                continue
            value = self._value(spec, file)
            occurrence = Occurrence(
                single=not value.array,
                required=key in required,
                classes=value.classes,
                literal=value.literal,
                definition=definition,
            )
            for name in names:
                self.classes[name].occurrences.setdefault(key, []).append(occurrence)
            children.extend(value.nodes)
        for child, child_file in children:
            self._visit(child, child_file)


# --------------------------------------------------------------------------------------------
# Ontology
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class OntologyProperty:
    """A property of ``crm_vocab.tsv`` with its Linked Art profile flags."""

    iri: str
    term: str
    domain: str | None
    range: str | None
    in_profile: bool | None
    """``crm-profile.json``: whether Linked Art uses the property (``None``: not listed)."""
    multiple: bool | None
    """``crm-profile.json``: whether more than one value is allowed (``None``: not listed)."""


class Ontology:
    """CIDOC-CRM and the Linked Art extensions, as ``crom`` describes them."""

    def __init__(self, ontology_dir: Path = ONTOLOGY_DIR) -> None:
        self.superclasses: dict[str, set[str]] = {}
        self.properties: dict[str, OntologyProperty] = {}
        profile = json.loads((ontology_dir / "crm-profile.json").read_bytes())
        with (ontology_dir / "crm_vocab.tsv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle, delimiter="\t"))
        for row in rows:
            term = row["term"]
            iri = self.iri(term)
            if row["term type"] == "class":
                parents = row["subPropertyOf"] or ""
                self.superclasses[iri] = {self.iri(p) for p in parents.split("|") if p}
            elif row["term type"] == "property":
                flags = profile.get(term)
                listed = isinstance(flags, list) and len(flags) == 2
                self.properties[iri] = OntologyProperty(
                    iri=iri,
                    term=term,
                    domain=self.iri(row["domain"]) if row["domain"] else None,
                    range=self.iri(row["range"]) if row["range"] else None,
                    in_profile=bool(flags[0]) if listed else None,
                    multiple=bool(flags[1]) if listed else None,
                )

    @staticmethod
    def iri(term: str) -> str:
        """The IRI of a ``crom`` term: ``E22_Human-Made_Object``, ``la:Set``, ``rdfs:Literal``."""
        prefix, _, local = term.partition(":")
        if local and prefix in PREFIXES:
            return PREFIXES[prefix] + local
        return PREFIXES["crm"] + term

    def ancestors(self, iri: str) -> set[str]:
        """The class and every superclass of it."""
        found = {iri}
        frontier = [iri]
        while frontier:
            for parent in self.superclasses.get(frontier.pop(), set()):
                if parent not in found:
                    found.add(parent)
                    frontier.append(parent)
        return found

    def is_a(self, iri: str, ancestor: str) -> bool:
        """True if ``iri`` is ``ancestor`` or one of its subclasses."""
        return ancestor == ROOT_CLASS or ancestor in self.ancestors(iri)


def curie(iri: str) -> str:
    """A short name for an IRI, for reports."""
    for prefix, namespace in PREFIXES.items():
        if iri.startswith(namespace):
            return f"{prefix}:{iri[len(namespace) :]}"
    return iri


# --------------------------------------------------------------------------------------------
# Constraints
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Constraint:
    """One kind of constraint on one property of one class."""

    kind: str
    classes: tuple[str, ...] = ()
    """Class names (``class``, ``ontologyClass``)."""


@dataclass
class PropertyRule:
    """Everything the generator concluded about one property of one class."""

    class_name: str
    key: str
    predicate: str
    constraints: dict[str, Constraint] = field(default_factory=dict)


@dataclass(frozen=True)
class Mismatch:
    """A place where the JSON Schema and the ontology (or the context) disagree."""

    kind: str
    class_name: str
    key: str
    detail: str


@dataclass
class Analysis:
    """The rules per class and the disagreements found on the way."""

    rules: dict[str, list[PropertyRule]]
    """Class name -> one rule per property of the class (possibly without constraints)."""
    class_iris: dict[str, str]
    """Every class the context defines -> its IRI."""
    models: dict[str, ClassModel]
    mismatches: list[Mismatch]


def _context_classes(version: int) -> dict[str, str]:
    """Every class name the context defines, with its IRI."""
    found: dict[str, str] = {}
    for term, definition in load_context(version)["@context"].items():
        if isinstance(definition, Mapping) and term[:1].isupper():
            iri = class_iri(term, version)
            if iri is not None:
                found[term] = iri
    return found


def analyse(schema: SchemaModel, ontology: Ontology, version: int = CONTEXT_VERSION) -> Analysis:
    """Turn the schema model into property rules, checking each against the ontology."""
    context_classes = _context_classes(version)
    mismatches = [
        Mismatch("schema-ref", "", "", f"unresolvable `$ref` `{ref}`")
        for ref in sorted(schema.unresolved)
    ]
    rules: dict[str, list[PropertyRule]] = {}
    models: dict[str, ClassModel] = {}
    for name in sorted(schema.classes):
        model = schema.classes[name]
        iri = context_classes.get(name)
        if iri is None:
            mismatches.append(Mismatch("context-class", name, "", "class not in the context"))
            continue
        models[name] = model
        if iri not in ontology.superclasses:
            mismatches.append(Mismatch("ontology-class", name, "", "class not in the ontology"))
        keys = {key: p for p, names in _predicate_keys((name,), version).items() for key in names}
        rules[name] = []
        for key in sorted(model.occurrences):
            predicate = keys.get(key)
            if predicate is None:
                detail = "the context defines no term for it on this class: expansion drops it"
                mismatches.append(Mismatch("context-key", name, key, detail))
                continue
            rule = PropertyRule(name, key, predicate)
            _schema_constraints(model, key, rule, context_classes)
            _ontology_constraints(model, key, rule, ontology, iri, context_classes, mismatches)
            rules[name].append(rule)
    return Analysis(rules, context_classes, models, mismatches)


def _schema_constraints(
    model: ClassModel, key: str, rule: PropertyRule, context_classes: Mapping[str, str]
) -> None:
    literal = model.literal(key)
    if literal == DATE_TIME:
        return  # README rule 8: no SHACL on xsd:dateTime values (rdflib cannot hold BCE dates)
    classes = model.classes(key)
    if classes is not None and key == OWN_CLASS_KEY and model.record:
        # ADR-0030 §6, as lae.validation.schema: a record's own class is accepted here.
        classes = classes | {model.name}
    if classes is not None:
        known = tuple(sorted(c for c in classes if c in context_classes))
        if known:
            rule.constraints["class"] = Constraint("class", known)
    if model.single(key):
        rule.constraints["maxCount"] = Constraint("maxCount")
    if model.required(key):
        rule.constraints["minCount"] = Constraint("minCount")
    if literal == "number":
        rule.constraints["datatype"] = Constraint("datatype")


def _ontology_constraints(
    model: ClassModel,
    key: str,
    rule: PropertyRule,
    ontology: Ontology,
    owner_iri: str,
    context_classes: Mapping[str, str],
    mismatches: list[Mismatch],
) -> None:
    name = model.name
    prop = ontology.properties.get(rule.predicate)
    if prop is None:
        detail = f"`{curie(rule.predicate)}` is not a property of the ontology"
        mismatches.append(Mismatch("ontology-property", name, key, detail))
        return
    term = f"`{prop.term}`"
    if prop.in_profile is False:
        detail = f"{term} is not in the Linked Art profile (`crm-profile.json`)"
        mismatches.append(Mismatch("profile", name, key, detail))
    if prop.domain is not None and not ontology.is_a(owner_iri, prop.domain):
        detail = f"{term} has the domain `{curie(prop.domain)}`"
        mismatches.append(Mismatch("domain", name, key, detail))
    literal = model.literal(key)
    if prop.range is not None and literal is None and prop.range != RDFS_LITERAL:
        if not prop.range.startswith(XSD):
            _range_constraint(model, key, rule, ontology, prop.range, context_classes, mismatches)
    if literal == DATE_TIME:
        return
    if prop.multiple is False and not model.single(key):
        detail = f"the schema allows a list; the profile allows one value of {term}"
        mismatches.append(Mismatch("cardinality", name, key, detail))
        rule.constraints["ontologyMaxCount"] = Constraint("ontologyMaxCount")
    elif prop.multiple is True and model.single(key):
        detail = f"the schema allows one value; the profile allows a list of {term}"
        mismatches.append(Mismatch("cardinality", name, key, detail))


def _range_constraint(
    model: ClassModel,
    key: str,
    rule: PropertyRule,
    ontology: Ontology,
    range_iri: str,
    context_classes: Mapping[str, str],
    mismatches: list[Mismatch],
) -> None:
    in_range = sorted(n for n, i in context_classes.items() if ontology.is_a(i, range_iri))
    allowed = model.classes(key)
    if allowed is None:
        if len(in_range) < len(context_classes):
            rule.constraints["ontologyClass"] = Constraint("ontologyClass", tuple(in_range))
        return
    outside = sorted(c for c in allowed if c in context_classes and c not in in_range)
    if not outside:
        return
    named = ", ".join(f"`{c}`" for c in outside)
    detail = f"the schema allows {named}; the range is `{curie(range_iri)}`"
    mismatches.append(Mismatch("range", model.name, key, detail))
    inside = tuple(sorted(c for c in allowed if c in in_range))
    if inside:
        rule.constraints["ontologyClass"] = Constraint("ontologyClass", inside)


# --------------------------------------------------------------------------------------------
# The code ledger
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class KindCode:
    """The shared code of one kind of generated shape."""

    code: str
    severity: str
    message: str


@dataclass(frozen=True)
class OwnCode:
    """A ``(class, property)`` with a code of its own (``codes.json`` ``own``)."""

    code: str
    shape: str
    classes: tuple[str, ...]
    key: str
    kinds: tuple[str, ...]
    severity: str
    message: str


@dataclass(frozen=True)
class Ledger:
    """``profiles/shapes/source/codes.json``."""

    kinds: Mapping[str, KindCode]
    own: tuple[OwnCode, ...]
    recommendations: Mapping[str, str]
    retired: frozenset[str]
    next_code: str

    @classmethod
    def load(cls, path: Path) -> Ledger:
        """Read and check the ledger."""
        data = json.loads(path.read_bytes())
        kinds = {
            kind: KindCode(entry["code"], entry["severity"], entry["message"])
            for kind, entry in data["kinds"].items()
        }
        if tuple(kinds) != KINDS:
            raise GenerationError(f"codes.json: kinds must be exactly {list(KINDS)}, in order")
        own = tuple(
            OwnCode(
                code=entry["code"],
                shape=entry["shape"],
                classes=tuple(sorted(entry["classes"])),
                key=entry["property"],
                kinds=tuple(kind for kind in KINDS if kind in entry["kinds"]),
                severity=entry.get("severity", "violation"),
                message=entry["message"],
            )
            for entry in data["own"]
        )
        ledger = cls(
            kinds, own, dict(data["recommendations"]), frozenset(data["retired"]), data["next"]
        )
        codes = ledger.codes()
        if len(codes) != len(set(codes)) or ledger.retired & set(codes):
            raise GenerationError("codes.json: a code is used twice, or a retired code is used")
        if any(code >= ledger.next_code for code in [*codes, *ledger.retired]):
            raise GenerationError(f"codes.json: next ({ledger.next_code}) is already used")
        return ledger

    def codes(self) -> list[str]:
        """Every code in use (not the retired ones)."""
        return [
            *(entry.code for entry in self.kinds.values()),
            *(entry.code for entry in self.own),
            *self.recommendations,
        ]

    def own_code(self, class_name: str, key: str) -> OwnCode | None:
        """The entry that gives this property of this class a code of its own, if any."""
        return next((o for o in self.own if class_name in o.classes and o.key == key), None)


# --------------------------------------------------------------------------------------------
# Shapes
# --------------------------------------------------------------------------------------------

_WHAT: Final[Mapping[str, str]] = {
    "class": "the classes it may refer to",
    "maxCount": "at most one value",
    "minCount": "required",
    "datatype": "a number",
    "ontologyClass": "the classes in its range",
    "ontologyMaxCount": "one value",
}


@dataclass(frozen=True)
class Shape:
    """One generated ``sh:PropertyShape``."""

    name: str
    code: str
    severity: str
    target_classes: tuple[str, ...]
    """Class names (``sh:targetClass``); empty when ``subjects_of`` is set."""
    subjects_of: bool
    """``sh:targetSubjectsOf`` the predicate instead of ``sh:targetClass``."""
    predicate: str
    keys: tuple[str, ...]
    constraints: tuple[Constraint, ...]
    message: str
    params: Mapping[str, Any] | None
    comment: str


def build_shapes(
    analysis: Analysis, ledger: Ledger, record_classes: Iterable[str] = SCHEMA_BY_TYPE
) -> list[Shape]:
    """Return every generated shape, in a stable order (module docstring, "Shapes")."""
    records = frozenset(record_classes)
    users: dict[str, set[str]] = defaultdict(set)
    """Predicate -> every class that has a property with it."""
    groups: dict[tuple[str, str], dict[Constraint, list[PropertyRule]]] = defaultdict(dict)
    """(predicate, kind) -> constraint -> the rules (classes) that have it."""
    owned: dict[str, dict[str, tuple[Constraint, ...]]] = defaultdict(dict)
    owned_pairs: set[tuple[str, str]] = set()
    """(class, predicate) with a code of its own: kept out of ``sh:targetSubjectsOf`` shapes."""
    for name, rules in sorted(analysis.rules.items()):
        for rule in rules:
            users[rule.predicate].add(name)
            constraints = {
                kind: constraint
                for kind, constraint in rule.constraints.items()
                # Every record class allowed (AnyRef): only an embedded node could fail, and the
                # schema requires an id there, so the shape would never fire.
                if not (constraint.classes and records <= set(constraint.classes))
            }
            own = ledger.own_code(name, rule.key)
            if own is not None:
                kinds = tuple(kind for kind in KINDS if kind in constraints and kind in own.kinds)
                if kinds != own.kinds:
                    raise GenerationError(
                        f"{own.code}: {name}.{rule.key} has {sorted(constraints)}, "
                        f"the ledger lists {list(own.kinds)}"
                    )
                owned[own.code][name] = tuple(constraints.pop(kind) for kind in own.kinds)
                owned_pairs.add((name, rule.predicate))
            for kind, constraint in constraints.items():
                groups[(rule.predicate, kind)].setdefault(constraint, []).append(rule)
    shapes = [_own_shape(analysis, own, owned.get(own.code, {})) for own in ledger.own]
    for (predicate, kind), by_constraint in sorted(groups.items()):
        everyone = users[predicate]
        whole = len(by_constraint) == 1 and kind in VALUE_KINDS
        for constraint, rules in sorted(
            by_constraint.items(), key=lambda item: item[1][0].class_name
        ):
            classes = {rule.class_name for rule in rules}
            subjects_of = (
                whole
                and classes == everyone
                and not any((c, predicate) in owned_pairs for c in everyone)
            )
            shapes.append(
                _kind_shape(ledger, rules, constraint, subjects_of, len(by_constraint) > 1)
            )
    return shapes


def _own_shape(
    analysis: Analysis, own: OwnCode, found: Mapping[str, tuple[Constraint, ...]]
) -> Shape:
    if set(found) != set(own.classes):
        missing = sorted(set(own.classes) - set(found))
        raise GenerationError(f"{own.code}: {own.key} has no such constraints on {missing}")
    if len(set(found.values())) != 1:
        raise GenerationError(f"{own.code}: the constraints differ between {own.classes}")
    if own.shape.split("-")[0] not in own.classes:
        raise GenerationError(f"{own.code}: {own.shape} must start with one of its classes")
    first = own.classes[0]
    rule = next(r for r in analysis.rules[first] if r.key == own.key)
    return Shape(
        name=own.shape,
        code=own.code,
        severity=own.severity,
        target_classes=own.classes,
        subjects_of=False,
        predicate=rule.predicate,
        keys=(own.key,),
        constraints=found[first],
        message=own.message,
        params=None,
        comment=f"{own.code}: {'; '.join(_WHAT[kind] for kind in own.kinds)}",
    )


def _kind_shape(
    ledger: Ledger,
    rules: list[PropertyRule],
    constraint: Constraint,
    subjects_of: bool,
    split: bool,
) -> Shape:
    kind = constraint.kind
    code = ledger.kinds[kind]
    keys = tuple(sorted({rule.key for rule in rules}))
    classes = tuple(sorted({rule.class_name for rule in rules}))
    params: dict[str, Any] = {"property": " or ".join(keys)}
    if constraint.classes:
        params["expected"] = list(constraint.classes)
    message = code.message
    for name, value in params.items():
        rendered = ", ".join(value) if isinstance(value, list) else str(value)
        message = message.replace("{" + name + "}", rendered)
    if len(classes) == 1:
        name = f"{classes[0]}-{keys[0]}-{kind}"
    else:
        # Keys are not unique across classes (part_of), predicates are.
        local = curie(rules[0].predicate).partition(":")[2]
        name = f"{local}-{kind}" + (f"-{classes[0]}" if split else "")
    source = "ontology" if kind.startswith("ontology") else "JSON Schema"
    return Shape(
        name=name,
        code=code.code,
        severity=code.severity,
        target_classes=() if subjects_of else classes,
        subjects_of=subjects_of,
        predicate=rules[0].predicate,
        keys=keys,
        constraints=(constraint,),
        message=message,
        params=params,
        comment=f"{_WHAT[kind]} ({source}) on {', '.join(classes)}",
    )


# --------------------------------------------------------------------------------------------
# Turtle
# --------------------------------------------------------------------------------------------

GENERATED_HEADER: Final = """\
# GENERATED by scripts/generate_shapes.py: do not edit. Edit the inputs and regenerate:
# the JSON Schema (profiles/schema), the ontology (profiles/ontology), the code ledger and the
# hand-written recommendations (profiles/shapes/source). ADR-0053; profiles/shapes/README.md.
"""
_RULE: Final = "# " + "-" * 92 + "\n"
_SEVERITY_IRI: Final[Mapping[str, str | None]] = {
    "violation": None,
    "warning": "sh:Warning",
    "info": "sh:Info",
}


def _string(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def term(iri: str) -> str:
    """A prefixed name for ``iri`` where Turtle allows one, else ``<iri>``."""
    for prefix, namespace in PREFIXES.items():
        if iri.startswith(namespace):
            local = iri[len(namespace) :]
            if local and local[0].isalnum() and all(ch.isalnum() or ch in "_-" for ch in local):
                return f"{prefix}:{local}"
    return f"<{iri}>"


def _prefix_lines() -> str:
    width = max(len(prefix) for prefix in PREFIXES) + 2
    return "".join(
        f"@prefix {(prefix + ':').ljust(width)}<{namespace}> .\n"
        for prefix, namespace in PREFIXES.items()
    )


def _constraint_lines(constraint: Constraint, class_iris: Mapping[str, str]) -> list[str]:
    kind = constraint.kind
    if kind in ("class", "ontologyClass"):
        names = [term(class_iris[name]) for name in constraint.classes]
        if len(names) == 1:
            return [f"    sh:class {names[0]} ;"]
        members = "\n".join(f"        [ sh:class {name} ]" for name in names)
        return [f"    sh:or (\n{members}\n    ) ;"]
    if kind in ("maxCount", "ontologyMaxCount"):
        return ["    sh:maxCount 1 ;"]
    if kind == "minCount":
        return ["    sh:minCount 1 ;"]
    members = " ".join(f"[ sh:datatype {term(iri)} ]" for iri in NUMERIC)
    return [f"    sh:or ( {members} ) ;"]


def shape_turtle(shape: Shape, class_iris: Mapping[str, str]) -> str:
    """The Turtle of one shape."""
    lines = [f"# {shape.comment}", f"laes:{shape.name}", "    a sh:PropertyShape ;"]
    lines.append(f"    lae:code {_string(shape.code)} ;")
    if shape.params is not None:
        lines.append(f"    lae:params {_string(json.dumps(shape.params, sort_keys=True))} ;")
    if shape.subjects_of:
        lines.append(f"    sh:targetSubjectsOf {term(shape.predicate)} ;")
    else:
        targets = ", ".join(term(class_iris[name]) for name in shape.target_classes)
        lines.append(f"    sh:targetClass {targets} ;")
    severity = _SEVERITY_IRI[shape.severity]
    if severity is not None:
        lines.append(f"    sh:severity {severity} ;")
    lines.append(f"    sh:path {term(shape.predicate)} ;")
    for constraint in shape.constraints:
        lines.extend(_constraint_lines(constraint, class_iris))
    lines.append(f"    sh:message {_string(shape.message)}@en .")
    return "\n".join(lines) + "\n"


_ANNOTATIONS: Final = (
    (
        "code",
        "LAE diagnostic code",
        "Structured diagnostic code (LAE-<AREA>-<NNN>) reported for every result of this shape; "
        "also the i18n key under the errors namespace.",
    ),
    (
        "params",
        "LAE diagnostic parameters",
        "A JSON object (the property, the expected classes) added to the params of every "
        "diagnostic of this shape: the message of a code that several shapes share needs it.",
    ),
    (
        "sharedCode",
        "LAE shared diagnostic code",
        "A lae:code that more than one shape may carry: the code of a kind of generated shape, "
        "told apart by lae:params.",
    ),
)


def common_turtle(ledger: Ledger) -> str:
    """``common.ttl``: the annotation properties, shared codes and SPARQL prefixes."""
    shared = ", ".join(_string(ledger.kinds[kind].code) for kind in KINDS)
    declares = " ;\n".join(
        f"    sh:declare [ sh:prefix {_string(prefix)} ; "
        f"sh:namespace {_string(PREFIXES[prefix])}^^xsd:anyURI ]"
        for prefix in ("rdf", "rdfs", "crm", "aat")
    )
    annotations = "".join(
        f"lae:{name}\n    a owl:AnnotationProperty ;\n    rdfs:label {_string(label)}@en ;\n"
        f"    rdfs:comment {_string(comment)}@en .\n\n"
        for name, label, comment in _ANNOTATIONS
    )
    return (
        f"{GENERATED_HEADER}#\n"
        "# What every shape file shares: the annotation properties of the lae: namespace, the\n"
        "# codes that several generated shapes share, and the SPARQL prefix declarations of the\n"
        "# hand-written recommendations (they say `sh:prefixes laes:`). lae.validation.shacl\n"
        "# loads every profiles/shapes/*.ttl into one shapes graph, so they are declared once.\n\n"
        f"{_prefix_lines()}\n{annotations}"
        'laes:\n    a owl:Ontology ;\n    rdfs:label "Laertes SHACL shapes"@en ;\n'
        f"    lae:sharedCode {shared} ;\n{declares} .\n"
    )


def _source_body(path: Path) -> str:
    """A hand-written recommendations file after its ``@prefix`` lines."""
    lines = path.read_text(encoding="utf-8").splitlines()
    last_prefix = max(i for i, line in enumerate(lines) if line.startswith("@prefix"))
    return "\n".join(lines[last_prefix + 1 :]).strip() + "\n"


def _section(title: str) -> str:
    return f"\n{_RULE}# {title}\n{_RULE}"


def shared_turtle(shapes: list[Shape], class_iris: Mapping[str, str]) -> str:
    """``shared.ttl``: the generated shapes that target more than one class."""
    parts = [
        GENERATED_HEADER,
        "#\n# The generated shapes that apply to more than one class: one shape per predicate,\n"
        "# kind and value, targeted at every node with the property (sh:targetSubjectsOf) or at\n"
        "# each class that has it (sh:targetClass). Each <Class>.ttl lists those that apply.\n\n",
        _prefix_lines(),
        _section("Generated from the JSON Schema and the ontology"),
    ]
    parts.extend("\n" + shape_turtle(shape, class_iris) for shape in shapes)
    return "".join(parts)


def class_turtle(
    name: str,
    analysis: Analysis,
    own: list[Shape],
    applying: list[Shape],
    recommendations: str | None,
) -> str:
    """The Turtle file of one class (module docstring, "Files")."""
    model = analysis.models[name]
    kind = "a record class" if model.record else "a class of embedded nodes"
    files = ", ".join(sorted(model.files))
    parts = [
        GENERATED_HEADER,
        f"#\n# {name} ({term(analysis.class_iris[name])}), {kind}. Schema definitions merged: "
        f"{len(model.definitions)}, in {files}.\n#\n# Shapes that apply to every {name}:\n",
    ]
    for shape in applying:
        severity = "" if shape.severity == "violation" else f", {shape.severity}"
        keys = "/".join(shape.keys)
        what = shape.comment.removeprefix(f"{shape.code}: ").split(" (")[0]
        parts.append(f"#   {keys}: {what} ({shape.code}{severity})")
        parts.append(f", laes:{shape.name}\n")
    parts.append("\n" + _prefix_lines())
    if recommendations:
        hand = f"profiles/shapes/source/{name}.ttl"
        parts.append(_section(f"Recommendations (hand-written: {hand})") + "\n")
        parts.append(recommendations)
    if own:
        parts.append(_section(f"Generated from the JSON Schema and the ontology: {name} only"))
        parts.extend("\n" + shape_turtle(shape, analysis.class_iris) for shape in own)
    return "".join(parts)


def _applies_to(shape: Shape, name: str, analysis: Analysis) -> bool:
    if shape.subjects_of:
        return any(rule.predicate == shape.predicate for rule in analysis.rules[name])
    return name in shape.target_classes


# --------------------------------------------------------------------------------------------
# The upstream report
# --------------------------------------------------------------------------------------------

_MISMATCH_TITLES: Final[Mapping[str, tuple[str, str]]] = {
    "schema-ref": ("Schema defects", "json-validator"),
    "context-class": ("Schema classes the context does not define", "json-validator or context"),
    "context-key": (
        "Schema properties the context does not define on the class",
        "context (add the term to the class's scoped context) or json-validator",
    ),
    "ontology-class": ("Schema classes the ontology does not define", "crom"),
    "ontology-property": ("Predicates the ontology does not define", "crom"),
    "profile": ("Properties outside the Linked Art profile", "crom profile or json-validator"),
    "domain": (
        "Domain: the schema allows a property on a class outside its domain",
        "decide: crom (widen the domain) or json-validator (remove the property)",
    ),
    "range": (
        "Range: the schema allows a value class outside the property's range",
        "decide: crom or json-validator",
    ),
    "cardinality": (
        "Cardinality: the schema and the profile disagree on one value or a list",
        "decide per property",
    ),
}


def mismatch_report(analysis: Analysis) -> str:
    """``docs/upstream/schema-ontology-mismatches.md``."""
    by_kind: dict[str, list[Mismatch]] = defaultdict(list)
    for mismatch in analysis.mismatches:
        by_kind[mismatch.kind].append(mismatch)
    lines = [
        "# Linked Art JSON Schema vs. ontology mismatches",
        "",
        "Generated by `scripts/generate_shapes.py` (issue #217, ADR-0053) while it builds the",
        "SHACL shapes in `profiles/shapes/`: every place where the vendored JSON Schema",
        "(`profiles/schema/`) disagrees with the ontology (`profiles/ontology/`: CIDOC-CRM and the",
        "Linked Art extensions, from `crom`) or with the pinned context",
        "(`profiles/context/v1.json`). The schema is merged per class first",
        '(`lae.validation.shapegen`, "Model"), so a row means that at least one schema definition',
        "of the class says so. Where the two disagree, the JSON Schema wins for what publish",
        "accepts: its constraints are violations, and the ontology's stricter ones are warnings",
        "(`LAE-SHACL-026` range, `LAE-SHACL-027` one value). Rerun",
        "`uv run --project backend python scripts/generate_shapes.py` after re-vendoring either",
        "source.",
        "",
        "| Kind | Rows | Fix side |",
        "| :-- | --: | :-- |",
    ]
    for kind, (title, side) in _MISMATCH_TITLES.items():
        if by_kind.get(kind):
            lines.append(f"| {title} | {len(by_kind[kind])} | {side} |")
    for kind, (title, _) in _MISMATCH_TITLES.items():
        found = by_kind.get(kind)
        if not found:
            continue
        lines.extend(
            ["", f"## {title}", "", "| Class | Property | Detail |", "| :-- | :-- | :-- |"]
        )
        for item in sorted(found, key=lambda m: (m.key, m.class_name, m.detail)):
            owner = f"`{item.class_name}`" if item.class_name else ""
            key = f"`{item.key}`" if item.key else ""
            lines.append(f"| {owner} | {key} | {item.detail} |")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------
# Generation
# --------------------------------------------------------------------------------------------


def _read_sources(ledger: Ledger, source_dir: Path) -> dict[str, str]:
    """Read the hand-written recommendations, checking their codes against the ledger."""
    from rdflib import Graph, Literal, Namespace

    sh = Namespace(PREFIXES["sh"])
    code = Namespace(PREFIXES["lae"]).code
    bodies: dict[str, str] = {}
    found: dict[str, str] = {}
    for path in sorted(source_dir.glob("*.ttl")):
        graph = Graph().parse(path, format="turtle")
        for target in (sh.targetClass, sh.targetNode, sh.targetObjectsOf, sh.targetSubjectsOf):
            for shape in graph.subjects(target, None):
                for value in graph.objects(shape, code):
                    if isinstance(value, Literal):
                        found[str(value)] = path.name
        bodies[path.stem] = _source_body(path)
    if found != dict(ledger.recommendations):
        raise GenerationError(
            f"source/*.ttl codes {sorted(found.items())} are not the ledger's recommendations "
            f"{sorted(ledger.recommendations.items())}"
        )
    return bodies


def generate(
    schema_dir: Path = SCHEMA_DIR,
    ontology_dir: Path = ONTOLOGY_DIR,
    source_dir: Path = SOURCE_DIR,
) -> dict[str, str]:
    """Return every generated file: ``{path relative to the repository: text}``."""
    ledger = Ledger.load(source_dir / "codes.json")
    analysis = analyse(SchemaModel(schema_dir), Ontology(ontology_dir))
    shapes = build_shapes(analysis, ledger)
    recommendations = _read_sources(ledger, source_dir)
    unknown = set(recommendations) - set(analysis.models)
    if unknown:
        raise GenerationError(f"source/*.ttl for classes the schema does not have: {unknown}")
    single = [s for s in shapes if not s.subjects_of and len(s.target_classes) == 1]
    shared = [s for s in shapes if s not in single]
    files = {
        SHAPES_PATH + "common.ttl": common_turtle(ledger),
        SHAPES_PATH + "shared.ttl": shared_turtle(shared, analysis.class_iris),
    }
    for name in sorted(analysis.models):
        files[f"{SHAPES_PATH}{name}.ttl"] = class_turtle(
            name,
            analysis,
            [s for s in single if s.target_classes == (name,)],
            sorted(
                (s for s in shapes if _applies_to(s, name, analysis)),
                key=lambda s: (s.keys, KINDS.index(s.constraints[0].kind), s.name),
            ),
            recommendations.get(name),
        )
    files[REPORT_PATH] = mismatch_report(analysis)
    return files


def stale_files(files: Mapping[str, str], root: Path) -> list[str]:
    """Paths under ``root`` that differ from ``files``, and generated shape files not in it."""
    stale = [path for path, text in files.items() if _read(root / path) != text]
    for path in sorted((root / SHAPES_PATH).glob("*.ttl")):
        relative = path.relative_to(root).as_posix()
        if not path.name.startswith("_") and relative not in files:
            stale.append(relative)
    return stale


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def write_files(files: Mapping[str, str], root: Path) -> list[str]:
    """Write the generated files under ``root``; delete shape files no longer generated."""
    changed = stale_files(files, root)
    for relative in changed:
        path = root / relative
        if relative in files:
            path.write_text(files[relative], encoding="utf-8")
        else:
            path.unlink()
    return changed
