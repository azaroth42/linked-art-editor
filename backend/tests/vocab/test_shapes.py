"""The Value Set policy as SHACL (``lae.vocab.shapes``, Phase 2 Step 2.2).

The generated shapes are run with pyshacl over a record's RDF plus the metatype triples of the
concepts it uses (in RDF those come from the concepts' own graphs, ADR-0021), and must report
what ``lae.validation.vocab_rules`` reports: the same values, at the strictest severity.
"""

from __future__ import annotations

from typing import Any

import pyshacl
import pytest
from rdflib import RDF, Graph, URIRef

from lae.projection.hydrate import assign_node_iris
from lae.rdf.canonical import canonical_ntriples
from lae.rdf.expand import expand_to_ntriples
from lae.validation.shacl import load_shapes
from lae.validation.vocab_rules import compile_bindings, validate_vocab
from lae.vocab.equivalents import NOTHING_KNOWN
from lae.vocab.service import BundleVocabulary, VocabBundle
from lae.vocab.shapes import (
    HAS_TYPE,
    SH,
    SHAPES_FILE,
    build_shapes_graph,
    predicate_iri,
    write_vocab_shapes,
)
from tests.validation.vocab_bundles import (
    FEMALE,
    GENDER,
    GIVEN_NAME,
    NATIONALITY,
    OCCUPATION,
    PAINTER,
    UNKNOWN,
    binding,
    person,
    person_bundle,
    ref,
    rule_set,
)

SEVERITY = {SH.Violation: "violation", SH.Warning: "warning", SH.Info: "info"}
RANK = {"violation": 0, "warning": 1, "info": 2}
RECORD = "https://data.test/person/1"


def data_graph(document: dict[str, Any], metatypes: dict[str, list[str]]) -> Graph:
    lines = expand_to_ntriples(assign_node_iris(document, RECORD), 1, record_uri=RECORD)
    graph = Graph().parse(data=canonical_ntriples(lines), format="nt")
    for uri, found in metatypes.items():
        for metatype in found:
            graph.add((URIRef(uri), HAS_TYPE, URIRef(metatype)))
    return graph


def shacl_worst(shapes: Graph, data: Graph) -> str | None:
    """The strictest severity pyshacl reports, ``None`` when the data conforms."""
    _, report, _ = pyshacl.validate(data, shacl_graph=shapes, advanced=False)
    # Top-level results only: pyshacl adds nested sh:detail results, without our severity.
    results = report.objects(None, SH.result)
    severities = [SEVERITY[report.value(result, SH.resultSeverity)] for result in results]
    return min(severities, key=RANK.__getitem__) if severities else None


def python_worst(
    bundle: VocabBundle, document: dict[str, Any], metatypes: dict[str, list[str]]
) -> str | None:
    found = validate_vocab(
        document,
        compile_bindings(bundle),
        {},
        {uri: frozenset(values) for uri, values in metatypes.items()},
        NOTHING_KNOWN,
    )
    return min((item.severity for item in found), key=RANK.__getitem__) if found else None


CASES = [
    ("a pinned gender", person(ref(FEMALE)), {FEMALE: [GENDER]}, None),
    ("an unknown gender", person(ref(UNKNOWN)), {UNKNOWN: [GENDER]}, "violation"),
    ("an unknown occupation", person(ref(PAINTER)), {PAINTER: [OCCUPATION]}, "warning"),
    ("an unknown nationality", person(ref(UNKNOWN)), {UNKNOWN: [NATIONALITY]}, "info"),
    ("both: the strictest", person(ref(UNKNOWN)), {UNKNOWN: [OCCUPATION, GENDER]}, "violation"),
    ("unclaimed", person(ref(UNKNOWN)), {}, None),
    ("a listed name part", person(parts=[GIVEN_NAME]), {}, None),
    ("an unknown name part", person(parts=[UNKNOWN]), {}, "warning"),
]


