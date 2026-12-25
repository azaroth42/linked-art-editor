"""SHACL validation and the mapping of results to JSON paths (``lae.validation.shacl``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import structlog
from rdflib import Graph, URIRef

from lae.ids import derived_node_iri
from lae.validation import shacl
from lae.validation.shacl import (
    LAE,
    SH,
    ShapesError,
    all_shape_codes,
    build_index,
    class_iri,
    load_shapes,
    reference_classes,
    shape_codes,
    shapes_graph,
    validate_shacl,
)
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.validation.conftest import SHAPE_CASES, apply, base, found, with_node_iris

CRM = "http://www.cidoc-crm.org/cidoc-crm/"
RETIRED_CODES = {"LAE-SHACL-009", "LAE-SHACL-010"}
ACTIVITY_PARTS = [
    "Acquisition",
    "Activity",
    "Encounter",
    "Move",
    "Payment",
    "RightAcquisition",
    "TransferOfCustody",
]
PREFIXES = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix crm: <http://www.cidoc-crm.org/cidoc-crm/> .
@prefix lae: <urn:lae:ns:> .
@prefix laes: <urn:lae:shape:> .
"""


def run(doc: dict[str, Any], referenced_types: dict[str, str] | None = None) -> list[Any]:
    return validate_shacl(with_node_iris(doc), doc["id"], referenced_types or {}, NOTHING_KNOWN)


# --- shapes ---------------------------------------------------------------------------------


def test_every_targeted_shape_has_one_code_unique_unless_shared() -> None:
    shapes = shapes_graph()
    codes = shape_codes(shapes)
    shared = {str(code) for code in shapes.objects(None, LAE.sharedCode)}
    assert shared == {f"LAE-SHACL-{n:03d}" for n in range(22, 28)}
    own = [code for code in codes.values() if code not in shared]
    assert len(own) == len(set(own)) == 19
    assert set(codes.values()) == {f"LAE-SHACL-{n:03d}" for n in (*range(1, 9), *range(11, 28))}
    assert all(shacl.shape_params(shapes, shape) for shape, code in codes.items() if code in shared)
    assert not RETIRED_CODES & all_shape_codes()
    assert "LAE-SHACL-000" in all_shape_codes()


def test_shapes_have_no_datetime_checks() -> None:
    shapes = shapes_graph()
    xsd_datetime = "http://www.w3.org/2001/XMLSchema#dateTime"
    assert not [o for o in shapes.objects(None, SH.datatype) if str(o) == xsd_datetime]
    assert not list(shapes.subject_objects(SH.lessThanOrEquals))
    assert not list(shapes.subject_objects(SH.lessThan))


def test_every_shape_has_an_english_message() -> None:
    shapes = shapes_graph()
    for shape in shape_codes(shapes):
        messages = list(shapes.objects(shape, SH.message))
        for constraint in shapes.objects(shape, SH.sparql):
            messages.extend(shapes.objects(constraint, SH.message))
        assert [m for m in messages if getattr(m, "language", None) == "en"], shape


def test_cases_cover_every_code() -> None:
    expected = {code for case in SHAPE_CASES["cases"] for code, _, _ in case["expect"]}
    assert expected == all_shape_codes() - {"LAE-SHACL-000"}


