"""Batch commit and revert against concurrent work, and against publish's rules (review of 2.8).

A batch checks each record before it takes any lock (``_prepare_commit`` / ``_prepare_revert``)
and writes under the locks (``_write_chunk``). Every test here forces something to happen in
between, by parking ``_run_chunk`` (called after the check, before the write transaction), and
asserts what the write transaction decides. Nothing sleeps; every parked call is released in a
``finally``.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.batch import service as batch_service
from lae.batch.errors import ACTIVE_DRAFT, CHANGED, NOT_ACTIVE, WRONG_STATUS
from lae.batch.service import revert, summary_of
from lae.db.models import (
    CrdtDraft,
    EditBatch,
    EditBatchStatus,
    EntityLabel,
    OutboxEvent,
    Record,
    RecordRevision,
    RecordStatus,
)
from lae.projection import canonical_json, ops
from lae.publish.errors import TARGET_CHANGED, VALIDATION_FAILED
from tests.api.conftest import Network, insert_record
from tests.batch.conftest import (
    PAINTING,
    PRINT,
    SCULPTURE,
    Curated,
    act,
    bulk_load,
    new_uri,
    stage,
    thing,
)
from tests.merge.conftest import (
    Park,
    current_user,
    merged,
    published_person,
    published_referrer,
    services,
    unmerge,
)
from tests.publish.conftest import Caller, add_alias, edit, open_draft

pytestmark = pytest.mark.usefixtures("fresh_index")


def replacing(
    ids: list[UUID], old: str = PAINTING, new: str = SCULPTURE, path: str | None = "classified_as"
) -> dict[str, Any]:
    return {
        "selector": {"ids": [str(i) for i in ids]},
        "path": path,
        "old_uri": old,
        "new_uri": new,
    }


async def loaded(engine: AsyncEngine, count: int, types: list[str] | None = None) -> list[UUID]:
    return await bulk_load(
        engine,
        [thing(new_uri(), f"Object {n}", types=types or [PAINTING]) for n in range(count)],
    )


async def staged_id(curated: Curated, who: Caller, body: dict[str, Any]) -> str:
    response = await stage(curated, who, body)
    assert response.status_code == 201, response.text
    batch_id: str = response.json()["id"]
    return batch_id


async def committed(curated: Curated, who: Caller, body: dict[str, Any]) -> dict[str, Any]:
    response = await act(curated, who, await staged_id(curated, who, body), "commit")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def row(engine: AsyncEngine, record_id: UUID) -> Record:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        record = await session.get(Record, record_id)
        assert record is not None
        return record


async def data(engine: AsyncEngine, record_id: UUID) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(json.dumps((await row(engine, record_id)).data))
    return found


def codes(rows: list[dict[str, Any]]) -> dict[UUID, str]:
    return {UUID(item["record_id"]): item["code"] for item in rows}


def diagnostics(outcome: dict[str, Any]) -> list[dict[str, Any]]:
    """The diagnostics of a row refused with ``LAE-PUB-003``, in publish's own shape: param
    ``records``, record id → that record's diagnostics (``lae.publish.errors``)."""
    assert list(outcome["params"]) == ["records"]
    assert list(outcome["params"]["records"]) == [outcome["record_id"]]
    found: list[dict[str, Any]] = outcome["params"]["records"][outcome["record_id"]]
    return found


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


