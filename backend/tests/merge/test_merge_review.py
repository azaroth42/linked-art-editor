"""Cases the independent review of Step 2.6 added (PR #192; contract 2.6 §3.2, §3.4-§3.6).

Each one pins a path the contract's 38 tests left open to a wrong implementation (a mutant of
``lae.curation.merge`` or ``lae.publish.service`` that the other tests did not fail): a target
that itself cites the source, a referrer two merges rewrote, merges into a merged record's
target, a merge undone and made again the other way, a kept draft published after the unmerge,
the re-checks under the locks (Value Set, limit, cited records), the lock-set closure of an
unmerge, the drafts an unmerge discards, and the epoch a tolerated base still requires.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.api.errors import ApiError
from lae.curation import merge as merge_module
from lae.curation.merge import execute_merge, plan_merge
from lae.curation.resolve import merge_ends
from lae.db.models import (
    Enforcement,
    MergeBatch,
    Record,
    RecordStatus,
    RevisionKind,
    Vocabulary,
    VocabularyMode,
    VocabularyTerm,
)
from lae.projection import assign_node_iris, canonical_json, ops
from tests.api.conftest import insert_record, new_uri
from tests.merge.conftest import (
    CONTEXT,
    Curated,
    Park,
    bulk_loaded,
    current_user,
    engine_template,
    fingerprint,
    index_record,
    merge,
    merged,
    outcome,
    published_person,
    published_referrer,
    services,
    sync,
    unmerge,
)
from tests.publish.conftest import (
    NO_PRIMARY_NAME,
    Caller,
    edit,
    new_draft,
    open_draft,
    publish,
    stored,
)
from tests.sync.conftest import Logged, logged, named, publish_new  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("fresh_index")


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


async def group(curated: Curated, who: Caller, name: str, *member_of: str) -> tuple[UUID, str]:
    template: dict[str, Any] = {
        "_label": name,
        "identified_by": [{"type": "Name", "content": name}],
    }
    if member_of:
        template["member_of"] = [{"id": uri, "type": "Group"} for uri in member_of]
    return await publish_new(curated.served, who, template, "Group")


async def data_of(engine: AsyncEngine, record_id: UUID) -> dict[str, Any]:
    record = (await stored(engine, record_id)).record
    assert record is not None
    data: dict[str, Any] = record.data
    return data


async def manifest_of(engine: AsyncEngine, batch_id: str) -> dict[str, Any]:
    async with AsyncSession(engine) as session:
        batch = await session.get(MergeBatch, UUID(batch_id))
        assert batch is not None
        manifest: dict[str, Any] = batch.manifest
        return manifest


async def test_a_target_that_cites_the_source_is_written_once(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    """B refers to A, so the referrer check lists B: B is the target, never also a referrer."""
    a_id, a_uri = await group(curated, editor, "Society")
    b_id, b_uri = await group(curated, editor, "Club", a_uri)
    r_id, _ = await group(curated, editor, "Chapter", a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    before = {rid: canonical_json(await data_of(db_engine, rid)) for rid in (a_id, b_id, r_id)}

    # B's reference to A would become a reference to itself: keep the source's (absent) value.
    response = await merge(curated, editor, a_id, b_id, field_plan={"member_of": "source"})

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["referrers"] == [str(r_id)]
    assert (result["source_version"], result["target_version"]) == (2, 2)
    manifest = await manifest_of(db_engine, result["merge_batch_id"])
    assert [item["record_id"] for item in manifest["referrers"]] == [str(r_id)]
    b = await stored(db_engine, b_id)
    assert b.record is not None and b.record.version == 2
    assert b.revision(2).kind is RevisionKind.MERGE_TARGET
    assert "member_of" not in b.record.data
    assert (await data_of(db_engine, r_id))["member_of"] == [{"id": b_uri, "type": "Group"}]

    done = await unmerge(curated, editor, result["merge_batch_id"])

    assert done.status_code == 200, done.text
    assert done.json()["restored"] == [str(r_id)]
    for rid in (a_id, b_id, r_id):
        assert canonical_json(await data_of(db_engine, rid)) == before[rid]
        record = (await stored(db_engine, rid)).record
        assert record is not None and (record.version, record.status) == (3, RecordStatus.ACTIVE)


async def test_unmerge_restores_a_referrer_that_another_merge_rewrote(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    """Contract §3.5 item 31: another batch's ``merge_referrer`` rewrite of R is not a change;
    R is restored, with its reference to the record merged since resolved to that merge's end."""
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    x_id, x_uri = await published_person(curated, editor, "Charles")
    y_id, y_uri = await published_person(curated, editor, "Dorothea")
    r_id, _ = await published_referrer(curated, editor, a_uri, x_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    first = (await merged(curated, editor, a_id, b_id))["merge_batch_id"]
    second = await merged(curated, editor, x_id, y_id)
    assert second["referrers"] == [str(r_id)]
    makers = (await data_of(db_engine, r_id))["produced_by"]["carried_out_by"]
    assert [m["id"] for m in makers] == [b_uri, y_uri]

    done = await unmerge(curated, editor, first)

    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["restored"], body["left"]) == ([str(r_id)], [])
    assert body["resolved"] == [{"record_id": str(r_id), "uri": x_uri, "now": y_uri}]
    r = await stored(db_engine, r_id)
    assert r.record is not None and r.record.version == 4
    assert r.revision(4).kind is RevisionKind.UNMERGE_REFERRER
    makers = r.record.data["produced_by"]["carried_out_by"]
    assert [m["id"] for m in makers] == [a_uri, y_uri]

    # Undoing the other merge now finds R changed since (the first unmerge rewrote it): left.
    other = await unmerge(curated, editor, second["merge_batch_id"])
    assert other.status_code == 200, other.text
    assert other.json()["left"] == [{"id": str(r_id), "reason": "changed"}]
    makers = (await data_of(db_engine, r_id))["produced_by"]["carried_out_by"]
    assert [m["id"] for m in makers] == [a_uri, y_uri]