@pytest.mark.parametrize(
    ("turtle", "message"),
    [
        ("laes:a sh:targetClass crm:E21_Person ; sh:path crm:P1 ; sh:minCount 1 .", "exactly one"),
        (
            'laes:a sh:targetClass crm:E21_Person ; lae:code "LAE-SHACL-900", "LAE-SHACL-901" .',
            "exactly one",
        ),
        ('laes:a sh:targetClass crm:E21_Person ; lae:code "SHACL-1" .', "exactly one"),
        (
            'laes:a sh:targetClass crm:E21_Person ; lae:code "LAE-SHACL-900" .\n'
            'laes:b sh:targetObjectsOf crm:P1 ; lae:code "LAE-SHACL-900" .',
            "already used",
        ),
        ('laes:a sh:targetClass crm:E21_Person ; lae:code "LAE-SHACL-000" .', "already used"),
        ('[] sh:targetClass crm:E21_Person ; lae:code "LAE-SHACL-900" .', "blank node"),
        (
            'laes: lae:sharedCode "LAE-SHACL-900" .\n'
            'laes:a sh:targetClass crm:E21_Person ; lae:code "LAE-SHACL-900" .',
            "needs lae:params",
        ),
        (
            'laes: lae:sharedCode "LAE-SHACL-900" .\n'
            'laes:a sh:targetClass crm:E21_Person ; lae:code "LAE-SHACL-900" ;'
            ' lae:params "[1, 2]" .',
            "one JSON object",
        ),
        (
            'laes:a sh:targetClass crm:E21_Person ; lae:code "LAE-SHACL-900" ;'
            ' lae:params "{not json" .',
            "one JSON object",
        ),
    ],
)
def test_shapes_that_break_the_code_rules_are_refused(
    turtle: str, message: str, tmp_path: Path
) -> None:
    (tmp_path / "bad.ttl").write_text(PREFIXES + turtle)
    with pytest.raises(ShapesError, match=message):
        load_shapes(tmp_path)


def test_a_shared_code_may_be_on_several_shapes_with_params(tmp_path: Path) -> None:
    (tmp_path / "ok.ttl").write_text(
        PREFIXES + 'laes: lae:sharedCode "LAE-SHACL-900" .\n'
        'laes:a sh:targetClass crm:E21_Person ; lae:code "LAE-SHACL-900" ;'
        ' lae:params "{\\"property\\": \\"born\\"}" .\n'
        'laes:b sh:targetClass crm:E74_Group ; lae:code "LAE-SHACL-900" ;'
        ' lae:params "{\\"property\\": \\"formed_by\\"}" .\n'
    )
    shapes = load_shapes(tmp_path)
    assert set(shape_codes(shapes).values()) == {"LAE-SHACL-900"}
    assert shacl.shape_params(shapes, URIRef("urn:lae:shape:b")) == {"property": "formed_by"}


def test_untargeted_shapes_need_no_code(tmp_path: Path) -> None:
    (tmp_path / "ok.ttl").write_text(
        PREFIXES + 'laes:a sh:targetClass crm:E21_Person ; lae:code "LAE-SHACL-900" ;'
        " sh:or ( [ sh:class crm:E21_Person ] ) ."
    )
    assert isinstance(load_shapes(tmp_path), Graph)


# --- cases ----------------------------------------------------------------------------------


@pytest.mark.parametrize("case", SHAPE_CASES["cases"], ids=lambda case: case["name"])
def test_case(case: dict[str, Any]) -> None:
    doc = apply(SHAPE_CASES["bases"][case["base"]], case["set"])
    items = run(doc, case.get("referenced_types"))
    assert found(items) == sorted(tuple(expected) for expected in case["expect"])


def test_severity_comes_from_the_result_not_from_conforms() -> None:
    items = run(base("HumanMadeObject", ["/identified_by", None], ["/dimension/0/unit", None]))
    assert {item.severity for item in items} == {"warning"}
    assert len(items) == 2


def test_message_and_value_params() -> None:
    doc = base(
        "HumanMadeObject",
        ["/made_of/0/type", "Type"],
        ["/dimension/0/value", "50.5 cm"],
    )
    by_code = {item.code: item for item in run(doc)}
    assert by_code["LAE-SHACL-006"].params == {"value": "http://vocab.getty.edu/aat/300015050"}
    assert by_code["LAE-SHACL-006"].message_en == "made_of must refer to a Material."
    assert by_code["LAE-SHACL-007"].params == {"value": "50.5 cm"}


def test_internal_node_iris_never_appear_in_params() -> None:
    """Not as the focus node of a SPARQL result, and not as a value that is a node."""
    doc = base(
        "HumanMadeObject",
        ["/identified_by", None],
        ["/produced_by/type", "Activity"],
        ["/produced_by/timespan/end_of_the_end", None],
        ["/dimension/0/unit", None],
    )
    items = run(doc)
    assert {item.code for item in items} == {
        "LAE-SHACL-001",
        "LAE-SHACL-004",
        "LAE-SHACL-008",
        "LAE-SHACL-014",
        "LAE-SHACL-022",  # the Activity's part is a Production
    }
    # A shared code has the property and the classes of its shape, and nothing about the node.
    shared = {"property": "part", "expected": ACTIVITY_PARTS}
    assert all(item.params == (shared if item.code == "LAE-SHACL-022" else {}) for item in items), [
        item.params for item in items
    ]
    assert "/node/" not in "".join(item.model_dump_json() for item in items)
    assert doc["id"] not in "".join(item.model_dump_json() for item in items)


