"""``lae relabel`` and ``--check`` after a change of the rule (contract 1.19c §5 and §7.5).

``tests/labels/test_relabel.py`` has what 1.19b asked of a run: batches, locks, dry runs, counts.
Here: both columns, the datasets' files, the state, ``--since``, the check, the job. Rows "of the
old rule" are written by hand.
"""

from __future__ import annotations

import asyncio
import gzip
import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import asyncpg
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import lae.app
import lae.labels.relabel as relabel_module
from lae.autocomplete import build as autocomplete_build
from lae.autocomplete.audit import audit
from lae.bootstrap.common import LOAD_LOCK, asyncpg_dsn
from lae.db.models import Record
from lae.labels import jobs
from lae.labels.check import check
from lae.labels.extract import LABELS_VERSION, labels_from_record
from lae.labels.relabel import RELABEL_LOCK, RelabelBusy
from lae.labels.state import check_labels
from lae.labels.upsert import upsert_entity_labels_for_record
from lae.scheduler.jobs import JobContext
from lae.settings import Settings
from lae.sidecar.build import entity_labels
from lae.sidecar.ingest import ingest
from lae.vocab.recognised import recognised_in
from tests.labels.relabel_support import (
    RUN_TIMEOUT,
    UNTOUCHED_TABLES,
    defaults,
    dump,
    dump_all,
    empty_tables,
    execute,
    fetch,
    label_rows,
    put_label,
    put_record,
    run,
    settings_for,
)
from tests.labels.test_recognised_names import PRESS, TERM, name, tagged
from tests.sidecar.conftest import empty_sidecars, write_jsonl

AAT: Final = "http://vocab.getty.edu/aat/"
ULAN: Final = "http://vocab.getty.edu/ulan/"
EX: Final = "https://ex.org/id/"
L_EN, L_PN, P = f"{EX}L-EN", f"{EX}L-PN", f"{EX}P"
ENGLISH, FRENCH = f"{AAT}300388277", f"{AAT}300388306"
PRIMARY: Final = f"{AAT}300404670"
AUTOCOMPLETE: Final = ("autocomplete_entities", "autocomplete_names", "autocomplete_words")

OLD: Final = ({"en": "Tom Cole", "und": "Cole, T."}, "Cole, T.")
"""``P`` without the recognition of ``L-EN`` and ``L-PN``, roughly."""
NEW: Final = ({"en": "Thomas Cole"}, "Thomas Cole")


@pytest.fixture(autouse=True)
async def clean(db_url: str, db_engine: AsyncEngine) -> AsyncIterator[None]:
    async def empty() -> None:
        await empty_sidecars(db_engine)
        await empty_tables(db_url, db_engine)

    await empty()
    try:
        yield
    finally:
        await empty()


def concept(uri: str, kind: str, label: str, *equivalent: str) -> dict[str, Any]:
    return {
        "id": uri,
        "type": kind,
        "_label": label,
        "identified_by": [name(label, types=(PRIMARY,))],
        "equivalent": [{"id": address, "type": kind} for address in equivalent],
    }


def cole(uri: str = P) -> dict[str, Any]:
    return {
        "id": uri,
        "type": "Person",
        "_label": "Cole, T.",
        "identified_by": [
            name("Cole, T."),
            name("Thomas Cole", L_EN, types=(L_PN,)),
            name("Tom Cole", L_EN),
        ],
    }


async def put(db_url: str, document: dict[str, Any], labels: dict[str, str], default: str) -> None:
    """A published record and a row that holds ``labels`` and ``default``."""
    await put_record(db_url, document["id"], document)
    await execute(db_url, "UPDATE records SET version = 1 WHERE uri = $1", document["id"])
    await put_label(
        db_url, document["id"], labels, default, source="local", type_name=document["type"]
    )


async def put_concepts(db_url: str) -> None:
    english = concept(L_EN, "Language", "English", ENGLISH)
    await put(db_url, english, {"und": "English"}, "English")
    preferred = concept(L_PN, "Type", "Preferred", PRIMARY)
    await put(db_url, preferred, {"und": "Preferred"}, "Preferred")


