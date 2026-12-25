"""``POST /api/introspect`` (``edit_draft``): the Resource Introspection Proxy (Step 2.12).

Body ``{url}``. The server fetches the URL through the SSRF egress policy (ADR-0054; the browser
could not, because of CORS), classifies it and answers its ``kind`` (``iiif_manifest``,
``iiif_image``, ``image``, ``html``, ``linked_data``, ``unknown``), a title when it has one, and
the Linked Art fragment for each property it can be added to (``representation``,
``subject_of``, ``equivalent``), with the property a drop on the record header suggests (spec
§6.4; ``lae.introspect.classify``). Nothing is written: the editor adds the fragment the user
chooses to its draft, as an undoable edit.

Refusals: 422 with a ``LAE-NET`` code when the policy refuses the URL or a redirect hop, or the
body is too large or encoded oddly; 504 ``LAE-NET-009`` after 10 s; 502 ``LAE-NET-010`` when the
connection fails and ``LAE-INTRO-001`` when the resource answers with an error status.
"""

from __future__ import annotations

import dataclasses
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.auth import CurrentUser, require
from lae.db.session import get_session, release_connection
from lae.introspect.service import IntrospectionError, introspect
from lae.logging import bind_log_context, get_logger
from lae.net.egress import (
    FETCH_FAILED,
    MAX_URL_LENGTH,
    TIMED_OUT,
    EgressError,
    EgressPolicy,
    parse_rules,
)
from lae.ops.maintenance import SETTINGS_STORE_STATE
from lae.settings_store import SettingsStore

EGRESS_POLICY_STATE: Final = "egress_policy"
"""``app.state`` attribute holding the process's ``EgressPolicy`` (built from the settings)."""

logger = get_logger(__name__)

router = APIRouter(prefix="/api/introspect", tags=["introspect"])

Kind = Literal["iiif_manifest", "iiif_image", "image", "html", "linked_data", "unknown"]
Target = Literal["representation", "subject_of", "equivalent"]


class IntrospectRequest(BaseModel):
    """Body of ``POST /api/introspect``."""

    url: str = Field(min_length=1, max_length=MAX_URL_LENGTH)


class IntrospectResult(BaseModel):
    """What the resource at ``url`` is, and the Linked Art it becomes."""

    kind: Kind
    url: str
    """The URL as asked (its access point in the fragments)."""
    final_url: str
    """Where the last redirect led."""
    content_type: str | None
    title: str | None
    """The resource's own title (page title, Manifest label, label of linked data)."""
    suggested: Target | None
    """Where a drop on the record header goes unless the user picks another."""
    fragments: dict[Target, dict[str, Any]]
    """One Linked Art fragment per property it can be added to; no ids, no ``_label``."""
    reference_type: str | None = None
    """``linked_data``: the Linked Art class the document says it is, if any."""


EGRESS_CACHE_STATE: Final = "egress_policy_lists"
"""``app.state`` attribute: the lists the last policy was built from, and that policy."""


async def get_egress_policy(request: Request) -> EgressPolicy:
    """FastAPI dependency: the process's ``EgressPolicy`` (tests override it).

    Its allow and deny lists are the ``egress_allow`` / ``egress_deny`` system settings (Step
    2.17; ``LAE_EGRESS_*`` until an administrator sets them), read through the settings store's
    short cache; the policy is rebuilt only when a list changes.
    """
    base: EgressPolicy = getattr(request.app.state, EGRESS_POLICY_STATE)
    store: SettingsStore | None = getattr(request.app.state, SETTINGS_STORE_STATE, None)
    if store is None:
        return base
    values = await store.values()
    lists = (tuple(values["egress_allow"].value), tuple(values["egress_deny"].value))
    cached: tuple[tuple[tuple[str, ...], tuple[str, ...]], EgressPolicy] | None = getattr(
        request.app.state, EGRESS_CACHE_STATE, None
    )
    if cached is not None and cached[0] == lists:
        return cached[1]
    policy = dataclasses.replace(base, allow=parse_rules(lists[0]), deny=parse_rules(lists[1]))
    setattr(request.app.state, EGRESS_CACHE_STATE, (lists, policy))
    return policy


def _status_for(code: str) -> int:
    if code == TIMED_OUT:
        return status.HTTP_504_GATEWAY_TIMEOUT
    if code == FETCH_FAILED:
        return status.HTTP_502_BAD_GATEWAY
    return status.HTTP_422_UNPROCESSABLE_CONTENT


@router.post(
    "",
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-NET-001 … LAE-NET-012"},
        status.HTTP_502_BAD_GATEWAY: {"description": "LAE-NET-010, LAE-INTRO-001"},
        status.HTTP_504_GATEWAY_TIMEOUT: {"description": "LAE-NET-009"},
    },
)
async def introspect_url(
    body: IntrospectRequest,
    user: Annotated[CurrentUser, Depends(require("edit_draft"))],
    policy: Annotated[EgressPolicy, Depends(get_egress_policy)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> IntrospectResult:
    """Fetch ``url`` through the egress policy and say what it is and how to add it."""
    bind_log_context(user_id=user.id)
    await release_connection(session)  # it authenticated the caller; the remote may be slow
    try:
        found = await introspect(body.url, policy)
    except EgressError as exc:
        logger.info("introspect_refused", code=exc.code)
        raise ApiError(_status_for(exc.code), exc.code, exc.params) from exc
    except IntrospectionError as exc:
        raise ApiError(status.HTTP_502_BAD_GATEWAY, exc.code, exc.params) from exc
    logger.info("introspected", kind=found.kind)
    return IntrospectResult(
        kind=found.kind,
        url=found.url,
        final_url=found.final_url,
        content_type=found.content_type,
        title=found.title,
        suggested=found.suggested,
        fragments=found.fragments,
        reference_type=found.reference_type,
    )
