"""``GET /api/entities/card`` (ADR-0077): what the editor's reference card shows of an entity."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.api.entities import (
    MAX_DESCRIPTION,
    MAX_TEXT,
    MAX_URI,
    description_of,
    equivalents_of,
    thumbnail_of,
)
from lae.db.models import Record, RecordAlias, RecordStatus
from lae.labels.extract import labels_from_record
from lae.vocab.equivalents import NOTHING_KNOWN
from lae.vocab.recognised import recognised_in
from tests.api.conftest import AAT, CONTEXT_URL, auth_headers, id_of, insert_record, new_uri
from tests.auth.conftest import Served
from tests.autocomplete.support import set_state
from tests.search.conftest import put_label, word

CARD = "/api/entities/card"
DESCRIPTION = {"id": f"{AAT}300435416", "type": "Type"}
ENGLISH = {"id": f"{AAT}300388277", "type": "Language"}
FRENCH = {"id": f"{AAT}300388306", "type": "Language"}


@pytest.fixture
async def viewer(db_engine: AsyncEngine) -> dict[str, str]:
    return await auth_headers(db_engine, "Viewer")


async def card(served: Served, headers: dict[str, str], uri: str, **more: str) -> dict[str, Any]:
    response = await served.client.get(CARD, params={"uri": uri}, headers={**headers, **more})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def statement(content: str, *types: dict[str, Any], language: dict[str, Any] = ENGLISH) -> dict:
    return {
        "type": "LinguisticObject",
        "content": content,
        "classified_as": list(types),
        "language": [language],
    }


async def person(engine: AsyncEngine, **more: Any) -> str:
    uri = new_uri()
    data = {
        "@context": CONTEXT_URL,
        "id": uri,
        "type": "Person",
        "_label": "Rembrandt",
        **more,
    }
    await insert_record(engine, data)
    await put_label(
        engine,
        uri,
        "Person",
        "Rembrandt",
        labels={"en": "Rembrandt", "fr": "Rembrandt (peintre)"},
        born="1606",
        died="1669",
    )
    return uri


async def test_it_needs_a_signed_in_user(served: Served) -> None:
    response = await served.client.get(CARD, params={"uri": "https://example.org/1"})
    assert response.status_code == 401
    assert response.json()["code"] == "LAE-AUTH-002"


@pytest.mark.parametrize("uri", ["", "x" * (MAX_URI + 1), "https://example.org/\x00"])
async def test_an_address_that_cannot_be_one_is_refused(
    served: Served, viewer: dict[str, str], uri: str
) -> None:
    response = await served.client.get(CARD, params={"uri": uri}, headers=viewer)
    assert response.status_code == 422


async def test_a_record_here(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    artist = f"https://example.org/{uuid7()}"
    await put_label(db_engine, artist, "Type", "artists", labels={"en": "artists", "fr": "artiste"})
    uri = await person(
        db_engine,
        classified_as=[
            {"id": artist, "type": "Type"},
            {"id": "https://example.org/unnamed", "type": "Type"},
        ],
        identified_by=[
            {"type": "Name", "content": "Rembrandt", "language": [ENGLISH]},
            {"type": "Name", "content": "Rembrandt (peintre)", "language": [FRENCH]},
            {
                "type": "Identifier",
                "content": "500011051",
                "classified_as": [{"id": "https://x.test/1", "type": "Type", "_label": "ULAN ID"}],
            },
            *({"type": "Identifier", "content": f"id-{n}"} for n in range(5)),
        ],
        referred_to_by=[
            statement("Gift of a friend"),
            statement("Peintre.", DESCRIPTION, language=FRENCH),
            statement("Painter.", DESCRIPTION),
        ],
    )
    found = await card(served, viewer, uri)
    assert found == {
        "uri": uri,
        "kind": "record",
        "type": "Person",
        "label": "Rembrandt",
        "context": "1606–1669",
        "source": "local",
        "record_id": str(id_of(uri)),
        "classifications": [
            {"uri": artist, "label": "artists"},
            {"uri": "https://example.org/unnamed", "label": None},
        ],
        "identifiers": [
            {"content": "500011051", "type": {"uri": "https://x.test/1", "label": "ULAN ID"}},
            {"content": "id-0", "type": None},
            {"content": "id-1", "type": None},
        ],
        "equivalents": [],
        "description": "Painter.",
        "image": None,
    }
    french = await card(served, viewer, uri, **{"Accept-Language": "fr"})
    assert french["label"] == "Rembrandt (peintre)"
    assert french["classifications"][0]["label"] == "artiste"
    assert french["description"] == "Peintre."


async def test_a_sidecar_entity(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    parent, uri = (f"http://vocab.getty.edu/tgn/{uuid7().int}" for _ in range(2))
    await put_label(db_engine, parent, "Place", "Tishomingo", source="tgn")
    await put_label(db_engine, uri, "Place", "Scruggs Branch", source="tgn", parents={parent: None})
    found = await card(served, viewer, uri)
    assert (found["kind"], found["source"], found["record_id"]) == ("authority", "tgn", None)
    assert (found["label"], found["context"]) == ("Scruggs Branch", "Tishomingo")


async def test_an_address_nothing_here_knows(served: Served, viewer: dict[str, str]) -> None:
    uri = "https://lux.example.org/data/concept/1"
    found = await card(served, viewer, uri)
    assert (found["uri"], found["kind"], found["label"]) == (uri, "unknown", None)


async def test_a_record_never_published_and_a_deleted_one(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    draft, deleted = new_uri(), new_uri()
    async with AsyncSession(db_engine) as session:
        for uri, version, status in (
            (draft, 0, RecordStatus.ACTIVE),
            (deleted, 2, RecordStatus.DELETED),
        ):
            data = {"id": uri, "type": "Type", "_label": "Memory"}
            session.add(
                Record(
                    id=id_of(uri),
                    uri=uri,
                    type="Type",
                    version=version,
                    status=status,
                    etag="x",
                    data=data,
                    context_version=1,
                )
            )
        await session.commit()
    found = await card(served, viewer, draft)
    assert (found["kind"], found["label"]) == ("draft", "Memory")
    gone = await card(served, viewer, deleted)
    assert (gone["kind"], gone["label"], gone["record_id"]) == ("deleted", None, None)


async def test_an_earlier_address_answers_with_the_record(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    survivor = await person(db_engine)
    chain = [survivor]
    async with AsyncSession(db_engine) as session:
        for _ in range(2):  # merged into one that was itself merged later
            uri = new_uri()
            session.add(
                Record(
                    id=id_of(uri),
                    uri=uri,
                    type="Person",
                    version=1,
                    status=RecordStatus.MERGED,
                    merged_into=id_of(chain[-1]),
                    etag="x",
                    data={"id": uri, "type": "Person"},
                    context_version=1,
                )
            )
            chain.append(uri)
        alias = f"https://lux.example.org/{uuid7()}"
        await session.flush()
        session.add(RecordAlias(alias_uri=alias, record_id=id_of(survivor), source="bootstrap"))
        await session.commit()
    for uri in (alias, chain[-1]):
        found = await card(served, viewer, uri)
        assert (found["uri"], found["kind"], found["label"]) == (survivor, "record", "Rembrandt")


async def test_everything_is_cut_and_read_in_a_few_statements(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    uri = await person(
        db_engine,
        classified_as=[{"id": f"https://example.org/{n}", "type": "Type"} for n in range(50)],
        identified_by=[{"type": "Identifier", "content": "9" * 5000}] * 50,
        referred_to_by=[statement("long words " * 5000, DESCRIPTION)],
    )
    found = await card(served, viewer, uri)
    assert len(found["classifications"]) == 6
    assert [len(entry["content"]) for entry in found["identifiers"]] == [MAX_TEXT] * 3
    assert len(found["description"]) <= MAX_DESCRIPTION
    assert found["description"].endswith("words…")


async def test_internal_addresses_are_not_given_out(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    uri = await person(db_engine, classified_as=[{"type": "Type", "_label": "a made-up type"}])
    found = await card(served, viewer, uri)
    assert found["classifications"] == [{"uri": None, "label": "a made-up type"}]


def test_only_a_description_is_a_description() -> None:
    credit = statement("Gift of a friend")
    assert description_of([credit], ["en"], NOTHING_KNOWN) is None
    assert description_of("not a list", ["en"], NOTHING_KNOWN) is None
    lux_type = {"id": "https://data.test/id/1", "equivalent": [DESCRIPTION]}
    statements = [credit, statement("A cup.", lux_type)]
    assert description_of(statements, ["en"], NOTHING_KNOWN) == "A cup."
    german = {"type": "Language", "notation": "de"}
    only_german = [statement("Eine Schale.", DESCRIPTION, language=german)]
    assert description_of(only_german, ["en"], NOTHING_KNOWN) == "Eine Schale."


async def test_a_description_is_one_by_what_its_type_stands_for(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    """§3, place 3: by any spelling of the address, or a concept record here; in the order."""
    local = new_uri()
    stated = {"id": f"https://vocab.getty.edu/aat/{DESCRIPTION['id'][-9:]}", "type": "Type"}
    data = {"@context": CONTEXT_URL, "id": local, "type": "Type", "equivalent": [stated]}
    await insert_record(db_engine, data)
    texts = [
        statement("A cup.", {"id": local, "type": "Type"}),
        statement("Une coupe.", stated, language=FRENCH),
        {"type": "LinguisticObject", "content": "Kylix", "classified_as": [DESCRIPTION]},
    ]
    uri = await person(db_engine, referred_to_by=texts)
    for asked, shown in (("en", "A cup."), ("fr", "Une coupe."), ("de", "Kylix")):
        found = await card(served, viewer, uri, **{"Accept-Language": asked})
        assert found["description"] == shown


def test_an_image_is_a_thumbnail_of_a_iiif_service_or_none() -> None:
    def shown(address: str, **more: Any) -> list[dict[str, Any]]:
        image = {"type": "DigitalObject", "access_point": [{"id": address}], **more}
        return [{"type": "VisualItem", "digitally_shown_by": [image]}]

    full = "https://iiif.test/image/kylix/full/max/0/default.jpg"
    small = "https://iiif.test/image/kylix/full/200,/0/default.jpg"
    assert thumbnail_of(shown(full)) == small
    assert thumbnail_of(shown("https://files.test/huge.tif")) is None
    assert thumbnail_of(shown("javascript:alert(1)")) is None
    assert thumbnail_of([]) is None


async def test_it_reads_labels_in_two_statements(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    """The entity, and the labels of what it names; whatever else runs is authentication."""
    uri = await person(db_engine, classified_as=[{"id": "https://example.org/1", "type": "Type"}])
    statements: list[str] = []
    app_engine = served.app.state.engine.sync_engine

    def record(_c: Any, _cur: Any, sql: str, *_: Any) -> None:
        statements.append(sql)

    event.listen(app_engine, "before_cursor_execute", record)
    try:
        await card(served, viewer, uri)
    finally:
        event.remove(app_engine, "before_cursor_execute", record)
    assert len([sql for sql in statements if "entity_labels" in sql]) == 2


def name(content: str, language: str | None = None, *, primary: bool = False) -> dict[str, Any]:
    """A Name as a loaded record has it: its language and type are records here, and only their
    ``equivalent`` is a term of the AAT."""
    node: dict[str, Any] = {"type": "Name", "content": content}
    if language is not None:
        given = {"id": f"{AAT}{language}", "type": "Language"}
        node["language"] = [{"id": new_uri(), "type": "Language", "equivalent": [given]}]
    if primary:
        given = {"id": f"{AAT}300404670", "type": "Type"}
        node["classified_as"] = [{"id": new_uri(), "type": "Type", "equivalent": [given]}]
    return node


FR, EN, DE = "300388306", "300388277", "300388344"
NAMES = [
    name("Wissen", DE, primary=True),
    name("Knowing", EN),
    name("Knowledge", EN, primary=True),
    name("Savoir", FR, primary=True),
    name("1234", primary=True),
]


async def named_concept(engine: AsyncEngine, names: list[dict[str, Any]]) -> str:
    """A published concept with the label row that publishing writes for it."""
    uri = new_uri()
    data = {"@context": CONTEXT_URL, "id": uri, "type": "Type", "identified_by": names}
    await insert_record(engine, data)
    await label_as_published(engine, data)
    return uri


async def label_as_published(
    engine: AsyncEngine, data: dict[str, Any], *, parents: dict[str, str | None] | None = None
) -> None:
    async with AsyncSession(engine) as session:
        labels, default = labels_from_record(data, "en", await recognised_in(session))
    await put_label(engine, data["id"], data["type"], default, labels=labels, parents=parents)


@pytest.mark.parametrize(
    ("asked", "without", "label"),
    [
        ("fr", (), "Savoir"),
        ("fr-CA", (), "Savoir"),
        ("fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7", ("Savoir",), "1234"),
        ("fr", ("Savoir", "1234"), "Knowledge"),
        ("fr", ("Savoir", "1234", "Knowing", "Knowledge"), "Wissen"),
        ("en-GB", (), "Knowledge"),
        ("en", ("Knowing", "Knowledge"), "1234"),
    ],
)
async def test_names_are_in_the_users_language(
    served: Served,
    db_engine: AsyncEngine,
    viewer: dict[str, str],
    asked: str,
    without: tuple[str, ...],
    label: str,
) -> None:
    """The user's language, no language, English, anything: for the name, the types, the kind of
    an identifier and the parent."""
    names = [entry for entry in NAMES if entry["content"] not in without]
    concept = await named_concept(db_engine, names)
    reference = {"id": concept, "type": "Type"}
    uri = new_uri()
    identifier = {"type": "Identifier", "content": "1", "classified_as": [reference]}
    data = {
        "@context": CONTEXT_URL,
        "id": uri,
        "type": "Type",
        "classified_as": [reference],
        "identified_by": [*names, identifier],
    }
    await insert_record(db_engine, data)
    await label_as_published(db_engine, data, parents={concept: None})
    found = await card(served, viewer, uri, **{"Accept-Language": asked})
    assert found["label"] == label
    assert found["classifications"][0]["label"] == label
    assert found["identifiers"][0]["type"]["label"] == label
    assert found["context"] == label


@pytest.mark.parametrize("asked", ["en", "en-GB,en;q=0.9", "fr-FR,fr;q=0.9,en;q=0.8", "de", "ja"])
async def test_the_card_and_the_lists_give_one_name(
    served: Served, db_engine: AsyncEngine, db_url: str, viewer: dict[str, str], asked: str
) -> None:
    """Issue #368: the card had an order of its own, and a tenth of the names differed."""
    await set_state(db_url)
    key = word()
    shapes = [
        [name(f"{key} heading", primary=True), name(f"{key} English", EN, primary=True)],
        [name(f"{key} English", EN, primary=True), name(f"{key} français", FR)],
        [name(f"{key} Deutsch", DE), name(f"{key} français", FR)],
        [name(f"{key} heading"), name(f"{key} English", EN), name(f"{key} français", FR)],
    ]
    uris = [await named_concept(db_engine, names) for names in shapes]
    headers = {**viewer, "Accept-Language": asked}
    cards = {uri: (await card(served, headers, uri))["label"] for uri in uris}
    typed = await served.client.get(
        "/api/search/autocomplete", params={"q": key, "types": "Type"}, headers=headers
    )
    assert {hit["id"]: hit["label"] for hit in typed.json()} == cards
    # References in a record, as its form and the grid read them.
    uri = await person(db_engine, classified_as=[{"id": uri, "type": "Type"} for uri in uris])
    record = await served.client.get(f"/api/records/{id_of(uri)}", headers=headers)
    assert {node["id"]: node["_label"] for node in record.json()["classified_as"]} == cards


