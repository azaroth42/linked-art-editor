"""Batch import commit (Step 2.15; contract 2.15 §3.4-§3.7, §5 tests 19-30).

Items are staged through the API, then committed through ``POST /api/batches/{id}/commit`` or
``commit_import``. Chunk sizes are patched down where the property does not depend on 200.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.api.errors import ApiError
from lae.batch import errors, import_commit
from lae.batch import service as batch_service
from lae.batch.import_commit import commit_import
from lae.db.models import (
    AdminAuditEntry,
    CrdtDraft,
    EditBatchItem,
    EntityLabel,
    OutboxEvent,
    Record,
    RecordAlias,
    RecordRevision,
    RecordStatus,
    WatchTargetKind,
)
from lae.publish.errors import VALIDATION_FAILED, WARNINGS_NOT_ACCEPTED
from lae.rdf import ExpansionError
from tests.batch.conftest import (
    Curated,
    IndexClient,
    batch_view,
    bulk_load,
    commit_reviewed,
    commit_with,
    decide,
    import_items,
    jsonl,
    new_uri,
    person_doc,
    staged_import,
    sync,
    thing,
)
from tests.collab.conftest import add_watch, kinds, notes, person_user
from tests.crdt.helpers import eventually
from tests.curation.conftest import waiting
from tests.merge.conftest import Park, current_user, merged, published_person, services, subjects_of
from tests.publish.conftest import Caller, Network, add_alias, edit, open_draft
from tests.publish.test_publish import add_name
from tests.search.conftest import word

pytestmark = pytest.mark.usefixtures("fresh_index")

ERRORS_JSON = Path(__file__).parents[3] / "frontend" / "public" / "locales" / "en" / "errors.json"
SPACED = "http://example.org/a b"
PAINTING_TYPE = "http://vocab.getty.edu/aat/300033618"
"""An IRI with a space: ``LAE-RDF-006``, a warning (``tests.publish.conftest``)."""


def src(name: str) -> str:
    return f"https://example.org/commit/{name}"


def by_seq(items: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {item["seq"]: item for item in items}


def outcome_code(item: dict[str, Any]) -> str | None:
    outcome = item["commit_outcome"]
    assert outcome is not None, item["seq"]
    code: str | None = outcome["code"]
    return code


async def rows(engine: AsyncEngine, model: Any, *where: Any) -> list[Any]:
    async with AsyncSession(engine) as session:
        return list(await session.scalars(select(model).where(*where)))


async def count(engine: AsyncEngine, model: Any, *where: Any) -> int:
    async with AsyncSession(engine) as session:
        return int(await session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


async def batch_events(engine: AsyncEngine, batch_id: str) -> list[OutboxEvent]:
    return await rows(engine, OutboxEvent, OutboxEvent.payload["edit_batch_id"].astext == batch_id)


def csv_update(mapping_class: str = "HumanMadeObject") -> str:
    return f"class: {mapping_class}\ncolumns:\n  Title: title\n"


async def commit_service(
    curated: Curated, who: Caller, batch_id: str, digest: str | None, accept: bool = False
) -> Any:
    s = services(curated)
    return await commit_import(
        UUID(batch_id),
        current_user(who),
        review_digest=digest,
        accept_warnings=accept,
        sessions=s.sessions,
        crdt=s.crdt,
        settings=s.settings,
    )


# -- 19 -----------------------------------------------------------------------------------------


async def test_commit_creates_records_as_a_first_publish(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    index: IndexClient,
) -> None:
    view = await staged_import(
        curated,
        editor,
        jsonl(
            person_doc(
                "Anna First", src("first-a"), classified_as=[{"id": SPACED, "type": "Type"}]
            ),
            person_doc("Bert First"),
        ),
    )
    batch_id = view["id"]

    result = await commit_reviewed(curated, editor, batch_id, accept_warnings=True)

    items = await import_items(curated, editor, batch_id)
    ids = [UUID(item["record_id"]) for item in items]
    assert sorted(UUID(i) for i in result["written"]) == sorted(ids)
    assert result["refused"] == [] and result["status"] == "committed"
    for item, record_id in zip(items, ids, strict=True):
        (record,) = await rows(db_engine, Record, Record.id == record_id)
        assert (record.version, record.draft_epoch, record.status) == (1, 0, RecordStatus.ACTIVE)
        assert record.uri == item["record"]["id"]
        (revision,) = await rows(db_engine, RecordRevision, RecordRevision.record_id == record_id)
        assert (revision.version, revision.kind.value) == (1, "publish")
        assert revision.summary == f"batch:{batch_id}"
        assert (revision.authors, revision.published_by) == ([editor.id], editor.id)
        warnings = [
            {"code": d["code"], "path": d["path"]}
            for d in item["diagnostics"]
            if d["severity"] == "warning"
        ]
        assert revision.accepted_warnings == warnings
        (event,) = await rows(db_engine, OutboxEvent, OutboxEvent.record_id == record_id)
        assert (event.from_version, event.to_version, event.kind.value) == (None, 1, "publish")
        assert event.payload["edit_batch_id"] == batch_id
        assert await count(db_engine, EntityLabel, EntityLabel.uri == record.uri) == 1
        assert item["commit_outcome"]["version_after"] == 1
        assert item["commit_outcome"]["params"] == {"seq": item["seq"]}
        public = await curated.client.get(
            f"/id/{record_id}", headers={"Accept": "application/ld+json"}
        )
        assert public.status_code == 200, public.text
    assert items[0]["diagnostics"]  # the warning was there, and accepted
    (alias,) = await rows(db_engine, RecordAlias, RecordAlias.record_id == ids[0])
    assert (alias.alias_uri, alias.source) == (src("first-a"), "import")
    assert await rows(db_engine, RecordAlias, RecordAlias.record_id == ids[1]) == []

    await sync(conn, index)
    for item in items:
        assert subjects_of(index.store, item["record"]["id"])


# -- 20 -----------------------------------------------------------------------------------------


async def test_commit_requires_the_reviewed_digest(
    curated: Curated, editor: Caller, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = await staged_import(
        curated, editor, jsonl(person_doc("Anna Digest"), person_doc("Bert Digest"))
    )
    batch_id, digest = view["id"], view["review_digest"]
    pinned: list[str] = []
    real_pin = import_commit._pin

    async def spy(*args: Any, **kwargs: Any) -> Any:
        pinned.append(kwargs["review_digest"])
        return await real_pin(*args, **kwargs)

    monkeypatch.setattr(import_commit, "_pin", spy)

    missing = await curated.client.post(f"/api/batches/{batch_id}/commit", headers=editor.headers)
    assert (missing.status_code, missing.json()["code"]) == (428, errors.IMPORT_DIGEST_MISSING)
    assert pinned == []  # refused before anything was read

    stale = await commit_with(curated, editor, batch_id, "0" * 64)
    assert (stale.status_code, stale.json()["code"]) == (409, errors.IMPORT_DIGEST_STALE)
    assert stale.json()["params"] == {"review_digest": digest}
    assert (await batch_view(curated, editor, batch_id))["status"] == "staged"

    def die(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("the process died after the digest was pinned")

    monkeypatch.setattr(import_commit, "_plan_chunk", die)
    with pytest.raises(RuntimeError):
        await commit_service(curated, editor, batch_id, digest)
    monkeypatch.undo()

    late = await decide(curated, editor, batch_id, {"seq": 0, "decision": "skip"})
    assert (late.status_code, late.json()["code"]) == (409, errors.IMPORT_COMMIT_BEGAN)
    other = await commit_with(curated, editor, batch_id, "f" * 64)
    assert (other.status_code, other.json()["code"]) == (409, errors.IMPORT_DIGEST_STALE)
    assert other.json()["params"] == {"review_digest": digest}
    resumed = await commit_with(curated, editor, batch_id, digest)
    assert resumed.status_code == 200, resumed.text
    assert len(resumed.json()["written"]) == 2
    again = await commit_with(curated, editor, batch_id, digest)
    assert (again.status_code, again.json()["code"]) == (409, errors.WRONG_STATUS)


# -- 21 -----------------------------------------------------------------------------------------


async def test_skipped_linked_and_invalid_items_are_reported_not_written(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    _, linked_to = await published_person(curated, editor, "Linda Linked")
    await published_person(curated, editor, "Sam Skipped")
    view = await staged_import(
        curated,
        editor,
        jsonl(
            person_doc(
                "Anna Cites",
                src("cites"),
                equivalent=[
                    {"id": src("linked"), "type": "Person"},
                    {"id": src("skipped"), "type": "Person"},
                ],
            ),
            person_doc("Linda Linked", src("linked")),
            person_doc("Sam Skipped", src("skipped")),
            {"_label": "no type"},
        ),
    )
    batch_id = view["id"]
    assert (
        await decide(curated, editor, batch_id, {"seq": 1, "decision": "link"})
    ).status_code == 200

    result = await commit_reviewed(curated, editor, batch_id)

    items = by_seq(await import_items(curated, editor, batch_id))
    assert items[0]["commit_outcome"]["version_after"] == 1
    assert outcome_code(items[1]) == errors.OUTCOME_LINKED
    assert items[1]["commit_outcome"]["params"] == {"seq": 1, "duplicate_of": linked_to}
    assert outcome_code(items[2]) == errors.OUTCOME_SKIPPED
    assert items[2]["commit_outcome"]["params"] == {"seq": 2}
    assert outcome_code(items[3]) == errors.OUTCOME_INVALID
    assert items[3]["commit_outcome"]["params"] == {"seq": 3, "codes": [errors.ITEM_NOT_A_RECORD]}
    assert sorted(r["code"] for r in result["refused"]) == sorted(
        [errors.OUTCOME_LINKED, errors.OUTCOME_SKIPPED, errors.OUTCOME_INVALID]
    )
    for seq in (1, 2):
        assert await count(db_engine, Record, Record.id == UUID(items[seq]["record_id"])) == 0
    (written,) = await rows(db_engine, Record, Record.id == UUID(items[0]["record_id"]))
    equivalents = [entry["id"] for entry in written.data["equivalent"]]
    assert linked_to in equivalents and src("linked") not in equivalents
    assert src("skipped") in equivalents


# -- 22 -----------------------------------------------------------------------------------------

_real_close_rooms = import_commit._close_rooms

UNIT_CASES = ["violation", "deleted_target", "alias_taken", "render_raises"]


@pytest.mark.parametrize("case", UNIT_CASES)
async def test_a_unit_is_written_whole_or_not_at_all(
    case: str,
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_id, group_uri = await published_person(curated, editor, f"Target Group {case}")
    async with AsyncSession(db_engine) as session:
        await session.execute(update(Record).where(Record.id == group_id).values(type="Group"))
        await session.execute(
            update(EntityLabel).where(EntityLabel.uri == group_uri).values(type="Group")
        )
        await session.commit()
    # a cites the published Group (or, for "violation", b, a Person, as a Group); b cites a.
    culprit = person_doc(
        f"Anna Unit {case}",
        src(f"{case}-a"),
        member_of=[{"id": src(f"{case}-b") if case == "violation" else group_uri, "type": "Group"}],
    )
    partner = person_doc(
        f"Bert Unit {case}",
        src(f"{case}-b"),
        equivalent=[{"id": src(f"{case}-a"), "type": "Person"}],
    )
    other = person_doc(f"Carl Alone {case}", src(f"{case}-c"))
    view = await staged_import(curated, editor, jsonl(culprit, partner, other))
    batch_id = view["id"]
    items = by_seq(await import_items(curated, editor, batch_id))
    assert items[0]["unit"] == items[1]["unit"] == 0 and items[2]["unit"] == 2
    culprit_uri = items[0]["record"]["id"]
    if case == "deleted_target":
        real = import_commit._plan_chunk

        async def delete_after_check(*args: Any, **kwargs: Any) -> Any:
            plan = await real(*args, **kwargs)
            async with AsyncSession(db_engine) as session:
                await session.execute(
                    update(Record).where(Record.id == group_id).values(status=RecordStatus.DELETED)
                )
                await session.commit()
            return plan

        monkeypatch.setattr(import_commit, "_plan_chunk", delete_after_check)
    elif case == "alias_taken":
        real = import_commit._plan_chunk

        async def alias_after_check(*args: Any, **kwargs: Any) -> Any:
            plan = await real(*args, **kwargs)
            await add_alias(db_engine, src(f"{case}-a"), group_id)
            return plan

        monkeypatch.setattr(import_commit, "_plan_chunk", alias_after_check)
    elif case == "render_raises":
        real_render = import_commit._render

        def render(data: dict[str, Any], uri: str, context_version: int) -> Any:
            if uri == culprit_uri:
                raise ExpansionError("refused by the test")
            return real_render(data, uri, context_version)

        monkeypatch.setattr(import_commit, "_render", render)

    await commit_reviewed(curated, editor, batch_id, accept_warnings=True)

    items = by_seq(await import_items(curated, editor, batch_id))
    for seq in (0, 1):
        assert await count(db_engine, Record, Record.id == UUID(items[seq]["record_id"])) == 0
        assert (
            await count(
                db_engine, RecordRevision, RecordRevision.record_id == UUID(items[seq]["record_id"])
            )
            == 0
        )
        assert items[seq]["commit_outcome"]["version_after"] is None
    expected = {
        "violation": VALIDATION_FAILED,
        "deleted_target": VALIDATION_FAILED,
        "alias_taken": errors.OUTCOME_ALIAS_TAKEN,
        "render_raises": VALIDATION_FAILED,
    }[case]
    culprit_seq = 0
    partner_seq = 1 - culprit_seq
    assert outcome_code(items[culprit_seq]) == expected
    assert outcome_code(items[partner_seq]) == errors.OUTCOME_UNIT_REFUSED
    assert items[partner_seq]["commit_outcome"]["params"] == {
        "seq": partner_seq,
        "by_seq": culprit_seq,
    }
    if case == "deleted_target":
        found = items[0]["commit_outcome"]["params"]["records"][items[0]["record_id"]]
        assert "LAE-RULE-004" in [d["code"] for d in found]
    if case == "alias_taken":
        assert items[0]["commit_outcome"]["params"]["alias_uri"] == src(f"{case}-a")
        assert items[0]["commit_outcome"]["params"]["record_id"] == str(group_id)
        assert (
            await count(
                db_engine,
                RecordAlias,
                RecordAlias.source == "import",
                RecordAlias.alias_uri == src(f"{case}-b"),
            )
            == 0
        )
    assert items[2]["commit_outcome"]["version_after"] == 1  # the chunk's other unit is written
    assert await count(db_engine, Record, Record.id == UUID(items[2]["record_id"])) == 1


# -- 23 -----------------------------------------------------------------------------------------


async def test_warnings_need_acceptance_and_may_not_be_new(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    def warned(n: int) -> dict[str, Any]:
        return person_doc(f"Wanda Warned {n}", classified_as=[{"id": SPACED, "type": "Type"}])

    # 1. A create whose staged warning is not accepted: LAE-PUB-002 with W - B = W.
    one = await staged_import(curated, editor, jsonl(warned(1)))
    await commit_reviewed(curated, editor, one["id"])
    (item,) = await import_items(curated, editor, one["id"])
    assert outcome_code(item) == WARNINGS_NOT_ACCEPTED
    listed = item["commit_outcome"]["params"]["records"][item["record_id"]]
    assert [(d["code"], d["path"]) for d in listed] == [("LAE-RDF-006", "/classified_as/0/id")]

    # 2. The same, accepted: written, with W as the revision's accepted warnings.
    two = await staged_import(curated, editor, jsonl(warned(2)))
    await commit_reviewed(curated, editor, two["id"], accept_warnings=True)
    (item,) = await import_items(curated, editor, two["id"])
    assert item["commit_outcome"]["version_after"] == 1
    (revision,) = await rows(
        db_engine, RecordRevision, RecordRevision.record_id == UUID(item["record_id"])
    )
    assert revision.accepted_warnings == [{"code": "LAE-RDF-006", "path": "/classified_as/0/id"}]

    # 3. A warning the review did not show (not in S, nor in B): LAE-BATCH-009 even if accepted.
    three = await staged_import(curated, editor, jsonl(warned(3)))
    async with AsyncSession(db_engine) as session:
        await session.execute(
            update(EditBatchItem)
            .where(EditBatchItem.batch_id == UUID(three["id"]))
            .values(diagnostics=[])
        )
        await session.commit()
    await commit_reviewed(curated, editor, three["id"], accept_warnings=True)
    (item,) = await import_items(curated, editor, three["id"])
    assert outcome_code(item) == errors.NEW_WARNINGS
    assert [d["code"] for d in item["commit_outcome"]["params"]["warnings"]] == ["LAE-RDF-006"]
    assert await count(db_engine, Record, Record.id == UUID(item["record_id"])) == 0

    # 4. An update whose warning the record already has (W within B): written, not accepted.
    uri = new_uri()
    data = thing(uri, "Old Warned", types=[])
    data["classified_as"] = [{"id": SPACED, "type": "Type"}]
    (record_id,) = await bulk_load(db_engine, [data])
    four = await staged_import(
        curated,
        editor,
        f'id,Title\n"{uri}","New Warned"\n'.encode(),
        fmt="csv",
        mapping=csv_update(),
    )
    await commit_reviewed(curated, editor, four["id"])
    (item,) = await import_items(curated, editor, four["id"])
    assert item["commit_outcome"]["version_after"] == 2, item["commit_outcome"]
    (record,) = await rows(db_engine, Record, Record.id == record_id)
    assert record.version == 2


# -- 24 -----------------------------------------------------------------------------------------


async def test_an_update_is_written_only_at_its_staged_version(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    uris = [new_uri() for _ in range(3)]
    ids = await bulk_load(
        db_engine, [thing(uri, f"Old {n}", types=[]) for n, uri in enumerate(uris)]
    )
    target = await bulk_load(db_engine, [thing(new_uri(), "Merge Target", types=[])])
    content = "id,Title\n" + "".join(f'"{uri}","New {n}"\n' for n, uri in enumerate(uris))
    view = await staged_import(curated, editor, content.encode(), fmt="csv", mapping=csv_update())
    async with AsyncSession(db_engine) as session:  # a publish, a delete since staging
        await session.execute(update(Record).where(Record.id == ids[0]).values(version=2))
        await session.execute(
            update(Record).where(Record.id == ids[1]).values(status=RecordStatus.DELETED)
        )
        await session.commit()
    await merged(curated, editor, ids[2], target[0])

    result = await commit_reviewed(curated, editor, view["id"])

    items = by_seq(await import_items(curated, editor, view["id"]))
    assert outcome_code(items[0]) == errors.CHANGED
    assert items[0]["commit_outcome"]["params"]["expected_version"] == 1
    assert outcome_code(items[1]) == errors.NOT_ACTIVE
    assert outcome_code(items[2]) == errors.NOT_ACTIVE
    assert result["written"] == []
    for record_id in ids:
        assert (
            await count(
                db_engine,
                RecordRevision,
                RecordRevision.record_id == record_id,
                RecordRevision.summary.like("batch:%"),
            )
            == 0
        )


# -- 25 -----------------------------------------------------------------------------------------


async def test_drafts_of_update_targets_follow_the_batch_rule(
    curated: Curated,
    editor: Caller,
    db_engine: AsyncEngine,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uris = [new_uri(), new_uri()]
    edited, pristine = await bulk_load(
        db_engine, [thing(uri, f"Draft {n}", types=[]) for n, uri in enumerate(uris)]
    )
    content = "id,Title\n" + "".join(f'"{uri}","Imported {n}"\n' for n, uri in enumerate(uris))
    view = await staged_import(curated, editor, content.encode(), fmt="csv", mapping=csv_update())
    await edit(network, edited, editor.id, add_name("Typed but not published"))
    epoch = await open_draft(network, pristine)
    closed: list[dict[UUID, int]] = []
    real = import_commit._close_rooms

    async def spy(crdt: Any, discarded: Any, event: str) -> None:
        closed.append(dict(discarded))
        await real(crdt, discarded, event)

    monkeypatch.setattr(import_commit, "_close_rooms", spy)
    assert (await batch_view(curated, editor, view["id"]))["active_drafts"] == [str(edited)]

    result = await commit_reviewed(curated, editor, view["id"])

    items = by_seq(await import_items(curated, editor, view["id"]))
    assert outcome_code(items[0]) == errors.ACTIVE_DRAFT
    assert items[1]["commit_outcome"]["version_after"] == 2
    assert result["written"] == [str(pristine)]
    async with AsyncSession(db_engine) as session:
        drafts = set(await session.scalars(select(CrdtDraft.record_id)))
        rows_now = {
            r.id: r
            for r in await session.scalars(select(Record).where(Record.id.in_([edited, pristine])))
        }
    assert edited in drafts and pristine not in drafts
    assert rows_now[edited].version == 1
    assert rows_now[pristine].draft_epoch == epoch + 1
    assert closed == [{pristine: epoch}]


# -- 26 -----------------------------------------------------------------------------------------


async def test_an_interrupted_commit_resumes_without_writing_anything_twice(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = await staged_import(
        curated, editor, jsonl(*[person_doc(f"Resumed {n}") for n in range(6)])
    )
    batch_id, digest = view["id"], view["review_digest"]
    staged = await import_items(curated, editor, batch_id)
    ids = [UUID(item["record_id"]) for item in staged]
    fan = await person_user(db_engine, "Viewer")  # watches two of the records to be created
    for record_id in ids[:2]:
        await add_watch(db_engine, fan, WatchTargetKind.RECORD, record_id)
    monkeypatch.setattr(import_commit, "CHUNK_SIZE", 2)
    audits: list[dict[str, Any]] = []
    real_audit = batch_service.write_admin_audit

    async def audit(session: AsyncSession, **kwargs: Any) -> None:
        audits.append(kwargs)
        await real_audit(session, **kwargs)

    monkeypatch.setattr(batch_service, "write_admin_audit", audit)

    def failing_on(name: str, call: int) -> None:
        real = getattr(import_commit, name)
        calls = 0

        async def failing(*args: Any, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            if calls == call:
                raise RuntimeError(f"killed in {name}")
            return await real(*args, **kwargs)

        monkeypatch.setattr(import_commit, name, failing)

    async def written() -> tuple[int, int, int, int]:
        items = await import_items(curated, editor, batch_id)
        return (
            sum(1 for item in items if item["commit_outcome"]),
            await count(db_engine, Record, Record.id.in_(ids)),
            await count(db_engine, RecordRevision, RecordRevision.record_id.in_(ids)),
            len(await batch_events(db_engine, batch_id)),
        )

    # 1. Killed inside the second chunk's transaction: its records and outcomes go together.
    failing_on("_store_outcomes", 2)
    with pytest.raises(RuntimeError):
        await commit_service(curated, editor, batch_id, digest)
    assert await written() == (2, 2, 2, 2)
    monkeypatch.undo()
    monkeypatch.setattr(import_commit, "CHUNK_SIZE", 2)
    monkeypatch.setattr(batch_service, "write_admin_audit", audit)

    # 2. Killed after the next chunk's transaction (in _close_rooms): its writes stay.
    failing_on("_close_rooms", 1)
    with pytest.raises(RuntimeError):
        await commit_service(curated, editor, batch_id, digest)
    assert await written() == (4, 4, 4, 4)
    assert (await batch_view(curated, editor, batch_id))["status"] == "staged"
    assert await notes(db_engine, [fan, editor.id]) == []
    monkeypatch.setattr(import_commit, "_close_rooms", _real_close_rooms)

    # 3. Resumed: the rest is written once, the batch committed once, one audit, one notice.
    result = await commit_service(curated, editor, batch_id, digest)

    assert await written() == (6, 6, 6, 6)
    items = await import_items(curated, editor, batch_id)
    assert all(item["commit_outcome"]["version_after"] == 1 for item in items)
    assert result.status.value == "committed" and result.chunks == 1
    assert (await batch_view(curated, editor, batch_id))["status"] == "committed"
    assert [a["action"] for a in audits] == ["batch.commit"]
    assert kinds(await notes(db_engine, [fan, editor.id])) == [(fan, "batch_committed")]


# -- 27 -----------------------------------------------------------------------------------------


async def assert_written_once(
    curated: Curated, who: Caller, engine: AsyncEngine, batch_id: str, written: list[UUID]
) -> None:
    """``written`` is every item's record: one row, one revision, one event; one commit audit."""
    items = await import_items(curated, who, batch_id)
    assert sorted(written) == sorted(UUID(item["record_id"]) for item in items)
    assert await count(engine, Record, Record.id.in_(written)) == len(written)
    assert await count(engine, RecordRevision, RecordRevision.record_id.in_(written)) == len(
        written
    )
    assert len(await batch_events(engine, batch_id)) == len(written)
    assert (
        await count(
            engine,
            AdminAuditEntry,
            AdminAuditEntry.action == batch_service.COMMIT_ACTION,
            AdminAuditEntry.target == batch_id,
        )
        == 1
    )


