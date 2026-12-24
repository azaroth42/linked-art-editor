"""Blue/green rebuilds against a real QLever 0.6.0 (Step 2.18, contract §5 tests 59-61).

Marked ``integration``; **run locally only, never in CI** (owner decision 2026-11-23). Blue is
built with ``lae.bootstrap.index.build_index`` on ``LAE_TEST_QLEVER_PORT``; the rebuild's green
goes to ``LAE_TEST_QLEVER_GREEN_PORT`` (``LAE_QLEVER_REBUILD_PORTS`` = the two). Index
directories live under ``LAE_TEST_QLEVER_DIR`` (default: the test's temporary directory), one
``lae-test-<random>`` directory per test.

Safety (the owner's servers): the fixture **fails** (never skips) when either port is 7010 or
7020, names its own index ``lae-test-<random>``, and stops servers only with
``stop_command(name, port)`` (``qlever stop --name <name> --cmdline-regex '^\\S*qlever-server -i
<name> .*-p <port> '``) for the names it or the rebuild recorded; never a bare ``qlever stop``.
Without ``qlever``, ``qlever-index``, ``qlever-server`` or either port variable the tests skip;
with ``LAE_REQUIRE_QLEVER=1`` they fail instead.

Run (slot ports): ``LAE_REQUIRE_QLEVER=1 LAE_TEST_QLEVER_PORT=<slot>
LAE_TEST_QLEVER_GREEN_PORT=<slot + 100> uv run --locked pytest -m integration tests/sync -q -rs``.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from lae.app import get_app_settings
from lae.bootstrap.common import QLEVER_INDEX_WATERMARK
from lae.bootstrap.export import export_nt
from lae.bootstrap.index import build_index, stop_command
from lae.ops.health import qlever_delta_triples
from lae.rdf.search_form import SEARCH_GRAPH, SEARCH_NS, SEARCH_VERSION, search_triples
from lae.settings import Settings
from lae.sidecar.datasets import version_graph
from lae.sidecar.ingest import ingest
from lae.sidecar.service import get_dataset
from lae.sparql import DEFAULT_GRAPH
from lae.sync import rebuild, worker
from lae.sync.active import ACTIVE_KEY, IndexClients, client_for, legacy_index, read_active
from lae.sync.audit import audit_index, found_triples, index_query, search_query, triples_of
from lae.sync.control import QLeverControl
from lae.sync.qlever_client import QLeverClient
from lae.sync.rebuild import RebuildPhase, request_rebuild, run_rebuild, stop_previous
from lae.sync.search_graph import read_search_version
from lae.sync.worker import process_batch, resolve_target
from tests.publish.conftest import Caller
from tests.sidecar.conftest import clean_sidecars, write_jsonl  # noqa: F401  (fixture)
from tests.sidecar.conftest import person as ulan_person
from tests.sync.conftest import (
    Network,
    Served,
    person,
    publish_content,
    publish_edit,
    publish_new,
    revision_lines,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("queue")]

BLUE_ENV = "LAE_TEST_QLEVER_PORT"
GREEN_ENV = "LAE_TEST_QLEVER_GREEN_PORT"
DIR_ENV = "LAE_TEST_QLEVER_DIR"
REQUIRE_ENV = "LAE_REQUIRE_QLEVER"
OWNER_PORTS = frozenset({7010, 7020})
"""The owner's QLever (7020) and the demo (7010): never started, stopped or touched."""
TEST_NAME = re.compile(r"lae-test-[0-9a-f]{8}")
WORD = "zebedeeword"
DECIMAL = "http://www.w3.org/2001/XMLSchema#decimal"
CENTIMETRES = "http://vocab.getty.edu/aat/300379098"
UNIT = "MeasurementUnit"


def measured(name: str, *values: float) -> dict[str, Any]:
    """A ``HumanMadeObject`` with one ``Dimension`` per value (``xsd:double`` in its lines)."""
    return {
        "_label": name,
        "identified_by": [{"type": "Name", "content": name}],
        "dimension": [
            {"type": "Dimension", "value": value, "unit": {"id": CENTIMETRES, "type": UNIT}}
            for value in values
        ],
    }


def _missing(reason: str) -> None:
    if os.environ.get(REQUIRE_ENV) == "1":
        pytest.fail(f"{reason} ({REQUIRE_ENV}=1)")
    pytest.skip(reason)


