"""Watches (contract 2.9 §2.5; test 35, ``test_watch_is_idempotent``)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.db.models import Vocabulary, Watch
from tests.auth.conftest import Served
from tests.batch.conftest import a_set, bulk_load, new_uri
from tests.publish.conftest import Caller, Network, caller, new_draft, person


async def watch_rows(engine: AsyncEngine, who: Caller) -> int:
    async with AsyncSession(engine) as session:
        return int(
            await session.scalar(
                select(func.count()).select_from(Watch).where(Watch.user_id == who.id)
            )
            or 0
        )


async def watched(served: Served, who: Caller, query: str = "") -> list[tuple[str, str]]:
    response = await served.client.get(f"/api/watch{query}", headers=who.headers)
    assert response.status_code == 200, response.text
    return sorted((item["target_kind"], item["target_id"]) for item in response.json())


async def put(served: Served, who: Caller, kind: str, target: Any) -> Any:
    return await served.client.put(f"/api/watch/{kind}/{target}", headers=who.headers)


async def test_watch_is_idempotent(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    viewer = await caller(db_engine, "Viewer")  # any signed-in user may watch
    record_id, _ = await new_draft(served, await caller(db_engine), "Person", person())
    (set_id,) = await bulk_load(db_engine, [a_set(new_uri(), "Prints")])

    for _ in range(2):
        assert (await put(served, viewer, "record", record_id)).status_code == 204
        assert (await put(served, viewer, "set", set_id)).status_code == 204
    # The same id in another spelling is the same target.
    assert (await put(served, viewer, "record", str(record_id).upper())).status_code == 204
    assert await watch_rows(db_engine, viewer) == 2
    assert await watched(served, viewer) == sorted(
        [("record", str(record_id)), ("set", str(set_id))]
    )
    assert await watched(served, viewer, f"?kind=record&id={record_id}") == [
        ("record", str(record_id))
    ]
    assert await watched(served, viewer, f"?kind=set&id={record_id}") == []

    for _ in range(2):
        response = await served.client.delete(
            f"/api/watch/record/{record_id}", headers=viewer.headers
        )
        assert response.status_code == 204
    assert await watched(served, viewer) == [("set", str(set_id))]


async def test_a_watch_names_an_existing_target(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    viewer = await caller(db_engine, "Viewer")
    record_id, _ = await new_draft(served, await caller(db_engine), "Person", person())
    async with AsyncSession(db_engine) as session:
        vocabulary = await session.scalar(select(Vocabulary.id).limit(1))

    refusals = [
        ("record", uuid7()),
        ("record", "not-a-uuid"),
        ("set", record_id),  # a Person is not a Set
        ("vocabulary", "no-such-value-set"),
    ]
    for kind, target in refusals:
        response = await put(served, viewer, kind, target)
        assert (response.status_code, response.json()["code"]) == (404, "LAE-COLLAB-007")
        assert response.json()["params"]["kind"] == kind
    assert (await put(served, viewer, "agent", record_id)).status_code == 422
    if vocabulary is not None:
        assert (await put(served, viewer, "vocabulary", vocabulary)).status_code == 204
        assert ("vocabulary", vocabulary) in await watched(served, viewer)
    anonymous = await served.client.put(f"/api/watch/record/{record_id}")
    assert anonymous.status_code == 401
