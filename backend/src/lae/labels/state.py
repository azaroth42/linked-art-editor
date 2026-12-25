"""Which rule the stored labels were written by: ``sync_state['labels']`` (contract 1.19c §5.1).

``lae relabel`` writes it at the end of a complete run. Stored labels are **stale** while it does
not match the code (``LABELS_VERSION``), ``LAE_LABEL_LANGUAGE`` or the records here that stand for
a language or Primary Name (``RecognisedConcepts.label_digest``). The scheduler's job
``labels_refresh`` then recomputes them; until it has, ``GET /health/ready`` shows
``labels: "stale"``, and the api logs ``labels_stale`` when it starts.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final, Literal, NamedTuple

import asyncpg
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.autocomplete.store import driver_connection
from lae.bootstrap.common import get_sync_state, set_sync_state
from lae.labels.extract import LABELS_VERSION
from lae.vocab.recognised import load_recognised

STATE_KEY: Final = "labels"

LabelsStatus = Literal["ok", "stale", "unknown"]


class LabelsState(NamedTuple):
    """What stored labels depend on besides the records themselves."""

    version: int
    """``LABELS_VERSION``."""
    concepts: str
    """``RecognisedConcepts.label_digest``."""
    label_language: str


def wanted_state(digest: str, label_language: str) -> LabelsState:
    """The state of rows this code writes now."""
    return LabelsState(LABELS_VERSION, digest, label_language)


async def read_labels_state(conn: asyncpg.Connection) -> LabelsState | None:
    """The state of the last complete ``lae relabel``; ``None`` if there is none to read."""
    value = await get_sync_state(conn, STATE_KEY)
    if not isinstance(value, Mapping):
        return None
    version, concepts, language = (value.get(k) for k in LabelsState._fields)
    if not (isinstance(version, int) and isinstance(concepts, str) and isinstance(language, str)):
        return None
    return LabelsState(version, concepts, language)


async def write_labels_state(conn: asyncpg.Connection, state: LabelsState) -> None:
    """Store ``state``, finished now."""
    value: dict[str, Any] = {**state._asdict(), "finished_at": datetime.now(UTC).isoformat()}
    await set_sync_state(conn, {STATE_KEY: value})


async def labels_stale(conn: asyncpg.Connection, label_language: str) -> bool:
    """Whether stored labels may differ from what this code would write under
    ``label_language``. A database without any label is not stale."""
    state = await read_labels_state(conn)
    if state is None:
        return bool(await conn.fetchval("SELECT EXISTS (SELECT 1 FROM entity_labels)"))
    digest = (await load_recognised(conn)).label_digest
    return state != wanted_state(digest, label_language)


async def check_labels(engine: AsyncEngine, label_language: str) -> LabelsStatus:
    """The ``labels`` component of ``GET /health/ready``."""
    async with AsyncSession(engine) as session:
        stale = await labels_stale(await driver_connection(session), label_language)
    return "stale" if stale else "ok"
