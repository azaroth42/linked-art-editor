"""The System Admin's operations endpoints (Phase 2 Step 2.17; every one needs ``manage_system``).

- ``GET  /api/admin/health``: everything the Health dashboard shows (``AdminHealth``):
  Postgres, QLever (delta triples against ``qlever_rebuild_threshold``), the sync queue with its
  dead letters, the rooms of ``crdt-ws``, the scheduler's jobs, maintenance mode and the publishes
  in flight. A component that cannot be read is ``error``, never a failed request.
- ``POST /api/admin/outbox/{id}/retry``: enqueue the event that heals a dead letter's record
  (``lae.ops.outbox.retry``); 404 ``LAE-OPS-005``, 409 ``-006`` / ``-007`` / ``-010``.
- ``POST /api/admin/outbox/{id}/skip``: acknowledge a dead letter (an audit row, no status).
- ``POST /api/admin/daemons/{name}/run``: Run Now (``lae.ops.daemons``); 202; 404
  ``LAE-OPS-008``, 409 ``-009``.
- ``GET  /api/admin/settings``: every system setting with its value, version (0 = default),
  default, and who changed it when.
- ``PUT  /api/admin/settings/{key}`` body ``{value, version}``: write one setting
  (``lae.settings_store.SettingsStore.set``; ``version`` is the one the editor showed: 409
  ``LAE-OPS-004`` when another write came first; 404 ``-002``; 422 ``-003``). After a change of
  ``maintenance_mode`` or ``maintenance_banner`` the answer's ``broadcast`` says whether
  ``crdt-ws`` relayed the new state to the editors (``/ws/system``; a failure does not undo the
  write: the editors see it on their next connection), and ``publishes_in_flight`` counts this
  process's publishes that passed the gate before the switch (``lae.ops.maintenance``).

Every write here records one ``admin_audit_log`` row in its transaction.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal

import httpx
from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.admin.audit import write_admin_audit
from lae.api.errors import ApiError
from lae.app import DAEMONS_STATE, get_app_settings, get_engine, get_http_client
from lae.auth import CurrentUser, require
from lae.crdt.client import CrdtWsClient, crdt_client
from lae.crdt.rooms import RoomInfo
from lae.crdt.system import maintenance_message
from lae.db.session import get_session, release_connection
from lae.logging import bind_log_context, get_logger
from lae.ops import errors
from lae.ops.daemons import RUN_ACTION, Daemon, DaemonRunner
from lae.ops.health import (
    READY_TIMEOUT_SECONDS,
    ComponentStatus,
    active_qlever_url,
    check_postgres,
    check_qlever,
    qlever_delta_triples,
    sync_status,
    timed,
)
from lae.ops.maintenance import OpsState, get_ops_state, get_settings_store
from lae.ops.outbox import (
    FailedEvent,
    OpsActionError,
    RetryResult,
    SkipResult,
    failed_events,
    outbox_stats,
    retry,
    skip,
)
from lae.settings import Settings
from lae.settings_store import SPECS, SettingError, SettingsStore, SettingValue
from lae.sync.active import ActiveIndexError

PERMISSION: Final = "manage_system"
BROADCAST_KEYS: Final = frozenset({"maintenance_mode", "maintenance_banner"})

logger = get_logger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])

Admin = Annotated[CurrentUser, Depends(require(PERMISSION))]


def get_daemons(request: Request) -> DaemonRunner:
    """FastAPI dependency: the process's ``DaemonRunner`` (built by the lifespan)."""
    runner: DaemonRunner = getattr(request.app.state, DAEMONS_STATE)
    return runner


def get_sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency: the application's session factory."""
    factory: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    return factory


def _ops_error(exc: OpsActionError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.params)


# --- health -------------------------------------------------------------------------------------


class Timed(BaseModel):
    """A component's status and how long its check took."""

    status: ComponentStatus
    seconds: float | None = None


class QLeverHealth(Timed):
    delta_triples: int | None
    """``qlever_delta_triples`` from QLever's ``/metrics`` (``None``: unavailable)."""
    rebuild_threshold: int


class SyncHealth(BaseModel):
    status: ComponentStatus
    pending: int | None
    failed: int | None
    open_failed: int | None
    """Dead letters neither healed by a later event nor acknowledged."""
    lag_seconds: float | None
    failed_events: list[FailedEvent]


class RoomsHealth(BaseModel):
    status: ComponentStatus
    rooms: list[RoomInfo]
    system_sockets: int | None


class MaintenanceState(BaseModel):
    maintenance_mode: bool
    publishes_in_flight: int


