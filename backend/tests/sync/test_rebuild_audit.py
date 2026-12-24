"""The nightly consistency audit (Step 2.18, contract §5 test 58; §3.13 item 50)."""

from __future__ import annotations

import json
import math
from typing import Any

import pyoxigraph
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from lae.rdf.search_form import SEARCH_GRAPH, SEARCH_NS
from lae.sync import audit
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


async def audit_of(world: World) -> audit.AuditSummary:
    """The audit of every published record (the database keeps those of earlier tests)."""
    count = await world.conn.fetchval("SELECT count(*) FROM records WHERE status = 'active'")
    sessions = async_sessionmaker(world.engine, expire_on_commit=False)
    return await audit_index(
        sessions, IndexClients(world.settings, make=world.make), sample=count + 1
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
