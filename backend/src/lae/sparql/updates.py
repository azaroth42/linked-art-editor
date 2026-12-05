"""SPARQL 1.1 update strings for the sync worker (spec §3.3; decision A13, ADR-0007).

Both builders write to the default graph, where all local records live. Their input is checked,
so nothing passed in can end a block early and add operations of its own: triples must be
canonical N-Triples lines (``lae.rdf.canonical``), and subjects go through ``iri``.

Lines are sent in their index form (``lae.rdf.index_form``): an integer QLever cannot hold is
written as an ``xsd:decimal``, on both sides of an update alike (ADR-0069).
"""

from __future__ import annotations

from collections.abc import Iterable

from lae.rdf.canonical import check_lines
from lae.rdf.index_form import index_lines
from lae.sparql.terms import iri

_SEPARATOR = " ;\n"


def _data_block(keyword: str, lines: list[str]) -> str:
    return f"{keyword} DATA {{\n" + "".join(f"{line}\n" for line in lines) + "}"


def build_update(delete: Iterable[str], insert: Iterable[str]) -> str:
    """Return ``DELETE DATA { ... } ; INSERT DATA { ... }`` for canonical N-Triples lines.

    Lines are written in their index form (``lae.rdf.index_form``), deduplicated and sorted. An
    empty part is omitted; if both are empty the result is the empty string and there is nothing
    to send. Raises ``ValueError`` for a line that is not canonical, or one that appears on both
    sides (the operations run in order, so the triple would end up inserted whatever the caller
    meant; ``diff_triples`` never produces that). Two different lines with one index form (the
    same large integer under two integer datatypes) are one triple in the index; on both sides
    the delete runs first, so the triple stays, as the inserted line wants.
    """
    deletes = check_lines(delete)
    inserts = check_lines(insert)
    both = set(deletes) & set(inserts)
    if both:
        raise ValueError(f"triple in both delete and insert: {min(both)!r}")
    deletes = sorted(set(index_lines(deletes)))
    inserts = sorted(set(index_lines(inserts)))
    parts = []
    if deletes:
        parts.append(_data_block("DELETE", deletes))
    if inserts:
        parts.append(_data_block("INSERT", inserts))
    return _SEPARATOR.join(parts)


def build_graph_insert(graph: str, lines: Iterable[str]) -> str:
    """Return ``INSERT DATA { GRAPH <graph> { ... } }`` for canonical N-Triples lines.

    For the sidecar datasets (Step 2.14), which live in named graphs. Lines are written in their
    index form, deduplicated and sorted; with none the result is the empty string. Raises
    ``ValueError`` for a line that is not canonical or a graph that is not a writable IRI.
    """
    inserts = sorted(set(index_lines(check_lines(lines))))
    if not inserts:
        return ""
    body = "".join(f"{line}\n" for line in inserts)
    return f"INSERT DATA {{ GRAPH {iri(graph)} {{\n{body}}} }}"


def build_drop_graph(graph: str) -> str:
    """Return ``DROP SILENT GRAPH <graph>`` (no error if the graph has no triples)."""
    return f"DROP SILENT GRAPH {iri(graph)}"


def build_delete_where_subjects(subjects: Iterable[str]) -> str:
    """Return one ``DELETE WHERE { <s> ?p ?o }`` per subject, sorted and joined by ``;``.

    Used instead of a computed diff when the triples in QLever cannot be reproduced exactly
    (ADR-0007). Pass only ``owned_subjects`` of the record: everything about each subject goes.
    Raises ``ValueError`` for a subject that is not a writable IRI.
    """
    return _SEPARATOR.join(
        f"DELETE WHERE {{ {iri(subject)} ?p ?o }}" for subject in sorted(set(subjects))
    )
