"""Generate the editor's list of the properties the JSON Schema allows on each class.

Run from the repository root with the backend environment:

    uv run --project backend python scripts/generate_schema_properties.py [--check]

Writes ``frontend/src/widgets/schemaProperties.json`` from ``profiles/schema``: the fixed list
an ``AttributeAssignment``'s ``assigned_property`` is chosen from (owner decision A3; ADR-0067).
``--check`` writes nothing and exits 1 if the file is not what the schema generates. The
generator is ``lae.validation.schema_properties``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    from lae.validation.schema_properties import FRONTEND_FILE, schema_properties_json
except ModuleNotFoundError as exc:  # pragma: no cover - wrong interpreter
    raise SystemExit(
        f"{exc}. Run with the backend environment: "
        "uv run --project backend python scripts/generate_schema_properties.py"
    ) from exc

REPO_ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    """Generate (or check) the file and return the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report a stale file")
    args = parser.parse_args(argv)
    text = schema_properties_json()
    path = REPO_ROOT / FRONTEND_FILE
    current = path.read_text(encoding="utf-8") if path.exists() else None
    if args.check:
        if current != text:
            print(f"stale: {FRONTEND_FILE}", file=sys.stderr)
            print(
                "Run: uv run --project backend python scripts/generate_schema_properties.py",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {FRONTEND_FILE} is up to date")
        return 0
    if current != text:
        path.write_text(text, encoding="utf-8")
        print(f"wrote: {FRONTEND_FILE}")
    else:
        print(f"unchanged: {FRONTEND_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
