"""The blue/green rebuild tests' world (Step 2.18, contract §5).

Contract: ``docs/contracts/2.18-qlever-blue-green.md``.

QLever is replaced by ``FakeControl``, an ``IndexControl``: ``build`` loads the export's N-Quads
into a new ``pyoxigraph.Store`` and writes a marker file into the index directory; ``start``,
``stop``, ``serving`` and ``port_in_use`` register and remove that store under its port and
record every call. Clients (``StoreClient``) are 1.11's recording client over the store of
their URL's port at the time of each request (a stopped server answers as unreachable), so blue
and green are two stores. Blue is the legacy index (``LAE_QLEVER_URL``, port ``BLUE_PORT``, an
empty store fed by the worker); the rebuild ports are ``GREEN_PORTS``. Faults are injected per
port (``FakeControl.update_faults``, ``query_faults``).

``world`` gives a ``World``: the database connection, the settings, the control, the publish
stack (``served``, ``network``, ``editor``) and helpers: ``sync`` runs the worker to quiescence
on the active index (following swaps), ``rebuild`` requests and runs one, ``phase`` helpers run
one phase at a time, and ``assert_exact`` is the oracle of §5: the store holds exactly, per
record, the stored lines of its latest revision (or the export's lines) and, if its search version
is current, exactly the search triples of those lines in the search graph, and nothing of a
deleted, merged or never-published record. The export runs in a thread (``EXPORT_WORKERS = 1``,
no process pool), ``rebuild.pause`` records and returns at once, and ``rebuild.utcnow`` is the
world's clock (``world.clock.advance``).
"""

from __future__ import annotations

import concurrent.futures
import dataclasses
import gzip
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import pyoxigraph
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.bootstrap import export as export_module
from lae.rdf.search_form import SEARCH_GRAPH, VERSION_LINE
from lae.settings import Settings
from lae.sync import rebuild
from lae.sync.active import ActiveIndex, legacy_index, read_active
from lae.sync.qlever_client import QLeverError
from lae.sync.rebuild import RebuildPhase, RebuildState
from lae.sync.worker import Target, TargetChanged, _behind, catch_up, process_batch, resolve_target
from tests.publish.conftest import Caller
from tests.sync.conftest import (
    TOKEN,
    Network,
    RecordingClient,
    Served,
    expected_search,
    expected_store,
    localized,
    person,
    publish_content,
    publish_new,
    revision_lines,
    rows_of,
    search_of,
    solutions,
)

BLUE_PORT = 7100
GREEN_PORTS = (7101, 7102)
BLUE_URL = f"http://localhost:{BLUE_PORT}"

QueryFault = Callable[[str], QLeverError | None]
UpdateFault = Callable[[str], Awaitable[None] | None]


def unreachable(port: int) -> QLeverError:
    return QLeverError(f"QLever at http://localhost:{port} failed", body="ConnectError()")


