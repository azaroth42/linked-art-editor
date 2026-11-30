"""Value Set enforcement (Phase 2 Step 2.2): ``lae.validation.vocab_rules`` and its wiring.

Verify: a ``Person`` with a ``classified_as`` outside ``vocab:gender`` that the set claims fails
with ``violation`` when the binding is strict and ``warning`` when it is extensible; publishing
such a draft through ``POST /api/records/{id}/publish`` returns 422 with the diagnostic code.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.publish import errors
from lae.validation import validate, validate_document
from lae.validation.engine import ReferenceFacts, load_reference_facts
from lae.validation.vocab_rules import (
    VOCAB_NOT_IN_VALUE_SET,
    Rule,
    compile_bindings,
    current_rules,
    validate_vocab,
)
from lae.vocab.loader import ImportSummary
from lae.vocab.membership import refresh_membership
from lae.vocab.service import VocabBundle
from tests.api.conftest import Network
from tests.auth.conftest import Served
from tests.publish.conftest import caller, new_draft, publish
from tests.validation.vocab_bundles import (
    FAMILY_NAME,
    FEMALE,
    GENDER,
    GIVEN_NAME,
    MALE,
    NATIONALITY,
    OCCUPATION,
    PAINTER,
    UNKNOWN,
    binding,
    enumerated_set,
    person,
    person_bundle,
    ref,
    rule_set,
)
from tests.vocab.conftest import Labels, fresh_uri

CLASSIFIED = "/classified_as/0"
PERSON_CLASSIFIED = ("Person", "classified_as")


def check(
    document: dict[str, Any],
    bundle: VocabBundle | None = None,
    *,
    members: Mapping[str, frozenset[str]] | None = None,
    metatypes: Mapping[str, frozenset[str]] | None = None,
) -> list[tuple[str, str, str, dict[str, Any]]]:
    """``(code, path, severity, params)`` of the Value Set diagnostics, through the engine."""
    rules = tuple(compile_bindings(bundle or person_bundle()))
    facts = ReferenceFacts(
        vocab_rules=rules, vocab_members=members or {}, metatypes=metatypes or {}
    )
    found = validate_document(document, facts=facts, context_version=1)
    return [
        (item.code, item.path, item.severity, item.params)
        for item in found.items
        if item.code == VOCAB_NOT_IN_VALUE_SET
    ]


def gender_finding(severity: str, uri: str = UNKNOWN, path: str = CLASSIFIED) -> tuple[Any, ...]:
    params = {"vocabulary_id": "vocab:gender", "uri": uri, "path": "classified_as"}
    return (VOCAB_NOT_IN_VALUE_SET, path, severity, params)


# --- compiling ----------------------------------------------------------------------------------


def test_one_rule_per_class_and_path_covering_every_binding() -> None:
    rules = compile_bindings(person_bundle())
    assert [(rule.entity_class, rule.property_path) for rule in rules] == [
        ("Person", "classified_as"),
        ("Person", "identified_by[Name].part[Name].classified_as"),
    ]
    shared, parts = rules
    assert [v.vocabulary_id for v in shared.value_sets] == [
        "vocab:gender",
        "vocab:nationality",
        "vocab:occupation",
    ]
    assert not shared.all_enumerated and parts.all_enumerated
    gender = shared.value_sets[0]
    assert gender.metatypes == {GENDER} and gender.enforcement == "strict"
    assert gender.terms == {FEMALE, MALE}


def test_a_binding_enforcement_overrides_its_value_sets() -> None:
    gender = rule_set("vocab:gender", [GENDER], enforcement="advisory")
    bundle = VocabBundle(
        version="x",
        vocabularies=[gender],
        bindings=[binding("Person", "classified_as", gender, "strict")],
    )
    (rule,) = compile_bindings(bundle)
    assert rule.value_sets[0].enforcement == "strict"
    assert check(person(ref(UNKNOWN, GENDER)), bundle) == [gender_finding("violation")]


# --- the Verify cases ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("enforcement", "severity"),
    [("strict", "violation"), ("extensible", "warning"), ("advisory", "info")],
)
def test_a_claimed_gender_outside_the_set(enforcement: Any, severity: str) -> None:
    document = person(ref(UNKNOWN))
    metatypes = {UNKNOWN: frozenset({GENDER})}  # from entity_labels.metatype_uris
    assert check(document, person_bundle(gender=enforcement), metatypes=metatypes) == [
        gender_finding(severity)
    ]


def test_strict_gender_fails_validation_and_extensible_does_not() -> None:
    document = person(ref(UNKNOWN, GENDER))  # typed inline: the draft's own metatype counts
    strict = ReferenceFacts(vocab_rules=tuple(compile_bindings(person_bundle("strict"))))
    extensible = ReferenceFacts(vocab_rules=tuple(compile_bindings(person_bundle("extensible"))))
    assert not validate_document(document, facts=strict, context_version=1).ok
    assert validate_document(document, facts=extensible, context_version=1).ok


# --- membership and claims ----------------------------------------------------------------------


def test_members_are_fine() -> None:
    pinned = person(ref(FEMALE, GENDER))
    assert check(pinned) == []
    listed = person(ref(UNKNOWN, GENDER))
    assert check(listed, members={UNKNOWN: frozenset({"vocab:gender"})}) == []
    # A member of any Value Set bound on the path is fine, whoever claims it.
    assert check(listed, members={UNKNOWN: frozenset({"vocab:occupation"})}) == []
    # Membership of a Value Set bound elsewhere does not count.
    assert check(listed, members={UNKNOWN: frozenset({"vocab:style"})}) == [
        gender_finding("violation")
    ]


def test_a_strict_gender_binding_never_flags_an_occupation() -> None:
    document = person(ref(FEMALE, GENDER), ref(PAINTER, OCCUPATION))
    found = check(document)
    params = {"vocabulary_id": "vocab:occupation", "uri": PAINTER, "path": "classified_as"}
    assert found == [(VOCAB_NOT_IN_VALUE_SET, "/classified_as/1", "warning", params)]
    assert check(document, members={PAINTER: frozenset({"vocab:occupation"})}) == []


def test_an_unclaimed_value_is_left_to_other_classifications() -> None:
    assert check(person(ref(UNKNOWN))) == []
    assert check(person(ref(UNKNOWN, f"{GENDER}0"))) == []  # some other metatype


def test_the_strictest_claiming_binding_decides() -> None:
    both = person(ref(UNKNOWN, OCCUPATION, GENDER))
    assert check(both) == [gender_finding("violation")]
    nationality = person(ref(UNKNOWN, NATIONALITY))
    params = {"vocabulary_id": "vocab:nationality", "uri": UNKNOWN, "path": "classified_as"}
    assert check(nationality) == [(VOCAB_NOT_IN_VALUE_SET, CLASSIFIED, "info", params)]


def test_metatypes_from_labels_and_from_the_document_are_merged() -> None:
    document = person(ref(UNKNOWN, OCCUPATION))
    found = check(document, metatypes={UNKNOWN: frozenset({GENDER})})
    assert found == [gender_finding("violation")]


def test_inline_metatypes_on_a_non_concept_do_not_count() -> None:
    """``classified_as`` on a Person reference is a classification, not a metatype."""
    document = person(ref(UNKNOWN))
    document["member_of"] = [
        {"id": "https://data.test/group/1", "type": "Group", "classified_as": [ref(GENDER)]}
    ]
    assert check(document) == []


def test_on_an_all_enumerated_path_every_binding_claims_every_value() -> None:
    assert check(person(parts=[GIVEN_NAME, FAMILY_NAME])) == []
    found = check(person(parts=[GIVEN_NAME, UNKNOWN]))
    params = {
        "vocabulary_id": "vocab:person_name_parts",
        "uri": UNKNOWN,
        "path": "identified_by[Name].part[Name].classified_as",
    }
    path = "/identified_by/0/part/1/classified_as/0"
    assert found == [(VOCAB_NOT_IN_VALUE_SET, path, "warning", params)]


def test_class_filters_select_the_values() -> None:
    document = person(parts=[UNKNOWN])
    document["identified_by"].append(
        {
            "type": "Identifier",
            "content": "x",
            "part": [{"type": "Name", "classified_as": [ref(UNKNOWN)]}],
        }
    )
    document["identified_by"][0]["part"].append(
        {"type": "Identifier", "content": "y", "classified_as": [ref(UNKNOWN)]}
    )
    rules = compile_bindings(person_bundle())
    paths = [item.path for item in validate_vocab(document, rules, {}, {})]
    assert paths == ["/identified_by/0/part/0/classified_as/0"]


def test_enumerated_sets_on_a_shared_path_claim_nothing() -> None:
    types = enumerated_set("vocab:types", [GIVEN_NAME], "strict")
    gender = rule_set("vocab:gender", [GENDER], [FEMALE], "strict")
    bundle = VocabBundle(
        version="x",
        vocabularies=[gender, types],
        bindings=[
            binding("Person", "classified_as", gender),
            binding("Person", "classified_as", types),
        ],
    )
    assert check(person(ref(UNKNOWN)), bundle) == []
    assert check(person(ref(GIVEN_NAME, GENDER)), bundle) == []  # a member of a bound set
    assert check(person(ref(UNKNOWN, GENDER)), bundle) == [gender_finding("violation")]


def test_a_rule_set_without_metatypes_claims_nothing() -> None:
    material = rule_set("vocab:material", [], classes=["Material"], enforcement="strict")
    bundle = VocabBundle(
        version="x",
        vocabularies=[material],
        bindings=[binding("HumanMadeObject", "made_of", material)],
    )
    document = {
        "id": "https://data.test/object/1",
        "type": "HumanMadeObject",
        "_label": "x",
        "made_of": [{"id": UNKNOWN, "type": "Material", "_label": "stuff"}],
    }
    assert check(document, bundle, metatypes={UNKNOWN: frozenset({GENDER})}) == []


def test_other_classes_and_values_without_an_id_are_not_checked() -> None:
    rules = compile_bindings(person_bundle())
    group = {"type": "Group", "classified_as": [ref(UNKNOWN, GENDER)]}
    assert validate_vocab(group, rules, {}, {UNKNOWN: {GENDER}}) == []
    blank = {"type": "Person", "classified_as": [{"type": "Type", "_label": "no id"}, "text"]}
    assert validate_vocab(blank, rules, {}, {}) == []
    single = {"type": "Person", "classified_as": {"id": UNKNOWN, "type": "Type"}}
    found = validate_vocab(single, rules, {}, {UNKNOWN: {GENDER}})
    assert [(item.path, item.severity) for item in found] == [("/classified_as", "violation")]


def test_without_rules_nothing_is_enforced() -> None:
    document = person(ref(UNKNOWN, GENDER))
    assert validate_document(document, context_version=1).ok


def test_rules_and_facts_survive_pickling_for_the_pool() -> None:
    import pickle

    rules = tuple(compile_bindings(person_bundle()))
    facts = ReferenceFacts(vocab_rules=rules, metatypes={UNKNOWN: frozenset({GENDER})})
    copied = pickle.loads(pickle.dumps(facts))
    assert copied.vocab_rules == rules and isinstance(copied.vocab_rules[0], Rule)


# --- with the database --------------------------------------------------------------------------


async def set_gender(engine: AsyncEngine, enforcement: str) -> None:
    """Change ``vocab:gender``'s enforcement the way the admin endpoint will (moves updated_at)."""
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE vocabularies SET enforcement = CAST(:e AS vocabularies_enforcement), "
                "updated_at = clock_timestamp() WHERE id = 'vocab:gender'"
            ),
            {"e": enforcement},
        )


