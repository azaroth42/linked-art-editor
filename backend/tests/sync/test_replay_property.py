"""Idempotent replay (contract §3 item 17; tests 28-29): no database, a ``pyoxigraph`` store.

For one record with versions ``v0 = ∅, v1, …`` and QLever holding ``v_c`` (or a state between
``v_c`` and ``v_{c+1}`` left by an update that stopped part-way), applying the updates of
events ``a … b`` in order, with ``a − 1 ≤ c ≤ b``, leaves exactly ``v_b``. The updates are built
by the worker's own pure functions (``build_index_update``, ``render``, ``subjects_of``,
``owned_subjects``), for both graphs (contract 2.20d §2.4), in every mode where it is legal: the
first event ``INSERT``, a later one ``DIFF`` or ``REPLACE``, a final one ``RETRACT``.

Test 54 (contract §7, issue #150) checks the same around dead letters: an event after a run of
``failed`` events, replaced over the wider range, ends at its own version whatever the failed
events left behind.
"""

from __future__ import annotations

import copy
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pyoxigraph
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from lae.curation.merge import rewrite_referrer
from lae.curation.merge_document import merge_documents
from lae.curation.resolve import MergeEnd, resolve_merged_references
from lae.db.models import RecordStatus
from lae.ids import node_iri
from lae.labels.refs import reference_ids
from lae.projection import canonical_json
from lae.rdf import expand_to_ntriples, owned_subjects
from lae.sync.events import Mode, build_index_update, render, subjects_of
from lae.vocab.equivalents import NOTHING_KNOWN
from tests.sync.conftest import (
    copy_store,
    expected_search,
    expected_store,
    held_by,
    loaded_text,
    localized,
    operations,
)

URI = "https://data.test/id/01900000-0000-7000-8000-000000000001"
NODES = [f"{URI}/node/01900000-0000-7000-8000-00000000010{k}" for k in range(3)]
PREDICATES = ["https://x.test/p", "https://x.test/q"]
XSD = "http://www.w3.org/2001/XMLSchema#"
OBJECTS = [
    '"a"',
    '"b"@en',
    f'"2.5E0"^^<{XSD}double>',
    f'"7"^^<{XSD}integer>',
    "<https://x.test/o>",
    f"<{NODES[0]}>",
]
CRM = "http://www.cidoc-crm.org/cidoc-crm/"
LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
SEARCHED = [  # what search triples come from
    f"<{URI}> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{CRM}E22_Human-Made_Object> .",
    f"<{URI}> <{CRM}P2_has_type> <https://x.test/o> .",
    f'<{URI}> <{LABEL}> "The Night Watch" .',
    f'<{URI}> <{LABEL}> "Night" .',
    f"<{URI}> <{CRM}P1_is_identified_by> <{NODES[0]}> .",
    f'<{NODES[0]}> <{CRM}P190_has_symbolic_content> "Watch 7" .',
]
LINES = [f"<{s}> <{p}> {o} ." for s in (URI, *NODES) for p in PREDICATES for o in OBJECTS]


def text_of(
    mode: Mode, uri: str, old: Collection[str], new: Collection[str], retract: Collection[str] = ()
) -> str:
    """The update of one event of ``uri``, as SPARQL."""
    return render(
        build_index_update(
            mode, uri=uri, old_lines=old, new_lines=new, retract_subjects=retract, with_search=True
        )
    )


def apply(store: pyoxigraph.Store, *texts: str) -> None:
    for text in texts:
        if text:
            store.update(localized(text))


def held(uri: str, lines: Collection[str]) -> set[pyoxigraph.Triple]:
    """What the index holds of ``uri`` at ``lines``, in both graphs."""
    return expected_store(lines) | expected_search(uri, lines)


@dataclass(frozen=True)
class Step:
    """One event: the record goes from ``old`` to ``new`` in ``mode``."""

    mode: Mode
    old: frozenset[str]
    new: frozenset[str]
    retract: frozenset[str]

    def update(self) -> str:
        return text_of(self.mode, URI, self.old, self.new, self.retract)


