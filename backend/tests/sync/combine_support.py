"""Random updates and random histories for the tests of ``combine`` (contract 2.20d §2.4, test 9).

Everything is drawn from a ``random.Random``, so the same histories run in CI (``hypothesis``
gives the ``Random``; ``pyoxigraph`` holds the index) and against a real QLever (a seeded one).

- ``State`` is the plain model of an index: a set of lines per graph; ``effect`` is what the
  contract says an ``IndexUpdate`` does to it, written without looking at SPARQL.
- ``random_updates`` draws updates that need not come from any history.
- ``History`` is a queue of events of several records as the worker translates them (first
  publishes, edits, edits that change nothing, drift checks, deletes, publishes after a delete),
  some of them dead letters that applied only their first operations.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from random import Random

from lae.rdf.canonical import XSD
from lae.sync.events import (
    UPDATE_SEPARATOR,
    IndexUpdate,
    Mode,
    build_index_update,
    combine,
    render,
    subjects_of,
)

CRM = "http://www.cidoc-crm.org/cidoc-crm/"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"


@dataclass(frozen=True)
class State:
    """The lines an index holds, by graph."""

    own: frozenset[str] = frozenset()
    search: frozenset[str] = frozenset()


def effect(state: State, update: IndexUpdate) -> State:
    """``state`` after ``update``: retract, then delete, then insert, each graph by itself."""

    def after(
        lines: frozenset[str],
        retract: frozenset[str],
        delete: frozenset[str],
        insert: frozenset[str],
    ) -> frozenset[str]:
        left = {line for line in lines if not subjects_of([line]) <= retract}
        return frozenset((left - delete) | insert)

    return State(
        after(state.own, update.retract, update.delete, update.insert),
        after(state.search, update.retract_search, update.delete_search, update.insert_search),
    )


def effects(state: State, updates: Iterable[IndexUpdate]) -> State:
    for update in updates:
        state = effect(state, update)
    return state


# -- records ------------------------------------------------------------------------------------


def pool(uri: str) -> list[str]:
    """The lines a version of the record ``uri`` may have: with and without search triples, on
    the record, on nodes of its own, and with values QLever keeps in different ways."""
    nodes = [f"{uri}/node/{k}" for k in range(2)]
    lines = [
        f"<{uri}> <{RDF_TYPE}> <{CRM}E22_Human-Made_Object> .",
        f"<{uri}> <{RDF_TYPE}> <{CRM}E73_Information_Object> .",
        f'<{uri}> <{RDFS_LABEL}> "Night Watch" .',
        f'<{uri}> <{RDFS_LABEL}> "Watch Caf\u00e9"@fr .',
        f"<{uri}> <{CRM}P1_is_identified_by> <{nodes[0]}> .",
        f"<{uri}> <{CRM}P1_is_identified_by> <{nodes[1]}> .",
        f"<{uri}> <{CRM}P2_has_type> <https://x.test/painting> .",
        f"<{uri}> <{CRM}P4_has_time-span> <{nodes[0]}> .",
        f'<{nodes[0]}> <{CRM}P82a_begin_of_the_begin> "1640-01-01T00:00:00Z"^^<{XSD}dateTime> .',
        f'<{nodes[0]}> <{CRM}P82a_begin_of_the_begin> "1642-01-01T00:00:00Z"^^<{XSD}dateTime> .',
    ]
    for node in nodes:
        lines += [
            f"<{node}> <{RDF_TYPE}> <{CRM}E33_E41_Linguistic_Appellation> .",
            f'<{node}> <{CRM}P190_has_symbolic_content> "night 7" .',
            f'<{node}> <{CRM}P190_has_symbolic_content> "7"^^<{XSD}integer> .',
            f'<{node}> <{CRM}P90_has_value> "2.5E0"^^<{XSD}double> .',
            f'<{node}> <{CRM}P90_has_value> "9223372036854775808"^^<{XSD}integer> .',
        ]
    return lines


def random_version(rng: Random, uri: str, near: frozenset[str] = frozenset()) -> frozenset[str]:
    """Some lines of ``uri``: any, or ``near`` with a few of them changed."""
    lines = pool(uri)
    if near and rng.random() < 0.7:
        changed = set(rng.sample(lines, rng.randint(1, 3)))
        found = near ^ changed
        if found:
            return frozenset(found)
    return frozenset(rng.sample(lines, rng.randint(1, len(lines))))


def loaded(uri: str, lines: Iterable[str]) -> IndexUpdate:
    return build_index_update(
        Mode.INSERT,
        uri=uri,
        old_lines=(),
        new_lines=frozenset(lines),
        retract_subjects=(),
        with_search=True,
    )


def state_of(uris: Sequence[str], versions: Iterable[frozenset[str]]) -> State:
    """What an export of the records at these versions holds (index form)."""
    return effects(
        State(),
        (loaded(uri, lines) for uri, lines in zip(uris, versions, strict=True) if lines),
    )


# -- updates from nowhere -----------------------------------------------------------------------


def _some(rng: Random, items: Sequence[str]) -> frozenset[str]:
    """No item, a few, or many: each a third of the time, so that lines meet often."""
    share = rng.choice((0.0, 0.2, 0.6))
    return frozenset(item for item in items if rng.random() < share)


def random_state(rng: Random, uris: Sequence[str]) -> State:
    own, search = universe(uris)
    return State(_some(rng, own), _some(rng, search))


def universe(uris: Sequence[str]) -> tuple[list[str], list[str]]:
    """Every line of the records in the default graph and in the search graph."""
    full = [loaded(uri, pool(uri)) for uri in uris]
    return (
        sorted(line for update in full for line in update.insert),
        sorted(line for update in full for line in update.insert_search),
    )


def random_updates(rng: Random, uris: Sequence[str], count: int) -> list[IndexUpdate]:
    """``count`` updates that need not make sense: any retraction, deletion and insertion of the
    records' lines. As in every update, no line is both deleted and inserted."""
    own, search = universe(uris)
    subjects = sorted(subjects_of(own))
    found = []
    for _ in range(count):
        insert, insert_search = _some(rng, own), _some(rng, search)
        found.append(
            IndexUpdate(
                retract=_some(rng, subjects),
                retract_search=_some(rng, uris),
                delete=_some(rng, own) - insert,
                insert=insert,
                delete_search=_some(rng, search) - insert_search,
                insert_search=insert_search,
            )
        )
    return found


