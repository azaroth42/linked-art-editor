"""HTTP clients for the services the operator configures, not for user-supplied URLs (ADR-0054).

The ``api`` process's shared client (QLever, ``crdt-ws``), the scheduler's, ``QLeverClient``'s own
and ``lae bootstrap``'s calls to the local QLever index reach URLs that come only from settings
(``LAE_QLEVER_URL``, ``LAE_CRDT_WS_URL``) or the command line, on the internal network. They are
the documented exemption from ``lae.net.egress``: that policy refuses private and loopback
addresses, which is exactly where these services live. Never pass a URL taken from a request,
a record or a remote document to one of these clients; use ``EgressPolicy.fetch``.

``FormPoster`` is the one client that is not ``httpx``: it carries the queries of faceted search,
of which one page asks up to eight (ADR-0074). ``httpx`` handles 300 to 1,500 of them a second in
one process, ``aiohttp`` about 7,000.

Like the egress clients they ignore proxy and certificate environment variables
(``trust_env=False``), so an inherited ``HTTP_PROXY`` cannot route QLever's access token or the
internal token through a proxy.

Authlib's OAuth clients (``lae.auth``) build their own ``httpx`` clients for the identity
providers the operator configures (``LAE_OIDC_ISSUER``, GitHub); that is the other exemption.

**Idle connections** are dropped after :data:`KEEPALIVE_EXPIRY_SECONDS`, well before any of these
servers drops them (uvicorn after 5 s, QLever after 30 s). ``httpx``'s own default is 5 s too, so
with it a request could go out on a connection ``crdt-ws`` was closing at that moment, and fail
with ``ReadError`` although the server was healthy (issue #315).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Final

import aiohttp
import httpx

KEEPALIVE_EXPIRY_SECONDS: Final = 2.0
"""How long an idle connection is kept for reuse; must stay well below every server's own limit."""

_LIMITS: Final = httpx.Limits(
    max_connections=100,  # httpx's defaults, except the expiry
    max_keepalive_connections=20,
    keepalive_expiry=KEEPALIVE_EXPIRY_SECONDS,
)


def internal_client(
    *, timeout: float, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    """An async client for an operator-configured service; ``transport`` replaces it in tests."""
    if transport is None:  # not passed at all, so tests may patch httpx.AsyncClient's transport
        return httpx.AsyncClient(timeout=timeout, limits=_LIMITS, trust_env=False)
    return httpx.AsyncClient(timeout=timeout, transport=transport, trust_env=False)


def internal_sync_client(*, timeout: float) -> httpx.Client:
    """A blocking client for an operator-configured service (``lae bootstrap``'s QLever)."""
    return httpx.Client(timeout=timeout, limits=_LIMITS, trust_env=False)


MAX_CONNECTIONS: Final = 100
"""Connections a ``FormPoster`` opens at most; further requests wait within their time."""


class FormPosterError(Exception):
    """No whole answer: the service could not be reached, or closed the connection twice."""


class FormPoster:
    """Posts forms to an operator-configured service over one pooled ``aiohttp`` session.

    A form is sent once more when the service closed the connection before it answered: it may
    close an idle one at the moment it is used. **Only for requests that may be repeated**
    (queries). Neither the proxy settings of the environment nor redirects nor cookies are
    followed.
    """

    def __init__(self) -> None:
        """Open the session; call it inside a running event loop, and ``aclose`` at the end."""
        self._session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(
                limit=MAX_CONNECTIONS, keepalive_timeout=KEEPALIVE_EXPIRY_SECONDS
            ),
            cookie_jar=aiohttp.DummyCookieJar(),
            trust_env=False,
        )

    async def aclose(self) -> None:
        """Close the session and its connections."""
        await self._session.close()

    async def post(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout_s: float
    ) -> tuple[int, bytes]:
        """The status and the whole body of the answer to ``form``.

        Raises ``TimeoutError`` after ``timeout_s``, both tries together, and ``FormPosterError``.
        """
        try:
            async with asyncio.timeout(timeout_s):
                try:
                    return await self._send(url, form, headers)
                except (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError):
                    return await self._send(url, form, headers)
        except aiohttp.ClientError as error:
            raise FormPosterError(repr(error)) from error

    async def _send(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str]
    ) -> tuple[int, bytes]:
        async with self._session.post(
            url,
            data=dict(form),
            # The service is on this host or the next one: compressing costs more than it saves.
            headers={"Accept-Encoding": "identity", **headers},
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=None),  # ``post`` keeps the time
        ) as response:
            return response.status, await response.read()
