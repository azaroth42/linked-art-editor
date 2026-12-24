"""The sync worker against a real QLever 0.6.0 (contract §5, §7.7 and §8.9, tests 30-37, 55 and 63).

Marked ``integration``; run locally only, never in CI.

Every test builds a fresh index with ``lae.bootstrap.index.build_index`` and ``deploy/Qleverfile``
in a temporary directory (empty, or from the N-Triples the test gives), serves it on
``LAE_TEST_QLEVER_PORT`` with a random access token, and stops exactly that server with
``stop_command(name, port)`` afterwards; never a bare ``qlever stop``, which stops every QLever on
the machine. Without ``qlever``, ``qlever-index`` or the port variable the tests skip; with
``LAE_REQUIRE_QLEVER=1`` (the ``sync-integration`` CI job) they fail instead.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from random import Random
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import orjson
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.bootstrap.index import build_index, stop_command
from lae.corpus import corpus_files, load_record
from lae.rdf import canonical_ntriples, compress, expand_to_ntriples
from lae.rdf.index_form import index_lines
from lae.rdf.search_form import search_triples
from lae.settings import Settings
from lae.sparql import DEFAULT_GRAPH
from lae.sparql.updates import build_update
from lae.sync import worker
from lae.sync.audit import found_triples, index_query, search_query, triples_of
from lae.sync.qlever_client import QLeverClient, QLeverError
from lae.sync.worker import MAX_ATTEMPTS, PROBE_UPDATE, catch_up, classify, process_batch
from tests.api.conftest import AAT, insert_record, titled_record
from tests.publish.conftest import Caller, publish
from tests.publish.test_publish import set_bootstrap_versions
from tests.sync.conftest import (
    Network,
    RecordingClient,
    Served,
    all_events,
    id_of,
    insert_event,
    new_uri,
    own_text,
    pending_events,
    person,
    publish_content,
    publish_edit,
    publish_new,
    publish_ok,
    rename,
    revision_lines,
    target_of,
)
from tests.sync.test_batch import MARKER, World, poisoned_world

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("queue")]

QLEVER_PORT_ENV = "LAE_TEST_QLEVER_PORT"
REQUIRE_ENV = "LAE_REQUIRE_QLEVER"
XSD = "http://www.w3.org/2001/XMLSchema#"
TEST_P = "https://x.test/"
CONTENT = "<http://www.cidoc-crm.org/cidoc-crm/P190_has_symbolic_content>"


def _missing(reason: str) -> None:
    if os.environ.get(REQUIRE_ENV) == "1":
        pytest.fail(f"{reason} ({REQUIRE_ENV}=1)")
    pytest.skip(reason)


@dataclass
class Server:
    """One running QLever."""

    port: int
    token: str

    @property
    def url(self) -> str:
        return f"http://localhost:{self.port}"

    def client(self) -> QLeverClient:
        return QLeverClient(self.url, self.url, self.token)

    def client_with(self, token: str | None) -> QLeverClient:
        return QLeverClient(self.url, self.url, token)

    async def count(self, where: str) -> int:
        async with self.client() as client:
            rows = await client.query(f"SELECT (COUNT(*) AS ?c) WHERE {{ {where} }}")
        value: int = rows[0]["c"]
        return value

    async def record_triples(self, uri: str) -> int:
        """The record's own triples: those whose subject is the record or one of its nodes."""
        return await self.count(
            f"GRAPH <{DEFAULT_GRAPH}> {{ ?s ?p ?o }} "
            f'FILTER(?s = <{uri}> || STRSTARTS(STR(?s), "{uri}/node/"))'
        )

    async def delta_triples(self) -> float:
        async with httpx.AsyncClient() as http:
            response = await http.get(
                f"{self.url}/metrics", headers={"Authorization": f"Bearer {self.token}"}
            )
        response.raise_for_status()
        total = 0.0
        for line in response.text.splitlines():
            if line.startswith("qlever_delta_triples"):
                labels = line.split(" ")[0]
                if "{" not in labels or 'type="' not in labels:
                    total += float(line.rsplit(" ", 1)[1])
        return total


