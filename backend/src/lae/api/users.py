"""Users API: the display names of users, for naming people in the editor (issue #216).

One route:

- ``GET /api/users/names?ids=<uuid>&ids=<uuid>…`` (any signed-in user, every role): a JSON
  object mapping each distinct requested id to that user's ``display_name``, or to ``null``
  when no user has that id (never existed, or the row was deleted). A deactivated user keeps
  its name: the people who published a version stay named after they leave. Agent service
  accounts are named like humans.

Only the display name is returned: never the e-mail address, the sign-in subject, roles, or
any other identity-provider attribute. Anyone signed in already sees display names in the
presence list of a draft (``crdt-ws``), so the route gives away nothing new.

At most ``MAX_IDS`` distinct ids per request (repeats count once). More is refused with 422
``LAE-USER-001`` (params ``max``, ``count``) and nothing is looked up; the client splits a
longer list into several requests. A malformed id is FastAPI's 422, as for any other UUID
parameter. No ``ids`` at all answers ``{}``.

The route is a sub-resource of ``/api/users`` so that the collection itself (``GET
/api/users``, ``GET /api/users/{id}``) stays free for the Phase 4 user directory (Step 4.16,
issue #87), which may move this module under ``lae.admin`` and keep the path and shape.
"""

from __future__ import annotations

from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.errors import ApiError
from lae.auth import CurrentUser, current_user
from lae.db.models import User
from lae.db.session import get_session
from lae.logging import bind_log_context

TOO_MANY_IDS: Final = "LAE-USER-001"
"""422: more than ``max`` distinct ids in one ``GET /api/users/names``; params ``max``,
``count`` (the distinct ids asked for)."""

USER_CODES: Final = (TOO_MANY_IDS,)
"""Every code the users routes emit."""

MAX_IDS: Final = 100
"""Distinct ids one ``GET /api/users/names`` may ask for (a URL of about 4 KB)."""

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get(
    "/names",
    responses={status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-USER-001"}},
)
async def user_names(
    user: Annotated[CurrentUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    ids: Annotated[
        list[UUID],
        Query(description=f"User ids, repeated; at most {MAX_IDS} distinct ones."),
    ] = [],  # noqa: B006 (FastAPI copies a default; a list query parameter needs one)
) -> dict[UUID, str | None]:
    """Map each requested user id to its display name, ``null`` for an unknown id."""
    bind_log_context(user_id=user.id)
    wanted = list(dict.fromkeys(ids))
    if len(wanted) > MAX_IDS:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            TOO_MANY_IDS,
            {"max": MAX_IDS, "count": len(wanted)},
        )
    if not wanted:
        return {}
    rows = await session.execute(select(User.id, User.display_name).where(User.id.in_(wanted)))
    found: dict[UUID, str] = {user_id: name for user_id, name in rows}
    return {user_id: found.get(user_id) for user_id in wanted}
