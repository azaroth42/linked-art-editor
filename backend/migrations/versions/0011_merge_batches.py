"""Merge batches and the revision kinds of merge and unmerge (Phase 2 Step 2.6).

Contract ``docs/contracts/2.6-merge-unmerge.md`` §2.8, ADR-0045:

- ``record_revisions_kind`` gains ``merge_source``, ``merge_target``, ``merge_referrer``,
  ``unmerge_source``, ``unmerge_target`` and ``unmerge_referrer`` (``lae.curation.merge``
  writes them). PostgreSQL 16 allows ``ALTER TYPE … ADD VALUE`` inside the migration's
  transaction because nothing in it uses the new values.
- ``merge_batches``: one row per merge, with its manifest (format 1) and, once undone, who undid
  it and the unmerge's report. ``record_revisions.merge_batch_id`` (a column since ``0001``)
  gets no foreign key and no index: a constraint on the largest table buys nothing this table
  does not already give.

Numbered ``0011`` as the guide says; ``down_revision`` is the single head of ``main`` when this
step was written (``0017``): migrations chain by ``down_revision``, not by number.

The downgrade recreates ``record_revisions_kind`` with ``publish`` and ``delete`` only. It
refuses, naming the problem, while a revision has one of the new kinds: that history cannot be
expressed without them.

Revision ID: 0011
Revises: 0017
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_KINDS = (
    "merge_source",
    "merge_target",
    "merge_referrer",
    "unmerge_source",
    "unmerge_target",
    "unmerge_referrer",
)
"""The ``record_revisions_kind`` values this migration adds, in this order."""


def upgrade() -> None:
    """Add the six revision kinds and create ``merge_batches``."""
    for kind in NEW_KINDS:
        op.execute(f"ALTER TYPE record_revisions_kind ADD VALUE IF NOT EXISTS '{kind}'")
    op.create_table(
        "merge_batches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_record_id", sa.Uuid(), nullable=False),
        sa.Column("target_record_id", sa.Uuid(), nullable=False),
        sa.Column("executed_by", sa.Uuid(), nullable=False),
        sa.Column(
            "executed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("manifest", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reverted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reverted_by", sa.Uuid(), nullable=True),
        sa.Column("unmerge_report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "source_record_id <> target_record_id",
            name=op.f("ck_merge_batches_source_is_not_target"),
        ),
        sa.CheckConstraint(
            "(reverted_at IS NULL) = (reverted_by IS NULL)",
            name=op.f("ck_merge_batches_reverted_together"),
        ),
        sa.ForeignKeyConstraint(
            ["source_record_id"],
            ["records.id"],
            name=op.f("fk_merge_batches_source_record_id_records"),
        ),
        sa.ForeignKeyConstraint(
            ["target_record_id"],
            ["records.id"],
            name=op.f("fk_merge_batches_target_record_id_records"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_merge_batches")),
    )
    op.create_index(
        op.f("ix_merge_batches_source_record_id"),
        "merge_batches",
        ["source_record_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_merge_batches_target_record_id"),
        "merge_batches",
        ["target_record_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop ``merge_batches``; recreate ``record_revisions_kind`` without the six kinds."""
    bind = op.get_bind()
    used = bind.execute(
        sa.text(
            "SELECT kind::text, count(*) FROM record_revisions "
            "WHERE kind::text = ANY(:kinds) GROUP BY kind ORDER BY kind"
        ),
        {"kinds": list(NEW_KINDS)},
    ).all()
    if used:
        found = ", ".join(f"{kind} ({count})" for kind, count in used)
        raise RuntimeError(
            "cannot downgrade 0011: record_revisions has revisions of merge or unmerge kinds "
            f"({found}); that history cannot be expressed without them"
        )
    op.drop_index(op.f("ix_merge_batches_target_record_id"), table_name="merge_batches")
    op.drop_index(op.f("ix_merge_batches_source_record_id"), table_name="merge_batches")
    op.drop_table("merge_batches")
    op.execute("ALTER TYPE record_revisions_kind RENAME TO record_revisions_kind_0011")
    op.execute("CREATE TYPE record_revisions_kind AS ENUM ('publish', 'delete')")
    op.execute("ALTER TABLE record_revisions ALTER COLUMN kind DROP DEFAULT")
    op.execute(
        "ALTER TABLE record_revisions ALTER COLUMN kind TYPE record_revisions_kind "
        "USING kind::text::record_revisions_kind"
    )
    op.execute("ALTER TABLE record_revisions ALTER COLUMN kind SET DEFAULT 'publish'")
    op.execute("DROP TYPE record_revisions_kind_0011")