@pytest.mark.parametrize(
    ("document", "metatypes", "expected"),
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_the_shapes_say_what_the_python_rules_say(
    document: dict[str, Any], metatypes: dict[str, list[str]], expected: str | None
) -> None:
    bundle = person_bundle()
    shapes = build_shapes_graph(compile_bindings(bundle), {}, 1)
    assert python_worst(bundle, document, metatypes) == expected
    assert shacl_worst(shapes, data_graph(document, metatypes)) == expected


MATERIAL_TYPE = "http://vocab.getty.edu/aat/300010358"
OAK = "http://vocab.getty.edu/aat/300012264"


def object_with(*uris: str) -> dict[str, Any]:
    return {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": RECORD,
        "type": "HumanMadeObject",
        "_label": "x",
        "made_of": [{"id": uri, "type": "Material", "_label": "m"} for uri in uris],
    }


def material_bundle(*extra: BundleVocabulary) -> VocabBundle:
    """``vocab:material`` (class-only, strict) on ``made_of``, with ``extra`` sets there too."""
    sets = [rule_set("vocab:material", [], [OAK], "strict", classes=["Material"]), *extra]
    bindings = [binding("HumanMadeObject", "made_of", vocabulary) for vocabulary in sets]
    return VocabBundle(version="test", vocabularies=sets, bindings=bindings)


@pytest.mark.parametrize(
    ("bundle", "uris", "metatypes", "expected"),
    [
        (material_bundle(), [OAK], {}, None),
        (material_bundle(), [UNKNOWN], {}, "violation"),
        (material_bundle(), [MATERIAL_TYPE], {MATERIAL_TYPE: [GENDER]}, "violation"),
        (material_bundle(rule_set("vocab:other", [OCCUPATION])), [UNKNOWN], {}, None),
        (
            material_bundle(rule_set("vocab:other", [OCCUPATION])),
            [UNKNOWN],
            {UNKNOWN: [OCCUPATION]},
            "warning",
        ),
    ],
    ids=["a pinned material", "single binding", "with any metatype", "shared", "shared, typed"],
)
def test_a_single_binding_claims_every_value_in_the_shapes_too(
    bundle: VocabBundle, uris: list[str], metatypes: dict[str, list[str]], expected: str | None
) -> None:
    document = object_with(*uris)
    shapes = build_shapes_graph(compile_bindings(bundle), {}, 1)
    assert python_worst(bundle, document, metatypes) == expected
    assert shacl_worst(shapes, data_graph(document, metatypes)) == expected


def test_rule_set_members_are_allowed() -> None:
    bundle = person_bundle()
    shapes = build_shapes_graph(compile_bindings(bundle), {"vocab:gender": [UNKNOWN]}, 1)
    assert shacl_worst(shapes, data_graph(person(ref(UNKNOWN)), {UNKNOWN: [GENDER]})) is None


def test_one_shape_per_claiming_binding_with_its_annotations() -> None:
    shapes = build_shapes_graph(compile_bindings(person_bundle()), {}, 1)
    names = sorted(str(s) for s in shapes.subjects(RDF.type, SH.NodeShape))
    assert names == [
        "urn:lae:shape:vocab-Person-classified_as-vocab:gender",
        "urn:lae:shape:vocab-Person-classified_as-vocab:nationality",
        "urn:lae:shape:vocab-Person-classified_as-vocab:occupation",
        "urn:lae:shape:vocab-Person-identified_by%5BName%5D.part%5BName%5D.classified_as-"
        "vocab:person_name_parts",
    ]
    gender = URIRef(names[0])
    lae = "urn:lae:ns:"
    assert str(shapes.value(gender, URIRef(f"{lae}code"))) == "LAE-VOCAB-002"
    assert str(shapes.value(gender, URIRef(f"{lae}valueSet"))) == "vocab:gender"
    assert shapes.value(gender, SH.severity) == SH.Violation


def test_predicates_come_from_the_context() -> None:
    assert predicate_iri("classified_as", "Person", 1).endswith("P2_has_type")
    assert predicate_iri("part", "Name", 1).endswith("P106_is_composed_of")
    assert predicate_iri("made_of", "HumanMadeObject", 1).endswith("P45_consists_of")


def test_the_validator_does_not_load_the_generated_file(tmp_path: Any) -> None:
    shapes = build_shapes_graph(compile_bindings(person_bundle()), {}, 1)
    target = tmp_path / SHAPES_FILE.name
    write_vocab_shapes(shapes.serialize(format="turtle"), target)
    assert len(Graph().parse(target)) == len(shapes)
    # Its shapes carry LAE-VOCAB-002, not LAE-SHACL-NNN: load_shapes would refuse them.
    assert len(load_shapes(tmp_path)) == 0