# -- histories ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class QueuedEvent:
    """One event of the queue: what its update does, and what is in the database after it."""

    update: IndexUpdate
    mode: Mode
    after: tuple[frozenset[str], ...]
    """The lines of each record's current version once this event's revision is committed."""
    applied: int | None = None
    """``None`` for an event that is applied; for a dead letter, how many of its operations were."""


@dataclass(frozen=True)
class History:
    uris: tuple[str, ...]
    events: tuple[QueuedEvent, ...]
    healed: bool
    """No record's last event is a dead letter: at the end the index must equal an export."""

    @property
    def expected(self) -> State:
        return state_of(self.uris, self.events[-1].after)


def random_history(rng: Random, uris: Sequence[str], count: int) -> History:
    """A queue of ``count`` events, translated by the worker's rules (contract 1.11 §3): the first
    publish inserts, an edit is a diff, a drift check, an event after a dead letter or after an
    empty version replaces, and a delete retracts."""
    versions: list[list[frozenset[str]]] = [[frozenset()] for _ in uris]
    floors: list[int | None] = [None] * len(uris)
    deleted = [False] * len(uris)
    events: list[QueuedEvent] = []
    for _ in range(count):
        r = rng.randrange(len(uris))
        history, uri = versions[r], uris[r]
        at = len(history) - 1  # from_version; 0: none
        old = history[-1]
        dice = rng.random()
        if at == 0:
            mode, new = Mode.INSERT, random_version(rng, uri)
        elif dice < 0.12 and not deleted[r]:
            mode, new = Mode.RETRACT, frozenset[str]()
        else:
            new = old if old and dice < 0.2 else random_version(rng, uri, old)
            drift = dice > 0.85
            mode = Mode.REPLACE if drift or not old or floors[r] is not None else Mode.DIFF
        low = at if floors[r] is None else min(at, floors[r] or 0)
        # The stored JSON-LD of a deleted version still names the subjects of the one before.
        subjects = {uri}.union(*(subjects_of(lines) for lines in history[max(low - 1, 0) : at + 1]))
        update = build_index_update(
            mode,
            uri=uri,
            old_lines=old,
            new_lines=new,
            retract_subjects=subjects if mode in (Mode.REPLACE, Mode.RETRACT) else (),
            with_search=True,
        )
        history.append(new)
        deleted[r] = mode == Mode.RETRACT
        applied: int | None = None
        if rng.random() < 0.15:  # a dead letter
            own_floor = at or at + 1
            floors[r] = own_floor if floors[r] is None else min(floors[r] or 0, own_floor)
            applied = rng.randint(0, len(operations_of(render(update))))
        else:
            floors[r] = None
        events.append(QueuedEvent(update, mode, tuple(v[-1] for v in versions), applied))
    return History(tuple(uris), tuple(events), healed=all(floor is None for floor in floors))


