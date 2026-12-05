"""Batch import revert (Step 2.15; contract 2.15 §3.8, §5 tests 36-41).

Imports are staged and committed through the API, then reverted through
``POST /api/batches/{id}/revert``. Created records are tombstoned unit by unit, updates restored
as Step 2.8 restores a row; whatever somebody else changed or now cites is left and reported.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.batch import errors, import_commit
from lae.batch.service import summary_of
from lae.db.models import (
    EditBatchItem,
    EntityLabel,
    OutboxEvent,
    OutboxEventKind,
    Record,
    RecordAlias,
    RecordRevision,
    RecordStatus,
    RevisionKind,
    Role,
)
from lae.projection import canonical_json, ops
from tests.api.conftest import id_of
from tests.auth.conftest import bearer, create_token, create_user
from tests.batch.conftest import (
    Curated,
    IndexClient,
    act,
    batch_view,
    bulk_load,
    commit_reviewed,
    import_items,
    jsonl,
    new_uri,
    person_doc,
    staged_import,
    sync,
    thing,
)
from tests.curation.conftest import outcome
from tests.merge.conftest import merged, published_person, published_referrer
from tests.publish.conftest import NO_PRIMARY_NAME, Caller, Network, edit, publish
from tests.sync.conftest import clients_of

pytestmark = pytest.mark.usefixtures("fresh_index")

TITLES = "class: HumanMadeObject\ncolumns:\n  Title: title\n"


def src(name: str) -> str:
    return f"https://example.org/revert/{name}"


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


def by_seq(items: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {item["seq"]: item for item in items}


def revert_code(item: dict[str, Any]) -> str | None:
    assert item["revert_outcome"] is not None, item["seq"]
    code: str | None = item["revert_outcome"]["code"]
    return code


async def committed_import(
    curated: Curated, who: Caller, content: bytes, *, accept: bool = False, **options: Any
) -> tuple[str, dict[int, dict[str, Any]]]:
    """Stage and commit an import; return its id and its items by ``seq`` (all written)."""
    view = await staged_import(curated, who, content, **options)
    result = await commit_reviewed(curated, who, view["id"], accept_warnings=accept)
    assert result["refused"] == [], result["refused"]
    items = by_seq(await import_items(curated, who, view["id"]))
    assert all(item["commit_outcome"]["version_after"] is not None for item in items.values())
    return view["id"], items


async def revert_response(curated: Curated, who: Caller, batch_id: str) -> Any:
    return await act(curated, who, batch_id, "revert")


async def reverted(curated: Curated, who: Caller, batch_id: str) -> dict[str, Any]:
    response = await revert_response(curated, who, batch_id)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def row(engine: AsyncEngine, record_id: UUID) -> Record:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        record = await session.get(Record, record_id, populate_existing=True)
        assert record is not None
        return record


async def data(engine: AsyncEngine, record_id: UUID) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(json.dumps((await row(engine, record_id)).data))
    return found


async def count(engine: AsyncEngine, model: Any, *where: Any) -> int:
    async with AsyncSession(engine) as session:
        return int(await session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


async def revisions(engine: AsyncEngine, record_id: UUID) -> list[RecordRevision]:
    async with AsyncSession(engine) as session:
        return list(
            await session.scalars(
                select(RecordRevision)
                .where(RecordRevision.record_id == record_id)
                .order_by(RecordRevision.version)
            )
        )


async def import_aliases(engine: AsyncEngine, *uris: str) -> int:
    return await count(
        engine, RecordAlias, RecordAlias.alias_uri.in_(uris), RecordAlias.source == "import"
    )


def record_id(item: dict[str, Any]) -> UUID:
    return UUID(item["record_id"])


# -- 36 -----------------------------------------------------------------------------------------


async def test_revert_tombstones_created_records_and_restores_updates(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    # Creates with source URIs (aliases): a unit {a, b} and c alone.
    created_id, created = await committed_import(
        curated,
        editor,
        jsonl(
            person_doc("Anna Revert 36", src("36-a")),
            person_doc(
                "Bert Revert 36", src("36-b"), equivalent=[{"id": src("36-a"), "type": "Person"}]
            ),
            person_doc("Carl Revert 36", src("36-c")),
        ),
    )
    ids = [record_id(item) for item in created.values()]
    uris = [item["record"]["id"] for item in created.values()]
    assert await import_aliases(db_engine, src("36-a"), src("36-b"), src("36-c")) == 3
    assert await count(db_engine, EntityLabel, EntityLabel.uri.in_(uris)) == 3
    # Updates of two records (and one CSV create) in another import.
    targets = [new_uri(), new_uri()]
    updated = await bulk_load(
        db_engine, [thing(uri, f"Before {n}", types=[]) for n, uri in enumerate(targets)]
    )
    before = {target: await data(db_engine, target) for target in updated}
    csv = "id,Title\n" + "".join(f'"{uri}","After {n}"\n' for n, uri in enumerate(targets))
    csv += '"","Created by CSV"\n'
    updates_id, update_items = await committed_import(
        curated, editor, csv.encode(), accept=True, fmt="csv", mapping=TITLES
    )
    csv_created = record_id(update_items[2])

    result = await reverted(curated, editor, created_id)

    assert result["status"] == "reverted" and result["left"] == []
    assert sorted(result["restored"]) == sorted(str(i) for i in ids)
    batch = UUID(created_id)
    for item_id in ids:
        record = await row(db_engine, item_id)
        assert (record.status, record.version) == (RecordStatus.DELETED, 2)
        first, second = await revisions(db_engine, item_id)
        assert (first.kind, second.kind) == (RevisionKind.PUBLISH, RevisionKind.DELETE)
        assert second.summary == summary_of(batch, revert=True)
        assert second.published_by == editor.id
        assert second.jsonld_zstd == first.jsonld_zstd
    async with AsyncSession(db_engine) as session:
        deletes = list(
            await session.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.record_id.in_(ids), OutboxEvent.kind == OutboxEventKind.DELETE
                )
            )
        )
    assert sorted(event.record_id for event in deletes) == sorted(ids)
    assert {event.payload["edit_batch_id"] for event in deletes} == {created_id}
    assert await count(db_engine, EntityLabel, EntityLabel.uri.in_(uris)) == 0
    assert await import_aliases(db_engine, src("36-a"), src("36-b"), src("36-c")) == 0
    for uri in uris:
        gone = await curated.served.client.get(f"/id/{id_of(uri)}")
        assert outcome(gone) == (410, "LAE-REC-002")
    assert (await batch_view(curated, editor, created_id))["status"] == "reverted"

    result = await reverted(curated, editor, updates_id)

    assert result["status"] == "reverted" and result["left"] == []
    for target in updated:
        record = await row(db_engine, target)
        assert record.version == 3
        assert canonical_json(await data(db_engine, target)) == canonical_json(before[target])
        assert (await revisions(db_engine, target))[-1].summary == summary_of(
            UUID(updates_id), revert=True
        )
    assert (await row(db_engine, csv_created)).status is RecordStatus.DELETED


# -- 37 -----------------------------------------------------------------------------------------

LEFT_CASES = ["republished", "edited_draft", "merged_away", "merge_target", "update_republished"]


@pytest.mark.parametrize("case", LEFT_CASES)
async def test_revert_leaves_what_others_changed_and_says_why(
    case: str,
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    network: Network,
) -> None:
    if case == "update_republished":
        targets = [new_uri(), new_uri()]
        changed, kept = await bulk_load(
            db_engine, [thing(uri, f"Left {case} {n}", types=[]) for n, uri in enumerate(targets)]
        )
        kept_before = await data(db_engine, kept)
        csv = "id,Title\n" + "".join(f'"{uri}","Imported {n}"\n' for n, uri in enumerate(targets))
        batch_id, items = await committed_import(
            curated, editor, csv.encode(), fmt="csv", mapping=TITLES
        )
        await edit(network, changed, editor.id, add_name("Published after the import"))
        published = await publish(curated.served, editor, changed, NO_PRIMARY_NAME)
        assert published.status_code == 200, published.text

        result = await reverted(curated, editor, batch_id)

        items = by_seq(await import_items(curated, editor, batch_id))
        assert revert_code(items[0]) == errors.CHANGED
        assert items[1]["revert_outcome"]["code"] is None
        assert result["restored"] == [str(kept)] and result["status"] == "reverted"
        assert (await row(db_engine, changed)).version == 3  # the republished version stays
        assert canonical_json(await data(db_engine, kept)) == canonical_json(kept_before)
        return

    # a and b (citing a) are one unit; c another.
    batch_id, items = await committed_import(
        curated,
        editor,
        jsonl(
            person_doc(f"Anna {case}", src(f"37-{case}-a")),
            person_doc(
                f"Bert {case}",
                src(f"37-{case}-b"),
                equivalent=[{"id": src(f"37-{case}-a"), "type": "Person"}],
            ),
            person_doc(f"Carl {case}", src(f"37-{case}-c")),
        ),
    )
    a, b, c = (record_id(items[seq]) for seq in range(3))
    expected = {
        "republished": errors.CHANGED,
        "edited_draft": errors.ACTIVE_DRAFT,
        "merged_away": errors.NOT_ACTIVE,
        "merge_target": errors.CHANGED,
    }[case]
    if case == "republished":
        await edit(network, a, editor.id, add_name("Published again"))
        published = await publish(curated.served, editor, a)
        assert published.status_code == 200, published.text
    elif case == "edited_draft":
        await edit(network, a, editor.id, add_name("Typed after the import"))
    elif case == "merged_away":
        other, _ = await published_person(curated, editor, f"Merge target {case}")
        await merged(curated, editor, a, other)
    elif case == "merge_target":
        other, _ = await published_person(curated, editor, f"Merge source {case}")
        await merged(curated, editor, other, a)
    a_before, b_before = await row(db_engine, a), await row(db_engine, b)

    result = await reverted(curated, editor, batch_id)

    items = by_seq(await import_items(curated, editor, batch_id))
    assert revert_code(items[0]) == expected
    assert revert_code(items[1]) == errors.OUTCOME_UNIT_REFUSED
    assert items[1]["revert_outcome"]["params"] == {"seq": 1, "by_seq": 0}
    assert items[2]["revert_outcome"]["code"] is None
    assert result["restored"] == [str(c)] and result["status"] == "reverted"
    a_after, b_after = await row(db_engine, a), await row(db_engine, b)
    assert (a_after.status, a_after.version) == (a_before.status, a_before.version)
    assert (b_after.status, b_after.version) == (RecordStatus.ACTIVE, b_before.version)
    assert (await row(db_engine, c)).status is RecordStatus.DELETED
    # the left unit keeps its import aliases; the reverted one does not
    assert await import_aliases(db_engine, src(f"37-{case}-b")) == 1
    assert await import_aliases(db_engine, src(f"37-{case}-c")) == 0


# -- 38 -----------------------------------------------------------------------------------------


async def test_revert_leaves_a_created_record_that_somebody_now_cites(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    index: IndexClient,
) -> None:
    # {a, b citing a}: a is cited from outside; {d, e citing d}: cited only inside its unit.
    batch_id, items = await committed_import(
        curated,
        editor,
        jsonl(
            person_doc("Anna Cited 38", src("38-a")),
            person_doc(
                "Bert Cited 38", src("38-b"), equivalent=[{"id": src("38-a"), "type": "Person"}]
            ),
            person_doc("Dora Inside 38", src("38-d")),
            person_doc(
                "Emil Inside 38", src("38-e"), equivalent=[{"id": src("38-d"), "type": "Person"}]
            ),
        ),
    )
    assert items[0]["unit"] == items[1]["unit"] != items[2]["unit"] == items[3]["unit"]
    a, b, d, e = (record_id(items[seq]) for seq in range(4))
    referrer_id, referrer_uri = await published_referrer(
        curated, editor, items[0]["record"]["id"], title="Cites Anna"
    )
    await sync(conn, index)  # the referrers are in the index, not only in PostgreSQL

    result = await reverted(curated, editor, batch_id)

    items = by_seq(await import_items(curated, editor, batch_id))
    assert revert_code(items[0]) == "LAE-REC-007"
    assert items[0]["revert_outcome"]["params"] == {
        "seq": 0,
        "total": 1,
        "records": [referrer_uri],
        "vocabularies": [],
        "exceeded": False,
    }
    assert revert_code(items[1]) == errors.OUTCOME_UNIT_REFUSED
    assert sorted(result["restored"]) == sorted([str(d), str(e)])
    assert {(await row(db_engine, i)).status for i in (a, b)} == {RecordStatus.ACTIVE}
    assert {(await row(db_engine, i)).status for i in (d, e)} == {RecordStatus.DELETED}
    assert (await row(db_engine, referrer_id)).version == 1  # nothing outside the batch written


# -- 39 -----------------------------------------------------------------------------------------


async def test_revert_without_the_referrer_check_aborts_and_resumes(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    index: IndexClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batch_id, items = await committed_import(
        curated, editor, jsonl(*[person_doc(f"Resumed Revert {n}") for n in range(4)])
    )
    ids = [record_id(item) for item in items.values()]
    await sync(conn, index)
    monkeypatch.setattr(import_commit, "CHUNK_SIZE", 2)
    real_close = import_commit._close_rooms

    async def failing_after_first(*args: Any, **kwargs: Any) -> None:
        await real_close(*args, **kwargs)
        index.failing = True  # the index goes away after the first chunk

    monkeypatch.setattr(import_commit, "_close_rooms", failing_after_first)

    response = await revert_response(curated, editor, batch_id)

    assert outcome(response) == (503, "LAE-REC-008")
    assert response.json()["params"] == {"reason": "qlever_unavailable"}
    staged = by_seq(await import_items(curated, editor, batch_id))
    done = [seq for seq, item in staged.items() if item["revert_outcome"] is not None]
    assert done == [0, 1]  # the first chunk stays reverted; nothing is "left"
    assert all(staged[seq]["revert_outcome"]["code"] is None for seq in done)
    assert [(await row(db_engine, i)).status for i in ids] == [
        RecordStatus.DELETED,
        RecordStatus.DELETED,
        RecordStatus.ACTIVE,
        RecordStatus.ACTIVE,
    ]
    assert (await batch_view(curated, editor, batch_id))["status"] == "committed"

    index.failing = False
    monkeypatch.setattr(import_commit, "_close_rooms", real_close)
    result = await reverted(curated, editor, batch_id)

    assert result["status"] == "reverted" and result["left"] == []
    assert sorted(result["restored"]) == sorted(str(i) for i in ids)
    for item_id in ids:
        assert [r.kind for r in await revisions(db_engine, item_id)] == [
            RevisionKind.PUBLISH,
            RevisionKind.DELETE,
        ]
    assert (
        await count(
            db_engine,
            OutboxEvent,
            OutboxEvent.record_id.in_(ids),
            OutboxEvent.kind == OutboxEventKind.DELETE,
        )
        == 4
    )


# -- 40 -----------------------------------------------------------------------------------------


async def importer_without_delete(engine: AsyncEngine) -> Caller:
    """An Editor-like custom role without ``delete``, and a token for it."""
    name = f"Importer {uuid7()}"
    permissions = ["edit_draft", "publish"]
    async with AsyncSession(engine) as session:
        session.add(Role(name=name, permissions=permissions))
        await session.commit()
    user_id = await create_user(engine, name)
    token, _ = await create_token(engine, user_id, *permissions)
    return Caller(user_id, bearer(token))


async def test_revert_needs_delete_when_records_were_created(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    importer = await importer_without_delete(db_engine)
    created_id, created = await committed_import(
        curated, importer, jsonl(person_doc("Created Without Delete 40"))
    )

    denied = await revert_response(curated, importer, created_id)

    assert outcome(denied) == (403, "LAE-AUTH-001")
    assert denied.json()["params"]["missing"] == ["delete"]
    assert (await row(db_engine, record_id(created[0]))).status is RecordStatus.ACTIVE
    assert (
        await count(
            db_engine,
            EditBatchItem,
            EditBatchItem.batch_id == UUID(created_id),
            EditBatchItem.revert_outcome.is_not(None),
        )
        == 0
    )
    assert (await reverted(curated, editor, created_id))["status"] == "reverted"

    uri = new_uri()
    (target,) = await bulk_load(db_engine, [thing(uri, "Updated Without Delete 40", types=[])])
    updates_id, _ = await committed_import(
        curated, importer, f'id,Title\n"{uri}","New title"\n'.encode(), fmt="csv", mapping=TITLES
    )

    result = await reverted(curated, importer, updates_id)

    assert result["restored"] == [str(target)] and result["status"] == "reverted"


# -- 41 -----------------------------------------------------------------------------------------


async def test_after_a_revert_the_same_file_imports_again(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    content = jsonl(
        person_doc("Again Anna 41", src("41-a")),
        person_doc(
            "Again Bert 41", src("41-b"), equivalent=[{"id": src("41-a"), "type": "Person"}]
        ),
    )
    first_id, first = await committed_import(curated, editor, content)
    await reverted(curated, editor, first_id)
    assert await import_aliases(db_engine, src("41-a"), src("41-b")) == 0

    second_id, second = await committed_import(curated, editor, content)

    for seq in (0, 1):
        assert second[seq]["kind"] == "create" and second[seq]["decision"] == "create"
        assert second[seq]["diagnostics"] == [] and second[seq]["candidates"] == []
        assert record_id(second[seq]) != record_id(first[seq])
        assert (await row(db_engine, record_id(second[seq]))).status is RecordStatus.ACTIVE
    assert await import_aliases(db_engine, src("41-a"), src("41-b")) == 2
    async with AsyncSession(db_engine) as session:
        owners = set(
            await session.scalars(
                select(RecordAlias.record_id).where(
                    RecordAlias.alias_uri.in_([src("41-a"), src("41-b")])
                )
            )
        )
    assert owners == {record_id(second[0]), record_id(second[1])}
    bert = await data(db_engine, record_id(second[1]))
    assert bert["equivalent"][0]["id"] == second[0]["record"]["id"]
    assert second_id != first_id


# -- review of #267 ------------------------------------------------------------------------------


async def test_two_reverts_that_planned_the_same_chunk_revert_each_record_once(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§3.8 item 47: "two reverts at once revert each record once". Both calls have read the
    items and planned the one chunk before either locks it; the second then finds every item
    decided and must not report the first's tombstones and restored versions as "left"."""
    import asyncio

    from lae.api.errors import ApiError
    from lae.batch.import_commit import revert_import
    from tests.merge.conftest import Park, current_user, services

    target = new_uri()
    (target_id,) = await bulk_load(
        db_engine, [thing(target, "Reverted twice", types=["http://vocab.getty.edu/aat/300033618"])]
    )
    content = (
        f"id,Title\n{target},Reverted twice (updated)\n,Reverted twice new 1\n"
        ",Reverted twice new 2\n"
    ).encode()
    batch_id, items = await committed_import(
        curated, editor, content, accept=True, fmt="csv", mapping=TITLES
    )
    created = [record_id(items[1]), record_id(items[2])]
    before = await data(db_engine, target_id)
    s = services(curated)

    async def revert() -> Any:
        return await revert_import(
            UUID(batch_id),
            current_user(editor),
            sessions=s.sessions,
            crdt=s.crdt,
            qlever=clients_of(curated.qlever),
            settings=s.settings,
        )

    park = Park(monkeypatch, import_commit, "_plan_revert", after=True, calls=2)
    first, second = asyncio.create_task(revert()), asyncio.create_task(revert())
    try:
        await park.wait()  # both planned the one chunk; neither has locked anything
    finally:
        park.release.set()
    ended = await asyncio.gather(first, second, return_exceptions=True)

    # The call that comes second to the chunk's locks skips the three items; when the first has
    # already marked the batch reverted by then, it is 409 instead.
    late = [end for end in ended if isinstance(end, BaseException)]
    results = [end for end in ended if not isinstance(end, BaseException)]
    assert results and len(late) <= 1
    for error in late:
        assert isinstance(error, ApiError) and error.code == errors.WRONG_STATUS, error
    for result in results:
        assert sorted(result.restored) == sorted([target_id, *created])
        assert result.left == [] and result.status.value == "reverted"
    after = by_seq(await import_items(curated, editor, batch_id))
    assert [after[seq]["revert_outcome"]["code"] for seq in range(3)] == [None, None, None]
    assert [after[seq]["revert_outcome"]["version_after"] for seq in range(3)] == [3, 2, 2]
    for member in created:
        tombstone = await row(db_engine, member)
        assert (tombstone.status, tombstone.version) == (RecordStatus.DELETED, 2)
        assert [r.kind for r in await revisions(db_engine, member)] == [
            RevisionKind.PUBLISH,
            RevisionKind.DELETE,
        ]
    restored = await row(db_engine, target_id)
    assert restored.version == 3
    assert (await data(db_engine, target_id))["_label"] != before["_label"]  # the staged title
    assert (await data(db_engine, target_id))["_label"] == "Reverted twice"
    assert (
        await count(
            db_engine,
            OutboxEvent,
            OutboxEvent.payload["edit_batch_id"].astext == batch_id,
            OutboxEvent.kind == OutboxEventKind.DELETE,
        )
        == 2
    )


