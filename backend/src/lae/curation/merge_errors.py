"""Codes and errors of merge and unmerge (``LAE-MERGE-NNN``; contract 2.6 §2.7).

Bodies are ``{code, path, params}`` (``lae.api.errors``). Every code has an English message under
the same key in ``frontend/public/locales/en/errors.json`` (a test keeps ``MERGE_CODES`` equal to
the ``LAE-MERGE-*`` keys there). None of these errors has written anything.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final
from uuid import UUID

from fastapi import status

from lae.api.errors import ApiError

ACTIVE_DRAFT: Final = "LAE-MERGE-001"
"""409: the source or the target has a draft with edits (the guide's ``merge.active_draft``);
params ``record_id``, ``draft_epoch``."""

NOT_MERGEABLE: Final = "LAE-MERGE-002"
"""409: the source or the target is not active, or was never published; ``id``, ``status``,
``version``."""

DIFFERENT_CLASSES: Final = "LAE-MERGE-003"
"""409: source and target are of different classes; ``source_type``, ``target_type``."""

TOO_MANY_REFERRERS: Final = "LAE-MERGE-004"
"""409: more records refer to the source than one merge may rewrite; ``limit``."""

IN_VALUE_SET: Final = "LAE-MERGE-005"
"""409: a Value Set lists the source; ``vocabularies``."""

CHANGED_SINCE_PLAN: Final = "LAE-MERGE-006"
"""409: the source or the target changed since the plan, or a record the merged document refers
to did; ``id``, ``expected_version``, ``version``, ``status``."""

REFERRERS_UNSTABLE: Final = "LAE-MERGE-007"
"""409: the records referring to the source kept changing during the merge; ``attempts``."""

INVALID_MERGED_DOCUMENT: Final = "LAE-MERGE-008"
"""422: the merged document is not valid (``diagnostics``: its violations, ordered) or cannot be
edited (``projection_code``)."""

REFERRER_NOT_EXPANDABLE: Final = "LAE-MERGE-009"
"""422: a referring record's new data cannot be expanded; ``id``."""

UNKNOWN_BATCH: Final = "LAE-MERGE-010"
"""404: no merge batch with this id; ``id``."""

ALREADY_UNDONE: Final = "LAE-MERGE-011"
"""409: the merge was already undone; ``reverted_at``."""

LATER_MERGE: Final = "LAE-MERGE-012"
"""409: a later merge into the same target must be undone first; ``batches`` (ids)."""

STATE_MOVED: Final = "LAE-MERGE-013"
"""409: the records are no longer as the merge left them; ``id``, ``status``, ``version``."""

TARGET_EDITED: Final = "LAE-MERGE-014"
"""409: the target was edited after the merge; ``since_version``, ``version``."""

INVALID_REQUEST: Final = "LAE-MERGE-015"
"""422: source and target are one record (``reason = same_record``), or the field plan is invalid
(``reason = field_plan``, ``property``)."""

MERGE_CODES: Final = (
    ACTIVE_DRAFT,
    NOT_MERGEABLE,
    DIFFERENT_CLASSES,
    TOO_MANY_REFERRERS,
    IN_VALUE_SET,
    CHANGED_SINCE_PLAN,
    REFERRERS_UNSTABLE,
    INVALID_MERGED_DOCUMENT,
    REFERRER_NOT_EXPANDABLE,
    UNKNOWN_BATCH,
    ALREADY_UNDONE,
    LATER_MERGE,
    STATE_MOVED,
    TARGET_EDITED,
    INVALID_REQUEST,
)
"""Every code of this module, in the order of contract 2.6 §2.7."""

STATUS_OF: Final = {
    ACTIVE_DRAFT: status.HTTP_409_CONFLICT,
    NOT_MERGEABLE: status.HTTP_409_CONFLICT,
    DIFFERENT_CLASSES: status.HTTP_409_CONFLICT,
    TOO_MANY_REFERRERS: status.HTTP_409_CONFLICT,
    IN_VALUE_SET: status.HTTP_409_CONFLICT,
    CHANGED_SINCE_PLAN: status.HTTP_409_CONFLICT,
    REFERRERS_UNSTABLE: status.HTTP_409_CONFLICT,
    INVALID_MERGED_DOCUMENT: status.HTTP_422_UNPROCESSABLE_CONTENT,
    REFERRER_NOT_EXPANDABLE: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UNKNOWN_BATCH: status.HTTP_404_NOT_FOUND,
    ALREADY_UNDONE: status.HTTP_409_CONFLICT,
    LATER_MERGE: status.HTTP_409_CONFLICT,
    STATE_MOVED: status.HTTP_409_CONFLICT,
    TARGET_EDITED: status.HTTP_409_CONFLICT,
    INVALID_REQUEST: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


class MergeError(ApiError):
    """A merge or unmerge that was refused; nothing was written."""


def merge_error(code: str, params: dict[str, Any]) -> MergeError:
    """The error of ``code`` (one of ``MERGE_CODES``) with ``params``."""
    return MergeError(STATUS_OF[code], code, params)


def active_draft(record_id: UUID, draft_epoch: int) -> MergeError:
    """409 ``LAE-MERGE-001``."""
    return merge_error(ACTIVE_DRAFT, {"record_id": str(record_id), "draft_epoch": draft_epoch})


def not_mergeable(record_id: UUID, record_status: str, version: int) -> MergeError:
    """409 ``LAE-MERGE-002``."""
    return merge_error(
        NOT_MERGEABLE, {"id": str(record_id), "status": record_status, "version": version}
    )


def different_classes(source_type: str, target_type: str) -> MergeError:
    """409 ``LAE-MERGE-003``."""
    return merge_error(DIFFERENT_CLASSES, {"source_type": source_type, "target_type": target_type})


def too_many_referrers(limit: int) -> MergeError:
    """409 ``LAE-MERGE-004``."""
    return merge_error(TOO_MANY_REFERRERS, {"limit": limit})


def in_value_set(vocabularies: Sequence[str]) -> MergeError:
    """409 ``LAE-MERGE-005``."""
    return merge_error(IN_VALUE_SET, {"vocabularies": list(vocabularies)})


def changed_since_plan(
    record_id: UUID, record_status: str, version: int, expected_version: int | None = None
) -> MergeError:
    """409 ``LAE-MERGE-006``."""
    return merge_error(
        CHANGED_SINCE_PLAN,
        {
            "id": str(record_id),
            "expected_version": expected_version,
            "version": version,
            "status": record_status,
        },
    )


def referrers_unstable(attempts: int) -> MergeError:
    """409 ``LAE-MERGE-007``."""
    return merge_error(REFERRERS_UNSTABLE, {"attempts": attempts})


def referrer_not_expandable(record_id: UUID) -> MergeError:
    """422 ``LAE-MERGE-009``."""
    return merge_error(REFERRER_NOT_EXPANDABLE, {"id": str(record_id)})


def unknown_batch(batch_id: UUID) -> MergeError:
    """404 ``LAE-MERGE-010``."""
    return merge_error(UNKNOWN_BATCH, {"id": str(batch_id)})


def already_undone(reverted_at: str) -> MergeError:
    """409 ``LAE-MERGE-011``."""
    return merge_error(ALREADY_UNDONE, {"reverted_at": reverted_at})


def later_merge(batches: Sequence[UUID]) -> MergeError:
    """409 ``LAE-MERGE-012``."""
    return merge_error(LATER_MERGE, {"batches": [str(batch) for batch in batches]})


def state_moved(record_id: UUID, record_status: str, version: int) -> MergeError:
    """409 ``LAE-MERGE-013``."""
    return merge_error(
        STATE_MOVED, {"id": str(record_id), "status": record_status, "version": version}
    )


def target_edited(since_version: int, version: int) -> MergeError:
    """409 ``LAE-MERGE-014``."""
    return merge_error(TARGET_EDITED, {"since_version": since_version, "version": version})


def same_record() -> MergeError:
    """422 ``LAE-MERGE-015`` (``reason = same_record``)."""
    return merge_error(INVALID_REQUEST, {"reason": "same_record", "property": None})


def bad_field_plan(prop: str) -> MergeError:
    """422 ``LAE-MERGE-015`` (``reason = field_plan``)."""
    return merge_error(INVALID_REQUEST, {"reason": "field_plan", "property": prop})
