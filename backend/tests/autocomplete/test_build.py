"""``lae autocomplete build``, ``audit`` and ``repair`` (contract 2.20c §7, 40 to 44)."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

import lae.autocomplete.build as build_module
import lae.autocomplete.facts as facts_module
import lae.autocomplete.store as store_module
import lae.search.autocomplete as search_module
from lae.autocomplete import cli, jobs
from lae.autocomplete.audit import _pages, audit, check, repair_since
from lae.autocomplete.build import (
    READ_INDEXES,
    REBUILD_THRESHOLD,
    BuildRunning,
    Counts,
    Mode,
    build,
    build_lock,
    choose_mode,
    read_indexes,
    status,
)
from lae.autocomplete.facts import facts_of
from lae.autocomplete.fold import FOLD_VERSION
from lae.autocomplete.store import BUILDING, READY, IndexState
from lae.settings import Settings, get_settings
from lae.sidecar.ingest import ingest
from tests.api.conftest import auth_headers, insert_record, new_uri
from tests.autocomplete.support import (
    PATH,
    assert_current,
    assert_rows,
    connect,
    found_uris,
    set_state,
    stored,
    tables,
)
from tests.autocomplete.test_bulk_paths import Context, document
from tests.crdt.helpers import eventually
from tests.curation.conftest import waiting
from tests.search.conftest import serve
from tests.sidecar.conftest import ULAN, name, person, write_jsonl

TABLES = "records, entity_labels, sidecar_datasets, sync_state"
RECORDS = 7


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """Small batches, no pause between the passes over locked rows."""
    monkeypatch.setattr(build_module, "FILL_BATCH", 3)
    monkeypatch.setattr(build_module, "ONLINE_BATCH", 2)
    monkeypatch.setattr(build_module, "RETRY_PAUSE_SECONDS", 0.0)
    monkeypatch.setattr(build_module, "DROP_DELAY_S", 0.0)
    # In this process, which the tests patch; ``test_build_with_processes`` asks for two.
    monkeypatch.setattr(build_module, "default_workers", lambda: 1)
    monkeypatch.setattr("lae.autocomplete.audit.RETRY_PAUSE_SECONDS", 0.0)
    monkeypatch.setattr("lae.autocomplete.audit.AUDIT_BATCH", 3)


@pytest.fixture
async def data(
    db_url: str, db_engine: AsyncEngine, sidecar_settings: Settings, tmp_path: Path
) -> AsyncIterator[list[str]]:
    """Seven records with labels, two ULAN persons and an AAT seed row; the names tables empty and
    ``building``, as after the migration. The tables are emptied before and after."""

    async def empty() -> None:
        async with connect(db_url) as conn:
            await conn.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
            for name in READ_INDEXES:
                await conn.execute(f"DROP INDEX IF EXISTS {name}")
            for name, definition in READ_INDEXES.items():
                await conn.execute(f"CREATE INDEX {name} ON {definition}")

    await empty()
    ulan = write_jsonl(
        tmp_path / "ulan.jsonl", person("1", "Rembrandt"), "not a record", person("2", "Vermeer")
    )
    await ingest("ulan", ulan, "v1", settings=sidecar_settings)
    uris = []
    async with connect(db_url) as conn:
        for n in range(RECORDS):
            uri = new_uri()
            record = document(uri, "Place", f"Name {n}", f"Other name {n}")
            await insert_record(db_engine, record)
            await conn.execute(
                "INSERT INTO entity_labels (uri, type, labels, default_label, source, status) "
                "VALUES ($1, 'Place', $2::jsonb, $3, 'local', 'published')",
                uri,
                json.dumps({"und": f"Name {n}"}),
                f"Name {n}",
            )
            uris.append(uri)
        await conn.execute(
            "INSERT INTO entity_labels (uri, type, labels, default_label, source, status) VALUES "
            "('urn:seed', 'Type', '{\"en\": \"seeded\"}', 'seeded', 'aat', 'published'), "
            "('urn:nameless', 'Type', '{}', 'urn:nameless', 'aat', 'published')"
        )
        await conn.execute("TRUNCATE autocomplete_entities CASCADE")
    await set_state(db_url, BUILDING)
    try:
        yield uris
    finally:
        await empty()
        await set_state(db_url)


def move(source: str, target: str) -> None:
    Path(source).rename(target)


def overwrite(path: str, content: bytes) -> None:
    Path(path).write_bytes(content)


async def snapshot(db_url: str) -> dict[str, Any]:
    async with connect(db_url) as conn:
        return await tables(conn)


async def state_of(db_url: str) -> dict[str, Any]:
    found: dict[str, Any] = (await status(db_url))["state"]
    return found


# --- 40: resuming --------------------------------------------------------------------------------


class Killed(BaseException):
    """The process ends here."""


async def test_build_fills_from_records_files_and_labels(db_url: str, data: list[str]) -> None:
    summary = await build(db_url)
    assert summary["complete"] is True and summary["mode"] == "rebuild"
    assert summary["filled"] == summary["indexed"] == RECORDS + 4
    assert summary["labels_only"] == 2 and summary["pending"] == 0
    await assert_current(db_url, *data)
    # From the source file: a name that entity_labels does not have, and the dates.
    record = person("1", "Rembrandt")
    assert_rows(await stored(db_url, f"{ULAN}1"), "Person", facts_of("Person", record))
    seed, nameless = await stored(db_url, "urn:seed"), await stored(db_url, "urn:nameless")
    assert seed is not None and seed.facts.names == ("seeded",)
    assert nameless is not None and nameless.facts.names == ()  # never the URI
    found = await status(db_url)
    assert found["ready"] and found["missing"] == found["pending"] == 0
    assert found["indexes"] == dict.fromkeys(READ_INDEXES, True)
    again = await build(db_url)
    assert (again["mode"], again["filled"], again["indexed"]) == ("incremental", 0, 0)


@pytest.mark.parametrize("where", ["after_fill", "in_indexing", "in_create_index"])
async def test_build_resumes(
    db_url: str, data: list[str], monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    await build(db_url)
    whole = await snapshot(db_url)
    async with connect(db_url) as conn:
        await conn.execute("TRUNCATE autocomplete_entities CASCADE")
    await set_state(db_url, None)

    with monkeypatch.context() as patch:
        if where == "after_fill":

            async def killed(*args: Any, **kwargs: Any) -> None:
                raise Killed

            patch.setattr(build_module, "index", killed)
        elif where == "in_indexing":
            real, calls = store_module.index_pending, 0
            patch.setattr(build_module, "TASK_BATCHES", 1)

            async def once(conn: Any, *, limit: int) -> int:
                nonlocal calls
                calls += 1
                if calls > 1:
                    raise Killed
                return await real(conn, limit=4)

            patch.setattr(build_module, "index_pending", once)
        else:
            patch.setitem(
                READ_INDEXES, "ix_autocomplete_words_l2", "autocomplete_words ((1 / (rank * 0)))"
            )
        with pytest.raises((Killed, Exception)):
            await build(db_url)
    halfway = await status(db_url)
    assert halfway["state"]["state"] == BUILDING and not halfway["ready"]
    if where == "in_create_index":
        assert halfway["indexes"]["ix_autocomplete_words_l2"] is False  # left invalid
        assert halfway["indexes"]["ix_autocomplete_words_l3"] is None
    else:
        assert halfway["pending"] == (RECORDS + 4 - (4 if where == "in_indexing" else 0))

    summary = await build(db_url)
    assert summary["complete"] is True
    # The time from which `repair --since` must look is that of the first attempt.
    assert summary["started_at"] == halfway["state"]["started_at"]
    assert await snapshot(db_url) == whole
    finished = await status(db_url)
    assert finished["ready"] and finished["indexes"] == dict.fromkeys(READ_INDEXES, True)


async def test_build_with_processes(
    db_url: str, data: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    await build(db_url)
    whole = await snapshot(db_url)
    summary = await build(db_url, full=True, workers=2)
    assert summary["workers"] == 2 and summary["truncated"] is True
    assert await snapshot(db_url) == whole


async def test_a_row_that_stays_locked_is_left_and_reported(db_url: str, data: list[str]) -> None:
    async with connect(db_url) as blocker:
        async with blocker.transaction():
            await blocker.execute("SELECT 1 FROM entity_labels WHERE uri = $1 FOR UPDATE", data[0])
            # The portal of a statement with arguments keeps its snapshot, for which
            # CREATE INDEX CONCURRENTLY would wait; the next statement closes it.
            await blocker.execute("SELECT 1")
            summary = await asyncio.wait_for(build(db_url), 30)
    assert summary["complete"] is False and summary["left_locked"] == 1
    assert (await state_of(db_url))["state"] == READY  # the others are found meanwhile
    assert (await build(db_url))["filled"] == 1
    await assert_current(db_url, *data)


# --- 41: modes -----------------------------------------------------------------------------------


def test_choose_mode() -> None:
    ready = IndexState(READY, FOLD_VERSION, "t")
    large = REBUILD_THRESHOLD
    incremental, rebuild = Mode(False, False, False), Mode(True, False, True)
    assert choose_mode(ready, Counts(0, 0, 5)) == incremental
    assert choose_mode(ready, Counts(large - 1, 0, 0)) == incremental
    assert choose_mode(ready, Counts(large - 1, 1, large)) == rebuild
    assert choose_mode(ready, Counts(large, 0, large + 1)) == incremental  # fewer than there are
    assert choose_mode(ready, Counts(0, 0, 5), rebuild_indexes=True) == rebuild
    assert choose_mode(ready, Counts(0, 0, 5), full=True) == Mode(True, True, True)
    assert choose_mode(IndexState(), Counts(3, 0, 0)) == rebuild
    # Interrupted when nearly done: what indexes there are stay.
    assert choose_mode(IndexState(BUILDING, FOLD_VERSION), Counts(0, 0, 9)) == Mode(
        True, False, False
    )
    # Folded by other rules: all of it again.
    assert choose_mode(IndexState(READY, FOLD_VERSION + 1), Counts(0, 0, 9)) == Mode(
        True, True, True
    )


async def test_build_modes(
    db_url: str,
    db_engine: AsyncEngine,
    data: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    headers = await auth_headers(db_engine, "Viewer")
    await build(db_url)
    assert "suggestions answer 503" in capsys.readouterr().err
    async with connect(db_url) as conn:
        await conn.execute("DELETE FROM autocomplete_entities WHERE uri = $1", data[0])

    # Incremental: the endpoint answers while it runs, and the indexes stay.
    answers: list[list[str]] = []
    real = build_module.fill
    async with serve(db_url) as client:

        async def fill(*args: Any) -> None:
            answers.append(await found_uris(client, headers, "name 1", types="Place"))
            async with connect(db_url) as conn:
                assert all((await read_indexes(conn)).values())
            await real(*args)

        with monkeypatch.context() as patch:
            patch.setattr(build_module, "fill", fill)
            assert (await build(db_url))["mode"] == "incremental"
        assert answers == [[data[1]]]
        assert "503" not in capsys.readouterr().err

        # Rebuild because of the number, against as many indexed entities.
        with monkeypatch.context() as patch:
            patch.setattr(build_module, "REBUILD_THRESHOLD", 3)
            async with connect(db_url) as conn:
                await conn.execute("UPDATE autocomplete_entities SET pending = true")
            assert (await build(db_url))["mode"] == "rebuild"
        assert "suggestions answer 503" in capsys.readouterr().err

    # Another FOLD_VERSION: everything is written again, without --full.
    with monkeypatch.context() as patch:
        for module in (build_module, store_module):
            patch.setattr(module, "FOLD_VERSION", FOLD_VERSION + 1)
        patch.setattr(facts_module, "fold_words", lambda text: ["folded", "otherwise"])
        summary = await build(db_url)
        assert summary["truncated"] is True and summary["filled"] == RECORDS + 4
        assert (await state_of(db_url))["fold_version"] == FOLD_VERSION + 1
        entity = await stored(db_url, data[0])
        assert entity is not None and {word for _, _, word in entity.words} == {
            "folded",
            "otherwise",
        }
    summary = await build(db_url)
    assert summary["truncated"] is True
    await assert_current(db_url, *data)


@pytest.mark.parametrize("option", ["rebuild_indexes", "full"])
async def test_a_rebuild_waits_until_every_process_has_seen_it(
    db_url: str,
    db_engine: AsyncEngine,
    data: list[str],
    monkeypatch: pytest.MonkeyPatch,
    option: str,
) -> None:
    """Issue #325: an ``api`` process that has just read ``ready`` would search without indexes
    (``LAE-SEARCH-006``), or in empty tables."""
    assert build_module.STATE_TTL_S == search_module.STATE_TTL_S  # one constant, patched below
    headers = await auth_headers(db_engine, "Viewer")
    await build(db_url)
    monkeypatch.setattr(search_module, "STATE_TTL_S", 1.0)
    monkeypatch.setattr(build_module, "DROP_DELAY_S", 1.1)
    real, answers = build_module._drop_indexes, []
    async with serve(db_url) as client:

        async def drop(*args: Any, **kwargs: Any) -> None:
            response = await client.get(PATH, params={"q": "name 1"}, headers=headers)
            answers.append((response.status_code, "LAE-SEARCH-005" in response.text))
            await real(*args, **kwargs)

        monkeypatch.setattr(build_module, "_drop_indexes", drop)
        assert await found_uris(client, headers, "name 1", types="Place") == [data[1]]
        options: dict[str, Any] = {option: True}
        assert (await build(db_url, **options))["complete"] is True
    assert answers == [(503, True)]


async def test_a_rebuild_interrupted_in_that_wait_has_changed_nothing(
    db_url: str, db_engine: AsyncEngine, data: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tables still hold rows of the other ``FOLD_VERSION``, and the next build knows it."""
    headers = await auth_headers(db_engine, "Viewer")
    await build(db_url)
    whole = await snapshot(db_url)
    async with serve(db_url) as client:
        monkeypatch.setattr(search_module, "STATE_TTL_S", 3600.0)
        assert await found_uris(client, headers, "name 1", types="Place") == [data[1]]
        await set_state(db_url, fold_version=FOLD_VERSION + 1)
        with monkeypatch.context() as patch:
            patch.setattr(build_module, "DROP_DELAY_S", 3600.0)
            building = asyncio.create_task(build(db_url))

            async def begun() -> bool:
                return (await state_of(db_url))["state"] == BUILDING

            await eventually(begun, seconds=20)
            # A process that has not looked again still finds everything.
            assert await found_uris(client, headers, "name 1", types="Place") == [data[1]]
            building.cancel()
            with pytest.raises(asyncio.CancelledError):
                await building
    left = await status(db_url)
    assert left["state"]["fold_version"] == FOLD_VERSION + 1
    assert left["indexes"] == dict.fromkeys(READ_INDEXES, True)
    assert await snapshot(db_url) == whole
    assert (await build(db_url))["truncated"] is True
    assert await snapshot(db_url) == whole


