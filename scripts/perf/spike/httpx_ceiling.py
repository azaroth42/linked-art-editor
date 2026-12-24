"""Requests per second ``httpx.AsyncClient`` can send with many connections open.

The server is a stub in a second process that answers ``ok`` at once, so the client is all that is
measured. The API sends every QLever query through one such client.
"""

from __future__ import annotations

import asyncio
import multiprocessing
import time

import httpx
from qlever_bench import Client

PORT = 7329


def serve() -> None:
    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").lower()
                if "content-length:" in head:
                    await reader.readexactly(int(head.split("content-length:")[1].split("\r\n")[0]))
                writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\nok")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()

    async def forever() -> None:
        server = await asyncio.start_server(answer, "127.0.0.1", PORT)
        await server.serve_forever()

    asyncio.run(forever())


async def rate(connections: int, small: bool, requests: int = 2000) -> float:
    limits = httpx.Limits(max_connections=connections, max_keepalive_connections=connections)
    position = iter(range(requests))
    own = Client(PORT, connections)
    async with httpx.AsyncClient(limits=limits) as client:

        async def worker() -> None:
            for _ in position:
                if small:
                    await own.post({"query": "x"})
                else:
                    await client.post(f"http://127.0.0.1:{PORT}/", data={"query": "x"})

        started = time.perf_counter()
        await asyncio.gather(*(worker() for _ in range(connections)))
        return requests / (time.perf_counter() - started)


async def main() -> None:
    for connections in (1, 10, 20, 50, 100):
        ours = await rate(connections, True)
        theirs = await rate(connections, False)
        print(f"{connections:>4} connections: httpx {theirs:.0f}/s, bench client {ours:.0f}/s")


if __name__ == "__main__":
    server = multiprocessing.Process(target=serve, daemon=True)
    server.start()
    time.sleep(1)
    asyncio.run(main())
    server.terminate()
