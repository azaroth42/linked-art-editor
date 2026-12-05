"""Regenerates ``fixtures/*.json``: ``uv run python -m tests.projection.build_fixtures``.

The cases are written here by hand (initial record, clients, steps). Running this module
executes each one with ``lae.projection.ops`` and records what happened (``returns``, ``error``,
``expected``, ``expected_state``, ``initial_update``, ``initial_state``) into the JSON files,
whose format ``fixture_runner`` documents. Review the diff of the JSON after regenerating:
``test_fixtures.py`` only checks that the implementation still matches the files, plus a set of
hand-written expectations per case. The files are shared with the TypeScript mirror
(Step 1.17); a changed expectation is a change to the wire behaviour of both.
"""

from __future__ import annotations

import json
from typing import Any

from lae.projection.rules import entry_key
from tests.projection.fixture_runner import FIXTURE_DIR, run_fixture

RECORD = "https://example.org/id/0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f"
AAT = "http://vocab.getty.edu/aat/"
A, B = 101, 202


def n(number: int) -> str:
    """A fixed internal node IRI of the fixture record (a canonical UUIDv7)."""
    return f"{RECORD}/node/0192f0c1-7b1e-7000-8000-{number:012x}"


def ek(prop: str, item_key: str) -> str:
    return entry_key(prop, item_key)


def op(client: str, name: str, **args: Any) -> dict[str, Any]:
    return {"client": client, "op": name, "args": args}


def sync(*clients: str) -> dict[str, Any]:
    return {"sync": list(clients)}


def name(number: int, content: str, **more: Any) -> dict[str, Any]:
    return {"id": n(number), "type": "Name", "content": content, **more}


def ref(uri: str, cls: str = "Type") -> dict[str, Any]:
    return {"id": uri, "type": cls}


def record(**properties: Any) -> dict[str, Any]:
    return {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": RECORD,
        "type": "HumanMadeObject",
        **properties,
    }


def case(
    description: str,
    rules: list[str],
    initial: dict[str, Any],
    steps: list[dict[str, Any]],
    clients: dict[str, int] | None = None,
) -> dict[str, Any]:
    return {
        "description": description,
        "rules": rules,
        "record_uri": RECORD,
        "initial": initial,
        "clients": clients or {"a": A},
        "steps": steps,
    }


IDENT = "identified_by"
CLASS = "classified_as"

CASES: dict[str, dict[str, Any]] = {}

CASES["order-append-midpoint-first"] = case(
    "Append takes last + 1, an insert between two entries takes their midpoint, an insert "
    "before the first takes first - 1, and the first entry of a property takes 0. Nested nodes "
    "are minted before the node that contains them.",
    ["R4", "R6", "R12", "R14", "R22"],
    record(identified_by=[name(1, "A"), name(2, "B")]),
    [
        op("a", "add_node", path="identified_by[Name]", node={"content": "C"}, mint=[n(3)]),
        op(
            "a",
            "add_node",
            path=IDENT,
            node={"type": "Identifier", "content": "ID"},
            before_key=ek(IDENT, n(2)),
            mint=[n(4)],
        ),
        op(
            "a",
            "add_node",
            path="identified_by[Name]",
            node={"content": "First"},
            before_key=ek(IDENT, n(1)),
            mint=[n(5)],
        ),
        op(
            "a",
            "add_node",
            path=IDENT,
            node={
                "type": "Name",
                "content": "D",
                "part": [{"type": "Name", "content": "D1"}, {"type": "Name", "content": "D2"}],
                "language": [ref(AAT + "300388277", "Language")],
            },
            before_key=ek(IDENT, n(4)),
            mint=[n(6), n(7), n(8)],
        ),
        op("a", "add_reference", path=CLASS, uri=AAT + "300033618", type="Type", label="Painting"),
        op("a", "add_reference", path="classified_as[Type]", uri=AAT + "300133025"),
        op(
            "a",
            "add_reference",
            path=CLASS,
            uri=AAT + "300404024",
            type="Type",
            before_key=ek(CLASS, AAT + "300133025"),
        ),
        op("a", "list_entries", path="identified_by[Name]"),
        op("a", "list_entries", path=IDENT),
        op("a", "get_path", path="identified_by[Name].content"),
        op("a", "get_path", path="identified_by[Name].part[Name].content"),
        op("a", "get_path", path=CLASS),
    ],
)

PERSON_1 = "https://example.org/id/person-1"
GROUP_1 = "https://example.org/id/group-1"
PERSON_3 = "https://example.org/id/person-3"
AGENTS = "produced_by.carried_out_by"
PARTS = "produced_by.part"
ARTIST, AFTER, CREATOR_DESCRIPTION = AAT + "300025103", AAT + "300404286", AAT + "300435446"

CASES["production-contributors"] = case(
    "The production widget (issue #236) on a record of the old shape: two agents directly on the "
    "production (produced_by.carried_out_by). The first edit of the contributors gives the first "
    "agent a role; in the same transaction every agent becomes a part of its own, after the "
    "existing parts, and leaves carried_out_by. Meanwhile another client, still writing the old "
    "shape, adds a third agent: it is kept beside the parts (the widget lists it after them). "
    "Then a role, an 'after' qualifier and an attribution statement on the second part, and the "
    "parts are reordered. Every contributor is a Production part, even one without a role.",
    ["R7", "R12", "R14", "R21", "R22"],
    record(
        produced_by={
            "id": n(1),
            "type": "Production",
            "carried_out_by": [ref(PERSON_1, "Person"), ref(GROUP_1, "Group")],
            "timespan": {
                "id": n(2),
                "type": "TimeSpan",
                "begin_of_the_begin": "1642-01-01T00:00:00Z",
            },
        }
    ),
    [
        op(
            "a",
            "add_node",
            path=PARTS,
            node={
                "type": "Production",
                "classified_as": [ref(ARTIST)],
                "carried_out_by": [ref(PERSON_1, "Person")],
            },
            mint=[n(10)],
        ),
        op("a", "remove_entry", path=AGENTS, key=ek("carried_out_by", PERSON_1)),
        op(
            "a",
            "add_node",
            path=PARTS,
            node={
                "type": "Production",
                "carried_out_by": [ref(GROUP_1, "Group")],
            },
            mint=[n(11)],
        ),
        op("a", "remove_entry", path=AGENTS, key=ek("carried_out_by", GROUP_1)),
        op("b", "add_reference", path=AGENTS, uri=PERSON_3, type="Person"),
        op("a", "list_entries", path=AGENTS),
        op("a", "get_path", path="produced_by.part[Production].carried_out_by"),
        op(
            "a",
            "add_reference",
            path="classified_as",
            uri=AFTER,
            type="Type",
            base=[{"path": "produced_by"}, {"path": "part", "key": ek("part", n(11))}],
        ),
        op(
            "a",
            "add_reference",
            path="influenced_by",
            uri=PERSON_1,
            type="Person",
            base=[{"path": "produced_by"}, {"path": "part", "key": ek("part", n(11))}],
        ),
        op(
            "a",
            "add_node",
            path="referred_to_by[LinguisticObject]",
            node={"content": "after Rembrandt", "classified_as": [ref(CREATOR_DESCRIPTION)]},
            base=[{"path": "produced_by"}, {"path": "part", "key": ek("part", n(11))}],
            mint=[n(12)],
        ),
        op("a", "move_entry", path=PARTS, key=ek("part", n(11)), before_key=ek("part", n(10))),
        sync("a", "b"),
        op("b", "list_entries", path=PARTS),
        op("b", "get_path", path=AGENTS),
        op("b", "get_path", path="produced_by.part.classified_as"),
    ],
    {"a": A, "b": B},
)

YUAG = "https://example.org/id/group-yuag"
YCBA = "https://example.org/id/group-ycba"
LUX_SET = "https://example.org/id/set-collection"
ASSIGNMENT = "assigned_by[AttributeAssignment]"
ACCESSION = AAT + "300312355"


def identifier(number: int, content: str, **more: Any) -> dict[str, Any]:
    return {
        "id": n(number),
        "type": "Identifier",
        "content": content,
        "classified_as": [ref(ACCESSION)],
        **more,
    }


def assignment(number: int, **more: Any) -> dict[str, Any]:
    return {"id": n(number), "type": "AttributeAssignment", **more}


def entry_of(prop: str, number: int) -> list[dict[str, Any]]:
    """``base`` for the entry of top-level array ``prop`` whose node is ``n(number)``."""
    return [{"path": prop, "key": ek(prop, n(number))}]


CASES["identifier-assigner"] = case(
    "The identifier widget's 'Assigned by' (issue #239) writes "
    "assigned_by[AttributeAssignment].carried_out_by from the Identifier. Client a gives the "
    "first identifier an assigner (the assignment is created, R21) and clears the second's "
    "(its last agent is removed, then the assignment, which holds nothing else). Meanwhile "
    "client b gives the third identifier an assigner: its assignment already exists, holding "
    "LUX's motivated_by (the collection), so the agent joins it and nothing is created. After "
    "the sync both clients read every assigner through one path.",
    ["R7", "R12", "R14", "R21", "R22"],
    record(
        identified_by=[
            identifier(1, "1991.77.3"),
            identifier(
                2,
                "B2001.2.107",
                assigned_by=[assignment(3, carried_out_by=[ref(YCBA, "Group")])],
            ),
            identifier(
                4, "ILE2005.1", assigned_by=[assignment(5, motivated_by=[ref(LUX_SET, "Set")])]
            ),
        ]
    ),
    [
        op(
            "a",
            "add_reference",
            path=f"{ASSIGNMENT}.carried_out_by",
            uri=YUAG,
            type="Group",
            base=entry_of(IDENT, 1),
            mint=[n(10)],
        ),
        op(
            "a",
            "remove_entry",
            path=f"{ASSIGNMENT}.carried_out_by",
            key=ek("carried_out_by", YCBA),
            base=entry_of(IDENT, 2),
        ),
        op(
            "a",
            "remove_entry",
            path="assigned_by",
            key=ek("assigned_by", n(3)),
            base=entry_of(IDENT, 2),
        ),
        op(
            "b",
            "add_reference",
            path=f"{ASSIGNMENT}.carried_out_by",
            uri=YUAG,
            type="Group",
            base=entry_of(IDENT, 4),
        ),
        sync("a", "b"),
        op("a", "get_path", path=f"identified_by[Identifier].{ASSIGNMENT}.carried_out_by"),
        op("b", "list_entries", path="assigned_by", base=entry_of(IDENT, 2)),
        op("b", "list_entries", path=f"{ASSIGNMENT}.carried_out_by", base=entry_of(IDENT, 4)),
    ],
    {"a": A, "b": B},
)