def test_a_shared_code_takes_its_params_from_the_shape() -> None:
    doc = base(
        "HumanMadeObject",
        ["/current_owner", [{"id": "https://example.org/person/2", "type": "Person"}]],
    )
    (item,) = run(doc, {"https://example.org/person/2": "Place"})
    assert (item.code, item.path) == ("LAE-SHACL-022", "/current_owner/0")
    assert item.params == {
        "property": "current_owner",
        "expected": ["Group", "Person"],
        "value": "https://example.org/person/2",
    }
    assert item.message_en == "current_owner must refer to: Group, Person."


def test_class_unions_replace_an_or_of_classes_only() -> None:
    shapes = Graph().parse(
        data=PREFIXES
        + """
        @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
        laes:a sh:targetClass crm:E7_Activity ; sh:path crm:P14_carried_out_by ;
            sh:or ( [ sh:class crm:E74_Group ] [ sh:class crm:E21_Person ] ) .
        laes:b sh:targetClass crm:E7_Activity ; sh:path crm:P11_had_participant ;
            sh:or ( [ sh:class crm:E21_Person ] [ sh:class crm:E74_Group ] ) .
        laes:c sh:targetClass crm:E54_Dimension ; sh:path crm:P90_has_value ;
            sh:or ( [ sh:datatype xsd:integer ] [ sh:datatype xsd:double ] ) .
        laes:d sh:targetClass crm:E7_Activity ; sh:path crm:P7_took_place_at ;
            sh:or ( [ sh:class crm:E53_Place ; sh:message "x" ] ) .
        """,
        format="turtle",
    )
    run_shapes = shacl.class_unions(shapes)
    union = run_shapes.graph.value(URIRef("urn:lae:shape:a"), SH["class"])
    assert str(union).startswith(shacl.UNION_NAMESPACE)
    assert run_shapes.graph.value(URIRef("urn:lae:shape:b"), SH["class"]) == union
    assert run_shapes.graph.value(URIRef("urn:lae:shape:a"), SH["or"]) is None
    for kept in ("c", "d"):
        assert run_shapes.graph.value(URIRef(f"urn:lae:shape:{kept}"), SH["or"]) is not None
    assert run_shapes.union_types == {
        CRM + "E21_Person": (str(union),),
        CRM + "E74_Group": (str(union),),
    }
    assert shapes.value(URIRef("urn:lae:shape:a"), SH["class"]) is None  # loaded graph unchanged
    person = f"<https://example.org/p> <{shacl._RDF_TYPE}> <{CRM}E21_Person> ."
    other = f"<https://example.org/x> <{shacl._RDF_TYPE}> <{CRM}E53_Place> ."
    assert shacl.union_type_lines({person, other}, run_shapes.union_types) == {
        f"<https://example.org/p> <{shacl._RDF_TYPE}> <{union}> ."
    }


def test_an_embedded_nodes_own_id_gets_the_nodes_classes() -> None:
    """ADR-0021: the id an embedded node brought with it is typed like the node, once."""
    node, own, other = "<urn:n>", "<https://example.org/own>", "<https://example.org/ref>"
    visual = f"<{CRM}E36_Visual_Item>"
    lines = {
        f"{node} <{shacl._RDF_TYPE}> {visual} .",
        f"{node} <{shacl.LA_EQUIVALENT}> {own} .",
        f"{node} <{shacl.LA_EQUIVALENT}> {other} .",
        f"{other} <{shacl._RDF_TYPE}> <{CRM}E21_Person> .",  # a typed reference keeps its class
    }
    assert shacl.own_id_type_lines(lines) == {f"{own} <{shacl._RDF_TYPE}> {visual} ."}


