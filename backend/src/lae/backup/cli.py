"""``lae backup run|verify|list``: backups from the command line (Phase 2 Step 2.19).

``run`` and ``verify`` do what the scheduler's jobs do, in this process, under the same backup
lock (exit ``EXIT_BUSY`` at once when another run holds it). They write the ``backup_jobs`` row
and an ``admin_audit_log`` entry with the operator's login name, print the finished row as JSON
on stdout and its log on stderr, and exit 0 when the run succeeded, 1 when it failed. ``list``
prints the newest rows as JSON Lines.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from typing import Any, Final

import orjson

from lae.backup import jobs
from lae.backup.pgbackrest import BACKUP_TYPES
from lae.db.models import BackupJob, BackupJobKind, BackupJobStatus
from lae.db.session import create_engine, create_sessionmaker
from lae.settings import Settings, get_settings

EXIT_FAILED: Final = 1
EXIT_NOT_CONFIGURED: Final = 2
EXIT_BUSY: Final = 4


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The sub-commands of ``lae backup``."""
    actions = parser.add_subparsers(dest="action", required=True, metavar="<action>")
    run = actions.add_parser("run", help="take a backup now")
    run.add_argument("--type", choices=BACKUP_TYPES, default="incr", help="default incr")
    run.add_argument("--reason", required=True, help="why (stored with the job)")
    verify = actions.add_parser(
        "verify", help="restore the newest backup into a scratch cluster and check it"
    )
    verify.add_argument("--reason", default="lae backup verify", help="why (stored with the job)")
    listing = actions.add_parser("list", help="print the newest jobs as JSON Lines")
    listing.add_argument("--limit", type=int, default=20)


def as_json(job: BackupJob, *, log: bool = False) -> dict[str, Any]:
    """A row as JSON (with its log if asked)."""
    value: dict[str, Any] = {
        "id": str(job.id),
        "kind": job.kind.value,
        "status": job.status.value,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "location": job.location,
        "checksum": job.checksum,
        "reason": job.reason,
        "details": job.details,
    }
    if log:
        value["log"] = job.log
    return value


def _print(value: Any) -> None:
    sys.stdout.write(orjson.dumps(value, default=str).decode() + "\n")


async def _run(args: argparse.Namespace, settings: Settings) -> int:
    engine = create_engine(settings.database_url)
    sessions = create_sessionmaker(engine)
    try:
        if args.action == "list":
            for job in await jobs.list_jobs(sessions, args.limit):
                _print(as_json(job))
            return 0
        if not settings.backup_stanza:
            print("lae backup: LAE_BACKUP_STANZA is not set", file=sys.stderr)
            return EXIT_NOT_CONFIGURED
        lock = await jobs.try_backup_lock(engine)
        if lock is None:
            print("lae backup: another backup or verify run is in progress", file=sys.stderr)
            return EXIT_BUSY
        async with lock:
            if args.action == "run":
                job = await jobs.run_backup(
                    settings,
                    sessions,
                    kind=BackupJobKind.ON_DEMAND,
                    backup_type=args.type,
                    reason=args.reason,
                    trigger="cli",
                    operator=getpass.getuser(),
                )
            else:
                job = await jobs.run_verify(
                    settings,
                    sessions,
                    reason=args.reason,
                    trigger="cli",
                    operator=getpass.getuser(),
                )
        sys.stderr.write(job.log or "")
        _print(as_json(job))
        return 0 if job.status is BackupJobStatus.SUCCEEDED else EXIT_FAILED
    finally:
        await engine.dispose()


def run(args: argparse.Namespace) -> int:
    """``lae backup <action>``."""
    return asyncio.run(_run(args, get_settings()))
