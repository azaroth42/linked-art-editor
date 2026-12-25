"""Command-line entry point: ``lae <command>``.

Sub-command names match the process names in conventions §1, the entries in ``deploy/Procfile``,
and the ``deploy/systemd/lae-<name>.service`` units. Every command reads ``Settings``
(``LAE_*``). ``migrate`` runs ``alembic upgrade head`` against ``LAE_DATABASE_URL``;
``bootstrap <stage>`` runs one stage of the bulk bootstrap (``lae.bootstrap.cli``); ``vocab
<action>`` imports, exports and refreshes the Value Set registry (``lae.vocab.cli``); ``sidecar
<action>`` loads and unloads the sidecar authority datasets (``lae.sidecar.cli``); ``qlever
<action>`` runs, inspects, rolls back and audits blue/green QLever rebuilds
(``lae.sync.qlever_cli``, Step 2.18; exit 0, 1 on a ``LAE-QLEVER`` error, 2 when rebuilds are not
configured); ``relabel``
recomputes the stored labels (``lae.labels.relabel``, contracts 1.19b and 1.19c §5): run by the
administrator at an upgrade that asks for it, and after changing ``LAE_LABEL_LANGUAGE`` and
restarting ``api`` and ``crdt-ws``; ``--check`` compares them with what this code would write
(``lae.labels.check``). It has no language option, is not a process, and exits 1 when something is
left undone or differs; ``import <format> <path> --stage --user <who>`` stages a
batch import (``lae.batch.cli``, Step 2.15) and prints its summary; ``backup run|verify|list``
takes a pgBackRest backup or checks the newest one in a scratch cluster (``lae.backup.cli``,
Step 2.19); ``export loud --out <dir>`` writes the preservation export (``lae.export.cli``);
``autocomplete build|status|audit|repair`` maintains the names tables of autocomplete
(``lae.autocomplete.cli``, issue #304); ``api``
configures JSON logging and runs uvicorn on ``lae.app.create_app``, and refuses to start (exit
``EXIT_CONFIG_ERROR``) when the authentication settings are unsafe, e.g. ``LAE_DEV_USER`` with
``LAE_ENV=production`` (``lae.auth.setup.AuthConfigError``).

``crdt-ws``, ``sync-worker``, and ``scheduler`` run ``main(settings)`` from the module named in
``PROCESS_MODULES``; ``main`` may be a coroutine function and returns an exit code (``None``
means 0). Those modules are imported lazily: until the step that builds one has landed, the
command reports which step that is and exits with ``EXIT_NOT_IMPLEMENTED``, so ``make run`` and
systemd never mistake a placeholder for a running process.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import inspect
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType

import uvicorn

from lae.app import create_app
from lae.auth.setup import AuthConfigError
from lae.autocomplete import cli as autocomplete_cli
from lae.backup import cli as backup_cli
from lae.batch import cli as import_cli
from lae.bootstrap import cli as bootstrap_cli
from lae.db import migrate
from lae.export import cli as export_cli
from lae.logging import configure_logging
from lae.settings import Settings, get_settings
from lae.sidecar import cli as sidecar_cli
from lae.sync import qlever_cli
from lae.sync.worker import add_arguments as add_sync_worker_arguments
from lae.vocab import cli as vocab_cli

COMMANDS: dict[str, str] = {
    "api": "Run the HTTP API server.",
    "crdt-ws": "Run the CRDT WebSocket server.",
    "sync-worker": "Run the outbox-to-QLever sync worker.",
    "scheduler": "Run the periodic job scheduler.",
    "migrate": "Apply database migrations (alembic upgrade head).",
    "bootstrap": "Bulk-load records into Postgres and QLever.",
    "vocab": "Import, export and refresh the Value Set registry.",
    "relabel": "Recompute the stored labels of records and sidecar entities, or check them.",
    "import": "Stage a batch import of JSON-LD or CSV records.",
    "sidecar": "Load, unload and list sidecar authority datasets (AAT, ULAN, TGN, ...).",
    "autocomplete": "Build, inspect, audit and repair the names tables of autocomplete.",
    "qlever": "Blue/green QLever rebuilds: rebuild, status, rollback, abandon, audit.",
    "backup": "Take a pgBackRest backup, verify the newest one, or list backup jobs.",
    "export": "Export the published records (loud: JSON-LD Lines and N-Triples).",
}

PROCESS_MODULES: dict[str, tuple[str, str]] = {
    "crdt-ws": ("lae.crdt.server", "1.8"),
    "sync-worker": ("lae.sync.worker", "1.11"),
    "scheduler": ("lae.scheduler.main", "1.15"),
}
"""Processes whose module exposes ``main(settings)``: command → (module, guide step building it)."""

PROCESS_ARGUMENTS: frozenset[str] = frozenset({"sync-worker"})
"""Processes that take options; their ``main`` is called as ``main(settings, argv)`` with the
arguments after the command name (``lae sync-worker --once``)."""

NOT_IMPLEMENTED: dict[str, str] = {}
"""One-shot commands not built yet: command → guide step that builds it."""

EXIT_NOT_IMPLEMENTED = 3
"""Exit code of a command whose implementing step has not landed."""

EXIT_CONFIG_ERROR = 2
"""Exit code of a process that refuses to start because of its settings."""

EXIT_FAILED = 1
"""Exit code of a one-shot command that could not complete (``lae relabel``)."""

MAX_RELABEL_BATCH = 10_000
"""Largest ``lae relabel --batch``."""


def relabel_batch(value: str) -> int:
    """``--batch`` of ``lae relabel``: an integer from 1 to ``MAX_RELABEL_BATCH``."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from None
    if not 1 <= number <= MAX_RELABEL_BATCH:
        raise argparse.ArgumentTypeError(f"must be from 1 to {MAX_RELABEL_BATCH}")
    return number