async def make_french(db_url: str) -> None:
    """``L-EN`` published again, as French."""
    changed = json.dumps(concept(L_EN, "Language", "English", FRENCH))
    await execute(db_url, "UPDATE records SET data = $2::jsonb WHERE uri = $1", L_EN, changed)


async def put_cole(db_url: str) -> None:
    """``L-EN``, ``L-PN`` and ``P``, whose row is of the old rule."""
    await put_concepts(db_url)
    await put(db_url, cole(), *OLD)


async def held(db_url: str, uri: str) -> tuple[dict[str, str], str]:
    row = (await label_rows(db_url))[uri]
    return row["labels"], row["default_label"]


async def state(db_url: str) -> dict[str, Any] | None:
    rows = await fetch(db_url, "SELECT value::text AS v FROM sync_state WHERE key = 'labels'")
    return json.loads(rows[0]["v"]) if rows else None


async def checked(db_url: str, language: str = "en", **options: Any) -> dict[str, Any]:
    return await asyncio.wait_for(check(db_url, language, **options), RUN_TIMEOUT)


# --- records here ---------------------------------------------------------------------------------


async def test_both_columns_follow_the_rule_and_nothing_else_moves(db_url: str) -> None:
    await put_cole(db_url)
    await autocomplete_build.build(db_url)
    tables = (*(t for t in UNTOUCHED_TABLES if t != "sync_state"), *AUTOCOMPLETE)
    before, rows = await dump_all(db_url, tables), await label_rows(db_url)
    assert before["records"] and before["autocomplete_names"]

    dry = await run(db_url, "en", dry_run=True)
    assert await label_rows(db_url) == rows and await state(db_url) is None

    summary = await run(db_url, "en")

    for found in (dry, summary):
        assert found["changed"] == {"local": 1} and found["complete"]
        assert (found["changed_labels"], found["changed_default_label"]) == (1, 1)
    assert await held(db_url, P) == NEW
    after = await label_rows(db_url)
    for uri, row in after.items():
        same = set(row) if uri != P else set(row) - {"labels", "default_label"}
        assert {k: row[k] for k in same} == {k: rows[uri][k] for k in same}  # updated_at too
    assert await dump_all(db_url, tables) == before
    # Autocomplete holds every name already, so it needs nothing (contract §5.1).
    assert (await audit(db_url, sample=None))["complete"]


