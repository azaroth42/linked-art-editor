"""The scheduler jobs of blue/green rebuilds (Step 2.18 §2.8, §3.12, §3.13; scaffolding).

``rebuild_if_needed``, every ``REBUILD_INTERVAL`` (10 minutes), in order:

1. ``stop_previous``: the previous server is stopped (by name and port, only a managed one) at
   the first run after its grace.
2. A managed active index that does not answer and whose port is free is started again from its
   directory with its name and port (``qlever_active_restarted``); a port something else holds is
   left alone.
3. The trigger rule (item 48): the active index's ``qlever_delta_triples`` above 2.17's
   ``qlever_rebuild_threshold`` requests a rebuild (``trigger = threshold``), unless one is
   running, the previous index still serves, or the last one failed within
   ``RETRY_AFTER_FAILURE_S``. A delta that cannot be read triggers nothing.
4. ``run_rebuild`` when ``qlever_rebuild`` is not terminal (it may run for hours; the scheduler's
   shutdown stops it between phases and batches, and the next run resumes it).

Without the rebuild settings (``LAE_QLEVER_DATA_DIR``, ``LAE_QLEVER_REBUILD_PORTS``, the access
token, ``qlever`` on ``PATH``) it does nothing and says what is missing. Its **Run Now** in the
``api`` process (``JobContext.in_api``) only writes ``requested``, as ``POST
/api/admin/qlever/rebuild`` does; the scheduler's next run carries it out.

``qlever_audit``, daily at ``AUDIT_TIME``: ``lae.sync.audit.audit_index`` (``None`` without
QLever).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import time, timedelta
from pathlib import Path
from typing import Any, Final

import asyncpg

from lae.bootstrap.common import asyncpg_dsn
from lae.curation.referrers import ReferrersUnavailable
from lae.logging import get_logger
from lae.ops.health import active_delta_triples
from lae.scheduler.jobs import JobContext
from lae.settings import Settings
from lae.sync.active import IndexClients, read_active
from lae.sync.audit import audit_index
from lae.sync.control import QLeverControl
from lae.sync.rebuild import (
    IndexControl,
    RebuildError,
    check_configured,
    configuration_missing,
    read_state,
    rebuild_lock,
    request_rebuild,
    run_rebuild,
    stop_previous,
    threshold_due,
    utcnow,
)

REBUILD_JOB_NAME: Final = "rebuild_if_needed"
REBUILD_INTERVAL: Final = timedelta(minutes=10)
AUDIT_JOB_NAME: Final = "qlever_audit"
AUDIT_TIME: Final = time(4, 0)
"""UTC; after ``refresh_usage_counts`` (03:00)."""

logger = get_logger(__name__)


async def restart_active(
    conn: asyncpg.Connection, settings: Settings, control: IndexControl
) -> bool:
    """Start a managed active index that does not answer again, if its port is free (item 43).

    Under ``QLEVER_REBUILD_LOCK`` (never during a swap or rollback); an unmanaged (legacy) index
    is never started. Returns whether it started one.
    """
    index = await read_active(conn, settings)
    if not index.managed or index.name is None or index.port is None or index.dir is None:
        return False
    if await asyncio.to_thread(control.serving, index.name, index.port):
        return False
    if await asyncio.to_thread(control.port_in_use, index.port):
        logger.warning("qlever_active_port_taken", name=index.name, port=index.port)
        return False
    async with rebuild_lock(conn):
        current = await read_active(conn, settings)
        if current.generation != index.generation:
            return False
        try:
            await asyncio.to_thread(control.start, Path(index.dir), index.name, index.port)
        except RebuildError as error:
            logger.error(
                "qlever_active_restart_failed",
                name=index.name,
                port=index.port,
                error=error.as_json(),
            )
            return False
    logger.warning(
        "qlever_active_restarted",
        name=index.name,
        port=index.port,
        generation=index.generation,
    )
    return True


async def _request_in_api(settings: Settings) -> Mapping[str, Any]:
    check_configured(settings)
    conn = await asyncpg.connect(asyncpg_dsn(settings.database_url))
    try:
        state = await request_rebuild(conn, trigger="manual", actor=None, reason="Run Now")
    finally:
        await conn.close()
    return {"requested": state.id}


async def rebuild_if_needed(ctx: JobContext) -> Mapping[str, Any] | None:
    """The job (module docstring); returns a summary for its ``sync_state`` record."""
    settings = ctx.settings
    if ctx.in_api:
        return await _request_in_api(settings)
    missing = configuration_missing(settings)
    if missing:
        return {"configured": False, "missing": missing}
    try:
        control = QLeverControl.create(settings)
    except RebuildError as error:
        return {"configured": False, "missing": error.params.get("missing")}
    return await run_checks(ctx, control)


async def run_checks(ctx: JobContext, control: IndexControl) -> dict[str, Any]:
    """Steps 1-4 of the module docstring with ``control`` (tests pass a fake one)."""
    settings = ctx.settings
    result: dict[str, Any] = {"configured": True}
    conn = await asyncpg.connect(asyncpg_dsn(settings.database_url))
    try:
        try:
            previous = await stop_previous(conn, control, now=utcnow())
        except RebuildError as error:  # a rebuild, rollback or abandon holds the lock
            result["busy"] = error.params
            return result
        result["previous_stopped"] = previous is not None and previous.stopped_at is not None
        result["restarted"] = await restart_active(conn, settings, control)
        delta = await active_delta_triples(ctx.http, ctx.engine, settings)
        threshold = await ctx.settings_store().qlever_rebuild_threshold()
        result["delta_triples"] = delta
        if await threshold_due(conn, delta=delta, threshold=threshold, now=utcnow()):
            try:
                requested = await request_rebuild(
                    conn,
                    trigger="threshold",
                    actor=None,
                    reason=f"delta triples {delta} > {threshold}",
                )
                result["requested"] = requested.id
            except RebuildError as error:
                result["busy"] = error.params
        state = await read_state(conn)
    finally:
        await conn.close()
    if state is not None and not state.terminal and not ctx.should_stop():
        try:
            state = await run_rebuild(settings, control, should_stop=ctx.should_stop)
        except RebuildError as error:
            result["busy"] = error.params
    if state is not None:
        result["rebuild_id"] = state.id
        result["phase"] = state.phase.value
    return result


async def qlever_audit(ctx: JobContext) -> Mapping[str, Any] | None:
    """The nightly consistency audit; ``None`` without QLever."""
    clients = IndexClients(ctx.settings, http_client=ctx.http)
    try:
        summary = await audit_index(ctx.sessions, clients)
    except ReferrersUnavailable as error:
        if error.reason == "qlever_not_configured":
            return None
        raise
    return summary.as_json()
