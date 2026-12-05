"""Translation against a built index (Step 2.18, contract §5 tests 17-22; §3.3 items 12-15).

``translate_event(..., built_through=B)``: a record's first event above ``B`` is a replace, dead
letters at or below ``B`` are covered by the build, and ``built_through=None`` is 1.11's
translation byte for byte.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import asyncpg
import pyoxigraph
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.bootstrap.records import prepare
from lae.bootstrap.source import iter_source
from lae.corpus import CORPUS_DIR
from lae.rdf import diff_triples, expand_to_ntriples, owned_subjects
from lae.sparql.updates import build_delete_where_subjects, build_update
from lae.sync.errors import REVISION_MISSING, EventError
from lae.sync.events import UPDATE_SEPARATOR, subjects_of, translate_event
from tests.bootstrap.conftest import BASE_URI
from tests.publish.conftest import Caller
from tests.sync.conftest import (
    Network,
    Served,
    event,
    expected_store,
    insert_event,
    person,
    publish_edit,
    publish_new,
    rename,
    revision_lines,
)
from tests.sync.rebuild_support import record_triples
from tests.sync.test_events import all_subjects, delete_where_subjects

pytestmark = pytest.mark.usefixtures("queue")


async def latest_event(conn: asyncpg.Connection, record_id: UUID) -> Any:
    event_id = await conn.fetchval(
        "SELECT max(id) FROM outbox_events WHERE record_id = $1", record_id
    )
    return await event(conn, event_id)


async def mark(conn: asyncpg.Connection, status: str, *, record_id: UUID) -> None:
    await conn.execute(
        "UPDATE outbox_events SET status = $2::outbox_events_status, processed_at = now(), "
        "attempts = CASE WHEN $2 = 'failed' THEN 5 ELSE attempts END, "
        "last_error = CASE WHEN $2 = 'failed' THEN 'LAE-SYNC-004 {}' ELSE last_error END "
        "WHERE record_id = $1 AND status = 'pending'",
        record_id,
        status,
    )


def drop_node(data: dict[str, Any]) -> None:
    data["identified_by"][0]["content"] = "Version two"
    del data["identified_by"][1]  # a node only v1 has


async def test_built_through_none_is_todays_translation(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    """Every case of ``test_events.py``: insert, diff, no change, heal (one and two dead
    letters), drift-free delete; with ``None`` the 1.11 text exactly."""
    record_id, uri = await publish_new(served, editor, person("Version one", "Dropped later"))
    first = await latest_event(conn, record_id)
    v1 = await revision_lines(conn, record_id, 1)
    assert await translate_event(conn, first, built_through=None) == build_update([], v1)
    await mark(conn, "done", record_id=record_id)

    await publish_edit(served, network, editor, db_engine, record_id, drop_node)
    second = await latest_event(conn, record_id)
    v2 = await revision_lines(conn, record_id, 2)
    diff = build_update(*diff_triples(v1, v2))
    assert "DELETE WHERE" not in diff
    assert await translate_event(conn, second, built_through=None) == diff
    await mark(conn, "failed", record_id=record_id)  # a dead letter

    await publish_edit(served, network, editor, db_engine, record_id, rename("Version three"))
    await mark(conn, "failed", record_id=record_id)  # a second one
    await publish_edit(served, network, editor, db_engine, record_id, rename("Version four"))
    heal = await latest_event(conn, record_id)
    v4 = await revision_lines(conn, record_id, 4)
    subjects = await all_subjects(conn, record_id, uri, 1, 2, 3)
    assert await translate_event(conn, heal, built_through=None) == (
        build_delete_where_subjects(subjects) + UPDATE_SEPARATOR + build_update([], v4)
    )
    await mark(conn, "done", record_id=record_id)

    # A publish that changes no triple sends nothing.
    same = await insert_event(conn, record_id, "publish", 4, 4)
    assert await translate_event(conn, await event(conn, same), built_through=None) == ""
    await mark(conn, "done", record_id=record_id)

    gone = await insert_event(conn, record_id, "delete", 4, None)
    retract = await translate_event(conn, await event(conn, gone), built_through=None)
    assert retract == build_delete_where_subjects(await all_subjects(conn, record_id, uri, 4))
    # And the default is None.
    for event_id in (first.id, second.id, heal.id, same, gone):
        loaded = await event(conn, event_id)
        assert await translate_event(conn, loaded) == await translate_event(
            conn, loaded, built_through=None
        )


async def test_the_first_event_after_the_build_is_a_replace_and_the_next_a_diff(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    record_id, uri = await publish_new(served, editor, person("Built Bram"))
    built_through = (await latest_event(conn, record_id)).id
    await mark(conn, "done", record_id=record_id)
    await publish_edit(served, network, editor, db_engine, record_id, rename("Built Bram II"))
    touch = await latest_event(conn, record_id)
    v2 = await revision_lines(conn, record_id, 2)
    replace = await translate_event(conn, touch, built_through=built_through)
    assert replace == (
        build_delete_where_subjects(await all_subjects(conn, record_id, uri, 1))
        + UPDATE_SEPARATOR
        + build_update([], v2)
    )
    # The same event against a legacy index is a diff.
    assert "DELETE WHERE" not in await translate_event(conn, touch)
    await mark(conn, "done", record_id=record_id)
    await publish_edit(served, network, editor, db_engine, record_id, rename("Built Bram III"))
    later = await latest_event(conn, record_id)
    v3 = await revision_lines(conn, record_id, 3)
    assert await translate_event(conn, later, built_through=built_through) == build_update(
        *diff_triples(v2, v3)
    )
    # A failed event in between still counts as a touch (any status).
    await mark(conn, "failed", record_id=record_id)
    await publish_edit(served, network, editor, db_engine, record_id, rename("Built Bram IV"))
    after_failed = await latest_event(conn, record_id)
    update = await translate_event(conn, after_failed, built_through=built_through)
    assert set(delete_where_subjects(update)) == await all_subjects(conn, record_id, uri, 2, 3)
    # A delete as the first touch is a retract of from_version's subjects.
    record_b, uri_b = await publish_new(served, editor, person("Deleted Dodd"))
    built_b = (await latest_event(conn, record_b)).id
    await mark(conn, "done", record_id=record_b)
    gone = await insert_event(conn, record_b, "delete", 1, None)
    assert await translate_event(
        conn, await event(conn, gone), built_through=built_b
    ) == build_delete_where_subjects(await all_subjects(conn, record_b, uri_b, 1))


async def test_first_touch_replace_repairs_an_index_built_by_another_expander(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    record_id, uri = await publish_new(served, editor, person("Expanded Eve"))
    built_through = (await latest_event(conn, record_id)).id
    await mark(conn, "done", record_id=record_id)
    v1 = await revision_lines(conn, record_id, 1)
    # Green holds another expander's v1: one triple the stored revision lacks, and a literal in
    # another form.
    exported = set(v1)
    literal = next(line for line in v1 if '"Expanded Eve"' in line)
    exported.discard(literal)
    exported.add(literal.replace('"Expanded Eve"', '"Expanded  Eve"'))
    exported.add(f'<{uri}> <http://www.w3.org/2000/01/rdf-schema#comment> "old expander" .')
    store = pyoxigraph.Store()
    for triple in expected_store(exported):
        store.add(pyoxigraph.Quad(triple.subject, triple.predicate, triple.object))
    assert record_triples(store, uri) != expected_store(v1)
    await publish_edit(served, network, editor, db_engine, record_id, rename("Expanded Eve II"))
    touch = await latest_event(conn, record_id)
    store.update(await translate_event(conn, touch, built_through=built_through))
    v2 = await revision_lines(conn, record_id, 2)
    assert record_triples(store, uri) == expected_store(v2)


async def test_a_dead_letter_at_or_below_the_build_no_longer_poisons_the_record(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    record_id, uri = await publish_new(served, editor, person("Poisoned Pratt"))
    await mark(conn, "done", record_id=record_id)
    await publish_edit(served, network, editor, db_engine, record_id, rename("Poisoned Pratt II"))
    dead = await latest_event(conn, record_id)
    assert (dead.from_version, dead.to_version) == (1, 2)
    await mark(conn, "failed", record_id=record_id)
    # Its from_version revision is gone: every heal over it is LAE-SYNC-001.
    await conn.execute(
        "DELETE FROM record_revisions WHERE record_id = $1 AND version = 1", record_id
    )
    await publish_edit(served, network, editor, db_engine, record_id, rename("Poisoned Pratt III"))
    after = await latest_event(conn, record_id)
    with pytest.raises(EventError) as raised:
        await translate_event(conn, after, built_through=None)
    assert raised.value.code == REVISION_MISSING
    for built_through in (dead.id, after.id - 1):  # at the dead letter, or above it
        update = await translate_event(conn, after, built_through=built_through)
        assert update == (
            build_delete_where_subjects(await all_subjects(conn, record_id, uri, 2))
            + UPDATE_SEPARATOR
            + build_update([], await revision_lines(conn, record_id, 3))
        )


async def test_a_dead_letter_above_the_build_still_widens_the_replace(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
) -> None:
    record_id, uri = await publish_new(served, editor, person("Version one", "Dropped later"))
    built_through = (await latest_event(conn, record_id)).id
    await mark(conn, "done", record_id=record_id)
    await publish_edit(served, network, editor, db_engine, record_id, drop_node)
    await mark(conn, "failed", record_id=record_id)  # above the build
    await publish_edit(served, network, editor, db_engine, record_id, rename("Version three"))
    heal = await latest_event(conn, record_id)
    update = await translate_event(conn, heal, built_through=built_through)
    assert update == (
        build_delete_where_subjects(await all_subjects(conn, record_id, uri, 1, 2))
        + UPDATE_SEPARATOR
        + build_update([], await revision_lines(conn, record_id, 3))
    )
    v1_only = subjects_of(await revision_lines(conn, record_id, 1)) - subjects_of(
        await revision_lines(conn, record_id, 2)
    )
    assert v1_only and v1_only <= set(delete_where_subjects(update))


def test_owned_subjects_cover_every_exported_subject() -> None:
    checked = 0
    for item in iter_source(CORPUS_DIR):
        record, _ = prepare(item, BASE_URI, 1, "en")
        if record is None:
            continue
        data = json.loads(record.data)
        lines = expand_to_ntriples(data, 1, record_uri=record.uri)
        missing = subjects_of(lines) - owned_subjects(data, record.uri)
        assert not missing, (record.uri, sorted(missing)[:5])
        checked += 1
    assert checked == 276
