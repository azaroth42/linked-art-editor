"""The verify job's scratch PostgreSQL cluster: created, started, checked, always removed.

A scratch cluster lives in one new directory ``<LAE_BACKUP_SCRATCH_DIR>/lae-verify-<random>``
(mode 0700, created by this process's user) that holds everything of it:

- ``initdb/``: a fresh cluster made by ``initdb --auth=trust``, used only for its
  ``postgresql.conf``, ``pg_hba.conf`` and ``pg_ident.conf``. The restored data directory does not
  necessarily contain configuration files (Debian keeps them in ``/etc``), and when it does
  they are the production server's (its port, its ``archive_command``); the scratch cluster
  never reads them.
- ``data/``: what ``pgbackrest restore`` writes.
- the Unix socket ``.s.PGSQL.<port>``, in the directory itself (a socket path must stay under
  about 100 bytes, so a long ``LAE_BACKUP_SCRATCH_DIR`` is refused). The cluster listens on no
  TCP address (``listen_addresses=''``), so trust authentication is reachable only through this
  0700 directory.
- ``postgres.log``: the server's log, whose tail goes into the job's log when the start fails.
- ``lae-verify.json``: the marker that says this directory and its server belong to the verify
  job of this stanza.

The server is started with ``pg_ctl start -w`` and these settings on its command line, which
take precedence over every configuration file, ``postgresql.auto.conf`` included:
``config_file``, ``hba_file``, ``ident_file`` (from ``initdb/``), ``port``,
``listen_addresses=''``, ``unix_socket_directories``, ``archive_mode=off`` (a promoted copy of
production must never push WAL into the production repository), ``hot_standby=off`` (no
connection before recovery has finished, and no check of ``max_connections`` and friends
against the primary's), ``fsync=off`` and ``logging_collector=off``.

**The port.** ``LAE_BACKUP_VERIFY_PORT`` names the socket file. The job refuses to start when
anything accepts connections on that port on the loopback addresses, cannot bind it, or a
socket file for it exists in the usual socket directories: a scratch cluster never shares a port
with a running server, even though it listens on no TCP address itself.

**Cleanup.** ``cleanup`` stops the server with ``pg_ctl stop -m immediate`` (its data is thrown
away) and removes the directory. The job calls it in a ``finally`` and runs it in a thread that
cancellation cannot interrupt, so a failed or cancelled job removes its cluster too. Only a
process killed outright leaves one behind; the next verify run's ``sweep`` stops and removes
every directory that carries this stanza's marker, and nothing else.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shlex
import shutil
import socket
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from lae.backup.log import JobLog
from lae.backup.process import CommandNotFoundError, run_command
from lae.settings import Settings

PREFIX: Final = "lae-verify-"
MARKER: Final = "lae-verify.json"
INITDB_TIMEOUT_SECONDS: Final = 300.0
STOP_TIMEOUT_SECONDS: Final = 60
DEBIAN_LIB: Final = "/usr/lib/postgresql"
SOCKET_DIRECTORIES: Final = ("/tmp", "/var/run/postgresql", "/run/postgresql")
LOG_TAIL_LINES: Final = 40
MAX_SOCKET_PATH: Final = 100
"""Unix socket paths are limited to 104 bytes on macOS, 108 on Linux."""


class ScratchError(Exception):
    """The scratch cluster could not be made or started; the message is for the job's log."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def pg_binary(name: str, settings: Settings) -> str:
    """A PostgreSQL program: ``LAE_BACKUP_PG_BIN_DIR``, ``PATH``, ``pg_config``, Debian's dirs."""
    if settings.backup_pg_bin_dir is not None:
        candidate = settings.backup_pg_bin_dir / name
        if not candidate.is_file():
            raise ScratchError(f"{candidate} does not exist", "pg_binary_missing")
        return str(candidate)
    found = shutil.which(name)
    if found is not None:
        return found
    pg_config = shutil.which("pg_config")
    if pg_config is not None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            bindir = subprocess.run(
                [pg_config, "--bindir"], capture_output=True, text=True, timeout=10, check=True
            ).stdout.strip()
            candidate = Path(bindir) / name
            if candidate.is_file():
                return str(candidate)
    # Debian and Ubuntu keep the server programs out of PATH, one directory per major version.
    debian = sorted(
        Path(DEBIAN_LIB).glob(f"*/bin/{name}"),
        key=lambda path: int(path.parts[-3]) if path.parts[-3].isdigit() else -1,
    )
    if debian:
        return str(debian[-1])
    raise ScratchError(
        f"{name} not found (set LAE_BACKUP_PG_BIN_DIR to the server's bin directory)",
        "pg_binary_missing",
    )