Start = Callable[..., Awaitable[Server]]


@pytest.fixture
async def start_qlever(db_url: str, tmp_path: Path) -> AsyncIterator[Start]:
    """``await start_qlever(lines=(), watermark=0, quads=())``: build an index of ``lines`` (and of
    N-Quads lines) and serve it."""
    if shutil.which("qlever") is None or shutil.which("qlever-index") is None:
        _missing("QLever (qlever-control and qlever-index) is not installed")
    raw_port = os.environ.get(QLEVER_PORT_ENV)
    if not raw_port:
        _missing(f"{QLEVER_PORT_ENV} is not set (use your slot's QLever port)")
    port = int(str(raw_port))
    name = f"lae_sync_test_{port}"
    started: list[Path] = []

    async def start(
        lines: Iterable[str] = (), watermark: int = 0, quads: Iterable[str] = ()
    ) -> Server:
        work = tmp_path / f"qlever{len(started)}"
        work.mkdir()
        nt = work / "input.nt"
        nt.write_bytes(canonical_ntriples(lines) + "".join(f"{q}\n" for q in quads).encode())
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
            watermark=watermark,
            ready_timeout_s=60,
        )
        return Server(port, token)

    try:
        yield start
    finally:
        for work in started:
            await asyncio.to_thread(
                subprocess.run,
                stop_command(name, port),
                cwd=work / "index",
                capture_output=True,
                check=False,
            )


async def test_qlever_cancels_a_query_at_its_own_timeout(start_qlever: Start) -> None:
    """Issue #306: the query ends in QLever at ``query_timeout``, without an access token, and an
    update sent by the same client is not limited by it. Measured with QLever 0.7.0."""
    server = await start_qlever()
    numbers = " ".join(str(n) for n in range(250))
    slow = (
        f"SELECT (COUNT(*) AS ?n) WHERE {{ VALUES ?a {{ {numbers} }} VALUES ?b {{ {numbers} }} "
        f"VALUES ?c {{ {numbers} }} "
        'FILTER(REGEX(CONCAT(STR(?a), STR(?b), STR(?c)), "(1|2)*3.*x$")) }'
    )
    async with QLeverClient(server.url, query_timeout=1.0) as client:
        started = time.monotonic()
        with pytest.raises(QLeverError) as raised:
            await client.query(slow)
        assert raised.value.status == 429, raised.value
        assert 0.9 < time.monotonic() - started < 2.0
    # Above the server's own limit (60 s): refused without a token, so sent again without it.
    async with QLeverClient(server.url, query_timeout=90.0) as client:
        assert await client.query("SELECT (1 AS ?one) WHERE {}") == [{"one": 1}]
    async with QLeverClient(server.url, server.url, server.token, query_timeout=0.001) as client:
        await client.update("INSERT DATA { <urn:s> <urn:p> <urn:o> }")
    assert await server.count("<urn:s> ?p ?o") == 1


# -- 30-31: the running loop and an edit --------------------------------------------------------


async def test_a_publish_is_in_qlever_within_a_second(
    served: Served, editor: Caller, db_url: str, start_qlever: Start
) -> None:
    """The worker as deployed: its client comes from the settings, with the access token."""
    server = await start_qlever()
    stop = asyncio.Event()
    settings = Settings(
        database_url=db_url,
        qlever_url=server.url,
        qlever_update_url=server.url,
        qlever_access_token=SecretStr(server.token),
        sync_metrics_port=None,
    )
    task = asyncio.create_task(worker.run(settings, stop=stop))
    try:
        await asyncio.sleep(0.5)  # the loop is idle, waiting for a notification
        _, uri = await publish_new(served, editor, person("Quickly Indexed"))
        published = time.monotonic()
        found = 0
        while time.monotonic() - published < 3 and not found:
            found = await server.record_triples(uri)
            if not found:
                await asyncio.sleep(0.02)
        elapsed = time.monotonic() - published
    finally:
        stop.set()
        assert await asyncio.wait_for(task, timeout=10) == 0
    assert found > 0
    assert elapsed < 1.0, elapsed
    print(f"published to found in QLever: {elapsed:.3f} s")


