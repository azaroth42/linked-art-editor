"""Revision kinds and the outbox indexes of the referrer check (Phase 2 Step 2.5).

Contract ``docs/contracts/2.5-delete-protection.md`` §2.8, ADR-0044:

- Postgres enum ``record_revisions_kind`` (``publish``, ``delete``) and the column
  ``record_revisions.kind NOT NULL DEFAULT 'publish'``. Every existing revision, and every one
  publish writes, is a ``publish``; ``lae.curation.delete`` writes the ``delete`` revision of a
  tombstone. Step 2.6 adds its own values (``merge``, …) with its own migration.
- ``ix_outbox_events_unsynced`` (``id`` where ``status <> 'done'``) and
  ``ix_outbox_events_record_id_id`` (``record_id, id``), so that the unsynced set of the
  referrer check (``lae.curation.referrers.unsynced_records``) never scans the whole table.

Numbered ``0017`` as the contract says (``0011``–``0016`` are named by later steps of the
Phase 2 guide); ``down_revision`` is the single head of ``main`` when this step was written.

Revision ID: 0017
Revises: 0009
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND = postgresql.ENUM("publish", "delete", name="record_revisions_kind", create_type=False)


def upgrade() -> None:
    """Add ``record_revisions.kind`` and the two outbox indexes."""
    KIND.create(op.get_bind())
    op.add_column(
        "record_revisions",
        sa.Column("kind", KIND, server_default="publish", nullable=False),
    )
    op.create_index(
        op.f("ix_outbox_events_unsynced"),
        "outbox_events",
        ["id"],
        unique=False,
        postgresql_where=sa.text("status <> 'done'"),
    )
    op.create_index(
        op.f("ix_outbox_events_record_id_id"),
        "outbox_events",
        ["record_id", "id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the indexes, the column and the type."""
    op.drop_index(op.f("ix_outbox_events_record_id_id"), table_name="outbox_events")
    op.drop_index(op.f("ix_outbox_events_unsynced"), table_name="outbox_events")
    op.drop_column("record_revisions", "kind")
    KIND.drop(op.get_bind())