class AdminHealth(BaseModel):
    """Body of ``GET /api/admin/health``."""

    checked_at: datetime
    postgres: Timed
    qlever: QLeverHealth
    sync: SyncHealth
    rooms: RoomsHealth
    daemons: list[Daemon]
    maintenance: MaintenanceState


async def _timed_component(name: str, check: Any) -> Timed:
    async def run() -> tuple[ComponentStatus, float]:
        result: tuple[ComponentStatus, float] = await timed(check)
        return result

    try:
        outcome, seconds = await asyncio.wait_for(run(), READY_TIMEOUT_SECONDS)
    except Exception as exc:
        logger.warning("health_check_failed", component=name, error=repr(exc))
        return Timed(status="error")
    return Timed(status=outcome, seconds=seconds)


@router.get("/health")
async def admin_health(
    _user: Admin,
    settings: Annotated[Settings, Depends(get_app_settings)],
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    http: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)],
    store: Annotated[SettingsStore, Depends(get_settings_store)],
    ops: Annotated[OpsState, Depends(get_ops_state)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
    daemons: Annotated[DaemonRunner, Depends(get_daemons)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AdminHealth:
    """Every panel of the Health dashboard."""
    await release_connection(session)  # it authenticated the caller; QLever may be slow

    async def postgres() -> Timed:
        return await _timed_component("postgres", check_postgres(engine))

    async def qlever() -> QLeverHealth:
        threshold = await store.qlever_rebuild_threshold()
        try:
            url = await active_qlever_url(engine, settings)
        except ActiveIndexError as error:
            logger.warning("health_check_failed", component="qlever", error=repr(error))
            return QLeverHealth(status="error", delta_triples=None, rebuild_threshold=threshold)
        if url is None:
            return QLeverHealth(
                status="not_configured", delta_triples=None, rebuild_threshold=threshold
            )
        probe = await _timed_component("qlever", check_qlever(http, url))
        delta = await qlever_delta_triples(http, settings, url)
        return QLeverHealth(
            status=probe.status,
            seconds=probe.seconds,
            delta_triples=delta,
            rebuild_threshold=threshold,
        )

    async def sync() -> SyncHealth:
        try:
            async with sessions() as session:
                stats = await outbox_stats(session)
                failed = await failed_events(session)
        except Exception as exc:
            logger.warning("health_check_failed", component="sync", error=repr(exc))
            return SyncHealth(
                status="error",
                pending=None,
                failed=None,
                open_failed=None,
                lag_seconds=None,
                failed_events=[],
            )
        return SyncHealth(
            status=sync_status(stats),
            pending=stats.pending,
            failed=stats.failed,
            open_failed=stats.open_failed,
            lag_seconds=round(stats.lag_seconds, 3),
            failed_events=failed,
        )

    async def rooms() -> RoomsHealth:
        try:
            listed, stats = await asyncio.gather(crdt.list_rooms(), crdt.system_stats())
        except Exception as exc:
            logger.warning("health_check_failed", component="rooms", error=repr(exc))
            return RoomsHealth(status="error", rooms=[], system_sockets=None)
        return RoomsHealth(status="ok", rooms=listed, system_sockets=stats.system_sockets)

    async def jobs() -> list[Daemon]:
        try:
            return await daemons.list()
        except Exception as exc:
            logger.warning("health_check_failed", component="daemons", error=repr(exc))
            return []

    async def maintenance() -> MaintenanceState:
        return MaintenanceState(
            maintenance_mode=await store.maintenance_mode(),
            publishes_in_flight=ops.publishes_in_flight,
        )

    pg, ql, sy, ro, jo, ma = await asyncio.gather(
        postgres(), qlever(), sync(), rooms(), jobs(), maintenance()
    )
    return AdminHealth(
        checked_at=datetime.now(UTC),
        postgres=pg,
        qlever=ql,
        sync=sy,
        rooms=ro,
        daemons=jo,
        maintenance=ma,
    )


# --- outbox -------------------------------------------------------------------------------------


@router.post(
    "/outbox/{event_id}/retry",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-OPS-005"},
        status.HTTP_409_CONFLICT: {"description": "LAE-OPS-006, LAE-OPS-007, LAE-OPS-010"},
    },
)
async def retry_dead_letter(
    event_id: int,
    user: Admin,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)],
) -> RetryResult:
    """Enqueue a new event that brings QLever to the dead letter's record's current version."""
    bind_log_context(user_id=user.id)
    try:
        result = await retry(sessions, event_id, user.id)
    except OpsActionError as exc:
        raise _ops_error(exc) from exc
    logger.info("dead_letter_retried", event_id=event_id, new_event_id=result.event_id)
    return result


