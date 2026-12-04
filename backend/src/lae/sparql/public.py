"""What the public ``/sparql`` proxy lets through, and how fast (Phase 2 Step 2.17, ADR-0058).

**Only queries, decided by a real parse.** ``classify(text)`` parses the request with rdflib's
SPARQL 1.1 grammar (``parseQuery``: one ``Prologue`` then exactly one ``SELECT``, ``ASK``,
``CONSTRUCT`` or ``DESCRIBE`` and its ``VALUES``, to the end of the text). Whatever is not a
single query is refused: if it parses as SPARQL Update (``INSERT``, ``DELETE``, ``LOAD``,
``CLEAR``, ``CREATE``, ``DROP``, ``COPY``, ``MOVE``, ``ADD``, several operations joined by
``;``), 403 ``LAE-SPARQL-001``; otherwise 400 ``LAE-SPARQL-002``. Keyword spelling, comments,
``BASE``/``PREFIX`` lines and whitespace therefore cannot hide an update: the grammar, not a
look at the first keyword, decides.

**Unicode escapes** (``\\uXXXX``, ``\\UXXXXXXXX``; SPARQL 1.1 §19.2 says they are replaced
before parsing, anywhere in the text) are expanded once here, and the expanded text is what is
parsed and what is sent to QLever. A text that still contains an escape after that expansion
(``\\u005Cu0049…``, an escape of a backslash) is refused with 400 ``LAE-SPARQL-002``, because a
second expansion by QLever could turn it into something the parse did not see.

**SERVICE is refused** (403 ``LAE-SPARQL-004``): a public caller must not make QLever send
requests to addresses of its choosing (SSRF from inside the network; ADR-0013 keeps outbound
SERVICE for internal callers such as ``/sparql/vector`` in Phase 3, which do not use this proxy).

**Parse cost.** rdflib's grammar recurses about ten Python frames per triple pattern, so the
parse runs on one dedicated thread with a 256 MiB stack and a recursion limit of
``PARSE_RECURSION_LIMIT``; a query deeper than that is 400 ``LAE-SPARQL-012``. Queries are at
most ``MAX_QUERY_BYTES`` (64 KiB; 413 ``LAE-SPARQL-005``), which parse in well under a second.

**Rate limit** (``RateLimiter``): a token bucket per client address of ``rate`` requests per
minute (``sparql_public_rate_limit``), in the memory of this ``api`` process; 429
``LAE-SPARQL-007`` with ``Retry-After``. ``client_address`` takes the peer address, and only when
that peer is one of ``LAE_TRUSTED_PROXIES`` does it read ``X-Forwarded-For``: from the right, the
first address that is not a trusted proxy (a client cannot forge the entries its proxies add).
"""

from __future__ import annotations

import asyncio
import ipaddress
import math
import queue
import re
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, Final, Literal

from pyparsing import ParseResults
from rdflib.plugins.sparql.parser import expandUnicodeEscapes, parseQuery, parseUpdate

MAX_QUERY_BYTES: Final = 64 * 1024
PARSE_RECURSION_LIMIT: Final = 30_000
PARSE_STACK_BYTES: Final = 256 * 1024 * 1024
PARSE_TIMEOUT_SECONDS: Final = 5.0