LUX_SHEET = "https://example.org/concept/sheet"
LUX_OVERALL = "https://example.org/concept/overall"
FRAME, SUPPORT = AAT + "300404391", AAT + "300014844"
HEIGHT, WIDTH, CM = AAT + "300055644", AAT + "300055647", AAT + "300379098"
DIMENSION_STATEMENT = AAT + "300435430"


def dimension(number: int, kind: str, value: float, **more: Any) -> dict[str, Any]:
    return {
        "id": n(number),
        "type": "Dimension",
        "value": value,
        "classified_as": [ref(kind)],
        "unit": ref(CM, "MeasurementUnit"),
        **more,
    }


CASES["dimension-part-measured"] = case(
    "The dimension widget's 'Part measured' (issue #240) is the type of the dimension's "
    "measuring assignment, assigned_by[AttributeAssignment].classified_as, as LUX and YUAG write "
    "it. Client a sets it on a dimension without one (the assignment is created, R21), replaces "
    "LUX's own 'sheet' with Support on the second (the set claims every value there, ADR-0048), "
    "and clears it on the third, whose assignment also says who measured: the type goes, the "
    "assignment stays. Meanwhile client b adds a Dimensions statement to the record, as the "
    "widget's statement list does.",
    ["R7", "R12", "R14", "R21", "R22"],
    record(
        dimension=[
            dimension(1, HEIGHT, 33.5),
            dimension(2, WIDTH, 23.25, assigned_by=[assignment(3, classified_as=[ref(LUX_SHEET)])]),
            dimension(
                4,
                HEIGHT,
                43.5,
                assigned_by=[
                    assignment(
                        5,
                        classified_as=[ref(LUX_OVERALL)],
                        carried_out_by=[ref(YCBA, "Group")],
                    )
                ],
            ),
        ]
    ),
    [
        op(
            "a",
            "add_reference",
            path=f"{ASSIGNMENT}.classified_as",
            uri=FRAME,
            type="Type",
            base=entry_of("dimension", 1),
            mint=[n(10)],
        ),
        op(
            "a",
            "remove_entry",
            path=f"{ASSIGNMENT}.classified_as",
            key=ek(CLASS, LUX_SHEET),
            base=entry_of("dimension", 2),
        ),
        op(
            "a",
            "add_reference",
            path=f"{ASSIGNMENT}.classified_as",
            uri=SUPPORT,
            type="Type",
            base=entry_of("dimension", 2),
        ),
        op(
            "a",
            "remove_entry",
            path=f"{ASSIGNMENT}.classified_as",
            key=ek(CLASS, LUX_OVERALL),
            base=entry_of("dimension", 4),
        ),
        op(
            "b",
            "add_node",
            path="referred_to_by[LinguisticObject]",
            node={"content": "33.5 × 23.25 cm", "classified_as": [ref(DIMENSION_STATEMENT)]},
            mint=[n(11)],
        ),
        sync("a", "b"),
        op("b", "get_path", path=f"dimension.{ASSIGNMENT}.classified_as"),
        op("b", "list_entries", path="assigned_by", base=entry_of("dimension", 4)),
        op("a", "get_path", path="referred_to_by[LinguisticObject].content"),
    ],
    {"a": A, "b": B},
)

PUBLISHING, EDTF = AAT + "300054686", "http://id.loc.gov/datatypes/edtf"
ENGLISH = AAT + "300388277"
LUX_PUBLISHING = "https://example.org/concept/publishing"
MEULENHOFF = "https://example.org/id/group-meulenhoff"
YALE_PRESS = "https://example.org/id/group-yale-press"
AMSTERDAM, NEW_HAVEN = (
    "https://example.org/id/place-amsterdam",
    "https://example.org/id/place-new-haven",
)
PUBLICATION = "used_for[Activity]"


def text_record(**properties: Any) -> dict[str, Any]:
    """A ``LinguisticObject`` record with a root ``_label``, which the schema requires."""
    return {**record(**properties), "type": "LinguisticObject", "_label": "Koot's Night Watch"}


CASES["text-publication"] = case(
    "The publication widget (issue #204) on a text that LUX published: one publication, typed "
    "with LUX's own Publishing concept (an equivalent of aat:300054686), with a display date and "
    "a place but no publisher. Client a gives it a publisher. Meanwhile client b presses 'Add "
    "publication' (an Activity typed Publishing, one add_node), gives it a publisher, the date "
    "1969 (the bounds and the EDTF name, as the edtf widget writes them) and a place, and adds "
    "the text's language. The new publication has the shape of the linked.art Document page "
    "and the LUX publication keeps everything it had.",
    ["R4", "R7", "R12", "R21", "R22"],
    text_record(
        used_for=[
            {
                "id": n(1),
                "type": "Activity",
                "classified_as": [
                    {
                        "id": LUX_PUBLISHING,
                        "type": "Type",
                        "_label": "Publishing",
                        "equivalent": [ref(PUBLISHING)],
                    }
                ],
                "timespan": {
                    "id": n(2),
                    "type": "TimeSpan",
                    "identified_by": [name(3, "1994")],
                    "begin_of_the_begin": "1994-01-01T00:00:00Z",
                    "end_of_the_end": "1994-12-31T23:59:59Z",
                },
                "took_place_at": [ref(NEW_HAVEN, "Place")],
            }
        ]
    ),
    [
        op(
            "a",
            "add_reference",
            path="carried_out_by",
            uri=YALE_PRESS,
            type="Group",
            base=entry_of("used_for", 1),
        ),
        op(
            "b",
            "add_node",
            path=PUBLICATION,
            node={"type": "Activity", "classified_as": [ref(PUBLISHING)]},
            mint=[n(10)],
        ),
        op(
            "b",
            "add_reference",
            path="carried_out_by",
            uri=MEULENHOFF,
            type="Group",
            base=entry_of("used_for", 10),
        ),
        op(
            "b",
            "set_scalar",
            path="timespan.begin_of_the_begin",
            value="1969-01-01T00:00:00Z",
            base=entry_of("used_for", 10),
            mint=[n(11)],
        ),
        op(
            "b",
            "set_scalar",
            path="timespan.end_of_the_end",
            value="1969-12-31T23:59:59Z",
            base=entry_of("used_for", 10),
        ),
        op(
            "b",
            "add_node",
            path="timespan.identified_by[Name]",
            node={"content": "1969", "classified_as": [ref(EDTF)]},
            base=entry_of("used_for", 10),
            mint=[n(12)],
        ),
        op(
            "b",
            "add_reference",
            path="took_place_at",
            uri=AMSTERDAM,
            type="Place",
            base=entry_of("used_for", 10),
        ),
        op("b", "add_reference", path="language", uri=ENGLISH, type="Language"),
        sync("a", "b"),
        op("a", "get_path", path=f"{PUBLICATION}.carried_out_by"),
        op("b", "get_path", path=f"{PUBLICATION}.timespan.identified_by[Name].content"),
    ],
    {"a": A, "b": B},
)

CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
IN_COPYRIGHT = "http://rightsstatements.org/vocab/InC/1.0/"
JEANNE = "https://example.org/id/person-jeanne"
PARASOL, SPRING_SEASON = AAT + "300046218", AAT + "300133097"
IMPRESSIONISM = AAT + "300021503"
RIGHTS_HOLDER = "https://example.org/id/group-rights-holder"
RIGHTS = "subject_to[Right]"


def visual_record(**properties: Any) -> dict[str, Any]:
    """A ``VisualItem`` record with a root ``_label``, which the schema requires."""
    return {**record(**properties), "type": "VisualItem", "_label": "Visual Content of Spring"}


CASES["visual-depiction"] = case(
    "The VisualItem profile (issue #205) on the visual content of Manet's Spring, which has a "
    "title and a right as YUAG writes it (typed CC0, with a Name). Client a records what it "
    "depicts (represents Jeanne Demarsy, represents_instance_of_type Parasol), what it is "
    "about (Spring, the season) and its style (Impressionism), each an entity_ref or a card. "
    "Meanwhile client b presses 'Add' in Rights (a Right, one add_node), picks In Copyright "
    "from vocab:right_types, types its name (the first character creates the Name, R21) and "
    "names who holds it. The result has the shapes of the linked.art Aboutness and Rights "
    "pages, and the first right is unchanged.",
    ["R4", "R7", "R12", "R21"],
    visual_record(
        identified_by=[name(1, "Visual Content of Spring")],
        subject_to=[
            {
                "id": n(2),
                "type": "Right",
                "_label": "Copyright of Visual Work",
                "classified_as": [{**ref(CC0), "_label": "Public Domain"}],
                "identified_by": [name(3, "Public Domain")],
            }
        ],
    ),
    [
        op("a", "add_reference", path="represents", uri=JEANNE, type="Person"),
        op("a", "add_reference", path="represents_instance_of_type", uri=PARASOL, type="Type"),
        op("a", "add_reference", path="about", uri=SPRING_SEASON, type="Type"),
        op("a", "add_reference", path=CLASS, uri=IMPRESSIONISM, type="Type"),
        op("b", "add_node", path=RIGHTS, node={"type": "Right"}, mint=[n(10)]),
        op(
            "b",
            "add_reference",
            path=CLASS,
            uri=IN_COPYRIGHT,
            type="Type",
            base=entry_of("subject_to", 10),
        ),
        op(
            "b",
            "set_scalar",
            path="identified_by[Name].content",
            value="In Copyright",
            base=entry_of("subject_to", 10),
            mint=[n(11)],
        ),
        op(
            "b",
            "add_reference",
            path="possessed_by",
            uri=RIGHTS_HOLDER,
            type="Group",
            base=entry_of("subject_to", 10),
        ),
        sync("a", "b"),
        op("a", "get_path", path=f"{RIGHTS}.identified_by[Name].content"),
        op("b", "get_path", path="represents"),
    ],
    {"a": A, "b": B},
)

