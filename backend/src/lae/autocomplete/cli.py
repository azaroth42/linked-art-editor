"""``lae autocomplete <build|status|audit|repair>``: the names tables of autocomplete.

``build [--rebuild-indexes | --full] [--workers N]``
    Fill and index the tables (``lae.autocomplete.build``). Suggestions answer 503 during a
    rebuild; stderr says so.
``status [--json]``
    State, counts, indexes and sizes.
``audit [--sample N | --all] [--repair]``
    Compare the tables with the records and labels (``lae.autocomplete.audit``).
``repair --since TIMESTAMP``
    Write the facts of every local record whose labels changed since then again.

Each prints a JSON summary on stdout (``status`` a table without ``--json``). Exit 0; 1 when
something is left undone (rows that stayed locked, an unreadable sidecar source, differences that
were not repaired) or another build holds the lock.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from typing import Any, Final

from lae.settings import Settings, get_settings

EXIT_FAILED: Final = 1

SUBCOMMANDS: Final[dict[str, str]] = {
    "build": "Fill and index the names tables.",
    "status": "Show the state, counts, indexes and sizes of the names tables.",
    "audit": "Compare the names tables with the records and labels.",
    "repair": "Write the names of the local records changed since a time again.",
}


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _timestamp(value: str) -> datetime:
    """An ISO 8601 time; without an offset it is UTC."""
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not an ISO 8601 time") from None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the ``autocomplete`` actions and their options to ``parser``."""
    sub = parser.add_subparsers(dest="action", required=True, metavar="<action>")
    actions = {
        name: sub.add_parser(name, help=text, description=text)
        for name, text in SUBCOMMANDS.items()
    }
    mode = actions["build"].add_mutually_exclusive_group()
    mode.add_argument(
        "--rebuild-indexes",
        action="store_true",
        help="drop the search indexes first and build them at the end (suggestions answer 503)",
    )
    mode.add_argument(
        "--full", action="store_true", help="empty the tables first (suggestions answer 503)"
    )
    actions["build"].add_argument(
        "--workers", type=_positive, help="processes of a rebuild (default: half the CPUs)"
    )
    actions["status"].add_argument("--json", action="store_true", help="print JSON")
    scope = actions["audit"].add_mutually_exclusive_group()
    scope.add_argument("--sample", type=_positive, default=10_000, help="entities (default 10000)")
    scope.add_argument("--all", action="store_true", help="check every entity")
    actions["audit"].add_argument("--repair", action="store_true", help="put right what differs")
    actions["repair"].add_argument(
        "--since", type=_timestamp, required=True, help="ISO 8601; a build prints its started_at"
    )


async def _dispatch(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    from lae.autocomplete import audit, build

    url = settings.database_url
    if args.action == "build":
        return await build.build(
            url, rebuild_indexes=args.rebuild_indexes, full=args.full, workers=args.workers
        )
    if args.action == "status":
        return await build.status(url)
    if args.action == "audit":
        sample = None if args.all else args.sample
        return await audit.audit(url, sample=sample, repair=args.repair)
    return await audit.repair_since(url, args.since)


def _print_status(summary: dict[str, Any]) -> None:
    state = summary["state"] or {}
    print(f"state      {state.get('state')} (fold version {state.get('fold_version')})")
    print(f"started    {state.get('started_at')}")
    print(f"finished   {state.get('finished_at')}")
    print(f"building   {'yes' if summary['build_running'] else 'no'}")
    for name in ("indexed", "pending", "missing"):
        print(f"{name:<10} {summary[name]}")
    for name, valid in summary["indexes"].items():
        print(f"{name}  {'absent' if valid is None else 'valid' if valid else 'INVALID'}")
    for name, size in summary["bytes"].items():
        print(f"{name}  {size['table'] / 1e9:.1f} GB, indexes {size['indexes'] / 1e9:.1f} GB")
    print(summary["note"])


def run(args: argparse.Namespace) -> int:
    """Run the selected action and print its summary; return the exit code."""
    from lae.autocomplete.build import BuildRunning
    from lae.bootstrap.common import print_summary

    try:
        summary = asyncio.run(_dispatch(args, get_settings()))
    except BuildRunning as error:
        print(f"lae autocomplete {args.action}: {error}", file=sys.stderr)
        return EXIT_FAILED
    if args.action == "status" and not args.json:
        _print_status(summary)
    else:
        print_summary(summary)
    if summary.get("complete", True):
        return 0
    print(
        f"lae autocomplete {args.action}: something is left undone (see the summary); "
        "run the command again",
        file=sys.stderr,
    )
    return EXIT_FAILED
