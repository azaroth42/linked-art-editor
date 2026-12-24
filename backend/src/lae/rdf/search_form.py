"""The search triples of a record: what faceted search reads, derived from its N-Triples (ADR-0074).

Contract ``docs/contracts/2.20d-search-flattened.md`` §2.1 and §2.2. Faceted search asks QLever
for a few triples that stand directly on each published record, so that no query walks a path or
reads a literal: its class, the values of the reference facets, whether it has images, its first
and last year, each folded word of its names, and the length of its label. They live in one named
graph, ``SEARCH_GRAPH``, with predicates in ``SEARCH_NS``, and are **derived from the record's
canonical lines** (never from their index form) each time an index is built or updated; nothing
else stores them, so revisions, the change feed and the exports never contain them.

============================  ===================  =======  =====================================
predicate                     object               how many from
============================  ===================  =======  =====================================
``record``                    class IRI            1        the root's ``rdf:type`` (the first in
                                                            string order); without one the record
                                                            has no search triples at all
``classified_as``, …          IRI                  0 … n    the ends of ``REFERENCE_FACETS``
``has_iiif``                  ``true``             0, 1     the root has a ``REPRESENTATION``
``begin``, ``end``            integer              0, 1     smallest year at ``BEGIN_PATHS``,
                                                            largest at ``END_PATHS``
``word``                      plain string         0 … 5000 the folded words of its texts
``len``                       integer              0, 1     characters of its shortest label, or
                                                            of its shortest other text
============================  ===================  =======  =====================================

The index says which version of these rules it holds (``VERSION_LINE``, once per index): the
worker writes search triples only into an index with ``SEARCH_VERSION``. **Changing a rule** here
raises ``SEARCH_FORM``; changing the folding raises ``FOLD_VERSION``. Either makes every index
outdated until the next rebuild.

``search_triples`` is pure and total: any set of canonical lines gives a list, never an error.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from lae.autocomplete.fold import FOLD_VERSION, fold_text
from lae.rdf.canonical import XSD, escape_literal

SEARCH_GRAPH: Final = "urn:graph:search"
"""The named graph of the search triples."""

SEARCH_FORM: Final = 1
"""Version of the rules of this module (module docstring)."""

SEARCH_VERSION: Final = f"{SEARCH_FORM}.{FOLD_VERSION}"
"""What a current index has as its ``version``."""

SEARCH_NS: Final = "urn:lae:search:"
"""Namespace of the predicates (prefix ``ix:`` in queries)."""

SEARCH_SUBJECT: Final = "urn:lae:search"
"""Subject of the version triple."""

MAX_RECORD_WORDS: Final = 5_000
"""Different words kept of one record."""
MAX_LENGTH: Final = 32_000
"""Highest value of ``len``."""
MAX_YEAR_DIGITS: Final = 9
"""A year with more digits does not count."""

REFERENCE_FACETS: Final[Mapping[str, tuple[str, ...]]] = {
    "classified_as": ("crm:P2_has_type",),
    "made_of": ("crm:P45_consists_of",),
    "carried_out_by": (
        "crm:P14_carried_out_by",
        "crm:P108i_was_produced_by/crm:P14_carried_out_by",
        "crm:P108i_was_produced_by/crm:P9_consists_of/crm:P14_carried_out_by",
        "crm:P94i_was_created_by/crm:P14_carried_out_by",
        "crm:P94i_was_created_by/crm:P9_consists_of/crm:P14_carried_out_by",
    ),
    "language": ("crm:P72_has_language",),
}
"""Facets whose values are the IRIs at the end of one of the property paths, from the record."""

REPRESENTATION: Final = "crm:P138i_has_representation"

BEGIN_PATHS: Final = (
    "crm:P4_has_time-span/crm:P82a_begin_of_the_begin",
    "crm:P108i_was_produced_by/crm:P4_has_time-span/crm:P82a_begin_of_the_begin",
    "crm:P94i_was_created_by/crm:P4_has_time-span/crm:P82a_begin_of_the_begin",
    "crm:P98i_was_born/crm:P4_has_time-span/crm:P82a_begin_of_the_begin",
    "crm:P95i_was_formed_by/crm:P4_has_time-span/crm:P82a_begin_of_the_begin",
)
END_PATHS: Final = (
    "crm:P4_has_time-span/crm:P82b_end_of_the_end",
    "crm:P108i_was_produced_by/crm:P4_has_time-span/crm:P82b_end_of_the_end",
    "crm:P94i_was_created_by/crm:P4_has_time-span/crm:P82b_end_of_the_end",
    "crm:P100i_died_in/crm:P4_has_time-span/crm:P82b_end_of_the_end",
    "crm:P99i_was_dissolved_by/crm:P4_has_time-span/crm:P82b_end_of_the_end",
)

_CRM: Final = "http://www.cidoc-crm.org/cidoc-crm/"
_RDF_TYPE: Final = "<http://www.w3.org/1999/02/22-rdf-syntax-ns#type>"
_RDFS_LABEL: Final = "<http://www.w3.org/2000/01/rdf-schema#label>"
_INTEGER: Final = f"^^<{XSD}integer>"
_TRUE: Final = f'"true"^^<{XSD}boolean>'

_Steps = tuple[str, ...]


def _steps(path: str) -> _Steps:
    """A property path (``crm:a/crm:b``) as the predicates of the lines, in order."""
    return tuple(f"<{_CRM}{step.removeprefix('crm:')}>" for step in path.split("/"))


_FACETS: Final = {name: tuple(map(_steps, paths)) for name, paths in REFERENCE_FACETS.items()}
_BEGIN: Final = tuple(map(_steps, BEGIN_PATHS))
_END: Final = tuple(map(_steps, END_PATHS))
_CONTENT: Final = _steps("crm:P1_is_identified_by/crm:P190_has_symbolic_content")
_IMAGES: Final = _steps(REPRESENTATION)[0]
_WANTED: Final = frozenset(
    {
        _RDF_TYPE,
        _RDFS_LABEL,
        _IMAGES,
        *_CONTENT,
        *(p for paths in (*_FACETS.values(), _BEGIN, _END) for steps in paths for p in steps),
    }
)
"""The predicates any rule looks at; every other line is skipped."""

_YEAR: Final = re.compile(r"(-?)([0-9]{4,})")
_ESCAPE: Final = re.compile(r"\\(?:u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})|(.))", re.DOTALL)
_NAMED: Final = {"t": "\t", "b": "\b", "n": "\n", "r": "\r", "f": "\f"}


def _unescape(match: re.Match[str]) -> str:
    code = match[1] or match[2]
    return chr(int(code, 16)) if code else _NAMED.get(match[3], match[3])


def _lexical(literal: str) -> str:
    """The lexical form of a literal as a canonical line writes it."""
    body = literal[1 : literal.rindex('"')]
    return _ESCAPE.sub(_unescape, body) if "\\" in body else body


Edges = dict[tuple[str, str], list[str]]


def _follow(edges: Edges, root: str, steps: _Steps) -> set[str]:
    """The terms at the end of ``steps`` from ``root``, within the record's own lines."""
    at = {root}
    for step in steps:
        at = {end for node in at for end in edges.get((node, step), ())}
        if not at:
            break
    return at