async def test_an_edit_replaces_exactly_the_changed_triple_in_qlever(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    start_qlever: Start,
) -> None:
    server = await start_qlever()
    record_id, uri = await publish_new(served, editor, person("Night Watch", "Nachtwacht"))
    async with server.client() as client:
        assert (await process_batch(conn, target_of(client))).outcome == "done"
        v1 = await revision_lines(conn, record_id, 1)
        assert await server.record_triples(uri) == len(v1)
        search = triples_of(search_triples(uri, v1))
        assert (await found_triples(client, search_query(uri))).keys() == search.keys()
        await publish_edit(served, network, editor, db_engine, record_id, rename("The Night Watch"))
        assert (await process_batch(conn, target_of(client))).outcome == "done"
        v2 = await revision_lines(conn, record_id, 2)
        search = triples_of(search_triples(uri, v2))
        assert (await found_triples(client, search_query(uri))).keys() == search.keys()
    assert await server.record_triples(uri) == len(v2) == len(v1)
    assert await server.count(f'?s {CONTENT} "The Night Watch"') == 1
    assert await server.count(f'?s {CONTENT} "Night Watch"') == 0
    assert await server.count(f'?s {CONTENT} "Nachtwacht"') == 1


# -- 32-33: canonical lines delete what they inserted -------------------------------------------


def literal_lines(uri: str) -> list[str]:
    return [
        f'<{uri}> <{TEST_P}double> "2.5E0"^^<{XSD}double> .',
        f'<{uri}> <{TEST_P}double-small> "2.25E-12"^^<{XSD}double> .',
        f'<{uri}> <{TEST_P}integer> "7"^^<{XSD}integer> .',
        f'<{uri}> <{TEST_P}decimal> "2.50"^^<{XSD}decimal> .',
        f'<{uri}> <{TEST_P}dateTime> "1880-01-01T00:00:00Z"^^<{XSD}dateTime> .',
        f'<{uri}> <{TEST_P}lang> "Nachtwacht"@nl .',
    ]


async def insert_revision_lines(
    conn: asyncpg.Connection, record_id: UUID, version: int, data: Any, lines: Iterable[str]
) -> None:
    await conn.execute(
        "INSERT INTO record_revisions (record_id, version, ntriples_zstd, jsonld_zstd, "
        "context_version) VALUES ($1, $2, $3, $4, 1)",
        record_id,
        version,
        compress(canonical_ntriples(lines)),
        compress(orjson.dumps(data)),
    )


@pytest.mark.parametrize("inserted_by", ["update", "index build"])
async def test_canonical_doubles_are_deleted_from_qlever(
    db_engine: AsyncEngine, conn: asyncpg.Connection, start_qlever: Start, inserted_by: str
) -> None:
    """A record's typed and tagged literals, then an edit that removes them all.

    The decimal and the language tag are written by hand (the pinned context produces neither),
    in revisions inserted directly; the double, the integer and the dateTime are also what the
    expander writes (``"2.5E0"``, ``"7"``, an ``xsd:dateTime``).
    """
    uri = new_uri()
    data = titled_record(uri, "Literals", "Littéraux", f"{AAT}300033618")
    await insert_record(db_engine, data, version=2)
    record_id = id_of(uri)
    expanded = expand_to_ntriples(data, 1, record_uri=uri)
    assert any('"1880-01-01T00:00:00Z"^^' in line for line in expanded)
    literals = literal_lines(uri)
    v1 = frozenset(expanded) | frozenset(literals)
    v2 = frozenset(expanded) | {f'<{uri}> <{TEST_P}after> "edited" .'}
    await insert_revision_lines(conn, record_id, 1, data, v1)
    await insert_revision_lines(conn, record_id, 2, data, v2)
    if inserted_by == "update":
        server = await start_qlever()
        await insert_event(conn, record_id, "publish", None, 1)
    else:
        server = await start_qlever(v1)
    await insert_event(conn, record_id, "publish", 1, 2)
    literal_where = f'<{uri}> ?p ?o FILTER(STRSTARTS(STR(?p), "{TEST_P}"))'

    async with server.client() as client:
        if inserted_by == "update":
            assert len((await process_batch(conn, target_of(client), limit=1)).done) == 1
        assert await server.count(literal_where) == len(literals)
        assert await server.record_triples(uri) == len(v1)
        result = await process_batch(conn, target_of(client))

    assert result.outcome == "done"
    assert await server.count(literal_where) == 1  # only the line the edit added
    assert await server.count(f"<{uri}> <{TEST_P}double> ?o") == 0
    assert await server.record_triples(uri) == len(v2)


