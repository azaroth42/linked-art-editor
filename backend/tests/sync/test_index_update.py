"""``IndexUpdate``, ``combine`` and ``render`` (contract 2.20d §2.3 and §2.4, tests 7-9): no
database, ``pyoxigraph`` as the index. ``test_combine_qlever.py`` repeats test 9 on QLever.

Why ``combine`` is right: what an update does to one triple depends only on whether its subject is
retracted, whether it is deleted and whether it is inserted, and the last event that touches the
triple decides alone, whatever the index held. ``test_combine_is_exact_for_batches_of_any_length``
checks exactly that for a small universe **completely**, the hypothesis tests for larger ones.
"""

from __future__ import annotations

from itertools import combinations, product
from random import Random

import pyoxigraph
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from rdflib.plugins.sparql.parser import parseUpdate

from lae.rdf.canonical import XSD
from lae.rdf.index_form import QLEVER_INT_MAX
from lae.rdf.search_form import SEARCH_GRAPH, search_triples
from lae.sparql import DEFAULT_GRAPH
from lae.sync.events import IndexUpdate, Mode, build_index_update, combine, render
from tests.sync.combine_support import (
    CRM,
    RDF_TYPE,
    RDFS_LABEL,
    Case,
    State,
    case_of,
    effect,
    effects,
    pool,
    random_state,
    random_updates,
    universe,
)
from tests.sync.conftest import expected_store, localized, operations, search_of, triples_of

URIS = [f"https://data.test/id/01900000-0000-7000-8000-00000000000{k}" for k in "123"]
URI = URIS[0]
NODE = f"{URI}/node/n"
OTHER_GRAPH = pyoxigraph.NamedNode("urn:graph:sidecar:aat")

TYPED = f"<{URI}> <{RDF_TYPE}> <{CRM}E22_Human-Made_Object> ."
OLD = {
    TYPED,
    f'<{URI}> <{RDFS_LABEL}> "Old name" .',
    f"<{URI}> <{CRM}P106_is_composed_of> <{NODE}> .",
}
NEW = {TYPED, f'<{URI}> <{RDFS_LABEL}> "New name" .'}


def ix(name: str, value: str) -> str:
    return f"<{URI}> <urn:lae:search:{name}> {value} ."


# -- 7: the modes -------------------------------------------------------------------------------


@pytest.mark.parametrize("with_search", [True, False])
@pytest.mark.parametrize("mode", list(Mode))
def test_modes(mode: Mode, with_search: bool) -> None:
    update = build_index_update(
        mode,
        uri=URI,
        old_lines=OLD,
        new_lines=NEW,
        retract_subjects={URI, NODE},
        with_search=with_search,
    )
    search = {ix("word", '"new"'), ix("word", '"name"'), ix("len", f'"8"^^<{XSD}integer>')}
    search.add(ix("record", f"<{CRM}E22_Human-Made_Object>"))
    expected = {
        Mode.INSERT: IndexUpdate(insert=frozenset(NEW), insert_search=frozenset(search)),
        Mode.DIFF: IndexUpdate(
            delete=frozenset(OLD - NEW),
            insert=frozenset(NEW - OLD),
            delete_search=frozenset({ix("word", '"old"')}),
            insert_search=frozenset({ix("word", '"new"')}),
        ),
        Mode.REPLACE: IndexUpdate(
            retract=frozenset({URI, NODE}),
            retract_search=frozenset({URI}),
            insert=frozenset(NEW),
            insert_search=frozenset(search),
        ),
        Mode.RETRACT: IndexUpdate(retract=frozenset({URI, NODE}), retract_search=frozenset({URI})),
    }[mode]
    if not with_search:
        expected = IndexUpdate(
            retract=expected.retract, delete=expected.delete, insert=expected.insert
        )
    assert update == expected


def test_an_edit_that_changes_no_search_triple_sends_none() -> None:
    note = f'<{URI}> <{CRM}P3_has_note> "A note" .'
    update = build_index_update(
        Mode.DIFF,
        uri=URI,
        old_lines=OLD,
        new_lines=OLD | {note},
        retract_subjects=(),
        with_search=True,
    )
    assert update == IndexUpdate(insert=frozenset({note}))
    assert SEARCH_GRAPH not in render(update)


