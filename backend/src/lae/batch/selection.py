"""Which records a batch is about: resolving a selector to record ids (Step 2.8).

A selector names exactly one of:

- ``set``: the id of a ``Set`` record; its members, the records whose own ``member_of`` names the
  Set. QLever lists every record that refers to the Set (``list_uri_referrers``: the index for
  records known to be in it at their current version, PostgreSQL for the rest; contract 2.5
  §3.2 steps S1-S6), and staging keeps those whose current data has the Set in ``member_of``.
- ``search``: a search of the workbench, with the parameters of ``GET /api/search`` (``q``,
  ``class``, ``facet.*``); every published record QLever finds for it, as the search pages
  would list them (``lae.search.index``), a type, material or language under every address of the
  same concept (``lae.search.concepts``). Like the search itself, it needs an index with the
  search triples of this code (``search_index_outdated`` otherwise).
- ``ids``: records named by id.
- ``uses``: every record that refers to one of the batch's old URIs (``list_uri_referrers``);
  the Vocabulary Manager's Replace Across Records.

Every answer is a selection, not a guarantee: staging reads each record again from PostgreSQL
and keeps only the active, published records whose data the operation changes. More records
than ``Settings.batch_record_limit`` is refused (409 ``LAE-BATCH-003``).

No selector holds a database connection while QLever answers (``release_connection``, issues #351
and #357).
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.batch import errors
from lae.curation.referrers import ReferrersUnavailable, list_uri_referrers
from lae.db.models import Record
from lae.db.session import release_connection
from lae.logging import get_logger
from lae.search.common import QLEVER_QUERY_TIMEOUT_S, active_record_ids, normalize_query
from lae.search.concepts import expanded_filters
from lae.search.facets import checked_filters
from lae.search.index import SearchFilters, search_words, selection_query
from lae.settings import Settings
from lae.sync.active import ActiveIndexError, IndexClients
from lae.sync.qlever_client import QLeverError

SET_MEMBER_PROPERTY: Final = "member_of"
"""The top-level property of a record that names the Sets it is a member of."""

logger = get_logger(__name__)


class SearchSelector(BaseModel):
    """A search of the workbench, with the names of ``GET /api/search``'s parameters."""

    model_config = ConfigDict(populate_by_name=True)

    q: str = ""
    classes: list[str] = Field(default_factory=list, alias="class")
    classified_as: list[str] = Field(default_factory=list, alias="facet.classified_as")
    made_of: list[str] = Field(default_factory=list, alias="facet.made_of")
    carried_out_by: list[str] = Field(default_factory=list, alias="facet.carried_out_by")
    language: list[str] = Field(default_factory=list, alias="facet.language")
    has_iiif: bool = Field(default=False, alias="facet.has_iiif")
    date_from: int | None = Field(default=None, alias="facet.date_from")
    date_to: int | None = Field(default=None, alias="facet.date_to")

    def filters(self) -> SearchFilters:
        """The search's filters (class names, IRIs as given)."""
        return SearchFilters(
            classes=tuple(self.classes),
            classified_as=tuple(self.classified_as),
            made_of=tuple(self.made_of),
            carried_out_by=tuple(self.carried_out_by),
            language=tuple(self.language),
            has_iiif=self.has_iiif,
            date_from=self.date_from,
            date_to=self.date_to,
        )


class BatchSelector(BaseModel):
    """The records a batch is about: exactly one of ``set``, ``search``, ``ids``, ``uses``."""

    set: UUID | None = None
    search: SearchSelector | None = None
    ids: list[UUID] | None = None
    uses: bool = False
    """Every record that refers to one of the batch's old URIs."""

    def check(self) -> None:
        """422 ``LAE-BATCH-004`` (``selector``) unless exactly one selector is given."""
        given = [
            self.set is not None,
            self.search is not None,
            self.ids is not None,
            self.uses,
        ]
        if sum(given) != 1:
            raise errors.invalid_request("selector")


@dataclass(frozen=True, slots=True)
class Selection:
    """What a selector resolved to."""

    record_ids: tuple[UUID, ...]
    """Ascending."""
    member_of: str | None = None
    """For a Set: its URI; staging keeps only records whose ``member_of`` names it."""