def number_lines(uri: str) -> list[str]:
    """Doubles as the expander writes them and integers QLever cannot hold, most of which are not
    held or answered digit for digit: more than 13 significant digits, or a nearest double whose
    lowest four mantissa bits are not zero."""
    random = Random(296)
    doubles = [0.1 + 0.2, 59.4, 1 / 3, 2 / 3, 8.8, 1e22 / 3, 1.2345678901234567e19, 1e-7 / 3]
    doubles += [99999999999999.99, 123456789012345.67, 4503599627370495.5, 0.5, 2.0**70, 5e-324]
    doubles += [random.uniform(0, 1000) for _ in range(60)]
    doubles += [random.uniform(-1e15, 1e15) for _ in range(30)]
    doubles += [round(random.uniform(0, 1000), 2) for _ in range(30)]
    doubles += [random.uniform(1, 10) * 10.0 ** random.randint(-30, 30) for _ in range(60)]
    integers = [2**59, 2**59 + 128, 2**59 + 999, 2**64 - 1, 2**64 - 2049, -(2**63) + 1025]
    integers += [12345678901234567890, 999999999999999999999, -(2**59) - 1, -(2**59) - 129]
    integers += [random.randint(2**59, 2**64 - 1) for _ in range(40)]
    integers += [-random.randint(2**59 + 1, 2**63) for _ in range(20)]
    lines = []
    for number, double in enumerate(doubles):
        mantissa, exponent = f"{double:.15E}".split("E")
        mantissa = mantissa.rstrip("0")
        lexical = (
            f"{mantissa}0E{int(exponent)}"
            if mantissa.endswith(".")
            else f"{mantissa}E{int(exponent)}"
        )
        lines.append(f'<{uri}> <{TEST_P}d{number}> "{lexical}"^^<{XSD}double> .')
    for number, integer in enumerate(integers):
        lines.append(f'<{uri}> <{TEST_P}i{number}> "{integer}"^^<{XSD}integer> .')
    return lines


@pytest.mark.parametrize("inserted_by", ["update", "index build"])
async def test_the_audit_reads_numbers_as_qlever_holds_and_answers_them(
    start_qlever: Start, inserted_by: str
) -> None:
    """Review of #296 (issues #293, #294). QLever 0.6.0 holds a double in 60 bits (the lowest
    four mantissa bits dropped) and answers 13 significant digits of one that is not a whole
    number. The audit compared by the nearest double, so it reported ``12345678901234567890``
    (held as ``…565120``) and ``7.306411821064384E1`` (answered ``73.06411821064``) as differing.
    The same lines then delete every triple: the index form of a delete names what was held."""
    uri = new_uri()
    lines = number_lines(uri)
    if inserted_by == "update":
        server = await start_qlever()
    else:
        server = await start_qlever(index_lines(lines))
    expected = triples_of(lines)
    assert len(expected) == len(lines)

    async with server.client() as client:
        if inserted_by == "update":
            await client.update(build_update((), lines))
        found = await found_triples(client, index_query(uri))
        missing = sorted(expected[key] for key in expected.keys() - found.keys())
        extra = sorted(found[key] for key in found.keys() - expected.keys())
        assert (missing, extra) == ([], [])
        await client.update(build_update(lines, ()))
        assert await found_triples(client, index_query(uri)) == {}


