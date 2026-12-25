"""Names by language and type through ``equivalent`` (contract 1.19c §2.3; §7.2 items 1 to 3, 6
and 10). What an address stands for is in ``tests/vocab``; publishing these records in
``tests/publish/test_recognised_names.py``.

"Seen by" is the choice every screen makes, by the order of §2.1.
"""

from __future__ import annotations

import json
from typing import Any, Final

import pytest

from lae.autocomplete.facts import search_names
from lae.labels.derive import derive_label
from lae.labels.extract import labels_from_record
from lae.labels.order import asked_for, language_order
from lae.labels.transclude import match_label, resolve_label
from lae.sidecar.build import BuiltEntity, build_entity

AAT: Final = "http://vocab.getty.edu/aat/"
TERM: Final = "http://vocab.getty.edu/term/type/"
L_EN, L_PN = "https://ex.org/id/L-EN", "https://ex.org/id/L-PN"
KNOWN: Final = {
    L_EN: {f"{AAT}300388277"},
    L_PN: {"https://vocab.getty.edu/aat/300404670"},
}
PRIMARY: Final = f"{AAT}300404670"
CODES: Final = {
    "de": "300388344",
    "en": "300388277",
    "es": "300389311",
    "fr": "300388306",
    "nl": "300388256",
    "pt": "300389115",
}


def name(content: str, *languages: str, types: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "type": "Name",
        "content": content,
        "classified_as": [{"id": uri, "type": "Type"} for uri in types],
        "language": [{"id": uri, "type": "Language"} for uri in languages],
    }


def record(*names: dict[str, Any]) -> dict[str, Any]:
    return {"id": "https://ex.org/id/P", "type": "Person", "identified_by": list(names)}


def seen(document: dict[str, Any], *languages: str) -> list[str]:
    labels, default = labels_from_record(document, "en", KNOWN)
    return [
        resolve_label(labels, default, language_order(asked_for([tag], chosen=False), "en"))
        for tag in languages
    ]


HEADING, THOMAS, TOM = (
    name("Cole, T."),
    name("Thomas Cole", L_EN, types=(L_PN,)),
    name("Tom Cole", L_EN),
)


def test_only_the_primary_name_is_a_label_and_every_name_finds_the_record() -> None:
    person = record(HEADING, THOMAS, TOM)
    assert labels_from_record(person, "en", KNOWN) == ({"en": "Thomas Cole"}, "Thomas Cole")
    assert derive_label(person, "en", KNOWN) == "Thomas Cole"
    assert seen(person, "en", "fr") == ["Thomas Cole", "Thomas Cole"]
    assert set(search_names(person)) == {"Cole, T.", "Thomas Cole", "Tom Cole"}


def test_two_primary_names() -> None:
    person = record(name("Cole, T.", types=(PRIMARY,)), THOMAS, TOM)
    labels, _ = labels_from_record(person, "en", KNOWN)
    assert labels == {"und": "Cole, T.", "en": "Thomas Cole"}
    assert seen(person, "en", "fr") == ["Thomas Cole", "Cole, T."]


def test_no_primary_name() -> None:
    person = record(HEADING, name("Thomas Cole", L_EN), TOM)
    labels, _ = labels_from_record(person, "en", KNOWN)
    assert labels == {"und": "Cole, T.", "en": "Thomas Cole"}


def test_a_name_counts_for_each_of_its_languages() -> None:
    languages = [AAT + CODES[code] for code in ("de", "en", "es", "fr", "pt", "nl")]
    concept = record(
        name("angiosperms", types=(L_PN,)), name("Paracryphiaceae", *languages, types=(L_PN,))
    )
    labels, default = labels_from_record(concept, "en", KNOWN)
    assert labels == {"und": "angiosperms", **dict.fromkeys(CODES, "Paracryphiaceae")}
    assert default == "Paracryphiaceae"
    assert seen(concept, "en", "fr", "de", "ja") == [*["Paracryphiaceae"] * 3, "angiosperms"]


# -- sidecars --------------------------------------------------------------------------------------


