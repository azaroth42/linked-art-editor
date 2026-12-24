"""One rebuild at a time, resumable; servers and directories (Step 2.18, contract §5 tests
40-48; §3.9 items 35-38, §3.10 items 39-44)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from lae.bootstrap import export as export_module
from lae.bootstrap import index as index_module
from lae.bootstrap.common import asyncpg_dsn
from lae.bootstrap.index import IndexStopped, run_qlever_index, stop_command
from lae.sync import rebuild, rebuild_jobs
from lae.sync.active import parse_previous
from lae.sync.control import QLeverControl
from lae.sync.rebuild import (
    QLEVER_REBUILD_LOCK,
    RebuildError,
    RebuildPhase,
    RebuildStoppedError,
    remove_rebuild_path,
)
from tests.sync.conftest import snapshot_tables
from tests.sync.rebuild_support import BLUE_PORT, GREEN_PORTS, World


async def test_only_one_rebuild_runs(world: World, db_url: str) -> None:

    await world.publish("Lone Lowry")
    await world.sync()
    assert (await world.rebuild()).phase == RebuildPhase.SWAPPED
    state = await world.state()
    holder = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        assert await holder.fetchval("SELECT pg_try_advisory_lock($1)", QLEVER_REBUILD_LOCK)
        before = await snapshot_tables(world.conn)
        calls = list(world.control.calls)
        attempts = {
            "run_rebuild": world.run(),
            "rollback": rebuild.rollback(
                world.conn, world.settings, world.control, actor=None, make_client=world.make
            ),
            "stop_previous": rebuild.stop_previous(
                world.conn, world.control, now=world.clock() + timedelta(days=1)
            ),
            "abandon": rebuild.abandon(world.conn, world.settings, world.control, actor=None),
        }
        for name, attempt in attempts.items():
            with pytest.raises(RebuildError) as raised:
                await attempt
            assert raised.value.code == rebuild.BUSY, name
            assert raised.value.params["rebuild_id"] == state.id, name
        assert await snapshot_tables(world.conn) == before
        assert world.control.calls == calls
    finally:
        await holder.close()
    # A second request while one is not terminal: LAE-QLEVER-001 (409 at the endpoint).
    await world.retire_previous()
    await world.request()
    with pytest.raises(RebuildError) as raised:
        await world.request()
    assert raised.value.code == rebuild.BUSY and rebuild.HTTP_STATUS[rebuild.BUSY] == 409


class Crash(Exception):
    """A crash of the process (not a ``RebuildError``: the phase stays)."""


def _crash_export(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    real = export_module.export_nt

    async def crashing(out: Path, **kwargs: Any) -> Any:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"partial")  # noqa: ASYNC240
        Path(f"{out}.meta.json").write_text("{}")  # noqa: ASYNC240
        monkeypatch.setattr(export_module, "export_nt", real)
        raise Crash

    monkeypatch.setattr(export_module, "export_nt", crashing)


def _crash_build(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    real = world.control.build

    def crashing(export: Path, index_dir: Path, name: str, **kwargs: Any) -> Any:
        index_dir.mkdir(parents=True)
        (index_dir / "partial.index").write_text("half")
        monkeypatch.setattr(world.control, "build", real)
        raise Crash

    monkeypatch.setattr(world.control, "build", crashing)


def _crash_start(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    real = world.control.start

    def crashing(index_dir: Path, name: str, port: int) -> None:
        real(index_dir, name, port)  # the server runs; the process dies before recording
        monkeypatch.setattr(world.control, "start", real)
        raise Crash

    monkeypatch.setattr(world.control, "start", crashing)


def _crash_replay(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    real = rebuild._replay_pass

    async def crashing(conn: Any, green: Any, state: Any) -> Any:
        monkeypatch.setattr(rebuild, "_replay_pass", real)
        await real(conn, green, state)
        raise Crash

    monkeypatch.setattr(rebuild, "_replay_pass", crashing)


CRASHES = {
    RebuildPhase.EXPORTING: _crash_export,
    RebuildPhase.BUILDING: _crash_build,
    RebuildPhase.STARTING: _crash_start,
    RebuildPhase.REPLAYING: _crash_replay,
}


@pytest.mark.parametrize("phase", list(CRASHES))
async def test_an_interrupted_rebuild_resumes_at_each_phase(
    world: World, monkeypatch: pytest.MonkeyPatch, phase: RebuildPhase
) -> None:
    records = [(await world.publish("Resume Ross"))[0]]
    await world.sync()
    state = await world.to_phase(phase)
    records.append((await world.publish("Resume Later"))[0])
    CRASHES[phase](monkeypatch, world)
    with pytest.raises(Crash):
        await world.run()
    assert (await world.state()).phase == phase  # the phase stays
    records.append((await world.publish("Resume After Crash"))[0])
    state = await world.run()
    assert state.phase == RebuildPhase.SWAPPED
    assert state.dir is not None and state.name is not None
    assert [call[1:] for call in world.control.starts()] == [(state.dir, state.name, state.port)]
    builds = [call for call in world.control.calls if call[0] == "build"]
    assert {call[2] for call in builds} == {state.dir}
    assert not (Path(state.dir) / "partial.index").exists()  # the partial build was removed
    await world.sync()
    await world.assert_exact(await world.active_store(), records)


async def test_a_crash_between_the_build_and_its_record_builds_again_from_the_export(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Item 36 (review of #279): the process dies after ``qlever index`` succeeded and before
    ``starting`` was recorded. The resumed ``building`` phase builds again, so the export must
    still be there: it is removed only once ``starting`` is recorded (it used to be removed
    first, and the resumed build then had no input)."""
    records = [(await world.publish("Built Bower"))[0]]
    await world.sync()
    await world.to_phase(RebuildPhase.BUILDING)
    real = rebuild._commit_phase

    async def dying(conn: Any, state: Any, **changes: Any) -> Any:
        if changes.get("phase") == RebuildPhase.STARTING:
            monkeypatch.setattr(rebuild, "_commit_phase", real)
            raise Crash
        return await real(conn, state, **changes)

    monkeypatch.setattr(rebuild, "_commit_phase", dying)
    with pytest.raises(Crash):
        await world.run()
    state = await world.state()
    assert state.phase == RebuildPhase.BUILDING and state.export is not None
    export = Path(state.export["path"])
    assert export.is_file()  # noqa: ASYNC240
    records.append((await world.publish("Built After Crash"))[0])
    state = await world.run()
    assert state.phase == RebuildPhase.SWAPPED
    assert not export.exists()  # noqa: ASYNC240  (removed once `starting` was recorded)
    assert Path(f"{export}.meta.json").is_file()  # noqa: ASYNC240
    assert len(world.control.starts()) == 1
    await world.sync()
    await world.assert_exact(await world.active_store(), records)


