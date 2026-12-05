"""The trigger and the admin endpoints (Step 2.18, contract §5 tests 52-53; §2.8, §3.12)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest

from lae.api.admin_qlever import get_client_maker, get_index_control
from lae.app import get_app_settings
from lae.sync import rebuild
from lae.sync.active import PREVIOUS_KEY
from lae.sync.rebuild import RebuildError, RebuildPhase, threshold_due
from tests.api.conftest import auth_headers
from tests.sync.rebuild_support import GREEN_PORTS, World

THRESHOLD = 1_000_000


async def due(world: World, delta: int | None) -> bool:
    return await threshold_due(world.conn, delta=delta, threshold=THRESHOLD, now=world.clock())


async def test_the_threshold_triggers_only_when_allowed(world: World) -> None:
    await world.publish("Trigger Tate")
    await world.sync()
    # Nothing stored: above triggers; at or below, or unreadable, does not.
    assert await due(world, THRESHOLD + 1)
    assert not await due(world, THRESHOLD)
    assert not await due(world, 10)
    assert not await due(world, None)
    # While a rebuild is not terminal.
    state = await world.request("threshold")
    assert state.trigger == "threshold"
    assert not await due(world, THRESHOLD + 1)
    assert (await world.run()).phase == RebuildPhase.SWAPPED
    assert not await due(world, THRESHOLD + 1)  # swapped is not terminal
    # While the previous index serves, the stored rebuild being terminal (after a rollback).
    await rebuild.rollback(
        world.conn, world.settings, world.control, actor=None, make_client=world.make
    )
    assert (await world.state()).phase == RebuildPhase.ROLLED_BACK
    assert not await due(world, THRESHOLD + 1)
    with pytest.raises(RebuildError) as raised:
        await world.request("threshold")
    assert raised.value.code == rebuild.BUSY and raised.value.params["phase"] == "previous_serving"
    await world.retire_previous()
    assert await due(world, THRESHOLD + 1)
    # Within RETRY_AFTER_FAILURE_S of a failure; after it, again.
    world.control.occupied.add(GREEN_PORTS[0])  # green's port: the next rebuild fails
    await world.request("threshold")
    failed = await world.run()
    assert failed.phase == RebuildPhase.FAILED
    assert not await due(world, THRESHOLD + 1)
    world.clock.advance(rebuild.RETRY_AFTER_FAILURE_S - 60)
    assert not await due(world, THRESHOLD + 1)
    world.clock.advance(120)
    assert await due(world, THRESHOLD + 1)
    world.clock.advance(-rebuild.RETRY_AFTER_FAILURE_S)
    # A manual request ignores the threshold and the retry delay (and a serving previous).
    manual = await world.request("manual")
    assert manual.trigger == "manual" and manual.phase == RebuildPhase.REQUESTED
    world.control.occupied.clear()
    assert (await world.run()).phase == RebuildPhase.SWAPPED
    with pytest.raises(RebuildError):
        await world.request("threshold")  # the previous index serves again
    stored = await world.conn.fetchval(
        "SELECT value->>'stopped_at' FROM sync_state WHERE key = $1", PREVIOUS_KEY
    )
    assert stored is None


@pytest.fixture
def endpoints(world: World) -> Iterator[dict[str, Any]]:
    """The admin endpoints with the world's settings, control and clients."""
    app = world.app.app
    base = app.state.settings
    configured = base.model_copy(
        update={
            name: getattr(world.settings, name)
            for name in (
                "qlever_url",
                "qlever_access_token",
                "qlever_data_dir",
                "qlever_rebuild_ports",
                "qlever_rebuild_host",
            )
        }
    )
    holder = {"settings": configured}
    app.dependency_overrides[get_app_settings] = lambda: holder["settings"]
    app.dependency_overrides[get_index_control] = lambda: world.control
    app.dependency_overrides[get_client_maker] = lambda: world.make
    yield holder
    for dependency in (get_app_settings, get_index_control, get_client_maker):
        app.dependency_overrides.pop(dependency, None)


