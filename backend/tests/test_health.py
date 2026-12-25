"""Tests for ``GET /health/live`` and ``GET /health/ready`` (Phase 1 Step 1.1, Step 2.17).

The app runs in-process with its lifespan. QLever is replaced by an ``httpx.MockTransport``
(no network in unit tests); "Postgres down" is an unreachable URL. Tests that need Postgres up
use the ``db_url`` fixture and are therefore marked ``integration``.

Every test database is shared by the tests of one worker, so its outbox may hold events of other
tests: the tests of the PostgreSQL and QLever components pin the ``sync`` component with
``sync_ok``; ``sync`` itself is tested through ``lae.app.check_sync``'s replacement and through
``lae.ops.health.sync_status``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
import pytest

import lae.app
from lae.app import QLEVER_READY_QUERY, create_app
from lae.ops.health import ComponentStatus, sync_status
from lae.ops.outbox import OutboxStats
from lae.settings import Settings

UNREACHABLE_DATABASE_URL = "postgresql+asyncpg://lae@127.0.0.1:1/lae_unreachable"
QLEVER_URL = "http://qlever.test:7010"

QLeverHandler = Callable[[httpx.Request], Awaitable[httpx.Response]]


async def qlever_up(request: httpx.Request) -> httpx.Response:
    """A QLever that answers ``ASK {}`` like QLever 0.6 does."""
    return httpx.Response(200, json={"boolean": True, "head": {}})


async def no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"unexpected outgoing request: {request.method} {request.url}")


@asynccontextmanager
async def serve(
    database_url: str, qlever_url: str | None = None, qlever: QLeverHandler = no_network
) -> AsyncIterator[httpx.AsyncClient]:
    """Run ``create_app`` with its lifespan; yield a client that calls it in-process."""
    settings = Settings(database_url=database_url, qlever_url=qlever_url)
    app = create_app(settings, http_transport=httpx.MockTransport(qlever))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
            yield client


@pytest.fixture(autouse=True)
def labels_are_fresh(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the ``labels`` component as ``sync_ok`` pins ``sync`` (rows of other tests), where
    there is a database; its own tests are in ``tests/labels/test_labels_state.py``."""
    if "db_url" in request.fixturenames:

        async def check_labels(engine: object, label_language: str) -> str:
            return "ok"

        monkeypatch.setattr(lae.app, "check_labels", check_labels)


def pin_sync(monkeypatch: pytest.MonkeyPatch, result: ComponentStatus) -> None:
    async def check_sync(engine: object) -> ComponentStatus:
        return result

    monkeypatch.setattr(lae.app, "check_sync", check_sync)


@pytest.fixture
def sync_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    pin_sync(monkeypatch, "ok")


async def test_live_is_ok_even_when_postgres_is_down() -> None:
    async with serve(UNREACHABLE_DATABASE_URL) as client:
        response = await client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_is_503_naming_postgres_and_sync_when_postgres_is_down() -> None:
    async with serve(UNREACHABLE_DATABASE_URL) as client:
        response = await client.get("/health/ready")
    assert response.status_code == 503
    # The outbox lives in PostgreSQL: the sync queue cannot be read either.
    assert response.json() == {
        "status": "unavailable",
        "failing": ["postgres", "sync"],
        "degraded": [],
        "components": {
            "postgres": "error",
            "qlever": "not_configured",
            "sync": "error",
            "labels": "unknown",
        },
    }


@pytest.mark.usefixtures("sync_ok")
async def test_ready_is_200_with_postgres_up_and_qlever_not_configured(db_url: str) -> None:
    async with serve(db_url) as client:
        response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "failing": [],
        "degraded": [],
        "components": {"postgres": "ok", "qlever": "not_configured", "sync": "ok", "labels": "ok"},
    }


@pytest.mark.usefixtures("sync_ok")
async def test_ready_is_200_with_postgres_and_qlever_up(db_url: str) -> None:
    seen: list[httpx.Request] = []

    async def qlever(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return await qlever_up(request)

    async with serve(db_url, QLEVER_URL, qlever) as client:
        response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "failing": [],
        "degraded": [],
        "components": {"postgres": "ok", "qlever": "ok", "sync": "ok", "labels": "ok"},
    }
    [request] = seen
    assert request.method == "GET"
    assert str(request.url.copy_with(query=None)) == QLEVER_URL
    assert request.url.params["query"] == QLEVER_READY_QUERY
    assert request.headers["accept"] == "application/sparql-results+json"


async def qlever_refuses(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


async def qlever_errors(request: httpx.Request) -> httpx.Response:
    return httpx.Response(500, text="internal error")


async def qlever_not_sparql(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"something": "else"})


@pytest.mark.usefixtures("sync_ok")
@pytest.mark.parametrize("qlever", [qlever_refuses, qlever_errors, qlever_not_sparql])
async def test_ready_is_503_naming_qlever_when_qlever_fails(
    db_url: str, qlever: QLeverHandler
) -> None:
    async with serve(db_url, QLEVER_URL, qlever) as client:
        response = await client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "failing": ["qlever"],
        "degraded": [],
        "components": {"postgres": "ok", "qlever": "error", "sync": "ok", "labels": "ok"},
    }


async def test_ready_names_every_failing_component() -> None:
    async with serve(UNREACHABLE_DATABASE_URL, QLEVER_URL, qlever_refuses) as client:
        response = await client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["failing"] == ["postgres", "qlever", "sync"]


async def test_ready_counts_a_slow_component_as_failing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lae.app, "READY_TIMEOUT_SECONDS", 0.05)

    async def qlever_hangs(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(10)
        return await qlever_up(request)

    async with serve(UNREACHABLE_DATABASE_URL, QLEVER_URL, qlever_hangs) as client:
        response = await asyncio.wait_for(client.get("/health/ready"), timeout=5)
    assert response.status_code == 503
    assert response.json()["components"]["qlever"] == "error"


async def test_a_degraded_sync_queue_keeps_ready_at_200(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin_sync(monkeypatch, "degraded")
    async with serve(db_url) as client:
        response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "degraded",
        "failing": [],
        "degraded": ["sync"],
        "components": {
            "postgres": "ok",
            "qlever": "not_configured",
            "sync": "degraded",
            "labels": "ok",
        },
    }


@pytest.mark.parametrize(
    ("stats", "expected"),
    [
        (OutboxStats(pending=0, failed=0, lag_seconds=0.0), "ok"),
        (OutboxStats(pending=500, failed=0, lag_seconds=59.9), "ok"),
        (OutboxStats(pending=1, failed=0, lag_seconds=60.0), "degraded"),
        # Healed or acknowledged dead letters do not count; open ones do.
        (OutboxStats(pending=0, failed=3, lag_seconds=0.0, open_failed=0), "ok"),
        (OutboxStats(pending=0, failed=3, lag_seconds=0.0, open_failed=1), "degraded"),
    ],
)
def test_sync_status(stats: OutboxStats, expected: ComponentStatus) -> None:
    assert sync_status(stats) == expected


async def test_health_endpoints_need_no_authentication() -> None:
    # Probes carry no credentials; neither endpoint may answer 401 or 403.
    async with serve(UNREACHABLE_DATABASE_URL) as client:
        for path in ("/health/live", "/health/ready"):
            response = await client.get(path)
            assert response.status_code not in (401, 403), path
