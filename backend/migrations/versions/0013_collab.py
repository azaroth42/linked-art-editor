"""Comments, watchlists, notifications and draft validation summaries (Phase 2 Step 2.9).

Contract ``docs/contracts/2.9-collab-hooks.md`` §2.1, ADR-0050:

- ``comment_threads`` (anchored to a record URI or one of its node IRIs; ``open`` /
  ``resolved``) and ``comments`` (``mentions`` are user ids the client resolved). A thread goes
  with its record (``ON DELETE CASCADE``; tombstones keep their row, so their threads stay).
- ``watchlists``: pk ``(user_id, target_kind, target_id)``; ``ix_watchlists_target`` serves
  the recipient query of ``lae.collab.notify.emit``. ``target_id`` has no foreign key: it names
  a record (``record``, ``set``) or a Value Set (``vocabulary``).
- ``notifications``: typed payloads, newest first per user, a partial index of unread rows,
  and ``ux_notifications_draft_once``: at most one ``draft_started`` / ``draft_expiring`` per
  user, record and draft epoch (the first-edit hook and the ``expiring_soon`` job rely on it).
- ``draft_validations``: the validation summary of one draft state. **No foreign key**: one
  would take ``FOR KEY SHARE`` on the ``records`` row and put the refresher in the record lock
  order (ADR-0044); the refresher prunes orphans itself.

Numbered ``0013`` as the guide says; ``down_revision`` is the single head of ``main`` (``0012``).

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013"
down_revision: str | Sequence[str] | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

THREAD_STATUSES = ("open", "resolved")
TARGET_KINDS = ("record", "set", "vocabulary")
VALIDATION_STATUSES = ("ok", "warnings", "violations", "blocked")


def _now() -> sa.TextClause:
    return sa.text("now()")


def upgrade() -> None:
    """Create the five tables, their indexes and three enums."""
    thread_status = postgresql.ENUM(
        *THREAD_STATUSES, name="comment_threads_status", create_type=False
    )
    target_kind = postgresql.ENUM(*TARGET_KINDS, name="watch_target_kind", create_type=False)
    validation_status = postgresql.ENUM(
        *VALIDATION_STATUSES, name="draft_validation_status", create_type=False
    )
    for enum in (thread_status, target_kind, validation_status):
        enum.create(op.get_bind(), checkfirst=False)

    op.create_table(
        "comment_threads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("anchor_iri", sa.Text(), nullable=False),
        sa.Column("status", thread_status, server_default="open", nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.Column("resolved_by", sa.Uuid(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(resolved_at IS NULL) = (resolved_by IS NULL)",
            name=op.f("ck_comment_threads_resolved_together"),
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["records.id"],
            name=op.f("fk_comment_threads_record_id_records"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_comment_threads")),
    )
    op.create_index(
        op.f("ix_comment_threads_record_id"), "comment_threads", ["record_id"], unique=False
    )

    op.create_table(
        "comments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "mentions", postgresql.ARRAY(sa.Uuid()), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["comment_threads.id"],
            name=op.f("fk_comments_thread_id_comment_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_comments")),
    )
    op.create_index(
        "ix_comments_thread_id_created_at", "comments", ["thread_id", "created_at"], unique=False
    )

    op.create_table(
        "watchlists",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("target_kind", target_kind, nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_watchlists_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "target_kind", "target_id", name=op.f("pk_watchlists")),
    )
    op.create_index(
        "ix_watchlists_target", "watchlists", ["target_kind", "target_id"], unique=False
    )

    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notifications_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index(
        "ix_notifications_user_id_id",
        "notifications",
        ["user_id", sa.text("id DESC")],
        unique=False,
    )
    op.create_index(
        "ix_notifications_unread",
        "notifications",
        ["user_id", "id"],
        unique=False,
        postgresql_where=sa.text("read_at IS NULL"),
    )
    op.create_index(
        "ux_notifications_draft_once",
        "notifications",
        [
            "user_id",
            "event_type",
            sa.text("(payload ->> 'record_id')"),
            sa.text("(payload ->> 'draft_epoch')"),
        ],
        unique=True,
        postgresql_where=sa.text("event_type IN ('draft_started', 'draft_expiring')"),
    )

    op.create_table(
        "draft_validations",
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("draft_epoch", sa.Integer(), nullable=False),
        sa.Column("last_update_id", sa.BigInteger(), nullable=False),
        sa.Column("status", validation_status, nullable=False),
        sa.Column("violations", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("warnings", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("code", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.PrimaryKeyConstraint("record_id", name=op.f("pk_draft_validations")),
    )


def downgrade() -> None:
    """Drop the five tables and their enums (every comment and notification goes with them)."""
    op.drop_table("draft_validations")
    op.drop_index("ux_notifications_draft_once", table_name="notifications")
    op.drop_index("ix_notifications_unread", table_name="notifications")
    op.drop_index("ix_notifications_user_id_id", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index("ix_watchlists_target", table_name="watchlists")
    op.drop_table("watchlists")
    op.drop_index("ix_comments_thread_id_created_at", table_name="comments")
    op.drop_table("comments")
    op.drop_index(op.f("ix_comment_threads_record_id"), table_name="comment_threads")
    op.drop_table("comment_threads")
    op.execute("DROP TYPE draft_validation_status")
    op.execute("DROP TYPE watch_target_kind")
    op.execute("DROP TYPE comment_threads_status")
