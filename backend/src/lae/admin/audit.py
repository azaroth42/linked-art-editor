"""``admin_audit_log``: one entry per administrative change (Phase 2 Steps 2.4 and 2.17).

``write_admin_audit(session, actor_id=..., action=..., target=..., before=..., after=...)`` is
called by every administrative mutation inside its transaction, before the commit: it inserts
one ``admin_audit_log`` row through the caller's session (migration ``0016``), so the entry
commits or rolls back with the change it describes. It also writes the structured log line
``admin_action`` (logger ``lae.admin.audit``) with the same fields, which was the whole audit
trail before Step 2.17. ``write_admin_audit_conn`` does the same on a raw ``asyncpg``
connection (``lae relabel``).

The table is append-only (ADR-0058): nothing in ``lae`` updates or deletes a row, and the
database refuses it (triggers, revoked privileges).

**The hook for later writers.** An administrative mutation that does not call one of these
two functions in its transaction is a bug (Phase 4 guide). Step 2.14's sidecar loads and
unloads called ``write_admin_audit`` before the table existed; since migration ``0016`` the same
calls store their rows.

Actions are ``<area>.<verb>`` (``vocab.update``, ``vocab.delete``, ``vocab.terms``,
``vocab.refresh``, ``vocab.bindings``, ``vocab.import``, ``record.delete``, ``record.merge``,
``record.unmerge``, ``settings.update``, ``outbox.retry``, ``outbox.skip``, ``daemon.run``,
``labels.relabel``, ``sidecar.load``, ``sidecar.unload``, ``qlever.audit``,
``qlever.audit_repair``); ``target`` names what changed (a
Value Set id, a record id, a setting key, an outbox event id, a job name, a dataset id);
``before`` and ``after`` are JSON values (``None`` for a creation or a deletion). UUIDs
and datetimes in them are stored as strings.
"""

from __future__ import annotations

from typing import Any, Final
from uuid import UUID

import asyncpg
import orjson
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from lae.db.models import AdminAuditEntry
from lae.logging import get_logger

LOGGER_NAME: Final = "lae.admin.audit"
EVENT: Final = "admin_action"

_INSERT_SQL: Final = (
    "INSERT INTO admin_audit_log (actor_id, action, target, before, after) "
    "VALUES ($1, $2, $3, $4::jsonb, $5::jsonb)"
)

logger = get_logger(LOGGER_NAME)


def _json(value: Any) -> Any:
    """``value`` as plain JSON (UUIDs, datetimes and enums as strings)."""
    if value is None:
        return None
    return orjson.loads(orjson.dumps(value, default=str, option=orjson.OPT_NON_STR_KEYS))


def _log(actor_id: UUID | None, action: str, target: str, before: Any, after: Any) -> None:
    logger.info(
        EVENT,
        actor_id=str(actor_id) if actor_id is not None else None,
        action=action,
        target=target,
        before=before,
        after=after,
    )


async def write_admin_audit(
    session: AsyncSession,
    *,
    actor_id: UUID | None,
    action: str,
    target: str,
    before: Any = None,
    after: Any = None,
) -> None:
    """Record one administrative change in the caller's transaction (and in the log)."""
    before, after = _json(before), _json(after)
    await session.execute(
        insert(AdminAuditEntry).values(
            actor_id=actor_id, action=action, target=target, before=before, after=after
        )
    )
    _log(actor_id, action, target, before, after)


async def write_admin_audit_conn(
    conn: asyncpg.Connection,
    *,
    actor_id: UUID | None,
    action: str,
    target: str,
    before: Any = None,
    after: Any = None,
) -> None:
    """``write_admin_audit`` on a raw ``asyncpg`` connection (its current transaction, if any)."""
    before, after = _json(before), _json(after)
    await conn.execute(
        _INSERT_SQL,
        actor_id,
        action,
        target,
        None if before is None else orjson.dumps(before).decode(),
        None if after is None else orjson.dumps(after).decode(),
    )
    _log(actor_id, action, target, before, after)
