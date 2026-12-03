"""Comment threads and comments (Step 2.9; spec §4 "Anchored Discussions").

A thread is anchored to a record: its URI, or one of its internal node IRIs
(``<uri>/node/…``, e.g. a ``Dimension``; the editor renders them as ``data-anchor-iri``). It is
``open`` until resolved; a resolved thread takes no comment (409 ``LAE-COLLAB-006``).

**Mentions.** The client sends the user ids it resolved (``mentions``); the server never parses
the body for them. Each must be an active user holding ``edit_draft`` (an agent with it is a
valid mention, stored and not notified in Phase 2), at most ``MAX_MENTIONS`` distinct ids (422
``LAE-COLLAB-002`` / ``-003``; nothing is written). A comment, its thread when it opens one,
and its ``mention`` notifications (``lae.collab.notify.emit``: the mentioned users, never the
author, humans only) are one transaction. The thread's row is locked ``FOR UPDATE`` while a
comment is added or the thread resolved, so a comment never lands on a resolved thread.

Every function takes the caller's session and commits nothing; the router commits.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Final
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Select, any_, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from lae.auth import CurrentUser
from lae.collab import errors
from lae.collab.notify import Mentioned, Notice, emit
from lae.db.models import Comment, CommentThread, CommentThreadStatus, Record, Role, User, UserRole
from lae.ids import NODE_PATH

MAX_MENTIONS: Final = 20
"""Distinct users one comment may mention (contract 2.9 §3.4 item 21)."""

MAX_BODY: Final = 10_000
"""Characters of a comment."""

MENTIONABLE_PERMISSION: Final = "edit_draft"


class CommentView(BaseModel):
    """One comment."""

    id: UUID
    thread_id: UUID
    author_id: UUID
    body: str
    mentions: list[UUID]
    created_at: datetime


class ThreadView(BaseModel):
    """A thread with its comments, oldest first."""

    id: UUID
    record_id: UUID
    anchor_iri: str
    status: CommentThreadStatus
    created_by: UUID
    created_at: datetime
    resolved_by: UUID | None
    resolved_at: datetime | None
    comments: list[CommentView]


def _comment_view(comment: Comment) -> CommentView:
    return CommentView(
        id=comment.id,
        thread_id=comment.thread_id,
        author_id=comment.author_id,
        body=comment.body,
        mentions=list(comment.mentions),
        created_at=comment.created_at,
    )


def _thread_view(thread: CommentThread, comments: Sequence[Comment]) -> ThreadView:
    return ThreadView(
        id=thread.id,
        record_id=thread.record_id,
        anchor_iri=thread.anchor_iri,
        status=thread.status,
        created_by=thread.created_by,
        created_at=thread.created_at,
        resolved_by=thread.resolved_by,
        resolved_at=thread.resolved_at,
        comments=[_comment_view(comment) for comment in comments],
    )


def check_anchor(record: Record, anchor_iri: str) -> None:
    """422 ``LAE-COLLAB-004`` unless ``anchor_iri`` is the record's URI or one of its node IRIs."""
    prefix = record.uri + NODE_PATH
    if anchor_iri != record.uri and not (
        anchor_iri.startswith(prefix) and len(anchor_iri) > len(prefix)
    ):
        raise errors.bad_anchor(anchor_iri)


def mentionable_users() -> Select[UUID]:
    """Active users holding ``edit_draft`` now (a ``select`` of ``users.id``)."""
    return (
        select(User.id)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(User.is_active, literal(MENTIONABLE_PERMISSION) == any_(Role.permissions))
    )


async def check_mentions(session: AsyncSession, mentions: Sequence[UUID]) -> list[UUID]:
    """The distinct mentioned ids, in the order given; 422 for too many or unknown ones."""
    distinct = list(dict.fromkeys(mentions))
    if len(distinct) > MAX_MENTIONS:
        raise errors.too_many_mentions(MAX_MENTIONS)
    if not distinct:
        return []
    found = set((await session.scalars(mentionable_users().where(User.id.in_(distinct)))).all())
    unknown = [user_id for user_id in distinct if user_id not in found]
    if unknown:
        raise errors.unknown_mentions(unknown)
    return distinct


