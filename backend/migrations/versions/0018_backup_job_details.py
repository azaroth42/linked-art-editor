"""``backup_jobs.details``: what a backup or verify run found (Phase 2 Step 2.19).

Migration ``0016`` made ``backup_jobs`` with free-text ``log``; the Backups page and the verify
job need the run's facts as data: the pgBackRest backup type and label, the number of records
when the backup ended, the requesting user, and for a verify run the restored count, the
schema revision against ``alembic heads`` and how the scratch cluster was cleaned up
(``lae.backup``, ADR-0062). One nullable JSONB column; nothing is backfilled (no row exists
before this step).

Revision ID: 0018
Revises: 0015
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018"
down_revision: str | Sequence[str] | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add ``backup_jobs.details``."""
    op.add_column(
        "backup_jobs",
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    """Drop ``backup_jobs.details``."""
    op.drop_column("backup_jobs", "details")
