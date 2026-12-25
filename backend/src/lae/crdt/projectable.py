"""Whether a draft ``Doc`` can be snapshotted: the check ``crdt-ws`` runs before it persists.

``Room.snapshot`` projects the live document to JSON-LD (``draft_jsonld``) and sends it to the
api as JSON. An update that leaves a document this function refuses, or JSON nested deeper than
the serialisers on either side can carry, makes the draft's snapshot, validation, diff and
publish fail until the draft is discarded. ``lae.crdt.rooms`` therefore applies every incoming
update to a copy of the room's document (the *shadow*) and refuses the update when
``refusal_reason`` of the copy is not ``None`` (issue #215, ADR-0047).

The check is the snapshot's own projection, not an approximation of it: ``draft_jsonld`` is the
one function both call, so the two cannot drift. Validity is not checked here; an update that
removes ``type`` or empties a required property is accepted and reported by validation.
"""

from __future__ import annotations

from typing import Any, Final

from pycrdt import Doc

from lae.labels.derive import with_derived_label
from lae.logging import get_logger
from lae.projection import ProjectionError, project
from lae.vocab.equivalents import NOTHING_KNOWN, Equivalents

MAX_DOCUMENT_DEPTH: Final = 64
"""Deepest nesting of a draft's JSON-LD that an update may produce (``json_depth``).

The golden corpus nests at most 13 levels; the api cannot read a snapshot deeper than 198 levels
and ``crdt-ws`` cannot send one deeper than 254. A constant, not a setting."""

TOO_DEEP: Final = "too-deep"
"""Reason: ``project`` recursed too deep, or the JSON-LD nests deeper than the bound."""

PROJECTION_FAILED: Final = "projection-failed"
"""Reason: the projection raised something unexpected (logged); the check fails closed."""

logger = get_logger(__name__)


def draft_jsonld(doc: Doc[Any], label_language: str, known: Equivalents) -> dict[str, Any]:
    """The draft as ``Room.snapshot`` delivers it: projected, with its derived root ``_label``.

    ``known`` is what the concept records here state (``lae.vocab.recognised``)."""
    return with_derived_label(project(doc), label_language, known)


def json_depth(value: object) -> int:
    """Nesting depth: a scalar is 0, an object or array is 1 + the depth of its deepest member.

    Iterative (no recursion), so it never raises ``RecursionError``.
    """
    deepest = 0
    stack: list[tuple[object, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if isinstance(current, dict):
            members: Any = current.values()
        elif isinstance(current, list | tuple):
            members = current
        else:
            continue
        depth += 1
        deepest = max(deepest, depth)
        stack.extend((member, depth) for member in members)
    return deepest


def refusal_reason(doc: Doc[Any], label_language: str) -> str | None:
    """``None`` if ``Room.snapshot`` would succeed on ``doc`` and deliver it; else why not.

    First match wins: the ``ProjectionError`` code (in practice ``LAE-PROJ-005``); ``"too-deep"``
    when ``project`` raises ``RecursionError`` or the JSON-LD nests deeper than
    ``MAX_DOCUMENT_DEPTH``; ``"projection-failed"`` for anything else (logged). Never raises
    (``KeyboardInterrupt`` and ``SystemExit`` excepted) and changes nothing.
    """
    try:
        # Which name becomes the label decides nothing here, so no concepts are looked up.
        jsonld = draft_jsonld(doc, label_language, NOTHING_KNOWN)
    except ProjectionError as exc:
        return exc.code
    except RecursionError:
        return TOO_DEEP
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:  # a pyo3 PanicException is a BaseException; fail closed
        logger.error("projection_failed", error=repr(exc))
        return PROJECTION_FAILED
    if json_depth(jsonld) > MAX_DOCUMENT_DEPTH:
        return TOO_DEEP
    return None
