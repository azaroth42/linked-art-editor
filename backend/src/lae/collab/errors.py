"""Error codes of comment threads, watches and notifications (contract 2.9 §2.6)."""

from __future__ import annotations

from collections.abc import Collection
from typing import Final
from uuid import UUID

from fastapi import status

from lae.api.errors import ApiError

THREAD_NOT_FOUND: Final = "LAE-COLLAB-001"
"""404: no such thread; params ``id``."""

UNKNOWN_MENTION: Final = "LAE-COLLAB-002"
"""422: a mention names no active user with ``edit_draft``; params ``ids`` (sorted)."""

TOO_MANY_MENTIONS: Final = "LAE-COLLAB-003"
"""422: more than ``max`` distinct mentions; params ``max``."""

BAD_ANCHOR: Final = "LAE-COLLAB-004"
"""422: the anchor is neither the record's URI nor one of its node IRIs; params ``anchor_iri``."""

NOTIFICATION_NOT_FOUND: Final = "LAE-COLLAB-005"
"""404: no such notification for the caller; params ``id``."""

THREAD_RESOLVED: Final = "LAE-COLLAB-006"
"""409: the thread is resolved and takes no comment; params ``id``."""

WATCH_TARGET_NOT_FOUND: Final = "LAE-COLLAB-007"
"""404: unknown watch target; params ``kind``, ``id``."""

COLLAB_CODES: Final = (
    THREAD_NOT_FOUND,
    UNKNOWN_MENTION,
    TOO_MANY_MENTIONS,
    BAD_ANCHOR,
    NOTIFICATION_NOT_FOUND,
    THREAD_RESOLVED,
    WATCH_TARGET_NOT_FOUND,
)
"""Every code of this module."""


def thread_not_found(thread_id: UUID) -> ApiError:
    """404 ``LAE-COLLAB-001``."""
    return ApiError(status.HTTP_404_NOT_FOUND, THREAD_NOT_FOUND, {"id": str(thread_id)})


def unknown_mentions(ids: Collection[UUID]) -> ApiError:
    """422 ``LAE-COLLAB-002``."""
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        UNKNOWN_MENTION,
        {"ids": sorted(str(user_id) for user_id in ids)},
    )


def too_many_mentions(maximum: int) -> ApiError:
    """422 ``LAE-COLLAB-003``."""
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, TOO_MANY_MENTIONS, {"max": maximum})


def bad_anchor(anchor_iri: str) -> ApiError:
    """422 ``LAE-COLLAB-004``."""
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, BAD_ANCHOR, {"anchor_iri": anchor_iri})


def notification_not_found(notification_id: int) -> ApiError:
    """404 ``LAE-COLLAB-005`` (also for another user's notification)."""
    return ApiError(status.HTTP_404_NOT_FOUND, NOTIFICATION_NOT_FOUND, {"id": notification_id})


def thread_resolved(thread_id: UUID) -> ApiError:
    """409 ``LAE-COLLAB-006``."""
    return ApiError(status.HTTP_409_CONFLICT, THREAD_RESOLVED, {"id": str(thread_id)})


def watch_target_not_found(kind: str, target_id: str) -> ApiError:
    """404 ``LAE-COLLAB-007``."""
    return ApiError(
        status.HTTP_404_NOT_FOUND, WATCH_TARGET_NOT_FOUND, {"kind": kind, "id": target_id}
    )