async def test_two_commits_of_one_import_create_each_record_once(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second commit gets the batch row between the first's chunk and its ``_finish``.

    PostgreSQL does not promise that order: once the chunk commits, the first may take the row
    again in ``_finish`` before the waiting second does (#349; the next test). So the first's
    ``_finish`` is held until the second call has ended.
    """
    view = await staged_import(
        curated, editor, jsonl(*[person_doc(f"Twice {n}") for n in range(3)])
    )
    batch_id, digest = view["id"], view["review_digest"]
    park = Park(monkeypatch, import_commit, "_lock_batch", after=True, skip=1)
    real_finish = import_commit._finish

    async def finish(*args: Any, **kwargs: Any) -> Any:
        if asyncio.current_task() is first:
            await asyncio.wait([second])
        return await real_finish(*args, **kwargs)

    monkeypatch.setattr(import_commit, "_finish", finish)
    first = asyncio.create_task(commit_service(curated, editor, batch_id, digest))
    try:
        await park.wait()  # the first holds the batch row in its chunk transaction
        second = asyncio.create_task(commit_service(curated, editor, batch_id, digest))
        await eventually(waiting(db_engine, 1), what="the second commit waits on the batch row")
        assert not second.done()
    finally:
        park.release.set()
    one, two = await asyncio.gather(first, second)

    assert one.chunks == 1 and two.chunks == 0
    assert two.written == one.written
    assert one.status.value == two.status.value == "committed"
    await assert_written_once(curated, editor, db_engine, batch_id, one.written)


async def test_a_commit_that_waits_until_the_first_has_finished_is_refused(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other order (#349): the second gets the batch row after the first marked the batch
    ``committed``. It is a commit of a committed batch: 409 ``LAE-BATCH-002`` (§3.5 item 31),
    which names the status, and it writes nothing."""
    view = await staged_import(curated, editor, jsonl(*[person_doc(f"Late {n}") for n in range(3)]))
    batch_id, digest = view["id"], view["review_digest"]
    # ``_finish`` locks through ``batch.service``; the pin and the chunk through ``import_commit``.
    park = Park(monkeypatch, batch_service, "_lock_batch", after=True)
    first = asyncio.create_task(commit_service(curated, editor, batch_id, digest))
    try:
        await park.wait()  # the first holds the batch row in ``_finish``
        second = asyncio.create_task(commit_service(curated, editor, batch_id, digest))
        await eventually(waiting(db_engine, 1), what="the second commit waits on the batch row")
        assert not second.done()
    finally:
        park.release.set()
    one, late = await asyncio.gather(first, second, return_exceptions=True)

    assert not isinstance(one, BaseException), one
    assert isinstance(late, ApiError), late
    assert (late.status_code, late.code) == (409, errors.WRONG_STATUS)
    assert late.params == {"status": "committed", "expected": "staged"}
    assert one.status.value == "committed" and one.refused == []
    await assert_written_once(curated, editor, db_engine, batch_id, one.written)


# -- review of #267 ------------------------------------------------------------------------------


async def test_a_unit_that_straddles_a_chunk_boundary_is_written_in_one_transaction(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test 28's units all lie inside its first chunk. Here a unit's members are four items
    apart with a chunk boundary between them, and another unit would not fit the chunk it
    starts in: each is still written whole, in the chunk of its smallest ``seq``."""

    def citing(name: str, *cited: str) -> dict[str, Any]:
        more = [{"id": src(f"straddle-{other}"), "type": "Person"} for other in cited]
        return person_doc(
            f"Straddle {name}", src(f"straddle-{name}"), **({"equivalent": more} if more else {})
        )

    documents = [
        person_doc("Straddle single 0"),
        citing("a1", "a2"),
        *[person_doc(f"Straddle single {n}") for n in range(2, 6)],
        citing("a2"),
        citing("b1", "b2"),
        citing("b2", "b3"),
        citing("b3"),
        person_doc("Straddle single 10"),
    ]
    view = await staged_import(curated, editor, jsonl(*documents))
    staged = by_seq(await import_items(curated, editor, view["id"]))
    assert [staged[seq]["unit"] for seq in range(11)] == [0, 1, 2, 3, 4, 5, 1, 7, 7, 7, 10]
    monkeypatch.setattr(import_commit, "CHUNK_SIZE", 4)

    result = await commit_reviewed(curated, editor, view["id"])

    assert len(result["written"]) == 11 and result["refused"] == []
    assert result["chunks"] == 3
    async with AsyncSession(db_engine) as session:
        found = await session.execute(
            text(
                "SELECT e.record_id, r.created_at::text FROM outbox_events AS e "
                "JOIN records AS r ON r.id = e.record_id "
                "WHERE e.payload->>'edit_batch_id' = :batch"
            ),
            {"batch": view["id"]},
        )
        written_in = {row[0]: row[1] for row in found}
    transaction = [written_in[UUID(staged[seq]["record_id"])] for seq in range(11)]
    chunks = sorted(set(transaction))
    assert len(chunks) == 3
    # Packed by each entry's key: {0, a1 + a2, 2}, {3, 4, 5}, {b1 + b2 + b3, 10}.
    assert [chunks.index(stamp) for stamp in transaction] == [0, 0, 0, 1, 1, 1, 0, 2, 2, 2, 2]
    assert max(transaction.count(stamp) for stamp in chunks) <= 4


async def test_a_second_commit_that_planned_the_same_chunk_skips_what_the_first_decided(
    curated: Curated, editor: Caller, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In test 27 the second commit waits in ``_pin`` and then finds nothing pending. Here both
    calls have read the items and checked the same chunk before either writes it (§3.5 item 31:
    "the second waits on L1 or on the batch row, then skips what the first decided")."""
    target = new_uri()
    (target_id,) = await bulk_load(
        db_engine, [thing(target, "Planned twice", types=[PAINTING_TYPE])]
    )
    content = (
        f"id,Title\n{target},Planned twice (updated)\n,Planned twice new 1\n,Planned twice new 2\n"
    ).encode()
    view = await staged_import(curated, editor, content, fmt="csv", mapping=csv_update())
    batch_id = view["id"]
    result_view = await batch_view(curated, editor, batch_id)
    digest = result_view["review_digest"]
    staged = await import_items(curated, editor, batch_id)
    assert [item["kind"] for item in staged] == ["update", "create", "create"]
    created = [UUID(item["record_id"]) for item in staged[1:]]
    park = Park(monkeypatch, import_commit, "_plan_chunk", after=True, calls=2)
    first = asyncio.create_task(commit_service(curated, editor, batch_id, digest, True))
    second = asyncio.create_task(commit_service(curated, editor, batch_id, digest, True))
    try:
        await park.wait()  # both checked the one chunk; neither has locked anything
    finally:
        park.release.set()
    ended = await asyncio.gather(first, second, return_exceptions=True)

    # The call that comes second to the chunk's locks skips the three items; when the first has
    # already marked the batch committed by then, it is 409 instead (as Step 2.8's test 37).
    late = [end for end in ended if isinstance(end, BaseException)]
    results = [end for end in ended if not isinstance(end, BaseException)]
    assert results and len(late) <= 1
    for error in late:
        assert isinstance(error, ApiError) and error.code == errors.WRONG_STATUS, error
    for result in results:
        assert sorted(result.written) == sorted([target_id, *created])
        assert result.refused == [] and result.status.value == "committed"
    items = await import_items(curated, editor, batch_id)
    assert [item["commit_outcome"]["version_after"] for item in items] == [2, 1, 1]
    assert [item["commit_outcome"]["code"] for item in items] == [None, None, None]
    assert await count(db_engine, Record, Record.id.in_(created)) == 2
    assert await count(db_engine, RecordRevision, RecordRevision.record_id.in_(created)) == 2
    (updated,) = await rows(db_engine, Record, Record.id == target_id)
    assert updated.version == 2
    # One event per version written: the update's and the two first publishes.
    assert sorted(
        (event.record_id, event.to_version) for event in await batch_events(db_engine, batch_id)
    ) == sorted([(target_id, 2), (created[0], 1), (created[1], 1)])


# -- 28 -----------------------------------------------------------------------------------------


async def test_chunks_hold_at_most_200_records_and_never_split_a_unit(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    documents: list[dict[str, Any]] = []
    sizes = [1, 3, 150]
    for unit, size in enumerate(sizes):
        for n in range(size):
            more: dict[str, Any] = {}
            if n + 1 < size:
                more["equivalent"] = [{"id": src(f"chunk-{unit}-{n + 1}"), "type": "Person"}]
            documents.append(person_doc(f"Chunk {unit} {n}", src(f"chunk-{unit}-{n}"), **more))
    documents.extend(person_doc(f"Single {n}") for n in range(450 - len(documents)))
    view = await staged_import(curated, editor, jsonl(*documents))

    result = await commit_reviewed(curated, editor, view["id"])

    assert len(result["written"]) == 450
    assert result["chunks"] == 3
    items = await import_items(curated, editor, view["id"])
    async with AsyncSession(db_engine) as session:
        found = await session.execute(
            text(
                "SELECT e.record_id, r.created_at::text FROM outbox_events AS e "
                "JOIN records AS r ON r.id = e.record_id "
                "WHERE e.payload->>'edit_batch_id' = :batch"
            ),
            {"batch": view["id"]},
        )
        xmin = {row[0]: row[1] for row in found}
    per_transaction: dict[str, int] = {}
    for transaction in xmin.values():
        per_transaction[transaction] = per_transaction.get(transaction, 0) + 1
    assert max(per_transaction.values()) <= 200
    assert len(per_transaction) == 3
    units: dict[int, set[str]] = {}
    for item in items:
        units.setdefault(item["unit"], set()).add(xmin[UUID(item["record_id"])])
    assert all(len(transactions) == 1 for transactions in units.values())
    sized = sorted({key: sum(1 for i in items if i["unit"] == key) for key in units}.values())
    assert sized[-2:] == [3, 150]


# -- 29 -----------------------------------------------------------------------------------------


async def test_no_record_published_notices_for_import_versions(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    uris = [new_uri(), new_uri()]
    ids = await bulk_load(
        db_engine, [thing(uri, f"Noticed {n}", types=[]) for n, uri in enumerate(uris)]
    )
    fan = await person_user(db_engine, "Viewer")
    for record_id in ids:
        await add_watch(db_engine, fan, WatchTargetKind.RECORD, record_id)
    content = "id,Title\n" + "".join(f'"{uri}","Renamed {n}"\n' for n, uri in enumerate(uris))
    view = await staged_import(curated, editor, content.encode(), fmt="csv", mapping=csv_update())

    await commit_reviewed(curated, editor, view["id"])

    found = await notes(db_engine, [fan, editor.id])
    assert kinds(found) == [(fan, "batch_committed")]
    assert found[0].payload["batch_kind"] == "import"
    assert found[0].payload["written"] == 2
    assert await notes(db_engine, [fan], "record_published") == []


# -- 30 -----------------------------------------------------------------------------------------


def test_every_import_code_has_an_english_message() -> None:
    messages = json.loads(ERRORS_JSON.read_text())
    assert {key for key in messages if key.startswith("LAE-IMPORT-")} == set(errors.IMPORT_CODES)
    assert len(set(errors.IMPORT_CODES)) == len(errors.IMPORT_CODES)


# -- contract 1.19c ------------------------------------------------------------------------------


async def test_the_concepts_of_a_file_count_for_its_labels(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    """A type of the file is Primary Name by its ``equivalent``: for the label staged and for the
    label stored with it, in one commit."""
    primary, address = src("preferred"), "http://vocab.getty.edu/aat/300404670"
    key = word()  # a name another test has used is a duplicate, and skipped: the concept's too
    concept = {
        **person_doc(f"Preferred terms {key}", primary),
        "type": "Type",
        "equivalent": [{"id": address, "type": "Type", "_label": "preferred terms"}],
    }
    names = [
        {"type": "Name", "content": f"{key}, T."},
        {
            "type": "Name",
            "content": f"Thomas {key}",
            "classified_as": [{"id": primary, "type": "Type", "_label": "Preferred terms"}],
        },
    ]
    person = person_doc(f"Thomas {key}", src("cole"), identified_by=names)
    view = await staged_import(curated, editor, jsonl(concept, person))
    items = await import_items(curated, editor, view["id"])
    assert items[1]["record"]["_label"] == f"Thomas {key}"
    result = await commit_reviewed(curated, editor, view["id"], accept_warnings=True)
    assert result["refused"] == []
    (row,) = await rows(db_engine, EntityLabel, EntityLabel.uri == items[1]["record"]["id"])
    assert (row.labels, row.default_label) == ({"und": f"Thomas {key}"}, f"Thomas {key}")
