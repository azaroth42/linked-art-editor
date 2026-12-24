"""The build of a blue/green rebuild (Step 2.18, contract §5 tests 1-5; §3.1 items 1-5, 37)."""

from __future__ import annotations

import asyncio
import gzip
import os
from pathlib import Path
from typing import Any

import asyncpg
import pyoxigraph
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from lae.bootstrap import export as export_module
from lae.bootstrap.common import BootstrapError, asyncpg_dsn
from lae.bootstrap.index import read_meta
from lae.sidecar.datasets import version_graph
from lae.sidecar.ingest import ingest
from lae.sidecar.service import get_dataset
from lae.sync import rebuild
from lae.sync.qlever_client import QLeverError
from lae.sync.rebuild import RebuildError, RebuildPhase
from lae.sync.worker import PROBE_UPDATE, stored_generation
from tests.publish.conftest import new_draft
from tests.sidecar.conftest import ULAN, clean_sidecars, write_jsonl  # noqa: F401  (fixture)
from tests.sidecar.conftest import person as ulan_person
from tests.sync.conftest import copy_store, person, publish_ok, snapshot_tables, triples_of
from tests.sync.rebuild_support import World, record_triples

WAITING = (
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
)


async def until_waiting(conn: asyncpg.Connection, count: int) -> None:
    """Until ``count`` backends of the test database wait for a lock (never a fixed sleep)."""
    for _ in range(2000):
        if await conn.fetchval(WAITING) >= count:
            return
        await asyncio.sleep(0.005)
    raise AssertionError(f"{count} backends never waited for a lock")


async def test_green_is_built_from_the_export_settled_watermark(world: World, db_url: str) -> None:
    late_id, _ = await world.publish("Late Lowe")
    await world.sync()
    # A publish of a new version of "late" stays open after its outbox insert: its
    # entity_labels upsert waits for a row lock held here.
    holder = await asyncpg.connect(asyncpg_dsn(db_url))
    probe = await asyncpg.connect(asyncpg_dsn(db_url))  # the export itself uses world.conn
    try:
        holder_tx = holder.transaction()
        await holder_tx.start()
        uri = await world.conn.fetchval("SELECT uri FROM records WHERE id = $1", late_id)
        await holder.execute("SELECT 1 FROM entity_labels WHERE uri = $1 FOR UPDATE", uri)
        late_publish = asyncio.ensure_future(world.edit(late_id, "Late Lowe the Second"))
        await until_waiting(probe, 1)
        open_id = await world.conn.fetchval(
            "SELECT last_value FROM pg_sequences WHERE sequencename LIKE 'outbox_events_id%'"
        )
        # A higher id is committed and done meanwhile.
        done_id, _ = await world.publish("Done Dore")
        await world.sync()
        highest_done = await world.conn.fetchval(
            "SELECT max(id) FROM outbox_events WHERE status = 'done'"
        )
        assert highest_done > open_id
        state = await world.to_phase(RebuildPhase.EXPORTING)
        export = asyncio.ensure_future(world.step(state))
        await until_waiting(probe, 2)  # the export's settle waits for the open publish
        assert not export.done()
        await holder_tx.rollback()
        await late_publish
        state = await export
    finally:
        await holder.close()
        await probe.close()
    meta = read_meta(Path(state.export["path"]))
    assert meta is not None and state.export["watermark"] == meta["watermark"]
    assert state.export["watermark"] >= open_id
    assert state.replayed_through == state.export["watermark"]
    while state.phase != RebuildPhase.REPLAYING:
        state = await world.step(state)
    state = await world.step(state)
    await world.swap(state)
    await world.sync()
    green = await world.active_store()
    await world.assert_exact(green, [late_id, done_id])
    assert await world.conn.fetchval("SELECT version FROM records WHERE id = $1", late_id) == 2


