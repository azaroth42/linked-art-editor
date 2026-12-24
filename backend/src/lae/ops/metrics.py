"""``GET /metrics`` of ``api`` (Prometheus text, ``prometheus-client``; Phase 2 Step 2.17).

Gauges, refreshed when scraped (an unavailable source gives ``NaN``):

- ``lae_outbox_pending``, ``lae_outbox_failed``, ``lae_sync_lag_seconds``: the sync queue from
  Postgres (``lae.ops.outbox``; the sync worker's own listener reports the same, contract 1.11);
- ``lae_qlever_delta_triples``: from QLever's ``/metrics`` (``lae.ops.health``);
- ``lae_rooms_open``, ``lae_ws_connections``: from ``crdt-ws`` (``GET /internal/system/stats``;
  the second counts room sockets and ``/ws/system`` sockets);
- ``lae_crdt_updates_written``, ``lae_crdt_batches_written`` (totals since ``crdt-ws`` started),
  ``lae_crdt_updates_waiting``, ``lae_crdt_oldest_waiting_seconds``: the rooms' batched writes,
  from the same answer (issue #179). A room whose oldest update waits for seconds is behind;
- ``lae_maintenance_mode`` (0 or 1), ``lae_publish_in_flight`` (requests of this process past
  the maintenance gate: publish and every other gated record write, ``lae.ops.maintenance``).

Histogram ``lae_http_request_duration_seconds{method, route}``: every request of this process,
labelled with the route's path template (``/api/records/{record_id}``), ``unmatched`` for a
path no route has, so the label set stays bounded. ``/metrics`` itself is not observed.

**Who may scrape** (``authorize``): with ``LAE_METRICS_TOKEN`` set, a request must carry
``Authorization: Bearer <token>`` (compared in constant time), else 401. Without it, ``/metrics``
answers 404 except under ``LAE_ENV=development`` or ``test`` to a request from a loopback peer
that carries no ``X-Forwarded-For`` (a reverse proxy on the same host would otherwise make every
public request look local). The reverse proxy should not route ``/metrics`` at all
(deploy/README.md); the token is the second line. The sync worker keeps its own listener on
``LAE_SYNC_METRICS_HOST:LAE_SYNC_METRICS_PORT`` (Step 1.11), unchanged.
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import math
import time
from typing import Final

import httpx
from fastapi import Request, status
from fastapi.responses import Response
from prometheus_client import CollectorRegistry, Gauge, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from lae.api.errors import ApiError
from lae.crdt.client import CrdtWsClient
from lae.logging import get_logger
from lae.ops.errors import METRICS_TOKEN_REQUIRED
from lae.ops.health import active_delta_triples
from lae.ops.maintenance import OpsState
from lae.ops.outbox import outbox_stats
from lae.settings import Settings
from lae.settings_store import SettingsStore

METRICS_PATH: Final = "/metrics"
UNMATCHED: Final = "unmatched"
OPEN_ENVS: Final = frozenset({"development", "test"})
SCRAPE_TIMEOUT_SECONDS: Final = 5.0

logger = get_logger(__name__)


class ApiMetrics:
    """The metrics of one ``api`` process, in a registry of its own."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry(auto_describe=True)
        self.request_duration = Histogram(
            "lae_http_request_duration_seconds",
            "Time to answer an HTTP request, by route template.",
            ("method", "route"),
            registry=self.registry,
        )

        def gauge(name: str, documentation: str) -> Gauge:
            return Gauge(name, documentation, registry=self.registry)

        self.outbox_pending = gauge("lae_outbox_pending", "Outbox events waiting for QLever.")
        self.outbox_failed = gauge("lae_outbox_failed", "Outbox events that are dead letters.")
        self.sync_lag = gauge(
            "lae_sync_lag_seconds", "Age of the oldest pending outbox event in seconds."
        )
        self.delta_triples = gauge(
            "lae_qlever_delta_triples", "Delta triples of the live QLever index."
        )
        self.rooms_open = gauge("lae_rooms_open", "Draft rooms in the memory of crdt-ws.")
        self.ws_connections = gauge(
            "lae_ws_connections", "WebSockets served by crdt-ws (rooms and /ws/system)."
        )
        self.crdt_updates_written = gauge(
            "lae_crdt_updates_written", "Updates crdt-ws rooms have written since it started."
        )
        self.crdt_batches_written = gauge(
            "lae_crdt_batches_written", "Transactions those updates were written in."
        )
        self.crdt_updates_waiting = gauge(
            "lae_crdt_updates_waiting", "Updates waiting in crdt-ws rooms to be written."
        )
        self.crdt_oldest_waiting = gauge(
            "lae_crdt_oldest_waiting_seconds", "How long the oldest of them has waited."
        )
        self.maintenance = gauge("lae_maintenance_mode", "1 while maintenance mode is on.")
        self.publish_in_flight = gauge(
            "lae_publish_in_flight", "Record-writing requests of this process past the gate."
        )

    async def refresh(
        self,
        *,
        engine: AsyncEngine,
        http: httpx.AsyncClient,
        settings: Settings,
        store: SettingsStore,
        ops: OpsState,
    ) -> None:
        """Read every gauge's source; a source that fails sets its gauges to ``NaN``."""

        async def outbox() -> None:
            try:
                async with AsyncSession(engine) as session:
                    stats = await outbox_stats(session)
            except Exception as exc:
                logger.warning("metrics_outbox_unreadable", error=type(exc).__name__)
                for item in (self.outbox_pending, self.outbox_failed, self.sync_lag):
                    item.set(math.nan)
                return
            self.outbox_pending.set(stats.pending)
            self.outbox_failed.set(stats.failed)
            self.sync_lag.set(stats.lag_seconds)

        async def qlever() -> None:
            delta = await active_delta_triples(http, engine, settings)
            self.delta_triples.set(math.nan if delta is None else delta)

        async def rooms() -> None:
            try:
                stats = await CrdtWsClient.from_settings(settings, http).system_stats()
            except Exception as exc:
                logger.warning("metrics_crdt_ws_unreadable", error=type(exc).__name__)
                for item in (
                    self.rooms_open,
                    self.ws_connections,
                    self.crdt_updates_written,
                    self.crdt_batches_written,
                    self.crdt_updates_waiting,
                    self.crdt_oldest_waiting,
                ):
                    item.set(math.nan)
                return
            self.rooms_open.set(stats.rooms_open)
            self.ws_connections.set(stats.room_sockets + stats.system_sockets)
            self.crdt_updates_written.set(stats.updates_written)
            self.crdt_batches_written.set(stats.batches_written)
            self.crdt_updates_waiting.set(stats.updates_waiting)
            self.crdt_oldest_waiting.set(stats.oldest_waiting_seconds)

        async def maintenance() -> None:
            try:
                self.maintenance.set(1 if await store.maintenance_mode() else 0)
            except Exception:
                self.maintenance.set(math.nan)

        self.publish_in_flight.set(ops.publishes_in_flight)
        await asyncio.wait_for(
            asyncio.gather(outbox(), qlever(), rooms(), maintenance()), SCRAPE_TIMEOUT_SECONDS
        )

    def render(self) -> Response:
        """The registry in Prometheus text format."""
        return Response(generate_latest(self.registry), media_type=CONTENT_TYPE_LATEST)


