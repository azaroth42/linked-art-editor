"""Publishing after a merge (Step 2.6; contract 2.6 §2.5, §3.6; tests 28-30).

Collect resolves references to merged records (``lae.curation.resolve``); the target re-check
accepts a record's own merged-in records in its ``equivalent`` while their chain still ends at
it; a draft based before ``merge_referrer`` revisions only is published over them
(``base_tolerated``).
"""

from __future__ import annotations

from typing import Any

import asyncpg
import pytest
from sqlalchemy import insert, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.db.models import Record, RecordRevision, RevisionKind
from lae.projection import ops
from lae.publish import service
from lae.publish.service import base_tolerated
from lae.rdf import canonical_ntriples, compress
from tests.curation.conftest import conn_fixture  # noqa: E402, F401  (fixture: conn)
from tests.merge.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    add_alias,
    curated_fixture,
    engine_template,
    fresh_index_fixture,
    index_fixture,
    merged,
    outcome,
    published_person,
    published_referrer,
    sync,
)
from tests.publish.conftest import (
    NO_PRIMARY_NAME,
    Caller,
    caller,
    edit,
    new_draft,
    open_draft,
    publish,
    stored,
    validated_states,
)


@pytest.fixture(name="editor")
async def editor_fixture(db_engine: AsyncEngine) -> Caller:
    return await caller(db_engine)


pytestmark = pytest.mark.usefixtures("fresh_index")


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


def makers(data: dict[str, Any]) -> list[Any]:
    maker_list: list[Any] = data["produced_by"]["carried_out_by"]
    return maker_list


# -- 28: collect resolves references to merged records ------------------------------------------


