"""The scheduler's two jobs for the names tables (contract 2.20c §3.5).

- ``autocomplete_index``, every 10 minutes: indexes what a sidecar load left ``pending``, for at
  most ``INDEX_MINUTES``.
- ``autocomplete_audit``, daily: adds whatever is missing, then audits a sample. A finding other
  than ``pending`` is logged as the error ``autocomplete_audit_failed``.

Both do nothing while a build holds the lock.
"""

from __future__ import annotations

import time as monotonic_time
from collections.abc import Mapping
from datetime import time, timedelta
from typing import Any, Final

import asyncpg

from lae.autocomplete.audit import DEFAULT_SAMPLE, check
from lae.autocomplete.build import ONLINE_BATCH, Runner, Tally, build_running, fill
from lae.autocomplete.store import index_pending, read_state
from lae.bootstrap.common import asyncpg_dsn
from lae.logging import get_logger
from lae.scheduler.jobs import JobContext

INDEX_JOB_NAME: Final = "autocomplete_index"
INDEX_INTERVAL: Final = timedelta(minutes=10)
INDEX_MINUTES: Final = 5.0

AUDIT_JOB_NAME: Final = "autocomplete_audit"
AUDIT_TIME: Final = time(4, 30)
"""UTC; after the nightly usage counts and the QLever audit have begun."""

BUILD_RUNNING: Final[Mapping[str, Any]] = {"skipped": "build_running"}
NOT_READY: Final[Mapping[str, Any]] = {"skipped": "not_ready"}

logger = get_logger(__name__)


async def index_job(ctx: JobContext) -> Mapping[str, Any]:
    """``autocomplete_index``: index pending entities until none is left or the time is up."""
    conn = await asyncpg.connect(asyncpg_dsn(ctx.settings.database_url))
    try:
        until = monotonic_time.monotonic() + INDEX_MINUTES * 60
        indexed = 0
        while monotonic_time.monotonic() < until and not ctx.should_stop():
            if await build_running(conn):
                return {**BUILD_RUNNING, "indexed": indexed}
            done = await index_pending(conn, limit=ONLINE_BATCH)
            if done == 0:
                break
            indexed += done
        left = await conn.fetchval("SELECT count(*) FROM autocomplete_entities WHERE pending")
    finally:
        await conn.close()
    return {"indexed": indexed, "pending": left}


async def audit_job(ctx: JobContext) -> Mapping[str, Any]:
    """``autocomplete_audit``: fill what is missing, then check a sample."""
    dsn = asyncpg_dsn(ctx.settings.database_url)
    conn = await asyncpg.connect(dsn)
    try:
        if await build_running(conn):
            return BUILD_RUNNING
        if not (await read_state(conn)).ready:
            return NOT_READY  # a build is due, which does all of this
        tally = Tally()
        await fill(Runner(conn, dsn), tally)

        async def stop() -> bool:
            return ctx.should_stop() or await build_running(conn)

        found = await check(conn, sample=DEFAULT_SAMPLE, stop=stop)
    finally:
        await conn.close()
    if found.errors or not found.looked or not tally.complete:
        logger.error(
            "autocomplete_audit_failed",
            findings=dict(found.counts),
            uris=[uri for finding in found.uris.values() for uri in finding][:20],
            left_locked=tally.left_locked,
            unreadable_sources=tally.unreadable,
        )
    return {"filled": tally.filled, "checked": found.checked, "findings": dict(found.counts)}