def authorize(request: Request, settings: Settings) -> None:
    """Allow the scrape, or raise 401 / 404 (module docstring, "Who may scrape")."""
    token = settings.metrics_token
    if token is not None and token.get_secret_value():  # an empty token is no token
        scheme, _, given = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            given.strip().encode(), token.get_secret_value().encode()
        ):
            raise ApiError(
                status.HTTP_401_UNAUTHORIZED,
                METRICS_TOKEN_REQUIRED,
                headers={"WWW-Authenticate": "Bearer"},
            )
        return
    peer = request.client.host if request.client is not None else ""
    if settings.env in OPEN_ENVS and _loopback(peer) and "x-forwarded-for" not in request.headers:
        return
    raise HTTPException(status.HTTP_404_NOT_FOUND)


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host in {"localhost", "testclient"}


class RequestDurationMiddleware:
    """Observe every request's duration in ``lae_http_request_duration_seconds``."""

    def __init__(self, app: ASGIApp, metrics: ApiMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") == METRICS_PATH:
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        try:
            await self.app(scope, receive, send)
        finally:
            route = scope.get("route")
            template = getattr(route, "path", None) or UNMATCHED
            self.metrics.request_duration.labels(scope.get("method", ""), template).observe(
                time.perf_counter() - started
            )
