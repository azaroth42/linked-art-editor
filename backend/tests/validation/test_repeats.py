"""The same concept twice in one list, ``LAE-RULE-006`` (issue #359, ADR-0079)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from lae.db.models import EntityLabel, Record, RecordAlias
from lae.validation import validate, validate_document
from lae.validation.engine import ReferenceFacts, load_reference_facts
from lae.validation.repeats import RULE_REPEATED_CONCEPT, repeated_concepts
from lae.vocab.equivalents import load_equivalents, with_stated_equivalents
from lae.vocab.service import entity_label_facts

AAT = "http://vocab.getty.edu/aat/"
PREFERRED = f"{AAT}300404670"
FORMER = f"{AAT}300417193"
WIKIDATA = "http://www.wikidata.org/entity/Q115778090"
LOCAL = "https://lae.test/id/01a2a3e7-fb04-75fb-8ff6-b44cf2ebd645"
LOCAL_2 = "https://lae.test/id/01a2a3e7-fb04-75fb-8ff6-b44cf2ebd646"
OLD = "https://lux.test/data/concept/f7ef5bb4"
RECORD = "https://lae.test/id/01a2a3e7-fb04-75fb-8ff6-000000000001"


def concept(uri: str, **more: Any) -> dict[str, Any]:
    return {"id": uri, "type": "Type", **more}


def titled(*types: dict[str, Any], **more: Any) -> dict[str, Any]:
    """An object whose one name has ``types``."""
    return {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": RECORD,
        "type": "HumanMadeObject",
        "_label": "Untitled",
        "identified_by": [{"type": "Name", "content": "Untitled", "classified_as": list(types)}],
        **more,
    }


def found(
    document: dict[str, Any], equivalents: dict[str, frozenset[str]] | None = None
) -> list[tuple[str, str, str]]:
    items = list(repeated_concepts(document, equivalents or {}))
    assert all((i.code, i.severity) == (RULE_REPEATED_CONCEPT, "warning") for i in items)
    return [(i.path, i.params["uri"], i.params["first"]) for i in items]


SECOND = "/identified_by/0/classified_as/1"
KNOWN = {LOCAL: frozenset({PREFERRED, WIKIDATA})}


def test_the_same_uri() -> None:
    document = titled(concept(PREFERRED), concept(PREFERRED))
    assert found(document) == [(SECOND, PREFERRED, PREFERRED)]


def test_a_local_concept_and_the_one_it_is_a_copy_of_in_either_order() -> None:
    copy_first = titled(concept(LOCAL), concept(PREFERRED))
    assert found(copy_first, KNOWN) == [(SECOND, PREFERRED, LOCAL)]
    copy_last = titled(concept(PREFERRED), concept(LOCAL))
    assert found(copy_last, KNOWN) == [(SECOND, LOCAL, PREFERRED)]


def test_two_local_concepts_that_share_an_equivalent() -> None:
    known = {**KNOWN, LOCAL_2: frozenset({WIKIDATA})}
    assert found(titled(concept(LOCAL), concept(LOCAL_2)), known) == [(SECOND, LOCAL_2, LOCAL)]


def test_unrelated_concepts_are_fine() -> None:
    known = {**KNOWN, LOCAL_2: frozenset({FORMER})}
    assert found(titled(concept(LOCAL), concept(FORMER)), KNOWN) == []
    assert found(titled(concept(LOCAL), concept(LOCAL_2)), known) == []
    # Nothing is known of the local concept: nothing can be said.
    assert found(titled(concept(LOCAL), concept(PREFERRED))) == []


def test_equivalents_a_reference_states_itself_count() -> None:
    stated = concept(LOCAL, equivalent=[concept(PREFERRED)])
    assert found(titled(stated, concept(PREFERRED))) == [(SECOND, PREFERRED, LOCAL)]
    single = concept(LOCAL, equivalent=concept(PREFERRED))
    assert found(titled(concept(PREFERRED), single)) == [(SECOND, LOCAL, PREFERRED)]


def test_http_and_https_are_one_address() -> None:
    secure = PREFERRED.replace("http:", "https:")
    assert found(titled(concept(PREFERRED), concept(secure))) == [(SECOND, secure, PREFERRED)]
    assert found(titled(concept(LOCAL), concept(secure)), KNOWN) == [(SECOND, secure, LOCAL)]


def test_the_relation_is_not_followed_through_a_third() -> None:
    known = {LOCAL: frozenset({PREFERRED, FORMER})}
    third = "/identified_by/0/classified_as/2"
    document = titled(concept(PREFERRED), concept(FORMER), concept(LOCAL))
    assert found(document, known) == [(third, LOCAL, PREFERRED)]


def test_each_repeat_is_reported_once_against_the_first() -> None:
    document = titled(*[concept(PREFERRED)] * 3)
    assert found(document) == [
        (SECOND, PREFERRED, PREFERRED),
        ("/identified_by/0/classified_as/2", PREFERRED, PREFERRED),
    ]


@pytest.mark.parametrize("name", ["classified_as", "made_of", "technique", "language"])
def test_the_lists_of_concepts_at_any_depth(name: str) -> None:
    twice = [concept(PREFERRED), concept(PREFERRED)]
    document = {"type": "HumanMadeObject", name: twice, "part": [{"type": "X", name: twice}]}
    assert [path for path, *_ in found(document)] == [f"/{name}/1", f"/part/0/{name}/1"]


def test_other_lists_and_separate_lists_may_repeat() -> None:
    twice = [concept(LOCAL), concept(PREFERRED)]
    document = titled(
        concept(LOCAL),
        classified_as=[concept(PREFERRED)],
        equivalent=twice,
        broader=twice,
        referred_to_by=[{"type": "LinguisticObject", "classified_as": [concept(PREFERRED)]}] * 2,
    )
    assert found(document, KNOWN) == []


def test_the_types_stated_of_a_referenced_concept_are_not_the_records() -> None:
    typed = concept(FORMER, classified_as=[concept(PREFERRED), concept(PREFERRED)])
    assert found(titled(typed)) == []


def test_values_that_are_no_references_are_passed_over() -> None:
    document = titled(concept(PREFERRED))
    document["classified_as"] = ["x", {"type": "Type"}, {"type": "Type"}, None]
    document["made_of"] = concept(PREFERRED)
    assert found(document) == []


def test_it_is_a_warning_of_the_pipeline_and_does_not_block() -> None:
    facts = ReferenceFacts(equivalents=KNOWN)
    result = validate_document(titled(concept(LOCAL), concept(PREFERRED)), facts=facts)
    assert result.ok
    (item,) = [i for i in result.items if i.code == RULE_REPEATED_CONCEPT]
    assert item.path == SECOND
    assert item.params == {"uri": PREFERRED, "first": LOCAL, "property": "classified_as"}
    assert PREFERRED in item.message_en and LOCAL in item.message_en


def test_a_bundled_concept_counts_as_its_draft_has_it() -> None:
    draft = concept(LOCAL, equivalent=[concept(FORMER), {"type": "Type"}, "x"])
    person = {"id": RECORD, "type": "Person", "equivalent": [concept(FORMER)]}
    assert with_stated_equivalents(KNOWN, [draft, person, None]) == {LOCAL: frozenset({FORMER})}


# --- the lookup ---------------------------------------------------------------------------------


async def put(
    session: AsyncSession, uri: str, equivalents: list[Any], kind: str = "Type"
) -> Record:
    data = {"id": uri, "type": kind, "equivalent": equivalents}
    record = Record(uri=uri, type=kind, version=1, etag="e", data=data, context_version=1)
    session.add(record)
    await session.flush()
    return record


async def test_equivalents_come_from_the_concepts_record(db_session: AsyncSession) -> None:
    record = await put(db_session, LOCAL, [concept(PREFERRED), concept(WIKIDATA), "x", {}])
    db_session.add(RecordAlias(alias_uri=OLD, record_id=record.id, source="bootstrap"))
    await put(db_session, LOCAL_2, [])
    person = "https://lae.test/id/01a2a3e7-fb04-75fb-8ff6-b44cf2ebd647"
    await put(db_session, person, [concept(PREFERRED)], "Person")
    await db_session.flush()
    asked = {LOCAL, LOCAL_2, OLD, PREFERRED, person}
    known = frozenset({PREFERRED, WIKIDATA})
    assert await load_equivalents(db_session, asked) == {LOCAL: known, OLD: known | {LOCAL}}
    assert await load_equivalents(db_session, set()) == {}


async def test_validate_finds_the_local_copy(db_session: AsyncSession) -> None:
    await put(db_session, LOCAL, [concept(PREFERRED)])
    facts = await load_reference_facts(db_session, {LOCAL, PREFERRED})
    assert facts.equivalents == {LOCAL: frozenset({PREFERRED})}
    result = await validate(titled(concept(LOCAL), concept(PREFERRED)), None, db_session)
    assert [i.path for i in result.items if i.code == RULE_REPEATED_CONCEPT] == [SECOND]


async def test_the_editor_is_told_the_equivalents(db_session: AsyncSession) -> None:
    await put(db_session, LOCAL, [concept(WIKIDATA), concept(PREFERRED)])
    for uri in (LOCAL, PREFERRED):
        db_session.add(EntityLabel(uri=uri, type="Type", default_label="preferred terms"))
    await db_session.flush()
    facts = await entity_label_facts(db_session, [LOCAL, PREFERRED], ["en"])
    assert {fact.uri: fact.equivalents for fact in facts} == {
        LOCAL: [PREFERRED, WIKIDATA],
        PREFERRED: [],
    }
