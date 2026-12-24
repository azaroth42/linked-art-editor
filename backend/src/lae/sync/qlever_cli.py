"""``lae qlever <action>``: blue/green QLever rebuilds by hand (Step 2.18 §2.8; scaffolding).

``rebuild [--reason R]``
    Request a rebuild (``trigger = manual``) and run it in the foreground to its next resting
    point: the swap (the scheduler's ``rebuild_if_needed`` stops the previous index after its
    grace), a wait for the previous index to stop, or ``failed``. ``SIGINT``/``SIGTERM`` stop it
    between phases and batches; the phase stays and the next run resumes it.
``status [--json]``
    The active and previous index, the current or last rebuild, and the stop command of every
    server a rebuild manages (a legacy index's command needs its name: the operator started it).
``rollback``
    Make the previous index active again (``LAE-QLEVER-014`` when it cannot be). Says first
    when search will not work on it (another search version, ADR-0074).
``abandon``
    Give up the rebuild before its swap (green stopped, its files removed).
``audit [--sample N] [--repair]``
    The consistency audit (``lae.sync.audit``); prints its summary, and exits 1 when a record
    differs. ``--repair`` also adds an outbox event for each record that differs, so that the sync
    worker writes it to the index again (still exit 1: run the audit again to see the result).

Exit codes: 0; 1 a ``RebuildError`` (printed as code and params on stderr; also a rebuild that
ended ``failed``); 2 not configured (``LAE-QLEVER-002``) or an unreadable ``qlever_active``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shlex
import signal
import sys
from typing import Any, Final

import asyncpg

from lae.bootstrap.common import asyncpg_dsn
from lae.bootstrap.index import stop_command
from lae.rdf.search_form import SEARCH_VERSION
from lae.settings import Settings, get_settings
from lae.sync.active import ActiveIndexError, IndexClients, client_for, read_active
from lae.sync.qlever_client import QLeverError
from lae.sync.rebuild import (
    BEFORE_SWAP,
    NOT_CONFIGURED,
    RebuildError,
    RebuildPhase,
    abandon,
    read_previous,
    read_state,
    request_rebuild,
    rollback,
    run_rebuild,
)
from lae.sync.search_graph import read_search_version

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_CONFIG_ERROR: Final = 2

SUBCOMMANDS: Final[dict[str, str]] = {
    "rebuild": "Request a blue/green QLever rebuild and run it in the foreground.",
    "status": "Show the active and previous index, the rebuild, and the stop commands.",
    "rollback": "Make the previous QLever index active again.",
    "abandon": "Give up the rebuild before its swap.",
    "audit": "Compare a sample of records with the active QLever index.",
}


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the ``qlever`` actions and their options to ``parser``."""
    sub = parser.add_subparsers(dest="action", required=True, metavar="<action>")
    rebuild = sub.add_parser("rebuild", help=SUBCOMMANDS["rebuild"])
    rebuild.add_argument("--reason", default=None, help="why (kept in the audit log)")
    status = sub.add_parser("status", help=SUBCOMMANDS["status"])
    status.add_argument("--json", action="store_true", help="print JSON")
    sub.add_parser("rollback", help=SUBCOMMANDS["rollback"])
    sub.add_parser("abandon", help=SUBCOMMANDS["abandon"])
    audit = sub.add_parser("audit", help=SUBCOMMANDS["audit"])
    audit.add_argument("--sample", type=int, default=500, help="records to compare (500)")
    audit.add_argument(
        "--repair",
        action="store_true",
        help="have the sync worker write each record that differs to the index again",
    )


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, default=str, sort_keys=True))


async def _connect(settings: Settings) -> asyncpg.Connection:
    conn: asyncpg.Connection = await asyncpg.connect(asyncpg_dsn(settings.database_url))
    return conn


def _control(settings: Settings) -> Any:
    from lae.sync.control import QLeverControl

    return QLeverControl.create(settings)


