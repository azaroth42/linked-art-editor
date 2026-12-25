"""Writing a published local record's labels to ``entity_labels`` (Phase 1, Step 1.5).

Called inside the publish transaction (Step 1.10). Only the columns this step owns are written;
``metatype_uris``, ``vocab_ids`` and ``usage_count`` keep their values on update (``lae.vocab``
maintains them). Afterwards the metatypes the record states inline on the concepts it references
(and, for a concept record, its own) are added to those concepts' rows
(``lae.vocab.metatypes.harvest_record_metatypes``, Phase 2 Step 2.1, ADR-0032).

Directly after the row, in the same transaction, the names autocomplete finds the record by are
written (``lae.autocomplete.store.write_entity``, issue #304, ADR-0073). Every path that publishes
a version comes through here, so a published record is found by its names at once.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import asyncpg
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from lae.autocomplete.facts import facts_of
from lae.autocomplete.store import driver_connection, write_entity
from lae.db.models import EntityLabel, EntityLabelStatus, Record
from lae.labels.defaults import LOCAL_SOURCE
from lae.labels.extract import labels_from_record
from lae.vocab.equivalents import Equivalents
from lae.vocab.metatypes import harvest_record_metatypes


def primary_classification(jsonld: Mapping[str, Any]) -> str | None:
    """Return the ``id`` of the first ``classified_as`` entry that has one, else ``None``."""
    classified_as = jsonld.get("classified_as")
    entries = classified_as if isinstance(classified_as, list) else [classified_as]
    for entry in entries:
        if isinstance(entry, Mapping) and isinstance(entry.get("id"), str):
            classification: str = entry["id"]
            return classification
    return None


async def upsert_entity_labels_for_record(
    session: AsyncSession, record: Record, label_language: str, known: Equivalents
) -> None:
    """Insert or update the ``entity_labels`` row of ``record`` from its published JSON-LD, write
    its names for autocomplete, then harvest the metatypes it states inline.

    ``label_language`` is ``Settings.label_language``: the default label prefers a primary name
    in it (``lae.labels.extract.labels_from_record``, Step 1.19a). ``known`` is what the concept
    records here state (``lae.vocab.recognised``), loaded once by the caller for all it writes.
    """
    labels, default_label = labels_from_record(record.data, label_language, known)
    values: dict[str, Any] = {
        "type": record.type,
        "labels": labels,
        "default_label": default_label,
        "primary_classification": primary_classification(record.data),
        "source": LOCAL_SOURCE,
        "status": EntityLabelStatus.PUBLISHED,
    }
    statement = insert(EntityLabel).values(uri=record.uri, **values)
    statement = statement.on_conflict_do_update(
        index_elements=[EntityLabel.uri], set_={**values, "updated_at": func.now()}
    )
    await session.execute(statement)
    await _write_names(session, record)
    await harvest_record_metatypes(session, record.data)


async def _write_names(session: AsyncSession, record: Record) -> None:
    """``write_entity`` for ``record``; its database errors are raised as the session's are, so
    that the callers' repeat of a deadlocked transaction (``40P01``) covers them."""
    conn = await driver_connection(session)
    try:
        await write_entity(conn, record.uri, record.type, facts_of(record.type, record.data))
    except asyncpg.PostgresError as error:
        raise DBAPIError("lae.autocomplete.store.write_entity", None, error) from error
