"""The merge under concurrency and failure (contract 2.6 §3.1, §3.2, §4; tests 10-21).

Interleavings are forced, never hoped for: a merge, a publish or a delete is parked at a patched
call (``Park``), and the other side is confirmed waiting on a lock in ``pg_stat_activity``
(``waiting``); nothing sleeps. Every parked call is released in a ``finally``.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import event, func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.api.errors import ApiError
from lae.app import get_app_settings
from lae.crdt.rooms import DraftSupersededError
from lae.curation import delete as delete_module
from lae.curation import merge as merge_module
from lae.curation.merge import execute_merge, plan_merge
from lae.curation.referrers import ReferrerSet
from lae.db.models import MergeBatch, Record, RecordStatus
from lae.projection import ops
from lae.publish import service
from tests.api.conftest import new_uri
from tests.crdt.helpers import eventually
from tests.curation.test_referrers import SETUPS
from tests.merge.conftest import (
    CONTEXT,
    Curated,
    IndexClient,
    Park,
    bulk_loaded,
    current_user,
    engine_template,
    fingerprint,
    merge,
    merged,
    outcome,
    published_person,
    published_referrer,
    services,
    sync,
    waiting,
)
from tests.publish.conftest import (
    NO_PRIMARY_NAME,
    Caller,
    caller,
    edit,
    new_draft,
    open_draft,
    publish,
    stored,
)
from tests.sync.conftest import Logged, insert_event, logged, named  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("fresh_index")


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


async def delete(curated: Curated, who: Caller, record_id: UUID) -> Any:
    return await curated.client.delete(f"/api/records/{record_id}", headers=who.headers)


async def batches_of(engine: AsyncEngine, record_id: UUID) -> int:
    async with AsyncSession(engine) as session:
        count = await session.scalar(
            select(func.count())
            .select_from(MergeBatch)
            .where(
                (MergeBatch.source_record_id == record_id)
                | (MergeBatch.target_record_id == record_id)
            )
        )
        return int(count or 0)


async def plan_for(curated: Curated, who: Caller, source: UUID, target: UUID) -> Any:
    svc = services(curated)
    return await plan_merge(
        source,
        target,
        None,
        current_user(who),
        sessions=svc.sessions,
        qlever=svc.qlever,
        settings=svc.settings,
    )


async def execute(curated: Curated, who: Caller, plan: Any) -> Any:
    svc = services(curated)
    return await execute_merge(
        plan,
        current_user(who),
        sessions=svc.sessions,
        crdt=svc.crdt,
        qlever=svc.qlever,
        settings=svc.settings,
    )


# -- 10: a referrer that committed before the lock ----------------------------------------------


async def test_a_referrer_published_before_the_lock_is_found_and_rewritten(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    logged: Logged,  # noqa: F811
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    r1_id, _ = await published_referrer(curated, editor, a_uri, title="One")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    plan = await plan_for(curated, editor, a_id, b_id)
    parked = Park(monkeypatch, merge_module, "list_referrers", after=True)  # the unlocked one
    task = asyncio.create_task(execute(curated, editor, plan))
    try:
        await parked.wait()
        r3_id, _ = await published_referrer(curated, editor, a_uri, title="Three")
    finally:
        parked.release.set()
    result = await asyncio.wait_for(task, 30)

    assert result.referrers == sorted([r1_id, r3_id])
    retried = named(logged(), "merge_lock_set_retried")
    assert len(retried) == 1 and retried[0]["added"] == 1
    r3 = (await stored(db_engine, r3_id)).record
    assert r3 is not None and r3.version == 2
    assert r3.data["produced_by"]["carried_out_by"] == [{"id": b_uri, "type": "Person"}]
    async with AsyncSession(db_engine) as session:
        batch = await session.get(MergeBatch, result.merge_batch_id)
        assert batch is not None
        assert {item["record_id"] for item in batch.manifest["referrers"]} == {
            str(r1_id),
            str(r3_id),
        }


# -- 11, 12: a publish citing the source --------------------------------------------------------


async def test_a_publish_citing_the_source_waits_for_the_merge_then_resolves(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    r4_id, _ = await new_draft(
        curated.served, editor, "HumanMadeObject", engine_template("R4", a_uri)
    )
    parked = Park(monkeypatch, merge_module, "lock_records", after=True)
    merging = asyncio.create_task(merge(curated, editor, a_id, b_id))
    publishing: asyncio.Task[Any] | None = None
    try:
        await parked.wait()
        publishing = asyncio.create_task(publish(curated.served, editor, r4_id, NO_PRIMARY_NAME))
        await eventually(waiting(db_engine, 1), what="the publish waits for the merge")
        assert not publishing.done()
    finally:
        parked.release.set()
    response = await asyncio.wait_for(merging, 30)
    assert response.status_code == 200, response.text
    assert publishing is not None
    refused = await asyncio.wait_for(publishing, 30)
    assert outcome(refused) == (409, "LAE-PUB-007")
    assert refused.json()["params"]["id"] == str(a_id)
    state = await stored(db_engine, r4_id)
    assert state.record is not None and state.record.version == 0 and state.revisions == []

    again = await publish(curated.served, editor, r4_id, NO_PRIMARY_NAME)
    assert again.status_code == 200, again.text
    data = (await stored(db_engine, r4_id)).record.data  # type: ignore[union-attr]
    assert data["produced_by"]["carried_out_by"] == [{"id": b_uri, "type": "Person"}]


async def test_a_publish_citing_the_source_that_holds_its_locks_first_is_rewritten(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    r4_id, _ = await new_draft(
        curated.served, editor, "HumanMadeObject", engine_template("R4", a_uri)
    )
    parked = Park(monkeypatch, service, "lock_records", after=True)
    publishing = asyncio.create_task(publish(curated.served, editor, r4_id, NO_PRIMARY_NAME))
    merging: asyncio.Task[Any] | None = None
    try:
        await parked.wait()
        merging = asyncio.create_task(merge(curated, editor, a_id, b_id))
        await eventually(waiting(db_engine, 1), what="the merge waits for the publish")
        assert not merging.done()
    finally:
        parked.release.set()
    assert (await asyncio.wait_for(publishing, 30)).status_code == 200
    assert merging is not None
    response = await asyncio.wait_for(merging, 30)
    assert response.status_code == 200, response.text
    assert response.json()["referrers"] == [str(r4_id)]  # found by the PostgreSQL part
    r4 = (await stored(db_engine, r4_id)).record
    assert r4 is not None and r4.version == 2
    assert r4.data["produced_by"]["carried_out_by"] == [{"id": b_uri, "type": "Person"}]


# -- 13, 14: opposite and chained merges --------------------------------------------------------


async def test_opposite_merges_do_not_deadlock(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    logged: Logged,  # noqa: F811
) -> None:
    a_id, _ = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    parked = Park(monkeypatch, merge_module, "lock_records", calls=2)  # before their locks
    one = asyncio.create_task(merge(curated, editor, a_id, b_id))
    other = asyncio.create_task(merge(curated, editor, b_id, a_id))
    try:
        await parked.wait()
    finally:
        parked.release.set()
    answers = sorted(
        [outcome(await asyncio.wait_for(task, 30)) for task in (one, other)],
        key=lambda pair: pair[0],
    )
    assert answers[0][0] == 200
    assert answers[1] == (409, "LAE-MERGE-002")
    assert await batches_of(db_engine, a_id) == 1
    assert named(logged(), "merge_deadlock_retried") == []


@pytest.mark.parametrize("first", ["a_into_b", "b_into_c"])
async def test_chained_merges_serialize(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    logged: Logged,  # noqa: F811
    first: str,
) -> None:
    a_id, _ = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    c_id, _ = await published_person(curated, editor, "Countess")
    pairs = {"a_into_b": (a_id, b_id), "b_into_c": (b_id, c_id)}
    second = "b_into_c" if first == "a_into_b" else "a_into_b"
    parked = Park(monkeypatch, merge_module, "lock_records", after=True)
    leading = asyncio.create_task(merge(curated, editor, *pairs[first]))
    following: asyncio.Task[Any] | None = None
    try:
        await parked.wait()
        following = asyncio.create_task(merge(curated, editor, *pairs[second]))
        await eventually(waiting(db_engine, 1), what="the second merge waits for the first")
    finally:
        parked.release.set()
    assert (await asyncio.wait_for(leading, 30)).status_code == 200
    assert following is not None
    refused = await asyncio.wait_for(following, 30)
    # B→C waited for A→B: B changed (-006). A→B waited for B→C: B is merged (-002).
    assert outcome(refused) == (409, "LAE-MERGE-006" if first == "a_into_b" else "LAE-MERGE-002")
    assert named(logged(), "merge_deadlock_retried") == []


# -- 15: merge and delete -----------------------------------------------------------------------


@pytest.mark.parametrize("deleted", ["source", "target", "referrer"])
@pytest.mark.parametrize("first", ["delete", "merge"])
async def test_merge_and_delete_serialize(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    deleted: str,
    first: str,
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    r_id: UUID | None = None
    if deleted != "source":  # a referrer would keep A from being deleted at all
        r_id, _ = await published_referrer(curated, editor, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    victim = {"source": a_id, "target": b_id, "referrer": r_id}[deleted]
    assert victim is not None
    if first == "delete":
        parked = Park(monkeypatch, delete_module, "find_referrers")  # holding its row
        leading = asyncio.create_task(delete(curated, editor, victim))
        following_call = lambda: merge(curated, editor, a_id, b_id)  # noqa: E731
    else:
        parked = Park(monkeypatch, merge_module, "lock_records", after=True)
        leading = asyncio.create_task(merge(curated, editor, a_id, b_id))
        following_call = lambda: delete(curated, editor, victim)  # noqa: E731
    following: asyncio.Task[Any] | None = None
    try:
        await parked.wait()
        following = asyncio.create_task(following_call())
        await eventually(waiting(db_engine, 1), what="the second waits for the first")
    finally:
        parked.release.set()
    led = await asyncio.wait_for(leading, 30)
    assert following is not None
    followed = await asyncio.wait_for(following, 30)
    assert led.status_code == 200, led.text
    expected = {
        ("delete", "source"): (409, "LAE-MERGE-002"),
        ("delete", "target"): (409, "LAE-MERGE-002"),
        ("delete", "referrer"): (200, None),
        ("merge", "source"): (409, "LAE-REC-009"),
        ("merge", "target"): (409, "LAE-REC-007"),  # B is referred to by the rewritten R
        ("merge", "referrer"): (200, None),
    }[(first, deleted)]
    assert outcome(followed)[0] == expected[0], followed.text
    if expected[1] is not None:
        assert outcome(followed) == expected
    if (first, deleted) == ("delete", "referrer"):
        assert followed.json()["referrers"] == []  # R was locked, not written
        assert (await stored(db_engine, victim)).record.version == 2  # type: ignore[union-attr]
    if (first, deleted) == ("merge", "referrer"):
        state = await stored(db_engine, victim)
        assert state.record is not None and state.record.status is RecordStatus.DELETED
        assert state.record.version == 3
        assert state.jsonld(3)["produced_by"]["carried_out_by"] == [{"id": b_uri, "type": "Person"}]


# -- 16: edits during a merge -------------------------------------------------------------------


async def test_edits_during_a_merge(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    pristine_id, _ = await published_referrer(curated, editor, a_uri, title="Pristine")
    kept_id, _ = await published_referrer(curated, editor, a_uri, title="Kept")
    other_id, _ = await published_person(curated, editor, "Unrelated")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    for rid in (pristine_id, kept_id, other_id):
        await open_draft(network, rid)
    await edit(network, kept_id, editor.id, add_name("Before"))
    parked = Park(monkeypatch, merge_module, "lock_records", after=True)
    merging = asyncio.create_task(merge(curated, editor, a_id, b_id))
    refused: asyncio.Task[Any] | None = None
    accepted: asyncio.Task[Any] | None = None
    try:
        await parked.wait()
        refused = asyncio.create_task(edit(network, pristine_id, editor.id, add_name("Lost")))
        accepted = asyncio.create_task(edit(network, kept_id, editor.id, add_name("After")))
        await eventually(waiting(db_engine, 2), what="both edits wait for the merge")
        await asyncio.wait_for(edit(network, other_id, editor.id, add_name("Free")), 10)
        assert not refused.done() and not accepted.done()
    finally:
        parked.release.set()
    response = await asyncio.wait_for(merging, 30)
    assert response.status_code == 200, response.text
    assert refused is not None and accepted is not None
    with pytest.raises(DraftSupersededError):
        await asyncio.wait_for(refused, 30)
    await asyncio.wait_for(accepted, 30)
    assert response.json()["kept_drafts"] == [str(kept_id)]
    snapshot = await network.rooms.snapshot(kept_id)
    assert [n["content"] for n in snapshot.jsonld["identified_by"]] == ["Kept", "Before", "After"]
    other = await network.rooms.snapshot(other_id)
    assert [n["content"] for n in other.jsonld["identified_by"]] == ["Unrelated", "Free"]
    lost = await stored(db_engine, pristine_id)
    assert lost.draft is None and lost.updates == 0


# -- 17: what the merged document cites ---------------------------------------------------------


async def test_a_merge_share_locks_what_the_merged_document_cites(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    x_id, x_uri = await publish_group(curated, editor, "Society")
    a_id, _ = await publish_member(curated, editor, "Ada", x_uri)
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    parked = Park(monkeypatch, merge_module, "lock_records", after=True)
    merging = asyncio.create_task(merge(curated, editor, a_id, b_id))
    deleting: asyncio.Task[Any] | None = None
    try:
        await parked.wait()
        deleting = asyncio.create_task(delete(curated, editor, x_id))
        await eventually(waiting(db_engine, 1), what="the delete of X waits for the merge")
    finally:
        parked.release.set()
    assert (await asyncio.wait_for(merging, 30)).status_code == 200
    assert deleting is not None
    refused = await asyncio.wait_for(deleting, 30)
    assert outcome(refused) == (409, "LAE-REC-007")
    assert refused.json()["params"]["records"] == [b_uri]  # B now cites X; A is merged

    # X deleted (directly) between the plan and the merge's locks.
    y_id, y_uri = await publish_group(curated, editor, "Club")
    c_id, _ = await publish_member(curated, editor, "Charles", y_uri)
    d_id, _ = await published_person(curated, editor, "Dorothea")
    plan = await plan_for(curated, editor, c_id, d_id)
    assert plan.blocking == []
    async with AsyncSession(db_engine) as session:
        await session.execute(
            update(Record).where(Record.id == y_id).values(status=RecordStatus.DELETED, version=2)
        )
        await session.commit()
    before = await fingerprint_ids(db_engine, (c_id, d_id))
    with pytest.raises(ApiError) as raised:
        await execute(curated, editor, plan)
    assert raised.value.code == "LAE-MERGE-006"
    assert raised.value.params == {
        "id": str(y_id),
        "expected_version": None,
        "version": 2,
        "status": "deleted",
    }
    assert await fingerprint_ids(db_engine, (c_id, d_id)) == before


async def publish_group(curated: Curated, who: Caller, name: str) -> tuple[UUID, str]:
    from tests.sync.conftest import publish_new

    return await publish_new(
        curated.served,
        who,
        {"_label": name, "identified_by": [{"type": "Name", "content": name}]},
        "Group",
    )


async def publish_member(curated: Curated, who: Caller, name: str, group: str) -> tuple[UUID, str]:
    from tests.sync.conftest import publish_new

    return await publish_new(
        curated.served,
        who,
        {
            "_label": name,
            "identified_by": [{"type": "Name", "content": name}],
            "member_of": [{"id": group, "type": "Group"}],
        },
    )


async def fingerprint_ids(engine: AsyncEngine, ids: tuple[UUID, ...]) -> Any:
    url = engine.url.render_as_string(hide_password=False)
    return await fingerprint(url, ids)


# -- 18: one lock_records call ------------------------------------------------------------------


async def test_the_merge_takes_its_locks_in_one_call(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    x_id, x_uri = await publish_group(curated, editor, "Society")
    a_id, a_uri = await publish_member(curated, editor, "Ada", x_uri)
    b_id, _ = await published_person(curated, editor, "Augusta")
    r_ids = sorted([(await published_referrer(curated, editor, a_uri, title=t))[0] for t in "PQ"])
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    calls: list[tuple[set[UUID], set[UUID]]] = []
    real = merge_module.lock_records

    async def spy(session: AsyncSession, *, update: Any, share: Any = ()) -> Any:
        calls.append((set(update), set(share)))
        return await real(session, update=update, share=share)

    monkeypatch.setattr(merge_module, "lock_records", spy)
    statements: list[str] = []
    engine = curated.app.state.engine.sync_engine

    def capture(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        await merged(curated, editor, a_id, b_id)
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert calls == [({a_id, b_id, *r_ids}, {x_id})]
    locking = [
        i
        for i, s in enumerate(statements)
        if "FROM records" in s and ("FOR UPDATE" in s or "FOR SHARE" in s)
    ]
    drafts = [i for i, s in enumerate(statements) if "FROM crdt_drafts" in s and "FOR UPDATE" in s]
    first_write = next(
        i for i, s in enumerate(statements) if s.startswith(("INSERT", "UPDATE", "DELETE"))
    )
    assert drafts and "ORDER BY record_id FOR UPDATE" in statements[drafts[0]]
    assert len([i for i in drafts if i < first_write]) == 1
    assert all(i < drafts[0] for i in locking)  # nothing locks a records row after L2...
    later = [
        s
        for s in statements[drafts[0] :]
        if "records" in s and ("FOR NO KEY UPDATE" in s or "FOR KEY SHARE" in s)
    ]
    # ... except delete_draft's re-lock of rows the merge already holds FOR UPDATE.
    assert all("FOR NO KEY UPDATE" in s for s in later)
    assert locking and max(locking) < first_write


# -- 19: deadlocks ------------------------------------------------------------------------------


def failing(real: Any, sqlstate: str, counter: list[int], times: int | None = None) -> Any:
    async def transaction(*args: Any, **kwargs: Any) -> Any:
        counter.append(1)
        if times is None or len(counter) <= times:
            cause = Exception("aborted")
            cause.sqlstate = sqlstate  # type: ignore[attr-defined]
            raise DBAPIError("UPDATE entity_labels", None, cause)
        return await real(*args, **kwargs)

    return transaction


@pytest.mark.parametrize("which", ["merge", "unmerge"])
async def test_a_deadlock_in_the_merge_or_unmerge_is_retried(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    which: str,
) -> None:
    from tests.merge.conftest import unmerge

    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    r_id, _ = await published_referrer(curated, editor, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    batch: str | None = None
    name = "_merge_transaction"
    if which == "unmerge":
        batch = (await merged(curated, editor, a_id, b_id))["merge_batch_id"]
        name = "_unmerge_transaction"
    real = getattr(merge_module, name)
    ids = (a_id, b_id, r_id)
    before = await fingerprint(db_url, ids)

    async def run() -> Any:
        if batch is None:
            return await merge(curated, editor, a_id, b_id)
        return await unmerge(curated, editor, batch)

    always: list[int] = []
    monkeypatch.setattr(merge_module, name, failing(real, service.DEADLOCK_DETECTED, always))
    with pytest.raises(DBAPIError):
        await run()
    assert len(always) == merge_module.WRITE_ATTEMPTS
    other: list[int] = []
    monkeypatch.setattr(merge_module, name, failing(real, "23505", other))
    with pytest.raises(DBAPIError):
        await run()
    assert len(other) == 1
    assert await fingerprint(db_url, ids) == before

    once: list[int] = []
    monkeypatch.setattr(merge_module, name, failing(real, service.DEADLOCK_DETECTED, once, 1))
    response = await run()
    assert response.status_code == 200, response.text
    assert len(once) == 2
    assert await batches_of(db_engine, a_id) == 1


async def test_a_real_deadlock_in_the_merge_is_retried(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 40P01 raised by PostgreSQL after the merge wrote rows: rolled back, run again."""
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    r_id, _ = await published_referrer(curated, editor, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    real = merge_module._write_target
    raised: list[int] = []

    async def deadlocking(session: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        result = await real(session, *args, **kwargs)  # B (and the referrers) written
        if not raised:
            raised.append(1)
            cause = Exception("deadlock detected")
            cause.sqlstate = service.DEADLOCK_DETECTED  # type: ignore[attr-defined]
            raise DBAPIError("UPDATE entity_labels", None, cause)
        return result

    monkeypatch.setattr(merge_module, "_write_target", deadlocking)
    result = await merged(curated, editor, a_id, b_id)
    assert result["referrers"] == [str(r_id)]
    r = await stored(db_engine, r_id)
    assert [rev.version for rev in r.revisions] == [1, 2]  # one rewrite, not two
    assert await batches_of(db_engine, a_id) == 1


# -- 20: the lock-set retry is bounded ----------------------------------------------------------


async def test_the_lock_set_retry_is_bounded(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    logged: Logged,  # noqa: F811
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    r_id, _ = await published_referrer(curated, editor, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    plan = await plan_for(curated, editor, a_id, b_id)
    real = merge_module.list_referrers
    calls: list[int] = []

    async def growing(*args: Any, **kwargs: Any) -> ReferrerSet:
        found = await real(*args, **kwargs)
        calls.append(1)
        if len(calls) == 1:  # execute_merge's read without locks
            return found
        extra = uuid7()  # a referrer that appeared and is not locked, every round
        return ReferrerSet(
            records=found.records | {extra},
            uris=found.uris,
            vocabularies=found.vocabularies,
            exceeded=False,
        )

    monkeypatch.setattr(merge_module, "list_referrers", growing)
    before = await fingerprint(db_url, (a_id, b_id, r_id))
    with pytest.raises(ApiError) as raised:
        await execute(curated, editor, plan)
    assert (raised.value.code, raised.value.params) == (
        "LAE-MERGE-007",
        {"attempts": merge_module.LOCK_SET_ATTEMPTS},
    )
    assert len(calls) == 1 + merge_module.LOCK_SET_ATTEMPTS
    assert len(named(logged(), "merge_lock_set_retried")) == merge_module.LOCK_SET_ATTEMPTS
    assert await fingerprint(db_url, (a_id, b_id, r_id)) == before


# -- 21: what cannot be merged ------------------------------------------------------------------


async def test_what_cannot_be_merged(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    r_id, _ = await published_referrer(curated, editor, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    ids = (a_id, b_id, r_id)
    before = await fingerprint(db_url, ids)

    async def refused(response: Any, status: int, code: str) -> None:
        assert outcome(response) == (status, code), response.text
        assert await fingerprint(db_url, ids) == before

    # Permissions; anonymous.
    for role in ("Viewer", "Collaborator"):
        who = await caller(db_engine, role)
        await refused(await merge(curated, who, a_id, b_id), 403, "LAE-AUTH-001")
        await refused(await merge(curated, who, a_id, b_id, plan=True), 403, "LAE-AUTH-001")
    anonymous = await curated.client.post(f"/api/records/{a_id}/merge-into/{b_id}", json={})
    assert anonymous.status_code == 401
    svc = services(curated)
    viewer = await caller(db_engine, "Viewer")
    for call in (
        plan_merge(
            a_id,
            b_id,
            None,
            current_user(viewer, "Viewer"),
            sessions=svc.sessions,
            qlever=svc.qlever,
            settings=svc.settings,
        ),
    ):
        with pytest.raises(ApiError) as raised:
            await call
        assert raised.value.code == "LAE-AUTH-001"
    plan = await plan_for(curated, editor, a_id, b_id)
    with pytest.raises(ApiError) as raised:
        await execute_merge(
            plan,
            current_user(viewer, "Viewer"),
            sessions=svc.sessions,
            crdt=svc.crdt,
            qlever=svc.qlever,
            settings=svc.settings,
        )
    assert raised.value.code == "LAE-AUTH-001"

    # Unknown, same, bad field plan.
    await refused(await merge(curated, editor, a_id, uuid7()), 404, "LAE-REC-001")
    await refused(await merge(curated, editor, a_id, a_id), 422, "LAE-MERGE-015")
    bad = await merge(curated, editor, a_id, b_id, field_plan={"born": "both"})
    await refused(bad, 422, "LAE-MERGE-015")
    assert bad.json()["params"] == {"reason": "field_plan", "property": "born"}
    invalid_choice = await merge(curated, editor, a_id, b_id, field_plan={"identified_by": "all"})
    assert invalid_choice.status_code == 422

    # Stale versions in the body.
    stale = await merge(curated, editor, a_id, b_id, versions=(1, 7))
    await refused(stale, 409, "LAE-MERGE-006")
    assert stale.json()["params"] == {
        "id": str(b_id),
        "expected_version": 7,
        "version": 1,
        "status": "active",
    }

    # Different classes; never published; a Value Set; the limit.
    thing_id, _ = await published_referrer(curated, editor, title="Thing")
    await refused(await merge(curated, editor, a_id, thing_id), 409, "LAE-MERGE-003")
    draft_id, _ = await new_draft(curated.served, editor, "Person", {"_label": "New"})
    await refused(await merge(curated, editor, a_id, draft_id), 409, "LAE-MERGE-002")
    limited = svc.settings.model_copy(update={"merge_referrer_limit": 1})
    two_id, _ = await published_referrer(curated, editor, a_uri, title="Two")
    curated.app.dependency_overrides[get_app_settings] = lambda: limited
    try:
        response = await merge(curated, editor, a_id, b_id)
    finally:
        curated.app.dependency_overrides.pop(get_app_settings, None)
    assert outcome(response) == (409, "LAE-MERGE-004")
    assert response.json()["params"] == {"limit": 1}
    assert (await stored(db_engine, two_id)).record.version == 1  # type: ignore[union-attr]

    # Deleted and merged source or target.
    gone_id, _ = await published_person(curated, editor, "Gone")
    assert (await delete(curated, editor, gone_id)).status_code == 200
    await refused(await merge(curated, editor, gone_id, b_id), 409, "LAE-MERGE-002")
    await refused(await merge(curated, editor, a_id, gone_id), 409, "LAE-MERGE-002")
    m_id, _ = await published_person(curated, editor, "Merged")
    n_id, _ = await published_person(curated, editor, "Into")
    await merged(curated, editor, m_id, n_id)
    await refused(await merge(curated, editor, m_id, b_id), 409, "LAE-MERGE-002")
    await refused(await merge(curated, editor, a_id, m_id), 409, "LAE-MERGE-002")

    # A merged document that is not valid.
    broken_uri = new_uri()
    from lae.projection import assign_node_iris

    broken = await bulk_loaded(
        db_engine,
        assign_node_iris(
            {
                "@context": CONTEXT,
                "id": broken_uri,
                "type": "Person",
                "_label": "Broken",
                "identified_by": [{"type": "Name", "content": ""}],
            },
            broken_uri,
        ),
    )
    invalid = await merge(curated, editor, broken, b_id)
    await refused(invalid, 422, "LAE-MERGE-008")


async def test_a_referrer_that_cannot_be_expanded_refuses_the_merge(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    r_uri = new_uri()
    r_id = await bulk_loaded(
        db_engine,
        {
            "@context": CONTEXT,
            "id": r_uri,
            "type": "HumanMadeObject",
            "_label": "No node IRIs",
            "produced_by": {
                "type": "Production",
                "carried_out_by": [{"id": a_uri, "type": "Person"}],
            },
        },
    )
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    await insert_event(conn, r_id, "publish", None, 1)  # unsynced: judged by PostgreSQL
    before = await fingerprint(db_url, (a_id, b_id, r_id))
    response = await merge(curated, editor, a_id, b_id)
    assert outcome(response) == (422, "LAE-MERGE-009")
    assert response.json()["params"] == {"id": str(r_id)}
    assert await fingerprint(db_url, (a_id, b_id, r_id)) == before


@pytest.mark.parametrize("case", list(SETUPS))
async def test_a_merge_refuses_when_the_referrer_check_cannot_look(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,
    case: str,
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    reason = case.partition(":")[0]
    a_id, _ = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    await sync(conn, index)
    if reason == "qlever_not_configured":
        curated.qlever = None
    elif reason == "qlever_unavailable":
        index.failing = True
    setup = SETUPS[case]
    if setup is not None:
        await setup(conn)
    before = await fingerprint(db_url, (a_id, b_id))
    plan = await merge(curated, editor, a_id, b_id, plan=True)
    assert plan.json()["blocking"] == [{"code": "LAE-REC-008", "params": {"reason": reason}}]
    response = await merge(curated, editor, a_id, b_id)
    assert outcome(response) == (503, "LAE-REC-008")
    assert response.json()["params"] == {"reason": reason}
    assert await fingerprint(db_url, (a_id, b_id)) == before


async def test_an_index_swapped_during_the_merge_check_refuses(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    """``index_changed``: the watermark time moves during every check."""
    from lae.bootstrap.common import QLEVER_INDEX_WATERMARK_TIME, set_sync_state

    index = curated.qlever
    assert isinstance(index, IndexClient)
    a_id, _ = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    await sync(conn, index)
    ticks = iter(range(10_000))

    async def swap(_client: IndexClient, _sparql: str) -> None:
        await set_sync_state(
            conn, {QLEVER_INDEX_WATERMARK_TIME: f"2026-11-30T10:{next(ticks) % 60:02d}:00+00:00"}
        )

    index.before_query = swap
    response = await merge(curated, editor, a_id, b_id)
    assert outcome(response) == (503, "LAE-REC-008")
    assert response.json()["params"] == {"reason": "index_changed"}