def test_a_literal_that_quotes_a_triple_is_not_read_as_one() -> None:
    """Only the predicate of a line counts: text inside a literal never adds a type line."""
    union = "urn:lae:class-union:x"
    quoted = f"<{shacl._RDF_TYPE}> <{CRM}E21_Person> and <{shacl.LA_EQUIVALENT}> <urn:y>"
    lines = {
        f'<urn:n> <{CRM}P190_has_symbolic_content> "a {quoted} b" .',
        f"<urn:n> <{shacl._RDF_TYPE}> <{CRM}E33_Linguistic_Object> .",
    }
    assert shacl.union_type_lines(lines, {CRM + "E21_Person": (union,)}) == set()
    assert shacl.own_id_type_lines(lines) == set()


@pytest.mark.parametrize(
    "content",
    [
        f"see <{shacl._RDF_TYPE}> <{CRM}E21_Person> for the class",
        f"see <{shacl._RDF_TYPE}> <{CRM}E21_Person",
        f"same as <{shacl.LA_EQUIVALENT}> <https://example.org/x> here",
    ],
)
def test_a_statement_that_quotes_a_triple_validates(content: str) -> None:
    """Such a line was once copied into the data graph, which the store then refused whole
    (``LAE-SHACL-000``, a violation that blocks publish) (review of #248)."""
    statement = {"type": "LinguisticObject", "content": content}
    assert run(base("HumanMadeObject", ["/referred_to_by", [statement]])) == []


def test_results_are_the_same_on_every_run() -> None:
    doc = base("HumanMadeObject", ["/identified_by", None], ["/made_of/0/type", "Type"])
    assert found(run(doc)) == found(run(doc))


# --- data graph -----------------------------------------------------------------------------


def test_class_iri_comes_from_the_pinned_context() -> None:
    assert class_iri("Material", 1) == CRM + "E57_Material"
    assert class_iri("HumanMadeObject", 1) == CRM + "E22_Human-Made_Object"
    assert class_iri("Currency", 1) == CRM + "E98_Currency"
    assert class_iri("NoSuchClass", 1) is None


def test_entity_labels_type_wins_over_the_declared_type() -> None:
    material = "http://vocab.getty.edu/aat/300015050"
    assert found(run(base(), {material: "Place"})) == [("LAE-SHACL-006", "violation", "/made_of/0")]
    declared_wrong = base("HumanMadeObject", ["/made_of/0/type", "Type"])
    assert run(declared_wrong, {material: "Material"}) == []
    # A class name the context does not know types nothing, so the constraint fails.
    assert found(run(base(), {material: "NoSuchClass"})) == [
        ("LAE-SHACL-006", "violation", "/made_of/0")
    ]


@pytest.mark.parametrize(
    ("known", "declared", "expected"),
    [
        (None, {"Person"}, {"Person"}),
        (None, set(), set()),
        (None, {"Material"}, {"Material", "Type"}),
        (None, {"Person", "Group"}, {"Person", "Group"}),
        ("Place", {"Material"}, {"Place"}),
        ("Person", {"Group"}, {"Person"}),
        # The registry knows AAT concepts only as Type: a declared subclass of Type stands.
        ("Type", {"Material"}, {"Type", "Material"}),
        ("Type", {"Language", "Type"}, {"Type", "Language"}),
        ("Type", {"Person"}, {"Type"}),
        ("Type", set(), {"Type"}),
        # The registry is specific: a different declared subclass does not.
        ("Language", {"Material"}, {"Language", "Type"}),
        ("Material", {"Type"}, {"Material", "Type"}),
    ],
)
def test_reference_classes(known: str | None, declared: set[str], expected: set[str]) -> None:
    assert reference_classes(known, declared) == expected


def test_a_type_in_the_registry_does_not_contradict_a_declared_subclass_of_type() -> None:
    """Every AAT concept is a plain ``Type`` in ``entity_labels`` (``lae.bootstrap.aat``)."""
    doc = base()
    seeded = {
        doc["made_of"][0]["id"]: "Type",
        doc["identified_by"][0]["language"][0]["id"]: "Type",
        doc["dimension"][0]["unit"]["id"]: "Type",
    }
    assert run(doc, seeded) == []
    # But a Type that the record itself only calls a Type is still not a Material.
    declared_type = base("HumanMadeObject", ["/made_of/0/type", "Type"])
    assert found(run(declared_type, seeded)) == [("LAE-SHACL-006", "violation", "/made_of/0")]


