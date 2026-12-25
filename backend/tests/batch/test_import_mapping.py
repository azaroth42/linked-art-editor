"""Batch import from CSV: the mapping, placement through ``lae.projection.ops``, bad cells,
EDTF bounds, updates (Step 2.15; contract 2.15 §2.7, §3.1 items 6-8, §5 tests 14-18)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, get_args

import pytest
from pycrdt import Doc
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.api.errors import ApiError
from lae.api.profiles import Widget
from lae.api.records import new_record_data
from lae.batch import errors, mapping
from lae.batch.mapping import (
    CellFacts,
    edtf_level0_bounds,
    load_mapping,
    place_cells,
    resolve_mapping,
)
from lae.db.models import EntityLabel, EntityLabelStatus, Record, RecordStatus
from lae.ids import NODE_PATH
from lae.projection import ProjectionError, assign_node_iris, hydrate, ops, project
from lae.validation.rules import EDTF_TYPE
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.api.conftest import BASE_URI
from tests.batch.conftest import (
    Curated,
    bulk_load,
    codes,
    import_items,
    new_uri,
    staged_import,
    thing,
    upload,
)
from tests.merge.conftest import merged, published_person
from tests.publish.conftest import Caller

pytestmark = pytest.mark.usefixtures("fresh_index")

DATA = Path(__file__).parent / "data" / "import"
AAT = "http://vocab.getty.edu/aat/"
PAINTER = f"{AAT}300025136"
ACCESSION = f"{AAT}300312355"
HEIGHT = f"{AAT}300055644"
CM = f"{AAT}300379098"
ENGLISH = f"{AAT}300388277"
PLACE = "https://places.example.org/amsterdam"


def canon(value: Any, uri: str) -> Any:
    """``value`` with the record's node IRIs numbered in document order (they are random)."""
    seen: dict[str, str] = {}

    def walk(item: Any) -> Any:
        if isinstance(item, dict):
            out = {}
            for key, inner in sorted(item.items()):
                if key == "id" and isinstance(inner, str) and inner.startswith(uri + NODE_PATH):
                    out[key] = seen.setdefault(inner, f"node-{len(seen)}")
                else:
                    out[key] = walk(inner)
            return out
        if isinstance(item, list):
            return [walk(inner) for inner in item]
        return item

    return walk(value)


# -- 14 -----------------------------------------------------------------------------------------

LAUGHS = "a: &a [x, x]\nb: &b [*a, *a]\nc: &c [*b, *b]\nclass: Person\ncolumns: {}\n"

MAPPINGS: dict[str, tuple[str, str, str]] = {
    # reason: (mapping, CSV header line, path)
    "yaml": ("class: [Person\n", "Name", ""),
    "alias": (LAUGHS, "Name", ""),
    "too_large": ("class: Person\ncolumns: {}\n#" + "x" * 70_000 + "\n", "Name", ""),
    "shape": ("class: Person\ncolumns: {Name: names}\nextra: 1\n", "Name", "extra"),
    "unknown_class": ("class: Banana\ncolumns: {Name: names}\n", "Name", "class"),
    "unknown_slot": ("class: Person\ncolumns: {Name: nicknames}\n", "Name", "columns.Name"),
    "unsupported_widget": ("class: Person\ncolumns: {Pic: representation}\n", "Pic", "columns.Pic"),
    "option_not_allowed": (
        "class: Person\ncolumns: {Name: {slot: names, unit: 'http://x.example/cm'}}\n",
        "Name",
        "columns.Name.unit",
    ),
    "unknown_header": (
        "class: Person\ncolumns: {Name: names, Born: birth_date}\n",
        "Name",
        "columns.Born",
    ),
    "id_mapped": ("class: Person\ncolumns: {id: names}\n", "id", "columns.id"),
    "slot_twice": (
        "class: Person\ncolumns: {Born: birth_date, Born2: birth_date}\n",
        "Born,Born2",
        "columns.Born2",
    ),
    "separator_on_single": (
        "class: Person\ncolumns: {Born: {slot: birth_date, separator: '|'}}\n",
        "Born",
        "columns.Born.separator",
    ),
}


@pytest.mark.parametrize("reason", list(MAPPINGS))
async def test_mapping_yaml_is_validated_with_codes(
    reason: str, curated: Curated, editor: Caller
) -> None:
    text, header, path = MAPPINGS[reason]

    response = await upload(curated, editor, f"{header}\nx\n".encode(), fmt="csv", mapping=text)

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == errors.IMPORT_BAD_MAPPING
    assert (body["params"]["reason"], body["params"]["path"]) == (reason, path)


