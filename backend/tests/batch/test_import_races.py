"""Batch import commit against concurrent work (Step 2.15; contract 2.15 §3.5, §5 tests 31-35).

A chunk is checked before it takes any lock (``_plan_chunk`` → ``check_items``) and written in
one transaction under the locks (``_write_chunk``: L1 one ``lock_records``, L3 the batch row,
L2 the drafts). Every test here parks the commit at a patched call and forces the other side
to happen in between; a waiter is confirmed in ``pg_stat_activity`` (``waiting``), nothing
sleeps, and every parked call is released in a ``finally``.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.batch import errors, import_commit
from lae.crdt.rooms import DraftSupersededError
from lae.db.models import CrdtDraft, EntityLabel, Record
from lae.projection import ops
from lae.publish.errors import VALIDATION_FAILED
from tests.batch.conftest import (
    Curated,
    batch_view,
    bulk_load,
    commit_with,
    decide,
    import_items,
    jsonl,
    new_uri,
    person_doc,
    staged_import,
    thing,
)
from tests.crdt.helpers import eventually
from tests.curation.conftest import delete, outcome, waiting
from tests.merge.conftest import Park, published_person, published_referrer
from tests.publish.conftest import NO_PRIMARY_NAME, Caller, Network, edit, open_draft, publish
from tests.sync.conftest import Logged, logged, named  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("fresh_index")

TITLES = "class: HumanMadeObject\ncolumns:\n  Title: title\n"
PART_OF = "class: HumanMadeObject\ncolumns:\n  Title: title\n  Part of: part_of\n"


def src(name: str) -> str:
    return f"https://example.org/races/{name}"


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


def names(data: dict[str, Any]) -> list[str]:
    return [node.get("content") for node in data.get("identified_by", [])]


async def row(engine: AsyncEngine, record_id: UUID) -> Record | None:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        return await session.get(Record, record_id, populate_existing=True)


async def data(engine: AsyncEngine, record_id: UUID) -> dict[str, Any]:
    record = await row(engine, record_id)
    assert record is not None
    found: dict[str, Any] = json.loads(json.dumps(record.data))
    return found


async def drafts(engine: AsyncEngine) -> dict[UUID, CrdtDraft]:
    async with AsyncSession(engine) as session:
        return {draft.record_id: draft for draft in await session.scalars(select(CrdtDraft))}


async def published_group(
    curated: Curated, editor: Caller, engine: AsyncEngine, name: str
) -> tuple[UUID, str]:
    """A published record of class ``Group`` (a published Person retyped, as test 22 does)."""
    group_id, group_uri = await published_person(curated, editor, name)
    async with AsyncSession(engine) as session:
        await session.execute(update(Record).where(Record.id == group_id).values(type="Group"))
        await session.execute(
            update(EntityLabel).where(EntityLabel.uri == group_uri).values(type="Group")
        )
        await session.commit()
    return group_id, group_uri


def by_seq(items: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {item["seq"]: item for item in items}


def outcome_code(item: dict[str, Any]) -> str | None:
    assert item["commit_outcome"] is not None, item["seq"]
    code: str | None = item["commit_outcome"]["code"]
    return code


async def committing(
    curated: Curated, who: Caller, batch_id: str, *, accept_warnings: bool = False
) -> asyncio.Task[Any]:
    """Start ``POST …/commit`` with the digest of the current view (the caller awaits it)."""
    digest = (await batch_view(curated, who, batch_id))["review_digest"]
    return asyncio.create_task(
        commit_with(curated, who, batch_id, digest, accept_warnings=accept_warnings)
    )


async def finished(task: asyncio.Task[Any]) -> dict[str, Any]:
    response = await asyncio.wait_for(task, 30)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


# -- 31 -----------------------------------------------------------------------------------------


async def test_a_target_deleted_after_the_check_refuses_the_unit_as_publish_does(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    group_id, group_uri = await published_group(curated, editor, db_engine, "Deleted Group 31")
    # a cites the published Group; b cites a (one unit); c stands alone.
    view = await staged_import(
        curated,
        editor,
        jsonl(
            person_doc("Anna Race 31", src("31-a"), member_of=[{"id": group_uri, "type": "Group"}]),
            person_doc(
                "Bert Race 31", src("31-b"), equivalent=[{"id": src("31-a"), "type": "Person"}]
            ),
            person_doc("Carl Race 31", src("31-c")),
        ),
    )
    batch_id = view["id"]
    staged = by_seq(await import_items(curated, editor, batch_id))
    assert staged[0]["unit"] == staged[1]["unit"] != staged[2]["unit"]
    park = Park(monkeypatch, import_commit, "check_items", after=True)
    task = await committing(curated, editor, batch_id)
    try:
        await park.wait()  # checked: the Group is active and cited
        response = await delete(curated, editor.headers, group_id)  # nothing cites it yet
        assert response.status_code == 200, response.text
    finally:
        park.release.set()
    result = await finished(task)

    items = by_seq(await import_items(curated, editor, batch_id))
    assert outcome_code(items[0]) == VALIDATION_FAILED
    found = items[0]["commit_outcome"]["params"]["records"][items[0]["record_id"]]
    assert "LAE-RULE-004" in [diagnostic["code"] for diagnostic in found]
    assert outcome_code(items[1]) == errors.OUTCOME_UNIT_REFUSED
    for seq in (0, 1):
        assert await row(db_engine, UUID(items[seq]["record_id"])) is None
        assert items[seq]["commit_outcome"]["version_after"] is None
    assert result["written"] == [items[2]["record_id"]]


# -- 32 -----------------------------------------------------------------------------------------


async def test_a_delete_waits_for_the_chunk_and_then_sees_the_new_referrer(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    group_id, group_uri = await published_group(curated, editor, db_engine, "Cited Group 32")
    view = await staged_import(
        curated,
        editor,
        jsonl(
            person_doc("Anna Race 32", src("32-a"), member_of=[{"id": group_uri, "type": "Group"}])
        ),
    )
    batch_id = view["id"]
    (staged,) = await import_items(curated, editor, batch_id)
    park = Park(monkeypatch, import_commit, "lock_records", after=True)
    task = await committing(curated, editor, batch_id)
    deleting: asyncio.Task[Any] | None = None
    try:
        await park.wait()  # L1 held: the Group FOR SHARE; the batch row (L3) not yet
        # The batch row is taken after the records: a decision answers at once, without waiting.
        refused = await asyncio.wait_for(
            decide(curated, editor, batch_id, {"seq": 0, "decision": "skip"}), 10
        )
        assert outcome(refused) == (409, errors.IMPORT_COMMIT_BEGAN)
        deleting = asyncio.create_task(delete(curated, editor.headers, group_id))
        await eventually(waiting(db_engine, 1), what="the delete waits for the chunk")
        assert not deleting.done()
    finally:
        park.release.set()
    result = await finished(task)
    assert deleting is not None
    response = await asyncio.wait_for(deleting, 30)

    assert result["written"] == [staged["record_id"]]
    assert outcome(response) == (409, "LAE-REC-007")
    assert response.json()["params"]["records"] == [staged["record"]["id"]]
    group = await row(db_engine, group_id)
    assert group is not None and group.status.value == "active"


# -- 33 -----------------------------------------------------------------------------------------


async def test_an_edit_that_lands_after_the_check_refuses_the_update_under_the_locks(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uris = [new_uri() for _ in range(4)]
    typed_in, opened, moved, plain = await bulk_load(
        db_engine, [thing(uri, f"Object {n}", types=[]) for n, uri in enumerate(uris)]
    )
    content = "id,Title\n" + "".join(f'"{uri}","Imported {n}"\n' for n, uri in enumerate(uris))
    view = await staged_import(curated, editor, content.encode(), fmt="csv", mapping=TITLES)
    batch_id = view["id"]
    epochs: dict[UUID, int] = {}
    park = Park(monkeypatch, import_commit, "_run_chunk")  # after the check, before the locks
    task = await committing(curated, editor, batch_id)
    try:
        await park.wait()
        await edit(network, typed_in, editor.id, add_name("Typed after the check"))
        epochs[opened] = await open_draft(network, opened)
        async with AsyncSession(db_engine) as session:  # a version published since the check
            await session.execute(update(Record).where(Record.id == moved).values(version=2))
            await session.commit()
    finally:
        park.release.set()
    result = await finished(task)

    items = by_seq(await import_items(curated, editor, batch_id))
    assert outcome_code(items[0]) == errors.ACTIVE_DRAFT
    assert outcome_code(items[2]) == errors.CHANGED
    assert items[2]["commit_outcome"]["params"]["expected_version"] == 1
    assert sorted(result["written"]) == sorted([str(opened), str(plain)])
    typed_row, moved_row, opened_row = (
        await row(db_engine, typed_in),
        await row(db_engine, moved),
        await row(db_engine, opened),
    )
    assert typed_row is not None and typed_row.version == 1
    assert moved_row is not None and moved_row.version == 2
    assert "Imported 2" not in names(await data(db_engine, moved))
    assert "Imported 0" not in names(await data(db_engine, typed_in))
    found = await drafts(db_engine)
    assert typed_in in found and found[typed_in].last_update_id > 0  # the edit is kept
    assert opened not in found  # a draft nobody typed in is replaced by the new version
    assert opened_row is not None and opened_row.version == 2
    assert opened_row.draft_epoch == epochs[opened] + 1
    assert "Imported 1" in names(await data(db_engine, opened))
    room = await network.rooms.open(opened)  # hydrated from what the import wrote
    assert room.base_version == 2 and room.draft_epoch == epochs[opened] + 1


# -- 34 -----------------------------------------------------------------------------------------


async def test_an_append_while_the_chunk_holds_the_target_waits_and_is_refused_after_discard(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uri = new_uri()
    (target,) = await bulk_load(db_engine, [thing(uri, "Held Object", types=[])])
    view = await staged_import(
        curated, editor, f'id,Title\n"{uri}","Imported title"\n'.encode(), fmt="csv", mapping=TITLES
    )
    batch_id = view["id"]
    epoch = await open_draft(network, target)  # pristine: the commit discards it
    park = Park(monkeypatch, import_commit, "_lock_drafts", after=True)  # L1, L3, L2 held
    task = await committing(curated, editor, batch_id)
    late: asyncio.Task[Any] | None = None
    try:
        await park.wait()
        late = asyncio.create_task(edit(network, target, editor.id, add_name("Too late")))
        await eventually(waiting(db_engine, 1), what="the append waits for the chunk")
        assert not late.done()
    finally:
        park.release.set()
    result = await finished(task)
    assert late is not None

    assert result["written"] == [str(target)]
    with pytest.raises(DraftSupersededError):  # the socket is closed with 4409
        await asyncio.wait_for(late, 30)
    record = await row(db_engine, target)
    assert record is not None and record.version == 2 and record.draft_epoch == epoch + 1
    published = names(await data(db_engine, target))
    assert "Imported title" in published and "Too late" not in published
    assert target not in await drafts(db_engine)


# -- 35 -----------------------------------------------------------------------------------------


async def test_commit_and_publish_of_a_common_target_do_not_deadlock(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
    logged: Logged,  # noqa: F811
) -> None:
    # X < Y (uuid7): the publish locks X FOR UPDATE before Y FOR SHARE; the import Y FOR UPDATE
    # and X FOR SHARE. In one ascending lock_records call each, they cannot deadlock.
    x_id, x_uri = await published_referrer(curated, editor, title="Citing X")
    y_id, y_uri = await published_referrer(curated, editor, title="Common Y")
    assert x_id < y_id
    await edit(
        network,
        x_id,
        editor.id,
        lambda doc: ops.set_object(doc, "part_of", {"id": y_uri, "type": "HumanMadeObject"}),
    )
    view = await staged_import(
        curated,
        editor,
        f'id,Title,Part of\n"{y_uri}","Imported Y","{x_uri}"\n'.encode(),
        fmt="csv",
        mapping=PART_OF,
    )
    batch_id = view["id"]
    (staged,) = await import_items(curated, editor, batch_id)
    assert staged["kind"] == "update" and not [
        d for d in staged["diagnostics"] if d["severity"] == "violation"
    ]
    park = Park(monkeypatch, import_commit, "lock_records", after=True)
    task = await committing(curated, editor, batch_id)
    publishing: asyncio.Task[Any] | None = None
    try:
        await park.wait()  # the import holds its record locks (the first lock_records call)
        publishing = asyncio.create_task(publish(curated.served, editor, x_id, NO_PRIMARY_NAME))
        await eventually(waiting(db_engine, 1), what="the publish waits for the import")
        assert not publishing.done()
    finally:
        park.release.set()
    result = await finished(task)
    assert publishing is not None
    published = await asyncio.wait_for(publishing, 30)

    assert result["written"] == [str(y_id)]
    assert published.status_code == 200, published.text
    y_data, x_data = await data(db_engine, y_id), await data(db_engine, x_id)
    assert y_data["part_of"]["id"] == x_uri
    assert x_data["part_of"]["id"] == y_uri
    events = logged()
    assert named(events, "import_deadlock_retried") == []
    assert named(events, "publish_deadlock_retried") == []