def safe_ports(blue: int, green: int) -> None:
    """Fail (never skip) for an owner's port, or one port for both."""
    for port in (blue, green):
        if port in OWNER_PORTS:
            pytest.fail(f"port {port} belongs to the owner's QLever: tests never use it")
    if blue == green:
        pytest.fail(f"{BLUE_ENV} and {GREEN_ENV} must differ (both {blue})")


def ports_from_environment() -> tuple[int, int]:
    """The two ports, after the tool and variable checks (skip, or fail when required)."""
    for command in ("qlever", "qlever-index", "qlever-server"):
        if shutil.which(command) is None:
            _missing(f"{command} is not installed")
    raw = {name: os.environ.get(name) for name in (BLUE_ENV, GREEN_ENV)}
    for name, value in raw.items():
        if not value:
            _missing(f"{name} is not set (use your slot's QLever ports)")
    blue, green = int(str(raw[BLUE_ENV])), int(str(raw[GREEN_ENV]))
    safe_ports(blue, green)
    return blue, green


class GuardedControl(QLeverControl):
    """``QLeverControl`` that never touches an owner's port and records every stop."""

    def start(self, index_dir: Path, name: str, port: int) -> None:
        assert port not in OWNER_PORTS, port
        super().start(index_dir, name, port)

    def stop(self, name: str, port: int) -> None:
        assert port not in OWNER_PORTS, port
        assert name.startswith(("lae-test-", "lae-r")), name
        super().stop(name, port)


@dataclasses.dataclass
class Rig:
    """One test's QLever world: blue (``lae-test-<random>``) and the rebuild's settings."""

    settings: Settings
    base: Path
    blue_port: int
    green_port: int
    blue_name: str
    control: GuardedControl
    stops: list[list[str]] = dataclasses.field(default_factory=list)
    """Every stop command the fixture itself ran."""
    blue_running: bool = False

    @property
    def blue_url(self) -> str:
        return f"http://localhost:{self.blue_port}"

    async def build_blue(self) -> dict[str, Any]:
        """Export the published records and build blue on its port (legacy, like 1.12)."""
        export = self.base / "blue.nq.gz"
        await export_nt(export, settings=self.settings, workers=2, progress_every=0)
        summary = await asyncio.to_thread(
            build_index,
            export,
            settings=self.settings,
            index_dir=self.base / "blue",
            name=self.blue_name,
            port=self.blue_port,
            ready_timeout_s=120,
        )
        self.blue_running = True
        return summary

    def stop(self, name: str, port: int) -> None:
        """Stop exactly ``name`` on ``port`` (the operator's command ``lae qlever status``
        prints for a legacy index)."""
        assert port not in OWNER_PORTS and port in (self.blue_port, self.green_port)
        command = stop_command(name, port)
        self.stops.append(command)
        subprocess.run(command, cwd=self.base, capture_output=True, check=False, timeout=60)

    def stop_blue(self) -> None:
        if self.blue_running:
            self.stop(self.blue_name, self.blue_port)
            self.blue_running = False

    async def shutdown(self, conn: asyncpg.Connection) -> None:
        """Stop blue and every managed server the rebuilds recorded (by name and port)."""
        self.stop_blue()
        names: set[tuple[str, int]] = set()
        for key in (ACTIVE_KEY, rebuild.PREVIOUS_KEY, rebuild.REBUILD_KEY):
            raw = await conn.fetchval("SELECT value::text FROM sync_state WHERE key = $1", key)
            value = json.loads(raw) if raw else None
            if isinstance(value, dict) and value.get("name") and value.get("port"):
                if str(value["name"]).startswith("lae-r"):
                    names.add((str(value["name"]), int(value["port"])))
        for name, port in sorted(names):
            if await asyncio.to_thread(self.control.serving, name, port):
                self.stop(name, port)


@pytest.fixture
async def rig(db_url: str, conn: asyncpg.Connection, tmp_path: Path) -> AsyncIterator[Rig]:
    blue_port, green_port = ports_from_environment()
    root = Path(os.environ.get(DIR_ENV) or tmp_path)
    base = root / f"lae-test-{secrets.token_hex(4)}"
    base.mkdir(parents=True)
    token = secrets.token_hex(16)
    url = f"http://localhost:{blue_port}"
    settings = Settings(
        database_url=db_url,
        qlever_url=url,
        qlever_update_url=url,
        qlever_access_token=SecretStr(token),
        qlever_data_dir=base / "data",
        qlever_rebuild_ports=(blue_port, green_port),
        qlever_rebuild_host="localhost",
        sync_metrics_port=None,
    )
    rig = Rig(
        settings=settings,
        base=base,
        blue_port=blue_port,
        green_port=green_port,
        blue_name=f"lae-test-{secrets.token_hex(4)}",
        control=GuardedControl(settings),
    )
    try:
        yield rig
    finally:
        await rig.shutdown(conn)
        shutil.rmtree(base, ignore_errors=True)


