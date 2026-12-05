"""Notifications are written in the writer's transaction (contract 2.9 §3.1; tests 7-14).

Publish, delete, merge, unmerge and batches: a write and its notifications commit together or
not at all, a retried attempt notifies once, a failing ``emit`` never fails the write, and a
batch notifies once per batch. Interleavings are forced by parking a patched call point.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.batch import service as batch_service
from lae.batch.service import commit as batch_commit
from lae.bootstrap.common import asyncpg_dsn
from lae.curation import merge as merge_module
from lae.db.models import Notification, Record, WatchTargetKind
from lae.publish import errors, service
from tests.batch.conftest import PAINTING, a_set, act, bulk_load, new_uri, thing
from tests.batch.test_batch_races import committed, replacing, staged_id
from tests.collab.conftest import Curated, add_watch, kinds, notes, person_user, sync
from tests.curation.conftest import delete, outcome
from tests.merge.conftest import (
    Park,
    current_user,
    merged,
    published_person,
    published_referrer,
    services,
    unmerge,
)
from tests.publish.conftest import (
    Caller,
    Network,
    edit,
    new_draft,
    painting,
    person,
    publish,
    stored,
)
from tests.publish.test_concurrency import (
    accepted_warnings,
    park_at,
    published_target,
    published_with_draft,
)
from tests.publish.test_publish import add_name

pytestmark = pytest.mark.usefixtures("fresh_index")


async def watchers(engine: AsyncEngine, *record_ids: UUID) -> dict[UUID, UUID]:
    """A fresh Viewer watching each record; ``{record_id: user_id}``."""
    found = {}
    for record_id in record_ids:
        user = await person_user(engine, "Viewer")
        await add_watch(engine, user, WatchTargetKind.RECORD, record_id)
        found[record_id] = user
    return found


def park_after_emit(monkeypatch: pytest.MonkeyPatch, target: Any) -> tuple[Any, Any, list[int]]:
    """Park the first ``target.emit`` once it returned; record its backend's pid."""
    real = target.emit
    parked, release = asyncio.Event(), asyncio.Event()
    pids: list[int] = []

    async def parking(session: AsyncSession, notices: Any) -> int:
        count: int = await real(session, notices)
        if not parked.is_set():
            pids.append(int(await session.scalar(select(func.pg_backend_pid())) or 0))
            parked.set()
            await release.wait()
        return count

    monkeypatch.setattr(target, "emit", parking)
    return parked, release, pids


# -- 7 ----------------------------------------------------------------------------------------


