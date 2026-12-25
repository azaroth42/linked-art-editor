"""Faceted search under load: p50/p95 of the page and of the counts (contract 2.20d §8.2).

Each search is sent as the search page sends it: ``GET /api/search`` (one page and the total) and
``GET /api/search/facets`` (the counts) **at the same time**, on two connections of one client.
Each of ``--clients`` clients takes the next search once both answers are complete. The time of
each request, to its full answer at the client, is reported on its own: the page shows the
results without waiting for the counts.

**The searches** rotate through ``SHAPES``, built from the data (``--seed``): words come from the
labels of a sample of local ``entity_labels``, so a word is as likely as it is frequent; facet
values are the 50 most frequent classifications, materials, agents and languages, asked of QLever
(not timed). Every tenth search asks for a page between 1 and 500. No search is sent twice, in
no repetition either.

**Nothing is remembered from before a run**: ``--settle`` seconds pass first (the api keeps a
count for 60 s), and QLever's cache is cleared (``--qlever-token``). The api answers signed-in
callers (``LAE_DEV_USER``) without its cache of pages.

``--repetitions`` runs with other searches each; the result of a number of clients is the
**median** of their p95. Several api processes: repeat ``--api``; the clients are spread evenly.
``--processes`` uses only the first of them.

The client is the one of ``autocomplete_bench.py``. Local only: never in CI.

    uv run --project backend python scripts/perf/search_bench.py \\
        --api http://127.0.0.1:9305 --qlever http://127.0.0.1:7305 \\
        --qlever-token "$LAE_QLEVER_ACCESS_TOKEN" --database-url "$LAE_DATABASE_URL" \\
        --clients 1,10,100

Prints a JSON summary; ``--out`` also keeps every request.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import statistics
import sys
import time
from collections import Counter
from collections.abc import Iterator
from typing import Any, Final, NamedTuple
from urllib.parse import urlencode

import asyncpg
import httpx
from autocomplete_bench import Client, ceiling, stats

from lae.rdf.search_form import REFERENCE_FACETS, SEARCH_NS

Params = tuple[tuple[str, str], ...]

SHAPES: Final = (
    "landing",
    "class_only",
    "class_facet",
    "word",
    "common",
    "two_words",
    "three_words",
    "word_class",
    "word_facet",
    "word_dates",
    "several_types",
    "several_classes",
    "dates_only",
    "images",
)
"""The shapes of the spike (``spike/make_inputs.py``), and the last four."""
BROWSE: Final = (
    "LinguisticObject",
    "HumanMadeObject",
    "Person",
    "DigitalObject",
    "Group",
    "Place",
    "Type",
    "Set",
    "VisualItem",
    "Activity",
)
COUNTS: Final = {1: 500, 10: 2000, 100: 3000}
"""Searches of a run by its number of clients (another number: 200 a client, at most 3,000)."""
IDLE_S: Final = 4.0
"""The api closes a connection that was idle for 5 s: a client opens a new one before that."""
_WORD: Final = re.compile(r"[^\W_]+")


class Search(NamedTuple):
    shape: str
    params: Params


class Reply(NamedTuple):
    ms: float
    status: int | None
    code: str | None
    total: int | None
    missing: tuple[str, ...]


# --- what is searched for -----------------------------------------------------------------------


async def read_labels(dsn: str) -> list[tuple[str, str]]:
    """``(label, class)`` of a sample of the records."""
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch(
            "SELECT uri, default_label, type FROM entity_labels TABLESAMPLE SYSTEM (3) "
            "REPEATABLE (305) WHERE source = 'local' AND default_label <> '' "
            "AND default_label <> uri AND type = ANY($1::text[])",
            list(BROWSE),
        )
    finally:
        await conn.close()
    return [(row[1], row[2]) for row in sorted(rows, key=lambda row: row[0])]


async def read_values(qlever: httpx.AsyncClient, most: int = 50) -> dict[str, list[str]]:
    """The ``most`` most frequent values of each reference facet."""
    found = {}
    for name in REFERENCE_FACETS:
        query = (
            f"SELECT ?v (COUNT(?s) AS ?n) WHERE {{ ?s <{SEARCH_NS}{name}> ?v }} "
            f"GROUP BY ?v ORDER BY DESC(?n) ?v LIMIT {most}"
        )
        headers = {"Accept": "application/sparql-results+json"}
        response = await qlever.post("/", data={"query": query}, headers=headers, timeout=300)
        response.raise_for_status()
        found[name] = [row["v"]["value"] for row in response.json()["results"]["bindings"]]
    return found


class Drawer:
    """Draws searches, none twice."""

    def __init__(
        self, labels: list[tuple[str, str]], values: dict[str, list[str]], seed: int
    ) -> None:
        self.labels, self.values = labels, values
        self.rng = random.Random(seed)
        self.seen: set[Params] = set()
        frequency = Counter(w.lower() for label, _ in labels for w in set(_WORD.findall(label)))
        self.common = [w for w, _ in frequency.most_common(80) if len(w) >= 2][:60]

    def _one(self, shape: str) -> list[tuple[str, str]] | None:
        rng = self.rng
        label, klass = rng.choice(self.labels)
        every = _WORD.findall(label)
        words = [word for word in every if len(word) >= 3]
        types = self.values["classified_as"]
        if shape == "landing":
            return [("page", str(rng.randint(1, 20)))]
        if shape == "class_only":
            return [("class", rng.choice(BROWSE)), ("page", str(rng.randint(1, 20)))]
        if shape == "class_facet":
            name = rng.choice(list(self.values))
            value = rng.choice(self.values[name])
            return [("class", rng.choice(BROWSE[:2])), (f"facet.{name}", value)]
        if shape == "common":
            chosen = [rng.choice(self.common)]
            if rng.random() < 0.5:
                chosen.append(rng.choice(self.common))
            return [("q", " ".join(chosen))]
        if shape in ("two_words", "three_words"):
            size = 2 if shape == "two_words" else 3
            if len(every) < size:
                return None
            start = rng.randrange(len(every) - size + 1)
            several = every[start : start + size]
            if len(several[-1]) < 3:
                return None
            several[-1] = several[-1][: rng.randint(3, len(several[-1]))]
            return [("q", " ".join(several))]
        if shape == "several_types":
            found = [("facet.classified_as", v) for v in rng.sample(types, rng.randint(2, 5))]
            return [*found, ("class", "HumanMadeObject")] if rng.random() < 0.5 else found
        if shape in ("dates_only", "word_dates"):
            start = rng.randrange(-500, 2000, 50 if shape == "dates_only" else 100)
            dates = [("facet.date_from", str(start)), ("facet.date_to", str(start + 99))]
            if shape == "dates_only":
                kept = rng.choice((dates, dates, dates[:1], dates[1:]))
                return [*kept, ("class", rng.choice(BROWSE))] if rng.random() < 0.7 else kept
        if shape == "several_classes":
            chosen_classes = [("class", k) for k in rng.sample(BROWSE, rng.randint(2, 4))]
            if rng.random() < 0.5 or not words:
                return chosen_classes
            return [*chosen_classes, ("q", rng.choice(words))]
        if not words:
            return None
        word = ("q", rng.choice(words))
        if shape == "word":
            return [word]
        if shape == "word_class":
            return [word, ("class", klass)]
        if shape == "word_facet":
            return [word, ("facet.classified_as", rng.choice(types))]
        if shape == "word_dates":
            return [word, *dates]
        assert shape == "images", shape
        image = ("facet.has_iiif", "true")
        return [image, word] if rng.random() < 0.7 else [image, ("class", rng.choice(BROWSE))]

    def draw(self, count: int) -> list[Search]:
        """``count`` more searches, the shapes in turn; one that has no new search left is
        skipped."""
        found: list[Search] = []
        turn = 0
        while len(found) < count:
            shape = SHAPES[turn % len(SHAPES)]
            turn += 1
            if turn > count * 100:
                raise SystemExit(f"only {len(found)} distinct searches of {count}")
            for _ in range(200):
                params = self._one(shape)
                if params is None:
                    continue
                if len(found) % 10 == 9:
                    params = [p for p in params if p[0] != "page"]
                    params.append(("page", str(self.rng.randint(1, 500))))
                key = tuple(sorted((name, value.lower()) for name, value in params))
                if key not in self.seen:
                    self.seen.add(key)
                    found.append(Search(shape, tuple(params)))
                    break
        return found


# --- sending ------------------------------------------------------------------------------------


async def ask(client: Client, target: str, limit_s: float) -> Reply:
    started = time.perf_counter()
    status: int | None = None
    code: str | None = None
    total: int | None = None
    missing: tuple[str, ...] = ()
    try:
        async with asyncio.timeout(limit_s):
            status, body = await client.get(target)
        ms = (time.perf_counter() - started) * 1000
        answer = json.loads(body)
        if status == 200:
            total, missing = answer.get("total"), tuple(answer.get("missing", ()))
        else:
            code = answer.get("code")
    except (OSError, EOFError, ValueError, TimeoutError) as error:
        ms = (time.perf_counter() - started) * 1000
        code = type(error).__name__
        client.close()
    return Reply(ms, status, code, total, missing)


def targets(search: Search) -> tuple[str, str]:
    """The page's two requests."""
    counted = [p for p in search.params if p[0] != "page"]
    return f"/api/search?{urlencode(search.params)}", f"/api/search/facets?{urlencode(counted)}"