async def test_one_build_at_a_time(db_url: str, data: list[str]) -> None:
    async with connect(db_url) as conn, build_lock(conn):
        with pytest.raises(BuildRunning):
            await build(db_url)
        context: Any = Context(Settings(database_url=db_url))
        assert (await jobs.index_job(context))["skipped"] == "build_running"
        assert (await jobs.audit_job(context))["skipped"] == "build_running"
        assert (await status(db_url))["build_running"] is True
    assert (await status(db_url))["build_running"] is False
    assert (await jobs.audit_job(context))["skipped"] == "not_ready"


# --- 42: the source of a sidecar's names ---------------------------------------------------------


async def test_sidecar_source(db_url: str, data: list[str], db_engine: AsyncEngine) -> None:
    async with connect(db_url) as conn:
        source = await conn.fetchval("SELECT manifest ->> 'source' FROM sidecar_datasets")
    move(source, f"{source}.away")
    summary = await build(db_url)
    assert summary["complete"] is False and list(summary["unreadable_sources"]) == ["ulan"]
    assert summary["labels_only"] == 4
    entity = await stored(db_url, f"{ULAN}1")
    assert entity is not None and entity.facts.names == ("Rembrandt", "Rembrandt (nl)")
    assert entity.facts.born is None  # only the file has the dates
    headers = await auth_headers(db_engine, "Viewer")
    async with serve(db_url) as client:
        assert await found_uris(client, headers, "rembr", types="Person") == [f"{ULAN}1"]
    # The file is back: a full build reads it.
    move(f"{source}.away", source)
    assert (await build(db_url, full=True))["complete"] is True
    entity = await stored(db_url, f"{ULAN}1")
    assert entity is not None and entity.facts.born == "1606"