def test_a_subclass_of_type_is_a_type() -> None:
    """``broader`` accepts any concept class; a Material reference is one without ``sh:or`` too."""
    index = build_index(with_node_iris(base()), base()["id"])
    lines = shacl.reference_type_triples(index, {}, 1)
    material = base()["made_of"][0]["id"]
    assert f"<{material}> <{shacl._RDF_TYPE}> <{CRM}E57_Material> ." in lines
    assert f"<{material}> <{shacl._RDF_TYPE}> <{CRM}E55_Type> ." in lines


def test_every_declared_type_of_a_reference_counts_whatever_the_order() -> None:
    person = {"id": "https://example.org/actor/1", "type": "Person"}
    group = {"id": "https://example.org/actor/1", "type": "Group"}
    for first, second in ((person, group), (group, person)):
        doc = base()
        doc["produced_by"]["carried_out_by"] = [dict(first)]
        doc["produced_by"]["part"][0]["carried_out_by"] = [dict(second)]
        index = build_index(with_node_iris(doc), doc["id"])
        assert index.reference_types["https://example.org/actor/1"] == {"Person", "Group"}


def test_a_referenced_entity_is_never_a_focus_node() -> None:
    """The parent object is a HumanMadeObject in the graph, but its names are not ours to judge."""
    doc = base()
    doc["part_of"] = {"id": "https://example.org/object/0", "type": "HumanMadeObject"}
    doc["made_of"][0]["classified_as"] = [{"id": "https://example.org/x", "type": "Type"}]
    assert run(doc) == []


def test_an_embedded_object_is_a_focus_node() -> None:
    doc = base()
    doc["part"] = [{"type": "HumanMadeObject", "_label": "Frame", "made_of": doc["made_of"]}]
    assert found(run(doc)) == [("LAE-SHACL-001", "warning", "/part/0/identified_by")]


def test_a_typical_member_of_a_set_needs_no_name() -> None:
    """Issue #203: the typical member of a set (``members_exemplified_by``) describes the set's
    members rather than being an object of its own, so LAE-SHACL-001 does not ask it for a
    Name. An object embedded inside it (a ``part`` of the member) still gets the warning."""
    member = {
        "type": "HumanMadeObject",
        "classified_as": [{"id": "http://vocab.getty.edu/aat/300033618", "type": "Type"}],
        "produced_by": {
            "type": "Production",
            "carried_out_by": [{"id": "https://example.org/person/manet", "type": "Person"}],
        },
    }
    doc = {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": "https://example.org/set/1",
        "type": "Set",
        "_label": "Exhibition objects",
        "members_exemplified_by": [member],
    }
    assert run(doc) == []
    member["part"] = [{"type": "HumanMadeObject", "_label": "Frame", "made_of": base()["made_of"]}]
    assert found(run(doc)) == [
        ("LAE-SHACL-001", "warning", "/members_exemplified_by/0/part/0/identified_by")
    ]


def test_a_node_of_another_record_is_not_ours() -> None:
    """An internal node IRI of a different record is a foreign id like any other."""
    doc = base()
    doc["dimension"][0]["id"] = (
        "https://example.org/object/2/node/0196f3c1-7a2b-7c3d-8e4f-5a6b7c8d9e0f"
    )
    doc["dimension"][0]["value"] = "wide"
    assert found(run(doc)) == [("LAE-SHACL-007", "violation", "/dimension/0/value")]


# --- node index and paths -------------------------------------------------------------------


def test_index_maps_every_subject_to_its_json_pointer() -> None:
    doc = with_node_iris(base())
    index = build_index(doc, doc["id"])
    assert index.path_of(doc["id"]) == ""
    assert index.path_of(doc["identified_by"][1]["id"]) == "/identified_by/1"
    assert index.path_of(doc["produced_by"]["id"]) == "/produced_by"
    assert index.path_of(doc["produced_by"]["timespan"]["id"]) == "/produced_by/timespan"
    assert index.path_of(doc["produced_by"]["part"][0]["id"]) == "/produced_by/part/0"
    assert index.path_of("https://example.org/person/1") is None
    assert index.reference_types["https://example.org/person/1"] == {"Person"}
    assert index.reference_types["http://vocab.getty.edu/aat/300015050"] == {"Material"}
    assert len(index.nodes) == 8


