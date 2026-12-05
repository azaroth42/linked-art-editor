"""Readiness checks and the Health dashboard's data (Phase 2 Step 2.17).

``GET /health/ready`` (``lae.app``) has three components:

- ``postgres``: ``SELECT 1`` within 2 s; ``error`` otherwise.
- ``qlever``: ``ASK {}`` on ``LAE_QLEVER_URL`` within 2 s; ``error`` otherwise;
  ``not_configured`` without the URL.
- ``sync``: the outbox (``lae.ops.outbox.outbox_stats``) within 2 s. ``degraded`` while the
  oldest pending event is ``SYNC_LAG_LIMIT_SECONDS`` (60 s) old or more, or an open dead letter
  exists (contract 1.11 §7.5: degraded, not failing; open: not healed by a later event, not
  acknowledged with Skip, ``lae.ops.outbox``); ``error`` only if it cannot be read.

Only ``error`` fails readiness (503, ``status: "unavailable"``): a lagging sync worker leaves
``api`` able to serve everything it serves (the public record pages read Postgres), so taking
it out of a load balancer would only make things worse. ``degraded`` answers 200 with
``status: "degraded"`` and the component listed in ``degraded``.

``lae_qlever_delta_triples`` is read from QLever's own Prometheus ``/metrics`` (needs
``--enable-metrics`` and the access token, ``deploy/Qleverfile``; Spike S1 §3): the unlabelled
``qlever_delta_triples`` sample if QLever exports one, else the sum of its ``type`` samples
(``inserted`` + ``deleted``).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Coroutine
from typing import Any, Final, Literal

import httpx
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.logging import get_logger
from lae.ops.outbox import OutboxStats, outbox_stats
from lae.settings import Settings
from lae.sync.active import ActiveIndexError, read_active_session

READY_TIMEOUT_SECONDS: Final = 2.0
"""Time each readiness check may take before its component counts as failing."""

SYNC_LAG_LIMIT_SECONDS: Final = 60.0
"""A pending event this old makes the ``sync`` component degraded."""

QLEVER_READY_QUERY: Final = "ASK {}"
"""The trivial query ``/health/ready`` sends to QLever."""

DELTA_METRIC: Final = "qlever_delta_triples"

ComponentStatus = Literal["ok", "degraded", "error", "not_configured"]

logger = get_logger(__name__)


async def check_postgres(engine: AsyncEngine) -> ComponentStatus:
    """Run ``SELECT 1``; raise if PostgreSQL cannot answer."""
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
    return "ok"


async def check_qlever(client: httpx.AsyncClient, qlever_url: str) -> ComponentStatus:
    """Send ``ASK {}`` to the QLever query endpoint; raise unless it answers with a boolean."""
    response = await client.get(
        qlever_url,
        params={"query": QLEVER_READY_QUERY},
        headers={"Accept": "application/sparql-results+json"},
        timeout=READY_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    if not isinstance(response.json().get("boolean"), bool):
        raise ValueError("QLever answered ASK without a boolean result")
    return "ok"


def sync_status(stats: OutboxStats) -> ComponentStatus:
    """``degraded`` with an open dead letter or a lag of a minute or more, else ``ok``."""
    if stats.open_failed > 0 or stats.lag_seconds >= SYNC_LAG_LIMIT_SECONDS:
        return "degraded"
    return "ok"


async def check_sync(engine: AsyncEngine) -> ComponentStatus:
    """The ``sync`` component from the outbox counts."""
    async with AsyncSession(engine) as session:
        return sync_status(await outbox_stats(session))


async def component_status(
    name: str, check: Coroutine[Any, Any, ComponentStatus], seconds: float
) -> ComponentStatus:
    """Await one readiness check for at most ``seconds``; any failure is logged and is ``error``."""
    try:
        return await asyncio.wait_for(check, seconds)
    except Exception as exc:
        logger.warning("readiness_check_failed", component=name, error=repr(exc))
        return "error"


def qlever_metrics_url(qlever_url: str) -> str:
    """``/metrics`` on the QLever server of ``qlever_url``."""
    return str(httpx.URL(qlever_url).copy_with(path="/metrics", query=None, fragment=None))


def parse_delta_triples(body: str) -> int | None:
    """The delta-triple count in QLever's metrics text, or ``None`` if it has none."""
    total: float | None = None
    for family in text_string_to_metric_families(body):
        if family.name != DELTA_METRIC:
            continue
        for sample in family.samples:
            if sample.name != DELTA_METRIC:
                continue
            if not sample.labels:
                return int(sample.value)
            total = (total or 0.0) + sample.value
    return None if total is None else int(total)


async def active_qlever_url(engine: AsyncEngine, settings: Settings) -> str | None:
    """The query URL of the active index (``sync_state.qlever_active``, read now; Step 2.18), or
    ``None`` without QLever. Raises ``ActiveIndexError`` when the row does not parse."""
    async with AsyncSession(engine) as session:
        index = await read_active_session(session, settings)
    return index.url if index.configured else None


async def check_active_qlever(
    client: httpx.AsyncClient, engine: AsyncEngine, settings: Settings
) -> ComponentStatus:
    """``check_qlever`` of the active index; ``not_configured`` without QLever. An unreadable
    ``qlever_active`` row raises (the component is ``error``). While PostgreSQL cannot be read
    the check falls back to ``LAE_QLEVER_URL``, so the failure is named ``postgres``, not
    ``qlever``."""
    try:
        url = await active_qlever_url(engine, settings)
    except ActiveIndexError:
        raise
    except Exception as exc:
        logger.warning("qlever_active_not_read", error=type(exc).__name__)
        url = settings.qlever_url or None
    if url is None:
        return "not_configured"
    return await check_qlever(client, url)


async def active_delta_triples(
    client: httpx.AsyncClient, engine: AsyncEngine, settings: Settings
) -> int | None:
    """``qlever_delta_triples`` of the active index; ``None`` if it cannot be read."""
    try:
        url = await active_qlever_url(engine, settings)
    except Exception as exc:
        logger.warning("qlever_metrics_unreadable", error=type(exc).__name__)
        return None
    return await qlever_delta_triples(client, settings, url)


async def qlever_delta_triples(
    client: httpx.AsyncClient, settings: Settings, qlever_url: str | None
) -> int | None:
    """Read ``qlever_delta_triples`` from ``/metrics`` of the QLever at ``qlever_url`` (the
    active index's, ``active_delta_triples``); ``None`` if unavailable."""
    if not qlever_url:
        return None
    headers = {}
    if settings.qlever_access_token is not None:
        headers["Authorization"] = f"Bearer {settings.qlever_access_token.get_secret_value()}"
    try:
        response = await client.get(
            qlever_metrics_url(qlever_url),
            headers=headers,
            timeout=READY_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return parse_delta_triples(response.text)
    except Exception as exc:
        logger.warning("qlever_metrics_unreadable", error=type(exc).__name__)
        return None


async def timed(check: Coroutine[Any, Any, Any]) -> tuple[Any, float]:
    """Run ``check``; return its result and the seconds it took."""
    started = time.perf_counter()
    result = await check
    return result, round(time.perf_counter() - started, 4)
