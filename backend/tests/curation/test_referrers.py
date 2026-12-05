"""The referrer check, ``lae.curation.referrers.find_referrers`` (contract 2.5 §3.2, tests 8-21).

Records are published through the real stack; the index is the store-backed ``IndexClient``
(``conftest``), fed by the worker's ``process_batch`` (``sync``), except where a test needs the
index to hold something publish cannot produce (node subjects, an alias, a sidecar graph), which
it adds to the store directly. ``check`` runs the check in a transaction that holds the record
``FOR UPDATE``, as the delete does.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any
from uuid import UUID

import asyncpg
import pyoxigraph
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.bootstrap.common import (
    BOOTSTRAP_LOADED_AT,
    BOOTSTRAP_REWRITE_SINCE,
    QLEVER_INDEX_WATERMARK,
    QLEVER_INDEX_WATERMARK_TIME,
    set_sync_state,
)
from lae.curation.referrers import (
    CHECK_ATTEMPTS,
    UNSYNCED_LIMIT,
    ReferrerSet,
    ReferrersUnavailable,
    find_referrers,
    list_referrers,
    record_of_subject,
    unsynced_records,
)
from lae.db.locks import lock_records
from lae.db.models import (
    Enforcement,
    Record,
    RecordStatus,
    Vocabulary,
    VocabularyMode,
    VocabularyTerm,
)
from lae.ids import derived_node_iri
from lae.projection import assign_node_iris
from lae.publish import errors as publish_errors
from lae.rdf import expand_to_ntriples
from lae.settings import Settings
from lae.sync.active import ACTIVE_KEY, ActiveIndex, IndexClients, legacy_index
from lae.sync.events import Mode, build_event_update
from tests.api.conftest import insert_record, new_uri
from tests.curation.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    IndexClient,
    StartQLever,
    backend_fixture,
    check,
    delete,
    outcome,
    qlever_server_fixture,
    sync,
)
from tests.publish.conftest import Caller, new_draft, painting, publish
from tests.sync.conftest import (
    FACTORY_URL,
    RecordingClient,
    clients_of,
    copy_store,
    current_data,
    insert_event,
    person,
    publish_content,
    publish_new,
    set_watermark,
)

pytestmark = pytest.mark.usefixtures("fresh_index")

CARRIED_OUT_BY = "http://www.cidoc-crm.org/cidoc-crm/P14_carried_out_by"
SKOS_RELATED = "http://www.w3.org/2004/02/skos/core#related"
REFERENCE_PATH = "/produced_by/carried_out_by/0"
"""Where ``painting(title, uri)`` refers to ``uri``."""


async def published_person(curated: Curated, who: Caller, name: str = "Ada") -> tuple[UUID, str]:
    return await publish_new(curated.served, who, person(name))


async def published_referrer(curated: Curated, who: Caller, target: str) -> tuple[UUID, str]:
    """A published ``HumanMadeObject`` whose Production was carried out by ``target``."""
    return await publish_new(curated.served, who, painting("Engine", target), "HumanMadeObject")


def triple(subject: str, predicate: str, obj: str) -> pyoxigraph.Quad:
    return pyoxigraph.Quad(
        pyoxigraph.NamedNode(subject), pyoxigraph.NamedNode(predicate), pyoxigraph.NamedNode(obj)
    )


async def set_status(engine: AsyncEngine, record_id: UUID, status: RecordStatus) -> None:
    async with AsyncSession(engine) as session:
        merged_into = uuid7() if status is RecordStatus.MERGED else None
        await session.execute(
            update(Record)
            .where(Record.id == record_id)
            .values(status=status, merged_into=merged_into)
        )
        await session.commit()


async def dead_letter(conn: asyncpg.Connection, event_id: int) -> None:
    """Make an event a dead letter, as five failed attempts would."""
    await conn.execute(
        "UPDATE outbox_events SET status = 'failed', attempts = 5 WHERE id = $1", event_id
    )


async def last_event(conn: asyncpg.Connection, record_id: UUID) -> int:
    event_id: int = await conn.fetchval(
        "SELECT max(id) FROM outbox_events WHERE record_id = $1", record_id
    )
    return event_id


# -- 8-11: index part, PostgreSQL part, dead letters --------------------------------------------


async def test_a_published_reference_blocks_through_the_index(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    _, referrer = await published_referrer(curated, editor, target)
    await sync(conn, index)

    found = await check(db_engine, target_id, index)

    assert (found.total, found.records, found.vocabularies) == (1, (referrer,), ())
    assert found.blocking
    assert index.queries, "the index was asked"
    unsynced, _ = await unsynced_records_now(db_engine)
    assert unsynced == frozenset()  # judged by the index alone


async def unsynced_records_now(engine: AsyncEngine) -> tuple[frozenset[UUID], Any]:
    async with AsyncSession(engine) as session:
        return await unsynced_records(session)


async def test_a_reference_not_yet_in_the_index_blocks_through_postgres(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    target_id, target = await published_person(curated, editor)
    referrer_id, referrer = await published_referrer(curated, editor, target)
    assert isinstance(curated.qlever, IndexClient) and len(curated.qlever.store) == 0

    found = await check(db_engine, target_id, curated.qlever)

    assert (found.total, found.records) == (1, (referrer,))
    unsynced, _ = await unsynced_records_now(db_engine)
    assert referrer_id in unsynced


async def test_a_removed_reference_still_in_the_index_does_not_block(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    referrer_id, _ = await published_referrer(curated, editor, target)
    await sync(conn, index)
    data = await current_data(db_engine, referrer_id)
    del data["produced_by"]
    await publish_content(curated.served, network, editor, referrer_id, data)  # v2: pending

    assert len(list(index.store.quads_for_pattern(None, None, pyoxigraph.NamedNode(target)))) == 1
    found = await check(db_engine, target_id, index)

    assert (found.total, found.records, found.blocking) == (0, (), False)


@pytest.mark.parametrize("still_refers", [True, False], ids=["refers", "no-longer-refers"])
async def test_a_referrer_behind_a_dead_letter_is_judged_by_postgres(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    still_refers: bool,
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    referrer_id, referrer = await published_referrer(curated, editor, target)
    await sync(conn, index)  # the index has v1, which refers to the target
    data = await current_data(db_engine, referrer_id)
    if still_refers:
        data["identified_by"][0]["content"] = "Engine, renamed"
    else:
        del data["produced_by"]
    await publish_content(curated.served, network, editor, referrer_id, data)
    dead = await last_event(conn, referrer_id)
    await conn.execute(
        "UPDATE outbox_events SET status = 'failed', attempts = 5 WHERE id = $1", dead
    )
    await set_watermark(conn, dead)  # outside S only if dead letters were trusted

    unsynced, _ = await unsynced_records_now(db_engine)
    assert referrer_id in unsynced
    found = await check(db_engine, target_id, index)

    expected = (1, (referrer,)) if still_refers else (0, ())
    assert (found.total, found.records) == expected


@pytest.mark.parametrize("refers", [True, False], ids=["v3-refers", "v3-does-not"])
async def test_a_dead_letter_followed_by_a_done_event_leaves_the_unsynced_set(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    refers: bool,
) -> None:
    """Contract test 11, second half: the ``done`` event replaced the record's triples."""
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    referrer_id, referrer = await published_referrer(curated, editor, target)
    await sync(conn, index)
    data = await current_data(db_engine, referrer_id)
    data["identified_by"][0]["content"] = "Engine v2"
    await publish_content(curated.served, network, editor, referrer_id, data)
    dead = await last_event(conn, referrer_id)
    await conn.execute(
        "UPDATE outbox_events SET status = 'failed', attempts = 5 WHERE id = $1", dead
    )
    data = await current_data(db_engine, referrer_id)
    if not refers:
        del data["produced_by"]
    await publish_content(curated.served, network, editor, referrer_id, data)
    await sync(conn, index)  # v3 is applied as a REPLACE

    unsynced, _ = await unsynced_records_now(db_engine)
    assert referrer_id not in unsynced
    found = await check(db_engine, target_id, index)

    assert (found.total, found.records) == ((1, (referrer,)) if refers else (0, ()))


