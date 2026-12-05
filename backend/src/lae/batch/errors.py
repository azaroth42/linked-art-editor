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


# -- batch import (Step 2.15, contract 2.15 §2.8) ------------------------------------------------
#
# *Raised* codes answer a request and nothing was written. *Item* codes are diagnostics on an
# ``edit_batch_items`` row (severity ``violation``); such an item is never written. *Outcome*
# codes appear only in an item's ``commit_outcome`` / ``revert_outcome``.

IMPORT_UNREADABLE: Final = "LAE-IMPORT-001"
"""Raised, 422: the input cannot be read; ``reason`` (``encoding``, ``gzip``, ``empty``,
``header``, ``columns``, ``suffix``, ``format``), ``detail``."""

IMPORT_TOO_LARGE: Final = "LAE-IMPORT-002"
"""Raised, 413: more than ``Settings.import_max_bytes`` of input; ``max_bytes``."""

IMPORT_BAD_MAPPING: Final = "LAE-IMPORT-003"
"""Raised, 422: the CSV mapping is invalid; ``reason``, ``path``, ``value``."""

IMPORT_DIGEST_MISSING: Final = "LAE-IMPORT-004"
"""Raised, 428: the commit of an import names no ``review_digest``."""

IMPORT_DIGEST_STALE: Final = "LAE-IMPORT-005"
"""Raised, 409: ``review_digest`` is not the batch's; ``review_digest`` (the current one)."""

IMPORT_BAD_DECISION: Final = "LAE-IMPORT-006"
"""Raised, 422: a decision is not allowed; ``seq``, ``decision``, ``reason`` (``unknown_seq``,
``not_create``, ``no_candidates``, ``not_candidate``, ``alias``)."""

IMPORT_COMMIT_BEGAN: Final = "LAE-IMPORT-007"
"""Raised, 409: decisions after the commit began."""

ITEM_NOT_A_RECORD: Final = "LAE-IMPORT-010"
"""Item: not a record; ``reason`` (``json``, ``not_object``, ``no_type``, ``field_count``,
``field_too_large``, ``nul``, ``number_range``)."""

ITEM_CELL: Final = "LAE-IMPORT-011"
"""Item: a CSV cell cannot be placed (path: the slot's JSON Pointer); ``column``, ``slot``,
``value``, ``reason``."""

ITEM_BAD_ID: Final = "LAE-IMPORT-012"
"""Item: its ``id`` names no record it may create or update; ``id``, ``reason``."""

ITEM_REPEATED: Final = "LAE-IMPORT-013"
"""Item: the same ``id`` (or source URI) as an earlier item; ``id``, ``first_seq``."""

ITEM_UNKNOWN_CLASS: Final = "LAE-IMPORT-014"
"""Item: the ``type`` is not a record class with a UI Profile; ``type``."""

ITEM_UNIT_TOO_LARGE: Final = "LAE-IMPORT-015"
"""Item: its unit has more than ``CHUNK_SIZE`` items; ``size``, ``limit``."""

ITEM_UNPROJECTABLE: Final = "LAE-IMPORT-016"
"""Item: the document cannot be projected (ADR-0047); ``reason``."""

ITEM_TOO_LARGE: Final = "LAE-IMPORT-017"
"""Item: the document is too large or too deep; ``max_bytes`` or ``max_depth``."""

OUTCOME_SKIPPED: Final = "LAE-IMPORT-020"
"""Outcome: not written, decision ``skip``; ``seq``."""

OUTCOME_LINKED: Final = "LAE-IMPORT-021"
"""Outcome: not written, decision ``link``; ``seq``, ``duplicate_of``."""

OUTCOME_UNIT_REFUSED: Final = "LAE-IMPORT-022"
"""Outcome: not written (or not reverted) because another item of its unit was refused (or
left); ``seq``, ``by_seq``."""

OUTCOME_INVALID: Final = "LAE-IMPORT-023"
"""Outcome: not written, the item is ``invalid`` or has an item code; ``seq``, ``codes``."""

OUTCOME_ALIAS_TAKEN: Final = "LAE-IMPORT-024"
"""Outcome: not written, its source URI became another record's alias since staging; ``seq``,
``alias_uri``, ``record_id``."""

ITEM_CODES: Final = (
    ITEM_NOT_A_RECORD,
    ITEM_CELL,
    ITEM_BAD_ID,
    ITEM_REPEATED,
    ITEM_UNKNOWN_CLASS,
    ITEM_UNIT_TOO_LARGE,
    ITEM_UNPROJECTABLE,
    ITEM_TOO_LARGE,
)
"""The codes that keep an item from being written (``LAE-IMPORT-023``)."""

IMPORT_CODES: Final = (
    IMPORT_UNREADABLE,
    IMPORT_TOO_LARGE,
    IMPORT_BAD_MAPPING,
    IMPORT_DIGEST_MISSING,
    IMPORT_DIGEST_STALE,
    IMPORT_BAD_DECISION,
    IMPORT_COMMIT_BEGAN,
    *ITEM_CODES,
    OUTCOME_SKIPPED,
    OUTCOME_LINKED,
    OUTCOME_UNIT_REFUSED,
    OUTCOME_INVALID,
    OUTCOME_ALIAS_TAKEN,
)
"""Every ``LAE-IMPORT-*`` code; equal to the ``LAE-IMPORT-*`` keys of ``errors.json``."""


def import_unreadable(reason: str, detail: str = "") -> ApiError:
    """422 ``LAE-IMPORT-001``."""
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        IMPORT_UNREADABLE,
        {"reason": reason, "detail": detail[:200]},
    )


def import_too_large(max_bytes: int) -> ApiError:
    """413 ``LAE-IMPORT-002``."""
    return ApiError(status.HTTP_413_CONTENT_TOO_LARGE, IMPORT_TOO_LARGE, {"max_bytes": max_bytes})


def bad_mapping(reason: str, path: str = "", value: Any = None) -> ApiError:
    """422 ``LAE-IMPORT-003``."""
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        IMPORT_BAD_MAPPING,
        {"reason": reason, "path": path, "value": value},
    )


def digest_missing() -> ApiError:
    """428 ``LAE-IMPORT-004``."""
    return ApiError(status.HTTP_428_PRECONDITION_REQUIRED, IMPORT_DIGEST_MISSING)


def digest_stale(current: str) -> ApiError:
    """409 ``LAE-IMPORT-005``."""
    return ApiError(status.HTTP_409_CONFLICT, IMPORT_DIGEST_STALE, {"review_digest": current})


def bad_decision(seq: int, decision: str, reason: str) -> ApiError:
    """422 ``LAE-IMPORT-006``."""
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        IMPORT_BAD_DECISION,
        {"seq": seq, "decision": decision, "reason": reason},
    )


def commit_began() -> ApiError:
    """409 ``LAE-IMPORT-007``."""
    return ApiError(status.HTTP_409_CONFLICT, IMPORT_COMMIT_BEGAN)
