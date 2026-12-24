"""What the extra index triples cost per publish, and what many updates do to search.

Works on a spike server only (ports 7320-7329): each "publish" inserts a copy of a real record
under a new URI, one SPARQL Update per record as the sync worker sends it, one at a time.

- ``--mode plain``: the record's own triples; ``--mode flat``: those plus the triples of
  ``export_shape.flatten``. The time is the update's answer; after each, an ``ASK`` checks that
  the new record is there (``plain``) or found by one of its words (``flat``).
- ``--bulk N``: insert N copies, 200 to an update, untimed, to grow the updated part of the index.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import os
import re
import time
import uuid
from collections import defaultdict
from pathlib import Path

from qlever_bench import Client, stats

_RECORD = re.compile(r"<(\S+?/id/[0-9a-f-]{36})[>/]")


def read(path: Path, count: int) -> dict[str, list[str]]:
    """The lines of the first ``count`` records of an export file, by record URI."""
    found: dict[str, list[str]] = defaultdict(list)
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            match = _RECORD.match(line)
            if match is None:
                continue
            if match[1] not in found and len(found) >= count:
                break
            found[match[1]].append(line.rstrip("\n"))
    return found


def copy(uri: str, lines: list[str]) -> tuple[str, list[str]]:
    new = f"{uri.rsplit('/', 1)[0]}/{uuid.uuid4()}"
    return new, [line.replace(uri, new) for line in lines]


async def run(args: argparse.Namespace) -> None:
    client = Client(args.port, 4)
    token = args.token_file.read_text().strip()
    wanted = args.skip + max(args.count, args.bulk)
    plain = read(args.export / "records.nq.gz", wanted)
    flat = read(args.export / "flat.nq.gz", wanted)
    uris = [u for u in plain if u in flat][args.skip :]

    async def update(lines: list[str]) -> float:
        started = time.perf_counter()
        body = "INSERT DATA {\n" + "\n".join(lines) + "\n}"
        status, answer = await client.post({"update": body}, token)
        if status != 200:
            raise SystemExit(f"{status} {answer[:300]!r}")
        return (time.perf_counter() - started) * 1000

    if args.bulk:
        started = time.perf_counter()
        triples = 0
        for start in range(0, args.bulk, 200):
            batch: list[str] = []
            for uri in uris[start : start + 200]:
                batch += copy(uri, plain[uri] + flat[uri])[1]
            triples += len(batch)
            await update(batch)
        seconds = time.perf_counter() - started
        print(f"bulk: {args.bulk} records, {triples} triples, {seconds:.0f} s")
        return
    times = []
    sizes = []
    missing = 0
    for uri in uris[: args.count]:
        new, lines = copy(uri, plain[uri] + (flat[uri] if args.mode == "flat" else []))
        times.append(await update(lines))
        sizes.append(float(len(lines)))
        check = f"<{new}> ?p ?o"
        if args.mode == "flat":
            word = next(x for x in lines if "index:word>" in x).split("> ")[-1][:-2]
            check = f"?s <urn:lae:index:word> {word} FILTER(?s = <{new}>)"
        _, answer = await client.post({"query": f"SELECT * WHERE {{ {check} }} LIMIT 1"})
        missing += not json.loads(answer)["res"]
        await asyncio.sleep(args.pause)
    summary = {
        "label": args.label,
        "mode": args.mode,
        "update": stats(times),
        "triples": stats(sizes),
        "not_found_after": missing,
        "load": round(os.getloadavg()[0], 1),
    }
    with args.out.open("a") as handle:
        handle.write(json.dumps(summary) + "\n")
    print(json.dumps(summary))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True, choices=range(7320, 7330))
    parser.add_argument("--mode", choices=("plain", "flat"), default="flat")
    parser.add_argument("--count", type=int, default=200)
    parser.add_argument("--skip", type=int, default=0)
    parser.add_argument("--pause", type=float, default=0.0)
    parser.add_argument("--bulk", type=int, default=0)
    parser.add_argument("--label", default="")
    parser.add_argument("--export", type=Path, default=Path("/tmp/lae-i320/export"))
    parser.add_argument("--token-file", type=Path, default=Path("/tmp/lae-i320/token"))
    parser.add_argument("--out", type=Path, default=Path("/tmp/lae-i320/results/updates.jsonl"))
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