async def test_the_export_leaves_cpus_to_the_live_index(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #309: half the CPUs by default, or the setting; the workers at a lower priority."""
    pools: list[tuple[int, Any, Any]] = []
    thread_pool: Any = export_module.ProcessPoolExecutor

    def pool(workers: int, **kwargs: Any) -> Any:
        pools.append((workers, kwargs["initializer"], kwargs["initargs"]))
        return thread_pool(workers, **kwargs)

    monkeypatch.setattr(export_module, "ProcessPoolExecutor", pool)
    monkeypatch.setattr(rebuild, "EXPORT_WORKERS", None)
    world.settings = world.settings.model_copy(update={"qlever_rebuild_export_workers": 3})
    await world.to_phase(RebuildPhase.BUILDING)
    assert pools == [(3, os.nice, (rebuild.BUILD_NICE,))]

    default = world.settings.model_copy(update={"qlever_rebuild_export_workers": None})
    for cpus, workers in ((18, 9), (3, 1), (1, 1), (None, 1)):
        monkeypatch.setattr(os, "cpu_count", lambda cpus=cpus: cpus)
        assert rebuild.export_workers(default) == workers


async def test_a_never_published_record_is_not_exported(world: World) -> None:
    kept, _ = await world.publish("Kept Kerr")
    draft_id, draft_uri = await new_draft(world.app, world.who, "Person", person("Draft Dunn"))
    await world.sync()
    state = await world.to_phase(RebuildPhase.BUILDING)
    exported = gzip.decompress(Path(state.export["path"]).read_bytes()).decode()  # noqa: ASYNC240
    assert f"<{draft_uri}>" not in exported
    assert f"<{draft_uri}/node/" not in exported
    state = await world.step(state)  # build
    green = world.control.built[state.dir]
    assert record_triples(green, draft_uri) == set()
    # Its first publish after the build is an INSERT; green is exact.
    assert await publish_ok(world.app, world.who, draft_id) == 1
    state = await world.step(state)  # start
    state = await world.step(state)  # replay
    sent = world.green(state).sent
    assert any(f"<{draft_uri}>" in update for update in sent)
    await world.swap(state)
    await world.sync()
    await world.assert_exact(await world.active_store(), [kept, draft_id])


@pytest.mark.usefixtures("clean_sidecars")
async def test_sidecar_graphs_are_in_green(
    world: World, tmp_path: Path, db_engine: AsyncEngine
) -> None:
    settings = world.settings.model_copy(update={"sidecar_dir": tmp_path / "sidecars"})
    world.settings = settings
    source = write_jsonl(tmp_path / "ulan.jsonl", ulan_person("500011051", "Rembrandt"))
    # Loaded into PostgreSQL only (issue #311): the rebuild brings it into the index.
    manifest = await ingest("ulan", source, "rb1", settings=settings, no_graph=True)

    async def in_index() -> bool | None:
        async with AsyncSession(db_engine) as session:
            return (await get_dataset(session, "ulan")).in_index

    assert await in_index() is False
    record, _ = await world.publish("Sidecar Sims")
    await world.sync()
    state = await world.rebuild()
    assert state.phase == RebuildPhase.SWAPPED
    green = await world.active_store()
    graph = pyoxigraph.NamedNode(version_graph("ulan", "rb1"))
    quads = list(green.quads_for_pattern(None, None, None, graph))
    assert len(quads) == manifest["triples"]
    assert any(q.subject.value == f"{ULAN}500011051" for q in quads)
    assert await in_index() is True
    await world.assert_exact(green, [record])


def _fail_export(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    async def failing(*_: Any, **__: Any) -> Any:
        raise BootstrapError("the settle timed out")

    monkeypatch.setattr(export_module, "export_nt", failing)


def _fail_build(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    world.control.build_error = RebuildError(rebuild.INDEX_FAILED, tail="out of memory")


def _fail_start(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    world.control.start_error = RebuildError(
        rebuild.GREEN_NOT_READY, check="start", detail="no /ping"
    )


def _query_fault(marker: str) -> Any:
    def install(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
        def fault(sparql: str) -> QLeverError | None:
            return QLeverError("refused", status=400, body="bad") if marker in sparql else None

        for port in world.settings.qlever_rebuild_ports or ():
            world.control.query_faults[port] = fault

    return install


def _empty_green(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    def fault(sparql: str) -> QLeverError | None:
        return None

    real_build = world.control.build

    def build_nothing(export: Path, index_dir: Path, name: str, **kwargs: Any) -> Any:
        summary = real_build(export, index_dir, name, **kwargs)
        world.control.built[str(index_dir)] = pyoxigraph.Store()
        return summary

    monkeypatch.setattr(world.control, "build", build_nothing)


def _refuse_probe(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    def fault(sparql: str) -> None:
        if sparql == PROBE_UPDATE:
            raise QLeverError("refused", status=405, body="updates off")

    for port in world.settings.qlever_rebuild_ports or ():
        world.control.update_faults[port] = fault


def _green_down_in_replay(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    def fault(sparql: str) -> None:
        if sparql != PROBE_UPDATE:
            raise QLeverError("QLever failed", body="ConnectError()")

    for port in world.settings.qlever_rebuild_ports or ():
        world.control.update_faults[port] = fault


FAILURES = {
    "export": (_fail_export, rebuild.EXPORT_FAILED, False),
    "build": (_fail_build, rebuild.INDEX_FAILED, False),
    "start": (_fail_start, rebuild.GREEN_NOT_READY, False),
    "check_ask": (_query_fault("ASK"), rebuild.GREEN_NOT_READY, True),
    "check_text": (_query_fault("contains-word"), rebuild.GREEN_NOT_READY, True),
    "check_count": (_empty_green, rebuild.GREEN_NOT_READY, True),
    "check_probe": (_refuse_probe, rebuild.PROBE_REFUSED, True),
    "replay": (_green_down_in_replay, rebuild.GREEN_UNAVAILABLE, True),
}


@pytest.mark.parametrize("phase", list(FAILURES))
async def test_nothing_live_changes_before_the_swap(
    world: World, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    install, code, started = FAILURES[phase]
    first, _ = await world.publish("Before Bell")
    await world.sync()
    if phase == "replay":
        # An event above the export's watermark, so the replay has work green refuses.
        await world.to_phase(RebuildPhase.STARTING)
        monkeypatch.setattr(rebuild, "REPLAY_BUDGET_S", 0)
    later, _ = await world.publish("Pending Price")  # pending
    install(monkeypatch, world)
    blue_before = triples_of(copy_store(world.blue))
    events_before, state_before = await snapshot_tables(world.conn)
    if phase != "replay":
        await world.request()
    state = await world.run()
    assert state.phase == RebuildPhase.FAILED
    assert state.error is not None and state.error["code"] == code
    events_after, state_after = await snapshot_tables(world.conn)
    assert events_after == events_before
    keep = [row for row in state_before if row[0] != rebuild.REBUILD_KEY]
    assert [row for row in state_after if row[0] != rebuild.REBUILD_KEY] == keep
    assert triples_of(world.blue) == blue_before
    assert await stored_generation(world.conn) == 0
    if started:
        assert world.control.stops() == [("stop", state.name, state.port)]
        assert state.port not in world.control.names
    else:
        assert world.control.stops() == []
    assert state.dir is not None and not Path(state.dir).exists()  # noqa: ASYNC240
    assert not Path(f"{Path(state.dir).parent / Path(state.dir).name}.nq.gz").exists()  # noqa: ASYNC240
    # blue is still the target and takes the pending event
    await world.sync()
    await world.assert_exact(world.blue, [first, later])


async def test_the_rebuild_writes_nothing_the_worker_reads_until_the_swap(world: World) -> None:
    records = [(await world.publish("Phase Zero"))[0]]
    await world.sync()
    state = await world.request()
    count = 0
    while state.phase != RebuildPhase.SWAPPED:
        count += 1
        records.append((await world.publish(f"Phase Number{count}"))[0])
        await world.sync()
        # Only the worker's own writes: generation 0 and the highest done id.
        assert await stored_generation(world.conn) == 0
        highest = await world.conn.fetchval(
            "SELECT max(id) FROM outbox_events WHERE status = 'done'"
        )
        mark = await world.conn.fetchval(
            "SELECT value::text FROM sync_state WHERE key = 'qlever_index_watermark'"
        )
        assert int(mark) == highest
        await world.assert_exact(world.blue, records)
        if state.phase == RebuildPhase.REPLAYING:
            state = await world.step(state)
            await world.swap(state)
            state = await world.state()
        else:
            state = await world.step(state)
    assert await stored_generation(world.conn) == 1
    records.append((await world.publish("After Ames"))[0])
    await world.sync()
    await world.assert_exact(await world.active_store(), records)