def test_index_uses_derived_iris_for_embedded_nodes_with_their_own_id() -> None:
    """ADR-0021: such a node is a subject under ``<record>/node/<uuidv5(id)>``."""
    doc = base()
    doc["identified_by"][0]["id"] = "https://example.org/name/1"
    doc["produced_by"]["id"] = "https://example.org/production/1"
    # The same foreign id again, as a bare pointer to the embedded node.
    doc["referred_to_by"] = [
        {
            "type": "LinguisticObject",
            "content": "About the making",
            "refers_to": [{"id": "https://example.org/production/1", "type": "Production"}],
        }
    ]
    doc = with_node_iris(doc)
    index = build_index(doc, doc["id"])
    name = derived_node_iri(doc["id"], "https://example.org/name/1")
    production = derived_node_iri(doc["id"], "https://example.org/production/1")
    assert index.path_of(name) == "/identified_by/0"
    assert index.path_of(production) == "/produced_by"
    assert "https://example.org/name/1" not in index.nodes
    assert "https://example.org/production/1" not in index.reference_types
    assert index.path_of(doc["produced_by"]["part"][0]["id"]) == "/produced_by/part/0"


def test_the_node_is_the_occurrence_with_content_wherever_it_comes() -> None:
    doc = base()
    doc["referred_to_by"] = [
        {
            "type": "LinguisticObject",
            "content": "About the making",
            "refers_to": [{"id": "https://example.org/production/1", "type": "Production"}],
        }
    ]
    doc["produced_by"]["id"] = "https://example.org/production/1"
    # Put the pointer before the node in document order.
    doc = {key: doc[key] for key in ("@context", "id", "type", "_label", "referred_to_by")} | doc
    assert list(doc).index("referred_to_by") < list(doc).index("produced_by")
    doc = with_node_iris(doc)
    index = build_index(doc, doc["id"])
    production = derived_node_iri(doc["id"], "https://example.org/production/1")
    assert index.path_of(production) == "/produced_by"


def test_a_typed_pointer_to_an_internal_node_is_not_the_node() -> None:
    """``{"id": <node IRI>, "type": ...}`` before the node in document order."""
    doc = with_node_iris(base())
    production = doc["produced_by"]["id"]
    statement = {
        "type": "LinguisticObject",
        "content": "About the making",
        "refers_to": [{"id": production, "type": "Production"}],
    }
    head = {key: doc[key] for key in ("@context", "id", "type", "_label")}
    doc = with_node_iris(head | {"referred_to_by": [statement]} | doc)
    assert list(doc).index("referred_to_by") < list(doc).index("produced_by")
    index = build_index(doc, doc["id"])
    assert index.path_of(production) == "/produced_by"
    doc["produced_by"]["carried_out_by"] = [{"id": "https://example.org/place/1", "type": "Place"}]
    assert found(validate_shacl(doc, doc["id"], {}, NOTHING_KNOWN)) == [
        ("LAE-SHACL-005", "violation", "/produced_by/carried_out_by/0")
    ]


def test_a_reference_that_is_not_an_iri_under_an_undefined_property_is_inert() -> None:
    """Expansion drops the property, so the bad id must not reach the data graph either."""
    doc = with_node_iris(base())
    doc["x_custom"] = [
        {"id": "not an <iri>", "type": "Type"},
        {"id": "also\u00a0not", "type": "Type"},
    ]
    assert validate_shacl(doc, doc["id"], {"not an <iri>": "Material"}, NOTHING_KNOWN) == []


def test_paths_through_embedded_nodes_with_their_own_ids() -> None:
    doc = base()
    doc["produced_by"]["id"] = "https://example.org/production/1"
    doc["produced_by"]["part"][0]["id"] = "https://example.org/production/1/part/1"
    doc["produced_by"]["part"][0]["carried_out_by"].append(
        {"id": "https://example.org/place/1", "type": "Place"}
    )
    assert found(run(doc)) == [
        ("LAE-SHACL-005", "violation", "/produced_by/part/0/carried_out_by/1")
    ]