def relabel_sample(value: str) -> int:
    """``--sample`` of ``lae relabel --check``: a positive integer."""
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def add_relabel_arguments(parser: argparse.ArgumentParser) -> None:
    """The options of ``lae relabel``. There is deliberately no language option."""
    from lae.labels.relabel import RELABEL_BATCH

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would change; write nothing, take no lock",
    )
    parser.add_argument(
        "--batch",
        type=relabel_batch,
        default=RELABEL_BATCH,
        help=f"rows per transaction, 1 to {MAX_RELABEL_BATCH} (default {RELABEL_BATCH})",
    )
    parser.add_argument(
        "--report", type=Path, help="JSON Lines file: one line per row changed (uri, old, new)"
    )
    which = parser.add_mutually_exclusive_group()
    which.add_argument(
        "--since",
        type=autocomplete_cli.timestamp,
        help="only records published since this ISO 8601 time (UTC without an offset)",
    )
    which.add_argument(
        "--if-stale",
        action="store_true",
        help="do nothing if the last complete run used this code, language and these concepts",
    )
    which.add_argument(
        "--check",
        action="store_true",
        help="write nothing; compare the stored labels with what this code would write",
    )
    parser.add_argument(
        "--sample", type=relabel_sample, help="with --check: this many rows at random"
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser with one sub-command per process."""
    parser = argparse.ArgumentParser(prog="lae", description="Laertes")
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="<command>")
    for name, help_text in COMMANDS.items():
        subparser = subparsers.add_parser(name, help=help_text, description=help_text)
        if name == "bootstrap":
            bootstrap_cli.add_arguments(subparser)
        elif name == "vocab":
            vocab_cli.add_arguments(subparser)
        elif name == "sidecar":
            sidecar_cli.add_arguments(subparser)
        elif name == "autocomplete":
            autocomplete_cli.add_arguments(subparser)
        elif name == "qlever":
            qlever_cli.add_arguments(subparser)
        elif name == "sync-worker":
            add_sync_worker_arguments(subparser)
        elif name == "relabel":
            add_relabel_arguments(subparser)
        elif name == "import":
            import_cli.add_arguments(subparser)
        elif name == "backup":
            backup_cli.add_arguments(subparser)
        elif name == "export":
            export_cli.add_arguments(subparser)
    return parser


def not_implemented(command: str, step: str) -> int:
    """Tell the operator that ``command`` arrives with guide ``step``; return the exit code."""
    print(
        f"lae {command}: not implemented yet (Phase 1, Step {step}; "
        "see docs/phases/phase-1-core-loop.md)",
        file=sys.stderr,
    )
    return EXIT_NOT_IMPLEMENTED


def run_migrate(args: argparse.Namespace) -> int:
    """``lae migrate``: apply every migration up to head."""
    migrate.upgrade("head")
    return 0


def run_bootstrap(args: argparse.Namespace) -> int:
    """``lae bootstrap <stage>``: run one bulk bootstrap stage (Phase 1, Step 1.12)."""
    return bootstrap_cli.run(args)


def run_vocab(args: argparse.Namespace) -> int:
    """``lae vocab <action>``: manage the Value Set registry (Phase 2, Step 2.1)."""
    return vocab_cli.run(args)


def run_qlever(args: argparse.Namespace) -> int:
    """``lae qlever <action>``: blue/green QLever rebuilds (Phase 2, Step 2.18)."""
    settings = get_settings()
    configure_logging(settings.log_level)
    return qlever_cli.run(args, settings)


def run_autocomplete(args: argparse.Namespace) -> int:
    """``lae autocomplete <action>``: the names tables of autocomplete (issue #304).

    Logs go to stderr: stdout carries only the summary."""
    configure_logging(get_settings().log_level, stream=sys.stderr)
    return autocomplete_cli.run(args)


def run_sidecar(args: argparse.Namespace) -> int:
    """``lae sidecar <action>``: manage the sidecar datasets (Phase 2, Step 2.14)."""
    return sidecar_cli.run(args)


def run_relabel(args: argparse.Namespace) -> int:
    """``lae relabel``: recompute the stored labels under ``Settings.label_language``, or
    ``--check`` them.

    Exit 0 when nothing is left undone (``complete``); 1 when rows were locked through every retry,
    a sidecar file could not be used, a check found a difference, or the run failed or was
    interrupted. Batches committed before that stay; the command is run again.
    """
    from lae.bootstrap.common import print_summary
    from lae.labels.check import check
    from lae.labels.relabel import relabel

    if args.sample is not None and not args.check:
        print("lae relabel: --sample needs --check", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if args.check and (args.dry_run or args.report is not None):
        print("lae relabel: --check takes no --dry-run or --report", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    settings = get_settings()
    url, language = settings.database_url, settings.label_language
    configure_logging(settings.log_level, stream=sys.stderr)
    try:
        if args.check:
            summary = asyncio.run(check(url, language, sample=args.sample, batch=args.batch))
        else:
            summary = asyncio.run(
                relabel(
                    url,
                    language,
                    dry_run=args.dry_run,
                    since=args.since,
                    if_stale=args.if_stale,
                    batch=args.batch,
                    report_path=args.report,
                )
            )
    except KeyboardInterrupt:
        print("lae relabel: interrupted; run the command again", file=sys.stderr)
        return EXIT_FAILED
    except Exception as error:
        print(f"lae relabel: {type(error).__name__}: {error}", file=sys.stderr)
        return EXIT_FAILED
    print_summary(summary)
    if summary["complete"]:
        return 0
    for dataset_id, dataset in summary["sidecars"].items():
        if "error" in dataset:
            print(
                f"lae relabel: {dataset_id}: {dataset['error']}; put the file back, or load the "
                "dataset again (lae sidecar load), then run the command again",
                file=sys.stderr,
            )
    if summary.get("skipped_locked"):
        print(
            f"lae relabel: {summary['skipped_locked']} rows were locked by other transactions; "
            "run the command again",
            file=sys.stderr,
        )
    if summary.get("differences"):
        print(
            f"lae relabel: {summary['differences']} of {summary['checked']} rows are not what this "
            "code would write; run lae relabel",
            file=sys.stderr,
        )
    return EXIT_FAILED


def run_import(args: argparse.Namespace) -> int:
    """``lae import <format> <path> --stage --user <who>``: stage a batch import (Step 2.15).

    Logs go to stderr: stdout carries only the summary's JSON object."""
    settings = get_settings()
    configure_logging(settings.log_level, stream=sys.stderr)
    return import_cli.run(args)


def run_backup(args: argparse.Namespace) -> int:
    """``lae backup run|verify|list``: pgBackRest backups and the restore check (Step 2.19)."""
    configure_logging(get_settings().log_level, stream=sys.stderr)
    return backup_cli.run(args)


def run_export(args: argparse.Namespace) -> int:
    """``lae export loud --out <dir>``: the preservation export (Step 2.19)."""
    configure_logging(get_settings().log_level, stream=sys.stderr)
    return export_cli.run(args)


def run_api(args: argparse.Namespace) -> int:
    """``lae api``: serve ``create_app(settings)`` with uvicorn until interrupted."""
    settings = get_settings()
    configure_logging(settings.log_level)
    try:
        app = create_app(settings)
    except AuthConfigError as exc:
        print(f"lae api: refusing to start: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    uvicorn.run(
        app,
        host=settings.api_host,
        port=settings.api_port,
        log_config=None,  # keep the JSON logging configured above
        log_level=settings.log_level,
        access_log=False,  # RequestContextMiddleware logs each request with its request_id
        server_header=False,
    )
    return 0


def _import_process_module(module_name: str) -> ModuleType | None:
    """Import ``module_name``; return ``None`` only if that module (or a parent) is missing."""
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        missing = exc.name or ""
        if module_name == missing or module_name.startswith(missing + "."):
            return None
        raise


def run_process(command: str, argv: Sequence[str] = ()) -> int:
    """Run ``main(settings)`` of the module behind a long-running process command.

    A command in ``PROCESS_ARGUMENTS`` gets ``argv``, its arguments, as well.
    """
    module_name, step = PROCESS_MODULES[command]
    module = _import_process_module(module_name)
    if module is None:
        return not_implemented(command, step)
    settings: Settings = get_settings()
    configure_logging(settings.log_level)
    if command in PROCESS_ARGUMENTS:
        result = module.main(settings, list(argv))
    else:
        result = module.main(settings)
    if inspect.iscoroutine(result):
        result = asyncio.run(result)
    return 0 if result is None else int(result)


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "api": run_api,
    "migrate": run_migrate,
    "bootstrap": run_bootstrap,
    "vocab": run_vocab,
    "relabel": run_relabel,
    "import": run_import,
    "sidecar": run_sidecar,
    "autocomplete": run_autocomplete,
    "qlever": run_qlever,
    "backup": run_backup,
    "export": run_export,
}
"""Sub-commands implemented in this module; the others are in ``PROCESS_MODULES``."""


def main(argv: Sequence[str] | None = None) -> int:
    """Parse ``argv`` and run the selected sub-command; return the exit code."""
    raw = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(raw)
    command: str = args.command
    handler = HANDLERS.get(command)
    if handler is not None:
        return handler(args)
    if command in PROCESS_MODULES:
        return run_process(command, raw[raw.index(command) + 1 :])
    return not_implemented(command, NOT_IMPLEMENTED[command])


if __name__ == "__main__":
    raise SystemExit(main())
