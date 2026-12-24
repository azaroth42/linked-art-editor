"""Diagnostic codes of the ``crdt-ws`` internal RPC (``LAE-CRDT-NNN``).

Bodies are ``{code, path, params}`` (``lae.api.errors``). Every code has an English message
under the same key in ``frontend/public/locales/en/errors.json`` (a test keeps the two equal).
"""

from __future__ import annotations

from typing import Final

INTERNAL_TOKEN_REQUIRED: Final = "LAE-CRDT-001"
"""401: ``X-Internal-Token`` is missing or wrong, or the server has no ``LAE_INTERNAL_TOKEN``."""

RECORD_NOT_FOUND: Final = "LAE-CRDT-002"
"""404: there is no record with this id."""

DRAFT_NOT_FOUND: Final = "LAE-CRDT-003"
"""404: the record has no draft."""

DRAFT_EXISTS: Final = "LAE-CRDT-004"
"""409: the record already has a draft, so one cannot be created from the given content."""

RECORD_NOT_EDITABLE: Final = "LAE-CRDT-005"
"""409: the record is deleted or merged."""

INVALID_UPDATE: Final = "LAE-CRDT-006"
"""422: the update is not base64 of a Yjs update."""

DRAFT_SUPERSEDED: Final = "LAE-CRDT-007"
"""409: the draft was published or discarded while the update was on its way."""

INVALID_CONTENT: Final = "LAE-CRDT-008"
"""422: the content cannot be hydrated; param ``projection_code`` (``LAE-PROJ-NNN``)."""

CRDT_WS_UNAVAILABLE: Final = "LAE-CRDT-009"
"""503 (raised by ``lae.crdt.client``): the ``crdt-ws`` process cannot be reached."""

UNPROJECTABLE_UPDATE: Final = "LAE-CRDT-010"
"""422: the update was refused: the draft would no longer project to JSON-LD. Nothing was saved.

Params ``record_id`` and ``reason`` (a value of ``lae.crdt.projectable.refusal_reason``, or
``not-applicable``)."""

INCOMPLETE_UPDATE: Final = "LAE-CRDT-011"
"""422: the update depends on changes the server does not have; nothing was saved (#215).

Param ``record_id``. Sent again together with what it depends on, it is accepted."""

FROZEN_DRAFT: Final = "LAE-CRDT-012"
"""409: the draft is frozen; it takes no more changes until it is published or discarded.

Either it was stored before #215 with changes that never arrived complete, or it cannot be
compacted and reached the freeze bound (#226). Param ``record_id``."""

UNREADABLE_DRAFT: Final = "LAE-CRDT-013"
"""409: the stored draft cannot be opened at all; discarding it is the only remedy (#345).

yrs panics on what is stored: updates accepted before #345 with clocks it cannot hold. Param
``record_id``."""

CRDT_CODES: Final = (
    INTERNAL_TOKEN_REQUIRED,
    RECORD_NOT_FOUND,
    DRAFT_NOT_FOUND,
    DRAFT_EXISTS,
    RECORD_NOT_EDITABLE,
    INVALID_UPDATE,
    DRAFT_SUPERSEDED,
    INVALID_CONTENT,
    CRDT_WS_UNAVAILABLE,
    UNPROJECTABLE_UPDATE,
    INCOMPLETE_UPDATE,
    FROZEN_DRAFT,
    UNREADABLE_DRAFT,
)
"""Every code of this module."""
