"""The QLever SPARQL client: queries for every process, updates for the sync worker.

Follows the pattern of ``lux/qlever-middletier/qleverlux/clients/qlever.py`` @ 937ea8b (one
``httpx.AsyncClient``, ``POST`` with a form body, ``Accept: application/qlever-results+json``,
IRI brackets stripped and numeric literals coerced) **without** its result cache: the editor reads
straight after it writes, so a cached answer would be stale (Phase 1 guide, Common Mistakes). It
does not shed load either; callers bound their own concurrency.

``QLeverClient(base_url, update_url, access_token)`` is the interface Phase 1 Step 1.11 names:

- ``await client.query(sparql) -> list[dict]``: one dict per result row, keyed by variable name
  without the ``?``. An IRI is its string without brackets, a literal its lexical form (an
  ``xsd`` integer type as ``int``, ``decimal``/``double``/``float`` as ``float``), an unbound
  variable ``None``.
- ``await client.update(sparql) -> None``: ``POST`` to the update endpoint with the access token
  as ``Authorization: Bearer``.
- ``await client.query_cells(sparql) -> list[dict]``: the rows with each cell as QLever wrote it
  (``<iri>``, ``"lexical"@lang``, ``"lexical"^^<datatype>``; ``parse_term`` reads one), for
  the consistency audit, which compares RDF terms (Step 2.18).

``query_timeout`` (seconds) is sent with every query as QLever's ``timeout`` parameter: QLever then
cancels the query itself at that time (429) instead of working on after the caller has given up
(issue #306). It needs no access token unless it is above the server's ``default-query-timeout``
(``TIMEOUT`` in ``deploy/Qleverfile``), which QLever refuses (403); the query is then sent once
more without it, so that the server's own, shorter limit applies. Updates never carry it.

Both raise :class:`QLeverError` when QLever cannot be reached, times out (30 s by default), or
answers with a non-2xx status; the exception carries the status and the response body.

Pass the process's shared ``httpx.AsyncClient`` (``lae.app.get_http_client``) as ``http_client``
to reuse its connection pool; without one the client opens its own, closed by ``aclose()`` or at
the end of ``async with``.

**Transports.** ``QueryTransport`` sends one form and gives the status and the body.
``HttpxTransport`` is the one everything uses; ``AiohttpTransport`` carries the queries of faceted
search (``transport=``; ADR-0074), of which there are many. Updates always go through ``httpx``:
``AiohttpTransport`` repeats a request once, which is safe for a query only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from types import TracebackType
from typing import Any, Final, Protocol, Self

import httpx

from lae.net.internal import FormPoster, FormPosterError, internal_client

QLEVER_RESULTS_JSON: Final = "application/qlever-results+json"
"""The media type ``query`` asks for: QLever's own result format (``selected`` and ``res``)."""

DEFAULT_TIMEOUT_S: Final = 30.0
"""Seconds a query or update may take, including the connection."""

_XSD: Final = "http://www.w3.org/2001/XMLSchema#"
_INTEGER_TYPES: Final = frozenset(
    _XSD + name
    for name in (
        "integer",
        "int",
        "long",
        "short",
        "byte",
        "nonNegativeInteger",
        "nonPositiveInteger",
        "negativeInteger",
        "positiveInteger",
        "unsignedLong",
        "unsignedInt",
        "unsignedShort",
        "unsignedByte",
    )
)
_FLOAT_TYPES: Final = frozenset(_XSD + name for name in ("decimal", "double", "float"))

# QLever writes a literal as its lexical form between quotes, unescaped, then an optional language
# tag or datatype. The greedy body takes everything up to the last quote that such a suffix (or
# the end) can follow, so quotes inside the value are kept.
_LITERAL: Final = re.compile(r'"(.*)"(?:@([A-Za-z0-9-]+)|\^\^<([^<>]*)>)?', re.DOTALL)


class QLeverError(RuntimeError):
    """QLever could not be reached or did not answer 2xx; ``status`` is ``None`` without a reply."""

    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(f"{message} (HTTP {status}): {body}" if status else f"{message}: {body}")
        self.status = status
        self.body = body


class QLeverTimeoutError(QLeverError):
    """QLever was reached, or being reached, and did not answer in the caller's time."""


def timed_out(error: QLeverError) -> bool:
    """Whether a query failed by taking too long: our own limit, or QLever's (429)."""
    return (
        isinstance(error, QLeverTimeoutError)
        or isinstance(error.__cause__, QLeverTimeoutError)
        or error.status == httpx.codes.TOO_MANY_REQUESTS
    )


class QueryTransport(Protocol):
    """Sends one form to QLever."""

    async def post(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout_s: float
    ) -> tuple[int, bytes]:
        """``POST`` ``form``; the status and the whole body of the answer.

        Raises ``QLeverTimeoutError`` after ``timeout_s`` and ``QLeverError`` (without a status)
        when there is no answer.
        """
        ...


