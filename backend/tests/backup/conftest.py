"""Fixtures of the Step 2.19 tests: a fake ``pgbackrest`` and a template PostgreSQL cluster.

``fake_settings`` points ``LAE_BACKUP_COMMAND`` at ``fake_pgbackrest.py`` (run by this Python)
with its state in the test's own directory. ``template_cluster`` builds, once per test process,
a stopped PostgreSQL data directory whose database has the test database's name, every
migration and three ``records`` rows; the fake's ``restore`` copies it into the verify job's
scratch cluster, so the verify tests start, query, stop and remove a real cluster. It is made
with this machine's ``initdb`` and ``pg_ctl`` (``lae.backup.scratch.pg_binary``) on a free
loopback port, and stopped and removed when the session ends.
"""

from __future__ import annotations

import asyncio
import getpass
import json
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from sqlalchemy.engine import make_url
from uuid_utils.compat import uuid7

from lae.backup.scratch import ScratchError, pg_binary
from lae.db.migrate import upgrade
from lae.settings import Settings

FAKE = Path(__file__).with_name("fake_pgbackrest.py")
INIT_SQL = Path(__file__).resolve().parents[3] / "deploy" / "postgres" / "init.sql"
TEMPLATE_RECORDS = 3
STANZA = "lae-test"
SECRET_ECHO = "Sup3r-S3cret-Cipher-Pass"


def free_port() -> int:
    """A TCP port nothing listens on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def fake_command() -> str:
    """``LAE_BACKUP_COMMAND`` running the fake with this interpreter."""
    return shlex.join([sys.executable, str(FAKE)])


@dataclass
class Fake:
    """The fake's state directory: its calls and its repository."""

    directory: Path

    def calls(self) -> list[list[str]]:
        path = self.directory / "calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def backups(self) -> list[dict[str, Any]]:
        path = self.directory / "backups.json"
        return json.loads(path.read_text()) if path.exists() else []

    def seed(self, label: str, kind: str = "full", *, error: bool = False) -> None:
        """Add a backup to the repository as if an earlier run had made it."""
        backups = self.backups()
        backups.append(
            {
                "label": label,
                "type": kind,
                "timestamp": {"start": 1_790_000_000, "stop": 1_790_000_010},
                "info": {"size": 10, "repository": {"size": 5}},
                "archive": {
                    "start": "000000010000000000000003",
                    "stop": "000000010000000000000003",
                },
                "database": {"id": 1, "repo-key": 1},
                "annotation": {},
                "error": error,
            }
        )
        (self.directory / "backups.json").write_text(json.dumps(backups))


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    """A fresh fake ``pgbackrest`` state for this test (``FAKE_PGBACKREST_DIR``)."""
    directory = tmp_path / "fake-pgbackrest"
    directory.mkdir()
    monkeypatch.setenv("FAKE_PGBACKREST_DIR", str(directory))
    for name in ("FAKE_PGBACKREST_FAIL", "FAKE_PGBACKREST_SLEEP", "FAKE_PGBACKREST_ECHO"):
        monkeypatch.delenv(name, raising=False)
    return Fake(directory)


@pytest.fixture
def scratch_base() -> Iterator[Path]:
    """A short directory for scratch clusters (a Unix socket path must stay short)."""
    base = Path(tempfile.mkdtemp(prefix="lae-bt-", dir="/tmp" if Path("/tmp").is_dir() else None))
    yield base
    shutil.rmtree(base, ignore_errors=True)


def backup_settings(db_url: str, scratch: Path, **overrides: Any) -> Settings:
    """Settings of a configured installation using the fake."""
    values: dict[str, Any] = {
        "database_url": db_url,
        "env": "test",
        "backup_stanza": STANZA,
        "backup_command": fake_command(),
        "backup_scratch_dir": scratch,
        "backup_verify_port": free_port(),
        "backup_verify_timeout_seconds": 120,
        "qlever_url": None,
    }
    values.update(overrides)
    return Settings(**values)


def _run(argv: list[str]) -> None:
    result = subprocess.run(argv, capture_output=True, text=True, timeout=300, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"{argv[0]} failed: {result.stdout}\n{result.stderr}")


async def _prepare_template(port: int, user: str, database: str) -> None:
    admin = await asyncpg.connect(host="127.0.0.1", port=port, user=user, database="postgres")
    try:
        await admin.execute(f'CREATE DATABASE "{database}"')
    finally:
        await admin.close()
    connection = await asyncpg.connect(host="127.0.0.1", port=port, user=user, database=database)
    try:
        await connection.execute(INIT_SQL.read_text())
    finally:
        await connection.close()


async def _insert_records(port: int, user: str, database: str) -> None:
    connection = await asyncpg.connect(host="127.0.0.1", port=port, user=user, database=database)
    try:
        for number in range(TEMPLATE_RECORDS):
            record_id = uuid7()
            uri = f"https://template.test/id/{record_id}"
            await connection.execute(
                "INSERT INTO records (id, uri, type, version, status, etag, data, context_version)"
                " VALUES ($1, $2, 'HumanMadeObject', 1, 'active', $3, $4::jsonb, 1)",
                record_id,
                uri,
                f"etag-{number}",
                json.dumps({"id": uri, "type": "HumanMadeObject"}),
            )
    finally:
        await connection.close()


@pytest.fixture(scope="session")
def template_cluster(db_url: str) -> Iterator[Path]:
    """A stopped data directory: the test database's name, every migration, three records."""
    settings = Settings(database_url=db_url)
    try:
        initdb, pg_ctl = pg_binary("initdb", settings), pg_binary("pg_ctl", settings)
    except ScratchError as error:
        pytest.skip(f"PostgreSQL server programs not found: {error}")
    url = make_url(db_url)
    user = url.username or getpass.getuser()
    database = url.database or user
    root = Path(tempfile.mkdtemp(prefix="lae-backup-template-"))
    data = root / "data"
    port = free_port()
    _run(
        [
            initdb,
            "-D",
            str(data),
            "-U",
            user,
            "--auth=trust",
            "--no-sync",
            "-E",
            "UTF8",
            "--locale=C",
        ]
    )
    options = (
        f"-c port={port} -c listen_addresses=127.0.0.1 "
        f"-c unix_socket_directories={root} -c fsync=off"
    )
    _run([pg_ctl, "-D", str(data), "-l", str(root / "server.log"), "-w", "-o", options, "start"])
    try:
        asyncio.run(_prepare_template(port, user, database))
        upgrade("head", database_url=f"postgresql+asyncpg://{user}@127.0.0.1:{port}/{database}")
        asyncio.run(_insert_records(port, user, database))
    finally:
        _run([pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"])
    yield data
    shutil.rmtree(root, ignore_errors=True)
