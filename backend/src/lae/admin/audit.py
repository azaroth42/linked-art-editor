"""``admin_audit_log``: one entry per administrative change (Phase 2 Steps 2.4 and 2.17).

``write_admin_audit(session, actor_id=..., action=..., target=..., before=..., after=...)`` is
called by every administrative mutation inside its transaction, before the commit. The table
``admin_audit_log`` (``id``, ``actor_id``, ``action``, ``target``, ``before``, ``after``,
``created_at``) arrives with migration ``0016`` in Step 2.17; until then the entry is written to
the structured logger ``lae.admin.audit`` as event ``admin_action`` with the same fields, and
Step 2.17 adds the row insert here, so callers do not change.

Actions are ``<area>.<verb>`` (``vocab.update``, ``vocab.delete``, ``vocab.terms``,
``vocab.refresh``, ``vocab.bindings``, ``vocab.import``); ``target`` names what changed (a
Value Set id, or ``bindings``); ``before`` and ``after`` are JSON values (``None`` for a creation
or a deletion).
"""

from __future__ import annotations

from typing import Any, Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from lae.logging import get_logger

LOGGER_NAME: Final = "lae.admin.audit"
EVENT: Final = "admin_action"

logger = get_logger(LOGGER_NAME)


async def write_admin_audit(
    session: AsyncSession,
    *,
    actor_id: UUID | None,
    action: str,
    target: str,
    before: Any = None,
    after: Any = None,
) -> None:
    """Record one administrative change (in the caller's transaction once the table exists)."""
    del session  # Step 2.17 inserts the admin_audit_log row through it.
    logger.info(
        EVENT,
        actor_id=str(actor_id) if actor_id is not None else None,
        action=action,
        target=target,
        before=before,
        after=after,
    )
