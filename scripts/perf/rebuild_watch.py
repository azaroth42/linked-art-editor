"""Public responses during a blue/green rebuild (Phase 2 Step 2.20): every non-200, timed.

Keeps public requests going against a running ``lae api`` while ``lae qlever rebuild`` runs, and
records the status and latency of each one, with the rebuild's phase and the active index's
generation at that moment (``sync_state.qlever_rebuild`` and ``qlever_active``, read from
Postgres every second). Stops when ``--stop-file`` exists or after ``--duration`` seconds.

Request kinds, each in its own loop of ``--clients`` clients (a client sends its next request
``--interval`` seconds after its previous answer):

- ``id``: ``GET /id/{uuid}`` (JSON-LD) of a random published record (Postgres);
- ``search``: ``GET /api/search?q=<word>`` (QLever, the active index);
- ``autocomplete``: ``GET /api/search/autocomplete?q=<prefix>`` (PostgreSQL only since issue #304);

With ``--narrow`` the searches are two consecutive words of one label (the second cut to a
prefix of 3+ characters) and the autocomplete prefixes have 4+ characters: queries the index
answers quickly, so that a failure is the rebuild's and not an overloaded index's (Step 2.20
found that broad single-word searches already time out at 3M records without a rebuild).
Check a load with a run before the rebuild: it must have no non-200 either.
- ``sparql``: ``GET /sparql`` with a one-row ``SELECT``, at most one request every
  ``--sparql-interval`` seconds (the public proxy is rate limited per address, 60 a minute by
  default; a 429 would be the limiter, not the rebuild).

The api needs a ``LAE_DEV_USER`` for ``autocomplete``. Local only: never in CI.

    uv run --project backend python scripts/perf/rebuild_watch.py --api http://127.0.0.1:9056 \\
        --database-url "$LAE_DATABASE_URL" --stop-file /tmp/lae-i56/stop-watch --out watch.json

Prints a JSON summary; ``--out`` also keeps every request and every state sample.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import random
import re
import sys
import time
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

import asyncpg
import httpx

_WORD: Final = re.compile(r"[^\W_]+")
SPARQL_QUERY: Final = (
    "SELECT ?s WHERE { ?s a <http://www.cidoc-crm.org/cidoc-crm/E21_Person> } LIMIT 1"
)


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(1, math.ceil(q / 100 * len(ordered))) - 1], 1)


async def read_inputs(conn: asyncpg.Connection) -> tuple[list[str], list[str], list[str]]:
    """Paths of published records' ``/id/`` URIs, label words of 3+ characters, label phrases
    (two consecutive words, the second cut to 3+ characters)."""
    uris = await conn.fetch(
        "SELECT uri FROM records WHERE status = 'active' AND version >= 1 "
        "ORDER BY md5(id::text) LIMIT 5000"
    )
    labels = await conn.fetch(
        "SELECT default_label FROM entity_labels WHERE default_label <> '' "
        "ORDER BY md5(uri) LIMIT 5000"
    )
    paths = [urlsplit(row[0]).path for row in uris]
    words = [w for row in labels for w in _WORD.findall(row[0]) if len(w) >= 3]
    phrases = []
    for row in labels:
        found = _WORD.findall(row[0])
        phrases += [f"{a} {b[:3]}" for a, b in zip(found, found[1:], strict=False) if len(b) >= 3]
    return paths, words, phrases


async def sample_state(
    conn: asyncpg.Connection, state: dict[str, Any], samples: list[dict[str, Any]], origin: float
) -> None:
    while True:
        with contextlib.suppress(Exception):
            rows = await conn.fetch(
                "SELECT key, value FROM sync_state "
                "WHERE key IN ('qlever_active', 'qlever_rebuild', 'qlever_index_watermark')"
            )
            values = {
                row[0]: json.loads(row[1]) if isinstance(row[1], str) else row[1] for row in rows
            }
            active = values.get("qlever_active") or {}
            rebuild = values.get("qlever_rebuild") or {}
            state["generation"] = active.get("generation", 0)
            state["phase"] = rebuild.get("phase")
            samples.append(
                {
                    "t": round(time.monotonic() - origin, 2),
                    "generation": state["generation"],
                    "phase": state["phase"],
                    "port": active.get("port"),
                    "watermark": values.get("qlever_index_watermark"),
                }
            )
        await asyncio.sleep(1.0)


async def run(args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any]]:
    dsn = re.sub(r"^postgresql\+asyncpg://", "postgresql://", args.database_url)
    conn = await asyncpg.connect(dsn)
    paths, words, phrases = await read_inputs(conn)
    long_words = [w for w in words if len(w) >= 4]
    rng = random.Random(args.seed)
    state: dict[str, Any] = {"generation": None, "phase": None}
    samples: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    origin = time.monotonic()
    stop = asyncio.Event()

    def request_for(kind: str) -> tuple[str, dict[str, str], dict[str, str]]:
        if kind == "id":
            return rng.choice(paths), {}, {"Accept": "application/ld+json"}
        if kind == "search":
            return "/api/search", {"q": rng.choice(phrases if args.narrow else words)}, {}
        if kind == "autocomplete":
            word = rng.choice(long_words if args.narrow else words)
            low = 4 if args.narrow else 2
            return "/api/search/autocomplete", {"q": word[: rng.randint(low, len(word))]}, {}
        return "/sparql", {"query": SPARQL_QUERY}, {"Accept": "application/sparql-results+json"}

    async def loop(api: httpx.AsyncClient, kind: str, interval: float) -> None:
        while not stop.is_set():
            path, params, headers = request_for(kind)
            started = time.monotonic()
            row: dict[str, Any] = {
                "kind": kind,
                "t": round(started - origin, 3),
                "generation": state["generation"],
                "phase": state["phase"],
                "status": None,
                "code": None,
                "error": None,
            }
            try:
                response = await api.get(path, params=params, headers=headers)
                row["status"] = response.status_code
                if response.status_code != 200:
                    with contextlib.suppress(ValueError):
                        row["code"] = response.json().get("code")
            except httpx.HTTPError as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"[:200]
            row["ms"] = round((time.monotonic() - started) * 1000, 1)
            rows.append(row)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), interval)

    async def watch_stop() -> None:
        while time.monotonic() - origin < args.duration:
            if args.stop_file and await asyncio.to_thread(Path(args.stop_file).exists):
                break
            await asyncio.sleep(1.0)
        stop.set()

    sampler = asyncio.create_task(sample_state(conn, state, samples, origin))
    await asyncio.sleep(1.5)  # a first state sample before any request
    async with httpx.AsyncClient(base_url=args.api, timeout=120.0) as api:
        loops = [
            loop(api, kind, args.interval)
            for kind in ("id", "search", "autocomplete")
            for _ in range(args.clients)
        ]
        loops.append(loop(api, "sparql", args.sparql_interval))
        await asyncio.gather(watch_stop(), *loops)
    sampler.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await sampler
    await conn.close()

    swaps = [
        {"t": b["t"], "from": a["generation"], "to": b["generation"], "port": b["port"]}
        for a, b in zip(samples, samples[1:], strict=False)
        if a["generation"] != b["generation"]
    ]
    phases: dict[str, float] = {}
    for sample in samples:
        phases.setdefault(str(sample["phase"]), sample["t"])
    not_ok = [row for row in rows if row["status"] != 200]
    by_kind: dict[str, Any] = {}
    for kind in ("id", "search", "autocomplete", "sparql"):
        mine = [row for row in rows if row["kind"] == kind]
        ok = [row["ms"] for row in mine if row["status"] == 200]
        by_phase: dict[str, Any] = {}
        for phase in dict.fromkeys(str(row["phase"]) for row in mine):
            times = [r["ms"] for r in mine if str(r["phase"]) == phase and r["status"] == 200]
            by_phase[phase] = {
                "n": sum(1 for r in mine if str(r["phase"]) == phase),
                "p50_ms": percentile(times, 50),
                "p95_ms": percentile(times, 95),
            }
        by_kind[kind] = {
            "requests": len(mine),
            "non_200": sum(1 for row in mine if row["status"] != 200),
            "p50_ms": percentile(ok, 50),
            "p95_ms": percentile(ok, 95),
            "max_ms": max(ok) if ok else None,
            "by_rebuild_phase": by_phase,
        }
    summary = {
        "narrow": args.narrow,
        "duration_s": round(time.monotonic() - origin, 1),
        "requests": len(rows),
        "non_200": len(not_ok),
        "non_200_by_kind_and_status": {
            f"{row['kind']} {row['status']} {row['code'] or row['error'] or ''}".strip(): sum(
                1
                for other in not_ok
                if (other["kind"], other["status"], other["code"], other["error"])
                == (row["kind"], row["status"], row["code"], row["error"])
            )
            for row in not_ok
        },
        "first_non_200": not_ok[:20],
        "swaps": swaps,
        "first_seen_phase_s": phases,
        "by_kind": by_kind,
    }
    return summary, {"rows": rows, "state_samples": samples}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", required=True)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--clients", type=int, default=2, help="clients per request kind")
    parser.add_argument("--interval", type=float, default=0.25, help="seconds between requests")
    parser.add_argument("--sparql-interval", type=float, default=2.0)
    parser.add_argument("--duration", type=float, default=4 * 3600)
    parser.add_argument("--stop-file")
    parser.add_argument("--seed", type=int, default=20261223)
    parser.add_argument("--narrow", action="store_true", help="only fast queries (see above)")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    summary, detail = asyncio.run(run(args))
    print(json.dumps(summary, indent=2))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump({"summary": summary, **detail}, handle)
    return 0 if summary["non_200"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
