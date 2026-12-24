"""Which version of the search triples an index has (ADR-0074; contract 2.20d §2.4).

An index says it itself, with one triple in ``SEARCH_GRAPH`` (``lae.rdf.search_form``), so there is
no state in PostgreSQL to keep right across builds, swaps and rollbacks. ``writes_search`` is
what the sync worker and a rebuild's replay ask before each batch: search triples are written only
into an index whose version is the running code's. An index built by older code has none, and
writing them for some of its records would make a search that looks right and is not.

``SearchVersions`` is what the readers ask: faceted search and batch selection answer only from an
index with that version (contract §2.8). It remembers the answer for a while, per index.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any, Final

from lae.rdf.search_form import (
    SEARCH_GRAPH,
    SEARCH_NS,
    SEARCH_SUBJECT,
    SEARCH_VERSION,
    VERSION_LINE,
)
from lae.sparql import DEFAULT_GRAPH, iri
from lae.sparql.updates import render_update
from lae.sync.qlever_client import QLeverClient, QLeverError

VERSION_QUERY: Final = (
    f"SELECT ?v WHERE {{ GRAPH {iri(SEARCH_GRAPH)} "
    f"{{ {iri(SEARCH_SUBJECT)} {iri(SEARCH_NS + 'version')} ?v }} }}"
)
"""The version of the search triples the index has (no row: none)."""

ANY_TRIPLE_QUERY: Final = f"ASK {{ GRAPH {iri(DEFAULT_GRAPH)} {{ ?s ?p ?o }} }}"
"""Whether the default graph, where every record lives, has a triple."""

VERSION_UPDATE: Final = render_update(
    retract=(),
    retract_search=(),
    delete=(),
    insert=(),
    delete_search=(),
    insert_search=(VERSION_LINE,),
)
"""``INSERT DATA`` of ``VERSION_LINE``, for an empty index."""


class SearchVersionError(QLeverError):
    """The index did not answer a query of this module.

    ``lae.sync.worker.classify`` calls it ``unavailable`` whatever its status: no event is at
    fault, so nothing is recorded and no attempt is counted.
    """


async def _ask(client: QLeverClient, sparql: str) -> list[dict[str, Any]]:
    try:
        return await client.query(sparql)
    except QLeverError as error:
        raise SearchVersionError(
            "the search version could not be read", status=error.status, body=error.body
        ) from error


async def read_search_version(client: QLeverClient) -> str | None:
    """The version of the index's search triples; ``None`` if it has none. Several, which this
    code never writes, are joined and so equal to no version. Raises ``SearchVersionError``."""
    rows = await _ask(client, VERSION_QUERY)
    return ", ".join(sorted(str(row.get("v")) for row in rows)) if rows else None


async def _is_empty(client: QLeverClient) -> bool:
    rows = await _ask(client, ANY_TRIPLE_QUERY)
    answer = next(iter(rows[0].values()), None) if len(rows) == 1 else None
    if answer not in (True, False, "true", "false"):
        raise SearchVersionError("the index did not answer ASK", body=repr(rows)[:500])
    return answer in (False, "false")


async def writes_search(client: QLeverClient) -> bool:
    """Whether the next batch to ``client``'s index carries search triples.

    True when the index has the running code's version. An index without a version whose default
    graph is empty (a new one, from ``make up``) gets the version first. Raises
    ``SearchVersionError``, or the ``QLeverError`` of the one update it may send.
    """
    version = await read_search_version(client)
    if version is not None:
        return version == SEARCH_VERSION
    if not await _is_empty(client):
        return False
    await client.update(VERSION_UPDATE)
    return True


CURRENT_TTL_S: Final = 60.0
"""Seconds an index known to be current is not asked again."""
OUTDATED_TTL_S: Final = 5.0
"""Seconds before an index that is not current is asked again."""


class SearchVersions:
    """Whether indexes have the running code's search triples, one answer kept per index.

    An index is its generation and its query URL, so a swap or a rollback is asked at once.
    Callers that ask at the same time share one query; an error is kept for nobody.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._known: dict[tuple[int, str], tuple[float, bool]] = {}
        self._asking: dict[tuple[int, str], asyncio.Task[bool]] = {}

    async def is_current(self, client: QLeverClient, generation: int) -> bool:
        """Whether search may answer from ``client``'s index. Raises ``SearchVersionError``."""
        key = (generation, client.base_url)
        until, current = self._known.get(key, (0.0, False))
        if self._clock() < until:
            return current
        task = self._asking.get(key)
        if task is None:
            task = asyncio.create_task(self._ask(client, key))
            self._asking[key] = task
            task.add_done_callback(lambda done: self._asked(key, done))
        # Shielded: a caller that gives up does not take the answer from the others.
        return await asyncio.shield(task)

    async def _ask(self, client: QLeverClient, key: tuple[int, str]) -> bool:
        current = await read_search_version(client) == SEARCH_VERSION
        self._known = {  # only the live index matters: an older generation is forgotten
            key: (self._clock() + (CURRENT_TTL_S if current else OUTDATED_TTL_S), current)
        }
        return current

    def _asked(self, key: tuple[int, str], task: asyncio.Task[bool]) -> None:
        del self._asking[key]
        if not task.cancelled():
            task.exception()  # taken here in case every caller has given up
