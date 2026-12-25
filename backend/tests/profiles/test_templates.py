"""Starter templates: ``lae.profiles.templates`` and ``profiles/templates/`` (Phase 2 Step 2.10).

Every shipped template validates cleanly: it adds no diagnostic but the blanks it leaves for the
cataloguer (a title, an identifier's content, a dimension's value), and once those are filled in
its records validate without any diagnostic at all, Value Sets of the seed registry included.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from uuid_utils.compat import uuid7

from lae.ids import NODE_PATH, record_uri
from lae.profiles.templates import (
    TEMPLATES_DIR,
    Template,
    TemplateConfigError,
    instantiate,
    load_templates,
)
from lae.projection import assign_node_iris
from lae.validation import validate_document
from lae.validation.engine import ReferenceFacts
from lae.validation.schema_map import is_provenance_activity, schema_name_for
from lae.validation.vocab_rules import compile_bindings
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.validation.test_vocab_rules import seed_bundle

BASE = "https://data.test/id/"
CONTEXT = "https://linked.art/ns/v1/linked-art.json"
AAT = "http://vocab.getty.edu/aat/"
ACCESSION = f"{AAT}300312355"
OVERALL = f"{AAT}300404389"
ARTIST = f"{AAT}300025103"

EXPECTED = {
    "Activity-exhibition": ["PropositionalObject", "Set", "Activity"],
    "Activity-provenance": ["Activity"],
    "HumanMadeObject-painting": ["HumanMadeObject"],
    "HumanMadeObject-print": ["HumanMadeObject"],
    "HumanMadeObject-with-visual-item": ["VisualItem", "HumanMadeObject"],
}

FILL_IN = {
    ("LAE-RULE-003", "content"),  # an empty name or identifier
    ("LAE-SCHEMA-required", "value"),  # a dimension without its value
    ("LAE-SCHEMA-required", "_label"),  # no title yet, so no label
}
"""The diagnostics a template's blanks give, as ``(code, what)``: nothing else is allowed."""


def uris_for(template: Template) -> list[str]:
    return [record_uri(uuid7(), base_uri=BASE) for _ in template.records]


def document(content: dict[str, Any], uri: str, label: str | None = None) -> dict[str, Any]:
    """A record as creation stores it: skeleton, content, node IRIs, a label if it has a title."""
    data = {"@context": CONTEXT, "id": uri, **content}
    if label is not None:
        data["_label"] = label
    return assign_node_iris(data, uri)


def fill_in(value: Any) -> Any:
    """``value`` with every blank a cataloguer fills in filled in."""
    if isinstance(value, list):
        return [fill_in(item) for item in value]
    if not isinstance(value, dict):
        return value
    out = {key: fill_in(item) for key, item in value.items()}
    if out.get("type") == "Identifier" and out.get("content") == "":
        out["content"] = "2026.1.1"
    if out.get("type") == "Dimension" and "value" not in out:
        out["value"] = 33.5
    return out


def check(data: dict[str, Any]) -> list[tuple[str, str, str]]:
    """``(code, path, severity)`` of every diagnostic, with the seed Value Set rules enforced."""
    facts = ReferenceFacts(vocab_rules=tuple(compile_bindings(seed_bundle())))
    found = validate_document(data, facts=facts, context_version=1)
    return [(item.code, item.path, item.severity) for item in found.items]


def blanks(data: dict[str, Any]) -> set[tuple[str, str]]:
    """``(code, what)`` of every diagnostic: the missing keys, or the last step of the path."""
    facts = ReferenceFacts(vocab_rules=tuple(compile_bindings(seed_bundle())))
    found = validate_document(data, facts=facts, context_version=1)
    return {
        (
            item.code,
            ",".join(item.params["missing"])
            if item.code == "LAE-SCHEMA-required"
            else item.path.rsplit("/", 1)[-1],
        )
        for item in found.items
    }


# --- the shipped templates ---------------------------------------------------------------------


