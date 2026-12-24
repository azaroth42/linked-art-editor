"""The cost a changed name adds to a publish: p50/p95 of ``write_entity`` (issue #304).

For ``--count`` random indexed entities: one name is added and the transaction committed, then the
old names are written back and committed. Each of the two writes replaces every name and word row
of the entity, as a publish that changes a name does. Reported: the time of ``write_entity`` alone,
and with its commit. The data are the same afterwards. Local only, on a database of your own.

    uv run --project backend python scripts/perf/autocomplete_write.py \\
        --database-url "$LAE_DATABASE_URL"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

import asyncpg
from autocomplete_bench import stats

from lae.autocomplete.facts import EntityFacts
from lae.autocomplete.store import write_entity

_SAMPLE = """
SELECT a.uri, l.type, a.names, a.born, a.died, a.parents
FROM autocomplete_entities a JOIN entity_labels l USING (uri)
WHERE NOT a.pending ORDER BY md5(a.uri || 'write') LIMIT $1
"""


async def run(database_url: str, count: int) -> dict[str, object]:
    conn = await asyncpg.connect(database_url.replace("+asyncpg", ""))
    alone: list[float] = []
    committed: list[float] = []
    try:
        rows = await conn.fetch(_SAMPLE, count)
        load = os.getloadavg()[0]
        for row in rows:
            parents = None if row["parents"] is None else json.loads(row["parents"])
            names = tuple(row["names"])
            for changed in ((*names, "Autocomplete measurement name"), names):
                facts = EntityFacts(changed, row["born"], row["died"], parents)
                started = time.perf_counter()
                async with conn.transaction():
                    if not await write_entity(conn, row["uri"], row["type"], facts):
                        raise SystemExit(f"{row['uri']}: nothing was written")
                    alone.append((time.perf_counter() - started) * 1000)
                committed.append((time.perf_counter() - started) * 1000)
    finally:
        await conn.close()
    return {
        "entities": len(rows),
        "write_entity": stats(alone),
        "with_commit": stats(committed),
        "load_average": [round(load, 1), round(os.getloadavg()[0], 1)],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--count", type=int, default=1000)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args.database_url, args.count)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
