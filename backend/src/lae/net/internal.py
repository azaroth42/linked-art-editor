"""HTTP clients for the services the operator configures, not for user-supplied URLs (ADR-0054).

The ``api`` process's shared client (QLever, ``crdt-ws``), the scheduler's, ``QLeverClient``'s own
and ``lae bootstrap``'s calls to the local QLever index reach URLs that come only from settings
(``LAE_QLEVER_URL``, ``LAE_CRDT_WS_URL``) or the command line, on the internal network. They are
the documented exemption from ``lae.net.egress``: that policy refuses private and loopback
addresses, which is exactly where these services live. Never pass a URL taken from a request,
a record or a remote document to one of these clients; use ``EgressPolicy.fetch``.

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

from typing import Final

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