def test_the_shipped_templates() -> None:
    templates = load_templates()
    assert {name: t.classes for name, t in templates.items()} == EXPECTED
    for name, template in templates.items():
        assert template.record_class == name.split("-", 1)[0] == template.classes[-1]
        assert template.label["en"].strip()


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_a_template_has_only_blanks_to_fill_in(name: str) -> None:
    template = load_templates()[name]
    uris = uris_for(template)
    for content, uri in zip(instantiate(template, uris), uris, strict=True):
        found = blanks(document(content, uri))
        assert found <= FILL_IN, (name, found - FILL_IN)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_a_template_validates_cleanly_once_its_blanks_are_filled_in(name: str) -> None:
    template = load_templates()[name]
    uris = uris_for(template)
    for content, uri in zip(instantiate(template, uris, "The Harbour"), uris, strict=True):
        data = document(fill_in(content), uri, label="The Harbour")
        assert check(data) == [], name


def test_the_art_object_templates_follow_the_common_patterns() -> None:
    """docs/pattern-ranking.md Wave 1: every contributor a part with a role (ADR-0051); the
    dimension's part measured on its assignment, an accession number (ADR-0052)."""
    for name in ("HumanMadeObject-painting", "HumanMadeObject-print"):
        (record,) = load_templates()[name].records
        production = record["produced_by"]
        assert "carried_out_by" not in production
        assert [part["type"] for part in production["part"]] == ["Production"]
        assert production["part"][0]["classified_as"]
        for dimension in record["dimension"]:
            (assignment,) = dimension["assigned_by"]
            assert assignment["type"] == "AttributeAssignment"
            assert assignment["classified_as"][0]["id"]
        identifier = next(i for i in record["identified_by"] if i["type"] == "Identifier")
        assert identifier["classified_as"][0]["id"] == ACCESSION
    painting = load_templates()["HumanMadeObject-painting"].records[0]
    assert painting["produced_by"]["part"][0]["classified_as"][0]["id"] == ARTIST
    assert painting["dimension"][0]["assigned_by"][0]["classified_as"][0]["id"] == OVERALL


def test_the_provenance_template_is_a_provenance_activity() -> None:
    """Issue #209: a new provenance event is validated by ``provenance.json`` from the start."""
    (record,) = load_templates()["Activity-provenance"].records
    assert is_provenance_activity(record, NOTHING_KNOWN)
    assert schema_name_for(record, NOTHING_KNOWN) == "provenance.json"


def test_the_exhibition_template_links_its_concept_and_its_objects() -> None:
    """Issue #208 (linked.art Exhibitions): the exhibition activity, typed Exhibition, is
    ``influenced_by`` its concept (a ``PropositionalObject`` typed Exhibition, aat:300417531) and
    ``used_specific_object`` its objects (a ``Set`` typed Exhibition Collection); the title names
    all three, and the activity is validated by ``event.json``."""
    template = load_templates()["Activity-exhibition"]
    uris = uris_for(template)
    concept, objects, exhibition = instantiate(template, uris, "Manet and Modern Beauty")
    assert exhibition["influenced_by"] == [{"id": uris[0], "type": "PropositionalObject"}]
    assert exhibition["used_specific_object"] == [{"id": uris[1], "type": "Set"}]
    assert [c["id"] for c in exhibition["classified_as"]] == [AAT + "300054766"]
    assert [c["id"] for c in concept["classified_as"]] == [AAT + "300417531"]
    assert [c["id"] for c in objects["classified_as"]] == [AAT + "300378926"]
    for record in (concept, objects, exhibition):
        assert record["identified_by"][0]["content"] == "Manet and Modern Beauty"
    assert schema_name_for(exhibition, NOTHING_KNOWN) == "event.json"
    assert schema_name_for(concept, NOTHING_KNOWN) == "abstract.json"


def test_the_composite_refers_to_its_visual_item() -> None:
    template = load_templates()["HumanMadeObject-with-visual-item"]
    uris = uris_for(template)
    visual, obj = instantiate(template, uris, "The Harbour")
    assert obj["shows"] == [{"id": uris[0], "type": "VisualItem"}]
    assert visual["identified_by"][0]["content"] == obj["identified_by"][0]["content"]
    assert obj["identified_by"][0]["content"] == "The Harbour"
    assert obj["identified_by"][1]["content"] == ""  # an identifier is never a title
    # The template itself is not changed.
    assert template.records[1]["shows"] == [{"id": "lae-template:0", "type": "VisualItem"}]
    assert template.records[1]["identified_by"][0]["content"] == ""
    assert not any(NODE_PATH in json.dumps(record) for record in template.records)


