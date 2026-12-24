"""The query shapes the spike compares: input of ``make_inputs.py`` -> named SPARQL queries.

``today`` is exactly what ``lae.search`` builds; the others change one thing each. The names of the
parts are ``page``, ``total`` and ``f_<facet>``.

Runs at commit ``d19fa34`` or earlier: it imports functions that issue #304 removed from
``lae.search.autocomplete``. It is kept as the record of the spike and not maintained.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Final

from lae.search import autocomplete, facets
from lae.search.facets import FACET_ORDER, SearchFilters
from lae.settings import Settings

CONTEXT: Final[int] = Settings.model_fields["context_version"].default
CLASS_IRIS: Final = autocomplete.class_iris(CONTEXT)
ALL_CLASSES: Final = sorted(CLASS_IRIS.values())
_REGEX: Final = re.compile(
    r"\s*FILTER\s*\(\s*!REGEX\(STR\(\?(?:s|entity)\), \"[^\"]*\"\)\s*\)\s*\.?"
)

_CONTAINS_ENTITY: Final = re.compile(r"\?ctx ql:contains-entity \?text \.")
_CONTAINS_WORD: Final = re.compile(r'\?ctx ql:contains-word "([^"*]*)\*" \.')

Item = dict[str, Any]
Queries = dict[str, str]


def filters_of(item: Item) -> SearchFilters:
    return SearchFilters(
        classes=tuple(CLASS_IRIS[c] for c in item.get("classes", [])),
        classified_as=tuple(item.get("classified_as", [])),
        date_from=item.get("date_from"),
        date_to=item.get("date_to"),
    )


def without_regex(queries: Queries) -> Queries:
    found = {}
    for name, sparql in queries.items():
        text, count = _REGEX.subn("\n", sparql)
        if not count:
            raise ValueError(f"no node filter in {name}")
        found[name] = text
    return found


# --- today ---------------------------------------------------------------------------------------


def today(item: Item) -> Queries:
    words, filters = facets.search_words(item["q"]), filters_of(item)
    return {
        "page": facets.build_page_query(words, filters, ALL_CLASSES, item["page"]),
        "total": facets.build_total_query(words, filters, ALL_CLASSES),
        **{
            f"f_{name}": facets.build_facet_query(name, words, filters, ALL_CLASSES)
            for name in FACET_ORDER
        },
    }


def no_regex(item: Item) -> Queries:
    return without_regex(today(item))


def has_word_prefix(item: Item) -> Queries:
    """``today`` with the last word looked up by ``ql:has-word`` instead of the text index."""
    found = {}
    for name, sparql in today(item).items():
        text = _CONTAINS_ENTITY.sub("", sparql)
        found[name] = _CONTAINS_WORD.sub(
            lambda match: f"?text ql:has-word ?w . {prefix_filter(match[1])} ", text
        )
    return found


def ac_today(item: Item) -> Queries:
    q = autocomplete.normalize_query(item["q"])
    classes = [CLASS_IRIS[t] for t in item["types"]]
    sparql = autocomplete.build_search_query(autocomplete.query_words(q), q.lower(), classes, 20)
    return {"page": sparql}


def ac_no_regex(item: Item) -> Queries:
    return without_regex(ac_today(item))


# --- one change at a time, on the current index ---------------------------------------------------


def _page(item: Item, *, regex: bool) -> str:
    """``today``'s page query without GROUP BY and ranking: distinct URIs only."""
    words, filters = facets.search_words(item["q"]), filters_of(item)
    where = facets.where_pattern(words, filters, ALL_CLASSES).get_text()
    if not regex:
        where = _REGEX.sub("\n", where)
    prefixes = "".join(prefix.get_text() for prefix in facets.PREFIXES)
    order = "" if words else "ORDER BY ?s "
    offset = (item["page"] - 1) * facets.PAGE_SIZE
    return f"{prefixes}SELECT DISTINCT ?s WHERE {where} {order}LIMIT 20 OFFSET {offset}"


def uris_only(item: Item) -> Queries:
    return {"page": _page(item, regex=True)}


def uris_only_no_regex(item: Item) -> Queries:
    return {"page": _page(item, regex=False)}


# --- the marker and flattened triples (``export_shape.py``) --------------------------------------

IX: Final = "PREFIX ix: <urn:lae:index:>\n"
FLAT_FACETS: Final = ("classified_as", "made_of", "carried_out_by", "language")
CAP: Final = 10_000
_RANGE: Final = re.compile('\\?w >= "([^"]*)" && \\?w < "[^"]*"')


