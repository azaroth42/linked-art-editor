"""``DELETE /api/records/{id}`` (Step 2.5; contract 2.5 §3.4-§3.6; tests 22, 23, 25, 28-30, 32).

The guide's **Verify** is ``test_delete_is_refused_until_the_referrer_is_unlinked``: it runs
against the store-backed index always and against a real QLever 0.6 when
``LAE_TEST_QLEVER_PORT`` is set (locally only, never in CI).
"""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.api.errors import ApiError
from lae.api.records import new_record_data
from lae.auth import ROLE_PERMISSIONS, CurrentUser
from lae.crdt.client import CrdtWsClient
from lae.crdt.rooms import RecordNotEditableError
from lae.curation import delete as delete_module
from lae.db.models import CrdtUpdate, RecordStatus, RevisionKind, UserKind
from lae.rdf import canonical_ntriples, compress, decompress
from tests.api.conftest import insert_labels, insert_record, titled_record
from tests.curation.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    IndexClient,
    StartQLever,
    audits_fixture,
    backend_fixture,
    conn_fixture,
    curated_fixture,
    delete,
    fresh_index_fixture,
    index_fixture,
    outcome,
    qlever_server_fixture,
    sync,
)
from tests.publish.conftest import (
    NO_PRIMARY_NAME,
    Caller,
    Network,
    Served,
    caller,
    edit,
    new_draft,
    new_uri,
    open_draft,
    painting,
    person,
    publish,
    stored,
)
from tests.sync.conftest import current_data, publish_content, publish_new

pytestmark = pytest.mark.usefixtures("fresh_index")


def add_name(content: str) -> Any:
    from lae.projection import ops

    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


async def published(curated: Curated, who: Caller, name: str = "Ada") -> tuple[UUID, str]:
    record_id, uri = await new_draft(curated.served, who, "Person", person(name))
    assert (await publish(curated.served, who, record_id)).status_code == 200
    return record_id, uri


async def updates_of(engine: AsyncEngine, record_id: UUID) -> int:
    async with AsyncSession(engine) as session:
        count = await session.scalar(
            select(func.count()).select_from(CrdtUpdate).where(CrdtUpdate.record_id == record_id)
        )
    return int(count or 0)


# -- 22-23: what a delete writes -----------------------------------------------------------------