async def test_a_changed_source_file_keeps_the_labels(db_url: str, data: list[str]) -> None:
    """The file is read again long after the load and may have changed. Its names are taken (also
    those no label has), and the labels of the row stay among them: the audit asks for them, and
    ``audit --repair`` would otherwise forget and fill the entity for ever."""
    async with connect(db_url) as conn:
        source = await conn.fetchval("SELECT manifest ->> 'source' FROM sidecar_datasets")
    renamed = person("1", "Rembrandt van Rijn")
    renamed["identified_by"].append(name("Rembrandt Harmenszoon"))
    write_jsonl(Path(source), renamed, person("2", "Vermeer"))
    assert (await build(db_url))["complete"] is True
    entity = await stored(db_url, f"{ULAN}1")
    assert entity is not None
    assert set(entity.facts.names) == {
        "Rembrandt van Rijn",
        "Rembrandt van Rijn (nl)",
        "Rembrandt Harmenszoon",  # in the file only: entity_labels has one label per language
        "Rembrandt",  # the labels of the row, which the file no longer has
        "Rembrandt (nl)",
    }
    report = await audit(db_url, sample=None)
    assert report["findings"]["labels_missing"] == 0 and report["complete"] is True


async def test_a_truncated_source_file(db_url: str, data: list[str]) -> None:
    async with connect(db_url) as conn:
        source = await conn.fetchval("SELECT manifest ->> 'source' FROM sidecar_datasets")
    overwrite(source, b"\x1f\x8b\x08\x00garbage")
    summary = await build(db_url)
    assert list(summary["unreadable_sources"]) == ["ulan"] and summary["labels_only"] == 4