def test_the_search_triples_of_an_update_come_from_the_canonical_lines() -> None:
    """Their index form has other digits: ``00<n>`` becomes ``<n>`` as a decimal (ADR-0069)."""
    big = QLEVER_INT_MAX + 1
    lines = {
        TYPED,
        f"<{URI}> <{CRM}P1_is_identified_by> <{NODE}> .",
        f'<{NODE}> <{CRM}P190_has_symbolic_content> "00{big}"^^<{XSD}integer> .',
    }
    update = build_index_update(
        Mode.INSERT, uri=URI, old_lines=(), new_lines=lines, retract_subjects=(), with_search=True
    )
    assert any(f'"{big}"^^<{XSD}decimal>' in line for line in update.insert)
    assert update.insert_search == frozenset(search_triples(URI, lines))
    assert ix("word", f'"00{big}"') in update.insert_search


def test_two_integers_with_one_index_form_are_one_triple_in_a_diff() -> None:
    big = QLEVER_INT_MAX + 1
    old = f'<{URI}> <https://x.test/p> "{big}"^^<{XSD}integer> .'
    new = f'<{URI}> <https://x.test/p> "0{big}"^^<{XSD}integer> .'
    update = build_index_update(
        Mode.DIFF, uri=URI, old_lines={old}, new_lines={new}, retract_subjects=(), with_search=False
    )
    assert update == IndexUpdate()


# -- 8: the text --------------------------------------------------------------------------------


def full_update() -> IndexUpdate:
    return IndexUpdate(
        retract=frozenset({URI, NODE}),
        retract_search=frozenset({URI}),
        delete=frozenset({f'<{URIS[1]}> <https://x.test/p> "1" .'}),
        insert=frozenset(NEW),
        delete_search=frozenset({f'<{URIS[1]}> <urn:lae:search:word> "b" .'}),
        insert_search=frozenset({ix("word", '"new"'), ix("word", '"name"')}),
    )


def test_render() -> None:
    new, typed = sorted(NEW)
    assert render(full_update()) == (
        f"DELETE {{ ?s ?p ?o }} WHERE {{ VALUES ?s {{ <{URI}> <{NODE}> }} "
        f"GRAPH <{DEFAULT_GRAPH}> {{ ?s ?p ?o }} }} ;\n"
        f"DELETE {{ GRAPH <{SEARCH_GRAPH}> {{ ?s ?p ?o }} }} WHERE {{ VALUES ?s {{ <{URI}> }} "
        f"GRAPH <{SEARCH_GRAPH}> {{ ?s ?p ?o }} }} ;\n"
        f'DELETE DATA {{\n<{URIS[1]}> <https://x.test/p> "1" .\n'
        f'GRAPH <{SEARCH_GRAPH}> {{\n<{URIS[1]}> <urn:lae:search:word> "b" .\n}}\n}} ;\n'
        f"INSERT DATA {{\n{new}\n{typed}\n"
        f"GRAPH <{SEARCH_GRAPH}> {{\n{ix('word', chr(34) + 'name' + chr(34))}\n"
        f"{ix('word', chr(34) + 'new' + chr(34))}\n}}\n}}"
    )


@pytest.mark.parametrize("fields", [c for n in range(7) for c in combinations(range(6), n)])
def test_any_part_may_be_missing(fields: tuple[int, ...]) -> None:
    names = ("retract", "retract_search", "delete", "insert", "delete_search", "insert_search")
    whole = full_update()
    update = IndexUpdate(**{names[i]: getattr(whole, names[i]) for i in fields})
    text = render(update)
    assert (text == "") == (not fields)
    assert len(operations(text)) <= 4
    if fields:
        parseUpdate(text)


def test_a_whole_batch_is_four_operations() -> None:
    rng = Random(9)
    text = render(combine(random_updates(rng, URIS, 200)))
    assert len(operations(text)) == 4
    parseUpdate(text)


@pytest.mark.parametrize("field", ["retract", "retract_search"])
@pytest.mark.parametrize(
    "subject", ["", "https://x/a> } } ; DROP ALL ; DELETE { <b", "https://x/a b", "https://x/a\nb"]
)
def test_a_hostile_subject_cannot_end_a_block(field: str, subject: str) -> None:
    with pytest.raises(ValueError):
        render(IndexUpdate(**{field: frozenset({subject})}))
    with pytest.raises(ValueError):
        build_index_update(
            Mode.RETRACT,
            uri=URI,
            old_lines=(),
            new_lines=(),
            retract_subjects={subject},
            with_search=True,
        )