async def test_publish_notifies_each_bundle_member_in_its_transaction(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_id, stub_uri = await new_draft(curated.served, editor, "Person", person("Ada"))
    record_id, _ = await new_draft(
        curated.served, editor, "HumanMadeObject", painting("Engine", stub_uri)
    )
    told = await watchers(db_engine, record_id, stub_id)
    accepted = await accepted_warnings(curated.served, editor, record_id)
    parked, release, _ = park_after_emit(monkeypatch, service)
    try:
        publishing = asyncio.create_task(publish(curated.served, editor, record_id, *accepted))
        await asyncio.wait_for(parked.wait(), 10)  # emitted, not committed
        async with db_engine.connect() as reader:
            await reader.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            versions = (
                await reader.execute(
                    select(Record.version).where(Record.id.in_([record_id, stub_id]))
                )
            ).scalars()
            seen = (
                await reader.execute(
                    select(func.count())
                    .select_from(Notification)
                    .where(Notification.user_id.in_(list(told.values())))
                )
            ).scalar()
            assert (sorted(versions), seen) == ([0, 0], 0)
            release.set()
            response = await asyncio.wait_for(publishing, 20)
            assert response.status_code == 200, response.text
            # The same snapshot still sees neither the versions nor the notifications.
            again = (
                await reader.execute(
                    select(func.count())
                    .select_from(Notification)
                    .where(Notification.user_id.in_(list(told.values())))
                )
            ).scalar()
            assert again == 0
    finally:
        release.set()

    rows = await notes(db_engine, told.values())
    assert sorted((row.user_id, row.event_type, row.payload["version"]) for row in rows) == sorted(
        (told[member], "record_published", 1) for member in (record_id, stub_id)
    )
    assert {row.payload["record_id"] for row in rows} == {str(record_id), str(stub_id)}


# -- 8 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("refusal", ["draft_unchanged", "target_changed", "target_deleted"])
async def test_no_notification_when_publish_is_refused(
    curated: Curated,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    refusal: str,
) -> None:
    if refusal == "draft_unchanged":
        record_id, _ = await new_draft(curated.served, editor, "Person", person("Ada"))
        accepted: list[dict[str, Any]] = []
        parked, release = park_at(monkeypatch, "_write_bundle")

        async def between() -> None:
            await edit(network, record_id, editor.id, add_name("Typed meanwhile"))

        expected = (409, errors.DRAFT_CHANGED)
    else:
        target_id, target = await published_target(curated.served, editor)
        other_id, _ = await published_target(curated.served, editor)
        record_id, _ = await published_with_draft(
            curated.served, network, editor, painting("Engine", target)
        )
        accepted = await accepted_warnings(curated.served, editor, record_id)
        if refusal == "target_changed":
            parked, release = park_at(monkeypatch, "lock_records")

            async def between() -> None:
                async with AsyncSession(db_engine) as session:
                    await session.execute(
                        text(
                            "UPDATE records SET status = 'merged', merged_into = :i WHERE id = :t"
                        ),
                        {"i": other_id, "t": target_id},
                    )
                    await session.commit()

            expected = (409, errors.TARGET_CHANGED)
        else:
            parked, release = park_at(monkeypatch, "_write_bundle")

            async def between() -> None:
                deleted = await delete(curated, editor.headers, target_id)
                assert deleted.status_code == 200, deleted.text

            expected = (422, errors.VALIDATION_FAILED)
    told = await watchers(db_engine, record_id)
    try:
        publishing = asyncio.create_task(publish(curated.served, editor, record_id, *accepted))
        await asyncio.wait_for(parked.wait(), 10)
        await between()
        release.set()
        response = await asyncio.wait_for(publishing, 20)
    finally:
        release.set()

    assert outcome(response) == expected, response.text
    if refusal == "target_deleted":
        found = response.json()["params"]["records"][str(record_id)]
        assert "LAE-RULE-004" in {item["code"] for item in found}
    assert await notes(db_engine, told.values()) == []


# -- 9 ----------------------------------------------------------------------------------------


async def test_publish_retried_on_deadlock_notifies_once(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_id, _ = await new_draft(curated.served, editor, "Person", person("Ada"))
    told = await watchers(db_engine, record_id)
    real = service.emit
    calls = 0

    async def emit_then_deadlock(session: AsyncSession, notices: Any) -> int:
        nonlocal calls
        calls += 1
        count: int = await real(session, notices)
        assert count == 1
        if calls == 1:  # the notification is written in this attempt, then PostgreSQL aborts it
            await session.execute(
                text(
                    "DO $$ BEGIN RAISE EXCEPTION 'deadlock detected' "
                    "USING ERRCODE = '40P01'; END $$"
                )
            )
        return count

    monkeypatch.setattr(service, "emit", emit_then_deadlock)
    response = await publish(curated.served, editor, record_id)

    assert response.status_code == 200, response.text
    assert calls == 2
    assert kinds(await notes(db_engine, told.values())) == [(told[record_id], "record_published")]


# -- 10 ---------------------------------------------------------------------------------------


async def test_a_publish_killed_before_its_commit_leaves_no_notification(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record_id, _ = await new_draft(curated.served, editor, "Person", person("Ada"))
    told = await watchers(db_engine, record_id)
    parked, release, pids = park_after_emit(monkeypatch, service)
    killer = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        publishing = asyncio.create_task(publish(curated.served, editor, record_id))
        await asyncio.wait_for(parked.wait(), 10)
        assert await killer.fetchval("SELECT pg_terminate_backend($1)", pids[0])
        release.set()
        with pytest.raises(Exception):  # noqa: B017  (the driver's error for a dead backend)
            response = await asyncio.wait_for(publishing, 20)
            assert response.status_code >= 500
    finally:
        release.set()
        await killer.close()

    after = await stored(db_engine, record_id)
    assert after.record is not None and after.record.version == 0
    assert await notes(db_engine, told.values()) == []


# -- 11 ---------------------------------------------------------------------------------------


@pytest.mark.usefixtures("failing_notifications")
async def test_a_failing_emit_never_fails_a_publish(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    record_id, _ = await new_draft(curated.served, editor, "Person", person("Ada"))
    told = await watchers(db_engine, record_id)

    response = await publish(curated.served, editor, record_id)

    assert response.status_code == 200, response.text
    after = await stored(db_engine, record_id)
    assert after.record is not None and after.record.version == 1
    assert await notes(db_engine, told.values()) == []


# -- 12 ---------------------------------------------------------------------------------------


async def test_delete_notifies_watchers(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    collection = await bulk_load(db_engine, [a_set(new_uri(), "Prints")])
    published_id, _ = await new_draft(
        curated.served,
        editor,
        "HumanMadeObject",
        {
            **painting("Engine"),
            "member_of": [{"id": await uri_of(db_engine, collection[0]), "type": "Set"}],
        },
    )
    states = await accepted_warnings(curated.served, editor, published_id)
    assert (await publish(curated.served, editor, published_id, *states)).status_code == 200
    draft_id, _ = await new_draft(curated.served, editor, "Person", person("Draft only"))
    target_id, target = await published_target(curated.served, editor)
    await published_referrer(curated, editor, target)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    told = await watchers(db_engine, published_id, draft_id, target_id)
    set_watcher = await person_user(db_engine, "Viewer")
    await add_watch(db_engine, set_watcher, WatchTargetKind.SET, collection[0])

    refused = await delete(curated, editor.headers, target_id)
    tombstone = await delete(curated, editor.headers, published_id)
    removed = await delete(curated, editor.headers, draft_id)

    assert outcome(refused) == (409, "LAE-REC-007")
    assert tombstone.status_code == 200 and removed.status_code == 200
    rows = await notes(db_engine, [*told.values(), set_watcher, editor.id])
    assert sorted(
        (row.user_id, row.event_type, row.payload["record_id"], row.payload["version"])
        for row in rows
    ) == sorted(
        [
            (told[published_id], "record_deleted", str(published_id), 2),
            (set_watcher, "record_deleted", str(published_id), 2),
            (told[draft_id], "record_deleted", str(draft_id), None),
        ]
    )


async def uri_of(engine: AsyncEngine, record_id: UUID) -> str:
    async with AsyncSession(engine) as session:
        uri = await session.scalar(select(Record.uri).where(Record.id == record_id))
    assert uri is not None
    return str(uri)


# -- 13 ---------------------------------------------------------------------------------------


async def test_merge_and_unmerge_notify_source_and_target_watchers_not_referrers(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    source_id, source_uri = await published_person(curated, editor, "Ada")
    target_id, _ = await published_person(curated, editor, "Augusta")
    referrer_id, _ = await published_referrer(curated, editor, source_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    told = await watchers(db_engine, source_id, target_id, referrer_id)

    result = await merged(curated, editor, source_id, target_id)
    undone = await unmerge(curated, editor, result["merge_batch_id"])

    assert undone.status_code == 200, undone.text
    rows = await notes(db_engine, [*told.values(), editor.id])
    assert sorted((row.user_id, row.event_type) for row in rows) == sorted(
        (told[record], event_type)
        for record in (source_id, target_id)
        for event_type in ("record_merged", "record_unmerged")
    )
    assert {
        (row.payload["record_id"], row.payload["target_id"], row.payload["merge_batch_id"])
        for row in rows
    } == {(str(source_id), str(target_id), result["merge_batch_id"])}


async def test_a_merge_retried_after_its_lock_set_grew_notifies_once(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_id, source_uri = await published_person(curated, editor, "Ada")
    target_id, _ = await published_person(curated, editor, "Augusta")
    await published_referrer(curated, editor, source_uri, title="One")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    told = await watchers(db_engine, source_id, target_id)
    rounds: list[str] = []
    real = merge_module._merge_transaction

    async def counted(*args: Any, **kwargs: Any) -> Any:
        rounds.append("round")
        try:
            return await real(*args, **kwargs)
        except merge_module._LockSetGrew:
            rounds.append("grew")
            raise

    monkeypatch.setattr(merge_module, "_merge_transaction", counted)
    svc = services(curated)
    plan = await merge_module.plan_merge(
        source_id,
        target_id,
        None,
        current_user(editor),
        sessions=svc.sessions,
        qlever=svc.qlever,
        settings=svc.settings,
    )
    parked = Park(monkeypatch, merge_module, "list_referrers", after=True)  # the unlocked one
    task = asyncio.create_task(
        merge_module.execute_merge(
            plan,
            current_user(editor),
            sessions=svc.sessions,
            crdt=svc.crdt,
            qlever=svc.qlever,
            settings=svc.settings,
        )
    )
    try:
        await parked.wait()
        await published_referrer(curated, editor, source_uri, title="Three")
    finally:
        parked.release.set()
    await asyncio.wait_for(task, 30)

    assert rounds.count("grew") == 1 and rounds.count("round") == 2
    assert kinds(await notes(db_engine, told.values())) == sorted(
        (told[record], "record_merged") for record in (source_id, target_id)
    )


# -- 14 ---------------------------------------------------------------------------------------


async def test_a_batch_notifies_once_per_recipient_at_finish(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = await bulk_load(
        db_engine, [thing(new_uri(), f"O {n}", types=[PAINTING]) for n in range(5)]
    )
    fan = await person_user(db_engine, "Viewer")  # watches three of the five
    for record_id in ids[:3]:
        await add_watch(db_engine, fan, WatchTargetKind.RECORD, record_id)
    single = await watchers(db_engine, ids[4])
    batch_id = UUID(await staged_id(curated, editor, replacing(ids)))
    monkeypatch.setattr(batch_service, "CHUNK_SIZE", 2)
    real = batch_service._write_chunk
    calls = 0

    async def failing_second(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("process died")
        return await real(*args, **kwargs)

    monkeypatch.setattr(batch_service, "_write_chunk", failing_second)
    found = services(curated)
    with pytest.raises(RuntimeError):
        await batch_commit(
            batch_id,
            current_user(editor),
            sessions=found.sessions,
            crdt=found.crdt,
            settings=found.settings,
        )
    users = [fan, *single.values(), editor.id]
    assert await notes(db_engine, users) == []  # a chunk is written; nothing is told yet
    monkeypatch.setattr(batch_service, "_write_chunk", real)

    resumed = await act(curated, editor, batch_id, "commit")
    assert resumed.status_code == 200, resumed.text
    assert kinds(await notes(db_engine, users)) == sorted(
        [(fan, "batch_committed"), (single[ids[4]], "batch_committed")]
    )
    reverted = await act(curated, editor, batch_id, "revert")
    assert reverted.status_code == 200, reverted.text

    rows = await notes(db_engine, users)
    assert kinds(rows) == sorted(
        [
            (fan, "batch_committed"),
            (single[ids[4]], "batch_committed"),
            (fan, "batch_reverted"),
            (single[ids[4]], "batch_reverted"),
        ]
    )
    assert {row.payload["batch_id"] for row in rows} == {str(batch_id)}
    assert {row.payload["written"] for row in rows} == {5}
    assert {row.payload["batch_kind"] for row in rows} == {"find_replace"}
    assert await notes(db_engine, users, "record_published") == []


async def test_a_set_batch_tells_the_watchers_of_the_set(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    (set_id,) = await bulk_load(db_engine, [a_set(new_uri(), "Prints")])
    set_uri = await uri_of(db_engine, set_id)
    ids = await bulk_load(
        db_engine,
        [thing(new_uri(), f"O {n}", types=[PAINTING], sets=(set_uri,)) for n in range(2)],
    )
    from tests.batch.conftest import index_all

    await index_all(curated.qlever, [await row_data(db_engine, i) for i in [set_id, *ids]])  # type: ignore[arg-type]
    watcher = await person_user(db_engine, "Viewer")
    await add_watch(db_engine, watcher, WatchTargetKind.SET, set_id)
    body = replacing(ids)
    body["selector"] = {"set": str(set_id)}

    done = await committed(curated, editor, body)

    assert sorted(done["written"]) == sorted(str(i) for i in ids)
    assert kinds(await notes(db_engine, [watcher])) == [(watcher, "batch_committed")]


async def row_data(engine: AsyncEngine, record_id: UUID) -> dict[str, Any]:
    async with AsyncSession(engine) as session:
        data = await session.scalar(select(Record.data).where(Record.id == record_id))
    assert data is not None
    return dict(data)


# -- review: a failing emit never fails any writer (contract §3.1 item 3, §4 row 1) -----------


@pytest.mark.usefixtures("failing_notifications")
async def test_a_failing_emit_never_fails_a_delete(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    published_id, _ = await published_person(curated, editor, "Ada")
    draft_id, _ = await new_draft(curated.served, editor, "Person", person("Draft only"))
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    told = await watchers(db_engine, published_id, draft_id)

    tombstone = await delete(curated, editor.headers, published_id)
    removed = await delete(curated, editor.headers, draft_id)

    assert tombstone.status_code == 200, tombstone.text
    assert removed.status_code == 200, removed.text
    after = await stored(db_engine, published_id)
    assert after.record is not None and after.record.version == 2
    assert (await stored(db_engine, draft_id)).record is None
    assert await notes(db_engine, told.values()) == []


@pytest.mark.usefixtures("failing_notifications")
async def test_a_failing_emit_never_fails_a_merge_or_an_unmerge(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    source_id, source_uri = await published_person(curated, editor, "Ada")
    target_id, _ = await published_person(curated, editor, "Augusta")
    await published_referrer(curated, editor, source_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    told = await watchers(db_engine, source_id, target_id)

    result = await merged(curated, editor, source_id, target_id)
    undone = await unmerge(curated, editor, result["merge_batch_id"])

    assert undone.status_code == 200, undone.text
    assert await notes(db_engine, told.values()) == []


@pytest.mark.usefixtures("failing_notifications")
async def test_a_failing_emit_never_fails_a_batch(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    ids = await bulk_load(
        db_engine, [thing(new_uri(), f"O {n}", types=[PAINTING]) for n in range(2)]
    )
    told = await watchers(db_engine, *ids)

    batch_id = UUID(await staged_id(curated, editor, replacing(ids)))
    done = await act(curated, editor, batch_id, "commit")
    assert done.status_code == 200, done.text
    reverted = await act(curated, editor, batch_id, "revert")

    assert sorted(done.json()["written"]) == sorted(str(i) for i in ids)
    assert reverted.status_code == 200, reverted.text
    async with AsyncSession(db_engine) as session:
        status = await session.scalar(
            text("SELECT status::text FROM edit_batches WHERE id = :id"), {"id": batch_id}
        )
    assert status == "reverted"
    assert await notes(db_engine, told.values()) == []


async def test_finishing_a_finished_batch_again_notifies_nobody(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    """Two commits racing to ``_finish``: the status flips once, so one notification."""
    ids = await bulk_load(
        db_engine, [thing(new_uri(), f"O {n}", types=[PAINTING]) for n in range(2)]
    )
    told = await watchers(db_engine, ids[0])
    batch_id = UUID(await staged_id(curated, editor, replacing(ids)))
    assert (await act(curated, editor, batch_id, "commit")).status_code == 200

    again = await batch_service._finish(
        services(curated).sessions,
        batch_id,
        current_user(editor),
        revert=False,
        completeness=batch_service._rows_complete(ids, revert=False),
    )

    assert again.status.value == "committed"
    assert kinds(await notes(db_engine, told.values())) == [(told[ids[0]], "batch_committed")]
