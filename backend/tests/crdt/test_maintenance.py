"""Maintenance mode in ``crdt-ws`` and its ``/ws/system`` channel (Phase 2 Step 2.17).

The rooms' write gate is ``SettingsStore.maintenance_mode`` (a cache of ``CACHE_SECONDS``); the
tests write the setting in the database and then make the broadcast ``api`` makes after a
change, which drops ``crdt-ws``'s snapshot at once.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from lae.crdt.client import CrdtWsClient, CrdtWsError
from lae.crdt.system import SystemMessage
from lae.ops.errors import MAINTENANCE
from lae.projection import ops
from lae.settings import Settings
from tests.auth.conftest import create_token, create_user
from tests.crdt.helpers import (
    INTERNAL_TOKEN,
    YClient,
    change,
    crdt_settings,
    create_record,
    eventually,
    replica_of,
    running_server,
    update_count,
)
from tests.ops.support import reset_settings, set_setting


@pytest.fixture
async def settings_reset(db_engine: AsyncEngine) -> AsyncIterator[None]:
    yield
    await reset_settings(db_engine)


def names(jsonld: dict[str, Any]) -> list[str]:
    return [name["content"] for name in jsonld["identified_by"]]


async def editor_token(engine: AsyncEngine, role: str = "Editor") -> str:
    user_id = await create_user(engine, role)
    token, _ = await create_token(engine, user_id, "edit_draft", "publish")
    return token


async def switch(engine: AsyncEngine, http: httpx.AsyncClient, server_url: str, on: bool) -> int:
    """Write ``maintenance_mode`` and broadcast it as ``api`` does; return the delivered count."""
    await set_setting(engine, "maintenance_mode", on)
    client = CrdtWsClient(http, server_url, INTERNAL_TOKEN)
    message = SystemMessage(
        type="maintenance", payload={"maintenance_mode": on, "maintenance_banner": {}}
    )
    return await client.broadcast(message)


@pytest.mark.usefixtures("settings_reset")
async def test_updates_are_dropped_in_maintenance_and_come_back_after(
    db_url: str, db_engine: AsyncEngine
) -> None:
    record_id, _ = await create_record(db_engine)
    token = await editor_token(db_engine)
    async with (
        running_server(crdt_settings(db_url)) as server,
        httpx.AsyncClient() as http,
    ):
        client = YClient(server.ws_url(record_id, token=token, epoch=0))
        await client.connect()
        await client.wait_synced()
        await switch(db_engine, http, server.http_url, True)

        ops.add_node(client.doc, "identified_by", {"type": "Name", "content": "In maintenance"})
        await eventually(lambda: client.system == [{"type": "maintenance"}], what="typed message")
        ops.add_node(client.doc, "identified_by", {"type": "Name", "content": "Second"})
        await asyncio.sleep(0.2)
        # Dropped before any work: nothing persisted, nothing applied; told once.
        assert await update_count(db_engine, record_id) == 0
        assert names((await server.manager.snapshot(record_id)).jsonld) == ["First name"]
        assert client.system == [{"type": "maintenance"}]
        assert not client.closed.is_set()

        # The end of maintenance closes the paused socket with 4100; the reconnect's sync
        # step 2 carries the dropped edits (invariant 9).
        await switch(db_engine, http, server.http_url, False)
        assert await client.wait_closed() == (4100, "resync")
        await client.connect()
        await client.wait_synced()

        async def stored() -> bool:
            snapshot = await server.manager.snapshot(record_id)
            return names(snapshot.jsonld) == ["First name", "In maintenance", "Second"]

        await eventually(stored, what="dropped edits stored after maintenance")
        await client.close()


@pytest.mark.usefixtures("settings_reset")
async def test_a_paused_socket_resyncs_on_its_next_update_without_the_broadcast(
    db_url: str, db_engine: AsyncEngine
) -> None:
    record_id, _ = await create_record(db_engine)
    token = await editor_token(db_engine)
    async with (
        running_server(crdt_settings(db_url)) as server,
        httpx.AsyncClient() as http,
    ):
        client = YClient(server.ws_url(record_id, token=token, epoch=0))
        await client.connect()
        await client.wait_synced()
        await switch(db_engine, http, server.http_url, True)
        ops.add_node(client.doc, "identified_by", {"type": "Name", "content": "Dropped"})
        await eventually(lambda: client.system == [{"type": "maintenance"}], what="typed message")
        # Maintenance ends without a broadcast reaching crdt-ws: the cache expires.
        await set_setting(db_engine, "maintenance_mode", False)
        server.app.state.settings_store.invalidate()
        ops.add_node(client.doc, "identified_by", {"type": "Name", "content": "Later"})
        assert await client.wait_closed() == (4100, "resync")
        assert await update_count(db_engine, record_id) == 0
        await client.connect()
        await client.wait_synced()

        async def stored() -> bool:
            snapshot = await server.manager.snapshot(record_id)
            return names(snapshot.jsonld) == ["First name", "Dropped", "Later"]

        await eventually(stored, what="both edits stored")
        await client.close()


@pytest.mark.usefixtures("settings_reset")
async def test_internal_apply_is_refused_in_maintenance(
    db_url: str, db_engine: AsyncEngine
) -> None:
    record_id, _ = await create_record(db_engine)
    token = await editor_token(db_engine)
    async with (
        running_server(crdt_settings(db_url)) as server,
        httpx.AsyncClient() as http,
    ):
        async with YClient(server.ws_url(record_id, token=token, epoch=0)) as client:
            await client.wait_synced()
            replica = replica_of(client.doc)
        await switch(db_engine, http, server.http_url, True)
        update = change(
            replica,
            lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": "X"}),
        )
        rpc = CrdtWsClient(http, server.http_url, INTERNAL_TOKEN)
        with pytest.raises(CrdtWsError) as refused:
            await rpc.apply_update(record_id, update, None)
        assert refused.value.status_code == 503
        assert refused.value.code == MAINTENANCE
        assert await update_count(db_engine, record_id) == 0


async def test_system_channel_needs_a_user(db_url: str) -> None:
    async with running_server(crdt_settings(db_url)) as server:
        async with connect(f"ws://127.0.0.1:{server.port}/ws/system") as ws:
            with pytest.raises(ConnectionClosed):
                await asyncio.wait_for(ws.recv(), 5)
            assert ws.close_code == 4401
        # A foreign Origin is refused before the handshake.
        with pytest.raises(Exception, match="403"):
            await connect(
                f"ws://127.0.0.1:{server.port}/ws/system",
                additional_headers={"Origin": "https://evil.test"},
            )


@pytest.mark.usefixtures("settings_reset")
async def test_system_channel_sends_the_status_on_join_and_every_broadcast(
    db_url: str, db_engine: AsyncEngine
) -> None:
    token = await editor_token(db_engine, "Viewer")  # any signed-in user may listen
    banner = {"en": "Back at 14:00", "fr": "Retour à 14 h"}
    await set_setting(db_engine, "maintenance_banner", banner)
    async with (
        running_server(crdt_settings(db_url)) as server,
        httpx.AsyncClient() as http,
    ):
        url = f"ws://127.0.0.1:{server.port}/ws/system?token={token}"
        async with connect(url) as first, connect(url) as second:
            for ws in (first, second):
                joined = json.loads(await asyncio.wait_for(ws.recv(), 5))
                assert joined == {
                    "type": "maintenance",
                    "payload": {"maintenance_mode": False, "maintenance_banner": banner},
                }
            stats = await CrdtWsClient(http, server.http_url, INTERNAL_TOKEN).system_stats()
            assert stats.system_sockets == 2
            await first.send("ignored")  # read-only: frames from clients are ignored
            assert await switch(db_engine, http, server.http_url, True) == 2
            for ws in (first, second):
                pushed = json.loads(await asyncio.wait_for(ws.recv(), 5))
                assert pushed["payload"]["maintenance_mode"] is True
        await eventually(lambda: len(server.app.state.system_channel) == 0, what="sockets removed")


async def test_broadcast_and_stats_need_the_internal_token(db_url: str) -> None:
    async with (
        running_server(crdt_settings(db_url)) as server,
        httpx.AsyncClient() as http,
    ):
        for method, path in (
            ("POST", "/internal/system/broadcast"),
            ("GET", "/internal/system/stats"),
        ):
            response = await http.request(
                method, server.http_url + path, json={"type": "maintenance", "payload": {}}
            )
            assert response.status_code == 401, path


@pytest.mark.parametrize("header", [None, ""])
async def test_an_empty_internal_token_opens_nothing(db_url: str, header: str | None) -> None:
    # Found in review: LAE_INTERNAL_TOKEN= was the token "", equal to the X-Internal-Token of a
    # caller that sends none, so every /internal/ endpoint was open. It now reads as unset.
    settings = crdt_settings(db_url, internal_token="")
    assert settings.internal_token is None
    headers = {} if header is None else {"X-Internal-Token": header}
    async with running_server(settings) as server, httpx.AsyncClient() as http:
        response = await http.get(server.http_url + "/internal/system/stats", headers=headers)
        assert response.status_code == 401
        # Also when the settings were built without the validators.
        server.app.state.settings = Settings.model_construct(internal_token=SecretStr(""))
        response = await http.get(server.http_url + "/internal/system/stats", headers=headers)
        assert response.status_code == 401
