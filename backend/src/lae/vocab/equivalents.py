"""What an address stands for: concepts recognised through ``equivalent`` (contract 1.19c §2.2).

A concept record lists the authorities' records of the same concept in its root ``equivalent``:
the local "preferred terms" names ``aat:300404670``. A reference in a document stands for, in
this order (``addresses``):

1. its own ``id``;
2. the ``equivalent`` ids stated inline on it, in document order;
3. the ``equivalent`` ids in the root of the concept record here with that URI (or with that
   alias), sorted.

It is one step: an address found in 2 or 3 is not looked up again, so there are no chains, and an
``equivalent`` that is another record here is compared, not followed. ``stands_for`` says which of
the wanted addresses a reference stands for, if any. Addresses are compared by ``concept_key``.

The pure functions take step 3 as an argument, ``known``, that has no default: a caller that has
no data says so with ``NOTHING_KNOWN``. The data comes from PostgreSQL only, for concept records
(``CONCEPT_CLASSES``) of any status, since old references to a deleted or merged one stay, but
only for published ones (``version > 0``): the row of one that never was holds what it was created
with, not what its draft says (issue #371):

- ``load_equivalents``: from references to their addresses, by the unique index on
  ``records.uri`` and the primary key of ``record_aliases`` (issue #359, ADR-0079);
- ``load_same``: also from addresses to the records here that name them, by
  ``ix_records_concept_equivalents`` (migration 0021);
- ``lae.vocab.recognised.load_recognised``: the records here that name one of a fixed list of
  addresses, by the same index.

PostgreSQL holds no equivalents of an entity of a sidecar dataset, so for one there is nothing to
find: it is matched by the lists that name it. The browser has the same functions in
``frontend/src/vocab/concepts.ts``; ``tests/vocab/data/equivalents_cases.json`` has the cases both
are tested with.
"""

from __future__ import annotations

from collections.abc import Collection, Container, Iterable, Iterator, Mapping
from types import MappingProxyType
from typing import Any, Final

from sqlalchemy import Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from lae.vocab.metatypes import CONCEPT_CLASSES

EQUIVALENT: Final = "equivalent"

Equivalents = Mapping[str, Collection[str]]
"""URI → the other addresses of the same concept, as its record here states them."""

NOTHING_KNOWN: Final[Equivalents] = MappingProxyType({})
"""For a caller without data: only a reference's own id and its inline equivalents count."""

MAX_SAME: Final = 200
"""Most addresses one ``load_same`` takes."""

_AAT_SCHEME: Final = "aat"
_AAT_KEY: Final = "//vocab.getty.edu/aat/"
_NONE: Final[frozenset[str]] = frozenset()

CONCEPT_TYPES: Final = ", ".join(f"'{name}'" for name in sorted(CONCEPT_CLASSES))
"""``CONCEPT_CLASSES`` as an SQL list. A statement repeats it as text: the partial index is used
only when the planner sees the index's own condition, which it does not in a parameter."""

NAMED: Final = "jsonb_path_query_array(data, 'lax $.equivalent[*].id')"
"""The expression ``ix_records_concept_equivalents`` is on."""

_EQUIVALENTS: Final = (
    text(
        """
SELECT r.uri AS asked, r.uri, jsonb_path_query_array(r.data, 'lax $.equivalent[*].id') AS named
FROM records r WHERE r.uri = ANY(:uris) AND r.type = ANY(:classes) AND r.version > 0
UNION ALL
SELECT a.alias_uri, r.uri, jsonb_path_query_array(r.data, 'lax $.equivalent[*].id')
FROM record_aliases a JOIN records r ON r.id = a.record_id
WHERE a.alias_uri = ANY(:uris) AND r.type = ANY(:classes) AND r.version > 0
"""
    )
    .bindparams(bindparam("uris", type_=ARRAY(Text)), bindparam("classes", type_=ARRAY(Text)))
    .columns(asked=Text, uri=Text, named=JSONB)
)


_ALIASES: Final = (
    "ARRAY(SELECT a.alias_uri FROM record_aliases a WHERE a.record_id = records.id) AS aliases"
)


def naming_sql(parameter: str) -> str:
    """The published concept records whose ``equivalent`` names one of the addresses of the
    ``text[]`` ``parameter``, with their aliases and all they name."""
    return f"""
SELECT uri, {NAMED} AS named, {_ALIASES}
FROM records
WHERE type IN ({CONCEPT_TYPES}) AND version > 0 AND {NAMED} ?| {parameter}
"""


_NAMING_OR_AT: Final = (
    text(
        f"""{naming_sql(":addresses")}
UNION ALL
SELECT uri, jsonb_build_array(uri), {_ALIASES}
FROM records WHERE uri = ANY(:addresses) AND type IN ({CONCEPT_TYPES}) AND version > 0
"""
    )
    .bindparams(bindparam("addresses", type_=ARRAY(Text)))
    .columns(uri=Text, named=JSONB, aliases=ARRAY(Text))
)


# -- addresses -------------------------------------------------------------------------------------


