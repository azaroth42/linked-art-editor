"""Blue/green QLever rebuilds: export, build, replay, swap, rollback (Step 2.18, ADR-0059).

Contract ``docs/contracts/2.18-qlever-blue-green.md`` (§2.4, §2.5, §3). "Blue" is the active
index when a rebuild starts, "green" the index it builds; ``W`` is the export watermark, ``R``
green's ``replayed_through`` at the swap.

**State.** ``sync_state.qlever_rebuild`` holds the ``RebuildState`` of the current or last
rebuild; each phase records its result (its own transaction, a row lock on that key) before the
next starts, so a run started on a non-terminal state continues where the last one stopped
(item 36): ``requested`` → ``exporting`` → ``building`` → ``starting`` → ``replaying`` →
``swapped`` → ``done``; ``failed`` and ``rolled_back`` are terminal too. One rebuild, rollback,
stop or abandon runs at a time: each holds the session advisory lock ``QLEVER_REBUILD_LOCK``
(``LAE-QLEVER-001`` when it is held). Until the swap commits a rebuild writes no ``sync_state``
key but ``qlever_rebuild``, sends nothing to blue and never writes ``outbox_events``, so a
failure before the swap leaves everything live as it was (item 5).

**The build.** Green is built from ``lae bootstrap export-nt`` alone (its settled watermark
``W``, published records only, the live sidecar graphs) into ``<LAE_QLEVER_DATA_DIR>/r<UTC
timestamp>`` with ``deploy/Qleverfile`` (text index included), name ``lae-r<timestamp>``, and
started with ``--persist-updates`` on the rebuild port the active index does not use. The
export file is removed once ``qlever index`` succeeded and ``starting`` is recorded (a run
that resumes in ``building`` needs it).

**Replay** (``replay_into_green``, one pass). ``H = settled_outbox_horizon()``; every event
with ``replayed_through < id <= H`` that is ``pending`` or ``done`` when its batch is read is
applied to green in id order, in batches planned like the worker's, translated with
``built_through = W`` (a record's first event after the build is a replace). ``replayed_through``
moves only after green acknowledged the batch it covers, and to ``H`` when the pass ends. An
event green rejects (confirmed with the probe, as the worker does) or cannot translate stops the
pass below it (``blocked_at``); after the swap the worker meets it with its own rules. Passes
repeat until one applied fewer than ``SWAP_READY_EVENTS`` events, or the replay has been
blocked for ``BLOCKED_SWAP_AFTER_S``, or ``REPLAY_BUDGET_S`` passed; then the green checks
(``check_green``), a settled horizon for the rollback watermark, and the swap.

**Swap** (``swap``): one ``READ COMMITTED`` transaction that locks the watermark row, then
``qlever_active``, ``qlever_previous`` and ``qlever_rebuild`` (the order every transaction
follows, item 17) and writes the new descriptor (generation + 1), the watermark ``R``, the
watermark time and ``bootstrap_*`` versions of the export, the previous index with its rollback
watermark ``min(B_s, H_s, P_s - 1)``, and phase ``swapped``; then ``NOTIFY outbox``. The worker
checks the generation in every recording transaction (``lae.sync.worker``), so nothing blue
acknowledges after the swap is recorded.

**Rollback** (``rollback``) is the swap in the other direction, to the immediate previous index
only, while it serves and while the sidecar datasets are as they were at the swap.
``stop_previous`` stops the previous server (by name and port, only if a rebuild started it) at
the first call after ``PREVIOUS_GRACE_S``. Servers are stopped only with
``lae.bootstrap.index.stop_command(name, port)`` through ``IndexControl`` and only directories
inside ``LAE_QLEVER_DATA_DIR`` named like a rebuild's are removed (items 39-44).
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import re
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal, Protocol
from uuid import UUID

import asyncpg
from uuid_utils.compat import uuid7

from lae.admin.audit import write_admin_audit_conn
from lae.bootstrap.common import (
    BOOTSTRAP_CONTEXT_VERSION,
    BOOTSTRAP_EXPANDER_VERSION,
    BOOTSTRAP_LOADED_AT,
    BOOTSTRAP_REWRITE_SINCE,
    QLEVER_INDEX_WATERMARK,
    QLEVER_INDEX_WATERMARK_TIME,
    BootstrapError,
    asyncpg_dsn,
)
from lae.db.models import OutboxEventStatus
from lae.logging import get_logger
from lae.rdf import EXPANDER_VERSION
from lae.rdf.search_form import SEARCH_NS, SEARCH_VERSION
from lae.settings import Settings
from lae.sparql import iri
from lae.sync.active import (
    ACTIVE_KEY,
    PREVIOUS_KEY,
    REBUILD_KEY,
    ActiveIndex,
    ClientMaker,
    PreviousIndex,
    access_token,
    client_for,
    index_of,
    parse_previous,
)
from lae.sync.events import EVENT_COLUMNS, event_from_row
from lae.sync.qlever_client import QLeverClient, QLeverError
from lae.sync.search_graph import read_search_version
from lae.sync.worker import (
    BATCH_SIZE,
    OUTBOX_CHANNEL,
    PROBE_UPDATE,
    UpdatesRefusedError,
    _plan,
    backoff_seconds,
    classify,
    confirm_rejection,
    redacted_body,
    search_written,
    watermark_value,
)

QLEVER_REBUILD_LOCK: Final = 0x1AE0_B1E5
"""Advisory lock: one rebuild, rollback, stop or abandon at a time (per database)."""
PREVIOUS_GRACE_S: Final = 600
"""The previous server keeps serving at least this long after a swap."""
SWAP_READY_EVENTS: Final = 200
"""A replay pass that applied fewer events than this ends the replay."""
BLOCKED_SWAP_AFTER_S: Final = 120
"""The replay blocked at one event this long: swap below it."""
REPLAY_BUDGET_S: Final = 3600
"""Replay longer than this: swap with what green has (or, unavailable that long, fail)."""
HORIZON_TIMEOUT_S: Final = 30.0
RETRY_AFTER_FAILURE_S: Final = 6 * 3600
"""The threshold trigger waits this long after a failed rebuild (a manual request does not)."""

BLOCKED_POLL_S: Final = 1.0
"""Pause between replay passes while blocked at an event."""
HORIZON_POLL_S: Final = 0.01
OUTPUT_TAIL_BYTES: Final = 64 * 1024
"""The end of ``qlever index``'s output kept in the ``qlever.rebuild`` audit entry."""
ERROR_BODY_CHARS: Final = 2000

EXPORT_WORKERS: int | None = None
"""Processes of the export, instead of the setting (``export_workers``); tests set 1."""
BUILD_NICE: Final = 10
"""How much lower the CPU priority of the export workers and of ``qlever index`` is than that of
the process running the rebuild, so that the live index goes first (issue #309). The server the
rebuild starts afterwards keeps the normal priority."""

REBUILD_NAME: Final = re.compile(r"r\d{8}T\d{12}Z")
"""Directory name of a rebuild: ``r`` and the UTC time it left ``requested`` (microseconds)."""
_REBUILD_FILE: Final = re.compile(r"(r\d{8}T\d{12}Z)\.nq\.gz(\.meta\.json|\.report\.jsonl)?")

# -- errors ------------------------------------------------------------------------------------

BUSY: Final = "LAE-QLEVER-001"
NOT_CONFIGURED: Final = "LAE-QLEVER-002"
PORT_TAKEN: Final = "LAE-QLEVER-003"
EXPORT_FAILED: Final = "LAE-QLEVER-004"
INDEX_FAILED: Final = "LAE-QLEVER-005"
GREEN_NOT_READY: Final = "LAE-QLEVER-006"
PROBE_REFUSED: Final = "LAE-QLEVER-007"
GREEN_UNAVAILABLE: Final = "LAE-QLEVER-008"
VERSION_CHANGED: Final = "LAE-QLEVER-009"
GENERATION_CHANGED: Final = "LAE-QLEVER-010"
SIDECAR_BUSY: Final = "LAE-QLEVER-011"
BULK_LOAD: Final = "LAE-QLEVER-012"
NO_DISK: Final = "LAE-QLEVER-013"
NO_ROLLBACK: Final = "LAE-QLEVER-014"
ABANDONED: Final = "LAE-QLEVER-015"

