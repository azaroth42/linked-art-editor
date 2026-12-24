"""The duplicate check of a batch import (Step 2.15; contract 2.15 §3.2 items 14-15, ADR-0056 7).

A create item is a probable duplicate of a published entity of its class whose default label is
its own, ignoring case and runs of whitespace: ``entity_labels`` rows with ``status =
published``, ``type`` equal to the item's ``type`` and ``lower(default_label) = lower(label)``
(found through ``ix_entity_labels_type_label_prefix``, which holds only the first
``LABEL_PREFIX_LENGTH`` characters, so the query compares those and the whole label), from any
source (local records, AAT, ULAN, …). The label is the item's root ``_label`` after
``with_derived_label``, normalized (``normalize_label``); an item without one is not checked.
URIs minted by the same batch are never candidates. Candidates are ordered local first, then
``usage_count`` descending, then URI, at most ``MAX_CANDIDATES``. This is the
autocomplete overlay's table and normalization as an exact match: staging makes no QLever query,
so it works without the index.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Final

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from lae.db.models import LABEL_PREFIX_LENGTH
from lae.labels.derive import normalize_label

MAX_CANDIDATES: Final = 5
"""Duplicate candidates kept per item."""

LOCAL_SOURCE: Final = "local"

QUERY_CHUNK: Final = 1000

_CANDIDATES: Final = text(
    f"""
    SELECT q.idx, e.uri, e.type, e.default_label, e.source, e.usage_count
    FROM unnest(CAST(:types AS text[]), CAST(:labels AS text[]))
         WITH ORDINALITY AS q(type, label, idx)
    JOIN entity_labels AS e
      ON e.type = q.type
     AND left(lower(e.default_label), {LABEL_PREFIX_LENGTH})
       = left(lower(q.label), {LABEL_PREFIX_LENGTH})
     AND lower(e.default_label) = lower(q.label)
    WHERE e.status = 'published'
    """
)


class Candidate(BaseModel):
    """A probable duplicate of an item (an ``edit_batch_items.candidates`` entry)."""

    uri: str
    type: str
    label: str
    source: str
    reason: str
    """``label`` (the exact-label check) or ``alias`` (the item's ``id`` is an alias)."""


def item_label(record: dict[str, object]) -> str | None:
    """The label an item is compared by: its root ``_label``, normalized; ``None`` without."""
    label = record.get("_label")
    if not isinstance(label, str):
        return None
    normalized = normalize_label(label)
    return normalized or None


async def find_candidates(
    session: AsyncSession,
    wanted: Sequence[tuple[str, str]],
    *,
    minted: Collection[str],
) -> list[list[Candidate]]:
    """For each ``(type, label)``, its candidates, best first (module docstring)."""
    found: list[list[tuple[int, int, str, Candidate]]] = [[] for _ in wanted]
    for start in range(0, len(wanted), QUERY_CHUNK):
        part = wanted[start : start + QUERY_CHUNK]
        rows = await session.execute(
            _CANDIDATES,
            {"types": [kind for kind, _ in part], "labels": [label for _, label in part]},
        )
        for index, uri, kind, label, source, usage in rows:
            if uri in minted:
                continue
            rank = 0 if source == LOCAL_SOURCE else 1
            candidate = Candidate(uri=uri, type=kind, label=label, source=source, reason="label")
            found[start + int(index) - 1].append((rank, -int(usage or 0), uri, candidate))
    return [
        [candidate for *_, candidate in sorted(hits, key=lambda hit: hit[:3])][:MAX_CANDIDATES]
        for hits in found
    ]