def concept_key(uri: str) -> str:
    """``uri`` for comparison: one form for its ``http:``, ``https:`` and ``aat:`` spellings."""
    scheme, colon, rest = uri.partition(":")
    if colon:
        scheme = scheme.lower()
        if scheme in ("http", "https"):
            return rest
        if scheme == _AAT_SCHEME:
            return _AAT_KEY + rest
    return uri


def spellings(uri: str) -> list[str]:
    """The spellings a query must look for to find ``uri``, an address or a ``concept_key``.

    Lower-case schemes only. ``concept_key`` ignores the case, so a record that writes ``HTTP:``
    is matched where its own data is at hand, and not found by a query for these; none of the
    581,836 links of the test database is written so.
    """
    key = concept_key(uri)
    if not key.startswith("//"):
        return [key]
    found = [f"http:{key}", f"https:{key}"]
    if key.startswith(_AAT_KEY):
        found.append(f"{_AAT_SCHEME}:{key.removeprefix(_AAT_KEY)}")
    return found


def stated_equivalents(node: Mapping[str, Any]) -> Iterator[str]:
    """The ``id`` of each entry of the ``equivalent`` of ``node`` (a record or a reference)."""
    held = node.get(EQUIVALENT)
    for entry in held if isinstance(held, list) else [held]:
        if isinstance(entry, Mapping) and isinstance(entry.get("id"), str):
            yield entry["id"]


def addresses(reference: Mapping[str, Any], known: Equivalents) -> Iterator[str]:
    """The ``concept_key`` of each address ``reference`` stands for, best first (module docstring);
    one it has twice comes twice."""
    uri = reference.get("id")
    if isinstance(uri, str):
        yield concept_key(uri)
    for stated in stated_equivalents(reference):
        yield concept_key(stated)
    if isinstance(uri, str):
        for other in sorted(known.get(uri, _NONE)):
            yield concept_key(other)


def stands_for(
    reference: Mapping[str, Any], wanted: Container[str], known: Equivalents
) -> str | None:
    """The first of ``addresses`` that is in ``wanted``, a container of ``concept_key``s."""
    return next((key for key in addresses(reference, known) if key in wanted), None)


# -- what the records here state -------------------------------------------------------------------


def with_stated_equivalents(
    equivalents: Mapping[str, frozenset[str]], documents: Iterable[Any]
) -> dict[str, frozenset[str]]:
    """``equivalents`` with those the concept records ``documents`` themselves state instead:
    what a bundle publishes counts, not what it replaces."""
    merged = dict(equivalents)
    for document in documents:
        if not isinstance(document, Mapping) or document.get("type") not in CONCEPT_CLASSES:
            continue
        uri = document.get("id")
        if isinstance(uri, str):
            merged[uri] = frozenset(stated_equivalents(document)) - {uri}
    return merged


async def load_equivalents(
    session: AsyncSession, uris: Collection[str]
) -> dict[str, frozenset[str]]:
    """URI → the other addresses of the same concept, for those of ``uris`` that are a concept
    record here or an earlier address of one (one query; only non-empty ones)."""
    if not uris:
        return {}
    rows = await session.execute(
        _EQUIVALENTS, {"uris": sorted(uris), "classes": sorted(CONCEPT_CLASSES)}
    )
    found: dict[str, frozenset[str]] = {}
    for asked, uri, named in rows:
        others = {uri, *(name for name in named if isinstance(name, str))} - {asked}
        if others:
            found[asked] = found.get(asked, frozenset()) | others
    return found


async def load_same(session: AsyncSession, uris: Collection[str]) -> dict[str, frozenset[str]]:
    """URI → every other address that stands for the same concept, for at most ``MAX_SAME``
    ``uris`` (two queries; only non-empty ones).

    Two addresses are the same concept when what they stand for (``addresses``) has one in common:
    the relation of ``LAE-RULE-006`` between two references. So these are what
    ``load_equivalents`` gives, and the published concept records here, with their aliases, that
    name the URI or an address its own record names, or that are at one of those. It is symmetric,
    and one step: what those records name besides is not included, and nothing is followed through
    a third. Addresses are as they are written; other spellings of them are not added.
    """
    if len(uris) > MAX_SAME:
        raise ValueError(f"load_same takes at most {MAX_SAME} addresses, not {len(uris)}")
    if not uris:
        return {}
    known = await load_equivalents(session, uris)
    askers: dict[str, set[str]] = {}
    for uri in uris:
        for address in (uri, *known.get(uri, _NONE)):
            askers.setdefault(concept_key(address), set()).add(uri)
    asked = sorted({spelling for key in askers for spelling in spellings(key)})
    same = {uri: set(others) for uri, others in known.items()}
    for uri, named, aliases in await session.execute(_NAMING_OR_AT, {"addresses": asked}):
        for name in named:
            for asker in askers.get(concept_key(name), ()) if isinstance(name, str) else ():
                same.setdefault(asker, set()).update((uri, *aliases))
    return {uri: found for uri, others in same.items() if (found := frozenset(others - {uri}))}