# -- review of #267 ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["[" * 30_000, "{a: " * 12_000, '{"class": "Person", "columns": ' + "[" * 20_000],
    ids=["flow_sequences", "flow_mappings", "json"],
)
async def test_a_mapping_nested_too_deeply_is_refused_not_a_500(
    text: str, curated: Curated, editor: Caller
) -> None:
    """PyYAML composes recursively: under ``MAPPING_MAX_BYTES`` of ``[`` raised
    ``RecursionError`` out of the staging request."""
    response = await upload(curated, editor, b"Name\nx\n", fmt="csv", mapping=text)

    assert response.status_code == 422, response.text
    body = response.json()
    assert (body["code"], body["params"]["reason"]) == (errors.IMPORT_BAD_MAPPING, "yaml")


# -- 15 -----------------------------------------------------------------------------------------

PERSON_MAPPING = f"""
class: Person
columns:
  Names: {{slot: names, separator: "|", language: "{ENGLISH}"}}
  Accession: {{slot: identifiers, classified_as: ["{ACCESSION}"]}}
  Job: occupation
  Born: birth_date
  Born in: birth_place
  Bio: {{slot: biography, language: "{ENGLISH}"}}
"""

OBJECT_MAPPING = f"""
class: HumanMadeObject
columns:
  Height: {{slot: dimensions, classified_as: ["{HEIGHT}"], unit: "{CM}"}}
  Maker: {{slot: production, classified_as: ["{PAINTER}"]}}
"""

PLACE_MAPPING = """
class: Place
columns:
  Shape: boundary
"""

# Issues #199, #200: a single event slot (Group ``formation``, ``formed_by``) is one widget in the
# form; its date, place and agents are slots of their own for CSV (``lae.profiles.event_parts``).
GROUP_MAPPING = """
class: Group
columns:
  Founded: formation_date
  Founded in: formation_place
  Founders: {slot: formation_agents, separator: "|"}
  Dissolved: dissolution_date
"""


def expected_person(doc: Doc[Any]) -> None:
    """What the editor's widgets write for the Person row (the ops the importer must call)."""
    for name in ("Ada Lovelace", "Augusta Ada King"):
        ops.add_node(
            doc,
            "identified_by[Name]",
            {"type": "Name", "content": name, "language": [{"id": ENGLISH, "type": "Language"}]},
        )
    ops.add_node(
        doc,
        "identified_by[Identifier]",
        {
            "type": "Identifier",
            "content": "ADA-1",
            "classified_as": [{"id": ACCESSION, "type": "Type"}],
        },
    )
    ops.add_reference(doc, "classified_as", PAINTER, "Type")
    ops.set_object(
        doc,
        "born.timespan",
        {
            "type": "TimeSpan",
            "begin_of_the_begin": "1815-12-10T00:00:00Z",
            "end_of_the_end": "1815-12-10T23:59:59Z",
            "identified_by": [
                {
                    "type": "Name",
                    "content": "1815-12-10",
                    "classified_as": [{"id": EDTF_TYPE, "type": "Type"}],
                }
            ],
        },
    )
    ops.add_reference(doc, "born.took_place_at", PLACE, "Place")
    ops.add_node(
        doc,
        "referred_to_by[LinguisticObject]",
        {
            "type": "LinguisticObject",
            "content": "=1+1 is data, not a formula",
            "language": [{"id": ENGLISH, "type": "Language"}],
        },
    )


def expected_object(doc: Doc[Any]) -> None:
    ops.add_node(
        doc,
        "dimension",
        {
            "type": "Dimension",
            "value": 12.5,
            "unit": {"id": CM, "type": "MeasurementUnit"},
            "classified_as": [{"id": HEIGHT, "type": "Type"}],
        },
    )
    ops.add_node(
        doc,
        "produced_by.part",
        {
            "type": "Production",
            "carried_out_by": [{"id": "https://people.example.org/rembrandt", "type": "Person"}],
            "classified_as": [{"id": PAINTER, "type": "Type"}],
        },
    )


def expected_place(doc: Doc[Any]) -> None:
    ops.set_scalar(doc, "defined_by", "POINT(4.9 52.37)")


def _year(value: str) -> dict[str, Any]:
    return {
        "type": "TimeSpan",
        "begin_of_the_begin": f"{value}-01-01T00:00:00Z",
        "end_of_the_end": f"{value}-12-31T23:59:59Z",
        "identified_by": [
            {"type": "Name", "content": value, "classified_as": [{"id": EDTF_TYPE, "type": "Type"}]}
        ],
    }


