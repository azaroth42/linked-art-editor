"""``combine`` and ``render`` against a real QLever (contract 2.20d, test 9 and test 34).

Marked ``integration``; run locally only, never in CI (fixtures and variables of
``test_qlever_integration.py``). The cases are those of ``test_index_update.py``, drawn from a
seeded ``Random``: ``LAE_TEST_COMBINE_SEED`` and ``LAE_TEST_COMBINE_CASES`` change them.
"""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from random import Random

import pytest

from lae.rdf.canonical import escape_literal
from lae.rdf.search_form import SEARCH_GRAPH, in_search_graph
from lae.sparql import DEFAULT_GRAPH
from lae.sync.audit import cell_term, triples_of
from lae.sync.events import IndexUpdate, combine, render
from lae.sync.qlever_client import QLeverClient
from tests.sync.combine_support import (
    State,
    case_of,
    effects,
    random_state,
    random_updates,
)
from tests.sync.conftest import operations
from tests.sync.test_qlever_integration import Start, start_qlever  # noqa: F401  (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("queue")]

SEED = int(os.environ.get("LAE_TEST_COMBINE_SEED", "305"))
CASES = int(os.environ.get("LAE_TEST_COMBINE_CASES", "150"))
GRAPHS = {"own": DEFAULT_GRAPH, "search": SEARCH_GRAPH}


@dataclass
class Trial:
    """One case on its own records: the same updates sent singly and combined, to two copies."""

    name: str
    single: list[str] = field(default_factory=list)
    combined: list[str] = field(default_factory=list)
    start: State = State()  # built into the index
    expected: State | None = None


def uris_of(name: str, count: int) -> list[str]:
    return [f"https://data.test/id/{name}-{k}" for k in range(count)]


def renamed(text: str, name: str, copy: str) -> str:
    """``text`` about the records of ``name``, said of its ``copy``."""
    return text.replace(f"/id/{name}-", f"/id/{name}{copy}-")


def histories(rng: Random, count: int) -> list[Trial]:
    trials = []
    for n in range(count):
        name = f"h{n}"
        case = case_of(rng, uris_of(name, rng.randint(1, 3)), rng.randint(1, 14))
        trials.append(
            Trial(
                name,
                [*case.before, *case.separate],
                [*case.before, *case.combined],
                expected=case.expected,
            )
        )
    return trials


def arbitrary(rng: Random, count: int) -> list[Trial]:
    """Any updates from any state: half the states are built into the index, half are written by
    an update (QLever treats the two differently), some combined updates stop part-way first."""
    trials = []
    for n in range(count):
        name = f"a{n}"
        uris = uris_of(name, rng.randint(1, 3))
        updates, state = random_updates(rng, uris, rng.randint(1, 8)), random_state(rng, uris)
        text = render(combine(updates))
        parts = operations(text)
        cut = " ;\n".join(parts[: rng.randint(0, len(parts))])
        trial = Trial(name, list(map(render, updates)), [cut, text], state)
        if rng.random() < 0.5:
            by_update = render(IndexUpdate(insert=state.own, insert_search=state.search))
            trial = Trial(name, [by_update, *trial.single], [by_update, *trial.combined])
        trial.expected = effects(state, updates)
        trials.append(trial)
    return trials


async def held(client: QLeverClient, graph: str) -> dict[str, set[object]]:
    """Every triple of ``graph``, by trial copy (``<name><copy>``), the record names made alike."""
    found: dict[str, set[object]] = defaultdict(set)
    rows = await client.query_cells(f"SELECT ?s ?p ?o WHERE {{ GRAPH <{graph}> {{ ?s ?p ?o }} }}")
    for row in rows:
        subject = str(row["s"])
        if "/id/" not in subject:
            continue
        copy = subject.split("/id/")[1].split("-")[0]
        cells = [str(row[name]).replace(f"/id/{copy}-", "/id/-") for name in ("s", "p", "o")]
        found[copy].add(tuple(cell_term(cell) for cell in cells))
    return found


def wanted(trial: Trial, lines: frozenset[str]) -> set[object]:
    return set(
        triples_of(
            renamed(line, trial.name, "").replace(f"/id/{trial.name}-", "/id/-") for line in lines
        )
    )


