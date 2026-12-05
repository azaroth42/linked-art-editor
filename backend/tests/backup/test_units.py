"""Units of Step 2.19 without a database: the job log, pgBackRest's answers, the weekly schedule."""

from __future__ import annotations

import asyncio
import gzip
import os
import socket
import sys
from datetime import UTC, datetime, time
from pathlib import Path

import pytest

from lae.backup.jobs import FULL_JOB, INCREMENTAL_JOB, VERIFY_JOB, scheduler_jobs, schema_difference
from lae.backup.log import REDACTED, JobLog, redact
from lae.backup.pgbackrest import PgBackRest, PgBackRestError, label_type, parse_info
from lae.backup.process import CommandNotFoundError, run_command
from lae.backup.scratch import ScratchCluster, port_in_use
from lae.export.loud import _Output
from lae.scheduler.jobs import WeeklyAt
from lae.scheduler.main import registered_jobs
from lae.settings import Settings

SECRET = "s3cr3t-Pa55phrase"


# --- the log ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        f"--repo1-cipher-pass={SECRET}",
        f"repo1-cipher-pass={SECRET}",
        f"PGBACKREST_REPO1_CIPHER_PASS={SECRET}",
        f"PGBACKREST_REPO1_S3_KEY_SECRET={SECRET}",
        f"repo2-s3-key = {SECRET}",
        f"--repo1-s3-token={SECRET}",
        f"repo1-azure-key: {SECRET}",
        f'password="{SECRET}"',
        f"connecting to postgresql://lae:{SECRET}@db.example/lae",
    ],
)
def test_secrets_are_redacted(line: str) -> None:
    redacted = redact(line)
    assert SECRET not in redacted
    assert REDACTED in redacted


def test_named_secrets_and_ordinary_lines() -> None:
    assert redact(f"the value {SECRET} appears", (SECRET,)) == f"the value {REDACTED} appears"
    ordinary = "P00   INFO: backup command begin 2.57.0: --stanza=lae --type=incr"
    assert redact(ordinary) == ordinary
    assert redact("repo1-cipher-type=aes-256-cbc") == "repo1-cipher-type=aes-256-cbc"


def test_the_log_keeps_its_head_and_tail_and_counts_the_rest() -> None:
    log = JobLog(head_bytes=100, tail_bytes=200)
    for number in range(1000):
        log.line(f"line {number:04d}")
    text = log.text()
    assert text.startswith("line 0000\n")
    assert text.endswith("line 0999\n")
    assert "bytes of log omitted" in text
    assert len(text.encode()) < 400
    assert log.omitted > 0
    assert log.tail(2) == ["line 0998", "line 0999"]


def test_a_long_line_is_cut() -> None:
    log = JobLog()
    log.line("x" * 10_000)
    assert len(log.text()) < 4200


# --- commands -----------------------------------------------------------------------------------


async def test_a_command_s_output_is_logged_and_redacted() -> None:
    log = JobLog()
    script = f"import sys; print('repo1-cipher-pass={SECRET}'); print('err', file=sys.stderr)"
    result = await run_command([sys.executable, "-c", script], log=log, seconds=30)
    assert result.ok
    assert SECRET not in log.text()
    assert "err" in log.text()


async def test_a_command_past_its_deadline_is_stopped() -> None:
    log = JobLog()
    result = await run_command(
        [sys.executable, "-c", "import time; time.sleep(60)"], log=log, seconds=0.5
    )
    assert result.timed_out and not result.ok
    assert "stopped after" in log.text()


async def test_a_cancelled_command_does_not_outlive_its_task(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    script = (
        "import os, time, pathlib; "
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid())); time.sleep(60)"
    )
    task = asyncio.create_task(
        run_command([sys.executable, "-c", script], log=JobLog(), seconds=60)
    )
    for _ in range(100):
        if pid_file.exists() and pid_file.read_text():
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def test_a_missing_program_is_reported() -> None:
    with pytest.raises(CommandNotFoundError):
        await run_command(["/nonexistent/pgbackrest", "info"], log=JobLog(), seconds=5)


# --- pgBackRest ---------------------------------------------------------------------------------


def test_parse_info_reads_the_stanza_s_backups() -> None:
    document = [
        {"name": "other", "backup": [{"label": "x"}]},
        {
            "name": "lae",
            "backup": [
                {
                    "label": "20261204-010000F",
                    "type": "full",
                    "timestamp": {"start": 1_796_346_000, "stop": 1_796_346_060},
                    "info": {"size": 100, "repository": {"size": 40}},
                    "archive": {"start": "0001", "stop": "0002"},
                    "database": {"id": 1, "repo-key": 2},
                    "annotation": {"lae-job": "abc"},
                },
                {"label": "20261204-010000F_20261205-020000I", "error": True},
            ],
        },
    ]
    [full, incr] = parse_info(document, "lae")
    assert (full.label, full.type, full.size, full.repo_size, full.repo_key) == (
        "20261204-010000F",
        "full",
        100,
        40,
        2,
    )
    assert full.started_at == datetime.fromtimestamp(1_796_346_000, UTC)
    assert full.annotation == {"lae-job": "abc"}
    assert (incr.type, incr.error) == ("incr", True)
    with pytest.raises(PgBackRestError):
        parse_info(document, "missing")
    with pytest.raises(PgBackRestError):
        parse_info({"not": "a list"}, "lae")


