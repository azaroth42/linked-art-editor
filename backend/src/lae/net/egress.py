"""The SSRF egress policy: where the backend may fetch a URL a user supplied (ADR-0054).

``EgressPolicy.check(url)`` decides whether a URL may be fetched and to which address the
connection goes; ``EgressPolicy.fetch(url)`` fetches it under that decision. In order:

1. **URL.** Only ``http`` and ``https`` (``LAE-NET-001``); no user info (``user:pass@``,
   ``LAE-NET-002``); at most ``MAX_URL_LENGTH`` characters and a host (``LAE-NET-011``).
2. **IPv4 literals in odd encodings** (``http://2130706433/``, ``0177.0.0.1``, ``0x7f.1``,
   ``127.1``) are read the way browsers and ``inet_aton`` read them (the WHATWG URL Standard's
   IPv4 parser) before anything is checked; a host that ends in a number but is no valid
   address is refused (``LAE-NET-011``).
3. **Deny list** (``LAE_EGRESS_DENY``; ``system_settings`` from Step 2.17): a host name, which
   also covers its subdomains, or an IP network in CIDR form. A match is ``LAE-NET-004``.
4. **DNS** is resolved once (``LAE-NET-006`` if it fails). Every address must pass
   ``blocked_reason`` (``LAE-NET-003``): RFC 1918, loopback, ``0.0.0.0/8``, link-local (and with
   it the cloud metadata address ``169.254.169.254``), CGNAT ``100.64.0.0/10``, multicast,
   reserved, broadcast and the documentation and benchmark ranges; for IPv6 ``::``, ``::1``,
   ``fc00::/7``, ``fe80::/10``, ``fec0::/10``, multicast, Teredo, IPv4-compatible addresses, and
   the IPv4-mapped, NAT64 and 6to4 forms of every blocked IPv4 address. A host with one blocked
   address among several is refused. No setting opens these ranges.
5. **Allow list** (``LAE_EGRESS_ALLOW``): when it is not empty, the host or every address must
   match an entry (``LAE-NET-005``).

The connection goes to the address checked in step 4 (``PinnedBackend``), never to a second
lookup, so DNS rebinding between the check and the connection cannot move it; ``Host`` and TLS
SNI still carry the name from the URL, and the certificate is verified against it. Redirects are
followed by hand, at most ``MAX_REDIRECTS`` (``LAE-NET-007``), and every hop is checked again
from step 1. A body is read in chunks and abandoned as soon as it passes ``MAX_BYTES``
(``LAE-NET-008``; a ``Content-Length`` above it is refused before reading, and ``gzip`` and
``deflate`` bodies are counted after decoding, which is bounded too); other content encodings
are refused (``LAE-NET-012``). Connecting may take ``TIMEOUT_SECONDS`` and so may the whole
fetch, every hop and DNS lookup included (``LAE-NET-009``). Proxy and certificate environment
variables are ignored (``trust_env=False``), and no cookie or credential is ever sent.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import ssl
import zlib
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final

import httpcore
import httpx

from lae.logging import get_logger

if TYPE_CHECKING:
    from lae.settings import Settings

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

ALLOWED_SCHEMES: Final = frozenset({"http", "https"})
MAX_BYTES: Final = 2 * 1024 * 1024
"""Most bytes of a body read (after decoding a compressed body)."""
TIMEOUT_SECONDS: Final = 10.0
"""Connect timeout, and the time a whole fetch may take."""
MAX_REDIRECTS: Final = 5
MAX_URL_LENGTH: Final = 2048
USER_AGENT: Final = "Laertes-Introspection/1.0"
REDIRECT_STATUSES: Final = frozenset({301, 302, 303, 307, 308})
DEFAULT_PORTS: Final = {"http": 80, "https": 443}

SCHEME_NOT_ALLOWED: Final = "LAE-NET-001"
"""422: the URL's scheme is not ``http`` or ``https``; param ``scheme``."""
USERINFO_NOT_ALLOWED: Final = "LAE-NET-002"
"""422: the URL carries a user name or password."""
ADDRESS_BLOCKED: Final = "LAE-NET-003"
"""422: the host is, or resolves to, an address that is never fetched; param ``host``."""
HOST_DENIED: Final = "LAE-NET-004"
"""422: the host is on the deny list; param ``host``."""
HOST_NOT_ALLOWED: Final = "LAE-NET-005"
"""422: there is an allow list and the host is not on it; param ``host``."""
HOST_UNRESOLVED: Final = "LAE-NET-006"
"""422: the host name does not resolve; param ``host``."""
TOO_MANY_REDIRECTS: Final = "LAE-NET-007"
"""422: more than ``MAX_REDIRECTS`` redirects; param ``max``."""
TOO_LARGE: Final = "LAE-NET-008"
"""422: the body is larger than ``MAX_BYTES``; param ``max_bytes``."""
TIMED_OUT: Final = "LAE-NET-009"
"""504: the fetch took longer than ``TIMEOUT_SECONDS``; param ``seconds``."""
FETCH_FAILED: Final = "LAE-NET-010"
"""502: the connection failed or the server's answer was not HTTP; param ``host``."""
INVALID_URL: Final = "LAE-NET-011"
"""422: not a URL that can be fetched (no host, too long, a malformed IPv4 literal)."""
UNSUPPORTED_ENCODING: Final = "LAE-NET-012"
"""422: the body has a content encoding other than ``gzip`` or ``deflate``; param ``encoding``."""

