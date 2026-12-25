"""The shared operation fixtures: Python must match every file, and the files must say what
the rules say (the expectations below are written by hand, not recorded)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from lae.ids import is_internal_node_iri
from lae.projection.canonical_json import canonical_json
from lae.projection.hydrate import assign_node_iris
from lae.projection.project import strip_internal_iris
from lae.projection.rules import entry_key, parse_key
from lae.validation.engine import validate_document
from lae.validation.schema_map import schema_name_for
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.projection.build_fixtures import AAT, CASES, RECORD, n
from tests.projection.fixture_runner import fixture_files, run_fixture

FILES = fixture_files()
IDENT = "identified_by"
CLASS = "classified_as"


def load(stem: str) -> dict[str, Any]:
    (path,) = [p for p in FILES if p.stem == stem]
    return json.loads(path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def orders(state: dict[str, Any], prop: str) -> dict[str, float]:
    """``item key -> _order`` of the entries of ``prop`` in one dumped object map."""
    found: dict[str, float] = {}
    for key, value in state["map"].items():
        key_prop, item_key = parse_key(key)
        if item_key is not None and key_prop == prop:
            found[item_key] = value["map"]["_order"]["plain"]
    return found


def returns(fixture: dict[str, Any], op: str) -> list[Any]:
    return [s["returns"] for s in fixture["steps"] if s.get("op") == op and "returns" in s]


def errors(fixture: dict[str, Any]) -> list[str]:
    return [s["error"] for s in fixture["steps"] if "error" in s]


def test_the_files_are_what_the_builder_defines() -> None:
    assert sorted(p.stem for p in FILES) == sorted(CASES)
    assert len(FILES) == 28


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_fixture(path: Path) -> None:
    run_fixture(json.loads(path.read_text(encoding="utf-8")))


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_fixture_is_portable(path: Path) -> None:
    fixture = json.loads(path.read_text(encoding="utf-8"))
    # Hydration and the hand-written steps are as the builder has them (the file is not stale).
    case = CASES[path.stem]
    assert fixture["initial"] == case["initial"]
    assert fixture["clients"] == case["clients"]
    strip = ("returns", "error")
    assert [{k: v for k, v in s.items() if k not in strip} for s in fixture["steps"]] == [
        {k: v for k, v in s.items() if k not in strip} for s in case["steps"]
    ]
    # Nothing is minted at hydration: every embedded node of the initial record has an id.
    assert assign_node_iris(fixture["initial"], RECORD, mint=lambda: 1 / 0) == fixture["initial"]  # type: ignore[arg-type,return-value]
    assert fixture["initial"]["id"] == fixture["record_uri"] == RECORD
    # Every id the steps mint is an internal node IRI, so the public form has none of them.
    minted = [iri for s in fixture["steps"] for iri in s.get("args", {}).get("mint", [])]
    assert all(is_internal_node_iri(iri, RECORD) for iri in minted)
    assert len(set(minted)) == len(minted)
    public = canonical_json(strip_internal_iris(fixture["expected"])).decode()
    assert RECORD + "/node/" not in public

    # JSON cannot tell 33.0 from 33 and Python stores them differently (R9): no such argument.
    def floats(value: Any) -> list[float]:
        if isinstance(value, float):
            return [value]
        if isinstance(value, dict):
            return [f for v in value.values() for f in floats(v)]
        if isinstance(value, list):
            return [f for v in value for f in floats(v)]
        return []

    for step in fixture["steps"]:
        assert not [f for f in floats(step.get("args", {})) if f.is_integer()]
    # Every client id is explicit, and every multi-client case ends synchronized.
    assert all(isinstance(i, int) and i > 0 for i in fixture["clients"].values())
    if len(fixture["clients"]) > 1:
        last_sync = max(i for i, s in enumerate(fixture["steps"]) if "sync" in s)
        assert fixture["steps"][last_sync] == {"sync": list(fixture["clients"])}
        read_only = {"project", "get_path", "list_entries"}
        assert all(s["op"] in read_only for s in fixture["steps"][last_sync + 1 :])


def test_order_append_midpoint_first() -> None:
    fixture = load("order-append-midpoint-first")
    assert returns(fixture, "add_node") == [
        entry_key(IDENT, n(3)),
        entry_key(IDENT, n(4)),
        entry_key(IDENT, n(5)),
        entry_key(IDENT, n(8)),  # the two nested parts take n(6) and n(7) first
    ]
    state = fixture["expected_state"]
    assert orders(state, IDENT) == {
        n(1): 0.0,
        n(2): 1.0,
        n(3): 2.0,  # append: last + 1
        n(4): 0.5,  # between 0 and 1
        n(5): -1.0,  # before the first: first - 1
        n(8): 0.25,  # between 0 and 0.5
    }
    assert orders(state, CLASS) == {
        AAT + "300033618": 0.0,  # the first entry of a property
        AAT + "300133025": 1.0,
        AAT + "300404024": 0.5,
    }
    added = state["map"][entry_key(IDENT, n(8))]
    assert orders(added, "part") == {n(6): 0.0, n(7): 1.0}
    assert added["map"]["content"] == {"text": "D"}
    names = [i["content"] for i in fixture["expected"][IDENT]]
    assert names == ["First", "A", "D", "ID", "B", "C"]
    assert [i["type"] for i in fixture["expected"][IDENT]].count("Identifier") == 1
    assert fixture["expected"][CLASS][0]["_label"] == "Painting"
    assert fixture["expected"][CLASS][2] == {"id": AAT + "300133025", "type": "Type"}


def test_rebalance_after_tie() -> None:
    fixture = load("rebalance-after-tie")
    first, second = returns(fixture, "get_path")
    assert first == ["one", "from a", "from b", "two", "three"]
    assert second == ["one", "from a", "between", "from b", "two", "three"]
    assert orders(fixture["expected_state"], IDENT) == {
        n(1): 0.0,
        n(10): 1.0,
        n(12): 1.5,
        n(11): 2.0,
        n(2): 3.0,
        n(3): 4.0,
    }
    # The two moves tied at 0.5; the third rebalanced to 0, 1, 2, 3 and took 1.5.
    assert orders(fixture["expected_state"], CLASS) == {
        AAT + "3": 1.0,
        AAT + "1": 1.5,
        AAT + "4": 2.0,
        AAT + "2": 3.0,
    }


def test_rebalance_exhausted_gap() -> None:
    fixture = load("rebalance-exhausted-gap")
    found = orders(fixture["expected_state"], IDENT)
    expected = {n(1): 0.0, n(2): 54.0, n(154): 53.5}
    expected.update({n(100 + i): float(i) for i in range(1, 54)})
    assert found == expected
    (contents,) = returns(fixture, "get_path")
    assert contents == ["first", *[f"insert {i}" for i in range(1, 55)], "last"]
    assert not errors(fixture)


def test_repeated_ids() -> None:
    fixture = load("repeated-ids")
    x, z = AAT + "300027221", "https://example.org/thing/z"
    listed = returns(fixture, "list_entries")
    assert listed[0] == [
        entry_key(CLASS, x),
        entry_key(CLASS, AAT + "300404670"),
        entry_key(CLASS, x + " #2"),
    ]
    assert listed[1] == [entry_key("member_of", z + s) for s in ("", " #2", " #3")]
    added = returns(fixture, "add_reference")
    assert added == [
        entry_key(CLASS, x),  # present under its base item key
        entry_key(CLASS, x + " #2"),  # present, but only as the suffixed duplicate
        entry_key(CLASS, x + " #2 #2"),  # another item: its base item key is taken
        entry_key(CLASS, x + " #2 #2"),  # and now it is present
    ]
    assert returns(fixture, "remove_entry") == [True, True, False]
    assert returns(fixture, "add_node") == [
        entry_key("member_of", z),
        entry_key("member_of", z + "/other"),
        entry_key("member_of", z + "/other"),
    ]
    assert fixture["expected"][CLASS] == [
        {"id": AAT + "300404670", "type": "Type"},
        {"id": x + " #2", "type": "Type"},
    ]
    members = fixture["expected"]["member_of"]
    assert [m["id"] for m in members] == [z, z, z, z + "/other"]
    assert members[3]["identified_by"] == [{"id": n(3), "type": "Name", "content": "kept id"}]
    assert "_label" not in members[0]


def test_text_code_points() -> None:
    fixture = load("text-code-points")
    assert returns(fixture, "get_path") == [
        ["a😀éb𝒳🎨🎨c"],
        ["a😀éB𝒳🎨🎨𝒴!"],
        ["Naïve café 🎨 — 終わり。"],
    ]
    assert errors(fixture) == ["LAE-PROJ-008"] * 3 + ["LAE-PROJ-007"] * 2
    state = fixture["expected_state"]["map"]
    assert state[entry_key(IDENT, n(1))]["map"]["content"] == {"text": "aB𝒳🎨🎨𝒴!."}
    assert state[entry_key(IDENT, n(3))]["map"]["content"] == {"text": "INV 😀7 1"}
    assert state[entry_key(IDENT, n(3))]["map"]["type"] == {"plain": "Identifier"}
    assert state[entry_key("referred_to_by", n(2))]["map"]["content"] == {"text": "𝒳"}
    assert state[entry_key(CLASS, AAT + "300033618")]["map"]["content"] == {"plain": "plain 𝒳"}


def test_concurrent_first_inserts() -> None:
    fixture = load("concurrent-first-inserts")
    expected = fixture["expected"]
    # Each client saw only its own entries before the sync; afterwards every one is there.
    before_a, before_b = returns(fixture, "project")
    assert [i["content"] for i in before_a["referred_to_by"]] == ["from a"]
    assert [i["content"] for i in before_b["referred_to_by"]] == ["from b"]
    assert [i["id"] for i in expected["referred_to_by"]] == [n(10), n(11)]
    assert [i["content"] for i in expected["referred_to_by"]] == ["from b", "from a"]
    people = [i["id"] for i in expected["produced_by"]["carried_out_by"]]
    assert sorted(people) == ["https://example.org/id/person-1", "https://example.org/id/person-2"]
    assert [i["id"] for i in expected["member_of"]] == [
        "https://example.org/id/set-1",
        "https://example.org/id/set-2",
    ]
    assert [i["content"] for i in expected[IDENT][0]["part"]] == ["a", "b"]
    state = fixture["expected_state"]
    assert "member_of" not in state["map"]  # the marker of the empty source array is gone
    assert set(orders(state, "referred_to_by").values()) == {0.0}
    assert set(orders(state, "member_of").values()) == {0.0}
    assert set(orders(state["map"][entry_key(IDENT, n(2))], "part").values()) == {0.0}
    assert not errors(fixture)


def test_intermediate_nodes() -> None:
    fixture = load("intermediate-nodes")
    expected = fixture["expected"]
    production = expected["produced_by"]
    assert (production["id"], production["type"]) == (n(10), "Production")
    assert production["timespan"] == {
        "id": n(15),
        "type": "TimeSpan",
        "identified_by": [{"id": n(14), "type": "Name", "content": "about 1503"}],
        "begin_of_the_begin": "1503-01-01T00:00:00Z",
    }
    first, second = production["part"]
    assert first == {
        "id": n(12),
        "type": "Production",
        "carried_out_by": [{"id": "https://example.org/id/person-1", "type": "Person"}],
        "technique": [{"id": AAT + "300054216", "type": "Type"}],
    }
    assert second == {
        "id": n(13),
        "type": "Production",
        "carried_out_by": [{"id": "https://example.org/id/person-2", "type": "Person"}],
    }
    assert expected["current_location"] == {"id": "https://example.org/id/place-2", "type": "Place"}
    assert expected["created_by"] == {"id": n(17), "type": "Creation"}
    assert [i["content"] for i in expected[IDENT]] == ["one", "Two"]
    assert "shows" not in expected and "destroyed_by" not in expected
    assert returns(fixture, "set_object") == [
        n(15),
        "https://example.org/id/place-1",
        "https://example.org/id/place-2",
        n(16),
    ]
    assert returns(fixture, "remove_value") == [False, True, False, False]
    assert errors(fixture) == [
        "LAE-PROJ-007",  # two Production parts
        "LAE-PROJ-007",  # two Names
        "LAE-PROJ-007",  # shows: no class to create
        "LAE-PROJ-007",  # two entries, no filter
        "LAE-PROJ-007",  # through a scalar
        "LAE-PROJ-007",  # produced_by holds a Production, not an Activity
        "LAE-PROJ-006",  # an entry of a single-valued property
        "LAE-PROJ-007",  # a node without type
        "LAE-PROJ-007",  # type against the class filter
        "LAE-PROJ-007",  # set_object on an array
        "LAE-PROJ-007",  # neither node nor reference
        "LAE-PROJ-007",  # a scalar over a node
        "LAE-PROJ-007",  # remove_value on an array
        *["LAE-PROJ-007"] * 7,  # a write path that names id or type
    ]
    # ... and none of those left behind the intermediate node it would have created.
    assert returns(fixture, "get_path")[:2] == [[], []]
    assert expected["id"] == RECORD
    assert production["type"] == "Production"


def test_text_surrogates_and_combining() -> None:
    fixture = load("text-surrogates-and-combining")
    # Derived by hand from R23: (1, 1, U+1F601), (0, 1, U+1FA00), (3, 2, U+00E9), with b's
    # concurrent insert after the replaced character each time.
    assert returns(fixture, "get_path") == [["x\U0001f601!y", "\U0001fa00!z", "caf\u00e9s"]]
    state = fixture["expected_state"]["map"]
    assert state[entry_key(IDENT, n(1))]["map"]["content"] == {"text": "x\U0001f601!y"}
    assert state[entry_key(IDENT, n(2))]["map"]["content"] == {"text": "\U0001fa00!z"}
    assert state[entry_key(IDENT, n(3))]["map"]["content"] == {"text": "cafe\u0300s"}
    assert errors(fixture) == ["LAE-PROJ-007"] * 3


def test_move_and_remove() -> None:
    fixture = load("move-and-remove")
    k = [entry_key(CLASS, AAT + str(i)) for i in range(1, 6)]
    new = entry_key(CLASS, AAT + "9")
    listed = returns(fixture, "list_entries")
    assert listed[0] == [k[4], k[1], k[3], k[2], k[0]]
    assert listed[1] == [k[1], k[4], k[3], k[2], k[0]]
    # Concurrent: a moved 3 to the front, b inserted 9 before 3's old place.
    assert listed[2] == [k[2], k[1], k[4], k[3], new, k[0]]
    assert errors(fixture) == ["LAE-PROJ-008"] * 5
    assert returns(fixture, "remove_entry") == [False] + [True] * 6 + [False, True]
    (emptied,) = returns(fixture, "project")
    assert CLASS not in emptied
    assert fixture["expected"][CLASS] == [{"id": AAT + "10", "type": "Type"}]
    assert "member_of" not in fixture["expected"]
    assert "member_of" not in fixture["expected_state"]["map"]


def test_scalars_last_writer_wins() -> None:
    fixture = load("scalars-last-writer-wins")
    assert fixture["clients"] == {"a": 101, "b": 202}
    expected = fixture["expected"]
    (dimension,) = expected["dimension"]
    assert dimension["value"] == 30  # b has the higher client id
    assert (dimension["lower_value_limit"], dimension["upper_value_limit"]) == (-3, 0.1)
    assert dimension["unit"] == {"id": AAT + "300379098", "type": "MeasurementUnit"}
    assert expected["timespan"] == {
        "id": n(20),
        "type": "TimeSpan",
        "begin_of_the_begin": "1500-01-01T00:00:00Z",
    }
    assert expected["x_text"] == "from a"  # a write survives a concurrent removal
    assert expected["x_flag"] is True and expected["x_none"] is None
    state = fixture["expected_state"]["map"]
    assert state["content"] == {"plain": "a plain string: the root is no Name"}
    assert state["x_none"] == {"plain": None}
    assert errors(fixture) == ["LAE-PROJ-007"] * 3


def test_single_value_and_entries() -> None:
    fixture = load("single-value-and-entries")
    state = fixture["expected_state"]["map"]
    expected = fixture["expected"]
    assert [i["id"] for i in expected["x_note"]] == [AAT + "1", AAT + "5"]
    assert "x_note" not in state  # the ignored single value went with the next insert
    assert expected["x_other"] == [{"id": n(1), "type": "Name", "content": "entry"}]
    assert "map" in state["x_other"]  # still stored, ignored by the projection (R11)
    assert "shows" not in state
    assert len(expected["shows"]) == 2
    assert errors(fixture) == ["LAE-PROJ-006"] + ["LAE-PROJ-007"] * 3


def test_write_forbidden_keys() -> None:
    """Step 1.19a: ``_label`` joins ``id`` and ``type`` (``WRITE_FORBIDDEN_KEYS``)."""
    fixture = load("write-forbidden-keys")
    assert errors(fixture) == ["LAE-PROJ-007"] * len(fixture["steps"])
    assert fixture["expected"] == fixture["initial"]
    assert fixture["expected_state"] == fixture["initial_state"]
    paths = [step["args"]["path"] for step in fixture["steps"]]
    assert {"_label", "identified_by[Name]._label", "id", "produced_by.type"} <= set(paths)


def test_production_contributors() -> None:
    """Issue #236: the old-shape agents become Production parts, an agent added meanwhile by an
    old-shape client is kept beside them, and the parts carry role, agent, "after" and statement."""
    fixture = load("production-contributors")
    production = fixture["expected"]["produced_by"]
    assert [part["id"] for part in production["part"]] == [n(11), n(10)]  # moved up
    assert all(part["type"] == "Production" for part in production["part"])
    after, artist = production["part"]
    assert artist["classified_as"] == [{"id": AAT + "300025103", "type": "Type"}]
    assert [a["id"] for a in artist["carried_out_by"]] == ["https://example.org/id/person-1"]
    assert [a["id"] for a in after["carried_out_by"]] == ["https://example.org/id/group-1"]
    assert [a["id"] for a in after["influenced_by"]] == ["https://example.org/id/person-1"]
    assert after["referred_to_by"][0]["classified_as"][0]["id"] == AAT + "300435446"
    # The concurrent old-shape write survives; the two converted agents are gone from there.
    assert production["carried_out_by"] == [
        {"id": "https://example.org/id/person-3", "type": "Person"}
    ]
    assert production["timespan"] == fixture["initial"]["produced_by"]["timespan"]
    assert errors(fixture) == []


def test_identifier_assigner() -> None:
    """Issue #239: an assigner creates the assignment, clearing the last agent of an assignment
    that holds nothing else removes it, and an agent joins an assignment that holds LUX's
    ``motivated_by``."""
    fixture = load("identifier-assigner")
    first, second, third = fixture["expected"]["identified_by"]
    yuag = [{"id": "https://example.org/id/group-yuag", "type": "Group"}]
    assert first["assigned_by"] == [
        {"id": n(10), "type": "AttributeAssignment", "carried_out_by": yuag}
    ]
    assert "assigned_by" not in second
    assert third["assigned_by"] == [
        {
            "id": n(5),
            "type": "AttributeAssignment",
            "carried_out_by": yuag,
            "motivated_by": [{"id": "https://example.org/id/set-collection", "type": "Set"}],
        }
    ]
    # One path reads every assigner, from either client.
    assert returns(fixture, "get_path")[0] == yuag + yuag
    assert errors(fixture) == []


def test_dimension_part_measured() -> None:
    """Issue #240: the part measured creates the assignment, replaces LUX's own type, and is
    cleared without removing an assignment that still says who measured; the Dimensions
    statement another client added meanwhile is kept."""
    fixture = load("dimension-part-measured")
    first, second, third = fixture["expected"]["dimension"]
    assert first["assigned_by"] == [
        {
            "id": n(10),
            "type": "AttributeAssignment",
            "classified_as": [{"id": AAT + "300404391", "type": "Type"}],
        }
    ]
    assert second["assigned_by"][0]["classified_as"] == [{"id": AAT + "300014844", "type": "Type"}]
    assert third["assigned_by"] == [
        {
            "id": n(5),
            "type": "AttributeAssignment",
            "carried_out_by": [{"id": "https://example.org/id/group-ycba", "type": "Group"}],
        }
    ]
    (statement,) = fixture["expected"]["referred_to_by"]
    assert statement["classified_as"] == [{"id": AAT + "300435430", "type": "Type"}]
    assert errors(fixture) == []


def test_text_publication() -> None:
    """Issue #204: "Add publication" writes an Activity typed Publishing; its publisher, date
    and place make the linked.art Document page's shape; LUX's publication keeps its own type
    and display date and gains the publisher another client gave it; the result passes the
    vendored JSON Schema and the generated SHACL shapes."""
    fixture = load("text-publication")
    lux, new = fixture["expected"]["used_for"]
    public = strip_internal_iris(fixture["expected"], RECORD)["used_for"][1]
    assert new["id"] == n(10)
    assert public == {
        "type": "Activity",
        "classified_as": [{"id": AAT + "300054686", "type": "Type"}],
        "carried_out_by": [{"id": "https://example.org/id/group-meulenhoff", "type": "Group"}],
        "timespan": {
            "type": "TimeSpan",
            "begin_of_the_begin": "1969-01-01T00:00:00Z",
            "end_of_the_end": "1969-12-31T23:59:59Z",
            "identified_by": [
                {
                    "type": "Name",
                    "content": "1969",
                    "classified_as": [{"id": "http://id.loc.gov/datatypes/edtf", "type": "Type"}],
                }
            ],
        },
        "took_place_at": [{"id": "https://example.org/id/place-amsterdam", "type": "Place"}],
    }
    assert lux["classified_as"] == fixture["initial"]["used_for"][0]["classified_as"]
    assert lux["timespan"] == fixture["initial"]["used_for"][0]["timespan"]
    assert lux["carried_out_by"] == [
        {"id": "https://example.org/id/group-yale-press", "type": "Group"}
    ]
    assert fixture["expected"]["language"] == [{"id": AAT + "300388277", "type": "Language"}]
    # Every client reads both publishers through one path.
    assert [ref["id"] for ref in returns(fixture, "get_path")[0]] == [
        "https://example.org/id/group-yale-press",
        "https://example.org/id/group-meulenhoff",
    ]
    assert errors(fixture) == []

    found = validate_document(fixture["expected"], RECORD, context_version=1)
    assert found.ok, [item.code for item in found.items]
    assert not [item for item in found.items if item.code.startswith("LAE-SHACL")]
    assert not [item for item in found.items if item.code.startswith("LAE-SCHEMA")]


def test_visual_depiction() -> None:
    """Issue #205: the depiction slots of the VisualItem profile write ``represents``,
    ``represents_instance_of_type`` and ``about`` as the linked.art Aboutness page models them;
    a right added in the Rights slot has its licence, its name (created by the first character
    typed, R21) and its holder, as the linked.art Rights page models it; the right that was
    there is unchanged; the result passes the vendored JSON Schema and the generated SHACL
    shapes."""
    fixture = load("visual-depiction")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    jeanne = {"id": "https://example.org/id/person-jeanne", "type": "Person"}
    assert public["represents"] == [jeanne]
    assert public["represents_instance_of_type"] == [{"id": AAT + "300046218", "type": "Type"}]
    assert public["about"] == [{"id": AAT + "300133097", "type": "Type"}]
    assert public["classified_as"] == [{"id": AAT + "300021503", "type": "Type"}]
    kept, added = expected["subject_to"]
    assert kept == fixture["initial"]["subject_to"][0]
    assert added["id"] == n(10)
    assert public["subject_to"][1] == {
        "type": "Right",
        "classified_as": [{"id": "http://rightsstatements.org/vocab/InC/1.0/", "type": "Type"}],
        "identified_by": [{"type": "Name", "content": "In Copyright"}],
        "possessed_by": [{"id": "https://example.org/id/group-rights-holder", "type": "Group"}],
    }
    # Every client reads both rights' names through one path.
    assert returns(fixture, "get_path")[0] == ["Public Domain", "In Copyright"]
    assert errors(fixture) == []

    found = validate_document(expected, RECORD, context_version=1)
    assert found.ok, [item.code for item in found.items]
    assert not [item for item in found.items if item.code.startswith("LAE-SHACL")]
    assert not [item for item in found.items if item.code.startswith("LAE-SCHEMA")]


def test_encounter_find_spot() -> None:
    """Issue #198: 'Add find spot or collecting event' writes an ``Encounter`` the object is
    ``encountered_by``, with its find spot, collector and date, as the linked.art Production page
    ('Discovery versus Production') models it; the collecting event that was there, in LUX's
    shape, keeps its label and place and gains its collector; the result passes the vendored
    JSON Schema and the generated SHACL shapes."""
    fixture = load("encounter-find-spot")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    locality = "https://example.org/id/place-lance-creek"
    kept, added = public["encountered_by"]
    assert kept == {
        "type": "Encounter",
        "_label": "Collecting Event",
        "took_place_at": [{"id": locality, "type": "Place", "_label": "Lance Creek"}],
        "carried_out_by": [
            {"id": "https://example.org/id/group-peabody-expedition", "type": "Group"}
        ],
    }
    assert added == {
        "type": "Encounter",
        "took_place_at": [{"id": locality, "type": "Place"}],
        "carried_out_by": [{"id": "https://example.org/id/person-hatcher", "type": "Person"}],
        "timespan": {
            "type": "TimeSpan",
            "begin_of_the_begin": "1891-01-01T00:00:00Z",
            "end_of_the_end": "1891-12-31T23:59:59Z",
            "identified_by": [
                {
                    "type": "Name",
                    "content": "1891",
                    "classified_as": [{"id": "http://id.loc.gov/datatypes/edtf", "type": "Type"}],
                }
            ],
        },
    }
    assert expected["encountered_by"][1]["id"] == n(10)
    # Both clients read both encounters' find spots and collectors through one path.
    assert returns(fixture, "get_path")[0] == [
        {"id": locality, "type": "Place", "_label": "Lance Creek"},
        {"id": locality, "type": "Place"},
    ]
    assert errors(fixture) == []

    found = validate_document(expected, RECORD, context_version=1)
    assert found.ok, [item.code for item in found.items]
    assert not [item for item in found.items if item.code.startswith("LAE-SHACL")]
    assert not [item for item in found.items if item.code.startswith("LAE-SCHEMA")]


def test_digital_standards() -> None:
    """Issue #206: a IIIF manifest's digital object ``conforms_to`` the Presentation API (the
    versioned context, as Yale writes it and the link lookup completes it), with its media type
    and title; an image's IIIF image service, created by the first write through
    ``digitally_available_via[DigitalService]`` (R21), ``conforms_to`` the Image API, as the
    linked.art Digital Integration page models both; the web page that was there is unchanged;
    the result passes the vendored JSON Schema and the generated SHACL shapes."""
    fixture = load("digital-standards")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    page, manifest = public["subject_of"]
    assert page == strip_internal_iris(fixture["initial"], RECORD)["subject_of"][0]
    presentation = {
        "id": "http://iiif.io/api/presentation/3/context.json",
        "type": "InformationObject",
    }
    assert manifest == {
        "type": "LinguisticObject",
        "digitally_carried_by": [
            {
                "type": "DigitalObject",
                "access_point": [
                    {"id": "https://manifests.example.org/obj/12507", "type": "DigitalObject"}
                ],
                "conforms_to": [presentation],
                "format": "application/ld+json",
                "identified_by": [{"type": "Name", "content": "Torosaurus Gladius"}],
            }
        ],
    }
    service = "https://iiif.example.org/iiif/3/45567"
    image_api = {"id": "http://iiif.io/api/image", "type": "InformationObject"}
    assert public["representation"] == [
        {
            "type": "VisualItem",
            "digitally_shown_by": [
                {
                    "type": "DigitalObject",
                    "access_point": [
                        {"id": f"{service}/full/max/0/default.jpg", "type": "DigitalObject"}
                    ],
                    "digitally_available_via": [
                        {
                            "type": "DigitalService",
                            "access_point": [{"id": service, "type": "DigitalObject"}],
                            "conforms_to": [image_api],
                        }
                    ],
                }
            ],
        }
    ]
    assert returns(fixture, "get_path") == [[presentation], [image_api]]
    assert errors(fixture) == []

    found = validate_document(expected, RECORD, context_version=1)
    assert found.ok, [item.code for item in found.items]
    assert not [item for item in found.items if item.code.startswith("LAE-SHACL")]
    assert not [item for item in found.items if item.code.startswith("LAE-SCHEMA")]


def test_provenance_acquisition() -> None:
    """Issue #209: the provenance widget's parts, as the linked.art Acquisition and Custody pages
    model them: an ``Acquisition`` of the object from the seller to the buyer; 'Add payment'
    writes a ``Payment`` whose ``paid_amount`` is one ``MonetaryAmount`` (created by the first
    write through it, R21) with a value and a currency, from the payer to the payee; 'Add
    transfer of custody' a ``TransferOfCustody`` of the object, typed Loan. The record is a
    provenance activity, and passes the vendored ``provenance.json`` and the generated SHACL
    shapes."""
    fixture = load("provenance-acquisition")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    spring = {"id": "https://example.org/id/object-spring", "type": "HumanMadeObject"}
    manet = {"id": "https://example.org/id/person-manet", "type": "Person"}
    proust = {"id": "https://example.org/id/person-proust", "type": "Person"}
    francs = {"id": AAT + "300412016", "type": "Currency"}
    acquisition, payment, custody = public["part"]
    assert acquisition == {
        "type": "Acquisition",
        "transferred_title_of": [{**spring, "_label": "Spring"}],
        "transferred_title_from": [manet],
        "transferred_title_to": [proust],
    }
    assert payment == {
        "type": "Payment",
        "paid_amount": {"type": "MonetaryAmount", "value": 3000, "currency": francs},
        "paid_from": [proust],
        "paid_to": [manet],
    }
    assert custody == {
        "type": "TransferOfCustody",
        "classified_as": [{"id": AAT + "300417645", "type": "Type"}],
        "transferred_custody_of": [spring],
        "transferred_custody_from": [{"id": "https://example.org/id/group-getty", "type": "Group"}],
        "transferred_custody_to": [{"id": "https://example.org/id/group-aic", "type": "Group"}],
    }
    # The amount is one node (a single-valued property), never an array entry.
    assert expected["part"][1]["paid_amount"]["id"] == n(11)
    assert returns(fixture, "get_path") == [[francs], [proust]]
    assert errors(fixture) == []

    assert schema_name_for(expected, NOTHING_KNOWN) == "provenance.json"
    found = validate_document(expected, RECORD, context_version=1)
    assert found.ok, [item.code for item in found.items]
    assert not [item for item in found.items if item.code.startswith("LAE-SHACL")]
    assert not [item for item in found.items if item.code.startswith("LAE-SCHEMA")]


def _year(year: str) -> dict[str, Any]:
    """A year as the edtf widget writes it (internal IRIs stripped)."""
    return {
        "type": "TimeSpan",
        "begin_of_the_begin": f"{year}-01-01T00:00:00Z",
        "end_of_the_end": f"{year}-12-31T23:59:59Z",
        "identified_by": [
            {
                "type": "Name",
                "content": year,
                "classified_as": [{"id": "http://id.loc.gov/datatypes/edtf", "type": "Type"}],
            }
        ],
    }


def _valid(expected: dict[str, Any]) -> None:
    found = validate_document(expected, RECORD, context_version=1)
    assert found.ok, [item.code for item in found.items]
    assert not [item for item in found.items if item.code.startswith("LAE-SHACL")]
    assert not [item for item in found.items if item.code.startswith("LAE-SCHEMA")]


def test_person_life_events() -> None:
    """Issue #199: the birth and death widgets write through ``born.timespan``,
    ``born.took_place_at`` and the same under ``died`` (the paths of the date and place slots
    they replace), inside the events that are there; 'Add professional activity' writes an
    ``Activity`` typed Professional Activities (aat:300393177) the person ``carried_out``, with
    its dates and a more specific type, as the linked.art Actors page ('Active Dates') models
    it; membership is a plain ``member_of`` reference. The result passes the vendored JSON
    Schema and the generated SHACL shapes."""
    fixture = load("person-life-events")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    tolland = "http://vocab.getty.edu/tgn/2017460"
    hartford = "http://vocab.getty.edu/tgn/7013695"
    new_haven = "http://vocab.getty.edu/tgn/7007567"
    assert public["born"] == {
        "type": "Birth",
        "took_place_at": [{"id": tolland, "type": "Place"}],
        "timespan": _year("1811"),
    }
    assert public["died"] == {
        "type": "Death",
        "took_place_at": [
            {"id": hartford, "type": "Place"},
            {"id": new_haven, "type": "Place"},
        ],
        "timespan": _year("1881"),
    }
    # The existing events keep their nodes: the date is written inside them.
    assert expected["born"]["id"] == n(1)
    assert expected["died"]["id"] == n(2)
    assert public["carried_out"] == [
        {
            "type": "Activity",
            "classified_as": [
                {"id": AAT + "300393177", "type": "Type"},
                {"id": AAT + "300025136", "type": "Type"},
            ],
            "timespan": _year("1832"),
        }
    ]
    assert public["member_of"] == [
        {"id": "https://example.org/id/group-guild-of-st-luke", "type": "Group"}
    ]
    assert returns(fixture, "get_path") == [
        [{"id": tolland, "type": "Place"}],
        [{"id": hartford, "type": "Place"}, {"id": new_haven, "type": "Place"}],
    ]
    assert errors(fixture) == []
    _valid(expected)


def test_group_formation_activity() -> None:
    """Issue #200: a formation's founder (``carried_out_by``, which a ``Formation`` has) and place
    join LUX's formation; the first write to an absent dissolution creates the ``Dissolution``
    and its time-span (R21); LUX's professional activity, typed with LUX's own concept, keeps
    everything and gains a place; a second one is typed Professional Activities. The result
    passes the vendored JSON Schema and the generated SHACL shapes."""
    fixture = load("group-formation-activity")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    new_haven = "http://vocab.getty.edu/tgn/7007567"
    hartford = "http://vocab.getty.edu/tgn/7013695"
    trumbull = {"id": "https://example.org/id/person-trumbull", "type": "Person"}
    assert public["formed_by"] == {
        "type": "Formation",
        "timespan": {
            "type": "TimeSpan",
            "identified_by": [{"type": "Name", "content": "1832"}],
            "begin_of_the_begin": "1832-01-01T00:00:00Z",
            "end_of_the_end": "1832-12-31T23:59:59Z",
        },
        "carried_out_by": [trumbull],
        "took_place_at": [{"id": new_haven, "type": "Place"}],
    }
    assert public["dissolved_by"] == {"type": "Dissolution", "timespan": _year("1867")}
    lux, added = public["carried_out"]
    assert lux == {
        "type": "Activity",
        "classified_as": [
            {
                "id": "https://example.org/concept/professional-activities",
                "type": "Type",
                "_label": "Professional Activities",
                "equivalent": [{"id": AAT + "300393177", "type": "Type"}],
            }
        ],
        "timespan": {
            "type": "TimeSpan",
            "begin_of_the_begin": "1832-01-01T00:00:00Z",
            "end_of_the_end": "1867-12-31T23:59:59Z",
        },
        "took_place_at": [{"id": new_haven, "type": "Place"}],
    }
    assert added == {
        "type": "Activity",
        "classified_as": [{"id": AAT + "300393177", "type": "Type"}],
        "took_place_at": [{"id": hartford, "type": "Place"}],
    }
    assert public["member_of"] == [{"id": "https://example.org/id/group-yale", "type": "Group"}]
    assert returns(fixture, "get_path") == [
        [{"id": new_haven, "type": "Place"}, {"id": hartford, "type": "Place"}],
        [trumbull],
    ]
    assert errors(fixture) == []
    _valid(expected)


def test_production_attribution() -> None:
    """Wave 3 item 10 (ADR-0067): an uncertain attribution is an ``AttributeAssignment`` on the
    production, typed Possibly by, that assigns a ``part`` its artist carried out, with who made
    it and when, exactly as the linked.art Assertion page ('Uncertain or Former Assignments')
    writes it; an earlier attribution of the whole object assigns ``produced_by`` on the object.
    The production's own part (the current artist) is untouched. The result passes the vendored
    JSON Schema and the generated SHACL shapes."""
    fixture = load("production-attribution")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    corrodi = {"id": "https://example.org/id/person-corrodi", "type": "Person"}
    ducros = {"id": "https://example.org/id/person-ducros", "type": "Person"}
    assert public["produced_by"]["part"] == [
        {
            "type": "Production",
            "classified_as": [{"id": AAT + "300025103", "type": "Type"}],
            "carried_out_by": [
                {
                    "id": "https://example.org/id/person-rosa",
                    "type": "Person",
                    "_label": "Salvator Rosa",
                }
            ],
        }
    ]
    assert public["produced_by"]["attributed_by"] == [
        {
            "type": "AttributeAssignment",
            "classified_as": [{"id": AAT + "300404272", "type": "Type"}],
            "assigned_property": "part",
            "assigned": [{"type": "Production", "carried_out_by": [corrodi]}],
            "carried_out_by": [{"id": "https://example.org/id/person-curator", "type": "Person"}],
            "timespan": _year("1950"),
        }
    ]
    assert public["attributed_by"] == [
        {
            "type": "AttributeAssignment",
            "classified_as": [{"id": AAT + "300404270", "type": "Type"}],
            "assigned_property": "produced_by",
            "assigned": [{"type": "Production", "carried_out_by": [ducros]}],
            "referred_to_by": [
                {
                    "type": "LinguisticObject",
                    "content": "Formerly attributed to Louis Ducros",
                    "classified_as": [{"id": AAT + "300435446", "type": "Type"}],
                }
            ],
        }
    ]
    # The production keeps its node; the assigned part is a node of its own (R21).
    assert expected["produced_by"]["id"] == n(1)
    assert expected["produced_by"]["attributed_by"][0]["assigned"][0]["id"] == n(11)
    assert returns(fixture, "get_path") == [[ducros], [corrodi]]
    assert errors(fixture) == []
    _valid(expected)


def test_the_corpus_possibly_by_has_the_shape_the_widget_writes() -> None:
    """The linked.art example of 'possibly by' (``object-forum-1``) is the shape the widget writes:
    the same keys on the assignment and on the assigned part."""
    forum = json.loads(
        (
            Path(__file__).resolve().parents[3] / "tests/corpus/linkedart/object-forum-1.json"
        ).read_text(encoding="utf-8")
    )
    (example,) = forum["produced_by"]["attributed_by"]
    written = strip_internal_iris(load("production-attribution")["expected"], RECORD)[
        "produced_by"
    ]["attributed_by"][0]
    assert example["assigned_property"] == written["assigned_property"] == "part"
    assert example["classified_as"][0]["id"] == written["classified_as"][0]["id"]
    assert [part["type"] for part in example["assigned"]] == ["Production"]
    assert set(example["assigned"][0]) == set(written["assigned"][0]) == {"type", "carried_out_by"}


def test_exhibition_venue() -> None:
    """Issue #208: one venue of an exhibition at several venues, as the linked.art Exhibitions
    page models it: an ``Activity`` typed Exhibition, ``part_of`` the travelling exhibition (one
    reference), ``influenced_by`` its concept (a ``PropositionalObject``), ``used_specific_object``
    the ``Set`` of the objects it shows, with its place, organizer and dates. It passes the
    vendored ``event.json`` and the generated SHACL shapes."""
    fixture = load("exhibition-venue")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    assert public["part_of"] == {
        "id": "https://example.org/id/activity-manet-beauty",
        "type": "Activity",
        "_label": "Manet and Modern Beauty",
    }
    assert public["influenced_by"] == [
        {"id": "https://example.org/id/concept-manet-beauty", "type": "PropositionalObject"}
    ]
    objects = {
        "id": "https://example.org/id/set-manet-beauty-aic",
        "type": "Set",
        "_label": "Manet and Modern Beauty",
    }
    assert public["used_specific_object"] == [objects]
    assert public["took_place_at"] == [
        {"id": "https://example.org/id/place-chicago", "type": "Place"}
    ]
    assert public["carried_out_by"] == [{"id": "https://example.org/id/group-aic", "type": "Group"}]
    assert public["timespan"]["begin_of_the_begin"] == "2019-05-26T00:00:00Z"
    assert public["timespan"]["end_of_the_end"] == "2019-09-08T23:59:59Z"
    # The class filter of the path types the new reference (R22).
    assert returns(fixture, "get_path")[1] == [objects]
    assert errors(fixture) == []

    assert schema_name_for(expected, NOTHING_KNOWN) == "event.json"
    found = validate_document(expected, RECORD, context_version=1)
    assert found.ok, [item.code for item in found.items]
    assert not [item for item in found.items if item.code.startswith("LAE-SHACL")]
    assert not [item for item in found.items if item.code.startswith("LAE-SCHEMA")]


def test_exhibition_concept() -> None:
    """Issue #208: the concept of an exhibition, a ``PropositionalObject`` record typed Exhibition
    (aat:300417531), about its subjects, whose creation (created by the first write through
    ``created_by``, R21) is influenced by the artist whose works were shown and has a curator as
    a contributor. It passes the vendored ``abstract.json`` and the generated SHACL shapes."""
    fixture = load("exhibition-concept")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    manet = {"id": "https://example.org/id/person-manet", "type": "Person"}
    assert public["about"] == [{"id": AAT + "300055821", "type": "Type"}, manet]
    assert public["created_by"] == {
        "type": "Creation",
        "influenced_by": [manet],
        "part": [
            {
                "type": "Creation",
                "carried_out_by": [{"id": "https://example.org/id/person-allan", "type": "Person"}],
            }
        ],
    }
    assert expected["created_by"]["id"] == n(10)
    assert errors(fixture) == []

    assert schema_name_for(expected, NOTHING_KNOWN) == "abstract.json"
    found = validate_document(expected, RECORD, context_version=1)
    assert found.ok, [item.code for item in found.items]
    assert not [item for item in found.items if item.code.startswith("LAE-SHACL")]
    assert not [item for item in found.items if item.code.startswith("LAE-SCHEMA")]


def test_set_typical_member() -> None:
    """Issue #203: 'Add typical object' writes a description embedded in the set's
    ``members_exemplified_by`` (no ``id`` once published), typed Painting, with its production
    (created inside the new node by the first write, R21): a date as the edtf widget writes it
    and an artist as a part with a role, as the linked.art Collections page ('Prototypical
    Members') models it. LUX's member, an object with a production date, keeps everything and
    gains a place. The result passes the vendored ``set.json`` and the generated SHACL shapes."""
    fixture = load("set-typical-member")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    new_haven = {"id": "https://example.org/id/place-new-haven", "type": "Place"}
    manet = {"id": "https://example.org/id/person-manet", "type": "Person"}
    lux, added = public["members_exemplified_by"]
    assert lux == {
        "type": "HumanMadeObject",
        "_label": "Faculty Biblio., 1956 - 1959",
        "produced_by": {
            "type": "Production",
            "timespan": {
                "type": "TimeSpan",
                "identified_by": [
                    {
                        "type": "Name",
                        "content": "1956 - 1959",
                        "classified_as": [
                            {"id": "https://example.org/concept/display-title", "type": "Type"}
                        ],
                    }
                ],
                "begin_of_the_begin": "1956-01-01T00:00:00",
                "end_of_the_end": "1959-12-31T23:59:59",
            },
            "took_place_at": [new_haven],
        },
    }
    assert added == {
        "type": "HumanMadeObject",
        "classified_as": [{"id": AAT + "300033618", "type": "Type"}],
        "produced_by": {
            "type": "Production",
            "timespan": _year("1874"),
            "part": [
                {
                    "type": "Production",
                    "classified_as": [{"id": AAT + "300025103", "type": "Type"}],
                    "carried_out_by": [manet],
                }
            ],
        },
    }
    # The existing member keeps its nodes: the place is written inside its production.
    assert expected["members_exemplified_by"][0]["produced_by"]["id"] == n(2)
    assert returns(fixture, "get_path") == [[new_haven], [manet]]
    assert errors(fixture) == []

    assert schema_name_for(expected, NOTHING_KNOWN) == "set.json"
    _valid(expected)


def test_person_name_parts() -> None:
    """Issue #199: name parts are ``Name`` nodes in the name's ``part``, each with its text and
    a type of ``vocab:person_name_parts`` (Given Name, Family Name), as the linked.art Names
    section ('Name Parts') models them. A part added empty and then written, and one added
    whole by another client, are both kept beside the name's own text. The result passes the
    vendored ``person.json`` and the generated SHACL shapes."""
    fixture = load("person-name-parts")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    (name,) = public["identified_by"]
    assert name["content"] == "Elena Iarskaia-Smirnova"
    assert name["classified_as"] == [{"id": AAT + "300404670", "type": "Type"}]
    assert sorted(name["part"], key=lambda part: part["content"]) == [
        {
            "type": "Name",
            "content": "Elena",
            "classified_as": [{"id": AAT + "300404651", "type": "Type"}],
        },
        {
            "type": "Name",
            "content": "Iarskaia-Smirnova",
            "classified_as": [{"id": AAT + "300404652", "type": "Type"}],
        },
    ]
    assert errors(fixture) == []
    _valid(expected)


def test_period_extent() -> None:
    """Issue #208: a ``Period`` record with its temporal extent (``timespan``, as the edtf widget
    writes it, created by the first write, R21), its geographic extent (``took_place_at``), the
    larger period it falls within (``during``) and its type, as the linked.art page on periods,
    events and activities models them. It passes the vendored ``event.json`` and the generated
    SHACL shapes."""
    fixture = load("period-extent")
    expected = fixture["expected"]
    public = strip_internal_iris(expected, RECORD)
    europe = {"id": "https://example.org/id/place-europe", "type": "Place"}
    century = {"id": "https://example.org/id/period-19th-century", "type": "Period"}
    assert public["timespan"] == _year("1848")
    assert public["took_place_at"] == [europe]
    assert public["during"] == [century]
    assert public["classified_as"] == [{"id": AAT + "300081446", "type": "Type"}]
    assert returns(fixture, "get_path") == [[century], [europe]]
    assert errors(fixture) == []

    assert schema_name_for(expected, NOTHING_KNOWN) == "event.json"
    _valid(expected)
