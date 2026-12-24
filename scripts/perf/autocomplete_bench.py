"""Autocomplete under concurrent load: p50/p95 at ``--clients`` clients (Step 2.20; issue #304).

Sends ``GET /api/search/autocomplete?q=<typed>&types=<classes>`` to one or more running ``lae
api`` processes (``--api``, repeatable: the clients are spread evenly over them). Each client has
one connection and takes the next query as soon as its previous answer is complete, so up to
``--clients`` requests are in flight at once. The latency of a request is the time to its full
answer at the client, including any time it waited for the server.

**What is typed** (``--words``), drawn from random ``entity_labels`` rows (``--seed``):

- ``1`` (the gate of #304): the first 2 to 6 characters of a word (``--min-length``,
  ``--max-length``), the Step 2.20 mix;
- ``many``: the first two or three words of a label, the last one cut short;
- ``cut``: the same with every word cut short.

The ``types`` rotate through ``Person,Group``, ``Place`` and ``Type``, as the UI profiles ask;
``--all-classes`` leaves them out. No query is repeated within a run, and each of the
``--repetitions`` draws its own. ``--warmup`` other queries are sent first and not counted. The
result of a number of clients is the **median** of the repetitions' p95.

**The client** speaks HTTP/1.1 over ``asyncio`` streams: ``httpx`` with 100 connections reaches
about 300 requests a second, less than one API process answers. The summary gives this client's
rate against a stub in another process (``client_ceiling_per_s``) to show that it is not the limit.

The api needs a ``LAE_DEV_USER`` (autocomplete requires a signed-in caller) or ``--header``.
Local only: never in CI (it needs a loaded database).

    uv run --project backend python scripts/perf/autocomplete_bench.py \\
        --api http://127.0.0.1:9304 --database-url "$LAE_DATABASE_URL" --clients 1,10,100

Prints a JSON summary; ``--out`` also keeps every request.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import multiprocessing
import os
import random
import re
import statistics
import sys
import time
from collections import Counter
from typing import Any, Final, NamedTuple
from urllib.parse import urlencode, urlsplit

import asyncpg

PATH: Final = "/api/search/autocomplete"
CLASS_GROUPS: Final = (("Person", "Group"), ("Place",), ("Type",))
WORDS: Final = ("1", "many", "cut")
SAMPLE: Final = 20_000
"""Labels of each class group the queries are drawn from."""
_WORD: Final = re.compile(r"[^\W_]+")

Labels = dict[tuple[str, ...], list[str]]


class Typed(NamedTuple):
    """One query."""

    q: str
    classes: tuple[str, ...]
    """Empty for all classes."""


class Reply(NamedTuple):
    ms: float
    status: int | None
    hits: int | None
    error: str | None


# --- what is typed ------------------------------------------------------------------------------


async def read_labels(dsn: str) -> tuple[Labels, dict[str, int]]:
    """``SAMPLE`` labels of each class group, and how many rows it has."""
    conn = await asyncpg.connect(dsn)
    try:
        labels: Labels = {}
        counts: dict[str, int] = {}
        for classes in CLASS_GROUPS:
            rows = await conn.fetch(
                """
                SELECT default_label FROM entity_labels
                WHERE type = ANY($1::text[]) AND default_label <> '' AND default_label <> uri
                ORDER BY md5(uri) LIMIT $2
                """,
                list(classes),
                SAMPLE,
            )
            labels[classes] = [row[0] for row in rows]
            counts["+".join(classes)] = await conn.fetchval(
                "SELECT count(*) FROM entity_labels WHERE type = ANY($1::text[])", list(classes)
            )
    finally:
        await conn.close()
    return labels, counts


def _one_word(label: str, low: int, high: int, rng: random.Random) -> str | None:
    words = _WORD.findall(label)
    if not words:
        return None
    word = rng.choice(words)
    return None if len(word) < low else word[: min(rng.randint(low, high), len(word))]


def _several(label: str, every_cut: bool, rng: random.Random) -> str | None:
    words = _WORD.findall(label.lower())[: rng.randint(2, 3)]
    if len(words) < 2:
        return None
    cut = range(len(words)) if every_cut else (len(words) - 1,)
    for i in cut:
        words[i] = words[i][: rng.randint(1, len(words[i]))]
    return " ".join(words)


def draw(
    labels: Labels, words: str, count: int, rng: random.Random, *, low: int = 2, high: int = 6
) -> list[Typed]:
    """``count`` distinct queries of the kind ``words`` (``WORDS``), rotating the class groups."""
    chosen: list[Typed] = []
    seen: set[Typed] = set()
    for _ in range(count * 1000):
        if len(chosen) == count:
            return chosen
        classes = CLASS_GROUPS[len(chosen) % len(CLASS_GROUPS)]
        label = rng.choice(labels[classes])
        q = (
            _one_word(label, low, high, rng)
            if words == "1"
            else _several(label, words == "cut", rng)
        )
        if q is None or len(q) < 2 or (key := Typed(q.lower(), classes)) in seen:
            continue
        seen.add(key)
        chosen.append(Typed(q, classes))
    raise SystemExit(f"only {len(chosen)} distinct queries of {count}")


# --- the client ---------------------------------------------------------------------------------


class Client:
    """One keep-alive HTTP/1.1 connection."""

    def __init__(self, base: str, headers: dict[str, str]) -> None:
        parts = urlsplit(base)
        self.host, self.port = parts.hostname or "127.0.0.1", parts.port or 80
        self.head = f"Host: {self.host}:{self.port}\r\nAccept: application/json\r\n" + "".join(
            f"{name}: {value}\r\n" for name, value in headers.items()
        )
        self.streams: tuple[asyncio.StreamReader, asyncio.StreamWriter] | None = None

    async def get(self, target: str) -> tuple[int, bytes]:
        if self.streams is None:
            self.streams = await asyncio.open_connection(self.host, self.port)
        reader, writer = self.streams
        writer.write(f"GET {target} HTTP/1.1\r\n{self.head}\r\n".encode())
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        status = int(head[9:12])
        found = re.search(r"content-length: *(\d+)", head, re.IGNORECASE)
        if found is None:
            raise ValueError("an answer without Content-Length")
        body = await reader.readexactly(int(found[1]))
        if re.search(r"connection: *close", head, re.IGNORECASE):
            self.close()
        return status, body

    def close(self) -> None:
        if self.streams is not None:
            self.streams[1].close()
            self.streams = None


def target_of(typed: Typed) -> str:
    params = {"q": typed.q}
    if typed.classes:
        params["types"] = ",".join(typed.classes)
    return f"{PATH}?{urlencode(params)}"


async def send(
    apis: list[str], queries: list[Typed], clients: int, headers: dict[str, str], limit_s: float
) -> tuple[list[tuple[Typed, Reply]], float]:
    """Send ``queries`` from ``clients`` clients; the replies, and the seconds it took."""
    replies: list[tuple[Typed, Reply]] = []
    position = iter(queries)

    async def run(client: Client) -> None:
        for typed in position:
            status = hits = error = None
            started = time.perf_counter()
            try:
                async with asyncio.timeout(limit_s):
                    status, body = await client.get(target_of(typed))
                ms = (time.perf_counter() - started) * 1000
                if status == 200:
                    hits = body.count(b'"record_id"')
            except (OSError, EOFError, ValueError, TimeoutError) as exc:
                ms = (time.perf_counter() - started) * 1000
                error = type(exc).__name__
                client.close()
            replies.append((typed, Reply(ms, status, hits, error)))
        client.close()

    started = time.perf_counter()
    await asyncio.gather(*(run(Client(apis[n % len(apis)], headers)) for n in range(clients)))
    return replies, time.perf_counter() - started


# --- the stub -----------------------------------------------------------------------------------

_STUB_BODY: Final = json.dumps(
    [
        {
            "id": f"https://example.org/id/{n:036}",
            "type": "Person",
            "label": "Rembrandt van Rijn",
            "context": "1606–1669",
            "source": "local",
            "record_id": None,
        }
        for n in range(20)
    ]
).encode()


def _serve_stub(ports: Any) -> None:
    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = f"HTTP/1.1 200 OK\r\ncontent-length: {len(_STUB_BODY)}\r\n\r\n".encode()
        try:
            while True:
                await reader.readuntil(b"\r\n\r\n")
                writer.write(head + _STUB_BODY)
        except (EOFError, ConnectionError):
            writer.close()

    async def forever() -> None:
        server = await asyncio.start_server(answer, "127.0.0.1", 0)
        ports.put(server.sockets[0].getsockname()[1])
        await server.serve_forever()

    asyncio.run(forever())


async def ceiling(clients: int, count: int = 10_000) -> float:
    """Requests a second this client sends to a server that answers at once."""
    context = multiprocessing.get_context("spawn")
    ports = context.Queue()
    stub = context.Process(target=_serve_stub, args=(ports,), daemon=True)
    stub.start()
    try:
        base = f"http://127.0.0.1:{await asyncio.to_thread(ports.get)}"
        _, seconds = await send([base], [Typed("stub", ())] * count, clients, {}, 30)
    finally:
        stub.terminate()
    return round(count / seconds, 1)


# --- figures ------------------------------------------------------------------------------------


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile (``q`` in 0..100); ``None`` for no values."""
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(1, math.ceil(q / 100 * len(ordered))) - 1], 1)


