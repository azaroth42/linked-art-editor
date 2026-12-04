"""Building one sidecar record: parsing, rejection codes, node IRIs, labels, metatypes, quads."""

from __future__ import annotations

import json

import orjson

from lae.sidecar.build import BuiltEntity, build_batch, build_entity, node_minter, parse_line
from lae.sidecar.datasets import (
    INVALID_ID,
    NOT_A_RECORD,
    UNKNOWN_CLASS,
    version_graph,
)
from tests.sidecar.conftest import DUTCH, NATIONALITY, ULAN, concept, person

GRAPH = version_graph("ulan", "t1")


def build(record: dict, dataset_id: str = "ulan") -> BuiltEntity | tuple[str, list[str]]:
    return build_entity(
        record, dataset_id=dataset_id, graph=GRAPH, context_version=1, label_language="en"
    )


def test_a_line_is_a_json_object_or_a_lux_export_line() -> None:
    record = {"id": "http://x.test/1", "type": "Person"}
    assert parse_line(json.dumps(record)) == record
    assert parse_line("abc\t" + json.dumps({"data": record})) == record
    assert parse_line(json.dumps({"data": record})) == record
    for bad in ("", "   ", "not json", "[1, 2]", '{"id": 1, "type": "Person"}', '{"id": "x"}'):
        assert parse_line(bad) is None


def test_node_iris_are_deterministic() -> None:
    first, second = node_minter("http://x.test/1"), node_minter("http://x.test/1")
    minted = [first(), first()]
    assert minted == [second(), second()]
    assert minted[0] != minted[1]
    assert all(iri.startswith("http://x.test/1/node/") for iri in minted)


def test_a_person_gives_quads_in_the_version_graph_labels_and_inline_metatypes() -> None:
    built = build(person("500011051", "Rembrandt"))
    assert isinstance(built, BuiltEntity)
    assert built.uri == f"{ULAN}500011051" and built.type == "Person"
    assert orjson.loads(built.labels) == {"en": "Rembrandt", "nl": "Rembrandt (nl)"}
    assert built.default_label == "Rembrandt"
    assert built.metatypes == [(DUTCH, NATIONALITY)]
    quads = built.nquads.splitlines()
    assert len(quads) == built.triples > 10
    assert all(quad.endswith(f" <{GRAPH}> .") for quad in quads)
    assert quads == sorted(quads)
    # The same record builds the same quads (node IRIs are derived, not random).
    again = build(person("500011051", "Rembrandt"))
    assert isinstance(again, BuiltEntity) and again.nquads == built.nquads


def test_the_default_label_falls_back_to_the_dataset_language() -> None:
    built = build_entity(
        person("500011051", "Rembrandt"),
        dataset_id="ulan",
        graph=GRAPH,
        context_version=1,
        label_language="fr",
    )
    assert isinstance(built, BuiltEntity)
    assert built.default_label == "Rembrandt"


def test_a_concept_carries_its_own_metatype() -> None:
    built = build(concept("300111175", "Dutch", metatype=NATIONALITY), "aat")
    assert isinstance(built, BuiltEntity)
    assert built.metatypes == [(DUTCH, NATIONALITY)]


def test_records_that_cannot_be_loaded_are_rejected_with_a_code() -> None:
    unknown = build({"id": "http://x.test/1", "type": "Spaceship"})
    assert unknown == (UNKNOWN_CLASS, ["Spaceship"])
    invalid = build({"id": "not a uri at all", "type": "Person"})
    assert isinstance(invalid, tuple) and invalid[0] == INVALID_ID


def test_a_batch_keeps_line_numbers_of_rejected_lines() -> None:
    lines = [
        (1, json.dumps(person("1", "One"))),
        (2, "garbage"),
        (3, json.dumps({"id": "http://x.test/2", "type": "Spaceship"})),
    ]
    batch = build_batch(lines, "ulan", GRAPH, 1, "en")
    assert [entity.uri for entity in batch.entities] == [f"{ULAN}1"]
    assert [(r.line, r.code) for r in batch.rejected] == [(2, NOT_A_RECORD), (3, UNKNOWN_CLASS)]
    assert batch.cpu_s >= 0
