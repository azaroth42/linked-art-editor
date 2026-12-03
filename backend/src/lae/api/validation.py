"""Validation endpoints (Phase 1 Step 1.9; spec §5; issue #214).

- ``POST /api/validate`` body ``{jsonld, record_uri?}``: validate any Linked Art record, for the
  CLI, imports and agents. Any authenticated caller. ``record_uri`` defaults to the root ``id``.
  Answers ``Diagnostics`` (``{items: [{code, path, severity, params, message_en}], ok}``).
- ``POST /api/records/{id}/draft/validate``: validate the live draft of a record exactly as
  publish will (ADR-0046). Requires ``edit_draft`` (drafts are not public). Answers
  ``DraftValidation``: the record's own ``items`` and ``ok``, ``stubs`` (the diagnostics of
  every never-published record the draft refers to, transitively: the other members of the
  publish bundle) and ``draft_states`` (the state of every member's draft that was checked,
  which a publish must send back).

Both answer 200 whatever the findings: an invalid document is a result, not an error.

The draft validate endpoint builds the bundle with ``lae.publish.service.check_bundle``, the
function publish itself calls, and nothing else: aliases and merged records are resolved,
references to bundle members are checked against their drafts, inline metatypes of every member
count, and the record URI is ``records.uri``. It reads drafts from a ``SnapshotReader``: the
object on ``app.state.draft_snapshot_source`` (the application factory installs its
``lae.crdt.client.CrdtWsClient``; tests may install a fake). Without one it answers 503
``LAE-VALID-001``. A record that does not exist or has no draft is 404 ``LAE-VALID-002``; every
other refusal of ``check_bundle`` passes through unchanged (409 ``LAE-PUB-001`` naming a stub
without a draft, 409 ``LAE-PUB-005`` for a deleted or merged record, the ``LAE-CRDT-*`` errors
of the RPC).
"""

from __future__ import annotations

from typing import Annotated, Any, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.api.records import RECORD_NOT_FOUND
from lae.auth.permissions import CurrentUser, current_user, require
from lae.db.session import get_session
from lae.logging import bind_log_context, get_logger
from lae.publish import errors as publish_errors
from lae.publish import service as publish_service
from lae.publish.service import DraftState, SnapshotReader
from lae.settings import Settings
from lae.validation import Diagnostics, validate

DRAFTS_UNAVAILABLE: Final = "LAE-VALID-001"
"""503: no draft snapshot source is configured, or ``crdt-ws`` cannot be reached."""

DRAFT_NOT_FOUND: Final = "LAE-VALID-002"
"""404: the record does not exist or has no draft to validate; param ``id``."""

VALIDATION_API_CODES: Final = (DRAFTS_UNAVAILABLE, DRAFT_NOT_FOUND)
"""Every error code these endpoints emit themselves (diagnostics are ``lae.validation``'s)."""

SNAPSHOT_SOURCE_STATE: Final = "draft_snapshot_source"
"""Name of the ``app.state`` attribute holding the ``SnapshotReader`` drafts are read from."""

router = APIRouter(prefix="/api", tags=["validation"])

logger = get_logger(__name__)


class DraftValidation(Diagnostics):
    """Answer of ``POST /api/records/{id}/draft/validate``.

    ``items`` and ``ok`` are the record's own document, as before. A draft is publishable
    without violations iff ``ok`` and every ``stubs[*].ok``.
    """

    stubs: dict[UUID, Diagnostics]
    """Every other member of the bundle (never-published records the draft refers to,
    transitively) → its diagnostics; ``{}`` if there is none."""
    draft_states: list[DraftState]
    """The state of every member's draft that was checked, the record included, ascending
    ``record_id``. Send it back unchanged as the publish request's ``draft_states``."""


class ValidateRequest(BaseModel):
    """Body of ``POST /api/validate``."""

    jsonld: dict[str, Any]
    record_uri: str | None = None


def get_draft_snapshot_source(request: Request) -> SnapshotReader:
    """FastAPI dependency: the configured ``SnapshotReader``; 503 if there is none."""
    source: SnapshotReader | None = getattr(request.app.state, SNAPSHOT_SOURCE_STATE, None)
    if source is None:
        raise ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, DRAFTS_UNAVAILABLE)
    return source


@router.post("/validate")
async def validate_jsonld(
    body: ValidateRequest,
    user: Annotated[CurrentUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    request: Request,
) -> Diagnostics:
    """Validate the JSON-LD in the body and return its diagnostics."""
    settings: Settings = request.app.state.settings
    return await validate(
        body.jsonld, body.record_uri, session, context_version=settings.context_version
    )


def _is_missing_draft(error: ApiError, record_id: UUID) -> bool:
    """True when ``check_bundle`` refused because the record is unknown or has no draft."""
    return error.code == RECORD_NOT_FOUND or (
        error.code == publish_errors.NO_DRAFT and error.params.get("id") == str(record_id)
    )


@router.post(
    "/records/{record_id}/draft/validate",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-VALID-002"},
        status.HTTP_409_CONFLICT: {"description": "LAE-PUB-001, LAE-PUB-005"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-VALID-001, LAE-CRDT-009"},
    },
)
async def validate_draft(
    record_id: UUID,
    user: Annotated[CurrentUser, Depends(require("edit_draft"))],
    session: Annotated[AsyncSession, Depends(get_session)],
    source: Annotated[SnapshotReader, Depends(get_draft_snapshot_source)],
    request: Request,
) -> DraftValidation:
    """Validate the live draft of a record, with the bundle publish would publish."""
    bind_log_context(record_id=record_id)
    settings: Settings = request.app.state.settings
    try:
        # Looked up on the module, so that what replaces it there replaces it for publish too.
        checked = await publish_service.check_bundle(
            record_id,
            session=session,
            snapshots=source,
            context_version=settings.context_version,
        )
    except ApiError as error:
        if _is_missing_draft(error, record_id):
            raise ApiError(
                status.HTTP_404_NOT_FOUND, DRAFT_NOT_FOUND, {"id": str(record_id)}
            ) from error
        raise
    logger.info("draft_validated", bundle_size=len(checked.documents))
    own = checked.diagnostics(record_id)
    return DraftValidation(
        items=own.items,
        stubs={
            member: checked.diagnostics(member)
            for member in sorted(checked.documents)
            if member != record_id
        },
        draft_states=checked.draft_states(),
    )