@pytest.mark.parametrize(
    ("version", "other"),
    [("EXPANDER_VERSION", rebuild.EXPANDER_VERSION + 1), ("SEARCH_VERSION", "2.1")],
)
async def test_a_resume_with_another_version_fails_and_cleans_up(
    world: World, monkeypatch: pytest.MonkeyPatch, version: str, other: Any
) -> None:
    first, _ = await world.publish("Deployed Dean")
    await world.sync()
    state = await world.to_phase(RebuildPhase.REPLAYING)  # green started
    assert world.control.serving(state.name or "", state.port or 0)
    monkeypatch.setattr(rebuild, version, other)  # a deploy
    blue_before = len(world.blue)
    state = await world.run()
    assert state.phase == RebuildPhase.FAILED
    assert state.error is not None and state.error["code"] == rebuild.VERSION_CHANGED
    assert world.control.stops() == [("stop", state.name, state.port)]
    assert state.dir is not None and not Path(state.dir).exists()  # noqa: ASYNC240
    assert await world.conn.fetchval("SELECT 1 FROM sync_state WHERE key = 'qlever_active'") is None
    assert len(world.blue) == blue_before
    await world.assert_exact(world.blue, [first])


async def test_stop_requested_leaves_the_phase_and_terminates_only_its_own_subprocess(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The state machine: a stop asked during the build leaves the phase; the next run resumes.
    await world.publish("Stopped Stone")
    await world.sync()
    stop = {"asked": False}
    real = world.control.build

    def build(export: Path, index_dir: Path, name: str, **kwargs: Any) -> Any:
        summary = real(export, index_dir, name, **kwargs)
        stop["asked"] = True
        return summary

    monkeypatch.setattr(world.control, "build", build)
    await world.request()
    state = await world.run(should_stop=lambda: stop["asked"])
    assert state.phase == RebuildPhase.STARTING
    assert world.control.stops() == [] and world.control.starts() == []
    state = await world.run()
    assert state.phase == RebuildPhase.SWAPPED

    # The subprocess: run_qlever_index terminates the command it started (its own session),
    # never another process; QLeverControl answers RebuildStoppedError.
    script = tmp_path / "fake_qlever.py"
    script.write_text(
        "import os, sys, time\n"
        "open(os.path.join(os.getcwd(), 'pid'), 'w').write(str(os.getpid()))\n"
        "time.sleep(120)\n"
    )
    monkeypatch.setattr(
        index_module, "qlever_command", lambda *args: [sys.executable, str(script), *args]
    )
    sibling = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])  # noqa: ASYNC220
    try:
        export = tmp_path / "export.nq.gz"
        export.write_bytes(b"")
        polls = {"count": 0}

        def should_stop() -> bool:
            polls["count"] += 1
            return (tmp_path / "index" / "pid").exists()

        with pytest.raises(IndexStopped):
            run_qlever_index(
                export,
                tmp_path / "index",
                "lae-test",
                access_token=None,
                should_stop=should_stop,
                poll_s=0.05,
            )
        pid = int((tmp_path / "index" / "pid").read_text())
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        assert sibling.poll() is None  # the other process runs on
        control = QLeverControl(world.settings)
        with pytest.raises(RebuildStoppedError):
            control.build(export, tmp_path / "index2", "lae-test", should_stop=should_stop)
    finally:
        sibling.kill()
        sibling.wait()


