"""``draft_started`` through a real ``crdt-ws`` socket (contract 2.9 §3.2 item 11; test 23)."""

from __future__ import annotations

import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from lae.crdt.rooms import FirstEdit
from lae.crdt.server import draft_started_notifier
from lae.db.models import WatchTargetKind
from tests.auth.conftest import create_token
from tests.collab.conftest import add_watch, notes, person_user
from tests.crdt.helpers import (
    YClient,
    crdt_settings,
    create_record,
    eventually,
    running_server,
    sessions_of,
)
from tests.crdt.test_rooms import add_name, names


async def test_a_watcher_is_told_when_someone_starts_editing(
    db_url: str, db_engine: AsyncEngine
) -> None:
    record_id, _ = await create_record(db_engine, draft_epoch=4)
    editor = await person_user(db_engine, "Editor", name="Editor")
    token, _ = await create_token(db_engine, editor, "edit_draft")
    collaborator = await person_user(db_engine, "Collaborator", name="Watcher")
    viewer = await person_user(db_engine, "Viewer", name="Viewer")
    for user in (editor, collaborator, viewer):
        await add_watch(db_engine, user, WatchTargetKind.RECORD, record_id)
    everyone = [editor, collaborator, viewer]

    async with running_server(crdt_settings(db_url)) as server:
        async with YClient(server.ws_url(record_id, token=token, epoch=4)) as client:
            await client.wait_synced()
            assert await notes(db_engine, everyone) == []  # opening is not an edit
            add_name("First")(client.doc)
            await eventually(
                lambda: _count(db_engine, everyone, 1), what="the draft_started notification"
            )
            add_name("Second")(client.doc)

            async def applied() -> bool:
                snapshot = await server.manager.snapshot(record_id)
                return names(snapshot.jsonld)[-1] == "Second"

            await eventually(applied, what="the second update")
            await asyncio.gather(*list(server.manager._first_edit_tasks))
            last_update_id = (await server.manager.snapshot(record_id)).last_update_id

    (row,) = await notes(db_engine, everyone)
    assert (row.user_id, row.event_type) == (collaborator, "draft_started")
    assert row.payload == {"actor_id": str(editor), "record_id": str(record_id), "draft_epoch": 4}

    # Run twice (a duplicate task): the unique index keeps one row per user and epoch.
    notify = draft_started_notifier(sessions_of(db_engine))
    await notify(FirstEdit(record_id, 4, last_update_id, editor))
    assert len(await notes(db_engine, everyone)) == 1


async def _count(engine: AsyncEngine, users: list[UUID], expected: int) -> bool:
    return len(await notes(engine, users)) == expected