def built(
    dataset_id: str, *names: dict[str, Any], label_language: str = "en"
) -> tuple[dict[str, str], str]:
    """``labels`` and ``default_label`` of the row of an entity of a sidecar dataset."""
    kind = "Person" if dataset_id == "ulan" else "Type"
    document = {"id": f"http://vocab.getty.edu/{dataset_id}/1", "type": kind}
    entity = build_entity(
        {**document, "identified_by": list(names)},
        dataset_id=dataset_id,
        graph="urn:graph:sidecar:test",
        context_version=1,
        label_language=label_language,
    )
    assert isinstance(entity, BuiltEntity)
    return json.loads(entity.labels), entity.default_label


def tagged(content: str, notation: str | None, *types: str) -> dict[str, Any]:
    language = {"id": f"https://ex.org/lang/{notation}", "type": "Language", "notation": notation}
    return {**name(content, types=types), "language": [language] if notation else []}


PRESS: Final = (
    tagged("presses, metal", "en-US", f"{TERM}AlternateDescriptor"),
    tagged("Metallpresse", "de", f"{TERM}AlternateDescriptor"),
    tagged("metal presses", "en-US", PRIMARY, f"{TERM}Descriptor"),
    tagged("Metallpressen", "de", f"{TERM}Descriptor"),
    tagged("presse à métal", "fr", f"{TERM}AlternateDescriptor"),
    tagged("metaalpers", "nl"),
    tagged("metaalpersen", "nl"),
)


def test_an_aat_concept_has_its_best_term_in_each_language() -> None:
    labels, default = built("aat", *PRESS)
    assert labels == {
        "en-US": "metal presses",
        "en": "metal presses",
        "de": "Metallpressen",
        "fr": "presse à métal",
        "nl": "metaalpers",
    }
    assert default == "metal presses"


@pytest.mark.parametrize(
    ("label_language", "default"),
    [("de", "Metallpressen"), ("fr", "presse à métal"), ("ja", "metal presses")],
)
def test_the_default_label_of_an_aat_concept(label_language: str, default: str) -> None:
    assert built("aat", *PRESS, label_language=label_language)[1] == default


def test_the_marked_term_is_the_default_before_another_english_one() -> None:
    labels, default = built(
        "aat",
        tagged("colour", "en-GB", f"{TERM}Descriptor"),
        tagged("color", "en-US", PRIMARY, f"{TERM}Descriptor"),
    )
    assert (labels, default) == (
        {"en-GB": "colour", "en-US": "color", "en": "color"},
        "color",
    )
    assert resolve_label(labels, default, ["fr", "und", "en"]) == "color"


def test_plain_english_is_the_marked_term_and_not_an_abbreviation() -> None:
    """Issue #375: ``m/s`` is tagged ``en``, the preferred term ``en-US``."""
    labels, _ = built(
        "aat",
        tagged("m/s", "en", f"{TERM}AlternateDescriptor"),
        tagged("metres per second", "en-GB", f"{TERM}AlternateDescriptor"),
        tagged("meters per second", "en-US", PRIMARY, f"{TERM}Descriptor"),
    )
    assert [match_label(labels, [tag]) for tag in ("en", "en-US", "en-GB")] == [
        "meters per second",
        "meters per second",
        "metres per second",
    ]


@pytest.mark.parametrize("dataset_id", ["ulan", "tgn"])
def test_ulan_and_tgn_have_their_primary_names_only(dataset_id: str) -> None:
    names = (tagged("Beate Knapp", "en"), tagged("Knapp, Beate", None, PRIMARY))
    assert built(dataset_id, *names) == ({"und": "Knapp, Beate"}, "Knapp, Beate")


@pytest.mark.parametrize("dataset_id", ["geonames", "wikidata"])
def test_other_datasets_keep_a_name_in_every_language(dataset_id: str) -> None:
    names = (
        tagged("Cologne", "en"),
        tagged("Colonia", "es"),
        tagged("Koelle", "de"),
        tagged("Köln", "de", PRIMARY),
    )
    labels, default = built(dataset_id, *names)
    assert labels == {"en": "Cologne", "es": "Colonia", "de": "Köln"}
    assert default == "Cologne"
    assert built(dataset_id, *names, label_language="ja")[1] == "Köln"
