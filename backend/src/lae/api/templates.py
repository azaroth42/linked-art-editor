"""Record cloning and starter templates (Phase 2 Step 2.10; spec §6, "Record Cloning & Starter
Templates").

- ``GET /api/templates?class=`` (``edit_draft``): the starter templates of
  ``profiles/templates/`` (``lae.profiles.templates``), sorted by name; with ``class`` only
  those whose opened record is of that class.
- ``POST /api/records/from-template/{name}`` (``edit_draft``), body ``{title?}``: creates the
  template's records in order and answers the last one (the record the editor opens) with all of
  them in ``records``. 404 ``LAE-TPL-001`` for an unknown name.
- ``POST /api/records/{id}/clone`` (``edit_draft``): "Create similar". Creates a new record of
  the same class whose content is the source's published JSON-LD (``records.data``) as
  ``lae.curation.clone.clone_content`` derives it: every internal node IRI re-minted, the
  identifiers of a type marked ``unique`` and the root ``equivalent`` removed. 404
  ``LAE-REC-001`` for an unknown record or one never published, 410 ``LAE-REC-002`` for a deleted
  one, 409 ``LAE-REC-010`` for a merged one (``merged_into``: clone that one).

Every record is created by ``lae.api.records.create_draft_record``, the code behind
``POST /api/records``: a ``version = 0`` row whose draft room ``crdt-ws`` opens and hydrates
from it. Nothing here touches rooms, epochs or publish. A composite template's records refer to
each other by their new URIs, minted before the first is created; the opened record refers to
the others, so they are its dependent stubs and publish with it in one bundle (Step 1.10). If
creating a later record fails, the ones created before it stay never-published drafts, which
expire like any other.
"""

from __future__ import annotations

from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.api.records import (
    RECORD_DELETED,
    RECORD_MERGED_NOT_CLONABLE,
    RecordCreated,
    create_draft_record,
    get_record_or_404,
    not_found,
)
from lae.app import get_app_settings
from lae.auth import CurrentUser, require
from lae.crdt.client import CrdtWsClient, crdt_client
from lae.curation.clone import clone_content, clone_minter, unique_identifier_types
from lae.db.models import RecordStatus
from lae.db.session import get_session
from lae.ids import new_uuid7, record_uri
from lae.labels.refs import reference_ids
from lae.logging import bind_log_context, get_logger
from lae.ops.maintenance import MaintenanceGate
from lae.profiles.templates import Template, instantiate, load_templates
from lae.settings import Settings
from lae.vocab.equivalents import load_equivalents

UNKNOWN_TEMPLATE: Final = "LAE-TPL-001"
"""404: no starter template has this name; param ``name``."""

TEMPLATE_CODES: Final = (UNKNOWN_TEMPLATE,)
"""Every ``LAE-TPL`` code (English text in ``frontend/public/locales/en/errors.json``)."""

TITLE_MAX_LENGTH: Final = 2000

logger = get_logger(__name__)

router = APIRouter(prefix="/api/templates", tags=["templates"])
records_router = APIRouter(prefix="/api/records", tags=["records"])


class TemplateSummary(BaseModel):
    """One starter template, as the "New record" dialog lists it."""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    """``<class>-<slug>``: the file name, and the ``{name}`` of ``from-template``."""
    record_class: str = Field(alias="class")
    """The class of the record the editor opens (the last one created)."""
    label: dict[str, str]
    description: dict[str, str] | None = None
    classes: list[str]
    """The classes of every record it creates, in order; more than one for a composite."""


class TemplateUse(BaseModel):
    """Body of ``POST /api/records/from-template/{name}`` (optional)."""

    title: str | None = Field(default=None, max_length=TITLE_MAX_LENGTH)
    """Written into every name the template leaves empty, in every record it creates."""


class TemplateCreated(RecordCreated):
    """Answer of ``POST /api/records/from-template/{name}``: the record to open, and all."""

    records: list[RecordCreated]
    """Every record created, in order; the last is the one above."""


