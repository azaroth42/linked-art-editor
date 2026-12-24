"""``combine`` against a real QLever where the model of ``combine_support`` does not reach
(contract 2.20d §2.3; review of PR #328).

Marked ``integration``; run locally only, never in CI. Two things the other tests leave out:

- **Subjects that several records write** (a node two records own, a record whose URI is a subject
  in another record's lines): the combined update of a batch must still equal the single ones.
- **Two spellings of one value** (``"1.0E0"`` and ``"1.00E0"`` as ``xsd:double``, an integer with
  a leading zero or another integer type, a time with ``.000``): to QLever they are one triple, so
  the last word on a *line* is not the last word on the *triple*. This is the exception the
  contract names. What must hold: the combined update never loses a triple the single ones keep,
  and it never keeps one that a load of the records' last versions would not hold (where no
  record's last event is a dead letter). Both ways of sending can *lack* a triple of the last
  version: when a version has two spellings of one value and an edit removes one of them, the
  ``DELETE DATA`` of that line takes the triple. That is older than ``combine`` (the diff is
  between lines), the audit reports it, and the combined update does it less often.

``LAE_TEST_COMBINE_SEED`` and ``LAE_TEST_COMBINE_CASES`` change the cases.
"""

from __future__ import annotations

import os
from collections import defaultdict
from random import Random

import pytest

from lae.rdf.canonical import XSD
from lae.rdf.search_form import SEARCH_GRAPH
from lae.sparql import DEFAULT_GRAPH
from lae.sync.events import IndexUpdate, render
from lae.sync.qlever_client import QLeverClient
from tests.sync import combine_support
from tests.sync.combine_support import CRM, RDF_TYPE, RDFS_LABEL, case_of
from tests.sync.test_qlever_integration import Start, start_qlever  # noqa: F401  (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("queue")]

SEED = int(os.environ.get("LAE_TEST_COMBINE_SEED", "328"))
CASES = int(os.environ.get("LAE_TEST_COMBINE_CASES", "150"))
VALUE = f"<{CRM}P90_has_value>"
BEGIN = f"<{CRM}P82a_begin_of_the_begin>"

SPELLINGS = (
    f'"1.0E0"^^<{XSD}double>',
    f'"1.00E0"^^<{XSD}double>',
    f'"10.0E-1"^^<{XSD}double>',
    f'"1"^^<{XSD}integer>',
    f'"01"^^<{XSD}integer>',
    f'"1"^^<{XSD}int>',
    f'"1.0"^^<{XSD}decimal>',
    f'"1.00"^^<{XSD}decimal>',
    f'"true"^^<{XSD}boolean>',
    f'"1"^^<{XSD}boolean>',
    f'"9223372036854775808"^^<{XSD}integer>',
    f'"9223372036854775808"^^<{XSD}unsignedLong>',
)
TIMES = (
    f'"1640-01-01T00:00:00Z"^^<{XSD}dateTime>',
    f'"1640-01-01T00:00:00.000Z"^^<{XSD}dateTime>',
    f'"1640-01-01T00:00:00+00:00"^^<{XSD}dateTime>',
    f'"-12000-01-01T00:00:00Z"^^<{XSD}dateTime>',
    f'"-12000-06-01T00:00:00Z"^^<{XSD}dateTime>',
)


def shared_pool(uri: str) -> list[str]:
    """Lines of ``uri`` with subjects other records write too: a node all records of the case
    own (``…-shared``), and the first record of the case (``…-0``) as a subject. No two lines
    are one value to QLever, so the single and the combined updates must agree exactly."""
    stem = uri.rsplit("-", 1)[0]
    shared, first = f"{stem}-shared", f"{stem}-0"
    nodes = [f"{uri}/node/{k}" for k in range(4)]
    lines = [
        f"<{uri}> <{RDF_TYPE}> <{CRM}E22_Human-Made_Object> .",
        f'<{uri}> <{RDFS_LABEL}> "Night Watch" .',
        f"<{uri}> <{CRM}P46_is_composed_of> <{shared}> .",
        f"<{shared}> <{RDF_TYPE}> <{CRM}E22_Human-Made_Object> .",
        f'<{shared}> <{RDFS_LABEL}> "shared" .',
        f'<{shared}> <{RDFS_LABEL}> "of {uri[-1]}" .',
        f"<{first}> <{RDF_TYPE}> <{CRM}E22_Human-Made_Object> .",
        f'<{first}> <{RDFS_LABEL}> "Night Watch" .',
        f'<{first}> <{RDFS_LABEL}> "said by {uri[-1]}" .',
    ]
    for node in nodes:
        lines += [
            f"<{uri}> <{CRM}P1_is_identified_by> <{node}> .",
            f"<{node}> <{RDF_TYPE}> <{CRM}E33_E41_Linguistic_Appellation> .",
            f'<{node}> <{CRM}P190_has_symbolic_content> "night" .',
        ]
    return lines


