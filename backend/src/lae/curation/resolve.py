"""Resolving references to merged records (Phase 2 Step 2.6; contract 2.6 §2.4, ADR-0045).

A merged record ``A`` (``records.status = 'merged'``, ``merged_into = B``) redirects to ``B``. A
reference to ``A`` in a draft, in data restored by an unmerge, or anywhere else that is about to
be published, is resolved like an alias (ADR-0030): it is made to point at the **merge end** of
``A``, the first record along ``merged_into`` that is not merged.

- ``merge_ends`` finds the ends of several URIs with one recursive query, without locks. A
  chain longer than ``CHAIN_LIMIT``, or a merged row whose ``merged_into`` is NULL, has no end:
  the URI is left out of the answer (and logged ``merge_chain_without_end``), and the reference
  stays as it is. ``treat_as_active`` makes records count as not merged (an unmerge resolves the
  data it restores with its own source counted as active again).
- ``resolve_merged_references`` rewrites a document. A reference whose end is the record the
  document belongs to (``self_id``: its own merged-in records, which its ``equivalent`` names)
  is **kept** as it is; every other one gets the end's URI and loses its ``_label`` (the end has
  a label row; transcluded on read). **Nothing is added, removed or reordered**, so a JSON
  Pointer or a diagnostic path computed on the input is valid on the output. A list that cited
  both a merged record and its end then cites the end twice; nothing deduplicates it.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

from sqlalchemy import Text, Uuid, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from lae.db.models import RecordStatus
from lae.labels.derive import LABEL_KEY
from lae.labels.refs import reference_ids, rewrite_references
from lae.logging import get_logger

CHAIN_LIMIT: Final = 32
"""Most ``merged_into`` hops followed from one URI; a longer chain has no end."""

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class MergeEnd:
    """The record a merged URI resolves to."""

    id: UUID
    uri: str
    status: RecordStatus
    """``active`` or ``deleted``: never ``merged``."""


@dataclass(frozen=True, slots=True)
class Resolved:
    """A document with its references to merged records resolved."""

    document: dict[str, Any]
    kept: frozenset[str]
    """Merged URIs left as they are (their chain ends at ``self_id``)."""
    rewritten: dict[str, str]
    """Merged URI → the URI of its end."""


_CHAINS: Final = text(
    """
    WITH RECURSIVE chain(start_uri, id, uri, status, merged_into, depth) AS (
        SELECT r.uri, r.id, r.uri, r.status, r.merged_into, 0
        FROM records AS r
        WHERE r.uri = ANY(:uris) AND r.status = 'merged' AND NOT (r.id = ANY(:active))
      UNION ALL
        SELECT c.start_uri, n.id, n.uri, n.status, n.merged_into, c.depth + 1
        FROM chain AS c JOIN records AS n ON n.id = c.merged_into
        WHERE c.status = 'merged' AND NOT (c.id = ANY(:active) AND c.depth > 0)
          AND c.depth < :limit
    )
    SELECT start_uri, id, uri, status::text, depth,
           (status <> 'merged' OR (id = ANY(:active) AND depth > 0)) AS is_end
    FROM chain
    """
).bindparams(
    bindparam("uris", type_=ARRAY(Text)),
    bindparam("active", type_=ARRAY(Uuid)),
)


async def merge_ends(
    session: AsyncSession, uris: Collection[str], *, treat_as_active: Collection[UUID] = ()
) -> dict[str, MergeEnd]:
    """Return the merge end of every URI of ``uris`` that is a merged record's ``uri``.

    URIs of records that are not merged (or are in ``treat_as_active``), and URIs of no record,
    are not in the answer; neither is a merged URI whose chain has no end (module docstring).
    One query, no locks.
    """
    if not uris:
        return {}
    active = sorted(set(treat_as_active))
    rows = await session.execute(
        _CHAINS, {"uris": sorted(set(uris)), "active": active, "limit": CHAIN_LIMIT}
    )
    starts: set[str] = set()
    ends: dict[str, MergeEnd] = {}
    for start_uri, end_id, end_uri, end_status, _depth, is_end in rows:
        starts.add(start_uri)
        if is_end:
            found = RecordStatus(end_status)
            status = RecordStatus.ACTIVE if found is RecordStatus.MERGED else found
            ends[start_uri] = MergeEnd(end_id, end_uri, status)
    for start_uri in sorted(starts - set(ends)):
        logger.warning("merge_chain_without_end", uri=start_uri)
    return ends


def resolve_merged_references(
    jsonld: Mapping[str, Any], ends: Mapping[str, MergeEnd], self_id: UUID
) -> Resolved:
    """Return ``jsonld`` with every reference to a key of ``ends`` resolved (module docstring).

    ``jsonld`` is not modified. Without such a reference the document is an unchanged copy.
    """
    kept: set[str] = set()
    rewritten: dict[str, str] = {}

    def to_end(reference: dict[str, Any]) -> dict[str, Any]:
        merged = reference["id"]
        end = ends.get(merged)
        if end is None:
            return reference
        if end.id == self_id:
            kept.add(merged)
            return reference
        reference["id"] = end.uri
        reference.pop(LABEL_KEY, None)
        rewritten[merged] = end.uri
        return reference

    document = rewrite_references(jsonld, to_end)
    return Resolved(document=document, kept=frozenset(kept), rewritten=rewritten)


async def resolve_document(
    session: AsyncSession,
    jsonld: Mapping[str, Any],
    self_id: UUID,
    *,
    treat_as_active: Collection[UUID] = (),
) -> Resolved:
    """``resolve_merged_references`` with the ends of ``jsonld``'s references read now."""

    ends = await merge_ends(session, reference_ids(jsonld), treat_as_active=treat_as_active)
    return resolve_merged_references(jsonld, ends, self_id)
