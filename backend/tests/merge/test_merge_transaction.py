"""The merge transaction (contract 2.6 §3.2-§3.4; tests 2-6)."""

from __future__ import annotations

import copy
import json
from typing import Any
from uuid import UUID

import asyncpg
import orjson
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.crdt import store
from lae.curation import merge as merge_module
from lae.curation.merge import execute_merge, plan_merge
from lae.db.models import (
    EntityLabel,
    MergeBatch,
    OutboxEventKind,
    RecordStatus,
    RevisionKind,
)
from lae.labels.normalize import known_reference_ids, normalize_refs
from lae.labels.refs import iter_reference_pointers
from lae.projection import assign_node_iris, hydrate, ops
from lae.rdf import canonical_ntriples, compress, decompress
from tests.api.conftest import new_uri
from tests.merge.conftest import (
    CONTEXT,
    Curated,
    add_alias,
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
)
from tests.publish.conftest import (
    NO_PRIMARY_NAME,
    Caller,
    edit,
    open_draft,
    publish,
    stored,
)
from tests.publish.test_publish import set_bootstrap_versions
from tests.sync.conftest import Logged, logged, named, publish_new  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("fresh_index")


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


async def published_engine(
    curated: Curated, who: Caller, title: str, *makers: str
) -> tuple[UUID, str]:
    """A published ``HumanMadeObject`` (its warning ``LAE-SHACL-002`` accepted)."""
    return await publish_new(
        curated.served, who, engine_template(title, *makers), "HumanMadeObject"
    )


# -- 2: every row together ----------------------------------------------------------------------