async def _rebuild(settings: Settings, reason: str | None) -> int:
    control = _control(settings)
    conn = await _connect(settings)
    try:
        state = await request_rebuild(conn, trigger="manual", actor=None, reason=reason)
    finally:
        await conn.close()
    print(f"lae qlever rebuild: requested {state.id}", file=sys.stderr)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(number, stop.set)
    try:
        state = await run_rebuild(settings, control, should_stop=stop.is_set)
    finally:
        for number in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(number)
    _print(state.as_json())
    if state.phase == RebuildPhase.FAILED:
        error = state.error or {}
        print(f"lae qlever rebuild: {error.get('code')} {error.get('params')}", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


async def status(settings: Settings) -> dict[str, Any]:
    """The ``status`` answer: the indexes, the rebuild and the stop commands."""
    conn = await _connect(settings)
    try:
        active = await read_active(conn, settings)
        previous = await read_previous(conn)
        state = await read_state(conn)
    finally:
        await conn.close()
    commands: list[dict[str, Any]] = []

    def add(role: str, name: str | None, port: int | None, managed: bool) -> None:
        if port is None:
            return
        if managed and name is not None:
            commands.append(
                {
                    "role": role,
                    "name": name,
                    "port": port,
                    "stop": shlex.join(stop_command(name, port)),
                }
            )
        else:
            commands.append(
                {
                    "role": role,
                    "port": port,
                    "managed": False,
                    "stop": shlex.join(stop_command("<name>", port))
                    + "  # the name you started it with",
                }
            )

    if active.configured:
        add("active", active.name, active.port, active.managed)
    if previous is not None and previous.stopped_at is None:
        add("previous", previous.name, previous.port, previous.managed)
    elif previous is not None and not previous.managed:
        add("previous (left running: not started by a rebuild)", None, previous.port, False)
    if state is not None and state.phase in BEFORE_SWAP and state.name and state.port:
        add("green", state.name, state.port, True)
    return {
        "active": active.as_json(),
        "previous": None if previous is None else previous.as_json(),
        "rebuild": None if state is None else state.as_json(),
        "servers": commands,
    }


def _print_status(answer: dict[str, Any]) -> None:
    active = answer["active"]
    print(f"active: generation {active['generation']} {active['url'] or '(no QLever)'}")
    previous = answer["previous"]
    if previous is not None:
        print(
            f"previous: generation {previous['generation']} {previous['url']}"
            f" (stop after {previous['stop_after']}, stopped {previous['stopped_at']})"
        )
    rebuild = answer["rebuild"]
    if rebuild is not None:
        error = rebuild["error"]
        print(
            f"rebuild {rebuild['id']}: {rebuild['phase']}"
            + (f" {error['code']} {error['params']}" if error else "")
        )
    for server in answer["servers"]:
        print(f"{server['role']} on port {server['port']}: {server['stop']}")


async def search_warning(conn: asyncpg.Connection, settings: Settings) -> str | None:
    """What a rollback does to faceted search, if the previous index lacks this code's search
    triples (ADR-0074): the rollback itself does not look at them. ``None`` when they are current,
    or there is no index to ask (``rollback`` then refuses, and says why)."""
    previous = await read_previous(conn)
    if previous is None or previous.stopped_at is not None:
        return None
    try:
        async with client_for(previous.index(), settings) as client:
            version = await read_search_version(client)
    except QLeverError:
        return None
    if version == SEARCH_VERSION:
        return None
    return (
        f"the previous index has search version {version or '(none)'}, this code needs "
        f"{SEARCH_VERSION}: search answers LAE-SEARCH-007 until the next rebuild"
    )


async def _rollback(settings: Settings) -> int:
    control = _control(settings)
    conn = await _connect(settings)
    try:
        if warning := await search_warning(conn, settings):
            print(f"lae qlever rollback: {warning}", file=sys.stderr)
        index = await rollback(conn, settings, control, actor=None)
    finally:
        await conn.close()
    _print(index.as_json())
    return EXIT_OK


async def _abandon(settings: Settings) -> int:
    control = _control(settings)
    conn = await _connect(settings)
    try:
        state = await abandon(conn, settings, control, actor=None)
    except LookupError as error:
        print(f"lae qlever abandon: {error}", file=sys.stderr)
        return EXIT_FAILED
    finally:
        await conn.close()
    _print(state.as_json())
    return EXIT_OK


async def _audit(settings: Settings, sample: int, repair: bool = False) -> int:
    from lae.curation.referrers import ReferrersUnavailable
    from lae.db.session import create_engine, create_sessionmaker
    from lae.sync.audit import audit_index

    engine = create_engine(settings)
    try:
        summary = await audit_index(
            create_sessionmaker(engine), IndexClients(settings), sample=sample, repair=repair
        )
    except ReferrersUnavailable as error:
        print(f"lae qlever audit: {error.reason}", file=sys.stderr)
        return EXIT_CONFIG_ERROR if error.reason == "qlever_not_configured" else EXIT_FAILED
    finally:
        await engine.dispose()
    _print(summary.as_json())
    return EXIT_OK if summary.mismatched == 0 else EXIT_FAILED


async def _run(settings: Settings, args: argparse.Namespace) -> int:
    action: str = args.action
    if action == "rebuild":
        return await _rebuild(settings, args.reason)
    if action == "status":
        answer = await status(settings)
        if args.json:
            _print(answer)
        else:
            _print_status(answer)
        return EXIT_OK
    if action == "rollback":
        return await _rollback(settings)
    if action == "abandon":
        return await _abandon(settings)
    return await _audit(settings, args.sample, args.repair)


def run(args: argparse.Namespace, settings: Settings | None = None) -> int:
    """``lae qlever <action>``; returns the exit code."""
    settings = settings or get_settings()
    try:
        return asyncio.run(_run(settings, args))
    except RebuildError as error:
        print(
            f"lae qlever {args.action}: {error.code} {json.dumps(error.params, default=str)}",
            file=sys.stderr,
        )
        return EXIT_CONFIG_ERROR if error.code == NOT_CONFIGURED else EXIT_FAILED
    except ActiveIndexError as error:
        print(f"lae qlever {args.action}: sync_state.qlever_active: {error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