# --- 43, 44: audit and repair --------------------------------------------------------------------


async def test_audit_finds_and_repairs(db_url: str, data: list[str]) -> None:
    await build(db_url)
    whole = await snapshot(db_url)
    clean = await audit(db_url, sample=None)
    assert clean["complete"] is True and clean["checked"] == RECORDS + 4
    assert set(clean["findings"].values()) == {0}

    changes: list[tuple[str, str, str]] = [
        ("missing", "DELETE FROM autocomplete_entities WHERE uri = $1", data[0]),
        ("facts_differ", "UPDATE autocomplete_entities SET names = '{x}' WHERE uri = $1", data[1]),
        ("facts_differ", "UPDATE autocomplete_entities SET born = '1' WHERE uri = $1", data[2]),
        (
            "facts_differ",
            "UPDATE autocomplete_entities SET parents = '{\"urn:a\": null}' WHERE uri = $1",
            data[3],
        ),
        (
            "labels_missing",
            "UPDATE autocomplete_entities SET names = '{Rembrandt}' WHERE uri = $1",
            f"{ULAN}1",
        ),
        ("labels_missing", "UPDATE autocomplete_entities SET class = 0 WHERE uri = $1", "urn:seed"),
        (
            "rows_differ",
            "DELETE FROM autocomplete_words WHERE ctid = (SELECT w.ctid FROM autocomplete_words w "
            "JOIN autocomplete_entities e USING (eid) WHERE e.uri = $1 LIMIT 1)",
            data[4],
        ),
        (
            "rows_differ",
            "UPDATE autocomplete_names SET lexemes = '''x''' WHERE eid = "
            "(SELECT eid FROM autocomplete_entities WHERE uri = $1)",
            data[5],
        ),
        ("pending", "UPDATE autocomplete_entities SET pending = true WHERE uri = $1", data[6]),
    ]
    async with connect(db_url) as conn:
        for _, sql, uri in changes:
            await conn.execute(sql, uri)
    found = await audit(db_url, sample=None)
    assert found["complete"] is False
    for finding in ("missing", "facts_differ", "labels_missing", "pending"):
        expected = {uri for kind, _, uri in changes if kind == finding}
        assert set(found["uris"][finding]) == expected, finding
    assert {data[4], data[5]} <= set(found["uris"]["rows_differ"])
    assert await snapshot(db_url) != whole  # an audit changes nothing

    repaired = await audit(db_url, sample=None, repair=True)
    assert repaired["complete"] is True
    assert await snapshot(db_url) == whole
    assert set((await audit(db_url, sample=None))["findings"].values()) == {0}


