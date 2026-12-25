"""What an entity can be found by, and the rows of the names tables (contract §2.3).

Pure functions. ``facts_of`` reads a Linked Art document (a record's published data, or a sidecar
record after ``clean_ids``); ``index_rows`` turns the names of an entity into the rows of
``autocomplete_names`` and ``autocomplete_words``, and depends on nothing but its arguments and
``FOLD_VERSION``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any, Final, NamedTuple

from lae.autocomplete.fold import MAX_KEY_CHARS, MAX_NAME_CHARS, fold_words, name_key
from lae.labels.extract import iter_name_nodes

CLASS_CODES: Final[dict[str, int]] = {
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
"""Record class → the number stored for it. Append only: a number is never changed or reused,
because the rows of every database hold it."""

NO_CLASS: Final = 0
"""The class nobody can ask for: an entity whose type is not a record class. It has no rows."""

PERSON: Final = "Person"
PLACE: Final = "Place"
CONCEPT_TYPES: Final = frozenset({"Type", "Language", "Material", "Currency", "MeasurementUnit"})
"""Classes whose ``part_of`` is ``skos:broader`` in the pinned context, as ``broader`` is."""

NOT_AT_START: Final = 1_000_000
"""Added to the rank of a match that is not at the start of a name (longer than any name)."""

MAX_LEN: Final = 32_000
"""Largest ``autocomplete_names.len`` (a ``smallint``)."""

MAX_YEAR_DIGITS: Final = 12
"""A longer "year" is not a year; ``int`` refuses thousands of digits."""

_YEAR: Final = re.compile(r"\s*(-?)0*(\d+)-")
"""The (astronomical) year of an ``xsd:dateTime`` lexical form, without leading zeros."""


class EntityFacts(NamedTuple):
    """What ``autocomplete_entities`` holds of an entity besides its URI and class."""

    names: tuple[str, ...]
    """Every name, as written (``search_names``)."""
    born: str | None = None
    died: str | None = None
    parents: dict[str, str | None] | None = None
    """Parent URI → the ``_label`` the document gives it."""


class NameRow(NamedTuple):
    """A row of ``autocomplete_names``, without its entity."""

    class_code: int
    len: int
    key: str
    lexemes: str
    """The ``tsvector`` as text."""


class WordRow(NamedTuple):
    """A row of ``autocomplete_words``, without its entity."""

    rank: int
    class_code: int
    word: str


def class_code(type_name: str) -> int:
    """The stored number of a class (``NO_CLASS`` if it is not a record class)."""
    return CLASS_CODES.get(type_name, NO_CLASS)


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    return [] if value is None else [value]


def _objects(value: Any) -> Iterator[Mapping[str, Any]]:
    return (item for item in _as_list(value) if isinstance(item, Mapping))


def stored_name(text: str) -> str:
    """``text`` as ``names`` holds it: cut, and without U+0000, which PostgreSQL cannot store."""
    return text.replace("\x00", "")[:MAX_NAME_CHARS]


def distinct_names(texts: Iterable[str]) -> tuple[str, ...]:
    """The stored forms of the non-blank ``texts``, each once, in order."""
    return tuple(dict.fromkeys(stored_name(text) for text in texts if text.strip()))


def search_names(jsonld: Mapping[str, Any]) -> tuple[str, ...]:
    """Every name an entity is found by: its ``Name`` entries, then its root ``_label``.

    Never its URI, which ``entity_labels.default_label`` falls back to.
    """
    names = [name["content"] for name in iter_name_nodes(jsonld)]
    label = jsonld.get("_label")
    if isinstance(label, str):
        names.append(label)
    return distinct_names(names)


def year_of(value: Any) -> str | None:
    """The year of an ``xsd:dateTime`` lexical form (``-43`` for 44 BCE), else ``None``."""
    if not isinstance(value, str):
        return None
    match = _YEAR.match(value)
    if match is None or len(match[2]) > MAX_YEAR_DIGITS:
        return None
    sign, digits = match.groups()
    return f"-{digits}" if sign and digits != "0" else digits


def life_dates(born: str | None, died: str | None) -> str | None:
    """``born–died`` (years as ``year_of`` gives them); ``None`` if neither is known."""
    return f"{born or ''}–{died or ''}" if born or died else None


def _years(events: Any, bound: str) -> list[str]:
    """The years of ``bound`` in the time-spans of ``events``; any level may be a list."""
    return [
        year
        for event in _objects(events)
        for timespan in _objects(event.get("timespan"))
        for value in _as_list(timespan.get(bound))
        if (year := year_of(value)) is not None
    ]


def _parents(entries: Iterable[Any]) -> dict[str, str | None] | None:
    parents: dict[str, str | None] = {}
    for entry in entries:
        for parent in _objects(entry):
            uri, label = parent.get("id"), parent.get("_label")
            if not isinstance(uri, str) or not uri or "\x00" in uri:
                continue
            usable = isinstance(label, str) and label.strip()
            if parents.get(uri) is None:
                parents[uri] = stored_name(label) if usable else None  # type: ignore[arg-type]
    return parents or None


def facts_of(type_name: str, jsonld: Mapping[str, Any]) -> EntityFacts:
    """The facts of an entity of class ``type_name`` described by ``jsonld``."""
    born = died = parents = None
    if type_name == PERSON:
        born = min(_years(jsonld.get("born"), "begin_of_the_begin"), key=int, default=None)
        died = max(_years(jsonld.get("died"), "end_of_the_end"), key=int, default=None)
    elif type_name == PLACE:
        parents = _parents([jsonld.get("part_of")])
    elif type_name in CONCEPT_TYPES:
        parents = _parents([jsonld.get("part_of"), jsonld.get("broader")])
    return EntityFacts(search_names(jsonld), born, died, parents)


def class_lexeme(code: int) -> str:
    """The lexeme that marks a name's class; ``~`` is in no folded word."""
    return f"~{code}"


def index_rows(names: Iterable[str], code: int) -> tuple[list[NameRow], list[WordRow]]:
    """The rows of an entity with these ``names`` and class ``code``.

    One ``NameRow`` for each distinct (cut) key, the shortest name of those that share one; one
    ``WordRow`` for each distinct word, with its best rank over the names: the name's length, plus
    ``NOT_AT_START`` unless the word is its first.
    """
    if code == NO_CLASS:
        return [], []
    keys: dict[str, NameRow] = {}
    ranks: dict[str, int] = {}
    for name in names:
        words = fold_words(name)
        if not words:
            continue
        whole = name_key(words)
        length = min(len(whole), MAX_LEN)
        key = whole[:MAX_KEY_CHARS]
        kept = keys.get(key)
        if kept is None or length < kept.len:
            keys[key] = NameRow(code, length, key, _tsvector(words, code))
        for position, word in enumerate(words):
            rank = length + (NOT_AT_START if position else 0)
            if rank < ranks.get(word, rank + 1):
                ranks[word] = rank
    return list(keys.values()), [WordRow(rank, code, word) for word, rank in ranks.items()]


def _tsvector(words: Sequence[str], code: int) -> str:
    """The words and the class as ``tsvector`` input: words hold no quote or backslash."""
    return " ".join(f"'{lexeme}'" for lexeme in dict.fromkeys((*words, class_lexeme(code))))
