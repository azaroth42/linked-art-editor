"""The parts of the searches that need neither Postgres nor QLever: query text, order, codes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lae.api.errors import ApiError
from lae.api.records import RECORD_TYPES
from lae.autocomplete.facts import NOT_AT_START
from lae.search.autocomplete import AUTOCOMPLETE_CODES, Hit, display_order, requested_types
from lae.search.common import (
    SEARCH_CODES,
    LabelRow,
    class_iris,
    collect_context,
    like_escape,
    normalize_query,
    parent_label,
    query_words,
    rank_key,
    with_locale,
)
from lae.search.facets import FACET_CODES

ERRORS_JSON = Path(__file__).resolve().parents[3] / "frontend/public/locales/en/errors.json"
CRM = "http://www.cidoc-crm.org/cidoc-crm/"
PERSON = f"{CRM}E21_Person"


def test_every_code_has_an_english_message() -> None:
    messages: dict[str, str] = json.loads(ERRORS_JSON.read_text())
    expected = {*SEARCH_CODES, *FACET_CODES, *AUTOCOMPLETE_CODES}
    assert {key for key in messages if key.startswith("LAE-SEARCH-")} == expected


@pytest.mark.parametrize(
    ("q", "normalized", "words"),
    [
        ("rem", "rem", ["rem"]),
        ("  Rembrandt   van ", "Rembrandt van", ["rembrandt", "van"]),
        ("van-Gogh", "van-Gogh", ["van", "gogh"]),
        ("O'Keeffe", "O'Keeffe", ["o", "keeffe"]),
        ("Aíyina", "Aíyina", ["aíyina"]),
        ("18th–19th", "18th–19th", ["18th", "19th"]),
        ('" } ; DROP ALL', '" } ; DROP ALL', ["drop", "all"]),
        ("snake_case", "snake_case", ["snake", "case"]),
        ("--", "--", []),
    ],
)
def test_query_words(q: str, normalized: str, words: list[str]) -> None:
    assert normalize_query(q) == normalized
    assert query_words(normalized) == words


def test_rank_key_prefers_labels_that_start_with_the_query_then_short_ones() -> None:
    assert rank_key("Rembrandt", "rem") == 9
    assert rank_key("REMBRANDT", "rem") == 9
    assert rank_key("Night Watch by Rembrandt", "rem") == NOT_AT_START + 24
    labels = ["Night Watch by Rembrandt", "Rembrandt van Rijn", "remains", "Rembrandt"]
    assert sorted(labels, key=lambda label: rank_key(label, "rem")) == [
        "remains",
        "Rembrandt",
        "Rembrandt van Rijn",
        "Night Watch by Rembrandt",
    ]


def test_like_escape() -> None:
    assert like_escape("100%_off\\") == "100\\%\\_off\\\\"
    assert like_escape("plain") == "plain"


def test_class_iris_cover_every_record_type() -> None:
    iris = class_iris(1)
    assert set(iris) == set(RECORD_TYPES)
    assert iris["Person"] == PERSON
    assert iris["Place"] == f"{CRM}E53_Place"
    assert iris["Type"] == f"{CRM}E55_Type"


def test_display_order_puts_the_most_used_first_within_prefix_matches() -> None:
    hits = [
        Hit("urn:short", "Type", 5),
        Hit("urn:used", "Type", 8),
        Hit("urn:tie", "Type", 8),
        Hit("urn:word", "Type", NOT_AT_START + 9),
    ]
    usage = {"urn:used": 120, "urn:word": 900, "urn:short": 3}
    ordered = display_order(hits, usage)
    # A label starting with q still beats a better used one that only has a word starting with it.
    assert [hit.uri for hit in ordered] == ["urn:used", "urn:short", "urn:tie", "urn:word"]
    assert display_order(hits, {}) == sorted(hits, key=lambda hit: (hit.rank, hit.uri))


def test_collect_context() -> None:
    rows = [
        {"entity": "urn:p", "birth": "1606-01-01T00:00:00Z", "death": None},
        {"entity": "urn:p", "birth": "1606-01-01T00:00:00Z", "death": "1669-01-01T00:00:00Z"},
        {"entity": "urn:place", "parent": "urn:nl", "parentLabel": None},
        {"entity": "urn:place", "parent": "urn:nl", "parentLabel": "Netherlands"},
        {"entity": "urn:type", "parent": None},
        {"entity": None},
    ]
    found = collect_context(rows)
    assert found["urn:p"].births == {"1606-01-01T00:00:00Z"}
    assert found["urn:p"].deaths == {"1669-01-01T00:00:00Z"}
    assert found["urn:place"].parents == {"urn:nl": "Netherlands"}
    assert found["urn:type"].parents == {}
    assert set(found) == {"urn:p", "urn:place", "urn:type"}


def test_parent_label_prefers_parents_that_are_entities_here() -> None:
    """Of several parents the first in the alphabet, but one with a row before one that the
    document only names: ``<`` sorts before every letter, and so did every AAT guide term."""
    rows = {
        "urn:surrey": LabelRow("urn:surrey", "Place", {"fr": "Comté"}, "Surrey", "tgn", 0),
        "urn:jamaica": LabelRow("urn:jamaica", "Place", {}, "Jamaica", "tgn", 0),
    }
    both = {"urn:surrey": "stale", "urn:guide": "<a guide term>", "urn:kingston": "Kingston"}
    assert parent_label(both, rows, ["en"]) == "Surrey"
    assert parent_label(both, rows, ["fr"]) == "Comté"
    assert parent_label({**both, "urn:jamaica": None}, rows, ["en"]) == "Jamaica"
    # No parent has a row: the labels the document gives, the first of them.
    named = {"urn:guide": "<a guide term>", "urn:kingston": "Kingston", "urn:bare": None}
    assert parent_label(named, rows, ["en"]) == "<a guide term>"
    assert parent_label({"urn:bare": None}, rows, ["en"]) is None
    assert parent_label({}, rows, ["en"]) is None


def test_requested_types() -> None:
    assert requested_types(None) == sorted(RECORD_TYPES)
    assert requested_types(" ") == sorted(RECORD_TYPES)
    assert requested_types("Person, Group,,Person") == ["Person", "Group"]
    with pytest.raises(ApiError) as info:
        requested_types("Person,Name")
    assert info.value.code == "LAE-SEARCH-002"
    assert info.value.params["type"] == "Name"


def test_with_locale() -> None:
    assert with_locale(["fr", "en"], None) == ["fr", "en"]
    assert with_locale(["fr", "en"], "de-at") == ["de-AT", "fr", "en"]
    assert with_locale(["fr", "en"], "en") == ["en", "fr"]
    assert with_locale(["fr", "en"], "not a tag!") == ["fr", "en"]
