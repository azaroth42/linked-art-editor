"""Edit batches: staged, committed and reverted batch edits (Phase 2 Step 2.8).

``edit_batches`` holds one row per batch find-and-replace (``lae.batch.service``): its ``kind``
(``find_replace``, ``import``, ``vocab_migrate``), who staged it and when, its ``status``
(``staged`` → ``committed`` → ``reverted``), and its ``manifest`` (the operation and every record
it will change, each with ``version_before``), written once when the batch is staged.

Beyond the guide's columns: ``committed_by`` / ``reverted_by`` (who acted) and
``commit_report`` / ``revert_report`` (the outcome of every record, written chunk by chunk in the
same transactions as the versions, so an interrupted commit or revert resumes where it stopped).

Numbered ``0012`` as the guide says; ``down_revision`` is the single head of ``main`` (``0011``).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = ("find_replace", "import", "vocab_migrate")
STATUSES = ("staged", "committed", "reverted")


def upgrade() -> None:
    """Create ``edit_batches`` and its two enums."""
    kind = postgresql.ENUM(*KINDS, name="edit_batches_kind", create_type=False)
    status = postgresql.ENUM(*STATUSES, name="edit_batches_status", create_type=False)
    kind.create(op.get_bind(), checkfirst=False)
    status.create(op.get_bind(), checkfirst=False)
    op.create_table(
        "edit_batches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", kind, nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("status", status, server_default="staged", nullable=False),
        sa.Column("manifest", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("committed_by", sa.Uuid(), nullable=True),
        sa.Column("reverted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reverted_by", sa.Uuid(), nullable=True),
        sa.Column("commit_report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("revert_report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "(committed_at IS NULL) = (committed_by IS NULL)",
            name=op.f("ck_edit_batches_committed_together"),
        ),
        sa.CheckConstraint(
            "(reverted_at IS NULL) = (reverted_by IS NULL)",
            name=op.f("ck_edit_batches_reverted_together"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_edit_batches")),
    )
    op.create_index(
        op.f("ix_edit_batches_created_by"), "edit_batches", ["created_by"], unique=False
    )


def downgrade() -> None:
    """Drop ``edit_batches`` and its enums (the versions batches wrote stay)."""
    op.drop_index(op.f("ix_edit_batches_created_by"), table_name="edit_batches")
    op.drop_table("edit_batches")
    op.execute("DROP TYPE edit_batches_status")
    op.execute("DROP TYPE edit_batches_kind")
