"""``GET /metrics`` of ``api`` (Phase 2 Step 2.17): who may scrape, and what it shows."""

from __future__ import annotations

import math

import httpx
import pytest
from prometheus_client.parser import text_string_to_metric_families
from pydantic import SecretStr
from starlette.exceptions import HTTPException
from starlette.requests import Request

from lae.crdt.server import SystemStats
from lae.ops.errors import METRICS_TOKEN_REQUIRED
from lae.ops.health import parse_delta_triples
from lae.ops.metrics import authorize
from lae.settings import Settings
from tests.api.conftest import CRDT_WS_URL, INTERNAL_TOKEN, Network
from tests.auth.conftest import serve_app

TOKEN = "metrics-token-for-tests"
QLEVER_URL = "http://qlever.test:7053"
CRDT_WRITES = (
    "lae_crdt_updates_written",
    "lae_crdt_batches_written",
    "lae_crdt_updates_waiting",
    "lae_crdt_oldest_waiting_seconds",
)


def samples(body: str) -> dict[str, float]:
    found: dict[str, float] = {}
    for family in text_string_to_metric_families(body):
        for sample in family.samples:
            if not sample.labels:
                found[sample.name] = sample.value
    return found


async def test_without_a_token_metrics_is_open_only_to_local_development(db_url: str) -> None:
    async with serve_app(db_url, env="test") as served:
        local = await served.client.get("/metrics")
        forwarded = await served.client.get("/metrics", headers={"X-Forwarded-For": "6.6.6.6"})
    assert local.status_code == 200
    assert local.headers["content-type"].startswith("text/plain")
    # A reverse proxy on the same host makes requests look local: the header gives it away.
    assert forwarded.status_code == 404


def test_production_without_a_token_never_serves_metrics() -> None:
    request = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1234)})
    settings = Settings.model_construct(env="production", metrics_token=None)
    with pytest.raises(HTTPException) as refused:
        authorize(request, settings)
    assert refused.value.status_code == 404
    authorize(request, Settings.model_construct(env="development", metrics_token=None))


@pytest.mark.parametrize("header", [None, "Bearer", "Bearer ", "bearer   "])
def test_an_empty_token_is_no_token(header: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    # Found in review: LAE_METRICS_TOKEN= (an env file's empty value) was the token "", which
    # "Authorization: Bearer" matched: /metrics was open to anyone, in production too.
    monkeypatch.setenv("LAE_METRICS_TOKEN", "")
    monkeypatch.setenv("LAE_ENV", "production")
    monkeypatch.setenv("LAE_SESSION_SECRET", "s" * 40)
    monkeypatch.delenv("LAE_DEV_USER", raising=False)
    assert Settings().metrics_token is None
    headers = [] if header is None else [(b"authorization", header.encode())]
    request = Request({"type": "http", "headers": headers, "client": ("203.0.113.9", 1234)})
    # Also when a Settings object was built without the validators.
    for settings in (
        Settings(),
        Settings.model_construct(env="production", metrics_token=SecretStr("")),
    ):
        with pytest.raises(HTTPException) as refused:
            authorize(request, settings)
        assert refused.value.status_code == 404


async def test_with_a_token_a_bearer_header_is_needed(db_url: str) -> None:
    async with serve_app(db_url, metrics_token=TOKEN) as served:
        missing = await served.client.get("/metrics")
        wrong = await served.client.get("/metrics", headers={"Authorization": "Bearer nope"})
        right = await served.client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert (missing.status_code, missing.json()["code"]) == (401, METRICS_TOKEN_REQUIRED)
    assert missing.headers["www-authenticate"] == "Bearer"
    assert wrong.status_code == 401
    assert right.status_code == 200


async def test_metrics_content(db_url: str, network: Network) -> None:
    async def qlever_metrics(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer qlever-token"
        return httpx.Response(
            200, text="# TYPE qlever_delta_triples gauge\nqlever_delta_triples 42\n"
        )

    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.host == "qlever.test":
                return await qlever_metrics(request)
            return await network.handle_async_request(request)

    async with serve_app(
        db_url,
        http_transport=Transport(),
        metrics_token=TOKEN,
        internal_token=INTERNAL_TOKEN,
        crdt_ws_url=CRDT_WS_URL,
        qlever_url=QLEVER_URL,
        qlever_access_token="qlever-token",
    ) as served:
        await served.client.get("/health/live")
        await served.client.get("/api/records/not-a-uuid")
        await served.client.get("/no/such/path")
        response = await served.client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200, response.text
    values = samples(response.text)
    assert values["lae_qlever_delta_triples"] == 42
    assert values["lae_rooms_open"] == 0
    assert values["lae_ws_connections"] == 0
    for name in CRDT_WRITES:
        assert values[name] == 0, name
    assert values["lae_maintenance_mode"] == 0
    assert values["lae_publish_in_flight"] == 0
    for name in ("lae_outbox_pending", "lae_outbox_failed", "lae_sync_lag_seconds"):
        assert not math.isnan(values[name]) and values[name] >= 0, name
    routes = {
        sample.labels["route"]
        for family in text_string_to_metric_families(response.text)
        if family.name == "lae_http_request_duration_seconds"
        for sample in family.samples
    }
    # Route templates, never raw paths; /metrics itself is not observed.
    assert {"/health/live", "/api/records/{record_id}", "unmatched"} <= routes
    assert "/metrics" not in routes


async def test_unavailable_sources_are_nan(db_url: str) -> None:
    async def nothing(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    async with serve_app(
        db_url,
        http_transport=httpx.MockTransport(nothing),
        metrics_token=TOKEN,
        qlever_url=QLEVER_URL,
        crdt_ws_url=CRDT_WS_URL,
        internal_token=INTERNAL_TOKEN,
    ) as served:
        response = await served.client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    values = samples(response.text)
    assert math.isnan(values["lae_qlever_delta_triples"])
    assert math.isnan(values["lae_rooms_open"])
    for name in CRDT_WRITES:
        assert math.isnan(values[name]), name


def test_the_stats_of_an_older_crdt_ws_are_read() -> None:
    old = SystemStats.model_validate({"rooms_open": 1, "room_sockets": 2, "system_sockets": 3})
    assert (old.updates_written, old.batches_written) == (0, 0)
    assert (old.updates_waiting, old.oldest_waiting_seconds) == (0, 0.0)


def test_parse_delta_triples() -> None:
    assert parse_delta_triples("qlever_delta_triples 7\n") == 7
    labelled = (
        "# TYPE qlever_delta_triples gauge\n"
        'qlever_delta_triples{type="inserted"} 5\n'
        'qlever_delta_triples{type="deleted"} 3\n'
    )
    assert parse_delta_triples(labelled) == 8
    assert parse_delta_triples("other_metric 1\n") is None
