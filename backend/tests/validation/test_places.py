"""Every place of the server that recognises a concept, with a local concept that names the AAT
one (contract 1.19c §3 and §7.3; issue #368, 6 of 6).

Each test has two local concepts: one names the AAT address as the server writes it, one with
``https:``. The facts are what the database gives for them, never made up.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.batch.mapping import load_cell_facts
from lae.crdt.projectable import refusal_reason
from lae.curation.clone import clone_content
from lae.db.models import EntityLabel, Record
from lae.labels.refs import reference_ids
from lae.projection import hydrate
from lae.validation import validate
from lae.validation.engine import ReferenceFacts, _job, load_reference_facts, validate_document
from lae.validation.repeats import RULE_REPEATED_CONCEPT
from lae.validation.schema_map import PROVENANCE_SCHEMA, schema_name_for
from lae.validation.vocab_rules import VOCAB_NOT_IN_VALUE_SET, compile_bindings
from lae.vocab.admin import term_usage
from lae.vocab.equivalents import concept_key, load_equivalents, load_same
from lae.vocab.recognised import AAT, PRIMARY_NAME, PROVENANCE_ACTIVITY
from lae.vocab.service import entity_label_facts
from tests.api.conftest import auth_headers, insert_record, new_uri
from tests.auth.conftest import Served
from tests.validation.vocab_bundles import (
    FEMALE,
    GENDER,
    GIVEN_NAME,
    OCCUPATION,
    PAINTER,
    person,
    person_bundle,
    ref,
)
from tests.vocab.conftest import fresh_uri

EDTF = "http://id.loc.gov/datatypes/edtf"
ACCESSION = f"{AAT}300312355"

pytestmark = pytest.mark.integration


def as_https(uri: str) -> str:
    return uri.replace("http:", "https:")


async def copy_of(session: AsyncSession, address: str, *, version: int = 1) -> str:
    """A concept record here whose ``equivalent`` is ``address``; its URI."""
    uri = fresh_uri()
    data = {"id": uri, "type": "Type", "equivalent": [{"id": address, "type": "Type"}]}
    session.add(
        Record(uri=uri, type="Type", version=version, etag="e", data=data, context_version=1)
    )
    await session.flush()
    return uri


async def label(
    session: AsyncSession, uri: str, *, sets: Iterable[str] = (), metatypes: Iterable[str] = ()
) -> None:
    row = await session.get(EntityLabel, uri)
    if row is None:
        row = EntityLabel(uri=uri, type="Type", labels={}, default_label=uri, source="local")
        session.add(row)
    row.vocab_ids, row.metatype_uris = list(sets), list(metatypes)
    await session.flush()


@pytest.fixture(params=["http", "https"])
def written(request: pytest.FixtureRequest) -> Any:
    """How the local concept writes the AAT address."""
    return as_https if request.param == "https" else str


async def codes(
    session: AsyncSession, document: dict[str, Any], *, bundle: Any = None
) -> list[tuple[str, str]]:
    """``(code, path)`` of the findings with the facts the database has."""
    if bundle is None:
        found = await validate(document, session=session, context_version=1)
    else:
        facts = await load_reference_facts(session, reference_ids(document))
        rules = tuple(compile_bindings(bundle))
        facts = ReferenceFacts(
            facts.types,
            facts.deleted,
            facts.metatypes,
            facts.vocab_members,
            rules,
            facts.equivalents,
        )
        # As a pool worker gets them: only what concerns this document.
        job = _job(document, None, facts, 1)
        found = validate_document(job[0], job[1], job[2], context_version=1)
    return [(item.code, item.path) for item in found.items]


def an_object(*names: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": "https://data.test/id/01900000-0000-7000-8000-000000000001",
        "type": "HumanMadeObject",
        "_label": "A thing",
        "identified_by": list(names),
        **more,
    }


def name(*types: str) -> dict[str, Any]:
    return {"type": "Name", "content": "A thing", "classified_as": [ref(uri) for uri in types]}


# -- 4, 5: the schema of a provenance activity, EDTF -----------------------------------------------


async def test_a_provenance_activity_gets_its_schema(
    db_session: AsyncSession, written: Any
) -> None:
    local = await copy_of(db_session, written(PROVENANCE_ACTIVITY))
    record = {"type": "Activity", "classified_as": [ref(local)]}
    known = await load_equivalents(db_session, {local})
    assert schema_name_for(record, known) == PROVENANCE_SCHEMA
    other = await copy_of(db_session, PAINTER)
    known = await load_equivalents(db_session, {other})
    assert schema_name_for({**record, "classified_as": [ref(other)]}, known) != PROVENANCE_SCHEMA


async def test_the_schema_the_browser_asks_for(
    served: Served, db_engine: AsyncEngine, written: Any
) -> None:
    async with AsyncSession(db_engine) as session:
        local = await copy_of(session, written(PROVENANCE_ACTIVITY))
        await session.commit()
    headers = await auth_headers(db_engine, "Viewer")
    path = "/api/profiles/schema/Activity"
    plain = await served.client.get(path, headers=headers)
    asked = await served.client.get(path, params={"classified_as": local}, headers=headers)
    exact = await served.client.get(
        path, params={"classified_as": PROVENANCE_ACTIVITY}, headers=headers
    )
    assert asked.status_code == 200, asked.text
    assert asked.json() == exact.json() != plain.json()


async def test_an_edtf_name_is_checked(db_session: AsyncSession, written: Any) -> None:
    local = await copy_of(db_session, written(EDTF))
    span = {
        "type": "TimeSpan",
        "identified_by": [{"type": "Name", "content": "about 1800", "classified_as": [ref(local)]}],
    }
    document = an_object(name(PRIMARY_NAME), produced_by={"type": "Production", "timespan": span})
    found = await codes(db_session, document)
    assert [path for code, path in found if code.startswith("LAE-RULE")] == [
        "/produced_by/timespan/identified_by/0/content"
    ]


# -- 6: the shapes ---------------------------------------------------------------------------------


async def test_a_local_primary_name_is_one(db_session: AsyncSession, written: Any) -> None:
    local = await copy_of(db_session, written(PRIMARY_NAME))
    other = await copy_of(db_session, written(PAINTER))
    found = dict(await codes(db_session, an_object(name(other))))
    assert "LAE-SHACL-002" in found
    assert await codes(db_session, an_object(name(local))) == []


async def test_two_primary_names_are_seen_under_both_addresses(db_session: AsyncSession) -> None:
    local = await copy_of(db_session, PRIMARY_NAME)
    found = dict(await codes(db_session, an_object(name(local), name(PRIMARY_NAME))))
    assert "LAE-SHACL-003" in found and "LAE-SHACL-002" not in found


# -- 7, 8: Value Sets ------------------------------------------------------------------------------


async def test_a_copy_of_a_member_is_a_member(db_session: AsyncSession, written: Any) -> None:
    pinned = await copy_of(db_session, written(FEMALE))
    part = await copy_of(db_session, written(GIVEN_NAME))
    document = person(ref(pinned, GENDER), parts=[part])
    assert await codes(db_session, document, bundle=person_bundle()) == []


async def test_a_copy_of_what_is_not_a_member_is_not(
    db_session: AsyncSession, written: Any
) -> None:
    """Nor of an excluded one: exclusions are applied when the membership is made, and the copy
    has the metatype by which the set claims it."""
    excluded = f"{AAT}300999001"
    await label(db_session, excluded, metatypes=[GENDER])
    local = await copy_of(db_session, written(excluded))
    assert await codes(db_session, person(ref(local)), bundle=person_bundle()) == [
        (VOCAB_NOT_IN_VALUE_SET, "/classified_as/0")
    ]


async def test_a_set_claims_by_a_copy_of_its_metatype(
    db_session: AsyncSession, written: Any
) -> None:
    metatype = await copy_of(db_session, written(OCCUPATION))
    local = await copy_of(db_session, "https://elsewhere.test/9")
    wanted = [(VOCAB_NOT_IN_VALUE_SET, "/classified_as/0")]
    stated = person(ref(local, metatype))  # inline, in the document
    assert (await codes(db_session, stated, bundle=person_bundle()))[:1] == wanted
    await label(db_session, local, metatypes=[metatype])  # or harvested
    assert await codes(db_session, person(ref(local)), bundle=person_bundle()) == wanted


async def test_membership_by_rule_counts_for_a_copy(
    db_engine: AsyncEngine, registry: Any, written: Any
) -> None:
    """Owner's case (c), with the seed's rules and ``vocabulary_membership``."""
    async with AsyncSession(db_engine) as session:  # rolled back before the registry is emptied
        await label(session, PAINTER, sets=["vocab:occupation"], metatypes=[OCCUPATION])
        local = await copy_of(session, written(PAINTER))
        document = person(ref(local, OCCUPATION))

        async def flagged() -> bool:
            return VOCAB_NOT_IN_VALUE_SET in dict(await codes(session, document))

        assert await flagged()
        await session.execute(
            text("INSERT INTO vocabulary_membership (vocabulary_id, uri) VALUES (:v, :uri)"),
            {"v": "vocab:occupation", "uri": PAINTER},
        )
        assert not await flagged()


# -- 10, 11: the facts of the editor and of an import ----------------------------------------------


async def test_the_facts_are_of_every_address(db_session: AsyncSession, written: Any) -> None:
    metatype = await copy_of(db_session, written(OCCUPATION))
    await label(db_session, PAINTER, sets=["vocab:occupation"], metatypes=[OCCUPATION])
    local = await copy_of(db_session, written(PAINTER))
    await label(db_session, local, sets=["vocab:own"], metatypes=[metatype])
    (found,) = await entity_label_facts(db_session, [local], ["en"])
    assert found.vocab_ids == ["vocab:occupation", "vocab:own"]
    assert {OCCUPATION, metatype} <= set(found.metatype_uris)
    assert found.equivalents == [written(PAINTER)]
    # The AAT concept's own answer does not take in its copies: one direction.
    (listed,) = await entity_label_facts(db_session, [PAINTER], ["en"])
    assert (listed.vocab_ids, listed.equivalents) == (["vocab:occupation"], [])


async def test_an_import_replaces_the_copies_of_a_sets_terms(
    db_session: AsyncSession, written: Any
) -> None:
    await label(db_session, PAINTER, sets=["vocab:occupation"])
    local = await copy_of(db_session, written(PAINTER))
    facts = await load_cell_facts(
        db_session, (), (), base_uri="https://data.test", current_ids={local}
    )
    assert facts.current.vocab_ids_of(ref(local)) == {"vocab:occupation"}
    # What a reference states itself counts too.
    stated = {**ref("https://elsewhere.test/7"), "equivalent": [ref(PAINTER)]}
    assert facts.current.vocab_ids_of(stated) == {"vocab:occupation"}


# -- 12: clones ------------------------------------------------------------------------------------


async def test_a_clone_loses_a_locally_typed_accession_number(
    db_session: AsyncSession, written: Any
) -> None:
    local = await copy_of(db_session, written(ACCESSION))
    kept = await copy_of(db_session, written(PAINTER))
    number = {"type": "Identifier", "content": "1961.18"}
    data = an_object(
        {**number, "classified_as": [ref(local)]}, {**number, "classified_as": [ref(kept)]}
    )
    known = await load_equivalents(db_session, {local, kept})
    cloned = clone_content(data, data["id"], {ACCESSION}, known, lambda: "urn:new")
    assert [entry["classified_as"][0]["id"] for entry in cloned["identified_by"]] == [kept]


@pytest.mark.usefixtures("registry")
async def test_a_clone_through_the_api(served: Served, db_engine: AsyncEngine) -> None:
    async with AsyncSession(db_engine) as session:
        local = await copy_of(session, as_https(ACCESSION))
        await session.commit()
    number = {"type": "Identifier", "content": "1961.18", "classified_as": [ref(local)]}
    source = await insert_record(db_engine, an_object(name(), number) | {"id": new_uri()})
    headers = await auth_headers(db_engine, "Collaborator", "edit_draft")
    response = await served.client.post(f"/api/records/{source.id}/clone", headers=headers)
    assert response.status_code == 201, response.text
    async with AsyncSession(db_engine) as session:
        found = select(Record.data).where(Record.uri == response.json()["uri"])
        data = (await session.execute(found)).scalar_one()
    assert [entry["type"] for entry in data["identified_by"]] == ["Name"]


# -- #371: only published data ---------------------------------------------------------------------


async def test_an_unpublished_concept_stands_for_nothing_yet(db_session: AsyncSession) -> None:
    draft = await copy_of(db_session, PRIMARY_NAME, version=0)
    assert await load_equivalents(db_session, {draft}) == {}
    assert await load_same(db_session, {draft, PRIMARY_NAME}) == {}
    repeated = an_object(name(PRIMARY_NAME, draft))
    assert RULE_REPEATED_CONCEPT not in dict(await codes(db_session, repeated))
    assert "LAE-SHACL-002" in dict(await codes(db_session, an_object(name(draft))))

    published = await copy_of(db_session, PRIMARY_NAME)
    repeated = an_object(name(PRIMARY_NAME, published))
    assert RULE_REPEATED_CONCEPT in dict(await codes(db_session, repeated))


async def test_the_same_concept_is_a_symmetric_relation(db_session: AsyncSession) -> None:
    """Each address finds the other, in whatever way they are the same (#371); an answer has the
    spelling its record has."""
    first = await copy_of(db_session, PRIMARY_NAME)
    second = await copy_of(db_session, as_https(PRIMARY_NAME))
    third = await copy_of(db_session, first)
    group = [PRIMARY_NAME, first, second, third]
    same = await load_same(db_session, group)
    keys = {one: {concept_key(other) for other in same[one]} for one in group}
    for one in group:
        for other in group:
            if one != other:
                assert (concept_key(other) in keys[one]) == (concept_key(one) in keys[other])
    assert {first, second} <= same[PRIMARY_NAME]
    assert third in same[first]
    assert third not in same[PRIMARY_NAME]  # one step, no chains


# -- the places that do not resolve ----------------------------------------------------------------


async def test_what_is_stored_and_offered_stays_as_stated(db_session: AsyncSession) -> None:
    """Rows 28 and 31: neither the validation nor the facts write to ``entity_labels``."""
    await label(db_session, PAINTER, sets=["vocab:occupation"], metatypes=[OCCUPATION])
    local = await copy_of(db_session, PAINTER)
    await label(db_session, local)
    await codes(db_session, person(ref(local)), bundle=person_bundle())
    await entity_label_facts(db_session, [local], ["en"])
    db_session.expire_all()
    row = await db_session.get(EntityLabel, local)
    assert row is not None and (row.vocab_ids, row.metatype_uris) == ([], [])


@pytest.mark.usefixtures("registry")
async def test_the_usage_of_a_term_is_of_its_own_address(db_session: AsyncSession) -> None:
    """Row 30: the uses of a local copy are not added to the term it names."""
    local = await copy_of(db_session, FEMALE)
    for uri, uses in ((FEMALE, 12), (local, 5)):
        row = await db_session.get(EntityLabel, uri)
        if row is None:
            row = EntityLabel(uri=uri, type="Type", labels={}, default_label=uri, source="local")
            db_session.add(row)
        row.usage_count = uses
    await db_session.flush()
    usage = {term.uri: term.count for term in await term_usage(db_session, "vocab:gender", None)}
    assert usage[FEMALE] == 12
    assert local not in usage


async def test_a_room_update_looks_up_no_concept(db_session: AsyncSession, written: Any) -> None:
    """Row 38: a draft whose only name is typed by a local Primary Name can be projected, as one
    typed by AAT's; ``refusal_reason`` has no session and passes ``NOTHING_KNOWN``."""
    local = await copy_of(db_session, written(PRIMARY_NAME))
    for typed in (local, PRIMARY_NAME):
        assert refusal_reason(hydrate(an_object(name(typed))), "en") is None
