"""Comment threads, watches, notifications and the mention picker (Phase 2 Step 2.9).

Contract ``docs/contracts/2.9-collab-hooks.md`` §2.5 and §2.6:

- ``GET /api/records/{id}/threads`` (``edit_draft``): the record's threads with their comments.
- ``POST /api/records/{id}/threads`` (``edit_draft``) ``{anchor_iri, body, mentions}``: open a
  thread with its first comment; 201. The anchor is the record's URI or one of its node IRIs
  (else 422 ``LAE-COLLAB-004``).
- ``POST /api/threads/{id}/comments`` (``edit_draft``) ``{body, mentions}``: 201; 404
  ``LAE-COLLAB-001``, 409 ``LAE-COLLAB-006`` on a resolved thread. The comment and its
  ``mention`` notifications are one transaction (``lae.collab.threads``); a bad mention is 422
  ``LAE-COLLAB-002`` / ``-003`` and nothing is written.
- ``POST /api/threads/{id}/resolve`` (``edit_draft``): the resolved thread (idempotent).
- ``GET /api/watch?kind=&id=``, ``PUT`` / ``DELETE /api/watch/{kind}/{id}`` (any signed-in
  user): the caller's watchlist; ``PUT`` and ``DELETE`` are idempotent (204); an unknown target
  is 404 ``LAE-COLLAB-007``.
- ``GET /api/notifications?unread=1&before=&limit=`` (any signed-in user): the caller's own
  notifications, newest first, and how many are unread. ``POST /api/notifications/{id}/read``
  marks one read (idempotent); another user's id answers exactly as an unknown one (404
  ``LAE-COLLAB-005``).
- ``GET /api/mentions/users?q=`` (``edit_draft``): the mention picker (``docs/questions.md``
  Step 2.9 item 9): ``{id, display_name}`` of at most ``MENTION_PICKER_LIMIT`` active human
  users holding ``edit_draft`` whose name contains ``q``. ``/api/users`` stays free for the
  Phase 4 directory (decision E14).

Notification payloads are typed ids, numbers and enums (``lae.collab.notify``); the client
renders them from locale keys and names people with ``GET /api/users/names``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from lae.api.records import get_record_or_404
from lae.auth import CurrentUser, current_user, require
from lae.collab import errors, threads, watch
from lae.collab.threads import MAX_BODY, MAX_MENTIONS, CommentView, ThreadView
from lae.collab.watch import WatchView
from lae.db.models import Notification, User, UserKind, WatchTargetKind
from lae.db.session import get_session
from lae.logging import bind_log_context, get_logger

MENTION_PICKER_LIMIT: Final = 20
"""Users ``GET /api/mentions/users`` returns at most."""

NOTIFICATION_PAGE: Final = 50
"""Default ``limit`` of ``GET /api/notifications``."""

NOTIFICATION_PAGE_MAX: Final = 200

logger = get_logger(__name__)

threads_router = APIRouter(prefix="/api", tags=["collab"])


class NewComment(BaseModel):
    """A comment: its text and the user ids it mentions (resolved by the client)."""

    body: str = Field(min_length=1, max_length=MAX_BODY)
    mentions: list[UUID] = Field(default_factory=list, max_length=10 * MAX_MENTIONS)

    @field_validator("body")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("blank")
        return value


class NewThread(NewComment):
    """A thread on ``anchor_iri`` (the record's URI or a node IRI) with its first comment."""

    anchor_iri: str = Field(min_length=1)


class NotificationView(BaseModel):
    """One notification; ``payload`` holds the event's typed fields (``lae.collab.notify``)."""

    id: int
    event_type: str
    payload: dict[str, Any]
    read_at: datetime | None
    created_at: datetime


class NotificationPage(BaseModel):
    """``GET /api/notifications``: newest first, and the caller's unread count."""

    items: list[NotificationView]
    unread: int


class MentionUser(BaseModel):
    """A person who can be mentioned."""

    id: UUID
    display_name: str


EditDraft = Annotated[CurrentUser, Depends(require("edit_draft"))]
SignedIn = Annotated[CurrentUser, Depends(current_user)]
Session = Annotated[AsyncSession, Depends(get_session)]


# -- threads -----------------------------------------------------------------------------------


@threads_router.get(
    "/records/{record_id}/threads",
    responses={status.HTTP_404_NOT_FOUND: {"description": "LAE-REC-001"}},
)
async def list_record_threads(
    record_id: UUID, user: EditDraft, session: Session
) -> list[ThreadView]:
    """The record's threads with their comments, oldest first."""
    bind_log_context(user_id=user.id, record_id=record_id)
    await get_record_or_404(session, record_id)
    return await threads.list_threads(session, record_id)


@threads_router.post(
    "/records/{record_id}/threads",
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-REC-001"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "LAE-COLLAB-002, LAE-COLLAB-003, LAE-COLLAB-004"
        },
    },
)
async def create_record_thread(
    record_id: UUID, body: NewThread, user: EditDraft, session: Session
) -> ThreadView:
    """Open a thread on the record (or one of its nodes) with its first comment."""
    bind_log_context(user_id=user.id, record_id=record_id)
    record = await get_record_or_404(session, record_id)
    created = await threads.create_thread(
        session, record, body.anchor_iri, body.body, body.mentions, user
    )
    await session.commit()
    logger.info("thread_created", thread_id=str(created.id), mentions=len(body.mentions))
    return created