UPDATE_REFUSED: Final = "LAE-SPARQL-001"
"""403: the request is SPARQL Update, or a query and an update."""
MALFORMED_QUERY: Final = "LAE-SPARQL-002"
"""400: the text is not one SPARQL query."""
QUERY_MISSING: Final = "LAE-SPARQL-003"
"""400: no ``query`` parameter, or several."""
SERVICE_REFUSED: Final = "LAE-SPARQL-004"
"""403: the query uses ``SERVICE``."""
QUERY_TOO_LARGE: Final = "LAE-SPARQL-005"
"""413: the query is longer than ``max_bytes``."""
UNSUPPORTED_MEDIA_TYPE: Final = "LAE-SPARQL-006"
"""415: a ``POST`` body that is neither a form nor ``application/sparql-query``."""
RATE_LIMITED: Final = "LAE-SPARQL-007"
"""429: too many requests from this address; param ``retry_after`` (seconds)."""
TIMED_OUT: Final = "LAE-SPARQL-008"
"""504: QLever did not answer within ``seconds``."""
RESPONSE_TOO_LARGE: Final = "LAE-SPARQL-009"
"""502: the result is larger than ``max_bytes``; add a ``LIMIT``."""
QLEVER_ERROR: Final = "LAE-SPARQL-010"
"""400 or 502: QLever refused the query; params ``status`` and QLever's ``detail``."""
QLEVER_UNAVAILABLE: Final = "LAE-SPARQL-011"
"""503: QLever is not configured or cannot be reached."""
QUERY_TOO_COMPLEX: Final = "LAE-SPARQL-012"
"""400: the query nests too deeply to be checked."""

CODES: Final = (
    UPDATE_REFUSED,
    MALFORMED_QUERY,
    QUERY_MISSING,
    SERVICE_REFUSED,
    QUERY_TOO_LARGE,
    UNSUPPORTED_MEDIA_TYPE,
    RATE_LIMITED,
    TIMED_OUT,
    RESPONSE_TOO_LARGE,
    QLEVER_ERROR,
    QLEVER_UNAVAILABLE,
    QUERY_TOO_COMPLEX,
)

QueryForm = Literal["SELECT", "ASK", "CONSTRUCT", "DESCRIBE"]
_FORMS: Final[dict[str, QueryForm]] = {
    "SelectQuery": "SELECT",
    "AskQuery": "ASK",
    "ConstructQuery": "CONSTRUCT",
    "DescribeQuery": "DESCRIBE",
}
_ESCAPE: Final = re.compile(r"\\u[0-9A-Fa-f]{4}|\\U[0-9A-Fa-f]{8}")


