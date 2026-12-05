"""Sidecars, bulk loads and ``build-index`` against rebuilds (Step 2.18, contract §5 tests
49-51; §2.7, §2.8, §3.11 items 45-47)."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from lae.bootstrap.common import BOOTSTRAP_REWRITE_SINCE, asyncpg_dsn
from lae.bootstrap.index import IndexBuildError, build_index
from lae.sidecar import ingest as ingest_module
from lae.sidecar import service as service_module
from lae.sidecar.datasets import REBUILD_RUNNING, SidecarError
from lae.sidecar.ingest import ingest, load_engine
from lae.sync import rebuild
from lae.sync.rebuild import RebuildPhase
from tests.sidecar.conftest import clean_sidecars, write_jsonl  # noqa: F401  (fixture)
from tests.sidecar.conftest import person as ulan_person
from tests.sync.rebuild_support import World

pytestmark = pytest.mark.usefixtures("clean_sidecars")


def paused(real: Callable[..., Awaitable[Any]]) -> tuple[Any, asyncio.Event, asyncio.Event]:
    """``real`` that, when called, says so (``reached``) and waits for ``go`` first."""
    reached, go = asyncio.Event(), asyncio.Event()

    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        reached.set()
        await go.wait()
        return await real(*args, **kwargs)

    return wrapper, reached, go


def source(tmp_path: Path, number: str) -> Path:
    return write_jsonl(tmp_path / f"ulan-{number}.jsonl", ulan_person(number, f"Painter {number}"))


async def unload(world: World, settings: Any) -> Any:
    engine = load_engine(settings)
    try:
        async with engine.connect() as connection:
            return await service_module.unload(connection, "ulan", settings=settings)
    finally:
        await engine.dispose()


async def outcome(task: Awaitable[Any]) -> str:
    try:
        await task
    except SidecarError as error:
        assert error.code == REBUILD_RUNNING
        return "refused"
    return "proceeded"


@pytest.mark.parametrize("operation", ["load", "unload"])
@pytest.mark.parametrize("first", ["sidecar_locked", "rebuild_committed"])
async def test_a_sidecar_load_and_a_rebuild_never_overlap(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    operation: str,
    first: str,
) -> None:
    """Item 45, both interleavings: the sidecar holds its lock when the rebuild, having committed
    ``exporting``, looks for it; or the rebuild has committed ``exporting`` and waits to look
    while the sidecar takes its lock and reads ``qlever_rebuild``. Exactly one proceeds."""
    settings = world.settings.model_copy(update={"sidecar_dir": tmp_path / "sidecars"})
    world.settings = settings
    await world.publish("Interlock Irving")
    await world.sync()
    if operation == "unload":
        await ingest("ulan", source(tmp_path, "500000001"), "v1", settings=settings)

    def sidecar() -> Any:
        if operation == "load":
            return ingest("ulan", source(tmp_path, "500000002"), "v2", settings=settings)
        return unload(world, settings)

    module = ingest_module if operation == "load" else service_module
    await world.request()
    if first == "sidecar_locked":
        wrapper, reached, go = paused(ingest_module.refuse_during_rebuild)
        monkeypatch.setattr(module, "refuse_during_rebuild", wrapper)
        side = asyncio.ensure_future(sidecar())
        await reached.wait()  # the dataset lock is held; qlever_rebuild not read yet
        state = await world.run()
        go.set()
        side_outcome = await outcome(side)
    else:
        wrapper, reached, go = paused(rebuild.sidecar_locks_held)
        monkeypatch.setattr(rebuild, "sidecar_locks_held", wrapper)
        running = asyncio.ensure_future(world.run())
        await reached.wait()  # the rebuild is about to look at the sidecar locks
        side_outcome = await outcome(sidecar())  # lock, read, done
        go.set()
        state = await running
    rebuild_proceeded = not (
        state.phase == RebuildPhase.FAILED
        and state.error is not None
        and state.error["code"] == rebuild.SIDECAR_BUSY
    )
    assert [rebuild_proceeded, side_outcome == "proceeded"].count(True) == 1, (
        state.phase,
        state.error,
        side_outcome,
    )
    if first == "sidecar_locked":
        assert not rebuild_proceeded and state.error is not None
        assert state.error["params"]["datasets"] == ["ulan"]
        assert state.name is not None and world.control.stops() == []
    else:
        assert rebuild_proceeded and state.phase == RebuildPhase.SWAPPED
        assert side_outcome == "refused"


class Crash(Exception):
    """A crash of the process (not a ``RebuildError``: the phase stays)."""


async def test_a_rebuild_resumed_in_exporting_looks_for_sidecar_locks_again(
    world: World, monkeypatch: pytest.MonkeyPatch, db_url: str
) -> None:
    """Item 45 across a crash (review of #279): the process dies after it committed
    ``exporting`` and before it looked for sidecar locks. A load that took its lock and read
    ``requested`` goes on, so the resumed rebuild must look again before it exports; it used
    to export next to the running load."""
    await world.publish("Resumed Ruiz")
    await world.sync()
    await world.request()
    loader = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        # A sidecar load that began while the rebuild was still `requested`: it holds its lock.
        assert await loader.fetchval(
            "SELECT pg_try_advisory_lock($1, hashtext($2))", ingest_module.SIDECAR_LOCK, "ulan"
        )
        real = rebuild.sidecar_locks_held

        async def dying(conn: Any) -> Any:
            monkeypatch.setattr(rebuild, "sidecar_locks_held", real)
            raise Crash

        monkeypatch.setattr(rebuild, "sidecar_locks_held", dying)
        with pytest.raises(Crash):
            await world.run()
        assert (await world.state()).phase == RebuildPhase.EXPORTING  # committed, not checked
        state = await world.run()
    finally:
        await loader.close()
    assert state.phase == RebuildPhase.FAILED
    assert state.error is not None and state.error["code"] == rebuild.SIDECAR_BUSY
    assert state.error["params"]["datasets"] == ["ulan"]
    assert [call for call in world.control.calls if call[0] in ("build", "start")] == []
    assert (await world.active()).generation == 0


async def test_a_bulk_load_blocks_the_rebuild_and_the_swap(world: World) -> None:
    await world.publish("Bulk Burke")
    await world.sync()
    try:
        await world.conn.execute(
            "INSERT INTO sync_state (key, value) VALUES ($1, to_jsonb(now()::text))",
            BOOTSTRAP_REWRITE_SINCE,
        )
        await world.request()
        state = await world.run()
        assert state.phase == RebuildPhase.FAILED
        assert state.error is not None and state.error["code"] == rebuild.BULK_LOAD
        assert state.name is None and world.control.calls == []  # it never left requested
        await world.conn.execute("DELETE FROM sync_state WHERE key = $1", BOOTSTRAP_REWRITE_SINCE)
        # A load that starts while the rebuild replays blocks its swap.
        state = await world.to_phase(RebuildPhase.REPLAYING)
        await world.conn.execute(
            "INSERT INTO sync_state (key, value) VALUES ($1, to_jsonb(now()::text))",
            BOOTSTRAP_REWRITE_SINCE,
        )
        state = await world.run()
        assert state.phase == RebuildPhase.FAILED
        assert state.error is not None and state.error["code"] == rebuild.BULK_LOAD
        assert (await world.active()).generation == 0
        assert world.control.stops() == [("stop", state.name, state.port)]
    finally:
        await world.conn.execute("DELETE FROM sync_state WHERE key = $1", BOOTSTRAP_REWRITE_SINCE)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("localhost", 0))
        port: int = sock.getsockname()[1]
        return port


async def test_build_index_refuses_once_a_managed_index_exists(
    world: World, tmp_path: Path
) -> None:
    export = tmp_path / "export.nq.gz"
    export.write_bytes(b"")

    def build() -> Any:
        return build_index(
            export,
            settings=world.settings,
            index_dir=tmp_path / "index",
            port=free_port(),
            watermark=0,
        )

    await world.publish("Build Index")
    await world.sync()
    await world.request()  # a rebuild that is not terminal
    with pytest.raises(IndexBuildError, match="rebuild is in phase 'requested'"):
        await asyncio.to_thread(build)
    assert (await world.run()).phase == RebuildPhase.SWAPPED
    await world.retire_previous()  # terminal, but qlever_active exists
    assert (await world.state()).terminal
    with pytest.raises(IndexBuildError, match="qlever_active exists"):
        await asyncio.to_thread(build)
    assert not (tmp_path / "index").exists()
