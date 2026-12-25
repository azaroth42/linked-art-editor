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

from lae.corpus import iter_corpus
from lae.profiles.paths import parse_path
from lae.publish import errors
from lae.validation import validate, validate_document
from lae.validation.engine import ReferenceFacts, load_reference_facts
from lae.validation.vocab_rules import (
    VOCAB_NOT_IN_VALUE_SET,
    Rule,
    compile_bindings,
    current_rules,
    paths_overlap,
    validate_vocab,
)
from lae.vocab.equivalents import NOTHING_KNOWN
from lae.vocab.loader import VOCAB_DIR, ImportSummary, read_vocab_dir
from lae.vocab.membership import refresh_membership
from lae.vocab.service import BundleRule, BundleVocabulary, VocabBundle
from tests.api.conftest import Network
from tests.auth.conftest import Served
from tests.publish.conftest import caller, new_draft, publish
from tests.validation.vocab_bundles import (
    AAT,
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
    term,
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
    paths = [item.path for item in validate_vocab(document, rules, {}, {}, NOTHING_KNOWN)]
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


# --- a single binding claims every value on its path (ADR-0048, issue #212) ---------------------

MATERIAL_TYPE = f"{AAT}300010358"
OAK = f"{AAT}300012264"
POPLAR = f"{AAT}300012363"


def material_set(enforcement: Any = "extensible", pinned: tuple[str, ...] = (OAK,)) -> Any:
    """``vocab:material``: a class-only rule set (no metatypes, class ``Material``)."""
    return rule_set("vocab:material", [], pinned, enforcement, classes=["Material"])


def object_with(*made_of: dict[str, Any]) -> dict[str, Any]:
    return {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": "https://data.test/object/1",
        "type": "HumanMadeObject",
        "_label": "x",
        "made_of": list(made_of),
    }


def material(uri: str, kind: str = "Material") -> dict[str, Any]:
    return {"id": uri, "type": kind, "_label": uri.rsplit("/", 1)[-1]}


def bundle_of(*bound: tuple[str, str, Any]) -> VocabBundle:
    """A registry binding each ``(class, path, Value Set)``."""
    sets = {vocabulary.id: vocabulary for _, _, vocabulary in bound}
    return VocabBundle(
        version="x",
        vocabularies=list(sets.values()),
        bindings=[binding(cls, path, vocabulary) for cls, path, vocabulary in bound],
    )


def material_finding(severity: str, uri: str = UNKNOWN, index: int = 0) -> tuple[Any, ...]:
    params = {"vocabulary_id": "vocab:material", "uri": uri, "path": "made_of"}
    return (VOCAB_NOT_IN_VALUE_SET, f"/made_of/{index}", severity, params)


@pytest.mark.parametrize(
    ("enforcement", "severity"),
    [("strict", "violation"), ("extensible", "warning"), ("advisory", "info")],
)
def test_a_material_outside_the_membership_on_made_of_is_flagged(
    enforcement: Any, severity: str
) -> None:
    bundle = bundle_of(("HumanMadeObject", "made_of", material_set(enforcement)))
    (rule,) = compile_bindings(bundle)
    assert rule.single_binding and rule.claims_all and not rule.all_enumerated
    assert check(object_with(material(UNKNOWN)), bundle) == [material_finding(severity)]


def test_members_and_pinned_terms_of_the_single_binding_are_fine() -> None:
    bundle = bundle_of(("HumanMadeObject", "made_of", material_set()))
    document = object_with(material(OAK), material(POPLAR), material(UNKNOWN))
    found = check(document, bundle, members={POPLAR: frozenset({"vocab:material"})})
    assert found == [material_finding("warning", UNKNOWN, 2)]


def test_a_type_on_made_of_is_flagged() -> None:
    """A concept that is not a Material (here the AAT concept "materials", a ``Type``) is outside
    the membership, so it is flagged whatever class the reference declares."""
    bundle = bundle_of(("HumanMadeObject", "made_of", material_set("strict")))
    found = check(object_with(material(MATERIAL_TYPE)), bundle)
    assert found == [material_finding("violation", MATERIAL_TYPE)]
    # The JSON Schema already refuses a reference typed `Type` on made_of; the rule flags it too.
    rules = compile_bindings(bundle)
    typed = validate_vocab(
        object_with(material(MATERIAL_TYPE, "Type")), rules, {}, {}, NOTHING_KNOWN
    )
    assert [(item.path, item.severity) for item in typed] == [("/made_of/0", "violation")]


def test_a_single_rule_set_with_metatypes_claims_values_without_them() -> None:
    gender = rule_set("vocab:gender", [GENDER], [FEMALE], "strict")
    bundle = bundle_of(("Person", "classified_as", gender))
    assert check(person(ref(FEMALE)), bundle) == []
    assert check(person(ref(UNKNOWN)), bundle) == [gender_finding("violation")]
    assert check(person(ref(UNKNOWN, OCCUPATION)), bundle) == [gender_finding("violation")]


def test_a_shared_path_still_claims_by_metatype() -> None:
    """Two bindings on ``made_of``: neither is single, so the class-only rule claims nothing."""
    techniques = rule_set("vocab:technique", [OCCUPATION], [], "strict")
    bundle = bundle_of(
        ("HumanMadeObject", "made_of", material_set("strict")),
        ("HumanMadeObject", "made_of", techniques),
    )
    (rule,) = compile_bindings(bundle)
    assert not rule.single_binding and not rule.claims_all
    assert check(object_with(material(UNKNOWN)), bundle) == []
    assert check(object_with(material(MATERIAL_TYPE)), bundle) == []
    typed = check(
        object_with(material(UNKNOWN)), bundle, metatypes={UNKNOWN: frozenset({OCCUPATION})}
    )
    assert [finding[3]["vocabulary_id"] for finding in typed] == ["vocab:technique"]


def test_the_seed_person_classified_as_is_unchanged() -> None:
    """Gender, Occupation and Nationality share ``Person`` ``classified_as``."""
    shared, parts = compile_bindings(person_bundle())
    assert not shared.single_binding and parts.single_binding
    assert check(person(ref(UNKNOWN))) == []


def test_a_path_is_per_record_class() -> None:
    """The same path on two record classes, each with its own single binding."""
    other = rule_set("vocab:other", [], [], "strict")
    bundle = bundle_of(
        ("HumanMadeObject", "made_of", material_set("strict")),
        ("Person", "made_of", other),
    )
    assert [rule.single_binding for rule in compile_bindings(bundle)] == [True, True]
    assert check(object_with(material(UNKNOWN)), bundle) == [material_finding("violation")]


def test_the_same_set_bound_on_overlapping_paths_is_one_binding() -> None:
    bundle = bundle_of(
        ("HumanMadeObject", "made_of", material_set()),
        ("HumanMadeObject", "made_of[Material]", material_set()),
    )
    assert [rule.single_binding for rule in compile_bindings(bundle)] == [True, True]


def test_paths_differing_only_by_a_class_filter_overlap() -> None:
    """``made_of`` and ``made_of[Material]`` reach the same Materials: two bindings, no claim."""
    other = rule_set("vocab:other", [], [], "strict")
    bundle = bundle_of(
        ("HumanMadeObject", "made_of", material_set("strict")),
        ("HumanMadeObject", "made_of[Material]", other),
    )
    assert [rule.single_binding for rule in compile_bindings(bundle)] == [False, False]
    assert check(object_with(material(UNKNOWN)), bundle) == []


def test_paths_with_different_class_filters_do_not_overlap() -> None:
    """``made_of[Material]`` and ``made_of[Type]`` select different values: one binding each."""
    other = rule_set("vocab:other", [], [], "advisory")
    bundle = bundle_of(
        ("HumanMadeObject", "made_of[Material]", material_set("strict")),
        ("HumanMadeObject", "made_of[Type]", other),
    )
    assert [rule.single_binding for rule in compile_bindings(bundle)] == [True, True]
    document = object_with(material(UNKNOWN), material(MATERIAL_TYPE, "Type"))
    found = validate_vocab(document, compile_bindings(bundle), {}, {}, NOTHING_KNOWN)
    assert [(item.path, item.severity, item.params["path"]) for item in found] == [
        ("/made_of/0", "violation", "made_of[Material]"),
        ("/made_of/1", "info", "made_of[Type]"),
    ]


@pytest.mark.parametrize(
    ("first", "second", "overlap"),
    [
        ("made_of", "made_of", True),
        ("made_of", "made_of[Material]", True),
        ("made_of[Material]", "made_of[Type]", False),
        ("identified_by[Name].classified_as", "identified_by.classified_as", True),
        ("identified_by[Name].classified_as", "identified_by[Identifier].classified_as", False),
        ("dimension", "dimension.unit", False),
        ("classified_as", "made_of", False),
    ],
)
def test_paths_overlap(first: str, second: str, overlap: bool) -> None:
    assert paths_overlap(parse_path(first), parse_path(second)) is overlap
    assert paths_overlap(parse_path(second), parse_path(first)) is overlap


def seed_bundle() -> VocabBundle:
    """The registry of ``profiles/vocab/`` as a bundle, without a database."""
    config, _ = read_vocab_dir(VOCAB_DIR)
    vocabularies = {
        value_set.id: BundleVocabulary(
            id=value_set.id,
            version=value_set.version,
            label=value_set.label,
            mode=value_set.mode,
            enforcement=value_set.enforcement,
            rule=None
            if value_set.rule is None
            else BundleRule(
                metatype_uris=value_set.rule.get("metatype_uris", []),
                broader_roots=value_set.rule.get("broader_roots", []),
                exclusions=value_set.rule.get("exclusions", []),
                classes=value_set.rule.get("classes", []),
            ),
            terms=[term(item.uri) for item in value_set.terms],
        )
        for value_set in config.value_sets
    }
    return VocabBundle(
        version="seed",
        vocabularies=list(vocabularies.values()),
        bindings=[
            binding(item.entity_class, item.property_path, vocabularies[item.vocabulary_id])
            for item in config.bindings
        ],
    )


DIGITAL_PATHS: tuple[str, ...] = (
    "representation[VisualItem].digitally_shown_by[DigitalObject].classified_as",
    "subject_of[LinguisticObject].digitally_carried_by[DigitalObject].classified_as",
)
ACTIVITY_PATHS: tuple[tuple[str, str], ...] = (
    ("Activity", "classified_as"),
    ("HumanMadeObject", "used_for[Activity].classified_as"),
    *(
        (cls, f"{key}[Activity].classified_as")
        for cls in ("Group", "Person")
        for key in ("carried_out", "participated_in")
    ),
)
ISSUE_213_SINGLE: tuple[tuple[str, str, str], ...] = (
    *(
        (cls, path, "vocab:digital_types")
        for cls in ("Group", "HumanMadeObject", "Person", "Place", "Type")
        for path in DIGITAL_PATHS
    ),
    ("Place", "classified_as", "vocab:place_types"),
    ("Type", "classified_as", "vocab:concept_types"),
)
"""The bindings of issue #213 that are the only one on their path (ADR-0048): real data puts
nothing but these types there."""
ISSUE_213_SHARED: frozenset[tuple[str, str]] = frozenset(
    {("Group", "classified_as"), *ACTIVITY_PATHS}
)
"""Paths of issue #213 shared with a rule set with metatypes (``vocab:nationality`` on Group,
``vocab:occupation`` on activities), so claims there go by metatype, as on Person."""
ISSUE_236_ROLE_PATHS: tuple[tuple[str, str], ...] = (
    ("HumanMadeObject", "produced_by[Production].part[Production].classified_as"),
    *(
        (cls, "created_by[Creation].part[Creation].classified_as")
        for cls in ("LinguisticObject", "Type", "VisualItem")
    ),
)
"""Where ``vocab:production_roles`` is bound (issue #236): the role of each contributor of a
production or creation, the only binding there, ``advisory``."""
ISSUE_240_PART_PATH = "dimension.assigned_by[AttributeAssignment].classified_as"
"""Where ``vocab:dimension_parts`` is bound (issue #240): the type of a dimension's measuring
assignment, the part measured, the only binding there, ``advisory``."""
NATIONALITY_BRITISH = f"{AAT}300111159"
COLLECTION_ITEM = f"{AAT}300404024"


def test_single_binding_paths_of_the_seed_registry() -> None:
    """``made_of`` is the one seed path where the change claims new values: every other single
    binding is enumerated (it claimed every value already)."""
    rules = compile_bindings(seed_bundle())
    single = {(rule.entity_class, rule.property_path) for rule in rules if rule.single_binding}
    assert single == {
        ("HumanMadeObject", "dimension.classified_as"),
        ("HumanMadeObject", "dimension.unit"),
        ("HumanMadeObject", "identified_by[Identifier].classified_as"),
        ("HumanMadeObject", "identified_by[Name].classified_as"),
        ("HumanMadeObject", "made_of"),
        ("HumanMadeObject", "referred_to_by[LinguisticObject].classified_as"),
        ("LinguisticObject", "identified_by[Name].classified_as"),
        ("Person", "identified_by[Name].part[Name].classified_as"),
        ("VisualItem", "identified_by[Name].classified_as"),
        *((cls, path) for cls, path, _ in ISSUE_213_SINGLE),
        *ISSUE_236_ROLE_PATHS,
        ("HumanMadeObject", ISSUE_240_PART_PATH),
    }
    newly = [rule for rule in rules if rule.single_binding and not rule.all_enumerated]
    assert [(rule.entity_class, rule.property_path) for rule in newly] == [
        ("HumanMadeObject", "made_of")
    ]
    shared = {(rule.entity_class, rule.property_path) for rule in rules if not rule.claims_all}
    assert shared == {
        ("HumanMadeObject", "classified_as"),
        ("LinguisticObject", "classified_as"),
        ("Person", "classified_as"),
        ("VisualItem", "classified_as"),
        *ISSUE_213_SHARED,
    }
    # Set `classified_as`: three enumerated sets, so every one claims every value there.
    (sets,) = [r for r in rules if (r.entity_class, r.property_path) == ("Set", "classified_as")]
    assert sets.all_enumerated and not sets.single_binding
    assert [v.vocabulary_id for v in sets.value_sets] == [
        "vocab:activity_types",
        "vocab:item_flags",
        "vocab:set_types",
    ]


def at_path(record_class: str, path: str, value: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """A ``record_class`` record holding ``value`` at ``path`` (one node per segment), and the
    JSON Pointer of the value."""
    segments = parse_path(path)
    root: dict[str, Any] = {"id": "https://data.test/record/1", "type": record_class}
    node, pointer = root, ""
    for segment in segments[:-1]:
        child_node: dict[str, Any] = {"type": segment.type_filter or "Activity"}
        node[segment.key] = [child_node]
        node, pointer = child_node, f"{pointer}/{segment.key}/0"
    node[segments[-1].key] = [value]
    return root, f"{pointer}/{segments[-1].key}/0"


def findings(
    document: dict[str, Any],
    members: Mapping[str, frozenset[str]] | None = None,
    metatypes: Mapping[str, frozenset[str]] | None = None,
) -> list[tuple[str, str, str, str]]:
    """``(code, path, severity, vocabulary_id)`` of the seed registry's diagnostics."""
    rules = compile_bindings(seed_bundle())
    found = validate_vocab(document, rules, members or {}, metatypes or {}, NOTHING_KNOWN)
    return [(i.code, i.path, i.severity, i.params["vocabulary_id"]) for i in found]


@pytest.mark.parametrize(("record_class", "path", "vocabulary_id"), ISSUE_213_SINGLE)
def test_issue_213_single_bindings_flag_a_value_outside_the_set(
    record_class: str, path: str, vocabulary_id: str
) -> None:
    """A single binding claims every value on its path: a term of the set is fine, anything
    else is ``LAE-VOCAB-002`` at the set's level (``extensible``: warning)."""
    bundle = seed_bundle()
    vocabulary = next(v for v in bundle.vocabularies if v.id == vocabulary_id)
    assert vocabulary.mode == "enumerated" and vocabulary.enforcement == "extensible"
    rules = compile_bindings(bundle)
    for term_ in vocabulary.terms:
        member, _ = at_path(record_class, path, ref(term_.uri))
        assert validate_vocab(member, rules, {}, {}, NOTHING_KNOWN) == []
    outside, pointer = at_path(record_class, path, ref(UNKNOWN))
    found = validate_vocab(outside, rules, {}, {}, NOTHING_KNOWN)
    params = {"vocabulary_id": vocabulary_id, "uri": UNKNOWN, "path": path}
    assert [(i.code, i.path, i.severity, i.params) for i in found] == [
        (VOCAB_NOT_IN_VALUE_SET, pointer, "warning", params)
    ]


def test_issue_213_digital_types_are_the_linked_art_digital_types() -> None:
    bundle = seed_bundle()
    digital = next(v for v in bundle.vocabularies if v.id == "vocab:digital_types")
    assert [term.uri for term in digital.terms] == [f"{AAT}300215302", f"{AAT}300264578"]
    # A web page typed on an image's digital object is in the set: the set does not say which
    # slot a term belongs to.
    image, _ = at_path("HumanMadeObject", DIGITAL_PATHS[0], ref(f"{AAT}300264578"))
    assert validate_vocab(image, compile_bindings(bundle), {}, {}, NOTHING_KNOWN) == []


def test_a_nationality_on_a_group_is_not_flagged() -> None:
    """Group ``classified_as`` also binds ``vocab:nationality`` (LUX and YCBA put nationalities
    on groups), so claims there go by metatype: a pinned nationality, a value with no metatype on
    record and a group type are all fine; a nationality outside the set is flagged by
    ``vocab:nationality``, as on Person."""
    museum = f"{AAT}300312281"
    for value in (ref(NATIONALITY_BRITISH), ref(UNKNOWN), ref(museum)):
        assert findings(at_path("Group", "classified_as", value)[0]) == []
    typed, pointer = at_path("Group", "classified_as", ref(UNKNOWN, NATIONALITY))
    found = findings(typed, metatypes={UNKNOWN: frozenset({NATIONALITY})})
    assert found == [(VOCAB_NOT_IN_VALUE_SET, pointer, "warning", "vocab:nationality")]


def test_an_off_list_group_type_is_no_longer_flagged() -> None:
    """The cost of the shared path (ADR-0048 item 4): ``vocab:group_types`` is enumerated and has
    no metatype, so it claims nothing it does not list; an off-list group type goes to Other
    Classifications without a warning, as an off-list type does on Person."""
    society, _ = at_path("Group", "classified_as", ref(f"{AAT}300026009"))
    assert findings(society) == []


@pytest.mark.parametrize(("record_class", "path"), ACTIVITY_PATHS)
def test_an_occupation_on_an_activity_is_not_flagged(record_class: str, path: str) -> None:
    """``vocab:occupation`` is bound on every activity path too (linked.art actor model: a
    professional activity may also carry the occupation, e.g. Painter)."""
    professional = f"{AAT}300393177"
    assert findings(at_path(record_class, path, ref(professional))[0]) == []
    assert findings(at_path(record_class, path, ref(PAINTER))[0]) == []
    typed, _ = at_path(record_class, path, ref(PAINTER, OCCUPATION))
    members = {PAINTER: frozenset({"vocab:occupation"})}
    assert findings(typed, members, {PAINTER: frozenset({OCCUPATION})}) == []


def test_set_classified_as_accepts_set_types_flags_and_exhibitions() -> None:
    """Set ``classified_as`` binds three enumerated sets, so each claims every value: Collection
    Item (``vocab:item_flags``), Exhibition (``vocab:activity_types``, as YCBA types exhibition
    sets) and the set types are fine; anything else is flagged."""
    for uri in (COLLECTION_ITEM, f"{AAT}300054766", f"{AAT}300378926", f"{AAT}300025976"):
        assert findings(at_path("Set", "classified_as", ref(uri))[0]) == []
    outside, pointer = at_path("Set", "classified_as", ref(UNKNOWN))
    assert findings(outside) == [
        (VOCAB_NOT_IN_VALUE_SET, pointer, "warning", "vocab:activity_types")
    ]


@pytest.mark.parametrize(("record_class", "path"), ISSUE_236_ROLE_PATHS)
def test_issue_236_an_off_list_role_is_only_information(record_class: str, path: str) -> None:
    """The roles set is the single binding of its paths, so it claims every role there; it is
    ``advisory``, so a role outside the list (LUX's and YCBA's own role concepts) is
    ``LAE-VOCAB-002`` at ``info`` only: ordinary data gets no new warning."""
    bundle = seed_bundle()
    roles = next(v for v in bundle.vocabularies if v.id == "vocab:production_roles")
    assert roles.mode == "enumerated" and roles.enforcement == "advisory"
    rules = compile_bindings(bundle)
    for term_ in roles.terms:
        member, _ = at_path(record_class, path, ref(term_.uri))
        assert validate_vocab(member, rules, {}, {}, NOTHING_KNOWN) == []
    outside, pointer = at_path(record_class, path, ref(UNKNOWN))
    params = {"vocabulary_id": "vocab:production_roles", "uri": UNKNOWN, "path": path}
    assert [
        (i.code, i.path, i.severity, i.params)
        for i in validate_vocab(outside, rules, {}, {}, NOTHING_KNOWN)
    ] == [(VOCAB_NOT_IN_VALUE_SET, pointer, "info", params)]


def test_issue_236_the_corpus_gets_no_warning_from_the_roles() -> None:
    """Every production and creation part of the golden corpus (linked.art, YCBA, YUAG, LUX):
    the AAT roles of the docs and of YUAG are in the set, and LUX's own role concepts stand for
    them through their inline ``equivalent`` (issue #368); YCBA's own are reported as
    information, never as a warning."""
    rules = compile_bindings(seed_bundle())
    severities: dict[str, set[str]] = {}
    for path, record in iter_corpus():
        for item in validate_vocab(record, rules, {}, {}, NOTHING_KNOWN):
            if item.params["vocabulary_id"] == "vocab:production_roles":
                severities.setdefault(item.severity, set()).add(path.parent.name)
    assert set(severities) == {"info"}
    assert severities["info"] == {"institutional"}
    roles = next(v for v in seed_bundle().vocabularies if v.id == "vocab:production_roles")
    uris = {term_.uri for term_ in roles.terms}
    # The roles of the linked.art examples and the AAT roles of the institutional records.
    assert {f"{AAT}300025103", f"{AAT}300025654", f"{AAT}300197742", f"{AAT}300403974"} <= uris
    assert {f"{AAT}300386174", f"{AAT}300025574"} <= uris


def test_issue_240_an_off_list_part_measured_is_only_information() -> None:
    """The parts set is the single binding of its path, so it claims every part measured there;
    it is ``advisory``, so LUX's and YUAG's own part concepts are ``LAE-VOCAB-002`` at ``info``
    only. The dimension's own type (``dimension.classified_as``) is a different path: the two
    bindings do not overlap (ADR-0048 item 2), so each stays the single binding of its path."""
    bundle = seed_bundle()
    parts = next(v for v in bundle.vocabularies if v.id == "vocab:dimension_parts")
    assert parts.mode == "enumerated" and parts.enforcement == "advisory"
    rules = compile_bindings(bundle)
    for term_ in parts.terms:
        member, _ = at_path("HumanMadeObject", ISSUE_240_PART_PATH, ref(term_.uri))
        assert validate_vocab(member, rules, {}, {}, NOTHING_KNOWN) == []
    outside, pointer = at_path("HumanMadeObject", ISSUE_240_PART_PATH, ref(UNKNOWN))
    assert pointer == "/dimension/0/assigned_by/0/classified_as/0"
    params = {"vocabulary_id": "vocab:dimension_parts", "uri": UNKNOWN, "path": ISSUE_240_PART_PATH}
    assert [
        (i.code, i.path, i.severity, i.params)
        for i in validate_vocab(outside, rules, {}, {}, NOTHING_KNOWN)
    ] == [(VOCAB_NOT_IN_VALUE_SET, pointer, "info", params)]
    # The terms of the linked.art docs: Frame, and the parts of objects that are measured.
    uris = {term_.uri for term_ in parts.terms}
    assert {f"{AAT}300404391", f"{AAT}300014844", f"{AAT}300131087", f"{AAT}300001656"} <= uris


def test_issue_240_the_corpus_gets_no_warning_from_the_parts() -> None:
    """Every dimension of the golden corpus: YUAG's and LUX's own part concepts (overall, sheet,
    coin/medal, duration) are information, never a warning; the linked.art examples put the
    feature measured in ``technique`` (Physical, "Measurement of Object Features"), which is not
    bound, and a Measuring assignment (aat:300053578), which is not in the set either."""
    rules = compile_bindings(seed_bundle())
    severities: dict[str, set[str]] = {}
    for path, record in iter_corpus():
        for item in validate_vocab(record, rules, {}, {}, NOTHING_KNOWN):
            if item.params["vocabulary_id"] == "vocab:dimension_parts":
                severities.setdefault(item.severity, set()).add(path.parent.name)
    assert set(severities) == {"info"}
    assert severities["info"] == {"institutional", "linkedart", "lux"}


def test_other_classes_and_values_without_an_id_are_not_checked() -> None:
    rules = compile_bindings(person_bundle())
    group = {"type": "Group", "classified_as": [ref(UNKNOWN, GENDER)]}
    assert validate_vocab(group, rules, {}, {UNKNOWN: {GENDER}}, NOTHING_KNOWN) == []
    blank = {"type": "Person", "classified_as": [{"type": "Type", "_label": "no id"}, "text"]}
    assert validate_vocab(blank, rules, {}, {}, NOTHING_KNOWN) == []
    single = {"type": "Person", "classified_as": {"id": UNKNOWN, "type": "Type"}}
    found = validate_vocab(single, rules, {}, {UNKNOWN: {GENDER}}, NOTHING_KNOWN)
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
        assert len(first) == 38  # the seed bindings' distinct (class, path) pairs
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
