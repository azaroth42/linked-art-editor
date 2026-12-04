"""Sidecar datasets: ``sidecar_datasets`` and a trigram index for autocomplete (Phase 2 Step 2.14).

- ``sidecar_datasets``: one row per authority dataset (``aat``, ``ulan``, ``tgn``,
  ``wikidata``, ``geonames``): the version and QLever graph IRI that are live, the entity
  count, when it was loaded, ``status`` (enum ``sidecar_datasets_status``: ``loading``,
  ``active``, ``failed``, ``unloaded``) and the load's ``manifest`` (``lae.sidecar.ingest``).
- ``ix_entity_labels_default_label_trgm``: a ``pg_trgm`` GIN index on
  ``entity_labels.default_label``. Rows a sidecar load writes after the QLever index was built
  are searched by autocomplete's Postgres overlay (``ILIKE 'q%' OR ILIKE '% q%'``); with hundreds
  of thousands of them a scan of every newer row is too slow (ADR-0057). ``pg_trgm`` is created
  by ``deploy/postgres/init.sql``.

Self-contained: it touches no table another Phase 2 migration creates. ``down_revision`` is
the single head of ``main`` when it was written (``0013``).

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = ("loading", "active", "failed", "unloaded")


def upgrade() -> None:
    """Create ``sidecar_datasets``, its status enum, and the trigram index."""
    status = postgresql.ENUM(*STATUSES, name="sidecar_datasets_status", create_type=False)
    status.create(op.get_bind(), checkfirst=False)
    op.create_table(
        "sidecar_datasets",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=True),
        sa.Column("graph_iri", sa.Text(), nullable=True),
        sa.Column("entity_count", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", status, server_default="unloaded", nullable=False),
        sa.Column(
            "manifest",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "id IN ('aat', 'ulan', 'tgn', 'wikidata', 'geonames')",
            name=op.f("ck_sidecar_datasets_known_dataset"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sidecar_datasets")),
    )
    op.create_index(
        "ix_entity_labels_default_label_trgm",
        "entity_labels",
        ["default_label"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"default_label": "gin_trgm_ops"},
    )


def downgrade() -> None:
    """Drop the index, the table and the enum."""
    op.drop_index(
        "ix_entity_labels_default_label_trgm",
        table_name="entity_labels",
        postgresql_using="gin",
        postgresql_ops={"default_label": "gin_trgm_ops"},
    )
    op.drop_table("sidecar_datasets")
    postgresql.ENUM(name="sidecar_datasets_status").drop(op.get_bind(), checkfirst=False)
