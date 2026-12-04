"""The public change feed: IIIF Change Discovery API 1.0 over ActivityStreams (Step 2.16).

``GET /activity/stream`` is an ``OrderedCollection`` with ``first`` and ``last``;
``GET /activity/stream/page/{n}`` an ``OrderedCollectionPage``. No authentication (conventions
§9). ADR-0055 records the choices below.

**One activity per ``record_revisions`` row**, in ``id`` order. Every row is a published version:
drafts never reach the table, so nothing a draft holds can appear. An activity names only the
record's URI and class (``records.uri``, ``records.type``) and, for a ``Move``, the target's;
never the version's data, so no internal node IRI either. The type follows the row's ``kind``:

=====================================  ==========================================
``publish``, version 1                  ``Create``
``publish``, later versions             ``Update`` (also a revert, which publishes)
``delete``                              ``Delete``
``merge_source``                        ``Move``, ``target`` the merge's target
``merge_target``, ``merge_referrer``    ``Update``
``unmerge_source``                      ``Create`` (the URI resolves again)
``unmerge_target``, ``unmerge_referrer`` ``Update``
=====================================  ==========================================

The target of a ``Move`` is the merge batch's ``target_record_id``, which never changes, not
``records.merged_into``, which an unmerge clears. Rows are never changed or removed, and nothing
here depends on a record's present status: a record deleted later keeps its earlier activities.

**Pages are blocks of ids.** Page ``n`` holds the rows with ``(n - 1) * 100 < id <= n * 100``.
Ids a rolled-back transaction took leave gaps, so a page can hold fewer than 100 activities; a
page with none is skipped by ``prev`` and ``next`` and answers 404 ``LAE-STREAM-001``. Every
lookup is a range of the primary key: no page costs more than its own rows, however deep.

**Only settled rows are shown.** An id is taken when the row is inserted, before its transaction
commits, so a row with a lower id can become visible after one with a higher id. A page that had
been shown complete would then change. ``Horizon`` therefore finds ``H``, an id such that no row
with an id up to ``H`` can still appear: it reads the identity sequence, then which other
transactions hold ``ROW EXCLUSIVE`` on ``record_revisions`` (every insert takes that lock before
it draws an id and keeps it until it ends). Once all of those have ended, every id up to the
value read is committed or never will be. The stream shows rows with ``id <= H`` only, so a page
that has a ``next`` never changes again: it is served with ``Cache-Control: public,
max-age=3600``; the last page, which grows, with ``no-cache``, as is the collection. ``H`` is kept
per process and checked at most every ``RECHECK_SECONDS``; a process that starts while inserts
are open waits for them up to ``SETTLE_WAIT_SECONDS`` once.

**endTime** is when the version was published (``created_at``), with two corrections so that it
never decreases along the stream, which a client walking backwards relies on (Change Discovery
§3.2, §4). The revision of a bulk-loaded version, back-filled when the record is first changed
(``published_by`` NULL, ADR-0023), carries the load time; its activity takes the time of the
version written with it. ``created_at`` is its transaction's start, so concurrent writers can
interleave times and ids; each ``endTime`` is the greatest time from ``ENDTIME_WINDOW`` ids
before its page to the row itself.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Final

import orjson
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.app import get_app_settings
from lae.db.session import get_session
from lae.settings import Settings

DISCOVERY_CONTEXT: Final = "http://iiif.io/api/discovery/1/context.json"
MEDIA_TYPE: Final = f'application/ld+json;profile="{DISCOVERY_CONTEXT}"'

PAGE_SIZE: Final = 100
"""Ids per page: page ``n`` is ``((n - 1) * PAGE_SIZE, n * PAGE_SIZE]``."""

FULL_PAGE_CACHE: Final = "public, max-age=3600"
"""``Cache-Control`` of a page that has a ``next`` (it never changes again)."""

LIVE_CACHE: Final = "no-cache"
"""``Cache-Control`` of the collection and of the last page."""

ENDTIME_WINDOW: Final = 1000
"""How many ids before a page the running maximum of ``endTime`` starts."""

RECHECK_SECONDS: Final = 0.5
"""A process reads the sequence and the lock table at most this often."""

SETTLE_WAIT_SECONDS: Final = 2.0
"""How long a request waits for open inserts when the process knows no horizon yet."""

SETTLE_POLL_SECONDS: Final = 0.02

PAGE_NOT_FOUND: Final = "LAE-STREAM-001"
"""404: the stream has no page ``n`` (param ``page``): out of range, or a block of ids that holds
no activity."""

HORIZON_STATE: Final = "activity_horizon"
"""``app.state`` attribute holding the process's ``Horizon``."""

