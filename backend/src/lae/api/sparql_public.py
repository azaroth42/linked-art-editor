"""``GET /sparql`` and ``POST /sparql``: the public, read-only SPARQL proxy (Step 2.17).

QLever binds to localhost / the internal network only (deploy/README.md); this proxy is the
only public SPARQL entry point (spec §8 item 1, conventions §9). No authentication, no draft
data (QLever holds only published records). Order of the checks, each before any work:

1. **Rate limit** per client address (``lae.sparql.public.RateLimiter``,
   ``sparql_public_rate_limit`` per minute): 429 ``LAE-SPARQL-007``.
2. **The request.** ``GET``: exactly one ``query`` parameter. ``POST``:
   ``application/x-www-form-urlencoded`` with exactly one ``query`` field, or
   ``application/sparql-query`` with the query as the body; at most 64 KiB, read in chunks and
   abandoned past that (413 ``LAE-SPARQL-005``). An ``update`` parameter or field, or an
   ``application/sparql-update`` body, is 403 ``LAE-SPARQL-001`` without being read further;
   any other body type is 415 ``LAE-SPARQL-006``; no or several ``query``, or a form of more
   than ``MAX_FORM_FIELDS`` fields, 400 ``LAE-SPARQL-003``.
   Every other parameter is ignored: the request to QLever is built from scratch, so ``cmd``,
   ``access-token``, ``timeout`` and the like never reach it.
3. **The query** (``lae.sparql.public.classify``): one SELECT, ASK, CONSTRUCT or DESCRIBE by a
   real parse, no SERVICE; else 403 ``LAE-SPARQL-001`` / ``-004`` or 400 ``-002`` / ``-012``.
   A parse that took long costs the caller's rate-limit bucket more than its one token
   (``lae.sparql.public.parse_cost``).
4. **The graphs** (``public_graphs``; ADR-0074). The search triples in ``urn:graph:search`` are the
   index of our own search, not the institution's data, so they are hidden: the request names the
   default graph and the sidecar graphs, as ``default-graph-uri`` and again as
   ``named-graph-uri`` (so ``GRAPH ?g`` works). A query with a ``FROM`` or ``FROM NAMED`` of its own
   gets neither, because QLever lets the parameters override the query's clauses.
5. **Forward** to ``LAE_QLEVER_URL`` (the query endpoint; never ``LAE_QLEVER_UPDATE_URL``, never
   the access token, no cookie or header of the caller but a known ``Accept``) as a form ``POST``
   with ``query``, the graphs and ``timeout``, under our own timeout of
   ``sparql_public_timeout_s`` (504 ``LAE-SPARQL-008``). At most ``MAX_CONCURRENT`` queries of this
   process run at once; the others wait, and **the wait counts**: QLever gets the time that is left
   as its ``timeout``, so that it does not work on after we have given up. A query that waited and
   has less than ``MIN_LEFT_S`` left is answered 504 without being sent (with a limit of 1 s, that
   is every query that had to wait). QLever refuses (403) a ``timeout`` above its own
   ``default-query-timeout`` from a caller without the access token; the proxy then sends the query
   once more without ``timeout``, so that QLever's own limit applies (a ``sparql_public_timeout_s``
   above it cannot lengthen a query, but no longer fails them all).
6. **The answer** is read in chunks up to ``MAX_RESPONSE_BYTES`` (16 MiB; beyond, 502
   ``LAE-SPARQL-009``) and returned with QLever's content type. A 4xx of QLever (its parser
   refused the query) is 400 ``LAE-SPARQL-010`` with QLever's message as ``detail``; anything
   else 502 ``LAE-SPARQL-010``. QLever unreachable or not configured: 503 ``LAE-SPARQL-011``.

The proxy keeps working in maintenance mode.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Iterable
from typing import Annotated, Any, Final
from urllib.parse import parse_qs

import httpx
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.app import get_app_settings, get_engine, get_http_client
from lae.db.models import SIDECAR_DATASET_IDS, SidecarDataset
from lae.logging import get_logger
from lae.ops.maintenance import get_settings_store
from lae.settings import Settings
from lae.settings_store import SettingsStore
from lae.sidecar.datasets import GRAPH_PREFIX
from lae.sparql import DEFAULT_GRAPH, public
from lae.sparql.public import (
    MAX_QUERY_BYTES,
    CheckedQuery,
    RateLimiter,
    Refusal,
    classify,
    client_address,
    parse_networks,
)
from lae.sync.active import read_active_session

MAX_RESPONSE_BYTES: Final = 16 * 1024 * 1024
MAX_CONCURRENT: Final = 8
MIN_LEFT_S: Final = 1.0
"""A query that waited for a slot and has less than this left is not sent to QLever."""
MAX_DETAIL_CHARS: Final = 1000
MAX_FORM_FIELDS: Final = 50
RATE_LIMITER_STATE: Final = "sparql_rate_limiter"
SEMAPHORE_STATE: Final = "sparql_semaphore"

FORM: Final = "application/x-www-form-urlencoded"
SPARQL_QUERY: Final = "application/sparql-query"
SPARQL_UPDATE: Final = "application/sparql-update"

RESULT_TYPES: Final = (
    "application/sparql-results+json",
    "application/sparql-results+xml",
    "text/csv",
    "text/tab-separated-values",
)
GRAPH_TYPES: Final = ("text/turtle", "application/n-triples")

logger = get_logger(__name__)

router = APIRouter(prefix="/sparql", tags=["public"])


def _refuse(refusal: Refusal, headers: dict[str, str] | None = None) -> ApiError:
    return ApiError(refusal.status, refusal.code, refusal.params, headers=headers)


def _state[T](request: Request, name: str, factory: type[T]) -> T:
    value = getattr(request.app.state, name, None)
    if value is None:
        value = factory()
        setattr(request.app.state, name, value)
    return value


def _accept(header: str | None, form: public.QueryForm) -> str:
    """The first media type of ``Accept`` QLever can give for this form, else the default."""
    offered = GRAPH_TYPES if form in ("CONSTRUCT", "DESCRIBE") else RESULT_TYPES
    for part in (header or "").split(","):
        media = part.split(";")[0].strip().lower()
        if media in offered:
            return media
    return offered[0]


async def _bounded_body(request: Request) -> bytes:
    """The request body, refused as soon as it passes ``MAX_QUERY_BYTES``."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_QUERY_BYTES:
        raise Refusal(413, public.QUERY_TOO_LARGE, {"max_bytes": MAX_QUERY_BYTES})
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_QUERY_BYTES:
            raise Refusal(413, public.QUERY_TOO_LARGE, {"max_bytes": MAX_QUERY_BYTES})
    return bytes(body)


