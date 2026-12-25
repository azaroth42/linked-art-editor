"""The active QLever index: which server readers and the sync worker use (Step 2.18, ADR-0059).

Contract ``docs/contracts/2.18-qlever-blue-green.md`` §2.1.

``sync_state.qlever_active`` holds an ``ActiveIndex``: the query and update URLs of the index,
its qlever name, port and directory, whether a 2.18 rebuild built and started it (``managed``),
the export watermark it was built from (``built_through``) and a **generation**. Only the swap
and the rollback of ``lae.sync.rebuild`` write the key, each with the next generation, so a
client for an old index is recognised even when a rollback brings its URL back.

Without the row the index is the legacy one of ``LAE_QLEVER_URL`` (``legacy_index``, generation
0, ``built_through`` unknown); without the row and without the URL there is no QLever, and
every caller keeps its "not configured" answer. A row that does not parse is a configuration
error: ``read_active`` raises ``ActiveIndexError``; readers answer as for "QLever unavailable"
and log ``qlever_active_unreadable``; the worker exits 2.

Every client of the live index comes from here (``client_for``, ``active_client``,
``IndexClients``), resolved per request or per command and never cached across requests, so a
swap is followed without a restart. Both servers use the same access token
(``LAE_QLEVER_ACCESS_TOKEN``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Final
from urllib.parse import urlsplit

import asyncpg
import httpx
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.db.models import SyncState
from lae.logging import get_logger
from lae.settings import Settings
from lae.sync.qlever_client import DEFAULT_TIMEOUT_S, QLeverClient, QueryTransport
from lae.sync.search_graph import SearchVersions

ACTIVE_KEY: Final = "qlever_active"
PREVIOUS_KEY: Final = "qlever_previous"
REBUILD_KEY: Final = "qlever_rebuild"

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ActiveIndex:
    """The index readers and the worker use (the JSON of ``sync_state.qlever_active``)."""

    generation: int  # 0 = legacy (no qlever_active row); +1 at every swap and rollback
    url: str  # query URL ("" without any QLever)
    update_url: str
    name: str | None  # qlever index name (the -i of qlever-server)
    port: int | None
    dir: str | None  # index directory; None for a legacy index
    managed: bool  # True only for an index a 2.18 rebuild built and started
    built_through: int | None  # the export watermark W the index was built from; None = legacy
    snapshot_at: str | None  # export snapshot_at (ISO 8601)
    context_version: int | None
    expander_version: int | None
    rebuild_id: str | None
    swapped_at: str | None

    @property
    def configured(self) -> bool:
        """Whether there is a QLever at all (a legacy index needs ``LAE_QLEVER_URL``)."""
        return bool(self.url)

    def as_json(self) -> dict[str, Any]:
        """The JSON value stored in ``sync_state``."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class PreviousIndex(ActiveIndex):
    """The index a swap or rollback replaced (the JSON of ``sync_state.qlever_previous``)."""

    rollback_watermark: int | None = None  # contract §3.8 item 32; None: no roll-forward
    rollback_watermark_time: str | None = None  # the qlever_index_watermark_time it had
    rollback_bootstrap: dict[str, int | None] = field(default_factory=dict)
    sidecars: list[tuple[str, str | None, str]] = field(default_factory=list)
    stop_after: str = ""  # swapped_at + PREVIOUS_GRACE_S
    stopped_at: str | None = None

    def index(self) -> ActiveIndex:
        """The descriptor without the rollback fields."""
        return ActiveIndex(**{name: getattr(self, name) for name in _ACTIVE_FIELDS})


_ACTIVE_FIELDS: Final = tuple(ActiveIndex.__dataclass_fields__)
_ACTIVE_ADAPTER: Final = TypeAdapter(ActiveIndex)
_PREVIOUS_ADAPTER: Final = TypeAdapter(PreviousIndex)


class ActiveIndexError(ValueError):
    """``sync_state.qlever_active`` (or ``qlever_previous``) does not parse."""


def parse_active(value: Any) -> ActiveIndex:
    """The ``ActiveIndex`` of a stored JSON value; ``ActiveIndexError`` if it is not one."""
    if not isinstance(value, dict) or set(value) != set(_ACTIVE_FIELDS):
        raise ActiveIndexError(f"sync_state.{ACTIVE_KEY} is not an index descriptor: {value!r}")
    try:
        index = _ACTIVE_ADAPTER.validate_json(json.dumps(value), strict=True)
    except ValidationError as error:
        raise ActiveIndexError(f"sync_state.{ACTIVE_KEY} does not parse: {error}") from error
    if index.generation < 1 or not index.url:
        raise ActiveIndexError(f"sync_state.{ACTIVE_KEY} has no generation or no URL")
    return index


def parse_previous(value: Any) -> PreviousIndex:
    """The ``PreviousIndex`` of a stored JSON value; ``ActiveIndexError`` if it is not one."""
    if not isinstance(value, dict):
        raise ActiveIndexError(f"sync_state.{PREVIOUS_KEY} is not an object: {value!r}")
    try:
        return _PREVIOUS_ADAPTER.validate_json(json.dumps(value), strict=True)
    except ValidationError as error:
        raise ActiveIndexError(f"sync_state.{PREVIOUS_KEY} does not parse: {error}") from error


def port_of(url: str | None) -> int | None:
    """The port of a URL such as ``http://localhost:7010``, or ``None``."""
    if not url:
        return None
    try:
        return urlsplit(url).port
    except ValueError:
        return None