class ToQLever(httpx.AsyncBaseTransport):
    """The API's outgoing network: the rig's two QLever ports for real, the rest as before."""

    def __init__(self, rig: Rig, other: httpx.AsyncBaseTransport) -> None:
        self.ports = {rig.blue_port, rig.green_port}
        self.real = httpx.AsyncHTTPTransport()
        self.other = other

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "localhost" and request.url.port in self.ports:
            return await self.real.handle_async_request(request)
        return await self.other.handle_async_request(request)


@contextlib.contextmanager
def app_settings(served: Served, settings: Settings, rig: Rig, net: Network) -> Iterator[None]:
    """The API with the rig's QLever settings (readers then follow ``qlever_active``)."""
    app = served.app
    previous = net.other
    net.other = ToQLever(rig, previous)  # type: ignore[assignment]
    configured = app.state.settings.model_copy(
        update={
            "qlever_url": settings.qlever_url,
            "qlever_update_url": settings.qlever_update_url,
            "qlever_access_token": settings.qlever_access_token,
        }
    )
    app.dependency_overrides[get_app_settings] = lambda: configured
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_app_settings, None)
        net.other = previous


async def answers(port: int) -> bool:
    try:
        async with httpx.AsyncClient() as http:
            response = await http.get(f"http://localhost:{port}/ping", timeout=2)
        return response.status_code == 200
    except httpx.HTTPError:
        return False


async def quiescent(conn: asyncpg.Connection, timeout_s: float = 60) -> None:
    deadline = time.monotonic() + timeout_s
    while await conn.fetchval("SELECT count(*) FROM outbox_events WHERE status = 'pending'"):
        assert time.monotonic() < deadline, "the worker did not empty the queue"
        await asyncio.sleep(0.1)


async def exact(rig: Rig, engine: AsyncEngine) -> Any:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    summary = await audit_index(sessions, IndexClients(rig.settings), sample=1_000_000)
    assert summary.mismatched == 0, summary.records[:5]
    assert summary.unsynced == 0
    return summary


