"""The fixed list of ``assigned_property`` values (owner decision A3; ADR-0067)."""

from __future__ import annotations

import json
from pathlib import Path

from lae.validation.schema_properties import (
    FRONTEND_FILE,
    schema_properties,
    schema_properties_json,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_the_editor_copy_is_what_the_schema_generates() -> None:
    """``frontend/src/widgets/schemaProperties.json`` is not stale: rerun
    ``scripts/generate_schema_properties.py`` after re-vendoring the schema."""
    committed = (REPO_ROOT / FRONTEND_FILE).read_text(encoding="utf-8")
    assert committed == schema_properties_json()
    assert json.loads(committed) == schema_properties()


def test_the_lists_are_the_properties_of_each_class() -> None:
    """An object's assignments may assign what an object has (``produced_by``, ``made_of``);
    a production's what a production has (``part``, ``carried_out_by``, the linked.art Assertion
    page's "Uncertain or Former Assignments"); never a key that is not a property."""
    properties = schema_properties()
    hmo = properties["HumanMadeObject"]
    assert {"produced_by", "made_of", "identified_by", "classified_as", "attributed_by"} <= set(hmo)
    production = properties["Production"]
    assert {"part", "carried_out_by", "took_place_at", "timespan", "influenced_by"} <= set(
        production
    )
    assert "produced_by" not in production
    for names in properties.values():
        assert names == sorted(names)
        assert not {"@context", "id", "type", "_label"} & set(names)
    # Every class a record or an embedded node of the corpus can be.
    assert {"Person", "Group", "Place", "Type", "Set", "LinguisticObject", "VisualItem"} <= set(
        properties
    )


def test_the_corpus_assignments_name_properties_of_their_subject() -> None:
    """Every ``assigned_property`` of the golden corpus is in the list of its subject's class:
    the list loses no value real data uses."""
    properties = schema_properties()
    found: list[tuple[str, str]] = []

    def walk(node: object) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        for assignment in node.get("attributed_by", []):
            if isinstance(assignment, dict) and "assigned_property" in assignment:
                found.append((str(node.get("type")), assignment["assigned_property"]))
        for value in node.values():
            walk(value)

    for path in sorted((REPO_ROOT / "tests" / "corpus").glob("*/*.json")):
        walk(json.loads(path.read_text(encoding="utf-8")))
    assert sorted(found) == [
        ("HumanMadeObject", "classified_as"),
        ("HumanMadeObject", "made_of"),
        ("Production", "part"),
    ]
    for subject, prop in found:
        assert prop in properties[subject]
