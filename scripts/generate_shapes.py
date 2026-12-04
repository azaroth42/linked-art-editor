"""Generate the SHACL shapes in profiles/shapes from the JSON Schema and the ontology (#217).

Run from the repository root with the backend environment:

    uv run --project backend python scripts/generate_shapes.py [--check]

Writes ``profiles/shapes/common.ttl``, one ``profiles/shapes/<Class>.ttl`` per class, and
``docs/upstream/schema-ontology-mismatches.md``, from ``profiles/schema`` (JSON Schema),
``profiles/ontology`` (CIDOC-CRM and the Linked Art extensions), the pinned context and
``profiles/shapes/source`` (the code ledger and the hand-written recommendations). Shape files
that are no longer generated are deleted; generated files named ``_*.ttl`` (Value Sets) are left
alone. ``--check`` writes nothing and exits 1 if a file is not what the inputs generate.
The generator is ``lae.validation.shapegen``; the decision is ADR-0053.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    from lae.validation.shapegen import generate, stale_files, write_files
except ModuleNotFoundError as exc:  # pragma: no cover - wrong interpreter
    raise SystemExit(
        f"{exc}. Run with the backend environment: "
        "uv run --project backend python scripts/generate_shapes.py"
    ) from exc

REPO_ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    """Generate (or check) the shapes and return the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report stale files")
    args = parser.parse_args(argv)
    files = generate()
    if args.check:
        stale = stale_files(files, REPO_ROOT)
        for path in stale:
            print(f"stale: {path}", file=sys.stderr)
        if stale:
            print(
                "Run: uv run --project backend python scripts/generate_shapes.py", file=sys.stderr
            )
            return 1
        print(f"OK: {len(files)} generated file(s) are up to date")
        return 0
    changed = write_files(files, REPO_ROOT)
    for path in changed:
        print(f"wrote: {path}" if path in files else f"deleted: {path}")
    print(f"{len(files)} file(s) generated, {len(changed)} changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
