"""The index form of canonical lines: integers QLever cannot hold (issue #293, ADR-0069)."""

from __future__ import annotations

import gzip
import json
from typing import Any

import pyoxigraph as ox
import pytest

from lae.bootstrap.export import expand_batch, expand_record
from lae.rdf import expand_to_ntriples, kept_numbers
from lae.rdf.canonical import is_canonical_line
from lae.rdf.index_form import (
    INTEGER_TYPES,
    QLEVER_INT_MAX,
    QLEVER_INT_MIN,
    held_double,
    index_line,
    index_lines,
    index_value,
)
from lae.rdf.search_form import search_quads
from lae.sidecar.build import as_quad
from lae.sparql.updates import build_graph_insert, build_update
from lae.sync.audit import cell_term, triples_of

XSD = "http://www.w3.org/2001/XMLSchema#"
S = "<https://example.org/id/1>"
P = "<https://example.org/p>"
URI = "https://example.org/object/1"
CONTEXT = "https://linked.art/ns/v1/linked-art.json"


def typed(lexical: str, datatype: str = "integer") -> str:
    return f'{S} {P} "{lexical}"^^<{XSD}{datatype}> .'


def measured(*values: Any) -> dict[str, Any]:
    """A ``HumanMadeObject`` with one ``Dimension`` per value, every node with its node IRI."""
    return {
        "@context": CONTEXT,
        "id": URI,
        "type": "HumanMadeObject",
        "_label": "Measured",
        "dimension": [
            {
                "id": f"{URI}/node/0190a000-0000-7000-8000-00000000000{n}",
                "type": "Dimension",
                "value": value,
                "unit": {"id": "http://vocab.getty.edu/aat/300379098", "type": "MeasurementUnit"},
            }
            for n, value in enumerate(values)
        ],
    }


@pytest.mark.parametrize(
    "value", [0, 7, -7, QLEVER_INT_MAX, QLEVER_INT_MIN, 2**53 + 1, -(2**53) - 1]
)
def test_an_integer_qlever_holds_is_unchanged(value: int) -> None:
    line = typed(str(value))
    assert index_line(line) == line
    assert index_value(value) == value and isinstance(index_value(value), int)


@pytest.mark.parametrize(
    ("value", "digits"),
    [
        (QLEVER_INT_MAX + 1, str(2**59)),  # QLever 0.6.0 reads it back as -2**59
        (QLEVER_INT_MIN - 1, str(-(2**59) - 1)),
        (2**63 - 1, str(2**63 - 1)),  # read back as -1
        (-(2**63), str(-(2**63))),  # read back as 0
        (2**64 - 1, str(2**64 - 1)),  # refused: the build fails, the update is answered 400
    ],
)
def test_an_integer_qlever_cannot_hold_becomes_a_decimal(value: int, digits: str) -> None:
    line = typed(str(value))
    indexed = index_line(line)
    assert indexed == f'{S} {P} "{digits}"^^<{XSD}decimal> .'
    assert is_canonical_line(indexed)
    assert index_line(indexed) == indexed  # idempotent
    assert index_value(value) == float(value)  # the lowest four mantissa bits are zero


@pytest.mark.parametrize(
    ("value", "held"),
    [
        # What QLever 0.6.0 answered for the decimal (review of #296): a double of 60 bits.
        (2**59 + 128, 2**59),
        (576460752303423999, 2**59),
        (2**64 - 2049, 18446744073709518848),
        (12345678901234567890, 12345678901234565120),
        (123456789012345678901, 123456789012345520128),
        (-(2**63) + 1025, -9223372036854759424),
        (-(2**59) - 129, -(2**59)),
        (999999999999999999999, 10**21),
    ],
)
def test_the_index_holds_a_double_of_60_bits(value: int, held: int) -> None:
    """QLever drops the lowest four mantissa bits of the nearest double (towards zero)."""
    assert index_value(value) == held and isinstance(index_value(value), float)
    assert held_double(float(value)) == held
    assert held_double(float(held)) == held  # idempotent
    ((key, _),) = triples_of([typed(str(value))]).items()
    assert key[2] == cell_term(f'"{held}.0"^^<{XSD}decimal>')  # as QLever answers it
    assert key[2] == cell_term(index_line(typed(str(value))).split(" ", 2)[2][:-2])
    # A value the index would hold as another double is still a mismatch.
    other = float(held) * (1 + 2**-47)
    assert key[2] != cell_term(f'"{other:.1f}"^^<{XSD}decimal>')


