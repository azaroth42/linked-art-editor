"""The pgBackRest commands a backup job runs (``backup``, ``info``, ``repo-get``, ``restore``).

Every command names the stanza (``LAE_BACKUP_STANZA``) and, when set, the configuration file
(``LAE_BACKUP_CONFIG``) on its command line; nothing else of the configuration is passed here,
so the repository, its cipher passphrase and S3 keys stay in ``pgbackrest.conf`` or pgBackRest's
own ``PGBACKREST_*`` environment and never appear in a command line or a log.

- ``backup``: ``--type=full|diff|incr`` and ``--annotation=lae-job=<job id>``, so that the job
  finds *its* backup in ``info`` by the annotation (pgBackRest 2.36 or later), not by "latest".
- ``info --output=json``: parsed into ``BackupInfo`` (label, type, start and stop time, sizes,
  WAL range, annotations).
- ``repo-get backup/<stanza>/<label>/backup.manifest``: the backup's manifest, read through
  pgBackRest (so it works for an encrypted or an S3 repository) and only hashed: the job's
  ``checksum`` is ``sha256:<hex>`` of the manifest, which lists every file of the backup with
  its own SHA-1 checksum. The manifest text is never stored (an encrypted repository keeps a
  sub-passphrase in it).
- ``restore`` into the verify job's scratch cluster (``restore_argv``), never into the server's
  data directory: ``--pg1-path`` is always given, and the scratch directory's own
  ``--tablespace-map-all``, ``--lock-path``, ``--archive-mode=off`` and ``restore_command`` keep
  the restore and the restored cluster away from the running server's paths and WAL archive.
"""

from __future__ import annotations

import hashlib
import json
import shlex
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from lae.backup.log import JobLog
from lae.backup.process import CommandResult, run_command
from lae.settings import Settings

BackupType = Literal["full", "diff", "incr"]
BACKUP_TYPES: Final[tuple[BackupType, ...]] = ("incr", "diff", "full")

ANNOTATION_KEY: Final = "lae-job"
INFO_TIMEOUT_SECONDS: Final = 300.0
MAX_INFO_BYTES: Final = 64 * 1024 * 1024
_LABEL_TYPES: Final = {"F": "full", "D": "diff", "I": "incr"}


class PgBackRestError(Exception):
    """A pgBackRest command failed or answered something unexpected; the message is for the log."""


@dataclass(frozen=True, slots=True)
class BackupInfo:
    """One backup of the stanza as ``pgbackrest info --output=json`` describes it."""

    label: str
    type: str
    started_at: datetime | None
    stopped_at: datetime | None
    size: int | None
    """Bytes of the database the backup covers."""
    repo_size: int | None
    """Bytes the backup takes in the repository."""
    wal_start: str | None
    wal_stop: str | None
    repo_key: int | None
    annotation: dict[str, str] = field(default_factory=dict)
    error: bool = False

    def facts(self) -> dict[str, Any]:
        """What ``backup_jobs.details`` keeps of it."""
        return {
            "label": self.label,
            "backup_type": self.type,
            "backup_started_at": None if self.started_at is None else self.started_at.isoformat(),
            "backup_stopped_at": None if self.stopped_at is None else self.stopped_at.isoformat(),
            "size": self.size,
            "repo_size": self.repo_size,
            "wal_start": self.wal_start,
            "wal_stop": self.wal_stop,
        }


def label_type(label: str) -> str | None:
    """``full``, ``diff`` or ``incr`` from a backup label's last letter (``…F``, ``…D``, ``…I``)."""
    return _LABEL_TYPES.get(label[-1:]) if label else None


def _time(value: Any) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if isinstance(value, int | float) else None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_info(document: Any, stanza: str) -> list[BackupInfo]:
    """The stanza's backups, oldest first, from ``info --output=json``; raises if malformed."""
    if not isinstance(document, list):
        raise PgBackRestError("pgbackrest info: the answer is not a JSON array")
    for entry in document:
        if isinstance(entry, dict) and entry.get("name") == stanza:
            break
    else:
        raise PgBackRestError(f"pgbackrest info: stanza {stanza!r} is not in the answer")
    backups = []
    for item in entry.get("backup") or []:
        if not isinstance(item, dict) or not isinstance(item.get("label"), str):
            continue
        timestamp = item.get("timestamp") or {}
        info = item.get("info") or {}
        repository = info.get("repository") or {}
        archive = item.get("archive") or {}
        database = item.get("database") or {}
        annotation = item.get("annotation") or {}
        backups.append(
            BackupInfo(
                label=item["label"],
                type=str(item.get("type") or label_type(item["label"]) or "unknown"),
                started_at=_time(timestamp.get("start")),
                stopped_at=_time(timestamp.get("stop")),
                size=_int(info.get("size")),
                repo_size=_int(repository.get("size")),
                wal_start=archive.get("start") if isinstance(archive.get("start"), str) else None,
                wal_stop=archive.get("stop") if isinstance(archive.get("stop"), str) else None,
                repo_key=_int(database.get("repo-key")),
                annotation={str(k): str(v) for k, v in annotation.items()}
                if isinstance(annotation, dict)
                else {},
                error=bool(item.get("error", False)),
            )
        )
    return backups


