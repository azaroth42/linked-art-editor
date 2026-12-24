"""The queries of faceted search over the search triples (ADR-0074; contract 2.20d §2.6).

Every published record has a few triples made for searching (``lae.rdf.search_form``): its class,
the values of the reference facets, its folded words, its first and last year. A search is a list
of conditions on those, so no query here walks a path or reads a name. ``lae.search.facets`` (the
endpoints) and ``lae.batch.selection`` (Open in Grid) send them; whether an index has the triples
at all is ``lae.sync.search_graph.SearchVersions``'s question, asked first.

**Conditions** (``conditions``): the records that have

- every word of ``q``, each anywhere in the record's names. The words are folded as the index's
  are (``lae.autocomplete.fold``). The last one may be unfinished: from ``MIN_PREFIX`` characters
  on it matches every word that begins with it;
- for each filter, one of its values; ``has_iiif``; dates that overlap ``date_from``-``date_to``.

**The rules** of the texts, measured in ``docs/spikes/2026-12-perf-qlever.md``:

1. a prefix is a range (``?w >= "p" && ?w < "p\\uFFFF"``), never ``STRSTARTS`` or ``REGEX``;
2. every range and every ``VALUES`` stands in a ``SELECT DISTINCT ?s`` of its own: written flat,
   a dated search takes seconds. **The range of a prefix first gives the words** (a sub-select
   grouped by ``?w``), **then the records that have one of them.** Asked for the records at
   once, QLever 0.7.0 reads an index of fewer than about 16,000 records by subject and compares
   every word of every record as text: 0.5 to 2 s for each new prefix, measured, where this
   form takes 4 ms. An index too large for that was never affected, and pays 5 to 7 ms more
   for a prefix that a million records match;
3. every ``ORDER BY`` ends in a unique key, so that pages do not overlap;
4. **every condition gives each** ``?s`` **at most once**, which is why nothing is counted
   ``DISTINCT``. A new condition must keep this;
5. values reach the text only through ``iri``, ``string_literal`` or ``int``.

No graph is named: the predicates exist only in the search graph, and QLever's default dataset is
the union of all graphs.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from lae.autocomplete.fold import fold_words
from lae.rdf.search_form import REFERENCE_FACETS, SEARCH_NS
from lae.sparql import iri, string_literal

PAGE_SIZE: Final = 20
"""Results per page."""

MAX_WORDS: Final = 8
"""Words of ``q`` used; the rest are ignored."""

MIN_PREFIX: Final = 2
"""A last word shorter than this is matched whole rather than as a prefix."""

FACET_LIMIT: Final = 50
"""Values listed per facet, most frequent first."""

CLASS_FACET: Final = "class"
HAS_IIIF_FACET: Final = "has_iiif"
FACET_ORDER: Final = (CLASS_FACET, *REFERENCE_FACETS, HAS_IIIF_FACET)
"""The facets QLever counts, in the order they are answered."""

_PREFIX: Final = f"PREFIX ix: {iri(SEARCH_NS)}\n"
_ANY_RECORD: Final = "?s ix:record ?c ."
_AFTER_EVERY_WORD: Final = "\uffff"
"""Sorts after every character of a folded word."""


@dataclass(frozen=True, slots=True)
class SearchFilters:
    """What a search filters by. ``classes`` are class names as given by a caller, and class IRIs
    once ``lae.search.facets.checked_filters`` has checked them, as the queries here need them."""

    classes: tuple[str, ...] = ()
    classified_as: tuple[str, ...] = ()
    made_of: tuple[str, ...] = ()
    carried_out_by: tuple[str, ...] = ()
    language: tuple[str, ...] = ()
    has_iiif: bool = False
    date_from: int | None = None
    date_to: int | None = None
    status: tuple[str, ...] = ()

    def references(self, name: str) -> tuple[str, ...]:
        """The values of the reference facet ``name``."""
        values: tuple[str, ...] = getattr(self, name)
        return values

    def without(self, name: str) -> SearchFilters:
        """These filters without facet ``name``'s own (to count that facet)."""
        if name == CLASS_FACET:
            return replace(self, classes=())
        if name == HAS_IIIF_FACET:
            return replace(self, has_iiif=False)
        if name in REFERENCE_FACETS:
            cleared: dict[str, Any] = {name: ()}
            return replace(self, **cleared)
        raise ValueError(f"no facet {name!r}")


