"""``/api/vocab`` administration: the Vocabulary Manager's endpoints (Phase 2 Step 2.4; spec §7.4).

All need ``manage_vocabularies`` (the Vocabulary Admin and System Admin roles):

- ``GET /api/vocab/{id}``: the stored definition (``AdminValueSet``: curated labels, scope notes,
  flags, bindings, member count), which the bundle does not carry.
- ``PUT /api/vocab/{id}``: create (201) or update (200) a definition; ``terms`` in the body
  replaces the term list too, which creating an enumerated set needs.
- ``DELETE /api/vocab/{id}``: 204; 409 ``LAE-VOCAB-004`` while any binding names the set.
- ``PUT /api/vocab/{id}/terms``: the full ordered term list.
- ``POST /api/vocab/{id}/refresh``: ``refresh_membership`` (through QLever when
  ``LAE_QLEVER_URL`` is set); returns the member count.
- ``PUT /api/vocab/bindings``: the full binding list.
- ``GET /api/vocab/{id}/usage``: ``{uri, count}`` per term, from QLever (see
  ``lae.vocab.admin.term_usage``).
- ``POST /api/vocab/import`` (multipart ``files``: ``*.yaml`` or zip files) and
  ``GET /api/vocab/export`` (zip): ``lae vocab import`` / ``lae vocab export`` over HTTP.

Invalid definitions, term lists and binding lists are 422 ``LAE-VOCAB-003`` with params
``{count, problems: [{path, keyword}]}``; invalid uploads are 422 ``LAE-VOCAB-006`` with the
loader's problem lines; an unknown id is 404 ``LAE-VOCAB-001``; a QLever failure is 503
``LAE-VOCAB-005``.

Every write runs in one transaction with its audit entry (``lae.admin.audit``) and, before the
commit, renders the registry's Value Set policy as SHACL (``lae.vocab.shapes``), so a binding
that cannot be expressed fails the write; after the commit the Turtle is written to
``LAE_VOCAB_SHAPES_FILE`` (default ``profiles/shapes/_generated_vocab.ttl``), as
``lae vocab import`` does. Writes of one process are serialized so that the file always follows
the newest commit. Definition, term and binding writes move ``vocabularies.updated_at``, the
registry version: the bundle's ``ETag`` changes and validation recompiles its Value Set rules.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Final

import httpx
from fastapi import APIRouter, Depends, File, Path, Request, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.api.vocab import UNKNOWN_VOCABULARY
from lae.app import get_app_settings, get_http_client
from lae.auth import CurrentUser, require
from lae.db.models import Vocabulary
from lae.db.session import get_session, release_connection
from lae.logging import bind_log_context, get_logger
from lae.settings import Settings
from lae.sync.active import ActiveIndexError, active_client
from lae.sync.qlever_client import QLeverClient, QLeverError
from lae.vocab import admin
from lae.vocab.admin import (
    AdminValueSet,
    BindingBody,
    ImportFilesError,
    ImportResult,
    RefreshResult,
    TermBody,
    TermUsage,
    ValueSetBody,
    ValueSetBoundError,
    VocabWriteError,
)
from lae.vocab.loader import VocabConfigError
from lae.vocab.membership import UnknownVocabularyError
from lae.vocab.shapes import SHAPES_FILE, write_vocab_shapes

INVALID_DEFINITION: Final = "LAE-VOCAB-003"
"""422: a definition, term list or binding list is invalid; params ``count``, ``problems``."""

VALUE_SET_BOUND: Final = "LAE-VOCAB-004"
"""409: the Value Set cannot be deleted while bindings name it; params ``vocabulary_id``,
``bindings``."""

QLEVER_UNAVAILABLE: Final = "LAE-VOCAB-005"
"""503: QLever could not answer."""

INVALID_IMPORT: Final = "LAE-VOCAB-006"
"""422: the uploaded Value Set files cannot be imported; params ``count``, ``problems``."""

VOCAB_ADMIN_CODES: Final = (INVALID_DEFINITION, VALUE_SET_BOUND, QLEVER_UNAVAILABLE, INVALID_IMPORT)
"""Every code this router adds (English text in ``frontend/public/locales/en/errors.json``)."""

USAGE_TIMEOUT_S: Final = 30.0
REFRESH_TIMEOUT_S: Final = 120.0
"""Seconds a membership query may take (a rule set over the whole index)."""

_LOCK_STATE: Final = "lae_vocab_admin_lock"

logger = get_logger(__name__)

router = APIRouter(prefix="/api/vocab", tags=["vocab-admin"])

VocabAdmin = Annotated[CurrentUser, Depends(require("manage_vocabularies"))]
Session = Annotated[AsyncSession, Depends(get_session)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
VocabularyId = Annotated[str, Path(description="Value Set id, e.g. vocab:gender")]


def _lock(request: Request) -> asyncio.Lock:
    lock: asyncio.Lock | None = getattr(request.app.state, _LOCK_STATE, None)
    if lock is None:
        lock = asyncio.Lock()
        setattr(request.app.state, _LOCK_STATE, lock)
    return lock


async def _qlever(
    session: AsyncSession,
    settings: Settings,
    http: httpx.AsyncClient,
    timeout: float,  # noqa: ASYNC109  (the client's timeout)
) -> QLeverClient | None:
    """A client of the active index, read for this request (Step 2.18); ``None`` without QLever.
    An unreadable ``qlever_active`` row is 503 ``LAE-VOCAB-005``."""
    try:
        return await active_client(session, settings, http, timeout=timeout)
    except ActiveIndexError as error:
        raise ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, QLEVER_UNAVAILABLE) from error


@asynccontextmanager
async def _write(
    request: Request, session: AsyncSession, settings: Settings
) -> AsyncIterator[None]:
    """Serialize one write, map its errors, and commit it with the regenerated shapes.

    A request that waits for its turn holds no connection: a refresh ahead of it may wait for
    QLever for ``REFRESH_TIMEOUT_S`` (issue #357).
    """
    await release_connection(session)
    async with _lock(request):
        try:
            yield
            shapes = await admin.render_shapes(session, settings.context_version)
        except UnknownVocabularyError as error:
            await session.rollback()
            raise _unknown(error.vocabulary_id) from error
        except VocabWriteError as error:
            await session.rollback()
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                INVALID_DEFINITION,
                {"count": len(error.problems), "problems": error.problems},
            ) from error
        except (ImportFilesError, VocabConfigError) as error:
            await session.rollback()
            problems = error.problems if isinstance(error, ImportFilesError) else error.errors
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                INVALID_IMPORT,
                {"count": len(problems), "problems": problems},
            ) from error
        except QLeverError as error:
            await session.rollback()
            logger.warning("vocab_admin_qlever_failed", error=str(error)[:500])
            raise ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, QLEVER_UNAVAILABLE) from error
        await session.commit()
        target = settings.vocab_shapes_file or SHAPES_FILE
        try:
            await asyncio.to_thread(write_vocab_shapes, shapes, target)
        except OSError as error:  # the registry is committed; the file follows the next write
            logger.error("vocab_shapes_write_failed", file=str(target), error=str(error))


def _unknown(vocabulary_id: str) -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, UNKNOWN_VOCABULARY, {"vocabulary_id": vocabulary_id})


async def _read(session: AsyncSession, vocabulary_id: str, settings: Settings) -> AdminValueSet:
    try:
        return await admin.get_value_set(session, vocabulary_id, settings.label_language)
    except UnknownVocabularyError as error:
        raise _unknown(vocabulary_id) from error


# --- fixed paths first: /{vocabulary_id} would match them -------------------------------------


@router.put(
    "/bindings",
    responses={status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-VOCAB-003"}},
)
async def put_bindings(
    request: Request,
    user: VocabAdmin,
    session: Session,
    settings: AppSettings,
    bindings: list[BindingBody],
) -> list[BindingBody]:
    """Replace every binding of a Value Set to ``(entity_class, property_path)``."""
    bind_log_context(user_id=user.id)
    async with _write(request, session, settings):
        stored = await admin.put_bindings(session, bindings, user.id, settings.context_version)
    return stored


@router.get(
    "/export",
    response_class=Response,
    responses={status.HTTP_200_OK: {"content": {"application/zip": {}}}},
)
async def export_vocabularies(user: VocabAdmin, session: Session) -> Response:
    """The registry as Value Set YAML files (``lae vocab export``) in a zip archive."""
    bind_log_context(user_id=user.id)
    body = await admin.export_zip(session)
    return Response(
        body,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{admin.EXPORT_NAME}"'},
    )


@router.post(
    "/import",
    responses={status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-VOCAB-006"}},
)
async def import_vocabularies(
    request: Request,
    user: VocabAdmin,
    session: Session,
    settings: AppSettings,
    files: Annotated[list[UploadFile], File(description="Value Set *.yaml files or zip files")],
) -> ImportResult:
    """Upsert the Value Sets and bindings of the uploaded files (``lae vocab import``)."""
    bind_log_context(user_id=user.id)
    uploaded = []
    total = 0
    for upload in files:
        content = await upload.read(admin.MAX_IMPORT_BYTES + 1)
        total += len(content)
        uploaded.append((upload.filename or "", content))
    if total > admin.MAX_IMPORT_BYTES:
        problems = [f"the files hold more than {admin.MAX_IMPORT_BYTES} bytes"]
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            INVALID_IMPORT,
            {"count": len(problems), "problems": problems},
        )
    async with _write(request, session, settings):
        summary = await admin.import_files(session, uploaded, user.id)
    return ImportResult(**summary.as_json())


# --- one Value Set ------------------------------------------------------------------------------


@router.get(
    "/{vocabulary_id}",
    responses={status.HTTP_404_NOT_FOUND: {"description": "LAE-VOCAB-001"}},
)
async def get_vocabulary(
    user: VocabAdmin, session: Session, settings: AppSettings, vocabulary_id: VocabularyId
) -> AdminValueSet:
    """The stored definition of a Value Set, with its terms and bindings."""
    bind_log_context(user_id=user.id)
    return await _read(session, vocabulary_id, settings)


@router.put(
    "/{vocabulary_id}",
    responses={
        status.HTTP_201_CREATED: {"model": AdminValueSet, "description": "Created"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-VOCAB-003"},
    },
)
async def put_vocabulary(
    request: Request,
    response: Response,
    user: VocabAdmin,
    session: Session,
    settings: AppSettings,
    vocabulary_id: VocabularyId,
    body: ValueSetBody,
) -> AdminValueSet:
    """Create a Value Set or replace its definition (and its terms when ``terms`` is given)."""
    bind_log_context(user_id=user.id)
    async with _write(request, session, settings):
        existed = await session.get(Vocabulary, vocabulary_id) is not None
        await admin.put_value_set(session, vocabulary_id, body, user.id)
    if not existed:
        response.status_code = status.HTTP_201_CREATED
    return await _read(session, vocabulary_id, settings)


@router.delete(
    "/{vocabulary_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-VOCAB-001"},
        status.HTTP_409_CONFLICT: {"description": "LAE-VOCAB-004"},
    },
)
async def delete_vocabulary(
    request: Request,
    user: VocabAdmin,
    session: Session,
    settings: AppSettings,
    vocabulary_id: VocabularyId,
) -> Response:
    """Delete a Value Set that no binding names."""
    bind_log_context(user_id=user.id)
    try:
        async with _write(request, session, settings):
            await admin.delete_value_set(session, vocabulary_id, user.id)
    except ValueSetBoundError as error:
        await session.rollback()
        raise ApiError(
            status.HTTP_409_CONFLICT,
            VALUE_SET_BOUND,
            {"vocabulary_id": error.vocabulary_id, "bindings": error.bindings},
        ) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/{vocabulary_id}/terms",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-VOCAB-001"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-VOCAB-003"},
    },
)
async def put_vocabulary_terms(
    request: Request,
    user: VocabAdmin,
    session: Session,
    settings: AppSettings,
    vocabulary_id: VocabularyId,
    terms: list[TermBody],
) -> AdminValueSet:
    """Replace the ordered term list of a Value Set."""
    bind_log_context(user_id=user.id)
    async with _write(request, session, settings):
        await admin.put_terms(session, vocabulary_id, terms, user.id)
    return await _read(session, vocabulary_id, settings)


@router.post(
    "/{vocabulary_id}/refresh",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-VOCAB-001"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-VOCAB-005"},
    },
)
async def refresh_vocabulary(
    request: Request,
    user: VocabAdmin,
    session: Session,
    settings: AppSettings,
    http: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    vocabulary_id: VocabularyId,
) -> RefreshResult:
    """Recompute the Value Set's membership; return how many members it has."""
    bind_log_context(user_id=user.id)
    qlever = await _qlever(session, settings, http, REFRESH_TIMEOUT_S)
    async with _write(request, session, settings):
        count = await admin.refresh(
            session, vocabulary_id, qlever, user.id, settings.context_version
        )
    return RefreshResult(vocabulary_id=vocabulary_id, count=count)


@router.get(
    "/{vocabulary_id}/usage",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-VOCAB-001"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-VOCAB-005"},
    },
)
async def vocabulary_usage(
    user: VocabAdmin,
    session: Session,
    settings: AppSettings,
    http: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    vocabulary_id: VocabularyId,
) -> list[TermUsage]:
    """How often published records use each term of the Value Set, in term order."""
    bind_log_context(user_id=user.id)
    qlever = await _qlever(session, settings, http, USAGE_TIMEOUT_S)
    try:
        return await admin.term_usage(session, vocabulary_id, qlever)
    except UnknownVocabularyError as error:
        raise _unknown(vocabulary_id) from error
    except QLeverError as error:
        logger.warning("vocab_usage_qlever_failed", error=str(error)[:500])
        raise ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, QLEVER_UNAVAILABLE) from error
