"""Comment threads and mentions (contract 2.9 §2.5, §3.4 items 19-21; tests 33-34)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.collab.errors import COLLAB_CODES
from lae.db.models import Comment, UserKind
from tests.auth.conftest import Served
from tests.collab.conftest import notes, person_user
from tests.publish.conftest import Caller, Network, caller, new_draft

ERRORS_JSON = Path(__file__).resolve().parents[3] / "frontend/public/locales/en/errors.json"

DIMENSION_TEMPLATE: dict[str, Any] = {
    "_label": "Engine",
    "identified_by": [{"type": "Name", "content": "Engine"}],
    "dimension": [
        {
            "type": "Dimension",
            "value": 12,
            "unit": {"id": "http://vocab.getty.edu/aat/300379098", "type": "MeasurementUnit"},
        }
    ],
}


async def with_dimension(served: Served, network: Network, who: Caller) -> tuple[UUID, str, str]:
    """A record with a Dimension; ``(id, uri, the Dimension's node IRI)``."""
    record_id, uri = await new_draft(served, who, "HumanMadeObject", DIMENSION_TEMPLATE)
    snapshot = await network.rooms.snapshot(record_id)
    return record_id, uri, snapshot.jsonld["dimension"][0]["id"]


async def open_thread(
    served: Served, who: Caller, record_id: UUID, anchor: str, mentions: list[Any] | None = None
) -> Any:
    return await served.client.post(
        f"/api/records/{record_id}/threads",
        json={
            "anchor_iri": anchor,
            "body": "Is this right?",
            "mentions": [str(m) for m in mentions or []],
        },
        headers=who.headers,
    )


async def comment(
    served: Served, who: Caller, thread_id: str, mentions: list[Any] | None = None
) -> Any:
    return await served.client.post(
        f"/api/threads/{thread_id}/comments",
        json={"body": "A reply", "mentions": [str(m) for m in mentions or []]},
        headers=who.headers,
    )


async def comment_count(engine: AsyncEngine, thread_id: str) -> int:
    async with AsyncSession(engine) as session:
        return int(
            await session.scalar(
                select(func.count()).select_from(Comment).where(Comment.thread_id == thread_id)
            )
            or 0
        )


# -- 33 ---------------------------------------------------------------------------------------


async def test_thread_lifecycle(served: Served, network: Network, db_engine: AsyncEngine) -> None:
    editor = await caller(db_engine)
    collaborator = await caller(db_engine, "Collaborator")
    record_id, uri, dimension = await with_dimension(served, network, editor)
    other_id, other_uri, other_dimension = await with_dimension(served, network, editor)
    assert dimension.startswith(f"{uri}/node/")

    on_record = await open_thread(served, editor, record_id, uri)
    on_dimension = await open_thread(served, collaborator, record_id, dimension)
    assert on_record.status_code == on_dimension.status_code == 201, on_dimension.text
    thread = on_dimension.json()
    assert (thread["anchor_iri"], thread["status"], thread["created_by"]) == (
        dimension,
        "open",
        str(collaborator.id),
    )
    assert [item["body"] for item in thread["comments"]] == ["Is this right?"]

    reply = await comment(served, editor, thread["id"])
    assert reply.status_code == 201, reply.text
    assert reply.json()["author_id"] == str(editor.id)

    listed = await served.client.get(f"/api/records/{record_id}/threads", headers=editor.headers)
    assert listed.status_code == 200
    assert [(t["anchor_iri"], len(t["comments"])) for t in listed.json()] == [
        (uri, 1),
        (dimension, 2),
    ]

    resolved = await served.client.post(
        f"/api/threads/{thread['id']}/resolve", headers=collaborator.headers
    )
    assert resolved.status_code == 200
    assert (resolved.json()["status"], resolved.json()["resolved_by"]) == (
        "resolved",
        str(collaborator.id),
    )
    again = await served.client.post(f"/api/threads/{thread['id']}/resolve", headers=editor.headers)
    assert again.json()["resolved_by"] == str(collaborator.id)  # idempotent: kept as it was

    late = await comment(served, editor, thread["id"])
    assert (late.status_code, late.json()["code"]) == (409, "LAE-COLLAB-006")
    assert await comment_count(db_engine, thread["id"]) == 2

    for anchor in (other_uri, other_dimension, f"{uri}/node/", "https://elsewhere.example/x"):
        refused = await open_thread(served, editor, record_id, anchor)
        assert (refused.status_code, refused.json()["code"]) == (422, "LAE-COLLAB-004"), anchor

    unknown = await comment(served, editor, str(uuid7()))
    assert (unknown.status_code, unknown.json()["code"]) == (404, "LAE-COLLAB-001")
    missing = await open_thread(served, editor, uuid7(), uri)
    assert (missing.status_code, missing.json()["code"]) == (404, "LAE-REC-001")
    assert other_id != record_id


async def test_threads_need_edit_draft(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    viewer = await caller(db_engine, "Viewer")
    record_id, uri, _ = await with_dimension(served, network, editor)
    thread = (await open_thread(served, editor, record_id, uri)).json()
    calls = [
        served.client.get(f"/api/records/{record_id}/threads", headers=viewer.headers),
        open_thread(served, viewer, record_id, uri),
        comment(served, viewer, thread["id"]),
        served.client.post(f"/api/threads/{thread['id']}/resolve", headers=viewer.headers),
        served.client.get("/api/mentions/users?q=a", headers=viewer.headers),
    ]
    for call in calls:
        response = await call
        assert (response.status_code, response.json()["code"]) == (403, "LAE-AUTH-001")
    anonymous = await served.client.get(f"/api/records/{record_id}/threads")
    assert anonymous.status_code == 401


# -- 34 ---------------------------------------------------------------------------------------


async def test_a_mention_notifies_the_mentioned_user(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    mentioned = await person_user(db_engine, "Collaborator", name="Mentioned")
    agent = await person_user(db_engine, "Collaborator", kind=UserKind.AGENT, name="Agent")
    inactive = await person_user(db_engine, "Collaborator", active=False)
    viewer = await person_user(db_engine, "Viewer")
    record_id, uri, dimension = await with_dimension(served, network, editor)
    everyone = [editor.id, mentioned, agent, inactive, viewer]

    opened = await open_thread(
        served, editor, record_id, dimension, [mentioned, mentioned, editor.id, agent]
    )
    assert opened.status_code == 201, opened.text
    thread = opened.json()
    first = thread["comments"][0]
    assert first["mentions"] == [str(mentioned), str(editor.id), str(agent)]  # distinct, in order
    (row,) = await notes(db_engine, everyone)  # not the author, not the agent, once
    assert (row.user_id, row.event_type) == (mentioned, "mention")
    assert row.payload == {
        "actor_id": str(editor.id),
        "record_id": str(record_id),
        "thread_id": thread["id"],
        "comment_id": first["id"],
    }

    for bad in (uuid7(), inactive, viewer):
        refused = await comment(served, editor, thread["id"], [mentioned, bad])
        assert (refused.status_code, refused.json()["code"]) == (422, "LAE-COLLAB-002")
        assert refused.json()["params"]["ids"] == [str(bad)]
    too_many = await comment(served, editor, thread["id"], [uuid7() for _ in range(21)])
    assert (too_many.status_code, too_many.json()["code"]) == (422, "LAE-COLLAB-003")
    refused_thread = await open_thread(served, editor, record_id, uri, [str(viewer)])
    assert refused_thread.status_code == 422
    assert await comment_count(db_engine, thread["id"]) == 1
    assert len(await notes(db_engine, everyone)) == 1

    self_only = await comment(served, editor, thread["id"], [editor.id])
    assert self_only.status_code == 201
    assert len(await notes(db_engine, everyone)) == 1


async def test_the_mention_picker_lists_people_who_may_edit(
    served: Served, db_engine: AsyncEngine
) -> None:
    editor = await caller(db_engine)
    tag = uuid7().hex[:10]
    found = await person_user(db_engine, "Collaborator", name=f"Pick {tag} Collaborator")
    await person_user(db_engine, "Viewer", name=f"Pick {tag} Viewer")
    await person_user(db_engine, "Collaborator", active=False, name=f"Pick {tag} Gone")
    await person_user(db_engine, "Collaborator", kind=UserKind.AGENT, name=f"Pick {tag} Agent")

    response = await served.client.get(f"/api/mentions/users?q={tag}", headers=editor.headers)
    assert response.status_code == 200
    assert response.json() == [{"id": str(found), "display_name": f"Pick {tag} Collaborator"}]


@pytest.mark.parametrize("length", [0, 10_001])
async def test_a_comment_body_is_bounded(
    served: Served, network: Network, db_engine: AsyncEngine, length: int
) -> None:
    editor = await caller(db_engine)
    record_id, uri, _ = await with_dimension(served, network, editor)
    response = await served.client.post(
        f"/api/records/{record_id}/threads",
        json={"anchor_iri": uri, "body": "x" * length, "mentions": []},
        headers=editor.headers,
    )
    assert response.status_code == 422


def test_every_collab_code_has_a_message() -> None:
    messages = json.loads(ERRORS_JSON.read_text())
    assert {key for key in messages if key.startswith("LAE-COLLAB-")} == set(COLLAB_CODES)
    assert list(COLLAB_CODES) == [f"LAE-COLLAB-{n:03d}" for n in range(1, len(COLLAB_CODES) + 1)]