def summary(template: Template) -> TemplateSummary:
    """The listing entry of ``template``."""
    return TemplateSummary(
        name=template.name,
        record_class=template.record_class,
        label=template.label,
        description=template.description,
        classes=template.classes,
    )


@router.get("")
async def list_templates(
    user: Annotated[CurrentUser, Depends(require("edit_draft"))],
    record_class: Annotated[str | None, Query(alias="class")] = None,
) -> list[TemplateSummary]:
    """The starter templates, sorted by name; with ``class``, only those of that class."""
    bind_log_context(user_id=user.id)
    return [
        summary(template)
        for template in load_templates().values()
        if record_class is None or template.record_class == record_class
    ]


@records_router.post(
    "/from-template/{name}",
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-TPL-001"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-CRDT-009"},
    },
)
async def create_from_template(
    name: str,
    response: Response,
    user: Annotated[CurrentUser, Depends(require("edit_draft"))],
    _writes_open: MaintenanceGate,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
    body: TemplateUse | None = None,
) -> TemplateCreated:
    """Create the records of the starter template ``name``; answer the one to open, and all."""
    bind_log_context(user_id=user.id)
    template = load_templates().get(name)
    if template is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, UNKNOWN_TEMPLATE, {"name": name})
    ids = [new_uuid7() for _ in template.records]
    uris = [record_uri(record_id, base_uri=settings.base_uri) for record_id in ids]
    contents = instantiate(template, uris, None if body is None else body.title)
    created: list[RecordCreated] = []
    for record_id, content in zip(ids, contents, strict=True):
        record_type = str(content["type"])
        created.append(
            await create_draft_record(
                record_type,
                content,
                user=user,
                session=session,
                settings=settings,
                crdt=crdt,
                record_id=record_id,
            )
        )
    opened = created[-1]
    logger.info("records_created_from_template", template=name, records=len(created))
    response.headers["Location"] = f"{records_router.prefix}/{opened.id}"
    return TemplateCreated(**opened.model_dump(), records=created)


@records_router.post(
    "/{record_id}/clone",
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-REC-001"},
        status.HTTP_409_CONFLICT: {"description": "LAE-REC-010"},
        status.HTTP_410_GONE: {"description": "LAE-REC-002"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-CRDT-009"},
    },
)
async def clone_record(
    record_id: UUID,
    response: Response,
    user: Annotated[CurrentUser, Depends(require("edit_draft"))],
    _writes_open: MaintenanceGate,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    crdt: Annotated[CrdtWsClient, Depends(crdt_client)],
) -> RecordCreated:
    """Create a never-published record like the published version of ``record_id``."""
    bind_log_context(user_id=user.id, record_id=record_id)
    source = await get_record_or_404(session, record_id)
    if source.status == RecordStatus.DELETED or (
        source.status == RecordStatus.MERGED and source.merged_into is None
    ):
        raise ApiError(status.HTTP_410_GONE, RECORD_DELETED)
    if source.status == RecordStatus.MERGED and source.merged_into is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            RECORD_MERGED_NOT_CLONABLE,
            {"merged_into": record_uri(source.merged_into, base_uri=settings.base_uri)},
        )
    if source.version < 1:
        raise not_found()  # nothing published to clone
    clone_id = new_uuid7()
    clone_uri = record_uri(clone_id, base_uri=settings.base_uri)
    content = clone_content(
        source.data,
        source.uri,
        await unique_identifier_types(session),
        await load_equivalents(session, reference_ids(source.data)),
        clone_minter(clone_uri),
    )
    created = await create_draft_record(
        source.type,
        content,
        user=user,
        session=session,
        settings=settings,
        crdt=crdt,
        record_id=clone_id,
    )
    logger.info("record_cloned", source=str(record_id), clone=str(clone_id))
    response.headers["Location"] = f"{records_router.prefix}/{clone_id}"
    return created