def test_a_value_that_occurs_twice_is_located_by_the_path_that_reaches_it() -> None:
    """The same place is a valid ``took_place_at`` and an invalid ``carried_out_by``."""
    place = {"id": "https://example.org/place/1", "type": "Place"}
    doc = base()
    doc["current_location"] = dict(place)
    doc["produced_by"]["took_place_at"] = [dict(place)]
    doc["produced_by"]["part"].append({"type": "Production", "carried_out_by": [dict(place)]})
    assert found(run(doc)) == [
        ("LAE-SHACL-005", "violation", "/produced_by/part/1/carried_out_by/0")
    ]


def test_a_value_reached_in_several_places_is_reported_at_each() -> None:
    """SHACL reports a value node once per focus node. The same wrong actor on the production
    and on two of its parts is three places to correct, in an order that never changes."""
    actor = {"id": "https://example.org/actor/9", "type": "Person"}
    doc = base()
    doc["produced_by"]["carried_out_by"] = [dict(actor)]
    doc["produced_by"]["part"][0]["carried_out_by"].append(dict(actor))
    doc["produced_by"]["part"].append({"type": "Production", "carried_out_by": [dict(actor)]})
    items = run(doc, {actor["id"]: "Place"})
    assert [(item.code, item.path) for item in items] == [
        ("LAE-SHACL-005", "/produced_by/carried_out_by/0"),
        ("LAE-SHACL-005", "/produced_by/part/0/carried_out_by/1"),
        ("LAE-SHACL-005", "/produced_by/part/1/carried_out_by/0"),
    ]
    assert {item.params["value"] for item in items} == {actor["id"]}


def test_a_literal_is_matched_after_rdflib_normalised_it() -> None:
    from rdflib import Literal as RdfLiteral
    from rdflib import URIRef as RdfIri

    integer = "http://www.w3.org/2001/XMLSchema#integer"
    stored = shacl.ox.Literal("007", datatype=shacl.ox.NamedNode(integer))
    assert shacl._same_term(stored, RdfLiteral("007", datatype=RdfIri(integer)))
    assert shacl._same_term(stored, RdfLiteral("7", datatype=RdfIri(integer)))
    assert not shacl._same_term(stored, RdfLiteral("8", datatype=RdfIri(integer)))
    assert not shacl._same_term(stored, RdfLiteral("007"))
    tagged = shacl.ox.Literal("oil", language="en")
    assert shacl._same_term(tagged, RdfLiteral("oil", lang="en"))


def test_a_focus_node_in_the_record_namespace_is_never_dropped() -> None:
    """Dropping is for references. A subject of the record that the index somehow lacks keeps
    its finding, at the record; a *reference* into the namespace is still a reference."""
    doc = with_node_iris(base("HumanMadeObject", ["/dimension/0/value", "wide"]))
    index = build_index(doc, doc["id"])
    dimension = doc["dimension"][0]["id"]
    del index.nodes[dimension]
    triples = shacl.expand_or_diagnose(doc, doc["id"], 1)[0]
    assert triples is not None
    items = shacl.run_shapes(triples, index, {}, NOTHING_KNOWN, 1, doc["id"])
    assert found(items) == [("LAE-SHACL-007", "violation", "")]
    assert "/node/" not in items[0].model_dump_json()

    index.reference_types[dimension] = {"Dimension"}
    assert shacl.run_shapes(triples, index, {}, NOTHING_KNOWN, 1, doc["id"]) == []


def test_nested_parts_are_followed() -> None:
    doc = base()
    doc["produced_by"]["part"][0]["part"] = [
        {
            "type": "Production",
            "carried_out_by": [{"id": "https://example.org/place/1", "type": "Place"}],
        }
    ]
    assert found(run(doc)) == [
        ("LAE-SHACL-005", "violation", "/produced_by/part/0/part/0/carried_out_by/0")
    ]