@pytest.mark.parametrize("field", ["delete", "insert", "delete_search", "insert_search"])
def test_a_hostile_line_cannot_end_a_block(field: str) -> None:
    for line in (
        f"<{URI}> <https://x.test/p> <https://x.test/o> . }} ; DROP ALL",
        f'<{URI}> <https://x.test/p> "a" . }}\n; CLEAR ALL ; INSERT DATA {{ <a:b> <a:b> "b" .',
        "} ; DROP ALL ; INSERT DATA {",
    ):
        with pytest.raises(ValueError):
            render(IndexUpdate(**{field: frozenset({line})}))
    # In a literal it is only text.
    held = f'<{URI}> <https://x.test/p> "}} }} ; DROP ALL ; \\" . }}" .'
    store = pyoxigraph.Store()
    store.update(localized(render(IndexUpdate(**{field: frozenset({held})}))))
    assert len(store) == (1 if field.startswith("insert") else 0)


def test_the_retraction_leaves_other_graphs_alone() -> None:
    """Without the name of the default graph, QLever matches every graph (contract §2.3)."""
    text = render(IndexUpdate(retract=frozenset({URI})))
    assert f"GRAPH <{DEFAULT_GRAPH}> {{ ?s ?p ?o }}" in text


# -- 9: combine ---------------------------------------------------------------------------------


def every_update(triples: list[str], subjects: list[str], name: str = "") -> list[IndexUpdate]:
    """Every update of one graph over ``triples`` and ``subjects``."""
    found = []
    for retracted in product((False, True), repeat=len(subjects)):
        for what in product(("", "delete", "insert"), repeat=len(triples)):
            pairs = list(zip(triples, what, strict=True))
            fields = {
                f"retract{name}": frozenset(
                    s for s, yes in zip(subjects, retracted, strict=True) if yes
                ),
                f"delete{name}": frozenset(t for t, w in pairs if w == "delete"),
                f"insert{name}": frozenset(t for t, w in pairs if w == "insert"),
            }
            found.append(IndexUpdate(**fields))
    return found


@pytest.mark.parametrize("name", ["", "_search"])
def test_combine_is_exact_for_batches_of_any_length(name: str) -> None:
    """A complete check of a small universe: two subjects, one with two triples, one with one.

    ``combine`` reads its updates one after the other, so a batch is a walk through the combined
    updates. All that can be reached are visited (until there are no new ones), and at each, for
    **every** next update and **every** state of the index: the combined update of the longer
    batch does what the combined one so far and then the next one do. By induction ``combine``
    is exact for every batch over this universe, whatever its length and the index before it.
    """
    triples = [f'<{URI}> <a:p> "1" .', f'<{URI}> <a:p> "2" .', f'<{URIS[1]}> <a:p> "1" .']
    updates = every_update(triples, URIS[:2], name)
    held = [frozenset(c) for n in range(4) for c in combinations(triples, n)]
    states = [State(search=h) if name else State(own=h) for h in held]
    assert (len(updates), len(states)) == (108, 8)
    seen = {combine([])}
    todo = list(seen)
    while todo:
        so_far = todo.pop()
        for update in updates:
            longer = combine([so_far, update])
            for state in states:
                assert effect(state, longer) == effect(effect(state, so_far), update)
            if longer not in seen:
                seen.add(longer)
                todo.append(longer)
    assert len(seen) > 50


@settings(max_examples=200, deadline=None)
@given(rng=st.randoms(use_true_random=False), count=st.integers(1, 6))
def test_a_batch_may_be_combined_in_parts(rng: Random, count: int) -> None:
    """What the induction above rests on: combining goes on from a combined update."""
    updates = random_updates(rng, URIS[:2], count)
    whole = combine(updates)
    assert combine([combine(updates[:-1]), updates[-1]]) == whole
    assert combine([whole]) == whole == combine([whole, IndexUpdate()])
    assert not whole.delete & whole.insert and not whole.delete_search & whole.insert_search


def store_of(state: State) -> pyoxigraph.Store:
    store = pyoxigraph.Store()
    text = "".join(f"{line}\n" for line in state.own)
    text += "".join(f"{line[:-1]}<{SEARCH_GRAPH}> .\n" for line in state.search)
    store.load(input=text.encode(), format=pyoxigraph.RdfFormat.N_QUADS)
    # The records are also described in a graph the worker never writes.
    store.add(pyoxigraph.Quad(pyoxigraph.NamedNode(URI), OTHER_GRAPH, OTHER_GRAPH, OTHER_GRAPH))
    return store


