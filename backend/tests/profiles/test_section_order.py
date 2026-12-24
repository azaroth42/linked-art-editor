"""Every UI Profile starts with the same common sections, in the same order (ADR-0076).

Names and Identifiers, Statements, Classifications, the event the entity began with (where the
class has one), Images and Web Pages; then the sections of the class; then the ``advanced`` ones.
A new profile must follow the rule, and name its beginning event in :data:`BEGINNING`.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import pytest

from lae.profiles.validation import load_yaml

UI_DIR: Final = Path(__file__).resolve().parents[3] / "profiles" / "ui"
PROFILES: Final = sorted(path.stem for path in UI_DIR.glob("*.yaml"))

BEGINNING: Final[Mapping[str, str | None]] = {
    "Activity": "when_where",  # an event itself: its own date and place
    "Group": "existence",
    "HumanMadeObject": "production",
    "LinguisticObject": "creation",
    "Period": "extent",  # an event itself
    "Person": "life",
    "Place": None,
    "PropositionalObject": "creation",
    "Set": "creation",
    "Type": None,  # its creation is rarely known, and stays behind "Add details"
    "VisualItem": "creation",
}
"""The section of each class's beginning event, or ``None`` when it has no visible one."""

LABELS: Final[Mapping[str, str]] = {
    "identification": "Names and Identifiers",
    "about": "Statements",
    "classification": "Classifications",
    "digital": "Images and Web Pages",
}

COMMON_PATHS: Final[Mapping[str, frozenset[str]]] = {
    "identification": frozenset({"identified_by[Name]", "identified_by[Identifier]"}),
    "about": frozenset({"referred_to_by[LinguisticObject]"}),
    "classification": frozenset({"classified_as"}),
    "digital": frozenset({"representation[VisualItem]", "subject_of[LinguisticObject]"}),
}
"""The paths each common section holds: only these, and in no other section."""


def _sections(record_class: str) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = load_yaml(UI_DIR / f"{record_class}.yaml")["sections"]
    return sections


def _common(record_class: str) -> list[str]:
    beginning = BEGINNING[record_class]
    events = [] if beginning is None else [beginning]
    return ["identification", "about", "classification", *events, "digital"]


def test_every_profile_names_its_beginning_event() -> None:
    assert sorted(BEGINNING) == PROFILES


@pytest.mark.parametrize("record_class", PROFILES)
def test_the_common_sections_come_first_and_are_visible(record_class: str) -> None:
    common = _common(record_class)
    first = _sections(record_class)[: len(common)]
    assert [section["id"] for section in first] == common
    assert [s["id"] for s in first if s.get("advanced", False)] == []


@pytest.mark.parametrize("record_class", PROFILES)
def test_the_common_sections_have_the_same_labels(record_class: str) -> None:
    expected = dict(LABELS)
    if record_class == "VisualItem":  # it is the image: the model gives it no `representation`
        expected["digital"] = "Web Pages"
    labels = {s["id"]: s["label"]["en"] for s in _sections(record_class) if s["id"] in LABELS}
    assert labels == expected


@pytest.mark.parametrize("record_class", PROFILES)
def test_the_common_slots_are_in_their_sections_only(record_class: str) -> None:
    home = {path: section for section, paths in COMMON_PATHS.items() for path in paths}
    misplaced = [
        slot["id"]
        for section in _sections(record_class)
        for slot in section["slots"]
        if home.get(slot["path"], section["id"]) != section["id"]
        or slot["path"] not in COMMON_PATHS.get(section["id"], {slot["path"]})
    ]
    assert misplaced == []


@pytest.mark.parametrize("record_class", PROFILES)
def test_the_name_is_the_first_slot(record_class: str) -> None:
    assert _sections(record_class)[0]["slots"][0]["path"] == "identified_by[Name]"


@pytest.mark.parametrize("record_class", PROFILES)
def test_the_advanced_sections_come_last(record_class: str) -> None:
    advanced = [section.get("advanced", False) for section in _sections(record_class)]
    assert advanced == sorted(advanced)


def test_the_ownership_of_an_object_is_its_last_section() -> None:
    assert _sections("HumanMadeObject")[-1]["id"] == "ownership"