def port_in_use(port: int) -> bool:
    """Whether something serves on ``port`` (loopback TCP, or a PostgreSQL socket file)."""
    for directory in SOCKET_DIRECTORIES:
        if os.path.exists(os.path.join(directory, f".s.PGSQL.{port}")):
            return True
    for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.5)
            try:
                if probe.connect_ex((address, port)) == 0:
                    return True
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def _stop_and_remove(root: Path, pg_ctl: str | None) -> list[str]:
    """Stop the server of ``root/data`` if it runs, remove ``root``; return what was done."""
    done: list[str] = []
    data = root / "data"
    if (data / "postmaster.pid").exists() and pg_ctl is not None:
        result = subprocess.run(
            [
                pg_ctl,
                "-D",
                str(data),
                "-m",
                "immediate",
                "-w",
                "-t",
                str(STOP_TIMEOUT_SECONDS),
                "stop",
            ],
            capture_output=True,
            text=True,
            timeout=STOP_TIMEOUT_SECONDS + 10,
            check=False,
        )
        done.append(
            "scratch server stopped"
            if result.returncode == 0
            else f"pg_ctl stop exited {result.returncode}: {result.stderr.strip()[:500]}"
        )
    shutil.rmtree(root, ignore_errors=True)
    done.append("scratch directory removed" if not root.exists() else f"{root} not fully removed")
    return done