class FakeControl:
    """``IndexControl`` over ``pyoxigraph`` stores (module docstring)."""

    def __init__(self) -> None:
        self.stores: dict[int, pyoxigraph.Store] = {}
        self.names: dict[int, str] = {}
        self.built: dict[str, pyoxigraph.Store] = {}
        self.calls: list[tuple[Any, ...]] = []
        self.occupied: set[int] = set()
        """Ports something else answers on (``port_in_use``; never stopped)."""
        self.build_error: Exception | None = None
        self.start_error: Exception | None = None
        self.update_faults: dict[int, UpdateFault] = {}
        self.query_faults: dict[int, QueryFault] = {}
        self.stop_requested_after_build = False

    def serve(self, port: int, name: str, store: pyoxigraph.Store) -> None:
        """A server some other way started (blue)."""
        self.stores[port] = store
        self.names[port] = name

    def build(
        self,
        export: Path,
        index_dir: Path,
        name: str,
        *,
        should_stop: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        self.calls.append(("build", str(export), str(index_dir), name))
        if self.build_error is not None:
            raise self.build_error
        store = pyoxigraph.Store()
        data = gzip.decompress(export.read_bytes())
        if data:
            store.load(input=data, format=pyoxigraph.RdfFormat.N_QUADS)
        index_dir.mkdir(parents=True, exist_ok=False)
        (index_dir / f"{name}.marker").write_text(name, encoding="utf-8")
        self.built[str(index_dir)] = store
        return {"index_seconds": 0.0, "triples_distinct": len(store), "index_bytes": 1}

    def start(self, index_dir: Path, name: str, port: int) -> None:
        self.calls.append(("start", str(index_dir), name, port))
        if self.start_error is not None:
            raise self.start_error
        store = self.built.get(str(index_dir))
        if store is None:
            store = self.built[str(index_dir)] = pyoxigraph.Store()
        self.serve(port, name, store)

    def stop(self, name: str, port: int) -> None:
        self.calls.append(("stop", name, port))
        if self.names.get(port) == name:
            del self.names[port]
            del self.stores[port]

    def serving(self, name: str, port: int) -> bool:
        self.calls.append(("serving", name, port))
        return self.names.get(port) == name

    def port_in_use(self, port: int) -> bool:
        return port in self.names or port in self.occupied

    def stops(self) -> list[tuple[Any, ...]]:
        return [call for call in self.calls if call[0] == "stop"]

    def starts(self) -> list[tuple[Any, ...]]:
        return [call for call in self.calls if call[0] == "start"]


class StoreClient(RecordingClient):
    """A client of the server on ``port`` of ``control`` (looked up at each request)."""

    def __init__(self, control: FakeControl, port: int) -> None:
        super().__init__(pyoxigraph.Store())
        self.control = control
        self.port = port
        self.base_url = self.update_url = f"http://localhost:{port}"
        self.queries: list[str] = []

    def _store(self) -> pyoxigraph.Store:
        store = self.control.stores.get(self.port)
        if store is None:
            raise unreachable(self.port)
        return store

    def apply(self, sparql: str) -> None:
        self._store().update(localized(sparql))

    async def update(self, sparql: str) -> None:
        fault = self.control.update_faults.get(self.port)
        self.sent.append(sparql)
        self._store()
        if fault is not None:
            outcome = fault(sparql)
            if outcome is not None:
                await outcome
        self.apply(sparql)
        self.acknowledged.append(sparql)

    def _solutions(self, sparql: str) -> Any:
        self.queries.append(sparql)
        fault = self.control.query_faults.get(self.port)
        if fault is not None:
            error = fault(sparql)
            if error is not None:
                raise error
        return solutions(self._store(), sparql)

    async def query(self, sparql: str) -> list[dict[str, Any]]:
        return rows_of(self._solutions(sparql))

    async def query_cells(self, sparql: str) -> list[dict[str, str | None]]:
        found = self._solutions(sparql)
        names = [variable.value for variable in found.variables]
        rows: list[dict[str, str | None]] = []
        for solution in found:
            row: dict[str, str | None] = {}
            for name in names:
                term = solution[name]
                if term is None:
                    row[name] = None
                elif isinstance(term, pyoxigraph.Literal):
                    suffix = (
                        f"@{term.language}"
                        if term.language
                        else f"^^<{term.datatype.value}>"
                        if term.datatype is not None
                        else ""
                    )
                    row[name] = f'"{term.value}"{suffix}'
                else:
                    row[name] = str(term)
            rows.append(row)
        return rows


class Clock:
    """``rebuild.utcnow`` in the tests: real time plus ``offset``."""

    def __init__(self) -> None:
        self.offset = timedelta()

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset

    def advance(self, seconds: float) -> None:
        self.offset += timedelta(seconds=seconds)


class _ThreadPool(concurrent.futures.ThreadPoolExecutor):
    def __init__(
        self, workers: int, mp_context: Any = None, initializer: Any = None, initargs: Any = ()
    ) -> None:
        # The initializer (os.nice) is for a process of its own, never for the test process.
        super().__init__(workers)


@dataclasses.dataclass
class World:
    conn: asyncpg.Connection
    settings: Settings
    control: FakeControl
    engine: AsyncEngine
    app: Served
    net: Network
    who: Caller
    clock: Clock
    pauses: list[float]
    blue: pyoxigraph.Store
    audit_mark: int = 0
    """``admin_audit_log`` ids at or below this were written before the test."""
    clients: dict[int, StoreClient] = dataclasses.field(default_factory=dict)

    async def audits(self, action: str) -> list[asyncpg.Record]:
        """The ``admin_audit_log`` entries of ``action`` written during the test, in order."""
        return await self.conn.fetch(
            "SELECT actor_id, action, target, before, after FROM admin_audit_log "
            "WHERE id > $1 AND action = $2 ORDER BY id",
            self.audit_mark,
            action,
        )

    # -- clients and targets ---------------------------------------------------------------

    def make(self, index: ActiveIndex) -> StoreClient:
        """The client of ``index`` (one per port, so a test sees every request it got)."""
        assert index.port is not None
        client = self.clients.get(index.port)
        if client is None:
            client = self.clients[index.port] = StoreClient(self.control, index.port)
        return client

    def client(self, port: int) -> StoreClient:
        return self.make(dataclasses.replace(legacy_index(self.settings), port=port))

    async def active(self) -> ActiveIndex:
        return await read_active(self.conn, self.settings)

    async def target(self, previous: Target | None = None) -> Target:
        return await resolve_target(self.conn, self.settings, previous, make=self.make)

    def store(self, port: int) -> pyoxigraph.Store:
        return self.control.stores[port]

    async def active_store(self) -> pyoxigraph.Store:
        index = await self.active()
        assert index.port is not None
        return self.control.stores[index.port]

    # -- the worker --------------------------------------------------------------------------

    async def sync(self, *, max_batches: int = 1000) -> None:
        """The worker on the active index until the queue is empty (follows a swap)."""
        target = await self.target()
        for _ in range(max_batches):
            if await _behind(self.conn):
                try:
                    await catch_up(self.conn, target)
                except TargetChanged:
                    target = await self.target(target)
                    continue
            result = await process_batch(self.conn, target)
            if result.outcome == "target_changed":
                target = await self.target(target)
                continue
            if result.outcome == "empty":
                return
            assert result.outcome in ("done", "rejected", "stale_watermark"), result
        raise AssertionError("the worker did not reach quiescence")

    # -- publishing ----------------------------------------------------------------------------

    async def publish(self, name: str) -> tuple[UUID, str]:
        return await publish_new(self.app, self.who, person(name))

    async def edit(self, record_id: UUID, name: str) -> int:
        from tests.sync.conftest import current_data

        data = await current_data(self.engine, record_id)
        data["identified_by"][0]["content"] = name
        data["_label"] = name
        return await publish_content(self.app, self.net, self.who, record_id, data)

    # -- rebuilds ------------------------------------------------------------------------------

    async def request(self, trigger: str = "manual") -> RebuildState:
        return await rebuild.request_rebuild(
            self.conn,
            trigger=trigger,
            actor=None,
            reason="test",  # type: ignore[arg-type]
        )

    async def run(self, **kwargs: Any) -> RebuildState:
        return await rebuild.run_rebuild(
            self.settings, self.control, make_client=self.make, **kwargs
        )

    async def rebuild(self) -> RebuildState:
        await self.request()
        return await self.run()

    async def state(self) -> RebuildState:
        stored = await rebuild.read_state(self.conn)
        assert stored is not None
        return stored

    async def to_phase(self, phase: RebuildPhase) -> RebuildState:
        """Request a rebuild and run its phases one at a time until ``phase`` (not past it)."""
        state = await self.request()
        while state.phase != phase:
            state = await self.step(state)
        return state

    async def step(self, state: RebuildState) -> RebuildState:
        """Run the phase ``state`` is in (``replaying``: one replay pass)."""
        if state.phase == RebuildPhase.REQUESTED:
            return await rebuild._leave_requested(self.conn, self.settings, state)
        if state.phase == RebuildPhase.EXPORTING:
            return await rebuild._export(self.conn, self.settings, state)
        if state.phase == RebuildPhase.BUILDING:
            return await rebuild._build(
                self.conn, self.settings, self.control, state, lambda: False
            )
        if state.phase == RebuildPhase.STARTING:
            await rebuild._start(self.control, state)
            return await rebuild._commit_phase(self.conn, state, phase=RebuildPhase.REPLAYING)
        if state.phase == RebuildPhase.REPLAYING:
            return await rebuild.replay_into_green(self.conn, self.green(state), state)
        raise AssertionError(f"no step from {state.phase}")

    def green(self, state: RebuildState) -> StoreClient:
        return self.make(rebuild.green_index(state, self.settings))

    async def retire_previous(self) -> None:
        """Stop the previous index as the job does once its grace is over."""
        self.clock.advance(rebuild.PREVIOUS_GRACE_S + 1)
        await rebuild.stop_previous(self.conn, self.control, now=self.clock())

    def green_store(self, state: RebuildState) -> pyoxigraph.Store:
        """The store green serves (started)."""
        assert state.port is not None
        return self.control.stores[state.port]

    async def swap(self, state: RebuildState) -> ActiveIndex:
        horizon = await rebuild.settled_outbox_horizon(self.conn)
        return await rebuild.swap(self.conn, self.settings, state, rollback_horizon=horizon)

    # -- the oracle ----------------------------------------------------------------------------

    async def latest_lines(self, record_id: UUID) -> frozenset[str]:
        version = await self.conn.fetchval("SELECT version FROM records WHERE id = $1", record_id)
        return await revision_lines(self.conn, record_id, version)

    async def assert_exact(
        self,
        store: pyoxigraph.Store,
        records: Iterable[UUID],
        *,
        absent: Iterable[str] = (),
        lines: dict[UUID, Iterable[str]] | None = None,
    ) -> None:
        """The oracle of §5 for ``records`` (and nothing of the ``absent`` URIs)."""
        for record_id in records:
            row = await self.conn.fetchrow(
                "SELECT uri, status::text AS status, version FROM records WHERE id = $1",
                record_id,
            )
            assert row is not None
            found = record_triples(store, row["uri"])
            in_search = {t for t in search_of(store) if t.subject.value == row["uri"]}
            if row["status"] != "active" or row["version"] == 0:
                assert found == set(), (row["uri"], row["status"])
                assert in_search == set(), (row["uri"], row["status"])
                continue
            wanted = (lines or {}).get(record_id)
            if wanted is None:
                wanted = await self.latest_lines(record_id)
            expected = expected_store(wanted)
            assert found == expected, (row["uri"], found ^ expected)
            if not is_current(store):
                assert search_of(store) == set()  # built by older code: the worker adds none
                continue
            wanted_search = expected_search(row["uri"], wanted)
            assert in_search == wanted_search, (row["uri"], in_search ^ wanted_search)
        for uri in absent:
            assert record_triples(store, uri) == set(), uri
            assert not [t for t in search_of(store) if t.subject.value == uri], uri


def is_current(store: pyoxigraph.Store) -> bool:
    """Whether ``store`` says it has search triples of the running code's version."""
    return bool(solutions(store, f"ASK {{ GRAPH <{SEARCH_GRAPH}> {{ {VERSION_LINE} }} }}"))


def outdated(store: pyoxigraph.Store) -> None:
    """Make the empty ``store`` one that older code filled: it has a triple, and no version."""
    own = pyoxigraph.NamedNode("https://older.test/record")
    store.add(pyoxigraph.Quad(own, own, own))


def record_triples(store: pyoxigraph.Store, uri: str) -> set[pyoxigraph.Triple]:
    """The default-graph triples whose subject is ``uri`` or under ``<uri>/node/``."""
    node = f"{uri}/node/"
    return {
        quad.triple
        for quad in store.quads_for_pattern(None, None, None, pyoxigraph.DefaultGraph())
        if isinstance(quad.subject, pyoxigraph.NamedNode)
        and (quad.subject.value == uri or quad.subject.value.startswith(node))
    }


def world_settings(db_url: str, data: Path) -> Settings:
    return Settings(
        database_url=db_url,
        qlever_url=BLUE_URL,
        qlever_access_token=SecretStr(TOKEN),
        qlever_data_dir=data,
        qlever_rebuild_ports=GREEN_PORTS,
        qlever_rebuild_host="localhost",
    )


@pytest.fixture
async def world(
    db_url: str,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    queue: None,
    served: Served,
    network: Network,
    editor: Caller,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[World]:
    """The world of the module docstring (blue legacy, empty, on ``BLUE_PORT``)."""
    monkeypatch.setattr(rebuild, "EXPORT_WORKERS", 1)
    monkeypatch.setattr(export_module, "ProcessPoolExecutor", _ThreadPool)
    clock = Clock()
    monkeypatch.setattr(rebuild, "utcnow", clock)
    pauses: list[float] = []

    async def no_pause(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr(rebuild, "pause", no_pause)
    audit_mark = int(await conn.fetchval("SELECT coalesce(max(id), 0) FROM admin_audit_log"))
    control = FakeControl()
    blue = pyoxigraph.Store()
    control.serve(BLUE_PORT, "owners-blue", blue)
    data = tmp_path / "qlever"
    data.mkdir()
    yield World(
        conn=conn,
        settings=world_settings(db_url, data),
        control=control,
        engine=db_engine,
        app=served,
        net=network,
        who=editor,
        clock=clock,
        pauses=pauses,
        blue=blue,
        audit_mark=audit_mark,
    )