async def test_corpus_records_insert_and_retract_completely(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    start_qlever: Start,
) -> None:
    """At least every sixth corpus record: first publish, an edit, a retract."""
    server = await start_qlever()
    checked = 0
    async with server.client() as client:
        for path in corpus_files()[::6]:
            template = load_record(path)
            created = await served.client.post(
                "/api/records",
                json={"type": template["type"], "template": template},
                headers=editor.headers,
            )
            if created.status_code == 422:
                continue
            record_id, uri = UUID(created.json()["id"]), created.json()["uri"]
            response = await publish(served, editor, record_id)
            if response.status_code == 422:
                continue
            if response.status_code != 200:
                await publish_ok(served, editor, record_id)
            assert (await process_batch(conn, target_of(client))).outcome == "done"
            v1 = await revision_lines(conn, record_id, 1)
            assert await server.record_triples(uri) == len(v1), path

            def edit(data: dict[str, Any]) -> None:
                data["_label"] = f"{data.get('_label', '')} (edited)"
                if data.get("identified_by"):
                    data["identified_by"].pop()  # removes a node, or a reference

            await publish_edit(served, network, editor, db_engine, record_id, edit)
            assert (await process_batch(conn, target_of(client))).outcome == "done"
            v2 = await revision_lines(conn, record_id, 2)
            assert await server.record_triples(uri) == len(v2), path

            await insert_event(conn, record_id, "delete", 2, None)
            assert (await process_batch(conn, target_of(client))).outcome == "done"
            assert await server.record_triples(uri) == 0, path
            checked += 1
    assert checked >= 25, checked


# -- 34-35: drift and repetition ----------------------------------------------------------------


async def test_drift_fallback_removes_triples_the_stored_revision_does_not_list(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    start_qlever: Start,
) -> None:
    await set_bootstrap_versions(db_engine, None, None)
    uri = new_uri()
    loaded = titled_record(uri, "Drifted", "Dérivé", f"{AAT}300033618")
    node = loaded["identified_by"][1]["id"]
    extra = f'<{node}> <{TEST_P}from-an-older-expander> "drift" .'
    server = await start_qlever([*expand_to_ntriples(loaded, 1, record_uri=uri), extra])
    await insert_record(db_engine, loaded, version=1)
    record_id = id_of(uri)
    assert await server.count(f"<{node}> <{TEST_P}from-an-older-expander> ?o") == 1
    edited = json.loads(json.dumps(loaded))
    edited["identified_by"][0]["content"] = "Drifted, edited"
    await publish_content(served, network, editor, record_id, edited)
    (pending,) = await pending_events(conn)
    assert pending.drift_check

    async with server.client() as client:
        assert (await process_batch(conn, target_of(client))).outcome == "done"

    v2 = await revision_lines(conn, record_id, 2)
    assert await server.count(f"<{node}> <{TEST_P}from-an-older-expander> ?o") == 0
    assert await server.record_triples(uri) == len(v2)
    # The name's content and the root _label derived from it (Step 1.19a), once each.
    assert await server.count('?s ?p "Drifted, edited"') == 2
    assert await server.count(f'<{uri}> ?p "Drifted, edited"') == 1


class LostAnswer(QLeverClient):
    """Sends the first update to QLever, then reports a lost answer; later ones go through."""

    lost = False

    async def update(self, sparql: str) -> None:
        await super().update(sparql)
        if not self.lost:
            self.lost = True
            raise QLeverError("the answer was lost", body="ReadTimeout")