async def test_merge_writes_every_row_together(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    logged: Logged,  # noqa: F811
) -> None:
    maker_id, maker = await published_person(curated, editor, "Maker")
    a_id, a_uri = await published_engine(curated, editor, "Engine A", maker)
    b_id, b_uri = await published_engine(curated, editor, "Engine B")
    r_id, r_uri = await publish_new(
        curated.served,
        editor,
        {
            "_label": "Part",
            "identified_by": [{"type": "Name", "content": "Part"}],
            "part_of": {"id": a_uri, "type": "HumanMadeObject"},
        },
        "HumanMadeObject",
    )
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    before = {rid: await stored(db_engine, rid) for rid in (a_id, b_id, r_id)}
    a_label = before[a_id].label
    assert a_label is not None
    svc = services(curated)
    user = current_user(editor)
    plan = await plan_merge(
        a_id, b_id, None, user, sessions=svc.sessions, qlever=svc.qlever, settings=svc.settings
    )
    assert plan.blocking == []
    warnings = [
        {"code": d.code, "path": d.path} for d in plan.diagnostics if d.severity == "warning"
    ]
    assert NO_PRIMARY_NAME in warnings

    result = await execute_merge(
        plan, user, sessions=svc.sessions, crdt=svc.crdt, qlever=svc.qlever, settings=svc.settings
    )

    assert (result.source_version, result.target_version, result.referrers) == (2, 2, [r_id])
    after = {
        rid: await stored(db_engine, rid, before[rid].record.uri) for rid in (a_id, b_id, r_id)
    }  # type: ignore[union-attr]
    async with AsyncSession(db_engine) as session:
        batch = await session.get(MergeBatch, result.merge_batch_id)
        assert batch is not None
        manifest = batch.manifest
        assert (batch.source_record_id, batch.target_record_id, batch.executed_by) == (
            a_id,
            b_id,
            editor.id,
        )
        assert (batch.reverted_at, batch.reverted_by, batch.unmerge_report) == (None, None, None)
        expected_b = normalize_refs(plan.merged, await known_reference_ids(session, plan.merged))
    assert set(manifest) == {
        "format",
        "source",
        "target",
        "field_plan",
        "source_record",
        "target_record_before",
        "referrers",
        "kept_drafts",
        "discarded_drafts",
        "accepted_warnings",
    }
    assert manifest["format"] == 1
    assert manifest["source"] == {
        "id": str(a_id),
        "uri": a_uri,
        "version_before": 1,
        "version_after": 2,
    }
    assert manifest["target"] == {
        "id": str(b_id),
        "uri": b_uri,
        "version_before": 1,
        "version_after": 2,
    }
    assert manifest["field_plan"] == {k: v.value for k, v in plan.field_plan.items()}
    assert manifest["source_record"] == before[a_id].record.data  # type: ignore[union-attr]
    assert manifest["target_record_before"] == before[b_id].record.data  # type: ignore[union-attr]
    assert manifest["referrers"] == [
        {
            "record_id": str(r_id),
            "version_before": 1,
            "version_after": 2,
            "json_paths": ["/part_of"],
        }
    ]
    assert manifest["kept_drafts"] == manifest["discarded_drafts"] == []
    assert NO_PRIMARY_NAME in manifest["accepted_warnings"]

    # A: merged into B at version 2, its data kept; the revision is a tombstone.
    a = after[a_id]
    assert a.record is not None
    assert (a.record.status, a.record.merged_into, a.record.version) == (
        RecordStatus.MERGED,
        b_id,
        2,
    )
    assert a.record.draft_epoch == before[a_id].record.draft_epoch + 1  # type: ignore[union-attr]
    assert (a.record.data, a.record.etag, a.record.type, a.record.uri) == (
        before[a_id].record.data,  # type: ignore[union-attr]
        before[a_id].record.etag,  # type: ignore[union-attr]
        "HumanMadeObject",
        a_uri,
    )
    a2 = a.revision(2)
    assert a2.kind is RevisionKind.MERGE_SOURCE and a2.summary == "merge:source"
    assert a2.jsonld_zstd == a.revision(1).jsonld_zstd
    assert a2.ntriples_zstd == compress(canonical_ntriples(()))
    assert a2.context_version == a.revision(1).context_version
    assert (a2.merge_batch_id, a2.authors, a2.published_by) == (
        result.merge_batch_id,
        [editor.id],
        editor.id,
    )
    assert a.label is None  # A's label row is gone

    # B: the normalized plan, the plan's warnings accepted.
    b = after[b_id]
    assert b.record is not None
    assert b.record.data == expected_b
    assert b.record.version == 2 and b.record.status is RecordStatus.ACTIVE
    assert b.record.draft_epoch == before[b_id].record.draft_epoch + 1  # type: ignore[union-attr]
    b2 = b.revision(2)
    assert b2.kind is RevisionKind.MERGE_TARGET and b2.summary == "merge:target"
    assert orjson.loads(decompress(b2.jsonld_zstd)) == expected_b
    assert sorted(b2.accepted_warnings, key=json.dumps) == sorted(warnings, key=json.dumps)
    assert (b2.merge_batch_id, b2.authors, b2.published_by) == (
        result.merge_batch_id,
        [editor.id],
        editor.id,
    )
    equivalent = b.record.data["equivalent"]
    assert {"id": a_uri, "type": "HumanMadeObject", "_label": a_label.default_label} in equivalent
    assert b.label is not None and b.label.updated_at > before[b_id].label.updated_at  # type: ignore[union-attr]

    # R: the reference to A points at B; a merge_referrer revision.
    r = after[r_id]
    assert r.record is not None
    assert r.record.data["part_of"] == {"id": b_uri, "type": "HumanMadeObject"}
    r2 = r.revision(2)
    assert r2.kind is RevisionKind.MERGE_REFERRER and r2.summary == "merge:referrer"
    assert (r2.merge_batch_id, r2.authors, r2.published_by, r2.accepted_warnings) == (
        result.merge_batch_id,
        [editor.id],
        editor.id,
        [],
    )
    assert r.record.draft_epoch == before[r_id].record.draft_epoch  # type: ignore[union-attr]

    # The events: publish for B and R, delete for A; each with the batch id and drift_check.
    for rid, kind in (
        (a_id, OutboxEventKind.DELETE),
        (b_id, OutboxEventKind.PUBLISH),
        (r_id, OutboxEventKind.PUBLISH),
    ):
        event = after[rid].events[-1]
        assert (event.kind, event.from_version, event.to_version) == (kind, 1, 2)
        assert set(event.payload) == {"context_version", "drift_check", "merge_batch_id"}
        assert event.payload["merge_batch_id"] == str(result.merge_batch_id)
        assert event.payload["drift_check"] is False
    events = sorted(after[rid].events[-1].id for rid in (a_id, b_id, r_id))
    assert [after[rid].events[-1].id for rid in (r_id, b_id, a_id)] == events  # R, B, A

    audits = [
        line for line in named(logged(), "admin_action") if line.get("action") == "record.merge"
    ]
    assert len(audits) == 1
    assert audits[0]["target"] == str(result.merge_batch_id)
    assert audits[0]["after"] == {"source_version": 2, "target_version": 2, "referrers": 1}
    assert audits[0]["before"]["source"] == {"id": str(a_id), "uri": a_uri, "version": 1}
    del maker_id