class Refusal(Exception):
    """The proxy refuses the request: HTTP ``status``, ``code``, ``params``."""

    def __init__(self, status: int, code: str, params: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.params = params or {}


@dataclass(frozen=True)
class CheckedQuery:
    """A request the proxy may forward: the text to send and its form."""

    text: str
    form: QueryForm


# --- the parser thread ---------------------------------------------------------------------------


class _ParserThread:
    """One daemon thread with a large stack that runs rdflib's recursive-descent parser."""

    def __init__(self) -> None:
        self._jobs: queue.SimpleQueue[tuple[Callable[[], Any], Future[Any]]] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def _start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            if sys.getrecursionlimit() < PARSE_RECURSION_LIMIT:
                sys.setrecursionlimit(PARSE_RECURSION_LIMIT)
            previous = threading.stack_size(PARSE_STACK_BYTES)
            try:
                thread = threading.Thread(target=self._run, name="sparql-parse", daemon=True)
                thread.start()
            finally:
                threading.stack_size(previous)
            self._thread = thread

    def _run(self) -> None:
        while True:
            job, future = self._jobs.get()
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(job())
            except BaseException as exc:
                future.set_exception(exc)

    async def run[T](self, job: Callable[[], T]) -> T:
        """Run ``job`` on the parser thread; raise ``TimeoutError`` after the time limit."""
        self._start()
        future: Future[T] = Future()
        self._jobs.put((job, future))
        return await asyncio.wait_for(asyncio.wrap_future(future), PARSE_TIMEOUT_SECONDS)


_PARSER = _ParserThread()


def _uses_service(node: Any) -> bool:
    if isinstance(node, ParseResults):
        if node.get_name() == "ServiceGraphPattern":
            return True
        return any(_uses_service(child) for child in node)
    name = getattr(node, "name", None)
    if name == "ServiceGraphPattern":
        return True
    if isinstance(node, dict):
        return any(_uses_service(value) for value in node.values())
    if isinstance(node, list | tuple):
        return any(_uses_service(child) for child in node)
    return False


def classify_sync(raw: str) -> CheckedQuery:
    """Check one request text (see the module docstring); raise :class:`Refusal`."""
    if len(raw.encode("utf-8")) > MAX_QUERY_BYTES:
        raise Refusal(413, QUERY_TOO_LARGE, {"max_bytes": MAX_QUERY_BYTES})
    try:
        expanded = expandUnicodeEscapes(raw)
    except ValueError as exc:
        raise Refusal(400, MALFORMED_QUERY) from exc
    if _ESCAPE.search(expanded):
        raise Refusal(400, MALFORMED_QUERY)
    try:
        parsed = parseQuery(expanded)
    except RecursionError as exc:
        raise Refusal(400, QUERY_TOO_COMPLEX) from exc
    except Exception:
        try:
            update = parseUpdate(expanded)
        except RecursionError as exc:
            raise Refusal(400, QUERY_TOO_COMPLEX) from exc
        except Exception as exc:
            raise Refusal(400, MALFORMED_QUERY) from exc
        if "request" not in update.keys():  # empty, or only a prologue and comments
            raise Refusal(400, MALFORMED_QUERY) from None
        raise Refusal(403, UPDATE_REFUSED) from None
    form = _FORMS.get(getattr(parsed[1], "name", ""))
    if form is None:  # cannot happen: the grammar's Query is one of the four
        raise Refusal(400, MALFORMED_QUERY)
    try:
        service = _uses_service(parsed)
    except RecursionError as exc:
        raise Refusal(400, QUERY_TOO_COMPLEX) from exc
    if service:
        raise Refusal(403, SERVICE_REFUSED)
    return CheckedQuery(expanded, form)


async def classify(raw: str) -> CheckedQuery:
    """``classify_sync`` on the parser thread."""
    try:
        return await _PARSER.run(lambda: classify_sync(raw))
    except TimeoutError as exc:
        raise Refusal(400, QUERY_TOO_COMPLEX) from exc


# --- client address and rate limit ---------------------------------------------------------------

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_networks(entries: Iterable[str]) -> tuple[IPNetwork, ...]:
    """``LAE_TRUSTED_PROXIES`` as networks."""
    return tuple(ipaddress.ip_network(entry.strip(), strict=False) for entry in entries)


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(text.strip())
    except ValueError:
        return None


def client_address(
    peer: str | None, forwarded_for: Sequence[str], trusted: Sequence[IPNetwork]
) -> str:
    """The address a request is counted against (module docstring)."""
    peer_address = _address(peer or "")
    if peer_address is None:
        return peer or "unknown"

    def is_trusted(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        return any(address in network for network in trusted)

    if not is_trusted(peer_address):
        return str(peer_address)
    hops = [part for header in forwarded_for for part in header.split(",") if part.strip()]
    for hop in reversed(hops):
        address = _address(hop)
        if address is None:
            return str(peer_address)  # a garbled entry: count the proxy, not a forged name
        if not is_trusted(address):
            return str(address)
    return str(_address(hops[0]) or peer_address) if hops else str(peer_address)


class RateLimiter:
    """A token bucket per address: ``rate`` requests per minute, bursts up to ``rate``."""

    MAX_ADDRESSES: Final = 100_000

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def take(self, address: str, rate: int) -> float:
        """Spend one token of ``address``; return 0, or the seconds until one is available."""
        now = self._clock()
        tokens, last = self._buckets.pop(address, (float(rate), now))
        tokens = min(float(rate), tokens + (now - last) * rate / 60.0)
        if tokens >= 1.0:
            self._buckets[address] = (tokens - 1.0, now)
            self._trim()
            return 0.0
        self._buckets[address] = (tokens, now)
        self._trim()
        return math.ceil((1.0 - tokens) * 60.0 / rate)

    def _trim(self) -> None:
        while len(self._buckets) > self.MAX_ADDRESSES:
            self._buckets.popitem(last=False)