async def test_sending_a_batch_twice_leaves_qlever_as_after_once(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    start_qlever: Start,
) -> None:
    server = await start_qlever()
    record_id, uri = await publish_new(served, editor, person("Added", "Removed by the edit"))

    def drop(data: dict[str, Any]) -> None:
        del data["identified_by"][1]

    await publish_edit(served, network, editor, db_engine, record_id, drop)
    ids = [event.id for event in await pending_events(conn)]
    async with LostAnswer(server.url, server.url, server.token) as client:
        assert (await process_batch(conn, target_of(client))).outcome == "unavailable"
        assert await server.count(f'?s {CONTENT} "Removed by the edit"') == 0  # applied once
        assert (await process_batch(conn, target_of(client))).done == tuple(ids)

    v2 = await revision_lines(conn, record_id, 2)
    assert await server.record_triples(uri) == len(v2)
    assert await server.count(f'?s {CONTENT} "Removed by the edit"') == 0
    assert await server.count(f'?s {CONTENT} "Added"') == 1


# -- 36-37: what QLever answers -----------------------------------------------------------------


async def test_qlever_refuses_an_update_without_the_token_and_a_malformed_one(
    start_qlever: Start,
) -> None:
    server = await start_qlever()
    update = build_update([], [f'<{TEST_P}s> <{TEST_P}p> "o" .'])
    statuses: dict[str, int | None] = {}
    for case, client in (
        ("no token", server.client_with(None)),
        ("wrong token", server.client_with("not-the-token")),
    ):
        async with client:
            with pytest.raises(QLeverError) as raised:
                await client.update(update)
        statuses[case] = raised.value.status
        assert raised.value.status in (401, 403), raised.value
        assert classify(raised.value) == "unavailable"
    async with server.client() as client:
        with pytest.raises(QLeverError) as raised:
            await client.update(f"INSERT DATA {{ <{TEST_P}s> <{TEST_P}p> }}")
        statuses["syntax error"] = raised.value.status
        assert raised.value.status is not None and 400 <= raised.value.status < 500
        assert classify(raised.value) == "rejected"
        await client.update(update)  # the token works
    assert await server.count(f'<{TEST_P}s> <{TEST_P}p> "o"') == 1
    print(f"QLever statuses: {statuses}")


async def test_delta_triples_grow_by_the_gross_change(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    start_qlever: Start,
) -> None:
    """The record's version 1 is in the index as built, as after a bootstrap (Spike S1 §3).

    Changing a triple that an earlier update inserted moves it from "inserted" to "deleted" in
    QLever 0.6.0 and adds only 1 (measured; ``docs/questions.md``, Step 1.11).
    """
    record_id, _ = await publish_new(served, editor, person("Delta"))
    exported = RecordingClient()  # the first event is in the export the index is built from
    first = await process_batch(conn, target_of(exported))
    assert first.outcome == "done"
    # The export's watermark covers that event; a lower one would ask for a catch-up.
    server = await start_qlever(await revision_lines(conn, record_id, 1), watermark=first.done[-1])
    async with server.client() as client:
        before = await server.delta_triples()
        await publish_edit(served, network, editor, db_engine, record_id, rename("Delta two"))
        (pending,) = await pending_events(conn)
        update = await own_text(conn, pending)
        assert (await process_batch(conn, target_of(client))).outcome == "done"
        after = await server.delta_triples()
        await client.update(update)  # the same update again, as a replay would send it
        replayed = await server.delta_triples()
    assert before == 0
    # Two triples changed, each deleted and inserted: the name's content and the root _label
    # derived from it (Step 1.19a).
    assert after - before == 4
    assert replayed >= after


# -- 55: a done event QLever itself rejects, in catch-up (contract §7, issue #150) -------------


class RejectsTheMarker(QLeverClient):
    """Sends ``NOT SPARQL`` in place of any update that contains the marker: QLever's own 400."""

    async def update(self, sparql: str) -> None:
        await super().update("NOT SPARQL" if MARKER in sparql else sparql)


