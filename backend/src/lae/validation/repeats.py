"""The same concept given twice in one list (issue #359, ADR-0079).

``LAE-RULE-006`` (warning): a list of concepts (``CONCEPT_LISTS``) of the record or of any node in
it names a concept that an earlier entry of the same list already names. Path: the later entry.
Params: ``uri``, ``first`` (the earlier entry's URI), ``property``.

Two references name the same concept when they have the same URI, when one lists the other among
its equivalents, or when both list the same URI among theirs. A reference's equivalents are those
of the concept's record here (``lae.vocab.equivalents``) and any the reference states inline.
``http`` and ``https`` forms of an address are the same address. The relation is between two
references: it is not followed through a third.

It is a warning, not a violation: data loaded in bulk has such repeats (about 7 records in
1,000 of the LUX sample), and an ``equivalent`` added to a concept's record must not stop the
publishing of every record that uses the concept. The editor applies the same rule before it adds
one (``frontend/src/widgets/sameConcept.ts``).

The entries of these lists are not looked into: the types a reference states of the concept it
names are the concept's, not the record's.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping
from typing import Any, Final

from lae.validation.diagnostics import Diagnostic, child, diagnostic
from lae.vocab.equivalents import stated_equivalents

RULE_REPEATED_CONCEPT: Final = "LAE-RULE-006"

CONCEPT_LISTS: Final = ("classified_as", "made_of", "technique", "language")
"""The properties whose values are concepts that say something of the node, in no order: naming
one twice says nothing more. Not ``equivalent`` and ``broader``, where a local concept and the
authority's may both belong."""

_CONTEXT_KEY: Final = "@context"
_NONE: Final[frozenset[str]] = frozenset()


def concept_key(uri: str) -> str:
    """``uri`` for comparison: without ``http:`` or ``https:``."""
    scheme, colon, rest = uri.partition(":")
    return rest if colon and scheme.lower() in ("http", "https") else uri


def _repeats(
    items: list[Any], path: str, name: str, equivalents: Mapping[str, Collection[str]]
) -> Iterator[Diagnostic]:
    given: dict[str, tuple[int, str]] = {}
    for index, item in enumerate(items):
        if not isinstance(item, Mapping) or not isinstance(item.get("id"), str):
            continue
        uri: str = item["id"]
        keys = {
            concept_key(one)
            for one in (uri, *equivalents.get(uri, _NONE), *stated_equivalents(item))
        }
        earlier = min((given[key] for key in keys if key in given), default=None)
        if earlier is not None:
            params = {"uri": uri, "first": earlier[1], "property": name}
            yield diagnostic(RULE_REPEATED_CONCEPT, child(path, index), "warning", params)
        for key in keys:
            given.setdefault(key, (index, uri))


def repeated_concepts(
    value: Any, equivalents: Mapping[str, Collection[str]], path: str = ""
) -> Iterator[Diagnostic]:
    """The ``LAE-RULE-006`` diagnostics of a record, in document order.

    ``equivalents`` maps a URI to the other addresses of the same concept
    (``lae.vocab.equivalents.load_equivalents``).
    """
    if isinstance(value, list):
        for index, item in enumerate(value):
            yield from repeated_concepts(item, equivalents, child(path, index))
    elif isinstance(value, Mapping):
        for key, item in value.items():
            if key in CONCEPT_LISTS:
                if isinstance(item, list):
                    yield from _repeats(item, child(path, key), key, equivalents)
            elif key != _CONTEXT_KEY:
                yield from repeated_concepts(item, equivalents, child(path, key))
