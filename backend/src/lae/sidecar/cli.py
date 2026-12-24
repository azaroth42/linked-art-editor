"""``lae sidecar <action>``: load, unload and list sidecar datasets; run the source adapters.

Every action reads ``LAE_DATABASE_URL`` (and ``LAE_QLEVER_URL``, ``LAE_QLEVER_UPDATE_URL``,
``LAE_QLEVER_ACCESS_TOKEN``, ``LAE_SIDECAR_DIR`` where they matter) and prints a JSON summary on
stdout; problems go to stderr with exit code 1.

``load <id> <path> --version V [--prune] [--workers N] [--no-graph]``
    ``lae.sidecar.ingest.ingest``: the cascade, into the active QLever index too: the one in
    ``sync_state.qlever_active`` after a blue/green rebuild, else ``LAE_QLEVER_URL``'s if set.
    ``--no-graph`` sends QLever nothing, for full vocabularies: the dataset is in the index after
    the next rebuild.
``unload <id>``
    ``lae.sidecar.service.unload``.
``list``
    The ``sidecar_datasets`` rows; ``in_index`` is false for a version that waits for the next
    index rebuild.
``getty <aat|ulan|tgn> (--ids N ... | --ids-file F) --out F.jsonl [--limit N] [--refresh]``
    Fetch Getty records one at a time (cached under ``<sidecar_dir>/<vocab>/raw/``, at most one
    request a second, at most ``--limit`` requests; ``lae.sidecar.sources.getty``).
``getty-changes <aat|ulan|tgn> --since ISO-8601 [--max-pages N]``
    The vocabulary's changes in Getty's ActivityStreams feed since then.
``wikidata <lmdb> --out F.jsonl [--classes C,...] [--limit N]``
    The Wikidata records of a LUX LMDB export (``lae.sidecar.sources.wikidata``).
``geonames <allCountries|CC file> --out F.jsonl [--alternate-names F] [--hierarchy F] [--limit N]``
    GeoNames places as Linked Art (``lae.sidecar.sources.geonames``).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from lae.settings import Settings, get_settings

EXIT_FAILED: Final = 1

SUBCOMMANDS: Final[dict[str, str]] = {
    "load": "Load a JSONL file of Linked Art records as a version of a sidecar dataset.",
    "unload": "Remove a sidecar dataset's labels and graph.",
    "list": "Show the sidecar datasets.",
    "getty": "Fetch Getty AAT/ULAN/TGN records (cached, one request a second) into JSONL.",
    "getty-changes": "List a Getty vocabulary's changes from its ActivityStreams feed.",
    "wikidata": "Convert the Wikidata records of a LUX LMDB export to JSONL.",
    "geonames": "Convert GeoNames dump files to Linked Art JSONL.",
}


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the ``sidecar`` actions and their options to ``parser``."""
    from lae.db.models import SIDECAR_DATASET_IDS
    from lae.sidecar.sources.getty import GETTY_VOCABULARIES, MAX_RECORDS

    sub = parser.add_subparsers(dest="action", required=True, metavar="<action>")
    load = sub.add_parser("load", help=SUBCOMMANDS["load"], description=SUBCOMMANDS["load"])
    load.add_argument("dataset_id", choices=SIDECAR_DATASET_IDS)
    load.add_argument("path", type=Path, help="JSONL (or .jsonl.gz) of Linked Art records")
    load.add_argument("--version", required=True, help="version name, e.g. 2026-12")
    load.add_argument(
        "--prune", action="store_true", help="delete this dataset's rows the new version lacks"
    )
    load.add_argument("--workers", type=int, default=1, help="build processes (default 1)")
    load.add_argument(
        "--no-graph",
        action="store_true",
        help="load into PostgreSQL only and send QLever nothing; the dataset is in the index "
        "after the next index rebuild (lae qlever rebuild). For full vocabularies. Unsetting "
        "LAE_QLEVER_URL does not do this once a rebuild has run",
    )
    unload = sub.add_parser("unload", help=SUBCOMMANDS["unload"], description=SUBCOMMANDS["unload"])
    unload.add_argument("dataset_id", choices=SIDECAR_DATASET_IDS)
    sub.add_parser("list", help=SUBCOMMANDS["list"], description=SUBCOMMANDS["list"])
    getty = sub.add_parser("getty", help=SUBCOMMANDS["getty"], description=SUBCOMMANDS["getty"])
    getty.add_argument("vocab", choices=GETTY_VOCABULARIES)
    ids = getty.add_mutually_exclusive_group(required=True)
    ids.add_argument("--ids", nargs="+", help="record numbers, e.g. 500011051")
    ids.add_argument("--ids-file", type=Path, help="one record number per line")
    getty.add_argument("--out", type=Path, required=True)
    getty.add_argument(
        "--limit", type=int, default=MAX_RECORDS, help=f"most requests (default {MAX_RECORDS})"
    )
    getty.add_argument("--refresh", action="store_true", help="fetch again what is cached")
    changes = sub.add_parser(
        "getty-changes", help=SUBCOMMANDS["getty-changes"], description=SUBCOMMANDS["getty-changes"]
    )
    changes.add_argument("vocab", choices=GETTY_VOCABULARIES)
    changes.add_argument("--since", required=True, type=datetime.fromisoformat)
    changes.add_argument("--max-pages", type=int, default=5)
    wikidata = sub.add_parser(
        "wikidata", help=SUBCOMMANDS["wikidata"], description=SUBCOMMANDS["wikidata"]
    )
    wikidata.add_argument("store", type=Path, help="the LMDB directory")
    wikidata.add_argument("--out", type=Path, required=True)
    wikidata.add_argument("--classes", default="", help="only these types, comma-separated")
    wikidata.add_argument("--limit", type=int, default=None)
    geonames = sub.add_parser(
        "geonames", help=SUBCOMMANDS["geonames"], description=SUBCOMMANDS["geonames"]
    )
    geonames.add_argument("places", type=Path, help="allCountries.txt, <CC>.txt or .zip")
    geonames.add_argument("--out", type=Path, required=True)
    geonames.add_argument("--alternate-names", type=Path, default=None)
    geonames.add_argument("--hierarchy", type=Path, default=None)
    geonames.add_argument("--limit", type=int, default=None)


