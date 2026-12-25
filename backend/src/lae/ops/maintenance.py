"""Read-only maintenance mode: the gate in front of every record write (Step 2.17, ADR-0058).

When the setting ``maintenance_mode`` is true (``lae.settings_store``):

- the record-writing endpoints of ``api`` answer **503** ``LAE-OPS-001`` before they do any
  work: publish, discard, create, create from a template, clone, revert to a revision, delete,
  merge, unmerge, batch commit and batch revert. The check is a FastAPI
  dependency (``maintenance_gate``, ``publish_gate``) that runs after authentication (so a
  caller without the permission still gets its 401/403) and before the endpoint. It reads the
  setting in a short session of its own (closed before the endpoint starts, so the endpoint's
  transactions are untouched), **not** from the cache, so a request whose gate runs after the
  setting committed is always refused;
- ``crdt-ws`` drops every document update a socket sends and tells it with the typed message
  ``{"type": "maintenance"}`` (``lae.crdt.rooms``), and refuses ``POST /internal/rooms/{id}/apply``
  with the same 503;
- the scheduler's draft reaper does not run (drafts nobody could edit are not expired);
- everything that only reads keeps working: ``/id/{uuid}``, ``/api/search``, the Public
  Reader, ``/sparql``, ``/activity/stream``, opening a draft read-only, validation. Value Set
  administration, comments, extending a draft's TTL and the settings themselves stay writable
  (an administrator must be able to turn maintenance mode off).

**The race: a gate, not a drain.** The gate refuses what *arrives* after the switch. A publish
whose gate ran before the setting committed is not interrupted: it runs its transaction to the
end and commits, possibly a little after maintenance mode is on (its transaction is unchanged;
conventions §10). Likewise a room update that passed the check is persisted and broadcast, and
``crdt-ws`` sees the switch at the latest ``CACHE_SECONDS`` after the commit (at once when
``api``'s broadcast arrives). So "maintenance mode is on" means "no new write starts"; work
that needs a quiet database waits until ``lae_publish_in_flight`` (``GET /metrics``, and the
``publishes_in_flight`` field of the settings answer and of the Health dashboard) is 0. Despite
its name it counts every request of this ``api`` process that is past the gate and has not
finished, not publishes alone: a batch commit writes its records in several transactions of
one request, and a merge, a delete or a revert writes records as well, so a count of publishes
only would read 0 while one of those was still writing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Final

from fastapi import Depends, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lae.api.errors import ApiError
from lae.db.models import SystemSetting
from lae.db.session import get_session, release_connection
from lae.ops.errors import MAINTENANCE
from lae.settings_store import SPECS, SettingsStore

SETTINGS_STORE_STATE: Final = "settings_store"
"""``app.state`` attribute holding the process's ``SettingsStore``."""

OPS_STATE: Final = "ops_state"
"""``app.state`` attribute holding the process's :class:`OpsState`."""

RETRY_AFTER_SECONDS: Final = 60
"""``Retry-After`` of a 503 ``LAE-OPS-001``."""


@dataclass
class OpsState:
    """Counters of one ``api`` process."""

    publishes_in_flight: int = 0
    """Requests past the maintenance gate (publish and every other gated record write) whose
    endpoint has not finished."""


def get_settings_store(request: Request) -> SettingsStore:
    """FastAPI dependency: the process's ``SettingsStore``."""
    store: SettingsStore = getattr(request.app.state, SETTINGS_STORE_STATE)
    return store


def get_ops_state(request: Request) -> OpsState:
    """FastAPI dependency: the process's ``OpsState``."""
    state: OpsState = getattr(request.app.state, OPS_STATE)
    return state


async def maintenance_on(session: AsyncSession) -> bool:
    """Whether maintenance mode is on, as committed now (read through ``session``)."""
    stored = await session.scalar(
        select(SystemSetting.value).where(SystemSetting.key == "maintenance_mode")
    )
    try:
        return bool(SPECS["maintenance_mode"].validate(stored)) if stored is not None else False
    except ValueError:
        return False


def maintenance_error() -> ApiError:
    """The 503 every gated write answers during maintenance."""
    return ApiError(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        MAINTENANCE,
        {},
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )


async def _maintenance_on_now(request: Request) -> bool:
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessions() as session:
        return await maintenance_on(session)


async def maintenance_gate(
    request: Request,
    ops: Annotated[OpsState, Depends(get_ops_state)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AsyncIterator[None]:
    """Dependency of a record-writing endpoint: 503 ``LAE-OPS-001`` in maintenance mode.

    Put it after the endpoint's permission dependency, so authentication answers first. A
    request it lets through is counted in ``publishes_in_flight`` until its endpoint has
    finished, however it ends (an error, a cancelled request).

    The request's session has only authenticated the caller. Its connection goes back first: the
    gate reads with a connection of its own, and requests that each hold one while they wait for
    another would exhaust the pool for ``LAE_DB_POOL_TIMEOUT`` seconds (issue #357).
    """
    await release_connection(session)
    if await _maintenance_on_now(request):
        raise maintenance_error()
    ops.publishes_in_flight += 1
    try:
        yield
    finally:
        ops.publishes_in_flight -= 1


publish_gate = maintenance_gate
"""The gate of publish: the same check and the same count (kept as a name of its own)."""

MaintenanceGate = Annotated[None, Depends(maintenance_gate)]
"""Type of the gate parameter: ``_open: MaintenanceGate`` after the user parameter."""

PublishGate = MaintenanceGate