ENCOUNTER = "encountered_by[Encounter]"
LOCALITY = "https://example.org/id/place-lance-creek"
HATCHER = "https://example.org/id/person-hatcher"
MARSH = "https://example.org/id/person-marsh"
PEABODY_EXPEDITION = "https://example.org/id/group-peabody-expedition"


def specimen_record(**properties: Any) -> dict[str, Any]:
    """A natural-history ``HumanMadeObject`` with a name and a root ``_label``, as LUX's
    specimens have."""
    title = name(90, "Torosaurus Gladius", classified_as=[ref(AAT + "300404670")])  # Primary Name
    named = record(identified_by=[title], **properties)
    return {**named, "_label": "Torosaurus Gladius"}


CASES["encounter-find-spot"] = case(
    "The find spot or collecting event of a specimen (issue #198), on the object's own "
    "Encounter (linked.art Production, 'Discovery versus Production'). The record has the "
    "collecting event as LUX writes it for the Peabody: an Encounter with a _label and a place, "
    "no collector. Client a adds its collector. Meanwhile client b presses 'Add find spot or "
    "collecting event' (an Encounter, one add_node), links the find spot and the collector and "
    "gives it the date 1891 (the bounds and the EDTF name, as the edtf widget writes them). "
    "Both encounters have the linked.art shape; the first keeps its label.",
    ["R4", "R7", "R12", "R21", "R22"],
    specimen_record(
        encountered_by=[
            {
                "id": n(1),
                "type": "Encounter",
                "_label": "Collecting Event",
                "took_place_at": [{**ref(LOCALITY, "Place"), "_label": "Lance Creek"}],
            }
        ]
    ),
    [
        op(
            "a",
            "add_reference",
            path="carried_out_by",
            uri=PEABODY_EXPEDITION,
            type="Group",
            base=entry_of("encountered_by", 1),
        ),
        op("b", "add_node", path=ENCOUNTER, node={"type": "Encounter"}, mint=[n(10)]),
        op(
            "b",
            "add_reference",
            path="took_place_at",
            uri=LOCALITY,
            type="Place",
            base=entry_of("encountered_by", 10),
        ),
        op(
            "b",
            "add_reference",
            path="carried_out_by",
            uri=HATCHER,
            type="Person",
            base=entry_of("encountered_by", 10),
        ),
        op(
            "b",
            "set_scalar",
            path="timespan.begin_of_the_begin",
            value="1891-01-01T00:00:00Z",
            base=entry_of("encountered_by", 10),
            mint=[n(11)],
        ),
        op(
            "b",
            "set_scalar",
            path="timespan.end_of_the_end",
            value="1891-12-31T23:59:59Z",
            base=entry_of("encountered_by", 10),
        ),
        op(
            "b",
            "add_node",
            path="timespan.identified_by[Name]",
            node={"content": "1891", "classified_as": [ref(EDTF)]},
            base=entry_of("encountered_by", 10),
            mint=[n(12)],
        ),
        sync("a", "b"),
        op("a", "get_path", path=f"{ENCOUNTER}.took_place_at"),
        op("b", "get_path", path=f"{ENCOUNTER}.carried_out_by"),
    ],
    {"a": A, "b": B},
)

PRESENTATION_3 = "http://iiif.io/api/presentation/3/context.json"
IIIF_IMAGE_API = "http://iiif.io/api/image"
WEB_PAGE = AAT + "300264578"
MANIFEST = "https://manifests.example.org/obj/12507"
IMAGE_SERVICE = "https://iiif.example.org/iiif/3/45567"
IMAGE_FILE = IMAGE_SERVICE + "/full/max/0/default.jpg"


def embedded(prop: str, number: int, carrier: str, inner: int) -> list[dict[str, Any]]:
    """``base`` for the digital object ``n(inner)`` of entry ``n(number)`` of ``prop``."""
    return [*entry_of(prop, number), {"path": carrier, "key": ek(carrier, n(inner))}]


CASES["digital-standards"] = case(
    "The standards of digital objects (issue #206), as the linked.art Digital Integration page "
    "models IIIF. The record has a web page as Yale writes it. Client a adds a web page entry "
    "('Add': a LinguisticObject with an empty DigitalObject, one add_node), types a IIIF "
    "manifest's address and picks IIIF Presentation API 3 as its standard, with the media type "
    "and title the link lookup completes. Meanwhile client b adds an image and types its IIIF "
    "image service: the first write through digitally_available_via[DigitalService] creates "
    "the service (R21) and, in the same transaction, its standard, the IIIF Image API.",
    ["R4", "R12", "R21", "R22"],
    specimen_record(
        subject_of=[
            {
                "id": n(1),
                "type": "LinguisticObject",
                "digitally_carried_by": [
                    {
                        "id": n(2),
                        "type": "DigitalObject",
                        "classified_as": [ref(WEB_PAGE)],
                        "format": "text/html",
                        "access_point": [ref("https://example.org/objects/1", "DigitalObject")],
                    }
                ],
            }
        ]
    ),
    [
        op(
            "a",
            "add_node",
            path="subject_of[LinguisticObject]",
            node={"type": "LinguisticObject", "digitally_carried_by": [{"type": "DigitalObject"}]},
            mint=[n(11), n(10)],
        ),
        op(
            "a",
            "add_reference",
            path="access_point",
            uri=MANIFEST,
            type="DigitalObject",
            base=embedded("subject_of", 10, "digitally_carried_by", 11),
        ),
        op(
            "a",
            "add_reference",
            path="conforms_to",
            uri=PRESENTATION_3,
            type="InformationObject",
            base=embedded("subject_of", 10, "digitally_carried_by", 11),
        ),
        op(
            "a",
            "set_scalar",
            path="format",
            value="application/ld+json",
            base=embedded("subject_of", 10, "digitally_carried_by", 11),
        ),
        op(
            "a",
            "add_node",
            path="identified_by[Name]",
            node={"content": "Torosaurus Gladius"},
            base=embedded("subject_of", 10, "digitally_carried_by", 11),
            mint=[n(12)],
        ),
        op(
            "b",
            "add_node",
            path="representation[VisualItem]",
            node={"type": "VisualItem", "digitally_shown_by": [{"type": "DigitalObject"}]},
            mint=[n(21), n(20)],
        ),
        op(
            "b",
            "add_reference",
            path="access_point",
            uri=IMAGE_FILE,
            type="DigitalObject",
            base=embedded("representation", 20, "digitally_shown_by", 21),
        ),
        op(
            "b",
            "add_reference",
            path="digitally_available_via[DigitalService].access_point",
            uri=IMAGE_SERVICE,
            type="DigitalObject",
            base=embedded("representation", 20, "digitally_shown_by", 21),
            mint=[n(22)],
        ),
        op(
            "b",
            "add_reference",
            path="digitally_available_via[DigitalService].conforms_to",
            uri=IIIF_IMAGE_API,
            type="InformationObject",
            base=embedded("representation", 20, "digitally_shown_by", 21),
        ),
        sync("a", "b"),
        op("a", "get_path", path="subject_of[LinguisticObject].digitally_carried_by.conforms_to"),
        op(
            "b",
            "get_path",
            path="representation[VisualItem].digitally_shown_by.digitally_available_via"
            ".conforms_to",
        ),
    ],
    {"a": A, "b": B},
)

CASES["rebalance-after-tie"] = case(
    "Two clients insert at the same position and both get the midpoint 0.5; the entry key "
    "breaks the tie. An insert between the two tied entries renumbers the property to 0, 1, 2, "
    "... (writing only the entries whose _order changes) and then takes the midpoint. A move "
    "into a tie does the same.",
    ["R12", "R13", "R18"],
    record(
        identified_by=[name(1, "one"), name(2, "two"), name(3, "three")],
        classified_as=[ref(AAT + "1"), ref(AAT + "2")],
    ),
    [
        op(
            "a",
            "add_node",
            path=IDENT,
            node={"type": "Name", "content": "from a"},
            before_key=ek(IDENT, n(2)),
            mint=[n(10)],
        ),
        op(
            "b",
            "add_node",
            path=IDENT,
            node={"type": "Name", "content": "from b"},
            before_key=ek(IDENT, n(2)),
            mint=[n(11)],
        ),
        sync("a", "b"),
        op("a", "get_path", path="identified_by[Name].content"),
        op(
            "a",
            "add_node",
            path=IDENT,
            node={"type": "Name", "content": "between"},
            before_key=ek(IDENT, n(11)),
            mint=[n(12)],
        ),
        sync("a", "b"),
        op("b", "get_path", path="identified_by[Name].content"),
        # A tie made by two concurrent moves, then a move between the tied entries.
        op("a", "add_reference", path=CLASS, uri=AAT + "3", type="Type"),
        op("a", "add_reference", path=CLASS, uri=AAT + "4", type="Type"),
        sync("a", "b"),
        op(
            "a", "move_entry", path=CLASS, key=ek(CLASS, AAT + "3"), before_key=ek(CLASS, AAT + "2")
        ),
        op(
            "b", "move_entry", path=CLASS, key=ek(CLASS, AAT + "4"), before_key=ek(CLASS, AAT + "2")
        ),
        sync("a", "b"),
        op("b", "list_entries", path=CLASS),
        op(
            "b", "move_entry", path=CLASS, key=ek(CLASS, AAT + "1"), before_key=ek(CLASS, AAT + "4")
        ),
        sync("a", "b"),
        op("a", "list_entries", path=CLASS),
    ],
    {"a": A, "b": B},
)

