"""Small Value Set registries for the Value Set rule and shape tests (Phase 2 Step 2.2)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from lae.vocab.service import (
    BundleBinding,
    BundleRule,
    BundleTerm,
    BundleVocabulary,
    EnforcementName,
    VocabBundle,
)

AAT = "http://vocab.getty.edu/aat/"
GENDER = f"{AAT}300055147"
OCCUPATION = f"{AAT}300263369"
NATIONALITY = f"{AAT}300379842"
FEMALE = f"{AAT}300189557"
MALE = f"{AAT}300189559"
PAINTER = f"{AAT}300025136"
GIVEN_NAME = f"{AAT}300404651"
FAMILY_NAME = f"{AAT}300404652"
UNKNOWN = "https://data.test/concept/unknown"
"""A concept no Value Set lists and nothing types."""


def term(uri: str) -> BundleTerm:
    return BundleTerm(uri=uri, label={"en": uri}, default_label=uri)


def rule_set(
    vocabulary_id: str,
    metatypes: list[str],
    pinned: Sequence[str] = (),
    enforcement: EnforcementName = "extensible",
    classes: Sequence[str] = (),
) -> BundleVocabulary:
    return BundleVocabulary(
        id=vocabulary_id,
        version=1,
        label={"en": vocabulary_id},
        mode="rule",
        enforcement=enforcement,
        rule=BundleRule(
            metatype_uris=metatypes, broader_roots=[], exclusions=[], classes=list(classes)
        ),
        terms=[term(uri) for uri in pinned],
    )


def enumerated_set(
    vocabulary_id: str, terms: list[str], enforcement: EnforcementName = "extensible"
) -> BundleVocabulary:
    return BundleVocabulary(
        id=vocabulary_id,
        version=1,
        label={"en": vocabulary_id},
        mode="enumerated",
        enforcement=enforcement,
        terms=[term(uri) for uri in terms],
    )


def binding(
    entity_class: str,
    path: str,
    vocabulary: BundleVocabulary,
    enforcement: EnforcementName | None = None,
) -> BundleBinding:
    return BundleBinding(
        entity_class=entity_class,
        property_path=path,
        vocabulary_id=vocabulary.id,
        enforcement=enforcement,
        effective_enforcement=enforcement or vocabulary.enforcement,
    )


def person_bundle(
    gender: EnforcementName = "strict",
    occupation: EnforcementName = "extensible",
    name_parts: EnforcementName = "extensible",
) -> VocabBundle:
    """Gender, Occupation and Nationality on ``Person`` ``classified_as`` (rule sets), and name
    parts (enumerated) on ``identified_by[Name].part[Name].classified_as``."""
    sets = [
        rule_set("vocab:gender", [GENDER], [FEMALE, MALE], gender),
        rule_set("vocab:occupation", [OCCUPATION], [], occupation),
        rule_set("vocab:nationality", [NATIONALITY], [], "advisory"),
        enumerated_set("vocab:person_name_parts", [GIVEN_NAME, FAMILY_NAME], name_parts),
    ]
    bindings = [binding("Person", "classified_as", vocabulary) for vocabulary in sets[:3]]
    bindings.append(binding("Person", "identified_by[Name].part[Name].classified_as", sets[3]))
    return VocabBundle(version="test", vocabularies=sets, bindings=bindings)


def ref(uri: str, *metatypes: str) -> dict[str, Any]:
    """A concept reference, typed inline with ``metatypes`` if any."""
    found: dict[str, Any] = {"id": uri, "type": "Type", "_label": uri.rsplit("/", 1)[-1]}
    if metatypes:
        found["classified_as"] = [{"id": m, "type": "Type", "_label": "m"} for m in metatypes]
    return found


def person(*classified_as: dict[str, Any], parts: Sequence[str] = ()) -> dict[str, Any]:
    """A ``Person`` with ``classified_as`` and a Name whose parts are classified ``parts``."""
    name: dict[str, Any] = {"type": "Name", "content": "Ada Lovelace"}
    if parts:
        name["part"] = [
            {"type": "Name", "content": "Ada", "classified_as": [ref(uri)]} for uri in parts
        ]
    document: dict[str, Any] = {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": "https://data.test/person/1",
        "type": "Person",
        "_label": "Ada Lovelace",
        "identified_by": [name],
    }
    if classified_as:
        document["classified_as"] = list(classified_as)
    return document
