"""``GET /api/users/names``: user ids to display names (issue #216)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.api.users import MAX_IDS, TOO_MANY_IDS, USER_CODES
from lae.auth.permissions import ROLE_PERMISSIONS
from lae.db.models import User, UserKind
from lae.projection import ops
from lae.validation.diagnostics import ERRORS_JSON
from tests.api.conftest import (
    AAT,
    Network,
    auth_headers,
    id_of,
    insert_record,
    new_uri,
    titled_record,
)
from tests.auth.conftest import Served, create_user
from tests.publish.conftest import caller, edit, open_draft, publish

NAMES = "/api/users/names"
USERS_HOOK = Path(__file__).resolve().parents[3] / "frontend" / "src" / "api" / "hooks" / "users.ts"


def ids_query(*ids: Any) -> list[tuple[str, str]]:
    """``ids=…`` repeated, as the frontend's client sends them."""
    return [("ids", str(user_id)) for user_id in ids]


async def named_user(
    engine: AsyncEngine,
    display_name: str,
    *,
    email: str | None = None,
    kind: UserKind = UserKind.HUMAN,
    active: bool = True,
) -> UUID:
    """A user with ``display_name`` (and the other attributes given); return its id."""
    user_id: UUID = await create_user(engine, "Viewer", display_name=display_name, active=active)
    async with AsyncSession(engine) as session:
        user = await session.get(User, user_id)
        assert user is not None
        user.email = email
        user.kind = kind
        await session.commit()
    return user_id


# --- unit -------------------------------------------------------------------------------------


def test_user_codes_have_english_messages() -> None:
    messages: dict[str, str] = json.loads(ERRORS_JSON.read_text())
    assert {key for key in messages if key.startswith("LAE-USER-")} == set(USER_CODES)
    assert "{max}" in messages[TOO_MANY_IDS] and "{count}" in messages[TOO_MANY_IDS]


def test_the_browser_splits_lists_at_the_same_bound() -> None:
    match = re.search(r"export const MAX_USER_IDS = (\d+);", USERS_HOOK.read_text())
    assert match is not None
    assert int(match.group(1)) == MAX_IDS


# --- integration ------------------------------------------------------------------------------


async def test_names_known_unknown_and_deleted_users(
    served: Served, db_engine: AsyncEngine
) -> None:
    ada = await named_user(db_engine, "Ada Lovelace", email="ada@example.org")
    gone = await named_user(db_engine, "Gone Away")
    async with AsyncSession(db_engine) as session:
        await session.execute(delete(User).where(User.id == gone))
        await session.commit()
    unknown = uuid7()
    headers = await auth_headers(db_engine, "Viewer")

    response = await served.client.get(
        NAMES, params=ids_query(ada, unknown, gone, ada), headers=headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # Every distinct id once, in the order asked; nothing about the user but the name.
    assert body == {str(ada): "Ada Lovelace", str(unknown): None, str(gone): None}
    assert list(body) == [str(ada), str(unknown), str(gone)]
    assert "ada@example.org" not in response.text


async def test_deactivated_users_and_agents_keep_their_names(
    served: Served, db_engine: AsyncEngine
) -> None:
    former = await named_user(db_engine, "Former Colleague", active=False)
    agent = await named_user(db_engine, "Cataloguing Agent", kind=UserKind.AGENT)
    headers = await auth_headers(db_engine, "Viewer")
    response = await served.client.get(NAMES, params=ids_query(former, agent), headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {str(former): "Former Colleague", str(agent): "Cataloguing Agent"}


async def test_no_ids_is_an_empty_map(served: Served, db_engine: AsyncEngine) -> None:
    response = await served.client.get(NAMES, headers=await auth_headers(db_engine, "Viewer"))
    assert response.status_code == 200, response.text
    assert response.json() == {}


@pytest.mark.parametrize("role", sorted(ROLE_PERMISSIONS))
async def test_every_role_may_ask(served: Served, db_engine: AsyncEngine, role: str) -> None:
    ada = await named_user(db_engine, "Ada Lovelace")
    headers = await auth_headers(db_engine, role)  # a token without any scope
    response = await served.client.get(NAMES, params=ids_query(ada), headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {str(ada): "Ada Lovelace"}


async def test_anonymous_callers_are_refused(served: Served, db_engine: AsyncEngine) -> None:
    ada = await named_user(db_engine, "Ada Lovelace")
    response = await served.client.get(NAMES, params=ids_query(ada))
    assert response.status_code == 401
    assert response.json()["code"] == "LAE-AUTH-002"
    assert "Ada" not in response.text


async def test_at_most_max_ids_distinct_ids(served: Served, db_engine: AsyncEngine) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    ids = [uuid7() for _ in range(MAX_IDS)]

    exactly = await served.client.get(NAMES, params=ids_query(*ids), headers=headers)
    assert exactly.status_code == 200, exactly.text
    assert len(exactly.json()) == MAX_IDS

    # Repeats count once.
    repeated = await served.client.get(NAMES, params=ids_query(*ids, ids[0]), headers=headers)
    assert repeated.status_code == 200, repeated.text

    over = await served.client.get(NAMES, params=ids_query(*ids, uuid7()), headers=headers)
    assert over.status_code == 422
    assert over.json() == {
        "code": TOO_MANY_IDS,
        "path": NAMES,
        "params": {"max": MAX_IDS, "count": MAX_IDS + 1},
    }


async def test_a_malformed_id_is_refused(served: Served, db_engine: AsyncEngine) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    response = await served.client.get(NAMES, params={"ids": "not-a-uuid"}, headers=headers)
    assert response.status_code == 422


async def test_names_the_publisher_of_a_published_version(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    """The revision list's ``published_by`` resolves to the publisher's name."""
    who = await caller(db_engine)
    async with AsyncSession(db_engine) as session:
        user = await session.get(User, who.id)
        assert user is not None
        user.display_name = "Grace Hopper"
        await session.commit()
    uri = new_uri()
    await insert_record(db_engine, titled_record(uri, "First", "Premier", f"{AAT}300033618"))
    record_id = id_of(uri)
    await open_draft(network, record_id)
    await edit(
        network,
        record_id,
        who.id,
        lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": "Second"}),
    )
    assert (await publish(served, who, record_id)).status_code == 200

    viewer = await auth_headers(db_engine, "Viewer")
    revisions = await served.client.get(f"/api/records/{record_id}/revisions", headers=viewer)
    publishers = [r["published_by"] for r in revisions.json()]
    assert publishers[-1] == str(who.id)
    response = await served.client.get(
        NAMES, params=ids_query(*[p for p in publishers if p is not None]), headers=viewer
    )
    assert response.json()[str(who.id)] == "Grace Hopper"