CASES["rebalance-exhausted-gap"] = case(
    "Inserting again and again just before the last entry halves the gap below 1.0. The 53rd "
    "insert takes 1 - 2^-53, the last double below 1; the 54th finds no double strictly "
    "between, so the property is renumbered to 0, 1, ..., 54 and the insert takes 53.5.",
    ["R12"],
    record(identified_by=[name(1, "first"), name(2, "last")]),
    [
        op(
            "a",
            "add_node",
            path=IDENT,
            node={"type": "Name", "content": f"insert {i}"},
            before_key=ek(IDENT, n(2)),
            mint=[n(100 + i)],
        )
        for i in range(1, 55)
    ]
    + [op("a", "get_path", path="identified_by[Name].content")],
)

X, Y, Z = AAT + "300027221", AAT + "300404670", "https://example.org/thing/z"

CASES["repeated-ids"] = case(
    "An id that occurs twice in one array keeps both entries: the second is keyed '<id> #2'. "
    "Operations never add a duplicate: adding an item whose id is present under its base item "
    "key returns that entry. When the base item key is held by a different item the new entry "
    "takes the next unused suffix.",
    ["R6", "R7"],
    record(
        classified_as=[ref(X), ref(Y), {"id": X, "type": "Type", "_label": "again"}],
        member_of=[
            {"id": Z, "type": "Set", "identified_by": [name(1, "first")]},
            {"id": Z, "type": "Set", "identified_by": [name(2, "second")]},
            ref(Z, "Set"),
        ],
    ),
    [
        op("a", "list_entries", path=CLASS),
        op("a", "list_entries", path="member_of"),
        op("a", "add_reference", path=CLASS, uri=X, type="Type", label="not added"),
        op("a", "remove_entry", path=CLASS, key=ek(CLASS, X)),
        op("a", "get_path", path=CLASS),
        op("a", "add_reference", path=CLASS, uri=X, type="Type", label="not added: held as #2"),
        op("a", "add_reference", path=CLASS, uri=X + " #2", type="Type"),
        op("a", "add_reference", path=CLASS, uri=X + " #2", type="Type", label="not added"),
        op("a", "list_entries", path=CLASS),
        op("a", "remove_entry", path=CLASS, key=ek(CLASS, X + " #2")),
        op("a", "remove_entry", path=CLASS, key=ek(CLASS, X + " #2")),
        op("a", "add_node", path="member_of", node={"id": Z, "type": "Set", "_label": "no"}),
        op(
            "a",
            "add_node",
            path="member_of[Set]",
            node={"id": Z + "/other", "identified_by": [{"type": "Name", "content": "kept id"}]},
            mint=[n(3)],
        ),
        op("a", "add_node", path="member_of", node={"id": Z + "/other", "type": "Set"}),
        op("a", "list_entries", path="member_of"),
    ],
)

NAME = "identified_by[Name].content"
NOTE = "referred_to_by[LinguisticObject].content"

CASES["text-code-points"] = case(
    "Text positions count Unicode code points, whatever the library counts (UTF-8 bytes in "
    "pycrdt, UTF-16 code units in Yjs). set_scalar on an existing Text applies the one splice "
    "between the longest common prefix and suffix, so concurrent edits elsewhere in the text "
    "survive. content is a Text only on Name, Identifier and LinguisticObject.",
    ["R8", "R19", "R23"],
    record(
        identified_by=[name(1, "a😀b𝒳c")],
        referred_to_by=[
            {"id": n(2), "type": "LinguisticObject", "content": "naïve café 🎨 — 終わり"}
        ],
        classified_as=[{"id": AAT + "300033618", "type": "Type", "content": "plain 😀"}],
    ),
    [
        op("a", "splice_text", path=NAME, index=2, delete=0, insert="é"),
        op("b", "splice_text", path=NAME, index=4, delete=0, insert="🎨🎨"),
        sync("a", "b"),
        op("a", "get_path", path=NAME),
        op("a", "set_scalar", path=NAME, value="a😀éB𝒳🎨🎨c"),
        op("b", "splice_text", path=NAME, index=7, delete=1, insert="𝒴!"),
        sync("a", "b"),
        op("b", "get_path", path=NAME),
        op("a", "splice_text", path=NAME, index=1, delete=2, insert=""),
        op("a", "splice_text", path=NAME, index=7, delete=0, insert="."),
        op("a", "splice_text", path=NAME, index=8, delete=1, insert="x"),
        op("a", "splice_text", path=NAME, index=9, delete=0, insert="x"),
        op("a", "splice_text", path=NAME, index=-1, delete=0, insert="x"),
        op("a", "splice_text", path="classified_as[Type].content", index=0, delete=0, insert="x"),
        op(
            "a",
            "splice_text",
            path="identified_by[Identifier].content",
            index=0,
            delete=0,
            insert="x",
        ),
        # Concurrent set_scalar calls on one Text: each is a splice, so both survive.
        op("a", "set_scalar", path=NOTE, value="Naïve café 🎨 — 終わり"),
        op("b", "set_scalar", path=NOTE, value="naïve café 🎨 — 終わり。"),
        sync("a", "b"),
        op("a", "get_path", path=NOTE),
        op("a", "set_scalar", path=NOTE, value="Naïve 🎨🎨 — 終わり。"),
        op("a", "set_scalar", path=NOTE, value="Naïve 🎨🎨 — 終わり。"),
        op("a", "set_scalar", path=NOTE, value=""),
        op("a", "set_scalar", path=NOTE, value="𝒳"),
        # A plain string: replaced whole. A new Identifier: its content is created as a Text.
        op("a", "set_scalar", path="classified_as[Type].content", value="plain 𝒳"),
        op(
            "a",
            "set_scalar",
            path="identified_by[Identifier].content",
            value="INV 😀 1",
            mint=[n(3)],
        ),
        op(
            "a",
            "splice_text",
            path="identified_by[Identifier].content",
            index=5,
            delete=0,
            insert="7",
        ),
        sync("a", "b"),
    ],
    {"a": A, "b": B},
)

P1, P2 = "https://example.org/id/person-1", "https://example.org/id/person-2"
S1, S2 = "https://example.org/id/set-1", "https://example.org/id/set-2"
INSIDE_NAME = [{"path": IDENT, "key": ek(IDENT, n(2))}]

CASES["concurrent-first-inserts"] = case(
    "Two clients each add the first value of a property that has none: at the root, inside a "
    "single-valued node, inside an array entry, and into an array that was empty in the "
    "source. Every insert is kept, the reference both of them add exists once, and the entries "
    "(all with _order 0) are ordered by entry key.",
    ["R6", "R7", "R13", "R14", "R18"],
    record(
        identified_by=[name(2, "title")],
        produced_by={"id": n(1), "type": "Production"},
        member_of=[],
    ),
    [
        op(
            "a",
            "add_node",
            path="referred_to_by[LinguisticObject]",
            node={"content": "from a"},
            mint=[n(11)],
        ),
        op(
            "b",
            "add_node",
            path="referred_to_by[LinguisticObject]",
            node={"content": "from b"},
            mint=[n(10)],
        ),
        op("a", "add_reference", path="produced_by.carried_out_by", uri=P1, type="Person"),
        op("b", "add_reference", path="produced_by.carried_out_by", uri=P2, type="Person"),
        op("b", "add_reference", path="produced_by.carried_out_by", uri=P1, type="Person"),
        op("a", "add_reference", path="member_of", uri=S2, type="Set"),
        op("b", "add_reference", path="member_of", uri=S1, type="Set"),
        op(
            "a",
            "add_node",
            path="part[Name]",
            node={"content": "a"},
            base=INSIDE_NAME,
            mint=[n(12)],
        ),
        op(
            "b",
            "add_node",
            path="part[Name]",
            node={"content": "b"},
            base=INSIDE_NAME,
            mint=[n(13)],
        ),
        op("a", "project"),
        op("b", "project"),
        sync("a", "b"),
        op("a", "get_path", path="referred_to_by.content"),
        op("b", "list_entries", path="produced_by.carried_out_by"),
        op("b", "list_entries", path="member_of"),
        op("a", "get_path", path="identified_by.part.content"),
    ],
    {"a": A, "b": B},
)

PART = "produced_by.part[Production]"
SECOND_NAME = [{"path": IDENT, "key": ek(IDENT, n(2))}]