QLEVER_CODES: Final = (
    BUSY,
    NOT_CONFIGURED,
    PORT_TAKEN,
    EXPORT_FAILED,
    INDEX_FAILED,
    GREEN_NOT_READY,
    PROBE_REFUSED,
    GREEN_UNAVAILABLE,
    VERSION_CHANGED,
    GENERATION_CHANGED,
    SIDECAR_BUSY,
    BULK_LOAD,
    NO_DISK,
    NO_ROLLBACK,
    ABANDONED,
)
"""Every code of the ``LAE-QLEVER`` area (English text in ``frontend/public/locales``)."""

HTTP_STATUS: Final[Mapping[str, int]] = {BUSY: 409, NOT_CONFIGURED: 503, NO_ROLLBACK: 409}
"""The codes the admin endpoints answer with, and their status."""

logger = get_logger(__name__)


class RebuildError(Exception):
    """A rebuild, swap, rollback or stop cannot go on; ``code`` and ``params`` say why (§2.10)."""

    def __init__(self, code: str, **params: Any) -> None:
        super().__init__(f"{code} {json.dumps(params, default=str, sort_keys=True)}")
        self.code = code
        self.params = params

    def as_json(self) -> dict[str, Any]:
        return {"code": self.code, "params": _json(self.params)}


class RebuildStoppedError(Exception):
    """The rebuild was asked to stop (``should_stop``); its phase stays for the next run."""


class HorizonTimeoutError(TimeoutError):
    """``settled_outbox_horizon`` waited longer than its timeout (the pass is retried)."""


