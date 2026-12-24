"""The names tables of autocomplete (issue #304, ADR-0073, contract 2.20c §2.1).

``autocomplete_entities`` holds what each entity can be found by (all names as written) and its
context line's facts; ``autocomplete_names`` and ``autocomplete_words`` hold the folded names and
words in rank order, a function of the first table's row. Foreign keys with ``ON DELETE CASCADE``
remove an entity's rows with its ``entity_labels`` row.

The tables are created empty, so every statement is instant. ``sync_state.autocomplete`` is
``ready`` when there is nothing to fill, else ``building``: run ``lae autocomplete build`` before
the processes are restarted with the new code (``deploy/README.md``).

``uri`` has the database's default collation, as ``entity_labels.uri`` has: with ``COLLATE "C"``
the join of the two could not use the index of the latter. ``fastupdate`` is off, or every search
would read GIN's unsorted pending list too.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0020"
down_revision: str | Sequence[str] | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the three tables, their indexes, and the state."""
    op.create_table(
        "autocomplete_entities",
        sa.Column("eid", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("uri", sa.Text(), nullable=False),
        sa.Column("class", sa.SmallInteger(), nullable=False),
        sa.Column("names", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("born", sa.Text(), nullable=True),
        sa.Column("died", sa.Text(), nullable=True),
        sa.Column("parents", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("pending", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.CheckConstraint("class >= 0", name=op.f("ck_autocomplete_entities_class")),
        sa.ForeignKeyConstraint(
            ["uri"],
            ["entity_labels.uri"],
            name=op.f("fk_autocomplete_entities_uri_entity_labels"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("eid", name=op.f("pk_autocomplete_entities")),
        sa.UniqueConstraint("uri", name=op.f("uq_autocomplete_entities_uri")),
    )
    op.create_index(
        "ix_autocomplete_entities_pending",
        "autocomplete_entities",
        ["eid"],
        postgresql_where=sa.text("pending"),
    )
    op.create_table(
        "autocomplete_names",
        sa.Column("eid", sa.Integer(), nullable=False),
        sa.Column("class", sa.SmallInteger(), nullable=False),
        sa.Column("len", sa.SmallInteger(), nullable=False),
        sa.Column("key", sa.Text(collation="C"), nullable=False),
        sa.Column("lexemes", postgresql.TSVECTOR(), nullable=False),
        sa.ForeignKeyConstraint(
            ["eid"],
            ["autocomplete_entities.eid"],
            name=op.f("fk_autocomplete_names_eid_autocomplete_entities"),
            ondelete="CASCADE",
        ),
    )
    op.create_table(
        "autocomplete_words",
        sa.Column("eid", sa.Integer(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("class", sa.SmallInteger(), nullable=False),
        sa.Column("word", sa.Text(collation="C"), nullable=False),
        sa.ForeignKeyConstraint(
            ["eid"],
            ["autocomplete_entities.eid"],
            name=op.f("fk_autocomplete_words_eid_autocomplete_entities"),
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_autocomplete_names_eid", "autocomplete_names", ["eid"])
    op.create_index("ix_autocomplete_words_eid", "autocomplete_words", ["eid"])
    op.create_index(
        "ix_autocomplete_names_start", "autocomplete_names", ["class", "key", "len", "eid"]
    )
    op.create_index(
        "ix_autocomplete_names_lexemes",
        "autocomplete_names",
        ["lexemes"],
        postgresql_using="gin",
        postgresql_with={"fastupdate": "off"},
    )
    op.create_index(
        "ix_autocomplete_words_word", "autocomplete_words", ["class", "word", "rank", "eid"]
    )
    for letters in (2, 3):
        op.create_index(
            f"ix_autocomplete_words_l{letters}",
            "autocomplete_words",
            ["class", sa.text(f'"left"(word, {letters})'), "rank", "eid"],
        )
    op.execute(
        """
        INSERT INTO sync_state (key, value)
        SELECT 'autocomplete', jsonb_build_object(
            'state', CASE WHEN filled THEN 'building' ELSE 'ready' END,
            'fold_version', 1,
            'started_at', now(),
            'finished_at', CASE WHEN filled THEN NULL ELSE now() END)
        FROM (SELECT EXISTS (SELECT 1 FROM entity_labels) AS filled) AS labels
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        """
    )


def downgrade() -> None:
    """Drop the three tables and the state."""
    op.drop_table("autocomplete_words")
    op.drop_table("autocomplete_names")
    op.drop_table("autocomplete_entities")
    op.execute("DELETE FROM sync_state WHERE key = 'autocomplete'")