async def test_servers_are_stopped_only_by_name_and_port_and_only_if_managed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await world.publish("Stop Stokes")
    await world.sync()
    first = await world.rebuild()
    await world.retire_previous()  # blue: legacy, never stopped
    assert world.control.stops() == []
    previous = parse_previous(
        json.loads(
            await world.conn.fetchval(
                "SELECT value::text FROM sync_state WHERE key = 'qlever_previous'"
            )
        )
    )
    assert not previous.managed and previous.stopped_at is not None
    assert BLUE_PORT in world.control.stores  # still running
    await world.sync()
    second = await world.rebuild()
    await world.retire_previous()
    assert world.control.stops() == [("stop", first.name, first.port)]
    assert second.port != first.port
    # QLeverControl runs exactly stop_command(name, port).
    commands: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", run)
    control = QLeverControl(world.settings)
    control.stop("lae-r20261204T000000000000Z", 7101)
    assert commands == [stop_command("lae-r20261204T000000000000Z", 7101)]
    command = commands[0]
    assert "--cmdline-regex" in command and "--name" in command
    regex = command[command.index("--cmdline-regex") + 1]
    assert re.escape("lae-r20261204T000000000000Z") in regex and "-p 7101 " in regex


async def test_an_occupied_green_port_is_left_alone(world: World) -> None:
    await world.publish("Occupied Orme")
    await world.sync()
    world.control.occupied.add(GREEN_PORTS[0])  # something else answers there
    state = await world.rebuild()
    assert state.phase == RebuildPhase.FAILED and state.port == GREEN_PORTS[0]
    assert state.error is not None and state.error["code"] == rebuild.PORT_TAKEN
    assert world.control.stops() == [] and world.control.starts() == []


