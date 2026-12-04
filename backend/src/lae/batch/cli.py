"""``lae import jsonld|csv <path> --stage --user <email|uuid>`` (Step 2.15; contract 2.15 §2.6).

Stages a batch import in-process (``lae.batch.importing.stage_import``) and prints one JSON object
on stdout: ``{batch_id, items, by_kind, by_severity, duplicates, path}``, where ``path`` opens the
Batch Staging Wizard on it. Committing is ``POST /api/batches/{id}/commit`` or the wizard, so
``--stage`` is required (without it argparse exits 2). ``--user`` names an existing, active user
by e-mail or id; its principal (``via = "cli"``) must hold ``publish``.

Exit 0 when the batch is staged, whatever its items' diagnostics; 1 for an unknown user, or with
``{code, params}`` on stderr for a request-level error (``LAE-AUTH-001``, ``LAE-IMPORT-001`` to
``-003``, ``LAE-BATCH-003``): nothing was staged.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.auth import CurrentUser
from lae.auth.permissions import user_principal
from lae.db.models import User
from lae.settings import Settings, get_settings

EXIT_FAILED: Final = 1

FORMATS: Final = ("jsonld", "csv")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The arguments of ``lae import``."""
    parser.add_argument("format", choices=FORMATS, help="jsonld or csv")
    parser.add_argument(
        "path",
        type=Path,
        help="jsonld: a .json/.jsonl/.ndjson file (.gz ok) or a directory; csv: one .csv file",
    )
    parser.add_argument("--mapping", type=Path, help="the CSV mapping (YAML or JSON; csv only)")
    parser.add_argument(
        "--stage",
        action="store_true",
        required=True,
        help="stage the import (required: commit with the wizard or the API)",
    )
    parser.add_argument("--user", required=True, help="the staging user's e-mail or id")


async def _principal(session: AsyncSession, name: str) -> CurrentUser | None:
    try:
        wanted = select(User).where(User.id == UUID(name))
    except ValueError:
        wanted = select(User).where(func.lower(User.email) == name.lower())
    user = (await session.scalars(wanted.where(User.is_active))).first()
    if user is None:
        return None
    return await user_principal(session, user, "cli")


async def _stage(args: argparse.Namespace, settings: Settings) -> dict[str, Any] | None:
    from lae.batch.importing import import_batch, import_summary, stage_import
    from lae.batch.sources import ImportSource
    from lae.db.session import create_engine, create_sessionmaker

    engine = create_engine(settings.database_url)
    try:
        sessions = create_sessionmaker(engine)
        async with sessions() as session:
            user = await _principal(session, args.user)
        if user is None:
            return None
        mapping = None if args.mapping is None else args.mapping.read_bytes()
        batch_id = await stage_import(
            args.format,
            ImportSource.from_path(args.path, args.format),
            user,
            mapping=mapping,
            sessions=sessions,
            settings=settings,
        )
        async with sessions() as session:
            summary = await import_summary(session, await import_batch(session, batch_id))
    finally:
        await engine.dispose()
    return {
        "batch_id": str(batch_id),
        "items": summary.items,
        "by_kind": summary.by_kind,
        "by_severity": summary.by_severity,
        "duplicates": summary.duplicates,
        "path": f"/import?batch={batch_id}",
    }


def run(args: argparse.Namespace) -> int:
    """Stage the import and print its summary; return the exit code (module docstring)."""
    settings = get_settings()
    try:
        found = asyncio.run(_stage(args, settings))
    except ApiError as error:
        print(json.dumps({"code": error.code, "params": error.params}), file=sys.stderr)
        return EXIT_FAILED
    except OSError as error:
        print(f"lae import: {error}", file=sys.stderr)
        return EXIT_FAILED
    if found is None:
        print(f"lae import: no active user {args.user!r}", file=sys.stderr)
        return EXIT_FAILED
    print(json.dumps(found, sort_keys=True))
    return 0