def chain(versions: list[frozenset[str]], replace: list[bool], retract: bool) -> list[Step]:
    """The events of a record whose versions are ``versions`` (``v1 …``)."""
    steps: list[Step] = []
    previous: frozenset[str] = frozenset()
    for index, version in enumerate(versions):
        if index == 0:
            mode = Mode.INSERT
        else:
            mode = Mode.REPLACE if replace[index] else Mode.DIFF
        owned = subjects_of(previous) | {URI}
        steps.append(Step(mode, previous, version, frozenset(owned)))
        previous = version
    if retract:
        steps.append(
            Step(Mode.RETRACT, previous, frozenset(), frozenset(subjects_of(previous) | {URI}))
        )
    return steps


versions_strategy = st.lists(
    st.builds(
        frozenset.union,
        st.frozensets(st.sampled_from(LINES), max_size=12),
        st.frozensets(st.sampled_from(SEARCHED)),
    ),
    min_size=1,
    max_size=6,
)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    versions=versions_strategy,
    replace=st.lists(st.booleans(), min_size=6, max_size=6),
    retract=st.booleans(),
    data=st.data(),
)
def test_replaying_any_range_from_any_state_inside_it_ends_at_the_last_version(
    versions: list[frozenset[str]], replace: list[bool], retract: bool, data: st.DataObject
) -> None:
    steps = chain(versions, replace, retract)
    states = [frozenset[str](), *(step.new for step in steps)]  # states[i] = v_i
    count = len(steps)
    b = data.draw(st.integers(1, count), label="b")
    a = data.draw(st.integers(1, b), label="a")
    c = data.draw(st.integers(a - 1, b), label="c")
    store = pyoxigraph.Store()
    if states[c]:
        apply(store, loaded_text(URI, states[c]))
    if c < b:  # QLever may hold part of event c + 1: it stopped part-way
        ops = operations(steps[c].update())
        cut = data.draw(st.integers(0, len(ops)), label="cut")
        apply(store, " ;\n".join(ops[:cut]))

    for step in steps[a - 1 : b]:
        apply(store, step.update())

    assert held_by(store) == held(URI, states[b])


# -- two records --------------------------------------------------------------------------------

SHARED = [f"https://shared.test/node/{k}" for k in range(3)]
"""Foreign ids both records give their embedded nodes: each gets its own derived node IRI."""
RECORDS = [
    "https://data.test/id/01900000-0000-7000-8000-00000000000a",
    "https://data.test/id/01900000-0000-7000-8000-00000000000b",
]


def document(uri: str, label: str, statements: dict[int, str], names: list[int]) -> dict[str, Any]:
    """A record whose statements carry shared foreign ids and whose names are internal nodes."""
    return {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": uri,
        "type": "HumanMadeObject",
        "_label": label,
        "identified_by": [
            {
                "id": f"{uri}/node/01900000-0000-7000-8000-0000000002{k:02d}",
                "type": "Name",
                "content": f"Name {k}",
            }
            for k in names
        ],
        "referred_to_by": [
            {"id": SHARED[k], "type": "LinguisticObject", "content": content}
            for k, content in sorted(statements.items())
        ],
    }


version_strategy = st.tuples(
    st.sampled_from(["One", "Two"]),
    st.dictionaries(st.integers(0, 2), st.sampled_from(["x", "y"]), max_size=3),
    st.lists(st.integers(0, 2), unique=True, max_size=3),
)


@dataclass(frozen=True)
class Event:
    record: str
    update: str


