"""One sidecar record → its N-Quads and its ``entity_labels`` row (runs in worker processes).

``build_batch`` takes lines of the input file and returns, for each record it accepts, a
``BuiltEntity`` with the record's N-Quads. For each line, in order:

1. **Parse** (``parse_line``): a JSON object, or LUX's ``<identifier>\\t{"data": {...}}`` export
   line; it must have a string ``id`` and a string ``type`` (else ``LAE-SIDECAR-010``).
2. **Repair ids** (``lae.bootstrap.sanitize.clean_ids``, as the bootstrap does; an id that
   cannot be repaired is ``LAE-SIDECAR-011``). The root ``type`` must be a class of the pinned
   context (``LAE-SIDECAR-014``).
3. **Node IRIs.** Every embedded node without an ``id`` gets ``<uri>/node/<uuid5>``, the UUID
   derived from the record URI and the node's position (``node_minter``), so the same record
   gives the same triples every time and the N-Quads of two loads compare.
4. **Expand** with ``lae.rdf.expand_to_ntriples``, the production expansion (``LAE-SIDECAR-012``
   when it refuses), and put every triple in the version's graph.
5. **Labels** (``lae.labels.extract.labels_from_names`` of ``sidecar_names``): one label per BCP
   47 tag from the ``identified_by`` Names (a Name's languages through their ``notation``, else
   the AAT language table; ``und`` when it has none). The default label follows the
   installation's label language, else the dataset's own language (``lae.labels.defaults``,
   ADR-0038); only a record none of whose Names is in either falls back to its primary name, and
   one without Names to its ``_label``. An AAT concept without a term in the label language is
   labelled by its term typed 300404670.
6. **Metatypes** (``lae.vocab.metatypes.inline_metatypes``): the record's own, when it is a
   concept, and those it states inline on the concepts it references, which ``ingest`` adds to
   those concepts' rows (ADR-0032).
7. **Facts** (``lae.autocomplete.facts.facts_of``): what autocomplete finds and shows the entity
   by: every name (``labels`` has one per language), the years, the parents.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Final, NamedTuple

import orjson

from lae.autocomplete.facts import EntityFacts, facts_of
from lae.bootstrap.export import class_iri
from lae.bootstrap.sanitize import clean_ids
from lae.labels.defaults import SOURCE_LANGUAGES, default_label_from_labels
from lae.labels.extract import (
    PRIMARY_NAME_AAT_ID,
    NameLabel,
    iter_name_nodes,
    iter_names,
    labels_from_names,
)
from lae.labels.langtags import primary_language
from lae.labels.upsert import primary_classification
from lae.projection import assign_node_iris
from lae.rdf import ExpansionError, expand_to_ntriples
from lae.rdf.index_form import index_line
from lae.sidecar.datasets import (
    EXPANSION_FAILED,
    INVALID_ID,
    NOT_A_RECORD,
    UNKNOWN_CLASS,
)
from lae.vocab.equivalents import NOTHING_KNOWN, concept_key, stands_for
from lae.vocab.metatypes import inline_metatypes

NODE_NAMESPACE: Final = uuid.UUID("0b6f1c55-8e0e-5b4d-9a57-1ae5ec4a0014")
"""Namespace of the UUIDv5 node ids (fixed: changing it changes every sidecar node IRI)."""


class BuiltEntity(NamedTuple):
    """What ``ingest`` stores for one accepted record."""

    uri: str
    type: str
    labels: str
    """``{tag: label}`` as JSON text."""
    default_label: str
    primary_classification: str | None
    metatypes: list[tuple[str, str]]
    """``(concept URI, metatype URI)`` pairs the record states (``inline_metatypes``)."""
    facts: EntityFacts
    triples: int
    nquads: str
    """The record's triples in the version's graph, one N-Quads line each (newline-terminated)."""


class Rejected(NamedTuple):
    """One line ``ingest`` did not load, for the report."""

    line: int
    code: str
    uri: str | None
    details: list[str]


class BuiltBatch(NamedTuple):
    """What ``build_batch`` returns for one batch of lines."""

    entities: list[BuiltEntity]
    rejected: list[Rejected]
    cpu_s: float


def parse_line(text: str) -> dict[str, Any] | None:
    """The record on one input line, or ``None`` if the line is not one.

    A JSON object is the record. A LUX export line ``<identifier>\\t<json>`` holds it under
    ``data`` (``lux export --type external``).
    """
    stripped = text.strip()
    if not stripped:
        return None
    if not stripped.startswith("{") and "\t" in stripped:
        stripped = stripped.split("\t", 1)[1]
    try:
        value = orjson.loads(stripped)
    except orjson.JSONDecodeError:
        return None
    if isinstance(value, dict) and isinstance(value.get("data"), dict) and "id" not in value:
        value = value["data"]
    if not isinstance(value, dict):
        return None
    if not isinstance(value.get("id"), str) or not isinstance(value.get("type"), str):
        return None
    return value


def node_minter(record_uri: str) -> Callable[[], str]:
    """Mint ``<record_uri>/node/<uuid5>`` ids, the n-th from the URI and n (deterministic)."""
    counter = 0

    def mint() -> str:
        nonlocal counter
        counter += 1
        return f"{record_uri}/node/{uuid.uuid5(NODE_NAMESPACE, f'{record_uri}#{counter}')}"

    return mint


def as_quad(line: str, graph: str) -> str:
    """A canonical N-Triples line ``<s> <p> <o> .`` placed in ``graph``, in its index form.

    The quads go to the index only (the version's graph file, which rebuilds copy into their
    export, and the live graph's updates), so an integer QLever cannot hold is written as an
    ``xsd:decimal`` (``lae.rdf.index_form``, ADR-0069).
    """
    return f"{index_line(line)[:-2]} <{graph}> ."


_AAT_TERMS: Final = tuple(
    frozenset({concept_key(uri)})
    for uri in (
        f"aat:{PRIMARY_NAME_AAT_ID}",
        "http://vocab.getty.edu/term/type/Descriptor",
        "http://vocab.getty.edu/term/type/AlternateDescriptor",
    )
)
"""The types of an AAT term, best first."""


def _aat_rank(name: Mapping[str, Any]) -> int:
    types = name.get("classified_as")
    given = [entry for entry in (types if isinstance(types, list) else [types]) if entry]
    return next(
        (
            rank
            for rank, wanted in enumerate(_AAT_TERMS)
            if any(
                isinstance(entry, Mapping) and stands_for(entry, wanted, NOTHING_KNOWN)
                for entry in given
            )
        ),
        len(_AAT_TERMS),
    )


def _for_whole_language(name: NameLabel) -> NameLabel:
    """``name``, for its languages and for each of them without its region (``en-US``, ``en``)."""
    tags = (*name.languages, *map(primary_language, name.languages))
    return name._replace(languages=tuple(dict.fromkeys(tags)))


def sidecar_names(record: Mapping[str, Any], dataset_id: str) -> list[NameLabel]:
    """The names of an entity of ``dataset_id``, first choice first, for ``labels_from_names``: the
    one place that knows which of them are primary (contract 1.19c §2.3).

    - **ULAN, TGN**: those typed ``aat:300404670``, as for records.
    - **AAT** marks that type once per concept, in English, so every term counts, in the order of
      ``_AAT_TERMS``: each language gets its best one, and a concept without a term in the label
      language the one typed 300404670. That one also counts for its language without the region:
      where it is American English, plain English is "grayscale" too, not "greyscale" (#375).
    - **Any other**: every name counts, those typed 300404670 first. GeoNames and Wikidata type
      one name of an entity so, in its own language or in one of many.

    Nothing of what the records here state is looked up: an authority names its types and
    languages by their own addresses.
    """
    names = list(iter_names(record, NOTHING_KNOWN))
    if dataset_id in ("ulan", "tgn"):
        return names
    if dataset_id == "aat":
        ranks = [_aat_rank(node) for node in iter_name_nodes(record)]
        names = [
            names[index] if ranks[index] else _for_whole_language(names[index])
            for index in sorted(range(len(names)), key=ranks.__getitem__)
        ]
    else:
        names.sort(key=lambda name: not name.primary)
    return [name._replace(primary=True) for name in names]


def default_label(labels: dict[str, str], fallback: str, dataset_id: str, language: str) -> str:
    """The row's default label: in ``language``, else the dataset's language, else ``fallback``.

    For AAT, ``fallback`` is the answer already: the best term in ``language``, else the one typed
    300404670 (``sidecar_names``).
    """
    if dataset_id == "aat":
        return fallback
    found = default_label_from_labels(labels, language, SOURCE_LANGUAGES.get(dataset_id))
    return found or fallback


def build_entity(
    document: dict[str, Any],
    *,
    dataset_id: str,
    graph: str,
    context_version: int,
    label_language: str,
) -> BuiltEntity | tuple[str, list[str]]:
    """One parsed record → its ``BuiltEntity``, or ``(code, details)`` when it is rejected."""
    cleaned = clean_ids(document)
    if cleaned.invalid:
        return INVALID_ID, list(cleaned.invalid)[:20]
    record = cleaned.document
    uri: str = record["id"]
    type_name: str = record["type"]
    if class_iri(type_name, context_version) is None:
        return UNKNOWN_CLASS, [type_name]
    stored = assign_node_iris(record, uri, node_minter(uri))
    try:
        lines = expand_to_ntriples(stored, context_version, record_uri=uri)
    except ExpansionError as error:
        return EXPANSION_FAILED, [f"{type(error).__name__}: {error}"[:500]]
    labels, fallback = labels_from_names(sidecar_names(stored, dataset_id), stored, label_language)
    pairs = sorted(
        (concept, metatype)
        for concept, metatypes in inline_metatypes(record).items()
        for metatype in metatypes
    )
    return BuiltEntity(
        uri=uri,
        type=type_name,
        labels=orjson.dumps(labels, option=orjson.OPT_SORT_KEYS).decode("utf-8"),
        default_label=default_label(labels, fallback, dataset_id, label_language),
        primary_classification=primary_classification(record),
        metatypes=pairs,
        facts=facts_of(type_name, record),
        triples=len(lines),
        nquads="".join(f"{as_quad(line, graph)}\n" for line in sorted(lines)),
    )


def build_batch(
    lines: Iterable[tuple[int, str]],
    dataset_id: str,
    graph: str,
    context_version: int,
    label_language: str,
) -> BuiltBatch:
    """Worker entry point: build every ``(line number, text)`` of a batch (module docstring)."""
    cpu0 = time.process_time()
    entities: list[BuiltEntity] = []
    rejected: list[Rejected] = []
    for number, text in lines:
        document = parse_line(text)
        if document is None:
            rejected.append(Rejected(number, NOT_A_RECORD, None, []))
            continue
        try:
            built = build_entity(
                document,
                dataset_id=dataset_id,
                graph=graph,
                context_version=context_version,
                label_language=label_language,
            )
        except Exception as error:  # noqa: BLE001 - one record must not stop a load of millions
            detail = f"{type(error).__name__}: {error}"[:500]
            rejected.append(Rejected(number, EXPANSION_FAILED, document.get("id"), [detail]))
            continue
        if isinstance(built, BuiltEntity):
            entities.append(built)
            continue
        code, details = built
        rejected.append(Rejected(number, code, document.get("id"), details))
    return BuiltBatch(entities, rejected, time.process_time() - cpu0)