Answered = tuple[Search, Reply, Reply]


async def send(
    apis: list[str],
    searches: Iterator[Search],
    clients: int,
    limit_s: float,
    seconds: float | None = None,
) -> tuple[list[Answered], float]:
    """The replies to ``searches`` from ``clients`` clients, and the seconds it took; with
    ``seconds`` none is sent after that time."""
    answered: list[Answered] = []

    async def run(base: str) -> None:
        pair = (Client(base, {}), Client(base, {}))
        last = [time.perf_counter()] * 2

        async def one(n: int, target: str) -> Reply:
            if time.perf_counter() - last[n] > IDLE_S:
                pair[n].close()
            reply = await ask(pair[n], target, limit_s)
            last[n] = time.perf_counter()
            return reply

        for search in searches:
            if seconds is not None and time.perf_counter() - started > seconds:
                break
            page, counts = targets(search)
            answered.append((search, *await asyncio.gather(one(0, page), one(1, counts))))
        for client in pair:
            client.close()

    started = time.perf_counter()
    await asyncio.gather(*(run(apis[n % len(apis)]) for n in range(clients)))
    return answered, time.perf_counter() - started


# --- figures ------------------------------------------------------------------------------------


def figures(answered: list[Answered], seconds: float) -> dict[str, Any]:
    """One repetition. A failed request counts with the time it took."""
    failed: Counter[str] = Counter()
    missing: Counter[str] = Counter()
    for _, page, counts in answered:
        for name, reply in (("page", page), ("counts", counts)):
            if reply.status != 200:
                failed[f"{name} {reply.code or reply.status}"] += 1
        missing.update(counts.missing)
    return {
        "page": stats([page.ms for _, page, _ in answered]),
        "counts": stats([counts.ms for _, _, counts in answered]),
        "failed": dict(failed),
        "missing": dict(missing),
        "empty": sum(1 for _, page, _ in answered if page.total == 0),
        "searches_per_s": round(len(answered) / seconds, 1),
        "p95_by_shape": {
            shape: {
                "n": len(pages := [p.ms for s, p, _ in answered if s.shape == shape]),
                "page": stats(pages)["p95_ms"],
                "counts": stats([c.ms for s, _, c in answered if s.shape == shape])["p95_ms"],
            }
            for shape in SHAPES
        },
    }