CASES["intermediate-nodes"] = case(
    "A write follows one chain of nodes and creates the nodes that are missing: a "
    "single-valued one for the properties whose class the model fixes (produced_by, timespan, "
    "...), otherwise an array entry typed by the segment's class filter. A path that addresses "
    "two nodes, or that would have to overwrite a value it does not address, is rejected and "
    "changes nothing.",
    ["R5", "R14", "R20", "R21", "R22", "R24"],
    record(identified_by=[name(1, "one"), name(2, "two")]),
    [
        op(
            "a",
            "set_scalar",
            path="produced_by.timespan.begin_of_the_begin",
            value="1503-01-01T00:00:00Z",
            mint=[n(10), n(11)],
        ),
        op(
            "a",
            "set_scalar",
            path="produced_by.timespan.end_of_the_end",
            value="1506-12-31T23:59:59Z",
        ),
        op(
            "a", "add_reference", path=PART + ".carried_out_by", uri=P1, type="Person", mint=[n(12)]
        ),
        op("a", "add_reference", path=PART + ".technique", uri=AAT + "300054216", type="Type"),
        op("a", "add_node", path=PART, node={}, mint=[n(13)]),
        op("a", "add_reference", path=PART + ".carried_out_by", uri=P2, type="Person"),
        op(
            "a",
            "add_reference",
            path="carried_out_by",
            uri=P2,
            type="Person",
            base=[{"path": "produced_by"}, {"path": "part", "key": ek("part", n(13))}],
        ),
        op("a", "set_scalar", path=NAME, value="ambiguous"),
        op("a", "set_scalar", path="content", value="Two", base=SECOND_NAME),
        op("a", "set_scalar", path="shows.format", value="no class for shows"),
        op("a", "set_scalar", path="identified_by.content", value="two nodes"),
        op(
            "a", "set_scalar", path="produced_by.timespan.begin_of_the_begin.x", value="in a scalar"
        ),
        op("a", "set_scalar", path="produced_by[Activity].x_note", value="would overwrite"),
        op("a", "add_node", path="produced_by", node={"type": "Production"}),
        op(
            "a",
            "add_node",
            path="produced_by.timespan[TimeSpan].identified_by",
            node={"content": "x"},
        ),
        op("a", "add_node", path="identified_by[Name]", node={"type": "Identifier"}),
        op(
            "a",
            "set_object",
            path="produced_by.timespan",
            obj={
                "type": "TimeSpan",
                "identified_by": [{"type": "Name", "content": "about 1503"}],
                "begin_of_the_begin": "1503-01-01T00:00:00Z",
            },
            mint=[n(14), n(15)],
        ),
        op(
            "a",
            "set_object",
            path="current_location",
            obj=ref("https://example.org/id/place-1", "Place"),
        ),
        op(
            "a",
            "set_object",
            path="current_location",
            obj=ref("https://example.org/id/place-2", "Place"),
        ),
        op(
            "a",
            "set_object",
            path="created_by[Creation].timespan[TimeSpan]",
            obj={},
            mint=[n(16), n(17)],
        ),
        op("a", "set_object", path="identified_by", obj={"type": "Name"}),
        op("a", "set_object", path="x_note", obj={"no": "type"}),
        op("a", "set_scalar", path="created_by.timespan", value="over a node"),
        op("a", "remove_value", path="created_by.timespan[Period]"),
        op("a", "remove_value", path="created_by.timespan[TimeSpan]"),
        op("a", "remove_value", path="created_by.timespan"),
        op("a", "remove_value", path="destroyed_by.timespan"),
        op("a", "remove_value", path="identified_by"),
        # A write path never names id or type (R20): nothing is overwritten, and no
        # intermediate node is left behind by the calls that would have had to create one.
        op("a", "set_scalar", path="id", value="https://example.org/id/another"),
        op("a", "set_scalar", path="produced_by.type", value="Activity"),
        op("a", "remove_value", path="produced_by.id"),
        op("a", "set_object", path="produced_by.timespan.id", obj=ref(AAT + "1")),
        op("a", "add_reference", path="identified_by[Identifier].type", uri=AAT + "1"),
        op("a", "add_reference", path="destroyed_by.type[Type].technique", uri=AAT + "1"),
        op("a", "set_scalar", path="destroyed_by.id.x_note", value="x"),
        op("a", "get_path", path="identified_by[Identifier]"),
        op("a", "get_path", path="destroyed_by"),
        op("a", "get_path", path="produced_by.part[Production].carried_out_by"),
        op("a", "get_path", path="produced_by.timespan.identified_by.content"),
    ],
)

REFS = [AAT + str(i) for i in range(1, 6)]
K = [ek(CLASS, uri) for uri in REFS]
NEW = AAT + "9"

CASES["move-and-remove"] = case(
    "move_entry writes only the moved entry's _order (the candidate for its new neighbours) and "
    "nothing when the entry is already there; remove_entry deletes one key. A move and an "
    "insert made concurrently both apply; an entry added while another client removes every "
    "entry is the one that remains; removing the last entry leaves the property absent.",
    ["R12", "R14", "R18"],
    record(
        classified_as=[ref(uri) for uri in REFS],
        member_of=[ref(S1, "Set")],
    ),
    [
        op("a", "move_entry", path=CLASS, key=K[0], before_key=None),
        op("a", "move_entry", path=CLASS, key=K[4], before_key=K[1]),
        op("a", "move_entry", path=CLASS, key=K[3], before_key=K[2]),
        op("a", "list_entries", path=CLASS),
        op("a", "move_entry", path=CLASS, key=K[3], before_key=K[2]),
        op("a", "move_entry", path=CLASS, key=K[0], before_key=None),
        op("a", "move_entry", path=CLASS, key=K[1], before_key=K[1]),
        op("a", "move_entry", path="classified_as[Type]", key=K[1], before_key=K[4]),
        op("a", "list_entries", path=CLASS),
        op("a", "move_entry", path=CLASS, key=ek(CLASS, NEW), before_key=None),
        op("a", "move_entry", path=CLASS, key=K[1], before_key=ek(CLASS, NEW)),
        op("a", "move_entry", path=CLASS, key=ek("member_of", S1), before_key=None),
        op("a", "move_entry", path=CLASS, key=CLASS, before_key=None),
        op("a", "remove_entry", path=CLASS, key=ek("member_of", S1)),
        op("a", "remove_entry", path="produced_by.classified_as", key=K[1]),
        sync("a", "b"),
        op("a", "move_entry", path=CLASS, key=K[2], before_key=K[1]),
        op("b", "add_reference", path=CLASS, uri=NEW, type="Type", before_key=K[2]),
        sync("a", "b"),
        op("b", "list_entries", path=CLASS),
        op("a", "remove_entry", path=CLASS, key=K[0]),
        op("a", "remove_entry", path=CLASS, key=K[1]),
        op("a", "remove_entry", path=CLASS, key=K[2]),
        op("a", "remove_entry", path=CLASS, key=K[3]),
        op("a", "remove_entry", path=CLASS, key=K[4]),
        op("a", "remove_entry", path=CLASS, key=ek(CLASS, NEW)),
        op("a", "remove_entry", path=CLASS, key=K[0]),
        op("a", "project"),
        op("b", "add_reference", path=CLASS, uri=AAT + "10", type="Type", before_key=K[0]),
        op("a", "remove_entry", path="member_of", key=ek("member_of", S1)),
        sync("a", "b"),
    ],
    {"a": A, "b": B},
)

DIMENSION = [{"path": "dimension", "key": ek("dimension", n(1))}]

CASES["scalars-last-writer-wins"] = case(
    "Scalars are plain values under the property key and each is a last-writer-wins register: "
    "of two concurrent writes the one from the client with the higher client id remains, "
    "whole. Integers and non-integral numbers are Y numbers. A scalar never replaces a node, "
    "a reference or an array.",
    ["R8", "R9", "R14", "R18", "R24"],
    record(
        dimension=[
            {
                "id": n(1),
                "type": "Dimension",
                "value": 10,
                "unit": ref(AAT + "300379098", "MeasurementUnit"),
            }
        ],
    ),
    [
        op("a", "set_scalar", path="dimension[Dimension].value", value=12.5),
        op("a", "set_scalar", path="value", value=77, base=DIMENSION),
        op("a", "set_scalar", path="lower_value_limit", value=-3, base=DIMENSION),
        op("a", "set_scalar", path="upper_value_limit", value=0.1, base=DIMENSION),
        op("a", "set_scalar", path="x_flag", value=True),
        op("a", "set_scalar", path="x_none", value=None),
        op("a", "set_scalar", path="x_text", value='𝒳 "quoted" [not a key]'),
        op("a", "set_scalar", path="content", value="a plain string: the root is no Name"),
        op("a", "set_scalar", path="dimension", value="an array"),
        op("a", "set_scalar", path="dimension[Dimension].unit", value="a reference"),
        op("a", "set_scalar", path="dimension[Dimension]", value="a class filter"),
        sync("a", "b"),
        op("a", "set_scalar", path="dimension.value", value=20),
        op("b", "set_scalar", path="dimension.value", value=30),
        op("a", "set_scalar", path="x_text", value="from a"),
        op("b", "remove_value", path="x_text"),
        op(
            "b",
            "set_object",
            path="timespan",
            obj={"type": "TimeSpan", "begin_of_the_begin": "1500-01-01T00:00:00Z"},
            mint=[n(20)],
        ),
        op(
            "a",
            "set_object",
            path="timespan",
            obj={"type": "TimeSpan", "end_of_the_end": "1599-12-31T23:59:59Z"},
            mint=[n(21)],
        ),
        sync("a", "b"),
        op("a", "get_path", path="dimension.value"),
        op("a", "get_path", path="timespan"),
        op("a", "get_path", path="x_text"),
    ],
    {"a": A, "b": B},
)

CASES["single-value-and-entries"] = case(
    "One client writes a single value for a property while another inserts an entry of it: "
    "the entries win on every replica and the single value is ignored. The next insert deletes "
    "the ignored value. An array that was empty in the source loses its marker on the first "
    "insert.",
    ["R11", "R14", "R18"],
    record(shows=[]),
    [
        op("a", "set_scalar", path="x_note", value="single"),
        op("b", "add_reference", path="x_note", uri=AAT + "1", type="Type"),
        op("a", "add_reference", path="x_note", uri=AAT + "2", type="Type"),
        op("a", "set_object", path="x_other", obj=ref(AAT + "3")),
        op("b", "add_node", path="x_other", node={"type": "Name", "content": "entry"}, mint=[n(1)]),
        sync("a", "b"),
        op("a", "project"),
        op("a", "get_path", path="x_note"),
        op("a", "set_scalar", path="x_note", value="rejected"),
        op("a", "set_object", path="x_other", obj=ref(AAT + "4")),
        op("a", "remove_value", path="x_other"),
        op("b", "add_reference", path="x_note", uri=AAT + "5", type="Type"),
        sync("a", "b"),
        op(
            "a",
            "add_reference",
            path="shows",
            uri="https://example.org/id/visual-1",
            type="VisualItem",
        ),
        op(
            "b",
            "add_reference",
            path="shows",
            uri="https://example.org/id/visual-2",
            type="VisualItem",
        ),
        sync("a", "b"),
    ],
    {"a": A, "b": B},
)

ONE, TWO, THREE = (
    [{"path": IDENT, "key": ek(IDENT, n(1))}],
    [{"path": IDENT, "key": ek(IDENT, n(2))}],
    [{"path": IDENT, "key": ek(IDENT, n(3))}],
)

