"""``lae.db.locks.lock_records``: the record lock order L1 (contract 2.5 §2.4, §3.1; test 7)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.db.locks import SharedRow, lock_records
from lae.db.models import Record, RecordStatus
from tests.api.conftest import id_of, insert_record, new_uri, titled_record


async def _records(engine: AsyncEngine, count: int) -> list[UUID]:
    ids = []
    for _ in range(count):
        uri = new_uri()
        await insert_record(engine, titled_record(uri, "A", "B", "https://vocab.test/t"))
        ids.append(id_of(uri))
    return sorted(ids)


async def test_lock_records_takes_each_row_once_in_uuid_order(db_engine: AsyncEngine) -> None:
    first, second, third, fourth, fifth = await _records(db_engine, 5)
    missing = UUID(str(uuid7()))  # newer than all of them: sorts last
    captured: list[tuple[str, list[UUID]]] = []

    def capture(_c: Any, _cur: Any, statement: str, parameters: Any, *_: Any) -> None:
        if "FROM records" in statement and " FOR " in statement:
            values = parameters if isinstance(parameters, (list, tuple)) else [parameters]
            captured.append((statement, [value for value in values if isinstance(value, UUID)]))

    event.listen(db_engine.sync_engine, "before_cursor_execute", capture)
    try:
        async with AsyncSession(db_engine) as session, session.begin():
            updated, shared = await lock_records(
                session,
                update=[fourth, first],
                share={third, second, fourth, fifth, missing},
            )
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", capture)

    locked = [record_id for _, ids in captured for record_id in ids]
    assert locked == [first, second, third, fourth, fifth, missing]  # ascending, each once
    modes = [
        ("UPDATE" if "FOR UPDATE" in statement else "SHARE", ids) for statement, ids in captured
    ]
    # One statement per run of one mode: an id in both sets is locked once, FOR UPDATE.
    assert modes == [
        ("UPDATE", [first]),
        ("SHARE", [second, third]),
        ("UPDATE", [fourth]),
        ("SHARE", [fifth, missing]),
    ]
    assert all("ORDER BY records.id" in statement for statement, _ in captured)
    assert sorted(updated) == [first, fourth]
    assert all(isinstance(record, Record) for record in updated.values())
    assert sorted(shared) == [second, third, fifth]  # the missing id is absent
    assert shared[second] == SharedRow(second, shared[second].uri, RecordStatus.ACTIVE, 1, None)


async def test_lock_records_with_nothing_to_lock_issues_no_statement(
    db_engine: AsyncEngine,
) -> None:
    async with AsyncSession(db_engine) as session, session.begin():
        assert await lock_records(session, update=()) == ({}, {})


async def test_a_share_lock_lets_another_share_but_not_an_update(db_engine: AsyncEngine) -> None:
    """``FOR SHARE`` is what publish takes on its targets: other publishes referring to the same
    record proceed; a delete (``FOR UPDATE``) of it waits."""
    (record_id,) = await _records(db_engine, 1)
    async with AsyncSession(db_engine) as holder, holder.begin():
        await lock_records(holder, update=(), share=[record_id])
        async with AsyncSession(db_engine) as other, other.begin():
            await other.execute(text("SET LOCAL lock_timeout = '200ms'"))
            _, shared = await lock_records(other, update=(), share=[record_id])
            assert list(shared) == [record_id]
        async with AsyncSession(db_engine) as other:
            await other.begin()
            await other.execute(text("SET LOCAL lock_timeout = '200ms'"))
            try:
                await lock_records(other, update=[record_id])
            except Exception as error:  # LockNotAvailable, wrapped by SQLAlchemy
                assert "lock timeout" in str(error)
            else:
                raise AssertionError("FOR UPDATE was granted under a FOR SHARE lock")
            finally:
                await other.rollback()
