"""When the worker writes search triples (contract 2.20d §2.4, tests 10 and 11; ADR-0074)."""

from __future__ import annotations

from collections.abc import Callable

import pyoxigraph
import pytest

from lae.rdf.search_form import SEARCH_GRAPH, SEARCH_NS, SEARCH_VERSION
from lae.sync import worker
from lae.sync.qlever_client import QLeverError
from lae.sync.search_graph import (
    ANY_TRIPLE_QUERY,
    VERSION_QUERY,
    VERSION_UPDATE,
    SearchVersions,
    read_search_version,
    writes_search,
)
from lae.sync.worker import PROBE_UPDATE, catch_up, process_batch, replay
from tests.sync.conftest import (
    RecordingClient,
    all_events,
    batch_text,
    current_store,
    expected_of,
    held_by,
    pending_events,
    reject_containing,
    rename,
    search_of,
    set_watermark,
    snapshot_tables,
    target_of,
    triples_of,
)
from tests.sync.test_batch import World, five_events, slept, world  # noqa: F401  (fixtures)

pytestmark = pytest.mark.usefixtures("queue")

SEARCH = pyoxigraph.NamedNode(SEARCH_GRAPH)
OLDER = pyoxigraph.NamedNode("https://older.test/record")


def store_with(
    *, version: str | None = None, record: bool = False, sidecar: bool = False
) -> pyoxigraph.Store:
    store = pyoxigraph.Store()
    if version is not None:
        subject = pyoxigraph.NamedNode("urn:lae:search")
        predicate = pyoxigraph.NamedNode(f"{SEARCH_NS}version")
        store.add(pyoxigraph.Quad(subject, predicate, pyoxigraph.Literal(version), SEARCH))
    if record:
        store.add(pyoxigraph.Quad(OLDER, OLDER, OLDER))
    if sidecar:
        graph = pyoxigraph.NamedNode("urn:graph:sidecar:aat")
        store.add(pyoxigraph.Quad(OLDER, OLDER, OLDER, graph))
    return store


def version_of(store: pyoxigraph.Store) -> list[str]:
    predicate = pyoxigraph.NamedNode(f"{SEARCH_NS}version")
    return [q.object.value for q in store.quads_for_pattern(None, predicate, None, SEARCH)]


async def test_an_index_with_two_versions_has_neither() -> None:
    """Two versions, which this code never writes, are not the current one: the worker writes no
    search triples into such an index, and search does not answer from it."""
    store = store_with(version=SEARCH_VERSION)
    for quad in store_with(version="0.9"):
        store.add(quad)
    client = RecordingClient(store)
    assert await read_search_version(client) == f"0.9, {SEARCH_VERSION}"
    assert not await writes_search(client)
    assert not await SearchVersions().is_current(client, 1)
    assert client.sent == []


@pytest.mark.parametrize(
    ("make", "written", "version_sent"),
    [
        (lambda: store_with(version=SEARCH_VERSION), True, False),
        (lambda: store_with(version=SEARCH_VERSION, record=True), True, False),
        (lambda: store_with(record=True), False, False),
        (lambda: store_with(), True, True),
        (lambda: store_with(sidecar=True), True, True),
        (lambda: store_with(version="0.9"), False, False),
        (lambda: store_with(version="0.9", record=True), False, False),
    ],
    ids=[
        "current",
        "current with records",
        "absent with records",
        "absent and empty",
        "absent and empty but for a sidecar",
        "another",
        "another with records",
    ],
)
async def test_worker_writes_search_triples_only_when_the_version_is_current(
    world: World,  # noqa: F811
    make: Callable[[], pyoxigraph.Store],
    written: bool,
    version_sent: bool,
) -> None:
    records, ids = await five_events(world)
    events = await pending_events(world.conn)
    client = RecordingClient(make())
    before = version_of(client.store)

    result = await process_batch(world.conn, target_of(client))

    assert (result.outcome, result.done) == ("done", tuple(ids))
    assert result.updates_sent == 1  # the version is not an event's update
    text = client.sent[-1]
    if written:
        assert text == await batch_text(world.conn, events)
    else:
        assert SEARCH_GRAPH not in text
    assert client.sent == [*([VERSION_UPDATE] if version_sent else []), text]
    assert version_of(client.store) == ([SEARCH_VERSION] if version_sent else before)
    expected = await expected_of(world.conn, dict.fromkeys(records))
    own = {t for t in triples_of(client.store) if t.subject != OLDER}
    assert own == {t for t in expected if not t.predicate.value.startswith(SEARCH_NS)}
    assert search_of(client.store) == (expected - own if written else set())

    # The next batch asks again and does the same.
    client.sent.clear()
    await world.edit(records[0], rename("Alpha again"))
    assert (await process_batch(world.conn, target_of(client))).outcome == "done"
    assert (SEARCH_GRAPH in client.sent[0]) == written and len(client.sent) == 1


async def test_an_index_that_becomes_current_between_two_batches_is_asked_again(
    world: World,  # noqa: F811
) -> None:
    """The answer is not kept: after a swap to another index at the same URL it would be wrong."""
    asked: list[str] = []

    class Asked(RecordingClient):
        async def query(self, sparql: str) -> list[dict[str, object]]:
            asked.append(sparql)
            return await super().query(sparql)

    client = Asked(store_with(record=True))
    await world.new("One")
    await process_batch(world.conn, target_of(client))
    assert asked == [VERSION_QUERY, ANY_TRIPLE_QUERY]
    client.store = current_store()
    record = await world.new("Two")
    await process_batch(world.conn, target_of(client))
    assert asked == [VERSION_QUERY, ANY_TRIPLE_QUERY, VERSION_QUERY]
    assert held_by(client.store) == await expected_of(world.conn, {record: None})