async def test_delete_writes_status_revision_event_label_and_audit_together(
    curated: Curated,
    network: Network,
    db_engine: AsyncEngine,
    audits: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = await caller(db_engine)
    record_id, uri = await published(curated, editor)
    epoch = await open_draft(network, record_id)
    await edit(network, record_id, editor.id, add_name("Unpublished edit"))
    before = await stored(db_engine, record_id)
    assert before.record is not None and before.label is not None and before.draft is not None
    assert (before.record.version, epoch) == (1, 1)
    # The room is closed after the commit (best effort); here it is not, so what is checked
    # below is what the transaction itself did.
    closes: list[tuple[UUID, dict[str, Any]]] = []

    async def no_close(_: CrdtWsClient, closed: UUID, **kwargs: Any) -> None:
        closes.append((closed, kwargs))

    monkeypatch.setattr(CrdtWsClient, "close", no_close)

    response = await delete(curated, editor.headers, record_id, epoch)

    assert response.status_code == 200, response.text
    assert response.json() == {"id": str(record_id), "tombstone": True, "version": 2}
    after = await stored(db_engine, record_id, uri)
    record = after.record
    assert record is not None
    assert (record.status, record.version, record.draft_epoch) == (RecordStatus.DELETED, 2, 2)
    unchanged = ("data", "etag", "type", "context_version", "uri", "merged_into")
    assert {k: getattr(record, k) for k in unchanged} == {
        k: getattr(before.record, k) for k in unchanged
    }
    assert record.updated_at > before.record.updated_at
    first, tombstone = after.revisions
    assert (tombstone.version, tombstone.kind, tombstone.summary) == (
        2,
        RevisionKind.DELETE,
        "deleted",
    )
    assert first.kind == RevisionKind.PUBLISH
    assert (tombstone.published_by, tombstone.authors, tombstone.accepted_warnings) == (
        editor.id,
        [],
        [],
    )
    assert tombstone.jsonld_zstd == first.jsonld_zstd  # the bytes of version N
    assert tombstone.ntriples_zstd == compress(canonical_ntriples(()))
    assert decompress(tombstone.ntriples_zstd) == b""
    assert tombstone.context_version == first.context_version
    event = after.events[-1]
    assert len(after.events) == 2
    assert (event.kind.value, event.from_version, event.to_version, event.status.value) == (
        "delete",
        1,
        2,
        "pending",
    )
    assert event.payload == {"context_version": first.context_version}
    assert after.label is None
    assert after.draft is None and await updates_of(db_engine, record_id) == 0
    assert closes == [(record_id, {"discard": True, "draft_epoch": epoch})]
    assert audits == [
        {
            "actor_id": editor.id,
            "action": "record.delete",
            "target": str(record_id),
            "before": {"uri": uri, "version": 1, "status": "active"},
            "after": {"version": 2, "status": "deleted"},
        }
    ]


async def test_deleting_a_bulk_loaded_record_back_fills_its_loaded_version(
    curated: Curated, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    uri = new_uri()
    loaded = await insert_record(db_engine, titled_record(uri, "Loaded", "Chargé", "urn:x:t"))
    await insert_labels(db_engine, uri, {"en": "Loaded"}, "Loaded")

    response = await delete(curated, editor.headers, loaded.id)

    assert response.json() == {"id": str(loaded.id), "tombstone": True, "version": 2}
    after = await stored(db_engine, loaded.id)
    assert [(r.version, r.kind, r.published_by) for r in after.revisions] == [
        (1, RevisionKind.PUBLISH, None),
        (2, RevisionKind.DELETE, editor.id),
    ]
    assert after.revisions[1].jsonld_zstd == after.revisions[0].jsonld_zstd
    # It had no draft: the delete itself ends the epoch, by exactly one.
    assert after.record is not None
    assert (after.record.version, after.record.draft_epoch) == (2, 1)
    assert [(e.kind.value, e.from_version, e.to_version) for e in after.events] == [
        ("delete", 1, 2)
    ]
    assert after.label is None


# -- 25: the draft ------------------------------------------------------------------------------


async def test_delete_discards_the_named_draft_and_closes_its_room(
    curated: Curated, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await published(curated, editor)
    epoch = await open_draft(network, record_id)
    await edit(network, record_id, editor.id, add_name("Typed"))
    room = await network.rooms.get(record_id)
    assert room is not None

    stale = await delete(curated, editor.headers, record_id, epoch - 1)
    assert outcome(stale) == (409, "LAE-CRDT-007")
    unchanged = await stored(db_engine, record_id)
    assert unchanged.record is not None and unchanged.draft is not None
    assert (unchanged.record.status, unchanged.record.version) == (RecordStatus.ACTIVE, 1)
    assert await network.rooms.get(record_id) is room  # nobody was disconnected

    response = await delete(curated, editor.headers, record_id, epoch)

    assert response.status_code == 200, response.text
    assert await network.rooms.get(record_id) is None  # closed: its sockets were told (4409)
    with pytest.raises(RecordNotEditableError):  # reconnecting: not editable
        await network.rooms.open(record_id)
    assert (await stored(db_engine, record_id)).draft is None


# -- 28-30: never-published records, refusals, afterwards ---------------------------------------


async def test_deleting_a_never_published_record_removes_it(
    curated: Curated, network: Network, db_engine: AsyncEngine, audits: list[dict[str, Any]]
) -> None:
    editor = await caller(db_engine)
    record_id, uri = await new_draft(curated.served, editor, "Person", person())
    epoch = (await network.rooms.snapshot(record_id)).draft_epoch

    response = await delete(curated, editor.headers, record_id, epoch)

    assert response.status_code == 200, response.text
    assert response.json() == {"id": str(record_id), "tombstone": False, "version": None}
    gone = await stored(db_engine, record_id, uri)
    assert (gone.record, gone.revisions, gone.events, gone.draft) == (None, [], [], None)
    assert audits == [
        {
            "actor_id": editor.id,
            "action": "record.delete",
            "target": str(record_id),
            "before": {"uri": uri, "version": 0},
            "after": None,
        }
    ]


@pytest.mark.parametrize("named", [True, False], ids=["epoch", "no-epoch"])
async def test_a_never_published_record_published_meanwhile_is_not_deleted(
    curated: Curated,
    network: Network,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    named: bool,
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await new_draft(curated.served, editor, "Person", person())
    epoch = (await network.rooms.snapshot(record_id)).draft_epoch
    close = CrdtWsClient.close

    async def publish_first(self: CrdtWsClient, *args: Any, **kwargs: Any) -> None:
        monkeypatch.setattr(CrdtWsClient, "close", close)
        assert (await publish(curated.served, editor, record_id)).status_code == 200
        await close(self, *args, **kwargs)

    monkeypatch.setattr(CrdtWsClient, "close", publish_first)
    response = await delete(curated, editor.headers, record_id, epoch if named else None)

    assert outcome(response) == (409, "LAE-CRDT-007")
    after = await stored(db_engine, record_id)
    assert after.record is not None
    assert (after.record.status, after.record.version) == (RecordStatus.ACTIVE, 1)


async def test_a_never_published_record_published_before_the_discard_keeps_its_new_draft(
    curated: Curated, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Published, and edited again, between the delete's first read and the discard. Without an
    epoch from the caller the delete names the draft it read (the one that was published), so
    the draft opened since, which nobody named, is not thrown away."""
    editor = await caller(db_engine)
    record_id, _ = await new_draft(curated.served, editor, "Person", person())
    discard_draft = delete_module._discard_draft

    async def overtaken(*args: Any, **kwargs: Any) -> Any:
        assert (await publish(curated.served, editor, record_id)).status_code == 200
        await open_draft(network, record_id)
        await edit(network, record_id, editor.id, add_name("Typed since"))
        return await discard_draft(*args, **kwargs)

    monkeypatch.setattr(delete_module, "_discard_draft", overtaken)
    response = await delete(curated, editor.headers, record_id)

    assert outcome(response) == (409, "LAE-CRDT-007")
    after = await stored(db_engine, record_id)
    assert after.record is not None and after.draft is not None
    assert (after.record.status, after.record.version) == (RecordStatus.ACTIVE, 1)
    assert after.draft.draft_epoch == after.record.draft_epoch
    assert await updates_of(db_engine, record_id) == 1  # the edit made since is still there
    assert await network.rooms.get(record_id) is not None  # nobody was disconnected


async def test_a_never_published_record_reopened_meanwhile_is_not_deleted(
    curated: Curated, network: Network, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await new_draft(curated.served, editor, "Person", person())
    close = CrdtWsClient.close

    async def close_then_reopen(self: CrdtWsClient, *args: Any, **kwargs: Any) -> None:
        await close(self, *args, **kwargs)
        await network.rooms.open(record_id)  # somebody reconnects at once

    monkeypatch.setattr(CrdtWsClient, "close", close_then_reopen)
    response = await delete(curated, editor.headers, record_id)

    assert outcome(response) == (409, "LAE-CRDT-007")
    after = await stored(db_engine, record_id)
    assert after.record is not None and after.draft is not None  # only the named draft went
    assert after.record.version == 0


async def test_a_never_published_record_is_kept_while_crdt_ws_is_down(
    curated: Curated, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    record_id, _ = await new_draft(curated.served, editor, "Person", person())
    network.crdt_down = True
    try:
        response = await delete(curated, editor.headers, record_id)
    finally:
        network.crdt_down = False
    assert outcome(response) == (503, "LAE-CRDT-009")
    after = await stored(db_engine, record_id)
    assert after.record is not None and after.draft is not None


async def test_a_collaborator_cannot_delete_a_never_published_record(
    curated: Curated, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    collaborator = await caller(db_engine, "Collaborator")
    record_id, _ = await new_draft(curated.served, editor, "Person", person())
    response = await delete(curated, collaborator.headers, record_id)
    assert outcome(response) == (403, "LAE-AUTH-001")
    assert (await stored(db_engine, record_id)).record is not None


async def test_what_cannot_be_deleted(
    curated: Curated, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    assert outcome(await delete(curated, editor.headers, uuid7())) == (404, "LAE-REC-001")

    record_id, _ = await published(curated, editor)
    assert (await delete(curated, editor.headers, record_id)).status_code == 200
    before = await stored(db_engine, record_id)
    again = await delete(curated, editor.headers, record_id)
    assert outcome(again) == (410, "LAE-REC-002")
    assert (await stored(db_engine, record_id)).counts == before.counts

    target_id, target = await published(curated, editor, "Target")
    merged_id, _ = await published(curated, editor, "Merged")
    async with AsyncSession(db_engine) as session:
        from sqlalchemy import update

        from lae.db.models import Record

        await session.execute(
            update(Record)
            .where(Record.id == merged_id)
            .values(status=RecordStatus.MERGED, merged_into=target_id)
        )
        await session.commit()
    merged = await delete(curated, editor.headers, merged_id)
    assert outcome(merged) == (409, "LAE-REC-009")
    assert merged.json()["params"] == {"merged_into": target}

    live_id, _ = await published(curated, editor, "Live")
    for role in ("Viewer", "Collaborator"):
        who = await caller(db_engine, role)
        assert outcome(await delete(curated, who.headers, live_id)) == (403, "LAE-AUTH-001")
        user = CurrentUser(
            id=who.id,
            display_name=role,
            kind=UserKind.HUMAN,
            roles=frozenset({role}),
            permissions=ROLE_PERMISSIONS[role],
            via="token",
        )
        with pytest.raises(ApiError) as denied:
            await delete_module.delete_record(
                live_id,
                user,
                sessions=curated.app.state.sessionmaker,
                crdt=cast(CrdtWsClient, None),
                qlever=None,
                settings=curated.app.state.settings,
            )
        assert (denied.value.status_code, denied.value.code) == (403, "LAE-AUTH-001")
    anonymous = await curated.client.delete(f"/api/records/{live_id}")
    assert anonymous.status_code == 401
    not_a_number = await delete(curated, editor.headers, live_id, "one")
    assert not_a_number.status_code == 422
    live = await stored(db_engine, live_id)
    assert live.record is not None and live.record.status is RecordStatus.ACTIVE


async def test_a_deleted_record_cannot_be_published_edited_or_reverted(
    curated: Curated, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    record_id, uri = await published(curated, editor)
    epoch = await open_draft(network, record_id)
    room = await network.rooms.get(record_id)
    assert room is not None
    assert (await delete(curated, editor.headers, record_id, epoch)).status_code == 200

    refused = await publish(curated.served, editor, record_id)
    assert outcome(refused) == (409, "LAE-PUB-005")
    with pytest.raises(RecordNotEditableError):
        await network.rooms.open(record_id)
    revert = await curated.client.post(
        f"/api/records/{record_id}/revisions/1/revert", headers=editor.headers, json={}
    )
    assert outcome(revert) == (409, "LAE-CRDT-005")
    after = await stored(db_engine, record_id, uri)
    assert after.record is not None and after.record.version == 2
    assert len(after.revisions) == 2 and after.draft is None


# -- 32: the guide's Verify ---------------------------------------------------------------------


async def test_delete_is_refused_until_the_referrer_is_unlinked(
    curated: Curated,
    network: Network,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    backend: StartQLever | None,
) -> None:
    if backend is not None:
        curated.qlever = (await backend()).client()
    client = curated.qlever
    assert client is not None
    editor = await caller(db_engine)
    target_id, target = await publish_new(curated.served, editor, person("Ada"))
    referrer_id, referrer = await publish_new(
        curated.served, editor, painting("Engine", target), "HumanMadeObject"
    )
    await sync(conn, client)

    refused = await delete(curated, editor.headers, target_id)
    assert outcome(refused) == (409, "LAE-REC-007")
    assert refused.json()["params"] == {"total": 1, "records": [referrer], "vocabularies": []}

    data = await current_data(db_engine, referrer_id)
    del data["produced_by"]
    await publish_content(curated.served, network, editor, referrer_id, data)
    await sync(conn, client)
    response = await delete(curated, editor.headers, target_id)
    assert response.status_code == 200, response.text

    assert await triples_of_record(client, target) > 0
    await sync(conn, client)
    assert await triples_of_record(client, target) == 0

    public = await curated.client.get(f"/id/{target_id}")
    assert outcome(public) == (410, "LAE-REC-002")


async def triples_of_record(client: Any, uri: str) -> int:
    rows = await client.query(
        "SELECT (COUNT(*) AS ?c) WHERE { ?s ?p ?o "
        f'FILTER(?s = <{uri}> || STRSTARTS(STR(?s), "{uri}/node/")) }}'
    )
    count: int = rows[0]["c"]
    return count


__all__ = ["NO_PRIMARY_NAME", "IndexClient", "Served", "new_record_data"]