def _json(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


# -- the clock (tests patch these) ---------------------------------------------------------------


def utcnow() -> datetime:
    """The current time, timezone-aware UTC (tests patch it)."""
    return datetime.now(UTC)


async def pause(seconds: float) -> None:
    """Every sleep of the rebuild (tests patch it)."""
    await asyncio.sleep(seconds)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


# -- the state ---------------------------------------------------------------------------------


class RebuildPhase(StrEnum):
    """Where a rebuild is (§2.4)."""

    REQUESTED = "requested"
    EXPORTING = "exporting"
    BUILDING = "building"
    STARTING = "starting"
    REPLAYING = "replaying"
    SWAPPED = "swapped"
    DONE = "done"  # terminal
    FAILED = "failed"  # terminal
    ROLLED_BACK = "rolled_back"  # terminal


TERMINAL: Final = frozenset({RebuildPhase.DONE, RebuildPhase.FAILED, RebuildPhase.ROLLED_BACK})
BEFORE_SWAP: Final = frozenset(
    {
        RebuildPhase.REQUESTED,
        RebuildPhase.EXPORTING,
        RebuildPhase.BUILDING,
        RebuildPhase.STARTING,
        RebuildPhase.REPLAYING,
    }
)
SIDECAR_BLOCKING: Final = frozenset(
    {
        RebuildPhase.EXPORTING,
        RebuildPhase.BUILDING,
        RebuildPhase.STARTING,
        RebuildPhase.REPLAYING,
    }
)
"""The phases in which a sidecar load or unload is refused (``LAE-SIDECAR-015``, §2.7)."""

Trigger = Literal["threshold", "manual"]


@dataclass(frozen=True, slots=True)
class RebuildState:
    """The JSON of ``sync_state.qlever_rebuild``."""

    id: str  # uuid7
    phase: RebuildPhase
    trigger: Trigger
    requested_by: str | None  # users.id
    reason: str | None
    from_generation: int  # the active generation when the rebuild left REQUESTED
    name: str | None  # green, fixed when it left REQUESTED
    port: int | None
    dir: str | None
    export: dict[str, Any] | None  # watermark, snapshot_at, context/expander versions, ...
    replayed_through: int | None  # contract §3.2 item 8
    blocked_at: int | None
    blocked_since: str | None
    error: dict[str, Any] | None  # {"code": "LAE-QLEVER-0xx", "params": {...}}
    requested_at: str
    started_at: str | None
    updated_at: str
    finished_at: str | None

    @property
    def terminal(self) -> bool:
        return self.phase in TERMINAL

    @property
    def watermark(self) -> int:
        """``W``, the export watermark (after the export)."""
        assert self.export is not None
        return int(self.export["watermark"])

    def as_json(self) -> dict[str, Any]:
        value = dataclasses.asdict(self)
        value["phase"] = self.phase.value
        return value

    @classmethod
    def from_json(cls, value: Any) -> RebuildState:
        """Parse a stored value; ``ValueError`` if it is not a ``RebuildState``."""
        if not isinstance(value, dict):
            raise ValueError(f"sync_state.{REBUILD_KEY} is not an object")
        fields = {field.name for field in dataclasses.fields(cls)}
        if set(value) != fields:
            raise ValueError(f"sync_state.{REBUILD_KEY} has other keys: {sorted(value)}")
        return cls(**{**value, "phase": RebuildPhase(value["phase"])})


class IndexControl(Protocol):
    """The seam between the state machine and qlever-control (``lae.sync.control``)."""

    def build(
        self,
        export: Path,
        index_dir: Path,
        name: str,
        *,
        should_stop: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """``qlever index`` of ``export`` into ``index_dir``; raises ``RebuildError``."""
        ...

    def start(self, index_dir: Path, name: str, port: int) -> None:
        """Start the index; return when ``/ping`` answers (``RebuildError`` otherwise)."""
        ...

    def stop(self, name: str, port: int) -> None:
        """Stop exactly the server of ``name`` on ``port`` (``stop_command(name, port)``)."""
        ...

    def serving(self, name: str, port: int) -> bool:
        """Whether a ``qlever-server -i <name> ... -p <port>`` answers."""
        ...

    def port_in_use(self, port: int) -> bool:
        """Whether anything accepts connections on ``port``."""
        ...


# -- sync_state reads and writes ------------------------------------------------------------------


async def _value(conn: asyncpg.Connection, key: str, *, lock: str = "") -> Any:
    raw: str | None = await conn.fetchval(
        f"SELECT value::text FROM sync_state WHERE key = $1{lock}", key
    )
    return None if raw is None else json.loads(raw)


async def _put(conn: asyncpg.Connection, key: str, value: Any) -> None:
    await conn.execute(
        "INSERT INTO sync_state (key, value) VALUES ($1, $2::jsonb) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        key,
        json.dumps(value, default=str),
    )


async def _put_or_delete(conn: asyncpg.Connection, key: str, value: Any) -> None:
    """Write ``value``; ``None`` removes the key (it was absent when recorded)."""
    if value is None:
        await conn.execute("DELETE FROM sync_state WHERE key = $1", key)
    else:
        await _put(conn, key, value)


async def read_state(conn: asyncpg.Connection) -> RebuildState | None:
    """The stored ``RebuildState``, or ``None``."""
    value = await _value(conn, REBUILD_KEY)
    return None if value is None else RebuildState.from_json(value)


async def read_previous(conn: asyncpg.Connection) -> PreviousIndex | None:
    """The stored ``PreviousIndex``, or ``None``."""
    value = await _value(conn, PREVIOUS_KEY)
    return None if value is None else parse_previous(value)


async def _commit_phase(
    conn: asyncpg.Connection, state: RebuildState, **changes: Any
) -> RebuildState:
    """One transaction: the row lock on ``qlever_rebuild``, then the new state (§2.4).

    Raises ``RebuildError(BUSY)`` when the stored rebuild is another one (abandoned and
    replaced).
    """
    new = dataclasses.replace(state, **changes, updated_at=_iso(utcnow()))
    async with conn.transaction():
        stored = await _value(conn, REBUILD_KEY, lock=" FOR UPDATE")
        if not isinstance(stored, dict) or stored.get("id") != state.id:
            raise RebuildError(BUSY, rebuild_id=_field(stored, "id"), phase=_field(stored, "phase"))
        await _put(conn, REBUILD_KEY, new.as_json())
    return new


def _field(value: Any, name: str) -> Any:
    return value.get(name) if isinstance(value, dict) else None


# -- the settled horizon -----------------------------------------------------------------------

_SEQUENCE_VALUE: Final = (
    "SELECT coalesce(pg_sequence_last_value("
    "pg_get_serial_sequence('outbox_events', 'id')::regclass), 0)"
)
_WRITERS: Final = (
    "SELECT DISTINCT virtualtransaction FROM pg_locks "
    "WHERE locktype = 'relation' AND relation = 'outbox_events'::regclass "
    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
    "AND mode = 'RowExclusiveLock' AND pid IS DISTINCT FROM pg_backend_pid()"
)
_STILL_OPEN: Final = (
    "SELECT count(*) FROM pg_locks WHERE locktype = 'virtualxid' AND virtualxid = ANY($1::text[])"
)


async def settled_outbox_horizon(
    conn: asyncpg.Connection, *, timeout_s: float = HORIZON_TIMEOUT_S
) -> int:
    """An id every event at or below which is committed or never will be (§3.2 item 6).

    Reads the identity sequence of ``outbox_events.id``, then the virtual transactions of the
    other sessions holding ``ROW EXCLUSIVE`` on the table (every insert takes it before it draws
    an id, and keeps it until it ends), and returns the value once none of those transactions
    is still present (ADR-0055 item 3's method). No lock is taken, so publishing is never held
    up. Raises ``HorizonTimeoutError`` after ``timeout_s``.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    value = int(await conn.fetchval(_SEQUENCE_VALUE))
    writers = [row[0] for row in await conn.fetch(_WRITERS) if row[0] is not None]
    while writers:
        if not await conn.fetchval(_STILL_OPEN, writers):
            break
        if loop.time() >= deadline:
            raise HorizonTimeoutError(
                f"transactions {writers} held outbox_events open for more than {timeout_s} s"
            )
        await asyncio.sleep(HORIZON_POLL_S)
    return value


# -- requests ----------------------------------------------------------------------------------


def new_state(trigger: Trigger, actor: UUID | None, reason: str | None) -> RebuildState:
    """A rebuild in phase ``requested``."""
    now = _iso(utcnow())
    return RebuildState(
        id=str(uuid7()),
        phase=RebuildPhase.REQUESTED,
        trigger=trigger,
        requested_by=None if actor is None else str(actor),
        reason=reason,
        from_generation=0,
        name=None,
        port=None,
        dir=None,
        export=None,
        replayed_through=None,
        blocked_at=None,
        blocked_since=None,
        error=None,
        requested_at=now,
        started_at=None,
        updated_at=now,
        finished_at=None,
    )


def _busy(stored: Any) -> RebuildError:
    return RebuildError(BUSY, rebuild_id=_field(stored, "id"), phase=_field(stored, "phase"))


async def _previous_serving(conn: asyncpg.Connection) -> bool:
    previous = await _value(conn, PREVIOUS_KEY)
    return isinstance(previous, dict) and previous.get("stopped_at") is None


async def request_rebuild(
    conn: asyncpg.Connection, *, trigger: Trigger, actor: UUID | None, reason: str | None
) -> RebuildState:
    """Write a new rebuild in phase ``requested`` (endpoint, command line, trigger; item 35).

    Under the ``qlever_rebuild`` row lock and only when the stored state is terminal or absent;
    the threshold trigger also requires the previous index absent or stopped. Writes the audit
    entry ``qlever.rebuild_requested`` in the same transaction. Raises ``RebuildError(BUSY)``.
    """
    state = new_state(trigger, actor, reason)
    async with conn.transaction():
        stored = await _value(conn, REBUILD_KEY, lock=" FOR UPDATE")
        if stored is not None:
            try:
                current = RebuildState.from_json(stored)
            except (ValueError, TypeError):
                current = None
            if current is None or not current.terminal:
                raise _busy(stored)
        if trigger == "threshold" and await _previous_serving(conn):
            raise RebuildError(BUSY, rebuild_id=_field(stored, "id"), phase="previous_serving")
        if stored is None:  # no row to lock: the insert decides between concurrent requests
            inserted = await conn.fetchval(
                "INSERT INTO sync_state (key, value) VALUES ($1, $2::jsonb) "
                "ON CONFLICT (key) DO NOTHING RETURNING key",
                REBUILD_KEY,
                json.dumps(state.as_json()),
            )
            if inserted is None:
                raise _busy(await _value(conn, REBUILD_KEY))
        else:  # the row is locked FOR UPDATE above
            await _put(conn, REBUILD_KEY, state.as_json())
        await write_admin_audit_conn(
            conn,
            actor_id=actor,
            action="qlever.rebuild_requested",
            target=state.id,
            after={"trigger": trigger, "reason": reason},
        )
    logger.info("qlever_rebuild_requested", rebuild_id=state.id, trigger=trigger)
    return state


async def threshold_due(
    conn: asyncpg.Connection, *, delta: int | None, threshold: int, now: datetime
) -> bool:
    """The trigger rule of item 48 (the delta is the active index's ``qlever_delta_triples``)."""
    if delta is None or delta <= threshold:
        return False
    stored = await _value(conn, REBUILD_KEY)
    if stored is not None:
        try:
            current = RebuildState.from_json(stored)
        except (ValueError, TypeError):
            return False
        if not current.terminal:
            return False
        finished = _instant(current.finished_at)
        if (
            current.phase == RebuildPhase.FAILED
            and finished is not None
            and now - finished < timedelta(seconds=RETRY_AFTER_FAILURE_S)
        ):
            return False
    return not await _previous_serving(conn)


# -- configuration and paths -------------------------------------------------------------------


def configuration_missing(settings: Settings) -> list[str]:
    """The settings a rebuild needs and lacks (``LAE-QLEVER-002``; §2.9)."""
    missing = []
    if settings.qlever_data_dir is None:
        missing.append("LAE_QLEVER_DATA_DIR")
    if settings.qlever_rebuild_ports is None:
        missing.append("LAE_QLEVER_REBUILD_PORTS")
    if not access_token(settings):
        missing.append("LAE_QLEVER_ACCESS_TOKEN")
    return missing


def check_configured(settings: Settings) -> None:
    """Raise ``RebuildError(NOT_CONFIGURED)`` unless rebuilds are configured."""
    missing = configuration_missing(settings)
    if missing:
        raise RebuildError(NOT_CONFIGURED, missing=missing)


def data_dir(settings: Settings) -> Path:
    assert settings.qlever_data_dir is not None
    return settings.qlever_data_dir.resolve()


def export_path(settings: Settings, name: str) -> Path:
    """The export file of the rebuild whose directory is ``name``."""
    return data_dir(settings) / f"{name}.nq.gz"


def _owned(path: Path, settings: Settings) -> bool:
    """Whether ``path`` is a rebuild's directory or file directly inside the data directory.

    A symlink is never owned (its target may be anywhere), and the resolved path must be a
    child of the resolved data directory (item 41).
    """
    if settings.qlever_data_dir is None or path.is_symlink():
        return False
    resolved = path.resolve()
    if resolved.parent != data_dir(settings):
        return False
    return bool(REBUILD_NAME.fullmatch(resolved.name) or _REBUILD_FILE.fullmatch(resolved.name))


def remove_rebuild_path(path: Path, settings: Settings, *, protected: Sequence[str | None]) -> None:
    """Remove a rebuild's directory or file; never anything else (item 41).

    Refuses (``ValueError``) a path that is not ``_owned`` or is the active or previous index's
    directory (``protected``). A missing path is fine.
    """
    kept = {Path(item).resolve() for item in protected if item}
    if not _owned(path, settings) or path.resolve() in kept:
        raise ValueError(f"{path} is not a rebuild directory this step may remove")
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _remove_rebuild(settings: Settings, name: str, protected: Sequence[str | None]) -> str | None:
    """Remove a rebuild's directory and export files; the error text if one could not be."""
    root = data_dir(settings)
    paths = [root / name, *(root / f"{name}.nq.gz{suffix}" for suffix in ("", ".meta.json"))]
    paths.append(root / f"{name}.nq.gz.report.jsonl")
    problems = []
    for path in paths:
        try:
            remove_rebuild_path(path, settings, protected=protected)
        except (OSError, ValueError) as error:
            problems.append(f"{path}: {error}")
    if problems:
        logger.error("qlever_rebuild_cleanup_failed", problems=problems)
        return "; ".join(problems)[:ERROR_BODY_CHARS]
    return None


def green_index(state: RebuildState, settings: Settings) -> ActiveIndex:
    """The descriptor green gets at the swap (generation ``from_generation + 1``)."""
    assert state.name and state.port and state.dir and state.export is not None
    url = f"http://{settings.qlever_rebuild_host}:{state.port}"
    return ActiveIndex(
        generation=state.from_generation + 1,
        url=url,
        update_url=url,
        name=state.name,
        port=state.port,
        dir=state.dir,
        managed=True,
        built_through=state.watermark,
        snapshot_at=state.export.get("snapshot_at"),
        context_version=state.export.get("context_version"),
        expander_version=state.export.get("expander_version"),
        rebuild_id=state.id,
        swapped_at=None,
    )


# -- the advisory lock -------------------------------------------------------------------------


async def _try_lock(conn: asyncpg.Connection) -> bool:
    got: bool = await conn.fetchval("SELECT pg_try_advisory_lock($1)", QLEVER_REBUILD_LOCK)
    return got


async def _unlock(conn: asyncpg.Connection) -> None:
    with contextlib.suppress(Exception):
        await conn.execute("SELECT pg_advisory_unlock($1)", QLEVER_REBUILD_LOCK)


@contextlib.asynccontextmanager
async def rebuild_lock(conn: asyncpg.Connection) -> Any:
    """Hold ``QLEVER_REBUILD_LOCK`` on ``conn`` for the block; ``RebuildError(BUSY)`` if held."""
    if not await _try_lock(conn):
        raise _busy(await _value(conn, REBUILD_KEY))
    try:
        yield
    finally:
        await _unlock(conn)


# -- the audit ---------------------------------------------------------------------------------


def _output_tail(state: RebuildState) -> str | None:
    if not state.dir:
        return None
    path = Path(state.dir) / "qlever-index-command-output.txt"
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - OUTPUT_TAIL_BYTES))
            return handle.read().decode("utf-8", "replace")
    except OSError:
        return None


async def _audit_finished(conn: asyncpg.Connection, state: RebuildState, tail: str | None) -> None:
    """The ``qlever.rebuild`` entry at the end of every rebuild (item 49)."""
    await write_admin_audit_conn(
        conn,
        actor_id=None,
        action="qlever.rebuild",
        target=state.id,
        after={
            "state": state.as_json(),
            "build": (state.export or {}).get("build"),
            "output_tail": tail,
        },
    )


# -- failure -----------------------------------------------------------------------------------


async def _protected_dirs(conn: asyncpg.Connection, settings: Settings) -> list[str | None]:
    """The directories of the active and the previous index (never removed)."""
    dirs: list[str | None] = []
    with contextlib.suppress(Exception):
        dirs.append(index_of(await _value(conn, ACTIVE_KEY), settings).dir)
    with contextlib.suppress(Exception):
        previous = await read_previous(conn)
        dirs.append(previous.dir if previous is not None else None)
    return dirs


async def _fail(
    conn: asyncpg.Connection,
    settings: Settings,
    control: IndexControl,
    state: RebuildState,
    error: RebuildError,
) -> RebuildState:
    """End ``state`` in ``failed``: green stopped (if serving), its files removed (item 37)."""
    tail = _output_tail(state)
    params = dict(error.params)
    if state.name and state.port:
        with contextlib.suppress(Exception):
            if await asyncio.to_thread(control.serving, state.name, state.port):
                await asyncio.to_thread(control.stop, state.name, state.port)
    if state.dir and settings.qlever_data_dir is not None:
        problem = _remove_rebuild(
            settings, Path(state.dir).name, await _protected_dirs(conn, settings)
        )
        if problem is not None:
            params["cleanup"] = problem
    failed = RebuildError(error.code, **params)
    now = _iso(utcnow())
    new = await _commit_phase(
        conn, state, phase=RebuildPhase.FAILED, error=failed.as_json(), finished_at=now
    )
    await _audit_finished(conn, new, tail)
    logger.error("qlever_rebuild_failed", rebuild_id=state.id, code=error.code, params=params)
    return new


# -- the phases --------------------------------------------------------------------------------


def _check_versions(state: RebuildState, settings: Settings) -> None:
    """``LAE-QLEVER-009`` when the code's expander, context or search version is not the export's.

    An export made before the search triples existed has no search version, which is another one.
    """
    if state.export is None:
        return
    current = {
        "expander_version": EXPANDER_VERSION,
        "context_version": settings.context_version,
        "search_version": SEARCH_VERSION,
    }
    export = {key: state.export.get(key) for key in current}
    if export != current:
        raise RebuildError(VERSION_CHANGED, export=export, current=current)


def _directory_bytes(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())


SIDECAR_LOCK_KEY: Final = 0x51DE_CA12
"""``lae.sidecar.ingest.SIDECAR_LOCK`` (not imported: the sidecar modules import this one)."""


async def sidecar_locks_held(conn: asyncpg.Connection) -> list[str]:
    """The sidecar datasets whose advisory lock some session holds (item 45)."""
    from lae.db.models import SIDECAR_DATASET_IDS

    rows = await conn.fetch(
        "SELECT d.id FROM unnest($2::text[]) AS d(id) WHERE EXISTS ("
        " SELECT 1 FROM pg_locks l WHERE l.locktype = 'advisory' AND l.granted"
        " AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())"
        " AND l.objsubid = 2 AND l.classid = $1::bigint::oid"
        " AND l.objid = (hashtext(d.id)::bigint & 4294967295)::oid)"
        " ORDER BY d.id",
        SIDECAR_LOCK_KEY,
        list(SIDECAR_DATASET_IDS),
    )
    return [row[0] for row in rows]


async def _leave_requested(
    conn: asyncpg.Connection, settings: Settings, state: RebuildState
) -> RebuildState:
    """``requested`` → ``exporting`` (item 36).

    The sidecar check of item 45 follows this commit as the first step of ``_export``, so a
    run that resumes in ``exporting`` makes it too.
    """
    check_configured(settings)
    if await _value(conn, BOOTSTRAP_REWRITE_SINCE) is not None:
        raise RebuildError(BULK_LOAD, reason="bulk_load_unfinished")
    active = index_of(await _value(conn, ACTIVE_KEY), settings)
    root = data_dir(settings)
    root.mkdir(parents=True, exist_ok=True)
    needed = 0
    if active.managed and active.dir:
        size = await asyncio.to_thread(_directory_bytes, Path(active.dir))
        needed = int(settings.qlever_rebuild_disk_factor * size)
    free = (await asyncio.to_thread(shutil.disk_usage, root)).free
    if free < needed:
        raise RebuildError(NO_DISK, free=free, needed=needed)
    if await _previous_serving(conn):
        logger.info("qlever_rebuild_waits_for_previous", rebuild_id=state.id)
        return state  # green's port is the previous index's: wait until it is stopped
    assert settings.qlever_rebuild_ports is not None
    ports = settings.qlever_rebuild_ports
    port = ports[1] if active.port == ports[0] else ports[0]
    stamp = utcnow().strftime("%Y%m%dT%H%M%S%f") + "Z"
    now = _iso(utcnow())
    state = await _commit_phase(
        conn,
        state,
        phase=RebuildPhase.EXPORTING,
        from_generation=active.generation,
        name=f"lae-r{stamp}",
        port=port,
        dir=str(root / f"r{stamp}"),
        started_at=now,
    )
    logger.info("qlever_rebuild_started", rebuild_id=state.id, name=state.name, port=port)
    return state


def export_workers(settings: Settings) -> int:
    """Worker processes of a rebuild's export: ``LAE_QLEVER_REBUILD_EXPORT_WORKERS``, else half
    the CPUs (at least 1), so that the live index on the same host keeps the others."""
    return settings.qlever_rebuild_export_workers or max(1, (os.cpu_count() or 1) // 2)


async def _export(
    conn: asyncpg.Connection, settings: Settings, state: RebuildState
) -> RebuildState:
    """``exporting`` → ``building``: a fresh export of this rebuild (§3.1 items 1-4).

    First the sidecar check of item 45: ``exporting`` is committed, so a load or unload that
    takes its lock from now on refuses; one that holds its lock read an earlier phase and goes
    on, and the rebuild fails (``LAE-QLEVER-011``). The check is made here and not where the
    phase is committed so that a run resuming in ``exporting`` (the process died between the
    commit and the check) makes it as well.
    """
    from lae.bootstrap.export import export_nt

    busy = await sidecar_locks_held(conn)  # after the commit of `exporting`: item 45
    if busy:
        raise RebuildError(SIDECAR_BUSY, datasets=busy)
    assert state.dir is not None
    name = Path(state.dir).name
    out = export_path(settings, name)
    protected = await _protected_dirs(conn, settings)
    for suffix in ("", ".meta.json", ".report.jsonl"):  # a partial export of an earlier run
        remove_rebuild_path(Path(f"{out}{suffix}"), settings, protected=protected)
    try:
        summary = await export_nt(
            out,
            settings=settings,
            workers=EXPORT_WORKERS or export_workers(settings),
            progress_every=0,
            nice=BUILD_NICE,
        )
    except (BootstrapError, OSError) as error:
        raise RebuildError(EXPORT_FAILED, detail=str(error)[:ERROR_BODY_CHARS]) from error
    export = {
        key: summary[key]
        for key in (
            "watermark",
            "snapshot_at",
            "context_version",
            "expander_version",
            "records",
            "bytes",
            "search_version",
            "search_records",
            "search_triples",
        )
    }
    export["path"] = str(out)
    return await _commit_phase(
        conn,
        state,
        phase=RebuildPhase.BUILDING,
        export=export,
        replayed_through=int(summary["watermark"]),
    )


async def _build(
    conn: asyncpg.Connection,
    settings: Settings,
    control: IndexControl,
    state: RebuildState,
    should_stop: Callable[[], bool],
) -> RebuildState:
    """``building`` → ``starting``: ``qlever index`` in this rebuild's emptied directory.

    The export file is removed only after ``starting`` is recorded: a run that resumes in
    ``building`` builds again and needs it (item 36).
    """
    assert state.dir is not None and state.name is not None and state.export is not None
    index_dir = Path(state.dir)
    remove_rebuild_path(index_dir, settings, protected=await _protected_dirs(conn, settings))
    export = Path(state.export["path"])
    summary = await asyncio.to_thread(
        control.build, export, index_dir, state.name, should_stop=should_stop
    )
    state = await _commit_phase(
        conn,
        state,
        phase=RebuildPhase.STARTING,
        export={**state.export, "build": _json(summary)},
    )
    _remove_export(state, settings)
    return state


def _remove_export(state: RebuildState, settings: Settings) -> None:
    """Remove the export file of a rebuild whose index is built (its ``.meta.json`` and report
    stay; item 41). Best effort: a file left behind goes with the rebuild's directory later."""
    if state.export is None or not state.export.get("path"):
        return
    try:
        remove_rebuild_path(Path(state.export["path"]), settings, protected=())
    except (OSError, ValueError) as error:
        logger.warning("qlever_export_not_removed", rebuild_id=state.id, error=str(error)[:500])


async def _start(control: IndexControl, state: RebuildState) -> None:
    """Green serving: kept if it is this rebuild's server, started if its port is free."""
    assert state.dir is not None and state.name is not None and state.port is not None
    if await asyncio.to_thread(control.serving, state.name, state.port):
        return
    if await asyncio.to_thread(control.port_in_use, state.port):
        raise RebuildError(PORT_TAKEN, port=state.port)
    await asyncio.to_thread(control.start, Path(state.dir), state.name, state.port)


# -- replay ------------------------------------------------------------------------------------

_REPLAY_ROWS: Final = (
    f"SELECT {EVENT_COLUMNS} FROM outbox_events "
    "WHERE id > $1 AND id <= $2 AND status::text = ANY($3::text[]) ORDER BY id LIMIT $4"
)
_REPLAYED_STATUSES: Final = [OutboxEventStatus.PENDING.value, OutboxEventStatus.DONE.value]


def _refused(error: UpdatesRefusedError, green: QLeverClient) -> RebuildError:
    return RebuildError(
        PROBE_REFUSED, status=error.status, body=redacted_body(error.body, green)[:500]
    )


async def _blocked(
    conn: asyncpg.Connection, state: RebuildState, event_id: int, reason: str
) -> RebuildState:
    """The pass stops below ``event_id`` (item 9); nothing is written to ``outbox_events``."""
    since = state.blocked_since if state.blocked_at == event_id else _iso(utcnow())
    logger.warning("qlever_replay_blocked", rebuild_id=state.id, event_id=event_id, error=reason)
    return await _commit_phase(
        conn,
        state,
        replayed_through=max(state.replayed_through or 0, event_id - 1),
        blocked_at=event_id,
        blocked_since=since,
    )


async def _replay_pass(
    conn: asyncpg.Connection, green: QLeverClient, state: RebuildState
) -> tuple[RebuildState, int]:
    """One pass of item 7; returns the new state and the number of events applied.

    Raises a ``QLeverError`` that ``classify`` calls ``unavailable`` (nothing recorded for the
    batch in flight), ``RebuildError(PROBE_REFUSED)`` and ``HorizonTimeoutError``.
    """
    built_through = state.watermark
    after = state.replayed_through if state.replayed_through is not None else built_through
    horizon = await settled_outbox_horizon(conn)
    applied = 0
    while True:
        rows = await conn.fetch(_REPLAY_ROWS, after, horizon, _REPLAYED_STATUSES, BATCH_SIZE)
        if not rows:
            break
        try:
            with_search = await search_written(conn, green)  # green's own version, never blue's
        except UpdatesRefusedError as error:
            raise _refused(error, green) from error
        plan = await _plan(
            conn, [event_from_row(row) for row in rows], built_through, with_search=with_search
        )
        if plan.head_error is not None:
            return await _blocked(conn, state, plan.events[0].id, str(plan.head_error)), applied
        text = plan.text
        if text:
            try:
                await green.update(text)
            except QLeverError as error:
                if classify(error) == "unavailable":
                    raise
                state, done, blocked = await _one_by_one(conn, green, state, plan)
                applied += done
                if blocked:
                    return state, applied
                after = state.replayed_through or after
                continue
        # Written only now that green acknowledged the batch (item 8).
        state = await _commit_phase(conn, state, replayed_through=plan.events[-1].id)
        applied += len(plan.events)
        after = plan.events[-1].id
    if (state.replayed_through or 0) < horizon or state.blocked_at is not None:
        state = await _commit_phase(
            conn,
            state,
            replayed_through=max(state.replayed_through or 0, horizon),
            blocked_at=None,
            blocked_since=None,
        )
    return state, applied


async def _one_by_one(
    conn: asyncpg.Connection, green: QLeverClient, state: RebuildState, plan: Any
) -> tuple[RebuildState, int, bool]:
    """A rejected batch: its events alone, in order; the first rejected alone is confirmed."""
    applied = 0
    single = len(plan.events) == 1
    for event, update in zip(plan.events, plan.texts, strict=True):
        if update:
            rejected = single  # a batch of one was already sent alone
            if not single:
                try:
                    await green.update(update)
                except QLeverError as error:
                    if classify(error) == "unavailable":
                        raise
                    rejected = True
            if rejected:
                try:
                    again = await confirm_rejection(conn, green, update)
                except UpdatesRefusedError as error:
                    raise _refused(error, green) from error
                if again is not None:
                    reason = f"HTTP {again.status}: {redacted_body(again.body, green)[:200]}"
                    return await _blocked(conn, state, event.id, reason), applied, True
        state = await _commit_phase(conn, state, replayed_through=event.id)
        applied += 1
    return state, applied, False


async def replay_into_green(
    conn: asyncpg.Connection, green: QLeverClient, state: RebuildState
) -> RebuildState:
    """One replay pass into green (§3.2 items 6-9); returns the new state."""
    new, _ = await _replay_pass(conn, green, state)
    return new


ASK_QUERY: Final = "ASK {}"
TEXT_QUERY: Final = (
    "PREFIX ql: <http://qlever.cs.uni-freiburg.de/builtin-functions/>\n"
    'SELECT ?s WHERE { ?t ql:contains-word "laertes" . ?t ql:contains-entity ?s } LIMIT 1'
)
"""The text-index check. ``ql:contains-word`` is paired with ``ql:contains-entity``: QLever
0.6.0 answers a lone ``?t ql:contains-word "w"`` for a word the index lacks with HTTP 500 (an
assertion in ``IdTable.h``), found by the integration test; with the entity it answers empty.
It shows that text queries answer, not that a text index exists: a server started without ``-t``
answers it empty too. The start shows that: ``qlever start`` passes ``-t`` (``deploy/Qleverfile``)
and the server then refuses to start without the text index files (``docs/questions.md``, Step
2.18 item 14)."""
COUNT_QUERY: Final = "SELECT (COUNT(*) AS ?c) WHERE { ?s ?p ?o }"


SEARCH_COUNT_QUERY: Final = (
    f"SELECT (COUNT(?s) AS ?n) WHERE {{ ?s {iri(SEARCH_NS + 'record')} ?c }}"
)
"""How many records have search triples."""
SEARCH_RANGE_QUERY: Final = (
    f"SELECT ?s WHERE {{ ?s {iri(SEARCH_NS + 'word')} ?w . "
    'FILTER(?w >= "a" && ?w < "a\uffff") } LIMIT 1'
)
"""A prefix range over the words, as a search for an unfinished word asks."""


async def _ask_green(green: QLeverClient, check: str, sparql: str) -> list[dict[str, Any]]:
    try:
        return await green.query(sparql)
    except QLeverError as error:
        raise RebuildError(
            GREEN_NOT_READY, check=check, detail=redacted_body(str(error), green)[:500]
        ) from error


async def check_loaded(green: QLeverClient, state: RebuildState) -> None:
    """Green as built, before any event is replayed: as many records have search triples as the
    export wrote (contract 2.20d §3.3 (b)). The replay adds and removes records, so the numbers
    are comparable only here. Raises ``RebuildError`` (``GREEN_NOT_READY``, check ``search``).
    """
    rows = await _ask_green(green, "search", SEARCH_COUNT_QUERY)
    count = rows[0].get("n") if len(rows) == 1 else None
    expected = (state.export or {}).get("search_records")
    if count != expected:
        raise RebuildError(
            GREEN_NOT_READY,
            check="search",
            detail=f"{count} records have search triples, the export wrote {expected}",
        )


async def check_green(green: QLeverClient, state: RebuildState) -> None:
    """The green checks of item 11 (``/ping`` is ``IndexControl.serving``, made just before).

    ``ASK {}``; a ``ql:contains-word`` query answers without error (the text index exists); the
    index has the export's search version, and a prefix range over the search words answers
    (contract 2.20d §3.3; the number of records is ``check_loaded``'s); the index holds more than
    that version if the export had records; ``PROBE_UPDATE`` acknowledged. Raises
    ``RebuildError`` (``GREEN_NOT_READY`` with the check, ``PROBE_REFUSED``).
    """

    async def ask(check: str, sparql: str) -> list[dict[str, Any]]:
        return await _ask_green(green, check, sparql)

    await ask("ask", ASK_QUERY)
    await ask("text", TEXT_QUERY)
    try:
        version = await read_search_version(green)
    except QLeverError as error:
        raise RebuildError(
            GREEN_NOT_READY, check="search", detail=redacted_body(str(error), green)[:500]
        ) from error
    expected = (state.export or {}).get("search_version")
    if version is None or version != expected:
        raise RebuildError(
            GREEN_NOT_READY,
            check="search",
            detail=f"the index has search version {version}, the export {expected}",
        )
    await ask("search", SEARCH_RANGE_QUERY)
    rows = await ask("count", COUNT_QUERY)
    count = rows[0].get("c") if len(rows) == 1 else None
    if not isinstance(count, int) or isinstance(count, bool):
        raise RebuildError(GREEN_NOT_READY, check="count", detail=repr(rows)[:500])
    if count <= 1 and (state.export or {}).get("records", 0) > 0:
        raise RebuildError(
            GREEN_NOT_READY, check="count", detail="the index holds nothing but its search version"
        )
    try:
        await green.update(PROBE_UPDATE)
    except QLeverError as error:
        if classify(error) == "unavailable":
            raise RebuildError(
                GREEN_NOT_READY, check="probe", detail=redacted_body(str(error), green)[:500]
            ) from error
        raise RebuildError(
            PROBE_REFUSED, status=error.status, body=redacted_body(error.body, green)[:500]
        ) from error


async def _replay(
    conn: asyncpg.Connection,
    settings: Settings,
    control: IndexControl,
    state: RebuildState,
    green: QLeverClient,
    should_stop: Callable[[], bool],
) -> RebuildState:
    """``replaying`` → ``swapped``: passes until item 10 says swap, the checks, the swap."""
    started = utcnow()
    outages = 0
    unavailable_since: datetime | None = None
    while True:
        if should_stop():
            raise RebuildStoppedError
        _check_versions(state, settings)
        try:
            state, applied = await _replay_pass(conn, green, state)
        except HorizonTimeoutError as error:
            logger.warning("qlever_replay_horizon_timeout", rebuild_id=state.id, error=str(error))
            await pause(BLOCKED_POLL_S)
            continue
        except QLeverError as error:
            if classify(error) != "unavailable":
                raise
            outages += 1
            unavailable_since = unavailable_since or utcnow()
            if (utcnow() - unavailable_since).total_seconds() > REPLAY_BUDGET_S:
                raise RebuildError(
                    GREEN_UNAVAILABLE, detail=redacted_body(str(error), green)[:500]
                ) from error
            logger.warning("qlever_replay_unavailable", rebuild_id=state.id, consecutive=outages)
            await pause(backoff_seconds(outages))
            continue
        outages, unavailable_since = 0, None
        over_budget = (utcnow() - started).total_seconds() >= REPLAY_BUDGET_S
        if state.blocked_at is not None:
            since = _instant(state.blocked_since) or utcnow()
            if over_budget or (utcnow() - since).total_seconds() >= BLOCKED_SWAP_AFTER_S:
                break
            await pause(BLOCKED_POLL_S)
            continue
        if applied < SWAP_READY_EVENTS or over_budget:
            break
    assert state.name is not None and state.port is not None
    if not await asyncio.to_thread(control.serving, state.name, state.port):
        raise RebuildError(GREEN_NOT_READY, check="ping", detail="green does not answer /ping")
    await check_green(green, state)
    rollback_horizon = await settled_outbox_horizon(conn)
    await swap(conn, settings, state, rollback_horizon=rollback_horizon)
    stored = await read_state(conn)
    assert stored is not None
    return stored


# -- the swap ------------------------------------------------------------------------------------


async def _sidecar_rows(conn: asyncpg.Connection) -> list[tuple[str, str | None, str]]:
    rows = await conn.fetch(
        "SELECT id, version, status::text AS status FROM sidecar_datasets ORDER BY id"
    )
    return [(row["id"], row["version"], row["status"]) for row in rows]


async def swap(
    conn: asyncpg.Connection, settings: Settings, state: RebuildState, *, rollback_horizon: int
) -> ActiveIndex:
    """Make green the active index: one transaction (§2.5, §3.4); returns the new descriptor.

    The locks are taken in the order watermark row, ``qlever_active``, ``qlever_previous``,
    ``qlever_rebuild``. A swap retried after its commit (the rebuild is ``swapped`` and the
    active index is its green) writes nothing and returns the stored descriptor; every check
    is made after all four locks are held, so the retry is recognised before the refusals.
    Raises ``RebuildError`` (``-010`` stale generation, ``-001`` previous still serving or
    another rebuild, ``-012`` bulk load, ``-009`` versions), writing nothing.
    """
    await conn.execute(
        "INSERT INTO sync_state (key, value) VALUES ($1, '0'::jsonb) ON CONFLICT (key) DO NOTHING",
        QLEVER_INDEX_WATERMARK,
    )
    async with conn.transaction():
        blue_watermark = watermark_value(
            await conn.fetchval(
                "SELECT value::text FROM sync_state WHERE key = $1 FOR UPDATE",
                QLEVER_INDEX_WATERMARK,
            )
        )
        active_value = await _value(conn, ACTIVE_KEY, lock=" FOR UPDATE")
        previous_value = await _value(conn, PREVIOUS_KEY, lock=" FOR UPDATE")
        stored = await _value(conn, REBUILD_KEY, lock=" FOR UPDATE")
        active = index_of(active_value, settings)
        if (
            _field(stored, "id") == state.id
            and _field(stored, "phase") == RebuildPhase.SWAPPED.value
            and active.rebuild_id == state.id
        ):
            return active  # the retry of a swap whose commit answer was lost (item 20)
        if active.generation != state.from_generation:
            raise RebuildError(
                GENERATION_CHANGED, expected=state.from_generation, found=active.generation
            )
        if isinstance(previous_value, dict) and previous_value.get("stopped_at") is None:
            raise RebuildError(BUSY, rebuild_id=state.id, phase="previous_serving")
        if _field(stored, "id") != state.id or _field(stored, "phase") != "replaying":
            raise _busy(stored)
        if await _value(conn, BOOTSTRAP_REWRITE_SINCE) is not None:
            raise RebuildError(BULK_LOAD, reason="bulk_load_unfinished")
        loaded_at = _instant(await _value(conn, BOOTSTRAP_LOADED_AT))
        snapshot_at = _instant((state.export or {}).get("snapshot_at"))
        if loaded_at is not None and (snapshot_at is None or loaded_at > snapshot_at):
            raise RebuildError(BULK_LOAD, reason="bulk_load_after_snapshot")
        _check_versions(state, settings)
        lowest_pending: int | None = await conn.fetchval(
            "SELECT min(id) FROM outbox_events WHERE status = 'pending'"
        )
        assert blue_watermark is not None  # inserted above if it was missing
        terms = [blue_watermark, rollback_horizon]
        if lowest_pending is not None:
            terms.append(lowest_pending - 1)
        now = utcnow()
        green = dataclasses.replace(green_index(state, settings), swapped_at=_iso(now))
        previous = PreviousIndex(
            **dataclasses.asdict(active),
            rollback_watermark=min(terms),
            rollback_watermark_time=await _value(conn, QLEVER_INDEX_WATERMARK_TIME),
            rollback_bootstrap={
                BOOTSTRAP_CONTEXT_VERSION: await _value(conn, BOOTSTRAP_CONTEXT_VERSION),
                BOOTSTRAP_EXPANDER_VERSION: await _value(conn, BOOTSTRAP_EXPANDER_VERSION),
            },
            sidecars=await _sidecar_rows(conn),
            stop_after=_iso(now + timedelta(seconds=PREVIOUS_GRACE_S)),
            stopped_at=None,
        )
        assert state.export is not None and state.replayed_through is not None
        await _put(conn, QLEVER_INDEX_WATERMARK, state.replayed_through)
        await _put(conn, QLEVER_INDEX_WATERMARK_TIME, state.export.get("snapshot_at"))
        await _put(conn, BOOTSTRAP_CONTEXT_VERSION, state.export.get("context_version"))
        await _put(conn, BOOTSTRAP_EXPANDER_VERSION, state.export.get("expander_version"))
        await _put(conn, ACTIVE_KEY, green.as_json())
        await _put(conn, PREVIOUS_KEY, dataclasses.asdict(previous))
        swapped = dataclasses.replace(
            state, phase=RebuildPhase.SWAPPED, updated_at=_iso(now), blocked_since=None
        )
        swapped = dataclasses.replace(swapped, blocked_at=None)
        await _put(conn, REBUILD_KEY, swapped.as_json())
        await write_admin_audit_conn(
            conn,
            actor_id=None,
            action="qlever.swap",
            target=state.id,
            before=active.as_json(),
            after={
                "active": green.as_json(),
                "watermark": state.replayed_through,
                "rollback_watermark": previous.rollback_watermark,
            },
        )
        await conn.execute("SELECT pg_notify($1, 'qlever_swap')", OUTBOX_CHANNEL)
    logger.info(
        "qlever_swapped",
        rebuild_id=state.id,
        generation=green.generation,
        url=green.url,
        watermark=state.replayed_through,
        blue_watermark=blue_watermark,
        rollback_watermark=previous.rollback_watermark,
    )
    old = parse_previous(previous_value) if isinstance(previous_value, dict) else None
    if old is not None and old.managed and old.dir and settings.qlever_data_dir is not None:
        # Two generations back: the index that was previous before this swap (item 41).
        _remove_rebuild(settings, Path(old.dir).name, (green.dir, previous.dir))
    return green


# -- rollback, stop, abandon ---------------------------------------------------------------------


async def _answers(
    previous: PreviousIndex,
    settings: Settings,
    control: IndexControl,
    make_client: ClientMaker | None,
) -> bool:
    """Whether the previous index answers: ``serving`` for a managed one, ``ASK {}`` else."""
    if previous.managed:
        assert previous.name is not None and previous.port is not None
        return await asyncio.to_thread(control.serving, previous.name, previous.port)
    index = previous.index()
    client = make_client(index) if make_client is not None else client_for(index, settings)
    try:
        await client.query(ASK_QUERY)
    except QLeverError:
        return False
    finally:
        if make_client is None:
            await client.aclose()
    return True


async def rollback(
    conn: asyncpg.Connection,
    settings: Settings,
    control: IndexControl,
    *,
    actor: UUID | None,
    make_client: ClientMaker | None = None,
) -> ActiveIndex:
    """Make the previous index active again (§2.5, §3.8); returns the new descriptor.

    Under ``QLEVER_REBUILD_LOCK``, one transaction with the swap's locks (watermark, active,
    previous, then ``qlever_rebuild``). Refuses with ``LAE-QLEVER-014`` (``reason``) unless the
    previous index exists, is not stopped, has a rollback watermark, answers, and the sidecar
    datasets are as they were at the swap; writes nothing then.
    """
    async with rebuild_lock(conn):
        await conn.execute(
            "INSERT INTO sync_state (key, value) VALUES ($1, '0'::jsonb) "
            "ON CONFLICT (key) DO NOTHING",
            QLEVER_INDEX_WATERMARK,
        )
        async with conn.transaction():
            current_watermark = await conn.fetchval(
                "SELECT value::text FROM sync_state WHERE key = $1 FOR UPDATE",
                QLEVER_INDEX_WATERMARK,
            )
            active = index_of(await _value(conn, ACTIVE_KEY, lock=" FOR UPDATE"), settings)
            previous_value = await _value(conn, PREVIOUS_KEY, lock=" FOR UPDATE")
            if previous_value is None:
                raise RebuildError(NO_ROLLBACK, reason="no_previous")
            previous = parse_previous(previous_value)
            if previous.stopped_at is not None:
                raise RebuildError(NO_ROLLBACK, reason="stopped")
            if previous.rollback_watermark is None:
                raise RebuildError(NO_ROLLBACK, reason="no_watermark")
            if [tuple(item) for item in previous.sidecars] != await _sidecar_rows(conn):
                raise RebuildError(NO_ROLLBACK, reason="sidecars_changed")
            if not await _answers(previous, settings, control, make_client):
                raise RebuildError(NO_ROLLBACK, reason="not_serving")
            stored = await _value(conn, REBUILD_KEY, lock=" FOR UPDATE")
            now = utcnow()
            restored = dataclasses.replace(
                previous.index(), generation=active.generation + 1, swapped_at=_iso(now)
            )
            replaced = PreviousIndex(
                **dataclasses.asdict(active),
                rollback_watermark=None,  # no roll-forward
                rollback_watermark_time=await _value(conn, QLEVER_INDEX_WATERMARK_TIME),
                rollback_bootstrap={
                    BOOTSTRAP_CONTEXT_VERSION: await _value(conn, BOOTSTRAP_CONTEXT_VERSION),
                    BOOTSTRAP_EXPANDER_VERSION: await _value(conn, BOOTSTRAP_EXPANDER_VERSION),
                },
                sidecars=await _sidecar_rows(conn),
                stop_after=_iso(now + timedelta(seconds=PREVIOUS_GRACE_S)),
                stopped_at=None,
            )
            await _put(conn, QLEVER_INDEX_WATERMARK, previous.rollback_watermark)
            await _put_or_delete(
                conn, QLEVER_INDEX_WATERMARK_TIME, previous.rollback_watermark_time
            )
            for key in (BOOTSTRAP_CONTEXT_VERSION, BOOTSTRAP_EXPANDER_VERSION):
                await _put_or_delete(conn, key, previous.rollback_bootstrap.get(key))
            await _put(conn, ACTIVE_KEY, restored.as_json())
            await _put(conn, PREVIOUS_KEY, dataclasses.asdict(replaced))
            rolled_back: RebuildState | None = None
            if _field(stored, "phase") == RebuildPhase.SWAPPED.value:
                rolled_back = dataclasses.replace(
                    RebuildState.from_json(stored),
                    phase=RebuildPhase.ROLLED_BACK,
                    updated_at=_iso(now),
                    finished_at=_iso(now),
                )
                await _put(conn, REBUILD_KEY, rolled_back.as_json())
            await write_admin_audit_conn(
                conn,
                actor_id=actor,
                action="qlever.rollback",
                target=str(restored.generation),
                before={"active": active.as_json(), "watermark": current_watermark},
                after={"active": restored.as_json(), "watermark": previous.rollback_watermark},
            )
            if rolled_back is not None:
                await _audit_finished(conn, rolled_back, None)
            await conn.execute("SELECT pg_notify($1, 'qlever_rollback')", OUTBOX_CHANNEL)
    logger.warning(
        "qlever_rolled_back",
        generation=restored.generation,
        url=restored.url,
        watermark=previous.rollback_watermark,
    )
    return restored


async def stop_previous(
    conn: asyncpg.Connection, control: IndexControl, *, now: datetime
) -> PreviousIndex | None:
    """Stop the previous server once its grace is over (§2.5, items 42 and 44).

    Under ``QLEVER_REBUILD_LOCK``. When ``qlever_previous`` is not stopped and ``now`` is at or
    after ``stop_after``: a managed server is stopped by name and port, an unmanaged one is left
    running; ``stopped_at`` is set either way; a ``swapped`` rebuild becomes ``done``. Returns
    the previous index as stored afterwards (``None`` without one).
    """
    async with rebuild_lock(conn):
        previous = await read_previous(conn)
        if previous is None or previous.stopped_at is not None:
            return previous
        due = _instant(previous.stop_after)
        if due is not None and now < due:
            return previous
        if previous.managed:
            assert previous.name is not None and previous.port is not None
            await asyncio.to_thread(control.stop, previous.name, previous.port)
        stopped = dataclasses.replace(previous, stopped_at=_iso(now))
        async with conn.transaction():
            await _value(conn, PREVIOUS_KEY, lock=" FOR UPDATE")
            stored = await _value(conn, REBUILD_KEY, lock=" FOR UPDATE")
            await _put(conn, PREVIOUS_KEY, dataclasses.asdict(stopped))
            done: RebuildState | None = None
            if _field(stored, "phase") == RebuildPhase.SWAPPED.value:
                done = dataclasses.replace(
                    RebuildState.from_json(stored),
                    phase=RebuildPhase.DONE,
                    updated_at=_iso(now),
                    finished_at=_iso(now),
                )
                await _put(conn, REBUILD_KEY, done.as_json())
            await write_admin_audit_conn(
                conn,
                actor_id=None,
                action="qlever.stop_previous",
                target=previous.name or previous.url,
                after={"managed": previous.managed, "port": previous.port, "stopped_at": _iso(now)},
            )
            if done is not None:
                await _audit_finished(conn, done, None)
    logger.info(
        "qlever_previous_stopped" if previous.managed else "qlever_previous_released",
        name=previous.name,
        port=previous.port,
        url=previous.url,
    )
    return stopped


async def abandon(
    conn: asyncpg.Connection, settings: Settings, control: IndexControl, *, actor: UUID | None
) -> RebuildState:
    """Give up the rebuild before its swap (``failed`` with ``LAE-QLEVER-015``; item 37).

    Under ``QLEVER_REBUILD_LOCK``. Green is stopped (if serving) and its files removed. A
    rebuild that swapped or ended is returned unchanged.
    """
    async with rebuild_lock(conn):
        state = await read_state(conn)
        if state is None:
            raise LookupError("no QLever rebuild was requested")
        if state.phase not in BEFORE_SWAP:
            return state
        failed = await _fail(
            conn, settings, control, state, RebuildError(ABANDONED, actor=str(actor))
        )
        await write_admin_audit_conn(
            conn,
            actor_id=actor,
            action="qlever.abandon",
            target=state.id,
            before={"phase": state.phase.value},
            after={"phase": failed.phase.value},
        )
        return failed


# -- the run -----------------------------------------------------------------------------------


async def _run_phases(
    conn: asyncpg.Connection,
    settings: Settings,
    control: IndexControl,
    state: RebuildState,
    should_stop: Callable[[], bool],
    make_client: ClientMaker,
) -> RebuildState:
    green: QLeverClient | None = None
    try:
        while not state.terminal:
            if should_stop():
                raise RebuildStoppedError
            if state.phase == RebuildPhase.REQUESTED:
                moved = await _leave_requested(conn, settings, state)
                if moved.phase == RebuildPhase.REQUESTED:
                    return moved  # waiting for the previous index to stop
                state = moved
                continue
            if state.phase == RebuildPhase.SWAPPED:
                await stop_previous(conn, control, now=utcnow())
                stored = await read_state(conn)
                assert stored is not None
                return stored
            _check_versions(state, settings)
            if state.phase == RebuildPhase.EXPORTING:
                state = await _export(conn, settings, state)
            elif state.phase == RebuildPhase.BUILDING:
                state = await _build(conn, settings, control, state, should_stop)
            elif state.phase == RebuildPhase.STARTING:
                _remove_export(state, settings)  # left by a run that died after the build
                await _start(control, state)
                green = green or make_client(green_index(state, settings))
                await check_loaded(green, state)
                state = await _commit_phase(conn, state, phase=RebuildPhase.REPLAYING)
            elif state.phase == RebuildPhase.REPLAYING:
                await _start(control, state)  # kept if serving, restarted if its port is free
                green = green or make_client(green_index(state, settings))
                state = await _replay(conn, settings, control, state, green, should_stop)
        return state
    finally:
        if green is not None:
            with contextlib.suppress(Exception):
                await green.aclose()


async def run_rebuild(
    settings: Settings,
    control: IndexControl,
    *,
    should_stop: Callable[[], bool] = lambda: False,
    make_client: ClientMaker | None = None,
) -> RebuildState:
    """Run (or resume) the stored rebuild to its next resting point (§2.4, §3.9).

    Takes ``QLEVER_REBUILD_LOCK`` on a connection of its own, held to the end (``LAE-QLEVER-001``
    when held), reads ``qlever_rebuild`` and continues from its phase. Returns after the swap
    (phase ``swapped``; ``stop_previous`` ends it later), when it waits for the previous index to
    stop (``requested``), when ``should_stop`` answers true (the phase stays), or at a terminal
    phase. A ``RebuildError`` before the swap ends the rebuild in ``failed`` (green stopped, its
    files removed); any other exception leaves the phase for the next run. ``make_client``
    builds green's client (tests). ``LookupError`` when nothing was ever requested.
    """
    make: ClientMaker = make_client or (lambda index: client_for(index, settings))
    conn = await asyncpg.connect(asyncpg_dsn(settings.database_url))
    try:
        if not await _try_lock(conn):
            raise _busy(await _value(conn, REBUILD_KEY))
        state = await read_state(conn)
        if state is None:
            raise LookupError("no QLever rebuild was requested")
        try:
            return await _run_phases(conn, settings, control, state, should_stop, make)
        except RebuildStoppedError:
            logger.info("qlever_rebuild_stopped", rebuild_id=state.id)
            stored = await read_state(conn)
            assert stored is not None
            return stored
        except RebuildError as error:
            stored = await read_state(conn)
            if stored is None or stored.id != state.id or stored.phase not in BEFORE_SWAP:
                raise
            return await _fail(conn, settings, control, stored, error)
    finally:
        with contextlib.suppress(Exception):
            await conn.close(timeout=5)
