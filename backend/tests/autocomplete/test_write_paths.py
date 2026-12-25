"""Every path that writes a published name writes the names tables (contract 2.20c §3.3, §7 tests
25 to 31 and 36). After each operation the rows are compared with a computation from the published
data, and the endpoint is asked.

The bootstrap's and the sidecars' paths are in ``test_bulk_paths.py``.
"""

from __future__ import annotations

from typing import Any

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

import lae.labels.upsert as upsert_module
import lae.publish.service as publish_module
from lae.projection import ops
from tests.auth.conftest import Served
from tests.autocomplete.support import (
    ask,
    assert_audited,
    assert_current,
    assert_gone,
    connect,
    found_uris,
    set_state,
    stored,
)
from tests.batch.conftest import (
    PAINTING,
    SCULPTURE,
    Curated,
    act,
    bulk_load,
    jsonl,
    new_uri,
    person_doc,
    stage,
    thing,
)
from tests.batch.test_import_revert import TITLES, committed_import, reverted
from tests.labels.relabel_support import run as run_relabel
from tests.merge.conftest import merged, published_person, published_referrer, unmerge
from tests.publish.conftest import (
    NO_PRIMARY_NAME,
    Caller,
    Network,
    edit,
    new_draft,
    open_draft,
    painting,
    person,
    publish,
)
from tests.search.conftest import word
from tests.sync.conftest import publish_edit, publish_new, rename

pytestmark = pytest.mark.usefixtures("ready")


def add_name(content: str) -> Any:
    return lambda doc: ops.add_node(doc, "identified_by", {"type": "Name", "content": content})


async def row_versions(db_url: str, uri: str) -> list[tuple[str, Any]]:
    """Physical version of every row of ``uri`` in the three tables: a write changes it."""
    async with connect(db_url) as conn:
        rows = await conn.fetch(
            """
            WITH e AS (SELECT eid, ctid, xmin FROM autocomplete_entities WHERE uri = $1)
            SELECT 'e' AS t, ctid::text AS place, xmin::text AS xmin FROM e
            UNION ALL SELECT 'n', n.ctid::text, n.xmin::text FROM autocomplete_names n JOIN e
                      USING (eid)
            UNION ALL SELECT 'w', w.ctid::text, w.xmin::text FROM autocomplete_words w JOIN e
                      USING (eid)
            """,
            uri,
        )
    return sorted((row["t"], row["place"], row["xmin"]) for row in rows)


# -- 25, 26, 27: publish -------------------------------------------------------------------------


async def test_publish(
    served: Served, network: Network, editor: Caller, db_url: str, db_engine: AsyncEngine
) -> None:
    first, second, third = word(), word(), word()
    record_id, uri = await publish_new(served, editor, person(first))
    await assert_current(db_url, uri)
    assert await found_uris(served.client, editor.headers, first) == [uri]

    def add(data: dict[str, Any]) -> None:
        data["identified_by"].append({"type": "Name", "content": f"Also {second}"})
        data["_label"] = first

    await publish_edit(served, network, editor, db_engine, record_id, add)
    await assert_current(db_url, uri)
    for q in (first, second):
        assert await found_uris(served.client, editor.headers, q) == [uri]

    def replace(data: dict[str, Any]) -> None:  # renamed, and the second name removed
        data["identified_by"] = [{"type": "Name", "content": third}]
        data["_label"] = third

    await publish_edit(served, network, editor, db_engine, record_id, replace)
    await assert_current(db_url, uri)
    assert await found_uris(served.client, editor.headers, third) == [uri]
    for q in (first, second):
        assert await found_uris(served.client, editor.headers, q) == []


async def test_publish_of_a_bundle(
    served: Served, network: Network, editor: Caller, db_url: str
) -> None:
    maker, title = word(), word()
    _, maker_uri = await new_draft(served, editor, "Person", person(maker))
    assert await found_uris(served.client, editor.headers, maker) == []  # a draft is not found
    object_id, object_uri = await new_draft(
        served, editor, "HumanMadeObject", painting(title, maker_uri)
    )
    response = await publish(served, editor, object_id, NO_PRIMARY_NAME)
    assert response.status_code == 200, response.text
    await assert_current(db_url, maker_uri, object_uri)
    assert await found_uris(served.client, editor.headers, maker) == [maker_uri]
    assert await found_uris(served.client, editor.headers, title) == [object_uri]


async def test_publish_of_a_reclassified_record_and_its_context(
    served: Served, network: Network, editor: Caller, db_url: str, db_engine: AsyncEngine
) -> None:
    """The facts besides the names: the parents of a concept, which change without a name."""
    key = word()
    _, broad = await publish_new(served, editor, person(f"Broad {key}"), "Type")
    record_id, uri = await publish_new(served, editor, person(f"{key} narrow"), "Type")

    def under(data: dict[str, Any]) -> None:
        data["broader"] = [{"id": broad, "type": "Type"}]

    await publish_edit(served, network, editor, db_engine, record_id, under)
    await assert_current(db_url, uri)
    hits = await ask(served.client, editor.headers, key)
    assert [(hit["id"], hit["context"]) for hit in hits] == [(uri, f"Broad {key}"), (broad, None)]


