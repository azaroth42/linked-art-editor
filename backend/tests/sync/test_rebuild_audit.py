"""The nightly consistency audit (Step 2.18, contract §5 test 58; §3.13 item 50)."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
from collections import Counter
from typing import Any
from uuid import UUID, uuid4

import pyoxigraph
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.rdf import compress
from lae.rdf.search_form import SEARCH_GRAPH, SEARCH_NS
from lae.settings import Settings
from lae.sync import audit, qlever_cli
from lae.sync.active import IndexClients
from lae.sync.audit import audit_index, cell_term, term_of, triples_of
from lae.sync.rebuild import RebuildPhase
from tests.sync.rebuild_support import World, record_triples

DOUBLE = "http://www.w3.org/2001/XMLSchema#double"
WEIGHT = "http://example.org/weight"


async def test_the_audit_reports_a_mismatch_and_skips_unsynced_records(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    damaged, damaged_uri = await world.publish("Damaged Dove")
    pending, _ = await world.publish("Pending Pope")
    weighed, weighed_uri = await world.publish("Weighed Webb")
    await world.sync()
    # The export's expansion of "weighed" has a double the index returns in another form.
    real_expand = audit.expand_record

    def expand(uri: str, data: str, context_version: int) -> Any:
        lines, failure = real_expand(uri, data, context_version)
        if uri == weighed_uri:
            lines = [*lines, f'<{uri}> <{WEIGHT}> "8.800000000000001E0"^^<{DOUBLE}> .']
        return lines, failure

    monkeypatch.setattr(audit, "expand_record", expand)
    state = await world.rebuild()
    assert state.phase == RebuildPhase.SWAPPED
    await world.sync()
    green = await world.active_store()
    green.add(
        pyoxigraph.Quad(
            pyoxigraph.NamedNode(weighed_uri),
            pyoxigraph.NamedNode(WEIGHT),
            pyoxigraph.Literal("8.8", datatype=pyoxigraph.NamedNode(DOUBLE)),
        )
    )
    # A triple removed from the index by hand.
    removed = sorted(record_triples(green, damaged_uri), key=str)[0]
    green.remove(pyoxigraph.Quad(removed.subject, removed.predicate, removed.object))
    # A record whose latest event is not in the index yet: in S, never sampled.
    await world.edit(pending, "Pending Pope Two")
    sessions = async_sessionmaker(world.engine, expire_on_commit=False)
    clients = IndexClients(world.settings, make=world.make)
    # The worker's database keeps the records of earlier tests: sample every record, so that the
    # damaged one is always in the sample.
    published = await world.conn.fetchval(
        "SELECT count(*) FROM records WHERE status = 'active' AND version >= 1"
    )
    summary = await audit_index(sessions, clients, sample=published + 1)
    assert summary.sampled == published - summary.unsynced, summary.as_json()
    assert summary.generation == 1
    assert summary.unsynced >= 1
    assert str(pending) not in summary.records
    assert summary.records == [str(damaged)]
    skipped = summary.skipped_expander + summary.skipped_unexpandable  # earlier tests' records
    assert summary.mismatched == 1 and summary.matched == summary.sampled - 1 - skipped
    (entry,) = await world.audits(audit.AUDIT_ACTION)
    after = json.loads(entry["after"])
    assert after["record_id"] == str(damaged) and after["uri"] == damaged_uri
    assert after["missing_count"] == 1 and after["extra_count"] == 0
    assert after["generation"] == 1
    assert f"<{removed.subject.value}>" in after["missing"][0]
    # It wrote nothing else and repaired nothing.
    assert removed not in set(record_triples(green, damaged_uri))


async def test_the_audit_goes_on_after_a_stored_revision_it_cannot_read(world: World) -> None:
    """Review of #296: one revision whose lines are not zstd (``tests/sync/test_batch.py`` leaves
    such records in a shared database) raised ``ZstdError`` out of ``audit_index`` and ended the
    nightly audit for every record. It is counted and logged like a record that cannot be
    expanded."""
    unread, _ = await world.publish("Unread Urn")
    await world.sync()
    state = await world.rebuild()
    assert state.phase == RebuildPhase.SWAPPED
    # Changed after the build, so the audit expects the stored lines of its latest revision.
    await world.edit(unread, "Unread Urn Two")
    await world.sync()
    sessions = async_sessionmaker(world.engine, expire_on_commit=False)
    clients = IndexClients(world.settings, make=world.make)
    published = await world.conn.fetchval(
        "SELECT count(*) FROM records WHERE status = 'active' AND version >= 1"
    )
    before = await audit_index(sessions, clients, sample=published + 1)
    assert str(unread) not in before.records
    changed = await world.conn.execute(
        "UPDATE record_revisions SET ntriples_zstd = $2 WHERE record_id = $1 AND version = "
        "(SELECT version FROM records WHERE id = $1)",
        unread,
        b"not zstd at all",
    )
    assert changed == "UPDATE 1"
    summary = await audit_index(sessions, clients, sample=published + 1)
    assert summary.sampled == before.sampled == published - summary.unsynced, summary.as_json()
    assert summary.skipped_unexpandable == before.skipped_unexpandable + 1
    assert summary.matched == before.matched - 1 and summary.records == before.records


def test_numeric_literals_compare_by_value() -> None:
    line = f'<http://x.test/a> <{WEIGHT}> "2.5E0"^^<{DOUBLE}> .'
    ((key, _),) = triples_of([line]).items()
    cell = cell_term(f'"2.5"^^<{DOUBLE}>')
    assert key[2] == cell
    assert term_of(pyoxigraph.Literal("2.50", datatype=pyoxigraph.NamedNode(DOUBLE))) == cell
    assert cell_term(f'"2.6"^^<{DOUBLE}>') != cell
    assert cell_term('"2.5"') != cell  # a string is not a number
    integer = f"{DOUBLE[: -len('double')]}integer"
    assert cell_term(f'"7"^^<{integer}>') == cell_term(f'"07"^^<{integer}>')
    assert cell_term(f'"7"^^<{integer}>') != cell_term(f'"8"^^<{integer}>')


@pytest.mark.parametrize(
    ("expanded", "answered"),
    [("8.800000000000001E0", "8.8"), ("7.240000000000001E1", "72.4"), ("1.0E-1", "0.1")],
)
def test_a_double_is_compared_by_its_binary_value(expanded: str, answered: str) -> None:
    """The expander writes 16 significant digits, the index 13 of the double it holds."""
    line = f'<http://x.test/a> <{WEIGHT}> "{expanded}"^^<{DOUBLE}> .'
    ((key, _),) = triples_of([line]).items()
    assert key[2] == cell_term(f'"{answered}"^^<{DOUBLE}>')
    assert key[2] != cell_term(f'"8.800000000002"^^<{DOUBLE}>')
    float_type = f"{DOUBLE[: -len('double')]}float"
    assert cell_term(f'"0.1"^^<{float_type}>') == cell_term(f'"1.0000000149E-1"^^<{float_type}>')
    assert cell_term(f'"INF"^^<{DOUBLE}>') == cell_term(f'"INF"^^<{DOUBLE}>')
    assert cell_term(f'"NaN"^^<{DOUBLE}>') == cell_term(f'"NaN"^^<{DOUBLE}>')


@pytest.mark.parametrize(
    ("expanded", "answered"),
    [
        ("5.94E1", "59.4"),
        ("8.800000000000001E0", "8.8"),
        ("7.240000000000001E1", "72.4"),
        ("9.209999999999999E1", "92.1"),
        ("7.62E0", "7.62"),
        ("1.0E-1", "0.1"),
        ("1.0E20", "100000000000000000000.0"),
        # Review of #296: 13 significant digits of the 60-bit double it holds, all the digits
        # of a whole number (the lowest four mantissa bits dropped).
        ("7.306411821064384E1", "73.06411821064"),
        ("3.333333333333333E-1", "0.3333333333333"),
        ("6.666666666666666E-1", "0.6666666666667"),
        ("3.333333333333333E-8", "3.333333333333e-08"),
        ("1.2345678901234567E14", "1.234567890123e+14"),
        ("1.234567890123457E19", "12345678901234565120.0"),
        ("3.333333333333334E21", "3333333333333331935232.0"),
        ("9.999999999999999E22", "99999999999999890948096.0"),
    ],
)
def test_a_double_matches_the_decimal_qlever_answers(expanded: str, answered: str) -> None:
    """Issue #294: QLever 0.6 holds ``xsd:double`` and ``xsd:decimal`` as one double and answers
    both as an ``xsd:decimal`` (the cells below are what it answered for these doubles, built or
    inserted). Before the fix ``"59.4"^^xsd:decimal`` was
    compared as the decimal 59.4, not the double 59.4, and a rebuilt index was reported as
    differing from the corpus records that hold such a dimension."""
    decimal = f"{DOUBLE[: -len('double')]}decimal"
    line = f'<http://x.test/a> <{WEIGHT}> "{expanded}"^^<{DOUBLE}> .'
    ((key, _),) = triples_of([line]).items()
    assert key[2] == cell_term(f'"{answered}"^^<{decimal}>')
    # Another value is still another value (one that differs in the 13 digits QLever answers;
    # the next double does not, and the index cannot tell it apart), and a decimal is not its
    # string.
    neighbour = math.nextafter(float(answered), math.inf)
    assert key[2] == cell_term(f'"{neighbour!r}"^^<{decimal}>')
    assert key[2] != cell_term(f'"{float(answered) * (1 + 1e-11)!r}"^^<{decimal}>')
    assert key[2] != cell_term(f'"{float(answered) * (1 - 1e-11)!r}"^^<{decimal}>')
    assert key[2] != cell_term(f'"{answered}"')
    # An expected decimal compares by the double QLever holds for it, too.
    if "e" not in answered:
        assert cell_term(f'"{answered}000000000000000000001"^^<{decimal}>') == key[2]


# -- the search graph (contract 2.20d §3.4, test 16) --------------------------------------------

SEARCH = pyoxigraph.NamedNode(SEARCH_GRAPH)


def ix(uri: str, name: str, value: pyoxigraph.NamedNode | pyoxigraph.Literal) -> pyoxigraph.Quad:
    return pyoxigraph.Quad(
        pyoxigraph.NamedNode(uri), pyoxigraph.NamedNode(f"{SEARCH_NS}{name}"), value, SEARCH
    )


async def audit_of(world: World, *, repair: bool = False) -> audit.AuditSummary:
    """The audit of every published record (the database keeps those of earlier tests)."""
    count = await world.conn.fetchval("SELECT count(*) FROM records WHERE status = 'active'")
    sessions = async_sessionmaker(world.engine, expire_on_commit=False)
    return await audit_index(
        sessions,
        IndexClients(world.settings, make=world.make),
        sample=count + 1,
        repair=repair,
    )


async def test_audit_search_graph(world: World) -> None:
    right, _ = await world.publish("Right Rook")
    records = {name: await world.publish(f"Damaged {name}") for name in ("a", "b", "c", "d")}
    await world.sync()
    assert (await world.rebuild()).phase == RebuildPhase.SWAPPED
    await world.sync()
    store = await world.active_store()
    before = await audit_of(world)
    assert before.mismatched == 0 and before.skipped_search == 0 and before.sampled >= 5

    missing, extra, stale, orphaned = (records[name][1] for name in ("a", "b", "c", "d"))
    store.remove(ix(missing, "word", pyoxigraph.Literal("damaged")))
    store.add(ix(extra, "word", pyoxigraph.Literal("night")))
    (kept,) = store.quads_for_pattern(
        pyoxigraph.NamedNode(stale), pyoxigraph.NamedNode(f"{SEARCH_NS}record"), None, SEARCH
    )
    store.remove(kept)
    store.add(ix(stale, "record", pyoxigraph.NamedNode("http://example.org/Other")))
    for found in record_triples(store, orphaned):  # its own triples are gone, these stay
        store.remove(pyoxigraph.Quad(found.subject, found.predicate, found.object))

    summary = await audit_of(world)
    assert set(summary.records) == {str(record_id) for record_id, _ in records.values()}
    assert str(right) not in summary.records and summary.mismatched == 4
    counts = {}
    for entry in await world.audits(audit.AUDIT_ACTION):
        after = json.loads(entry["after"])
        counts[after["uri"]] = (after["missing_count"], after["extra_count"])
    assert counts[missing] == (1, 0) and counts[extra] == (0, 1) and counts[stale] == (1, 1)
    assert counts[orphaned][0] > 0 and counts[orphaned][1] == 0


async def test_the_audit_leaves_the_search_graph_of_another_version_alone(world: World) -> None:
    record, uri = await world.publish("Older Owl")
    await world.sync()
    assert (await world.rebuild()).phase == RebuildPhase.SWAPPED
    await world.sync()
    store = await world.active_store()
    store.remove(ix(uri, "word", pyoxigraph.Literal("owl")))
    (version,) = store.quads_for_pattern(
        None, pyoxigraph.NamedNode(f"{SEARCH_NS}version"), None, SEARCH
    )
    store.remove(version)

    summary = await audit_of(world)

    assert summary.mismatched == 0 and str(record) not in summary.records
    compared = summary.sampled - summary.skipped_expander - summary.skipped_unexpandable
    assert summary.skipped_search == compared > 0


# -- repair (contract 2.20d §3.4, test 17) ------------------------------------------------------


async def events_of(world: World, record_id: UUID) -> list[Any]:
    return await world.conn.fetch(
        "SELECT id, kind::text AS kind, status::text AS status, from_version, to_version, "
        "payload::text AS payload FROM outbox_events WHERE record_id = $1 ORDER BY id",
        record_id,
    )


async def what_must_not_change(world: World) -> tuple[Any, ...]:
    """The records, their revisions and the head of the change feed."""
    feed = await world.app.client.get("/activity/stream")
    assert feed.status_code == 200, feed.text
    return (
        await world.conn.fetch("SELECT id, version, etag, updated_at FROM records ORDER BY id"),
        await world.conn.fetch("SELECT id, record_id, version FROM record_revisions ORDER BY id"),
        feed.json(),
    )


def damage(store: pyoxigraph.Store, uri: str) -> None:
    """Take one of the record's own triples and one word away, and add a word."""
    removed = sorted(record_triples(store, uri), key=str)[0]
    store.remove(pyoxigraph.Quad(removed.subject, removed.predicate, removed.object))
    store.remove(ix(uri, "word", pyoxigraph.Literal("mended")))
    store.add(ix(uri, "word", pyoxigraph.Literal("night")))


