"""``lae export <format>``: exports of the published data (Phase 2 Step 2.19).

``lae export loud --out <dir> [--workers N] [--batch N]`` writes ``records.jsonl.gz``,
``records.nt.gz``, ``tombstones.jsonl.gz`` and ``manifest.json`` into ``<dir>``
(``lae.export.loud``) and prints the manifest's counts as JSON. Exit 0 when every record was
written to both files, 1 when some could not be written as N-Triples (they are listed in the
manifest, and are in the JSON-LD file).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Final

import orjson

from lae.export.loud import DEFAULT_BATCH, export_loud
from lae.settings import get_settings

EXIT_INCOMPLETE: Final = 1


def _count(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from None
    if number < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return number


def _batch(value: str) -> int:
    number = _count(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The sub-commands of ``lae export``."""
    formats = parser.add_subparsers(dest="format", required=True, metavar="<format>")
    loud = formats.add_parser(
        "loud",
        help="every published record as JSON-LD Lines and N-Triples (gzip), for preservation",
    )
    loud.add_argument("--out", type=Path, required=True, help="output directory")
    loud.add_argument(
        "--workers", type=_count, default=None, help="worker processes (default: CPUs; 0: none)"
    )
    loud.add_argument(
        "--batch", type=_batch, default=DEFAULT_BATCH, help=f"records per batch ({DEFAULT_BATCH})"
    )


def run(args: argparse.Namespace) -> int:
    """``lae export loud``."""
    settings = get_settings()
    manifest = asyncio.run(
        export_loud(args.out, settings=settings, workers=args.workers, batch=args.batch)
    )
    keys = ("records", "records_in_ntriples", "triples", "tombstones")
    shown = {key: manifest[key] for key in keys}
    shown["failures"] = len(manifest["failures"])
    shown["out"] = str(args.out)
    sys.stdout.write(orjson.dumps(shown).decode() + "\n")
    return EXIT_INCOMPLETE if manifest["records_in_ntriples"] < manifest["records"] else 0