def test_instantiate_needs_one_uri_per_record() -> None:
    template = load_templates()["HumanMadeObject-with-visual-item"]
    with pytest.raises(ValueError, match="creates 2 records"):
        instantiate(template, [record_uri(uuid7(), base_uri=BASE)])


# --- what the loader refuses -------------------------------------------------------------------


def write(directory: Path, name: str, data: Any) -> None:
    (directory / f"{name}.json").write_text(json.dumps(data) if not isinstance(data, str) else data)


def good(record_type: str = "Person") -> dict[str, Any]:
    return {"label": {"en": "A"}, "records": [{"type": record_type}]}


def problems(directory: Path) -> str:
    load_templates.cache_clear()
    try:
        with pytest.raises(TemplateConfigError) as error:
            load_templates(directory)
    finally:
        load_templates.cache_clear()
    return str(error.value)


def test_a_missing_directory_has_no_templates(tmp_path: Path) -> None:
    assert load_templates(tmp_path / "nothing") == {}


def test_a_good_directory_loads(tmp_path: Path) -> None:
    write(tmp_path, "Person-artist", good())
    write(
        tmp_path,
        "Set-with-two",
        {
            "label": {"en": "Two"},
            "description": {"en": "Two people in a set"},
            "records": [
                {"type": "Person"},
                {"type": "Person", "member_of": [{"id": "lae-template:2", "type": "Set"}]},
                {"type": "Set", "about": [{"id": "lae-template:0", "type": "Person"}]},
            ],
        },
    )
    templates = load_templates(tmp_path)
    assert list(templates) == ["Person-artist", "Set-with-two"]
    assert templates["Set-with-two"].classes == ["Person", "Person", "Set"]
    assert TEMPLATES_DIR.name == "templates"


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("person-artist", good(), "<class>-<slug>"),
        ("Person_artist", good(), "<class>-<slug>"),
        ("Person-Artist", good(), "<class>-<slug>"),
        ("Name-x", good("Name"), "Name is not a record class"),
        ("Person-x", "{not json", "not readable JSON"),
        ("Person-x", [], "a template is a JSON object"),
        ("Person-x", {**good(), "extra": 1}, "unknown keys ['extra']"),
        ("Person-x", {"records": [{"type": "Person"}]}, "label must be a language map"),
        ("Person-x", {**good(), "label": {"fr": "A"}}, "label must be a language map"),
        ("Person-x", {**good(), "description": {"en": " "}}, "description must be"),
        ("Person-x", {"label": {"en": "A"}, "records": []}, "records must be a non-empty list"),
        ("Person-x", {"label": {"en": "A"}, "records": [{"type": "Name"}]}, "a record with a type"),
        ("Person-x", good("Group"), "the last record must be a Person"),
        (
            "Person-x",
            {"label": {"en": "A"}, "records": [{"type": "Person", "id": "https://x.test/1"}]},
            "may not have ['id']",
        ),
        (
            "Person-x",
            {"label": {"en": "A"}, "records": [{"type": "Person", "_label": "A"}]},
            "may not have ['_label']",
        ),
        (
            "Person-x",
            {
                "label": {"en": "A"},
                "records": [{"type": "Person", "member_of": [{"id": "lae-template:0"}]}],
            },
            "lae-template:0 names no other record",
        ),
        (
            "Person-x",
            {
                "label": {"en": "A"},
                "records": [{"type": "Person", "member_of": [{"id": "lae-template:1"}]}],
            },
            "lae-template:1 names no other record",
        ),
        (
            "Person-x",
            {
                "label": {"en": "A"},
                "records": [{"type": "Person", "member_of": [{"id": "lae-template:x"}]}],
            },
            "lae-template:x names no other record",
        ),
        (
            "Person-x",
            {
                "label": {"en": "A"},
                "records": [{"type": "Person", "identified_by": [{"type": "Name", "_order": 1}]}],
            },
            "cannot be a draft (LAE-PROJ-",
        ),
    ],
)
def test_a_bad_template_stops_the_load(tmp_path: Path, name: str, data: Any, message: str) -> None:
    write(tmp_path, "Person-fine", good())
    write(tmp_path, name, data)
    assert message in problems(tmp_path)
