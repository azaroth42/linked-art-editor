"""Diagnostic codes of operations: settings, maintenance, outbox, daemons, backups (``LAE-OPS``).

Every code has an English message under the same key in
``frontend/public/locales/en/errors.json`` (``tests/ops/test_codes.py`` keeps them equal).
"""

from __future__ import annotations

from typing import Final

from fastapi import Request, status
from fastapi.responses import JSONResponse

from lae.api.errors import error_body
from lae.logging import get_logger
from lae.settings_store import INVALID_VALUE, UNKNOWN_SETTING, VERSION_CONFLICT

logger = get_logger(__name__)

MAINTENANCE: Final = "LAE-OPS-001"
"""503: read-only maintenance mode is on; publishing and draft writes are refused."""

__all__ = ["INVALID_VALUE", "UNKNOWN_SETTING", "VERSION_CONFLICT"]

OUTBOX_EVENT_NOT_FOUND: Final = "LAE-OPS-005"
"""404: no outbox event has this id; param ``id``."""

OUTBOX_EVENT_NOT_FAILED: Final = "LAE-OPS-006"
"""409: the event is not a dead letter; params ``id``, ``status``."""

OUTBOX_EVENT_SUPERSEDED: Final = "LAE-OPS-007"
"""409: a later event of the record exists and heals it (or will); params ``id``, ``later``."""

DAEMON_NOT_FOUND: Final = "LAE-OPS-008"
"""404: no scheduler job has this name; param ``name``."""

DAEMON_RUNNING: Final = "LAE-OPS-009"
"""409: the job is running (in the scheduler or from an earlier Run Now); param ``name``."""

OUTBOX_RECORD_GONE: Final = "LAE-OPS-010"
"""409: the dead letter's record no longer exists or has no published version; param ``id``."""

METRICS_TOKEN_REQUIRED: Final = "LAE-OPS-011"
"""401: ``GET /metrics`` without the right ``Authorization: Bearer`` token."""

BACKUP_RUNNING: Final = "LAE-OPS-012"
"""409: a backup or verify run holds the backup lock (scheduler, Run Now, CLI or an earlier
request); nothing was started."""

BACKUPS_NOT_CONFIGURED: Final = "LAE-OPS-013"
"""409: ``LAE_BACKUP_STANZA`` is not set on this server; nothing was started."""

BACKUP_JOB_NOT_FOUND: Final = "LAE-OPS-014"
"""404: no backup job has this id; param ``id``."""

DATABASE_BUSY: Final = "LAE-OPS-015"
"""503: no database connection of this process became free within ``LAE_DB_POOL_TIMEOUT``."""

CODES: Final = (
    MAINTENANCE,
    UNKNOWN_SETTING,
    INVALID_VALUE,
    VERSION_CONFLICT,
    OUTBOX_EVENT_NOT_FOUND,
    OUTBOX_EVENT_NOT_FAILED,
    OUTBOX_EVENT_SUPERSEDED,
    DAEMON_NOT_FOUND,
    DAEMON_RUNNING,
    OUTBOX_RECORD_GONE,
    METRICS_TOKEN_REQUIRED,
    BACKUP_RUNNING,
    BACKUPS_NOT_CONFIGURED,
    BACKUP_JOB_NOT_FOUND,
    DATABASE_BUSY,
)

POOL_RETRY_AFTER_S: Final = 5
"""``Retry-After`` of a 503 ``LAE-OPS-015``."""


async def pool_exhausted_handler(request: Request, exc: Exception) -> JSONResponse:
    """Exception handler for ``sqlalchemy.exc.TimeoutError``: the connection pool is exhausted."""
    logger.error("database_pool_exhausted", path=request.url.path, error=str(exc)[:300])
    return JSONResponse(
        error_body(DATABASE_BUSY, request.url.path),
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        headers={"Retry-After": str(POOL_RETRY_AFTER_S)},
    )
