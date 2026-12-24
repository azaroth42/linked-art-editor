"""The duplicate check's label index holds a prefix of the label (issue #302).

``ix_entity_labels_type_lower_label`` (migration 0015) is a B-tree on the whole lower-cased
``default_label``. A B-tree entry holds at most 2,704 bytes, so one longer label (a 3,080-byte
title in LUX) failed its insert, and with it a whole bulk load or the publish. It is replaced by
``ix_entity_labels_type_label_prefix`` on ``(type, left(lower(default_label), 256))``, at most
1,024 bytes of label. The one query that uses it, ``lae.batch.duplicates``, compares the prefix
(through the index) and then the whole label, so it finds what it found before.

**Locks.** Both statements run ``CONCURRENTLY``, outside a transaction: ``entity_labels`` stays
readable and writable (``SHARE UPDATE EXCLUSIVE``). The build waits for transactions that were
open when it started, so a session left idle in a transaction holds it up. When it is interrupted
the migration can simply be run again: it first drops what a failed build left behind. Until the
processes run the new code, and between the migration and their restart, the duplicate check of
an import reads the whole table (correct, only slow).

``downgrade`` fails while a label too long for the old index exists.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "ix_entity_labels_type_lower_label"
NEW = "ix_entity_labels_type_label_prefix"


def _replace(drop: str, create: str, expression: str) -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            create, table_name="entity_labels", if_exists=True, postgresql_concurrently=True
        )
        op.create_index(
            create,
            "entity_labels",
            ["type", sa.text(expression)],
            unique=False,
            postgresql_concurrently=True,
        )
        op.drop_index(
            drop, table_name="entity_labels", if_exists=True, postgresql_concurrently=True
        )


def upgrade() -> None:
    """Build the prefix index, then drop the index on the whole label."""
    _replace(OLD, NEW, '"left"(lower(default_label), 256)')


def downgrade() -> None:
    """Build the index on the whole label again, then drop the prefix index."""
    _replace(NEW, OLD, "lower(default_label)")
