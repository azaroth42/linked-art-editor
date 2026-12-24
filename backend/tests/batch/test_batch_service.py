"""Batch find-and-replace: what is refused, revert's rule, resumption, permissions (Step 2.8).

Each test bulk-loads a few ``HumanMadeObject`` records (version 1, no revision), as
``lae bootstrap load`` writes them, and works through the endpoints or the service.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pyoxigraph
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.batch import service as batch_service
from lae.batch.errors import (
    ACTIVE_DRAFT,
    BATCH_CODES,
    CHANGED,
    INVALID_REQUEST,
    NEW_WARNINGS,
    UNKNOWN_BATCH,
    WRONG_STATUS,
)
from lae.batch.service import commit, summary_of
from lae.db.models import (
    CrdtDraft,
    EditBatch,
    EditBatchStatus,
    OutboxEvent,
    Record,
    RecordRevision,
    RecordStatus,
)
from lae.projection import canonical_json, ops
from lae.publish.errors import NO_DRAFT, VALIDATION_FAILED
from lae.rdf.search_form import VERSION_LINE, in_search_graph
from tests.api.conftest import PRIMARY_NAME, Network, insert_record
from tests.batch.conftest import (
    PAINTING,
    PRINT,
    SCULPTURE,
    Curated,
    a_set,
    act,
    bulk_load,
    index_all,
    new_uri,
    stage,
    sync,
    thing,
)
from tests.merge.conftest import current_user, services
from tests.publish.conftest import Caller, caller, edit, open_draft

pytestmark = pytest.mark.usefixtures("fresh_index")

ERRORS_JSON = Path(__file__).resolve().parents[3] / "frontend/public/locales/en/errors.json"


def replacing(ids: list[UUID], old: str = PAINTING, new: str = SCULPTURE) -> dict[str, Any]:
    return {
        "selector": {"ids": [str(i) for i in ids]},
        "path": "classified_as",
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


async def versions(engine: AsyncEngine, ids: list[UUID]) -> dict[UUID, int]:
    async with AsyncSession(engine) as session:
        rows = await session.execute(select(Record.id, Record.version).where(Record.id.in_(ids)))
        return {row[0]: row[1] for row in rows}


async def data(engine: AsyncEngine, record_id: UUID) -> dict[str, Any]:
    async with AsyncSession(engine) as session:
        record = await session.get(Record, record_id)
        assert record is not None
        found: dict[str, Any] = json.loads(json.dumps(record.data))
        return found


def refused(result: dict[str, Any]) -> dict[UUID, str]:
    return {UUID(row["record_id"]): row["code"] for row in result["refused"]}


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


def test_every_code_has_an_english_message() -> None:
    messages = json.loads(ERRORS_JSON.read_text())
    assert {key for key in messages if key.startswith("LAE-BATCH-")} == set(BATCH_CODES)
    assert list(BATCH_CODES) == [f"LAE-BATCH-{n:03d}" for n in range(1, len(BATCH_CODES) + 1)]


async def test_a_record_with_an_edited_draft_is_refused_and_one_without_edits_is_discarded(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, network: Network
) -> None:
    edited, pristine, plain = await loaded(db_engine, 3)
    await edit(network, edited, editor.id, add_name("Typed but not published"))
    pristine_epoch = await open_draft(network, pristine)

    batch_id = await staged_id(curated, editor, replacing([edited, pristine, plain]))
    view = (await curated.client.get(f"/api/batches/{batch_id}", headers=editor.headers)).json()
    assert view["active_drafts"] == [str(edited)]

    response = await act(curated, editor, batch_id, "commit")
    assert response.status_code == 200, response.text
    result = response.json()
    assert refused(result) == {edited: ACTIVE_DRAFT}
    assert sorted(UUID(i) for i in result["written"]) == sorted([pristine, plain])
    assert await versions(db_engine, [edited, pristine, plain]) == {
        edited: 1,
        pristine: 2,
        plain: 2,
    }
    async with AsyncSession(db_engine) as session:
        drafts = set(await session.scalars(select(CrdtDraft.record_id)))
        pristine_row = await session.get(Record, pristine)
    assert edited in drafts and pristine not in drafts  # the edited draft is kept, untouched
    assert pristine_row is not None and pristine_row.draft_epoch == pristine_epoch + 1
    assert (await data(db_engine, edited))["classified_as"][0]["id"] == PAINTING


async def test_a_record_changed_since_staging_is_refused(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    moved, kept = await loaded(db_engine, 2, [PAINTING, PRINT])
    first = await staged_id(curated, editor, replacing([moved, kept]))
    other = await committed(curated, editor, replacing([moved], old=PRINT, new=SCULPTURE))
    assert other["written"] == [str(moved)]

    response = await act(curated, editor, first, "commit")
    result = response.json()
    assert refused(result) == {moved: CHANGED}
    row = result["refused"][0]
    assert row["params"] == {"record_id": str(moved), "expected_version": 1, "version": 2}
    assert result["written"] == [str(kept)]
    assert await versions(db_engine, [moved, kept]) == {moved: 2, kept: 2}


async def test_a_row_that_does_not_validate_is_refused_and_never_written(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    gone_uri, stub_uri = new_uri(), new_uri()
    await insert_record(
        db_engine,
        {"id": gone_uri, "type": "Type", "_label": "Gone"},
        status=RecordStatus.DELETED,
    )
    await insert_record(db_engine, {"id": stub_uri, "type": "Type", "_label": "Stub"}, version=0)
    (to_deleted,) = await loaded(db_engine, 1)
    (to_stub,) = await loaded(db_engine, 1)
    named = await bulk_load(
        db_engine,
        [
            {
                **thing(new_uri(), "Named", types=[PRINT]),
                "identified_by": [
                    {"type": "Name", "content": "Named", "classified_as": [PRIMARY_NAME]}
                ],
            }
        ],
    )

    deleted = await committed(curated, editor, replacing([to_deleted], new=gone_uri))
    stub = await committed(curated, editor, replacing([to_stub], new=stub_uri))
    # Replacing the Primary Name type by another type gives the record a warning it lacks now.
    warned = await committed(
        curated,
        editor,
        {
            "selector": {"ids": [str(named[0])]},
            "path": "identified_by.classified_as",
            "old_uri": PRIMARY_NAME["id"],
            "new_uri": PRINT,
        },
    )

    assert refused(deleted) == {to_deleted: VALIDATION_FAILED}
    assert any(
        item["code"] == "LAE-RULE-004"
        for item in deleted["refused"][0]["params"]["records"][str(to_deleted)]
    )
    assert refused(stub) == {to_stub: NO_DRAFT}
    assert refused(warned) == {named[0]: NEW_WARNINGS}
    assert {w["code"] for w in warned["refused"][0]["params"]["warnings"]} == {"LAE-SHACL-002"}
    for result in (deleted, stub, warned):
        assert result["written"] == []
        assert result["status"] == "committed"
    assert set((await versions(db_engine, [to_deleted, to_stub, named[0]])).values()) == {1}
    async with AsyncSession(db_engine) as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.record_id.in_([to_deleted, to_stub, named[0]]))
            )
            == 0
        )


async def test_revert_restores_what_nobody_changed_and_names_the_rest(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, network: Network
) -> None:
    untouched, changed, drafted = await loaded(db_engine, 3, [PAINTING, PRINT])
    before = await data(db_engine, untouched)
    result = await committed(curated, editor, replacing([untouched, changed, drafted]))
    assert len(result["written"]) == 3
    await committed(curated, editor, replacing([changed], old=PRINT, new=PAINTING))
    await edit(network, drafted, editor.id, add_name("Still typing"))

    response = await act(curated, editor, result["batch_id"], "revert")
    assert response.status_code == 200, response.text
    undone = response.json()
    assert undone["restored"] == [str(untouched)]
    assert {UUID(row["record_id"]): row["code"] for row in undone["left"]} == {
        changed: CHANGED,
        drafted: ACTIVE_DRAFT,
    }
    assert undone["status"] == "reverted"
    assert await versions(db_engine, [untouched, changed, drafted]) == {
        untouched: 3,
        changed: 3,
        drafted: 2,
    }
    assert canonical_json(await data(db_engine, untouched)) == canonical_json(before)
    async with AsyncSession(db_engine) as session:
        summaries = list(
            await session.scalars(
                select(RecordRevision.summary)
                .where(RecordRevision.record_id == untouched)
                .order_by(RecordRevision.version)
            )
        )
    batch_id = UUID(result["batch_id"])
    assert summaries == ["", summary_of(batch_id), summary_of(batch_id, revert=True)]

    again = await act(curated, editor, batch_id, "revert")
    assert again.status_code == 409
    assert again.json()["code"] == WRONG_STATUS


async def test_an_interrupted_commit_resumes_where_it_stopped(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = await loaded(db_engine, 5)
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
    user = current_user(editor)
    with pytest.raises(RuntimeError):
        await commit(
            batch_id, user, sessions=found.sessions, crdt=found.crdt, settings=found.settings
        )
    first = await versions(db_engine, ids)
    assert sorted(first.values()) == [1, 1, 1, 2, 2]  # the first chunk committed, alone
    async with AsyncSession(db_engine) as session:
        batch = await session.get(EditBatch, batch_id)
        assert batch is not None and batch.status is EditBatchStatus.STAGED

    result = await commit(
        batch_id, user, sessions=found.sessions, crdt=found.crdt, settings=found.settings
    )
    assert result.status is EditBatchStatus.COMMITTED
    assert sorted(result.written) == sorted(ids)
    assert set((await versions(db_engine, ids)).values()) == {2}
    async with AsyncSession(db_engine) as session:
        assert await session.scalar(
            select(func.count())
            .select_from(RecordRevision)
            .where(RecordRevision.summary == summary_of(batch_id))
        ) == len(ids)


async def test_two_commits_of_one_batch_write_each_record_once(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    ids = await loaded(db_engine, 6)
    batch_id = await staged_id(curated, editor, replacing(ids))
    first, second = await asyncio.gather(
        act(curated, editor, batch_id, "commit"), act(curated, editor, batch_id, "commit")
    )
    statuses = sorted([first.status_code, second.status_code])
    assert statuses in ([200, 200], [200, 409])
    assert set((await versions(db_engine, ids)).values()) == {2}
    async with AsyncSession(db_engine) as session:
        assert await session.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.payload["edit_batch_id"].astext == batch_id)
        ) == len(ids)


async def test_vocab_migrate_replaces_a_term_in_every_record_that_uses_it(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: Any
) -> None:
    client = curated.qlever
    assert client is not None
    documents = [thing(new_uri(), f"Object {n}", types=[PAINTING]) for n in range(3)]
    documents.append(thing(new_uri(), "Unrelated", types=[PRINT]))
    ids = await bulk_load(db_engine, documents)
    await index_all(client, documents)
    result = await committed(
        curated,
        editor,
        {
            "selector": {"uses": True},
            "old_uri": PAINTING,
            "new_uri": SCULPTURE,
            "kind": "vocab_migrate",
        },
    )
    assert sorted(UUID(i) for i in result["written"]) == sorted(ids[:3])
    async with AsyncSession(db_engine) as session:
        batch = await session.get(EditBatch, UUID(result["batch_id"]))
        assert batch is not None and batch.kind.value == "vocab_migrate"
    await sync(conn, client)


async def test_a_search_or_a_set_selects_through_the_index(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    client = curated.qlever
    assert client is not None
    set_uri = new_uri()
    documents = [a_set(set_uri, "A set")]
    documents += [
        thing(new_uri(), f"Member {n}", types=[PAINTING], sets=(set_uri,)) for n in range(2)
    ]
    documents.append(thing(new_uri(), "Print", types=[PRINT]))
    ids = await bulk_load(db_engine, documents)
    await index_all(client, documents)

    by_set = await curated.client.post(
        "/api/batches/selection", json={"selector": {"set": str(ids[0])}}, headers=editor.headers
    )
    assert by_set.status_code == 200, by_set.text
    assert sorted(by_set.json()["record_ids"]) == sorted(str(i) for i in ids[1:3])

    by_search = await curated.client.post(
        "/api/batches/selection",
        json={
            "selector": {"search": {"class": ["HumanMadeObject"], "facet.classified_as": [PRINT]}}
        },
        headers=editor.headers,
    )
    assert by_search.status_code == 200, by_search.text
    assert by_search.json()["record_ids"] == [str(ids[3])]


async def test_a_search_needs_an_index_with_current_search_triples(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    """Contract 2.20d §2.12 (test 26): where ``/api/search`` would answer ``LAE-SEARCH-007``."""
    client = curated.qlever
    assert client is not None
    body = {"selector": {"search": {"q": "print"}}}
    path = "/api/batches/selection"
    [version] = pyoxigraph.parse(
        in_search_graph(VERSION_LINE).encode(), format=pyoxigraph.RdfFormat.N_QUADS
    )
    client.store.remove(version)  # type: ignore[arg-type]
    refused = await curated.client.post(path, json=body, headers=editor.headers)
    assert refused.status_code == 503, refused.text
    assert refused.json()["code"] == "LAE-BATCH-005"
    assert refused.json()["params"] == {"reason": "search_index_outdated"}


async def test_fill_down_makes_the_value_the_column_shows(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    replaced, empty, already = await bulk_load(
        db_engine,
        [
            thing(new_uri(), "Print", types=[PRINT]),
            {**thing(new_uri(), "Nothing", types=[]), "classified_as": []},
            thing(new_uri(), "Sculpture", types=[SCULPTURE]),
        ],
    )
    response = await curated.client.post(
        "/api/batches/fill-down",
        json={
            "record_ids": [str(replaced), str(empty), str(already)],
            "path": "classified_as",
            "value": {"id": SCULPTURE, "type": "Type", "label": "sculpture"},
            "replace": [PRINT],
        },
        headers=editor.headers,
    )
    assert response.status_code == 201, response.text
    view = response.json()
    assert {item["record_id"]: item["paths"] for item in view["records"]} == {
        str(replaced): ["/classified_as/0"],
        str(empty): ["/classified_as/-"],
    }
    result = (await act(curated, editor, view["id"], "commit")).json()
    assert sorted(result["written"]) == sorted([str(replaced), str(empty)])
    for record_id in (replaced, empty):
        assert [ref["id"] for ref in (await data(db_engine, record_id))["classified_as"]] == [
            SCULPTURE
        ]


async def test_permissions_statuses_and_bad_requests(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    ids = await loaded(db_engine, 1)
    collaborator = await caller(db_engine, "Collaborator")
    assert (await stage(curated, collaborator, replacing(ids))).status_code == 403
    batch_id = await staged_id(curated, editor, replacing(ids))
    for action in ("commit", "revert"):
        response = await act(curated, collaborator, batch_id, action)
        assert response.status_code == 403
        assert response.json()["code"] == "LAE-AUTH-001"
    seen = await curated.client.get(f"/api/batches/{batch_id}", headers=collaborator.headers)
    assert seen.status_code == 200
    assert seen.json()["status"] == "staged"
    assert (await curated.client.get(f"/api/batches/{batch_id}")).status_code == 401

    not_committed = await act(curated, editor, batch_id, "revert")
    assert (not_committed.status_code, not_committed.json()["code"]) == (409, WRONG_STATUS)
    assert (await act(curated, editor, batch_id, "commit")).status_code == 200
    twice = await act(curated, editor, batch_id, "commit")
    assert (twice.status_code, twice.json()["params"]) == (
        409,
        {"status": "committed", "expected": "staged"},
    )
    unknown = await curated.client.get(f"/api/batches/{new_uri()[-36:]}", headers=editor.headers)
    assert (unknown.status_code, unknown.json()["code"]) == (404, UNKNOWN_BATCH)

    for body, reason in (
        ({**replacing(ids), "selector": {}}, "selector"),
        ({**replacing(ids), "selector": {"ids": [], "uses": True}}, "selector"),
        (replacing(ids, new=PAINTING), "same_uri"),
        ({**replacing(ids), "new_uri": "not an iri"}, "uri"),
        ({**replacing(ids), "path": "classified_as.@id"}, "path"),
        ({**replacing(ids), "kind": "import"}, "kind"),
    ):
        response = await stage(curated, editor, body)
        assert (response.status_code, response.json()["code"]) == (422, INVALID_REQUEST), body
        assert response.json()["params"]["reason"] == reason