def prefix_filter(word: str) -> str:
    """Words starting with ``word`` (accents ignored), as a range of the index.

    The comparison works on QLever's internal ids and reads no strings: U+FFFF sorts after every
    other character. ``STRSTARTS(?w, ...)`` finds the same range and then reads each word from the
    vocabulary (``flat_strstarts``), ``STRSTARTS(STR(?w), ...)`` reads every word there is, and
    ``REGEX(?w, "^...")`` misses words that came with an update.
    """
    return f'FILTER(?w >= "{word}" && ?w < "{word}\uffff")'


def _range(predicate: str, condition: str) -> str:
    """Records by a range of one predicate, as a sub-query of its own.

    Written flat, QLever may join first and filter afterwards, which reads the strings of every
    joined word: 15.6 s instead of 35 ms for ``resource*`` with dates 1900-1999.
    """
    return f"{{ SELECT DISTINCT ?s WHERE {{ ?s ix:{predicate} ?w . {condition} }} }}"


def _matching(item: Item, *, without: str = "") -> str:
    """Patterns that bind ``?s`` to each matching record once; empty when there is no criterion."""
    parts: list[str] = []
    words = facets.search_words(item["q"])
    if words:
        *whole, last = words
        if len(last) < facets.MIN_PREFIX:
            whole, last = [*whole, last], ""
        parts += [f'?s ix:word "{w}" .' for w in whole]
        if last:
            parts.append(_range("word", prefix_filter(last)))
    if without != "class":
        parts += [f"?s ix:record <{CLASS_IRIS[c]}> ." for c in item.get("classes", [])]
    if without != "classified_as":
        parts += [f"?s ix:classified_as <{v}> ." for v in item.get("classified_as", [])]
    if "date_to" in item:
        parts.append(_range("begin", f"FILTER(?w <= {item['date_to']})"))
        parts.append(_range("end", f"FILTER(?w >= {item['date_from']})"))
    return " ".join(parts)


def flat_page(item: Item) -> str:
    offset = (item["page"] - 1) * facets.PAGE_SIZE
    where = _matching(item) or "?s ix:record ?class ."
    if item["q"]:
        return (
            f"{IX}SELECT ?s WHERE {{ {where} ?s ix:len ?len }} "
            f"ORDER BY ?len ?s LIMIT 20 OFFSET {offset}"
        )
    return f"{IX}SELECT ?s WHERE {{ {where} }} ORDER BY ?s LIMIT 20 OFFSET {offset}"


def flat_total(item: Item) -> str:
    return f"{IX}SELECT (COUNT(?s) AS ?total) WHERE {{ {_matching(item) or '?s ix:record ?c'} }}"


def flat_total_capped(item: Item) -> str:
    where = _matching(item) or "?s ix:record ?c"
    return (
        f"{IX}SELECT (COUNT(?s) AS ?total) WHERE "
        f"{{ {{ SELECT ?s WHERE {{ {where} }} LIMIT {CAP + 1} }} }}"
    )


def flat_facet(name: str, item: Item) -> str:
    matching = _matching(item, without=name)
    if name == "has_iiif":
        return f"{IX}SELECT (COUNT(?s) AS ?count) WHERE {{ {matching} ?s ix:has_iiif true }}"
    predicate = "record" if name == "class" else name
    return (
        f"{IX}SELECT ?facet (COUNT(?s) AS ?count) WHERE {{ {matching} ?s ix:{predicate} ?facet }} "
        "GROUP BY ?facet ORDER BY DESC(?count) LIMIT 50"
    )


def flat(item: Item) -> Queries:
    return {
        "page": flat_page(item),
        "total": flat_total(item),
        **{f"f_{name}": flat_facet(name, item) for name in FACET_ORDER},
    }


def marker(item: Item) -> Queries:
    """``has_word_prefix`` with the marker triple in place of ``rdf:type`` and the node filter:
    what the marker alone gives, with today's texts, facet paths and grouping."""
    found = {}
    for name, sparql in without_regex(has_word_prefix(item)).items():
        text = sparql.replace("?s rdf:type ?", "?s <urn:lae:index:record> ?")
        if text == sparql:
            raise ValueError(f"no class pattern in {name}")
        found[name] = text
    return found


def flat_strstarts(item: Item) -> Queries:
    """``flat`` with the last word matched by ``STRSTARTS`` instead of a range."""
    return {name: _RANGE.sub(r'STRSTARTS(?w, "\1")', q) for name, q in flat(item).items()}


def flat_capped(item: Item) -> Queries:
    return flat(item) | {"total": flat_total_capped(item)}


VARIANTS: Final[dict[str, Callable[[Item], Queries]]] = {
    "today": today,
    "no_regex": no_regex,
    "has_word_prefix": has_word_prefix,
    "uris_only": uris_only,
    "uris_only_no_regex": uris_only_no_regex,
    "marker": marker,
    "flat": flat,
    "flat_strstarts": flat_strstarts,
    "flat_capped": flat_capped,
    "ac_today": ac_today,
    "ac_no_regex": ac_no_regex,
}