NET_CODES: Final = (
    SCHEME_NOT_ALLOWED,
    USERINFO_NOT_ALLOWED,
    ADDRESS_BLOCKED,
    HOST_DENIED,
    HOST_NOT_ALLOWED,
    HOST_UNRESOLVED,
    TOO_MANY_REDIRECTS,
    TOO_LARGE,
    TIMED_OUT,
    FETCH_FAILED,
    INVALID_URL,
    UNSUPPORTED_ENCODING,
)
"""Every ``LAE-NET`` code (English text in ``frontend/public/locales/en/errors.json``)."""

BLOCKED_IPV4: Final[tuple[ipaddress.IPv4Network, ...]] = tuple(
    ipaddress.IPv4Network(network)
    for network in (
        "0.0.0.0/8",  # "this network"
        "10.0.0.0/8",  # RFC 1918
        "100.64.0.0/10",  # CGNAT shared address space
        "127.0.0.0/8",  # loopback
        "169.254.0.0/16",  # link-local, cloud metadata (169.254.169.254)
        "172.16.0.0/12",  # RFC 1918
        "192.0.0.0/24",  # IETF protocol assignments
        "192.0.2.0/24",  # TEST-NET-1
        "192.88.99.0/24",  # 6to4 relay anycast
        "192.168.0.0/16",  # RFC 1918
        "198.18.0.0/15",  # benchmarking
        "198.51.100.0/24",  # TEST-NET-2
        "203.0.113.0/24",  # TEST-NET-3
        "224.0.0.0/4",  # multicast
        "240.0.0.0/4",  # reserved, and the broadcast address 255.255.255.255
    )
)
"""IPv4 networks never fetched, whatever the allow list says."""

BLOCKED_IPV6: Final[tuple[ipaddress.IPv6Network, ...]] = tuple(
    ipaddress.IPv6Network(network)
    for network in (
        "::/128",  # unspecified
        "::1/128",  # loopback
        "::/96",  # IPv4-compatible (deprecated)
        "64:ff9b:1::/48",  # local-use NAT64
        "100::/64",  # discard-only
        "2001::/32",  # Teredo (hides an IPv4 address)
        "2001:db8::/32",  # documentation
        "fc00::/7",  # unique local
        "fe80::/10",  # link-local
        "fec0::/10",  # site-local (deprecated)
        "ff00::/8",  # multicast
    )
)
"""IPv6 networks never fetched; IPv4-mapped, NAT64 and 6to4 addresses are judged by their IPv4."""

NAT64_PREFIX: Final = ipaddress.IPv6Network("64:ff9b::/96")
GLOBAL_UNICAST_IPV6: Final = ipaddress.IPv6Network("2000::/3")
"""The only IPv6 space fetched (IANA has allocated global unicast addresses nowhere else); the
rest, e.g. the IPv4-translated ``::ffff:0:a.b.c.d`` (SIIT) and other ``::/8`` forms that hide an
IPv4 address, is refused unless it is one of the embeddings judged by their IPv4 address."""

logger = get_logger(__name__)


