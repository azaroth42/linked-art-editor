"""Autocomplete under concurrent load (Phase 2 Step 2.20): p50/p95 at ``--clients`` clients.

Sends ``--queries`` requests ``GET /api/search/autocomplete?q=<prefix>&types=<classes>`` to a
running ``lae api`` from ``--clients`` concurrent clients (default 100 clients, 1,000 queries:
the guide's gate). Each client takes the next query as soon as its previous answer is complete,
so up to ``--clients`` requests are in flight at once. The latency of a request is the time to
its full answer at the client, including any time it waited for a connection or for the server.

Prefixes are drawn as in ``scripts/load/autocomplete_latency.py`` (Step 1.22): a deterministic
random ``entity_labels`` row (``--seed``) of the requested classes, a random word of its label,
the first ``n`` characters, with ``n`` uniform in ``--min-length``..``--max-length`` (default
2..6, the "mix" set). The ``types`` rotate through ``Person,Group``, ``Place`` and ``Type``, as
the UI profiles ask. Every prefix is distinct, and QLever's cache is cleared before the run (with
the access token), so repeats do not flatter the numbers. ``--warmup`` other prefixes are sent
first, at the same concurrency, and not counted.

The api needs a ``LAE_DEV_USER`` (autocomplete requires a signed-in caller). Local only: never in
CI (it needs a loaded index).

    uv run --project backend python scripts/perf/autocomplete_bench.py \\
        --api http://127.0.0.1:9056 --qlever http://127.0.0.1:7056 \\
        --qlever-token "$LAE_QLEVER_ACCESS_TOKEN" --database-url "$LAE_DATABASE_URL"

Prints a JSON summary; ``--out`` also keeps every request.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import statistics
import sys
import time
from typing import Any, Final

import asyncpg
import httpx

CLASS_GROUPS: Final = (("Person", "Group"), ("Place",), ("Type",))
_WORD: Final = re.compile(r"[^\W_]+")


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
        "mean_ms": round(statistics.fmean(values), 1) if values else None,
    }


async def read_words(dsn: str) -> tuple[dict[tuple[str, ...], list[str]], dict[str, int], int]:
    """Label words per class group, ``entity_labels`` rows per class group, ``records`` rows."""
    conn = await asyncpg.connect(dsn)
    try:
        words: dict[tuple[str, ...], list[str]] = {}
        counts: dict[str, int] = {}
        for classes in CLASS_GROUPS:
            rows = await conn.fetch(
                """
                SELECT default_label FROM entity_labels
                WHERE type = ANY($1::text[]) AND default_label <> ''
                ORDER BY md5(uri) LIMIT 20000
                """,
                list(classes),
            )
            words[classes] = [w for row in rows for w in _WORD.findall(row[0])]
            counts["+".join(classes)] = await conn.fetchval(
                "SELECT count(*) FROM entity_labels WHERE type = ANY($1::text[])", list(classes)
            )
        records = await conn.fetchval("SELECT count(*) FROM records")
    finally:
        await conn.close()
    return words, counts, records


def draw_prefixes(
    words: dict[tuple[str, ...], list[str]], low: int, high: int, count: int, rng: random.Random
) -> list[tuple[str, tuple[str, ...]]]:
    """``count`` distinct ``(prefix, classes)`` pairs with prefix lengths in ``low..high``."""
    chosen: list[tuple[str, tuple[str, ...]]] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()
    attempts = 0
    while len(chosen) < count and attempts < count * 1000:
        attempts += 1
        classes = CLASS_GROUPS[len(chosen) % len(CLASS_GROUPS)]
        if not words[classes]:
            raise SystemExit(f"no labels of {classes} in entity_labels")
        word = rng.choice(words[classes])
        if len(word) < low:
            continue
        prefix = word[: min(rng.randint(low, high), len(word))]
        key = (prefix.lower(), classes)
        if key in seen:
            continue
        seen.add(key)
        chosen.append((prefix, classes))
    if len(chosen) < count:
        raise SystemExit(f"only {len(chosen)} distinct prefixes of {low}..{high} characters")
    return chosen


async def run_queries(
    api: httpx.AsyncClient, queries: list[tuple[str, tuple[str, ...]]], clients: int, origin: float
) -> list[dict[str, Any]]:
    """Send ``queries`` from ``clients`` concurrent clients; one row per request."""
    rows: list[dict[str, Any]] = []
    position = iter(enumerate(queries))

    async def client() -> None:
        for index, (prefix, classes) in position:
            started = time.perf_counter()
            status: int | None = None
            hits: int | None = None
            error: str | None = None
            try:
                response = await api.get(
                    "/api/search/autocomplete", params={"q": prefix, "types": ",".join(classes)}
                )
                status = response.status_code
                if status == 200:
                    hits = len(response.json())
            except httpx.HTTPError as exc:
                error = f"{type(exc).__name__}: {exc}"[:200]
            rows.append(
                {
                    "i": index,
                    "q": prefix,
                    "types": "+".join(classes),
                    "length": len(prefix),
                    "start_s": round(started - origin, 4),
                    "ms": (time.perf_counter() - started) * 1000,
                    "status": status,
                    "hits": hits,
                    "error": error,
                }
            )

    await asyncio.gather(*(client() for _ in range(clients)))
    return rows


async def run(args: argparse.Namespace) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    dsn = re.sub(r"^postgresql\+asyncpg://", "postgresql://", args.database_url)
    words, counts, records = await read_words(dsn)
    rng = random.Random(args.seed)
    drawn = draw_prefixes(words, args.min_length, args.max_length, args.queries + args.warmup, rng)
    warmup, queries = drawn[: args.warmup], drawn[args.warmup :]

    limits = httpx.Limits(max_connections=args.clients, max_keepalive_connections=args.clients)
    async with (
        httpx.AsyncClient(base_url=args.api, limits=limits, timeout=120.0) as api,
        httpx.AsyncClient(base_url=args.qlever, timeout=60.0) as qlever,
    ):
        if args.qlever_token and not args.keep_cache:
            await qlever.get(
                "/",
                params={"cmd": "clear-cache"},
                headers={"Authorization": f"Bearer {args.qlever_token}"},
            )
        await run_queries(api, warmup, args.clients, time.perf_counter())
        origin = time.perf_counter()
        started_at = time.time()
        rows = await run_queries(api, queries, args.clients, origin)
        wall = time.perf_counter() - origin

    ok = [row["ms"] for row in rows if row["status"] == 200]
    failed: dict[str, int] = {}
    for row in rows:
        if row["status"] != 200:
            key = str(row["status"]) if row["status"] is not None else row["error"].split(":")[0]
            failed[key] = failed.get(key, 0) + 1
    by_types = {
        "+".join(c): stats(
            [r["ms"] for r in rows if r["status"] == 200 and r["types"] == "+".join(c)]
        )
        for c in CLASS_GROUPS
    }
    by_length = {
        str(n): stats([r["ms"] for r in rows if r["status"] == 200 and r["length"] == n])
        for n in range(args.min_length, args.max_length + 1)
    }
    summary = {
        "label": args.label,
        "started_at_epoch": round(started_at, 3),
        "records": records,
        "entity_labels_by_class": counts,
        "clients": args.clients,
        "queries": len(queries),
        "warmup": len(warmup),
        "prefix_length": f"{args.min_length}-{args.max_length}",
        "seed": args.seed,
        "qlever_cache_cleared": bool(args.qlever_token) and not args.keep_cache,
        "wall_s": round(wall, 2),
        "throughput_per_s": round(len(rows) / wall, 1),
        "failed": failed,
        "empty_answers": sum(1 for r in rows if r["hits"] == 0),
        "latency": stats(ok),
        # Failed requests at the time they took to fail: a lower bound of what the user waited.
        "latency_all_requests": stats([r["ms"] for r in rows]),
        "latency_by_types": by_types,
        "latency_by_length": by_length,
    }
    return summary, rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", required=True)
    parser.add_argument("--qlever", required=True, help="QLever base URL (cache clearing)")
    parser.add_argument("--qlever-token")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--clients", type=int, default=100)
    parser.add_argument("--queries", type=int, default=1000)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--min-length", type=int, default=2)
    parser.add_argument("--max-length", type=int, default=6)
    parser.add_argument("--seed", type=int, default=20261223)
    parser.add_argument("--keep-cache", action="store_true", help="do not clear QLever's cache")
    parser.add_argument("--label", default="", help="free text stored in the summary")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    summary, rows = asyncio.run(run(args))
    print(json.dumps(summary, indent=2))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump({"summary": summary, "rows": rows}, handle)
    return 0


if __name__ == "__main__":
    sys.exit(main())