async def run_load(settings: Settings, args: argparse.Namespace) -> dict[str, Any]:
    """``lae sidecar load``."""
    from lae.sidecar.ingest import ingest

    manifest = await ingest(
        args.dataset_id,
        args.path,
        args.version,
        settings=settings,
        active_index=True,
        workers=max(args.workers, 1),
        prune=args.prune,
        no_graph=args.no_graph,
    )
    if not manifest["graph_built"]:
        print(
            f"lae sidecar: version {args.version} of {args.dataset_id} is NOT in the QLever index. "
            f"The next index rebuild reads it from {manifest['nquads']}: keep that file, run "
            "lae qlever rebuild, then lae vocab refresh-membership. Nothing requests the rebuild "
            "by itself; lae sidecar list shows in_index.",
            file=sys.stderr,
        )
    left = manifest["autocomplete"]["pending"]
    if left or left is None:
        count = "an unknown number of" if left is None else left
        print(
            f"lae sidecar: the names of {count} entities are not in autocomplete yet. The "
            "scheduler adds them in the background (about 260 to 1,300 a second), or run "
            "lae autocomplete build --rebuild-indexes: minutes, but suggestions answer 503 "
            "meanwhile.",
            file=sys.stderr,
        )
    return {"action": "load", "dataset_id": args.dataset_id, **manifest}


async def run_unload(settings: Settings, dataset_id: str) -> dict[str, Any]:
    """``lae sidecar unload``."""
    from lae.sidecar.ingest import load_engine
    from lae.sidecar.service import unload

    engine = load_engine(settings)
    try:
        async with engine.connect() as conn:
            row = await unload(conn, dataset_id, settings=settings, active_index=True)
    finally:
        await engine.dispose()
    return {"action": "unload", **row.model_dump(mode="json")}


