"""Diagnostic codes of operations: settings, maintenance mode, outbox and daemons (``LAE-OPS``).

Every code has an English message under the same key in
``frontend/public/locales/en/errors.json`` (``tests/ops/test_codes.py`` keeps them equal).
"""

from __future__ import annotations

from typing import Final

from lae.settings_store import INVALID_VALUE, UNKNOWN_SETTING, VERSION_CONFLICT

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
)