def stats(values: list[float]) -> dict[str, Any]:
    return {
        "n": len(values),
        "p50_ms": percentile(values, 50),
        "p95_ms": percentile(values, 95),
        "p99_ms": percentile(values, 99),
        "max_ms": round(max(values), 1) if values else None,
    }


def figures(replies: list[tuple[Typed, Reply]], seconds: float, words: str) -> dict[str, Any]:
    """One repetition. A failed request counts in ``failed`` and with the time it took."""
    failed = Counter(str(r.status or r.error) for _, r in replies if r.status != 200)
    found = {
        **stats([r.ms for _, r in replies]),
        "failed": dict(failed),
        "empty": sum(1 for _, r in replies if r.hits == 0),
        "per_s": round(len(replies) / seconds, 1),
    }
    if words == "1":
        lengths = sorted({len(t.q) for t, _ in replies})
        found["p95_by_length"] = {
            str(n): percentile([r.ms for t, r in replies if len(t.q) == n], 95) for n in lengths
        }
    return found


async def run(args: argparse.Namespace) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    dsn = re.sub(r"^postgresql\+asyncpg://", "postgresql://", args.database_url)
    labels, counts = await read_labels(dsn)
    headers = dict(header.split(":", 1) for header in args.header)
    results: dict[str, Any] = {}
    rows: list[dict[str, Any]] = []
    for clients in args.clients:
        count = args.queries * (3 if clients >= 100 else 1)
        repetitions = []
        for repetition in range(args.repetitions):
            rng = random.Random(f"{args.seed}-{args.words}-{clients}-{repetition}")
            typed = draw(
                labels,
                args.words,
                args.warmup + count,
                rng,
                low=args.min_length,
                high=args.max_length,
            )
            if args.all_classes:
                typed = [Typed(t.q, ()) for t in typed]
            await send(args.api, typed[: args.warmup], clients, headers, args.timeout)
            load = os.getloadavg()[0]
            replies, seconds = await send(
                args.api, typed[args.warmup :], clients, headers, args.timeout
            )
            found = figures(replies, seconds, args.words)
            found["load_average"] = [round(load, 1), round(os.getloadavg()[0], 1)]
            repetitions.append(found)
            rows.extend(
                {"clients": clients, "repetition": repetition, "q": t.q, **r._asdict()}
                for t, r in replies
            )
        results[str(clients)] = {
            "median_p95_ms": statistics.median(r["p95_ms"] for r in repetitions),
            "median_p50_ms": statistics.median(r["p50_ms"] for r in repetitions),
            "failed": sum(sum(r["failed"].values()) for r in repetitions),
            "repetitions": repetitions,
        }
    summary = {
        "label": args.label,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "processes": len(args.api),
        "words": args.words,
        "classes": "all" if args.all_classes else "in turn",
        "length": f"{args.min_length}-{args.max_length}" if args.words == "1" else None,
        "entity_labels_by_class": counts,
        "warmup": args.warmup,
        "client_ceiling_per_s": await ceiling(max(args.clients)),
        "clients": results,
    }
    return summary, rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", action="append", required=True, help="base URL; repeatable")
    parser.add_argument("--database-url", required=True, help="where labels are drawn from")
    parser.add_argument("--header", action="append", default=[], metavar="NAME:VALUE")
    parser.add_argument("--words", choices=WORDS, default="1")
    parser.add_argument("--all-classes", action="store_true", help="ask for every class")
    parser.add_argument(
        "--clients",
        type=lambda text: [int(n) for n in text.split(",")],
        default=[100],
        help="one number or several, comma-separated",
    )
    parser.add_argument("--queries", type=int, default=1000, help="three times as many from 100")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=100)
    parser.add_argument("--min-length", type=int, default=2)
    parser.add_argument("--max-length", type=int, default=6)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--seed", type=int, default=20261223)
    parser.add_argument("--label", default="", help="free text stored in the summary")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    summary, rows = asyncio.run(run(args))
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump({"summary": summary, "rows": rows}, handle, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
