"""What other addresses name the same concept as a record here (issue #359, ADR-0079).

A concept record lists the authorities' records of the same concept in its root ``equivalent``:
the local "preferred terms" names ``aat:300404670``. ``load_equivalents`` reads those lists for a
set of URIs from PostgreSQL, by the unique index on ``records.uri`` and the primary key of
``record_aliases``; no other table holds them. PostgreSQL holds no equivalents of an entity of a
sidecar dataset, so for one there is nothing to find: it is matched by the lists that name it.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import Any, Final

from sqlalchemy import Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from lae.vocab.metatypes import CONCEPT_CLASSES

EQUIVALENT: Final = "equivalent"

_EQUIVALENTS: Final = (
    text(
        """
SELECT r.uri AS asked, r.uri, jsonb_path_query_array(r.data, 'lax $.equivalent[*].id') AS named
FROM records r WHERE r.uri = ANY(:uris) AND r.type = ANY(:classes)
UNION ALL
SELECT a.alias_uri, r.uri, jsonb_path_query_array(r.data, 'lax $.equivalent[*].id')
FROM record_aliases a JOIN records r ON r.id = a.record_id
WHERE a.alias_uri = ANY(:uris) AND r.type = ANY(:classes)
"""
    )
    .bindparams(bindparam("uris", type_=ARRAY(Text)), bindparam("classes", type_=ARRAY(Text)))
    .columns(asked=Text, uri=Text, named=JSONB)
)


def stated_equivalents(node: Mapping[str, Any]) -> Iterator[str]:
    """The ``id`` of each entry of the ``equivalent`` of ``node`` (a record or a reference)."""
    held = node.get(EQUIVALENT)
    for entry in held if isinstance(held, list) else [held]:
        if isinstance(entry, Mapping) and isinstance(entry.get("id"), str):
            yield entry["id"]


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