CASES["text-surrogates-and-combining"] = case(
    "The splice of set_scalar is computed on code points, never on UTF-16 code units or on "
    "normalized text. U+1F600 and U+1F601 share their high surrogate and U+1F600 and U+1FA00 "
    "their low surrogate: a prefix or suffix counted in code units would cut a character in "
    "half. 'e' + U+0301 and U+00E9 are different strings: both code points are replaced. Each "
    "case has a concurrent insert next to the replaced character, which lands where it would "
    "only if the splice is exactly (index, delete, insert) as R23 gives it. splice_text takes "
    "integers and a string.",
    ["R19", "R23"],
    record(
        identified_by=[
            name(1, "x\U0001f600y"),
            name(2, "\U0001f600z"),
            name(3, "cafe\u0301"),
        ]
    ),
    [
        # (1, 1, U+1F601): the common prefix is "x", not "x" + a high surrogate.
        op("a", "set_scalar", path="content", value="x\U0001f601y", base=ONE),
        op("b", "splice_text", path="content", index=2, delete=0, insert="!", base=ONE),
        # (0, 1, U+1FA00): the common suffix is "z", not a low surrogate + "z".
        op("a", "set_scalar", path="content", value="\U0001fa00z", base=TWO),
        op("b", "splice_text", path="content", index=1, delete=0, insert="!", base=TWO),
        # (3, 2, U+00E9): no normalization, the combining mark is one position of its own.
        op("a", "set_scalar", path="content", value="caf\u00e9", base=THREE),
        op("b", "splice_text", path="content", index=5, delete=0, insert="s", base=THREE),
        sync("a", "b"),
        op("a", "get_path", path="identified_by[Name].content"),
        # Between a base letter and its combining mark is a valid position.
        op("b", "set_scalar", path="content", value="cafe\u0301s", base=THREE),
        op("b", "splice_text", path="content", index=4, delete=1, insert="\u0300", base=THREE),
        op("b", "splice_text", path="content", index=1.5, delete=0, insert="x", base=THREE),
        op("b", "splice_text", path="content", index=0, delete=1, insert=5, base=THREE),
        op("b", "splice_text", path="content", index=0, delete=1, insert=None, base=THREE),
        sync("a", "b"),
    ],
    {"a": A, "b": B},
)


CASES["write-forbidden-keys"] = case(
    "A write path never names id, type or _label, at any depth: each dot-separated part of the "
    "path, up to its first '[', is checked before the path is parsed or anything is written, "
    "and the call is LAE-PROJ-007 with the document unchanged. The root _label is derived from "
    "the record's names when the draft is read (Step 1.19a); a reference's _label is set only "
    "with the reference. Reading such a path is not a write.",
    ["R5", "R20", "R25"],
    record(
        _label="Stored label",
        identified_by=[name(1, "A name", _label="A name label")],
        produced_by={"id": n(2), "type": "Production"},
    ),
    [
        op("a", "set_scalar", path="_label", value="typed"),
        op("a", "set_scalar", path="identified_by[Name]._label", value="typed"),
        op("a", "set_scalar", path="id", value="https://example.org/id/another"),
        op("a", "set_scalar", path="produced_by.type", value="Activity"),
        op("a", "remove_value", path="_label"),
        op("a", "set_object", path="_label", obj={"type": "Name", "content": "x"}),
        op("a", "add_node", path="_label[Name]", node={"content": "x"}),
        op("a", "add_reference", path="produced_by._label", uri=AAT + "1", type="Type"),
        op("a", "splice_text", path="identified_by[Name]._label", index=0, delete=0, insert="x"),
        op("a", "set_scalar", path="x_note._label.content", value="through a missing node"),
    ],
)


PROVENANCE_ACTIVITY = AAT + "300055863"
FRENCH_FRANCS = AAT + "300412016"
SPRING = "https://example.org/id/object-spring"
MANET = "https://example.org/id/person-manet"
PROUST = "https://example.org/id/person-proust"
GETTY = "https://example.org/id/group-getty"
AIC = "https://example.org/id/group-aic"
LOAN = AAT + "300417645"


def provenance_record(**properties: Any) -> dict[str, Any]:
    """A provenance ``Activity`` record (``provenance.json``), named and labelled."""
    title = name(90, "Purchase of Spring by Proust from Manet")
    return {
        **record(identified_by=[title], classified_as=[ref(PROVENANCE_ACTIVITY)], **properties),
        "type": "Activity",
        "_label": "Purchase of Spring by Proust",
    }


CASES["provenance-acquisition"] = case(
    "The provenance widget (issue #209) on a provenance event that records only who sold the "
    "object: an Acquisition of Spring from Manet. Client a gives it the buyer, Proust. "
    "Meanwhile client b presses 'Add payment' (a Payment, one add_node), types its amount "
    "(the first write through paid_amount creates the single MonetaryAmount, R21), picks its "
    "currency (one reference, set_object) and links payer and payee; then 'Add transfer of "
    "custody' (a TransferOfCustody, one add_node) of the same object from the Getty to the "
    "Art Institute, typed Loan. The parts have the shapes of the linked.art Acquisition and "
    "Custody pages.",
    ["R4", "R7", "R12", "R21", "R22"],
    provenance_record(
        part=[
            {
                "id": n(1),
                "type": "Acquisition",
                "transferred_title_of": [{**ref(SPRING, "HumanMadeObject"), "_label": "Spring"}],
                "transferred_title_from": [ref(MANET, "Person")],
            }
        ]
    ),
    [
        op(
            "a",
            "add_reference",
            path="transferred_title_to",
            uri=PROUST,
            type="Person",
            base=entry_of("part", 1),
        ),
        op("b", "add_node", path="part", node={"type": "Payment"}, mint=[n(10)]),
        op(
            "b",
            "set_scalar",
            path="paid_amount.value",
            value=3000,
            base=entry_of("part", 10),
            mint=[n(11)],
        ),
        op(
            "b",
            "set_object",
            path="paid_amount.currency",
            obj={"id": FRENCH_FRANCS, "type": "Currency"},
            base=entry_of("part", 10),
        ),
        op(
            "b",
            "add_reference",
            path="paid_from",
            uri=PROUST,
            type="Person",
            base=entry_of("part", 10),
        ),
        op(
            "b",
            "add_reference",
            path="paid_to",
            uri=MANET,
            type="Person",
            base=entry_of("part", 10),
        ),
        op("b", "add_node", path="part", node={"type": "TransferOfCustody"}, mint=[n(20)]),
        op(
            "b",
            "add_reference",
            path="transferred_custody_of",
            uri=SPRING,
            type="HumanMadeObject",
            base=entry_of("part", 20),
        ),
        op(
            "b",
            "add_reference",
            path="transferred_custody_from",
            uri=GETTY,
            type="Group",
            base=entry_of("part", 20),
        ),
        op(
            "b",
            "add_reference",
            path="transferred_custody_to",
            uri=AIC,
            type="Group",
            base=entry_of("part", 20),
        ),
        op(
            "b",
            "add_reference",
            path="classified_as",
            uri=LOAN,
            type="Type",
            base=entry_of("part", 20),
        ),
        sync("a", "b"),
        op("a", "get_path", path="part[Payment].paid_amount.currency"),
        op("b", "get_path", path="part[Acquisition].transferred_title_to"),
    ],
    {"a": A, "b": B},
)


# -- issues #199, #200: people and groups (docs/pattern-ranking.md, Wave 3 items 11 and 12) ------

PROFESSIONAL_ACTIVITIES = AAT + "300393177"
PAINTER_TYPE = AAT + "300025136"
TOLLAND = "http://vocab.getty.edu/tgn/2017460"
HARTFORD = "http://vocab.getty.edu/tgn/7013695"
NEW_HAVEN_TGN = "http://vocab.getty.edu/tgn/7007567"
LUX_ACTIVE = "https://example.org/concept/professional-activities"
TRUMBULL = "https://example.org/id/person-trumbull"
YALE = "https://example.org/id/group-yale"
GUILD = "https://example.org/id/group-guild-of-st-luke"


def actor_record(cls: str, label: str, **properties: Any) -> dict[str, Any]:
    """A ``Person`` or ``Group`` record with a root ``_label``, which the schema requires."""
    return {**record(**properties), "type": cls, "_label": label}


def year_steps(client: str, path: str, year: str, mint: list[str], **base: Any) -> list[Any]:
    """What the edtf widget writes for ``year`` at ``path`` (a time-span): the bounds, then the
    EDTF display name. ``mint`` are the nodes the first write creates."""
    return [
        op(
            client,
            "set_scalar",
            path=f"{path}.begin_of_the_begin",
            value=f"{year}-01-01T00:00:00Z",
            mint=mint[:-1],
            **base,
        ),
        op(
            client,
            "set_scalar",
            path=f"{path}.end_of_the_end",
            value=f"{year}-12-31T23:59:59Z",
            **base,
        ),
        op(
            client,
            "add_node",
            path=f"{path}.identified_by[Name]",
            node={"content": year, "classified_as": [ref(EDTF)]},
            mint=mint[-1:],
            **base,
        ),
    ]


