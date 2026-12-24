"""Times search and autocomplete queries against one QLever server, one query shape at a time.

``--variant`` names a function of ``variants.VARIANTS`` that turns one input of ``make_inputs.py``
into the SPARQL queries the API would send together (``{"page": ..., "total": ..., ...}``).
``--clients`` workers each take the next input when their previous one is answered, exactly as the
API would: all queries of an input at once, through one client with 100 connections, each with
``timeout=9500ms`` and a 10 s client limit (which includes waiting for a connection).
``--parts`` sends only some of the queries; ``--facet-connections`` limits how many facet queries
are sent at the same time.

Reported per input: the ``page`` query, and all queries together (``all``, the slowest one), with
the failures. ``--passes 2`` sends the same inputs again (a warm result cache); the cache is
cleared before the first pass unless ``--keep-cache``.

Local only: never in CI.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from variants import VARIANTS

ACCEPT = "application/qlever-results+json"


def stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    ordered = sorted(values)

    def rank(q: float) -> float:
        return round(ordered[max(1, math.ceil(q * len(ordered))) - 1], 1)

    return {
        "n": len(values),
        "p50": rank(0.5),
        "p95": rank(0.95),
        "max": round(ordered[-1], 1),
        "mean": round(statistics.fmean(values), 1),
    }


class Client:
    """A small HTTP/1.1 client for one local server: ``connections`` persistent connections.

    ``httpx`` is not used here because it becomes the bottleneck: with 90 connections open it sends
    about 250 requests a second, whatever the server does (``httpx_ceiling.py``).
    """

    def __init__(self, port: int, connections: int) -> None:
        self.port = port
        self.slots = asyncio.Semaphore(connections)
        self.idle: list[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = []

    async def post(self, form: dict[str, str], token: str = "") -> tuple[int, bytes]:
        body = urlencode(form).encode()
        auth = f"Authorization: Bearer {token}\r\n" if token else ""
        head = (
            f"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept: {ACCEPT}\r\n{auth}"
            "Content-Type: application/x-www-form-urlencoded\r\n"
            f"Content-Length: {len(body)}\r\n\r\n"
        )
        async with self.slots:
            if self.idle:
                reader, writer = self.idle.pop()
            else:
                reader, writer = await asyncio.open_connection("127.0.0.1", self.port, limit=2**24)
            try:
                writer.write(head.encode() + body)
                answer = await self._read(reader)
            except BaseException:
                writer.close()
                raise
            self.idle.append((reader, writer))
            return answer

    @staticmethod
    async def _read(reader: asyncio.StreamReader) -> tuple[int, bytes]:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").lower()
        status = int(head.split(" ", 2)[1])
        if "transfer-encoding: chunked" not in head:
            length = int(head.split("content-length:", 1)[1].split("\r\n", 1)[0])
            return status, await reader.readexactly(length)
        chunks = []
        while size := int((await reader.readuntil(b"\r\n")).split(b";")[0], 16):
            chunks.append(await reader.readexactly(size))
            await reader.readexactly(2)
        await reader.readuntil(b"\r\n")
        return status, b"".join(chunks)


async def ask(client: Client, sparql: str, timeout_ms: int) -> tuple[float, str, Any]:
    started = time.perf_counter()
    rows: Any = None
    try:
        async with asyncio.timeout(timeout_ms / 1000 + 0.5):  # the API gives up at 10 s
            status, body = await client.post({"query": sparql, "timeout": f"{timeout_ms}ms"})
        outcome = "ok" if status == 200 else str(status)
        if outcome == "ok":
            rows = json.loads(body)["res"]
        elif status != 429:
            outcome += " " + body[:200].decode(errors="replace")
    except (TimeoutError, OSError, asyncio.IncompleteReadError) as error:
        outcome = type(error).__name__
    return (time.perf_counter() - started) * 1000, outcome, rows


async def one_pass(
    clients: tuple[Client, Client], work: list[tuple[dict[str, Any], dict[str, str]]], args: Any
) -> tuple[list[dict[str, Any]], float]:
    out: list[dict[str, Any]] = []
    position = iter(work)

    async def worker() -> None:
        for item, queries in position:
            started = time.perf_counter()
            answers = await asyncio.gather(
                *(
                    ask(clients[1], q, args.facet_timeout)
                    if name.startswith("f_")
                    else ask(clients[0], q, args.timeout)
                    for name, q in queries.items()
                )
            )
            wall = (time.perf_counter() - started) * 1000
            parts = {
                name: {"ms": ms, "outcome": outcome, "rows": len(rows) if rows else 0}
                for name, (ms, outcome, rows) in zip(queries, answers, strict=True)
            }
            total = answers[list(queries).index("total")][2] if "total" in queries else None
            out.append({"item": item, "ms": wall, "parts": parts, "total": total})

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(args.clients)))
    return out, time.perf_counter() - started


def summarize(rows: list[dict[str, Any]], wall: float) -> dict[str, Any]:
    names = sorted({name for r in rows for name in r["parts"]})
    failures = Counter(
        p["outcome"] for r in rows for p in r["parts"].values() if p["outcome"] != "ok"
    )
    by_shape: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        shape = r["item"].get("shape") or f"len{len(r['item']['q'])}"
        by_shape[shape].append(r)

    def failed(group: list[dict[str, Any]], part: str | None = None) -> int:
        return sum(
            any(p["outcome"] != "ok" for n, p in r["parts"].items() if part in (None, n))
            for r in group
        )

    return {
        "requests": len(rows),
        "wall_s": round(wall, 2),
        "per_s": round(len(rows) / wall, 1),
        "failed_requests": failed(rows),
        "failures": dict(failures.most_common(5)),
        "all": stats([r["ms"] for r in rows]),
        "parts": {
            n: stats([r["parts"][n]["ms"] for r in rows if n in r["parts"]])
            | {"failed": failed(rows, n)}
            for n in names
        },
        "shapes": {
            shape: {
                "all": stats([r["ms"] for r in group]),
                "page": stats([r["parts"]["page"]["ms"] for r in group if "page" in r["parts"]]),
                "failed": failed(group),
                "page_failed": failed(group, "page"),
            }
            for shape, group in by_shape.items()
        },
    }


async def run(args: argparse.Namespace) -> None:
    inputs = json.loads(args.inputs.read_text())[args.kind]
    shapes = set(args.shapes.split(",")) if args.shapes else None
    if shapes:
        inputs = [i for i in inputs if i.get("shape", f"len{len(i['q'])}") in shapes]
    inputs = inputs[args.skip : args.skip + args.queries]
    parts = args.parts.split(",") if args.parts else None
    work = []
    for item in inputs:
        queries = VARIANTS[args.variant](item)
        if parts:
            queries = {n: q for n, q in queries.items() if any(n.startswith(p) for p in parts)}
        work.append((item, queries))
    client = Client(args.port, args.connections)
    facet_client = Client(args.port, args.facet_connections) if args.facet_connections else client
    if not args.keep_cache:
        status, _ = await client.post({"cmd": "clear-cache"}, args.token_file.read_text().strip())
        if status != 200:
            raise SystemExit(f"clear-cache: {status}")
    for number in range(args.passes):
        load = os.getloadavg()[0]
        rows, wall = await one_pass((client, facet_client), work, args)
        summary = {
            "label": args.label,
            "variant": args.variant,
            "kind": args.kind,
            "clients": args.clients,
            "pass": "cold" if number == 0 and not args.keep_cache else "warm",
            "load_before": round(load, 1),
            "load_after": round(os.getloadavg()[0], 1),
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            **summarize(rows, wall),
        }
        with args.out.open("a") as handle:
            handle.write(json.dumps(summary) + "\n")
        show(summary, args.verbose)


def show(s: dict[str, Any], verbose: bool) -> None:
    page = s["parts"].get("page", {"n": 0})
    print(
        f"{s['label']:<16} {s['variant']:<16} c={s['clients']:<3} {s['pass']} n={s['requests']} "
        f"{s['per_s']}/s | page p50 {page.get('p50')} p95 {page.get('p95')} max {page.get('max')} "
        f"fail {page.get('failed')} | all p50 {s['all'].get('p50')} p95 {s['all'].get('p95')} "
        f"max {s['all'].get('max')} fail {s['failed_requests']} | load {s['load_before']}"
        f"->{s['load_after']} {s['failures'] or ''}"
    )
    if verbose:
        for shape, v in s["shapes"].items():
            print(
                f"    {shape:<12} n={v['all']['n']:<4} page {v['page'].get('p50')}/"
                f"{v['page'].get('p95')} f{v['page_failed']}  all {v['all'].get('p50')}/"
                f"{v['all'].get('p95')} f{v['failed']}"
            )
        for name, v in s["parts"].items():
            print(f"    part {name:<16} p50 {v['p50']} p95 {v['p95']} failed {v['failed']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True, choices=range(7320, 7330))
    parser.add_argument("--variant", required=True, choices=sorted(VARIANTS))
    parser.add_argument("--kind", choices=("search", "autocomplete"), default="search")
    parser.add_argument("--clients", type=int, default=1)
    parser.add_argument("--connections", type=int, default=100)
    parser.add_argument(
        "--facet-connections", type=int, default=0, help="facets get this many of their own"
    )
    parser.add_argument("--queries", type=int, default=100)
    parser.add_argument("--skip", type=int, default=0)
    parser.add_argument("--shapes")
    parser.add_argument("--parts")
    parser.add_argument("--passes", type=int, default=1)
    parser.add_argument("--keep-cache", action="store_true")
    parser.add_argument("--timeout", type=int, default=9500, help="ms, page and total")
    parser.add_argument("--facet-timeout", type=int, default=9500, help="ms, facets")
    parser.add_argument("--inputs", type=Path, default=Path("/tmp/lae-i320/inputs.json"))
    parser.add_argument("--token-file", type=Path, default=Path("/tmp/lae-i320/token"))
    parser.add_argument("--out", type=Path, default=Path("/tmp/lae-i320/results/qlever.jsonl"))
    parser.add_argument("--label", default="")
    parser.add_argument("-v", "--verbose", action="store_true")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