def test_predicate_keys_follow_the_type_scoped_context() -> None:
    skos_broader = "http://www.w3.org/2004/02/skos/core#broader"
    on_type = shacl._predicate_keys(("Type",), 1)
    on_object = shacl._predicate_keys(("HumanMadeObject",), 1)
    on_activity = shacl._predicate_keys(("Activity",), 1)
    assert on_type[skos_broader] == ("broader", "part_of")
    assert on_object[skos_broader] == ("broader",)
    assert on_object[CRM + "P46i_forms_part_of"] == ("part_of",)
    assert on_activity[CRM + "P9i_forms_part_of"] == ("part_of",)
    assert on_object[CRM + "P45_consists_of"] == ("made_of",)
    assert on_object[CRM + "P190_has_symbolic_content"] == ("content",)
    assert on_object[CRM + "P82a_begin_of_the_begin"] == ("begin_of_the_begin",)
    assert shacl._predicate_keys(("NoSuchClass",), 1) == shacl._predicate_keys((), 1)


# --- failures -------------------------------------------------------------------------------


def test_a_record_that_cannot_be_expanded_gives_an_rdf_violation() -> None:
    doc = base()  # no internal node IRIs: its embedded nodes are blank nodes
    (item,) = validate_shacl(doc, doc["id"], {}, NOTHING_KNOWN)
    assert (item.code, item.severity, item.path) == ("LAE-RDF-001", "violation", "")
    assert "blank node" in item.params["detail"]


def test_a_pyshacl_failure_is_a_violation_not_an_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def explode(*args: Any, **kwargs: Any) -> None:
        raise TypeError("'<=' not supported between instances of 'Literal' and 'Literal'")

    monkeypatch.setattr(shacl.pyshacl, "validate", explode)
    (item,) = run(base())
    assert (item.code, item.severity, item.path) == ("LAE-SHACL-000", "violation", "")
    assert "TypeError" in item.params["detail"]


def test_a_result_of_a_shape_without_a_code_is_still_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """README rule 2 broken: a nested property shape is the source shape and has no code."""
    shapes = Graph().parse(
        data=PREFIXES
        + """
        laes:nested a sh:NodeShape ; lae:code "LAE-SHACL-900" ;
            sh:targetClass crm:E22_Human-Made_Object ;
            sh:property [ sh:path crm:P45_consists_of ; sh:maxCount 0 ] .
        """,
        format="turtle",
    )
    monkeypatch.setattr(shacl, "_shapes", lambda: (shapes, shape_codes(shapes)))
    (item,) = run(base())
    assert (item.code, item.severity, item.path) == ("LAE-SHACL-000", "violation", "")
    assert "without lae:code" in item.params["detail"]


def test_shapes_that_cannot_be_loaded_are_a_violation_not_an_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken() -> None:
        raise ShapesError("urn:lae:shape:x must have exactly one lae:code")

    monkeypatch.setattr(shacl, "_shapes", broken)
    (item,) = run(base())
    assert (item.code, item.severity, item.path) == ("LAE-SHACL-000", "violation", "")
    assert "ShapesError" in item.params["detail"]


def test_exceeding_the_budget_is_logged_and_validation_continues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shacl, "SHACL_BUDGET_SECONDS", 0.0)
    # A logger of its own: the module's may have been bound and cached by an earlier test of
    # this process (a validation over the real budget, under ``configure_logging``), and a
    # cached logger keeps the processors of the configuration it was bound under, which
    # ``capture_logs`` does not reach once logging has been configured again.
    monkeypatch.setattr(shacl, "logger", structlog.stdlib.get_logger(shacl.__name__))
    doc = base("HumanMadeObject", ["/identified_by", None])
    with structlog.testing.capture_logs() as logs:
        items = run(doc)
    assert found(items) == [("LAE-SHACL-001", "warning", "/identified_by")]
    (event,) = [log for log in logs if log["event"] == "shacl_budget_exceeded"]
    assert event["log_level"] == "warning"
    assert event["record_uri"] == doc["id"]
    assert event["triples"] > 0 and event["seconds"] >= 0


def test_within_the_budget_nothing_is_logged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shacl, "SHACL_BUDGET_SECONDS", 60.0)
    with structlog.testing.capture_logs() as logs:
        run(base())
    assert logs == []


def test_lae_code_is_declared_as_an_annotation_property() -> None:
    owl_annotation = "http://www.w3.org/2002/07/owl#AnnotationProperty"
    types = {str(o) for o in shapes_graph().objects(LAE.code, None)}
    assert owl_annotation in types
