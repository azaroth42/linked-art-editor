"""Fixtures and helpers for the delete and referrer tests (Step 2.5, contract 2.5 §5).

The stack is the publish tests' (``served``, ``network``: the real ``api`` and an in-process
real ``crdt-ws`` on the test database). **The index in CI** is ``IndexClient``: a
``RecordingClient`` (``tests.sync.conftest``) whose ``update`` applies to a ``pyoxigraph.Store``
and whose ``query`` answers from it, with the store's default graph standing for QLever's
``ql:default-graph``. Records get into it the way they get into QLever: the worker's
``process_batch`` (``sync``). ``curated`` is the application with ``get_qlever`` answering that
client (or ``None``, or a real QLever client, as a test sets ``curated.qlever``).

``fresh_index`` empties the outbox and removes every ``sync_state`` key the check reads, and
puts every ``sync_state`` row back afterwards (as ``tests.sync.conftest.queue``); each
pytest-xdist worker has a database of its own and runs its tests one at a time. Modules
elsewhere use these fixtures by importing ``curated_fixture``, ``index_fixture`` and
``fresh_index_fixture`` (each registered under the name without ``_fixture``).

``backend`` parametrizes the tests marked **(QLever)** in the contract: ``store`` always, and
``qlever``, a real QLever 0.6 on ``LAE_TEST_QLEVER_PORT``, only when that is set (locally; never
in CI). Its server is built empty and fed by the same worker.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pyoxigraph
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.api.curation import get_qlever
from lae.bootstrap.common import (
    BOOTSTRAP_LOADED_AT,
    BOOTSTRAP_REWRITE_SINCE,
    QLEVER_INDEX_WATERMARK,
    QLEVER_INDEX_WATERMARK_TIME,
    asyncpg_dsn,
)
from lae.bootstrap.index import build_index, stop_command
from lae.curation.referrers import Referrers, find_referrers
from lae.db.locks import lock_records
from lae.rdf import canonical_ntriples
from lae.settings import Settings
from lae.sync.active import ACTIVE_KEY, PREVIOUS_KEY, REBUILD_KEY
from lae.sync.qlever_client import QLeverClient
from lae.sync.worker import process_batch
from lae.vocab.usage import DEFAULT_GRAPH
from tests.sync.conftest import (  # noqa: F401  (fixtures)
    RecordingClient,
    Served,
    clients_of,
    editor,
    network,
    served,
    target_of,
    unavailable,
)
from tests.sync.test_qlever_integration import Server, _missing

WAITING_FOR_A_LOCK = text(
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
)

QueryHook = Callable[["IndexClient", str], Awaitable[None]]


def _value(term: Any) -> Any:
    """A pyoxigraph term as ``QLeverClient.query`` gives a cell (``parse_value``)."""
    if term is None:
        return None
    if isinstance(term, pyoxigraph.Literal):
        datatype = term.datatype.value if term.datatype is not None else ""
        if datatype.endswith(("#integer", "#int", "#long")):
            return int(term.value)
        return term.value
    return term.value


class IndexClient(RecordingClient):
    """QLever stand-in: updates apply to ``store``; queries answer from it.

    ``GRAPH ql:default-graph`` is the store's default graph; named graphs (sidecars) are its
    named graphs. ``before_query`` runs before each query is answered (a test overtakes the
    check there); ``failing`` makes every query raise ``QLeverError``.
    """

    def __init__(self, store: pyoxigraph.Store | None = None) -> None:
        super().__init__(store)
        self.queries: list[str] = []
        self.before_query: QueryHook | None = None
        self.failing = False
        self.answering: pyoxigraph.Store | None = None
        """When set, queries are answered from this store instead of ``store``."""

    async def query(self, sparql: str) -> list[dict[str, Any]]:
        self.queries.append(sparql)
        if self.before_query is not None:
            await self.before_query(self, sparql)
        if self.failing:
            raise unavailable()
        return self.answer(sparql)

    def answer(self, sparql: str) -> list[dict[str, Any]]:
        """Answer ``sparql`` from the store as it is now."""
        local = sparql.replace(f"GRAPH <{DEFAULT_GRAPH}>", "")
        store = self.store if self.answering is None else self.answering
        solutions = store.query(local)
        assert isinstance(solutions, pyoxigraph.QuerySolutions)
        names = [variable.value for variable in solutions.variables]
        return [{name: _value(solution[name]) for name in names} for solution in solutions]


@dataclass
class Curated:
    """The application, whose ``get_qlever`` answers ``qlever`` (settable by a test)."""

    served: Served
    qlever: QLeverClient | None

    @property
    def client(self) -> httpx.AsyncClient:
        return self.served.client

    @property
    def app(self) -> Any:
        return self.served.app


@pytest.fixture(name="index")
def index_fixture() -> IndexClient:
    return IndexClient()


@pytest.fixture(name="fresh_index")
async def fresh_index_fixture(db_url: str) -> AsyncIterator[None]:
    """An empty outbox and no ``sync_state`` key the check reads; every row is put back after.

    What ``tests.sync.conftest.queue`` does, plus the keys of the check's guard.
    """
    connection = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        saved = await connection.fetch("SELECT key, value::text AS value FROM sync_state")
        await connection.execute("DELETE FROM outbox_events")
        await connection.execute(
            "DELETE FROM sync_state WHERE key = ANY($1::text[])",
            [
                BOOTSTRAP_LOADED_AT,
                BOOTSTRAP_REWRITE_SINCE,
                QLEVER_INDEX_WATERMARK,
                QLEVER_INDEX_WATERMARK_TIME,
                ACTIVE_KEY,
                PREVIOUS_KEY,
                REBUILD_KEY,
            ],
        )
        yield
        async with connection.transaction():
            await connection.execute("DELETE FROM sync_state")
            await connection.executemany(
                "INSERT INTO sync_state (key, value) VALUES ($1, $2::jsonb)",
                [(row["key"], row["value"]) for row in saved],
            )
    finally:
        await connection.close()


@pytest.fixture(name="curated")
async def curated_fixture(
    served: Served,  # noqa: F811
    index: IndexClient,
    fresh_index: None,
) -> AsyncIterator[Curated]:
    """The application with its QLever replaced (``Curated.qlever``, the store client first)."""
    holder = Curated(served, index)
    served.app.dependency_overrides[get_qlever] = lambda: clients_of(holder.qlever)
    try:
        yield holder
    finally:
        served.app.dependency_overrides.pop(get_qlever, None)


@pytest.fixture(name="conn")
async def conn_fixture(db_url: str) -> AsyncIterator[asyncpg.Connection]:
    """An ``asyncpg`` connection to the test database (the worker's kind of connection)."""
    connection = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        yield connection
    finally:
        await connection.close()


StartQLever = Callable[[], Awaitable[Server]]


@pytest.fixture(name="qlever_server")
def qlever_server_fixture(db_url: str, tmp_path: Path) -> Iterator[StartQLever]:
    """``await start()``: an empty QLever 0.6 index served on ``LAE_TEST_QLEVER_PORT``.

    Skips without QLever or the port (``LAE_REQUIRE_QLEVER=1``: fails). Stops exactly the server
    it started (``stop_command(name, port)``), never a bare ``qlever stop``.
    """
    if shutil.which("qlever") is None or shutil.which("qlever-index") is None:
        _missing("QLever (qlever-control and qlever-index) is not installed")
    port = qlever_port()
    if port is None:
        _missing("LAE_TEST_QLEVER_PORT is not set (use your slot's QLever port)")
    assert port is not None
    name = f"lae_curation_test_{port}"
    started: list[Path] = []

    async def start() -> Server:
        work = tmp_path / f"qlever{len(started)}"
        work.mkdir()
        nt = work / "input.nt"
        nt.write_bytes(canonical_ntriples(()))
        token = secrets.token_hex(16)
        settings = Settings(database_url=db_url, qlever_access_token=SecretStr(token))
        started.append(work)
        await asyncio.to_thread(
            build_index,
            nt,
            settings=settings,
            index_dir=work / "index",
            name=name,
            port=port,
            watermark=0,
            ready_timeout_s=60,
        )
        return Server(port, token)

    try:
        yield start
    finally:
        for work in started:
            subprocess.run(
                stop_command(name, port), cwd=work / "index", capture_output=True, check=False
            )


@pytest.fixture(name="backend", params=["store", "qlever"])
def backend_fixture(request: pytest.FixtureRequest) -> StartQLever | None:
    """The tests marked (QLever) run on the store client and, locally, on a real QLever."""
    if request.param == "store":
        return None
    start: StartQLever = request.getfixturevalue("qlever_server")
    return start


@pytest.fixture(name="audits")
def audits_fixture(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every ``write_admin_audit`` call of ``lae.curation.delete``, in order (it still runs)."""
    from lae.curation import delete as delete_module

    calls: list[dict[str, Any]] = []
    original = delete_module.write_admin_audit

    async def record(session: AsyncSession, **kwargs: Any) -> None:
        calls.append(kwargs)
        await original(session, **kwargs)

    monkeypatch.setattr(delete_module, "write_admin_audit", record)
    return calls


async def sync(connection: asyncpg.Connection, client: QLeverClient) -> list[int]:
    """Run the worker's batches until the outbox is empty; return the ids marked done."""
    done: list[int] = []
    while True:
        result = await process_batch(connection, target_of(client))
        if result.outcome == "empty":
            return done
        assert result.outcome == "done", result
        done.extend(result.done)


async def check(engine: AsyncEngine, record_id: UUID, client: QLeverClient | None) -> Referrers:
    """``find_referrers`` in a transaction that holds the record ``FOR UPDATE`` (rolled back)."""
    async with AsyncSession(engine) as session, session.begin():
        records, _ = await lock_records(session, update={record_id})
        return await find_referrers(session, records[record_id], clients_of(client))


async def lock_waiters(engine: AsyncEngine) -> int:
    """Backends of the test database waiting for a lock."""
    async with AsyncSession(engine) as session:
        return int(await session.scalar(WAITING_FOR_A_LOCK) or 0)


def waiting(engine: AsyncEngine, count: int = 1) -> Callable[[], Awaitable[bool]]:
    async def check_waiting() -> bool:
        return await lock_waiters(engine) >= count

    return check_waiting


async def delete(
    app: Curated | Served, headers: dict[str, str], record_id: UUID, draft_epoch: Any = None
) -> httpx.Response:
    """``DELETE /api/records/{id}`` (with ``?draft_epoch=`` when given)."""
    params = {} if draft_epoch is None else {"draft_epoch": draft_epoch}
    return await app.client.delete(f"/api/records/{record_id}", params=params, headers=headers)


def outcome(response: httpx.Response) -> tuple[int, str | None]:
    body = response.json()
    return response.status_code, body.get("code") if isinstance(body, dict) else None


def qlever_port() -> int | None:
    raw = os.environ.get("LAE_TEST_QLEVER_PORT")
    return int(raw) if raw else None
