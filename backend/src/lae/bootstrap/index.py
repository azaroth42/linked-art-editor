"""``lae bootstrap build-index``: build a QLever index from an export and start serving it.

Runs ``qlever index`` with ``deploy/Qleverfile`` (on-disk-compressed vocabulary, parallel
parsing, text index from literals, N-Quads input) in a fresh directory, then ``qlever start
--persist-updates`` so that the sync worker's updates survive restarts (spec §3.3). qlever-control
globs its input relative to the index directory and rejects absolute patterns ("Non-relative
patterns are unsupported", Spike S6 finding 4), so the export is symlinked into the directory.

When the server answers, ``sync_state`` gets ``qlever_index_watermark``, the highest outbox event
id the export reflects (from ``<file>.meta.json``, written by ``export-nt``): the sync worker
replays every later event. It also gets ``qlever_index_watermark_time``, the export's
``snapshot_at`` (``null`` when the metadata has none): autocomplete searches the ``entity_labels``
rows updated after it in Postgres, because QLever's text index never sees them (Step 1.13).
``bootstrap_context_version`` and ``bootstrap_expander_version`` are set to the versions the
export expanded with, because those produced the triples now in QLever (ADR-0007; ``lae bootstrap
load`` sets them first).

The server is left running. To stop it, match its index name and port (``qlever stop
--cmdline-regex``, as ``make down`` does); never run a bare ``qlever stop``, which stops every
QLever server on the machine.

**Step 2.18.** The two halves are ``run_qlever_index`` (the build, its output in
``<dir>/qlever-index-command-output.txt``, a subprocess the caller can stop) and
``start_qlever``; ``lae.sync.control.QLeverControl`` uses them for blue/green rebuilds.
``build_index`` behaves as before but refuses once ``sync_state.qlever_active`` exists or a
rebuild is not finished (``lae qlever rebuild`` then builds and swaps indexes; contract
``docs/contracts/2.18-qlever-blue-green.md`` §2.8).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import resource
import shlex
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

import asyncpg
import httpx

from lae.bootstrap.common import (
    BOOTSTRAP_CONTEXT_VERSION,
    BOOTSTRAP_EXPANDER_VERSION,
    QLEVER_INDEX_WATERMARK,
    QLEVER_INDEX_WATERMARK_TIME,
    asyncpg_dsn,
    set_sync_state,
)
from lae.bootstrap.export import meta_path
from lae.net.internal import internal_sync_client
from lae.settings import Settings

QLEVERFILE: Final = Path(__file__).resolve().parents[4] / "deploy" / "Qleverfile"
DEFAULT_NAME: Final = "lae"
"""Index name: ``[data] NAME`` of ``deploy/Qleverfile``."""
DEFAULT_PORT: Final = 7010
"""Port when neither ``--port`` nor ``LAE_QLEVER_URL`` gives one (``deploy/Qleverfile``)."""
READY_TIMEOUT_S: Final = 300.0
COUNT_QUERY: Final = "SELECT (COUNT(*) AS ?c) WHERE { ?s ?p ?o }"
ACCESS_TOKEN_ENV: Final = "LAE_QLEVER_ACCESS_TOKEN"
INPUT_FILES_ENV: Final = "QLEVER_INPUT_FILES"


class IndexBuildError(RuntimeError):
    """The index could not be built or served."""


def qlever_command(*args: str) -> list[str]:
    """``qlever --qleverfile deploy/Qleverfile <args>``."""
    return ["qlever", "--qleverfile", str(QLEVERFILE), *args]


def stop_command(name: str, port: int) -> list[str]:
    """The command that stops exactly the server of index ``name`` on ``port``, no other."""
    regex = rf"^\S*qlever-server -i {re.escape(name)} .*-p {port} "
    return qlever_command("stop", "--name", name, "--no-containers", "--cmdline-regex", regex)


def port_of(url: str | None) -> int | None:
    """The port of a QLever URL such as ``http://localhost:7010``, or ``None``."""
    if not url:
        return None
    return urlsplit(url).port


def port_in_use(port: int) -> bool:
    """True if something accepts TCP connections on ``localhost:port``."""
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def read_meta(nt: Path) -> dict[str, Any] | None:
    """The ``export-nt`` metadata written next to ``nt``, if there is one."""
    path = meta_path(nt)
    if not path.is_file():
        return None
    meta: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return meta


def sparql_count(port: int) -> int:
    """Run ``SELECT (COUNT(*) AS ?c) WHERE { ?s ?p ?o }`` and return the count."""
    with internal_sync_client(timeout=600) as client:
        response = client.post(
            f"http://localhost:{port}",
            data={"query": COUNT_QUERY},
            headers={"Accept": "application/sparql-results+json"},
        )
    response.raise_for_status()
    return int(response.json()["results"]["bindings"][0]["c"]["value"])