# -- 3: bulk-loaded versions --------------------------------------------------------------------


def loaded_person(uri: str, name: str, *refs: str) -> dict[str, Any]:
    data: dict[str, Any] = {
        "@context": CONTEXT,
        "id": uri,
        "type": "Person",
        "_label": name,
        "identified_by": [{"type": "Name", "content": name}],
    }
    if refs:
        data["member_of"] = [{"id": ref, "type": "Group"} for ref in refs]
    return assign_node_iris(data, uri)


def loaded_referrer(uri: str, *people: str) -> dict[str, Any]:
    return assign_node_iris(
        {
            "@context": CONTEXT,
            "id": uri,
            "type": "HumanMadeObject",
            "_label": "Loaded engine",
            "identified_by": [{"type": "Name", "content": "Loaded engine"}],
            "produced_by": {
                "type": "Production",
                "carried_out_by": [{"id": p, "type": "Person", "_label": "x"} for p in people],
            },
        },
        uri,
    )


@pytest.mark.parametrize("index_matches", [False, True], ids=["drift", "exact"])
async def test_merge_back_fills_bulk_loaded_versions(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    index_matches: bool,
) -> None:
    a_uri, b_uri, r_uri = new_uri(), new_uri(), new_uri()
    a_id = await bulk_loaded(db_engine, loaded_person(a_uri, "Loaded Ada"))
    b_id = await bulk_loaded(db_engine, loaded_person(b_uri, "Loaded Augusta"))
    r_data = loaded_referrer(r_uri, a_uri)
    r_id = await bulk_loaded(db_engine, r_data)
    assert curated.qlever is not None
    await index_record(curated.qlever, r_data)
    await set_bootstrap_versions(db_engine, 1 if index_matches else None, None)
    if index_matches:
        from lae.rdf import EXPANDER_VERSION

        await set_bootstrap_versions(db_engine, 1, EXPANDER_VERSION)
    try:
        result = await merged(curated, editor, a_id, b_id)
    finally:
        await set_bootstrap_versions(db_engine, None, None)

    assert result["referrers"] == [str(r_id)]
    for rid in (a_id, b_id, r_id):
        state = await stored(db_engine, rid)
        loaded = state.revision(1)
        assert (loaded.published_by, loaded.summary, loaded.kind) == (
            None,
            "",
            RevisionKind.PUBLISH,
        )
        assert state.revision(2).kind in (
            RevisionKind.MERGE_SOURCE,
            RevisionKind.MERGE_TARGET,
            RevisionKind.MERGE_REFERRER,
        )
        if rid != a_id:
            assert state.events[-1].payload["drift_check"] is (not index_matches)


# -- 4: a crash inside the merge ----------------------------------------------------------------


class Crash(Exception):
    """Stands for the process dying inside the transaction."""