def test_label_types() -> None:
    assert label_type("20261204-010000F") == "full"
    assert label_type("20261204-010000F_20261205-020000D") == "diff"
    assert label_type("20261204-010000F_20261205-020000I") == "incr"
    assert label_type("") is None


def test_restore_never_targets_the_server_s_paths(tmp_path: Path) -> None:
    settings = Settings(
        backup_stanza="lae",
        backup_command="sudo -n -u postgres /usr/bin/pgbackrest",
        backup_restore_command="/usr/bin/pgbackrest",
        backup_config=Path("/etc/pgbackrest/pgbackrest.conf"),
    )
    pgbackrest = PgBackRest(settings)
    argv = pgbackrest.restore_argv("20261204-010000F", tmp_path, tmp_path / "data")
    assert argv[0] == "/usr/bin/pgbackrest"  # the restore runs as this process's user
    assert argv[-1] == "restore"
    assert f"--pg1-path={tmp_path / 'data'}" in argv
    assert "--archive-mode=off" in argv
    assert "--type=immediate" in argv
    assert "--set=20261204-010000F" in argv
    assert f"--tablespace-map-all={tmp_path / 'tablespaces'}" in argv
    assert f"--lock-path={tmp_path / 'pgbackrest-lock'}" in argv
    [option] = [arg for arg in argv if arg.startswith("--recovery-option=restore_command=")]
    assert "--stanza=lae" in option and 'archive-get %f "%p"' in option
    assert "--config=/etc/pgbackrest/pgbackrest.conf" in argv


def test_pgbackrest_needs_a_stanza() -> None:
    with pytest.raises(PgBackRestError):
        PgBackRest(Settings(backup_stanza=None))


# --- the scratch cluster ------------------------------------------------------------------------


def test_the_scratch_server_overrides_every_dangerous_setting(tmp_path: Path) -> None:
    cluster = ScratchCluster(tmp_path, 5455, "lae", "lae", "initdb", "pg_ctl")
    options = cluster.server_options()
    for expected in (
        "--archive_mode=off",
        "--listen_addresses= ",
        "--hot_standby=off",
        "--port=5455",
        f"--config_file={tmp_path}/initdb/postgresql.conf",
        f"--hba_file={tmp_path}/initdb/pg_hba.conf",
        f"--unix_socket_directories={tmp_path}",
    ):
        assert expected in options, expected


def test_a_listening_port_is_in_use() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        assert port_in_use(port)


def test_schema_difference() -> None:
    expected = {"records": {"id", "uri"}, "backup_jobs": {"id", "details"}}
    found = {"records": {"id", "uri", "extra"}, "alembic_version": {"version_num"}, "x": {"y"}}
    missing, extra = schema_difference(found, expected)
    assert missing == ["backup_jobs"]
    assert extra == ["records.extra", "x"]


# --- the schedule -------------------------------------------------------------------------------


def test_weekly_at() -> None:
    sunday_one = WeeklyAt(6, time(1, 0))
    thursday = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    assert sunday_one.next_run(None, thursday) == datetime(2026, 12, 6, 1, 0, tzinfo=UTC)
    ran = datetime(2026, 12, 6, 1, 0, 5, tzinfo=UTC)
    assert sunday_one.next_run(ran, ran) == datetime(2026, 12, 13, 1, 0, tzinfo=UTC)
    before = datetime(2026, 12, 6, 0, 59, tzinfo=UTC)
    assert sunday_one.next_run(before, before) == datetime(2026, 12, 6, 1, 0, tzinfo=UTC)
    with pytest.raises(ValueError):
        WeeklyAt(7, time(1, 0))


def test_backup_jobs_are_scheduled_only_when_configured() -> None:
    assert scheduler_jobs(Settings(backup_stanza=None)) == []
    names = [job.name for job in registered_jobs(Settings(backup_stanza="lae"))]
    assert {INCREMENTAL_JOB, FULL_JOB, VERIFY_JOB} <= set(names)
    assert not {INCREMENTAL_JOB, FULL_JOB, VERIFY_JOB} & {
        job.name for job in registered_jobs(Settings(backup_stanza=None))
    }


def test_an_export_file_with_nothing_in_it_is_still_gzip(tmp_path: Path) -> None:
    empty = _Output(tmp_path / "tombstones.jsonl.gz")
    empty.close(keep=True)
    data = (tmp_path / "tombstones.jsonl.gz").read_bytes()
    assert gzip.decompress(data) == b""
    assert empty.describe()["bytes"] == len(data) > 0
    assert not (tmp_path / "tombstones.jsonl.gz.partial").exists()