async def test_blue_green_rebuild_end_to_end(
    rig: Rig,
    served: Served,
    network: Network,
    editor: Caller,
    conn: asyncpg.Connection,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rebuild, "PREVIOUS_GRACE_S", 5)
    kind = "HumanMadeObject"
    exported, _ = await publish_new(served, editor, person(f"Exported {WORD.title()}"))
    # Doubles QLever answers as a shorter xsd:decimal (issue #294): this record is in the
    # export green is built from; a second one is sent to green by the worker after the swap.
    measured_uris = [
        (await publish_new(served, editor, measured("Exported Measure", 59.4, 8.8), kind))[1]
    ]
    await rig.build_blue()
    settings = rig.settings

    async def search() -> dict[str, Any]:
        """A search only the exported record answers (contract 2.20d, test 35)."""
        response = await served.client.get(
            "/api/search", params={"q": WORD}, headers=editor.headers
        )
        assert response.status_code == 200, response.text
        answer: dict[str, Any] = response.json()
        assert str(exported) in response.text and answer["total"] >= 1
        return answer

    stop = asyncio.Event()
    running = asyncio.ensure_future(worker.run(settings, stop=stop))
    published: list[UUID] = [exported]
    failures: list[str] = []
    reads: list[int] = []
    done = asyncio.Event()
    try:
        with app_settings(served, settings, rig, network):
            on_blue = await search()
            # Before the rebuild: blue's delta grows.
            for n in range(10):
                published.append((await publish_new(served, editor, person(f"Early N{n}")))[0])
            await quiescent(conn)

            async def publisher() -> None:
                n = 0
                while not done.is_set():
                    n += 1
                    try:
                        record, _ = await publish_new(served, editor, person(f"Stream N{n}"))
                        published.append(record)
                    except AssertionError as error:
                        failures.append(str(error)[:300])
                    await asyncio.sleep(0.1)

            async def reader() -> None:
                while not done.is_set():
                    for path, params in (
                        (f"/id/{exported}", None),
                        ("/api/search", {"q": "Stream"}),
                    ):
                        response = await served.client.get(
                            path, params=params, headers=editor.headers
                        )
                        reads.append(response.status_code)
                    await asyncio.sleep(0.05)

            tasks = [asyncio.ensure_future(publisher()), asyncio.ensure_future(reader())]
            async with httpx.AsyncClient() as http:
                await request_rebuild(conn, trigger="manual", actor=None, reason="integration")
                state = await run_rebuild(settings, rig.control)
                assert state.phase == RebuildPhase.SWAPPED, state.error
                green_delta = await qlever_delta_triples(
                    http, settings, f"http://localhost:{state.port}"
                )
                blue_delta = await qlever_delta_triples(http, settings, rig.blue_url)
            await asyncio.sleep(1.0)  # publishing and reading go on against green
            # Sent to green by the worker: the audit compares it with its revision's lines.
            measured_uris.append(
                (await publish_new(served, editor, measured("Synced Measure", 72.4, 92.1), kind))[1]
            )
            done.set()
            await asyncio.gather(*tasks)
            await quiescent(conn)
            assert await search() == on_blue  # the same answer from green
        assert failures == []
        assert reads and set(reads) == {200}, sorted(set(reads))
        assert green_delta is not None and blue_delta is not None
        assert green_delta < blue_delta, (green_delta, blue_delta)
        active = await read_active(conn, settings)
        assert active.generation == 1 and active.port == rig.green_port
        green = client_for(active, settings)
        try:
            assert await read_search_version(green) == SEARCH_VERSION
            rows = await green.query(
                "PREFIX ql: <http://qlever.cs.uni-freiburg.de/builtin-functions/>\n"
                f'SELECT ?s WHERE {{ ?t ql:contains-word "{WORD}" . ?t ql:contains-entity ?s }}'
                " LIMIT 1"
            )
            values = [
                line
                for uri in measured_uris
                for line in (await found_triples(green, index_query(uri))).values()
                if "P90_has_value" in line
            ]
        finally:
            await green.aclose()
        assert rows, "the text index of green does not find a word of an exported literal"
        # Green answers each double as the decimal of its shortest form; the audit below must
        # still find these records equal to their lines (issue #294).
        for value in ("59.4", "8.8", "72.4", "92.1"):
            assert any(f'"{value}"^^<{DECIMAL}>' in line for line in values), (value, values)
        summary = await exact(rig, db_engine)  # every published version is in green
        assert summary.sampled >= len(published) and summary.skipped_search == 0
        # The previous index after the (patched, 5 s) grace: blue is a legacy index, so it is
        # released and left running (item 44); the operator stops it with the printed command.
        released = await stop_previous(
            conn, rig.control, now=rebuild.utcnow() + timedelta(seconds=6)
        )
        assert released is not None and released.stopped_at is not None
        assert rig.control.calls == [] and await answers(rig.blue_port)
        rig.stop_blue()
        assert rig.stops == [stop_command(rig.blue_name, rig.blue_port)]
        assert not await answers(rig.blue_port)
        # A second rebuild: green 2 on blue's port; green 1 (managed) is stopped after the
        # grace by stop_command(name, port).
        await request_rebuild(conn, trigger="manual", actor=None, reason="second")
        second = await run_rebuild(settings, rig.control)
        assert second.phase == RebuildPhase.SWAPPED and second.port == rig.blue_port
        assert await answers(rig.green_port)
        stopped = await stop_previous(
            conn, rig.control, now=rebuild.utcnow() + timedelta(seconds=6)
        )
        assert stopped is not None and stopped.name == state.name
        assert rig.control.calls == [tuple(stop_command(state.name or "", rig.green_port))]
        assert not await answers(rig.green_port)
        assert (await rebuild.read_state(conn)).phase == RebuildPhase.DONE  # type: ignore[union-attr]
        await quiescent(conn)
        await exact(rig, db_engine)
    finally:
        stop.set()
        assert await asyncio.wait_for(running, timeout=30) == 0