def _one_query(values: dict[str, list[str]]) -> str:
    if "update" in values:
        raise Refusal(403, public.UPDATE_REFUSED)
    queries = values.get("query", [])
    if len(queries) != 1 or not queries[0].strip():
        raise Refusal(400, public.QUERY_MISSING)
    return queries[0]


async def _query_text(request: Request) -> str:
    """The query of a ``GET`` or ``POST`` (module docstring, step 2)."""
    if request.method == "GET":
        values: dict[str, list[str]] = {}
        for key, value in request.query_params.multi_items():
            values.setdefault(key, []).append(value)
        text = _one_query(values)
        if len(text.encode("utf-8")) > MAX_QUERY_BYTES:
            raise Refusal(413, public.QUERY_TOO_LARGE, {"max_bytes": MAX_QUERY_BYTES})
        return text
    if "update" in request.query_params:
        raise Refusal(403, public.UPDATE_REFUSED)
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media == SPARQL_UPDATE:
        raise Refusal(403, public.UPDATE_REFUSED)
    if media not in (FORM, SPARQL_QUERY):
        raise Refusal(415, public.UNSUPPORTED_MEDIA_TYPE)
    body = await _bounded_body(request)
    try:
        decoded = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Refusal(400, public.MALFORMED_QUERY) from exc
    if media == SPARQL_QUERY:
        if "query" in request.query_params:
            raise Refusal(400, public.QUERY_MISSING)
        if not decoded.strip():
            raise Refusal(400, public.QUERY_MISSING)
        return decoded
    try:
        fields = parse_qs(decoded, keep_blank_values=True, max_num_fields=MAX_FORM_FIELDS)
    except ValueError as exc:  # more than MAX_FORM_FIELDS fields
        raise Refusal(400, public.QUERY_MISSING) from exc
    return _one_query(fields)


