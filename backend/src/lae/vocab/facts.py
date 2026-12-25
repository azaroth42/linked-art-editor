"""What ``entity_labels`` says of a concept, over every address it stands for (contract 1.19c §3,
places 7, 8, 10 and 11).

A concept is in a Value Set, or has a metatype, if any of the addresses it stands for is or has:
the local "painter" that names AAT's as an ``equivalent`` is an occupation because AAT's is. The
metatypes are references to concepts too, so each counts for the addresses it stands for. The
tables hold what was stated (rows 28 and 31 of the contract); here it is resolved, when it is
read, so that an edited concept needs no recomputation.

``load_address_facts`` reads the facts of some references, ``AddressFacts`` answers for one of
them. Validation (``lae.validation.engine``), ``GET /api/vocab/entity-labels`` and the CSV mapping
of an import use it. The database is asked by ``spellings``, because a record here may name
``https://vocab.getty.edu/aat/…`` where the row of the AAT concept says ``http:``.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from sqlalchemy import Text, any_, bindparam, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from lae.db.models import EntityLabel
from lae.vocab.equivalents import Equivalents, addresses, load_equivalents, spellings

ByAddress = Mapping[str, Collection[str]]
"""Address, in any spelling → something held of it (Value Set ids, metatype URIs)."""

_FACTS: Final = select(
    EntityLabel.uri, EntityLabel.type, EntityLabel.vocab_ids, EntityLabel.metatype_uris
).where(EntityLabel.uri == any_(bindparam("uris", type_=ARRAY(Text))))


def held_of(reference: Mapping[str, Any], held: ByAddress, known: Equivalents) -> Iterator[str]:
    """Everything ``held`` has of an address ``reference`` stands for; a repeat comes again."""
    for key in addresses(reference, known):
        for spelling in spellings(key):
            yield from held.get(spelling, ())


def metatype_keys(
    reference: Mapping[str, Any], metatypes: ByAddress, known: Equivalents
) -> set[str]:
    """The ``concept_key`` of each address a metatype of ``reference`` stands for."""
    found = set(held_of(reference, metatypes, known))
    return {key for uri in found for key in addresses({"id": uri}, known)}


def all_spellings(uris: Iterable[str], known: Equivalents) -> list[str]:
    """Every spelling of ``uris`` and of what ``known`` says of them, to ask the database for."""
    stated = {other for uri in uris for other in (uri, *known.get(uri, ()))}
    return sorted({spelling for uri in stated for spelling in spellings(uri)})


@dataclass(frozen=True, slots=True)
class AddressFacts:
    """The rows of some references and of the addresses they stand for."""

    known: Equivalents = field(default_factory=dict)
    """The equivalents of the references, and of their metatypes."""
    types: Mapping[str, str] = field(default_factory=dict)
    """Address → ``entity_labels.type``."""
    vocab_ids: ByAddress = field(default_factory=dict)
    """Address → ``entity_labels.vocab_ids`` (only non-empty ones)."""
    metatypes: ByAddress = field(default_factory=dict)
    """Address → ``entity_labels.metatype_uris``, as stated (only non-empty ones)."""

    def vocab_ids_of(self, reference: Mapping[str, Any]) -> set[str]:
        """The Value Sets that have ``reference`` under one of its addresses."""
        return set(held_of(reference, self.vocab_ids, self.known))

    def metatypes_of(self, reference: Mapping[str, Any]) -> set[str]:
        """The metatypes of ``reference`` under any of its addresses, as stated, with the other
        addresses each of them stands for."""
        stated = set(held_of(reference, self.metatypes, self.known))
        return stated.union(*(self.known.get(uri, ()) for uri in stated))


async def load_address_facts(session: AsyncSession, uris: Collection[str]) -> AddressFacts:
    """The facts of ``uris`` (two queries, and a third if they have metatypes)."""
    if not uris:
        return AddressFacts()
    known = await load_equivalents(session, uris)
    types: dict[str, str] = {}
    vocab_ids: dict[str, frozenset[str]] = {}
    metatypes: dict[str, frozenset[str]] = {}
    for uri, name, sets, kinds in await session.execute(
        _FACTS, {"uris": all_spellings(uris, known)}
    ):
        types[uri] = name
        if sets:
            vocab_ids[uri] = frozenset(sets)
        if kinds:
            metatypes[uri] = frozenset(kinds)
    if further := {kind for kinds in metatypes.values() for kind in kinds} - set(uris):
        known |= await load_equivalents(session, further)
    return AddressFacts(known, types, vocab_ids, metatypes)
