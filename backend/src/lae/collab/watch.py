"""Watches: a user's watchlist of records, Sets and Value Sets (Step 2.9; spec §4).

``watch`` and ``unwatch`` are idempotent: watching twice keeps one row, unwatching what is not
watched does nothing. A watch names an existing target: ``record`` any record (by UUID),
``set`` a record of type ``Set`` (it also covers the records whose data names the Set in
``member_of``), ``vocabulary`` a Value Set (by id); otherwise 404 ``LAE-COLLAB-007``. Who
receives what is ``lae.collab.notify``'s business; ``vocabulary`` watches are stored and listed,
and no Step 2.9 event reaches them yet.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from lae.collab import errors
from lae.db.models import Record, Vocabulary, Watch, WatchTargetKind

SET_TYPE: Final = "Set"


class WatchView(BaseModel):
    """One entry of the caller's watchlist."""

    target_kind: WatchTargetKind
    target_id: str
    created_at: datetime


async def _target_exists(session: AsyncSession, kind: WatchTargetKind, target_id: str) -> bool:
    if kind is WatchTargetKind.VOCABULARY:
        return await session.get(Vocabulary, target_id) is not None
    try:
        record_id = UUID(target_id)
    except ValueError:
        return False
    found = await session.scalar(select(Record.type).where(Record.id == record_id))
    return found is not None and (kind is WatchTargetKind.RECORD or found == SET_TYPE)


def _normalized(kind: WatchTargetKind, target_id: str) -> str:
    """A record's id in its canonical form (``UUID`` text), so one target is one row."""
    if kind is WatchTargetKind.VOCABULARY:
        return target_id
    try:
        return str(UUID(target_id))
    except ValueError:
        return target_id


async def watch(
    session: AsyncSession, user_id: UUID, kind: WatchTargetKind, target_id: str
) -> None:
    """Add the target to the user's watchlist (no-op if there); 404 ``LAE-COLLAB-007``."""
    target_id = _normalized(kind, target_id)
    if not await _target_exists(session, kind, target_id):
        raise errors.watch_target_not_found(kind.value, target_id)
    await session.execute(
        insert(Watch)
        .values(user_id=user_id, target_kind=kind, target_id=target_id)
        .on_conflict_do_nothing(index_elements=[Watch.user_id, Watch.target_kind, Watch.target_id])
    )


async def unwatch(
    session: AsyncSession, user_id: UUID, kind: WatchTargetKind, target_id: str
) -> None:
    """Remove the target from the user's watchlist (no-op if absent)."""
    await session.execute(
        delete(Watch).where(
            Watch.user_id == user_id,
            Watch.target_kind == kind,
            Watch.target_id == _normalized(kind, target_id),
        )
    )


async def list_watches(
    session: AsyncSession,
    user_id: UUID,
    *,
    kind: WatchTargetKind | None = None,
    target_id: str | None = None,
) -> list[WatchView]:
    """The user's watches, newest first (optionally of one kind, or one target)."""
    statement = select(Watch.target_kind, Watch.target_id, Watch.created_at).where(
        Watch.user_id == user_id
    )
    if kind is not None:
        statement = statement.where(Watch.target_kind == kind)
        if target_id is not None:
            statement = statement.where(Watch.target_id == _normalized(kind, target_id))
    rows = await session.execute(
        statement.order_by(Watch.created_at.desc(), Watch.target_kind, Watch.target_id)
    )
    return [
        WatchView(target_kind=row_kind, target_id=row_id, created_at=created_at)
        for row_kind, row_id, created_at in rows
    ]