async def counted(engine: AsyncEngine, model: Any, *where: Any) -> int:
    async with AsyncSession(engine) as session:
        return int(await session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


async def parked_action(
    curated: Curated,
    who: Caller,
    batch_id: str,
    action: str,
    monkeypatch: pytest.MonkeyPatch,
    between: Any,
) -> dict[str, Any]:
    """Run ``action`` on the batch; call ``between()`` after its check and before its locks."""
    park = Park(monkeypatch, batch_service, "_run_chunk")
    task = asyncio.create_task(act(curated, who, batch_id, action))
    try:
        await park.wait()
        await between()
    finally:
        park.release.set()
    response = await task
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


# -- an editor's draft --------------------------------------------------------------------------


async def test_an_edit_that_lands_after_the_check_refuses_the_row_under_the_locks(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    typed_in, opened, plain = await loaded(db_engine, 3)
    batch_id = await staged_id(curated, editor, replacing([typed_in, opened, plain]))
    epochs: dict[UUID, int] = {}

    async def between() -> None:
        await edit(network, typed_in, editor.id, add_name("Typed after the check"))
        epochs[opened] = await open_draft(network, opened)

    result = await parked_action(curated, editor, batch_id, "commit", monkeypatch, between)

    assert codes(result["refused"]) == {typed_in: ACTIVE_DRAFT}
    assert sorted(result["written"]) == sorted([str(opened), str(plain)])
    assert (await row(db_engine, typed_in)).version == 1
    assert (await data(db_engine, typed_in))["classified_as"][0]["id"] == PAINTING
    async with AsyncSession(db_engine) as session:
        drafts = {item.record_id: item for item in await session.scalars(select(CrdtDraft))}
    assert typed_in in drafts and drafts[typed_in].last_update_id > 0  # the edit is kept
    assert opened not in drafts  # a draft nobody typed in is replaced by the new version
    assert (await row(db_engine, opened)).draft_epoch == epochs[opened] + 1
    # The draft the editor opens next is hydrated from what the batch wrote.
    room = await network.rooms.open(opened)
    assert room.base_version == 2 and room.draft_epoch == epochs[opened] + 1


async def test_an_edit_that_lands_after_the_reverts_check_keeps_the_record(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    typed_in, plain = await loaded(db_engine, 2)
    done = await committed(curated, editor, replacing([typed_in, plain]))

    async def between() -> None:
        await edit(network, typed_in, editor.id, add_name("Typed after the check"))

    result = await parked_action(curated, editor, done["batch_id"], "revert", monkeypatch, between)

    assert codes(result["left"]) == {typed_in: ACTIVE_DRAFT}
    assert result["restored"] == [str(plain)]
    assert (await row(db_engine, typed_in)).version == 2
    assert (await data(db_engine, typed_in))["classified_as"][0]["id"] == SCULPTURE
    assert await counted(db_engine, CrdtDraft, CrdtDraft.record_id == typed_in) == 1


# -- another writer of the record, or of a record it cites -------------------------------------


async def test_a_version_published_after_the_check_refuses_the_row(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    moved, kept = await loaded(db_engine, 2, [PAINTING, PRINT])
    batch_id = await staged_id(curated, editor, replacing([moved, kept]))
    other = await staged_id(curated, editor, replacing([moved], old=PRINT, new=SCULPTURE))

    async def between() -> None:  # Park holds only the first call of _run_chunk
        response = await act(curated, editor, other, "commit")
        assert response.json()["written"] == [str(moved)]

    result = await parked_action(curated, editor, batch_id, "commit", monkeypatch, between)

    assert codes(result["refused"]) == {moved: CHANGED}
    assert result["written"] == [str(kept)]
    found = await data(db_engine, moved)
    assert [ref["id"] for ref in found["classified_as"]] == [PAINTING, SCULPTURE]
    assert (await row(db_engine, moved)).version == 2


async def test_a_record_deleted_after_the_check_is_not_written(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone, kept = await loaded(db_engine, 2)
    batch_id = await staged_id(curated, editor, replacing([gone, kept]))

    async def between() -> None:
        async with AsyncSession(db_engine) as session:
            await session.execute(
                update(Record).where(Record.id == gone).values(status=RecordStatus.DELETED)
            )
            await session.commit()

    result = await parked_action(curated, editor, batch_id, "commit", monkeypatch, between)

    assert codes(result["refused"]) == {gone: NOT_ACTIVE}
    assert (await row(db_engine, gone)).version == 1
    assert await counted(db_engine, OutboxEvent, OutboxEvent.record_id == gone) == 0


async def test_a_target_deleted_after_the_check_refuses_the_row_as_publish_does(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    term_uri = new_uri()
    term = await insert_record(db_engine, {"id": term_uri, "type": "Type", "_label": "Term"})
    (record_id,) = await loaded(db_engine, 1)
    batch_id = await staged_id(curated, editor, replacing([record_id], new=term_uri))

    async def between() -> None:
        async with AsyncSession(db_engine) as session:
            await session.execute(
                update(Record).where(Record.id == term.id).values(status=RecordStatus.DELETED)
            )
            await session.commit()

    result = await parked_action(curated, editor, batch_id, "commit", monkeypatch, between)

    assert codes(result["refused"]) == {record_id: VALIDATION_FAILED}
    assert any(item["code"] == "LAE-RULE-004" for item in diagnostics(result["refused"][0]))
    assert (await row(db_engine, record_id)).version == 1


async def test_a_target_merged_after_the_check_refuses_the_row_as_publish_does(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, old_uri = await published_person(curated, editor, "Old Maker")
    new_id, new = await published_person(curated, editor, "New Maker")
    end_id, _ = await published_person(curated, editor, "Kept Maker")
    referrer, _ = await published_referrer(curated, editor, old_uri)
    batch_id = await staged_id(
        curated, editor, replacing([referrer], old=old_uri, new=new, path=None)
    )

    async def between() -> None:
        await merged(curated, editor, new_id, end_id)

    result = await parked_action(curated, editor, batch_id, "commit", monkeypatch, between)

    assert codes(result["refused"]) == {referrer: TARGET_CHANGED}
    stored = await data(db_engine, referrer)
    assert stored["produced_by"]["carried_out_by"][0]["id"] == old_uri


# -- one batch, two callers --------------------------------------------------------------------


async def test_two_reverts_of_one_batch_restore_each_record_once(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = await loaded(db_engine, 5)
    done = await committed(curated, editor, replacing(ids))
    monkeypatch.setattr(batch_service, "CHUNK_SIZE", 2)
    batch_id = done["batch_id"]

    first, second = await asyncio.gather(
        act(curated, editor, batch_id, "revert"), act(curated, editor, batch_id, "revert")
    )

    assert sorted([first.status_code, second.status_code]) in ([200, 200], [200, 409])
    for record_id in ids:
        assert (await row(db_engine, record_id)).version == 3
        assert (await data(db_engine, record_id))["classified_as"][0]["id"] == PAINTING
    assert await counted(
        db_engine, RecordRevision, RecordRevision.summary == summary_of(UUID(batch_id), revert=True)
    ) == len(ids)
    assert await counted(db_engine, OutboxEvent, OutboxEvent.record_id.in_(ids)) == 2 * len(ids)
    async with AsyncSession(db_engine) as session:
        batch = await session.get(EditBatch, UUID(batch_id))
        assert batch is not None and batch.status is EditBatchStatus.REVERTED
        assert all(
            item["version_after"] == 3 and item["code"] is None
            for item in batch.revert_report["rows"].values()
        )


async def test_a_revert_cannot_overtake_a_commit_in_progress(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = await loaded(db_engine, 3)
    batch_id = await staged_id(curated, editor, replacing(ids))
    statuses: list[tuple[int, str]] = []

    async def between() -> None:
        response = await act(curated, editor, batch_id, "revert")
        statuses.append((response.status_code, response.json()["code"]))

    result = await parked_action(curated, editor, batch_id, "commit", monkeypatch, between)

    assert statuses == [(409, WRONG_STATUS)]
    assert sorted(result["written"]) == sorted(str(i) for i in ids)
    assert result["status"] == "committed"


async def test_an_interrupted_revert_resumes_where_it_stopped(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = await loaded(db_engine, 5)
    done = await committed(curated, editor, replacing(ids))
    batch_id = UUID(done["batch_id"])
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
    user = current_user(editor)
    with pytest.raises(RuntimeError):
        await revert(
            batch_id, user, sessions=found.sessions, crdt=found.crdt, settings=found.settings
        )
    versions = sorted([(await row(db_engine, i)).version for i in ids])
    assert versions == [2, 2, 2, 3, 3]
    async with AsyncSession(db_engine) as session:
        batch = await session.get(EditBatch, batch_id)
        assert batch is not None and batch.status is EditBatchStatus.COMMITTED
    # While the revert is unfinished the batch cannot be committed again.
    again = await act(curated, editor, batch_id, "commit")
    assert (again.status_code, again.json()["code"]) == (409, WRONG_STATUS)

    result = await revert(
        batch_id, user, sessions=found.sessions, crdt=found.crdt, settings=found.settings
    )
    assert result.status is EditBatchStatus.REVERTED
    assert sorted(result.restored) == sorted(ids)
    assert {(await row(db_engine, i)).version for i in ids} == {3}


# -- revert after later work -------------------------------------------------------------------


async def test_chained_batches_revert_only_in_reverse_order(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    (record_id,) = await loaded(db_engine, 1)
    before = await data(db_engine, record_id)
    first = await committed(curated, editor, replacing([record_id]))
    middle = await data(db_engine, record_id)
    second = await committed(curated, editor, replacing([record_id], old=SCULPTURE, new=PRINT))
    third = await committed(curated, editor, replacing([record_id], old=PRINT, new=PAINTING))

    # The middle batch is not the record's last change: it restores nothing.
    early = (await act(curated, editor, second["batch_id"], "revert")).json()
    assert codes(early["left"]) == {record_id: CHANGED} and early["restored"] == []
    assert (await row(db_engine, record_id)).version == 4

    # The last one is; and once it is undone the record is what the first batch wrote, so the
    # first batch can be undone too.
    last = (await act(curated, editor, third["batch_id"], "revert")).json()
    assert last["restored"] == [str(record_id)]
    assert (await data(db_engine, record_id))["classified_as"][0]["id"] == PRINT
    assert first["written"] == [str(record_id)]
    assert canonical_json(middle) != canonical_json(await data(db_engine, record_id))
    oldest = (await act(curated, editor, first["batch_id"], "revert")).json()
    assert codes(oldest["left"]) == {record_id: CHANGED}  # the middle batch's change is on top
    assert canonical_json(before) != canonical_json(await data(db_engine, record_id))
    assert (await row(db_engine, record_id)).version == 5


async def test_revert_after_a_delete_or_a_deleted_old_target_leaves_the_record(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    old_uri = new_uri()
    old = await insert_record(db_engine, {"id": old_uri, "type": "Type", "_label": "Old term"})
    deleted, orphaned, fine = await bulk_load(
        db_engine,
        [
            thing(new_uri(), "Deleted later", types=[PAINTING]),
            thing(new_uri(), "Cited the old term", types=[old_uri]),
            thing(new_uri(), "Fine", types=[PAINTING]),
        ],
    )
    one = await committed(curated, editor, replacing([deleted, fine]))
    two = await committed(curated, editor, replacing([orphaned], old=old_uri, new=SCULPTURE))
    async with AsyncSession(db_engine) as session:
        await session.execute(
            update(Record)
            .where(Record.id.in_([deleted, old.id]))
            .values(status=RecordStatus.DELETED)
        )
        await session.commit()

    first = (await act(curated, editor, one["batch_id"], "revert")).json()
    assert codes(first["left"]) == {deleted: NOT_ACTIVE}
    assert first["restored"] == [str(fine)]

    second = (await act(curated, editor, two["batch_id"], "revert")).json()
    assert codes(second["left"]) == {orphaned: VALIDATION_FAILED}
    assert any(item["code"] == "LAE-RULE-004" for item in diagnostics(second["left"][0]))
    assert (await data(db_engine, orphaned))["classified_as"][0]["id"] == SCULPTURE
    assert (await row(db_engine, orphaned)).version == 2


async def test_revert_after_a_merge_of_the_new_target_restores_and_unmerge_leaves_it(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    _, old_uri = await published_person(curated, editor, "Old Maker")
    new_id, new = await published_person(curated, editor, "New Maker")
    end_id, end_uri = await published_person(curated, editor, "Kept Maker")
    referrer, _ = await published_referrer(curated, editor, old_uri)
    done = await committed(curated, editor, replacing([referrer], old=old_uri, new=new, path=None))
    assert done["written"] == [str(referrer)]
    merge = await merged(curated, editor, new_id, end_id)  # rewrites the referrer (version 3)
    assert (await data(db_engine, referrer))["produced_by"]["carried_out_by"][0]["id"] == end_uri

    undone = (await act(curated, editor, done["batch_id"], "revert")).json()

    assert undone["restored"] == [str(referrer)] and undone["left"] == []
    assert (await data(db_engine, referrer))["produced_by"]["carried_out_by"][0]["id"] == old_uri
    assert (await row(db_engine, referrer)).version == 4
    # The unmerge finds the referrer changed since the merge and leaves it alone.
    response = await unmerge(curated, editor, merge["merge_batch_id"])
    assert response.status_code == 200, response.text
    assert (await data(db_engine, referrer))["produced_by"]["carried_out_by"][0]["id"] == old_uri
    assert (await row(db_engine, referrer)).version == 4


# -- what is written is what publish would write -----------------------------------------------


async def test_a_batch_version_is_stored_and_announced_as_a_published_one(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    person_id, person_uri = await published_person(curated, editor, "Known Maker")
    alias = new_uri()
    await add_alias(db_engine, alias, person_id)
    _, old_uri = await published_person(curated, editor, "Old Maker")
    referrer, referrer_uri = await published_referrer(curated, editor, old_uri)
    batch = {
        "selector": {"ids": [str(referrer)]},
        "path": "produced_by.carried_out_by",
        "old_uri": old_uri,
        "new_uri": alias,  # an alias of a record: stored as the record's URI, as publish does
        "new_type": "Person",
        "new_label": "A label the record does not need",
    }

    done = await committed(curated, editor, batch)

    assert done["written"] == [str(referrer)]
    stored = await data(db_engine, referrer)
    reference = stored["produced_by"]["carried_out_by"][0]
    assert reference["id"] == person_uri
    assert "_label" not in reference  # normalize_refs: the target has an entity_labels row
    record = await row(db_engine, referrer)
    async with AsyncSession(db_engine) as session:
        revisions = list(
            await session.scalars(
                select(RecordRevision)
                .where(RecordRevision.record_id == referrer)
                .order_by(RecordRevision.version)
            )
        )
        events = list(
            await session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.record_id == referrer)
                .order_by(OutboxEvent.id)
            )
        )
        label = await session.get(EntityLabel, referrer_uri)
    assert [item.version for item in revisions] == [1, 2]
    assert revisions[1].summary == summary_of(UUID(done["batch_id"]))
    assert revisions[1].published_by == editor.id and revisions[1].authors == [editor.id]
    # The warning the record already had is recorded as accepted, as its publish recorded it.
    assert revisions[1].accepted_warnings == revisions[0].accepted_warnings
    assert [(item.from_version, item.to_version) for item in events] == [(None, 1), (1, 2)]
    assert events[1].payload["edit_batch_id"] == done["batch_id"]
    assert record.etag and label is not None


async def test_a_record_that_publish_would_refuse_is_refused_whatever_the_change(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    broken = thing(new_uri(), "Broken", types=[PAINTING])
    broken["identified_by"][0]["content"] = ""  # LAE-RULE-003, loaded anyway by a bulk load
    (record_id,) = await bulk_load(db_engine, [broken])

    done = await committed(curated, editor, replacing([record_id]))

    assert codes(done["refused"]) == {record_id: VALIDATION_FAILED}
    assert "LAE-RULE-003" in {item["code"] for item in diagnostics(done["refused"][0])}
    assert done["written"] == []
    assert (await row(db_engine, record_id)).version == 1