async def _forward(
    client: httpx.AsyncClient,
    qlever_url: str,
    checked: CheckedQuery,
    accept: str,
    left_s: float,
    graphs: list[str],
) -> Response:
    """Send the checked query to QLever's query endpoint; read the bounded answer.

    ``left_s`` is the time the query has, for QLever and for us. ``graphs`` are the graphs it may
    read, unless it names its own.
    """
    headers = {"Accept": accept, "Content-Type": FORM, "Accept-Encoding": "identity"}

    form: dict[str, str | list[str]] = {"query": checked.text}
    if not checked.has_dataset:
        form |= {"default-graph-uri": graphs, "named-graph-uri": graphs}

    async def ask(data: dict[str, str | list[str]]) -> tuple[int, str, bytes]:
        async with client.stream(
            "POST", qlever_url, data=data, headers=headers, timeout=left_s
        ) as answer:
            body = bytearray()
            async for chunk in answer.aiter_bytes():
                body += chunk
                if len(body) > MAX_RESPONSE_BYTES:
                    raise Refusal(502, public.RESPONSE_TOO_LARGE, {"max_bytes": MAX_RESPONSE_BYTES})
            return answer.status_code, answer.headers.get("content-type", accept), bytes(body)

    code, media_type, body = await ask({**form, "timeout": f"{int(left_s * 1000)}ms"})
    if code == status.HTTP_403_FORBIDDEN:
        # The timeout is above QLever's own and we send no access token (module docstring).
        code, media_type, body = await ask(form)
    if code >= 400:
        raise Refusal(
            400 if 400 <= code < 500 else 502,
            public.QLEVER_ERROR,
            {"status": code, "detail": _detail(body)},
        )
    return Response(body, media_type=media_type, headers={"Cache-Control": "no-store"})


def _detail(body: bytes) -> str:
    """QLever's error message (its JSON ``exception``), cut to ``MAX_DETAIL_CHARS``."""
    import orjson

    try:
        parsed = orjson.loads(body)
    except orjson.JSONDecodeError:
        return body[:MAX_DETAIL_CHARS].decode("utf-8", "replace")
    if isinstance(parsed, dict) and isinstance(parsed.get("exception"), str):
        return str(parsed["exception"])[:MAX_DETAIL_CHARS]
    return ""


def public_graphs(sidecar_graphs: Iterable[str]) -> list[str]:
    """Every graph the public may read: the default graph, the label graph of each known sidecar
    dataset and the ``sidecar_graphs`` that are loaded. Not ``urn:graph:search``."""
    labels = [GRAPH_PREFIX + dataset_id for dataset_id in SIDECAR_DATASET_IDS]
    return list(dict.fromkeys([DEFAULT_GRAPH, *labels, *sidecar_graphs]))


async def _active_index(request: Request, settings: Settings) -> tuple[str, list[str]]:
    """The active index's query URL (Step 2.18) and the graphs the public may read, read for
    this request in one session; without QLever, or with an unreadable ``qlever_active`` row, the
    query service is unavailable."""
    try:
        async with AsyncSession(get_engine(request)) as session:
            index = await read_active_session(session, settings)
            loaded = await session.scalars(
                select(SidecarDataset.graph_iri)
                .where(SidecarDataset.graph_iri.is_not(None))
                .order_by(SidecarDataset.id)
            )
            graphs = public_graphs(graph for graph in loaded if graph)
    except Exception as exc:
        logger.warning("sparql_active_index_unreadable", error=type(exc).__name__)
        raise Refusal(503, public.QLEVER_UNAVAILABLE) from exc
    if not index.configured:
        raise Refusal(503, public.QLEVER_UNAVAILABLE)
    return index.url, graphs