ACTIVITY_TYPES: Final[dict[str, str]] = {
    "delete": "Delete",
    "merge_source": "Move",
    "merge_target": "Update",
    "merge_referrer": "Update",
    "unmerge_source": "Create",
    "unmerge_target": "Update",
    "unmerge_referrer": "Update",
}
"""Activity type of each revision kind other than ``publish`` (see the module docstring)."""

_SEQUENCE_VALUE = text(
    "SELECT coalesce(pg_sequence_last_value("
    "pg_get_serial_sequence('record_revisions', 'id')::regclass), 0)"
)
_INSERTERS = text(
    "SELECT virtualtransaction FROM pg_locks "
    "WHERE locktype = 'relation' AND relation = 'record_revisions'::regclass "
    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
    "AND mode = 'RowExclusiveLock' AND pid IS DISTINCT FROM pg_backend_pid()"
)
_FIRST_ID = text("SELECT min(id) FROM record_revisions WHERE id <= :horizon")
_LAST_ID = text("SELECT max(id) FROM record_revisions WHERE id <= :horizon")
_PREVIOUS_ID = text("SELECT max(id) FROM record_revisions WHERE id <= :below")
_NEXT_ID = text("SELECT min(id) FROM record_revisions WHERE id > :above AND id <= :horizon")
_PAGE_ROWS = text(
    """
    SELECT w.id, w.version, w.kind, w.end_time, r.uri, r.type,
           t.uri AS target_uri, t.type AS target_type
    FROM (
        SELECT e.id, e.record_id, e.version, e.kind, e.merge_batch_id,
               max(e.at) OVER (ORDER BY e.id) AS end_time
        FROM (
            SELECT rv.id, rv.record_id, rv.version, rv.kind::text AS kind, rv.merge_batch_id,
                   CASE WHEN rv.published_by IS NULL THEN coalesce(
                       (SELECT nx.created_at FROM record_revisions nx
                        WHERE nx.record_id = rv.record_id AND nx.version = rv.version + 1),
                       rv.created_at)
                   ELSE rv.created_at END AS at
            FROM record_revisions rv
            WHERE rv.id > :window_from AND rv.id <= :upto
        ) e
    ) w
    JOIN records r ON r.id = w.record_id
    LEFT JOIN merge_batches mb ON w.kind = 'merge_source' AND mb.id = w.merge_batch_id
    LEFT JOIN records t ON t.id = mb.target_record_id
    WHERE w.id > :start
    ORDER BY w.id
    """
)

router = APIRouter(prefix="/activity", tags=["public"])


@dataclass
class Horizon:
    """The process's settled horizon ``H`` of ``record_revisions`` ids (module docstring)."""

    settled: int = 0
    pending: list[tuple[int, frozenset[str]]] = field(default_factory=list)
    checked_at: float = float("-inf")
    known: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def observe(self, last: int, inserters: frozenset[str]) -> None:
        """Record one reading: ``last`` from the sequence, then the open inserters.

        A reading taken while inserts were open settles once none of those is open any more.
        """
        waiting: list[tuple[int, frozenset[str]]] = []
        for value, open_then in self.pending:
            if open_then & inserters:
                waiting.append((value, open_then))
            else:
                self.settled = max(self.settled, value)
                self.known = True
        if inserters:
            waiting.append((last, inserters))
        else:
            self.settled = max(self.settled, last)
            self.known = True
        self.pending = [entry for entry in waiting if entry[0] > self.settled][-64:]

    async def read(self, session: AsyncSession) -> int:
        """Return ``H``, reading the database if the last reading is older than the recheck."""
        async with self.lock:
            if time.monotonic() - self.checked_at >= RECHECK_SECONDS:
                await self._check(session)
                deadline = time.monotonic() + SETTLE_WAIT_SECONDS
                while not self.known and self.pending and time.monotonic() < deadline:
                    await asyncio.sleep(SETTLE_POLL_SECONDS)
                    await self._check(session)
                self.checked_at = time.monotonic()
            return self.settled

    async def _check(self, session: AsyncSession) -> None:
        # The sequence first: an insert that drew an id up to ``last`` holds its lock until it
        # ends, so it is either among the inserters read next or over.
        last = int(await session.scalar(_SEQUENCE_VALUE) or 0)
        inserters = frozenset((await session.execute(_INSERTERS)).scalars())
        await session.rollback()  # end the read-only transaction; later reads see new commits
        self.observe(last, inserters)