def record_events(
    uri: str, specs: list[Any], replace: list[bool], retract: bool
) -> tuple[list[Event], frozenset[str]]:
    """The updates of one record's events and the lines of its last version."""
    events: list[Event] = []
    old_doc: dict[str, Any] | None = None
    old: frozenset[str] = frozenset()
    for index, (label, statements, names) in enumerate(specs):
        doc = document(uri, label, statements, names)
        new = frozenset(expand_to_ntriples(doc, 1, record_uri=uri))
        if old_doc is None:
            mode, subjects = Mode.INSERT, set[str]()
        else:
            mode = Mode.REPLACE if replace[index] else Mode.DIFF
            subjects = owned_subjects(old_doc, uri) | subjects_of(old)
        events.append(Event(uri, text_of(mode, uri, old, new, subjects)))
        old_doc, old = doc, new
    if retract and old_doc is not None:
        subjects = owned_subjects(old_doc, uri) | subjects_of(old)
        events.append(Event(uri, text_of(Mode.RETRACT, uri, old, frozenset(), subjects)))
        old = frozenset()
    return events, old


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    first=st.lists(version_strategy, min_size=1, max_size=4),
    second=st.lists(version_strategy, min_size=1, max_size=4),
    replace=st.lists(st.booleans(), min_size=4, max_size=4),
    retract=st.tuples(st.booleans(), st.booleans()),
    order=st.lists(st.booleans(), min_size=10, max_size=10),
)
def test_two_records_never_touch_each_others_triples(
    first: list[Any],
    second: list[Any],
    replace: list[bool],
    retract: tuple[bool, bool],
    order: list[bool],
) -> None:
    events_a, last_a = record_events(RECORDS[0], first, replace, retract[0])
    events_b, last_b = record_events(RECORDS[1], second, replace[::-1], retract[1])
    interleaved: list[Event] = []
    for take_b in order:  # an arbitrary interleaving that keeps each record's order
        source = events_b if (take_b and events_b) or not events_a else events_a
        if source:
            interleaved.append(source.pop(0))
    interleaved += events_a + events_b
    store = pyoxigraph.Store()

    for event in interleaved:
        apply(store, event.update)

    assert held_by(store) == held(RECORDS[0], last_a) | held(RECORDS[1], last_b)
    a_subjects = subjects_of(last_a)
    assert all(s.startswith(RECORDS[0]) for s in a_subjects)


# -- dead letters (contract §7, test 54) --------------------------------------------------------


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    versions=versions_strategy,
    replace=st.lists(st.booleans(), min_size=6, max_size=6),
    retract=st.booleans(),
    data=st.data(),
)
def test_replaying_around_dead_letters_ends_at_the_last_applied_version(
    versions: list[frozenset[str]], replace: list[bool], retract: bool, data: st.DataObject
) -> None:
    """Marking any event ``failed`` is safe for the events after it (contract §7.1, items 4, 5).

    Event ``i`` takes the record from version ``i - 1`` to version ``i`` (``v0 = ∅``; with
    ``retract`` a last event deletes the record). From the state ``v_{a-1}``, events ``a … b`` are
    applied in order, except a random subset marked failed: such an event applies nothing, or a
    random prefix of its update's operations. An event after a run of failed events is a
    ``REPLACE`` (or ``RETRACT``) whose retraction range starts at the lowest
    ``coalesce(from_version, to_version)`` of the run, as ``lae.sync.events`` translates it; any
    other event keeps a random legal mode. After every applied event the store is exactly that
    event's ``to_version``.
    """
    states = [frozenset[str](), *versions]
    if retract:
        states.append(frozenset())
    count = len(states) - 1
    b = data.draw(st.integers(1, count), label="b")
    a = data.draw(st.integers(1, b), label="a")
    failed = data.draw(st.sets(st.integers(a, b)), label="failed")
    store = pyoxigraph.Store()
    if states[a - 1]:
        apply(store, loaded_text(URI, states[a - 1]))
    floor: int | None = None  # the lowest coalesce(from_version, to_version) of the failed run

    for i in range(a, b + 1):
        from_version = i - 1 if i > 1 else None
        deletes = retract and i == count
        unhealed = floor is not None and from_version is not None
        if deletes:
            mode = Mode.RETRACT
        elif from_version is None:
            mode = Mode.INSERT
        elif unhealed:
            mode = Mode.REPLACE
        else:
            mode = Mode.REPLACE if replace[i - 1] else Mode.DIFF
        subjects: set[str] = set()
        if mode in (Mode.REPLACE, Mode.RETRACT):
            assert from_version is not None
            low = min(from_version, floor) if floor is not None else from_version
            subjects = {URI}.union(*(subjects_of(states[v]) for v in range(low, from_version + 1)))
        update = text_of(mode, URI, states[i - 1], states[i], subjects)
        if i in failed:
            ops = operations(update)
            cut = data.draw(st.integers(0, len(ops)), label=f"cut {i}")
            apply(store, " ;\n".join(ops[:cut]))
            own = from_version if from_version is not None else i
            floor = own if floor is None else min(floor, own)
            continue
        apply(store, update)
        floor = None
        assert held_by(store) == held(URI, states[i]), i