async def test_a_primary_name_is_shown_before_one_in_the_users_language(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    uri = await named_concept(db_engine, [name("Savoir", FR), name("Knowledge", EN, primary=True)])
    for asked in ("fr", "en", "ja"):
        found = await card(served, viewer, uri, **{"Accept-Language": asked})
        assert found["label"] == "Knowledge"


async def test_a_language_and_a_type_that_only_a_record_here_explains(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    french, primary = new_uri(), new_uri()
    for uri, address in ((french, FR), (primary, "300404670")):
        named = {"id": f"https://vocab.getty.edu/aat/{address}", "type": "Type"}
        data = {"@context": CONTEXT_URL, "id": uri, "type": "Type", "equivalent": [named]}
        await insert_record(db_engine, data)
    told = {
        "type": "Name",
        "content": "Savoir",
        "classified_as": [{"id": primary, "type": "Type"}],
        "language": [{"id": french, "type": "Language"}],
    }
    names = [name("Connaissance", FR), told, name("Knowledge", EN, primary=True)]
    uri = await named_concept(db_engine, names)
    found = await card(served, viewer, uri, **{"Accept-Language": "fr"})
    assert found["label"] == "Savoir"


@pytest.mark.parametrize(
    ("asked", "label"), [("en", "colour"), ("en-US", "color"), ("fr", "x"), ("nl-BE", "kleur")]
)
async def test_regional_names_of_a_sidecar_entity(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str], asked: str, label: str
) -> None:
    uri = f"{AAT}{uuid7().int}"
    labels = {"en-GB": "colour", "en-US": "color", "nl": "kleur", "und": "x"}
    await put_label(db_engine, uri, "Type", "colour", labels=labels, source="aat")
    assert (await card(served, viewer, uri, **{"Accept-Language": asked}))["label"] == label


GETTY, LOC = "vocab.getty.edu", "id.loc.gov/authorities"


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_equivalents_are_the_records_of_five_authorities(scheme: str) -> None:
    found = equivalents_of(
        f"{scheme}://{rest}"
        for rest in (
            f"{LOC}/names/n79021164",
            f"{LOC}/subjects/sh85027742",
            f"{GETTY}/tgn/7011781",
            f"{GETTY}/ulan/500011051",
            f"{GETTY}/aat/300404671",
            f"{GETTY}/aat/300404670",
        )
    )
    assert [(e.authority, e.identifier) for e in found] == [
        ("aat", "300404670"),
        ("aat", "300404671"),
        ("ulan", "500011051"),
        ("tgn", "7011781"),
        ("lcsh", "sh85027742"),
        ("lcnaf", "n79021164"),
    ]
    assert found[0].uri == f"{scheme}://{GETTY}/aat/300404670"


def test_nothing_else_is_an_equivalent() -> None:
    assert (
        equivalents_of(
            [
                "http://www.wikidata.org/entity/Q1",
                f"javascript://{GETTY}/aat/300404670",
                f"javascript:alert(1)//http://{GETTY}/aat/300404670",
                f"http://{GETTY}.example.org/aat/300404670",
                f"http://example.org/http://{GETTY}/aat/300404670",
                f"http://{GETTY}/aat/300404670\n",
                f'http://{GETTY}/aat/1"onclick="x',
                f"http://{GETTY}/aat/",
                f"http://{GETTY}/page/aat/300404670",
                "http://id.loc.gov/authorities/genreForms/gf2014026879",
                "http://id.loc.gov/vocabulary/languages/eng",
                None,
                {"id": "x"},
            ]
        )
        == []
    )
    both = [f"{scheme}://{GETTY}/aat/1" for scheme in ("https", "http")]
    assert [e.uri for e in equivalents_of(both)] == both[:1]


async def test_a_card_gives_the_equivalents(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    ulan, lcnaf = f"http://{GETTY}/ulan/500011051", f"http://{LOC}/names/n79021164"
    others = ["https://www.wikidata.org/entity/Q5598", "javascript:alert(1)"]
    uri = await person(
        db_engine,
        equivalent=[{"id": one, "type": "Person"} for one in (*others, lcnaf, *others, ulan)],
    )
    found = await card(served, viewer, uri)
    assert found["equivalents"] == [
        {"authority": "ulan", "identifier": "500011051", "uri": ulan},
        {"authority": "lcnaf", "identifier": "n79021164", "uri": lcnaf},
    ]


async def test_a_term_of_an_authority_is_its_own_equivalent(
    served: Served, db_engine: AsyncEngine, viewer: dict[str, str]
) -> None:
    known, unknown = (f"{AAT}{uuid7().int % 10**18}" for _ in range(2))
    await put_label(db_engine, known, "Type", "bone", source="aat")
    for uri, kind in ((known, "authority"), (unknown, "unknown")):
        found = await card(served, viewer, uri)
        assert found["kind"] == kind
        assert [entry["uri"] for entry in found["equivalents"]] == [uri]
