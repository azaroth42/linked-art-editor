"""The change feed's and Memento's queries read indexes, never all of ``record_revisions``.

Step 2.16: with a few thousand revisions (statistics analysed), the plan of every query a stream
page, the collection, a Memento lookup and a TimeMap run has no sequential scan of
``record_revisions``. The page is a range of the primary key; a record's versions come from the
``(record_id, version)`` unique index. No migration was needed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Select, TextClause, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.api import activity
from lae.api.versions import at_or_before, revision_times
from lae.db.models import Record
from tests.api.test_activity import many_revisions

RECORDS = 30
VERSIONS = 100


@pytest.fixture
async def thousands(db_engine: AsyncEngine) -> list[Any]:
    """3,000 revisions of 30 records, analysed; return the records."""
    ids = [(await many_revisions(db_engine, VERSIONS))[1] for _ in range(RECORDS)]
    async with db_engine.connect() as connection:
        await connection.execute(text("ANALYZE record_revisions"))
        await connection.execute(text("ANALYZE records"))
        await connection.commit()
    async with AsyncSession(db_engine) as session:
        return [await session.get(Record, record_id) for record_id in ids]


async def plan(engine: AsyncEngine, statement: TextClause | Select[Any], **params: Any) -> str:
    if isinstance(statement, Select):
        sql = str(
            statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
        )
        explained = text("EXPLAIN " + sql)
    else:
        explained = text("EXPLAIN " + str(statement.text))
    async with engine.connect() as connection:
        rows = (await connection.execute(explained, params)).scalars().all()
    return "\n".join(rows)


def assert_indexed(found: str) -> None:
    assert "Seq Scan on record_revisions" not in found, found
    assert "record_revisions" in found and "Index" in found, found


async def test_stream_queries_use_the_primary_key(
    db_engine: AsyncEngine, thousands: list[Any]
) -> None:
    async with db_engine.connect() as connection:
        top = int((await connection.execute(text("SELECT max(id) FROM record_revisions"))).scalar())
    total = RECORDS * VERSIONS
    assert top >= total
    middle = activity.page_of(top - total // 2)
    start = (middle - 1) * activity.PAGE_SIZE
    assert_indexed(
        await plan(
            db_engine,
            activity._PAGE_ROWS,
            window_from=start - activity.ENDTIME_WINDOW,
            upto=start + activity.PAGE_SIZE,
            start=start,
        )
    )
    for statement, params in (
        (activity._FIRST_ID, {"horizon": top}),
        (activity._LAST_ID, {"horizon": top}),
        (activity._PREVIOUS_ID, {"below": start}),
        (activity._NEXT_ID, {"above": start + activity.PAGE_SIZE, "horizon": top}),
    ):
        assert_indexed(await plan(db_engine, statement, **params))


async def test_memento_lookups_use_the_record_version_index(
    db_engine: AsyncEngine, thousands: list[Any]
) -> None:
    record = thousands[RECORDS // 2]
    when = datetime.now(UTC)
    assert_indexed(await plan(db_engine, at_or_before(record, when)))
    assert_indexed(await plan(db_engine, revision_times(record)))