def _wait_until_ready(port: int, timeout_s: float) -> None:
    deadline = time.monotonic() + timeout_s
    with internal_sync_client(timeout=2) as client:
        while time.monotonic() < deadline:
            try:
                if client.get(f"http://localhost:{port}/ping").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
    raise IndexBuildError(f"QLever did not answer on port {port} within {timeout_s:.0f} s")


def children_peak_rss_gib() -> float:
    """Peak RSS of the largest finished child process (the index builder), in GiB."""
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return round(peak / (2**30 if sys.platform == "darwin" else 2**20), 2)


def _tail(text: bytes, lines: int = 20) -> str:
    return "\n".join(text.decode("utf-8", "replace").splitlines()[-lines:])


INDEX_OUTPUT: Final = "qlever-index-command-output.txt"
"""The whole output of ``qlever index``, in the index directory."""


class IndexStopped(IndexBuildError):  # noqa: N818  (a stop, not an error)
    """``run_qlever_index`` terminated its own ``qlever index`` because it was asked to stop."""


def _check_directory(index_dir: Path) -> None:
    if index_dir.exists() and any(index_dir.iterdir()):
        raise IndexBuildError(
            f"{index_dir} is not empty; build-index needs a fresh directory "
            "(a running server may be using the index in it)"
        )


def _prepare_directory(index_dir: Path, nt: Path) -> None:
    _check_directory(index_dir)
    index_dir.mkdir(parents=True, exist_ok=True)
    (index_dir / nt.name).symlink_to(nt)


def _environment(nt: Path | None, access_token: str | None) -> dict[str, str]:
    env = dict(os.environ)
    env.pop(INPUT_FILES_ENV, None)
    if nt is not None:
        env[INPUT_FILES_ENV] = nt.name
    env.pop(ACCESS_TOKEN_ENV, None)
    if access_token:
        env[ACCESS_TOKEN_ENV] = access_token
    return env


async def _record_state(database_url: str, values: dict[str, Any]) -> None:
    conn = await asyncpg.connect(asyncpg_dsn(database_url))
    try:
        await set_sync_state(conn, values)
    finally:
        await conn.close()


ACTIVE_KEY: Final = "qlever_active"
REBUILD_KEY: Final = "qlever_rebuild"
TERMINAL_PHASES: Final = frozenset({"done", "failed", "rolled_back"})
"""The ``qlever_rebuild`` phases after which no rebuild runs (``lae.sync.rebuild.RebuildPhase``)."""


async def managed_index_refusal(database_url: str) -> str | None:
    """Why ``build-index`` must not run: a managed index exists or a rebuild runs (else ``None``).

    Once ``sync_state.qlever_active`` exists the live index is the one ``lae qlever rebuild``
    built, and ``build-index`` would overwrite its watermark (Step 2.18 contract §2.8).
    """
    conn = await asyncpg.connect(asyncpg_dsn(database_url))
    try:
        rows = await conn.fetch(
            "SELECT key, value::text AS value FROM sync_state WHERE key = ANY($1::text[])",
            [ACTIVE_KEY, REBUILD_KEY],
        )
    finally:
        await conn.close()
    found = {row["key"]: json.loads(row["value"]) for row in rows}
    if ACTIVE_KEY in found:
        return "sync_state.qlever_active exists (a managed index is live): use lae qlever rebuild"
    rebuild = found.get(REBUILD_KEY)
    phase = rebuild.get("phase") if isinstance(rebuild, dict) else None
    if rebuild is not None and phase not in TERMINAL_PHASES:
        return f"a QLever rebuild is in phase {phase!r}: use lae qlever status / abandon"
    return None