class HttpxTransport:
    """``QueryTransport`` over an ``httpx.AsyncClient`` (the caller closes it)."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def post(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout_s: float
    ) -> tuple[int, bytes]:
        """See ``QueryTransport.post``; ``timeout_s`` limits each step, as ``httpx`` counts."""
        try:
            response = await self._client.post(
                url, data=dict(form), headers=dict(headers), timeout=timeout_s
            )
        except httpx.TimeoutException as error:
            raise QLeverTimeoutError(f"QLever at {url} timed out", body=repr(error)) from error
        except httpx.HTTPError as error:
            raise QLeverError(f"QLever at {url} failed", body=repr(error)) from error
        return response.status_code, response.content


class AiohttpTransport:
    """``QueryTransport`` over ``lae.net.internal.FormPoster``, for queries only: it repeats one
    whose connection was closed. Create it inside a running event loop; ``aclose`` it."""

    def __init__(self) -> None:
        self._poster = FormPoster()

    async def aclose(self) -> None:
        """Close its connections."""
        await self._poster.aclose()

    async def post(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout_s: float
    ) -> tuple[int, bytes]:
        """See ``QueryTransport.post``."""
        try:
            return await self._poster.post(url, form, headers, timeout_s)
        except TimeoutError as error:
            raise QLeverTimeoutError(f"QLever at {url} timed out", body=repr(error)) from error
        except FormPosterError as error:
            raise QLeverError(f"QLever at {url} failed", body=str(error)) from error


def parse_value(value: str | None) -> Any:
    """Turn one ``qlever-results+json`` cell into a Python value (see the module docstring)."""
    if value is None:
        return None
    if value.startswith("<") and value.endswith(">"):
        return value[1:-1]
    match = _LITERAL.fullmatch(value)
    if match is None:
        return value
    lexical, _, datatype = match.groups()
    try:
        if datatype in _INTEGER_TYPES:
            return int(lexical)
        if datatype in _FLOAT_TYPES:
            return float(lexical)
    except ValueError:
        return lexical
    return lexical


def parse_term(value: str) -> tuple[str, str, str | None, str | None]:
    """One ``qlever-results+json`` cell as ``(kind, text, language, datatype)``: ``kind`` is
    ``iri`` (``text`` without brackets) or ``literal`` (``text`` the lexical form)."""
    if value.startswith("<") and value.endswith(">"):
        return "iri", value[1:-1], None, None
    match = _LITERAL.fullmatch(value)
    if match is None:
        return "literal", value, None, None
    lexical, language, datatype = match.groups()
    return "literal", lexical, language, datatype


def parse_results(body: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Turn a ``qlever-results+json`` body into one dict per row, keyed by variable name."""
    names = [str(variable).removeprefix("?") for variable in body.get("selected", [])]
    return [
        {name: parse_value(cell) for name, cell in zip(names, row, strict=True)}
        for row in body.get("res", [])
    ]


def _text(body: bytes) -> str:
    return body.decode("utf-8", "replace")


class QLeverClient:
    """Asynchronous SPARQL client for one QLever server; no result cache."""

    def __init__(
        self,
        base_url: str,
        update_url: str | None = None,
        access_token: str | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        query_timeout: float | None = None,
        transport: QueryTransport | None = None,
    ) -> None:
        """``transport`` carries the queries instead of ``httpx``; updates never use it."""
        self.base_url = base_url
        self.update_url = update_url or base_url
        self.access_token = access_token
        self.timeout = timeout
        self.query_timeout = query_timeout
        self._owns_client = http_client is None
        self._client = http_client or internal_client(timeout=timeout)
        self._updates = HttpxTransport(self._client)
        self._queries: QueryTransport = transport or self._updates

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the HTTP client if this object opened it (a shared one is left open)."""
        if self._owns_client:
            await self._client.aclose()

    async def _post(
        self, transport: QueryTransport, url: str, form: dict[str, str], headers: dict[str, str]
    ) -> tuple[int, bytes]:
        status, body = await transport.post(url, form, headers, self.timeout)
        if not 200 <= status < 300:
            raise QLeverError(f"QLever at {url} refused", status=status, body=_text(body))
        return status, body

    async def query(self, sparql: str) -> list[dict[str, Any]]:
        """Run a SPARQL query; return its rows (see the module docstring)."""
        return parse_results(await self._results(sparql))

    async def query_cells(self, sparql: str) -> list[dict[str, str | None]]:
        """Run a SPARQL query; return its rows with the cells as QLever wrote them."""
        body = await self._results(sparql)
        names = [str(variable).removeprefix("?") for variable in body.get("selected", [])]
        return [dict(zip(names, row, strict=True)) for row in body.get("res", [])]

    async def _results(self, sparql: str) -> dict[str, Any]:
        headers = {"Accept": QLEVER_RESULTS_JSON}
        data = {"query": sparql}
        if self.query_timeout is None:
            status, answer = await self._post(self._queries, self.base_url, data, headers)
        else:
            limit = f"{round(self.query_timeout * 1000)}ms"
            try:
                status, answer = await self._post(
                    self._queries, self.base_url, {**data, "timeout": limit}, headers
                )
            except QLeverError as error:
                if error.status != httpx.codes.FORBIDDEN:
                    raise
                status, answer = await self._post(self._queries, self.base_url, data, headers)
        try:
            body = json.loads(answer)
        except ValueError as error:
            raise QLeverError(
                "QLever answered without JSON", status=status, body=_text(answer)
            ) from error
        if not isinstance(body, dict) or body.get("status") == "ERROR":
            raise QLeverError("QLever query failed", status=status, body=_text(answer))
        return body

    async def update(self, sparql: str) -> None:
        """Send a SPARQL Update with the access token; raise ``QLeverError`` unless it is 2xx."""
        headers = {"Accept": "application/json"}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        await self._post(self._updates, self.update_url, {"update": sparql}, headers)