async def test_directories_are_removed_only_inside_the_data_dir_and_two_generations_back(
    world: World, tmp_path: Path
) -> None:
    settings = world.settings
    assert settings.qlever_data_dir is not None
    data = settings.qlever_data_dir
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    escape = data / "r20260101T000000000000Z"
    escape.symlink_to(outside)
    stranger = tmp_path / "r20260101T000000000001Z"  # a rebuild-like name outside the data dir
    stranger.mkdir()
    unnamed = data / "owners-index"  # inside, but not a rebuild's name
    unnamed.mkdir()
    for path in (escape, stranger, unnamed):
        with pytest.raises(ValueError):
            remove_rebuild_path(path, settings, protected=())
    assert (outside / "keep").exists() and stranger.exists() and unnamed.exists()
    escape.unlink()

    await world.publish("Dirs Dale")
    await world.sync()
    dirs = []
    for _ in range(3):
        state = await world.rebuild()
        assert state.phase == RebuildPhase.SWAPPED and state.dir is not None
        dirs.append(Path(state.dir))
        with pytest.raises(ValueError):  # the active index's directory is protected
            remove_rebuild_path(Path(state.dir), settings, protected=(state.dir,))
        await world.retire_previous()
        await world.sync()
    first, second, third = dirs
    assert not first.exists()  # two generations back at the third swap
    assert second.exists() and third.exists()  # the previous and the active index
    assert unnamed.exists()


async def test_the_previous_server_is_stopped_after_the_grace_and_the_rebuild_is_done(
    world: World,
) -> None:
    await world.publish("Grace Grey")
    await world.sync()
    first = await world.rebuild()
    await world.retire_previous()
    await world.sync()
    second = await world.rebuild()
    stored = parse_previous(
        json.loads(
            await world.conn.fetchval(
                "SELECT value::text FROM sync_state WHERE key = 'qlever_previous'"
            )
        )
    )
    due = rebuild._instant(stored.stop_after)
    assert due is not None
    before = due - timedelta(seconds=1)
    assert (await world.state()).phase == RebuildPhase.SWAPPED
    kept = await rebuild.stop_previous(world.conn, world.control, now=before)
    assert kept is not None and kept.stopped_at is None
    assert world.control.stops() == []
    assert (await world.state()).phase == RebuildPhase.SWAPPED
    assert world.control.serving(first.name or "", first.port or 0)
    # run_rebuild on a swapped rebuild before the grace: nothing either.
    assert (await world.run()).phase == RebuildPhase.SWAPPED
    assert world.control.stops() == []
    stopped = await rebuild.stop_previous(world.conn, world.control, now=due)
    assert stopped is not None and stopped.stopped_at is not None
    assert world.control.stops() == [("stop", first.name, first.port)]
    done = await world.state()
    assert done.phase == RebuildPhase.DONE and done.id == second.id
    assert [
        json.loads(row["after"])["state"]["phase"] for row in await world.audits("qlever.rebuild")
    ][-1] == "done"


async def test_a_dead_managed_active_index_is_restarted(world: World) -> None:
    await world.publish("Dead Dale")
    await world.sync()
    # A legacy active index is never started.
    del world.control.stores[BLUE_PORT]
    del world.control.names[BLUE_PORT]
    assert not await rebuild_jobs.restart_active(world.conn, world.settings, world.control)
    world.control.serve(BLUE_PORT, "owners-blue", world.blue)
    state = await world.rebuild()
    assert state.name is not None and state.port is not None
    assert not await rebuild_jobs.restart_active(world.conn, world.settings, world.control)
    world.control.stop(state.name, state.port)  # it died
    world.control.occupied.add(state.port)  # something else took its port
    assert not await rebuild_jobs.restart_active(world.conn, world.settings, world.control)
    world.control.occupied.discard(state.port)
    starts = len(world.control.starts())
    assert await rebuild_jobs.restart_active(world.conn, world.settings, world.control)
    assert world.control.starts()[starts:] == [("start", state.dir, state.name, state.port)]
    assert world.control.serving(state.name, state.port)