@pytest.mark.parametrize("status", [None, 400, 404, 503])
@pytest.mark.parametrize("which", [VERSION_QUERY, ANY_TRIPLE_QUERY], ids=["version", "empty"])
async def test_an_unanswered_question_costs_nothing(
    world: World,  # noqa: F811
    status: int | None,
    which: str,
) -> None:
    """Whatever the status, no event is at fault: nothing is sent, recorded or counted."""

    class Silent(RecordingClient):
        async def query(self, sparql: str) -> list[dict[str, object]]:
            if sparql == which:
                raise QLeverError("QLever refused", status=status, body="no answer")
            return await super().query(sparql)

    records, _ = await five_events(world)
    before = await snapshot_tables(world.conn)
    client = Silent(store_with())

    result = await process_batch(world.conn, target_of(client))

    assert result.outcome == "unavailable" and result.refusal is None
    assert (result.done, result.failed_event, result.updates_sent) == ((), None, 0)
    assert client.sent == []
    assert await snapshot_tables(world.conn) == before
    # Answered again, everything is applied.
    client.query = super(Silent, client).query  # type: ignore[method-assign]
    assert (await process_batch(world.conn, target_of(client))).outcome == "done"
    assert held_by(client.store) == await expected_of(world.conn, dict.fromkeys(records))


@pytest.mark.parametrize(("status", "refused"), [(400, True), (404, True), (503, False)])
async def test_an_index_that_refuses_its_version_refuses_updates(
    world: World,  # noqa: F811
    status: int,
    refused: bool,
) -> None:
    await five_events(world)
    before = await snapshot_tables(world.conn)
    client = RecordingClient(store_with())

    async def refuse(c: RecordingClient, sparql: str) -> None:
        raise QLeverError("QLever refused", status=status, body="no updates")

    client.behaviour = refuse
    result = await process_batch(world.conn, target_of(client))

    assert result.outcome == "unavailable" and client.sent == [VERSION_UPDATE]
    assert (result.refusal is not None) == refused
    assert await snapshot_tables(world.conn) == before


# -- 11: a rejected batch ------------------------------------------------------------------------


@pytest.mark.parametrize("current", [True, False], ids=["current index", "older index"])
async def test_a_rejected_batch_goes_event_by_event(
    world: World,  # noqa: F811
    current: bool,
) -> None:
    """Issues #150 and #171 as before, for both graphs: the rejected event alone becomes a dead
    letter and the next publish of its record replaces everything in both graphs."""
    first = await world.new("Alpha")
    bad = await world.new("Beta")
    client = RecordingClient(current_store() if current else store_with(record=True))
    assert (await process_batch(world.conn, target_of(client))).outcome == "done"
    await world.edit(bad, rename("Poison beta"))
    await world.edit(first, rename("Alpha two"))
    last = await world.new("Gamma")
    poison, *others = [event.id for event in await pending_events(world.conn)]
    client.behaviour = reject_containing("Poison")
    client.sent.clear()

    for attempt in range(1, worker.MAX_ATTEMPTS + 1):
        result = await process_batch(world.conn, target_of(client))
        assert (result.outcome, result.failed_event) == ("rejected", poison)
        assert result.dead_lettered == (attempt == worker.MAX_ATTEMPTS)
    assert client.sent.count(PROBE_UPDATE) == worker.MAX_ATTEMPTS
    assert all((SEARCH_GRAPH in s) == current for s in client.sent if s != PROBE_UPDATE)
    assert (await process_batch(world.conn, target_of(client))).outcome == "done"
    status = {row["id"]: row["status"] for row in await all_events(world.conn)}
    assert status[poison] == "failed" and {status[i] for i in others} == {"done"}

    async def expected(versions: dict[object, int | None]) -> set[pyoxigraph.Triple]:
        found = await expected_of(world.conn, versions)  # type: ignore[arg-type]
        if current:
            return found
        return {t for t in found if not t.predicate.value.startswith(SEARCH_NS)}

    def held() -> set[pyoxigraph.Triple]:
        return {t for t in held_by(client.store) if t.subject != OLDER}

    assert held() == await expected({first: None, last: None, bad: 1})

    client.sent.clear()
    await world.edit(bad, rename("Beta healed"))
    assert (await process_batch(world.conn, target_of(client))).outcome == "done"
    (healed,) = client.sent
    assert healed.startswith("DELETE { ?s ?p ?o } WHERE")
    assert healed.count("} WHERE {") == (2 if current else 1)  # each graph by name
    assert held() == await expected({first: None, last: None, bad: None})


async def test_catch_up_and_replay_write_what_the_index_can_hold(
    world: World,  # noqa: F811
) -> None:
    """The other two ways events reach an index follow the same rule."""
    records, ids = await five_events(world)
    assert (await process_batch(world.conn, target_of(RecordingClient()))).outcome == "done"
    everything = await expected_of(world.conn, dict.fromkeys(records))
    for current in (True, False):
        for way in ("catch up", "replay"):
            client = RecordingClient(current_store() if current else store_with(record=True))
            await set_watermark(world.conn, ids[0] - 1)
            if way == "catch up":
                assert await catch_up(world.conn, target_of(client)) == len(ids)
            else:
                assert await replay(world.conn, client, after_id=ids[0] - 1) == ids[-1]
            found = {t for t in held_by(client.store) if t.subject != OLDER}
            assert bool(search_of(client.store)) == current
            assert found == {
                t for t in everything if current or not t.predicate.value.startswith(SEARCH_NS)
            }, (current, way)
