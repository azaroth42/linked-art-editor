"""The merge endpoints (Step 2.6; contract 2.6 §2.6, §2.7; test 37)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.curation.merge_errors import MERGE_CODES
from tests.merge.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    conn,
    curated_fixture,
    editor,
    fingerprint,
    fresh_index_fixture,
    index_fixture,
    merge,
    merged,
    outcome,
    published_person,
    published_referrer,
    sync,
    unmerge,
)
from tests.publish.conftest import Caller, caller

ERRORS_JSON = Path(__file__).resolve().parents[3] / "frontend/public/locales/en/errors.json"

pytestmark = pytest.mark.usefixtures("fresh_index")


def test_every_code_has_an_english_message() -> None:
    messages: dict[str, str] = json.loads(ERRORS_JSON.read_text())
    assert {key for key in messages if key.startswith("LAE-MERGE-")} == set(MERGE_CODES)
    for code in MERGE_CODES:
        assert messages[code].strip(), code
    assert len(MERGE_CODES) == 15
    assert list(MERGE_CODES) == [f"LAE-MERGE-{n:03d}" for n in range(1, 16)]


async def test_merge_endpoints(
    curated: Curated,
    editor: Caller,  # noqa: F811
    db_engine: AsyncEngine,
    db_url: str,
    conn: asyncpg.Connection,  # noqa: F811
) -> None:
    a_id, a_uri = await published_person(curated, editor, "Ada")
    b_id, b_uri = await published_person(curated, editor, "Augusta")
    r_id, _ = await published_referrer(curated, editor, a_uri)
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    ids = (a_id, b_id, r_id)
    before = await fingerprint(db_url, ids)

    # ?plan=1 writes nothing and answers the plan
    plan = await merge(curated, editor, a_id, b_id, plan=True)
    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert (body["source_id"], body["target_id"], body["type"]) == (str(a_id), str(b_id), "Person")
    assert (body["source_version"], body["target_version"], body["referrers"]) == (1, 1, 1)
    assert body["field_plan"] == {"identified_by": "both"}
    assert body["blocking"] == []
    assert await fingerprint(db_url, ids) == before

    # The versions of the previewed plan are checked before anything is locked.
    stale = await merge(curated, editor, a_id, b_id, versions=(2, 1))
    assert outcome(stale) == (409, "LAE-MERGE-006")
    assert stale.json()["params"] == {
        "id": str(a_id),
        "expected_version": 2,
        "version": 1,
        "status": "active",
    }
    assert await fingerprint(db_url, ids) == before
    first = await merge(curated, editor, a_id, b_id, versions=(1, 1))
    assert first.status_code == 200, first.text
    result: dict[str, Any] = first.json()
    assert set(result) == {
        "merge_batch_id",
        "source_version",
        "target_version",
        "referrers",
        "kept_drafts",
        "discarded_drafts",
    }

    # A later merge into the same target, then the listing.
    c_id, _ = await published_person(curated, editor, "Countess")
    second = await merged(curated, editor, c_id, b_id)
    viewer = await caller(db_engine, "Viewer")
    for record_id, expected in (
        (b_id, [second["merge_batch_id"], result["merge_batch_id"]]),  # newest first
        (a_id, [result["merge_batch_id"]]),
        (c_id, [second["merge_batch_id"]]),
        (r_id, []),
    ):
        listed = await curated.client.get(
            "/api/merge-batches", params={"record_id": str(record_id)}, headers=viewer.headers
        )
        assert listed.status_code == 200, listed.text
        assert [item["id"] for item in listed.json()] == expected
    (entry,) = (
        await curated.client.get(
            "/api/merge-batches", params={"record_id": str(a_id)}, headers=viewer.headers
        )
    ).json()
    assert entry["source_record_id"] == str(a_id) and entry["source_uri"] == a_uri
    assert entry["target_record_id"] == str(b_id) and entry["target_uri"] == b_uri
    assert entry["executed_by"] == str(editor.id)
    assert (entry["reverted_at"], entry["reverted_by"], entry["referrers"]) == (None, None, 1)
    anonymous = await curated.client.get("/api/merge-batches", params={"record_id": str(a_id)})
    assert anonymous.status_code == 401
    missing = await curated.client.get("/api/merge-batches", headers=viewer.headers)
    assert missing.status_code == 422

    # Unmerge: plan, permission, the real thing, then the listing shows it.
    assert outcome(await unmerge(curated, viewer, second["merge_batch_id"])) == (
        403,
        "LAE-AUTH-001",
    )
    dry = await unmerge(curated, editor, second["merge_batch_id"], plan=True)
    assert dry.status_code == 200 and dry.json()["reverted_at"] is None
    done = await unmerge(curated, editor, second["merge_batch_id"])
    assert done.status_code == 200 and done.json()["reverted_at"] is not None
    (entry,) = (
        await curated.client.get(
            "/api/merge-batches", params={"record_id": str(c_id)}, headers=viewer.headers
        )
    ).json()
    assert entry["reverted_by"] == str(editor.id) and entry["reverted_at"] is not None
    anonymous_unmerge = await curated.client.post(
        f"/api/merge-batches/{result['merge_batch_id']}/unmerge", json={}
    )
    assert anonymous_unmerge.status_code == 401
