"""The System Admin's operations API and the maintenance gate (Phase 2 Step 2.17).

``/api/admin/*`` needs ``manage_system``; the gated record writes answer 503 ``LAE-OPS-001``
in maintenance mode, after authentication and before any work.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from uuid_utils.compat import uuid7

from lae.db.models import (
    AdminAuditEntry,
    OutboxEvent,
    OutboxEventKind,
    OutboxEventStatus,
    RecordStatus,
)
from lae.ops import errors
from lae.ops.maintenance import OPS_STATE, OpsState
from lae.settings_store import SPECS
from tests.api.conftest import (
    Network,
    auth_headers,
    id_of,
    insert_record,
    insert_revision,
    new_uri,
    titled_record,
)
from tests.auth.conftest import Served
from tests.ops.support import reset_settings, set_setting

EDITOR_SCOPES = ("edit_draft", "publish", "delete", "merge", "unmerge")
ERRORS_JSON = Path(__file__).resolve().parents[3] / "frontend/public/locales/en/errors.json"
AAT_PAINTING = "http://vocab.getty.edu/aat/300033618"


@pytest.fixture
async def settings_reset(db_engine: AsyncEngine) -> AsyncIterator[None]:
    yield
    await reset_settings(db_engine)


async def admin(engine: AsyncEngine) -> dict[str, str]:
    return await auth_headers(engine, "System Admin", "manage_system")


async def editor_headers(engine: AsyncEngine) -> dict[str, str]:
    return await auth_headers(engine, "Editor", *EDITOR_SCOPES)


async def audit_rows(engine: AsyncEngine, action: str, target: str) -> list[AdminAuditEntry]:
    async with AsyncSession(engine) as session:
        return list(
            (
                await session.scalars(
                    select(AdminAuditEntry)
                    .where(AdminAuditEntry.action == action, AdminAuditEntry.target == target)
                    .order_by(AdminAuditEntry.id)
                )
            ).all()
        )


# --- permissions --------------------------------------------------------------------------------

ADMIN_CALLS = [
    ("GET", "/api/admin/health", None),
    ("GET", "/api/admin/settings", None),
    ("PUT", "/api/admin/settings/maintenance_mode", {"value": True, "version": 0}),
    ("POST", "/api/admin/outbox/1/retry", None),
    ("POST", "/api/admin/outbox/1/skip", None),
    ("POST", "/api/admin/daemons/reap_drafts/run", None),
]


async def test_admin_endpoints_need_manage_system(served: Served, db_engine: AsyncEngine) -> None:
    editor = await auth_headers(db_engine, "Editor")
    unscoped = await auth_headers(db_engine, "System Admin", "manage_users")
    for method, path, body in ADMIN_CALLS:
        unsigned = await served.client.request(method, path, json=body)
        assert unsigned.status_code == 401, path
        for headers in (editor, unscoped):
            refused = await served.client.request(method, path, json=body, headers=headers)
            assert (refused.status_code, refused.json()["code"]) == (403, "LAE-AUTH-001"), path


# --- settings -----------------------------------------------------------------------------------


@pytest.mark.usefixtures("settings_reset")
async def test_settings_list_write_and_conflict(served: Served, db_engine: AsyncEngine) -> None:
    headers = await admin(db_engine)
    listed = await served.client.get("/api/admin/settings", headers=headers)
    assert listed.status_code == 200, listed.text
    assert [item["key"] for item in listed.json()] == list(SPECS)
    by_key = {item["key"]: item for item in listed.json()}
    assert by_key["qlever_rebuild_threshold"] == {
        "key": "qlever_rebuild_threshold",
        "value": 500_000,
        "version": 0,
        "default": 500_000,
        "updated_by": None,
        "updated_at": None,
    }

    written = await served.client.put(
        "/api/admin/settings/qlever_rebuild_threshold",
        json={"value": 250_000, "version": 0},
        headers=headers,
    )
    assert written.status_code == 200, written.text
    body = written.json()
    assert (body["value"], body["version"], body["broadcast"]) == (250_000, 1, "not_needed")
    assert body["updated_by"] is not None and body["updated_at"] is not None

    # The editor showed version 0: another write came first.
    stale = await served.client.put(
        "/api/admin/settings/qlever_rebuild_threshold",
        json={"value": 300_000, "version": 0},
        headers=headers,
    )
    assert (stale.status_code, stale.json()["code"]) == (409, errors.VERSION_CONFLICT)
    assert stale.json()["params"] == {"key": "qlever_rebuild_threshold", "version": 1}

    row = (await audit_rows(db_engine, "settings.update", "qlever_rebuild_threshold"))[-1]
    assert row.before == {"value": 500_000, "version": 0}
    assert row.after == {"value": 250_000, "version": 1}
    assert str(row.actor_id) == body["updated_by"]


@pytest.mark.usefixtures("settings_reset")
@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("draft_ttl_days", 0),
        ("draft_ttl_days", "30"),
        ("draft_ttl_days", True),
        ("qlever_rebuild_threshold", 10),
        ("sparql_public_timeout_s", 301),
        ("sparql_public_rate_limit", 0),
        ("egress_allow", ["*.example.org", "not a host!"]),
        ("egress_deny", "example.org"),
        ("maintenance_mode", "yes"),
        ("maintenance_banner", {"not a tag!!": "x"}),
        ("maintenance_banner", {"en": "x" * 1001}),
        ("maintenance_banner", ["en", "text"]),
    ],
)
async def test_invalid_values_are_422(
    served: Served, db_engine: AsyncEngine, key: str, value: Any
) -> None:
    headers = await admin(db_engine)
    audited = len(await audit_rows(db_engine, "settings.update", key))
    refused = await served.client.put(
        f"/api/admin/settings/{key}", json={"value": value, "version": 0}, headers=headers
    )
    assert (refused.status_code, refused.json()["code"]) == (422, errors.INVALID_VALUE)
    assert refused.json()["params"]["key"] == key
    assert len(await audit_rows(db_engine, "settings.update", key)) == audited


@pytest.mark.usefixtures("settings_reset")
async def test_no_connection_is_held_while_crdt_ws_is_told(
    served: Served, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    in_use: list[int] = []

    async def broadcast(*_: object) -> int:
        in_use.append(served.app.state.engine.sync_engine.pool.checkedout())
        return 0

    monkeypatch.setattr("lae.crdt.client.CrdtWsClient.broadcast", broadcast)
    written = await served.client.put(
        "/api/admin/settings/maintenance_banner",
        json={"value": {"en": "Soon"}, "version": 0},
        headers=await admin(db_engine),
    )
    assert written.status_code == 200, written.text
    assert (written.json()["broadcast"], in_use) == ("sent", [0])


async def test_unknown_setting_is_404(served: Served, db_engine: AsyncEngine) -> None:
    headers = await admin(db_engine)
    refused = await served.client.put(
        "/api/admin/settings/no_such_thing", json={"value": 1, "version": 0}, headers=headers
    )
    assert (refused.status_code, refused.json()["code"]) == (404, errors.UNKNOWN_SETTING)


@pytest.mark.usefixtures("settings_reset")
async def test_the_draft_ttl_setting_reaches_the_drafts_api(
    served: Served, db_engine: AsyncEngine
) -> None:
    headers = await admin(db_engine)
    written = await served.client.put(
        "/api/admin/settings/draft_ttl_days", json={"value": 7, "version": 0}, headers=headers
    )
    assert written.status_code == 200, written.text
    from lae.api.drafts import draft_ttl_days

    store = served.app.state.settings_store
    assert await draft_ttl_days(store) == 7


@pytest.mark.usefixtures("settings_reset")
async def test_the_egress_lists_come_from_the_settings(
    served: Served, db_engine: AsyncEngine
) -> None:
    from starlette.requests import Request

    from lae.api.introspect import get_egress_policy

    request = Request({"type": "http", "app": served.app})
    before = await get_egress_policy(request)
    assert before.deny == ()
    await set_setting(db_engine, "egress_deny", ["blocked.example"])
    served.app.state.settings_store.invalidate()
    after = await get_egress_policy(request)
    assert [rule.matches_host("blocked.example") for rule in after.deny] == [True]
    assert after.network is before.network
    assert await get_egress_policy(request) is after  # rebuilt only when a list changes


# --- maintenance gate ---------------------------------------------------------------------------

GATED = [
    ("POST", "/api/records/{id}/publish", {"summary": "x"}),
    ("POST", "/api/records/{id}/draft/discard", None),
    ("POST", "/api/records", {"type": "HumanMadeObject"}),
    ("POST", "/api/records/from-template/painting", {}),
    ("POST", "/api/records/{id}/clone", {}),
    ("POST", "/api/records/{id}/revisions/1/revert", {}),
    ("DELETE", "/api/records/{id}", None),
    ("POST", "/api/records/{id}/merge-into/{other}", {}),
    ("POST", "/api/merge-batches/{other}/unmerge", {}),
    ("POST", "/api/batches/{other}/commit", {}),
    ("POST", "/api/batches/{other}/revert", {}),
]


@pytest.mark.usefixtures("settings_reset")
async def test_maintenance_refuses_every_record_write_before_any_work(
    served: Served, db_engine: AsyncEngine
) -> None:
    uri = new_uri()
    data = titled_record(uri, "Painting", "Tableau", AAT_PAINTING)
    await insert_record(db_engine, data)
    record_id = id_of(uri)
    editor = await editor_headers(db_engine)
    viewer = await auth_headers(db_engine, "Viewer", *EDITOR_SCOPES)
    await set_setting(db_engine, "maintenance_mode", True)
    for method, template, body in GATED:
        path = template.format(id=record_id, other=uuid7())
        refused = await served.client.request(method, path, json=body, headers=editor)
        assert refused.status_code == 503, (path, refused.text)
        assert refused.json()["code"] == errors.MAINTENANCE, path
        assert refused.headers["retry-after"] == "60", path
        # Authentication and permissions answer first.
        assert (await served.client.request(method, path, json=body)).status_code == 401, path
        assert (
            await served.client.request(method, path, json=body, headers=viewer)
        ).status_code == 403, path
    # Reading keeps working.
    public = await served.client.get(f"/id/{record_id}")
    assert public.status_code in (200, 303), public.status_code
    fetched = await served.client.get(f"/api/records/{record_id}", headers=viewer)
    assert fetched.status_code == 200


@pytest.mark.usefixtures("settings_reset")
async def test_the_gate_reads_the_committed_setting_not_a_cache(
    served: Served, db_engine: AsyncEngine
) -> None:
    editor = await editor_headers(db_engine)
    path = f"/api/records/{uuid7()}/publish"
    before = await served.client.post(path, json={"summary": "x"}, headers=editor)
    assert before.status_code != 503
    # Written behind the process's back (another api process): refused at once.
    await set_setting(db_engine, "maintenance_mode", True)
    after = await served.client.post(path, json={"summary": "x"}, headers=editor)
    assert after.status_code == 503
    await set_setting(db_engine, "maintenance_mode", False)
    again = await served.client.post(path, json={"summary": "x"}, headers=editor)
    assert again.status_code != 503


@pytest.mark.usefixtures("settings_reset")
async def test_a_publish_past_the_gate_counts_as_in_flight(
    served: Served, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import lae.api.publish

    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow_publish(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        await release.wait()
        raise RuntimeError("stop here")

    monkeypatch.setattr(lae.api.publish, "publish", slow_publish)
    ops: OpsState = getattr(served.app.state, OPS_STATE)
    editor = await editor_headers(db_engine)
    headers = await admin(db_engine)
    task = asyncio.create_task(
        served.client.post(f"/api/records/{uuid7()}/publish", json={"summary": "x"}, headers=editor)
    )
    await asyncio.wait_for(entered.wait(), 5)
    assert ops.publishes_in_flight == 1
    switched = await served.client.put(
        "/api/admin/settings/maintenance_mode", json={"value": True, "version": 0}, headers=headers
    )
    assert switched.status_code == 200, switched.text
    # The gate is not a drain: the publish past it goes on; the answer says one is in flight.
    assert switched.json()["publishes_in_flight"] == 1
    release.set()
    with pytest.raises(RuntimeError):
        await task
    assert ops.publishes_in_flight == 0


@pytest.mark.usefixtures("settings_reset")
async def test_every_gated_write_past_the_gate_counts_as_in_flight(
    served: Served, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Found in review: only publish was counted, so the operator who waits for 0 before a
    # restore saw 0 while a batch commit (several transactions in one request) still wrote.
    import lae.api.batches

    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow_commit(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        await release.wait()
        raise RuntimeError("stop here")

    monkeypatch.setattr(lae.api.batches, "commit", slow_commit)
    ops: OpsState = getattr(served.app.state, OPS_STATE)
    editor = await editor_headers(db_engine)
    headers = await admin(db_engine)
    task = asyncio.create_task(
        served.client.post(f"/api/batches/{uuid7()}/commit", json={}, headers=editor)
    )
    await asyncio.wait_for(entered.wait(), 5)
    assert ops.publishes_in_flight == 1
    switched = await served.client.put(
        "/api/admin/settings/maintenance_mode", json={"value": True, "version": 0}, headers=headers
    )
    assert switched.json()["publishes_in_flight"] == 1
    # A request the gate refuses is not counted.
    refused = await served.client.post(f"/api/batches/{uuid7()}/commit", json={}, headers=editor)
    assert refused.status_code == 503
    assert ops.publishes_in_flight == 1
    release.set()
    with pytest.raises(RuntimeError):
        await task
    assert ops.publishes_in_flight == 0


@pytest.mark.usefixtures("settings_reset")
async def test_switching_maintenance_broadcasts_to_crdt_ws(
    served: Served, db_engine: AsyncEngine, network: Network
) -> None:
    headers = await admin(db_engine)
    crdt_store = network.crdt_app.state.settings_store
    assert await crdt_store.maintenance_mode() is False  # cached now
    switched = await served.client.put(
        "/api/admin/settings/maintenance_mode", json={"value": True, "version": 0}, headers=headers
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["broadcast"] == "sent"
    # The broadcast dropped crdt-ws's snapshot: its gate sees the switch at once.
    assert await crdt_store.maintenance_mode() is True

    network.crdt_down = True
    banner = await served.client.put(
        "/api/admin/settings/maintenance_banner",
        json={"value": {"en": "Back soon"}, "version": 0},
        headers=headers,
    )
    # The write stands; the editors see it on their next connection.
    assert (banner.status_code, banner.json()["broadcast"]) == (200, "failed")


# --- outbox -------------------------------------------------------------------------------------


async def published_record(engine: AsyncEngine, status: RecordStatus = RecordStatus.ACTIVE) -> UUID:
    uri = new_uri()
    data = titled_record(uri, "Painting", "Tableau", AAT_PAINTING)
    await insert_record(engine, data, version=2, status=status)
    await insert_revision(engine, id_of(uri), 1, data)
    await insert_revision(engine, id_of(uri), 2, data)
    return id_of(uri)


async def add_event(
    engine: AsyncEngine,
    record_id: UUID,
    status: OutboxEventStatus,
    *,
    kind: OutboxEventKind = OutboxEventKind.PUBLISH,
    last_error: str | None = None,
) -> int:
    async with AsyncSession(engine) as session, session.begin():
        event = OutboxEvent(
            kind=kind,
            record_id=record_id,
            from_version=1,
            to_version=2,
            payload={"context_version": 1},
            status=status,
            last_error=last_error,
        )
        session.add(event)
        await session.flush()
        return event.id


async def test_retry_enqueues_a_heal_event_and_skip_acknowledges(
    served: Served, db_engine: AsyncEngine
) -> None:
    headers = await admin(db_engine)
    record_id = await published_record(db_engine)
    dead = await add_event(
        db_engine, record_id, OutboxEventStatus.FAILED, last_error='LAE-SYNC-003 {"catch_up":true}'
    )

    health = await served.client.get("/api/admin/health", headers=headers)
    assert health.status_code == 200, health.text
    [listed] = [e for e in health.json()["sync"]["failed_events"] if e["id"] == dead]
    assert (listed["catch_up"], listed["skipped"], listed["latest"]) == (True, False, True)
    assert health.json()["sync"]["status"] == "degraded"

    skipped = await served.client.post(f"/api/admin/outbox/{dead}/skip", headers=headers)
    assert skipped.json() == {"skipped": dead}
    [ack] = await audit_rows(db_engine, "outbox.skip", str(dead))
    assert ack.after is not None and ack.after["record_id"] == str(record_id)

    retried = await served.client.post(f"/api/admin/outbox/{dead}/retry", headers=headers)
    assert retried.status_code == 200, retried.text
    body = retried.json()
    assert (body["retried"], body["kind"], body["version"]) == (dead, "publish", 2)
    async with AsyncSession(db_engine) as session:
        old = await session.get(OutboxEvent, dead)
        new = await session.get(OutboxEvent, body["event_id"])
    assert old is not None and old.status is OutboxEventStatus.FAILED  # history stays
    assert new is not None and new.status is OutboxEventStatus.PENDING
    assert (new.from_version, new.to_version) == (2, 2)
    assert new.payload == {"context_version": 1, "drift_check": True, "retry_of": dead}
    assert len(await audit_rows(db_engine, "outbox.retry", str(dead))) == 1

    # The dead letter is no longer the record's latest event: a second Retry is refused.
    again = await served.client.post(f"/api/admin/outbox/{dead}/retry", headers=headers)
    assert (again.status_code, again.json()["code"]) == (409, errors.OUTBOX_EVENT_SUPERSEDED)
    assert again.json()["params"] == {"id": dead, "later": body["event_id"]}


async def test_retry_of_a_deleted_record_retracts(served: Served, db_engine: AsyncEngine) -> None:
    headers = await admin(db_engine)
    record_id = await published_record(db_engine, RecordStatus.DELETED)
    dead = await add_event(db_engine, record_id, OutboxEventStatus.FAILED)
    retried = await served.client.post(f"/api/admin/outbox/{dead}/retry", headers=headers)
    assert retried.status_code == 200, retried.text
    assert retried.json()["kind"] == "delete"


async def test_retry_and_skip_refusals(served: Served, db_engine: AsyncEngine) -> None:
    headers = await admin(db_engine)
    record_id = await published_record(db_engine)
    done = await add_event(db_engine, record_id, OutboxEventStatus.DONE)
    for action in ("retry", "skip"):
        missing = await served.client.post(f"/api/admin/outbox/999999999/{action}", headers=headers)
        assert (missing.status_code, missing.json()["code"]) == (404, errors.OUTBOX_EVENT_NOT_FOUND)
        not_failed = await served.client.post(f"/api/admin/outbox/{done}/{action}", headers=headers)
        assert (not_failed.status_code, not_failed.json()["code"]) == (
            409,
            errors.OUTBOX_EVENT_NOT_FAILED,
        )
        assert not_failed.json()["params"] == {"id": done, "status": "done"}
    # A dead letter whose record is gone.
    orphan = await add_event(db_engine, uuid7(), OutboxEventStatus.FAILED)
    gone = await served.client.post(f"/api/admin/outbox/{orphan}/retry", headers=headers)
    assert (gone.status_code, gone.json()["code"]) == (409, errors.OUTBOX_RECORD_GONE)


# --- health and daemons -------------------------------------------------------------------------


async def test_admin_health_has_every_panel(served: Served, db_engine: AsyncEngine) -> None:
    headers = await admin(db_engine)
    response = await served.client.get("/api/admin/health", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["postgres"]["status"] == "ok"
    assert body["qlever"] == {
        "status": "not_configured",
        "seconds": None,
        "delta_triples": None,
        "rebuild_threshold": 500_000,
    }
    assert body["rooms"]["status"] == "ok"
    assert body["rooms"]["system_sockets"] == 0
    assert {daemon["name"] for daemon in body["daemons"]} == {
        "reap_drafts",
        "refresh_usage_counts",
        "refresh_draft_validations",
        "expiring_soon",
        "rebuild_if_needed",
        "qlever_audit",
        "autocomplete_index",
        "autocomplete_audit",
        "labels_refresh",
    }
    assert body["maintenance"] == {"maintenance_mode": False, "publishes_in_flight": 0}


async def test_admin_health_reports_crdt_ws_down(
    served: Served, db_engine: AsyncEngine, network: Network
) -> None:
    network.crdt_down = True
    response = await served.client.get("/api/admin/health", headers=await admin(db_engine))
    assert response.status_code == 200
    assert response.json()["rooms"] == {"status": "error", "rooms": [], "system_sockets": None}


async def test_run_now(served: Served, db_engine: AsyncEngine) -> None:
    headers = await admin(db_engine)
    unknown = await served.client.post("/api/admin/daemons/nope/run", headers=headers)
    assert (unknown.status_code, unknown.json()["code"]) == (404, errors.DAEMON_NOT_FOUND)

    started = await served.client.post("/api/admin/daemons/reap_drafts/run", headers=headers)
    assert started.status_code == 202, started.text
    assert started.json() == {"name": "reap_drafts", "started": True}
    assert len(await audit_rows(db_engine, "daemon.run", "reap_drafts")) >= 1

    async def recorded() -> dict[str, Any]:
        for _ in range(100):
            health = await served.client.get("/api/admin/health", headers=headers)
            [reaper] = [d for d in health.json()["daemons"] if d["name"] == "reap_drafts"]
            if reaper["last_run"] is not None and not reaper["running_here"]:
                return dict(reaper)
            await asyncio.sleep(0.05)
        raise AssertionError("the run was not recorded")

    reaper = await recorded()
    assert reaper["last_status"] == "ok", reaper


async def test_run_now_refuses_a_job_that_holds_its_lock(
    served: Served, db_engine: AsyncEngine
) -> None:
    from lae.scheduler.jobs import job_lock_key

    headers = await admin(db_engine)
    async with db_engine.connect() as holder:
        await holder.execute(
            text("SELECT pg_advisory_lock(:key)"), {"key": job_lock_key("expiring_soon")}
        )
        try:
            refused = await served.client.post(
                "/api/admin/daemons/expiring_soon/run", headers=headers
            )
        finally:
            await holder.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": job_lock_key("expiring_soon")}
            )
    assert (refused.status_code, refused.json()["code"]) == (409, errors.DAEMON_RUNNING)


def test_every_ops_code_has_an_english_message() -> None:
    messages = json.loads(ERRORS_JSON.read_text(encoding="utf-8"))
    assert {key for key in messages if key.startswith("LAE-OPS-")} == set(errors.CODES)
