"""One concept under several addresses, in the filters and the facets of a search (contract 1.19c
§3.1).

The search triples say what a record says: one record is classified as AAT's "drawings", another
as the local copy of it. Which addresses are one concept is asked of PostgreSQL when a search is
answered (``lae.vocab.equivalents.load_same``), so an edited concept needs no new index.

- **Filter** (``expanded_filters``): a selected value finds the records with any address of the
  same concept. Open in Grid and batches by a search use the same filters (``lae.batch.selection``).
- **Values** (``merged_values``): values of an answer that are one concept become one, with the
  sum of the counts. A value takes in exactly those its filter would find, so its count is what
  ticking it gives (a record that has the concept twice is counted twice). "The same concept" is a
  relation of two addresses: a local concept that names two of AAT's joins the more frequent one,
  and does not make those two one value.

``carried_out_by`` is not touched: those are people, not concepts.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from lae.search.index import SearchFilters
from lae.sparql import iri
from lae.vocab.equivalents import MAX_SAME, load_same, spellings

CONCEPT_FACETS: Final = ("classified_as", "made_of", "language")
"""The reference facets whose values are concepts."""

MAX_ADDRESSES: Final = 50
"""Most addresses one selected value becomes."""


def _in_triples(address: str) -> Iterator[str]:
    """The IRIs that ``address`` can have in a triple: ``http:`` or ``https:`` as the record says
    (``aat:`` is written out by expansion). None if it cannot be an IRI: a record may state any
    text as an ``equivalent``."""
    for spelling in spellings(address):
        if spelling.startswith("aat:"):
            continue
        try:
            iri(spelling)
        except ValueError:
            continue
        yield spelling


@dataclass(frozen=True, slots=True)
class SameConcepts:
    """The other addresses of some values (``load_same_concepts``)."""

    same: Mapping[str, Collection[str]] = field(default_factory=dict)

    def of(self, value: str) -> tuple[str, ...]:
        """``value``, then every IRI that is the same concept, sorted; ``MAX_ADDRESSES`` at most."""
        found = {
            one for address in (value, *self.same.get(value, ())) for one in _in_triples(address)
        }
        return (value, *sorted(found - {value}))[:MAX_ADDRESSES]


async def load_same_concepts(session: AsyncSession, values: Iterable[str]) -> SameConcepts:
    """What is the same concept as each of ``values`` (two queries per ``MAX_SAME`` of them)."""
    asked = sorted(set(values))
    same: dict[str, frozenset[str]] = {}
    for start in range(0, len(asked), MAX_SAME):
        same |= await load_same(session, asked[start : start + MAX_SAME])
    return SameConcepts(same)


async def expanded_filters(session: AsyncSession, checked: SearchFilters) -> SearchFilters:
    """``checked`` with every address of each selected concept, for the queries of the index."""
    selected = {value for name in CONCEPT_FACETS for value in checked.references(name)}
    if not selected:
        return checked
    same = await load_same_concepts(session, selected)
    expanded: dict[str, Any] = {
        name: tuple(dict.fromkeys(one for v in checked.references(name) for one in same.of(v)))
        for name in CONCEPT_FACETS
    }
    return replace(checked, **expanded)


def merged_values(
    counts: Mapping[str, int], selected: Sequence[str], same: SameConcepts
) -> list[tuple[str, int]]:
    """``(value, count)`` of one facet, the most frequent first, one per concept.

    A concept is shown by the selected address, else by its most frequent one, else by the
    smallest. A selected value that no counted one belongs to is not there.
    """

    def by_count(value: str) -> tuple[int, str]:
        return -counts.get(value, 0), value

    left = dict(counts)
    found: list[tuple[str, int]] = []
    chosen = sorted(dict.fromkeys(selected), key=by_count)
    for value in [*chosen, *(one for one in sorted(counts, key=by_count) if one not in chosen)]:
        taken = [left.pop(one) for one in same.of(value) if one in left]
        if taken:
            found.append((value, sum(taken)))
    return sorted(found, key=lambda pair: (-pair[1], pair[0]))
