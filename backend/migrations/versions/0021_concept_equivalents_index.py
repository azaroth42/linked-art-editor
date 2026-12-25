"""An index of the addresses concept records name as ``equivalent`` (issue #368, contract 1.19c).

``ix_records_concept_equivalents`` is a GIN index on the ids in the root ``equivalent`` of the
records of a concept class. It answers "which records here stand for these addresses" without
reading the concepts (``lae.vocab.equivalents``, ``lae.vocab.recognised``). There is nothing to
keep current: the index is part of the publish that changes a record. A query must repeat the
expression and the list of classes as written here.

``fastupdate`` is off: with it on, every version of a concept record waits in GIN's unsorted list,
which each lookup reads whole until the next vacuum. On 157,574 concepts a lookup took 14 ms
(p50) after 2,000 of them had been written, and 1.4 ms without the list; a bulk load of them took
as long either way.

**Locks.** It is built ``CONCURRENTLY``, outside a transaction: ``records`` stays readable and
writable. The build waits for transactions that were open when it started, so a session left idle
in a transaction holds it up. When it is interrupted the migration can simply be run again: it
first drops what a stopped run left behind.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | Sequence[str] | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ix_records_concept_equivalents"


def upgrade() -> None:
    """Build the index."""
    with op.get_context().autocommit_block():
        op.drop_index(NAME, table_name="records", if_exists=True, postgresql_concurrently=True)
        op.create_index(
            NAME,
            "records",
            [sa.text("jsonb_path_query_array(data, 'lax $.equivalent[*].id')")],
            unique=False,
            postgresql_using="gin",
            postgresql_with={"fastupdate": "off"},
            postgresql_where=sa.text(
                "type IN ('Currency', 'Language', 'Material', 'MeasurementUnit', 'Type')"
            ),
            postgresql_concurrently=True,
        )


def downgrade() -> None:
    """Drop the index."""
    with op.get_context().autocommit_block():
        op.drop_index(NAME, table_name="records", if_exists=True, postgresql_concurrently=True)