@pytest.mark.parametrize("finding", ["rows_differ", "labels_missing"])
async def test_a_repair_cannot_deadlock_with_a_merge(
    db_url: str,
    db_engine: AsyncEngine,
    data: list[str],
    monkeypatch: pytest.MonkeyPatch,
    finding: str,
) -> None:
    """Issue #325. A merge writes several entities in one transaction. It holds the middle one
    here, so a repair that waited for it would, in either order, hold one the merge needs next."""
    await build(db_url)
    whole = await snapshot(db_url)
    change = {
        "rows_differ": "DELETE FROM autocomplete_words WHERE eid IN "
        "(SELECT eid FROM autocomplete_entities WHERE uri = ANY($1::text[]))",
        # As for a sidecar entity, whose names are checked against its labels only.
        "labels_missing": "UPDATE autocomplete_entities SET names = '{x}' "
        "WHERE uri = ANY($1::text[])",
    }[finding]
    first, middle, last = uris = (
        sorted(data)[:3]
        if finding == "rows_differ"
        else sorted(["urn:seed", f"{ULAN}1", f"{ULAN}2"])
    )
    monkeypatch.setattr("lae.autocomplete.audit.AUDIT_BATCH", 100)
    monkeypatch.setattr("lae.autocomplete.audit.RETRY_PAUSE_SECONDS", 1.0)
    hold = "UPDATE autocomplete_entities SET born = born WHERE uri = $1"
    async with connect(db_url) as conn, connect(db_url) as merge:
        await conn.execute(change, uris)
        # No statement of the merge may be the one that finds the deadlock.
        await merge.execute("SET deadlock_timeout = '20s'")
        async with merge.transaction():
            await merge.execute(hold, middle)
            repairing = asyncio.create_task(audit(db_url, sample=None, repair=True))

            async def met() -> bool:
                """The repair waits for the merge, or has passed the entity over."""
                passed = await conn.fetchval(
                    "SELECT count(*) = 0 FROM autocomplete_entities "
                    "WHERE uri = ANY($1::text[]) AND NOT pending",
                    [first, last],
                )
                return bool(passed) or await waiting(db_engine)()

            await eventually(met, seconds=20)
            for uri in (first, last):
                await asyncio.wait_for(merge.execute(hold, uri), 20)
    repaired = await asyncio.wait_for(repairing, 30)
    assert repaired["findings"][finding] == 3 and repaired["complete"] is True
    assert await snapshot(db_url) == whole