async def _comments(session: AsyncSession, thread_ids: Sequence[UUID]) -> dict[UUID, list[Comment]]:
    found: dict[UUID, list[Comment]] = {thread_id: [] for thread_id in thread_ids}
    if not thread_ids:
        return found
    rows = await session.scalars(
        select(Comment)
        .where(Comment.thread_id.in_(thread_ids))
        .order_by(Comment.created_at, Comment.id)
    )
    for comment in rows:
        found[comment.thread_id].append(comment)
    return found


async def list_threads(session: AsyncSession, record_id: UUID) -> list[ThreadView]:
    """Every thread of the record with its comments, oldest thread first."""
    threads = list(
        (
            await session.scalars(
                select(CommentThread)
                .where(CommentThread.record_id == record_id)
                .order_by(CommentThread.created_at, CommentThread.id)
            )
        ).all()
    )
    comments = await _comments(session, [thread.id for thread in threads])
    return [_thread_view(thread, comments[thread.id]) for thread in threads]


async def _add_comment(
    session: AsyncSession,
    thread: CommentThread,
    body: str,
    mentions: list[UUID],
    user: CurrentUser,
) -> Comment:
    comment = Comment(thread_id=thread.id, author_id=user.id, body=body, mentions=mentions)
    session.add(comment)
    await session.flush()
    await session.refresh(comment)
    if mentions:
        await emit(
            session,
            [
                Notice(
                    Mentioned(
                        actor_id=user.id,
                        record_id=thread.record_id,
                        thread_id=thread.id,
                        comment_id=comment.id,
                    ),
                    users=mentions,
                )
            ],
        )
    return comment


async def create_thread(
    session: AsyncSession,
    record: Record,
    anchor_iri: str,
    body: str,
    mentions: Sequence[UUID],
    user: CurrentUser,
) -> ThreadView:
    """Open a thread on ``anchor_iri`` with its first comment (and its mentions)."""
    check_anchor(record, anchor_iri)
    mentioned = await check_mentions(session, mentions)
    thread = CommentThread(record_id=record.id, anchor_iri=anchor_iri, created_by=user.id)
    session.add(thread)
    await session.flush()
    await session.refresh(thread)
    comment = await _add_comment(session, thread, body, mentioned, user)
    return _thread_view(thread, [comment])


async def _locked_thread(session: AsyncSession, thread_id: UUID) -> CommentThread:
    thread = await session.scalar(
        select(CommentThread)
        .where(CommentThread.id == thread_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if thread is None:
        raise errors.thread_not_found(thread_id)
    return thread


async def add_comment(
    session: AsyncSession,
    thread_id: UUID,
    body: str,
    mentions: Sequence[UUID],
    user: CurrentUser,
) -> CommentView:
    """Add a comment to an open thread; 404 ``LAE-COLLAB-001``, 409 ``LAE-COLLAB-006``."""
    thread = await _locked_thread(session, thread_id)
    if thread.status is CommentThreadStatus.RESOLVED:
        raise errors.thread_resolved(thread_id)
    mentioned = await check_mentions(session, mentions)
    return _comment_view(await _add_comment(session, thread, body, mentioned, user))


async def resolve_thread(session: AsyncSession, thread_id: UUID, user: CurrentUser) -> ThreadView:
    """Resolve the thread (idempotent: a resolved thread is returned as it is)."""
    thread = await _locked_thread(session, thread_id)
    if thread.status is CommentThreadStatus.OPEN:
        # Read before the attributes change: an autoflush must not write half of them.
        now = await session.scalar(select(func.now()))
        thread.status = CommentThreadStatus.RESOLVED
        thread.resolved_by = user.id
        thread.resolved_at = now
        await session.flush()
    comments = await _comments(session, [thread.id])
    return _thread_view(thread, comments[thread.id])
