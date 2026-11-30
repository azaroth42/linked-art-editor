"""The delete transaction under concurrency and failure (contract 2.5 §3.4; tests 24, 26, 27, 31).

Interleavings are forced, not hoped for: a delete or a publish is parked at a patched call and the
other side is confirmed waiting on a lock in ``pg_stat_activity`` (``waiting``); nothing sleeps.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.crdt import store
from lae.crdt.rooms import DraftSupersededError
from lae.curation import delete as delete_module
from lae.db.models import RecordStatus
from lae.projection import ops
from lae.publish import service
from tests.api.conftest import insert_labels, insert_record, new_uri, titled_record
from tests.crdt.helpers import eventually
from tests.curation.conftest import (
    Curated,
    delete,
    lock_waiters,
    outcome,
    waiting,
)
from tests.publish.conftest import (
    Caller,
    Network,
    Stored,
    caller,
    edit,
    new_draft,
    open_draft,
    person,
    publish,
    stored,
)

pytestmark = pytest.mark.usefixtures("fresh_index")


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


def names(document: dict[str, Any]) -> list[str]:
    return [name["content"] for name in document["identified_by"]]


async def published(curated: Curated, who: Caller, name: str = "Ada") -> tuple[UUID, str]:
    record_id, uri = await new_draft(curated.served, who, "Person", person(name))
    assert (await publish(curated.served, who, record_id)).status_code == 200
    return record_id, uri


def record_fingerprint(state: Stored) -> tuple[Any, ...]:
    """Everything a failed delete must leave as it was: the row, revisions, events, the label
    and the draft rows."""
    record = state.record
    assert record is not None
    draft = state.draft
    label = state.label
    return (
        state.counts,
        record.status,
        record.version,
        record.draft_epoch,
        record.etag,
        record.data,
        record.updated_at,
        None if draft is None else (draft.draft_epoch, draft.last_update_id, bytes(draft.state)),
        None if label is None else (label.labels, label.default_label, label.updated_at),
    )


def park(
    monkeypatch: pytest.MonkeyPatch, target: Any, name: str
) -> tuple[asyncio.Event, asyncio.Event]:
    """Park the first call of ``target.<name>`` before it runs; return ``(parked, release)``."""
    real = getattr(target, name)
    parked, release = asyncio.Event(), asyncio.Event()

    async def parking(*args: Any, **kwargs: Any) -> Any:
        if not parked.is_set():
            parked.set()
            await release.wait()
        return await real(*args, **kwargs)

    monkeypatch.setattr(target, name, parking)
    return parked, release


def park_after(
    monkeypatch: pytest.MonkeyPatch, target: Any, name: str
) -> tuple[asyncio.Event, asyncio.Event]:
    """Park the first call of ``target.<name>`` after it returned."""
    real = getattr(target, name)
    parked, release = asyncio.Event(), asyncio.Event()

    async def parking(*args: Any, **kwargs: Any) -> Any:
        result = await real(*args, **kwargs)
        if not parked.is_set():
            parked.set()
            await release.wait()
        return result

    monkeypatch.setattr(target, name, parking)
    return parked, release


# -- 24: a crash inside the transaction ---------------------------------------------------------


class Crash(Exception):
    """Stands for the process dying inside the transaction."""


@pytest.mark.parametrize(
    ("target", "name"),
    [
        (delete_module, "_tombstone"),  # after the back-fill
        (delete_module, "_add_delete_revision"),  # after records
        (delete_module, "_add_delete_event"),  # after the revision
        (delete_module, "_drop_label"),  # after the event
        (store, "delete_draft"),  # at delete_draft (everything else flushed)
        (delete_module, "write_admin_audit"),  # at the audit, one statement before the commit
    ],
    ids=["back-fill", "records", "revision", "event", "delete_draft", "audit"],
)
async def test_a_crash_inside_the_delete_leaves_everything_as_it_was(
    curated: Curated,
    network: Network,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    target: Any,
    name: str,
) -> None:
    editor = await caller(db_engine)
    uri = new_uri()  # bulk-loaded, so the back-fill writes a revision first
    loaded = await insert_record(db_engine, titled_record(uri, "Loaded", "Chargé", "urn:x:t"))
    await insert_labels(db_engine, uri, {"en": "Loaded"}, "Loaded")
    await open_draft(network, loaded.id)
    await edit(network, loaded.id, editor.id, add_name("Unpublished"))
    before = record_fingerprint(await stored(db_engine, loaded.id))
    assert before[0] == (0, 0, 1, 1, 1)

    with monkeypatch.context() as patched:

        def crashing(*args: Any, **kwargs: Any) -> Any:
            raise Crash(name)

        patched.setattr(target, name, crashing)
        with pytest.raises(Crash):
            await delete(curated, editor.headers, loaded.id)

    assert record_fingerprint(await stored(db_engine, loaded.id)) == before
    assert await lock_waiters(db_engine) == 0
    response = await delete(curated, editor.headers, loaded.id)  # the retry succeeds
    assert response.json() == {"id": str(loaded.id), "tombstone": True, "version": 2}
    assert (await stored(db_engine, loaded.id)).counts == (2, 1, 0, 0, 0)


# -- 26: an edit during the delete --------------------------------------------------------------


async def test_an_edit_during_the_delete_waits_and_is_refused(
    curated: Curated, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await published(curated, editor)
    await open_draft(network, record_id)
    parked, release = park(monkeypatch, delete_module, "find_referrers")
    try:
        deleting = asyncio.create_task(delete(curated, editor.headers, record_id))
        await asyncio.wait_for(parked.wait(), 10)  # the row is held FOR UPDATE
        late = asyncio.create_task(edit(network, record_id, editor.id, add_name("Too late")))
        await eventually(waiting(db_engine, 1), what="the update waits for the delete")
        assert not late.done()
        release.set()

        response = await asyncio.wait_for(deleting, 20)
        assert response.status_code == 200, response.text
        with pytest.raises(DraftSupersededError):
            await asyncio.wait_for(late, 20)
        after = await stored(db_engine, record_id)
        assert after.draft is None and after.updates == 0
        assert after.revision(2).jsonld_zstd == after.revision(1).jsonld_zstd  # in no revision
        assert names(after.jsonld(2)) == ["Ada"]
    finally:
        release.set()  # never leave it parked holding its locks


# -- 27: a publish and a delete of one record ---------------------------------------------------


@pytest.mark.parametrize("named", [True, False], ids=["epoch", "no-epoch"])
async def test_a_publish_then_a_delete_of_one_record_serialize(
    curated: Curated,
    network: Network,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    named: bool,
) -> None:
    """The publish commits first: it moves the epoch, so a delete naming the old one is
    ``LAE-CRDT-007``; without an epoch the delete deletes the new version."""
    editor = await caller(db_engine)
    record_id, _ = await published(curated, editor)
    epoch = await open_draft(network, record_id)
    await edit(network, record_id, editor.id, add_name("Second"))
    parked, release = park_after(monkeypatch, service, "lock_records")
    try:
        publishing = asyncio.create_task(publish(curated.served, editor, record_id))
        await asyncio.wait_for(parked.wait(), 10)
        deleting = asyncio.create_task(
            delete(curated, editor.headers, record_id, epoch if named else None)
        )
        await eventually(waiting(db_engine, 1), what="the delete waits for the publish")
        release.set()
        published_response = await asyncio.wait_for(publishing, 20)
        deleted_response = await asyncio.wait_for(deleting, 20)

        assert published_response.json()["version"] == 2
        after = await stored(db_engine, record_id)
        assert after.record is not None
        if named:
            assert outcome(deleted_response) == (409, "LAE-CRDT-007")
            assert (after.record.status, after.record.version) == (RecordStatus.ACTIVE, 2)
        else:
            assert deleted_response.json() == {
                "id": str(record_id),
                "tombstone": True,
                "version": 3,
            }
            assert (after.record.status, after.record.version) == (RecordStatus.DELETED, 3)
            assert after.jsonld(3) == after.jsonld(2)  # the tombstone of the new version
    finally:
        release.set()  # never leave it parked holding its locks


@pytest.mark.parametrize("named", [True, False], ids=["epoch", "no-epoch"])
async def test_a_delete_then_a_publish_of_one_record_serialize(
    curated: Curated,
    network: Network,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    named: bool,
) -> None:
    """The delete commits first: the publish, waiting for the row, then finds it deleted."""
    editor = await caller(db_engine)
    record_id, _ = await published(curated, editor)
    epoch = await open_draft(network, record_id)
    await edit(network, record_id, editor.id, add_name("Second"))
    parked, release = park(monkeypatch, delete_module, "find_referrers")
    try:
        deleting = asyncio.create_task(
            delete(curated, editor.headers, record_id, epoch if named else None)
        )
        await asyncio.wait_for(parked.wait(), 10)
        publishing = asyncio.create_task(publish(curated.served, editor, record_id))
        await eventually(waiting(db_engine, 1), what="the publish waits for the delete")
        release.set()
        deleted_response = await asyncio.wait_for(deleting, 20)
        published_response = await asyncio.wait_for(publishing, 20)

        assert deleted_response.json() == {"id": str(record_id), "tombstone": True, "version": 2}
        assert outcome(published_response) == (409, "LAE-PUB-005")
        after = await stored(db_engine, record_id)
        assert after.record is not None
        assert (after.record.status, after.record.version, len(after.revisions)) == (
            RecordStatus.DELETED,
            2,
            2,
        )
    finally:
        release.set()  # never leave it parked holding its locks


# -- 31: deadlocks ------------------------------------------------------------------------------


REAL_DELETE_PUBLISHED = delete_module._delete_published


def failing(sqlstate: str, counter: list[int], times: int | None = None) -> Any:
    """A ``_delete_published`` that raises a ``DBAPIError`` with ``sqlstate`` (``times`` times,
    then runs the real one; ``None``: always)."""
    real = REAL_DELETE_PUBLISHED

    async def delete_published(*args: Any, **kwargs: Any) -> Any:
        counter.append(1)
        if times is None or len(counter) <= times:
            cause = Exception("aborted")
            cause.sqlstate = sqlstate  # type: ignore[attr-defined]
            raise DBAPIError("UPDATE entity_labels", None, cause)
        return await real(*args, **kwargs)

    return delete_published


async def test_a_deadlock_in_the_delete_is_retried(
    curated: Curated, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await published(curated, editor)
    before = record_fingerprint(await stored(db_engine, record_id))

    attempts: list[int] = []
    monkeypatch.setattr(
        delete_module,
        "_delete_published",
        failing(service.DEADLOCK_DETECTED, attempts),
    )
    with pytest.raises(DBAPIError):
        await delete(curated, editor.headers, record_id)
    assert len(attempts) == delete_module.WRITE_ATTEMPTS
    other: list[int] = []
    monkeypatch.setattr(delete_module, "_delete_published", failing("23505", other))
    with pytest.raises(DBAPIError):
        await delete(curated, editor.headers, record_id)
    assert len(other) == 1
    assert record_fingerprint(await stored(db_engine, record_id)) == before

    once: list[int] = []
    monkeypatch.setattr(
        delete_module, "_delete_published", failing(service.DEADLOCK_DETECTED, once, times=1)
    )
    response = await delete(curated, editor.headers, record_id)
    assert response.json() == {"id": str(record_id), "tombstone": True, "version": 2}
    assert len(once) == 2
    after = await stored(db_engine, record_id)
    assert (len(after.revisions), len(after.events)) == (2, 2)  # one of each from the delete