async def _set_uri(session: AsyncSession, set_id: UUID) -> str:
    row = (
        await session.execute(select(Record.uri, Record.type).where(Record.id == set_id))
    ).one_or_none()
    if row is None or row[1] != "Set":
        raise errors.invalid_request("selector", str(set_id))
    uri: str = row[0]
    return uri


async def _referring(
    session: AsyncSession, targets: Collection[str], qlever: IndexClients | None, limit: int
) -> tuple[UUID, ...]:
    try:
        found = await list_uri_referrers(session, targets, qlever, limit=limit, unlocked=True)
    except ReferrersUnavailable as error:
        raise errors.selection_unavailable(error.reason) from error
    if found.exceeded:
        raise errors.too_many_records(limit)
    return tuple(sorted(found.records))


async def build_selection_query(
    session: AsyncSession, search: SearchSelector, context_version: int, limit: int
) -> str | None:
    """The SPARQL of a search selector (``?s``, ascending, ``LIMIT limit + 1``); ``None`` if its
    words match nothing (``q`` without searchable words: no query to run)."""
    q = normalize_query(search.q)
    checked = checked_filters(search.filters(), context_version)
    words = search_words(q)
    if q and not words:
        return None
    return selection_query(words, await expanded_filters(session, checked), limit)


async def _searched(
    session: AsyncSession,
    search: SearchSelector,
    qlever: IndexClients | None,
    settings: Settings,
    limit: int,
) -> tuple[UUID, ...]:
    try:
        found = (
            None
            if qlever is None
            else await qlever.current_search(session, query_timeout=QLEVER_QUERY_TIMEOUT_S)
        )
    except ActiveIndexError as error:
        raise errors.selection_unavailable("qlever_unavailable") from error
    if qlever is None or found is None:
        raise errors.selection_unavailable("qlever_not_configured")
    client, generation = found
    sparql = await build_selection_query(session, search, settings.context_version, limit)
    if sparql is None:
        return ()
    await release_connection(session)  # not held while QLever works; nothing was written
    try:
        if not await qlever.search_versions.is_current(client, generation):
            raise errors.selection_unavailable("search_index_outdated")
        rows = await client.query(sparql)
    except QLeverError as error:
        logger.warning("batch_selection_qlever_failed", error=str(error)[:500])
        raise errors.selection_unavailable("qlever_unavailable") from error
    if len(rows) > limit:
        raise errors.too_many_records(limit)
    uris = [row["s"] for row in rows if isinstance(row.get("s"), str)]
    return tuple(sorted((await active_record_ids(session, uris)).values()))


async def resolve_selector(
    session: AsyncSession,
    selector: BatchSelector,
    *,
    old_uris: Collection[str],
    qlever: IndexClients | None,
    settings: Settings,
) -> Selection:
    """Resolve ``selector`` to record ids (module docstring); reads only, locks nothing.
    ``session`` must have nothing uncommitted: it is rolled back before QLever is asked.

    Raises 422 ``LAE-BATCH-004`` (``selector``: not exactly one, an unknown Set, ``uses``
    without old URIs; or a search parameter that cannot be used), 409 ``LAE-BATCH-003`` and
    503 ``LAE-BATCH-005``.
    """
    selector.check()
    limit = settings.batch_record_limit
    if selector.ids is not None:
        ids = sorted(set(selector.ids))
        if len(ids) > limit:
            raise errors.too_many_records(limit)
        return Selection(tuple(ids))
    if selector.set is not None:
        set_uri = await _set_uri(session, selector.set)
        return Selection(await _referring(session, [set_uri], qlever, limit), member_of=set_uri)
    if selector.uses:
        if not old_uris:
            raise errors.invalid_request("selector")
        return Selection(await _referring(session, old_uris, qlever, limit))
    assert selector.search is not None
    return Selection(await _searched(session, selector.search, qlever, settings, limit))


def is_member(data: dict[str, object], set_uri: str) -> bool:
    """True when ``data``'s own ``member_of`` names the Set ``set_uri``."""
    value = data.get(SET_MEMBER_PROPERTY)
    items = value if isinstance(value, list) else [value]
    return any(isinstance(item, dict) and item.get("id") == set_uri for item in items)