def search_words(q: str) -> list[str]:
    """The words of ``q`` a search asks for, folded: each once, at most ``MAX_WORDS``."""
    words = list(dict.fromkeys(fold_words(q)))[:MAX_WORDS]
    for word in words:
        # What folding promises; a query must never carry anything else as a word.
        assert all(unicodedata.category(char)[0] in "LNM" for char in word), word
    return words


def _distinct(pattern: str) -> str:
    return f"{{ SELECT DISTINCT ?s WHERE {{ {pattern} }} }}"


def _one_of(predicate: str, values: Sequence[str]) -> str:
    if len(values) == 1:
        return f"?s ix:{predicate} {iri(values[0])} ."
    listed = " ".join(iri(value) for value in sorted(values))
    return _distinct(f"VALUES ?x {{ {listed} }} ?s ix:{predicate} ?x")


def conditions(words: Sequence[str], filters: SearchFilters) -> list[str]:
    """The patterns a record must match, each giving every ``?s`` at most once (``[]``: any)."""
    whole, unfinished = list(words), ""
    if whole and len(whole[-1]) >= MIN_PREFIX:
        unfinished = whole.pop()
    found = [f"?s ix:word {string_literal(word)} ." for word in whole]
    if unfinished:
        start, end = string_literal(unfinished), string_literal(unfinished + _AFTER_EVERY_WORD)
        words_in_range = (
            f"{{ SELECT ?w WHERE {{ ?x ix:word ?w . FILTER(?w >= {start} && ?w < {end}) }} "
            "GROUP BY ?w }"
        )
        found.append(_distinct(f"{words_in_range} ?s ix:word ?w"))
    if filters.classes:
        found.append(_one_of("record", filters.classes))
    for name in REFERENCE_FACETS:
        if values := filters.references(name):
            found.append(_one_of(name, values))
    if filters.has_iiif:
        found.append("?s ix:has_iiif true .")
    if filters.date_to is not None:
        found.append(_distinct(f"?s ix:begin ?b . FILTER(?b <= {int(filters.date_to)})"))
    if filters.date_from is not None:
        found.append(_distinct(f"?s ix:end ?e . FILTER(?e >= {int(filters.date_from)})"))
    return found


def _matching(words: Sequence[str], filters: SearchFilters) -> str:
    return " ".join(conditions(words, filters) or [_ANY_RECORD])


def page_query(
    words: Sequence[str], filters: SearchFilters, page: int, page_size: int = PAGE_SIZE
) -> str:
    """One page of matching records, ``?s``: with words the shortest labels first."""
    matching, order = _matching(words, filters), "?s"
    if words:
        matching, order = f"{matching} ?s ix:len ?len", "?len ?s"
    return (
        f"{_PREFIX}SELECT ?s WHERE {{ {matching} }} ORDER BY {order} "
        f"LIMIT {int(page_size)} OFFSET {(int(page) - 1) * int(page_size)}"
    )


def total_query(words: Sequence[str], filters: SearchFilters) -> str:
    """How many records match: ``?total``."""
    return f"{_PREFIX}SELECT (COUNT(?s) AS ?total) WHERE {{ {_matching(words, filters)} }}"


def facet_query(name: str, words: Sequence[str], filters: SearchFilters) -> str:
    """The values of facet ``name`` (``?facet``) and how many of the records matching ``words``
    and every filter but ``name``'s own have each (``?count``); for ``has_iiif`` one ``?count``."""
    others = conditions(words, filters.without(name))
    if name == HAS_IIIF_FACET:
        where = " ".join([*others, "?s ix:has_iiif true"])
        return f"{_PREFIX}SELECT (COUNT(?s) AS ?count) WHERE {{ {where} }}"
    predicate = "record" if name == CLASS_FACET else name
    where = " ".join([*others, f"?s ix:{predicate} ?facet"])
    return (
        f"{_PREFIX}SELECT ?facet (COUNT(?s) AS ?count) WHERE {{ {where} }} "
        f"GROUP BY ?facet ORDER BY DESC(?count) ?facet LIMIT {FACET_LIMIT}"
    )


def selection_query(words: Sequence[str], filters: SearchFilters, limit: int) -> str:
    """The matching records in ascending order, at most ``limit`` and one more to notice more."""
    where = _matching(words, filters)
    return f"{_PREFIX}SELECT ?s WHERE {{ {where} }} ORDER BY ?s LIMIT {int(limit) + 1}"