@dataclass
class ScratchCluster:
    """One scratch cluster's paths and how to reach it."""

    root: Path
    port: int
    user: str
    database: str
    initdb: str
    pg_ctl: str
    started: bool = False
    cleaned: bool = False

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def conf(self) -> Path:
        return self.root / "initdb"

    @property
    def socket_dir(self) -> Path:
        return self.root

    @property
    def server_log(self) -> Path:
        return self.root / "postgres.log"

    @classmethod
    async def create(
        cls, settings: Settings, *, stanza: str, user: str, database: str, log: JobLog
    ) -> ScratchCluster:
        """Check the port, make the directory and the ``initdb`` configuration cluster."""
        port = settings.backup_verify_port
        if await asyncio.to_thread(port_in_use, port):
            raise ScratchError(
                f"port {port} is in use: the verify job does not run beside another server "
                "(LAE_BACKUP_VERIFY_PORT)",
                "port_in_use",
            )
        initdb = pg_binary("initdb", settings)
        pg_ctl = pg_binary("pg_ctl", settings)
        base = settings.backup_scratch_dir or Path(tempfile.gettempdir())
        await asyncio.to_thread(base.mkdir, parents=True, exist_ok=True)
        socket_path = len(str(base)) + len(PREFIX) + 8 + len(f"/.s.PGSQL.{port}.lock") + 2
        if socket_path > MAX_SOCKET_PATH:
            raise ScratchError(
                f"LAE_BACKUP_SCRATCH_DIR {base} is too long for the cluster's Unix socket",
                "scratch_path_too_long",
            )
        root = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix=PREFIX, dir=base))
        cluster = cls(root, port, user, database, initdb, pg_ctl)
        try:
            await cluster._prepare(stanza, log)
        except BaseException:
            # Nothing runs yet: remove the directory, also when cancelled.
            await asyncio.shield(asyncio.to_thread(shutil.rmtree, root, True))
            raise
        return cluster

    async def _prepare(self, stanza: str, log: JobLog) -> None:
        marker = {
            "stanza": stanza,
            "port": self.port,
            "pid": os.getpid(),
            "created_at": datetime.now(UTC).isoformat(),
        }
        (self.root / MARKER).write_text(json.dumps(marker) + "\n", encoding="utf-8")
        self.data.mkdir(mode=0o700)
        log.note(f"scratch cluster in {self.root} on port {self.port}")
        try:
            result = await run_command(
                [
                    self.initdb,
                    "-D",
                    str(self.conf),
                    "-U",
                    self.user,
                    "--auth=trust",
                    "--no-sync",
                    "--encoding=UTF8",
                    "--locale=C",
                ],
                log=log,
                seconds=INITDB_TIMEOUT_SECONDS,
            )
        except CommandNotFoundError as error:
            raise ScratchError(str(error), "pg_binary_missing") from error
        if not result.ok:
            raise ScratchError("initdb failed", "initdb_failed")

    def server_options(self) -> str:
        """The ``pg_ctl -o`` string: every setting that overrides the restored configuration."""
        options = {
            "config_file": str(self.conf / "postgresql.conf"),
            "hba_file": str(self.conf / "pg_hba.conf"),
            "ident_file": str(self.conf / "pg_ident.conf"),
            "port": str(self.port),
            "listen_addresses": "",
            "unix_socket_directories": str(self.socket_dir),
            "archive_mode": "off",
            "hot_standby": "off",
            "fsync": "off",
            "logging_collector": "off",
            "cluster_name": "lae-verify",
        }
        return " ".join(shlex.quote(f"--{name}={value}") for name, value in options.items())

    async def start(self, *, log: JobLog, seconds: float) -> None:
        """``pg_ctl start -w``: recovery runs to the backup's consistent point, then promotes."""
        self.started = True
        result = await run_command(
            [
                self.pg_ctl,
                "-D",
                str(self.data),
                "-l",
                str(self.server_log),
                "-w",
                "-t",
                str(int(seconds)),
                "-o",
                self.server_options(),
                "start",
            ],
            log=log,
            seconds=seconds + 30,
        )
        if not result.ok:
            self.log_server_tail(log)
            raise ScratchError("the restored cluster did not start", "start_failed")

    def log_server_tail(self, log: JobLog) -> None:
        """Copy the last lines of the server's log into the job's log."""
        try:
            lines = self.server_log.read_text("utf-8", "replace").splitlines()
        except OSError:
            return
        log.note(f"last {min(len(lines), LOG_TAIL_LINES)} lines of the scratch server's log:")
        for line in lines[-LOG_TAIL_LINES:]:
            log.line(line)

    def cleanup_sync(self) -> list[str]:
        """Stop the server if it runs and remove the directory (blocking)."""
        done = _stop_and_remove(self.root, self.pg_ctl)
        self.cleaned = not self.root.exists()
        return done

    async def cleanup(self, log: JobLog) -> bool:
        """``cleanup_sync`` in a thread that cancellation cannot interrupt; return success."""
        task = asyncio.ensure_future(asyncio.to_thread(self.cleanup_sync))
        try:
            done = await asyncio.shield(task)
        except asyncio.CancelledError:
            done = await task
            for item in done:
                log.note(item)
            raise
        for item in done:
            log.note(item)
        return self.cleaned


async def sweep(settings: Settings, *, stanza: str, log: JobLog) -> int:
    """Stop and remove scratch clusters of this stanza left by a killed verify run."""
    base = settings.backup_scratch_dir or Path(tempfile.gettempdir())

    def run() -> list[str]:
        found: list[str] = []
        if not base.is_dir():
            return found
        try:
            pg_ctl: str | None = pg_binary("pg_ctl", settings)
        except ScratchError:
            pg_ctl = None
        for root in sorted(base.glob(PREFIX + "*")):
            marker = root / MARKER
            try:
                owner = json.loads(marker.read_text("utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(owner, dict) or owner.get("stanza") != stanza:
                continue
            found.append(f"left behind by an earlier run: {root}")
            found.extend(_stop_and_remove(root, pg_ctl))
        return found

    done = await asyncio.to_thread(run)
    for item in done:
        log.note(item)
    return sum(1 for item in done if item.startswith("left behind"))