class EgressError(Exception):
    """A URL may not be fetched, or fetching it failed; ``code`` is a ``LAE-NET`` code."""

    def __init__(self, code: str, params: Mapping[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.params: dict[str, Any] = dict(params or {})


# ------------------------------------------------------------------------------------------
# Addresses
# ------------------------------------------------------------------------------------------


def embedded_ipv4(address: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 address an IPv4-mapped, NAT64 (``64:ff9b::/96``) or 6to4 address reaches."""
    if address.ipv4_mapped is not None:
        return address.ipv4_mapped
    if address in NAT64_PREFIX:
        return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return address.sixtofour


def blocked_reason(address: IPAddress) -> str | None:
    """Why ``address`` is never fetched (the blocked network), or ``None`` if it may be."""
    if isinstance(address, ipaddress.IPv6Address):
        if address.scope_id is not None:
            return "scoped"
        inner = embedded_ipv4(address)
        if inner is not None:
            reason = blocked_reason(inner)
            return None if reason is None else f"{address.compressed} -> {reason}"
        for network in BLOCKED_IPV6:
            if address in network:
                return str(network)
        if address not in GLOBAL_UNICAST_IPV6:
            return "not-global-unicast"
        return None if address.is_global else "not-global"
    for network4 in BLOCKED_IPV4:
        if address in network4:
            return str(network4)
    return None if address.is_global and not address.is_multicast else "not-global"


_HEX_NUMBER = re.compile(r"0[xX][0-9a-fA-F]*")


def _ipv4_number(part: str) -> int | None:
    """One part of an IPv4 literal: hex with ``0x``, octal with a leading ``0``, else decimal."""
    if _HEX_NUMBER.fullmatch(part):
        return int(part[2:] or "0", 16)
    if not part.isascii() or not part.isdigit():
        return None
    if len(part) > 1 and part.startswith("0"):
        return int(part, 8) if all(c in "01234567" for c in part) else None
    return int(part)


def ipv4_literal(host: str) -> ipaddress.IPv4Address | None:
    """Read ``host`` as an IPv4 literal in any form ``inet_aton`` accepts (WHATWG URL §4.4).

    ``None`` if ``host`` is a host name (its last label is not a number). Raise ``EgressError``
    ``LAE-NET-011`` for a host that ends in a number but is no valid address (``1.2.3.4.5``,
    ``256.1.1.1``, ``09.1.1.1``): browsers refuse those too.
    """
    parts = host.split(".")
    if len(parts) > 1 and parts[-1] == "":
        parts.pop()
    last = parts[-1]
    if not ((last.isascii() and last.isdigit()) or _HEX_NUMBER.fullmatch(last)):
        return None
    numbers = [_ipv4_number(part) for part in parts]
    if len(parts) > 4 or any(number is None for number in numbers):
        raise EgressError(INVALID_URL, {"host": host})
    values = [number for number in numbers if number is not None]
    if any(value > 255 for value in values[:-1]) or values[-1] >= 256 ** (5 - len(values)):
        raise EgressError(INVALID_URL, {"host": host})
    total = values[-1]
    for index, value in enumerate(values[:-1]):
        total += value * 256 ** (3 - index)
    return ipaddress.IPv4Address(total)


def host_address(host: str) -> IPAddress | None:
    """The address ``host`` names literally (IPv6, or IPv4 in any encoding), else ``None``."""
    if ":" in host:
        try:
            return ipaddress.IPv6Address(host)
        except ValueError as exc:
            raise EgressError(INVALID_URL, {"host": host}) from exc
    return ipv4_literal(host)


# ------------------------------------------------------------------------------------------
# Allow and deny lists
# ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class HostRule:
    """One allow- or deny-list entry: a domain (and its subdomains), or an IP network."""

    domain: str | None = None
    network: IPNetwork | None = None

    @classmethod
    def parse(cls, entry: str) -> HostRule:
        """``example.org``, ``*.example.org`` or ``.example.org`` (the same), or a CIDR."""
        text = entry.strip().lower()
        try:
            return cls(network=ipaddress.ip_network(text, strict=False))
        except ValueError:
            pass
        domain = text.removeprefix("*.").removeprefix(".").rstrip(".")
        if not domain or any(c in domain for c in "/:@?#[]\\") or domain != "".join(domain.split()):
            raise ValueError(f"not a host name or IP network: {entry!r}")
        try:  # the IDNA (ASCII) form ``check`` compares with: ``bücher.de`` → ``xn--bcher-kva.de``
            domain = httpx.URL(f"http://{domain}/").raw_host.decode("ascii").lower()
        except (httpx.InvalidURL, UnicodeError, ValueError) as exc:
            raise ValueError(f"not a host name or IP network: {entry!r}") from exc
        if not domain:
            raise ValueError(f"not a host name or IP network: {entry!r}")
        return cls(domain=domain)

    def matches_host(self, host: str) -> bool:
        """``host`` is this domain or one of its subdomains."""
        return self.domain is not None and (host == self.domain or host.endswith("." + self.domain))

    def matches_address(self, address: IPAddress) -> bool:
        """``address`` is inside this network.

        An IPv6 address that only carries an IPv4 one (IPv4-mapped, NAT64, 6to4) also matches
        the IPv4 networks that address is in: ``http://[::ffff:192.0.2.7]/`` reaches
        ``192.0.2.7``, so a rule for ``192.0.2.0/24`` covers it.
        """
        if self.network is None:
            return False
        candidates: list[IPAddress] = [address]
        if isinstance(address, ipaddress.IPv6Address):
            inner = embedded_ipv4(address)
            if inner is not None:
                candidates.append(inner)
        return any(
            self.network.version == candidate.version and candidate in self.network
            for candidate in candidates
        )


def parse_rules(entries: Iterable[str]) -> tuple[HostRule, ...]:
    """Parse allow- or deny-list entries; raise ``ValueError`` on a malformed one."""
    return tuple(HostRule.parse(entry) for entry in entries if entry.strip())


# ------------------------------------------------------------------------------------------
# DNS, pinning
# ------------------------------------------------------------------------------------------

Resolver = Callable[[str, int], Awaitable[Sequence[IPAddress]]]
"""Resolve a host name to its addresses (``EgressPolicy.resolver``; tests replace it)."""


async def system_resolver(host: str, port: int) -> list[IPAddress]:
    """Every address ``getaddrinfo`` gives for ``host`` (one lookup, TCP)."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    addresses: list[IPAddress] = []
    for _family, _type, _proto, _name, sockaddr in infos:
        text = str(sockaddr[0])
        address = ipaddress.ip_address(text)
        if address not in addresses:
            addresses.append(address)
    return addresses


class PinnedBackend(httpcore.AsyncNetworkBackend):
    """Connects a host only to the address its check pinned (``pin``); anything else fails.

    httpcore asks for ``host`` as the URL names it and starts TLS with that name, so ``Host``,
    SNI and certificate verification are unchanged; only the TCP connection goes to the pinned
    address, which is checked once more here.
    """

    def __init__(
        self,
        ip_check: Callable[[IPAddress], str | None] = blocked_reason,
        inner: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        self.pins: dict[tuple[str, int], IPAddress] = {}
        self._ip_check = ip_check
        self._inner = inner or httpcore.AnyIOBackend()

    def pin(self, host: str, port: int, address: IPAddress) -> None:
        """Connections to ``host:port`` go to ``address`` from now on."""
        self.pins[(host.lower(), port)] = address

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore interface
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        address = self.pins.get((host.lower(), port))
        if address is None or self._ip_check(address) is not None:
            raise httpcore.ConnectError(f"egress: {host}:{port} was not checked")
        return await self._inner.connect_tcp(
            str(address),
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore interface
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("egress: no Unix sockets")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


@lru_cache(maxsize=1)
def _ssl_context() -> ssl.SSLContext:
    """The verifying TLS context (certifi's roots; ``SSL_CERT_FILE`` and the like ignored)."""
    return httpx.create_ssl_context(trust_env=False)


class PinnedTransport(httpx.AsyncHTTPTransport):
    """``httpx``'s transport over a connection pool that connects through ``PinnedBackend``."""

    def __init__(self, backend: PinnedBackend) -> None:
        context = _ssl_context()
        super().__init__(verify=context, trust_env=False, retries=0)
        # httpx does not take a network backend; the pool it built is replaced by an equal one
        # that has it (tests/net/test_egress.py checks that this stays wired).
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=context,
            max_connections=4,
            http1=True,
            http2=False,
            retries=0,
            network_backend=backend,
        )
        self.backend = backend


# ------------------------------------------------------------------------------------------
# The policy
# ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CheckedUrl:
    """A URL ``check`` allowed, and the address its connection must go to."""

    url: httpx.URL
    host: str
    """The host as httpcore sees it (IDNA-encoded, lower case): the ``PinnedBackend`` key."""
    port: int
    address: IPAddress
    addresses: tuple[IPAddress, ...]


@dataclass(frozen=True)
class Fetched:
    """A response ``fetch`` read: the final URL after redirects, its status, headers and body."""

    url: str
    status: int
    headers: httpx.Headers
    content: bytes
    redirects: tuple[str, ...] = ()

    @property
    def content_type(self) -> str:
        """The media type, lower case, without parameters (``""`` if none)."""
        value: str = self.headers.get("content-type", "")
        return value.split(";")[0].strip().lower()


@dataclass(frozen=True)
class EgressPolicy:
    """Where user-supplied URLs may be fetched from (see the module docstring)."""

    allow: tuple[HostRule, ...] = ()
    deny: tuple[HostRule, ...] = ()
    resolver: Resolver = system_resolver
    ip_check: Callable[[IPAddress], str | None] = blocked_reason
    """``blocked_reason``; tests that serve from loopback pass another one."""
    max_bytes: int = MAX_BYTES
    timeout: float = TIMEOUT_SECONDS
    max_redirects: int = MAX_REDIRECTS
    network: httpcore.AsyncNetworkBackend | None = None
    """What ``PinnedBackend`` connects through (``None``: the real network; tests replace it)."""
    headers: Mapping[str, str] = field(
        default_factory=lambda: {
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "gzip, deflate",
        }
    )

    @classmethod
    def from_lists(cls, allow: Iterable[str] = (), deny: Iterable[str] = ()) -> EgressPolicy:
        """A policy with the system resolver, the fixed blocks and these lists."""
        return cls(allow=parse_rules(allow), deny=parse_rules(deny))

    @classmethod
    def from_settings(cls, settings: Settings) -> EgressPolicy:
        """``LAE_EGRESS_ALLOW`` / ``LAE_EGRESS_DENY`` (``system_settings`` from Step 2.17)."""
        return cls.from_lists(settings.egress_allow, settings.egress_deny)

    def _denied_host(self, host: str) -> bool:
        return any(rule.matches_host(host) for rule in self.deny)

    def _allowed(self, host: str, addresses: Sequence[IPAddress]) -> bool:
        if not self.allow:
            return True
        if any(rule.matches_host(host) for rule in self.allow):
            return True
        return all(any(rule.matches_address(a) for rule in self.allow) for a in addresses)

    async def check(self, url: str | httpx.URL) -> CheckedUrl:
        """Allow ``url`` and pick its address, or raise ``EgressError`` (steps 1–5 above)."""
        if isinstance(url, str) and len(url) > MAX_URL_LENGTH:
            raise EgressError(INVALID_URL, {})
        try:
            parsed = url if isinstance(url, httpx.URL) else httpx.URL(url.strip())
        except (httpx.InvalidURL, TypeError, ValueError) as exc:
            raise EgressError(INVALID_URL, {}) from exc
        if len(str(parsed)) > MAX_URL_LENGTH:
            raise EgressError(INVALID_URL, {})
        scheme = parsed.scheme.lower()
        if scheme not in ALLOWED_SCHEMES:
            raise EgressError(SCHEME_NOT_ALLOWED, {"scheme": scheme})
        if parsed.userinfo:
            raise EgressError(USERINFO_NOT_ALLOWED, {})
        try:
            host = parsed.raw_host.decode("ascii").lower()
        except UnicodeDecodeError as exc:
            raise EgressError(INVALID_URL, {}) from exc
        if not host or "%" in host:
            raise EgressError(INVALID_URL, {"host": host})
        port = parsed.port or DEFAULT_PORTS[scheme]
        literal = host_address(host)
        name = host.rstrip(".")
        if literal is None and self._denied_host(name):
            raise EgressError(HOST_DENIED, {"host": name})
        if literal is not None:
            addresses: Sequence[IPAddress] = (literal,)
        else:
            try:
                addresses = await self.resolver(name, port)
            except (OSError, UnicodeError, ValueError) as exc:
                raise EgressError(HOST_UNRESOLVED, {"host": name}) from exc
            if not addresses:
                raise EgressError(HOST_UNRESOLVED, {"host": name})
        for address in addresses:
            reason = self.ip_check(address)
            if reason is not None:
                logger.info("egress_blocked", host=name, reason=reason)
                raise EgressError(ADDRESS_BLOCKED, {"host": name})
            if any(rule.matches_address(address) for rule in self.deny):
                raise EgressError(HOST_DENIED, {"host": name})
        if not self._allowed(name, addresses):
            raise EgressError(HOST_NOT_ALLOWED, {"host": name})
        return CheckedUrl(
            url=parsed,
            host=host,
            port=port,
            address=addresses[0],
            addresses=tuple(addresses),
        )

    def client(self, backend: PinnedBackend) -> httpx.AsyncClient:
        """An ``httpx`` client that connects only through ``backend``; never follows redirects."""
        return httpx.AsyncClient(
            transport=PinnedTransport(backend),
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(self.timeout),
            headers=dict(self.headers),
        )

    async def fetch(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: Mapping[str, str] | None = None,
        read_body: Callable[[httpx.Headers], bool] | None = None,
        backend: PinnedBackend | None = None,
    ) -> Fetched:
        """Fetch ``url`` under the policy (every hop checked, body and time capped).

        Raise ``EgressError`` when the policy refuses a hop or the fetch fails. A response of
        any status is returned; the caller decides what a 404 means. ``read_body`` sees the
        final response's headers; when it says no, the body is not read (``content`` is empty).
        """
        pinned = backend or PinnedBackend(self.ip_check, self.network)
        async with self.client(pinned) as client:
            try:
                async with asyncio.timeout(self.timeout):
                    return await self._follow(client, pinned, url, method, headers or {}, read_body)
            except TimeoutError as exc:
                raise EgressError(TIMED_OUT, {"seconds": self.timeout}) from exc
            except httpx.TimeoutException as exc:
                raise EgressError(TIMED_OUT, {"seconds": self.timeout}) from exc
            except httpx.HTTPError as exc:
                host = exc.request.url.host if _has_request(exc) else ""
                raise EgressError(FETCH_FAILED, {"host": host}) from exc

    async def _follow(
        self,
        client: httpx.AsyncClient,
        backend: PinnedBackend,
        url: str,
        method: str,
        headers: Mapping[str, str],
        read_body: Callable[[httpx.Headers], bool] | None,
    ) -> Fetched:
        current: str | httpx.URL = url
        redirects: list[str] = []
        for _hop in range(self.max_redirects + 1):
            checked = await self.check(current)
            backend.pin(checked.host, checked.port, checked.address)
            request = client.build_request(method, checked.url, headers=dict(headers))
            response = await client.send(request, stream=True)
            try:
                location = response.headers.get("location")
                if response.status_code in REDIRECT_STATUSES and location:
                    try:
                        current = checked.url.join(location)
                    except httpx.InvalidURL as exc:
                        raise EgressError(INVALID_URL, {}) from exc
                    redirects.append(str(current))
                    if response.status_code == 303 and method != "HEAD":
                        method = "GET"
                    continue
                skip = method == "HEAD" or (
                    read_body is not None and not read_body(response.headers)
                )
                content = b"" if skip else await read_limited(response, self.max_bytes)
                return Fetched(
                    url=str(checked.url),
                    status=response.status_code,
                    headers=response.headers,
                    content=content,
                    redirects=tuple(redirects),
                )
            finally:
                await response.aclose()
        raise EgressError(TOO_MANY_REDIRECTS, {"max": self.max_redirects})


def _has_request(exc: httpx.HTTPError) -> bool:
    try:
        exc.request  # noqa: B018 - raises RuntimeError when the error has no request
    except RuntimeError:
        return False
    return True


async def read_limited(response: httpx.Response, max_bytes: int) -> bytes:
    """Read the body, decoding ``gzip``/``deflate``; stop as soon as it passes ``max_bytes``."""
    length = response.headers.get("content-length", "").strip()
    if length.isdigit() and int(length) > max_bytes:
        raise EgressError(TOO_LARGE, {"max_bytes": max_bytes})
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    decoder: Any
    if encoding in ("", "identity"):
        decoder = None
    elif encoding in ("gzip", "x-gzip"):
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif encoding == "deflate":
        decoder = zlib.decompressobj()
    else:
        raise EgressError(UNSUPPORTED_ENCODING, {"encoding": encoding})
    chunks: list[bytes] = []
    received = 0
    total = 0
    async for raw in response.aiter_raw():
        received += len(raw)
        if received > max_bytes:
            raise EgressError(TOO_LARGE, {"max_bytes": max_bytes})
        if decoder is None:
            data = raw
        else:
            try:
                data = decoder.decompress(raw, max_bytes - total + 1)
            except zlib.error as exc:
                raise EgressError(FETCH_FAILED, {"host": response.url.host}) from exc
        total += len(data)
        if total > max_bytes:
            raise EgressError(TOO_LARGE, {"max_bytes": max_bytes})
        chunks.append(data)
    return b"".join(chunks)