CASES["person-life-events"] = case(
    "Birth and death as one date-and-place widget each (issue #199): the event widget on the "
    "single-valued born and died writes through born.timespan and born.took_place_at, the "
    "paths of the separate date and place slots it replaces. The person has a birth and a "
    "death with a place and no date, as YUAG writes them. Client a gives the birth its date "
    "1811 (the time-span is created inside the existing Birth, R21). Meanwhile client b gives "
    "the death a date, links a second place to it, and adds a professional activity: an "
    "Activity typed Professional Activities (one add_node), with its dates and a more specific "
    "type, and a group membership (member_of, a plain reference). Every life event keeps what "
    "it had.",
    ["R4", "R7", "R12", "R21", "R22"],
    actor_record(
        "Person",
        "Asa Willard",
        identified_by=[name(90, "Asa Willard")],
        born={"id": n(1), "type": "Birth", "took_place_at": [ref(TOLLAND, "Place")]},
        died={"id": n(2), "type": "Death", "took_place_at": [ref(HARTFORD, "Place")]},
    ),
    [
        *year_steps("a", "born.timespan", "1811", [n(10), n(11)]),
        *year_steps("b", "died.timespan", "1881", [n(20), n(21)]),
        op("b", "add_reference", path="died.took_place_at", uri=NEW_HAVEN_TGN, type="Place"),
        op(
            "b",
            "add_node",
            path="carried_out[Activity]",
            node={"type": "Activity", "classified_as": [ref(PROFESSIONAL_ACTIVITIES)]},
            mint=[n(30)],
        ),
        *year_steps("b", "timespan", "1832", [n(31), n(32)], base=entry_of("carried_out", 30)),
        op(
            "b",
            "add_reference",
            path="classified_as",
            uri=PAINTER_TYPE,
            type="Type",
            base=entry_of("carried_out", 30),
        ),
        op("b", "add_reference", path="member_of", uri=GUILD, type="Group"),
        sync("a", "b"),
        op("a", "get_path", path="born.took_place_at"),
        op("b", "get_path", path="died.took_place_at"),
    ],
    {"a": A, "b": B},
)

CASES["group-formation-activity"] = case(
    "Formation and dissolution as one date-and-place widget each, and the professional activity "
    "of a group (issue #200). The group has LUX's shapes: a formation with a display date and no "
    "founder, and a professional activity typed with LUX's own concept (an equivalent of "
    "aat:300393177) with a place. Client a links the formation's founder (carried_out_by, which "
    "a Formation has) and its place. Meanwhile client b dates the dissolution (the Dissolution "
    "and its time-span are created by the first write, R21), links a place to LUX's activity, "
    "adds a second professional activity, typed, with its place, and a membership in a larger "
    "group. LUX's activity and formation keep everything they had.",
    ["R4", "R7", "R12", "R21", "R22"],
    actor_record(
        "Group",
        "Trumbull Gallery",
        identified_by=[name(90, "Trumbull Gallery")],
        formed_by={
            "id": n(1),
            "type": "Formation",
            "timespan": {
                "id": n(2),
                "type": "TimeSpan",
                "identified_by": [name(3, "1832")],
                "begin_of_the_begin": "1832-01-01T00:00:00Z",
                "end_of_the_end": "1832-12-31T23:59:59Z",
            },
        },
        carried_out=[
            {
                "id": n(4),
                "type": "Activity",
                "classified_as": [
                    {
                        "id": LUX_ACTIVE,
                        "type": "Type",
                        "_label": "Professional Activities",
                        "equivalent": [ref(PROFESSIONAL_ACTIVITIES)],
                    }
                ],
                "timespan": {
                    "id": n(5),
                    "type": "TimeSpan",
                    "begin_of_the_begin": "1832-01-01T00:00:00Z",
                    "end_of_the_end": "1867-12-31T23:59:59Z",
                },
            }
        ],
    ),
    [
        op("a", "add_reference", path="formed_by.carried_out_by", uri=TRUMBULL, type="Person"),
        op("a", "add_reference", path="formed_by.took_place_at", uri=NEW_HAVEN_TGN, type="Place"),
        *year_steps("b", "dissolved_by.timespan", "1867", [n(10), n(11), n(12)]),
        op(
            "b",
            "add_reference",
            path="took_place_at",
            uri=NEW_HAVEN_TGN,
            type="Place",
            base=entry_of("carried_out", 4),
        ),
        op(
            "b",
            "add_node",
            path="carried_out[Activity]",
            node={"type": "Activity", "classified_as": [ref(PROFESSIONAL_ACTIVITIES)]},
            mint=[n(20)],
        ),
        op(
            "b",
            "add_reference",
            path="took_place_at",
            uri=HARTFORD,
            type="Place",
            base=entry_of("carried_out", 20),
        ),
        op("b", "add_reference", path="member_of", uri=YALE, type="Group"),
        sync("a", "b"),
        op("a", "get_path", path="carried_out[Activity].took_place_at"),
        op("b", "get_path", path="formed_by.carried_out_by"),
    ],
    {"a": A, "b": B},
)


# -- Wave 3 item 10: uncertain and former attributions (docs/pattern-ranking.md; ADR-0067) ------

POSSIBLY_BY = AAT + "300404272"
FORMERLY_ATTRIBUTED_TO = AAT + "300404270"
ARTIST_ROLE = AAT + "300025103"
CREATOR_DESCRIPTION = AAT + "300435446"
ROSA = "https://example.org/id/person-rosa"
CORRODI = "https://example.org/id/person-corrodi"
CURATOR = "https://example.org/id/person-curator"
DUCROS = "https://example.org/id/person-ducros"


def attribution_base(number: int) -> list[dict[str, Any]]:
    """``base`` for the production's assignment whose node is ``n(number)``."""
    return [{"path": "produced_by.attributed_by", "key": ek("attributed_by", n(number))}]


CASES["production-attribution"] = case(
    "Uncertain and former attributions (Wave 3 item 10): the production widget's 'Add uncertain "
    "or former attribution' adds an AttributeAssignment to the production typed Possibly by "
    "that assigns a part (one add_node), as the linked.art Assertion page writes 'possibly by'. "
    "The object 'Forum Romanum' is by Rosa (a part with the role Artist). Client a adds the "
    "attribution and picks its artist, Corrodi (the first write through "
    "assigned[Production].carried_out_by creates the assigned part, R21), who made it (a "
    "curator) and when (1950). Meanwhile client b records an earlier attribution of the whole "
    "object on the object: an assignment of produced_by (one add_node, typed Formerly "
    "attributed to), whose assigned production Ducros carried out, with a statement.",
    ["R4", "R12", "R21", "R22"],
    {
        **record(
            identified_by=[name(90, "Forum Romanum", classified_as=[ref(AAT + "300404670")])],
            produced_by={
                "id": n(1),
                "type": "Production",
                "part": [
                    {
                        "id": n(2),
                        "type": "Production",
                        "classified_as": [ref(ARTIST_ROLE)],
                        "carried_out_by": [{**ref(ROSA, "Person"), "_label": "Salvator Rosa"}],
                    }
                ],
            },
        ),
        "_label": "Forum Romanum",
    },
    [
        op(
            "a",
            "add_node",
            path="produced_by.attributed_by[AttributeAssignment]",
            node={
                "type": "AttributeAssignment",
                "classified_as": [ref(POSSIBLY_BY)],
                "assigned_property": "part",
            },
            mint=[n(10)],
        ),
        op(
            "a",
            "add_reference",
            path="assigned[Production].carried_out_by",
            uri=CORRODI,
            type="Person",
            base=attribution_base(10),
            mint=[n(11)],
        ),
        op(
            "a",
            "add_reference",
            path="carried_out_by",
            uri=CURATOR,
            type="Person",
            base=attribution_base(10),
        ),
        *year_steps("a", "timespan", "1950", [n(12), n(13)], base=attribution_base(10)),
        op(
            "b",
            "add_node",
            path="attributed_by[AttributeAssignment]",
            node={
                "type": "AttributeAssignment",
                "classified_as": [ref(FORMERLY_ATTRIBUTED_TO)],
                "assigned_property": "produced_by",
            },
            mint=[n(20)],
        ),
        op(
            "b",
            "add_reference",
            path="assigned[Production].carried_out_by",
            uri=DUCROS,
            type="Person",
            base=entry_of("attributed_by", 20),
            mint=[n(21)],
        ),
        op(
            "b",
            "add_node",
            path="referred_to_by[LinguisticObject]",
            node={
                "content": "Formerly attributed to Louis Ducros",
                "classified_as": [ref(CREATOR_DESCRIPTION)],
            },
            base=entry_of("attributed_by", 20),
            mint=[n(22)],
        ),
        sync("a", "b"),
        op(
            "a",
            "get_path",
            path="attributed_by[AttributeAssignment].assigned[Production].carried_out_by",
        ),
        op(
            "b",
            "get_path",
            path="produced_by.attributed_by[AttributeAssignment].assigned[Production].carried_out_by",
        ),
    ],
    {"a": A, "b": B},
)


EXHIBITION = AAT + "300054766"
TRAVELLING_EXHIBITION = AAT + "300054773"
EXHIBITION_CONCEPT = AAT + "300417531"
EXHIBITION_IDEA = "https://example.org/id/concept-manet-beauty"
EXHIBITION_SET = "https://example.org/id/set-manet-beauty-aic"
TRAVELLING = "https://example.org/id/activity-manet-beauty"
CHICAGO = "https://example.org/id/place-chicago"
SCOTT_ALLAN = "https://example.org/id/person-allan"
BEAUTY = AAT + "300055821"


def exhibition_record(**properties: Any) -> dict[str, Any]:
    """An exhibition ``Activity`` record (``event.json``), named and labelled."""
    title = name(90, "Manet and Modern Beauty")
    return {
        **record(identified_by=[title], classified_as=[ref(EXHIBITION)], **properties),
        "type": "Activity",
        "_label": "Manet and Modern Beauty (AIC)",
    }


