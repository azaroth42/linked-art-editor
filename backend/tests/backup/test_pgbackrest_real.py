"""Backup, verify and point-in-time recovery with a real pgBackRest (Step 2.19), local only.

Needs ``pgbackrest`` on ``PATH`` and ``LAE_TEST_PGBACKREST_PORT``, a free port of your slot
(docs/agent-workflow.md) for the throwaway source cluster; skipped otherwise, and never run in
CI (no pgBackRest on the runner). Everything lives in one short directory under ``/tmp``: the
source cluster (``initdb``, WAL archived to the repository with ``archive-push``), the
repository, pgBackRest's configuration, lock and log directories, and the point-in-time copy.
Both clusters are stopped (by their data directory) and the directory removed at the end.

The test is the Verify of the guide: ``lae``'s own backup job makes a full backup of the source
cluster, the verify job restores it into its scratch cluster and checks it, then a row is
deleted and a restore to a moment before the delete brings it back.
"""

from __future__ import annotations

import asyncio
import getpass
import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from lae.backup import jobs
from lae.backup.scratch import PREFIX, ScratchError, pg_binary
from lae.db.migrate import upgrade
from lae.db.models import BackupJobKind, BackupJobStatus
from lae.settings import Settings
from tests.backup.conftest import TEMPLATE_RECORDS, _insert_records, _prepare_template, free_port

PORT_ENV = "LAE_TEST_PGBACKREST_PORT"
STANZA = "lae-real"
DATABASE = "lae_pgbackrest_real"
PGBACKREST = shutil.which("pgbackrest")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(PGBACKREST is None, reason="pgbackrest is not installed"),
    pytest.mark.skipif(not os.environ.get(PORT_ENV), reason=f"{PORT_ENV} is not set"),
]


def _run(argv: list[str], *, timeout: float = 600) -> str:
    result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode != 0:
        raise AssertionError(
            f"{' '.join(argv)} failed ({result.returncode}):\n{result.stdout}\n{result.stderr}"
        )
    return result.stdout


class Drill:
    """The throwaway source cluster, its pgBackRest repository and configuration."""

    def __init__(self, root: Path, port: int) -> None:
        settings = Settings()
        self.initdb = pg_binary("initdb", settings)
        self.pg_ctl = pg_binary("pg_ctl", settings)
        self.root = root
        self.port = port
        self.user = getpass.getuser()
        self.data = root / "source"
        self.config = root / "pgbackrest.conf"
        self.started: list[Path] = []

    def pgbackrest(self, *args: str) -> str:
        assert PGBACKREST is not None
        return _run([PGBACKREST, f"--config={self.config}", f"--stanza={STANZA}", *args])

    def create(self) -> None:
        for name in ("repo", "log", "lock", "spool"):
            (self.root / name).mkdir(mode=0o700)
        self.config.write_text(
            "[global]\n"
            f"repo1-path={self.root / 'repo'}\n"
            "repo1-retention-full=2\n"
            f"log-path={self.root / 'log'}\n"
            f"lock-path={self.root / 'lock'}\n"
            f"spool-path={self.root / 'spool'}\n"
            "start-fast=y\n"
            "log-level-console=info\n"
            "log-level-file=detail\n"
            f"\n[{STANZA}]\n"
            f"pg1-path={self.data}\n"
            f"pg1-port={self.port}\n"
            f"pg1-socket-path={self.root}\n"
        )
        _run(
            [
                self.initdb,
                "-D",
                str(self.data),
                "-U",
                self.user,
                "--auth=trust",
                "--no-sync",
                "-E",
                "UTF8",
                "--locale=C",
            ]
        )
        archive = f"{PGBACKREST} --config={self.config} --stanza={STANZA} archive-push %p"
        with (self.data / "postgresql.conf").open("a") as conf:
            conf.write(
                "\n# test_pgbackrest_real\n"
                f"port = {self.port}\n"
                "listen_addresses = '127.0.0.1'\n"
                f"unix_socket_directories = '{self.root}'\n"
                "wal_level = replica\n"
                "archive_mode = on\n"
                f"archive_command = '{archive}'\n"
                "archive_timeout = 60\n"
                "fsync = off\n"
            )
        self.start(self.data)

    def start(self, data: Path, *options: str) -> None:
        argv = [self.pg_ctl, "-D", str(data), "-l", str(data.parent / f"{data.name}.log"), "-w"]
        if options:
            argv += ["-o", " ".join(options)]
        self.started.append(data)
        _run([*argv, "start"])

    def stop_all(self) -> None:
        for data in reversed(self.started):
            subprocess.run(
                [self.pg_ctl, "-D", str(data), "-m", "immediate", "-w", "stop"],
                capture_output=True,
                timeout=120,
                check=False,
            )

    def url(self, port: int | None = None) -> str:
        return f"postgresql+asyncpg://{self.user}@127.0.0.1:{port or self.port}/{DATABASE}"

    async def connect(self, port: int | None = None) -> asyncpg.Connection:
        return await asyncpg.connect(
            host="127.0.0.1", port=port or self.port, user=self.user, database=DATABASE
        )


