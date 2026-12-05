"""The parts of a single event slot (issues #199, #200; ``lae.profiles.event_parts``).

The same table is checked on the TypeScript side (``frontend/src/editor/eventParts.test.ts``).
"""

from __future__ import annotations

from lae.api.profiles import load_profiles
from lae.profiles.event_parts import event_node_class, event_parts


def parts_of(record_class: str) -> list[tuple[str, str, str, tuple[str, ...] | None, bool]]:
    profile = load_profiles()[record_class]
    return [
        (part.id, part.widget, part.path, part.allowed_classes, part.multiple)
        for section in profile.sections
        for slot in section.slots
        for part in event_parts(slot.id, slot.path, slot.widget, slot.multiple)
    ]


def test_person_birth_and_death_keep_the_ids_of_the_slots_they_replace() -> None:
    assert parts_of("Person") == [
        ("birth_date", "edtf", "born.timespan", None, False),
        ("birth_place", "entity_ref", "born.took_place_at", ("Place",), True),
        ("death_date", "edtf", "died.timespan", None, False),
        ("death_place", "entity_ref", "died.took_place_at", ("Place",), True),
    ]


def test_a_formation_has_agents_a_dissolution_has_none() -> None:
    assert parts_of("Group") == [
        ("formation_date", "edtf", "formed_by.timespan", None, False),
        ("formation_place", "entity_ref", "formed_by.took_place_at", ("Place",), True),
        ("formation_agents", "entity_ref", "formed_by.carried_out_by", ("Person", "Group"), True),
        ("dissolution_date", "edtf", "dissolved_by.timespan", None, False),
        ("dissolution_place", "entity_ref", "dissolved_by.took_place_at", ("Place",), True),
    ]


def test_a_destruction_has_a_date_and_a_place() -> None:
    assert parts_of("HumanMadeObject") == [
        ("destroyed_by_date", "edtf", "destroyed_by.timespan", None, False),
        ("destroyed_by_place", "entity_ref", "destroyed_by.took_place_at", ("Place",), True),
    ]


def test_only_single_event_slots_have_parts() -> None:
    assert event_parts("birth", "born", "event", True) == []
    assert event_parts("birth", "born", "edtf", False) == []
    assert event_parts("x", "carried_out[Activity]", "event", False) == []
    assert event_parts("x", "produced_by", "event", False) == []
    assert event_node_class("born.timespan") is None
    assert event_node_class("not a path") is None
    assert event_node_class("dissolved_by") == "Dissolution"