def horizon_of(request: Request) -> Horizon:
    """The ``Horizon`` of this application (created on first use)."""
    found = getattr(request.app.state, HORIZON_STATE, None)
    if not isinstance(found, Horizon):
        found = Horizon()
        setattr(request.app.state, HORIZON_STATE, found)
    return found


def stream_url(settings: Settings) -> str:
    """``…/activity/stream`` on the host of the record URIs (beside ``/id/``)."""
    base = settings.base_uri
    root = base.removesuffix("id/") if base.endswith("/id/") else base
    return root + "activity/stream"


def page_of(revision_id: int) -> int:
    """The page that holds ``revision_id``."""
    return (revision_id - 1) // PAGE_SIZE + 1


def end_time(value: datetime) -> str:
    """``xsd:dateTime`` in UTC, whole seconds (Change Discovery §3.3 ``endTime``)."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def activity(row: Any) -> dict[str, Any]:
    """The activity of one revision row (see the module docstring)."""
    if row.kind == "publish":
        kind = "Create" if row.version == 1 else "Update"
    else:
        kind = ACTIVITY_TYPES.get(row.kind, "Update")
    item: dict[str, Any] = {"type": kind, "object": {"id": row.uri, "type": row.type}}
    if kind == "Move":
        if row.target_uri is None:  # a merge revision always has its batch; never without one
            item["type"] = "Delete"
        else:
            item["target"] = {"id": row.target_uri, "type": row.target_type}
    item["endTime"] = end_time(row.end_time)
    return item


def _reference(url: str, kind: str) -> dict[str, str]:
    return {"id": url, "type": kind}


def _json(document: dict[str, Any], cache_control: str) -> Response:
    return Response(
        orjson.dumps(document), media_type=MEDIA_TYPE, headers={"Cache-Control": cache_control}
    )


@router.get(
    "/stream",
    response_class=Response,
    responses={status.HTTP_200_OK: {"content": {MEDIA_TYPE: {}}}},
)
async def stream(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Response:
    """The change feed's ``OrderedCollection`` (``first`` and ``last`` page)."""
    horizon = await horizon_of(request).read(session)
    url = stream_url(settings)
    document: dict[str, Any] = {
        "@context": DISCOVERY_CONTEXT,
        "id": url,
        "type": "OrderedCollection",
    }
    first = await session.scalar(_FIRST_ID, {"horizon": horizon})
    last = await session.scalar(_LAST_ID, {"horizon": horizon})
    if first is not None and last is not None:
        document["first"] = _reference(f"{url}/page/{page_of(first)}", "OrderedCollectionPage")
        document["last"] = _reference(f"{url}/page/{page_of(last)}", "OrderedCollectionPage")
    return _json(document, LIVE_CACHE)


@router.get(
    "/stream/page/{page}",
    response_class=Response,
    responses={
        status.HTTP_200_OK: {"content": {MEDIA_TYPE: {}}},
        status.HTTP_404_NOT_FOUND: {"description": PAGE_NOT_FOUND},
    },
)
async def stream_page(
    page: int,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Response:
    """One ``OrderedCollectionPage``: the activities with ids in the page's block."""
    horizon = await horizon_of(request).read(session)
    start = (page - 1) * PAGE_SIZE
    upto = min(page * PAGE_SIZE, horizon)
    rows = (
        []
        if page < 1 or start >= upto
        else (
            await session.execute(
                _PAGE_ROWS,
                {"window_from": max(start - ENDTIME_WINDOW, 0), "upto": upto, "start": start},
            )
        ).all()
    )
    if not rows:
        raise ApiError(status.HTTP_404_NOT_FOUND, PAGE_NOT_FOUND, {"page": page})
    url = stream_url(settings)
    document: dict[str, Any] = {
        "@context": DISCOVERY_CONTEXT,
        "id": f"{url}/page/{page}",
        "type": "OrderedCollectionPage",
        "partOf": _reference(url, "OrderedCollection"),
    }
    previous = await session.scalar(_PREVIOUS_ID, {"below": start})
    if previous is not None:
        document["prev"] = _reference(f"{url}/page/{page_of(previous)}", "OrderedCollectionPage")
    following = await session.scalar(_NEXT_ID, {"above": page * PAGE_SIZE, "horizon": horizon})
    if following is not None:
        document["next"] = _reference(f"{url}/page/{page_of(following)}", "OrderedCollectionPage")
    document["orderedItems"] = [activity(row) for row in rows]
    return _json(document, FULL_PAGE_CACHE if following is not None else LIVE_CACHE)