def test_held_double_leaves_what_qlever_holds_exactly() -> None:
    for value in (0.0, -0.0, 0.5, 2.0**70, -(2.0**59), float("inf"), float("-inf")):
        assert held_double(value) == value
    assert held_double(59.4) == 59.39999999999998 and held_double(-59.4) == -59.39999999999998
    assert index_value(10**400) == float("inf") and index_value(-(10**400)) == float("-inf")


def test_sign_and_leading_zeros_are_dropped_only_from_a_rewritten_literal() -> None:
    assert index_line(typed("+0005")) == typed("+0005")
    assert index_line(typed("-00000576460752303423489")) == typed("-576460752303423489", "decimal")
    assert index_line(typed("+576460752303423488")) == typed("576460752303423488", "decimal")
    assert index_line(typed("-0")) == typed("-0")
    huge = "9" * 5000  # more digits than int() reads from text by default
    assert index_line(typed(huge)) == typed(huge, "decimal")
    assert index_line(typed("0" * 30 + "12")) == typed("0" * 30 + "12")


@pytest.mark.parametrize("datatype", sorted(INTEGER_TYPES))
def test_every_integer_datatype_is_rewritten(datatype: str) -> None:
    name = datatype.removeprefix(XSD)
    assert index_line(typed(str(2**64 - 1), name)) == typed(str(2**64 - 1), "decimal")
    assert index_line(typed("12", name)) == typed("12", name)


@pytest.mark.parametrize(
    "line",
    [
        typed("18446744073709551615", "decimal"),
        typed("1.8446744073709552E19", "double"),
        typed("18446744073709551615", "string"),
        typed("2026-01-01T00:00:00Z", "dateTime"),
        typed("not a number", "long"),
        f'{S} {P} "18446744073709551615" .',
        f'{S} {P} "18446744073709551615"@en .',
        f"{S} {P} <https://example.org/18446744073709551615> .",
        # The text of a literal that looks like an integer literal is not one.
        f'{S} {P} "x \\"18446744073709551615\\"^^<{XSD}integer> ." .',
        f'{S} {P} "x \\"18446744073709551615\\"^^<{XSD}integer> ."^^<https://example.org/t> .',
    ],
)
def test_every_other_line_is_unchanged(line: str) -> None:
    assert is_canonical_line(line)
    assert index_line(line) == line


def test_a_record_with_a_large_dimension_expands_to_an_integer_and_is_indexed_as_a_decimal() -> (
    None
):
    """The canonical lines (revisions, diffs) keep ``xsd:integer``; the index gets a decimal."""
    lines = expand_to_ntriples(measured(2**64 - 1, 2**59, QLEVER_INT_MAX), 1)
    values = {line for line in lines if "P90_has_value" in line}
    assert {line.split('"')[1] for line in values} == {
        str(2**64 - 1),
        str(2**59),
        str(QLEVER_INT_MAX),
    }
    assert all(f"<{XSD}integer>" in line for line in values)
    indexed = {index_line(line) for line in values}
    assert sum(f"<{XSD}decimal>" in line for line in indexed) == 2
    for line in indexed:
        ((quad),) = ox.parse(line.encode(), format=ox.RdfFormat.N_TRIPLES)
        assert isinstance(quad.object, ox.Literal)


