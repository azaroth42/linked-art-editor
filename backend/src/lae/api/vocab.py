"""``/api/vocab``: the vocabulary bundle and Value Set term search (Phase 2 Step 2.1; spec §7).

- ``GET /api/vocab/bundle``: every Value Set and binding (``lae.vocab.service.get_bundle``), with
  a weak ``ETag`` derived from the registry version and the installation's label language
  (``Settings.label_language``, which chooses the default label of a term with a curated
  override); ``If-None-Match`` is answered with 304.
  ``Cache-Control: private, no-cache`` makes the browser revalidate each time, which costs one
  query when nothing changed.
- ``GET /api/vocab/{id}/terms?q=&limit=``: the terms of one Value Set matching ``q``
  (``lae.vocab.service.search_terms``), labels in the caller's locale chain, default labels
  under ``Settings.label_language``. 404
  ``LAE-VOCAB-001`` for an unknown id.
- ``GET /api/vocab/entity-labels?uri=&uri=``: the class, label, ``vocab_ids``,
  ``metatype_uris`` and ``equivalents`` of each URI with an ``entity_labels`` row
  (``entity_label_facts``; Step 2.3, ADR-0041), at most ``MAX_FACT_URIS`` URIs per request (422
  beyond). The editor routes ``classified_as`` values to Value Set cards with them, and its
  pickers do not add a concept that a list already has under another address (ADR-0079).
- ``GET /api/vocab/recognised-concepts``: the concept records here that stand for a concept
  Laertes recognises by a well-known address, such as a language or Primary Name
  (``lae.vocab.recognised``; contract 1.19c §2.2.4), so that the browser derives the same
  languages and names as the server. With a strong ``ETag``; ``If-None-Match`` is answered with 304.

All need a signed-in user (``current_user``); any role may read the vocabularies.
"""

from __future__ import annotations

import hashlib
from typing import Annotated, Final

import orjson
from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.deps import locale_chain
from lae.api.errors import ApiError
from lae.api.public import if_none_match
from lae.app import get_app_settings
from lae.auth import CurrentUser, current_user
from lae.autocomplete.store import driver_connection
from lae.db.session import get_session
from lae.logging import bind_log_context
from lae.settings import Settings
from lae.vocab.membership import UnknownVocabularyError
from lae.vocab.recognised import load_recognised
from lae.vocab.service import (
    EntityLabelFacts,
    TermOption,
    VocabBundle,
    cached_bundle,
    entity_label_facts,
    search_terms,
)

UNKNOWN_VOCABULARY: Final = "LAE-VOCAB-001"
"""404: no Value Set has this id; params ``vocabulary_id``."""

VOCAB_CODES: Final = (UNKNOWN_VOCABULARY,)
"""Every code this router emits (English text in ``frontend/public/locales/en/errors.json``)."""

DEFAULT_LIMIT: Final = 20
MAX_LIMIT: Final = 100
MAX_QUERY_LENGTH: Final = 200
MAX_FACT_URIS: Final = 200

CACHE_CONTROL: Final = "private, no-cache"

router = APIRouter(prefix="/api/vocab", tags=["vocab"])


@router.get(
    "/bundle",
    response_model=VocabBundle,
    responses={status.HTTP_304_NOT_MODIFIED: {"description": "If-None-Match matched"}},
)
async def vocab_bundle(
    request: Request,
    user: Annotated[CurrentUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Response:
    """Every Value Set (terms with resolved labels) and every binding, ETag-cached."""
    bind_log_context(user_id=user.id)
    cached = await cached_bundle(session, settings.label_language)
    headers = {"ETag": cached.etag, "Cache-Control": CACHE_CONTROL}
    if if_none_match(request.headers.get("if-none-match"), cached.etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(cached.body, media_type="application/json", headers=headers)


@router.get("/entity-labels")
async def vocab_entity_labels(
    user: Annotated[CurrentUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    chain: Annotated[list[str], Depends(locale_chain)],
    uri: Annotated[
        list[str],
        Query(max_length=MAX_FACT_URIS, description="Entity URIs (repeat the parameter)"),
    ],
) -> list[EntityLabelFacts]:
    """Class, label, Value Sets, metatypes and equivalents of each known URI, in URI order."""
    bind_log_context(user_id=user.id)
    return await entity_label_facts(session, uri, chain)


class RecognisedConceptsBody(BaseModel):
    """The concept records here that stand for a recognised concept."""

    known: dict[str, list[str]]
    """URI of the record, or an alias of it → the recognised addresses it names, sorted."""


@router.get(
    "/recognised-concepts",
    response_model=RecognisedConceptsBody,
    responses={status.HTTP_304_NOT_MODIFIED: {"description": "If-None-Match matched"}},
)
async def recognised_concepts(
    request: Request,
    user: Annotated[CurrentUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Response:
    """The records here that stand for a language, Primary Name or another recognised concept."""
    bind_log_context(user_id=user.id)
    known = (await load_recognised(await driver_connection(session))).known
    body = orjson.dumps({"known": {uri: sorted(known[uri]) for uri in sorted(known)}})
    etag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
    headers = {"ETag": etag, "Cache-Control": CACHE_CONTROL}
    if if_none_match(request.headers.get("if-none-match"), etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


@router.get(
    "/{vocabulary_id}/terms",
    responses={status.HTTP_404_NOT_FOUND: {"description": "LAE-VOCAB-001"}},
)
async def vocab_terms(
    user: Annotated[CurrentUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    chain: Annotated[list[str], Depends(locale_chain)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    vocabulary_id: Annotated[str, Path(description="Value Set id, e.g. vocab:gender")],
    q: Annotated[
        str, Query(max_length=MAX_QUERY_LENGTH, description="Label prefix; empty: shortlist")
    ] = "",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> list[TermOption]:
    """Terms of a Value Set whose label starts with ``q``, most used first."""
    bind_log_context(user_id=user.id)
    try:
        return await search_terms(session, vocabulary_id, q, limit, chain, settings.label_language)
    except UnknownVocabularyError as error:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, UNKNOWN_VOCABULARY, {"vocabulary_id": error.vocabulary_id}
        ) from error