def assert_holds(store: pyoxigraph.Store, state: State) -> None:
    assert triples_of(store) == expected_store(state.own)
    assert search_of(store) == expected_store(state.search)
    others = list(store.quads_for_pattern(None, None, None, OTHER_GRAPH))
    assert len(others) == 1  # untouched


def send(store: pyoxigraph.Store, *texts: str) -> None:
    for text in texts:
        if text:
            store.update(localized(text))


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(rng=st.randoms(use_true_random=False), count=st.integers(1, 8))
def test_any_updates_combined_equal_the_single_ones_from_any_state(rng: Random, count: int) -> None:
    """Updates that no history would give, from a state that no history would leave; and again
    after the combined update stopped part-way, sent whole or, as after a rejection, event by
    event."""
    uris = URIS[: rng.randint(1, 3)]
    updates, state = random_updates(rng, uris, count), random_state(rng, uris)
    expected = effects(state, updates)
    assert effect(state, combine(updates)) == expected
    text = render(combine(updates))
    single, combined, resumed, narrowed = (store_of(state) for _ in range(4))
    send(single, *map(render, updates))
    send(combined, text)
    parts = operations(text)
    part = " ;\n".join(parts[: rng.randint(0, len(parts))])
    send(resumed, part, text)
    send(narrowed, part, *map(render, updates))
    assert_holds(single, expected)
    assert_holds(combined, expected)
    assert_holds(resumed, expected)
    assert_holds(narrowed, expected)
    send(combined, text)  # and twice
    assert_holds(combined, expected)


@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(rng=st.randoms(use_true_random=False), records=st.integers(1, 3), count=st.integers(1, 14))
def test_combined_update_equals_the_single_ones_from_any_state(
    rng: Random, records: int, count: int
) -> None:
    """Histories of several records with drift checks, deletes and dead letters, in any batches,
    replayed onto any later state, after part of a batch, and with batches sent twice."""
    check_on_a_store(case_of(rng, URIS[:records], count))


def check_on_a_store(case: Case) -> None:
    single, combined = store_of(State()), store_of(State())
    for store in (single, combined):
        send(store, *case.before)
    send(single, *case.separate)
    send(combined, *case.combined)
    assert set(single) == set(combined)
    if case.expected is not None:
        assert_holds(combined, case.expected)


def test_the_random_histories_cover_what_they_should() -> None:
    """The generator reaches every mode, dead letters applied in part, and real batches."""
    from tests.sync.combine_support import random_history

    rng = Random(20)
    modes: set[Mode] = set()
    partial = healed = 0
    for _ in range(300):
        history = random_history(rng, URIS, 14)
        modes |= {event.mode for event in history.events}
        partial += any(event.applied for event in history.events)
        healed += history.healed and any(e.applied is not None for e in history.events)
    assert modes == set(Mode) and partial > 100 and healed > 50
    cases = [case_of(rng, URIS, 14) for _ in range(300)]
    assert sum(len(case.combined) < len(case.separate) for case in cases) > 150
    assert sum(case.expected is not None for case in cases) > 150
    assert any(SEARCH_GRAPH in text for case in cases for text in case.combined)


def test_two_lines_of_one_value_are_the_documented_exception() -> None:
    """``"1.0"`` and ``"1.00"`` are one ``xsd:double`` to the index. The record has it at the end;
    the separate updates lose it, the combined one keeps it (contract §2.4)."""
    one, two = (f'<{URI}> <a:p> "{v}"^^<{XSD}double> .' for v in ("1.0", "1.00"))
    updates = [IndexUpdate(insert=frozenset({two})), IndexUpdate(delete=frozenset({one}))]
    single, combined = store_of(State()), store_of(State())
    send(single, *map(render, updates))
    send(combined, render(combine(updates)))
    assert triples_of(single) == set()
    assert triples_of(combined) == expected_store([two])


def test_the_pool_has_no_two_lines_of_one_value() -> None:
    """Else the exception above would hide in the random tests."""
    own, search = universe(URIS)
    assert len(expected_store(own)) == len(own) == sum(len(pool(uri)) for uri in URIS)
    assert len(expected_store(search)) == len(search)