async def test_combined_updates_equal_the_single_ones_on_qlever(
    start_qlever: Start,  # noqa: F811
) -> None:
    rng = Random(SEED)
    trials = [*histories(rng, CASES), *arbitrary(rng, CASES)]
    built_own, built_search = [], []
    for trial in trials:
        for copy in ("s", "c"):
            built_own += [renamed(line, trial.name, copy) for line in trial.start.own]
            built_search += [
                in_search_graph(renamed(line, trial.name, copy)) for line in trial.start.search
            ]
    server = await start_qlever(built_own, quads=built_search)
    sent = 0
    async with server.client() as client:
        for trial in trials:
            for copy, texts in (("s", trial.single), ("c", trial.combined)):
                for text in texts:
                    if text:
                        await client.update(renamed(text, trial.name, copy))
                        sent += 1
        found = {name: await held(client, graph) for name, graph in GRAPHS.items()}
    checked = triples = 0
    for trial in trials:
        for name, by_copy in found.items():
            single, combined = by_copy[f"{trial.name}s"], by_copy[f"{trial.name}c"]
            assert single == combined, (SEED, trial.name, name)
            triples += len(combined)
            if trial.expected is not None:
                assert combined == wanted(trial, getattr(trial.expected, name)), (SEED, trial.name)
                checked += 1
    print(
        f"seed {SEED}: {len(trials)} cases ({CASES} histories, {CASES} arbitrary), {sent} updates, "
        f"{triples} triples compared, {checked // 2} cases checked against the model"
    )


# -- 34: what the contract assumes about graphs -------------------------------------------------

S = "https://data.test/id/union"
P = "https://x.test/p"


async def test_union_and_default_graph(start_qlever: Start) -> None:  # noqa: F811
    """A query without ``GRAPH`` reads all graphs together; the named default graph is that graph
    alone; a retraction that names it leaves the search triples and counts no deletion there."""
    nodes = [f"{S}/node/{k}" for k in ("0", "a", "\u00e9")]
    own = [f'<{s}> <{P}> "own" .' for s in (S, *nodes, f"{S}/nodf", f"{S}/nod", f"{S}2")]
    words = ["watch", "watches", "wat\u00e9", "watc", "watd", "wat\uffee", "\u5317\u4eac"]
    search = [f'<{S}> <{P}> "{escape_literal(word)}" .' for word in words]
    server = await start_qlever(own, quads=[in_search_graph(line) for line in search])
    named = f"GRAPH <{DEFAULT_GRAPH}> {{ ?s ?p ?o }}"
    searched = f"GRAPH <{SEARCH_GRAPH}> {{ ?s ?p ?o }}"
    assert await server.count("?s ?p ?o") == len(own) + len(search)
    assert await server.count(named) == len(own)
    assert await server.count(searched) == len(search)
    # Both graphs in one query, without naming them (contract §2.6).
    assert await server.count(f'?s <{P}> "own" . ?s <{P}> "watch"') == 1

    async def range_equals_prefix(low: str, high: str, prefix: str, where: str) -> int:
        in_range = await server.count(f"{where} FILTER(?x >= {low} && ?x < {high})")
        assert in_range == await server.count(f'{where} FILTER(STRSTARTS(STR(?x), "{prefix}"))')
        return in_range

    subject = f"GRAPH <{DEFAULT_GRAPH}> {{ ?x <{P}> ?o }}"
    word = f"GRAPH <{SEARCH_GRAPH}> {{ ?s <{P}> ?x }}"
    assert await range_equals_prefix(f"<{S}/node/>", f"<{S}/node0>", f"{S}/node/", subject) == 3
    assert await range_equals_prefix('"watc"', '"watc\uffff"', "watc", word) == 3

    async with server.client() as client:
        extra = f'<{S}/node/b> <{P}> "own" .'
        await client.update(
            render(
                IndexUpdate(
                    insert=frozenset({extra}),
                    insert_search=frozenset({f'<{S}> <{P}> "watchful" .'}),
                )
            )
        )
        # The same ranges find what updates added.
        assert await range_equals_prefix(f"<{S}/node/>", f"<{S}/node0>", f"{S}/node/", subject) == 4
        assert await range_equals_prefix('"watc"', '"watc\uffff"', "watc", word) == 4
        before = await server.delta_triples()
        await client.update(render(IndexUpdate(retract=frozenset({S, *nodes, f"{S}/node/b"}))))
        assert await server.count(named) == 3 and await server.count(searched) == len(search) + 1
        # Four built triples are deleted; the inserted one changes sides or goes. No deletion is
        # recorded for the eight search triples, which a retraction without GRAPH would leave.
        assert await server.delta_triples() - before in (3, 4)
        await client.update(render(IndexUpdate(retract_search=frozenset({S}))))
    assert await server.count(searched) == 0 and await server.count(named) == 3