class PgBackRest:
    """pgBackRest for one stanza, as configured by ``LAE_BACKUP_*``."""

    def __init__(self, settings: Settings) -> None:
        if not settings.backup_stanza:
            raise PgBackRestError("LAE_BACKUP_STANZA is not set: backups are not configured")
        self.stanza = settings.backup_stanza
        self.command = shlex.split(settings.backup_command)
        self.restore_command = shlex.split(
            settings.backup_restore_command or settings.backup_command
        )
        if not self.command or not self.restore_command:
            raise PgBackRestError("LAE_BACKUP_COMMAND is empty")
        self.config = settings.backup_config

    def _options(self) -> list[str]:
        options = [f"--stanza={self.stanza}"]
        if self.config is not None:
            options.append(f"--config={self.config}")
        return options

    def location(self, info: BackupInfo) -> str:
        """Where the backup is: ``repo<key>:<stanza>/<label>``."""
        return f"repo{info.repo_key or 1}:{self.stanza}/{info.label}"

    async def backup(
        self, backup_type: BackupType, job_id: str, *, log: JobLog, seconds: float
    ) -> CommandResult:
        """``pgbackrest backup --type=<type>`` annotated with the job id."""
        argv = [
            *self.command,
            *self._options(),
            f"--type={backup_type}",
            f"--annotation={ANNOTATION_KEY}={job_id}",
            "--log-level-console=info",
            "backup",
        ]
        return await run_command(argv, log=log, seconds=seconds)

    async def info(self, *, log: JobLog) -> list[BackupInfo]:
        """Every backup of the stanza, oldest first."""
        buffer = bytearray()

        def sink(chunk: bytes) -> None:
            if len(buffer) + len(chunk) > MAX_INFO_BYTES:
                raise PgBackRestError("pgbackrest info: the answer is too large")
            buffer.extend(chunk)

        argv = [*self.command, *self._options(), "--output=json", "info"]
        result = await run_command(argv, log=log, seconds=INFO_TIMEOUT_SECONDS, stdout_sink=sink)
        if not result.ok:
            raise PgBackRestError("pgbackrest info failed")
        try:
            document = json.loads(buffer)
        except ValueError as error:
            raise PgBackRestError(f"pgbackrest info: not JSON ({error})") from error
        return parse_info(document, self.stanza)

    async def manifest_checksum(self, label: str, *, log: JobLog) -> str:
        """``sha256:<hex>`` of the backup's ``backup.manifest`` (read with ``repo-get``)."""
        digest = hashlib.sha256()
        size = 0

        def sink(chunk: bytes) -> None:
            nonlocal size
            digest.update(chunk)
            size += len(chunk)

        argv = [
            *self.command,
            *self._options(),
            "repo-get",
            f"backup/{self.stanza}/{label}/backup.manifest",
        ]
        result = await run_command(argv, log=log, seconds=INFO_TIMEOUT_SECONDS, stdout_sink=sink)
        if not result.ok or size == 0:
            raise PgBackRestError(f"pgbackrest repo-get of the manifest of {label} failed")
        return f"sha256:{digest.hexdigest()}"

    def restore_argv(self, label: str, scratch: Path, data: Path) -> list[str]:
        """``pgbackrest restore`` of ``label`` into ``data``, everything else inside ``scratch``.

        ``--type=immediate`` stops recovery at the backup's consistent point and
        ``--target-action=promote`` opens the cluster; ``--archive-mode=off`` and the
        scratch cluster's ``archive_mode=off`` (``lae.backup.scratch``) keep its WAL out of the
        repository; ``restore_command`` names the same stanza and configuration with a lock
        path in the scratch directory and no log file, so the scratch cluster only reads.
        """
        lock = scratch / "pgbackrest-lock"
        archive_get = [
            *self.restore_command,
            *self._options(),
            f"--lock-path={lock}",
            "--log-level-file=off",
            "--archive-async=n",
            "archive-get",
        ]
        restore_command = " ".join(shlex.quote(part) for part in archive_get) + ' %f "%p"'
        return [
            *self.restore_command,
            *self._options(),
            f"--pg1-path={data}",
            f"--set={label}",
            "--type=immediate",
            "--target-action=promote",
            "--archive-mode=off",
            f"--tablespace-map-all={scratch / 'tablespaces'}",
            f"--lock-path={lock}",
            "--log-level-file=off",
            "--log-level-console=info",
            f"--recovery-option=restore_command={restore_command}",
            "restore",
        ]