async def test_publish_resolves_references_to_merged_records(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    c_id, c_uri = await published_person(curated, editor, "Countess")
    alias = f"https://old.example.org/person/{a_id}"
    await add_alias(db_engine, alias, a_id)
    await merged(curated, editor, a_id, b_id)

    draft_id, _ = await new_draft(
        curated.served,
        editor,
        "HumanMadeObject",
        {
            "_label": "Engine",
            "identified_by": [{"type": "Name", "content": "Engine"}],
            "produced_by": {
                "type": "Production",
                "carried_out_by": [
                    {"id": a_uri, "type": "Person", "_label": "Ada (stale)"},
                    {"id": alias, "type": "Person", "_label": "Ada (alias)"},
                ],
            },
        },
    )
    response = await publish(curated.served, editor, draft_id, NO_PRIMARY_NAME)
    assert response.status_code == 200, response.text
    data = (await stored(db_engine, draft_id)).record.data  # type: ignore[union-attr]
    assert makers(data) == [{"id": b_uri, "type": "Person"}, {"id": b_uri, "type": "Person"}]

    # A chain: A → B → C
    await merged(curated, editor, b_id, c_id)
    chained, _ = await new_draft(
        curated.served, editor, "HumanMadeObject", engine_template("Chained", a_uri)
    )
    response = await publish(curated.served, editor, chained, NO_PRIMARY_NAME)
    assert response.status_code == 200, response.text
    data = (await stored(db_engine, chained)).record.data  # type: ignore[union-attr]
    assert makers(data) == [{"id": c_uri, "type": "Person"}]


async def test_diagnostics_paths_agree_with_the_editors_validate(
    curated: Curated, editor: Caller, db_engine: AsyncEngine
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    await merged(curated, editor, a_id, b_id)
    draft_id, _ = await new_draft(
        curated.served,
        editor,
        "HumanMadeObject",
        {
            "_label": "Engine",
            "identified_by": [
                {"type": "Name", "content": "Engine"},
                {"type": "Name", "content": ""},
            ],
            "produced_by": {
                "type": "Production",
                "carried_out_by": [{"id": a_uri, "type": "Person"}],
            },
        },
    )
    validated = await curated.client.post(
        f"/api/records/{draft_id}/draft/validate", headers=editor.headers
    )
    assert validated.status_code == 200, validated.text
    refused = await publish(curated.served, editor, draft_id)
    assert outcome(refused) == (422, "LAE-PUB-003")
    shown = [(d["code"], d["path"]) for d in validated.json()["items"]]
    published = [(d["code"], d["path"]) for d in refused.json()["params"]["records"][str(draft_id)]]
    assert shown == published
    assert ("LAE-RULE-003", "/identified_by/1/content") in shown
    assert not any(code.startswith("LAE-RULE-004") for code, _ in shown)  # merged is not deleted


# -- 29: base_tolerated -------------------------------------------------------------------------


async def test_publish_accepts_a_draft_based_before_merge_rewrites(
    curated: Curated, editor: Caller, network: Any, db_engine: AsyncEngine, conn: asyncpg.Connection
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    c_id, c_uri = await published_person(curated, editor, "Charles")
    d_id, d_uri = await published_person(curated, editor, "Dorothea")
    one_id, _ = await published_referrer(curated, editor, a_uri, title="One")
    two_id, _ = await published_referrer(curated, editor, a_uri, c_uri, title="Two")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    for rid in (one_id, two_id):
        await open_draft(network, rid)
        await edit(network, rid, editor.id, add_name("Edited"))
    await merged(curated, editor, a_id, b_id)
    await merged(curated, editor, c_id, d_id)

    # The draft diff of such a draft compares records.data with the resolved draft.
    diff = await curated.client.post(f"/api/records/{two_id}/draft/diff", headers=editor.headers)
    assert diff.status_code == 200, diff.text
    assert diff.json()["from_version"] == 3
    changes = diff.json()["changes"]
    assert len(changes) == 1 and changes[0]["kind"] == "add_node", changes

    for rid, behind, expected_makers in ((one_id, 1, [b_uri]), (two_id, 2, [b_uri, d_uri])):
        state = await stored(db_engine, rid)
        assert state.record is not None and state.draft is not None
        assert state.record.version - state.draft.base_version == behind
        response = await publish(curated.served, editor, rid, NO_PRIMARY_NAME)
        assert response.status_code == 200, response.text
        after = await stored(db_engine, rid)
        assert after.record is not None and after.record.version == behind + 2
        assert after.revision(behind + 2).kind is RevisionKind.PUBLISH
        assert [m["id"] for m in makers(after.record.data)] == expected_makers
        assert [n["content"] for n in after.record.data["identified_by"]][-1] == "Edited"


@pytest.mark.parametrize(
    "kind",
    [RevisionKind.PUBLISH, RevisionKind.MERGE_TARGET, RevisionKind.UNMERGE_REFERRER],
)
async def test_any_other_revision_kind_is_not_tolerated(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    kind: RevisionKind,
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    r_id, _ = await published_referrer(curated, editor, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    await open_draft(network, r_id)
    await edit(network, r_id, editor.id, add_name("Edited"))
    await merged(curated, editor, a_id, b_id)
    async with AsyncSession(db_engine) as session:  # a version 3 of another kind, inserted
        await session.execute(
            insert(RecordRevision).values(
                record_id=r_id,
                version=3,
                kind=kind,
                ntriples_zstd=compress(canonical_ntriples(())),
                jsonld_zstd=compress(b"{}"),
                context_version=1,
            )
        )
        await session.execute(update(Record).where(Record.id == r_id).values(version=3))
        await session.commit()
        assert not await base_tolerated(session, r_id, 1, 3)
        assert await base_tolerated(session, r_id, 1, 2)
        assert not await base_tolerated(session, r_id, 2, 2)
        assert not await base_tolerated(session, r_id, 3, 2)
        assert not await base_tolerated(session, r_id, 0, 2)  # no revision 1 of that kind
    response = await publish(curated.served, editor, r_id, NO_PRIMARY_NAME)
    assert outcome(response) == (409, "LAE-PUB-006")
    assert response.json()["params"] == {"id": str(r_id), "base_version": 1, "version": 3}
    diff = await curated.client.post(f"/api/records/{r_id}/draft/diff", headers=editor.headers)
    assert outcome(diff) == (409, "LAE-PUB-006")


async def test_a_missing_revision_is_not_tolerated(
    curated: Curated, editor: Caller, network: Any, db_engine: AsyncEngine
) -> None:
    """A gap (a version without a revision row) is never read as a merge rewrite."""
    r_id, _ = await published_person(curated, editor, "Ada")
    await open_draft(network, r_id)
    async with AsyncSession(db_engine) as session:
        await session.execute(update(Record).where(Record.id == r_id).values(version=2))
        await session.commit()
        assert not await base_tolerated(session, r_id, 1, 2)
    await edit(network, r_id, editor.id, add_name("Edited"))
    assert outcome(await publish(curated.served, editor, r_id)) == (409, "LAE-PUB-006")


# -- 30: the target's own equivalent ------------------------------------------------------------


async def test_the_merge_target_publishes_with_its_equivalent(
    curated: Curated,
    editor: Caller,
    network: Any,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, _ = await published_person(curated, editor, "Augusta")
    c_id, _ = await published_person(curated, editor, "Elsewhere")
    await merged(curated, editor, a_id, b_id)
    await open_draft(network, b_id)
    await edit(network, b_id, editor.id, add_name("Lady Lovelace"))
    response = await publish(curated.served, editor, b_id)
    assert response.status_code == 200, response.text
    b = (await stored(db_engine, b_id)).record
    assert b is not None
    assert {"id": a_uri, "type": "Person", "_label": "Ada"} in b.data["equivalent"]

    # The chain of A changed between collect and the locks (simulated): A now ends at C.
    await open_draft(network, b_id)
    await edit(network, b_id, editor.id, add_name("Again"))
    real = service._validate

    async def moved(*args: Any, **kwargs: Any) -> Any:
        result = await real(*args, **kwargs)
        async with AsyncSession(db_engine) as session:
            await session.execute(update(Record).where(Record.id == a_id).values(merged_into=c_id))
            await session.commit()
        return result

    states = await validated_states(curated.served, editor, b_id)  # before the hook is armed
    monkeypatch.setattr(service, "_validate", moved)
    refused = await publish(curated.served, editor, b_id, draft_states=states)
    assert outcome(refused) == (409, "LAE-PUB-007")
    assert refused.json()["params"] == {"id": str(a_id), "status": "merged", "version": 2}
    assert (await stored(db_engine, b_id)).record.version == 3  # type: ignore[union-attr]
