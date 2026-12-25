"""The FastAPI application factory for the ``api`` process (``lae api``).

``create_app`` registers the routers from ``lae.api``, the health endpoints, request logging,
authentication (``lae.auth.setup.install_auth``: session cookie, OIDC client, settings checks that
raise ``AuthConfigError``), the handler that turns ``lae.api.errors.ApiError`` into a
structured ``{code, path, params}`` body, and the 404 handler that redirects a request for a
record alias to the record (``not_found_handler``, ADR-0030). Its lifespan owns the two
process-wide resources, both kept on ``app.state``: the SQLAlchemy async engine (with its
session factory, see ``lae.db.session.get_session``) and one ``httpx.AsyncClient`` for outgoing
calls to QLever and ``crdt-ws`` (``lae.net.internal``; user-supplied URLs go through
``lae.net.egress`` instead, ADR-0054). Faceted search has an HTTP client, a cache and a gate of its
own (``lae.search.facets.SearchState``, ADR-0074). It also keeps the process's ``SettingsStore``
(``system_settings``, Step 2.17), its ``OpsState`` (publishes past the maintenance gate) and the
``DaemonRunner`` of the dashboard's Run Now and the ``BackupRunner`` of on-demand backups.

``GET /health/ready`` checks PostgreSQL, QLever and the sync queue (``lae.ops.health``);
``GET /metrics`` serves Prometheus text to an authorised scraper (``lae.ops.metrics``).

The built Public Reader script is mounted under ``/reader/assets`` (``lae.reader.assets``).

``openapi_document`` builds the same OpenAPI document as ``GET /openapi.json`` without serving
the application; ``scripts/export_openapi.py`` writes it for the frontend's generated API types.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, FastAPI, Request, Response, status
from fastapi.exception_handlers import http_exception_handler
from pydantic import BaseModel, SecretStr
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.exceptions import HTTPException as StarletteHTTPException

import lae
from lae import api
from lae.api.errors import ApiError, api_error_handler
from lae.auth.setup import install_auth
from lae.crdt.client import CrdtWsClient
from lae.db.session import create_engine, create_sessionmaker
from lae.labels.state import LabelsStatus, check_labels
from lae.logging import RequestContextMiddleware, get_logger
from lae.net.egress import EgressPolicy
from lae.net.internal import internal_client
from lae.ops import health
from lae.ops.errors import pool_exhausted_handler
from lae.ops.health import ComponentStatus, check_active_qlever, check_postgres, check_sync
from lae.ops.maintenance import OPS_STATE, SETTINGS_STORE_STATE, OpsState
from lae.ops.metrics import METRICS_PATH, ApiMetrics, RequestDurationMiddleware, authorize
from lae.reader.assets import mount_assets
from lae.settings import Settings
from lae.settings_store import SettingsStore

HTTP_TIMEOUT_SECONDS = 30.0
"""Default timeout of the shared HTTP client."""

READY_TIMEOUT_SECONDS = health.READY_TIMEOUT_SECONDS
"""Time each readiness check may take before its component counts as failing."""

QLEVER_READY_QUERY = health.QLEVER_READY_QUERY
"""The trivial query ``/health/ready`` sends to QLever."""

METRICS_STATE = "metrics"
DAEMONS_STATE = "daemon_runner"

logger = get_logger(__name__)


class LiveStatus(BaseModel):
    """Body of ``GET /health/live``."""

    status: Literal["ok"] = "ok"


class ReadyStatus(BaseModel):
    """Body of ``GET /health/ready``: overall status, failing and degraded components, all."""

    status: Literal["ok", "degraded", "unavailable"]
    failing: list[str]
    degraded: list[str]
    components: dict[str, ComponentStatus | LabelsStatus]


def get_app_settings(request: Request) -> Settings:
    """FastAPI dependency: the ``Settings`` the application was created with."""
    settings: Settings = request.app.state.settings
    return settings


def get_engine(request: Request) -> AsyncEngine:
    """FastAPI dependency: the process-wide async engine opened by the lifespan."""
    engine: AsyncEngine = request.app.state.engine
    return engine


def get_http_client(request: Request) -> httpx.AsyncClient:
    """FastAPI dependency: the process-wide ``httpx.AsyncClient`` opened by the lifespan."""
    client: httpx.AsyncClient = request.app.state.http_client
    return client


async def _component_status(
    name: str, check: Coroutine[Any, Any, ComponentStatus]
) -> ComponentStatus:
    """Await one readiness check under the timeout; any failure is logged and is ``error``."""
    return await health.component_status(name, check, READY_TIMEOUT_SECONDS)


async def _labels_status(engine: AsyncEngine, label_language: str) -> LabelsStatus:
    """``check_labels`` under the timeout; ``unknown`` if it fails, which fails nothing."""
    try:
        return await asyncio.wait_for(check_labels(engine, label_language), READY_TIMEOUT_SECONDS)
    except Exception as exc:
        logger.warning("labels_state_unreadable", error=type(exc).__name__)
        return "unknown"


health_router = APIRouter(prefix="/health", tags=["health"])


@health_router.get("/live")
async def health_live() -> LiveStatus:
    """Liveness: the process is serving requests. Always 200."""
    return LiveStatus()


@health_router.get(
    "/ready",
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadyStatus}},
)
async def health_ready(
    response: Response,
    settings: Annotated[Settings, Depends(get_app_settings)],
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
) -> ReadyStatus:
    """Readiness: PostgreSQL, QLever (the active index, read per request; Step 2.18) and the
    sync queue.

    503 when a component is ``error``; 200 ``degraded`` while the sync queue lags a minute or
    holds a dead letter (``lae.ops.health``). ``labels`` is only shown: ``stale`` while the
    stored labels wait for ``lae relabel`` (``lae.labels.state``), ``unknown`` if that cannot be
    read; neither changes the status.
    """
    checks: dict[str, Coroutine[Any, Any, ComponentStatus]] = {
        "postgres": check_postgres(engine),
        "qlever": check_active_qlever(client, engine, settings),
        "sync": check_sync(engine),
    }
    labels, results = await asyncio.gather(
        _labels_status(engine, settings.label_language),
        asyncio.gather(*(_component_status(n, c) for n, c in checks.items())),
    )
    found: dict[str, ComponentStatus] = dict(zip(checks, results, strict=True))
    found.setdefault("qlever", "not_configured")
    components = {name: found[name] for name in ("postgres", "qlever", "sync")}
    failing = [name for name, result in components.items() if result == "error"]
    degraded = [name for name, result in components.items() if result == "degraded"]
    if failing:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    overall: Literal["ok", "degraded", "unavailable"] = (
        "unavailable" if failing else "degraded" if degraded else "ok"
    )
    return ReadyStatus(
        status=overall,
        failing=failing,
        degraded=degraded,
        components={**components, "labels": labels},
    )


async def serve_metrics(request: Request) -> Response:
    """``GET /metrics``: Prometheus text for an authorised scraper (``lae.ops.metrics``)."""
    app = request.app
    settings: Settings = app.state.settings
    authorize(request, settings)
    metrics: ApiMetrics = getattr(app.state, METRICS_STATE)
    try:
        await metrics.refresh(
            engine=app.state.engine,
            http=app.state.http_client,
            settings=settings,
            store=getattr(app.state, SETTINGS_STORE_STATE),
            ops=getattr(app.state, OPS_STATE),
        )
    except TimeoutError:
        logger.warning("metrics_refresh_timed_out")
    return metrics.render()


async def not_found_handler(request: Request, exc: Exception) -> Response:
    """Answer a 404 for an unrouted path with a 301 when the path is a record alias (ADR-0030).

    Every other ``HTTPException`` gets FastAPI's default answer.
    """
    from lae.api.public import alias_fallback

    assert isinstance(exc, StarletteHTTPException)
    if exc.status_code == status.HTTP_404_NOT_FOUND:
        redirect = await alias_fallback(request)
        if redirect is not None:
            return redirect
    return await http_exception_handler(request, exc)


def create_app(
    settings: Settings, *, http_transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    """Build the ``api`` application; ``http_transport`` replaces the network in tests.

    Raises ``lae.auth.setup.AuthConfigError`` when the authentication settings must not be served.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Validation's schemas and shapes (Step 1.9), the Public Reader's template and strings
        # (Step 1.21), the UI Profiles (Step 1.18) and the starter templates (Step 2.10) are
        # loaded now, so that a broken file stops the start instead of failing the first request.
        # lae.api.validation imports lae.publish.service, which imports lae.api.records, which
        # imports this module: imported here, not at the top.
        from lae.api.backups import BACKUPS_STATE
        from lae.api.profiles import warm_up as warm_up_profiles
        from lae.api.validation import SNAPSHOT_SOURCE_STATE
        from lae.backup.runner import BackupRunner
        from lae.ops.daemons import DaemonRunner
        from lae.profiles.templates import warm_up as warm_up_templates
        from lae.reader.render import warm_up as warm_up_reader
        from lae.scheduler.main import registered_jobs
        from lae.search.facets import SEARCH_STATE, SearchState
        from lae.validation import warm_up

        await asyncio.to_thread(warm_up)
        await asyncio.to_thread(warm_up_reader)
        await asyncio.to_thread(warm_up_profiles)
        await asyncio.to_thread(warm_up_templates)
        engine = create_engine(settings)
        # QLever and crdt-ws only (operator-configured, ADR-0054); never a user-supplied URL.
        http_client = internal_client(timeout=HTTP_TIMEOUT_SECONDS, transport=http_transport)
        sessions = create_sessionmaker(engine)
        app.state.engine = engine
        app.state.sessionmaker = sessions
        app.state.http_client = http_client
        search = SearchState.open(settings, None if http_transport is None else http_client)
        setattr(app.state, SEARCH_STATE, search)
        # system_settings (Step 2.17): a short per-process cache; written through the store.
        setattr(app.state, SETTINGS_STORE_STATE, SettingsStore(sessions, settings))
        setattr(app.state, OPS_STATE, OpsState())
        daemons = DaemonRunner(
            registered_jobs(settings),
            settings=settings,
            engine=engine,
            sessions=sessions,
            http=http_client,
        )
        setattr(app.state, DAEMONS_STATE, daemons)
        # On-demand backups and restore checks (Step 2.19).
        backups = BackupRunner(settings, engine=engine, sessions=sessions)
        setattr(app.state, BACKUPS_STATE, backups)
        # Live drafts are read from crdt-ws (decision A4); validation's SnapshotReader.
        setattr(app.state, SNAPSHOT_SOURCE_STATE, CrdtWsClient.from_settings(settings, http_client))
        if await _labels_status(engine, settings.label_language) == "stale":
            logger.warning("labels_stale", run="lae relabel")
        try:
            yield
        finally:
            await backups.stop()
            await daemons.stop()
            await search.aclose()
            await http_client.aclose()
            await engine.dispose()

    app = FastAPI(title="Laertes", version=lae.__version__, lifespan=lifespan)
    app.state.settings = settings
    # User-supplied URLs (the Resource Introspection Proxy) are fetched only under this policy.
    app.state.egress_policy = EgressPolicy.from_settings(settings)
    install_auth(app, settings, http_transport)
    app.add_middleware(RequestContextMiddleware)
    metrics = ApiMetrics()
    setattr(app.state, METRICS_STATE, metrics)
    app.add_middleware(RequestDurationMiddleware, metrics=metrics)
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(PoolTimeoutError, pool_exhausted_handler)
    app.add_exception_handler(StarletteHTTPException, not_found_handler)
    app.include_router(health_router)
    app.add_api_route(METRICS_PATH, serve_metrics, methods=["GET"], include_in_schema=False)
    for router in api.routers():
        app.include_router(router)
    mount_assets(app, settings)
    return app


def openapi_document() -> dict[str, Any]:
    """Return the ``api`` application's OpenAPI document without serving it or reading ``LAE_*``.

    The routes do not depend on the settings, so the defaults are used; the environment is
    ignored so the document is the same on every machine.
    """
    settings = Settings.model_construct(session_secret=SecretStr("openapi-export"))
    return create_app(settings).openapi()