def spelled_pool(uri: str) -> list[str]:
    """Lines of ``uri`` on its own subjects only, many of them one value to QLever."""
    node = f"{uri}/node/0"
    lines = [
        f"<{uri}> <{RDF_TYPE}> <{CRM}E22_Human-Made_Object> .",
        f'<{uri}> <{RDFS_LABEL}> "Night Watch" .',
        f"<{uri}> <{CRM}P4_has_time-span> <{node}> .",
    ]
    lines += [f"<{node}> {VALUE} {spelling} ." for spelling in SPELLINGS]
    lines += [f"<{uri}> {VALUE} {spelling} ." for spelling in SPELLINGS[:4]]
    lines += [f"<{node}> {BEGIN} {time} ." for time in TIMES]
    return lines


def renamed(text: str, name: str, copy: str) -> str:
    return text.replace(f"/id/{name}-", f"/id/{name}{copy}-")


async def held(client: QLeverClient) -> dict[str, set[tuple[str, ...]]]:
    """Every triple of both graphs by trial copy, the record names made alike."""
    found: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    for graph in (DEFAULT_GRAPH, SEARCH_GRAPH):
        rows = await client.query_cells(
            f"SELECT ?s ?p ?o WHERE {{ GRAPH <{graph}> {{ ?s ?p ?o }} }}"
        )
        for row in rows:
            subject = str(row["s"])
            if "/id/" not in subject:
                continue
            copy = subject.split("/id/")[1].split("-")[0]
            cells = [str(row[name]).replace(f"/id/{copy}-", "/id/-") for name in ("s", "p", "o")]
            found[copy].add((graph, *cells))
    return found


async def run(
    start_qlever: Start,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    pool: object,
    prefix: str,
) -> list[tuple[str, set[tuple[str, ...]], set[tuple[str, ...]], set[tuple[str, ...]] | None]]:
    """Each case on three copies of its records: the single updates, the combined ones, and (if
    the history is healed) a plain load of the last versions. Returns what each copy holds."""
    monkeypatch.setattr(combine_support, "pool", pool)
    rng = Random(SEED)
    server = await start_qlever()
    cases = []
    async with server.client() as client:
        for n in range(CASES):
            name = f"{prefix}{n}"
            uris = [f"https://data.test/id/{name}-{k}" for k in range(rng.randint(1, 3))]
            case = case_of(rng, uris, rng.randint(1, 14))
            fresh = None
            if case.expected is not None:
                fresh = [
                    render(
                        IndexUpdate(insert=case.expected.own, insert_search=case.expected.search)
                    )
                ]
            sends = (
                ("s", [*case.before, *case.separate]),
                ("c", [*case.before, *case.combined]),
                ("f", fresh or []),
            )
            for copy, texts in sends:
                for text in texts:
                    if text:
                        await client.update(renamed(text, name, copy))
            cases.append((name, fresh is not None))
        found = await held(client)
    return [
        (name, found[f"{name}s"], found[f"{name}c"], found[f"{name}f"] if healed else None)
        for name, healed in cases
    ]


async def test_combined_equals_single_with_subjects_several_records_write(
    start_qlever: Start,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    results = await run(start_qlever, monkeypatch, shared_pool, "w")
    triples = 0
    for name, single, combined, _ in results:
        assert single == combined, (SEED, name)
        triples += len(combined)
    assert triples > CASES  # the comparison is not of empty sets
    print(f"seed {SEED}: {len(results)} cases with shared subjects, {triples} triples compared")


async def test_two_spellings_of_one_value_never_lose_a_triple(
    start_qlever: Start,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    results = await run(start_qlever, monkeypatch, spelled_pool, "v")
    kept = short = short_single = loads = 0
    for name, single, combined, load in results:
        assert single <= combined, (SEED, name, sorted(single - combined))
        kept += single != combined
        if load is not None:
            loads += 1
            assert combined <= load, (SEED, name, sorted(combined - load))
            short += combined != load
            short_single += single != load
    assert loads > 0 and kept > 0
    print(
        f"seed {SEED}: {len(results)} cases with two spellings of a value; in {kept} the combined "
        f"update keeps a triple the single ones lose; of {loads} compared with a load of the "
        f"last versions the combined updates lack a triple in {short}, the single ones in "
        f"{short_single}, and neither ever holds one too many"
    )