def _ends(edges: Edges, root: str, paths: Iterable[_Steps]) -> set[str]:
    return {end for steps in paths for end in _follow(edges, root, steps)}


def _years(ends: Iterable[str]) -> list[int]:
    """The years of the literals among ``ends``: the leading ``-?[0-9]{4,}`` as a number."""
    years = []
    for end in ends:
        match = _YEAR.match(end, 1) if end.startswith('"') else None
        if match is not None and len(match[2]) <= MAX_YEAR_DIGITS:
            years.append(int(match[1] + match[2]))
    return years


def _words(labels: Sequence[str], others: Sequence[str]) -> list[str]:
    """The distinct words of the texts; past the limit the labels' first, in string order."""
    first = {word for text in labels for word in fold_text(text)}
    rest = {word for text in others for word in fold_text(text)} - first
    return [*sorted(first), *sorted(rest)][:MAX_RECORD_WORDS]


def search_triples(uri: str, lines: Iterable[str]) -> list[str]:
    """The search triples of the record ``uri`` (module docstring), from its canonical ``lines``.

    Canonical lines, sorted and distinct, without the graph; they depend on the set of ``lines``
    only. ``[]`` when the root has no ``rdf:type``.
    """
    edges: Edges = {}
    for line in lines:
        subject, predicate, rest = line.split(" ", 2)
        if predicate in _WANTED:
            edges.setdefault((subject, predicate), []).append(rest[:-2])  # without " ."
    root = f"<{uri}>"
    classes = [end for end in edges.get((root, _RDF_TYPE), ()) if end.startswith("<")]
    if not classes:
        return []
    found: list[tuple[str, str]] = [("record", min(classes, key=lambda iri: iri[1:-1]))]
    for name, paths in _FACETS.items():
        found += [(name, end) for end in _ends(edges, root, paths) if end.startswith("<")]
    if edges.get((root, _IMAGES)):
        found.append(("has_iiif", _TRUE))
    if begins := _years(_ends(edges, root, _BEGIN)):
        found.append(("begin", f'"{min(begins)}"{_INTEGER}'))
    if ends := _years(_ends(edges, root, _END)):
        found.append(("end", f'"{max(ends)}"{_INTEGER}'))
    labels = [_lexical(end) for end in edges.get((root, _RDFS_LABEL), ()) if end[0] == '"']
    others = [_lexical(end) for end in _follow(edges, root, _CONTENT) if end[0] == '"']
    found += [("word", f'"{escape_literal(word)}"') for word in _words(labels, others)]
    if texts := labels or others:
        found.append(("len", f'"{min(MAX_LENGTH, *map(len, texts))}"{_INTEGER}'))
    return sorted({f"{root} <{SEARCH_NS}{name}> {value} ." for name, value in found})


def in_search_graph(line: str) -> str:
    """A canonical line as an N-Quads line in ``SEARCH_GRAPH``."""
    return f"{line[:-1]}<{SEARCH_GRAPH}> ."


def search_quads(uri: str, lines: Iterable[str]) -> list[str]:
    """``search_triples`` as N-Quads lines in ``SEARCH_GRAPH`` (the input of an index build)."""
    return [in_search_graph(line) for line in search_triples(uri, lines)]


VERSION_LINE: Final = f'<{SEARCH_SUBJECT}> <{SEARCH_NS}version> "{SEARCH_VERSION}" .'
"""The canonical line, in ``SEARCH_GRAPH`` once per index, that says which rules it holds."""