async def test_validate_with_a_session_enforces_the_registry(
    db_engine: AsyncEngine, registry: ImportSummary, labels: Labels
) -> None:
    concept = await labels.put(fresh_uri(), "non-binary", metatypes=[GENDER])
    document = person(ref(concept))
    async with AsyncSession(db_engine) as session:
        found = await validate(document, session=session, context_version=1)
    vocab = [item for item in found.items if item.code == VOCAB_NOT_IN_VALUE_SET]
    assert [(i.path, i.severity, i.params["vocabulary_id"]) for i in vocab] == [
        (CLASSIFIED, "warning", "vocab:gender")
    ]
    assert found.ok  # the seeded gender binding is extensible

    await set_gender(db_engine, "strict")  # the rules recompile: the registry version moved
    async with AsyncSession(db_engine) as session:
        found = await validate(document, session=session, context_version=1)
    assert not found.ok
    assert [(i.code, i.severity) for i in found.items if i.severity == "violation"] == [
        (VOCAB_NOT_IN_VALUE_SET, "violation")
    ]

    # Once the refreshed membership lists it, it is fine.
    async with AsyncSession(db_engine) as session:
        assert await refresh_membership(session, "vocab:gender") == 3
        await session.commit()
    async with AsyncSession(db_engine) as session:
        facts = await load_reference_facts(session, {concept})
        assert facts.vocab_members == {concept: frozenset({"vocab:gender"})}
        assert facts.metatypes == {concept: frozenset({GENDER})}
        found = await validate(document, session=session, context_version=1)
    assert found.ok and VOCAB_NOT_IN_VALUE_SET not in {item.code for item in found.items}