# -- a history that ends in a delete (contract 2.5 §3.6 item 35, test 34) -----------------------


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    specs=st.lists(version_strategy, min_size=1, max_size=4),
    replace=st.lists(st.booleans(), min_size=4, max_size=4),
    dead_letter=st.booleans(),
    data=st.data(),
)
def test_a_history_ending_in_a_delete_replays_to_nothing(
    specs: list[Any], replace: list[bool], dead_letter: bool, data: st.DataObject
) -> None:
    """Versions ``1 … N`` published, then a delete (``N → N + 1``). The delete revision stores the
    JSON-LD of ``N`` and no triples; its event is a ``RETRACT`` over the owned subjects of the
    revisions ``lo … N`` (``lo`` lowered by a run of dead letters directly before it, as
    ``lae.sync.events`` translates it). From every applied prefix ``p`` (QLever holding ``v_p``),
    replaying the events after it, the dead letters among them applying nothing or part of their
    update, leaves nothing of the record: no subject that is the record or under its
    ``/node/``, whichever derived node IRIs its versions had."""
    uri = RECORDS[0]
    docs = [document(uri, label, statements, names) for label, statements, names in specs]
    lines = [frozenset[str]()]
    lines += [frozenset(expand_to_ntriples(doc, 1, record_uri=uri)) for doc in docs]
    count = len(docs)  # versions 1 … N; event i (1 … N) publishes version i; event N + 1 deletes
    failed: set[int] = set()
    if dead_letter:  # a run of dead letters directly before the delete
        failed = set(range(data.draw(st.integers(1, count), label="run starts"), count + 1))

    def subjects(low: int, high: int) -> set[str]:
        found: set[str] = set()
        for version in range(max(low, 1), high + 1):
            found |= owned_subjects(docs[version - 1], uri) | subjects_of(lines[version])
        return found

    for prefix in range(0, count + 1):
        store = pyoxigraph.Store()
        if lines[prefix]:
            apply(store, loaded_text(uri, lines[prefix]))
        floor: int | None = None
        for i in range(prefix + 1, count + 1):
            from_version = i - 1 if i > 1 else None
            retract: set[str] = set()
            if from_version is None:
                mode = Mode.INSERT
            elif floor is not None:
                mode, retract = Mode.REPLACE, subjects(min(floor, from_version), from_version)
            elif replace[i - 1]:
                mode, retract = Mode.REPLACE, subjects(from_version, from_version)
            else:
                mode = Mode.DIFF
            update = text_of(mode, uri, lines[i - 1], lines[i], retract)
            if i in failed:
                ops = operations(update)
                cut = data.draw(st.integers(0, len(ops)), label=f"cut {prefix}/{i}")
                apply(store, " ;\n".join(ops[:cut]))
                own = from_version if from_version is not None else i
                floor = own if floor is None else min(floor, own)
                continue
            apply(store, update)
            floor = None
        low = count if floor is None else min(floor, count)
        delete = text_of(Mode.RETRACT, uri, lines[count], frozenset(), subjects(low, count))
        apply(store, delete)

        left = {
            quad.subject.value
            for quad in store
            if quad.subject.value == uri or quad.subject.value.startswith(f"{uri}/node/")
        }
        assert left == set(), (prefix, sorted(left))


# -- histories with merges and unmerges (contract 2.6 §3.7 item 50, test 33) --------------------

GRAPH_RECORDS = [
    f"https://data.test/id/01900000-0000-7000-8000-0000000003{k:02d}" for k in range(6)
]


