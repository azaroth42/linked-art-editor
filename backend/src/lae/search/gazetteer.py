"""Gazetteer search: ``GET /api/search/gazetteer`` (Phase 2 Step 2.14, for Step 2.12's map widget).

The WKT map editor's "Seed from gazetteer" copies a place's geometry from the TGN or GeoNames
sidecar (spec §6.1; Step 2.12 item 5). ``?q=&limit=`` answers ``{available, results}``:

- ``available``: a ``tgn`` or ``geonames`` dataset is loaded (``sidecar_datasets`` has a live
  version) and QLever is configured. The geometry is in the sidecar graphs only, so without
  QLever there is nothing to copy. Without ``q`` the endpoint answers only this (the widget asks
  once to decide whether to offer the button).
- ``results``: up to ``limit`` places of those datasets whose ``entity_labels.default_label``
  starts with ``q`` or has a word that does (ranked as autocomplete ranks, ``rank_key``), each
  with its geometry (``crm:P168_place_is_defined_by``, the WKT of ``defined_by``) and the label of
  its parent as ``context``. A place without geometry is left out: TGN's Linked Art has no
  coordinates (checked on Getty's records, 2026-12), so in practice the geometry comes from
  GeoNames.

Every signed-in user may call it (``current_user``), as autocomplete. ``q`` of fewer than 2
characters is ``LAE-SEARCH-001``; QLever failing is ``LAE-SEARCH-003``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Annotated, Final

import httpx
from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel
from sqlalchemy import Text, any_, bindparam, func, or_, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.deps import locale_chain
from lae.api.errors import ApiError
from lae.app import get_app_settings, get_http_client
from lae.auth import CurrentUser, current_user
from lae.db.models import EntityLabel, SidecarDataset
from lae.db.session import get_session, release_connection
from lae.labels.transclude import resolve_label
from lae.logging import bind_log_context, get_logger
from lae.search.autocomplete import (
    INDEX_UNAVAILABLE,
    MAX_QUERY_LENGTH,
    MIN_QUERY_LENGTH,
    PREFIXES,
    QUERY_LENGTH,
    _parent_label,
    collect_context,
    label_rows,
    like_escape,
    normalize_query,
    qlever_client,
    rank_key,
    with_locale,
)
from lae.settings import Settings
from lae.sparql.terms import iri
from lae.sync.qlever_client import QLeverClient, QLeverError

GAZETTEER_SOURCES: Final = ("tgn", "geonames")
DEFAULT_LIMIT: Final = 10
MAX_LIMIT: Final = 50
CANDIDATES: Final = 3
"""Candidates read per result asked for: some have no geometry."""

logger = get_logger(__name__)

router = APIRouter(prefix="/api/search", tags=["search"])


class GazetteerResult(BaseModel):
    """One place with a geometry."""

    id: str
    label: str
    context: str | None
    """The label of the place it falls within, if known."""
    source: str
    """``tgn`` or ``geonames``."""
    wkt: str
    """Its geometry as WKT (``defined_by``), e.g. ``POINT(4.89 52.37)``."""


class GazetteerAnswer(BaseModel):
    """The answer of ``GET /api/search/gazetteer``."""

    available: bool
    results: list[GazetteerResult]


async def loaded_sources(session: AsyncSession) -> list[str]:
    """The gazetteer datasets that have a live version."""
    rows = await session.scalars(
        select(SidecarDataset.id).where(
            SidecarDataset.id.in_(GAZETTEER_SOURCES), SidecarDataset.graph_iri.is_not(None)
        )
    )
    return sorted(rows)


async def candidates(
    session: AsyncSession, q: str, sources: Sequence[str], limit: int
) -> list[str]:
    """URIs of the places of ``sources`` whose default label matches ``q``, best first."""
    pattern = like_escape(q)
    label = EntityLabel.default_label
    rows = await session.execute(
        select(EntityLabel.uri, label)
        .where(
            EntityLabel.type == "Place",
            EntityLabel.source == any_(bindparam("sources", list(sources), type_=ARRAY(Text))),
            or_(label.ilike(f"{pattern}%", escape="\\"), label.ilike(f"% {pattern}%", escape="\\")),
        )
        .order_by(
            func.lower(label).like(f"{like_escape(q.lower())}%", escape="\\").desc(),
            func.length(label),
            EntityLabel.uri.collate("C"),
        )
        .limit(limit)
    )
    prefix = q.lower()
    ranked = sorted(rows, key=lambda row: (rank_key(row[1], prefix), row[0]))
    return [uri for uri, _ in ranked]


def build_geometry_query(uris: Iterable[str]) -> str | None:
    """Geometry and parent (with its label) of each place; ``None`` for no places."""
    values = " ".join(iri(uri) for uri in sorted(set(uris)))
    if not values:
        return None
    return (
        PREFIXES
        + "SELECT ?entity ?wkt ?parent ?parentLabel WHERE {\n"
        + f"  VALUES ?entity {{ {values} }}\n"
        + "  ?entity crm:P168_place_is_defined_by ?wkt .\n"
        + "  OPTIONAL { ?entity crm:P89_falls_within ?parent"
        + " OPTIONAL { ?parent rdfs:label ?parentLabel } }\n"
        + "}"
    )


async def _geometries(
    client: QLeverClient, uris: Sequence[str]
) -> tuple[dict[str, str], list[dict[str, object]]]:
    query = build_geometry_query(uris)
    rows = await client.query(query) if query else []
    wkt: dict[str, str] = {}
    for row in rows:
        entity, value = row.get("entity"), row.get("wkt")
        if isinstance(entity, str) and isinstance(value, str) and entity not in wkt:
            wkt[entity] = value
    return wkt, rows


@router.get(
    "/gazetteer",
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-SEARCH-001"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-SEARCH-003"},
    },
)
async def gazetteer(
    user: Annotated[CurrentUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    http_client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    chain: Annotated[list[str], Depends(locale_chain)],
    q: Annotated[str, Query(description="Place name typed; omit to ask only `available`.")] = "",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    locale: Annotated[str | None, Query(description="BCP 47 tag tried first.")] = None,
) -> GazetteerAnswer:
    """TGN and GeoNames places with a geometry, by name (see the module docstring)."""
    bind_log_context(user_id=user.id)
    q = normalize_query(q)
    if q and not MIN_QUERY_LENGTH <= len(q) <= MAX_QUERY_LENGTH:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            QUERY_LENGTH,
            {"min_length": MIN_QUERY_LENGTH, "max_length": MAX_QUERY_LENGTH},
        )
    client = await qlever_client(session, settings, http_client)
    sources = await loaded_sources(session)
    available = client is not None and bool(sources)
    if not available or not q or client is None:
        return GazetteerAnswer(available=available, results=[])
    uris = await candidates(session, q, sources, limit * CANDIDATES)
    await release_connection(session)  # not held while QLever works (issue #303)
    try:
        wkt, rows = await _geometries(client, uris)
    except QLeverError as error:
        logger.warning("gazetteer_index_unavailable", error=str(error)[:500])
        raise ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, INDEX_UNAVAILABLE) from error
    contexts = collect_context(rows)
    found = [uri for uri in uris if uri in wkt][:limit]
    parents = {parent for uri in found if uri in contexts for parent in contexts[uri].parents}
    labels = await label_rows(session, [*found, *parents])
    chain = with_locale(chain, locale)
    results = []
    for uri in found:
        row = labels.get(uri)
        if row is None:
            continue
        context = contexts.get(uri)
        results.append(
            GazetteerResult(
                id=uri,
                label=resolve_label(row.labels, row.default_label, chain),
                context=_parent_label(context.parents, labels, chain) if context else None,
                source=row.source,
                wkt=wkt[uri],
            )
        )
    return GazetteerAnswer(available=True, results=results)