@pytest.fixture
def drill() -> Iterator[Drill]:
    port = int(os.environ[PORT_ENV])
    try:
        pg_binary("initdb", Settings())
    except ScratchError as error:
        pytest.skip(f"PostgreSQL server programs not found: {error}")
    # Resolved (/tmp is /private/tmp on macOS): pgBackRest compares pg1-path with the server's
    # data_directory.
    root = Path(tempfile.mkdtemp(prefix="lae-pgbr-", dir="/tmp")).resolve()
    root.chmod(0o700)
    made = Drill(root, port)
    try:
        yield made
    finally:
        made.stop_all()
        shutil.rmtree(root, ignore_errors=True)


async def test_backup_verify_and_point_in_time_recovery(drill: Drill) -> None:
    drill.create()
    await _prepare_template(drill.port, drill.user, DATABASE)
    upgrade("head", database_url=drill.url())
    await _insert_records(drill.port, drill.user, DATABASE)
    drill.pgbackrest("stanza-create")
    drill.pgbackrest("check")

    scratch = drill.root / "scratch"
    scratch.mkdir(mode=0o700)
    settings = Settings(
        database_url=drill.url(),
        env="test",
        qlever_url=None,
        backup_stanza=STANZA,
        backup_command=PGBACKREST,
        backup_config=drill.config,
        backup_scratch_dir=scratch,
        backup_verify_port=free_port(),
        backup_verify_timeout_seconds=600,
    )
    engine = create_async_engine(settings.database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # lae's backup job: a full backup, found by its annotation, with the manifest's checksum.
        made = await jobs.run_backup(
            settings,
            sessions,
            kind=BackupJobKind.ON_DEMAND,
            backup_type="full",
            reason="real pgBackRest test",
            trigger="cli",
        )
        assert made.status is BackupJobStatus.SUCCEEDED, made.log
        details = made.details or {}
        assert details["type"] == "full"
        assert details["records"] == TEMPLATE_RECORDS
        assert made.checksum is not None and made.checksum.startswith("sha256:")
        assert made.location == f"repo1:{STANZA}/{details['label']}"
        info = json.loads(drill.pgbackrest("--output=json", "info"))
        [backup] = info[0]["backup"]
        assert backup["label"] == details["label"]
        assert backup["annotation"] == {"lae-job": str(made.id)}

        # The verify job: restore into its scratch cluster, count, compare the schema, clean up.
        verified = await jobs.run_verify(settings, sessions, reason="real", trigger="cli")
        assert verified.status is BackupJobStatus.SUCCEEDED, verified.log
        checked = verified.details or {}
        assert checked["label"] == details["label"]
        assert checked["restored_records"] == TEMPLATE_RECORDS
        assert checked["records_match"] is True
        assert checked["cleanup"] == "removed"
        assert not list(scratch.glob(PREFIX + "*"))
    finally:
        await engine.dispose()

    # Point-in-time recovery: a row written after the backup, then deleted, comes back.
    connection = await drill.connect()
    try:
        await connection.execute("CREATE TABLE pitr_drill (id integer PRIMARY KEY, note text)")
        await connection.execute("INSERT INTO pitr_drill VALUES (1, 'keep me')")
        await asyncio.sleep(1.1)
        target = await connection.fetchval("SELECT clock_timestamp()::text")
        await asyncio.sleep(1.1)
        await connection.execute("DELETE FROM pitr_drill WHERE id = 1")
        assert await connection.fetchval("SELECT count(*) FROM pitr_drill") == 0
    finally:
        await connection.close()
    drill.pgbackrest("check")  # switches the WAL segment and waits until it is archived

    restored = drill.root / "pitr"
    restored.mkdir(mode=0o700)
    drill.pgbackrest(
        f"--pg1-path={restored}",
        "--type=time",
        f"--target={target}",
        "--target-action=promote",
        "--archive-mode=off",
        f"--lock-path={drill.root / 'lock-restore'}",
        "restore",
    )
    pitr_port = free_port()
    drill.start(
        restored,
        f"-c port={pitr_port}",
        f"-c unix_socket_directories={drill.root}",
        "-c archive_mode=off",
    )
    connection = await drill.connect(pitr_port)
    try:
        rows = await connection.fetch("SELECT id, note FROM pitr_drill")
        assert [tuple(row) for row in rows] == [(1, "keep me")]
        assert await connection.fetchval("SELECT count(*) FROM records") == TEMPLATE_RECORDS
    finally:
        await connection.close()