# -- 12-15: what counts as one referrer ---------------------------------------------------------


async def test_nodes_and_derived_nodes_count_as_their_record_once(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    _, referrer = await published_referrer(curated, editor, target)  # from a Production node
    await sync(conn, index)
    # A second embedded node of the referrer, and a derived node (ADR-0021) equivalent to it.
    index.store.add(triple(f"{referrer}/node/{uuid7()}", CARRIED_OUT_BY, target))
    index.store.add(
        triple(derived_node_iri(referrer, target), "https://linked.art/ns/terms/equivalent", target)
    )
    subjects = {
        quad.subject.value
        for quad in index.store.quads_for_pattern(None, None, pyoxigraph.NamedNode(target))
    }
    assert len(subjects) == 3 and {record_of_subject(s) for s in subjects} == {referrer}

    found = await check(db_engine, target_id, index)

    assert (found.total, found.records) == (1, (referrer,))


def test_record_of_subject_cuts_before_the_first_node_segment() -> None:
    record = "https://data.test/id/abc"
    assert record_of_subject(record) == record
    assert record_of_subject(f"{record}/node/1") == record
    assert record_of_subject(f"{record}/node/1/node/2") == record


async def test_references_from_the_record_itself_do_not_block(
    curated: Curated, editor: Caller, network: Any, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await publish_new(curated.served, editor, person("Workshop"), "Group")
    data = await current_data(db_engine, target_id)
    data["member_of"] = [{"id": target, "type": "Group"}]
    await publish_content(curated.served, network, editor, target_id, data)
    await sync(conn, index)
    # Pending again, so the PostgreSQL part sees the self-reference too.
    data["identified_by"][0]["content"] = "Workshop, again"
    await publish_content(curated.served, network, editor, target_id, data)
    index.store.add(triple(f"{target}/node/{uuid7()}", CARRIED_OUT_BY, target))
    assert len(list(index.store.quads_for_pattern(None, None, pyoxigraph.NamedNode(target)))) == 2
    unsynced, _ = await unsynced_records_now(db_engine)
    assert target_id in unsynced

    found = await check(db_engine, target_id, index)

    assert (found.total, found.records, found.blocking) == (0, (), False)


async def test_references_from_the_record_itself_in_the_index_do_not_block(
    curated: Curated, editor: Caller, network: Any, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    """The record is synced (outside ``S``): only the index part's own exclusion of the record
    keeps its self-references from counting (in the test above ``S`` excludes it as well)."""
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await publish_new(curated.served, editor, person("Workshop"), "Group")
    data = await current_data(db_engine, target_id)
    data["member_of"] = [{"id": target, "type": "Group"}]
    await publish_content(curated.served, network, editor, target_id, data)
    await sync(conn, index)
    index.store.add(triple(f"{target}/node/{uuid7()}", CARRIED_OUT_BY, target))
    assert len(list(index.store.quads_for_pattern(None, None, pyoxigraph.NamedNode(target)))) == 2
    unsynced, _ = await unsynced_records_now(db_engine)
    assert unsynced == frozenset()

    found = await check(db_engine, target_id, index)

    assert (found.total, found.records, found.blocking) == (0, (), False)


@pytest.mark.parametrize("still_refers", [True, False], ids=["refers", "no-longer-refers"])
async def test_a_done_event_above_the_watermark_is_judged_by_postgres(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    still_refers: bool,
) -> None:
    """An index restored from an older snapshot, its watermark lowered with it: the events above
    the watermark are ``done`` but this index does not hold them (the worker's catch-up has not
    replayed them yet). Their records are in ``S`` by the ``id > W`` half of step S2 alone."""
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    if still_refers:
        # The snapshot is older than the referrer: the index has nothing of it.
        await sync(conn, index)
        snapshot, mark = copy_store(index.store), await watermark_now(conn)
        referrer_id, referrer = await published_referrer(curated, editor, target)
    else:
        # The snapshot has the referrer's version 1, which refers; version 2 does not.
        referrer_id, referrer = await published_referrer(curated, editor, target)
        await sync(conn, index)
        snapshot, mark = copy_store(index.store), await watermark_now(conn)
        data = await current_data(db_engine, referrer_id)
        del data["produced_by"]
        await publish_content(curated.served, network, editor, referrer_id, data)
    await sync(conn, index)  # every event done
    assert await conn.fetchval("SELECT count(*) FROM outbox_events WHERE status <> 'done'") == 0
    index.answering = snapshot  # the restored index
    await set_watermark(conn, mark)
    in_snapshot = list(snapshot.quads_for_pattern(None, None, pyoxigraph.NamedNode(target)))
    assert len(in_snapshot) == (0 if still_refers else 1)

    unsynced, _ = await unsynced_records_now(db_engine)
    assert unsynced == {referrer_id}
    found = await check(db_engine, target_id, index)

    assert (found.total, found.records) == ((1, (referrer,)) if still_refers else (0, ()))


async def watermark_now(conn: asyncpg.Connection) -> int:
    watermark: int = await conn.fetchval(
        "SELECT value::text::bigint FROM sync_state WHERE key = $1", QLEVER_INDEX_WATERMARK
    )
    return watermark


@pytest.mark.parametrize("status", [RecordStatus.DELETED, RecordStatus.MERGED])
@pytest.mark.parametrize("applied", [False, True], ids=["pending", "done"])
async def test_a_deleted_or_merged_referrer_does_not_block(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    status: RecordStatus,
    applied: bool,
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    referrer_id, _ = await published_referrer(curated, editor, target)
    await sync(conn, index)
    if status is RecordStatus.DELETED:
        assert (await delete(curated, editor.headers, referrer_id)).status_code == 200
    else:  # merge arrives in Step 2.6: its status and its retracting event, written by hand
        await set_status(db_engine, referrer_id, status)
        await insert_event(conn, referrer_id, "delete", 1, None)
    if applied:
        await sync(conn, index)
        assert not list(index.store.quads_for_pattern(None, None, pyoxigraph.NamedNode(target)))
    else:
        assert list(index.store.quads_for_pattern(None, None, pyoxigraph.NamedNode(target)))

    found = await check(db_engine, target_id, index)

    assert (found.total, found.blocking) == (0, False)


@pytest.mark.parametrize("synced", [True, False], ids=["index", "postgres"])
async def test_a_reference_to_an_alias_blocks(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    synced: bool,
) -> None:
    """The referrer names the record by an alias (a bulk load's source URI, ADR-0030)."""
    from tests.publish.conftest import add_alias

    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    alias = f"https://museum.example.org/person/{uuid7()}"
    await add_alias(db_engine, alias, target_id)
    referrer_id, referrer = await published_referrer(curated, editor, alias)
    # Publish resolved the alias; data written in some other way can still name it.
    async with AsyncSession(db_engine) as session:
        record = await session.get(Record, referrer_id)
        assert record is not None
        data = json.loads(json.dumps(record.data))
        data["produced_by"]["carried_out_by"][0]["id"] = alias
        record.data = data
        await session.commit()
    if synced:
        await sync(conn, index)
        # The index holds the referrer as it was written: naming the alias, not the URI.
        for quad in list(index.store.quads_for_pattern(None, None, None)):
            if quad.subject.value.startswith(referrer) and quad.object.value == target:
                index.store.remove(quad)
                index.store.add(
                    pyoxigraph.Quad(quad.subject, quad.predicate, pyoxigraph.NamedNode(alias))
                )
        assert not list(index.store.quads_for_pattern(None, None, pyoxigraph.NamedNode(target)))

    found = await check(db_engine, target_id, index)

    assert (found.total, found.records) == (1, (referrer,))


# -- 16-17: Value Sets and sidecars -------------------------------------------------------------


@pytest.mark.parametrize("listed_in", ["terms", "rule"])
async def test_a_value_set_that_lists_the_record_blocks(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, listed_in: str
) -> None:
    target_id, target = await published_person(curated, editor)
    vocabulary_id = f"test-{uuid7()}"
    async with AsyncSession(db_engine) as session:
        session.add(
            Vocabulary(
                id=vocabulary_id,
                label={"en": "Test"},
                mode=VocabularyMode.ENUMERATED if listed_in == "terms" else VocabularyMode.RULE,
                rule=None if listed_in == "terms" else {"broader_roots": [target], "classes": []},
                enforcement=Enforcement.ADVISORY,
            )
        )
        await session.flush()
        if listed_in == "terms":
            session.add(VocabularyTerm(vocabulary_id=vocabulary_id, uri=target, position=0))
        await session.commit()
    try:
        found = await check(db_engine, target_id, curated.qlever)
        assert (found.total, found.vocabularies, found.blocking) == (0, (vocabulary_id,), True)
        response = await delete(curated, editor.headers, target_id)
        assert outcome(response) == (409, "LAE-REC-007")
        assert response.json()["params"] == {
            "total": 0,
            "records": [],
            "vocabularies": [vocabulary_id],
        }
    finally:
        async with AsyncSession(db_engine) as session:
            await session.delete(await session.get(Vocabulary, vocabulary_id))
            await session.commit()


async def test_a_sidecar_triple_does_not_block(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    backend: StartQLever | None,
) -> None:
    """(QLever) A sidecar graph (AAT, …) never blocks: nobody can unlink a sidecar. A referrer
    in the default graph, through a node, still counts once: the query of step S4 runs."""
    if backend is not None:
        curated.qlever = (await backend()).client()
    client = curated.qlever
    assert client is not None
    target_id, target = await published_person(curated, editor)
    await sync(conn, client)
    await client.update(
        "INSERT DATA { GRAPH <https://lae.test/sidecar/aat> { "
        f"<http://vocab.getty.edu/aat/300000000> <{SKOS_RELATED}> <{target}> }} }}"
    )

    alone = await check(db_engine, target_id, client)
    assert (alone.total, alone.blocking) == (0, False)

    _, referrer = await published_referrer(curated, editor, target)
    await sync(conn, client)
    await client.update(
        f"INSERT DATA {{ <{referrer}/node/{uuid7()}> <{CARRIED_OUT_BY}> <{target}> }}"
    )
    found = await check(db_engine, target_id, client)
    assert (found.total, found.records) == (1, (referrer,))


# -- 18-20: refusing, swaps, and the order of S and the query -----------------------------------


async def _bootstrap_rewrite_since(conn: asyncpg.Connection) -> None:
    await set_sync_state(conn, {BOOTSTRAP_REWRITE_SINCE: "2026-11-30T10:00:00+00:00"})


async def _loaded_after_snapshot(conn: asyncpg.Connection) -> None:
    await set_sync_state(
        conn,
        {
            BOOTSTRAP_LOADED_AT: "2026-11-30T10:00:00+00:00",
            QLEVER_INDEX_WATERMARK_TIME: "2026-11-30T09:00:00+00:00",
        },
    )


async def _loaded_without_snapshot_time(conn: asyncpg.Connection) -> None:
    await set_sync_state(conn, {BOOTSTRAP_LOADED_AT: "2026-11-30T10:00:00+00:00"})


async def _backlog(conn: asyncpg.Connection) -> None:
    await conn.execute(
        "INSERT INTO outbox_events (kind, record_id, from_version, to_version, payload) "
        "SELECT 'publish', gen_random_uuid(), NULL, 1, '{}'::jsonb "
        "FROM generate_series(1, $1)",
        UNSYNCED_LIMIT + 1,
    )


SETUPS = {
    "qlever_not_configured": None,
    "qlever_unavailable": None,
    "index_behind_load:rewrite": _bootstrap_rewrite_since,
    "index_behind_load:later": _loaded_after_snapshot,
    "index_behind_load:no-time": _loaded_without_snapshot_time,
    "sync_backlog": _backlog,
}


@pytest.mark.parametrize("case", list(SETUPS))
async def test_the_check_refuses_when_it_cannot_look(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection, case: str
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    reason = case.partition(":")[0]
    target_id, _ = await published_person(curated, editor)
    await sync(conn, index)
    client: Any = index
    if reason == "qlever_not_configured":
        client = None
    elif reason == "qlever_unavailable":
        index.failing = True
    setup = SETUPS[case]
    if setup is not None:
        await setup(conn)
    before = await conn.fetchrow(
        "SELECT status::text, version, draft_epoch FROM records WHERE id = $1", target_id
    )
    events = await conn.fetchval("SELECT count(*) FROM outbox_events")

    with pytest.raises(ReferrersUnavailable) as refused:
        await check(db_engine, target_id, client)
    assert refused.value.reason == reason

    curated.qlever = client
    response = await delete(curated, editor.headers, target_id)
    assert outcome(response) == (503, "LAE-REC-008")
    assert response.json()["params"] == {"reason": reason}
    after = await conn.fetchrow(
        "SELECT status::text, version, draft_epoch FROM records WHERE id = $1", target_id
    )
    assert tuple(after) == tuple(before) == ("active", 1, 1)
    assert await conn.fetchval("SELECT count(*) FROM outbox_events") == events


class _OddCount(IndexClient):
    """An endpoint that answers 200 but not with a count (another service, a cut-off body)."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        super().__init__()
        self.rows = rows

    def answer(self, sparql: str) -> list[dict[str, Any]]:
        return self.rows if "COUNT" in sparql else []


@pytest.mark.parametrize(
    "rows",
    [[], [{}], [{"n": None}], [{"n": "1"}], [{"n": True}], [{"n": -1}], [{"n": 0}, {"n": 0}]],
    ids=["no-row", "no-n", "unbound", "string", "boolean", "negative", "two-rows"],
)
async def test_a_count_that_is_not_one_integer_is_never_read_as_no_referrer(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    rows: list[dict[str, Any]],
) -> None:
    """Contract §3.2 property 5: the check never answers "not referenced" without having looked.
    The referrer is synced, so only the index knows it; an index answer that is not a count
    refuses the delete instead of counting as zero."""
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    await published_referrer(curated, editor, target)
    await sync(conn, index)

    with pytest.raises(ReferrersUnavailable) as refused:
        await check(db_engine, target_id, _OddCount(rows))
    assert refused.value.reason == "qlever_unavailable"

    curated.qlever = _OddCount(rows)
    response = await delete(curated, editor.headers, target_id)
    assert outcome(response) == (503, "LAE-REC-008")
    assert await conn.fetchval("SELECT status::text FROM records WHERE id = $1", target_id) == (
        "active"
    )


async def set_generation(conn: asyncpg.Connection, generation: int, url: str) -> None:
    """``qlever_active`` as a swap or rollback writes it (generation ``generation`` at ``url``)."""
    index = dataclasses.replace(
        legacy_index(Settings(qlever_url=url)), generation=generation, url=url, update_url=url
    )
    await conn.execute(
        "INSERT INTO sync_state (key, value) VALUES ($1, $2::jsonb) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        ACTIVE_KEY,
        json.dumps(index.as_json()),
    )


@pytest.mark.parametrize("change", ["watermark", "generation"])
@pytest.mark.parametrize("swaps", ["once", "always"])
async def test_an_index_swapped_during_the_check_is_noticed(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    swaps: str,
    change: str,
) -> None:
    """A lower watermark (2.5), or another generation of the active index with the watermark
    and its time unchanged (Step 2.18 §2.6, contract test 55)."""
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    _, referrer = await published_referrer(curated, editor, target)
    await sync(conn, index)
    watermark = await conn.fetchval(
        "SELECT value::text::bigint FROM sync_state WHERE key = $1", QLEVER_INDEX_WATERMARK
    )
    lowered = 0

    async def swap(_: IndexClient, sparql: str) -> None:
        nonlocal lowered
        if "COUNT" in sparql and (swaps == "always" or lowered == 0):
            lowered += 1
            if change == "watermark":  # a restored index: its watermark is lower than before
                await set_watermark(conn, watermark - lowered)
            else:  # a swap (or a rollback to the same URL): only the generation moves
                await set_generation(conn, lowered, FACTORY_URL)

    index.before_query = swap
    if swaps == "once":
        found = await check(db_engine, target_id, index)
        assert (found.total, found.records) == (1, (referrer,))
        assert lowered == 1
        assert sum("COUNT" in query for query in index.queries) == 2  # the check ran twice
    else:
        with pytest.raises(ReferrersUnavailable) as refused:
            await check(db_engine, target_id, index)
        assert refused.value.reason == "index_changed"
        assert lowered == CHECK_ATTEMPTS


BLUE_URL = "http://qlever.invalid:7101"
GREEN_URL = "http://qlever.invalid:7102"


async def test_the_index_query_goes_to_the_index_the_mark_names(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    """Step 2.18 contract test 54: a swap between S2 and S4. The first run's S4 asks the index
    of the generation S2 read (blue, which lacks the referrer), S5 notices the new generation,
    and the second run asks green (which has it). A check whose S4 asked the index of
    ``LAE_QLEVER_URL`` (or any client not bound to S2's mark) would miss the referrer."""
    green = curated.qlever
    assert isinstance(green, IndexClient)
    target_id, target = await published_person(curated, editor)
    _, referrer = await published_referrer(curated, editor, target)
    await sync(conn, green)  # green holds both; blue (the legacy index) holds nothing
    blue = IndexClient()
    swapped = False

    async def swap_during_s4(_: IndexClient, sparql: str) -> None:
        nonlocal swapped
        if not swapped:
            swapped = True
            await set_generation(conn, 1, GREEN_URL)

    blue.before_query = swap_during_s4

    def make(index: ActiveIndex) -> IndexClient:
        return {0: blue, 1: green}[index.generation]

    clients = IndexClients(Settings(qlever_url=BLUE_URL), make=make)
    async with AsyncSession(db_engine) as session, session.begin():
        records, _ = await lock_records(session, update={target_id})
        found = await find_referrers(session, records[target_id], clients)
    assert (found.total, found.records) == (1, (referrer,))
    assert swapped and len(blue.queries) >= 1  # the first run's S4 asked blue
    assert any(target in query for query in green.queries)  # the second run asked green


async def test_a_changed_watermark_time_is_a_swap(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, _ = await published_person(curated, editor)
    await sync(conn, index)
    times = iter(f"2026-11-30T1{n}:00:00+00:00" for n in range(10))

    async def rebuilt(_: IndexClient, sparql: str) -> None:
        if "COUNT" in sparql:
            await set_sync_state(conn, {QLEVER_INDEX_WATERMARK_TIME: next(times)})

    index.before_query = rebuilt
    with pytest.raises(ReferrersUnavailable) as refused:
        await check(db_engine, target_id, index)
    assert refused.value.reason == "index_changed"


async def test_a_higher_watermark_during_the_check_is_progress(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, _ = await published_person(curated, editor)
    await sync(conn, index)
    watermark = await conn.fetchval(
        "SELECT value::text::bigint FROM sync_state WHERE key = $1", QLEVER_INDEX_WATERMARK
    )

    async def progress(_: IndexClient, sparql: str) -> None:
        if "COUNT" in sparql:
            await set_watermark(conn, watermark + 1)

    index.before_query = progress
    found = await check(db_engine, target_id, index)
    assert not found.blocking
    assert sum("COUNT" in query for query in index.queries) == 1


async def test_the_unsynced_set_is_read_before_the_index_is_asked(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    """The worker overtakes the check: inside the first query it applies the referrer's event
    and marks it done with the watermark, but the query answers from the index as it was."""
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    await sync(conn, index)
    referrer_id, referrer = await published_referrer(curated, editor, target)

    async def overtake(client: IndexClient, _: str) -> None:
        if client.answering is None:
            client.answering = copy_store(client.store)  # the index as the query found it
            await sync(conn, RecordingClient(client.store))

    index.before_query = overtake
    found = await check(db_engine, target_id, index)

    assert (found.total, found.records) == (1, (referrer,))
    # By the end the referrer is synced and in the index: read after the query, S would miss it.
    unsynced, _ = await unsynced_records_now(db_engine)
    assert referrer_id not in unsynced
    assert list(index.store.quads_for_pattern(None, None, pyoxigraph.NamedNode(target)))


# -- 21: drafts --------------------------------------------------------------------------------


async def test_drafts_do_not_block_and_fail_with_rule_004_afterwards(
    curated: Curated, editor: Caller, conn: asyncpg.Connection
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    await sync(conn, index)
    draft_id, _ = await new_draft(
        curated.served, editor, "HumanMadeObject", painting("Draft", target)
    )

    response = await delete(curated, editor.headers, target_id)
    assert response.status_code == 200, response.text

    validated = await curated.client.post(
        f"/api/records/{draft_id}/draft/validate", headers=editor.headers
    )
    assert validated.status_code == 200, validated.text
    rule_004 = [item for item in validated.json()["items"] if item["code"] == "LAE-RULE-004"]
    assert [(item["path"], item["params"]) for item in rule_004] == [
        (REFERENCE_PATH, {"uri": target})
    ]
    refused = await publish(curated.served, editor, draft_id)
    assert outcome(refused) == (422, publish_errors.VALIDATION_FAILED)
    codes = [item["code"] for item in refused.json()["params"]["records"][str(draft_id)]]
    assert "LAE-RULE-004" in codes


# -- Step 2.6: list_referrers (contract 2.6 §2.3, test 31) --------------------------------------


async def listed(engine: AsyncEngine, record_id: UUID, client: Any, limit: int) -> ReferrerSet:
    """``list_referrers`` in a transaction that holds the record ``FOR UPDATE`` (rolled back)."""
    async with AsyncSession(engine) as session, session.begin():
        records, _ = await lock_records(session, update={record_id})
        return await list_referrers(session, records[record_id], clients_of(client), limit=limit)


def loaded_referrer(uri: str, target: str) -> dict[str, Any]:
    return assign_node_iris(
        {
            "@context": "https://linked.art/ns/v1/linked-art.json",
            "id": uri,
            "type": "HumanMadeObject",
            "_label": "Loaded",
            "produced_by": {
                "type": "Production",
                "carried_out_by": [{"id": target, "type": "Person"}],
            },
        },
        uri,
    )


async def test_list_referrers_is_complete(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    await sync(conn, index)
    synced: set[UUID] = set()
    unsynced: set[UUID] = set()
    for half in (synced, unsynced):
        for _ in range(30):
            data = loaded_referrer(new_uri(), target)
            record = await insert_record(db_engine, data)
            half.add(record.id)
            if half is synced:  # in the index, as a build would have put it
                lines = frozenset(expand_to_ntriples(data, 1, record_uri=data["id"]))
                await index.update(
                    build_event_update(
                        Mode.INSERT, old_lines=frozenset(), new_lines=lines, retract_subjects=()
                    )
                )
            else:  # an event above the watermark: judged by PostgreSQL
                await insert_event(conn, record.id, "publish", None, 1)
    everyone = synced | unsynced

    found = await listed(db_engine, target_id, index, 1000)
    assert found.records == frozenset(everyone)
    assert len(found.uris) == 60 and list(found.uris) == sorted(found.uris)
    assert (found.vocabularies, found.exceeded) == ((), False)
    assert not (await listed(db_engine, target_id, index, 60)).exceeded
    assert (await listed(db_engine, target_id, index, 59)).exceeded
    counted = await check(db_engine, target_id, index)
    assert counted.total == 60 and counted.vocabularies == found.vocabularies

    # A URI in the index without an active row is dropped (and logged).
    gone = sorted(synced)[0]
    await set_status(db_engine, gone, RecordStatus.DELETED)
    found = await listed(db_engine, target_id, index, 1000)
    assert found.records == frozenset(everyone - {gone})
    # ...but a listing that fills its LIMIT is "exceeded", whatever was dropped.
    assert (await listed(db_engine, target_id, index, 30)).exceeded


async def test_a_listing_that_fills_its_limit_is_exceeded_whatever_was_dropped(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    """Review of PR #192 (ADR-0045 point 8): the index lists ``limit + 1`` referring URIs, one
    of them without an active row. The mapped set has only ``limit`` records, but more may lie
    past the ``LIMIT``: the answer must be ``exceeded``, never "these are all"."""
    index = curated.qlever
    assert isinstance(index, IndexClient)
    target_id, target = await published_person(curated, editor)
    await sync(conn, index)
    loaded: list[UUID] = []
    for _ in range(3):  # all three in the index, none unsynced
        data = loaded_referrer(new_uri(), target)
        loaded.append((await insert_record(db_engine, data)).id)
        lines = frozenset(expand_to_ntriples(data, 1, record_uri=data["id"]))
        await index.update(
            build_event_update(
                Mode.INSERT, old_lines=frozenset(), new_lines=lines, retract_subjects=()
            )
        )
    await set_status(db_engine, loaded[0], RecordStatus.DELETED)

    full = await listed(db_engine, target_id, index, 2)  # LIMIT 3 returns 3 URIs, 2 active
    assert full.exceeded and len(full.records) <= 2
    exact = await listed(db_engine, target_id, index, 3)  # LIMIT 4 returns 3: complete
    assert (exact.records, exact.exceeded) == (frozenset(loaded[1:]), False)


async def test_list_referrers_names_the_same_value_sets_and_refuses_alike(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    target_id, target = await published_person(curated, editor)
    vocabulary_id = f"test-{uuid7()}"
    async with AsyncSession(db_engine) as session:
        session.add(
            Vocabulary(
                id=vocabulary_id,
                label={"en": "Test"},
                mode=VocabularyMode.ENUMERATED,
                enforcement=Enforcement.ADVISORY,
            )
        )
        await session.flush()
        session.add(VocabularyTerm(vocabulary_id=vocabulary_id, uri=target, position=0))
        await session.commit()
    try:
        found = await listed(db_engine, target_id, curated.qlever, 10)
        counted = await check(db_engine, target_id, curated.qlever)
        assert found.vocabularies == counted.vocabularies
        assert found.vocabularies == (vocabulary_id,)
        with pytest.raises(ReferrersUnavailable) as refused:
            await listed(db_engine, target_id, None, 10)
        assert refused.value.reason == "qlever_not_configured"
    finally:
        async with AsyncSession(db_engine) as session:
            await session.delete(await session.get(Vocabulary, vocabulary_id))
            await session.commit()
