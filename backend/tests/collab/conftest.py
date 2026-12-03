"""Fixtures and helpers for the Step 2.9 tests (contract ``docs/contracts/2.9-collab-hooks.md``).

The stack is the merge tests' (``tests.merge.conftest``): the real ``api`` and an in-process
real ``crdt-ws`` on the test database (its manager has the first-edit hook), the index the
store-backed ``IndexClient``. Interleavings are forced with events and patched call points,
never with sleeps. Assertions count only the notifications of users a test created.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Collection
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.db.models import Notification, User, UserKind, Watch, WatchTargetKind
from tests.auth.conftest import create_user
from tests.merge.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    CONTEXT,
    Curated,
    IndexClient,
    StartQLever,
    backend_fixture,
    conn,
    curated_fixture,
    editor,
    fresh_index_fixture,
    index_fixture,
    network,
    qlever_server_fixture,
    served,
    sync,
)
from tests.publish.conftest import Caller, validate

FAIL_TRIGGER = "lae_test_notifications_fail"


async def person_user(
    engine: AsyncEngine,
    *roles: str,
    active: bool = True,
    kind: UserKind = UserKind.HUMAN,
    name: str = "Test User",
) -> UUID:
    """A user with ``roles`` (committed); return its id."""
    user_id: UUID = await create_user(engine, *roles, active=active, display_name=name)
    if kind is not UserKind.HUMAN:
        async with AsyncSession(engine) as session:
            user = await session.get(User, user_id)
            assert user is not None
            user.kind = kind
            await session.commit()
    return user_id


async def add_watch(
    engine: AsyncEngine, user_id: UUID, kind: WatchTargetKind, target_id: UUID | str
) -> None:
    """Insert a ``watchlists`` row (no target check)."""
    async with AsyncSession(engine) as session:
        session.add(Watch(user_id=user_id, target_kind=kind, target_id=str(target_id)))
        await session.commit()


async def notes(
    engine: AsyncEngine, users: Collection[UUID], event_type: str | None = None
) -> list[Notification]:
    """The notifications of ``users`` (of ``event_type``), in insertion order."""
    statement = select(Notification).where(Notification.user_id.in_(list(users)))
    if event_type is not None:
        statement = statement.where(Notification.event_type == event_type)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        return list((await session.scalars(statement.order_by(Notification.id))).all())


def kinds(rows: Collection[Notification]) -> list[tuple[UUID, str]]:
    """``(user_id, event_type)`` of each row, sorted."""
    return sorted((row.user_id, row.event_type) for row in rows)


async def accepted_states(
    app: Any, who: Caller, record_id: UUID
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(draft_states, accepted_warnings)`` of a validate answer: every warning accepted."""
    response = await validate(app, who, record_id)
    assert response.status_code == 200, response.text
    body = response.json()
    accepted = [
        {"code": item["code"], "path": item["path"], "record_id": str(record_id)}
        for item in body["items"]
        if item["severity"] == "warning"
    ]
    accepted += [
        {"code": item["code"], "path": item["path"], "record_id": stub}
        for stub, found in body["stubs"].items()
        for item in found["items"]
        if item["severity"] == "warning"
    ]
    return body["draft_states"], accepted


async def publish_accepting(app: Any, who: Caller, record_id: UUID) -> httpx.Response:
    """Validate, then publish with every warning of the answer accepted."""
    states, accepted = await accepted_states(app, who, record_id)
    return await app.client.post(
        f"/api/records/{record_id}/publish",
        json={"summary": "s", "accepted_warnings": accepted, "draft_states": states},
        headers=who.headers,
    )


@pytest.fixture(name="failing_notifications")
async def failing_notifications_fixture(db_engine: AsyncEngine) -> AsyncIterator[None]:
    """Every insert into ``notifications`` raises (a test trigger), until the test ends."""
    async with db_engine.begin() as connection:
        await connection.execute(
            text(
                f"CREATE FUNCTION {FAIL_TRIGGER}() RETURNS trigger LANGUAGE plpgsql AS "
                "$$ BEGIN RAISE EXCEPTION 'notifications refused by a test'; END $$"
            )
        )
        await connection.execute(
            text(
                f"CREATE TRIGGER {FAIL_TRIGGER} BEFORE INSERT ON notifications "
                f"FOR EACH ROW EXECUTE FUNCTION {FAIL_TRIGGER}()"
            )
        )
    try:
        yield
    finally:
        async with db_engine.begin() as connection:
            await connection.execute(text(f"DROP TRIGGER {FAIL_TRIGGER} ON notifications"))
            await connection.execute(text(f"DROP FUNCTION {FAIL_TRIGGER}()"))


__all__ = ["CONTEXT", "Curated", "IndexClient", "StartQLever", "sync"]