def expected_group(doc: Doc[Any]) -> None:
    ops.set_object(doc, "formed_by.timespan", _year("1832"))
    ops.add_reference(doc, "formed_by.took_place_at", PLACE, "Place")
    trumbull = "https://people.example.org/trumbull"
    ops.add_reference(doc, "formed_by.carried_out_by", trumbull, "Person")
    ops.add_reference(doc, "formed_by.carried_out_by", "https://groups.example.org/yale", "Group")
    ops.set_object(doc, "dissolved_by.timespan", _year("1860"))


ROWS = {
    "Person": (
        PERSON_MAPPING,
        ["Names", "Accession", "Job", "Born", "Born in", "Bio"],
        [
            "Ada Lovelace | Augusta Ada King",
            "ADA-1",
            PAINTER,
            "1815-12-10",
            PLACE,
            "=1+1 is data, not a formula",
        ],
        expected_person,
        {
            "names": 2,
            "identifiers": 1,
            "occupation": 1,
            "birth_date": 1,
            "birth_place": 1,
            "biography": 1,
        },
    ),
    "HumanMadeObject": (
        OBJECT_MAPPING,
        ["Height", "Maker"],
        ["12.5", "https://people.example.org/rembrandt"],
        expected_object,
        {"dimensions": 1},
    ),
    "Place": (PLACE_MAPPING, ["Shape"], ["POINT(4.9 52.37)"], expected_place, {"boundary": 1}),
    "Group": (
        GROUP_MAPPING,
        ["Founded", "Founded in", "Founders", "Dissolved"],
        [
            "1832",
            PLACE,
            "https://people.example.org/trumbull | https://groups.example.org/yale",
            "1860",
        ],
        expected_group,
        {"formation_date": 1, "formation_place": 1, "formation_agents": 2, "dissolution_date": 1},
    ),
}

FACTS = CellFacts(
    types={
        PAINTER: "Type",
        PLACE: "Place",
        "https://people.example.org/rembrandt": "Person",
        "https://people.example.org/trumbull": "Person",
        "https://groups.example.org/yale": "Group",
    },
)