async def test_a_publish_that_changes_no_name_writes_no_row(
    served: Served, network: Network, editor: Caller, db_url: str, db_engine: AsyncEngine
) -> None:
    key = word()
    record_id, uri = await publish_new(served, editor, person(key))
    before = await row_versions(db_url, uri)
    assert len(before) >= 3

    def note(data: dict[str, Any]) -> None:
        data["referred_to_by"] = [{"type": "LinguisticObject", "content": "A note"}]

    assert await publish_edit(served, network, editor, db_engine, record_id, note) == 2
    assert await row_versions(db_url, uri) == before
    # Context alone: the entity's row is written, its names and words are not.
    born = {
        "type": "Birth",
        "timespan": {
            "type": "TimeSpan",
            "begin_of_the_begin": "1901-01-01T00:00:00Z",
            "end_of_the_end": "1901-12-31T23:59:59Z",
        },
    }
    await publish_edit(
        served, network, editor, db_engine, record_id, lambda data: data.update(born=born)
    )
    after = await row_versions(db_url, uri)
    assert [row for row in after if row[0] != "e"] == [row for row in before if row[0] != "e"]
    assert after != before
    [hit] = await ask(served.client, editor.headers, key)
    assert hit["context"] == "1901–"


async def test_a_rolled_back_publish_leaves_the_tables(
    served: Served,
    network: Network,
    editor: Caller,
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key, other = word(), word()
    record_id, uri = await publish_new(served, editor, person(key))
    before = await row_versions(db_url, uri)
    await open_draft(network, record_id)
    await edit(network, record_id, editor.id, add_name(other))
    real = publish_module.upsert_entity_labels_for_record
    seen: list[bool] = []

    async def crash(session: Any, record: Any, language: str, known: Any) -> None:
        await real(session, record, language, known)
        seen.append(True)
        raise RuntimeError("after the names were written")

    with monkeypatch.context() as patch:
        patch.setattr(publish_module, "upsert_entity_labels_for_record", crash)
        with pytest.raises(RuntimeError):
            await publish(served, editor, record_id)
    assert seen == [True]
    assert await row_versions(db_url, uri) == before
    assert await found_uris(served.client, editor.headers, other) == []
    await assert_current(db_url, uri)


async def test_a_deadlock_while_writing_the_names_repeats_the_publish(
    served: Served,
    network: Network,
    editor: Caller,
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``write_entity`` uses the driver's connection, whose errors are not SQLAlchemy's. The
    publish repeats a transaction that PostgreSQL chose as the victim of a deadlock (``40P01``)
    only when it sees the error as it sees its own."""
    key, other = word(), word()
    record_id, uri = await publish_new(served, editor, person(key))
    await open_draft(network, record_id)
    await edit(network, record_id, editor.id, add_name(other))
    real = upsert_module.write_entity
    calls: list[str] = []

    async def victim_once(conn: Any, *args: Any) -> bool:
        calls.append(args[0])
        if len(calls) == 1:
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await real(conn, *args)

    monkeypatch.setattr(upsert_module, "write_entity", victim_once)
    response = await publish(served, editor, record_id)
    assert response.status_code == 200, response.text
    assert calls == [uri, uri]
    await assert_current(db_url, uri)
    assert await found_uris(served.client, editor.headers, other) == [uri]


async def test_names_of_any_length_are_published(
    served: Served, editor: Caller, db_url: str
) -> None:
    """Issue #302: no name can be too long for an index."""
    key = word()
    name = f"{key} {'é' * 3_000} {'word ' * 2_000}"
    _, uri = await publish_new(served, editor, person(name))
    await assert_current(db_url, uri)
    assert await found_uris(served.client, editor.headers, key) == [uri]


# -- 28, 29: delete, merge, unmerge --------------------------------------------------------------


async def test_delete(curated: Curated, editor: Caller, db_url: str) -> None:
    key = word()
    record_id, uri = await published_person(curated, editor, key)
    response = await curated.client.delete(f"/api/records/{record_id}", headers=editor.headers)
    assert response.status_code == 200, response.text
    await assert_gone(db_url, uri)
    assert await found_uris(curated.client, editor.headers, key) == []


async def test_merge_and_unmerge(curated: Curated, editor: Caller, db_url: str) -> None:
    one, two, title = word(), word(), word()
    source, source_uri = await published_person(curated, editor, one)
    target, target_uri = await published_person(curated, editor, two)
    _, referrer_uri = await published_referrer(curated, editor, source_uri, title=title)
    result = await merged(curated, editor, source, target)
    await assert_gone(db_url, source_uri)
    await assert_current(db_url, target_uri, referrer_uri)
    after = await found_uris(curated.client, editor.headers, one)
    assert source_uri not in after
    undone = await unmerge(curated, editor, result["merge_batch_id"])
    assert undone.status_code == 200, undone.text
    await assert_current(db_url, source_uri, target_uri, referrer_uri)
    assert await found_uris(curated.client, editor.headers, one) == [source_uri]
    assert await found_uris(curated.client, editor.headers, two) == [target_uri]
    assert await found_uris(curated.client, editor.headers, title) == [referrer_uri]


# -- 30, 31: batch edit and import ----------------------------------------------------------------


async def test_batch_edit_commit_and_revert(
    curated: Curated, editor: Caller, db_url: str, db_engine: AsyncEngine
) -> None:
    key = word()
    uris = [new_uri(), new_uri()]
    ids = await bulk_load(
        db_engine, [thing(uri, f"{key} {n}", types=[PAINTING]) for n, uri in enumerate(uris)]
    )
    body = {
        "selector": {"ids": [str(i) for i in ids]},
        "path": "classified_as",
        "old_uri": PAINTING,
        "new_uri": SCULPTURE,
    }
    batch = (await stage(curated, editor, body)).json()["id"]
    for action in ("commit", "revert"):
        response = await act(curated, editor, batch, action)
        assert response.status_code == 200, response.text
        await assert_current(db_url, *uris)
        assert await found_uris(curated.client, editor.headers, key) == uris


async def test_import_commit_and_revert(
    curated: Curated, editor: Caller, db_url: str, db_engine: AsyncEngine
) -> None:
    created, before, after = word(), word(), word()

    batch, items = await committed_import(curated, editor, jsonl(person_doc(created)))
    [item] = items.values()
    async with connect(db_url) as conn:
        created_uri = await conn.fetchval(
            "SELECT uri FROM records WHERE id = $1", item["commit_outcome"]["record_id"]
        )
    await assert_current(db_url, created_uri)
    assert await found_uris(curated.client, editor.headers, created) == [created_uri]
    assert (await reverted(curated, editor, batch))["left"] == []
    await assert_gone(db_url, created_uri)
    assert await found_uris(curated.client, editor.headers, created) == []

    updated_uri = new_uri()
    await bulk_load(db_engine, [thing(updated_uri, before, types=[])])
    batch, _ = await committed_import(
        curated,
        editor,
        f'id,Title\n"{updated_uri}","{after}"\n'.encode(),
        fmt="csv",
        mapping=TITLES,
    )
    await assert_current(db_url, updated_uri)
    assert await found_uris(curated.client, editor.headers, after) == [updated_uri]
    assert (await reverted(curated, editor, batch))["left"] == []
    await assert_current(db_url, updated_uri)
    assert await found_uris(curated.client, editor.headers, after) == []
    assert await found_uris(curated.client, editor.headers, before) == [updated_uri]


# -- 36: relabel, and the paths that must not matter ----------------------------------------------


async def test_relabel_changes_nothing_here(
    served: Served, editor: Caller, db_url: str, db_engine: AsyncEngine
) -> None:
    english, french = word(), word()

    def named(content: str, language: str) -> dict[str, Any]:
        return {
            "type": "Name",
            "content": content,
            "classified_as": [{"id": "http://vocab.getty.edu/aat/300404670", "type": "Type"}],
            "language": [{"id": language, "type": "Language"}],
        }

    record = {
        "identified_by": [
            named(english, "http://vocab.getty.edu/aat/300388277"),
            named(french, "http://vocab.getty.edu/aat/300388306"),
        ],
        "_label": english,
    }
    _, uri = await publish_new(served, editor, record)
    before = await row_versions(db_url, uri)
    try:
        await run_relabel(db_url, "fr")
        async with connect(db_url) as conn:
            label = await conn.fetchval(
                "SELECT default_label FROM entity_labels WHERE uri = $1", uri
            )
        assert label == french
        assert await row_versions(db_url, uri) == before
        await assert_audited(db_url, uri)
        for q in (english, french):
            assert await found_uris(served.client, editor.headers, q) == [uri]
    finally:
        await run_relabel(db_url, "en")


async def test_drafts_are_not_found(
    served: Served, network: Network, editor: Caller, db_url: str, db_engine: AsyncEngine
) -> None:
    key, typed = word(), word()
    record_id, uri = await publish_new(served, editor, person(key))
    before = await stored(db_url, uri)
    await open_draft(network, record_id)
    await edit(network, record_id, editor.id, add_name(typed))
    assert await stored(db_url, uri) == before
    assert await found_uris(served.client, editor.headers, typed) == []
    assert (await publish(served, editor, record_id)).status_code == 200
    assert await found_uris(served.client, editor.headers, typed) == [uri]


async def test_publishes_work_while_the_index_is_built(
    served: Served, network: Network, editor: Caller, db_url: str, db_engine: AsyncEngine
) -> None:
    await set_state(db_url, "building")
    try:
        record_id, uri = await publish_new(served, editor, person(word()))
        await publish_edit(served, network, editor, db_engine, record_id, rename(word()))
        await assert_current(db_url, uri)
    finally:
        await set_state(db_url)
