"""The transport of faceted search's queries (contract 2.20d §2.9, test 28), against a local
``asyncio`` server that answers byte by byte what a test tells it."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import parse_qs

import pytest

from lae.net import internal
from lae.sync.qlever_client import (
    AiohttpTransport,
    QLeverClient,
    QLeverError,
    QLeverTimeoutError,
    timed_out,
)

BODY = json.dumps({"status": "OK", "selected": ["?s"], "res": [["<urn:a>"], ["<urn:é>"]]}).encode()
ROWS = [{"s": "urn:a"}, {"s": "urn:é"}]


@dataclass
class Arrived:
    """One request as the server read it."""

    connection: int
    line: str
    headers: dict[str, str]
    form: dict[str, list[str]]


Script = Callable[[Arrived, asyncio.StreamWriter], Awaitable[None]]


def plain(body: bytes = BODY, status: str = "200 OK", extra: str = "") -> bytes:
    return f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\n{extra}\r\n".encode() + body


@dataclass
class Server:
    """Answers the n-th request with the n-th script; the last one repeats."""

    scripts: list[Script]
    port: int = 0
    requests: list[Arrived] = field(default_factory=list)
    connections: int = 0
    closed: list[int] = field(default_factory=list)
    """Connections whose end the server saw."""

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        number = self.connections
        try:
            while head := await reader.readuntil(b"\r\n\r\n"):
                line, *rest = head.decode().strip().split("\r\n")
                headers = {k.lower(): v for k, v in (item.split(": ", 1) for item in rest)}
                body = await reader.readexactly(int(headers.get("content-length", 0)))
                arrived = Arrived(number, line, headers, parse_qs(body.decode()))
                self.requests.append(arrived)
                script = self.scripts[min(len(self.requests), len(self.scripts)) - 1]
                await script(arrived, writer)
                if writer.is_closing():
                    return
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.closed.append(number)
            writer.close()


def answers(data: bytes) -> Script:
    async def script(_: Arrived, writer: asyncio.StreamWriter) -> None:
        writer.write(data)

    return script


async def hangs_up(_: Arrived, writer: asyncio.StreamWriter) -> None:
    writer.close()


async def never(_: Arrived, writer: asyncio.StreamWriter) -> None:
    del writer
    await asyncio.sleep(0)


async def answers_and_closes_later(_: Arrived, writer: asyncio.StreamWriter) -> None:
    """A whole answer that promises to keep the connection, which then ends: an idle one."""
    writer.write(plain())
    await writer.drain()
    writer.close()


Serve = Callable[..., Awaitable[Server]]


@pytest.fixture
async def serve() -> AsyncIterator[Serve]:
    running: list[asyncio.Server] = []

    async def start(*scripts: Script) -> Server:
        server = Server(list(scripts))
        listening = await asyncio.start_server(server.serve, "127.0.0.1", 0)
        server.port = listening.sockets[0].getsockname()[1]
        running.append(listening)
        return server

    yield start
    for listening in running:
        listening.close()


@pytest.fixture
async def transport() -> AsyncIterator[AiohttpTransport]:
    opened = AiohttpTransport()
    yield opened
    await opened.aclose()


def client(server: Server, transport: AiohttpTransport, timeout: float = 3) -> QLeverClient:
    return QLeverClient(server.url, transport=transport, timeout=timeout, query_timeout=1.5)


async def test_plain_and_chunked_bodies(serve: Serve, transport: AiohttpTransport) -> None:
    async def chunked(_: Arrived, writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
        for start in range(0, len(BODY), 7):
            part = BODY[start : start + 7]
            writer.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
            await writer.drain()
        writer.write(b"0\r\n\r\n")

    server = await serve(answers(plain()), chunked)
    asking = client(server, transport)
    assert await asking.query("SELECT ?é") == ROWS
    assert await asking.query("SELECT 2") == ROWS
    first, second = server.requests
    assert first.line == "POST / HTTP/1.1"
    assert first.form == {"query": ["SELECT ?é"], "timeout": ["1500ms"]}
    assert first.headers["accept"] == "application/qlever-results+json"
    assert first.headers["content-type"].startswith("application/x-www-form-urlencoded")
    assert first.connection == second.connection == 1  # kept open


async def test_a_refused_timeout_is_left_out(serve: Serve, transport: AiohttpTransport) -> None:
    server = await serve(answers(plain(b"no", "403 Forbidden")), answers(plain()))
    assert await client(server, transport).query("SELECT 1") == ROWS
    assert [sorted(request.form) for request in server.requests] == [
        ["query", "timeout"],
        ["query"],
    ]


@pytest.mark.parametrize(("status", "late"), [("429 Too Many Requests", True), ("500 Oops", False)])
async def test_errors_carry_status_and_body(
    serve: Serve, transport: AiohttpTransport, status: str, late: bool
) -> None:
    server = await serve(answers(plain(b"why", status)))
    with pytest.raises(QLeverError) as raised:
        await client(server, transport).query("SELECT 1")
    assert (raised.value.status, raised.value.body) == (int(status[:3]), "why")
    assert timed_out(raised.value) is late
    assert len(server.requests) == 1  # only a closed connection is a reason to repeat


async def test_a_query_is_repeated_after_a_closed_idle_connection(
    serve: Serve, transport: AiohttpTransport
) -> None:
    server = await serve(answers_and_closes_later, answers(plain()))
    asking = client(server, transport)
    assert await asking.query("SELECT 1") == ROWS
    assert await asking.query("SELECT 2") == ROWS
    # The same when it is closed only once the query is on its way.
    server = await serve(answers(plain()), hangs_up, answers(plain()))
    asking = client(server, transport)
    assert await asking.query("SELECT 1") == ROWS
    assert await asking.query("SELECT 2") == ROWS
    assert [request.form["query"] for request in server.requests] == [
        ["SELECT 1"],
        ["SELECT 2"],
        ["SELECT 2"],
    ]


async def test_a_query_is_repeated_only_once(serve: Serve, transport: AiohttpTransport) -> None:
    server = await serve(hangs_up)
    with pytest.raises(QLeverError) as raised:
        await client(server, transport).query("SELECT 1")
    assert raised.value.status is None and not timed_out(raised.value)
    assert len(server.requests) == 2


async def test_nobody_listens(serve: Serve, transport: AiohttpTransport) -> None:
    server = await serve(never)
    server.port = 1  # nothing listens on tcpmux
    with pytest.raises(QLeverError) as raised:
        await client(server, transport).query("SELECT 1")
    assert raised.value.status is None and not timed_out(raised.value)


async def test_a_timeout_closes_the_connection(serve: Serve, transport: AiohttpTransport) -> None:
    server = await serve(never)
    with pytest.raises(QLeverTimeoutError) as raised:
        await client(server, transport, timeout=0.2).query("SELECT 1")
    assert timed_out(raised.value)
    async with asyncio.timeout(3):
        while server.closed != [1]:  # noqa: ASYNC110 - the server's side has no event for it
            await asyncio.sleep(0.01)
    assert len(server.requests) == 1


async def test_both_tries_share_the_time(serve: Serve, transport: AiohttpTransport) -> None:
    async def slow_hang_up(_: Arrived, writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(0.3)
        writer.close()

    server = await serve(slow_hang_up, never)
    started = asyncio.get_running_loop().time()
    with pytest.raises(QLeverTimeoutError):
        await client(server, transport, timeout=0.5).query("SELECT 1")
    assert asyncio.get_running_loop().time() - started < 0.75


async def test_neither_proxy_nor_redirect_nor_cookie_is_followed(
    serve: Serve, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = await serve(answers(plain()))
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, elsewhere.url)
    moved = plain(b"", "302 Found", f"Location: {elsewhere.url}\r\nSet-Cookie: a=b\r\n")
    server = await serve(answers(moved), answers(plain()))
    transport = AiohttpTransport()
    try:
        with pytest.raises(QLeverError) as raised:
            await client(server, transport).query("SELECT 1")
        assert raised.value.status == 302
        assert await client(server, transport).query("SELECT 2") == ROWS
    finally:
        await transport.aclose()
    assert elsewhere.requests == []
    assert "cookie" not in server.requests[1].headers


async def test_no_cookie_is_kept(serve: Serve, transport: AiohttpTransport) -> None:
    """Asked by name: ``aiohttp``'s own jar keeps no cookie of an IP address either, so only a
    host with a name shows that this session has no jar at all."""
    server = await serve(answers(plain(extra="Set-Cookie: a=b\r\n")))
    asking = QLeverClient(f"http://localhost:{server.port}/", transport=transport, timeout=3)
    assert await asking.query("SELECT 1") == ROWS
    assert await asking.query("SELECT 2") == ROWS
    assert [("cookie" in arrived.headers) for arrived in server.requests] == [False, False]


async def test_an_idle_connection_is_not_used_again(
    serve: Serve, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #315: a connection that was idle for ``KEEPALIVE_EXPIRY_SECONDS`` is dropped, long
    before QLever closes it, so no query goes out on a connection that is being closed."""
    assert internal.KEEPALIVE_EXPIRY_SECONDS == 2.0
    monkeypatch.setattr(internal, "KEEPALIVE_EXPIRY_SECONDS", 0.05)
    server = await serve(answers(plain()))
    transport = AiohttpTransport()
    try:
        asking = client(server, transport)
        assert await asking.query("SELECT 1") == ROWS
        assert await asking.query("SELECT 2") == ROWS
        await asyncio.sleep(0.3)
        assert await asking.query("SELECT 3") == ROWS
    finally:
        await transport.aclose()
    assert [arrived.connection for arrived in server.requests] == [1, 1, 2]


async def test_updates_do_not_use_the_transport(serve: Serve, transport: AiohttpTransport) -> None:
    """An update must not be sent twice."""
    server = await serve(hangs_up)
    asking = client(server, transport)
    with pytest.raises(QLeverError):
        await asking.update("INSERT DATA { <urn:s> <urn:p> <urn:o> }")
    await asking.aclose()
    assert len(server.requests) == 1