def graph_document(uri: str, label: str, cites: list[str]) -> dict[str, Any]:
    """A record with one internal name node and references to other records."""
    data: dict[str, Any] = {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": uri,
        "type": "HumanMadeObject",
        "_label": label,
        "identified_by": [{"id": node_iri(uri), "type": "Name", "content": label}],
    }
    if cites:
        data["part_of"] = [{"id": other, "type": "HumanMadeObject"} for other in cites]
    return data


@dataclass
class Version:
    jsonld: dict[str, Any]
    lines: frozenset[str]


@dataclass
class Model:
    """What the merge service writes, record by record, with the events it emits."""

    versions: dict[str, list[Version | None]]
    status: dict[str, str]
    merged_into: dict[str, str | None]
    events: list[tuple[str, str, int | None, int]]
    batches: list[dict[str, Any]]

    def data(self, uri: str) -> dict[str, Any]:
        last = self.versions[uri][-1]
        assert last is not None
        return last.jsonld

    def version(self, uri: str) -> int:
        return len(self.versions[uri]) - 1

    def write(
        self, uri: str, jsonld: dict[str, Any], *, kind: str = "publish", empty: bool = False
    ) -> None:
        previous = self.version(uri)
        lines = frozenset() if empty else frozenset(expand_to_ntriples(jsonld, 1, record_uri=uri))
        self.versions[uri].append(Version(jsonld, lines))
        self.events.append((uri, kind, previous or None, previous + 1))

    def ends(self, uris: Collection[str], active: Collection[str] = ()) -> dict[str, MergeEnd]:
        found: dict[str, MergeEnd] = {}
        for uri in uris:
            if uri not in self.status or self.status[uri] != "merged" or uri in active:
                continue
            at, hops = uri, 0
            while self.status[at] == "merged" and at not in active and hops < 32:
                nxt = self.merged_into[at]
                assert nxt is not None
                at, hops = nxt, hops + 1
            found[uri] = MergeEnd(UUID(at.rsplit("/", 1)[1]), at, RecordStatus.ACTIVE)
        return found

    def resolve(
        self, uri: str, jsonld: dict[str, Any], active: Collection[str] = ()
    ) -> dict[str, Any]:
        own = UUID(uri.rsplit("/", 1)[1])
        return resolve_merged_references(
            jsonld, self.ends(reference_ids(jsonld), active), own
        ).document

    def publish(self, uri: str, label: str) -> None:
        if self.status[uri] != "active":
            return
        data = copy.deepcopy(self.data(uri))
        data["_label"] = label
        data["identified_by"][0]["content"] = label
        self.write(uri, self.resolve(uri, data))

    def merge(self, a: str, b: str) -> None:
        if a == b or self.status[a] != "active" or self.status[b] != "active":
            return
        referrers = sorted(
            r
            for r in self.versions
            if r not in (a, b) and self.status[r] == "active" and a in reference_ids(self.data(r))
        )
        batch: dict[str, Any] = {
            "a": a,
            "b": b,
            "source_record": self.data(a),
            "target_before": self.data(b),
            "referrers": [],
            "reverted": False,
        }
        for r in referrers:
            new, _ = rewrite_referrer(self.data(r), {a}, b)
            batch["referrers"].append((r, self.version(r), self.version(r) + 1))
            self.write(r, new)
        merged = merge_documents(
            self.data(a),
            self.data(b),
            None,
            source_uri=a,
            target_uri=b,
            source_aliases=[],
            source_label=self.data(a).get("_label"),
            label_language="en",
            mint=lambda: node_iri(b),
            known=NOTHING_KNOWN,
        ).data
        self.write(b, merged)
        batch["b_after"] = self.version(b)
        self.write(a, self.data(a), kind="delete", empty=True)
        batch["a_after"] = self.version(a)
        self.status[a], self.merged_into[a] = "merged", b
        self.batches.append(batch)

    def unmerge(self) -> None:
        open_batches = [batch for batch in self.batches if not batch["reverted"]]
        if not open_batches:
            return
        batch = open_batches[-1]  # last in, first out
        a, b = batch["a"], batch["b"]
        if not (
            self.status[a] == "merged"
            and self.merged_into[a] == b
            and self.version(a) == batch["a_after"]
            and self.status[b] == "active"
        ):
            return
        for r, before, after in batch["referrers"]:
            stored_after = self.versions[r][after]
            assert stored_after is not None
            if self.status[r] != "active" or canonical_json(self.data(r)) != canonical_json(
                self.resolve(r, stored_after.jsonld)
            ):
                continue  # left pointing at B
            stored_before = self.versions[r][before]
            assert stored_before is not None
            self.write(r, self.resolve(r, stored_before.jsonld, {a}))
        self.write(b, self.resolve(b, batch["target_before"], {a}))
        self.write(a, self.resolve(a, batch["source_record"], {a}))
        self.status[a], self.merged_into[a] = "active", None
        batch["reverted"] = True

    def update(self, index: int) -> str:
        """The update the worker builds for event ``index`` (no dead letters, no drift)."""
        uri, kind, from_version, to_version = self.events[index]
        new_version = self.versions[uri][to_version]
        assert new_version is not None
        if from_version is None:
            return loaded_text(uri, new_version.lines)
        old_version = self.versions[uri][from_version]
        assert old_version is not None
        retract = owned_subjects(old_version.jsonld, uri) | subjects_of(old_version.lines)
        if kind == "delete":
            mode, new_lines = Mode.RETRACT, frozenset[str]()
        elif not old_version.lines:  # from a merge_source version: its stored triples are empty
            mode, new_lines = Mode.REPLACE, new_version.lines
        else:
            mode, new_lines = Mode.DIFF, new_version.lines
        return text_of(mode, uri, old_version.lines, new_lines, retract)

    def held(self) -> set[pyoxigraph.Triple]:
        """What an export of every active record's current version holds."""
        found: set[pyoxigraph.Triple] = set()
        for uri in self.versions:
            last = self.versions[uri][-1]
            if self.status[uri] == "active" and last is not None:
                found |= held(uri, last.lines)
        return found


