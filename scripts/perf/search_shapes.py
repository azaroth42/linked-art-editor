"""Browsing without words, measured cold: "class only" and "class and facet" (Step 2.20).

``search_bench.py`` sends no search twice, and there are only a few hundred different searches of
these two shapes, so its later runs have none of them (``docs/perf/search-flattened.md`` §6).
Here they are measured on their own. Before **every** round ``--settle`` seconds pass (the api
keeps a count for 60 s) and QLever's cache is cleared, so nothing is remembered from before it.

- ``class_only``: the landing page (no class) and each of the ten classes, page 1: 11 different
  searches. With 100 clients they repeat within a round, as they do for real users: 300 are sent.
- ``class_facet``: a class and one of the 300 most frequent values of a reference facet. None
  repeats within a round (60, 300 and 600 searches for 1, 10 and 100 clients). Only searches that
  find something are used: each candidate's total is asked first, before the pause.

The page and the counts are sent together, by the client of ``search_bench.py``. Local only.

    uv run --project backend python scripts/perf/search_shapes.py \\
        --api http://127.0.0.1:9305 --qlever http://127.0.0.1:7305 \\
        --qlever-token "$LAE_QLEVER_ACCESS_TOKEN"

Prints a JSON summary; the figure of a shape is the **median** of the rounds' p95.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import statistics
import sys
import time
from typing import Any, Final

import httpx
from search_bench import BROWSE, Params, Search, clear_cache, figures, read_values, send, targets

SEARCHES: Final = {
    "class_only": {1: 11, 10: 11, 100: 300},
    "class_facet": {1: 60, 10: 300, 100: 600},
}
"""Searches of a round by shape and number of clients."""


VALUES: Final = 300
"""Values of each facet: of the 50 that ``search_bench.py`` uses, only 298 pairs with a class find
something at 10M records, and a round of 100 clients needs 600."""


def class_only(count: int, rng: random.Random) -> list[Search]:
    """The 11 searches in random order, again and again until there are ``count``."""
    different: list[Params] = [(), *((("class", name),) for name in BROWSE)]
    found: list[Search] = []
    while len(found) < count:
        rng.shuffle(different)
        found += [Search("class_only", params) for params in different]
    return found[:count]


async def class_facet(
    api: httpx.AsyncClient, values: dict[str, list[str]], count: int, rng: random.Random
) -> list[Search]:
    """``count`` different searches that find something."""
    every = [(k, name, value) for k in BROWSE for name, vs in values.items() for value in vs]
    rng.shuffle(every)
    found: list[Search] = []
    for klass, name, value in every:
        search = Search("class_facet", (("class", klass), (f"facet.{name}", value)))
        answer = await api.get(targets(search)[0])
        answer.raise_for_status()
        if answer.json()["total"]:
            found.append(search)
        if len(found) == count:
            return found
    raise SystemExit(f"only {len(found)} searches of a class and a facet find something")


async def run(args: argparse.Namespace) -> dict[str, Any]:
    rng = random.Random(args.seed)
    results: dict[str, Any] = {}
    async with (
        httpx.AsyncClient(base_url=args.qlever, timeout=60, trust_env=False) as qlever,
        httpx.AsyncClient(base_url=args.api, timeout=60, trust_env=False) as api,
    ):
        values = await read_values(qlever, VALUES)
        for clients in args.clients:
            for shape, sizes in SEARCHES.items():
                count = sizes.get(clients, 11 if shape == "class_only" else 300)
                rounds = []
                for _ in range(args.repetitions):
                    if shape == "class_only":
                        searches = class_only(count, rng)
                    else:
                        searches = await class_facet(api, values, count, rng)
                    await asyncio.sleep(args.settle)
                    if not await clear_cache(qlever, args.qlever_token):
                        raise SystemExit("QLever's cache could not be cleared (--qlever-token)")
                    load = os.getloadavg()[0]
                    answered, seconds = await send(
                        [args.api], iter(searches), clients, args.timeout
                    )
                    found = figures(answered, seconds)
                    del found["p95_by_shape"]
                    found["load_average"] = [round(load, 1), round(os.getloadavg()[0], 1)]
                    rounds.append(found)
                results[f"{clients} {shape}"] = {
                    **{
                        f"median_{q}_{name}": statistics.median(r[name][f"{q}_ms"] for r in rounds)
                        for name in ("page", "counts")
                        for q in ("p50", "p95", "max")
                    },
                    "failed": sum(sum(r["failed"].values()) for r in rounds),
                    "missing": sum(sum(r["missing"].values()) for r in rounds),
                    "rounds": rounds,
                }
                print(f"{clients} {shape}: done", file=sys.stderr, flush=True)
    return {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "seed": args.seed, "results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", required=True)
    parser.add_argument("--qlever", required=True, help="QLever base URL (facet values, cache)")
    parser.add_argument("--qlever-token", required=True)
    parser.add_argument(
        "--clients", type=lambda text: [int(n) for n in text.split(",")], default=[1, 10, 100]
    )
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--settle", type=float, default=61.0, help="seconds before a round")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--seed", type=int, default=20261224)
    args = parser.parse_args(argv)
    print(json.dumps(asyncio.run(run(args)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