@pytest.mark.parametrize("record_class", list(ROWS))
def test_each_widget_places_what_the_editor_writes(
    record_class: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    text, headers, cells, expected_ops, counts = ROWS[record_class]
    resolved = resolve_mapping(load_mapping(text.encode()), headers)
    uri = new_uri()
    base = new_record_data(record_class, uri, 1, label_language="en", known=NOTHING_KNOWN)
    called: list[str] = []
    for name in ("add_node", "add_reference", "set_object", "set_scalar"):
        real = getattr(ops, name)

        def spy(*args: Any, _real: Any = real, _name: str = name, **kwargs: Any) -> Any:
            called.append(f"{_name}:{args[1]}")
            return _real(*args, **kwargs)

        monkeypatch.setattr(mapping.ops, name, spy)

    placed, found = place_cells(
        base, uri, resolved.columns, cells, FACTS, update=False, base_uri=BASE_URI
    )
    placed_calls = list(called)
    called.clear()
    doc = hydrate(base, uri)
    expected_ops(doc)
    wanted = project(doc)

    assert found == []
    assert placed_calls == called  # the same ops, in the same order, on the same paths
    assert canon(placed, uri) == canon(wanted, uri)
    again = hydrate(placed, uri)
    for column in resolved.columns:
        if column.slot.id in counts:
            values = ops.get_path(again, column.slot.path)
            assert len(values) == counts[column.slot.id], column.slot.id
    if record_class == "Person":
        names = [n["content"] for n in placed["identified_by"] if n["type"] == "Name"]
        assert names[-2:] == ["Ada Lovelace", "Augusta Ada King"]  # one entry per part, in order


# -- 16 -----------------------------------------------------------------------------------------

BAD_CELLS: dict[str, tuple[str, str]] = {
    # reason: (column, cell)
    "not_uri": ("Born in", "Amsterdam"),
    "unknown_record": ("Born in", "LOCAL"),
    "unknown_term": ("Job", "Astronaut"),
    "ambiguous_term": ("Job", "Twin Term"),
    "unknown_type": ("Owner", "https://owners.example.org/nobody"),
    "edtf_syntax": ("Born", "around 1800"),
    "edtf_unsupported": ("Born", "1984?"),
    "not_number": ("Height", "tall"),
    "projection": ("Job", PAINTER),
}

BAD_MAPPING = """
class: Person
columns:
  Name: names
  Job: occupation
  Born: birth_date
  Born in: birth_place
"""

OWNER_MAPPING = f"""
class: HumanMadeObject
columns:
  Title: title
  Owner: current_owner
  Height: {{slot: dimensions, unit: "{CM}"}}
"""


@pytest.mark.parametrize("reason", list(BAD_CELLS))
async def test_bad_cells_flag_the_item_and_leave_the_other_cells(
    reason: str,
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    column, cell = BAD_CELLS[reason]
    if cell == "LOCAL":
        cell = new_uri()
    if reason == "ambiguous_term":
        async with AsyncSession(db_engine) as session:
            for n in (1, 2):
                session.add(
                    EntityLabel(
                        uri=f"{AAT}9{n}0000{reason[:3]}",
                        type="Type",
                        labels={"en": "Twin Term"},
                        default_label="Twin Term",
                        source="aat",
                        status=EntityLabelStatus.PUBLISHED,
                        vocab_ids=["vocab:occupation"],
                    )
                )
            await session.commit()
    if reason == "projection":

        def refuse(*_args: Any, **_kwargs: Any) -> None:
            raise ProjectionError("LAE-PROJ-005", "refused by the test")

        monkeypatch.setattr(mapping.ops, "add_reference", refuse)
    if column in ("Owner", "Height"):
        text, headers, row = OWNER_MAPPING, ["Title", "Owner", "Height"], ["A Title", "", ""]
        good = ("title", "/identified_by")
    else:
        text, headers, row = (
            BAD_MAPPING,
            ["Name", "Job", "Born", "Born in"],
            ["Ada Cell", "", "", ""],
        )
        good = ("names", "/identified_by")
    row[headers.index(column)] = cell
    csv_text = ",".join(headers) + "\n" + ",".join(f'"{value}"' for value in row) + "\n"

    view = await staged_import(curated, editor, csv_text.encode(), fmt="csv", mapping=text)
    (item,) = await import_items(curated, editor, view["id"])

    assert item["kind"] == "create" and item["record"] is not None
    cell_codes = [d for d in item["diagnostics"] if d["code"] == errors.ITEM_CELL]
    assert len(cell_codes) == 1
    found = cell_codes[0]
    assert found["severity"] == "violation"
    assert found["params"]["reason"] == reason
    assert found["params"]["column"] == column
    assert found["params"]["value"] == cell
    assert (
        found["path"]
        == {
            "Born in": "/born/took_place_at",
            "Job": "/classified_as",
            "Born": "/born/timespan",
            "Owner": "/current_owner",
            "Height": "/dimension",
        }[column]
    )
    # The other cell was placed.
    assert good[0] in {"title", "names"}
    names = [n["content"] for n in item["record"]["identified_by"] if n["type"] == "Name"]
    assert row[0] in names


# -- 17 -----------------------------------------------------------------------------------------


def test_edtf_level_0_bounds_match_the_editor() -> None:
    cases = json.loads((DATA / "edtf_level0_cases.json").read_text())
    assert len(cases) >= 20
    assert any(case["ok"] for case in cases) and any(not case["ok"] for case in cases)
    for case in cases:
        found = edtf_level0_bounds(case["text"])
        if case["ok"]:
            assert found == (case["begin"], case["end"]), case
        else:
            assert found in ("edtf_syntax", "edtf_unsupported"), case


# -- 18 -----------------------------------------------------------------------------------------

UPDATE_MAPPING = """
class: HumanMadeObject
columns:
  Title: title
  Materials: {slot: materials, separator: ";"}
  Owner: current_owner
"""

OIL = f"{AAT}300015050"
CANVAS = f"{AAT}300014078"
WOOD = f"{AAT}300011914"


async def test_an_update_replaces_mapped_slots_and_keeps_the_rest(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    uri = new_uri()
    data = thing(uri, "Old Title", types=[])
    data["made_of"] = [{"id": WOOD, "type": "Material", "_label": "wood"}]
    data["current_owner"] = [{"id": "https://owners.example.org/kept", "type": "Group"}]
    data["referred_to_by"] = [{"type": "LinguisticObject", "content": "unmapped, kept"}]
    data = assign_node_iris(data, uri)
    (record_id,) = await bulk_load(db_engine, [data])
    async with AsyncSession(db_engine) as session:
        await session.execute(update(Record).where(Record.id == record_id).values(version=3))
        await session.commit()
    deleted, merged_away, unpublished, person_uri = (
        new_uri(),
        new_uri(),
        new_uri(),
        (await published_person(curated, editor, "Not An Object"))[1],
    )
    await bulk_load(db_engine, [thing(deleted, "Gone", types=[])])
    await bulk_load(db_engine, [thing(unpublished, "Never", types=[])])
    async with AsyncSession(db_engine) as session:
        await session.execute(
            update(Record).where(Record.uri == deleted).values(status=RecordStatus.DELETED)
        )
        await session.execute(update(Record).where(Record.uri == unpublished).values(version=0))
        await session.commit()
    a_id, merged_away = await published_person(curated, editor, "Merged Away")
    b_id, _ = await published_person(curated, editor, "Merge Target")
    await merged(curated, editor, a_id, b_id)
    rows = [
        f'"{uri}","New Title","{OIL};{CANVAS}",""',
        f'"{deleted}","x","",""',
        f'"{merged_away}","x","",""',
        f'"{unpublished}","x","",""',
        f'"{person_uri}","x","",""',
        f'"{record_id}","Again","",""',
    ]
    content = ("id,Title,Materials,Owner\n" + "\n".join(rows) + "\n").encode()

    view = await staged_import(curated, editor, content, fmt="csv", mapping=UPDATE_MAPPING)
    items = await import_items(curated, editor, view["id"])

    first = items[0]
    assert (first["kind"], first["record_id"], first["version_before"]) == (
        "update",
        str(record_id),
        3,
    )
    record = first["record"]
    names = [n["content"] for n in record["identified_by"] if n["type"] == "Name"]
    assert names == ["New Title"]
    assert [m["id"] for m in record["made_of"]] == [OIL, CANVAS]
    assert [o["id"] for o in record["current_owner"]] == ["https://owners.example.org/kept"]
    assert record["referred_to_by"][0]["content"] == "unmapped, kept"
    assert codes(first) == [] or all(not c.startswith("LAE-IMPORT") for c in codes(first))
    reasons = [item["diagnostics"][0]["params"].get("reason") for item in items[1:5]]
    assert [item["kind"] for item in items[1:5]] == ["invalid"] * 4
    assert reasons == ["deleted", "merged", "unpublished", "wrong_class"]
    assert items[5]["kind"] == "invalid"
    assert items[5]["diagnostics"][0]["code"] == errors.ITEM_REPEATED
    assert items[5]["diagnostics"][0]["params"]["first_seq"] == 0


# -- issues #199, #200 ---------------------------------------------------------------------------


def test_every_widget_is_placed_or_refused() -> None:
    """A column on a slot of any widget is placed or refused with ``unsupported_widget``: none
    reaches ``place`` unknown (a ``publication`` or ``language`` column was a KeyError)."""
    placed = set(mapping._OPTIONS_BY_WIDGET)
    assert placed.isdisjoint(mapping.UNSUPPORTED_WIDGETS)
    assert placed | mapping.UNSUPPORTED_WIDGETS == set(get_args(Widget))


@pytest.mark.parametrize(
    ("record_class", "slot"),
    [
        ("Person", "birth"),
        ("Person", "carried_out"),
        ("Group", "formation"),
        ("LinguisticObject", "publication"),
        ("LinguisticObject", "language"),
        ("Activity", "exhibition"),
    ],
)
def test_whole_events_and_activity_lists_are_refused(record_class: str, slot: str) -> None:
    text = f"class: {record_class}\ncolumns: {{Value: {slot}}}\n"
    with pytest.raises(ApiError) as raised:
        resolve_mapping(load_mapping(text.encode()), ["Value"])
    assert raised.value.params["reason"] == "unsupported_widget"


def test_the_parts_of_a_single_event_are_slots() -> None:
    """``birth_date`` and ``birth_place`` keep naming what the Person v3 slots of those ids did;
    a formation also has its agents, a dissolution has none."""
    text = (
        "class: Group\ncolumns: {A: formation_date, B: formation_place, C: formation_agents,"
        " D: dissolution_place}\n"
    )
    resolved = resolve_mapping(load_mapping(text.encode()), ["A", "B", "C", "D"])
    assert [(c.slot.id, c.slot.widget, c.slot.path) for c in resolved.columns] == [
        ("formation_date", "edtf", "formed_by.timespan"),
        ("formation_place", "entity_ref", "formed_by.took_place_at"),
        ("formation_agents", "entity_ref", "formed_by.carried_out_by"),
        ("dissolution_place", "entity_ref", "dissolved_by.took_place_at"),
    ]
    with pytest.raises(ApiError) as raised:
        resolve_mapping(load_mapping(b"class: Group\ncolumns: {A: dissolution_agents}\n"), ["A"])
    assert raised.value.params["reason"] == "unknown_slot"
