"""Draw a deterministic sample of records from the local LUX LMDB store (Step 2.20).

The LUX ``merged.lmdb`` store (``/Users/rs2668/Development/lux/instance/data/merged.lmdb``) has
three named databases: ``data`` (key: the record's 16-byte UUID; value: the zlib-compressed bare
Linked Art JSON record), ``index`` (``dupsort``; key: a class name; each duplicate value packs up
to 30 16-byte UUIDs of that class) and ``meta`` (``store``: format, record count, classes). The
output is plain JSON Lines with one bare record per line, which ``lae bootstrap load --input``
reads, as ``sample_lux.py`` writes from the older JSON Lines dump.

**Selection.** Every record gets a 64-bit key, the keyed BLAKE2b hash of its **16-byte UUID key**
in the store (``sample_lux.py`` hashed the ``id`` string of the dump; hashing the store key lets
the sample be chosen from a scan of ``index`` alone, without decompressing 44M values). The sample
is the ``--count`` records with the smallest keys (bottom-k): every record has the same chance, so
each class is represented in proportion to its share of the store. A UUID listed under two classes
is counted once.

The chosen keys are then read in key order (sequential in LMDB's B-tree) by ``--workers``
processes, each writing one part; the parts are concatenated in key order, so the output does not
depend on the number of workers.

The store belongs to the adjacent LUX repository: it is opened **read-only with ``lock=False``**,
and nothing is written next to it. Never fetch LUX online (``docs/agent-workflow.md`` §2).

    uv run --project backend python scripts/load/sample_lux_lmdb.py \\
        --store /Users/rs2668/Development/lux/instance/data/merged.lmdb --count 3000000 \\
        --out /tmp/lae-i56/3m/lux-3000000.jsonl

Prints a JSON summary (also written to ``<out>.manifest.json``).
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import shutil
import sys
import time
import zlib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Final

import lmdb

KEY: Final = b"lae-step-2.20"
"""BLAKE2b key: changing it draws a different (equally valid) sample."""

KEY_SPACE: Final = 1 << 64
UUID_BYTES: Final = 16
EXIT_INCOMPLETE: Final = 2
"""Exit code when the store is missing, unreadable or too small for ``--count``."""


def open_store(path: Path) -> lmdb.Environment:
    """The store, read-only and without the lock file (it is another repository's)."""
    return lmdb.open(str(path), max_dbs=3, readonly=True, lock=False, subdir=True)


def record_key(uuid_bytes: bytes) -> int:
    """The record's 64-bit sampling key."""
    return int.from_bytes(hashlib.blake2b(uuid_bytes, digest_size=8, key=KEY).digest(), "big")


def scan_index(path: Path, threshold: int) -> tuple[dict[bytes, tuple[int, str]], Counter[str]]:
    """Candidates (``uuid -> (key, class)``) under ``threshold`` and the count of every class."""
    env = open_store(path)
    try:
        index = env.open_db(b"index", dupsort=True, create=False)
        candidates: dict[bytes, tuple[int, str]] = {}
        classes: Counter[str] = Counter()
        with env.begin(db=index, buffers=False) as txn:
            cursor = txn.cursor()
            for class_name, packed in cursor.iternext(keys=True, values=True):
                name = class_name.decode()
                for start in range(0, len(packed), UUID_BYTES):
                    uuid_bytes = packed[start : start + UUID_BYTES]
                    classes[name] += 1
                    key = record_key(uuid_bytes)
                    if key < threshold:
                        candidates.setdefault(uuid_bytes, (key, name))
        return candidates, classes
    finally:
        env.close()


def read_part(path: str, uuids: list[bytes], part: str) -> dict[str, Any]:
    """Write the records of ``uuids`` (in that order) to ``part``, one per line."""
    env = open_store(Path(path))
    missing = 0
    reserialized = 0
    written = 0
    try:
        data = env.open_db(b"data", create=False)
        with env.begin(db=data, buffers=True) as txn, open(part, "wb") as out:
            for uuid_bytes in uuids:
                value = txn.get(uuid_bytes)
                if value is None:
                    missing += 1
                    continue
                body = zlib.decompress(value)
                if b"\n" in body or b"\r" in body:
                    body = json.dumps(
                        json.loads(body), ensure_ascii=False, separators=(",", ":")
                    ).encode()
                    reserialized += 1
                out.write(body)
                out.write(b"\n")
                written += 1
    finally:
        env.close()
    return {"part": part, "written": written, "missing": missing, "reserialized": reserialized}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--store", type=Path, required=True, help="the merged.lmdb directory")
    parser.add_argument("--count", type=int, default=1_000_000)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument(
        "--fraction",
        type=float,
        default=None,
        help="share of the key space kept as candidates (default: 1.2 x count / records)",
    )
    args = parser.parse_args(argv)

    if not (args.store / "data.mdb").is_file():
        print(f"sample_lux_lmdb: no LMDB store in {args.store}", file=sys.stderr)
        return EXIT_INCOMPLETE
    started = time.monotonic()
    env = open_store(args.store)
    try:
        meta_db = env.open_db(b"meta", create=False)
        with env.begin(db=meta_db) as txn:
            raw = txn.get(b"store")
        meta = json.loads(raw) if raw else {}
    finally:
        env.close()
    records = int(meta.get("records") or 0)
    fraction = args.fraction or min(1.0, 1.2 * args.count / max(records, 1))
    threshold = int(KEY_SPACE * fraction)

    candidates, store_classes = scan_index(args.store, threshold)
    scan_seconds = time.monotonic() - started
    if len(candidates) < args.count:
        print(
            f"sample_lux_lmdb: only {len(candidates)} candidates for --count {args.count}; "
            "raise --fraction",
            file=sys.stderr,
        )
        return EXIT_INCOMPLETE
    chosen = heapq.nsmallest(args.count, candidates.items(), key=lambda item: item[1][0])
    sample_classes = Counter(name for _, (_, name) in chosen)
    ordered = sorted(uuid for uuid, _ in chosen)  # LMDB key order: sequential reads

    parts = args.out.with_name(args.out.name + ".parts")
    shutil.rmtree(parts, ignore_errors=True)
    parts.mkdir(parents=True)
    size = -(-len(ordered) // args.workers)
    chunks = [ordered[i : i + size] for i in range(0, len(ordered), size)]
    read_started = time.monotonic()
    with ProcessPoolExecutor(args.workers) as pool:
        results = list(
            pool.map(
                read_part,
                [str(args.store)] * len(chunks),
                chunks,
                [str(parts / f"{i:03d}.jsonl") for i in range(len(chunks))],
            )
        )
    read_seconds = time.monotonic() - read_started

    digest = hashlib.sha256()
    with args.out.open("wb") as out:
        for result in results:
            with open(result["part"], "rb") as part:
                while block := part.read(1 << 24):
                    digest.update(block)
                    out.write(block)
    shutil.rmtree(parts)

    written = sum(r["written"] for r in results)
    summary = {
        "source": "lux-lmdb",
        "store": str(args.store),
        "store_meta": {k: v for k, v in meta.items() if k != "classes"},
        "store_records": records,
        "index_entries": sum(store_classes.values()),
        "store_classes": dict(store_classes.most_common()),
        "hashed": "16-byte UUID key of the data database",
        "key": KEY.decode(),
        "fraction": fraction,
        "candidates": len(candidates),
        "count": written,
        "missing_values": sum(r["missing"] for r in results),
        "reserialized": sum(r["reserialized"] for r in results),
        "sample_classes": dict(sample_classes.most_common()),
        "out": str(args.out),
        "out_bytes": args.out.stat().st_size,
        "out_sha256": digest.hexdigest(),
        "scan_seconds": round(scan_seconds, 1),
        "read_seconds": round(read_seconds, 1),
        "seconds": round(time.monotonic() - started, 1),
    }
    text = json.dumps(summary, indent=2)
    args.out.with_name(args.out.name + ".manifest.json").write_text(text + "\n")
    print(text)
    return 0 if written == args.count else EXIT_INCOMPLETE


if __name__ == "__main__":
    sys.exit(main())
