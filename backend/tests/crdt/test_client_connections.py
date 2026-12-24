"""``CrdtWsClient`` on a connection the server closes as the request arrives (issue #315).

``crdt-ws`` (uvicorn) closes a connection that was idle for 5 s. A request sent at that moment is
lost, though the server is healthy. The server here does it every time: it answers the first
request of a connection and resets the connection on the next one, without an answer.
"""

from __future__ import annotations

import asyncio
import socket
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
import pytest
import uvicorn
from uuid_utils.compat import uuid7

from lae.crdt import errors
from lae.crdt.client import CrdtWsClient, CrdtWsUnavailableError
from lae.net.internal import KEEPALIVE_EXPIRY_SECONDS, internal_client, internal_sync_client


class ResettingServer:
    """Answers ``answers`` requests on each connection, then resets it at the next request."""

    def __init__(self, answers: Callable[[int], int]) -> None:
        self.answers = answers
        self.url = ""
        self.connections = 0
        self.requests: list[str] = []

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        number = self.connections
        self.connections += 1
        served = 0
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
                length = 0
                for line in head.split("\r\n")[1:]:
                    name, _, value = line.partition(":")
                    if name.lower() == "content-length":
                        length = int(value)
                await reader.readexactly(length)
                self.requests.append(" ".join(head.split(" ", 2)[:2]))
                if served == self.answers(number):
                    sock = writer.get_extra_info("socket")
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    return
                served += 1
                writer.write(
                    b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n"
                    b"content-length: 2\r\n\r\n[]"
                )
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()


@asynccontextmanager
async def resetting_server(answers: Callable[[int], int]) -> AsyncIterator[ResettingServer]:
    state = ResettingServer(answers)
    server = await asyncio.start_server(state.handle, "127.0.0.1", 0)
    state.url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    try:
        yield state
    finally:
        server.close()


async def test_a_read_on_a_connection_the_server_closed_is_sent_once_more() -> None:
    async with (
        resetting_server(lambda _connection: 1) as server,
        internal_client(timeout=5) as http,
    ):
        crdt = CrdtWsClient(http, server.url, "token")
        assert await crdt.list_rooms() == []
        assert await crdt.list_rooms() == []  # reuses the connection, which is reset
        assert server.requests == ["GET /internal/rooms"] * 3
        assert server.connections == 2


async def test_a_read_is_sent_at_most_twice() -> None:
    async with (
        resetting_server(lambda _connection: 0) as server,
        internal_client(timeout=5) as http,
    ):
        with pytest.raises(CrdtWsUnavailableError) as unavailable:
            await CrdtWsClient(http, server.url, "token").list_rooms()
        assert unavailable.value.status_code == 503
        assert unavailable.value.code == errors.CRDT_WS_UNAVAILABLE
        assert len(server.requests) == 2


@pytest.mark.parametrize(
    "write",
    [
        lambda crdt: crdt.open(uuid7()),
        lambda crdt: crdt.close(uuid7(), discard=True, draft_epoch=1),
        lambda crdt: crdt.apply_update(uuid7(), b"\x00\x00", None),
        lambda crdt: crdt.eject(uuid7()),
    ],
    ids=["open", "close", "apply", "eject"],
)
async def test_a_write_is_never_sent_twice(
    write: Callable[[CrdtWsClient], Awaitable[object]],
) -> None:
    async with (
        resetting_server(lambda _connection: 1) as server,
        internal_client(timeout=5) as http,
    ):
        crdt = CrdtWsClient(http, server.url, "token")
        await crdt.list_rooms()
        with pytest.raises(CrdtWsUnavailableError):
            await write(crdt)
        assert [request.split(" ")[0] for request in server.requests] == ["GET", "POST"]


async def test_a_refused_connection_is_not_retried() -> None:
    calls = 0

    def refuse(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("refused", request=request)

    async with internal_client(timeout=5, transport=httpx.MockTransport(refuse)) as http:
        with pytest.raises(CrdtWsUnavailableError):
            await CrdtWsClient(http, "http://crdt-ws", "token").list_rooms()
    assert calls == 1


async def test_idle_connections_expire_well_before_the_servers_close_them() -> None:
    """A write has only this protection, so the margin is checked against uvicorn's own default
    (``lae crdt-ws`` does not set another)."""

    async def app(scope: object, receive: object, send: object) -> None: ...

    assert KEEPALIVE_EXPIRY_SECONDS * 2 <= uvicorn.Config(app).timeout_keep_alive
    async with internal_client(timeout=1) as client:
        assert client._transport._pool._keepalive_expiry == KEEPALIVE_EXPIRY_SECONDS  # type: ignore[attr-defined]  # noqa: SLF001
    with internal_sync_client(timeout=1) as sync_client:
        assert sync_client._transport._pool._keepalive_expiry == KEEPALIVE_EXPIRY_SECONDS  # type: ignore[attr-defined]  # noqa: SLF001
