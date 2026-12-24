"""What an entity is found and shown by, and the rows of the names tables (contract §2.3)."""

from __future__ import annotations

from typing import Any

import pytest

from lae.api.records import RECORD_TYPES
from lae.autocomplete.facts import (
    CLASS_CODES,
    CONCEPT_TYPES,
    MAX_LEN,
    NO_CLASS,
    NOT_AT_START,
    class_code,
    facts_of,
    index_rows,
    life_dates,
    search_names,
    year_of,
)
from lae.autocomplete.fold import MAX_KEY_CHARS, MAX_NAME_CHARS, MAX_WORD_CHARS

URI = "https://data.test/id/1"


def named(content: Any) -> dict[str, Any]:
    return {"type": "Name", "content": content}


def test_class_codes() -> None:
    """Pinned: the numbers are in every database. Append, never change."""
    assert set(CLASS_CODES) == set(RECORD_TYPES)
    assert CLASS_CODES == {
        "HumanMadeObject": 1,
        "Person": 2,
        "Group": 3,
        "Place": 4,
        "Type": 5,
        "Language": 6,
        "Material": 7,
        "Currency": 8,
        "MeasurementUnit": 9,
        "VisualItem": 10,
        "LinguisticObject": 11,
        "DigitalObject": 12,
        "Set": 13,
        "Activity": 14,
        "Event": 15,
        "Period": 16,
        "PropositionalObject": 17,
    }
    assert class_code("Person") == 2
    assert class_code("Name") == NO_CLASS == 0


def test_search_names() -> None:
    record = {
        "id": URI,
        "_label": "Rembrandt (painter)",
        "identified_by": [
            named("Rembrandt van Rijn"),
            {"type": "Identifier", "content": "500011051"},
            named("  "),
            named("Rembrandt"),
            named("Rembrandt van Rijn"),
        ],
    }
    assert search_names(record) == ("Rembrandt van Rijn", "Rembrandt", "Rembrandt (painter)")
    # One object instead of a list, and a _label that is one of the names.
    assert search_names({"id": URI, "_label": "One", "identified_by": named("One")}) == ("One",)
    # Never the URI, though it is the default label of a record without a name.
    assert search_names({"id": URI, "_label": " "}) == ()
    assert search_names({"id": URI}) == ()
    # What PostgreSQL cannot store, and what is cut.
    assert search_names({"id": URI, "_label": "a\x00b"}) == ("ab",)
    assert search_names({"id": URI, "_label": "x" * 5_000}) == ("x" * MAX_NAME_CHARS,)


def timespan(**bounds: Any) -> dict[str, Any]:
    return {"type": "TimeSpan", **bounds}


def test_dates() -> None:
    person = {
        "id": URI,
        "born": {
            "timespan": [
                timespan(begin_of_the_begin="1606-07-15T00:00:00Z"),
                timespan(begin_of_the_begin="1605-01-01T00:00:00Z"),
            ]
        },
        "died": [
            {"timespan": timespan(end_of_the_end="1669-10-04T23:59:59Z")},
            {"timespan": timespan(end_of_the_end=["1670-01-01T00:00:00Z", "no date"])},
        ],
    }
    facts = facts_of("Person", person)
    assert (facts.born, facts.died, facts.parents) == ("1605", "1670", None)
    assert facts_of("Group", person)[1:] == (None, None, None)  # only a Person has them
    ancient = {"born": {"timespan": timespan(begin_of_the_begin="-0043-03-15T00:00:00Z")}}
    assert facts_of("Person", ancient)[1:] == ("-43", None, None)
    assert facts_of("Person", {"born": {"timespan": None}, "died": "x"})[1:] == (None, None, None)


@pytest.mark.parametrize("type_name", sorted(CONCEPT_TYPES))
def test_parents_of_a_concept(type_name: str) -> None:
    record = {
        "broader": {"id": "urn:b", "type": "Type", "_label": "Broad"},
        "part_of": [{"id": "urn:a", "type": "Type"}, {"id": "urn:b", "type": "Type"}],
    }
    assert facts_of(type_name, record).parents == {"urn:a": None, "urn:b": "Broad"}


def test_parents_of_a_place() -> None:
    record = {
        "part_of": [
            {"id": "urn:nl", "type": "Place", "_label": "Netherlands"},
            {"type": "Place", "_label": "an embedded place"},  # no id: nothing to look up
            "urn:text",
        ],
        "broader": {"id": "urn:no"},
    }
    assert facts_of("Place", record).parents == {"urn:nl": "Netherlands"}
    assert facts_of("Person", record).parents is None
    assert facts_of("Place", {}).parents is None


@pytest.mark.parametrize(
    ("value", "year"),
    [
        ("1606-07-15T00:00:00Z", "1606"),
        ("0800-01-01T00:00:00Z", "800"),
        ("-0043-03-15T00:00:00Z", "-43"),
        ("0000-01-01T00:00:00Z", "0"),
        ("12345-01-01T00:00:00Z", "12345"),
        ("9" * 5_000 + "-01-01", None),
        ("not a date", None),
        (1606, None),
        (None, None),
    ],
)
def test_year_of(value: object, year: str | None) -> None:
    assert year_of(value) == year


def test_life_dates() -> None:
    assert life_dates("1606", "1669") == "1606–1669"
    assert life_dates("1606", None) == "1606–"
    assert life_dates(None, "1669") == "–1669"
    assert life_dates("-43", "17") == "-43–17"
    assert life_dates(None, None) is None


def test_index_rows() -> None:
    names, words = index_rows(["Rijn, Rembrandt van", "Rembrandt van Rijn", "Rembrandt"], 2)
    assert {(row.key, row.len) for row in names} == {
        ("rijn rembrandt van", 18),
        ("rembrandt van rijn", 18),
        ("rembrandt", 9),
    }
    assert "'~2'" in names[0].lexemes and "'rijn'" in names[0].lexemes
    # The best over the names: first in one name counts though it is third in another.
    assert {row.word: row.rank for row in words} == {
        "rijn": 18,
        "rembrandt": 9,
        "van": NOT_AT_START + 18,
    }
    assert index_rows(["Rembrandt"], NO_CLASS) == ([], [])
    assert index_rows(["---", ""], 2) == ([], [])


def test_equal_keys_keep_the_shortest() -> None:
    same = "word " * 60  # 299 characters: the key is cut
    names, _ = index_rows([same + "and then some more", same, "O'K", "O K"], 5)
    assert [(row.key, row.len) for row in names] == [(same[:MAX_KEY_CHARS], 299), ("o k", 3)]


def test_rows_stay_within_the_limits() -> None:
    names, words = index_rows(["é" * 1_540, "a" * 10_000, "word1 " * 5_000, "北" * 300], 1)
    assert all(len(row.key) <= MAX_KEY_CHARS and row.len <= MAX_LEN for row in names)
    assert all(len(row.key.encode()) <= 1_024 for row in names)
    assert all(len(row.word) <= MAX_WORD_CHARS for row in words)