async def test_rebuild_endpoints_permissions_and_answers(
    world: World, endpoints: dict[str, Any]
) -> None:
    client = world.app.client
    admin = await auth_headers(world.engine, "System Admin", "manage_system")
    editor = world.who.headers
    await world.publish("Endpoint Elms")
    await world.sync()

    # 403 without manage_system.
    for method, path in (
        ("POST", "/api/admin/qlever/rebuild"),
        ("GET", "/api/admin/qlever"),
        ("POST", "/api/admin/qlever/rollback"),
    ):
        response = await client.request(method, path, headers=editor, json={})
        assert response.status_code == 403, (path, response.text)

    # 503 when rebuilds are not configured.
    configured = endpoints["settings"]
    endpoints["settings"] = configured.model_copy(update={"qlever_data_dir": None})
    response = await client.post("/api/admin/qlever/rebuild", headers=admin, json={})
    assert response.status_code == 503
    assert response.json()["code"] == rebuild.NOT_CONFIGURED
    assert "LAE_QLEVER_DATA_DIR" in response.json()["params"]["missing"]
    endpoints["settings"] = configured

    # 202, then 409 while it is not terminal; the request is audited with its actor.
    response = await client.post(
        "/api/admin/qlever/rebuild", headers=admin, json={"reason": "endpoint test"}
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["phase"] == "requested" and body["trigger"] == "manual"
    assert body["reason"] == "endpoint test"
    again = await client.post("/api/admin/qlever/rebuild", headers=admin, json={})
    assert again.status_code == 409 and again.json()["code"] == rebuild.BUSY
    (requested,) = await world.audits("qlever.rebuild_requested")
    assert requested["target"] == body["id"] and requested["actor_id"] is not None
    assert json.loads(requested["after"]) == {"trigger": "manual", "reason": "endpoint test"}
    assert str(requested["actor_id"]) == body["requested_by"]

    # Four finished rebuilds: the panel lists the last three, newest first.
    world.control.occupied.add(GREEN_PORTS[0])
    finished = [(await world.run()).id]  # failed: port taken
    for _ in range(2):
        await world.request()
        finished.append((await world.run()).id)
    world.control.occupied.clear()
    await world.request()
    swapped = await world.run()
    assert swapped.phase == RebuildPhase.SWAPPED
    world.clock.advance(rebuild.PREVIOUS_GRACE_S + 1)
    await rebuild.stop_previous(world.conn, world.control, now=world.clock())  # done
    finished.append(swapped.id)
    response = await client.get("/api/admin/qlever", headers=admin)
    assert response.status_code == 200, response.text
    panel = response.json()
    assert [item["rebuild"]["id"] for item in panel["recent"]] == finished[::-1][:3]
    assert panel["recent"][0]["rebuild"]["phase"] == "done"
    assert panel["active"]["generation"] == 1 and panel["active"]["managed"] is True
    assert panel["previous"]["stopped_at"] is not None
    assert panel["current"]["id"] == swapped.id

    # Rollback: 409 once the previous index is stopped; 200 while it serves; audited.
    response = await client.post("/api/admin/qlever/rollback", headers=admin)
    assert response.status_code == 409
    assert response.json()["code"] == rebuild.NO_ROLLBACK
    assert response.json()["params"]["reason"] == "stopped"
    await world.sync()
    await world.request()
    second = await world.run()
    assert second.phase == RebuildPhase.SWAPPED
    response = await client.post("/api/admin/qlever/rollback", headers=admin)
    assert response.status_code == 200, response.text
    assert response.json()["generation"] == 3 and response.json()["name"] == swapped.name
    (rolled,) = await world.audits("qlever.rollback")
    assert rolled["actor_id"] is not None and rolled["target"] == "3"
    assert (await world.state()).phase == RebuildPhase.ROLLED_BACK
    assert len(await world.audits("qlever.swap")) == 2
