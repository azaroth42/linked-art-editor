"""Count SHACL diagnostics on the golden corpus and time SHACL validation per record.

Run from the repository root with the backend environment:

    uv run --project backend python scripts/shacl_corpus_report.py [--runs 5] [--out FILE]

For every file in ``tests/corpus/{linkedart,institutional,lux}`` this runs two things:

- **pipeline**: ``lae.validation.validate_document`` (JSON Schema, then the rules and SHACL), as
  publish does without a database: references have the class they declare.
- **shacl**: ``lae.validation.shacl.validate_shacl`` on its own, on every record whether or not
  it passes the schema, so that records the schema refuses (every LUX record) are measured too.

It prints the diagnostic counts by ``(code, severity)`` for both, and the per-record SHACL time
(expansion, data graph and pyshacl; the median of ``--runs`` runs after one warm-up run): the
median over the corpus and the time of the largest LUX record. ``--out`` writes every record's
diagnostics and times as JSON, so that two runs (before and after a change to
``profiles/shapes``) can be compared with ``--compare``.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

try:
    from lae.corpus import CORPUS_DIR, corpus_files, load_record
    from lae.projection.hydrate import assign_node_iris
    from lae.validation import validate_document
    from lae.validation.shacl import validate_shacl
    from lae.vocab.equivalents import NOTHING_KNOWN
except ModuleNotFoundError as exc:  # pragma: no cover - wrong interpreter
    raise SystemExit(
        f"{exc}. Run with the backend environment: "
        "uv run --project backend python scripts/shacl_corpus_report.py"
    ) from exc


def _items(diagnostics: Any) -> list[list[str]]:
    return sorted([item.code, item.severity, item.path] for item in diagnostics)


def measure(runs: int) -> dict[str, Any]:
    """Validate and time every corpus record; return the per-record results."""
    records: dict[str, Any] = {}
    for path in corpus_files():
        name = path.relative_to(CORPUS_DIR).as_posix()
        doc = load_record(path)
        uri = doc.get("id") if isinstance(doc.get("id"), str) else ""
        hydrated = assign_node_iris(doc, uri) if uri else doc
        pipeline = validate_document(doc)
        shacl = validate_shacl(hydrated, uri, {}, NOTHING_KNOWN)
        times = []
        for _ in range(runs):
            started = time.perf_counter()
            validate_shacl(hydrated, uri, {}, NOTHING_KNOWN)
            times.append(time.perf_counter() - started)
        records[name] = {
            "bytes": path.stat().st_size,
            "pipeline": _items(pipeline.items),
            "shacl": _items(shacl),
            "seconds": statistics.median(times),
        }
    return records


def _counts(records: dict[str, Any], key: str, schema_valid_only: bool) -> Counter[str]:
    counts: Counter[str] = Counter()
    for result in records.values():
        if schema_valid_only and any(code.startswith("LAE-SCHEMA-") for code, *_ in result[key]):
            continue
        for code, severity, _ in result[key]:
            if not code.startswith("LAE-SCHEMA-"):
                counts[f"{code} {severity}"] += 1
    return counts


def summary(records: dict[str, Any]) -> dict[str, Any]:
    """Return the counts by code and the timing summary."""
    lux = {name: r for name, r in records.items() if name.startswith("lux/")}
    largest = max(lux, key=lambda name: lux[name]["bytes"]) if lux else None
    per_subset = {}
    for subset in ("linkedart", "institutional", "lux"):
        times = [r["seconds"] for n, r in records.items() if n.startswith(subset + "/")]
        if times:
            per_subset[subset] = round(statistics.median(times) * 1000, 2)
    return {
        "records": len(records),
        "pipeline": dict(sorted(_counts(records, "pipeline", True).items())),
        "shacl": dict(sorted(_counts(records, "shacl", False).items())),
        "median_ms": round(statistics.median(r["seconds"] for r in records.values()) * 1000, 2),
        "median_ms_by_subset": per_subset,
        "max_ms": round(max(r["seconds"] for r in records.values()) * 1000, 2),
        "largest_lux": largest,
        "largest_lux_ms": round(lux[largest]["seconds"] * 1000, 2) if largest else None,
    }


def compare(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Return the diagnostics that are new or gone, per record, for both runs."""
    changes: dict[str, Any] = {}
    for name in sorted(set(before) | set(after)):
        for key in ("pipeline", "shacl"):
            old = {tuple(item) for item in before.get(name, {}).get(key, [])}
            new = {tuple(item) for item in after.get(name, {}).get(key, [])}
            if old != new:
                changes.setdefault(name, {})[key] = {
                    "new": sorted(new - old),
                    "gone": sorted(old - new),
                }
    return changes


def main(argv: list[str] | None = None) -> int:
    """Measure the corpus (or compare two saved runs) and print the result as JSON."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=5, help="timed runs per record")
    parser.add_argument("--out", type=Path, help="write the per-record results here")
    parser.add_argument(
        "--compare", nargs=2, type=Path, metavar=("BEFORE", "AFTER"), help="compare two --out files"
    )
    args = parser.parse_args(argv)
    if args.compare:
        before, after = (json.loads(path.read_text()) for path in args.compare)
        json.dump(compare(before, after), sys.stdout, indent=1)
        print()
        return 0
    records = measure(args.runs)
    if args.out:
        args.out.write_text(json.dumps(records, indent=1))
    json.dump(summary(records), sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