async def test_catch_up_skips_an_update_qlever_rejects_and_heals_the_record(
    served: Served,
    network: Network,
    editor: Caller,
    db_engine: AsyncEngine,
    conn: asyncpg.Connection,
    start_qlever: Start,
) -> None:
    p = await poisoned_world(World(served, network, editor, db_engine, conn))
    a, b, r = p.records
    server = await start_qlever(await revision_lines(conn, a, 1), watermark=p.k)  # state at k
    triples = await server.count("?s ?p ?o")
    async with server.client() as client:
        await client.update(PROBE_UPDATE)  # if QLever refuses it, stop and report (§7.7)
    assert await server.count("?s ?p ?o") == triples

    async with RejectsTheMarker(server.url, server.url, server.token) as client:
        replayed = await catch_up(conn, target_of(client))

    rows = await p.rows()
    dead = rows[p.e]
    assert dead["status"] == "failed" and dead["last_error"].startswith("LAE-SYNC-004 ")
    params = json.loads(dead["last_error"].split(" ", 1)[1])
    assert params["status"] == 400 and params["catch_up"] is True
    assert [i for i, row in rows.items() if row["status"] != "done"] == [p.e]
    assert replayed == len(p.above_k) - 1
    for record_id, title in ((a, "Alpha three"), (b, "Beta two"), (r, "Rembrandt")):
        uri = await conn.fetchval("SELECT uri FROM records WHERE id = $1", record_id)
        version = await conn.fetchval("SELECT version FROM records WHERE id = $1", record_id)
        lines = await revision_lines(conn, record_id, version)
        assert await server.record_triples(uri) == len(lines)
        assert await server.count(f'<{uri}> ?p "{title}"') == 1  # the derived _label
    assert await server.count(f'?s ?p "{MARKER}"') == 0
    assert await server.count('?s ?p "Alpha two"') == 0
    print(f"QLever rejected E with: {dead['last_error'][:160]}")


# -- 63: the live path confirms QLever's own rejection (contract §8.4, issue #171) -------------


async def test_the_live_path_confirms_qlevers_own_rejection_and_the_probe_adds_no_delta(
    served: Served,
    editor: Caller,
    db_url: str,
    conn: asyncpg.Connection,
    start_qlever: Start,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = await start_qlever()
    before = await server.delta_triples()
    async with server.client() as client:
        for _ in range(5):
            await client.update(PROBE_UPDATE)
    assert await server.delta_triples() == before  # if it changes, stop and report (§8.9)

    async def pause(seconds: float, stop: asyncio.Event) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr(worker, "pause", pause)
    poison, _ = await publish_new(served, editor, person(MARKER))
    later, later_uri = await publish_new(served, editor, person("Later than the poison"))
    stop = asyncio.Event()

    class Watching(RejectsTheMarker):
        sent: list[str] = []

        async def update(self, sparql: str) -> None:
            Watching.sent.append(sparql)
            await super().update(sparql)
            if "Later than the poison" in sparql and MARKER not in sparql:
                stop.set()

    settings = Settings(database_url=db_url, sync_metrics_port=None)
    async with Watching(server.url, server.url, server.token) as client:
        code = await asyncio.wait_for(worker.run(settings, client=client, stop=stop), 60)

    assert code == 0
    rows = {row["record_id"]: row for row in await all_events(conn)}
    dead = rows[poison]
    assert (dead["status"], dead["attempts"]) == ("failed", MAX_ATTEMPTS)
    params = json.loads(dead["last_error"].split(" ", 1)[1])
    assert params["status"] == 400  # QLever's own answer to NOT SPARQL
    assert Watching.sent.count(PROBE_UPDATE) == MAX_ATTEMPTS
    assert rows[later]["status"] == "done"
    assert await server.record_triples(later_uri) == len(await revision_lines(conn, later, 1))
    print(f"live dead letter after {MAX_ATTEMPTS} confirmed rejections: {dead['last_error'][:120]}")