async def test_pending_alone_is_not_an_error(db_url: str, data: list[str]) -> None:
    await build(db_url)
    async with connect(db_url) as conn:
        await conn.execute("UPDATE autocomplete_entities SET pending = true")
    found = await audit(db_url, sample=4)
    assert found["complete"] is True and found["findings"]["pending"] == found["checked"] == 4


async def test_a_sample_always_holds_what_it_should(db_url: str, data: list[str]) -> None:
    """Also of a small table that has been analyzed, of which ``TABLESAMPLE`` often drew nothing
    (issue #341)."""
    await build(db_url)
    async with connect(db_url) as conn:
        await conn.execute("UPDATE entity_labels SET status = 'draft' WHERE uri = $1", data[0])
        await conn.execute("ANALYZE entity_labels")
        published = {
            row["uri"]
            for row in await conn.fetch("SELECT uri FROM entity_labels WHERE status = 'published'")
        }
        assert len(published) == RECORDS + 3
        seen: set[str] = set()
        for _ in range(200):
            uris = [uri async for page in _pages(conn, 4) for uri in page]
            assert len(uris) == len(set(uris)) == 4
            seen.update(uris)
        assert seen == published  # each is drawn sooner or later, and nothing else
        for sample, expected in ((1, 1), (4, 4), (1_000, len(published)), (None, len(published))):
            found = await check(conn, sample=sample)
            assert found.drawn == found.checked == expected