CRASH_POINTS = [
    (merge_module, "_insert_batch"),  # after the back-fill
    (merge_module, "_write_referrer"),  # after the batch row
    (merge_module, "_drop_label"),  # after a referrer
    (merge_module, "_write_target"),  # after the label delete
    (merge_module, "_write_source"),  # after B
    (store, "delete_draft"),  # after A, at delete_draft
    (merge_module, "write_admin_audit"),  # at the audit, one statement before the commit
]


@pytest.mark.parametrize(
    ("target", "name"),
    CRASH_POINTS,
    ids=["back-fill", "batch", "referrer", "label", "target", "delete_draft", "audit"],
)
async def test_a_crash_inside_the_merge_leaves_everything_as_it_was(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    target: Any,
    name: str,
) -> None:
    a_uri, b_uri, r_uri = new_uri(), new_uri(), new_uri()
    a_id = await bulk_loaded(db_engine, loaded_person(a_uri, "Loaded Ada"))
    b_id = await bulk_loaded(db_engine, loaded_person(b_uri, "Loaded Augusta"))
    r_data = loaded_referrer(r_uri, a_uri)
    r_id = await bulk_loaded(db_engine, r_data)
    assert curated.qlever is not None
    await index_record(curated.qlever, r_data)
    await open_draft(network, r_id)  # a draft without edits, discarded by the merge
    await open_draft(network, a_id)
    ids = (a_id, b_id, r_id)
    before = await fingerprint(db_url, ids)

    with monkeypatch.context() as patched:

        def crashing(*args: Any, **kwargs: Any) -> Any:
            raise Crash(name)

        patched.setattr(target, name, crashing)
        with pytest.raises(Crash):
            await merge(curated, editor, a_id, b_id)

    assert await fingerprint(db_url, ids) == before
    result = await merged(curated, editor, a_id, b_id)  # the same merge then succeeds
    assert result["referrers"] == [str(r_id)]
    assert sorted(result["discarded_drafts"]) == sorted(str(i) for i in (a_id, r_id))


# -- 5: the rewrite is an id substitution -------------------------------------------------------


def substituted(data: Any, ids: set[str], target: str) -> Any:
    """An independent statement of contract §3.3 item 19, for comparison."""
    if isinstance(data, dict):
        out = {k: v if k == "@context" else substituted(v, ids, target) for k, v in data.items()}
        if isinstance(out.get("id"), str) and out["id"] in ids:
            out["id"] = target
            out.pop("_label", None)
        return out
    if isinstance(data, list):
        return [substituted(item, ids, target) for item in data]
    return data


