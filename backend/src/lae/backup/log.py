"""The log of one backup job: secrets redacted, bounded in size (``backup_jobs.log``).

Everything a job writes to its log, its own lines and every line pgBackRest, ``initdb``,
``pg_ctl`` or PostgreSQL print, passes through ``redact`` first. pgBackRest itself prints
secure options as ``<redacted>``; the patterns here are the second line of defence, for a
setting echoed by something else (a shell, an error message, a configuration dump): any
``repo<N>-cipher-pass``, ``…-s3-key``, ``…-s3-key-secret``, ``…-s3-token``, ``…-azure-key``,
``…-gcs-key`` or ``…-passphrase`` option or environment variable (``PGBACKREST_REPO1_CIPHER_PASS``)
with its value, ``password=…`` and the password of a ``postgresql://user:password@host`` URL.
A caller may name exact values to remove as well (the database password of ``LAE_DATABASE_URL``).

**Bounded.** A full backup at 10M records logs one line per file at ``info`` level only on
errors, but a failing restore can print a great deal. The log keeps its first ``HEAD_BYTES``
and its last ``TAIL_BYTES`` (the end is where a failure is explained) and replaces what lies
between with one line saying how many bytes were left out.
"""

from __future__ import annotations

import re
from collections import deque
from datetime import UTC, datetime
from typing import Final

HEAD_BYTES: Final = 16 * 1024
TAIL_BYTES: Final = 48 * 1024
MAX_LINE: Final = 4096
"""A longer line is cut (pgBackRest's JSON output is never logged, only parsed)."""

REDACTED: Final = "<redacted>"

_SECRET_NAME = (
    r"(?:cipher[-_]pass|s3[-_]key[-_]secret|s3[-_]key|s3[-_]token|azure[-_]key|gcs[-_]key"
    r"|passphrase|password|passwd|secret|token)"
)
_PATTERNS: Final = (
    # --repo1-cipher-pass=x, repo1-s3-key-secret=x, PGBACKREST_REPO1_CIPHER_PASS=x, password: x
    re.compile(r"(?i)(\b[\w.-]*" + _SECRET_NAME + r"[\w-]*\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|\S+)"),
    # postgresql://user:secret@host
    re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^/\s:@]+:)([^@\s/]+)(@)"),
)


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    """``text`` with every secret-looking value, and each of ``secrets``, replaced."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    text = _PATTERNS[0].sub(lambda m: m.group(1) + REDACTED, text)
    return _PATTERNS[1].sub(lambda m: m.group(1) + REDACTED + m.group(3), text)


def timestamp() -> str:
    """Now, UTC, to the second (``2026-12-04T10:00:00Z``)."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class JobLog:
    """Lines of one job: redacted, head and tail kept, the middle counted."""

    def __init__(
        self,
        secrets: tuple[str, ...] = (),
        *,
        head_bytes: int = HEAD_BYTES,
        tail_bytes: int = TAIL_BYTES,
    ) -> None:
        self._secrets = tuple(secret for secret in secrets if secret)
        self._head: list[str] = []
        self._head_size = 0
        self._head_bytes = head_bytes
        self._tail: deque[str] = deque()
        self._tail_size = 0
        self._tail_bytes = tail_bytes
        self.omitted = 0
        """Bytes left out between the head and the tail."""

    def line(self, text: str) -> None:
        """Add one line (redacted; cut to ``MAX_LINE`` characters)."""
        clean = redact(text.rstrip("\r\n"), self._secrets)
        if len(clean) > MAX_LINE:
            clean = clean[:MAX_LINE] + " …"
        size = len(clean.encode("utf-8")) + 1
        if not self._tail and self._head_size + size <= self._head_bytes:
            self._head.append(clean)
            self._head_size += size
            return
        self._tail.append(clean)
        self._tail_size += size
        while self._tail_size > self._tail_bytes and len(self._tail) > 1:
            dropped = self._tail.popleft()
            dropped_size = len(dropped.encode("utf-8")) + 1
            self._tail_size -= dropped_size
            self.omitted += dropped_size

    def note(self, message: str) -> None:
        """Add a line of the job's own, with a timestamp and the ``lae:`` prefix."""
        self.line(f"{timestamp()} lae: {message}")

    def lines(self, text: str) -> None:
        """Add every line of ``text``."""
        for item in text.splitlines():
            self.line(item)

    def tail(self, count: int) -> list[str]:
        """The last ``count`` lines kept."""
        kept = [*self._head, *self._tail]
        return kept[-count:]

    def text(self) -> str:
        """The log as stored: head, a line for what was left out, tail."""
        parts = list(self._head)
        if self.omitted:
            parts.append(f"… {self.omitted} bytes of log omitted …")
        parts.extend(self._tail)
        return "\n".join(parts) + ("\n" if parts else "")