async def test_replay_into_qlever_with_first_touch_replace(
    rig: Rig,
    served: Served,
    network: Network,
    editor: Caller,
    conn: asyncpg.Connection,
    db_engine: AsyncEngine,
) -> None:
    """Test 19's case against a real index: the index holds another expander's ``v1`` (a
    triple the stored revision lacks, a literal in another form); after the record's first
    event above ``built_through`` the index holds exactly ``v2``."""
    record, uri = await publish_new(served, editor, person("Expander Eade"))
    summary = await rig.build_blue()
    built_through = int(summary["sync_state"][QLEVER_INDEX_WATERMARK])
    # The index as an index built from that export: a managed descriptor with built_through.
    index = dataclasses.replace(
        legacy_index(rig.settings), generation=1, built_through=built_through
    )
    await conn.execute(
        "INSERT INTO sync_state (key, value) VALUES ($1, $2::jsonb)",
        ACTIVE_KEY,
        json.dumps(index.as_json()),
    )
    target = await resolve_target(conn, rig.settings, None)
    try:
        v1 = await revision_lines(conn, record, 1)
        literal = next(line for line in v1 if '"Expander Eade"' in line)
        other = literal.replace('"Expander Eade"', '"Expander  Eade"')
        extra = f'<{uri}> <http://www.w3.org/2000/01/rdf-schema#comment> "old expander" .'
        await target.client.update(
            f"DELETE DATA {{ {literal} }} ;\nINSERT DATA {{ {other}\n{extra} }}"
        )
        assert (
            triples_of(v1).keys() != (await found_triples(target.client, index_query(uri))).keys()
        )
        data = json.loads(
            await conn.fetchval("SELECT data::text FROM records WHERE id = $1", record)
        )
        data["identified_by"][0]["content"] = "Expander Eade II"
        data["_label"] = "Expander Eade II"
        assert await publish_content(served, network, editor, record, data) == 2
        result = await process_batch(conn, target)
        assert result.outcome == "done", result
        v2 = await revision_lines(conn, record, 2)
        assert (await found_triples(target.client, index_query(uri))).keys() == triples_of(
            v2
        ).keys()
        search = triples_of(search_triples(uri, v2))
        assert (await found_triples(target.client, search_query(uri))).keys() == search.keys()
    finally:
        await target.client.aclose()