def operations_of(text: str) -> list[str]:
    return text.split(UPDATE_SEPARATOR) if text else []


def random_batches(rng: Random, updates: Sequence[IndexUpdate]) -> list[list[IndexUpdate]]:
    """``updates`` split at any places into consecutive batches."""
    batches: list[list[IndexUpdate]] = []
    rest = list(updates)
    while rest:
        size = rng.randint(1, len(rest))
        batches.append(rest[:size])
        rest = rest[size:]
    return batches


def texts_up_to(history: History, end: int) -> list[str]:
    """What an index was sent for the events before ``end``, one by one, dead letters in part."""
    texts = []
    for event in history.events[:end]:
        text = render(event.update)
        if event.applied is not None:
            text = UPDATE_SEPARATOR.join(operations_of(text)[: event.applied])
        texts.append(text)
    return [text for text in texts if text]


@dataclass(frozen=True)
class Case:
    """One comparison: from the index as ``before`` left it, sending ``separate`` (one update per
    event) and sending ``combined`` (one per batch) must give the same index."""

    uris: tuple[str, ...]
    before: tuple[str, ...]
    separate: tuple[str, ...]
    combined: tuple[str, ...]
    expected: State | None
    """What the index must hold at the end, where the history says it."""


def case_of(rng: Random, uris: Sequence[str], count: int) -> Case:
    """A random history, sent again from a random event on, to an index that already holds a
    random later state of it, or a part of the batch that is sent next, or a batch twice."""
    history = random_history(rng, uris, count)
    start = rng.randint(0, count)  # the first event that is sent (again)
    held = rng.randint(start, count)  # the index already holds the events before this one
    updates = [event.update for event in history.events[start:] if event.applied is None]
    batches = random_batches(rng, updates)
    combined = [render(combine(batch)) for batch in batches]
    before = texts_up_to(history, held)
    if combined and rng.random() < 0.5:  # a batch that stopped part-way, then sent again
        operations = operations_of(combined[0])
        before.append(UPDATE_SEPARATOR.join(operations[: rng.randint(0, len(operations))]))
    sent = []
    for text in combined:
        sent += [text] * (2 if rng.random() < 0.2 else 1)
    return Case(
        history.uris,
        tuple(text for text in before if text),
        tuple(text for text in map(render, updates) if text),
        tuple(text for text in sent if text),
        history.expected if history.healed else None,
    )