operation_strategy = st.one_of(
    st.tuples(st.just("publish"), st.integers(0, 5), st.sampled_from(["One", "Two", "Three"])),
    st.tuples(st.just("merge"), st.integers(0, 5), st.integers(0, 5)),
    st.tuples(st.just("unmerge"), st.just(0), st.just(0)),
)


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    size=st.integers(3, 6),
    cites=st.lists(st.lists(st.integers(0, 5), max_size=3, unique=True), min_size=6, max_size=6),
    operations_=st.lists(operation_strategy, min_size=1, max_size=8),
    data=st.data(),
)
def test_histories_with_merges_replay(
    size: int, cites: list[list[int]], operations_: list[Any], data: st.DataObject
) -> None:
    """Random publishes, merges and unmerges over a small graph of records: replayed from every
    applied prefix, from the state at that prefix or from the final state, the index ends with
    exactly the stored triples of every active record's current version (the export)."""
    uris = GRAPH_RECORDS[:size]
    model = Model(
        {u: [None] for u in uris}, {u: "active" for u in uris}, {u: None for u in uris}, [], []
    )
    for index, uri in enumerate(uris):
        targets = [uris[k] for k in cites[index] if k < size and uris[k] != uri]
        model.write(uri, graph_document(uri, f"R{index}", targets))
    for name, first, second in operations_:
        if name == "publish" and first < size:
            model.publish(uris[first], second)
        elif name == "merge" and first < size and second < size:
            model.merge(uris[first], uris[second])
        elif name == "unmerge":
            model.unmerge()
    updates = [model.update(index) for index in range(len(model.events))]
    expected = model.held()

    final = pyoxigraph.Store()
    apply(final, *updates)
    assert held_by(final) == expected

    prefix = data.draw(st.integers(0, len(updates)), label="prefix")
    fresh = pyoxigraph.Store()
    apply(fresh, *updates[:prefix])
    for store in (fresh, copy_store(final)):
        apply(store, *updates[prefix:])
        assert held_by(store) == expected, prefix