def test_the_export_writes_the_index_form_and_expand_record_the_canonical_lines() -> None:
    data = json.dumps(measured(2**64 - 1, 12))
    batch = expand_batch([(URI, data, 1)], compress=True)
    written = gzip.decompress(batch.data).decode().splitlines()
    canonical, _ = expand_record(URI, data, 1)
    search = search_quads(URI, canonical)
    assert batch.failures == [] and batch.triples == len(canonical)
    assert written == [*index_lines(canonical), *search] and len(search) == batch.search_triples
    assert f'"{2**64 - 1}"^^<{XSD}decimal> .' in "\n".join(written)
    assert f'"{2**64 - 1}"^^<{XSD}integer> .' in "\n".join(canonical)
    assert f'"12"^^<{XSD}integer> .' in "\n".join(written)


def test_updates_send_the_index_form_on_both_sides() -> None:
    big, small = typed(str(2**64 - 1)), typed("5")
    other = f'{S} <https://example.org/q> "{2**60}"^^<{XSD}integer> .'
    text = build_update([big, small], [other])
    assert f"<{XSD}integer>" in text  # the small one
    assert f'"{2**64 - 1}"^^<{XSD}decimal>' in text
    assert f'"{2**60}"^^<{XSD}decimal>' in text
    assert f'"{2**64 - 1}"^^<{XSD}integer>' not in text
    # Deleting what an insert wrote names the same index triple.
    assert build_update([big], []) == build_update([], [big]).replace("INSERT", "DELETE")
    graph = build_graph_insert("urn:graph:sidecar:test", [big])
    assert f'"{2**64 - 1}"^^<{XSD}decimal>' in graph


def test_two_lines_with_one_index_form_on_both_sides_of_an_update() -> None:
    """The same large integer as ``xsd:integer`` and ``xsd:long``: one triple in the index. The
    delete runs first, so the inserted value stays."""
    old, new = typed(str(2**64 - 1)), typed(str(2**64 - 1), "long")
    indexed = index_line(old)
    assert build_update([old], [new]) == (
        f"DELETE DATA {{\n{indexed}\n}} ;\nINSERT DATA {{\n{indexed}\n}}"
    )
    assert build_update([], [old, new]) == f"INSERT DATA {{\n{indexed}\n}}"


def test_sidecar_quads_are_in_the_index_form() -> None:
    quad = as_quad(typed(str(2**64 - 1)), "urn:graph:sidecar:test")
    assert quad == f'{S} {P} "{2**64 - 1}"^^<{XSD}decimal> <urn:graph:sidecar:test> .'
    assert as_quad(typed("5"), "urn:g") == f'{S} {P} "5"^^<{XSD}integer> <urn:g> .'


def test_the_audit_compares_a_large_integer_with_the_double_the_index_holds() -> None:
    """QLever answers the decimal as an ``xsd:double``; a wrapped integer (an index built before
    the fix) is a mismatch."""
    for value in (2**64 - 1, 2**59, -(2**63)):
        ((key, _),) = triples_of([typed(str(value))]).items()
        assert key[2] == cell_term(f'"{float(value)!r}"^^<{XSD}double>')
        assert key[2] == cell_term(f'"{float(value):.1f}"^^<{XSD}double>')
    ((key, _),) = triples_of([typed(str(2**59))]).items()
    assert key[2] != cell_term(f'"{-(2**59)}"^^<{XSD}int>')  # 2**59 wrapped
    ((key, _),) = triples_of([typed(str(QLEVER_INT_MAX))]).items()
    assert key[2] == cell_term(f'"{QLEVER_INT_MAX}"^^<{XSD}int>')  # exact
    assert key[2] != cell_term(f'"{float(QLEVER_INT_MAX)!r}"^^<{XSD}double>')


def test_kept_numbers_skips_what_expansion_drops() -> None:
    doc = measured(2**64 - 1)
    doc["classified_as"] = [
        {"id": "http://vocab.getty.edu/aat/300033618", "type": "Type", "value": 2**64 - 1}
    ]
    doc["dimension"][0]["assigned_by"] = [{"type": "AttributeAssignment", "flag": True}]
    assert kept_numbers(doc, URI) == [(("dimension", 0, "value"), 2**64 - 1)]
