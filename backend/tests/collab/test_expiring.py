"""The daily ``expiring_soon`` job: ``draft_expiring`` once per user and epoch (contract 2.9
§3.4 item 18; ADR-0050)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.db.models import UserKind, WatchTargetKind
from lae.scheduler.reaper import notify_expiring
from tests.auth.conftest import Served
from tests.collab.conftest import add_watch, notes, person_user
from tests.publish.conftest import Network, caller, edit, new_draft, person
from tests.publish.test_publish import add_name

TTL_DAYS = 5


async def idle_for(engine: AsyncEngine, record_id: UUID, hours: float) -> None:
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(
            text(
                "UPDATE crdt_drafts SET last_activity_at = now() - make_interval(secs => :s) "
                "WHERE record_id = :id"
            ),
            {"s": hours * 3600, "id": record_id},
        )


async def test_expiring_drafts_tell_their_people_once(
    served: Served, network: Network, db_engine: AsyncEngine
) -> None:
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    editor = await caller(db_engine)
    collaborator = await person_user(db_engine, "Collaborator")
    agent = await person_user(db_engine, "Collaborator", kind=UserKind.AGENT)
    watcher = await person_user(db_engine, "Collaborator")
    viewer = await person_user(db_engine, "Viewer")  # watches, but may not see drafts
    soon, later, expired = [
        (await new_draft(served, editor, "Person", person(name)))[0]
        for name in ("Soon", "Later", "Expired")
    ]
    await edit(network, soon, collaborator, add_name("By a person"))
    await edit(network, soon, agent, add_name("By an agent"))
    for record_id in (soon, later, expired):
        await add_watch(db_engine, watcher, WatchTargetKind.RECORD, record_id)
        await add_watch(db_engine, viewer, WatchTargetKind.RECORD, record_id)
    await idle_for(db_engine, soon, TTL_DAYS * 24 - 12)  # expires in 12 hours
    await idle_for(db_engine, later, TTL_DAYS * 24 - 36)  # in 36 hours
    await idle_for(db_engine, expired, TTL_DAYS * 24 + 1)  # the reaper's, not ours
    everyone = [editor.id, collaborator, agent, watcher, viewer]

    await notify_expiring(sessions, TTL_DAYS)
    await notify_expiring(sessions, TTL_DAYS)  # a second run adds nothing

    rows = await notes(db_engine, everyone, "draft_expiring")
    assert sorted((row.user_id, row.payload["record_id"]) for row in rows) == sorted(
        (user, str(soon)) for user in (editor.id, collaborator, watcher)
    )
    assert {row.payload["draft_epoch"] for row in rows} == {0}
    assert all(row.payload["actor_id"] is None for row in rows)
