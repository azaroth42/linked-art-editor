"""Labels longer than a B-tree entry can hold (issue #302, migration 0019).

The bulk load and publish of such a label are tested in ``tests/bootstrap/test_pipeline.py`` and
``tests/publish/test_publish.py``; here the one query that uses the index still compares whole
labels, and still uses the index.
"""

from __future__ import annotations

import secrets

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from lae.batch.duplicates import _CANDIDATES, find_candidates
from lae.db.models import LABEL_PREFIX_LENGTH, EntityLabel

pytestmark = pytest.mark.integration


async def test_long_labels_are_compared_whole(db_session: AsyncSession) -> None:
    start = secrets.token_hex(1600)  # 3,200 characters that do not compress
    assert len(start) > 3000 > LABEL_PREFIX_LENGTH
    same, other = f"https://x.test/{secrets.token_hex(8)}", f"https://x.test/{secrets.token_hex(8)}"
    db_session.add(EntityLabel(uri=same, type="LinguisticObject", default_label=f"{start} One"))
    db_session.add(EntityLabel(uri=other, type="LinguisticObject", default_label=f"{start} Two"))
    await db_session.flush()

    found = await find_candidates(
        db_session,
        [
            ("LinguisticObject", f"{start.upper()} ONE"),
            ("LinguisticObject", start),
            ("LinguisticObject", start[:LABEL_PREFIX_LENGTH]),
            ("Person", f"{start} One"),
        ],
        minted=(),
    )
    assert [[candidate.uri for candidate in hits] for hits in found] == [[same], [], [], []]


async def test_the_duplicate_check_uses_the_index(db_session: AsyncSession) -> None:
    await db_session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = await db_session.scalars(
        text(f"EXPLAIN {_CANDIDATES.text}"), {"types": ["Person"], "labels": ["Ada"]}
    )
    lines = "\n".join(plan)
    assert "ix_entity_labels_type_label_prefix" in lines
    assert "Index Cond: ((type = q.type) AND (" in lines  # both columns, not the type alone
