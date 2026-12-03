"""Codes and errors of batch edits (``LAE-BATCH-NNN``; Step 2.8).

Bodies are ``{code, path, params}`` (``lae.api.errors``). Every code has an English message under
the same key in ``frontend/public/locales/en/errors.json`` (a test keeps ``BATCH_CODES`` equal
to the ``LAE-BATCH-*`` keys there). Raised errors have written nothing. The codes marked
*row* are never raised: they are the reason one record of a batch was not written (or not
restored), reported per row in the commit or revert answer.
"""

from __future__ import annotations

from typing import Any, Final
from uuid import UUID

from fastapi import status

from lae.api.errors import ApiError

UNKNOWN_BATCH: Final = "LAE-BATCH-001"
"""404: no edit batch with this id; ``id``."""

WRONG_STATUS: Final = "LAE-BATCH-002"
"""409: the batch is not in the status the action needs (commit: ``staged``; revert:
``committed``); ``status``, ``expected``."""

TOO_MANY_RECORDS: Final = "LAE-BATCH-003"
"""409: the selection has more records than one batch may change; ``limit``."""

INVALID_REQUEST: Final = "LAE-BATCH-004"
"""422: the request cannot be staged; ``reason`` (``selector``, ``path``, ``uri``,
``same_uri``, ``value``, ``search``), ``value``."""

SELECTION_UNAVAILABLE: Final = "LAE-BATCH-005"
"""503: the selection cannot be resolved now (QLever not configured or not answering, the index
behind a bulk load, a sync backlog); ``reason``."""

ACTIVE_DRAFT: Final = "LAE-BATCH-006"
"""*Row*: the record has a draft with edits; ``record_id``, ``draft_epoch``."""

CHANGED: Final = "LAE-BATCH-007"
"""*Row*: the record changed since the batch was staged (commit) or committed (revert);
``record_id``, ``expected_version``, ``version``."""

NOT_ACTIVE: Final = "LAE-BATCH-008"
"""*Row*: the record was deleted or merged; ``record_id``, ``status``."""

NEW_WARNINGS: Final = "LAE-BATCH-009"
"""*Row*: the change would add warnings the record does not have now; ``record_id``,
``warnings`` (diagnostics)."""

BATCH_CODES: Final = (
    UNKNOWN_BATCH,
    WRONG_STATUS,
    TOO_MANY_RECORDS,
    INVALID_REQUEST,
    SELECTION_UNAVAILABLE,
    ACTIVE_DRAFT,
    CHANGED,
    NOT_ACTIVE,
    NEW_WARNINGS,
)


def unknown_batch(batch_id: UUID) -> ApiError:
    """404 ``LAE-BATCH-001``."""
    return ApiError(status.HTTP_404_NOT_FOUND, UNKNOWN_BATCH, {"id": str(batch_id)})


def wrong_status(found: str, expected: str) -> ApiError:
    """409 ``LAE-BATCH-002``."""
    return ApiError(status.HTTP_409_CONFLICT, WRONG_STATUS, {"status": found, "expected": expected})


def too_many_records(limit: int) -> ApiError:
    """409 ``LAE-BATCH-003``."""
    return ApiError(status.HTTP_409_CONFLICT, TOO_MANY_RECORDS, {"limit": limit})


def invalid_request(reason: str, value: Any = None) -> ApiError:
    """422 ``LAE-BATCH-004``."""
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT, INVALID_REQUEST, {"reason": reason, "value": value}
    )


def selection_unavailable(reason: str) -> ApiError:
    """503 ``LAE-BATCH-005``."""
    return ApiError(status.HTTP_503_SERVICE_UNAVAILABLE, SELECTION_UNAVAILABLE, {"reason": reason})