async def test_merges_into_a_record_that_is_then_merged(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    """Z → A, then A → B: B keeps both in ``equivalent`` and publishes with them; the batches
    come undone last in, first out, and A gets its own merged-in record back."""
    z_id, z_uri = await published_person(curated, editor, "Zed")
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    into_a = (await merged(curated, editor, z_id, a_id))["merge_batch_id"]
    a_with_z = canonical_json(await data_of(db_engine, a_id))
    into_b = (await merged(curated, editor, a_id, b_id))["merge_batch_id"]

    equivalent = {entry["id"] for entry in (await data_of(db_engine, b_id))["equivalent"]}
    assert equivalent == {z_uri, a_uri}
    async with AsyncSession(db_engine) as session:
        ends = await merge_ends(session, [z_uri, a_uri])
    assert {uri: end.id for uri, end in ends.items()} == {z_uri: b_id, a_uri: b_id}

    await open_draft(network, b_id)
    await edit(network, b_id, editor.id, add_name("Lady Lovelace"))
    published = await publish(curated.served, editor, b_id)
    assert published.status_code == 200, published.text
    equivalent = {entry["id"] for entry in (await data_of(db_engine, b_id))["equivalent"]}
    assert equivalent == {z_uri, a_uri}  # kept, not resolved to B itself

    # A draft that cites Z publishes a reference to the end of the chain.
    citing, _ = await new_draft(
        curated.served, editor, "HumanMadeObject", engine_template("Engine", z_uri)
    )
    assert (await publish(curated.served, editor, citing, NO_PRIMARY_NAME)).status_code == 200
    makers = (await data_of(db_engine, citing))["produced_by"]["carried_out_by"]
    assert makers == [{"id": b_uri, "type": "Person"}]

    # Z → A cannot be undone while A is merged.
    refused = await unmerge(curated, editor, into_a)
    assert outcome(refused) == (409, "LAE-MERGE-013")
    assert refused.json()["params"]["id"] == str(a_id)

    done = await unmerge(curated, editor, into_b, discard=True)
    assert done.status_code == 200, done.text
    assert canonical_json(await data_of(db_engine, a_id)) == a_with_z  # Z kept in A's equivalent
    async with AsyncSession(db_engine) as session:
        ends = await merge_ends(session, [z_uri, a_uri])
    assert {uri: end.id for uri, end in ends.items()} == {z_uri: a_id}

    last = await unmerge(curated, editor, into_a)
    assert last.status_code == 200, last.text
    for rid in (z_id, a_id, b_id):
        record = (await stored(db_engine, rid)).record
        assert record is not None
        assert (record.status, record.merged_into) == (RecordStatus.ACTIVE, None)


async def test_a_merge_undone_and_made_the_other_way(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    """A → B, undone, then B → A: no chain is left behind, references resolve to A, and each
    record redirects one way only."""
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    r_id, _ = await published_referrer(curated, editor, a_uri, b_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    first = (await merged(curated, editor, a_id, b_id))["merge_batch_id"]
    assert (await unmerge(curated, editor, first)).status_code == 200
    await sync(conn, curated.qlever)  # type: ignore[arg-type]

    second = await merged(curated, editor, b_id, a_id)

    assert second["referrers"] == [str(r_id)]
    a = (await stored(db_engine, a_id)).record
    b = (await stored(db_engine, b_id)).record
    assert a is not None and b is not None
    assert (a.status, a.merged_into) == (RecordStatus.ACTIVE, None)
    assert (b.status, b.merged_into) == (RecordStatus.MERGED, a_id)
    async with AsyncSession(db_engine) as session:
        ends = await merge_ends(session, [a_uri, b_uri])
    assert {uri: end.id for uri, end in ends.items()} == {b_uri: a_id}
    makers = (await data_of(db_engine, r_id))["produced_by"]["carried_out_by"]
    assert [m["id"] for m in makers] == [a_uri, a_uri]
    moved = await curated.client.get(f"/id/{b_id}", follow_redirects=False)
    assert moved.status_code == 301 and moved.headers["location"] == a_uri
    assert (await curated.client.get(f"/id/{a_id}", follow_redirects=False)).status_code == 200

    citing, _ = await new_draft(
        curated.served, editor, "HumanMadeObject", engine_template("Engine", b_uri)
    )
    assert (await publish(curated.served, editor, citing, NO_PRIMARY_NAME)).status_code == 200
    makers = (await data_of(db_engine, citing))["produced_by"]["carried_out_by"]
    assert makers == [{"id": a_uri, "type": "Person"}]

    # The first batch stays undone; the second comes undone on its own.
    assert outcome(await unmerge(curated, editor, first)) == (409, "LAE-MERGE-011")
    done = await unmerge(curated, editor, second["merge_batch_id"])
    assert done.status_code == 200, done.text
    makers = (await data_of(db_engine, r_id))["produced_by"]["carried_out_by"]
    assert [m["id"] for m in makers] == [a_uri, b_uri]


async def test_a_kept_draft_publishes_after_the_unmerge(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    """R's draft with edits is kept by the merge and left by the unmerge (``edited_draft``); it
    still publishes (its base is behind by the ``merge_referrer`` version only), with its edit,
    citing A again, which is active again."""
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    r_id, _ = await published_referrer(curated, editor, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    await open_draft(network, r_id)
    await edit(network, r_id, editor.id, add_name("Edited"))
    result = await merged(curated, editor, a_id, b_id)
    assert result["kept_drafts"] == [str(r_id)]

    done = await unmerge(curated, editor, result["merge_batch_id"])

    assert done.status_code == 200, done.text
    assert done.json()["left"] == [{"id": str(r_id), "reason": "edited_draft"}]
    left = await stored(db_engine, r_id)
    assert left.record is not None and left.draft is not None
    assert (left.record.version, left.draft.base_version) == (2, 1)
    makers = left.record.data["produced_by"]["carried_out_by"]
    assert [m["id"] for m in makers] == [b_uri]  # left pointing at B

    response = await publish(curated.served, editor, r_id, NO_PRIMARY_NAME)

    assert response.status_code == 200, response.text
    after = await stored(db_engine, r_id)
    assert after.record is not None and after.record.version == 3
    assert [after.revision(n).kind for n in (1, 2, 3)] == [
        RevisionKind.PUBLISH,
        RevisionKind.MERGE_REFERRER,
        RevisionKind.PUBLISH,
    ]
    makers = after.record.data["produced_by"]["carried_out_by"]
    assert [m["id"] for m in makers] == [a_uri]
    assert [n["content"] for n in after.record.data["identified_by"]][-1] == "Edited"


# -- the re-checks under the locks --------------------------------------------------------------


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


async def execute(curated: Curated, who: Caller, plan: Any, **settings: Any) -> Any:
    svc = services(curated)
    return await execute_merge(
        plan,
        current_user(who),
        sessions=svc.sessions,
        crdt=svc.crdt,
        qlever=svc.qlever,
        settings=svc.settings.model_copy(update=settings),
    )


async def test_a_value_set_that_lists_the_source_since_the_plan_refuses(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, db_url: str, conn: asyncpg.Connection
) -> None:
    """§3.2 item 9: the Value Sets are read again under the locks, not only by the plan."""
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    plan = await plan_for(curated, editor, a_id, b_id)
    assert plan.blocking == []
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
        session.add(VocabularyTerm(vocabulary_id=vocabulary_id, uri=a_uri, position=0))
        await session.commit()
    try:
        before = await fingerprint(db_url, (a_id, b_id))
        with pytest.raises(ApiError) as raised:
            await execute(curated, editor, plan)
        assert (raised.value.code, raised.value.params) == (
            "LAE-MERGE-005",
            {"vocabularies": [vocabulary_id]},
        )
        assert await fingerprint(db_url, (a_id, b_id)) == before
    finally:
        async with AsyncSession(db_engine) as session:
            await session.delete(await session.get(Vocabulary, vocabulary_id))
            await session.commit()


async def test_a_referrer_past_the_limit_that_appears_before_the_lock_refuses(
    curated: Curated,
    editor: Caller,
    db_url: str,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§3.2 items 9-10: the limit holds for the set found under the locks."""
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    r1_id, _ = await published_referrer(curated, editor, a_uri, title="One")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    plan = await plan_for(curated, editor, a_id, b_id)
    parked = Park(monkeypatch, merge_module, "list_referrers", after=True)  # the unlocked one
    task = asyncio.create_task(execute(curated, editor, plan, merge_referrer_limit=1))
    try:
        await parked.wait()
        r2_id, _ = await published_referrer(curated, editor, a_uri, title="Two")
        before = await fingerprint(db_url, (a_id, b_id, r1_id, r2_id))
    finally:
        parked.release.set()
    with pytest.raises(ApiError) as raised:
        await asyncio.wait_for(task, 30)
    assert (raised.value.code, raised.value.params) == ("LAE-MERGE-004", {"limit": 1})
    assert await fingerprint(db_url, (a_id, b_id, r1_id, r2_id)) == before


def loaded_member(uri: str, name: str, member_of: str) -> dict[str, Any]:
    return assign_node_iris(
        {
            "@context": CONTEXT,
            "id": uri,
            "type": "Person",
            "_label": name,
            "identified_by": [{"type": "Name", "content": name}],
            "member_of": [{"id": member_of, "type": "Group"}],
        },
        uri,
    )


async def test_a_cited_record_merged_elsewhere_or_created_since_refuses(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, db_url: str, conn: asyncpg.Connection
) -> None:
    """§3.2 item 7: a cited record merged into a record other than the target, and a cited URI
    that got a row after the lock set was computed, both refuse (409 ``LAE-MERGE-006``)."""
    z_id, z_uri = await group(curated, editor, "Society")
    c_id, _ = await group(curated, editor, "Club")
    a_id, _ = await publish_new(
        curated.served,
        editor,
        {
            "_label": "Ada",
            "identified_by": [{"type": "Name", "content": "Ada"}],
            "member_of": [{"id": z_uri, "type": "Group"}],
        },
    )
    b_id, _ = await published_person(curated, editor, "Augusta")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    plan = await plan_for(curated, editor, a_id, b_id)
    assert plan.blocking == []
    async with AsyncSession(db_engine) as session:  # Z merged into C (directly) since the plan
        await session.execute(
            update(Record)
            .where(Record.id == z_id)
            .values(status=RecordStatus.MERGED, merged_into=c_id, version=2)
        )
        await session.commit()
    before = await fingerprint(db_url, (a_id, b_id))
    with pytest.raises(ApiError) as raised:
        await execute(curated, editor, plan)
    assert (raised.value.code, raised.value.params) == (
        "LAE-MERGE-006",
        {"id": str(z_id), "expected_version": None, "version": 2, "status": "merged"},
    )
    assert await fingerprint(db_url, (a_id, b_id)) == before

    # A cited URI without a row when the lock set was computed, with one under the locks.
    outside = new_uri()
    d_uri = new_uri()
    d_id = await bulk_loaded(db_engine, loaded_member(d_uri, "Dorothea", outside))
    e_id, _ = await published_person(curated, editor, "Emma")
    plan = await plan_for(curated, editor, d_id, e_id)
    assert plan.blocking == []
    real = merge_module.lock_records

    async def created_first(session: AsyncSession, **kwargs: Any) -> Any:
        await insert_record(
            db_engine, {"@context": CONTEXT, "id": outside, "type": "Group", "_label": "New"}
        )
        return await real(session, **kwargs)

    before = await fingerprint(db_url, (d_id, e_id))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(merge_module, "lock_records", created_first)
        with pytest.raises(ApiError) as raised:
            await execute(curated, editor, plan)
    assert raised.value.code == "LAE-MERGE-006"
    assert raised.value.params["id"] == outside.rsplit("/", 1)[1]
    assert await fingerprint(db_url, (d_id, e_id)) == before


async def test_the_rewrite_in_the_transaction_leaves_other_labels_alone(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    """§3.3 item 19: a referrer's other references keep their ``_label``, also one whose target
    has a label row (what ``normalize_refs`` would strip)."""
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    _, c_uri = await published_person(curated, editor, "Charles")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    r_uri = new_uri()
    r_data = assign_node_iris(
        {
            "@context": CONTEXT,
            "id": r_uri,
            "type": "HumanMadeObject",
            "_label": "Engine",
            "identified_by": [{"type": "Name", "content": "Engine"}],
            "produced_by": {
                "type": "Production",
                "carried_out_by": [
                    {"id": a_uri, "type": "Person", "_label": "Ada"},
                    {"id": c_uri, "type": "Person", "_label": "Charles (as loaded)"},
                    {"id": b_uri, "type": "Person", "_label": "Augusta (as loaded)"},
                ],
            },
        },
        r_uri,
    )
    r_id = await bulk_loaded(db_engine, r_data)
    assert curated.qlever is not None
    await index_record(curated.qlever, r_data)

    result = await merged(curated, editor, a_id, b_id)

    assert result["referrers"] == [str(r_id)]
    assert (await data_of(db_engine, r_id))["produced_by"]["carried_out_by"] == [
        {"id": b_uri, "type": "Person"},
        {"id": c_uri, "type": "Person", "_label": "Charles (as loaded)"},
        {"id": b_uri, "type": "Person", "_label": "Augusta (as loaded)"},
    ]


# -- unmerge ------------------------------------------------------------------------------------


async def test_unmerge_requires_the_source_exactly_as_the_merge_left_it(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, db_url: str, conn: asyncpg.Connection
) -> None:
    """§3.5 item 27: the source at another version, or merged into another record, refuses."""
    a_id, _ = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    c_id, _ = await published_person(curated, editor, "Charles")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    batch = (await merged(curated, editor, a_id, b_id))["merge_batch_id"]

    async def set_source(**values: Any) -> None:
        async with AsyncSession(db_engine) as session:
            await session.execute(update(Record).where(Record.id == a_id).values(**values))
            await session.commit()

    cases: tuple[tuple[dict[str, Any], dict[str, Any]], ...] = (
        ({"version": 3}, {"version": 2}),
        ({"merged_into": c_id}, {"merged_into": b_id}),
    )
    for moved, back in cases:
        await set_source(**moved)
        before = await fingerprint(db_url, (a_id, b_id, c_id))
        refused = await unmerge(curated, editor, batch)
        assert outcome(refused) == (409, "LAE-MERGE-013"), moved
        assert refused.json()["params"]["id"] == str(a_id)
        assert await fingerprint(db_url, (a_id, b_id, c_id)) == before
        await set_source(**back)
    assert (await unmerge(curated, editor, batch)).status_code == 200


async def test_unmerge_locks_an_end_that_appeared_before_its_locks(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    logged: Logged,  # noqa: F811
) -> None:
    """§3.1 item 2 and §3.5 item 37: A's restored data cites X; X is merged into Y after the
    unmerge computed its lock set; under the locks Y is found missing, and the unmerge starts
    again holding Y ``FOR SHARE`` (rule R for A's new version)."""
    x_id, x_uri = await group(curated, editor, "Society")
    y_id, y_uri = await group(curated, editor, "Club")
    a_id, _ = await publish_new(
        curated.served,
        editor,
        {
            "_label": "Ada",
            "identified_by": [{"type": "Name", "content": "Ada"}],
            "member_of": [{"id": x_uri, "type": "Group"}],
        },
    )
    b_id, _ = await published_person(curated, editor, "Augusta")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    response = await merge(curated, editor, a_id, b_id, field_plan={"member_of": "target"})
    assert response.status_code == 200, response.text
    batch = response.json()["merge_batch_id"]
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    calls: list[tuple[set[UUID], set[UUID]]] = []
    real = merge_module.lock_records

    async def spy(session: AsyncSession, *, update: Any, share: Any = ()) -> Any:
        calls.append((set(update), set(share)))
        return await real(session, update=update, share=share)

    parked = Park(monkeypatch, merge_module, "_restored_ends", after=True)  # the unlocked one
    undoing = asyncio.create_task(unmerge(curated, editor, batch))
    try:
        await parked.wait()
        await merged(curated, editor, x_id, y_id)  # nobody active cites X: no referrer
        monkeypatch.setattr(merge_module, "lock_records", spy)
    finally:
        parked.release.set()
    done = await asyncio.wait_for(undoing, 30)

    assert done.status_code == 200, done.text
    assert done.json()["resolved"] == [{"record_id": str(a_id), "uri": x_uri, "now": y_uri}]
    assert calls == [({a_id, b_id}, {x_id}), ({a_id, b_id}, {x_id, y_id})]
    retried = named(logged(), "merge_lock_set_retried")
    assert len(retried) == 1 and retried[0]["added"] == 1
    assert (await data_of(db_engine, a_id))["member_of"] == [{"id": y_uri, "type": "Group"}]


async def test_unmerge_discards_the_drafts_without_edits_of_what_it_restores(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    """§3.5 item 35: a draft hydrated from the merged version of B or of a restored referrer
    would have a base no publish accepts once the unmerge wrote the next version."""
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    r_id, _ = await published_referrer(curated, editor, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    batch = (await merged(curated, editor, a_id, b_id))["merge_batch_id"]
    epochs = {rid: await open_draft(network, rid) for rid in (b_id, r_id)}

    done = await unmerge(curated, editor, batch)

    assert done.status_code == 200, done.text
    assert done.json()["discarded_drafts"] == sorted(str(rid) for rid in (b_id, r_id))
    for rid in (b_id, r_id):
        state = await stored(db_engine, rid)
        assert state.draft is None and state.updates == 0
        assert state.record is not None and state.record.draft_epoch == epochs[rid] + 1
        assert await network.rooms.get(rid) is None  # closed: its sockets were told (4409)
    # A draft opened now is based on the restored version and publishes.
    await open_draft(network, r_id)
    await edit(network, r_id, editor.id, add_name("After"))
    assert (await publish(curated.served, editor, r_id, NO_PRIMARY_NAME)).status_code == 200


# -- publish: the base tolerance still requires the epoch ---------------------------------------


async def test_a_tolerated_base_still_requires_the_records_epoch(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    """§2.5: ``base_tolerated`` replaces the version test only; a draft of another epoch than
    the record's is refused (409 ``LAE-PUB-006``) also when its base is tolerated."""
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    r_id, _ = await published_referrer(curated, editor, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    await open_draft(network, r_id)
    await edit(network, r_id, editor.id, add_name("Edited"))
    assert (await merged(curated, editor, a_id, b_id))["kept_drafts"] == [str(r_id)]
    async with AsyncSession(db_engine) as session:  # the record's epoch moved on (directly)
        await session.execute(
            update(Record).where(Record.id == r_id).values(draft_epoch=Record.draft_epoch + 1)
        )
        await session.commit()

    refused = await publish(curated.served, editor, r_id, NO_PRIMARY_NAME)

    assert outcome(refused) == (409, "LAE-PUB-006")
    record = (await stored(db_engine, r_id)).record
    assert record is not None and record.version == 2