async def test_an_audit_that_checked_nothing_is_not_complete(
    db_url: str, data: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    await build(db_url)

    async def gone(conn: Any, uris: Any, found: Any) -> None:
        """All that was drawn has been unpublished since."""

    with monkeypatch.context() as patched:
        patched.setattr("lae.autocomplete.audit.audit_batch", gone)
        report = await audit(db_url, sample=4)
    assert (report["drawn"], report["checked"], report["complete"]) == (4, 0, False)
    async with connect(db_url) as conn:
        await conn.execute("DELETE FROM entity_labels")
    report = await audit(db_url, sample=4)
    assert (report["drawn"], report["checked"], report["complete"]) == (0, 0, True)


async def test_the_daily_job_fills_and_reports(
    db_url: str, data: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    await build(db_url)
    async with connect(db_url) as conn:
        await conn.execute("DELETE FROM autocomplete_entities WHERE uri = $1", data[0])
        await conn.execute("UPDATE autocomplete_entities SET born = '1' WHERE uri = $1", data[1])
    logged: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        jobs.logger, "error", lambda event, **values: logged.append((event, values))
    )
    context: Any = Context(Settings(database_url=db_url))
    result = await jobs.audit_job(context)
    assert result["filled"] == 1
    assert result["findings"] == {"facts_differ": 1, "pending": 1}
    [(event, values)] = logged
    assert event == "autocomplete_audit_failed" and data[1] in values["uris"]


async def test_repair_since(db_url: str, data: list[str]) -> None:
    """Records the old code published during a build: newer rows, old names."""
    summary = await build(db_url)
    since = datetime.fromisoformat(summary["started_at"])
    async with connect(db_url) as conn:
        await conn.execute("UPDATE entity_labels SET updated_at = '2020-01-01'")
        for uri, name in ((data[0], "Changed during"), (data[1], "Changed long before")):
            await conn.execute(
                "UPDATE records SET data = jsonb_set(data, '{identified_by,0,content}', "
                "to_jsonb($2::text)) WHERE uri = $1",
                uri,
                name,
            )
        await conn.execute("UPDATE entity_labels SET updated_at = now() WHERE uri = $1", data[0])
    repaired = await repair_since(db_url, since)
    assert repaired["rows"] == 1 and repaired["complete"] is True
    await assert_current(db_url, data[0])
    left = await stored(db_url, data[1])
    assert left is not None and "Changed long before" not in left.facts.names


# --- the command ---------------------------------------------------------------------------------


@pytest.fixture
def command(
    db_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., Any]:
    """Run ``lae autocomplete <args>``; return ``(exit code, stdout, stderr)``."""
    monkeypatch.setenv("LAE_DATABASE_URL", db_url)
    get_settings.cache_clear()

    async def run(*args: str) -> tuple[int, str, str]:
        parser = argparse.ArgumentParser()
        cli.add_arguments(parser)
        capsys.readouterr()
        code = await asyncio.to_thread(cli.run, parser.parse_args(args))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


async def test_the_command(db_url: str, data: list[str], command: Callable[..., Any]) -> None:
    code, out, _ = await command("build", "--workers", "1")
    summary = json.loads(out)
    assert code == 0 and summary["filled"] == RECORDS + 4
    code, out, _ = await command("status")
    assert code == 0 and "ready" in out and "source file" in out
    code, out, _ = await command("status", "--json")
    assert code == 0 and json.loads(out)["ready"] is True
    assert (await command("audit", "--all"))[0] == 0
    async with connect(db_url) as conn:
        await conn.execute("UPDATE autocomplete_entities SET born = '1' WHERE uri = $1", data[1])
    assert (await command("audit", "--all"))[0] == 1
    assert (await command("audit", "--all", "--repair"))[0] == 0
    assert (await command("audit", "--sample", "5"))[0] == 0
    assert (await command("repair", "--since", summary["started_at"]))[0] == 0
    async with connect(db_url) as conn, build_lock(conn):
        code, _, err = await command("build")
        assert code == 1 and "is running" in err


def test_the_arguments_exclude_each_other() -> None:
    parser = argparse.ArgumentParser()
    cli.add_arguments(parser)
    for wrong in (
        ["build", "--full", "--rebuild-indexes"],
        ["audit", "--all", "--sample", "5"],
        ["repair"],
        ["repair", "--since", "yesterday"],
        ["build", "--workers", "0"],
    ):
        with pytest.raises(SystemExit):
            parser.parse_args(wrong)
    assert parser.parse_args(["repair", "--since", "2026-12-01"]).since.tzinfo is not None
