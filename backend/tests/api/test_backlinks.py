"""``GET /api/records/{id}/backlinks`` (Step 2.5; contract 2.5 §2.3, tests 38-39).

``test_backlinks_group_by_predicate_and_count_records`` is marked (QLever) in the contract: it runs
against the store-backed index always and against a real QLever 0.6 when ``LAE_TEST_QLEVER_PORT``
is set (locally only, never in CI).
"""

from __future__ import annotations

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from uuid_utils.compat import uuid7

from tests.api.conftest import ENGLISH, FRENCH
from tests.curation.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    IndexClient,
    StartQLever,
    backend_fixture,
    conn_fixture,
    curated_fixture,
    fresh_index_fixture,
    index_fixture,
    outcome,
    qlever_server_fixture,
    sync,
)
from tests.publish.conftest import caller, new_draft, painting
from tests.sync.conftest import person, publish_new

pytestmark = pytest.mark.usefixtures("fresh_index")

CARRIED_OUT_BY = "http://www.cidoc-crm.org/cidoc-crm/P14_carried_out_by"
MEMBER_OF = "http://www.cidoc-crm.org/cidoc-crm/P107i_is_current_or_former_member_of"


async def test_backlinks_group_by_predicate_and_count_records(
    curated: Curated,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    backend: StartQLever | None,
) -> None:
    if backend is not None:
        curated.qlever = (await backend()).client()
    client = curated.qlever
    assert client is not None
    editor = await caller(db_engine)
    group_id, group = await publish_new(curated.served, editor, person("Workshop"), "Group")
    makers = [
        await publish_new(curated.served, editor, painting(title, group), "HumanMadeObject")
        for title in ("Engine One", "Engine Two")
    ]
    member_template = {
        "_label": "John",
        "identified_by": [
            {"type": "Name", "content": "John", "language": [ENGLISH]},
            {"type": "Name", "content": "Jean", "language": [FRENCH]},
        ],
        "member_of": [{"id": group, "type": "Group"}],
    }
    member_id, member = await publish_new(curated.served, editor, member_template)
    await sync(conn, client)
    # A second node of the first maker pointing at the group, and a node of the group itself.
    await client.update(
        "INSERT DATA { "
        f"<{makers[0][1]}/node/{uuid7()}> <{CARRIED_OUT_BY}> <{group}> . "
        f"<{group}/node/{uuid7()}> <{CARRIED_OUT_BY}> <{group}> . "
        f"<{group}> <{MEMBER_OF}> <{group}> . }}"
    )

    response = await curated.client.get(
        f"/api/records/{group_id}/backlinks",
        headers={**editor.headers, "Accept-Language": "fr, en;q=0.5"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 3
    makers_sorted = sorted(makers, key=lambda pair: pair[1])
    assert body["predicates"] == [
        {
            "predicate": CARRIED_OUT_BY,
            "term": "carried_out_by",
            "count": 2,
            "items": [
                {
                    "uri": uri,
                    "id": str(record_id),
                    "type": "HumanMadeObject",
                    "label": label,
                    "path": "/produced_by/carried_out_by/0",
                }
                for (record_id, uri), label in zip(
                    makers_sorted,
                    [
                        "Engine One" if uri == makers[0][1] else "Engine Two"
                        for _, uri in makers_sorted
                    ],
                    strict=True,
                )
            ],
        },
        {
            "predicate": MEMBER_OF,
            "term": "member_of",
            "count": 1,
            "items": [
                {
                    "uri": member,
                    "id": str(member_id),
                    "type": "Person",
                    "label": "Jean",
                    "path": "/member_of/0",
                }
            ],
        },
    ]

    limited = await curated.client.get(
        f"/api/records/{group_id}/backlinks",
        params={"limit_per_predicate": 1},
        headers=editor.headers,
    )
    first = limited.json()["predicates"][0]
    assert (first["count"], [item["uri"] for item in first["items"]]) == (
        2,
        [makers_sorted[0][1]],
    )
    for bad in (0, 101):
        out_of_range = await curated.client.get(
            f"/api/records/{group_id}/backlinks",
            params={"limit_per_predicate": bad},
            headers=editor.headers,
        )
        assert out_of_range.status_code == 422


async def test_backlinks_permissions_and_errors(curated: Curated, db_engine: AsyncEngine) -> None:
    editor = await caller(db_engine)
    viewer = await caller(db_engine, "Viewer")
    record_id, _ = await publish_new(curated.served, editor, person("Ada"))
    path = f"/api/records/{record_id}/backlinks"

    assert (await curated.client.get(path)).status_code == 401
    seen = await curated.client.get(path, headers=viewer.headers)
    assert seen.status_code == 200
    assert seen.json() == {"predicates": [], "total": 0}
    missing = await curated.client.get(f"/api/records/{uuid7()}/backlinks", headers=viewer.headers)
    assert outcome(missing) == (404, "LAE-REC-001")

    index = curated.qlever
    assert isinstance(index, IndexClient)
    index.failing = True
    failing = await curated.client.get(path, headers=viewer.headers)
    assert outcome(failing) == (503, "LAE-REC-008")
    assert failing.json()["params"] == {"reason": "qlever_unavailable"}
    curated.qlever = None
    absent = await curated.client.get(path, headers=viewer.headers)
    assert outcome(absent) == (503, "LAE-REC-008")
    assert absent.json()["params"] == {"reason": "qlever_not_configured"}

    draft_id, _ = await new_draft(curated.served, editor, "Person", person("Draft"))
    empty = await curated.client.get(f"/api/records/{draft_id}/backlinks", headers=viewer.headers)
    assert empty.json() == {"predicates": [], "total": 0}  # never published: nothing asked