async def clear_cache(qlever: httpx.AsyncClient, token: str | None) -> bool:
    if not token:
        return False
    headers = {"Authorization": f"Bearer {token}"}
    response = await qlever.get("/", params={"cmd": "clear-cache"}, headers=headers)
    return response.status_code == 200


async def run(args: argparse.Namespace) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    apis = args.api[: args.processes] if args.processes else args.api
    dsn = re.sub(r"^postgresql\+asyncpg://", "postgresql://", args.database_url)
    labels = await read_labels(dsn)
    results: dict[str, Any] = {}
    rows: list[dict[str, Any]] = []
    cleared = True
    async with httpx.AsyncClient(base_url=args.qlever, timeout=60, trust_env=False) as qlever:
        drawer = Drawer(labels, await read_values(qlever), args.seed)
        for clients in args.clients:
            count = args.searches or COUNTS.get(clients, min(3000, 200 * clients))
            repetitions = []
            for repetition in range(args.repetitions):
                warmup, searches = drawer.draw(args.warmup), drawer.draw(count)
                await send(apis, iter(warmup), min(clients, 10), args.timeout)
                await asyncio.sleep(args.settle)
                cleared &= await clear_cache(qlever, args.qlever_token)
                load = os.getloadavg()[0]
                answered, seconds = await send(
                    apis, iter(searches), clients, args.timeout, args.seconds
                )
                found = figures(answered, seconds)
                found["load_average"] = [round(load, 1), round(os.getloadavg()[0], 1)]
                repetitions.append(found)
                rows.extend(
                    {
                        "clients": clients,
                        "repetition": repetition,
                        "shape": search.shape,
                        "params": search.params,
                        "page": page._asdict(),
                        "counts": counts._asdict(),
                    }
                    for search, page, counts in answered
                )
            results[str(clients)] = {
                **{
                    f"median_{q}_{name}": statistics.median(r[name][f"{q}_ms"] for r in repetitions)
                    for name in ("page", "counts")
                    for q in ("p50", "p95")
                },
                "failed": sum(sum(r["failed"].values()) for r in repetitions),
                "missing": sum(sum(r["missing"].values()) for r in repetitions),
                "repetitions": repetitions,
            }
    summary = {
        "label": args.label,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "processes": len(apis),
        "seed": args.seed,
        "labels_sampled": len(labels),
        "qlever_cache_cleared": cleared,
        "client_ceiling_per_s": await ceiling(2 * max(args.clients)),
        "clients": results,
    }
    return summary, rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", action="append", required=True, help="base URL; repeatable")
    parser.add_argument("--processes", type=int, help="use only the first of the --api")
    parser.add_argument("--qlever", required=True, help="QLever base URL (facet values, cache)")
    parser.add_argument("--qlever-token")
    parser.add_argument("--database-url", required=True, help="where labels are drawn from")
    parser.add_argument(
        "--clients",
        type=lambda text: [int(n) for n in text.split(",")],
        default=[10],
        help="one number or several, comma-separated",
    )
    parser.add_argument("--searches", type=int, help="of each run (default by --clients)")
    parser.add_argument(
        "--seconds", type=float, help="end a run after this time (give enough --searches)"
    )
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=30, help="other searches sent before a run")
    parser.add_argument("--settle", type=float, default=61.0, help="seconds before a run")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--seed", type=int, default=20261224)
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
