"""The guide's Verify for Step 2.8 (backend half; **QLever** with ``LAE_TEST_QLEVER_PORT``).

500 bulk-loaded records, members of one ``Set`` and classified as a painting, are in the index.
A find-and-replace over the Set (resolved through QLever) replaces the painting by a sculpture
at ``classified_as``; the commit writes them in chunks of 200 (three transactions), one new
version, one revision and one outbox event each; after the worker has run, the index has the new
URI on all 500 and the old on none. The revert restores every record's data exactly, as a new
version, and the index follows again.
"""

from __future__ import annotations

from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.batch.service import CHUNK_SIZE, summary_of
from lae.db.models import EditBatch, EditBatchStatus, OutboxEvent, Record, RecordRevision
from lae.projection import canonical_json
from tests.batch.conftest import (
    PAINTING,
    PRINT,
    SCULPTURE,
    Curated,
    StartQLever,
    a_set,
    act,
    bulk_load,
    index_all,
    new_uri,
    stage,
    sync,
    thing,
    typed,
)
from tests.publish.conftest import Caller

pytestmark = pytest.mark.usefixtures("fresh_index")

RECORDS = 500


async def test_find_replace_over_500_records_commits_in_chunks_and_reverts(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    backend: StartQLever | None,
) -> None:
    if backend is not None:
        curated.qlever = (await backend()).client()
    client = curated.qlever
    assert client is not None
    set_uri = new_uri()
    documents = [a_set(set_uri, "Paintings to check")]
    documents += [
        thing(
            new_uri(),
            f"Object {n}",
            types=[PAINTING, PRINT] if n % 7 else [PAINTING],
            sets=(set_uri,),
        )
        for n in range(RECORDS)
    ]
    # One record outside the Set that cites the painting too: the selector must leave it alone.
    outsider = thing(new_uri(), "Not in the set", types=[PAINTING])
    documents.append(outsider)
    ids = await bulk_load(db_engine, documents)
    set_id, members = ids[0], ids[1:-1]
    await index_all(client, documents)
    assert await typed(client, PAINTING) == RECORDS + 1
    async with AsyncSession(db_engine) as session:
        before = {
            record.id: record.data
            for record in await session.scalars(select(Record).where(Record.id.in_(members)))
        }

    staged = await stage(
        curated,
        editor,
        {
            "selector": {"set": str(set_id)},
            "path": "classified_as",
            "old_uri": PAINTING,
            "new_uri": SCULPTURE,
        },
    )
    assert staged.status_code == 201, staged.text
    view = staged.json()
    batch_id = UUID(view["id"])
    assert view["status"] == "staged"
    assert view["selected"] == RECORDS  # every record citing the Set; not the outsider
    assert sorted(UUID(item["record_id"]) for item in view["records"]) == sorted(members)
    assert {tuple(item["paths"]) for item in view["records"]} == {("/classified_as/0",)}

    committed = await act(curated, editor, batch_id, "commit")
    assert committed.status_code == 200, committed.text
    result = committed.json()
    assert result["refused"] == []
    assert sorted(UUID(i) for i in result["written"]) == sorted(members)
    assert result["chunks"] == -(-RECORDS // CHUNK_SIZE) == 3
    assert result["status"] == "committed"

    async with AsyncSession(db_engine) as session:
        revisions = await session.scalar(
            select(func.count())
            .select_from(RecordRevision)
            .where(RecordRevision.summary == summary_of(batch_id))
        )
        events = await session.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.payload["edit_batch_id"].astext == str(batch_id))
        )
        versions = set(await session.scalars(select(Record.version).where(Record.id.in_(members))))
        batch = await session.get(EditBatch, batch_id)
        assert batch is not None and batch.status is EditBatchStatus.COMMITTED
        outside = await session.get(Record, ids[-1])
        assert outside is not None and outside.version == 1
    assert revisions == RECORDS
    assert events == RECORDS
    assert versions == {2}

    await sync(conn, client)
    assert await typed(client, SCULPTURE) == RECORDS
    assert await typed(client, PAINTING) == 1  # the outsider

    reverted = await act(curated, editor, batch_id, "revert")
    assert reverted.status_code == 200, reverted.text
    undone = reverted.json()
    assert undone["left"] == []
    assert sorted(UUID(i) for i in undone["restored"]) == sorted(members)
    assert undone["status"] == "reverted"
    async with AsyncSession(db_engine) as session:
        for record in await session.scalars(select(Record).where(Record.id.in_(members))):
            assert record.version == 3
            assert canonical_json(record.data) == canonical_json(before[record.id])
        restored = await session.scalar(
            select(func.count())
            .select_from(RecordRevision)
            .where(RecordRevision.summary == summary_of(batch_id, revert=True))
        )
    assert restored == RECORDS

    await sync(conn, client)
    assert await typed(client, SCULPTURE) == 0
    assert await typed(client, PAINTING) == RECORDS + 1