async def _answer(
    request: Request,
    settings: Settings,
    client: httpx.AsyncClient,
    store: SettingsStore,
) -> Response:
    started = time.perf_counter()
    limiter = _state(request, RATE_LIMITER_STATE, RateLimiter)
    semaphore = getattr(request.app.state, SEMAPHORE_STATE, None)
    if semaphore is None:
        semaphore = asyncio.Semaphore(MAX_CONCURRENT)
        setattr(request.app.state, SEMAPHORE_STATE, semaphore)
    peer = request.client.host if request.client is not None else None
    address = client_address(
        peer,
        request.headers.getlist("x-forwarded-for"),
        parse_networks(settings.trusted_proxies),
    )
    values = await store.values()
    rate = int(values["sparql_public_rate_limit"].value)
    timeout_s = int(values["sparql_public_timeout_s"].value)
    wait = limiter.take(address, rate)
    if wait:
        logger.info("sparql_rate_limited", client=address)
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            public.RATE_LIMITED,
            {"retry_after": int(wait)},
            headers={"Retry-After": str(int(wait))},
        )

    def charge_parse(seconds: float) -> None:
        # Called when the parse ends, even after this request stopped waiting for it.
        limiter.charge(address, rate, public.parse_cost(seconds))

    try:
        checked = await classify(await _query_text(request), charge_parse)
        qlever_url, graphs = await _active_index(request, settings)
        accept = _accept(request.headers.get("accept"), checked.form)
        try:
            async with asyncio.timeout(timeout_s):
                left_s = float(timeout_s)
                must_wait, since = semaphore.locked(), time.monotonic()
                async with semaphore:
                    if must_wait:
                        left_s -= time.monotonic() - since
                        if left_s < MIN_LEFT_S:
                            raise Refusal(504, public.TIMED_OUT, {"seconds": timeout_s})
                    response = await _forward(client, qlever_url, checked, accept, left_s, graphs)
        except TimeoutError as exc:
            raise Refusal(504, public.TIMED_OUT, {"seconds": timeout_s}) from exc
        except httpx.TimeoutException as exc:
            raise Refusal(504, public.TIMED_OUT, {"seconds": timeout_s}) from exc
        except httpx.HTTPError as exc:
            raise Refusal(503, public.QLEVER_UNAVAILABLE) from exc
    except Refusal as refusal:
        logger.info("sparql_refused", client=address, code=refusal.code)
        raise _refuse(refusal) from None
    logger.info(
        "sparql_answered",
        client=address,
        form=checked.form,
        query_sha256=hashlib.sha256(checked.text.encode()).hexdigest()[:16],
        bytes=len(response.body),
        seconds=round(time.perf_counter() - started, 3),
    )
    return response


RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    status.HTTP_400_BAD_REQUEST: {"description": "LAE-SPARQL-002, -003, -010, -012"},
    status.HTTP_403_FORBIDDEN: {"description": "LAE-SPARQL-001, LAE-SPARQL-004"},
    status.HTTP_413_CONTENT_TOO_LARGE: {"description": "LAE-SPARQL-005"},
    status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: {"description": "LAE-SPARQL-006"},
    status.HTTP_429_TOO_MANY_REQUESTS: {"description": "LAE-SPARQL-007"},
    status.HTTP_502_BAD_GATEWAY: {"description": "LAE-SPARQL-009, LAE-SPARQL-010"},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-SPARQL-011"},
    status.HTTP_504_GATEWAY_TIMEOUT: {"description": "LAE-SPARQL-008"},
}


@router.get("", response_class=Response, responses=RESPONSES)
async def sparql_get(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
    client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    store: Annotated[SettingsStore, Depends(get_settings_store)],
) -> Response:
    """Answer a SPARQL query given as ``?query=`` (public, read-only)."""
    return await _answer(request, settings, client, store)


@router.post("", response_class=Response, responses=RESPONSES)
async def sparql_post(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
    client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    store: Annotated[SettingsStore, Depends(get_settings_store)],
) -> Response:
    """Answer a SPARQL query sent as a form or as ``application/sparql-query`` (public)."""
    return await _answer(request, settings, client, store)
