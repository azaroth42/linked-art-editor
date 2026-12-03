"""Cloning a record: the content of "Create similar" (Phase 2 Step 2.10; spec §6, "Record
Cloning & Starter Templates").

``POST /api/records/{id}/clone`` (``lae.api.templates``) creates a new never-published record
through the ordinary creation path (``lae.api.records.create_draft_record``) with the content
``clone_content`` derives from the source's published JSON-LD (``records.data``):

1. **Node IRIs are re-minted.** Every ``id`` that is an internal node IRI of the source
   (``<source>/node/<uuidv7>``) is replaced by a new node IRI of the clone, the same old IRI by
   the same new one everywhere, so a reference from one node of the record to another stays a
   reference to the same node. Nothing of the source's namespace is left.
2. **Unique identifiers are removed.** An ``Identifier`` whose ``classified_as`` names an
   identifier type marked ``unique`` (``vocabulary_terms.flags`` of ``vocab:identifier_types``:
   Accession Number and System-Assigned Number in the seed) identifies one record only; it is
   dropped from every ``identified_by`` list, at any depth (a part of an object has its own
   accession number). A type counts when it is the classification's ``id`` or one of its inline
   ``equivalent`` ids, which is how LUX classifies with its own concepts.
3. **The root ``equivalent`` is removed.** It says which other URIs name *the same* entity
   (and holds the source's alias after a bulk load, ADR-0030), which is never true of a clone.

The root ``@context``, ``id`` and ``type`` are left out: creation writes its own, and the root
``_label`` is derived again from the names.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.db.models import VocabularyTerm
from lae.ids import is_internal_node_iri, node_iri

IDENTIFIER_TYPES: Final = "vocab:identifier_types"
"""The Value Set whose terms may carry the ``unique`` flag."""

UNIQUE_FLAG: Final = "unique"
"""The term flag (``profiles/vocab/_schema.json``) of an identifier type unique per record."""

SKELETON_KEYS: Final = frozenset({"@context", "id", "type"})
"""Root keys creation writes itself."""

DROPPED_ROOT_KEYS: Final = frozenset({"equivalent"})
"""Root keys a clone never keeps (module docstring, item 3)."""


async def unique_identifier_types(session: AsyncSession) -> frozenset[str]:
    """The URIs of the terms of ``vocab:identifier_types`` whose flags say ``unique: true``."""
    rows = await session.execute(
        select(VocabularyTerm.uri, VocabularyTerm.flags).where(
            VocabularyTerm.vocabulary_id == IDENTIFIER_TYPES
        )
    )
    return frozenset(uri for uri, flags in rows if (flags or {}).get(UNIQUE_FLAG) is True)


def clone_content(
    data: dict[str, Any],
    source_uri: str,
    unique_types: Collection[str],
    mint: Callable[[], str],
) -> dict[str, Any]:
    """Return the template a clone of ``data`` is created with (module docstring).

    ``mint`` returns a new node IRI of the clone (``lambda: node_iri(clone_uri)``). ``data`` is
    not modified.
    """
    root = {k: v for k, v in data.items() if k not in SKELETON_KEYS | DROPPED_ROOT_KEYS}
    cloned: dict[str, Any] = _clone(root, source_uri, frozenset(unique_types), mint, {})
    return cloned


def clone_minter(clone_uri: str) -> Callable[[], str]:
    """The ``mint`` of ``clone_content`` in production: new node IRIs of ``clone_uri``."""
    return lambda: node_iri(clone_uri)


def _clone(
    value: Any,
    source_uri: str,
    unique_types: frozenset[str],
    mint: Callable[[], str],
    minted: dict[str, str],
) -> Any:
    if isinstance(value, list):
        return [_clone(item, source_uri, unique_types, mint, minted) for item in value]
    if not isinstance(value, dict):
        return value
    out: dict[str, Any] = {}
    for key, item in value.items():
        if key == "@context":
            out[key] = item
        elif key == "id" and is_internal_node_iri(item, source_uri):
            if item not in minted:
                minted[item] = mint()
            out[key] = minted[item]
        elif key == "identified_by" and isinstance(item, list):
            out[key] = [
                _clone(entry, source_uri, unique_types, mint, minted)
                for entry in item
                if not is_unique_identifier(entry, unique_types)
            ]
        else:
            out[key] = _clone(item, source_uri, unique_types, mint, minted)
    return out


def is_unique_identifier(entry: Any, unique_types: Collection[str]) -> bool:
    """True if ``entry`` is an ``Identifier`` classified as one of ``unique_types``."""
    if not isinstance(entry, dict) or entry.get("type") != "Identifier" or not unique_types:
        return False
    classified = entry.get("classified_as")
    if isinstance(classified, dict):
        classified = [classified]
    if not isinstance(classified, list):
        return False
    return any(uri in unique_types for uri in _type_uris(classified))


def _type_uris(classified: list[Any]) -> list[str]:
    """The ``id`` of every classification and of each of its inline ``equivalent`` entries."""
    found: list[str] = []
    for concept in classified:
        if not isinstance(concept, dict):
            continue
        if isinstance(concept.get("id"), str):
            found.append(concept["id"])
        equivalent = concept.get("equivalent")
        if isinstance(equivalent, dict):
            equivalent = [equivalent]
        if isinstance(equivalent, list):
            found.extend(
                entry["id"]
                for entry in equivalent
                if isinstance(entry, dict) and isinstance(entry.get("id"), str)
            )
    return found
