"""The record lock order: the one way to lock several ``records`` rows (Step 2.5, ADR-0044).

Contract ``docs/contracts/2.5-delete-protection.md`` §2.4 and §3.1:

- **L1.** A transaction that locks more than one ``records`` row locks all of them here, in one
  call: ascending UUID order (``sorted()`` of ``UUID``), each row once, before any
  ``crdt_drafts`` row and before it writes any table. A row it writes, or whose status it
  changes, is locked ``FOR UPDATE``; a row whose status and version it only relies on is
  locked ``FOR SHARE``. No ``records`` row is locked after that (no upgrade, no late addition).
- **L2.** ``crdt_drafts`` rows, in the same order, only after L1 (``lae.crdt.store``).
- **L3.** Everything else in any order; a deadlock there (SQLSTATE ``40P01``) repeats the whole
  write transaction, which takes L1 and L2 again.

The single-row locks of ``crdt-ws`` (``lae.crdt.store``) and of the draft reaper
(``lae.scheduler.reaper``) hold one ``records`` row each and are compatible with L1.

``FOR SHARE`` on a row does not block ``crdt-ws`` appending to its draft (``FOR KEY SHARE``);
it blocks a publish, delete or merge of that row (``FOR UPDATE``) until the holder ends.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from itertools import groupby
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.db.models import Record, RecordStatus


@dataclass(frozen=True, slots=True)
class SharedRow:
    """The columns of a ``records`` row locked ``FOR SHARE`` that a caller may rely on."""

    id: UUID
    uri: str
    status: RecordStatus
    version: int
    merged_into: UUID | None


async def lock_records(
    session: AsyncSession, *, update: Collection[UUID], share: Collection[UUID] = ()
) -> tuple[dict[UUID, Record], dict[UUID, SharedRow]]:
    """Lock ``update ∪ share`` in ascending UUID order; return the locked rows.

    An id in ``update`` is locked ``FOR UPDATE`` (also when it is in ``share``), every other
    one ``FOR SHARE``. The rows of ``update`` come back as ``Record`` objects loaded with
    ``populate_existing``; those of ``share`` as ``SharedRow``. An id without a row is absent
    from the result. One statement per maximal run of consecutive ids (in the sorted order) that
    take the same mode; PostgreSQL locks the rows of one statement in its ``ORDER BY`` order.
    """
    for_update = set(update)
    ids = sorted(for_update | set(share))
    updated: dict[UUID, Record] = {}
    shared: dict[UUID, SharedRow] = {}
    for exclusive, group in groupby(ids, key=for_update.__contains__):
        run = list(group)
        if exclusive:
            records = await session.scalars(
                select(Record)
                .where(Record.id.in_(run))
                .order_by(Record.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            updated.update((record.id, record) for record in records)
        else:
            rows = await session.execute(
                select(Record.id, Record.uri, Record.status, Record.version, Record.merged_into)
                .where(Record.id.in_(run))
                .order_by(Record.id)
                .with_for_update(read=True)
            )
            shared.update((row[0], SharedRow(*row)) for row in rows)
    return updated, shared
