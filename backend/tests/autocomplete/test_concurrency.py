"""A build and the scheduler's job against publishes and deletes (contract 2.20c §7, 37 to 39).

Interleavings are forced: a call is parked, or a transaction is held open, and the other side is
seen to wait in ``pg_stat_activity``. Nothing sleeps.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

import lae.autocomplete.build as build_module
import lae.publish.service as publish_module
from lae.autocomplete.build import fill_labels, index_batches
from lae.autocomplete.store import index_pending
from tests.auth.conftest import Served
from tests.autocomplete.support import (
    assert_current,
    assert_gone,
    connect,
    found_uris,
    read,
    stored,
)
from tests.crdt.helpers import eventually
from tests.curation.conftest import Curated, waiting
from tests.merge.conftest import Park
from tests.publish.conftest import Caller, Network, person
from tests.search.conftest import word
from tests.sync.conftest import publish_edit, publish_new, rename

pytestmark = pytest.mark.usefixtures("ready")

WAIT_S = 20


async def forgotten(db_url: str, uri: str) -> None:
    """The entity is missing, as before a build."""
    async with connect(db_url) as conn:
        await conn.execute("DELETE FROM autocomplete_entities WHERE uri = $1", uri)


async def pending(db_url: str, uri: str) -> None:
    async with connect(db_url) as conn:
        await conn.execute("UPDATE autocomplete_entities SET pending = true WHERE uri = $1", uri)


async def published(served: Served, who: Caller) -> tuple[UUID, str]:
    return await publish_new(served, who, {"identified_by": person(word())["identified_by"]})


@pytest.mark.parametrize("when", ["between_lock_and_read", "before_the_lock", "uncommitted"])
async def test_publish_during_fill(
    served: Served,
    network: Network,
    editor: Caller,
    db_url: str,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    when: str,
) -> None:
    record_id, uri = await published(served, editor)
    await forgotten(db_url, uri)
    new = word()

    def publishing() -> asyncio.Task[int]:
        return asyncio.create_task(
            publish_edit(served, network, editor, db_engine, record_id, rename(new))
        )

    async with connect(db_url) as conn:
        if when == "between_lock_and_read":
            park = Park(monkeypatch, build_module, "_records")
            filling = asyncio.create_task(fill_labels(conn, [uri]))
            await park.wait()
            publish = publishing()
            await eventually(waiting(db_engine), seconds=WAIT_S)  # for the row the batch holds
            park.release.set()
            assert (await filling).added == 1
            await publish
        elif when == "before_the_lock":
            park = Park(monkeypatch, build_module, "_lock")
            filling = asyncio.create_task(fill_labels(conn, [uri]))
            await park.wait()  # the batch has seen that the entity is missing
            await publishing()
            park.release.set()
            await filling
        else:
            park = Park(monkeypatch, publish_module, "upsert_entity_labels_for_record", after=True)
            publish = publishing()
            await park.wait()
            # The row is held: the batch neither waits nor reads the old version.
            assert await asyncio.wait_for(fill_labels(conn, [uri]), WAIT_S) == (0, 0, [uri])
            park.release.set()
            await publish
            assert await fill_labels(conn, [uri]) == (0, 0, ())
        await index_batches(conn, 100, 10)
    await assert_current(db_url, uri)
    assert await found_uris(served.client, editor.headers, new) == [uri]


async def test_publish_during_index_pending(
    served: Served,
    network: Network,
    editor: Caller,
    db_url: str,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record_id, uri = await published(served, editor)
    # The job first: the publish waits for it, then writes its own names.
    await pending(db_url, uri)
    async with connect(db_url) as conn:
        transaction = conn.transaction()
        await transaction.start()
        assert await index_pending(conn) >= 1
        new = word()
        publish = asyncio.create_task(
            publish_edit(served, network, editor, db_engine, record_id, rename(new))
        )
        await eventually(waiting(db_engine), seconds=WAIT_S)
        await transaction.commit()
        await publish
        await assert_current(db_url, uri)
        assert await found_uris(served.client, editor.headers, new) == [uri]
        # The publish first: the job passes the row over, and has nothing to do afterwards.
        await pending(db_url, uri)
        park = Park(monkeypatch, publish_module, "upsert_entity_labels_for_record", after=True)
        last = word()
        publish = asyncio.create_task(
            publish_edit(served, network, editor, db_engine, record_id, rename(last))
        )
        await park.wait()
        await asyncio.wait_for(index_batches(conn, 100, 10), WAIT_S)
        row = await read(conn, uri)
        assert row is not None and row.pending
        park.release.set()
        await publish
        assert await index_pending(conn) == 0
    await assert_current(db_url, uri)
    assert await found_uris(served.client, editor.headers, last) == [uri]


async def test_delete_during_index_pending(
    curated: Curated, editor: Caller, db_url: str, db_engine: AsyncEngine
) -> None:
    first_id, first = await published(curated.served, editor)
    _, second = await published(curated.served, editor)
    await pending(db_url, first)
    async with connect(db_url) as conn, connect(db_url) as other:
        transaction = conn.transaction()
        await transaction.start()
        assert await index_pending(conn) >= 1
        delete = asyncio.create_task(
            curated.client.delete(f"/api/records/{first_id}", headers=editor.headers)
        )
        await eventually(waiting(db_engine), seconds=WAIT_S)
        await transaction.commit()
        assert (await delete).status_code == 200
        await assert_gone(db_url, first)
        # The delete first: its cascade holds the row.
        await pending(db_url, second)
        transaction = other.transaction()
        await transaction.start()
        await other.execute("DELETE FROM entity_labels WHERE uri = $1", second)
        await asyncio.wait_for(index_batches(conn, 100, 10), WAIT_S)
        row = await stored(db_url, second)
        assert row is not None and row.pending
        await transaction.commit()
        assert await index_pending(conn) == 0
    await assert_gone(db_url, second)