async def test_audit_repair(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    right, _ = await world.publish("Right Raven")
    mended, mended_uri = await world.publish("Mended Merle")
    busy, busy_uri = await world.publish("Mended Magpie")
    bulk, bulk_uri = await world.publish("Mended Martin")
    stray, stray_uri = await world.publish("Mended Mallard")
    await world.edit(mended, "Mended Merle Two")
    await world.sync()
    assert (await world.rebuild()).phase == RebuildPhase.SWAPPED
    await world.sync()
    store = await world.active_store()
    for uri in (mended_uri, busy_uri, bulk_uri):
        damage(store, uri)
    node = pyoxigraph.NamedNode(f"{stray_uri}/node/{uuid4()}")
    store.add(pyoxigraph.Quad(node, pyoxigraph.NamedNode(WEIGHT), pyoxigraph.Literal("old")))
    # A bulk-loaded record nobody has edited has no stored revision.
    await world.conn.execute(
        "UPDATE record_revisions SET version = version + 1000 WHERE record_id = $1", bulk
    )
    before = await what_must_not_change(world)
    counts = {i: len(await events_of(world, i)) for i in (right, mended, busy, bulk, stray)}
    damaged = {str(i) for i in (mended, busy, bulk, stray)}

    # Without --repair nothing is written but the report.
    reported = await audit_of(world)
    assert set(reported.records) == damaged
    assert reported.repaired == reported.repair_left == reported.needs_rebuild == []
    assert {i: len(await events_of(world, i)) for i in counts} == counts
    assert await world.audits(audit.REPAIR_ACTION) == []

    # "busy" gets an event between its comparison and its repair.
    real_repair = audit.repair_record

    async def repair(session: AsyncSession, record_id: UUID, *args: Any) -> audit.RepairOutcome:
        if record_id == busy:
            await world.conn.execute(
                "INSERT INTO outbox_events (kind, record_id, from_version, to_version, payload) "
                "VALUES ('publish', $1, 1, 1, '{\"drift_check\": true}')",
                busy,
            )
        return await real_repair(session, record_id, *args)

    monkeypatch.setattr(audit, "repair_record", repair)
    summary = await audit_of(world, repair=True)

    assert set(summary.records) == damaged
    assert set(summary.repaired) == {str(mended), str(stray)}
    assert summary.repair_left == [str(busy)]
    assert set(summary.needs_rebuild) == {str(bulk), str(stray)}
    after = {i: await events_of(world, i) for i in counts}
    added = {i: len(after[i]) - counts[i] for i in counts}
    assert added == {right: 0, mended: 1, busy: 1, bulk: 0, stray: 1}  # busy: only the test's own
    event = after[mended][-1]
    assert (event["kind"], event["status"]) == ("publish", "pending")
    assert event["from_version"] == event["to_version"] == 2
    assert json.loads(event["payload"])["drift_check"] is True
    entries = {e["target"]: json.loads(e["after"]) for e in await world.audits(audit.REPAIR_ACTION)}
    assert set(entries) == {str(mended), str(stray)}
    assert entries[str(mended)]["event_id"] == event["id"]
    assert (entries[str(mended)]["uri"], entries[str(mended)]["version"]) == (mended_uri, 2)
    # Neither a version, nor a revision, nor the change feed.
    assert await what_must_not_change(world) == before

    # An event that waits is not doubled by a second run (the record is in S, not sampled).
    monkeypatch.setattr(audit, "repair_record", real_repair)
    again = await audit_of(world, repair=True)
    assert set(again.records) == {str(bulk)} and again.repaired == []

    # The worker applies them: the repaired records are right, in both graphs.
    await world.sync()
    await world.assert_exact(store, [right, mended, busy])
    converged = await audit_of(world)
    assert set(converged.records) == {str(bulk), str(stray)}
    # What the event cannot reach was said to need a rebuild, which heals both.
    await world.retire_previous()
    assert (await world.rebuild()).phase == RebuildPhase.SWAPPED
    await world.sync()
    healed = await audit_of(world)
    assert healed.mismatched == 0, healed.records
    await world.conn.execute(
        "UPDATE record_revisions SET version = version - 1000 WHERE record_id = $1", bulk
    )


async def test_a_repair_waits_for_the_record_lock_and_looks_again(world: World) -> None:
    """A publish in progress holds the row; its event, committed first, makes the repair stop."""
    record, _ = await world.publish("Locked Lark")
    await world.sync()
    before = len(await events_of(world, record))
    sessions = async_sessionmaker(world.engine, expire_on_commit=False)
    async with sessions() as session, sessions() as publisher:
        await publisher.execute(
            text("SELECT 1 FROM records WHERE id = :id FOR NO KEY UPDATE"), {"id": record}
        )
        repair = asyncio.create_task(audit.repair_record(session, record, 0))
        done, _ = await asyncio.wait({repair}, timeout=0.5)
        assert not done
        await publisher.execute(
            text(
                "INSERT INTO outbox_events (kind, record_id, from_version, to_version) "
                "VALUES ('publish', :id, 1, 1)"
            ),
            {"id": record},
        )
        await publisher.commit()
        assert await asyncio.wait_for(repair, 10) == "left"
    assert len(await events_of(world, record)) == before + 1


@pytest.mark.parametrize("state", ["above_watermark", "dead_letter", "deleted", "never_published"])
async def test_what_is_never_repaired(world: World, state: str) -> None:
    record, _ = await world.publish("Left Linnet")
    await world.sync()
    if state == "above_watermark":  # done, but the index was replaced by an older one
        await world.conn.execute(
            "UPDATE sync_state SET value = to_jsonb((value::bigint) - 1) "
            "WHERE key = 'qlever_index_watermark'"
        )
    elif state == "dead_letter":
        await world.conn.execute(
            "UPDATE outbox_events SET status = 'failed' WHERE record_id = $1", record
        )
    elif state == "deleted":
        await world.conn.execute("UPDATE records SET status = 'deleted' WHERE id = $1", record)
    else:
        await world.conn.execute("UPDATE records SET version = 0 WHERE id = $1", record)
    before = len(await events_of(world, record))
    async with async_sessionmaker(world.engine, expire_on_commit=False)() as session:
        assert await audit.repair_record(session, record, 0) == "left"
    assert len(await events_of(world, record)) == before
    assert await world.audits(audit.REPAIR_ACTION) == []
    await world.conn.execute(
        "UPDATE records SET status = 'active', version = 1 WHERE id = $1", record
    )


@pytest.mark.parametrize("column", ["ntriples_zstd", "jsonld_zstd"])
async def test_an_unreadable_revision_needs_a_rebuild(world: World, column: str) -> None:
    """The event would become a dead letter."""
    record, _ = await world.publish("Unread Ouzel")
    await world.sync()
    blob = await world.conn.fetchval(
        f"SELECT {column} FROM record_revisions WHERE record_id = $1", record
    )
    change = f"UPDATE record_revisions SET {column} = $2 WHERE record_id = $1"
    await world.conn.execute(change, record, b"not zstd at all")
    async with async_sessionmaker(world.engine, expire_on_commit=False)() as session:
        assert await audit.repair_record(session, record, 0) == "needs_rebuild"
    assert len(await events_of(world, record)) == 1
    await world.conn.execute(change, record, blob)


async def test_a_revision_without_triples_needs_a_rebuild(world: World) -> None:
    """The event would take the record out of the index."""
    record, _ = await world.publish("Empty Egret")
    await world.sync()
    select = "SELECT ntriples_zstd FROM record_revisions WHERE record_id = $1"
    change = "UPDATE record_revisions SET ntriples_zstd = $2 WHERE record_id = $1"
    blob = await world.conn.fetchval(select, record)
    await world.conn.execute(change, record, compress(b""))
    async with async_sessionmaker(world.engine, expire_on_commit=False)() as session:
        assert await audit.repair_record(session, record, 0) == "needs_rebuild"
    assert len(await events_of(world, record)) == 1
    await world.conn.execute(change, record, blob)


@pytest.mark.parametrize("repair", [False, True])
def test_the_command_passes_repair_on(monkeypatch: pytest.MonkeyPatch, repair: bool) -> None:
    asked: list[dict[str, Any]] = []

    async def fake(*args: Any, **options: Any) -> audit.AuditSummary:
        asked.append(options)
        return audit.AuditSummary()

    monkeypatch.setattr(audit, "audit_index", fake)
    parser = argparse.ArgumentParser()
    qlever_cli.add_arguments(parser)
    arguments = parser.parse_args(["audit", "--sample", "7", *(["--repair"] if repair else [])])
    settings = Settings(database_url="postgresql+asyncpg://localhost/unused")
    assert qlever_cli.run(arguments, settings) == 0
    assert asked == [{"sample": 7, "repair": repair}]


# -- the sample (issue #329) --------------------------------------------------------------------


async def test_the_sample_is_a_fair_draw_that_reads_only_the_chosen_documents(
    db_engine: AsyncEngine,
) -> None:
    async with AsyncSession(db_engine) as session:  # rolled back at the end
        others = list(await session.scalars(text("SELECT id FROM records")))
        await session.execute(
            text(
                "INSERT INTO records (id, uri, type, version, status, etag, data, context_version) "
                "SELECT gen_random_uuid(), 'urn:sample:' || n, 'Person', CASE WHEN n = 43 THEN 0 "
                "ELSE 1 END, CAST(CASE WHEN n = 42 THEN 'deleted' ELSE 'active' END "
                "AS records_status), 'e', jsonb_build_object('n', n), 1 "
                "FROM generate_series(1, 43) AS n"
            )
        )
        unsynced = await session.scalar(text("SELECT id FROM records WHERE uri = 'urn:sample:41'"))
        given = {"unsynced": [*others, unsynced], "limit": 8}
        drawn: Counter[str] = Counter()
        for _ in range(400):
            rows = (await session.execute(audit._SAMPLE, given)).all()
            assert len({row.uri for row in rows}) == 8
            assert all(json.loads(row.data)["n"] == int(row.uri[11:]) for row in rows)
            drawn.update(row.uri for row in rows)
        # 40 eligible records, each expected 80 times; the standard deviation is 8.
        assert set(drawn) == {f"urn:sample:{n}" for n in range(1, 41)}
        assert all(24 < count < 136 for count in drawn.values()), drawn
        everything = (await session.execute(audit._SAMPLE, {**given, "limit": 1000})).all()
        assert len(everything) == 40

        # The sort that draws has the ids only: a document there is read for every record.
        plan = await session.scalar(
            text(f"EXPLAIN (VERBOSE, FORMAT JSON) {audit._SAMPLE.text}"), given
        )

        def nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
            return [node, *(found for child in node.get("Plans", []) for found in nodes(child))]

        (sort,) = [
            node for node in nodes(plan[0]["Plan"]) if "random()" in str(node.get("Sort Key"))
        ]
        assert "data" not in str(sort["Output"]), sort["Output"]
