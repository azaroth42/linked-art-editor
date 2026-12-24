"""Unmerge (contract 2.6 §3.5; tests 22-27)."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.crdt import store
from lae.crdt.rooms import DraftSupersededError
from lae.curation import merge as merge_module
from lae.db.models import MergeBatch, OutboxEventKind, RecordStatus, RevisionKind
from lae.projection import ops
from lae.sync.events import EVENT_COLUMNS, event_from_row, translate_event
from tests.crdt.helpers import eventually
from tests.merge.conftest import (
    Curated,
    Park,
    caller,
    fingerprint,
    merge,
    merged,
    outcome,
    published_person,
    published_referrer,
    sync,
    unmerge,
    waiting,
)
from tests.publish.conftest import (
    NO_PRIMARY_NAME,
    Caller,
    edit,
    open_draft,
    publish,
    stored,
)
from tests.sync.conftest import (  # noqa: F401  (fixture)
    Logged,
    current_data,
    logged,
    named,
    publish_content,
    publish_new,
)

pytestmark = pytest.mark.usefixtures("fresh_index")


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


async def batch_of(engine: AsyncEngine, batch_id: str | UUID) -> MergeBatch:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        batch = await session.get(MergeBatch, UUID(str(batch_id)))
        assert batch is not None
        return batch


async def publish_group(curated: Curated, who: Caller, name: str) -> tuple[UUID, str]:
    return await publish_new(
        curated.served,
        who,
        {"_label": name, "identified_by": [{"type": "Name", "content": name}]},
        "Group",
    )


async def publish_member(
    curated: Curated, who: Caller, name: str, *groups: str
) -> tuple[UUID, str]:
    return await publish_new(
        curated.served,
        who,
        {
            "_label": name,
            "identified_by": [{"type": "Name", "content": name}],
            "member_of": [{"id": group, "type": "Group"} for group in groups],
        },
    )


async def three(curated: Curated, who: Caller, conn: asyncpg.Connection) -> dict[str, Any]:
    """A, B and a referrer R of A, published and synced."""
    a_id, a_uri = await published_person(curated, who, "Ada")
    b_id, b_uri = await published_person(curated, who, "Augusta")
    r_id, r_uri = await published_referrer(curated, who, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    return {"a": a_id, "b": b_id, "r": r_id, "a_uri": a_uri, "b_uri": b_uri, "r_uri": r_uri}


# -- 22: every row together ---------------------------------------------------------------------


async def test_unmerge_writes_every_row_together(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    logged: Logged,  # noqa: F811
) -> None:
    x = await three(curated, editor, conn)
    a_id, b_id, r_id = x["a"], x["b"], x["r"]
    before = {rid: await stored(db_engine, rid) for rid in (a_id, b_id, r_id)}
    result = await merged(curated, editor, a_id, b_id)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]

    response = await unmerge(curated, editor, result["merge_batch_id"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["source_version"], body["target_version"]) == (3, 3)
    assert (body["restored"], body["left"], body["resolved"], body["dangling"]) == (
        [str(r_id)],
        [],
        [],
        [],
    )
    assert body["target_edits_discarded"] is False
    batch_id = UUID(result["merge_batch_id"])
    for rid, kind in (
        (r_id, RevisionKind.UNMERGE_REFERRER),
        (b_id, RevisionKind.UNMERGE_TARGET),
        (a_id, RevisionKind.UNMERGE_SOURCE),
    ):
        state = await stored(db_engine, rid)
        assert state.record is not None
        assert state.record.data == before[rid].record.data  # type: ignore[union-attr]
        revision = state.revision(3)
        assert (revision.kind, revision.summary, revision.merge_batch_id) == (
            kind,
            kind.value.replace("_", ":"),
            batch_id,
        )
        assert (revision.authors, revision.published_by) == ([editor.id], editor.id)
        assert revision.jsonld_zstd == state.revision(1).jsonld_zstd  # byte for byte
        event = state.events[-1]
        assert (event.kind, event.from_version, event.to_version) == (OutboxEventKind.PUBLISH, 2, 3)
        assert event.payload == {
            "context_version": 1,
            "drift_check": False,
            "merge_batch_id": str(batch_id),
        }
    a = await stored(db_engine, a_id)
    assert a.record is not None
    assert (a.record.status, a.record.merged_into) == (RecordStatus.ACTIVE, None)
    assert a.record.draft_epoch == before[a_id].record.draft_epoch + 1  # type: ignore[union-attr]
    assert a.label is not None and a.label.default_label == "Ada"
    b = await stored(db_engine, b_id)
    assert b.record is not None
    assert b.record.draft_epoch == before[b_id].record.draft_epoch + 2  # type: ignore[union-attr]
    # A's event goes from the merge_source version, whose stored N-Triples are empty: REPLACE.
    row = await conn.fetchrow(
        f"SELECT {EVENT_COLUMNS} FROM outbox_events WHERE id = $1", a.events[-1].id
    )
    update = await translate_event(conn, event_from_row(row), with_search=True)
    assert update.retract and update.insert and not update.delete
    assert update.retract_search and update.insert_search and not update.delete_search
    batch = await batch_of(db_engine, batch_id)
    assert batch.reverted_by == editor.id and batch.reverted_at is not None
    assert batch.reverted_at.isoformat().replace("+00:00", "Z")[:19] == body["reverted_at"][:19]
    assert batch.unmerge_report == {k: v for k, v in body.items() if k != "reverted_at"}
    audits = [
        line for line in named(logged(), "admin_action") if line.get("action") == "record.unmerge"
    ]
    assert len(audits) == 1
    assert audits[0]["target"] == str(batch_id)
    assert audits[0]["before"] == {"source_version": 2, "target_version": 2}
    assert audits[0]["after"] == {
        "source_version": 3,
        "target_version": 3,
        "restored": 1,
        "left": 0,
    }


# -- 23: preconditions --------------------------------------------------------------------------


async def test_unmerge_preconditions(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    x = await three(curated, editor, conn)
    a_id, b_id, r_id = x["a"], x["b"], x["r"]
    ids = (a_id, b_id, r_id)
    first = (await merged(curated, editor, a_id, b_id))["merge_batch_id"]

    # 403 without unmerge
    viewer = await caller(db_engine, "Viewer")
    assert outcome(await unmerge(curated, viewer, first)) == (403, "LAE-AUTH-001")
    assert outcome(await unmerge(curated, editor, UUID(int=0))) == (404, "LAE-MERGE-010")

    # A later merge into B, not undone
    c_id, _ = await published_person(curated, editor, "Countess")
    second = (await merged(curated, editor, c_id, b_id))["merge_batch_id"]
    before = await fingerprint(db_url, (*ids, c_id))
    refused = await unmerge(curated, editor, first)
    assert outcome(refused) == (409, "LAE-MERGE-012")
    assert refused.json()["params"] == {"batches": [second]}
    assert await fingerprint(db_url, (*ids, c_id)) == before

    # B with an edited draft
    await open_draft(network, b_id)
    await edit(network, b_id, editor.id, add_name("Draft of B"))
    assert outcome(await unmerge(curated, editor, second)) == (409, "LAE-MERGE-001")
    await network.rooms.close(b_id, discard=True)
    assert (await unmerge(curated, editor, second)).status_code == 200

    # Two unmerges of one batch at once: one 200, one 409 -011
    parked = Park(monkeypatch, merge_module, "lock_records", calls=2)
    tasks = [asyncio.create_task(unmerge(curated, editor, first)) for _ in range(2)]
    try:
        await parked.wait()
    finally:
        parked.release.set()
    answers = sorted([outcome(await asyncio.wait_for(t, 30)) for t in tasks], key=str)
    assert answers == [(200, None), (409, "LAE-MERGE-011")]
    before = await fingerprint(db_url, ids)
    again = await unmerge(curated, editor, first)
    assert outcome(again) == (409, "LAE-MERGE-011")
    assert set(again.json()["params"]) == {"reverted_at"}
    assert await fingerprint(db_url, ids) == before


async def test_unmerge_when_the_target_moved_on(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,
) -> None:
    x = await three(curated, editor, conn)
    a_id, b_id = x["a"], x["b"]
    batch = (await merged(curated, editor, a_id, b_id))["merge_batch_id"]
    target_before = (await batch_of(db_engine, batch)).manifest["target_record_before"]

    # B published after the merge: -014, then with discard_target_edits
    await open_draft(network, b_id)
    await edit(network, b_id, editor.id, add_name("Edited after"))
    assert (await publish(curated.served, editor, b_id)).status_code == 200
    ids = (a_id, b_id, x["r"])
    before = await fingerprint(db_url, ids)
    refused = await unmerge(curated, editor, batch)
    assert outcome(refused) == (409, "LAE-MERGE-014")
    assert refused.json()["params"] == {"since_version": 2, "version": 3}
    assert await fingerprint(db_url, ids) == before
    done = await unmerge(curated, editor, batch, discard=True)
    assert done.status_code == 200, done.text
    assert done.json()["target_edits_discarded"] is True
    b = (await stored(db_engine, b_id)).record
    assert b is not None and b.data == target_before and b.version == 4

    # B merged elsewhere: -013
    d_id, _ = await published_person(curated, editor, "Dora")
    e_id, _ = await published_person(curated, editor, "Emma")
    f_id, _ = await published_person(curated, editor, "Fanny")
    into_e = (await merged(curated, editor, d_id, e_id))["merge_batch_id"]
    await merged(curated, editor, e_id, f_id)
    refused = await unmerge(curated, editor, into_e)
    assert outcome(refused) == (409, "LAE-MERGE-013")
    assert refused.json()["params"] == {"id": str(e_id), "status": "merged", "version": 3}


async def test_a_target_rewritten_only_by_another_merge_is_not_changed(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    x_id, x_uri = await publish_group(curated, editor, "Society")
    y_id, y_uri = await publish_group(curated, editor, "Club")
    a_id, _ = await published_person(curated, editor, "Ada")
    b_id, _ = await publish_member(curated, editor, "Augusta", x_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    batch = (await merged(curated, editor, a_id, b_id))["merge_batch_id"]
    other = await merged(curated, editor, x_id, y_id)  # rewrites B as a referrer
    assert other["referrers"] == [str(b_id)]

    response = await unmerge(curated, editor, batch)

    assert response.status_code == 200, response.text
    assert response.json()["target_edits_discarded"] is False
    assert response.json()["resolved"] == [{"record_id": str(b_id), "uri": x_uri, "now": y_uri}]
    b = (await stored(db_engine, b_id)).record
    assert b is not None and b.data["member_of"] == [{"id": y_uri, "type": "Group"}]


# -- 24: what changed is left -------------------------------------------------------------------


async def test_unmerge_leaves_what_changed(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    r = {}
    for name in ("r1", "r2", "r3", "r4", "r5"):
        r[name], _ = await published_referrer(curated, editor, a_uri, title=name)
    q_id, _ = await published_referrer(curated, editor, title="Q")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    before5 = (await stored(db_engine, r["r5"])).record.data  # type: ignore[union-attr]
    batch = (await merged(curated, editor, a_id, b_id))["merge_batch_id"]

    await open_draft(network, r["r1"])  # R1 published after the merge
    await edit(network, r["r1"], editor.id, add_name("Published"))
    assert (await publish(curated.served, editor, r["r1"], NO_PRIMARY_NAME)).status_code == 200
    await open_draft(network, r["r2"])  # R2 with an edited draft
    await edit(network, r["r2"], editor.id, add_name("Typing"))
    deleted = await curated.client.delete(f"/api/records/{r['r3']}", headers=editor.headers)
    assert deleted.status_code == 200, deleted.text  # R3 deleted
    await merged(curated, editor, r["r4"], q_id)  # R4 merged elsewhere
    kept = {name: (await stored(db_engine, r[name])).record for name in ("r1", "r2", "r3", "r4")}

    response = await unmerge(curated, editor, batch)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["restored"] == [str(r["r5"])]
    assert body["left"] == sorted(
        [
            {"id": str(r["r1"]), "reason": "changed"},
            {"id": str(r["r2"]), "reason": "edited_draft"},
            {"id": str(r["r3"]), "reason": "not_active"},
            {"id": str(r["r4"]), "reason": "not_active"},
        ],
        key=lambda item: item["id"],
    )
    for name, record in kept.items():
        now = (await stored(db_engine, r[name])).record
        assert now is not None and record is not None
        assert (now.version, now.data, now.status) == (record.version, record.data, record.status)
    r2 = await stored(db_engine, r["r2"])
    assert r2.draft is not None and r2.draft.last_update_id > 0
    r5 = (await stored(db_engine, r["r5"])).record
    assert r5 is not None and r5.data == before5
    assert (await batch_of(db_engine, batch)).unmerge_report == {
        k: v for k, v in body.items() if k != "reverted_at"
    }
    assert b_uri


# -- 25: resolved and dangling ------------------------------------------------------------------


async def test_unmerge_resolves_and_reports(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    x_id, x_uri = await publish_group(curated, editor, "Society")
    y_id, y_uri = await publish_group(curated, editor, "Club")
    w_id, w_uri = await publish_group(curated, editor, "Gone")
    a_id, _ = await publish_member(curated, editor, "Ada", x_uri, w_uri)
    b_id, _ = await published_person(curated, editor, "Augusta")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    response = await merge(curated, editor, a_id, b_id, field_plan={"member_of": "target"})
    assert response.status_code == 200, response.text
    batch = response.json()["merge_batch_id"]
    await merged(curated, editor, x_id, y_id)  # X merged into Y while A is merged
    deleted = await curated.client.delete(f"/api/records/{w_id}", headers=editor.headers)
    assert deleted.status_code == 200, deleted.text  # W deleted while A is merged

    done = await unmerge(curated, editor, batch)

    assert done.status_code == 200, done.text
    assert done.json()["resolved"] == [{"record_id": str(a_id), "uri": x_uri, "now": y_uri}]
    assert done.json()["dangling"] == [{"record_id": str(a_id), "uri": w_uri}]
    a = (await stored(db_engine, a_id)).record
    assert a is not None and a.status is RecordStatus.ACTIVE
    assert a.data["member_of"] == [
        {"id": y_uri, "type": "Group"},
        {"id": w_uri, "type": "Group"},
    ]
    await open_draft(network, a_id)
    refused = await publish(curated.served, editor, a_id)
    assert outcome(refused) == (422, "LAE-PUB-003")
    codes = [d["code"] for d in refused.json()["params"]["records"][str(a_id)]]
    assert "LAE-RULE-004" in codes


# -- 26: concurrency ----------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["unmerge", "publish"])
async def test_unmerge_and_a_publish_of_a_referrer(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
) -> None:
    from lae.publish import service

    x = await three(curated, editor, conn)
    batch = (await merged(curated, editor, x["a"], x["b"]))["merge_batch_id"]
    await open_draft(network, x["r"])
    await edit(network, x["r"], editor.id, add_name("Edit"))
    target, name = (
        (merge_module, "lock_records") if first == "unmerge" else (service, "lock_records")
    )
    parked = Park(monkeypatch, target, name, after=True)
    if first == "unmerge":
        leading = asyncio.create_task(unmerge(curated, editor, batch))
        follow = lambda: publish(curated.served, editor, x["r"], NO_PRIMARY_NAME)  # noqa: E731
    else:
        leading = asyncio.create_task(publish(curated.served, editor, x["r"], NO_PRIMARY_NAME))
        follow = lambda: unmerge(curated, editor, batch)  # noqa: E731
    following: asyncio.Task[Any] | None = None
    try:
        await parked.wait()
        following = asyncio.create_task(follow())
        await eventually(waiting(db_engine, 1), what="the second waits for the first")
    finally:
        parked.release.set()
    led = await asyncio.wait_for(leading, 30)
    assert following is not None
    followed = await asyncio.wait_for(following, 30)
    assert led.status_code == 200 and followed.status_code == 200, (led.text, followed.text)
    report = (led if first == "unmerge" else followed).json()
    reason = "edited_draft" if first == "unmerge" else "changed"
    assert report["left"] == [{"id": str(x["r"]), "reason": reason}]
    r = (await stored(db_engine, x["r"])).record
    assert r is not None and r.version == 3
    assert r.data["produced_by"]["carried_out_by"] == [{"id": x["b_uri"], "type": "Person"}]


@pytest.mark.parametrize("first", ["unmerge", "merge"])
async def test_unmerge_and_a_merge_into_the_target(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
) -> None:
    x = await three(curated, editor, conn)
    batch = (await merged(curated, editor, x["a"], x["b"]))["merge_batch_id"]
    c_id, _ = await published_person(curated, editor, "Countess")
    parked = Park(monkeypatch, merge_module, "lock_records", after=True)
    if first == "unmerge":
        leading = asyncio.create_task(unmerge(curated, editor, batch))
        follow = lambda: merge(curated, editor, c_id, x["b"])  # noqa: E731
    else:
        leading = asyncio.create_task(merge(curated, editor, c_id, x["b"]))
        follow = lambda: unmerge(curated, editor, batch)  # noqa: E731
    following: asyncio.Task[Any] | None = None
    try:
        await parked.wait()
        following = asyncio.create_task(follow())
        await eventually(waiting(db_engine, 1), what="the second waits for the first")
    finally:
        parked.release.set()
    led = await asyncio.wait_for(leading, 30)
    assert following is not None
    followed = await asyncio.wait_for(following, 30)
    assert led.status_code == 200, led.text
    if first == "unmerge":
        assert outcome(followed) == (409, "LAE-MERGE-006")  # B changed since the plan
    else:
        assert outcome(followed) == (409, "LAE-MERGE-012")  # undo the later merge first


async def test_an_edit_of_the_targets_draft_during_an_unmerge(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    x = await three(curated, editor, conn)
    batch = (await merged(curated, editor, x["a"], x["b"]))["merge_batch_id"]
    await open_draft(network, x["b"])  # a draft without edits
    parked = Park(monkeypatch, merge_module, "lock_records", after=True)
    unmerging = asyncio.create_task(unmerge(curated, editor, batch))
    late: asyncio.Task[Any] | None = None
    try:
        await parked.wait()
        late = asyncio.create_task(edit(network, x["b"], editor.id, add_name("Too late")))
        await eventually(waiting(db_engine, 1), what="the edit waits for the unmerge")
    finally:
        parked.release.set()
    response = await asyncio.wait_for(unmerging, 30)
    assert response.status_code == 200, response.text
    assert response.json()["discarded_drafts"] == [str(x["b"])]
    assert late is not None
    with pytest.raises(DraftSupersededError):
        await asyncio.wait_for(late, 30)
    b = await stored(db_engine, x["b"])
    assert b.draft is None and b.updates == 0


# -- 27: crash and dry run ----------------------------------------------------------------------


class Crash(Exception):
    """Stands for the process dying inside the transaction."""


@pytest.mark.parametrize(
    "point", ["referrer", "target", "source", "delete_draft", "batch", "audit"]
)
async def test_a_crash_inside_the_unmerge_leaves_everything_as_it_was(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    point: str,
) -> None:
    x = await three(curated, editor, conn)
    ids = (x["a"], x["b"], x["r"])
    batch = (await merged(curated, editor, x["a"], x["b"]))["merge_batch_id"]
    await open_draft(network, x["b"])  # discarded by the unmerge
    before = await fingerprint(db_url, ids)
    real_restore = merge_module._write_restored
    calls: list[int] = []

    async def crash_on(nth: int) -> Any:
        async def restore(*args: Any, **kwargs: Any) -> Any:
            calls.append(1)
            if len(calls) == nth:
                raise Crash(point)
            return await real_restore(*args, **kwargs)

        return restore

    def crashing(*args: Any, **kwargs: Any) -> Any:
        raise Crash(point)

    with monkeypatch.context() as patched:
        if point in ("referrer", "target", "source"):
            nth = {"referrer": 1, "target": 2, "source": 3}[point]
            patched.setattr(merge_module, "_write_restored", await crash_on(nth))
        elif point == "delete_draft":
            patched.setattr(store, "delete_draft", crashing)
        elif point == "batch":
            real_dump = merge_module.UnmergeResult.model_dump
            dumps: list[int] = []

            def dump(self: Any, *args: Any, **kwargs: Any) -> Any:
                if kwargs.get("exclude") == {"reverted_at"}:
                    dumps.append(1)
                    raise Crash(point)
                return real_dump(self, *args, **kwargs)

            patched.setattr(merge_module.UnmergeResult, "model_dump", dump)
        else:
            patched.setattr(merge_module, "write_admin_audit", crashing)
        with pytest.raises(Crash):
            await unmerge(curated, editor, batch)

    assert await fingerprint(db_url, ids) == before
    response = await unmerge(curated, editor, batch)
    assert response.status_code == 200, response.text
    assert response.json()["restored"] == [str(x["r"])]


async def test_unmerge_dry_run_writes_nothing(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,
) -> None:
    x = await three(curated, editor, conn)
    r2_id, _ = await published_referrer(curated, editor, x["a_uri"], title="Two")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    batch = (await merged(curated, editor, x["a"], x["b"]))["merge_batch_id"]
    await open_draft(network, r2_id)
    await edit(network, r2_id, editor.id, add_name("Typing"))
    await open_draft(network, x["b"])
    ids = (x["a"], x["b"], x["r"], r2_id)
    before = await fingerprint(db_url, ids)

    preview = await unmerge(curated, editor, batch, plan=True)

    assert preview.status_code == 200, preview.text
    assert await fingerprint(db_url, ids) == before
    assert await network.rooms.get(x["b"]) is not None  # no room was closed
    real = await unmerge(curated, editor, batch)
    assert real.status_code == 200, real.text
    expected = {k: v for k, v in real.json().items() if k != "reverted_at"}
    assert {k: v for k, v in preview.json().items() if k != "reverted_at"} == expected
    assert preview.json()["reverted_at"] is None
    assert expected["left"] == [{"id": str(r2_id), "reason": "edited_draft"}]
    assert expected["discarded_drafts"] == [str(x["b"])]