@router.post(
    "/outbox/{event_id}/skip",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-OPS-005"},
        status.HTTP_409_CONFLICT: {"description": "LAE-OPS-006"},
    },
)
async def skip_dead_letter(
    event_id: int,
    user: Admin,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)],
) -> SkipResult:
    """Acknowledge a dead letter; its status does not change."""
    bind_log_context(user_id=user.id)
    try:
        return await skip(sessions, event_id, user.id)
    except OpsActionError as exc:
        raise _ops_error(exc) from exc


# --- daemons ------------------------------------------------------------------------------------


class DaemonStarted(BaseModel):
    """Answer of ``POST /api/admin/daemons/{name}/run``."""

    name: str
    started: Literal[True] = True


@router.post(
    "/daemons/{name}/run",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-OPS-008"},
        status.HTTP_409_CONFLICT: {"description": "LAE-OPS-009"},
    },
)
async def run_daemon(
    name: str,
    user: Admin,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)],
    daemons: Annotated[DaemonRunner, Depends(get_daemons)],
) -> DaemonStarted:
    """Run a scheduler job now, in this process, under the job's lock."""
    bind_log_context(user_id=user.id)
    try:
        await daemons.run_now(name)
    except OpsActionError as exc:
        raise _ops_error(exc) from exc
    # Recorded once the run holds the job's lock (a refused Run Now changes nothing).
    async with sessions() as session, session.begin():
        await write_admin_audit(
            session, actor_id=user.id, action=RUN_ACTION, target=name, before=None, after=None
        )
    return DaemonStarted(name=name)


# --- settings -----------------------------------------------------------------------------------


class SettingOut(BaseModel):
    """One system setting as the Settings page shows it."""

    key: str
    value: Any
    version: int
    """0 while the setting has its default."""
    default: Any
    updated_by: str | None
    updated_at: datetime | None


def _out(value: SettingValue) -> SettingOut:
    return SettingOut(
        key=value.key,
        value=value.value,
        version=value.version,
        default=value.default,
        updated_by=None if value.updated_by is None else str(value.updated_by),
        updated_at=value.updated_at,
    )


@router.get("/settings")
async def list_settings(
    _user: Admin, store: Annotated[SettingsStore, Depends(get_settings_store)]
) -> list[SettingOut]:
    """Every system setting, in the order of ``lae.settings_store.SPECS``."""
    values = await store.values(fresh=True)
    return [_out(values[key]) for key in SPECS]


class SettingWrite(BaseModel):
    """Body of ``PUT /api/admin/settings/{key}``."""

    value: Any
    version: int
    """The version the editor showed (0 for a setting at its default)."""


class SettingWritten(SettingOut):
    """Answer of ``PUT /api/admin/settings/{key}``."""

    broadcast: Literal["sent", "failed", "not_needed"]
    publishes_in_flight: int


@router.put(
    "/settings/{key}",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-OPS-002"},
        status.HTTP_409_CONFLICT: {"description": "LAE-OPS-004"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-OPS-003"},
    },
)
async def write_setting(
    key: str,
    body: SettingWrite,
    user: Admin,
    store: Annotated[SettingsStore, Depends(get_settings_store)],
    ops: Annotated[OpsState, Depends(get_ops_state)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> SettingWritten:
    """Write one setting (with its version check and audit row); broadcast maintenance changes."""
    bind_log_context(user_id=user.id)
    await release_connection(session)  # it authenticated the caller; the store has its own
    try:
        written = await store.set(key, body.value, user.id, expected_version=body.version)
    except SettingError as exc:
        status_code = {
            errors.UNKNOWN_SETTING: status.HTTP_404_NOT_FOUND,
            errors.VERSION_CONFLICT: status.HTTP_409_CONFLICT,
        }.get(exc.code, status.HTTP_422_UNPROCESSABLE_CONTENT)
        raise ApiError(status_code, exc.code, exc.params) from exc
    broadcast: Literal["sent", "failed", "not_needed"] = "not_needed"
    if key in BROADCAST_KEYS:
        try:
            await crdt.broadcast(await maintenance_message(store, fresh=True))
            broadcast = "sent"
        except Exception as exc:
            logger.warning("maintenance_broadcast_failed", error=repr(exc))
            broadcast = "failed"
    return SettingWritten(
        **_out(written).model_dump(),
        broadcast=broadcast,
        publishes_in_flight=ops.publishes_in_flight,
    )
