"""The nightly consistency audit (Step 2.18, contract §5 test 58; §3.13 item 50)."""

from __future__ import annotations

import json
import math
from typing import Any

import pyoxigraph
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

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