async def test_rules_are_compiled_once_per_registry_version(
    db_engine: AsyncEngine, registry: ImportSummary
) -> None:
    async with AsyncSession(db_engine) as session:
        first = await current_rules(session)
        assert await current_rules(session) is first
        assert len(first) == 13  # the seed bindings' distinct (class, path) pairs
    await set_gender(db_engine, "strict")
    async with AsyncSession(db_engine) as session:
        second = await current_rules(session)
    assert second is not first
    (person_rule,) = [r for r in second if (r.entity_class, r.property_path) == PERSON_CLASSIFIED]
    assert {v.vocabulary_id: v.enforcement for v in person_rule.value_sets}[
        "vocab:gender"
    ] == "strict"


# --- publish ------------------------------------------------------------------------------------


async def test_publishing_a_draft_with_a_strict_violation_is_422(
    served: Served, network: Network, db_engine: AsyncEngine, registry: ImportSummary
) -> None:
    await set_gender(db_engine, "strict")
    editor = await caller(db_engine)
    template = person(ref(fresh_uri(), GENDER))
    template = {key: template[key] for key in ("_label", "identified_by", "classified_as")}
    record_id, _ = await new_draft(served, editor, "Person", template)

    response = await publish(served, editor, record_id)

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == errors.VALIDATION_FAILED
    found = body["params"]["records"][str(record_id)]
    assert [(d["code"], d["path"], d["severity"]) for d in found] == [
        (VOCAB_NOT_IN_VALUE_SET, CLASSIFIED, "violation")
    ]
    assert found[0]["params"]["vocabulary_id"] == "vocab:gender"


async def test_publishing_with_an_extensible_binding_needs_the_warning_accepted(
    served: Served, network: Network, db_engine: AsyncEngine, registry: ImportSummary
) -> None:
    editor = await caller(db_engine)
    template = person(ref(fresh_uri(), GENDER))
    template = {key: template[key] for key in ("_label", "identified_by", "classified_as")}
    record_id, _ = await new_draft(served, editor, "Person", template)

    response = await publish(served, editor, record_id)
    assert response.status_code == 409, response.text
    assert response.json()["code"] == errors.WARNINGS_NOT_ACCEPTED
    response = await publish(
        served, editor, record_id, {"code": VOCAB_NOT_IN_VALUE_SET, "path": CLASSIFIED}
    )
    assert response.status_code == 200, response.text
