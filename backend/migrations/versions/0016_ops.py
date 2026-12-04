"""System settings, the administrative audit log and backup jobs (Phase 2 Step 2.17).

- ``system_settings``: one row per setting that an administrator changed from its default
  (``lae.settings_store``): ``key`` (pk), ``value`` (JSONB), ``version`` (starts at 1, bumped by
  every write), ``updated_by`` (a user id, no foreign key), ``updated_at``. A key without a row
  has its default.
- ``admin_audit_log``: one row per administrative change (``lae.admin.audit``): ``id``
  (bigint identity), ``actor_id`` (a user id; no foreign key, so that the log outlives the
  user and never has to be updated), ``action``, ``target``, ``before``, ``after`` (JSONB),
  ``created_at``. **Append-only** (ADR-0056): a ``BEFORE UPDATE OR DELETE`` row trigger and a
  ``BEFORE TRUNCATE`` statement trigger raise ``insufficient_privilege``, and ``UPDATE``,
  ``DELETE`` and ``TRUNCATE`` are revoked from ``PUBLIC`` and from the role that runs the
  migrations, which owns the table and is the role the processes connect as (``lae`` in
  production, deploy/README.md). The triggers hold for a superuser too (development and CI
  connect as one, and a superuser ignores privileges); only the table's owner or a superuser
  can disable them (``ALTER TABLE … DISABLE TRIGGER``), which a later migration that has to
  backfill a column (Phase 4 Step 4.16, migration 0034) does inside its own transaction.
- ``backup_jobs``: one row per backup run (Step 2.19 writes them): ``kind``
  (``scheduled``, ``on_demand``, ``verify``), ``status`` (``queued``, ``running``,
  ``succeeded``, ``failed``), ``started_at``, ``finished_at``, ``location``, ``checksum``,
  ``reason``, ``log``.

Numbered ``0016`` as the guide says; ``down_revision`` is the single head of ``main`` (``0013``)
when this step was written: migrations chain by ``down_revision``, not by number. Step 2.14
adds ``0014`` in parallel; whichever merges second puts its migration on top of the other.

Revision ID: 0016
Revises: 0013
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BACKUP_KINDS = ("scheduled", "on_demand", "verify")
BACKUP_STATUSES = ("queued", "running", "succeeded", "failed")


def _now() -> sa.TextClause:
    return sa.text("now()")


def upgrade() -> None:
    """Create the three tables, the two enums and the audit log's append-only triggers."""
    kind = postgresql.ENUM(*BACKUP_KINDS, name="backup_jobs_kind", create_type=False)
    job_status = postgresql.ENUM(*BACKUP_STATUSES, name="backup_jobs_status", create_type=False)
    for enum in (kind, job_status):
        enum.create(op.get_bind(), checkfirst=False)

    op.create_table(
        "system_settings",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.CheckConstraint("version >= 1", name=op.f("ck_system_settings_version_positive")),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_system_settings")),
    )

    op.create_table(
        "admin_audit_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_audit_log")),
    )
    op.create_index(
        "ix_admin_audit_log_action_target",
        "admin_audit_log",
        ["action", "target"],
        unique=False,
    )
    op.execute(
        """
        CREATE FUNCTION admin_audit_log_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'admin_audit_log is append-only (% refused)', TG_OP
                USING ERRCODE = 'insufficient_privilege';
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER admin_audit_log_no_change
        BEFORE UPDATE OR DELETE ON admin_audit_log
        FOR EACH ROW EXECUTE FUNCTION admin_audit_log_append_only()
        """
    )
    op.execute(
        """
        CREATE TRIGGER admin_audit_log_no_truncate
        BEFORE TRUNCATE ON admin_audit_log
        FOR EACH STATEMENT EXECUTE FUNCTION admin_audit_log_append_only()
        """
    )
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON admin_audit_log FROM PUBLIC")
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON admin_audit_log FROM CURRENT_USER")

    op.create_table(
        "backup_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", kind, nullable=False),
        sa.Column("status", job_status, server_default="queued", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("location", sa.Text(), nullable=True),
        sa.Column("checksum", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("log", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_backup_jobs")),
    )
    op.create_index(
        "ix_backup_jobs_created_at", "backup_jobs", [sa.text("created_at DESC")], unique=False
    )


def downgrade() -> None:
    """Drop the tables (the audit log with them), the trigger function and the enums."""
    op.drop_index("ix_backup_jobs_created_at", table_name="backup_jobs")
    op.drop_table("backup_jobs")
    op.drop_index("ix_admin_audit_log_action_target", table_name="admin_audit_log")
    op.drop_table("admin_audit_log")  # drops its triggers
    op.execute("DROP FUNCTION admin_audit_log_append_only()")
    op.drop_table("system_settings")
    op.execute("DROP TYPE backup_jobs_status")
    op.execute("DROP TYPE backup_jobs_kind")