def legacy_index(settings: Settings) -> ActiveIndex:
    """Generation 0: ``LAE_QLEVER_URL`` (``url`` is ``""`` without it: no QLever)."""
    url = settings.qlever_url or ""
    return ActiveIndex(
        generation=0,
        url=url,
        update_url=settings.qlever_update_url or url,
        name=None,
        port=port_of(url),
        dir=None,
        managed=False,
        built_through=None,
        snapshot_at=None,
        context_version=None,
        expander_version=None,
        rebuild_id=None,
        swapped_at=None,
    )


def index_of(value: Any, settings: Settings) -> ActiveIndex:
    """The index a stored ``qlever_active`` value names (``None``: no row, the legacy index)."""
    return legacy_index(settings) if value is None else parse_active(value)


async def read_active(conn: asyncpg.Connection, settings: Settings) -> ActiveIndex:
    """The active index on an ``asyncpg`` connection; ``ActiveIndexError`` if it does not parse."""
    raw: str | None = await conn.fetchval(
        "SELECT value::text FROM sync_state WHERE key = $1", ACTIVE_KEY
    )
    return index_of(None if raw is None else json.loads(raw), settings)


async def read_active_session(session: AsyncSession, settings: Settings) -> ActiveIndex:
    """The active index through a SQLAlchemy session (``ActiveIndexError`` as ``read_active``)."""
    value = await session.scalar(select(SyncState.value).where(SyncState.key == ACTIVE_KEY))
    return index_of(value, settings)


def access_token(settings: Settings) -> str | None:
    """``LAE_QLEVER_ACCESS_TOKEN``, the token of every index."""
    token = settings.qlever_access_token
    return token.get_secret_value() if token is not None else None


def client_for(
    index: ActiveIndex,
    settings: Settings,
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_TIMEOUT_S,
    query_timeout: float | None = None,
    transport: QueryTransport | None = None,
) -> QLeverClient:
    """A client of ``index`` with the installation's access token."""
    return QLeverClient(
        index.url,
        index.update_url or index.url,
        access_token(settings),
        http_client=http_client,
        timeout=timeout,
        query_timeout=query_timeout,
        transport=transport,
    )


async def active_client(
    session: AsyncSession,
    settings: Settings,
    http_client: httpx.AsyncClient,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,  # noqa: ASYNC109  (the client's timeout)
    query_timeout: float | None = None,
) -> QLeverClient | None:
    """A client of the active index, or ``None`` without any QLever.

    Raises ``ActiveIndexError`` (logged ``qlever_active_unreadable``) when the row does not parse;
    a caller answers as for "QLever unavailable".
    """
    try:
        index = await read_active_session(session, settings)
    except ActiveIndexError as error:
        logger.error("qlever_active_unreadable", error=str(error)[:500])
        raise
    if not index.configured:
        return None
    return client_for(
        index, settings, http_client=http_client, timeout=timeout, query_timeout=query_timeout
    )


ClientMaker = Callable[[ActiveIndex], QLeverClient]
"""Builds the client of one index (tests: a store-backed client per index)."""


@dataclass(slots=True)
class IndexClients:
    """The clients of the live index for one request or command: a factory, never a client.

    ``client(index)`` is the client of the index a reader resolved (the referrer check binds its
    index query to the index of the mark it read, contract §2.6); ``current(session)`` resolves
    the active index now. ``make`` replaces ``client_for`` (tests).

    ``current_search(session)`` is for a query over the search triples (batch selection): the
    client that carries it, over ``search_transport``, with the index's generation;
    ``search_versions`` says whether that index can answer it (ADR-0074).
    """

    settings: Settings
    http_client: httpx.AsyncClient | None = None
    timeout: float = DEFAULT_TIMEOUT_S
    make: ClientMaker | None = None
    search_transport: QueryTransport | None = None
    search_versions: SearchVersions = field(default_factory=SearchVersions)

    def client(
        self, index: ActiveIndex, *, query_timeout: float | None = None
    ) -> QLeverClient | None:
        """The client of ``index``; ``None`` when it has no URL (no QLever). ``query_timeout`` is
        QLever's own limit for each query (ADR-0071)."""
        if not index.configured:
            return None
        if self.make is not None:
            return self.make(index)
        return client_for(
            index,
            self.settings,
            http_client=self.http_client,
            timeout=self.timeout,
            query_timeout=query_timeout,
        )

    def index_of(self, value: Any) -> ActiveIndex:
        """The index a stored ``qlever_active`` value names (``ActiveIndexError``)."""
        return index_of(value, self.settings)

    async def _active(self, session: AsyncSession) -> ActiveIndex:
        try:
            return await read_active_session(session, self.settings)
        except ActiveIndexError as error:
            logger.error("qlever_active_unreadable", error=str(error)[:500])
            raise

    async def current(self, session: AsyncSession) -> QLeverClient | None:
        """The client of the active index now (``ActiveIndexError`` if the row does not parse)."""
        return self.client(await self._active(session))

    async def current_search(
        self, session: AsyncSession, *, query_timeout: float | None = None
    ) -> tuple[QLeverClient, int] | None:
        """As ``current``, for a query over the search triples, with the index's generation;
        ``query_timeout`` is QLever's own limit for each query (ADR-0071)."""
        index = await self._active(session)
        if not index.configured:
            return None
        if self.make is not None:
            return self.make(index), index.generation
        client = client_for(
            index,
            self.settings,
            http_client=self.http_client,
            timeout=self.timeout,
            query_timeout=query_timeout,
            transport=self.search_transport,
        )
        return client, index.generation
