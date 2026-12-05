"""The public change feed ``/activity/stream`` (Phase 2 Step 2.16; ADR-0055).

The guide's **Verify** is ``test_the_stream_after_create_update_merge_delete``: it walks the
stream after real publishes, a merge, a delete and an unmerge, and finds their activities in
order. Every test database is shared by the tests of one worker, so tests look only at the
activities of their own records.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import orjson
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from uuid_utils.compat import uuid7

from lae.api.activity import (
    DISCOVERY_CONTEXT,
    FULL_PAGE_CACHE,
    LIVE_CACHE,
    MEDIA_TYPE,
    PAGE_SIZE,
    Horizon,
    horizon_of,
    page_of,
    stream_url,
)
from lae.bootstrap.common import asyncpg_dsn
from lae.rdf.canonical import compress
from lae.settings import Settings
from tests.api.conftest import BASE_URI, insert_record, new_uri, titled_record
from tests.api.test_public import LOCAL_NODE_IRI
from tests.auth.conftest import Served
from tests.curation.conftest import delete
from tests.merge.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    Curated,
    conn,
    curated_fixture,
    editor,
    fresh_index_fixture,
    index_fixture,
    merged,
    published_person,
    sync,
    unmerge,
)
from tests.publish.conftest import Caller
from tests.sync.conftest import Network, publish_edit, rename

STREAM = "/activity/stream"
ORIGIN = BASE_URI.removesuffix("/id/")


def path(url: str) -> str:
    """The path of a stream URL (the API's test client has another host)."""
    assert url.startswith(ORIGIN), url
    return url.removeprefix(ORIGIN)


def fresh(served: Served) -> None:
    """Make the next request read the horizon again (it is kept for ``RECHECK_SECONDS``)."""
    getattr(served.app.state, "activity_horizon", Horizon()).checked_at = float("-inf")


async def fetch(client: httpx.AsyncClient, url: str) -> httpx.Response:
    response = await client.get(url)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == MEDIA_TYPE
    assert not LOCAL_NODE_IRI.search(response.text)
    return response


async def walk(served: Served) -> list[httpx.Response]:
    """Every page, first to last, found from ``last`` through ``prev``."""
    fresh(served)
    collection = await fetch(served.client, STREAM)
    assert collection.headers["cache-control"] == LIVE_CACHE
    body = collection.json()
    assert (body["@context"], body["type"]) == (DISCOVERY_CONTEXT, "OrderedCollection")
    assert body["id"] == ORIGIN + STREAM
    pages: list[httpx.Response] = []
    url: str | None = body["last"]["id"]
    while url is not None:
        page = await fetch(served.client, path(url))
        pages.insert(0, page)
        url = page.json().get("prev", {}).get("id")
    assert pages[0].json()["id"] == body["first"]["id"]
    return pages


def items(pages: list[httpx.Response]) -> list[dict[str, Any]]:
    return [item for page in pages for item in page.json()["orderedItems"]]


def of(activities: list[dict[str, Any]], *uris: str) -> list[tuple[str, str, str | None]]:
    """``(type, object id, target id)`` of the activities on ``uris``, in stream order."""
    return [
        (item["type"], item["object"]["id"], item.get("target", {}).get("id"))
        for item in activities
        if item["object"]["id"] in uris
    ]


def assert_well_formed(pages: list[httpx.Response]) -> None:
    """Links, sizes, cache headers, and ``endTime`` never decreasing along the stream."""
    for index, response in enumerate(pages):
        page = response.json()
        assert page["@context"] == DISCOVERY_CONTEXT
        assert page["type"] == "OrderedCollectionPage"
        assert page["partOf"] == {"id": ORIGIN + STREAM, "type": "OrderedCollection"}
        assert 1 <= len(page["orderedItems"]) <= PAGE_SIZE
        last = index == len(pages) - 1
        assert ("next" in page) is not last
        if not last:
            assert page["next"]["id"] == pages[index + 1].json()["id"]
        assert ("prev" in page) is (index > 0)
        expected = LIVE_CACHE if last else FULL_PAGE_CACHE
        assert response.headers["cache-control"] == expected
    times = [item["endTime"] for item in items(pages)]
    assert times == sorted(times)
    for item in items(pages):
        datetime.strptime(item["endTime"], "%Y-%m-%dT%H:%M:%SZ")
        assert item["type"] in {"Create", "Update", "Delete", "Move"}
        assert set(item) <= {"type", "object", "target", "endTime"}


# -- Verify ---------------------------------------------------------------------------------------


async def test_the_stream_after_create_update_merge_delete(
    curated: Curated,
    editor: Caller,  # noqa: F811
    network: Network,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,  # noqa: F811
) -> None:
    a_id, a = await published_person(curated, editor, "Ada")
    await publish_edit(curated.served, network, editor, db_engine, a_id, rename("Ada L."))
    b_id, b = await published_person(curated, editor, "Augusta")
    c_id, c = await published_person(curated, editor, "Cleo")
    await sync(conn, curated.qlever)  # type: ignore[arg-type]
    batch = await merged(curated, editor, a_id, b_id)
    deleted = await delete(curated, editor.headers, c_id)
    assert deleted.status_code == 200, deleted.text

    pages = await walk(curated.served)
    assert_well_formed(pages)
    assert of(items(pages), a, b, c) == [
        ("Create", a, None),
        ("Update", a, None),
        ("Create", b, None),
        ("Create", c, None),
        ("Update", b, None),  # merge: the target first, then the source
        ("Move", a, b),
        ("Delete", c, None),
    ]
    # This merge's Move: the stream is the whole database's, other tests' merges included (#281).
    move = next(
        item for item in items(pages) if item["type"] == "Move" and item["object"]["id"] == a
    )
    assert move["object"] == {"id": a, "type": "Person"}
    assert move["target"] == {"id": b, "type": "Person"}

    # Unmerge restores the target and brings the source's URI back.
    assert (await unmerge(curated, editor, batch["merge_batch_id"])).status_code == 200
    after = items(await walk(curated.served))
    assert of(after, a, b, c)[:7] == of(items(pages), a, b, c)
    assert of(after, a, b, c)[7:] == [("Update", b, None), ("Create", a, None)]
    # The Move keeps its target although the source is no longer merged.
    assert ("Move", a, b) in of(after, a)


# -- pages ----------------------------------------------------------------------------------------


async def many_revisions(
    engine: AsyncEngine, count: int, *, start: datetime | None = None
) -> tuple[str, UUID]:
    """A record at version ``count`` with a revision row per version, one second apart."""
    uri = new_uri()
    data = titled_record(uri, "Many", "Beaucoup", f"https://vocab.test/{uuid7()}")
    record = await insert_record(engine, data, version=count)
    await insert_revisions(engine, record.id, data, range(1, count + 1), start=start)
    return uri, record.id


async def insert_revisions(
    engine: AsyncEngine,
    record_id: UUID,
    data: dict[str, Any],
    versions: range,
    *,
    start: datetime | None = None,
    published_by: UUID | None = None,
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO record_revisions (record_id, version, ntriples_zstd, jsonld_zstd, "
                "context_version, published_by, created_at) "
                "SELECT :record_id, g, :empty, :blob, 1, CAST(:published_by AS uuid), "
                "coalesce(CAST(:start AS timestamptz), now()) + (g * interval '1 second') "
                "FROM generate_series(CAST(:low AS int), CAST(:high AS int)) AS g"
            ),
            {
                "record_id": record_id,
                "empty": compress(b""),
                "blob": compress(orjson.dumps(data)),
                "published_by": published_by,
                "start": start,
                "low": versions.start,
                "high": versions.stop - 1,
            },
        )


async def test_pages_are_blocks_of_ids_and_only_the_last_is_live(
    served: Served, db_engine: AsyncEngine
) -> None:
    uri, _ = await many_revisions(db_engine, 2 * PAGE_SIZE + 50)
    pages = await walk(served)
    assert_well_formed(pages)
    assert len(pages) >= 3
    for response in pages:
        page = response.json()
        number = int(page["id"].rsplit("/", 1)[1])
        assert page["id"] == f"{ORIGIN}{STREAM}/page/{number}"
    mine = of(items(pages), uri)
    assert mine[0] == ("Create", uri, None)
    assert mine[1:] == [("Update", uri, None)] * (2 * PAGE_SIZE + 49)

    # A full page is the same when asked again after more activities.
    full = pages[-2]
    await many_revisions(db_engine, 3)
    fresh(served)
    again = await fetch(served.client, path(full.json()["id"]))
    assert again.content == full.content
    assert again.headers["cache-control"] == FULL_PAGE_CACHE
    # The page that was last now has a next and is cacheable, its activities unchanged.
    fresh(served)
    before = pages[-1].json()
    now = (await fetch(served.client, path(before["id"]))).json()
    assert now["orderedItems"][: len(before["orderedItems"])] == before["orderedItems"]


async def test_unknown_pages_are_404(served: Served, db_engine: AsyncEngine) -> None:
    await many_revisions(db_engine, 2)
    last = (await fetch(served.client, STREAM)).json()["last"]["id"]
    beyond = int(last.rsplit("/", 1)[1]) + 1
    for number in (0, -1, beyond, 10**12):
        response = await served.client.get(f"{STREAM}/page/{number}")
        assert response.status_code == 404
        assert response.json()["code"] == "LAE-STREAM-001"
    assert (await served.client.get(f"{STREAM}/page/x")).status_code == 422


async def test_a_page_of_rolled_back_ids_is_skipped(served: Served, db_engine: AsyncEngine) -> None:
    """Ids a rolled-back insert took leave a block with no activity: prev/next skip it."""
    await many_revisions(db_engine, 1)
    async with db_engine.connect() as connection:
        await connection.execute(
            text(
                "SELECT setval(pg_get_serial_sequence('record_revisions', 'id'), "
                "((SELECT max(id) FROM record_revisions) - 1) / :size * :size + 3 * :size)"
            ),
            {"size": PAGE_SIZE},
        )
        await connection.commit()
    uri, _ = await many_revisions(db_engine, 1)
    pages = await walk(served)
    assert_well_formed(pages)
    numbers = [int(page.json()["id"].rsplit("/", 1)[1]) for page in pages]
    assert numbers[-1] - numbers[-2] == 3  # two empty blocks between them
    for empty in range(numbers[-2] + 1, numbers[-1]):
        assert (await served.client.get(f"{STREAM}/page/{empty}")).status_code == 404
    assert of(items(pages[-1:]), uri) == [("Create", uri, None)]


# -- endTime --------------------------------------------------------------------------------------


async def test_a_back_filled_version_takes_the_time_of_the_version_written_with_it(
    served: Served, db_engine: AsyncEngine
) -> None:
    """A bulk-loaded version's revision is written later, carrying the load time (ADR-0023)."""
    loaded_at = datetime(2020, 1, 1, tzinfo=UTC)
    uri = new_uri()
    data = titled_record(uri, "Loaded", "Chargé", f"https://vocab.test/{uuid7()}")
    record = await insert_record(db_engine, data, version=2)
    await many_revisions(db_engine, 2)
    # In one transaction, as publish does: the back-filled version 1, then version 2.
    async with db_engine.begin() as connection:
        for version, created_at, published_by in ((1, loaded_at, None), (2, None, uuid7())):
            await connection.execute(
                text(
                    "INSERT INTO record_revisions (record_id, version, ntriples_zstd, "
                    "jsonld_zstd, context_version, published_by, created_at) VALUES "
                    "(:r, :v, :e, :e, 1, CAST(:p AS uuid), "
                    "coalesce(CAST(:at AS timestamptz), now()))"
                ),
                {
                    "r": record.id,
                    "v": version,
                    "e": compress(b"{}"),
                    "p": published_by,
                    "at": created_at,
                },
            )
    pages = await walk(served)
    assert_well_formed(pages)
    create, update = (item for item in items(pages) if item["object"]["id"] == uri)
    assert (create["type"], update["type"]) == ("Create", "Update")
    assert create["endTime"] == update["endTime"]
    assert create["endTime"] > "2020-01-01T00:00:00Z"


async def test_end_time_never_decreases_across_interleaved_writers(
    served: Served, db_engine: AsyncEngine
) -> None:
    """A transaction that started earlier can take a later id: its endTime is raised."""
    now = datetime.now(UTC)
    late, _ = await many_revisions(db_engine, 3, start=now + timedelta(hours=1))
    early, _ = await many_revisions(db_engine, 3, start=now - timedelta(hours=1))
    pages = await walk(served)
    assert_well_formed(pages)
    early_times = [item["endTime"] for item in items(pages) if item["object"]["id"] == early]
    late_times = [item["endTime"] for item in items(pages) if item["object"]["id"] == late]
    assert min(early_times) >= max(late_times)


# -- the settled horizon --------------------------------------------------------------------------


async def test_rows_behind_an_open_insert_are_held_back_until_it_ends(
    served: Served, db_engine: AsyncEngine, db_url: str
) -> None:
    await many_revisions(db_engine, 1)
    await walk(served)  # the process now knows a horizon
    uri = new_uri()
    data = titled_record(uri, "Pending", "En attente", f"https://vocab.test/{uuid7()}")
    record = await insert_record(db_engine, data, version=1)
    open_insert = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        transaction = open_insert.transaction()
        await transaction.start()
        await open_insert.execute(
            "INSERT INTO record_revisions (record_id, version, ntriples_zstd, jsonld_zstd, "
            "context_version) VALUES ($1, 1, $2, $2, 1)",
            record.id,
            compress(b"{}"),
        )
        later, _ = await many_revisions(db_engine, 1)  # committed, with a higher id
        assert of(items(await walk(served)), later, uri) == []
        await transaction.commit()
    finally:
        await open_insert.close()
    fresh(served)
    assert of(items(await walk(served)), later, uri) == [
        ("Create", uri, None),
        ("Create", later, None),
    ]


async def test_an_insert_that_rolls_back_releases_the_horizon(
    served: Served, db_engine: AsyncEngine, db_url: str
) -> None:
    await many_revisions(db_engine, 1)
    await walk(served)
    target = new_uri()
    record = await insert_record(
        db_engine, titled_record(target, "Gone", "Parti", "https://vocab.test/y"), version=1
    )
    open_insert = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        transaction = open_insert.transaction()
        await transaction.start()
        await open_insert.execute(
            "INSERT INTO record_revisions (record_id, version, ntriples_zstd, jsonld_zstd, "
            "context_version) VALUES ($1, 1, $2, $2, 1)",
            record.id,
            compress(b"{}"),
        )
        later, _ = await many_revisions(db_engine, 1)
        assert of(items(await walk(served)), later) == []
        await transaction.rollback()
    finally:
        await open_insert.close()
    assert of(items(await walk(served)), later, target) == [("Create", later, None)]


def test_horizon_settles_a_reading_once_its_inserters_have_ended() -> None:
    horizon = Horizon()
    horizon.observe(10, frozenset({"3/7"}))
    assert (horizon.settled, horizon.known) == (0, False)
    horizon.observe(12, frozenset({"3/7", "4/9"}))
    assert horizon.settled == 0
    horizon.observe(15, frozenset({"4/9"}))  # 3/7 ended: the reading of 10 is settled
    assert (horizon.settled, horizon.known) == (10, True)
    horizon.observe(20, frozenset())  # nothing open: everything up to 20
    assert (horizon.settled, horizon.pending) == (20, [])
    horizon.observe(18, frozenset())  # never goes back
    assert horizon.settled == 20


def test_stream_url_and_page_of() -> None:
    settings = Settings.model_construct(base_uri="https://data.test/id/")
    assert stream_url(settings) == "https://data.test/activity/stream"
    other = Settings.model_construct(base_uri="https://data.test/records/")
    assert stream_url(other) == "https://data.test/records/activity/stream"
    assert [page_of(n) for n in (1, 100, 101, 200, 201)] == [1, 1, 2, 2, 3]


async def test_the_stream_needs_no_authentication_and_is_read_only(served: Served) -> None:
    assert (await served.client.get(STREAM)).status_code == 200
    assert (await served.client.post(STREAM)).status_code == 405
    assert horizon_of  # the process keeps one Horizon per application