async def test_a_run_that_is_cut_off_is_finished_by_the_next(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await put_concepts(db_url)
    uris = [f"{P}{n:02}" for n in range(20)]
    for uri in uris:
        await put(db_url, cole(uri), *OLD)
    asked = 0

    def stop() -> bool:
        nonlocal asked
        asked += 1
        return asked > 4

    stopped = await run(db_url, "en", batch=2, stop=stop)
    assert stopped["stopped"] and not stopped["complete"]
    assert not stopped["state_written"] and not stopped["registry_touched"]
    assert await state(db_url) is None
    assert 0 < stopped["changed_total"] < 20

    # Killed inside a transaction, after its rows were written.
    apply, parked = relabel_module._apply, asyncio.Event()

    async def apply_and_park(conn: Any, changes: Any) -> None:
        await apply(conn, changes)
        parked.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(relabel_module, "_apply", apply_and_park)
    task = asyncio.create_task(run(db_url, "en", batch=2))
    await asyncio.wait_for(parked.wait(), 20)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    monkeypatch.setattr(relabel_module, "_apply", apply)
    halfway = [uri for uri, label in (await defaults(db_url)).items() if label == NEW[1]]
    assert len(halfway) == stopped["changed_total"]

    done = await run(db_url, "en", batch=2)
    assert done["complete"] and done["changed_total"] == 20 - len(halfway)
    rows = await label_rows(db_url)
    assert {rows[uri]["default_label"] for uri in uris} == {NEW[1]}
    assert (await checked(db_url))["complete"]


async def test_publishes_during_runs_are_never_lost(db_url: str, db_engine: AsyncEngine) -> None:
    """Runs that differ in language, so that each has every row to write, against publishes of the
    same records. Whatever the interleaving, each row is by its last published version."""
    await put_concepts(db_url)
    uris = [f"{P}{n}" for n in range(12)]
    for uri in uris:
        await put(db_url, cole(uri), *OLD)
    done = asyncio.Event()

    def version(uri: str, n: int) -> dict[str, Any]:
        document = cole(uri)
        document["identified_by"] = [
            name(f"Thomas {n}", ENGLISH, types=(L_PN,)),
            name(f"Thomas le {n}", FRENCH, types=(L_PN,)),
        ]
        return document

    async def publish(mine: list[str]) -> None:
        for n in range(25):
            for uri in mine:
                async with AsyncSession(db_engine, expire_on_commit=False) as session:
                    record = await session.scalar(
                        select(Record).where(Record.uri == uri).with_for_update()
                    )
                    assert record is not None
                    record.data = version(uri, n)
                    await session.flush()
                    known = await recognised_in(session, [record.data])
                    await upsert_entity_labels_for_record(session, record, "en", known)
                    await session.commit()

    async def relabel_on_and_on() -> int:
        changed = n = 0
        while not done.is_set():
            changed += (await run(db_url, ("fr", "en")[n % 2], batch=5))["changed_total"]
            n += 1
        return changed

    relabelling = asyncio.create_task(relabel_on_and_on())
    await asyncio.gather(*(publish(uris[start::3]) for start in range(3)))
    done.set()
    assert await asyncio.wait_for(relabelling, RUN_TIMEOUT) > 0
    rows = await label_rows(db_url)
    for uri in uris:
        assert rows[uri]["labels"] == {"en": "Thomas 24", "fr": "Thomas le 24"}
    await run(db_url, "en")
    assert (await checked(db_url))["complete"]


async def test_since_takes_the_records_published_since_and_leaves_the_state(db_url: str) -> None:
    await put_concepts(db_url)
    now = datetime.now(UTC)
    ages = {f"{P}1": timedelta(0), f"{P}2": timedelta(minutes=65), f"{P}3": timedelta(hours=2)}
    for uri, age in ages.items():
        await put(db_url, cole(uri), *OLD)
        await execute(
            db_url, "UPDATE entity_labels SET updated_at = $2 WHERE uri = $1", uri, now - age
        )
    await put_label(db_url, f"{AAT}1", {"en": "a", "fr": "b"}, "x")

    summary = await run(db_url, "en", since=now - timedelta(hours=1), batch=1)

    # 65 minutes: a transaction that began before the time given may have committed after it.
    assert summary["changed"] == {"local": 2} and summary["complete"]
    assert summary["since"] is not None and summary["sidecars"] == {}
    assert [await held(db_url, uri) for uri in ages] == [NEW, NEW, OLD]
    assert (await defaults(db_url))[f"{AAT}1"] == "x"
    assert summary["state_written"] is False and await state(db_url) is None


# --- sidecar datasets ----------------------------------------------------------------------------


CHOIRS: Final = (
    tagged("fore-choirs", "en", f"{TERM}Descriptor"),
    tagged("antechoirs", "en-US", PRIMARY, f"{TERM}Descriptor"),
    tagged("avant-chœurs", "fr", f"{TERM}AlternateDescriptor"),
)


def aat(number: int, *names: dict[str, Any]) -> dict[str, Any]:
    return {"id": f"{AAT}{number}", "type": "Type", "identified_by": list(names)}


RULE: Final = {
    2: {
        "record": ({"en": "Thomas Cole"}, "Thomas Cole"),
        "aat": ({"en": "fore-choirs", "en-US": "antechoirs", "fr": "avant-chœurs"}, "antechoirs"),
    },
}
"""``LABELS_VERSION`` → what that rule stores for ``cole()`` (``L-EN`` and ``L-PN`` recognised) and
for the AAT concept ``CHOIRS``."""


def test_a_rule_that_stores_other_labels_has_another_version() -> None:
    """Databases remember the version their rows were written by (``sync_state.labels``). A rule
    that changes without it leaves them wrong and reported as right: ``/health/ready`` says ok and
    ``labels_refresh`` does nothing. If this fails, raise ``LABELS_VERSION`` and add the new
    values under the new number; do not change those of an existing one."""
    known = {L_EN: frozenset({ENGLISH}), L_PN: frozenset({PRIMARY})}
    now = {
        "record": labels_from_record(cole(), "en", known),
        "aat": entity_labels(aat(2, *CHOIRS), "aat", "en"),
    }
    assert RULE.get(LABELS_VERSION) == now


async def load_file(
    db_url: str, dataset_id: str, path: Path, version: str, **options: Any
) -> dict[str, Any]:
    settings = Settings(
        database_url=db_url, sidecar_dir=path.parent / "loaded", label_language="en"
    )
    return await ingest(dataset_id, path, version, settings=settings, no_graph=True, **options)


@pytest.fixture
async def getty(clean: None, db_url: str, tmp_path: Path) -> dict[str, Path]:
    """AAT (compressed) and ULAN loaded from files."""
    plain = write_jsonl(tmp_path / "aat.jsonl", aat(1, *PRESS), aat(2, *CHOIRS))
    files = {"aat": tmp_path / "aat.jsonl.gz", "ulan": tmp_path / "ulan.jsonl"}
    files["aat"].write_bytes(gzip.compress(plain.read_bytes()))
    knapp = [tagged("Beate Knapp", "en"), tagged("Knapp, Beate", None, PRIMARY)]
    write_jsonl(files["ulan"], {"id": f"{ULAN}1", "type": "Person", "identified_by": knapp})
    for dataset_id, path in files.items():
        await load_file(db_url, dataset_id, path, "v1")
    return files


async def make_old(db_url: str) -> dict[str, dict[str, Any]]:
    """What the loads stored; the rows then hold what the rule before 1.19c gave."""
    loaded = await label_rows(db_url)
    old = {
        f"{AAT}1": ({"de": "Metallpresse", "en-US": "metal presses"}, "metal presses"),
        f"{AAT}2": ({"en": "fore-choirs", "en-US": "antechoirs"}, "fore-choirs"),
        f"{ULAN}1": ({"en": "Beate Knapp", "und": "Knapp, Beate"}, "Beate Knapp"),
    }
    for uri, (labels, default) in old.items():
        await execute(
            db_url,
            "UPDATE entity_labels SET labels = $2::jsonb, default_label = $3 WHERE uri = $1",
            uri,
            json.dumps(labels),
            default,
        )
    return loaded


async def test_a_dataset_gets_from_its_file_what_a_load_stores(
    db_url: str, getty: dict[str, Path]
) -> None:
    loaded = await make_old(db_url)
    assert loaded[f"{AAT}2"]["default_label"] == "antechoirs"
    before = await dump_all(db_url, AUTOCOMPLETE)

    summary = await run(db_url, "en", batch=1)

    assert await label_rows(db_url) == loaded  # every column, updated_at among them
    assert summary["changed"] == {"aat": 2, "ulan": 1} and summary["complete"]
    assert summary["sidecars"]["aat"] == {"source": str(getty["aat"]), "rows": 2, "not_in_file": 0}
    assert await dump_all(db_url, AUTOCOMPLETE) == before
    again = await run(db_url, "en")
    assert again["changed_total"] == 0 and again["rows"] == 3
    # The default label follows the label language by the names of the file.
    assert (await run(db_url, "fr"))["complete"]
    assert (await defaults(db_url))[f"{AAT}2"] == "avant-chœurs"
    assert (await checked(db_url, "fr"))["complete"]


def remove(path: Path) -> None:
    path.unlink()


def cut_short(path: Path) -> None:
    path.write_bytes(path.read_bytes()[:-20])


def replace(path: Path) -> None:
    path.write_bytes(gzip.compress(json.dumps(aat(9, *PRESS)).encode()))


@pytest.mark.parametrize("damage", [remove, cut_short, replace])
async def test_a_dataset_whose_file_cannot_be_used_is_left_and_named(
    db_url: str, getty: dict[str, Path], damage: Callable[[Path], None]
) -> None:
    await make_old(db_url)
    await put_cole(db_url)
    old = {uri: row for uri, row in (await label_rows(db_url)).items() if uri.startswith(AAT)}
    damage(getty["aat"])

    summary = await run(db_url, "en")

    assert not summary["complete"] and not summary["state_written"]
    assert await state(db_url) is None
    assert str(getty["aat"]) == summary["sidecars"]["aat"]["source"]
    assert summary["sidecars"]["aat"]["error"]
    assert summary["unread"] + summary["not_in_file"] == 2
    rows = await label_rows(db_url)
    assert {uri: rows[uri] for uri in old} == old  # not derived from their old labels
    assert await held(db_url, P) == NEW  # the rest is done
    assert (await defaults(db_url))[f"{ULAN}1"] == "Knapp, Beate"

    for sample in (None, 100):
        found = await checked(db_url, sample=sample)
        assert not found["complete"] and found["differences"] == 0
        assert found["sidecars"]["aat"]["error"] and "error" not in found["sidecars"]["ulan"]
        assert found["sidecars"]["aat"]["not_checked"] == 2

    # The way out: load the dataset again.
    plain = write_jsonl(getty["aat"].with_name("again.jsonl"), aat(1, *PRESS), aat(2, *CHOIRS))
    await load_file(db_url, "aat", plain, "v2")
    assert (await run(db_url, "en"))["complete"]
    assert (await checked(db_url))["complete"]


async def test_members_an_earlier_version_left_are_counted_and_left_alone(
    db_url: str, getty: dict[str, Path]
) -> None:
    smaller = write_jsonl(getty["aat"].with_name("v2.jsonl"), aat(1, *PRESS))
    await load_file(db_url, "aat", smaller, "v2")
    await make_old(db_url)
    summary = await run(db_url, "en")
    assert summary["complete"] and summary["not_in_file"] == 1
    assert (await defaults(db_url))[f"{AAT}2"] == "fore-choirs"
    found = await checked(db_url)
    assert found["complete"] and found["sidecars"]["aat"]["not_checked"] == 1


async def test_of_two_lines_with_one_id_the_first_counts(db_url: str, tmp_path: Path) -> None:
    filler = [aat(100 + n, *PRESS) for n in range(1200)]  # more than one read of the file
    path = write_jsonl(tmp_path / "aat.jsonl", aat(2, *CHOIRS), *filler, aat(2, *PRESS))
    await load_file(db_url, "aat", path, "v1")
    loaded = await dump(db_url, "entity_labels")
    assert (await run(db_url, "en"))["changed_total"] == 0
    assert (await checked(db_url))["complete"]
    assert await dump(db_url, "entity_labels") == loaded


async def test_a_load_during_the_run_wins(
    db_url: str, getty: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    await make_old(db_url)
    newer = write_jsonl(
        getty["aat"].with_name("v2.jsonl"), aat(1, *PRESS), aat(2, tagged("choirs", "en", PRIMARY))
    )
    lock, loads = relabel_module._lock, 0

    async def load_then_lock(conn: Any, uris: Any) -> Any:
        nonlocal loads
        if f"{AAT}2" in uris and not loads:
            loads += 1
            await load_file(db_url, "aat", newer, "v2")
        return await lock(conn, uris)

    monkeypatch.setattr(relabel_module, "_lock", load_then_lock)
    summary = await run(db_url, "en")

    assert loads == 1 and summary["complete"]
    assert summary["sidecars"]["aat"]["source"] == str(newer)
    assert await held(db_url, f"{AAT}2") == ({"en": "choirs"}, "choirs")
    assert (await checked(db_url))["complete"]


async def test_a_held_entity_is_tried_again(db_url: str, getty: dict[str, Path]) -> None:
    await make_old(db_url)
    conn = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        async with conn.transaction():
            await conn.fetch("SELECT 1 FROM entity_labels WHERE uri = $1 FOR UPDATE", f"{AAT}2")
            summary = await run(db_url, "en", retry_passes=1)
    finally:
        await conn.close()
    assert summary["skipped_locked"] == 1 and not summary["complete"]
    assert not summary["state_written"]
    assert (await run(db_url, "en"))["changed"] == {"aat": 1}


# --- the state ------------------------------------------------------------------------------------


async def test_if_stale_runs_once_and_reads_no_file_for_a_changed_concept(
    db_url: str, getty: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    await put_cole(db_url)
    first = await run(db_url, "en", if_stale=True)
    assert first["state_written"] and not first["up_to_date"] and first["sidecars"]
    written = await state(db_url)
    assert written is not None and written["version"] == 2 and written["label_language"] == "en"
    again = await run(db_url, "en", if_stale=True)
    assert again["up_to_date"] and again["complete"] and again["rows"] == 0

    # Only the records are concerned.
    getty["aat"].unlink()
    await make_french(db_url)
    concepts = await run(db_url, "en", if_stale=True)
    assert concepts["complete"] and concepts["state_written"] and concepts["sidecars"] == {}
    assert await held(db_url, P) == ({"fr": "Thomas Cole"}, "Thomas Cole")

    # Another language, or another rule, does concern the files.
    assert not (await run(db_url, "fr", if_stale=True))["complete"]
    monkeypatch.setattr("lae.labels.state.LABELS_VERSION", 3)
    assert not (await run(db_url, "en", if_stale=True))["complete"]
    assert (await state(db_url) or {})["version"] == 2


async def test_one_run_at_a_time_and_none_during_a_load(db_url: str) -> None:
    await put_cole(db_url)
    conn = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        for key, message in ((RELABEL_LOCK, "another lae relabel"), (LOAD_LOCK, "bootstrap load")):
            await conn.execute("SELECT pg_advisory_lock($1)", key)
            with pytest.raises(RelabelBusy, match=message):
                await run(db_url, "en")
            assert (await run(db_url, "en", dry_run=True))["changed_total"] == 1
            assert not (await checked(db_url))["complete"]
            await conn.execute("SELECT pg_advisory_unlock($1)", key)
    finally:
        await conn.close()
    assert await held(db_url, P) == OLD
    assert (await run(db_url, "en"))["complete"]


async def test_the_state_of_a_run_is_that_of_its_start(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A concept that is published during a run leaves the labels stale: rows it has passed were
    computed without it."""
    await put(db_url, cole(), *OLD)
    page = relabel_module._page

    async def page_then_publish(conn: Any, after: str, limit: int) -> list[str]:
        uris = await page(conn, after, limit)
        if not uris:
            await put_concepts(db_url)
        return uris

    monkeypatch.setattr(relabel_module, "_page", page_then_publish)
    assert (await run(db_url, "en"))["state_written"]
    monkeypatch.setattr(relabel_module, "_page", page)
    assert await held(db_url, P) != NEW
    found = await checked(db_url)
    assert found["stale"] and found["differences_by_source"] == {"local": 1}
    assert (await run(db_url, "en", if_stale=True))["changed"] == {"local": 1}
    assert not (await checked(db_url))["stale"]


# --- the check ------------------------------------------------------------------------------------


async def test_the_check_finds_one_row_changed_by_hand(db_url: str, getty: dict[str, Path]) -> None:
    await put_cole(db_url)
    found = await checked(db_url)
    assert not found["complete"] and found["stale"] and found["differences"] == 1
    [shown] = found["first_differences"]
    assert shown["uri"] == P and shown["stored"]["default_label"] == OLD[1]
    assert shown["expected"] == {"labels": NEW[0], "default_label": NEW[1]}

    await run(db_url, "en")
    before = await dump_all(db_url, (*UNTOUCHED_TABLES, "entity_labels"))
    for sample in (None, 1000):
        found = await checked(db_url, sample=sample)
        assert found["complete"] and not found["stale"]
        assert found["checked_by_source"] == {"aat": 2, "local": 3, "ulan": 1}
    assert await dump_all(db_url, (*UNTOUCHED_TABLES, "entity_labels")) == before

    for uri, column, value in (
        (P, "labels", '{"en": "Tom Cole"}'),
        (P, "default_label", "Tom Cole"),
        (f"{AAT}2", "labels", '{"en": "fore-choirs"}'),
        (f"{AAT}2", "default_label", "fore-choirs"),
    ):
        cast = "::text::jsonb" if column == "labels" else ""
        await execute(
            db_url, f"UPDATE entity_labels SET {column} = $2{cast} WHERE uri = $1", uri, value
        )
        for sample in (None, 1000):
            found = await checked(db_url, sample=sample)
            assert not found["complete"] and found["differences"] == 1
            assert found["differences_by_column"][column] == 1
            assert found["first_differences"][0]["uri"] == uri
        assert (await run(db_url, "en"))["changed_total"] == 1


async def test_the_check_draws_as_many_as_asked(db_url: str, getty: dict[str, Path]) -> None:
    await put_cole(db_url)
    await run(db_url, "en")
    for _ in range(5):
        found = await checked(db_url, sample=2)
        assert found["checked"] == 2 and found["complete"]


async def test_the_check_is_not_about_the_records_own_label(db_url: str) -> None:
    """A record that was published together with the first concept that is a language: ``crdt-ws``
    derived its root ``_label`` without it, publish its row with it (docs/questions.md)."""
    await put_concepts(db_url)
    await put(db_url, cole(), *NEW)
    assert cole()["_label"] == OLD[1]
    assert (await checked(db_url))["complete"]


async def test_the_check_lists_concepts_with_two_languages(db_url: str) -> None:
    both = concept(L_EN, "Language", "English or French", ENGLISH, FRENCH, f"{AAT}1")
    await put(db_url, both, {"und": "English or French"}, "English or French")
    twice = concept(f"{EX}L2", "Language", "English", ENGLISH, ENGLISH.replace("http", "https"))
    await put(db_url, twice, {"und": "English"}, "English")
    found = await checked(db_url)
    assert found["complete"] and found["concepts_with_two_languages"] == 1
    assert found["first_concepts_with_two_languages"] == {L_EN: [ENGLISH, FRENCH]}


async def test_a_concept_published_during_a_check_is_no_difference(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await put(db_url, cole(), *NEW)  # as a publish writes it that publishes the concepts too
    look = relabel_module._look

    async def look_late(conn: Any, uris: Any) -> Any:
        if len(await fetch(db_url, "SELECT 1 FROM records")) == 1:
            await put_concepts(db_url)
        return await look(conn, uris)

    monkeypatch.setattr("lae.labels.check._look", look_late)
    found = await checked(db_url)
    assert found["complete"] and found["checked"] >= 1


async def test_an_empty_database_is_complete_and_not_stale(
    db_url: str, db_engine: AsyncEngine
) -> None:
    found = await checked(db_url)
    assert found["complete"] and not found["stale"] and found["checked"] == 0
    assert await check_labels(db_engine, "en") == "ok"


# --- the job and the readiness page ---------------------------------------------------------------


async def test_the_job_corrects_the_rows_of_an_edited_language(
    db_url: str, db_engine: AsyncEngine
) -> None:
    await put_cole(db_url)
    async with httpx.AsyncClient() as http:
        ctx = JobContext(
            settings=settings_for(db_url),
            engine=db_engine,
            sessions=async_sessionmaker(db_engine, expire_on_commit=False),
            http=http,
        )
        assert (await jobs.refresh_job(ctx))["changed_total"] == 1
        assert (await jobs.refresh_job(ctx))["up_to_date"]
        moved = (await label_rows(db_url))[P]["updated_at"]

        await make_french(db_url)
        assert await held(db_url, P) == NEW  # publishing a concept recomputes nothing
        ctx.in_api = True  # Run Now
        found = await jobs.refresh_job(ctx)
        assert found == {"skipped": "in_api", "stale": True, "run": "lae relabel"}
        assert await held(db_url, P) == NEW
        ctx.in_api = False
        assert (await jobs.refresh_job(ctx))["complete"]
        assert await held(db_url, P) == ({"fr": "Thomas Cole"}, "Thomas Cole")
        assert (await label_rows(db_url))[P]["updated_at"] == moved


async def test_ready_shows_stale_labels_and_stays_ready(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def check_sync(engine: object) -> str:
        return "ok"

    monkeypatch.setattr(lae.app, "check_sync", check_sync)
    await put_cole(db_url)
    app = lae.app.create_app(Settings(database_url=db_url, qlever_url=None))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client,
    ):
        for expected in ("stale", "ok"):
            response = await client.get("/health/ready")
            assert response.status_code == 200
            body = response.json()
            assert (body["status"], body["components"]["labels"]) == ("ok", expected)
            await run(db_url, "en")