async def test_the_fixture_never_touches_the_owners_servers(
    rig: Rig, conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The owner's ports fail the test (never skip), whichever variable names them.
    for blue, green in ((7010, 7154), (7054, 7020), (7020, 7010)):
        with pytest.raises(pytest.fail.Exception):
            safe_ports(blue, green)
    monkeypatch.setenv(BLUE_ENV, "7020")
    with pytest.raises(pytest.fail.Exception):
        ports_from_environment()
    monkeypatch.setenv(BLUE_ENV, str(rig.blue_port))
    # Without a port variable: skip, or fail with LAE_REQUIRE_QLEVER=1.
    monkeypatch.delenv(GREEN_ENV)
    monkeypatch.delenv(REQUIRE_ENV, raising=False)
    with pytest.raises(pytest.skip.Exception):
        ports_from_environment()
    monkeypatch.setenv(REQUIRE_ENV, "1")
    with pytest.raises(pytest.fail.Exception):
        ports_from_environment()
    monkeypatch.setenv(GREEN_ENV, str(rig.green_port))
    # Its own index is lae-test-<random>, in a lae-test-<random> directory; it stops exactly
    # that server, with stop_command(name, port).
    assert TEST_NAME.fullmatch(rig.blue_name) and TEST_NAME.fullmatch(rig.base.name)
    await rig.build_blue()
    assert await answers(rig.blue_port)
    await rig.shutdown(conn)
    assert rig.stops == [stop_command(rig.blue_name, rig.blue_port)]
    command = rig.stops[0]
    assert command[command.index("stop") :][:3] == ["stop", "--name", rig.blue_name]
    assert "--cmdline-regex" in command
    assert not await answers(rig.blue_port)
    with pytest.raises(AssertionError):
        rig.control.stop("lae-test-00000000", 7020)
    with pytest.raises(AssertionError):
        rig.control.stop("lae", rig.green_port)  # not a name this fixture or a rebuild gave
    assert rig.control.calls == []


async def test_audit_repair_converges(
    rig: Rig, served: Served, editor: Caller, conn: asyncpg.Connection, db_engine: AsyncEngine
) -> None:
    """Contract 2.20d test 17 on QLever: triples taken from and added to both graphs behind the
    worker's back are put right by ``audit --repair`` and the worker, and nothing else changes."""
    damaged_id, damaged = await publish_new(
        served, editor, measured("Damaged Dunlin", 59.4, 2**64 - 1), "HumanMadeObject"
    )
    right_id, _ = await publish_new(served, editor, person("Right Redstart"))
    await rig.build_blue()
    settings = rig.settings
    await request_rebuild(conn, trigger="manual", actor=None, reason="audit repair")
    state = await run_rebuild(settings, rig.control)
    assert state.phase == RebuildPhase.SWAPPED, state.error
    index = await read_active(conn, settings)
    client = client_for(index, settings)
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    ours = {str(damaged_id), str(right_id)}

    async def audited(*, repair: bool = False) -> Any:
        return await audit_index(sessions, IndexClients(settings), sample=1_000_000, repair=repair)

    try:
        # No worker runs here: until their events are done the two records are unsynced.
        target = await resolve_target(conn, settings, None)
        assert (await process_batch(conn, target)).outcome == "done"
        before = await audited()
        assert before.unsynced == 0 and not ours & set(before.records)
        await client.update(
            f"DELETE WHERE {{ GRAPH <{DEFAULT_GRAPH}> {{ <{damaged}> ?p ?o }} }} ;\n"
            f"DELETE WHERE {{ GRAPH <{SEARCH_GRAPH}> {{ <{damaged}> ?p ?o }} }} ;\n"
            f'INSERT DATA {{ <{damaged}> <{HAS_VALUE}> "stray" . '
            f'GRAPH <{SEARCH_GRAPH}> {{ <{damaged}> <{SEARCH_NS}word> "stray" }} }}'
        )
        version = await conn.fetchval("SELECT version FROM records WHERE id = $1", damaged_id)
        summary = await audited(repair=True)
        assert ours & set(summary.records) == ours & set(summary.repaired) == {str(damaged_id)}
        assert summary.repair_left == [] and str(damaged_id) not in summary.needs_rebuild
        assert (await process_batch(conn, target)).outcome == "done"
        after = await audited()
        assert after.unsynced == 0 and not ours & set(after.records)
        assert version == await conn.fetchval(
            "SELECT version FROM records WHERE id = $1", damaged_id
        )
    finally:
        await client.aclose()


# -- issue #293: integers QLever cannot hold ------------------------------------------------------

HAS_VALUE = "http://www.cidoc-crm.org/cidoc-crm/P90_has_value"


async def dimension_values(url: str, settings: Settings, uri: str) -> list[int | float]:
    """The ``P90_has_value`` of the record's nodes in the index at ``url``, as QLever has them."""
    token = settings.qlever_access_token
    client = QLeverClient(url, url, token.get_secret_value() if token is not None else None)
    try:
        rows = await client.query(
            f'SELECT ?v WHERE {{ ?d <{HAS_VALUE}> ?v FILTER(STRSTARTS(STR(?d), "{uri}/node/")) }}'
        )
    finally:
        await client.aclose()
    return sorted(row["v"] for row in rows)


async def test_integers_qlever_cannot_hold_never_fail_a_build_an_update_or_the_audit(
    rig: Rig,
    served: Served,
    network: Network,
    editor: Caller,
    conn: asyncpg.Connection,
    db_engine: AsyncEngine,
) -> None:
    """Issue #293 (ADR-0069). Before: ``2**64 - 1`` failed ``qlever index`` ("cannot be
    represented as an integer value inside QLever") and its update was answered 400; ``2**59``
    and ``-2**63`` were stored wrapped (as ``-2**59`` and ``0``). Now each is the nearest
    double, in a build, a live update, the audit and a blue/green rebuild. ``uneven`` is held
    as a double of 60 bits, not the nearest double (review of #296): the audit must know."""
    big, wrapped, low, exact_max = 2**64 - 1, 2**59, -(2**63), 2**59 - 1
    uneven, held = 12345678901234567890, 12345678901234565120
    exported_id, exported = await publish_new(
        served,
        editor,
        measured("Exported Big", big, wrapped, low, exact_max, uneven),
        "HumanMadeObject",
    )
    await rig.build_blue()
    settings = rig.settings
    exported_values = [float(low), exact_max, float(wrapped), float(held), float(big)]
    assert await dimension_values(rig.blue_url, settings, exported) == exported_values
    stop = asyncio.Event()
    running = asyncio.ensure_future(worker.run(settings, stop=stop))
    try:
        with app_settings(served, settings, rig, network):
            live_id, live = await publish_new(
                served, editor, measured("Live Big", big, -(2**59) - 1, uneven), "HumanMadeObject"
            )
            await quiescent(conn)
            failed = await conn.fetchval(
                "SELECT count(*) FROM outbox_events WHERE record_id = $1 AND status <> 'done'",
                live_id,
            )
            assert failed == 0
            assert await dimension_values(rig.blue_url, settings, live) == [
                float(-(2**59) - 1),
                float(held),
                float(big),
            ]

            def smaller(data: dict[str, Any]) -> None:
                data["dimension"][0]["value"] = 12

            # An edit deletes the large value it replaces: both sides use the index form.
            await publish_edit(served, network, editor, db_engine, live_id, smaller)
            await quiescent(conn)
            live_values = [float(-(2**59) - 1), 12, float(held)]
            assert await dimension_values(rig.blue_url, settings, live) == live_values
            # Blue has no ``built_through``, so the audit expects every record's stored lines:
            # records other tests damaged on purpose differ (``tests/sync/test_batch.py``), and
            # only these two are this test's.
            sessions = async_sessionmaker(db_engine, expire_on_commit=False)
            summary = await audit_index(sessions, IndexClients(settings), sample=1_000_000)
            assert summary.unsynced == 0 and summary.sampled >= 2
            assert not {str(exported_id), str(live_id)} & set(summary.records)
            # A blue/green rebuild exports them again (Step 2.18).
            await request_rebuild(conn, trigger="manual", actor=None, reason="issue 293")
            state = await run_rebuild(settings, rig.control)
            assert state.phase == RebuildPhase.SWAPPED, state.error
            await quiescent(conn)
        green = f"http://localhost:{state.port}"
        assert await dimension_values(green, settings, exported) == exported_values
        assert await dimension_values(green, settings, live) == live_values
        await exact(rig, db_engine)
    finally:
        stop.set()
        assert await asyncio.wait_for(running, timeout=30) == 0


@pytest.mark.usefixtures("clean_sidecars")
async def test_a_no_graph_sidecar_load_leaves_a_managed_index_alone(
    rig: Rig, served: Served, editor: Caller, conn: asyncpg.Connection, db_engine: AsyncEngine
) -> None:
    """Issue #311: with a managed index and no ``LAE_QLEVER_URL``, a default load writes to the
    index, a ``no_graph`` load does not, and the next rebuild has the new version only."""
    await publish_new(served, editor, person("Sidecar Neighbour"))
    await rig.build_blue()
    await request_rebuild(conn, trigger="manual", actor=None, reason="managed")
    first = await run_rebuild(rig.settings, rig.control)
    assert first.phase == RebuildPhase.SWAPPED, first.error
    later = rebuild.utcnow() + timedelta(days=1)
    assert await stop_previous(conn, rig.control, now=later) is not None
    rig.stop_blue()

    settings = rig.settings.model_copy(
        update={"qlever_url": None, "qlever_update_url": None, "sidecar_dir": rig.base / "sidecars"}
    )

    async def held(version: str) -> int:
        client = client_for(await read_active(conn, settings), settings)
        try:
            graph = version_graph("ulan", version)
            query = f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH <{graph}> {{ ?s ?p ?o }} }}"
            return int((await client.query(query))[0]["n"])
        finally:
            await client.aclose()

    async def in_index() -> bool | None:
        async with AsyncSession(db_engine) as session:
            return (await get_dataset(session, "ulan")).in_index

    one = write_jsonl(rig.base / "v1.jsonl", ulan_person("1", "One"))
    two = write_jsonl(rig.base / "v2.jsonl", ulan_person("1", "One"), ulan_person("2", "Two"))
    v1 = await ingest("ulan", one, "v1", settings=settings, active_index=True)
    assert await held("v1") == v1["triples"] and await in_index() is True
    v2 = await ingest("ulan", two, "v2", settings=settings, active_index=True, no_graph=True)
    assert (await held("v1"), await held("v2")) == (v1["triples"], 0)
    assert await in_index() is False

    await request_rebuild(conn, trigger="manual", actor=None, reason="issue 311")
    second = await run_rebuild(rig.settings, rig.control)
    assert second.phase == RebuildPhase.SWAPPED, second.error
    assert (await held("v1"), await held("v2")) == (0, v2["triples"])
    assert await in_index() is True
