"""How long the sync worker needs for the events of a batch commit (contract 2.20d §8.3, #306).

Commits ``--batches`` find-and-replace batches of ``--records`` records each through the API, one
after the other: the reference ``--old-uri`` of their ``classified_as`` becomes ``--new-uri``. For
each batch:

- ``commit_s``: the time of ``POST /api/batches/{id}/commit``;
- ``events`` and ``drain_s``: how many events it queued, and the time from the answer until none of
  them is pending (read from ``outbox_events`` every 50 ms). A commit publishes its records in
  groups, one transaction each, and the worker sends the events of a group while the next one is
  prepared; so this is the time for the last group only;
- with ``--worker-pid``, the id of the ``lae sync-worker`` process, that process is **paused**
  during the commit (SIGSTOP) and goes on afterwards (SIGCONT): all events wait at once, and
  ``drain_s`` is the time for all of them;
- ``delta_triples``: what the index holds beside its build afterwards (QLever's ``/metrics``).

``--until-delta N`` goes on until the index has ``N`` such triples: the way to bring an index near
the rebuild threshold with changes that really happen. The records are found in the index itself,
in the order of their URIs, and each is changed once.

It **changes the records of the database**: only for a copy. Run with the backend environment
against an api (``LAE_DEV_USER`` with the Editor role), a sync worker and QLever that share it::

    uv run --project backend python scripts/load/batch_backlog.py --api http://127.0.0.1:9305 \\
        --qlever http://127.0.0.1:7306 --database-url "$LAE_DATABASE_URL" \\
        --qlever-token "$LAE_QLEVER_ACCESS_TOKEN" \\
        --old-uri http://vocab.getty.edu/aat/300033618 \\
        --new-uri http://vocab.getty.edu/aat/300177435 --records 1000

Prints one JSON line per batch.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import time
from typing import Any

import asyncpg
import httpx

from lae.sparql.terms import iri

P2 = "http://www.cidoc-crm.org/cidoc-crm/P2_has_type"
DRAIN_TIMEOUT_S = 1_800.0


async def delta_triples(http: httpx.AsyncClient, args: argparse.Namespace) -> int:
    response = await http.get(
        f"{args.qlever}/metrics", headers={"Authorization": f"Bearer {args.qlever_token}"}
    )
    response.raise_for_status()
    found = 0.0
    for line in response.text.splitlines():
        if line.startswith("qlever_delta_triples"):
            labels = line.split(" ")[0]
            if "{" not in labels or 'type="' not in labels:
                found += float(line.rsplit(" ", 1)[1])
    return int(found)


async def users_of(http: httpx.AsyncClient, args: argparse.Namespace) -> list[str]:
    """The ids of the records classified as ``--old-uri``, in URI order."""
    query = f"SELECT DISTINCT ?s WHERE {{ ?s {iri(P2)} {iri(args.old_uri)} }} ORDER BY ?s"
    response = await http.post(
        args.qlever, data={"query": query}, headers={"Accept": "text/tab-separated-values"}
    )
    response.raise_for_status()
    uris = [line.strip("<>") for line in response.text.splitlines()[1:]]
    return [uri.rsplit("/", 1)[1] for uri in uris if "/node/" not in uri]


async def one_batch(
    http: httpx.AsyncClient, conn: asyncpg.Connection, args: argparse.Namespace, ids: list[str]
) -> dict[str, Any]:
    staged = await http.post(
        f"{args.api}/api/batches/find-replace",
        json={
            "selector": {"ids": ids},
            "path": "classified_as",
            "old_uri": args.old_uri,
            "new_uri": args.new_uri,
        },
    )
    if staged.status_code != 201:
        raise SystemExit(f"stage: {staged.status_code} {staged.text[:500]}")
    batch_id = staged.json()["id"]
    before = await conn.fetchval("SELECT coalesce(max(id), 0) FROM outbox_events")
    if args.worker_pid:
        os.kill(args.worker_pid, signal.SIGSTOP)
    try:
        started = time.monotonic()
        committed = await http.post(f"{args.api}/api/batches/{batch_id}/commit")
        waiting = await conn.fetchval("SELECT count(*) FROM outbox_events WHERE status = 'pending'")
    finally:
        if args.worker_pid:
            os.kill(args.worker_pid, signal.SIGCONT)
    answered = time.monotonic()
    if committed.status_code != 200:
        raise SystemExit(f"commit: {committed.status_code} {committed.text[:500]}")
    events = await conn.fetchval("SELECT count(*) FROM outbox_events WHERE id > $1", before)
    while await conn.fetchval(
        "SELECT count(*) FROM outbox_events WHERE id > $1 AND status = 'pending'", before
    ):
        if time.monotonic() - answered > DRAIN_TIMEOUT_S:
            raise SystemExit("the queue did not empty")
        await asyncio.sleep(0.05)
    drained = time.monotonic()
    row = await conn.fetchrow(
        "SELECT count(*) FILTER (WHERE status = 'done') AS done, "
        "extract(epoch FROM max(processed_at) - min(processed_at))::float AS spread "
        "FROM outbox_events WHERE id > $1",
        before,
    )
    return {
        "records": len(ids),
        "events": events,
        "waiting_after_commit": waiting,
        "done": row["done"],
        "commit_s": round(answered - started, 2),
        "drain_s": round(drained - answered, 2),
        "first_to_last_event_s": round(row["spread"] or 0.0, 2),
        "delta_triples": await delta_triples(http, args),
        "load_average": round(os.getloadavg()[0], 1),
    }


async def main(args: argparse.Namespace) -> None:
    conn = await asyncpg.connect(args.database_url.replace("postgresql+asyncpg", "postgresql"))
    try:
        async with httpx.AsyncClient(timeout=1_800, trust_env=False) as http:
            ids = await users_of(http, args)
            for n in range(args.batches):
                chunk = ids[n * args.records : (n + 1) * args.records]
                if len(chunk) < args.records:
                    raise SystemExit(f"only {len(ids)} records use {args.old_uri}")
                result = await one_batch(http, conn, args, chunk)
                print(json.dumps(result), flush=True)
                if args.until_delta and result["delta_triples"] >= args.until_delta:
                    break
    finally:
        await conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--api", required=True, help="api base URL")
    parser.add_argument("--qlever", required=True, help="QLever base URL (the active index)")
    parser.add_argument("--qlever-token", required=True, help="access token, for its /metrics")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--old-uri", required=True, help="the reference that is replaced")
    parser.add_argument("--new-uri", required=True, help="the reference it becomes")
    parser.add_argument("--records", type=int, default=1_000, help="records of a batch")
    parser.add_argument("--batches", type=int, default=1, help="at most this many batches")
    parser.add_argument("--worker-pid", type=int, help="pause this sync worker during commits")
    parser.add_argument("--until-delta", type=int, default=0, help="stop at this many triples")
    asyncio.run(main(parser.parse_args()))