async def test_an_import_is_finished_only_when_every_item_has_its_outcome(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    """§3.5 item 31 and §3.8 item 47: the batch becomes ``committed`` only when no item lacks a
    ``commit_outcome``, and ``reverted`` only when no written item lacks a ``revert_outcome``.
    ``_finish`` is asked directly, as a call that ends early would ask it."""
    from lae.batch.service import _finish
    from tests.merge.conftest import current_user, services

    s = services(curated)
    user = current_user(editor)
    view = await staged_import(
        curated, editor, jsonl(person_doc("Finished Anna"), person_doc("Finished Bert"))
    )
    batch_id = UUID(view["id"])

    async def finish(*, revert: bool) -> str:
        completeness = import_commit._revert_complete if revert else import_commit._commit_complete
        batch = await _finish(s.sessions, batch_id, user, revert=revert, completeness=completeness)
        return batch.status.value

    assert await finish(revert=False) == "staged"  # nothing decided yet
    async with AsyncSession(db_engine) as session, session.begin():
        await import_commit._store_outcomes(
            session,
            batch_id,
            {0: {"record_id": None, "version_before": 0, "code": errors.OUTCOME_SKIPPED}},
            revert=False,
        )
    assert await finish(revert=False) == "staged"  # one of two
    async with AsyncSession(db_engine) as session, session.begin():
        await session.execute(
            EditBatchItem.__table__.update()
            .where(EditBatchItem.batch_id == batch_id)
            .values(commit_outcome=None)
        )

    await commit_reviewed(curated, editor, batch_id)
    assert (await batch_view(curated, editor, batch_id))["status"] == "committed"
    assert await finish(revert=True) == "committed"  # two written, none reverted
    result = await reverted(curated, editor, str(batch_id))
    assert result["status"] == "reverted" and len(result["restored"]) == 2


async def test_revert_restores_an_update_whose_earlier_version_cites_another_record(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    """§3.8 item 43: the rows a restored document cites are locked ``FOR SHARE`` in the one
    ``lock_records`` and re-checked; a cited row that is active does not stop the revert."""
    from tests.batch.conftest import a_set

    collection, target = new_uri(), new_uri()
    await bulk_load(db_engine, [a_set(collection, "Cited collection")])
    (target_id,) = await bulk_load(
        db_engine,
        [
            thing(
                target,
                "Citing object",
                types=["http://vocab.getty.edu/aat/300033618"],
                sets=(collection,),
            )
        ],
    )
    content = f"id,Title\n{target},Citing object (updated)\n".encode()
    batch_id, _ = await committed_import(
        curated, editor, content, accept=True, fmt="csv", mapping=TITLES
    )
    assert (await row(db_engine, target_id)).version == 2

    result = await reverted(curated, editor, batch_id)

    assert result["status"] == "reverted" and result["left"] == []
    assert result["restored"] == [str(target_id)]
    restored = await data(db_engine, target_id)
    assert restored["_label"] == "Citing object"
    assert [member["id"] for member in restored["member_of"]] == [collection]
