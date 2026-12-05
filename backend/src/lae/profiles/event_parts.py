"""The parts of a single event slot: its date, place and agents as slots of their own.

A UI Profile slot with the ``event`` widget on a single-valued event property (``born``,
``died``, ``formed_by``, ``dissolved_by``, ``destroyed_by``; issues #199, #200) is edited as one
date-and-place widget. Its date, its place and (where the node's class has them) its agents are
still what a Grid column shows and what a CSV column fills, so each is also a slot of its own,
derived from the event slot and never written in the profile:

- ``<slot id>_date``: ``edtf`` on ``<slot path>.timespan``;
- ``<slot id>_place``: ``entity_ref`` (``Place``, several) on ``<slot path>.took_place_at``;
- ``<slot id>_agents``: ``entity_ref`` (``Person``, ``Group``, several) on
  ``<slot path>.carried_out_by``.

``_agents`` exists only for a class that has ``carried_out_by`` in the vendored JSON Schema
(``Formation`` does; ``Birth``, ``Death``, ``Dissolution`` and ``Destruction`` do not). The
paths are those of the separate date and place slots the profiles had before (Person v3,
Group v2), so a mapping or a Grid column that named ``birth_date`` still does.
``frontend/src/editor/eventParts.ts`` is the mirror; ``profiles/README.md`` documents the rule.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from lae.profiles.paths import PathSyntaxError, parse_path

EVENT_NODE_CLASSES: Final[dict[str, str]] = {
    "born": "Birth",
    "died": "Death",
    "formed_by": "Formation",
    "dissolved_by": "Dissolution",
    "destroyed_by": "Destruction",
}
"""Single-valued event properties of the record classes and the class of their node."""

NO_AGENT_CLASSES: Final = frozenset({"Birth", "Death", "Dissolution", "Destruction"})
"""Event classes without ``carried_out_by`` in the vendored JSON Schema (as ``events.ts``)."""


@dataclass(frozen=True, slots=True)
class EventPart:
    """One derived slot of a single event slot."""

    id: str
    field: str
    """``date``, ``place`` or ``agents``."""
    widget: str
    path: str
    allowed_classes: tuple[str, ...] | None
    multiple: bool


def event_node_class(path: str) -> str | None:
    """The class of the one event node a single-valued slot path addresses, else ``None``."""
    try:
        segments = parse_path(path)
    except PathSyntaxError:
        return None
    if len(segments) != 1:
        return None
    return EVENT_NODE_CLASSES.get(segments[0].key)


def event_parts(slot_id: str, path: str, widget: str, multiple: bool) -> list[EventPart]:
    """The derived slots of one profile slot (none unless it is a single event slot)."""
    if widget != "event" or multiple:
        return []
    node_class = event_node_class(path)
    if node_class is None:
        return []
    parts = [
        EventPart(f"{slot_id}_date", "date", "edtf", f"{path}.timespan", None, False),
        EventPart(
            f"{slot_id}_place", "place", "entity_ref", f"{path}.took_place_at", ("Place",), True
        ),
    ]
    if node_class not in NO_AGENT_CLASSES:
        parts.append(
            EventPart(
                f"{slot_id}_agents",
                "agents",
                "entity_ref",
                f"{path}.carried_out_by",
                ("Person", "Group"),
                True,
            )
        )
    return parts