def _terminate(process: subprocess.Popen[bytes], grace_s: float = 10.0) -> None:
    """End ``process`` and its children (its own session), never another process."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def run_qlever_index(
    nt: Path,
    index_dir: Path,
    name: str,
    *,
    access_token: str | None,
    should_stop: Callable[[], bool] = lambda: False,
    poll_s: float = 0.5,
    nice: int = 0,
) -> dict[str, Any]:
    """``qlever index`` of the export ``nt`` into the fresh directory ``index_dir``.

    The export is symlinked into the directory; the command's whole output goes to
    ``<index_dir>/qlever-index-command-output.txt``. ``should_stop`` is polled while it runs: when
    it answers true the command (and the ``qlever-index`` it started, in its own session) is
    terminated through its own process handle and ``IndexStopped`` is raised. Returns the build
    summary; raises ``IndexBuildError`` (with the last 20 lines of the output) on failure.
    ``nice`` runs the build at a CPU priority lower by that much (the POSIX ``nice`` command).
    """
    env = _environment(nt, access_token)
    _prepare_directory(index_dir, nt)
    output_path = index_dir / INDEX_OUTPUT
    command = qlever_command("index", "--name", name)
    if nice:
        command = ["nice", "-n", str(nice), *command]
    started = time.perf_counter()
    with output_path.open("wb") as output:
        process = subprocess.Popen(
            command,
            cwd=index_dir,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            while True:
                try:
                    returncode = process.wait(timeout=poll_s)
                    break
                except subprocess.TimeoutExpired:
                    if should_stop():
                        _terminate(process)
                        raise IndexStopped("qlever index was stopped (shutdown)") from None
        except BaseException:
            if process.poll() is None:
                _terminate(process)
            raise
    index_s = time.perf_counter() - started
    text = output_path.read_bytes()
    if returncode != 0:
        raise IndexBuildError(f"qlever index failed:\n{_tail(text)}")
    index_meta_file = index_dir / f"{name}.meta-data.json"
    index_meta = json.loads(index_meta_file.read_text()) if index_meta_file.is_file() else {}
    return {
        "index_seconds": round(index_s, 1),
        "triples_distinct": index_meta.get("num-triples", {}).get("normal"),
        "peak_rss_gib": children_peak_rss_gib(),
        "index_bytes": sum(
            p.stat().st_size for p in index_dir.iterdir() if p.is_file() and not p.is_symlink()
        ),
    }


def start_qlever(
    index_dir: Path,
    name: str,
    port: int,
    *,
    access_token: str | None,
    ready_timeout_s: float = READY_TIMEOUT_S,
) -> float:
    """``qlever start --persist-updates`` of the index in ``index_dir``; wait for ``/ping``.

    Returns the seconds until the server answered. Raises ``IndexBuildError``.
    """
    started = time.perf_counter()
    start = subprocess.run(
        qlever_command("start", "--name", name, "--port", str(port), "--persist-updates"),
        cwd=index_dir,
        env=_environment(None, access_token),
        capture_output=True,
        check=False,
    )
    if start.returncode != 0:
        raise IndexBuildError(f"qlever start failed:\n{_tail(start.stdout + start.stderr)}")
    _wait_until_ready(port, ready_timeout_s)
    return time.perf_counter() - started


def build_index(
    nt: Path,
    *,
    settings: Settings,
    index_dir: Path,
    name: str = DEFAULT_NAME,
    port: int | None = None,
    watermark: int | None = None,
    ready_timeout_s: float = READY_TIMEOUT_S,
) -> dict[str, Any]:
    """Build the index, start the server, record the watermark; return a summary.

    ``watermark`` overrides the one in ``<nt>.meta.json``; one of the two is required. ``port``
    defaults to the port of ``LAE_QLEVER_URL``, else 7010. Refuses once a managed index exists
    or a rebuild runs (``managed_index_refusal``). Raises ``IndexBuildError``.
    """
    nt = nt.resolve()
    if not nt.is_file():
        raise IndexBuildError(f"no such export: {nt}")
    meta = read_meta(nt)
    if watermark is None:
        if meta is None:
            raise IndexBuildError(
                f"{meta_path(nt)} not found: pass --watermark (the max outbox_events.id "
                "at the time of the export)"
            )
        watermark = int(meta["watermark"])
    port = port or port_of(settings.qlever_url) or DEFAULT_PORT
    if port_in_use(port):
        raise IndexBuildError(f"port {port} is already in use; stop that server or pick another")
    _check_directory(index_dir)
    refusal = asyncio.run(managed_index_refusal(settings.database_url))
    if refusal is not None:
        raise IndexBuildError(refusal)
    token = settings.qlever_access_token
    access_token = token.get_secret_value() if token is not None else None

    built = run_qlever_index(nt, index_dir, name, access_token=access_token)
    ready_s = start_qlever(
        index_dir, name, port, access_token=access_token, ready_timeout_s=ready_timeout_s
    )
    triples = sparql_count(port)

    state: dict[str, Any] = {
        QLEVER_INDEX_WATERMARK: watermark,
        QLEVER_INDEX_WATERMARK_TIME: meta.get("snapshot_at") if meta is not None else None,
    }
    if meta is not None:
        state[BOOTSTRAP_CONTEXT_VERSION] = meta["context_version"]
        state[BOOTSTRAP_EXPANDER_VERSION] = meta["expander_version"]
    asyncio.run(_record_state(settings.database_url, state))
    return {
        "stage": "build-index",
        "nt": str(nt),
        "nt_bytes": nt.stat().st_size,
        "dir": str(index_dir),
        "name": name,
        "port": port,
        "index_seconds": built["index_seconds"],
        "triples_distinct": built["triples_distinct"],
        "peak_rss_gib": built["peak_rss_gib"],
        "index_bytes": built["index_bytes"],
        "ready_seconds": round(ready_s, 1),
        "triples_served": triples,
        "update_access_token": access_token is not None,
        "sync_state": state,
        "stop_command": shlex.join(stop_command(name, port)),
    }
