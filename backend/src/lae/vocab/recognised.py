"""The concepts Laertes recognises by a well-known address, and the records here that stand for
them (contract 1.19c §2.2.2).

``RECOGNISED`` is every address the server or the editor compares a concept with. An address that
is only ever written (what a template or an "Add" button puts in a record) is not in it.
``load_recognised`` finds the published concept records here that name one of them in their
``equivalent``: some 70 in the test database, read in about 1 ms by
``ix_records_concept_equivalents`` (migration 0021). Whoever derives a name, a label or a
description loads them once, before it starts: once per publish, room snapshot, request or batch.
There is no server cache, which would be out of date in one process and not in another.

This module imports nothing of ``lae.validation`` or ``lae.api``, so ``crdt-ws`` can use it; those
take their constants from here.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Final

import asyncpg
import orjson
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from lae.autocomplete.store import driver_connection
from lae.labels.extract import PRIMARY_NAME_AAT_ID
from lae.labels.langtags import AAT_LANGUAGE_TAGS
from lae.vocab.equivalents import (
    Equivalents,
    concept_key,
    naming_sql,
    spellings,
    with_stated_equivalents,
)

AAT: Final = "http://vocab.getty.edu/aat/"

LANGUAGES: Final = tuple(f"{AAT}{concept}" for concept in AAT_LANGUAGE_TAGS)
PRIMARY_NAME: Final = f"{AAT}{PRIMARY_NAME_AAT_ID}"
DESCRIPTION_TYPES: Final = (f"{AAT}300435416", f"{AAT}300026032")
"""Description, summary: the statement types that describe an entity, best first."""
PROVENANCE_ACTIVITY: Final = f"{AAT}300055863"
EXHIBITION_TYPES: Final = (
    f"{AAT}300054766",  # exhibition, at one venue
    f"{AAT}300054773",  # exhibition at several venues
    f"{AAT}300417531",  # the concept of an exhibition
    f"{AAT}300378926",  # the collection of objects an exhibition shows
)
ACTIVITY_KINDS: Final = (f"{AAT}300054686", f"{AAT}300393177")
"""Publishing, professional activities."""
MEASURING: Final = f"{AAT}300053578"
DIMENSION_STATEMENT: Final = f"{AAT}300435430"
UNIQUE_IDENTIFIER_TYPES: Final = (f"{AAT}300312355", f"{AAT}300435704")
"""Accession number, system number: the terms of ``vocab:identifier_types`` that are ``unique`` as
Laertes ships it (``lae.curation.clone`` reads the flags of the installation's own Value Set)."""
EDTF_TYPE: Final = "http://id.loc.gov/datatypes/edtf"

RECOGNISED: Final = (
    *LANGUAGES,
    PRIMARY_NAME,
    *DESCRIPTION_TYPES,
    PROVENANCE_ACTIVITY,
    *EXHIBITION_TYPES,
    *ACTIVITY_KINDS,
    MEASURING,
    DIMENSION_STATEMENT,
    *UNIQUE_IDENTIFIER_TYPES,
    EDTF_TYPE,
)
"""Every recognised address."""

_KEYS: Final = frozenset(map(concept_key, RECOGNISED))
_LABEL_KEYS: Final = frozenset(map(concept_key, (*LANGUAGES, PRIMARY_NAME)))
"""The ones that decide which labels a record gets (``lae.labels.extract``)."""
_SPELLINGS: Final = sorted({spelling for uri in RECOGNISED for spelling in spellings(uri)})

_NAMING: Final = (
    f"SELECT uri, named::text AS named, aliases FROM ({naming_sql('$1::text[]')}) AS found"
)


@dataclass(frozen=True, slots=True)
class RecognisedConcepts:
    """The records here that stand for a recognised concept, at one moment."""

    known: Equivalents
    """URI or alias of such a record → the recognised addresses it names, as written there."""

    @property
    def label_digest(self) -> str:
        """SHA-256 of the sorted ``(URI, address)`` pairs that concern languages and Primary Name:
        stored labels derived with one digest hold for as long as it stays the same."""
        pairs = sorted(
            (uri, key)
            for uri, named in self.known.items()
            for key in {concept_key(address) for address in named} & _LABEL_KEYS
        )
        return hashlib.sha256(orjson.dumps(pairs)).hexdigest()


async def load_recognised(conn: asyncpg.Connection) -> RecognisedConcepts:
    """Read them from PostgreSQL, in one query (``recognised_in`` for an ``AsyncSession``)."""
    known: dict[str, frozenset[str]] = {}
    for row in await conn.fetch(_NAMING, _SPELLINGS):
        stated: list[Any] = orjson.loads(row["named"])
        named = frozenset(
            name for name in stated if isinstance(name, str) and concept_key(name) in _KEYS
        )
        for uri in (row["uri"], *row["aliases"]):
            if others := named - {uri}:
                known[uri] = known.get(uri, frozenset()) | others
    return RecognisedConcepts(known)


async def recognised_in(session: AsyncSession, documents: Iterable[Any] = ()) -> Equivalents:
    """What ``load_recognised`` finds in the transaction of ``session``, for the functions that
    take ``known``. The concept records among ``documents``, which the caller is about to write,
    count as they will be, not as they are."""
    conn = await driver_connection(session)
    try:
        known = (await load_recognised(conn)).known
    except asyncpg.PostgresError as error:  # raised as the session's own are
        raise DBAPIError("lae.vocab.recognised.load_recognised", None, error) from error
    return {**known, **with_stated_equivalents({}, documents)}