async def run_list(settings: Settings) -> dict[str, Any]:
    """``lae sidecar list``."""
    from lae.db.session import create_engine, create_sessionmaker
    from lae.sidecar.service import list_datasets

    engine = create_engine(settings)
    try:
        async with create_sessionmaker(engine)() as session:
            rows = await list_datasets(session)
    finally:
        await engine.dispose()
    return {"action": "list", "datasets": [row.model_dump(mode="json") for row in rows]}


def _fetcher(settings: Settings, vocab: str, *, refresh: bool = False) -> Any:
    from lae.net.egress import EgressPolicy
    from lae.sidecar.datasets import dataset_dir
    from lae.sidecar.sources.getty import GettyFetcher

    cache = dataset_dir(settings, vocab) / "raw"
    return GettyFetcher(vocab, cache, EgressPolicy.from_settings(settings), refresh=refresh)


async def run_getty(settings: Settings, args: argparse.Namespace) -> dict[str, Any]:
    """``lae sidecar getty``."""
    from lae.sidecar.sources.getty import fetch_to_jsonl

    identifiers = list(args.ids or args.ids_file.read_text(encoding="utf-8").split())
    fetcher = _fetcher(settings, args.vocab, refresh=args.refresh)
    summary = await fetch_to_jsonl(fetcher, identifiers, args.out, limit=args.limit)
    return {"action": "getty", **summary}


async def run_getty_changes(settings: Settings, args: argparse.Namespace) -> dict[str, Any]:
    """``lae sidecar getty-changes``."""
    fetcher = _fetcher(settings, args.vocab, refresh=True)
    changes = await fetcher.changed_since(args.since, max_pages=args.max_pages)
    return {
        "action": "getty-changes",
        "vocab": args.vocab,
        "since": args.since.isoformat(),
        "changes": [change._asdict() for change in changes],
        "requests": fetcher.requests,
    }


def _dispatch(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    action: str = args.action
    if action == "load":
        return asyncio.run(run_load(settings, args))
    if action == "unload":
        return asyncio.run(run_unload(settings, args.dataset_id))
    if action == "list":
        return asyncio.run(run_list(settings))
    if action == "getty":
        return asyncio.run(run_getty(settings, args))
    if action == "getty-changes":
        return asyncio.run(run_getty_changes(settings, args))
    if action == "wikidata":
        from lae.sidecar.sources.wikidata import export_jsonl as wikidata_jsonl

        classes = [item for item in args.classes.split(",") if item.strip()]
        summary = wikidata_jsonl(args.store, args.out, classes=classes, limit=args.limit)
        return {"action": "wikidata", **summary}
    if action == "geonames":
        from lae.sidecar.sources.geonames import export_jsonl as geonames_jsonl

        summary = geonames_jsonl(
            args.places,
            args.out,
            alternate_names=args.alternate_names,
            hierarchy=args.hierarchy,
            limit=args.limit,
        )
        return {"action": "geonames", **summary}
    raise AssertionError(f"unknown sidecar action {action!r}")


def run(args: argparse.Namespace) -> int:
    """Run the selected action and print its JSON summary; return the exit code."""
    from lae.bootstrap.common import print_summary
    from lae.net.egress import EgressError
    from lae.sidecar.datasets import SidecarError

    try:
        summary = _dispatch(args, get_settings())
    except SidecarError as error:
        print(f"lae sidecar {args.action}: {error.code} {error.params}", file=sys.stderr)
        return EXIT_FAILED
    except EgressError as error:
        print(f"lae sidecar {args.action}: {error.code} {error.params}", file=sys.stderr)
        return EXIT_FAILED
    except (OSError, ValueError) as error:
        print(f"lae sidecar {args.action}: {type(error).__name__}: {error}", file=sys.stderr)
        return EXIT_FAILED
    print_summary(summary)
    return 0
