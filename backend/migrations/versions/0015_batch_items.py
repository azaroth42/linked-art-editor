"""Edit batch items: the staged items of a batch import (Phase 2 Step 2.15).

Contract ``docs/contracts/2.15-batch-import.md`` §2.1, ADR-0056:

- ``edit_batch_items``: one row per input item of an import batch (``edit_batches.kind =
  import``), keyed ``(batch_id, seq)``. ``kind`` is ``create`` (a record minted at staging, its
  id in ``record_id``), ``update`` (an existing record, at ``version_before``) or ``invalid`` (no
  document could be built). ``record`` is the built document, ``diagnostics`` the item's import
  codes and then its check's diagnostics, ``candidates`` / ``duplicate_of`` / ``decision`` the
  duplicate check and what to do with a create item. ``commit_outcome`` and ``revert_outcome``
  are written in the chunk transactions that decide the item, so commit and revert resume from
  the items.
- ``ix_entity_labels_type_lower_label`` on ``entity_labels (type, lower(default_label))``: the
  exact-label duplicate check (§3.2 item 14).

Numbered ``0015`` as the guide says; migrations chain by ``down_revision``, not by number:
Step 2.17's ``0016`` merged first, so this migration sits on top of it
(``… 0014 → 0016 → 0015``, head ``0015``).

Revision ID: 0015
Revises: 0016
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | Sequence[str] | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = ("create", "update", "invalid")
DECISIONS = ("create", "skip", "link")


def upgrade() -> None:
    """Create ``edit_batch_items``, its two enums and the ``entity_labels`` label index."""
    kind = postgresql.ENUM(*KINDS, name="edit_batch_items_kind", create_type=False)
    decision = postgresql.ENUM(*DECISIONS, name="edit_batch_items_decision", create_type=False)
    kind.create(op.get_bind(), checkfirst=False)
    decision.create(op.get_bind(), checkfirst=False)
    op.create_table(
        "edit_batch_items",
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("kind", kind, nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=True),
        sa.Column("version_before", sa.Integer(), nullable=True),
        sa.Column("source_uri", sa.Text(), nullable=True),
        sa.Column("record", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "diagnostics",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "candidates",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("duplicate_of", sa.Text(), nullable=True),
        sa.Column("decision", decision, nullable=True),
        sa.Column("commit_outcome", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("revert_outcome", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "(kind = 'invalid') = (record IS NULL)", name=op.f("ck_edit_batch_items_record_built")
        ),
        sa.CheckConstraint(
            "(kind = 'create') = (decision IS NOT NULL)",
            name=op.f("ck_edit_batch_items_decision_for_create"),
        ),
        sa.CheckConstraint(
            "(duplicate_of IS NULL) OR (kind = 'create')",
            name=op.f("ck_edit_batch_items_duplicate_for_create"),
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["edit_batches.id"],
            name=op.f("fk_edit_batch_items_batch_id_edit_batches"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("batch_id", "seq", name=op.f("pk_edit_batch_items")),
    )
    op.create_index(
        "ux_edit_batch_items_record",
        "edit_batch_items",
        ["batch_id", "record_id"],
        unique=True,
        postgresql_where=sa.text("kind <> 'invalid'"),
    )
    op.create_index(
        "ix_entity_labels_type_lower_label",
        "entity_labels",
        ["type", sa.text("lower(default_label)")],
        unique=False,
    )


def downgrade() -> None:
    """Drop the label index, ``edit_batch_items`` and its enums (written records stay)."""
    op.drop_index("ix_entity_labels_type_lower_label", table_name="entity_labels")
    op.drop_index("ux_edit_batch_items_record", table_name="edit_batch_items")
    op.drop_table("edit_batch_items")
    op.execute("DROP TYPE edit_batch_items_decision")
    op.execute("DROP TYPE edit_batch_items_kind")
