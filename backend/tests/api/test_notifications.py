"""``/api/notifications`` (contract 2.9 §2.5, §3.4 item 24; test 35,
``test_notifications_are_private``)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.collab.notify import Notice, RecordPublished, emit
from tests.auth.conftest import Served
from tests.publish.conftest import Caller, caller


async def notify(engine: AsyncEngine, users: list[UUID], count: int) -> None:
    """``count`` ``record_published`` notifications to each of ``users``."""
    async with AsyncSession(engine) as session, session.begin():
        await emit(
            session,
            [
                Notice(
                    RecordPublished(actor_id=None, record_id=UUID(int=n + 1), version=n + 1),
                    users=users,
                )
                for n in range(count)
            ],
        )


async def page(served: Served, who: Caller, query: str = "") -> Any:
    response = await served.client.get(f"/api/notifications{query}", headers=who.headers)
    assert response.status_code == 200, response.text
    return response.json()


async def test_notifications_are_private(served: Served, db_engine: AsyncEngine) -> None:
    alice = await caller(db_engine, "Viewer")
    bob = await caller(db_engine, "Viewer")
    await notify(db_engine, [alice.id, bob.id], 3)
    await notify(db_engine, [bob.id], 1)

    mine = await page(served, alice)
    assert mine["unread"] == 3 and len(mine["items"]) == 3
    ids = [item["id"] for item in mine["items"]]
    assert ids == sorted(ids, reverse=True)  # newest first
    assert [item["payload"]["version"] for item in mine["items"]] == [3, 2, 1]
    assert all(item["read_at"] is None for item in mine["items"])
    bobs = [item["id"] for item in (await page(served, bob))["items"]]
    assert not set(ids) & set(bobs) and len(bobs) == 4

    read = await served.client.post(f"/api/notifications/{ids[1]}/read", headers=alice.headers)
    assert read.status_code == 200 and read.json()["read_at"] is not None
    again = await served.client.post(f"/api/notifications/{ids[1]}/read", headers=alice.headers)
    assert again.json()["read_at"] == read.json()["read_at"]  # idempotent: the first read_at

    unread = await page(served, alice, "?unread=1")
    assert [item["id"] for item in unread["items"]] == [ids[0], ids[2]]
    assert unread["unread"] == 2
    assert [
        item["id"] for item in (await page(served, alice, f"?before={ids[0]}&limit=1"))["items"]
    ] == [ids[1]]

    # Another user's id answers exactly as an unknown one.
    for other in (bobs[0], max(bobs) + 1_000_000):
        response = await served.client.post(
            f"/api/notifications/{other}/read", headers=alice.headers
        )
        assert (response.status_code, response.json()["code"]) == (404, "LAE-COLLAB-005")
        assert response.json()["params"] == {"id": other}
    assert (await page(served, bob))["unread"] == 4

    for query in ("?limit=0", "?limit=201", "?before=0"):
        response = await served.client.get(f"/api/notifications{query}", headers=alice.headers)
        assert response.status_code == 422
    assert (await served.client.get("/api/notifications")).status_code == 401
