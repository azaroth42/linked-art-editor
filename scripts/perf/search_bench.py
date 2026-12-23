"""Faceted search under load (Phase 2 Step 2.20): p50/p95 of ``GET /api/search``.

Sends ``--queries`` requests to ``GET /api/search`` of a running ``lae api`` from ``--clients``
concurrent clients (each takes the next query when its previous answer is complete) and measures
the time to the full answer at the client. Every answer carries the facet counts, so every
request is a text or filter match plus one count per facet (``lae.search.facets``).

The queries rotate through these shapes, built deterministically (``--seed``) from the data:

- ``word``: one word of a random record label (at least 3 characters; the last word is a prefix);
- ``two_words``: two consecutive words of one label, the second cut to a prefix of 3+ characters;
- ``word_class``: ``word`` plus ``class=`` the class of the record the word came from;
- ``word_facet``: ``word`` plus one ``facet.classified_as`` value;
- ``word_dates``: ``word`` plus a ``facet.date_from``/``facet.date_to`` century;
- ``class_facet``: no text, ``class=HumanMadeObject`` plus one ``facet.classified_as`` value
  (page 1 to 3);
- ``class_only``: no text, one ``class=`` (browsing a class: every facet counted over it; page
  1 to 20, so that a few hundred queries stay distinct).

Facet values are the 50 most frequent ``crm:P2_has_type`` objects of ``HumanMadeObject``
records, asked of QLever directly (not timed). Words come from ``entity_labels`` rows of record
classes. No query repeats, and QLever's cache is cleared first (with the access token). The api
answers signed-in callers (``LAE_DEV_USER``) without its anonymous 60-second cache, so every
request reaches QLever: the uncached cost. ``--warmup`` queries are sent first and not counted.

Local only: never in CI (it needs a loaded index).

    uv run --project backend python scripts/perf/search_bench.py \\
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

RECORD_CLASSES: Final = (
    "HumanMadeObject",
    "LinguisticObject",
    "Person",
    "Group",
    "Place",
    "VisualItem",
    "Set",
    "DigitalObject",
    "Activity",
    "Period",
    "Type",
)
BROWSE_CLASSES: Final = ("HumanMadeObject", "Person", "Place", "Set", "VisualItem", "Group")
SHAPES: Final = (
    "word",
    "two_words",
    "word_class",
    "word_facet",
    "word_dates",
    "class_facet",
    "class_only",
)
_WORD: Final = re.compile(r"[^\W_]+")
CRM: Final = "http://www.cidoc-crm.org/cidoc-crm/"
TYPE_VALUES_QUERY: Final = f"""
SELECT ?t (COUNT(?s) AS ?c) WHERE {{
  ?s <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{CRM}E22_Human-Made_Object> .
  ?s <{CRM}P2_has_type> ?t .
}} GROUP BY ?t ORDER BY DESC(?c) LIMIT 50
"""


def percentile(values: list[float], q: float) -> float | None:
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


async def read_labels(dsn: str) -> tuple[list[tuple[str, str]], int]:
    """``(label, class)`` of a deterministic sample of record labels; ``records`` rows."""
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch(
            """
            SELECT default_label, type FROM entity_labels
            WHERE type = ANY($1::text[]) AND default_label <> ''
            ORDER BY md5(uri) LIMIT 50000
            """,
            list(RECORD_CLASSES),
        )
        records = await conn.fetchval("SELECT count(*) FROM records")
    finally:
        await conn.close()
    return [(row[0], row[1]) for row in rows], records


async def type_values(qlever: httpx.AsyncClient, token: str | None) -> list[str]:
    headers = {"Accept": "application/sparql-results+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = await qlever.post(
        "/", data={"query": TYPE_VALUES_QUERY}, headers=headers, timeout=300.0
    )
    response.raise_for_status()
    return [b["t"]["value"] for b in response.json()["results"]["bindings"]]


def build_queries(
    labels: list[tuple[str, str]],
    facet_values: list[str],
    count: int,
    rng: random.Random,
) -> list[tuple[str, list[tuple[str, str]]]]:
    """``count`` distinct ``(shape, params)`` pairs, the shapes in rotation."""
    queries: list[tuple[str, list[tuple[str, str]]]] = []
    seen: set[tuple[tuple[str, str], ...]] = set()
    attempts = 0
    while len(queries) < count and attempts < count * 1000:
        attempts += 1
        shape = SHAPES[len(queries) % len(SHAPES)]
        label, klass = rng.choice(labels)
        words = [w for w in _WORD.findall(label) if len(w) >= 3]
        params: list[tuple[str, str]] = []
        if shape in ("word", "word_class", "word_facet", "word_dates"):
            if not words:
                continue
            params.append(("q", rng.choice(words)))
        if shape == "two_words":
            all_words = _WORD.findall(label)
            pairs = [(a, b) for a, b in zip(all_words, all_words[1:], strict=False) if len(b) >= 3]
            if not pairs:
                continue
            first, second = rng.choice(pairs)
            params.append(("q", f"{first} {second[: rng.randint(3, len(second))]}"))
        if shape == "word_class":
            params.append(("class", klass))
        if shape in ("word_facet", "class_facet"):
            if not facet_values:
                continue
            params.append(("facet.classified_as", rng.choice(facet_values)))
        if shape == "class_facet":
            params += [("class", "HumanMadeObject"), ("page", str(rng.randint(1, 3)))]
        if shape == "word_dates":
            start = rng.randrange(1000, 2000, 100)
            params += [("facet.date_from", str(start)), ("facet.date_to", str(start + 99))]
        if shape == "class_only":
            params += [("class", rng.choice(BROWSE_CLASSES)), ("page", str(rng.randint(1, 20)))]
        key = tuple(sorted(params))
        if key in seen:
            continue
        seen.add(key)
        queries.append((shape, params))
    if len(queries) < count:
        raise SystemExit(f"only {len(queries)} distinct queries")
    return queries


async def run_queries(
    api: httpx.AsyncClient,
    queries: list[tuple[str, list[tuple[str, str]]]],
    clients: int,
    origin: float,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    position = iter(enumerate(queries))

    async def client() -> None:
        for index, (shape, params) in position:
            started = time.perf_counter()
            status: int | None = None
            total: int | None = None
            code: str | None = None
            error: str | None = None
            try:
                response = await api.get("/api/search", params=params)
                status = response.status_code
                body = response.json()
                if status == 200:
                    total = body.get("total")
                else:
                    code = body.get("code")
            except (httpx.HTTPError, ValueError) as exc:
                error = f"{type(exc).__name__}: {exc}"[:200]
            rows.append(
                {
                    "i": index,
                    "shape": shape,
                    "params": params,
                    "start_s": round(started - origin, 4),
                    "ms": (time.perf_counter() - started) * 1000,
                    "status": status,
                    "code": code,
                    "total": total,
                    "error": error,
                }
            )

    await asyncio.gather(*(client() for _ in range(clients)))
    return rows


async def run(args: argparse.Namespace) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    dsn = re.sub(r"^postgresql\+asyncpg://", "postgresql://", args.database_url)
    labels, records = await read_labels(dsn)
    rng = random.Random(args.seed)
    limits = httpx.Limits(max_connections=args.clients, max_keepalive_connections=args.clients)
    async with (
        httpx.AsyncClient(base_url=args.api, limits=limits, timeout=180.0) as api,
        httpx.AsyncClient(base_url=args.qlever, timeout=60.0) as qlever,
    ):
        facet_values = await type_values(qlever, args.qlever_token)
        drawn = build_queries(labels, facet_values, args.queries + args.warmup, rng)
        warmup, queries = drawn[: args.warmup], drawn[args.warmup :]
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

    failed: dict[str, int] = {}
    for row in rows:
        if row["status"] != 200:
            key = row["code"] or str(row["status"] or (row["error"] or "").split(":")[0])
            failed[key] = failed.get(key, 0) + 1
    ok = [r for r in rows if r["status"] == 200]
    summary = {
        "label": args.label,
        "started_at_epoch": round(started_at, 3),
        "records": records,
        "clients": args.clients,
        "queries": len(queries),
        "warmup": len(warmup),
        "seed": args.seed,
        "facet_values": len(facet_values),
        "qlever_cache_cleared": bool(args.qlever_token) and not args.keep_cache,
        "wall_s": round(wall, 2),
        "throughput_per_s": round(len(rows) / wall, 2),
        "failed": failed,
        "empty_answers": sum(1 for r in ok if r["total"] == 0),
        "latency": stats([r["ms"] for r in ok]),
        # Failed requests at the time they took to fail: a lower bound of what the user waited.
        "latency_all_requests": stats([r["ms"] for r in rows]),
        "latency_by_shape": {
            shape: {
                **stats([r["ms"] for r in ok if r["shape"] == shape]),
                "failed": sum(1 for r in rows if r["shape"] == shape and r["status"] != 200),
                "median_total": statistics.median([r["total"] for r in ok if r["shape"] == shape])
                if any(r["shape"] == shape for r in ok)
                else None,
            }
            for shape in SHAPES
        },
    }
    return summary, rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", required=True)
    parser.add_argument("--qlever", required=True, help="QLever base URL (facet values, cache)")
    parser.add_argument("--qlever-token")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--clients", type=int, default=10)
    parser.add_argument("--queries", type=int, default=350)
    parser.add_argument("--warmup", type=int, default=7)
    parser.add_argument("--seed", type=int, default=20261223)
    parser.add_argument("--keep-cache", action="store_true", help="do not clear QLever's cache")
    parser.add_argument("--label", default="")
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