async def test_the_referrer_rewrite_is_an_id_substitution(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta Ada")
    alias = f"https://old.example.org/person/{a_id}"
    await add_alias(db_engine, alias, a_id)
    r_uri = new_uri()
    r_data = assign_node_iris(
        {
            "@context": CONTEXT,
            "id": r_uri,
            "type": "HumanMadeObject",
            "_label": "Engine",
            "identified_by": [{"type": "Name", "content": "Engine", "_label": "kept"}],
            "produced_by": {
                "type": "Production",
                "carried_out_by": [
                    # a derived node: A's URI as the id of an embedded node with content
                    {
                        "id": a_uri,
                        "type": "Person",
                        "_label": "Ada",
                        "identified_by": [{"type": "Name", "content": "Ada"}],
                    },
                    {"id": b_uri, "type": "Person"},
                    {"id": alias, "type": "Person", "_label": "Ada (old)"},
                ],
            },
            # a reference inside a reference
            "shows": [
                {
                    "id": "https://example.org/visual/2",
                    "type": "VisualItem",
                    "_label": "A portrait",
                    "represents": [{"id": a_uri, "type": "Person", "_label": "Ada"}],
                }
            ],
            "referred_to_by": [{"type": "LinguisticObject", "content": a_uri}],
        },
        r_uri,
    )
    r_id = await bulk_loaded(db_engine, r_data)
    assert curated.qlever is not None
    await index_record(curated.qlever, r_data)
    old = (await stored(db_engine, r_id)).record
    assert old is not None

    result = await merged(curated, editor, a_id, b_id)

    new = (await stored(db_engine, r_id)).record
    assert new is not None
    assert new.data == substituted(old.data, {a_uri, alias}, b_uri)
    carried = new.data["produced_by"]["carried_out_by"]
    assert [ref["id"] for ref in carried] == [b_uri, b_uri, b_uri]  # cites B more than once
    assert "_label" not in carried[0] and carried[0]["identified_by"][0]["content"] == "Ada"
    assert new.data["identified_by"][0]["_label"] == "kept"  # nothing else changed
    assert new.data["referred_to_by"][0]["content"] == a_uri  # a string, not a reference
    hydrate(new.data, r_uri)
    async with AsyncSession(db_engine) as session:
        batch = await session.get(MergeBatch, UUID(result["merge_batch_id"]))
        assert batch is not None
        (item,) = batch.manifest["referrers"]
    expected_paths = [
        pointer for pointer, ref in iter_reference_pointers(old.data) if ref["id"] in {a_uri, alias}
    ]
    assert item["json_paths"] == expected_paths and len(expected_paths) == 3
    for pointer in expected_paths:
        node: Any = new.data
        for token in pointer.lstrip("/").split("/"):
            node = node[int(token)] if isinstance(node, list) else node[token]
        assert node["id"] == b_uri


def test_rewrite_referrer_never_normalizes_or_deduplicates() -> None:
    a, b = "https://data.test/id/a", "https://data.test/id/b"
    data = {
        "id": "https://data.test/id/r",
        "member_of": [{"id": a, "_label": "A"}, {"id": b, "_label": "B"}, {"id": a}],
        "z": {"id": "https://elsewhere.test/x", "_label": "x"},
    }
    original = copy.deepcopy(data)
    new, paths = merge_module.rewrite_referrer(data, {a}, b)
    assert data == original
    assert paths == ["/member_of/0", "/member_of/2"]
    assert new == {
        "id": "https://data.test/id/r",
        "member_of": [{"id": b}, {"id": b, "_label": "B"}, {"id": b}],
        "z": {"id": "https://elsewhere.test/x", "_label": "x"},
    }


# -- 6: drafts ----------------------------------------------------------------------------------


@pytest.mark.parametrize("edited", ["source", "target"])
async def test_an_edited_draft_on_the_source_or_target_refuses(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    db_url: str,
    edited: str,
) -> None:
    a_id, _ = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    record_id = a_id if edited == "source" else b_id
    epoch = await open_draft(network, record_id)
    await edit(network, record_id, editor.id, add_name("Unpublished"))
    before = await fingerprint(db_url, (a_id, b_id))
    plan = await merge(curated, editor, a_id, b_id, plan=True)
    assert [p["code"] for p in plan.json()["blocking"]] == ["LAE-MERGE-001"]

    response = await merge(curated, editor, a_id, b_id)

    assert outcome(response) == (409, "LAE-MERGE-001")
    assert response.json()["params"] == {"record_id": str(record_id), "draft_epoch": epoch}
    assert await fingerprint(db_url, (a_id, b_id)) == before


async def test_an_edited_draft_refuses_under_the_locks_too(
    curated: Curated, editor: Caller, network: Any, db_engine: AsyncEngine, db_url: str
) -> None:
    """A plan made before the edit: ``execute_merge`` reads the drafts again under its locks."""
    a_id, _ = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    svc = services(curated)
    user = current_user(editor)
    plan = await plan_merge(
        a_id, b_id, None, user, sessions=svc.sessions, qlever=svc.qlever, settings=svc.settings
    )
    assert plan.blocking == []
    epoch = await open_draft(network, b_id)
    await edit(network, b_id, editor.id, add_name("Unpublished"))
    before = await fingerprint(db_url, (a_id, b_id))
    with pytest.raises(Exception) as raised:
        await execute_merge(
            plan,
            user,
            sessions=svc.sessions,
            crdt=svc.crdt,
            qlever=svc.qlever,
            settings=svc.settings,
        )
    assert getattr(raised.value, "code", None) == "LAE-MERGE-001"
    assert getattr(raised.value, "params", None) == {"record_id": str(b_id), "draft_epoch": epoch}
    assert await fingerprint(db_url, (a_id, b_id)) == before


async def test_drafts_at_merge(
    curated: Curated, editor: Caller, network: Any, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    pristine_id, _ = await published_referrer(curated, editor, a_uri, title="Pristine")
    kept_id, _ = await published_referrer(curated, editor, a_uri, title="Kept")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    epochs = {}
    for rid in (a_id, b_id, pristine_id, kept_id):
        epochs[rid] = await open_draft(network, rid)
    await edit(network, kept_id, editor.id, add_name("Kept edit"))
    kept_before = await stored(db_engine, kept_id)
    assert kept_before.draft is not None

    result = await merged(curated, editor, a_id, b_id)

    assert result["kept_drafts"] == [str(kept_id)]
    assert sorted(result["discarded_drafts"]) == sorted(str(r) for r in (a_id, b_id, pristine_id))
    for rid in (a_id, b_id, pristine_id):
        state = await stored(db_engine, rid)
        assert state.draft is None and state.updates == 0
        assert state.record is not None and state.record.draft_epoch == epochs[rid] + 1
        assert await network.rooms.get(rid) is None  # closed: its sockets were told (4409)
    kept = await stored(db_engine, kept_id)
    assert kept.draft is not None and kept_before.draft is not None
    assert (kept.draft.draft_epoch, kept.draft.base_version, kept.draft.last_update_id) == (
        kept_before.draft.draft_epoch,
        kept_before.draft.base_version,
        kept_before.draft.last_update_id,
    )
    assert kept.updates == kept_before.updates
    assert kept.record is not None and kept.record.draft_epoch == epochs[kept_id]
    assert await network.rooms.get(kept_id) is not None  # its room was not touched
    async with AsyncSession(db_engine) as session:
        batch = await session.get(MergeBatch, UUID(result["merge_batch_id"]))
        assert batch is not None
        assert batch.manifest["kept_drafts"] == [
            {"record_id": str(kept_id), "draft_epoch": epochs[kept_id]}
        ]
        assert sorted(batch.manifest["discarded_drafts"], key=lambda d: d["record_id"]) == sorted(
            (
                {"record_id": str(rid), "draft_epoch": epochs[rid]}
                for rid in (a_id, b_id, pristine_id)
            ),
            key=lambda d: d["record_id"],
        )

    # The kept draft publishes over the merge_referrer version: B, and the draft's edit.
    response = await publish(curated.served, editor, kept_id, NO_PRIMARY_NAME)
    assert response.status_code == 200, response.text
    after = await stored(db_engine, kept_id)
    assert after.record is not None and after.record.version == 3
    assert after.revision(2).kind is RevisionKind.MERGE_REFERRER
    assert after.revision(3).kind is RevisionKind.PUBLISH
    data = after.record.data
    b_uri = (await stored(db_engine, b_id)).record.uri  # type: ignore[union-attr]
    assert data["produced_by"]["carried_out_by"] == [{"id": b_uri, "type": "Person"}]
    assert [n["content"] for n in data["identified_by"]] == ["Kept", "Kept edit"]


async def test_label_row_of_the_source_is_gone_before_the_target_is_normalized(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    """B's ``equivalent`` entry naming A keeps its ``_label`` (ADR-0006)."""
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    await merged(curated, editor, a_id, b_id)
    b = (await stored(db_engine, b_id)).record
    assert b is not None
    (entry,) = [e for e in b.data["equivalent"] if e["id"] == a_uri]
    assert entry == {"id": a_uri, "type": "Person", "_label": "Ada"}
    async with AsyncSession(db_engine) as session:
        assert (await session.scalar(select(EntityLabel).where(EntityLabel.uri == a_uri))) is None
