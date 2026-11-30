"""Every property the Linked Art JSON Schema allows on a profiled record class has a slot (#175).

The owner's decision on issue #175 (ADR-0043): the UI Profiles offer a ready-made slot for every
property the model allows on a record, rather than a generic "Add property" control. The vendored
JSON Schema that validates the class (``lae.validation.schema_map.SCHEMA_BY_TYPE``) is the
authoritative list: each top-level property of the entry-point schema is either the first key of
some slot path in ``profiles/ui/<Class>.yaml`` or listed in :data:`NOT_SLOTS` with the reason it
is deliberately not editable through a slot.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import pytest

from lae.profiles.paths import parse_path
from lae.profiles.validation import load_yaml
from lae.validation.schema_map import SCHEMA_BY_TYPE, SCHEMA_DIR

UI_DIR: Final = Path(__file__).resolve().parents[3] / "profiles" / "ui"

NOT_SLOTS: Final[Mapping[str, str]] = {
    "@context": "the pinned Linked Art context, written by the system on every record",
    "id": "the record URI, minted by the system when the record is created",
    "type": "the record class, fixed when the record is created",
    "_label": "derived from the primary name when the record is saved (Step 1.19a), never typed",
}
"""Top-level schema properties that deliberately have no slot, with the reason (ADR-0043)."""

PROFILES: Final = sorted(path.stem for path in UI_DIR.glob("*.yaml"))


def _schema(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((SCHEMA_DIR / name).read_bytes())
    return data


def _resolve(node: Mapping[str, Any], file: str) -> tuple[Mapping[str, Any], str]:
    """Follow ``$ref`` (``core.json#/$defs/X`` or ``#/$defs/X``) until a node without one."""
    while "$ref" in node:
        target, _, pointer = str(node["$ref"]).partition("#")
        file = target or file
        resolved: Any = _schema(file)
        for part in pointer.strip("/").split("/"):
            resolved = resolved[part]
        node = resolved
    return node, file


def _is_array(node: Mapping[str, Any], file: str) -> bool:
    """Whether a property schema holds an array (through ``$ref`` and ``allOf``)."""
    node, file = _resolve(node, file)
    if node.get("type") == "array":
        return True
    return any(_is_array(part, file) for part in node.get("allOf", []))


def _profile(record_class: str) -> dict[str, Any]:
    data: dict[str, Any] = load_yaml(UI_DIR / f"{record_class}.yaml")
    return data


def _slots(record_class: str) -> list[dict[str, Any]]:
    return [slot for section in _profile(record_class)["sections"] for slot in section["slots"]]


def _properties(record_class: str) -> dict[str, Any]:
    properties: dict[str, Any] = _schema(SCHEMA_BY_TYPE[record_class])["properties"]
    return properties


def test_every_profiled_class_has_a_schema() -> None:
    assert PROFILES, "no UI Profiles found"
    assert set(PROFILES) <= set(SCHEMA_BY_TYPE)


@pytest.mark.parametrize("record_class", PROFILES)
def test_every_schema_property_has_a_slot(record_class: str) -> None:
    covered = {parse_path(slot["path"])[0].key for slot in _slots(record_class)}
    missing = sorted(set(_properties(record_class)) - covered - set(NOT_SLOTS))
    assert missing == [], f"{record_class}: schema properties without a slot: {missing}"


@pytest.mark.parametrize("record_class", PROFILES)
def test_every_slot_is_a_schema_property(record_class: str) -> None:
    properties = _properties(record_class)
    unknown = sorted(
        slot["id"]
        for slot in _slots(record_class)
        if parse_path(slot["path"])[0].key not in properties
    )
    assert unknown == [], f"{record_class}: slots outside the schema: {unknown}"


@pytest.mark.parametrize("record_class", PROFILES)
def test_the_allow_list_names_only_schema_properties_without_slots(record_class: str) -> None:
    covered = {parse_path(slot["path"])[0].key for slot in _slots(record_class)}
    assert set(NOT_SLOTS) <= set(_properties(record_class))
    assert not set(NOT_SLOTS) & covered


@pytest.mark.parametrize("record_class", PROFILES)
def test_top_level_reference_slots_match_the_schema_cardinality(record_class: str) -> None:
    """An ``entity_ref`` slot on a top-level property is single-valued iff the schema says so.

    The widget writes a single reference object when ``multiple`` is false (``part_of`` and
    ``current_location`` of an object) and array entries otherwise.
    """
    properties = _properties(record_class)
    file = SCHEMA_BY_TYPE[record_class]
    wrong = []
    for slot in _slots(record_class):
        segments = parse_path(slot["path"])
        if slot["widget"] != "entity_ref" or len(segments) != 1:
            continue
        if _is_array(properties[segments[0].key], file) != slot["multiple"]:
            wrong.append(slot["id"])
    assert wrong == [], f"{record_class}: `multiple` differs from the schema for {wrong}"