@threads_router.post(
    "/threads/{thread_id}/comments",
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "LAE-COLLAB-001"},
        status.HTTP_409_CONFLICT: {"description": "LAE-COLLAB-006"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "LAE-COLLAB-002, LAE-COLLAB-003"},
    },
)
async def comment_on_thread(
    thread_id: UUID, body: NewComment, user: EditDraft, session: Session
) -> CommentView:
    """Add a comment to an open thread."""
    bind_log_context(user_id=user.id)
    comment = await threads.add_comment(session, thread_id, body.body, body.mentions, user)
    await session.commit()
    logger.info("comment_added", thread_id=str(thread_id), mentions=len(comment.mentions))
    return comment


@threads_router.post(
    "/threads/{thread_id}/resolve",
    responses={status.HTTP_404_NOT_FOUND: {"description": "LAE-COLLAB-001"}},
)
async def resolve_thread(thread_id: UUID, user: EditDraft, session: Session) -> ThreadView:
    """Resolve the thread; it takes no further comment."""
    bind_log_context(user_id=user.id)
    resolved = await threads.resolve_thread(session, thread_id, user)
    await session.commit()
    logger.info("thread_resolved", thread_id=str(thread_id))
    return resolved


# -- watches -----------------------------------------------------------------------------------


@threads_router.get("/watch")
async def list_watches(
    user: SignedIn,
    session: Session,
    kind: Annotated[WatchTargetKind | None, Query()] = None,
    target_id: Annotated[str | None, Query(alias="id")] = None,
) -> list[WatchView]:
    """The caller's watchlist (optionally of one kind, or whether one target is watched)."""
    bind_log_context(user_id=user.id)
    return await watch.list_watches(session, user.id, kind=kind, target_id=target_id)


@threads_router.put(
    "/watch/{kind}/{target_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={status.HTTP_404_NOT_FOUND: {"description": "LAE-COLLAB-007"}},
)
async def put_watch(
    kind: WatchTargetKind, target_id: str, user: SignedIn, session: Session
) -> Response:
    """Watch the target (idempotent)."""
    bind_log_context(user_id=user.id)
    await watch.watch(session, user.id, kind, target_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@threads_router.delete("/watch/{kind}/{target_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_watch(
    kind: WatchTargetKind, target_id: str, user: SignedIn, session: Session
) -> Response:
    """Stop watching the target (idempotent)."""
    bind_log_context(user_id=user.id)
    await watch.unwatch(session, user.id, kind, target_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- notifications -----------------------------------------------------------------------------


def _notification_view(row: Notification) -> NotificationView:
    return NotificationView(
        id=row.id,
        event_type=row.event_type,
        payload=row.payload,
        read_at=row.read_at,
        created_at=row.created_at,
    )


@threads_router.get("/notifications")
async def list_notifications(
    user: SignedIn,
    session: Session,
    unread: Annotated[bool, Query(description="Only unread ones")] = False,
    before: Annotated[int | None, Query(ge=1, description="Ids below this one")] = None,
    limit: Annotated[int, Query(ge=1, le=NOTIFICATION_PAGE_MAX)] = NOTIFICATION_PAGE,
) -> NotificationPage:
    """The caller's notifications, newest first, with the unread count."""
    bind_log_context(user_id=user.id)
    statement = select(Notification).where(Notification.user_id == user.id)
    if unread:
        statement = statement.where(Notification.read_at.is_(None))
    if before is not None:
        statement = statement.where(Notification.id < before)
    rows = await session.scalars(statement.order_by(Notification.id.desc()).limit(limit))
    count = await session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
    )
    return NotificationPage(items=[_notification_view(row) for row in rows], unread=int(count or 0))


@threads_router.post(
    "/notifications/{notification_id}/read",
    responses={status.HTTP_404_NOT_FOUND: {"description": "LAE-COLLAB-005"}},
)
async def read_notification(
    notification_id: int, user: SignedIn, session: Session
) -> NotificationView:
    """Mark one of the caller's notifications read (keeps the first ``read_at``)."""
    bind_log_context(user_id=user.id)
    row = await session.scalar(
        update(Notification)
        .where(Notification.id == notification_id, Notification.user_id == user.id)
        .values(read_at=func.coalesce(Notification.read_at, func.now()))
        .returning(Notification)
    )
    if row is None:
        raise errors.notification_not_found(notification_id)
    view = _notification_view(row)
    await session.commit()
    return view


# -- mention picker ----------------------------------------------------------------------------


def _like_pattern(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@threads_router.get("/mentions/users")
async def mention_candidates(
    user: EditDraft,
    session: Session,
    q: Annotated[str, Query(max_length=200)] = "",
) -> list[MentionUser]:
    """Active human users holding ``edit_draft`` whose display name contains ``q``."""
    bind_log_context(user_id=user.id)
    statement = (
        select(User.id, User.display_name)
        .where(
            User.id.in_(threads.mentionable_users()),
            User.kind == UserKind.HUMAN,
        )
        .order_by(func.lower(User.display_name), User.id)
        .limit(MENTION_PICKER_LIMIT)
    )
    if q.strip():
        statement = statement.where(User.display_name.ilike(_like_pattern(q.strip())))
    rows = await session.execute(statement)
    return [MentionUser(id=user_id, display_name=name) for user_id, name in rows]