CASES["exhibition-venue"] = case(
    "The exhibition widget (issue #208) on one venue of an exhibition at several venues, as the "
    "linked.art Exhibitions page models it ('Multiple Venues'). The venue was created part of "
    "the travelling exhibition and influenced by its concept (a PropositionalObject). Client a "
    "refers to the set of objects it shows (a Set, which 'Create set of exhibited objects' "
    "created) and gives its place; meanwhile client b gives its organizer and its dates. "
    "part_of stays one reference, as event.json wants it.",
    ["R4", "R7", "R21", "R22"],
    exhibition_record(
        part_of={**ref(TRAVELLING, "Activity"), "_label": "Manet and Modern Beauty"},
        influenced_by=[ref(EXHIBITION_IDEA, "PropositionalObject")],
    ),
    [
        op(
            "a",
            "add_reference",
            path="used_specific_object[Set]",
            uri=EXHIBITION_SET,
            label="Manet and Modern Beauty",
        ),
        op("a", "add_reference", path="took_place_at", uri=CHICAGO, type="Place"),
        op("b", "add_reference", path="carried_out_by", uri=AIC, type="Group"),
        op(
            "b",
            "set_scalar",
            path="timespan.begin_of_the_begin",
            value="2019-05-26T00:00:00Z",
            mint=[n(10)],
        ),
        op("b", "set_scalar", path="timespan.end_of_the_end", value="2019-09-08T23:59:59Z"),
        op(
            "b",
            "add_node",
            path="timespan.identified_by[Name]",
            node={"content": "2019-05-26/2019-09-08", "classified_as": [ref(EDTF)]},
            mint=[n(11)],
        ),
        sync("a", "b"),
        op("a", "get_path", path="influenced_by[PropositionalObject]"),
        op("b", "get_path", path="used_specific_object[Set]"),
    ],
    {"a": A, "b": B},
)


def concept_record(**properties: Any) -> dict[str, Any]:
    """An exhibition concept: a ``PropositionalObject`` record (``abstract.json``), named."""
    title = name(90, "Manet and Modern Beauty")
    return {
        **record(identified_by=[title], classified_as=[ref(EXHIBITION_CONCEPT)], **properties),
        "type": "PropositionalObject",
        "_label": "Manet and Modern Beauty",
    }


CASES["exhibition-concept"] = case(
    "The PropositionalObject profile (issue #208) on the concept of an exhibition, as the "
    "linked.art Exhibitions page models it ('Exhibition Concept', 'Known Artist without Known "
    "Objects'). Client a gives it its subjects (beauty, and Manet) and, through the Influenced "
    "By field of its creation, the artist whose works were shown (the first write through "
    "created_by creates the single Creation, R21); client b adds a curator as a contributor "
    "(a part of the creation, ADR-0051).",
    ["R4", "R7", "R21", "R22"],
    concept_record(),
    [
        op("a", "add_reference", path="about", uri=BEAUTY, type="Type"),
        op("a", "add_reference", path="about", uri=MANET, type="Person"),
        op(
            "a",
            "add_reference",
            path="created_by.influenced_by",
            uri=MANET,
            type="Person",
            mint=[n(10)],
        ),
        sync("a", "b"),
        op(
            "b",
            "add_node",
            path="created_by.part",
            node={"type": "Creation", "carried_out_by": [ref(SCOTT_ALLAN, "Person")]},
            mint=[n(20)],
        ),
        sync("a", "b"),
        op("a", "get_path", path="created_by.influenced_by"),
        op("b", "get_path", path="created_by.part.carried_out_by"),
    ],
    {"a": A, "b": B},
)


PAINTING = AAT + "300033618"
ARTIST_ROLE = AAT + "300025103"
LUX_DISPLAY_TITLE = "https://example.org/concept/display-title"
NEW_HAVEN = "https://example.org/id/place-new-haven"
MEMBERS = "members_exemplified_by"


def set_record(**properties: Any) -> dict[str, Any]:
    """A ``Set`` record (``set.json``), named and labelled."""
    title = name(90, "Manuscripts and Archives")
    return {
        **record(identified_by=[title], **properties),
        "type": "Set",
        "_label": "Manuscripts and Archives",
    }


CASES["set-typical-member"] = case(
    "The typical_member widget (issue #203) on a set's prototypical members "
    "(members_exemplified_by), as the linked.art Collections page ('Prototypical Members') and "
    "LUX model them: a description of an object embedded in the set. The set has LUX's shape, an "
    "object whose production has a date with a display title. Client a adds a typical object "
    "(one add_node) and describes it: typed Painting, made in 1874 (the Production and its "
    "time-span are created by the first write inside the new node, R21), by an artist, a part of "
    "the production with a role (ADR-0051). Meanwhile client b gives LUX's member a place of "
    "production. LUX's member keeps everything it had.",
    ["R4", "R7", "R12", "R21", "R22"],
    set_record(
        members_exemplified_by=[
            {
                "id": n(1),
                "type": "HumanMadeObject",
                "_label": "Faculty Biblio., 1956 - 1959",
                "produced_by": {
                    "id": n(2),
                    "type": "Production",
                    "timespan": {
                        "id": n(3),
                        "type": "TimeSpan",
                        "identified_by": [
                            name(4, "1956 - 1959", classified_as=[ref(LUX_DISPLAY_TITLE)])
                        ],
                        "begin_of_the_begin": "1956-01-01T00:00:00",
                        "end_of_the_end": "1959-12-31T23:59:59",
                    },
                },
            }
        ],
    ),
    [
        op("a", "add_node", path=MEMBERS, node={"type": "HumanMadeObject"}, mint=[n(10)]),
        op(
            "a",
            "add_reference",
            path="classified_as",
            uri=PAINTING,
            type="Type",
            base=entry_of(MEMBERS, 10),
        ),
        *year_steps(
            "a", "produced_by.timespan", "1874", [n(11), n(12), n(13)], base=entry_of(MEMBERS, 10)
        ),
        op(
            "a",
            "add_node",
            path="produced_by.part",
            node={
                "type": "Production",
                "classified_as": [ref(ARTIST_ROLE)],
                "carried_out_by": [ref(MANET, "Person")],
            },
            mint=[n(14)],
            base=entry_of(MEMBERS, 10),
        ),
        op(
            "b",
            "add_reference",
            path="produced_by.took_place_at",
            uri=NEW_HAVEN,
            type="Place",
            base=entry_of(MEMBERS, 1),
        ),
        sync("a", "b"),
        op("a", "get_path", path=f"{MEMBERS}.produced_by.took_place_at"),
        op("b", "get_path", path=f"{MEMBERS}.produced_by.part.carried_out_by"),
    ],
    {"a": A, "b": B},
)

GIVEN_NAME = AAT + "300404651"
FAMILY_NAME = AAT + "300404652"
PRIMARY_NAME = AAT + "300404670"


def name_part_base(part: int) -> list[dict[str, Any]]:
    """``base`` for the part ``n(part)`` of the person's name ``n(90)``."""
    return [*entry_of(IDENT, 90), {"path": "part", "key": ek("part", n(part))}]


CASES["person-name-parts"] = case(
    "Name parts (issue #199, linked.art Names): the langtext widget lists the parts of a "
    "person's name, each a Name of its own in the name's part, with its text and its type from "
    "vocab:person_name_parts. Client a adds the given name: an empty part (one add_node), then "
    "its text and its type, written inside the part. Meanwhile client b adds the family name in "
    "one add_node. Both parts are kept; the name's own text is untouched.",
    ["R4", "R7", "R12", "R22"],
    actor_record(
        "Person",
        "Elena Iarskaia-Smirnova",
        identified_by=[
            name(90, "Elena Iarskaia-Smirnova", classified_as=[ref(PRIMARY_NAME)]),
        ],
    ),
    [
        op(
            "a",
            "add_node",
            path="part[Name]",
            node={"content": ""},
            mint=[n(10)],
            base=entry_of(IDENT, 90),
        ),
        op("a", "set_scalar", path="content", value="Elena", base=name_part_base(10)),
        op(
            "a",
            "add_reference",
            path="classified_as",
            uri=GIVEN_NAME,
            type="Type",
            base=name_part_base(10),
        ),
        op(
            "b",
            "add_node",
            path="part[Name]",
            node={"content": "Iarskaia-Smirnova", "classified_as": [ref(FAMILY_NAME)]},
            mint=[n(20)],
            base=entry_of(IDENT, 90),
        ),
        sync("a", "b"),
        op("a", "get_path", path="identified_by[Name].part[Name].content"),
        op("b", "get_path", path="identified_by[Name].part[Name].classified_as"),
    ],
    {"a": A, "b": B},
)

PERIOD_TYPE = AAT + "300081446"
EUROPE = "https://example.org/id/place-europe"
NINETEENTH_CENTURY = "https://example.org/id/period-19th-century"


def period_record(**properties: Any) -> dict[str, Any]:
    """A ``Period`` record (``event.json``), named and labelled."""
    title = name(90, "Revolutions of 1848")
    return {
        **record(identified_by=[title], **properties),
        "type": "Period",
        "_label": "Revolutions of 1848",
    }


CASES["period-extent"] = case(
    "The Period profile (issue #208), as the linked.art page on periods, events and activities "
    "models a period: its temporal extent (timespan, as the edtf widget writes it) and its "
    "geographic extent (took_place_at), the larger period it falls within (during) and its type. "
    "Client a dates it and places it; meanwhile client b types it Period and links the 19th "
    "century it falls within.",
    ["R4", "R7", "R21", "R22"],
    period_record(),
    [
        *year_steps("a", "timespan", "1848", [n(10), n(11)]),
        op("a", "add_reference", path="took_place_at", uri=EUROPE, type="Place"),
        op("b", "add_reference", path="classified_as", uri=PERIOD_TYPE, type="Type"),
        op("b", "add_reference", path="during", uri=NINETEENTH_CENTURY, type="Period"),
        sync("a", "b"),
        op("a", "get_path", path="during"),
        op("b", "get_path", path="took_place_at"),
    ],
    {"a": A, "b": B},
)


def main() -> None:
    FIXTURE_DIR.mkdir(exist_ok=True)
    for stem, fixture in CASES.items():
        run_fixture(fixture, record=True)
        ordered = {
            key: fixture[key]
            for key in (
                "description",
                "rules",
                "record_uri",
                "clients",
                "initial",
                "initial_update",
                "initial_state",
                "steps",
                "expected",
                "expected_state",
            )
        }
        text = json.dumps(ordered, indent=2, ensure_ascii=False) + "\n"
        (FIXTURE_DIR / f"{stem}.json").write_text(text, encoding="utf-8")
        print(f"{stem}: {len(fixture['steps'])} steps")


if __name__ == "__main__":
    main()
