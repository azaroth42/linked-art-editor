"""Test harness for ``lae.crdt``: records, users, a real server on a port, and a y-sync client.

``YClient`` speaks y-sync and awareness over a real WebSocket (``websockets``) with its own
``pycrdt.Doc``, the way ``y-websocket`` does in a browser: it sends sync step 1 on connect,
answers the server's step 1 with step 2, sends every local change as an update and applies what
it receives. ``running_server`` runs the real ASGI application under uvicorn on a free port.
"""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import struct
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

import itsdangerous
import pycrdt
import uvicorn
from pycrdt import (
    Doc,
    YMessageType,
    YSyncMessageType,
    create_awareness_message,
    create_sync_message,
    create_update_message,
    handle_sync_message,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from uuid_utils.compat import uuid7
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from lae.crdt import store
from lae.crdt.protocol import (
    MESSAGE_SYSTEM,
    decode_awareness,
    decode_state_vector,
    encode_awareness,
    frame_payload,
)
from lae.crdt.rooms import InMemoryRoomManager, Room, replay
from lae.crdt.server import create_crdt_app
from lae.db.models import CrdtDraft, CrdtUpdate, Record, RecordStatus
from lae.ids import record_uri
from lae.projection import ProjectionError, ops, project
from lae.projection.project import record_map
from lae.settings import Settings
from tests.crdt.canonical import canonical

INTERNAL_TOKEN = "test-internal-token"
SESSION_SECRET = "test-session-secret"
BASE_URI = "http://localhost:8000/id/"


def sample_record(uri: str) -> dict[str, Any]:
    """A small ``HumanMadeObject`` with a name and a statement (a ``Text``).

    Its ``_label`` is the one derived from its name (Step 1.19a), so a snapshot of the draft
    equals the projection of its document until the first name changes.
    """
    return {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": uri,
        "type": "HumanMadeObject",
        "_label": "First name",
        "identified_by": [{"type": "Name", "content": "First name"}],
        "referred_to_by": [{"type": "LinguisticObject", "content": "A statement"}],
    }


AAT = "http://vocab.getty.edu/aat/"
PRIMARY_NAME = {"id": f"{AAT}300404670", "type": "Type"}
ENGLISH = {"id": f"{AAT}300388277", "type": "Language"}
FRENCH = {"id": f"{AAT}300388306", "type": "Language"}


def bilingual_record(uri: str) -> dict[str, Any]:
    """A ``HumanMadeObject`` with an English and a French primary name, English first, and a
    stale stored ``_label`` (Step 1.19a: a snapshot derives it in the room's label language)."""
    return {
        "@context": "https://linked.art/ns/v1/linked-art.json",
        "id": uri,
        "type": "HumanMadeObject",
        "_label": "Stale label",
        "identified_by": [
            {
                "type": "Name",
                "content": "The Night Watch",
                "classified_as": [PRIMARY_NAME],
                "language": [ENGLISH],
            },
            {
                "type": "Name",
                "content": "La Ronde de nuit",
                "classified_as": [PRIMARY_NAME],
                "language": [FRENCH],
            },
        ],
    }


def sessions_of(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """A session factory on the test engine."""
    return async_sessionmaker(engine, expire_on_commit=False)


async def create_record(
    engine: AsyncEngine,
    *,
    version: int = 1,
    draft_epoch: int = 0,
    status: RecordStatus = RecordStatus.ACTIVE,
    data: Callable[[str], dict[str, Any]] = sample_record,
) -> tuple[UUID, str]:
    """Insert a record (committed) and return ``(id, uri)``; ``data(uri)`` is its JSON-LD."""
    record_id = uuid7()
    uri = record_uri(record_id, base_uri=BASE_URI)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        record = Record(
            id=record_id,
            uri=uri,
            type="HumanMadeObject",
            etag="W/1",
            data=data(uri),
            context_version=1,
        )
        record.version = version
        record.draft_epoch = draft_epoch
        record.status = status
        session.add(record)
        await session.commit()
    return record_id, uri


async def record_epoch(engine: AsyncEngine, record_id: UUID) -> int | None:
    """``records.draft_epoch`` of a record."""
    async with AsyncSession(engine) as session:
        epoch: int | None = await session.scalar(
            select(Record.draft_epoch).where(Record.id == record_id)
        )
        return epoch


async def draft_row(engine: AsyncEngine, record_id: UUID) -> CrdtDraft | None:
    """The record's ``crdt_drafts`` row, if any."""
    async with AsyncSession(engine, expire_on_commit=False) as session:
        return await session.get(CrdtDraft, record_id)


async def update_rows(engine: AsyncEngine, record_id: UUID) -> list[bytes]:
    """The record's ``crdt_updates`` payloads, oldest first."""
    async with AsyncSession(engine) as session:
        rows = await session.scalars(
            select(CrdtUpdate.update)
            .where(CrdtUpdate.record_id == record_id)
            .order_by(CrdtUpdate.id)
        )
        return [bytes(row) for row in rows]


async def update_count(engine: AsyncEngine, record_id: UUID) -> int:
    """Number of ``crdt_updates`` rows of a record."""
    async with AsyncSession(engine) as session:
        count = await session.scalar(
            select(func.count()).select_from(CrdtUpdate).where(CrdtUpdate.record_id == record_id)
        )
        return int(count or 0)


FUZZ_FIXTURE = Path(__file__).parent / "fixtures" / "fuzz_updates.json"


def load_fuzz_fixture() -> dict[str, Any]:
    """The fuzz corpus of #215 (``scripts/crdt/fuzz_updates.py``), ``base`` and updates as bytes.

    Load a draft from the stored ``base`` state, never by hydrating again: hydration draws a
    random client id, and the cases would all be pending against another hydration.
    """
    fixture: dict[str, Any] = json.loads(FUZZ_FIXTURE.read_text())
    fixture["base"] = base64.b64decode(fixture["base"])
    for case in fixture["cases"]:
        case["update"] = base64.b64decode(case["update"])
    return fixture


def copy_of(state: bytes) -> Doc[Any]:
    """A fresh document holding ``state``."""
    doc: Doc[Any] = Doc()
    doc.apply_update(state)
    return doc


def apply_case(state: bytes, update: bytes) -> tuple[Doc[Any], bool]:
    """``(document, applied)``: ``update`` applied to a fresh copy of ``state``."""
    doc = copy_of(state)
    try:
        doc.apply_update(update)
    except BaseException:  # pyo3's PanicException is a BaseException
        return doc, False
    return doc, True


async def create_draft_from_state(engine: AsyncEngine, state: bytes) -> UUID:
    """A record whose draft (``crdt_drafts.state``, epoch 0) is ``state``, not a hydration."""
    record_id, _ = await create_record(engine)
    async with sessions_of(engine)() as session, session.begin():
        await store.insert_draft(
            session, record_id, draft_epoch=0, base_version=1, state=state, created_by=None
        )
    return record_id


def bad_update() -> bytes:
    """An update from a fresh ``Doc`` that sets key ``"[bad"`` on the root map ``record``.

    Leaves any draft unprojectable (``LAE-PROJ-005``): a root type needs no dependency.
    """
    doc: Doc[Any] = Doc()
    record_map(doc)["[bad"] = 1
    return doc.get_update()


# -- crafted updates (issue #215 item 9, contract 1.8c) ----------------------------------------
#
# Bytes a client with ``edit_draft`` can send and no browser produces: they decode and integrate
# completely, and a ``Doc`` rebuilt from ``Doc.get_update()`` may still resolve them differently.

HOSTILE_CLIENT = 4242
FLOAT32_THREE = bytes([0x7C, 0x40, 0x40, 0x00, 0x00])  # lib0 "any": float32 3.0
STRING_OK = bytes([0x77, 0x02]) + b"ok"  # lib0 "any": the string "ok"
NO_DELETES = b"\x00"


def var_uint(value: int) -> bytes:
    """A lib0 var-uint."""
    return pycrdt.write_var_uint(value)


def var_string(text: str) -> bytes:
    """A lib0 var-string."""
    data = text.encode()
    return var_uint(len(data)) + data


def any_float(value: float) -> bytes:
    """A lib0 "any" float64."""
    return bytes([0x7B]) + struct.pack(">d", value)


def any_string(text: str) -> bytes:
    """A lib0 "any" string."""
    return bytes([0x77]) + var_string(text)


def any_integer(value: int) -> bytes:
    """A lib0 "any" integer (tag 125) of any size: bit 6 of the first byte is the sign."""
    rest = abs(value) >> 6
    first = (0x40 if value < 0 else 0) | (abs(value) & 0x3F)
    return bytes([0x7D, first | 0x80]) + var_uint(rest) if rest else bytes([0x7D, first])


def subdocument(options: bytes) -> bytes:
    """An item setting ``k`` of the root ``other`` to the subdocument ``g`` with an "any" value
    as its options."""
    return b"\x29\x01" + var_string("other") + var_string("k") + var_string("g") + options


def section(client: int, clock: int, *structs: bytes) -> bytes:
    """One client's structs in a Yjs v1 update, the first at ``clock``."""
    return var_uint(len(structs)) + var_uint(client) + var_uint(clock) + b"".join(structs)


def item_between(origin: tuple[int, int], right_origin: tuple[int, int], value: bytes) -> bytes:
    """An item holding one "any" value, with both origins given (so no parent is encoded)."""
    info = 0x08 | 0x80 | 0x40  # content "any", has origin, has right origin
    ids = b"".join(var_uint(part) for part in (*origin, *right_origin))
    return bytes([info]) + ids + var_uint(1) + value


def map_between(origin: tuple[int, int], right_origin: tuple[int, int]) -> bytes:
    """An item holding a new (empty) ``Map``, with both origins given."""
    info = 0x07 | 0x80 | 0x40  # content "type", has origin, has right origin
    ids = b"".join(var_uint(part) for part in (*origin, *right_origin))
    return bytes([info]) + ids + var_uint(1)  # type ref 1: YMap


def root_item(key: str, value: bytes) -> bytes:
    """An item setting ``key`` of the root map ``record`` to one "any" value, without origins."""
    info = 0x08 | 0x20  # content "any", has a parent key
    return bytes([info, 0x01]) + var_string("record") + var_string(key) + var_uint(1) + value


def order_between_itself(order_item: tuple[int, int]) -> bytes:
    """One complete update: a new ``_order`` whose left and right origin are the current one."""
    return (
        var_uint(1)
        + section(HOSTILE_CLIENT, 0, item_between(order_item, order_item, FLOAT32_THREE))
        + NO_DELETES
    )


def gc_block(length: int) -> bytes:
    """A garbage-collected range: a length and nothing else."""
    return b"\x00" + var_uint(length)


def skip_block(length: int) -> bytes:
    """A gap between two structs, as a merge of updates writes it."""
    return b"\x0a" + var_uint(length)


def delete_set(client: int, *ranges: tuple[int, int]) -> bytes:
    """A delete set of one client: ``(clock, length)`` each."""
    parts = b"".join(var_uint(clock) + var_uint(length) for clock, length in ranges)
    return var_uint(1) + var_uint(client) + var_uint(len(ranges)) + parts


def crafted_update(*sections: bytes) -> bytes:
    """A Yjs v1 update of the given ``section``s, in this order, and no deletes."""
    return var_uint(len(sections)) + b"".join(sections) + NO_DELETES


async def reorder_first_name(manager: Any, record_id: Any, room: Room) -> tuple[int, int]:
    """Two ordinary edits, accepted: move the first name twice. Returns the id of the item
    that holds its ``_order`` now (the second one; the first is its left origin)."""
    replica = replica_of(room.ydoc)
    _key, entry = ops.list_entries(replica, "identified_by")[0]
    clock = 0
    for order in (5.0, 6.0):
        before = replica.get_state()
        clock = decode_state_vector(before).get(replica.client_id, 0)
        entry["_order"] = order
        await manager.apply_update(record_id, replica.get_update(before), None)
        assert decode_state_vector(replica.get_state())[replica.client_id] == clock + 1
    return replica.client_id, clock


# -- one lineage (contract 1.8c §3 item 1) ----------------------------------------------------


def projection_or_code(doc: Doc[Any]) -> object:
    """``project(doc)``, or the code of the ``ProjectionError`` it raises."""
    try:
        return project(doc)
    except ProjectionError as exc:
        return ("unprojectable", exc.code)


async def stored_lineage(engine: AsyncEngine, record_id: UUID) -> list[bytes]:
    """``[crdt_drafts.state, *crdt_updates of its epoch by id]``, as a load reads them."""
    async with sessions_of(engine)() as session:
        draft = await store.load_draft(session, record_id)
        assert draft is not None
        rows = await store.load_updates(session, record_id, draft.draft_epoch)
    return [draft.state, *(update for _id, update in rows)]


async def assert_one_lineage(
    room: Room, engine: AsyncEngine | None = None, *, retired: bool = False
) -> int:
    """Invariant 1 of contract 1.8c (rooms invariant 10), while the lock is free.

    ``room.ydoc``, ``room._shadow`` and ``replay(room._lineage)`` (and, given ``engine``, the
    replay of the stored state and rows read now) have equal state vectors, equal projections
    and the same items and deletions: ``get_update()`` equal in the form of
    ``tests.crdt.canonical``, which ignores only how yrs merged adjacent blocks. ``retired``:
    the room has just retired (its last state). Returns how many of the replays were equal in
    that form but not in their bytes.
    """
    assert not room.lock.locked(), "the room lock is held"
    assert retired or not room.closed, "the room is closed"
    assert not room.frozen, "the room is frozen"
    live = room.ydoc
    state_vector = decode_state_vector(live.get_state())
    projection = projection_or_code(live)
    update = live.get_update()
    form = canonical(update)
    assert form.state_vector() == state_vector, "the canonical form misses items"
    merged_differently = 0
    docs = {"shadow": room._shadow, "lineage": replay(room._lineage)}
    if engine is not None:
        docs["stored"] = replay(await stored_lineage(engine, room.record_id))
    for what, doc in docs.items():
        assert decode_state_vector(doc.get_state()) == state_vector, f"{what}: state vector"
        assert projection_or_code(doc) == projection, f"{what}: projection"
        if (other := doc.get_update()) != update:  # equal bytes have equal forms
            other_form = canonical(other)
            assert other_form.deletes == form.deletes, f"{what}: delete set"
            assert other_form.items == form.items, f"{what}: items"
            merged_differently += 1
    return merged_differently


PROBE_CLIENT = 2**40
PROBE_ENDS = 100


def placement(doc: Doc[Any]) -> str:
    """Where ``doc`` put its items, deleted ones included. **Writes to** ``doc``: throw it away.

    Neither ``get_update()`` nor its canonical form says where yrs placed an item among its
    siblings, and the projection shows it only for what is visible. So insert a mark right after
    every existing item, each from its own client, and return the content of the root map: the
    texts then spell the order of all their items, and each key holds what ended up last in it.
    Of a long run of items without content only ``PROBE_ENDS`` at each end get a mark: a few
    crafted bytes can declare billions of them.
    """
    ids: list[tuple[int, int]] = []
    for client, items in sorted(canonical(doc.get_update()).items.items()):
        for clock, kind, *_rest, content in items:
            length = content if kind in ("gc", "deleted") else 1
            ends = min(length, PROBE_ENDS)
            ids += [(client, clock + n) for n in range(ends)]
            ids += [(client, clock + n) for n in range(max(ends, length - PROBE_ENDS), length)]
    for number, origin in enumerate(ids):
        info = bytes([0x04 | 0x80])  # content "string", has origin
        mark = info + var_uint(origin[0]) + var_uint(origin[1]) + var_string(f"<{number}>")
        doc.apply_update(crafted_update(section(PROBE_CLIENT + number, 0, mark)))
    return json.dumps(record_map(doc).to_py(), sort_keys=True, default=repr)


def replica_of(doc: Doc[Any]) -> Doc[Any]:
    """A second replica holding the same state as ``doc``."""
    replica: Doc[Any] = Doc()
    replica.apply_update(doc.get_update())
    return replica


def change(replica: Doc[Any], edit: Callable[[Doc[Any]], object]) -> bytes:
    """Run ``edit`` on ``replica`` and return the update it produced."""
    before = replica.get_state()
    edit(replica)
    return replica.get_update(before)


async def crash(manager: InMemoryRoomManager) -> None:
    """Stop a manager the way a killed process stops: nothing is compacted or closed cleanly."""
    sweeper, manager._sweeper = manager._sweeper, None
    if sweeper is not None:
        sweeper.cancel()
        with suppress(asyncio.CancelledError):
            await sweeper
    for room in list(manager._rooms.values()):
        room.closed = True
        await room.shutdown()
    manager._rooms.clear()


async def settle(manager: InMemoryRoomManager) -> None:
    """Wait until the manager's background tasks are done (a retirement at the row bound)."""
    while manager._tasks:
        await asyncio.gather(*list(manager._tasks), return_exceptions=True)
        await asyncio.sleep(0)  # gather of finished tasks does not yield: let them be discarded


async def eventually(
    predicate: Callable[[], bool | Awaitable[bool]], *, seconds: float = 5.0, what: str = ""
) -> None:
    """Poll ``predicate`` until it holds; fail after ``seconds``."""
    deadline = time.monotonic() + seconds
    while True:
        result = predicate()
        if asyncio.iscoroutine(result):
            result = await result
        if result:
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"not reached within {seconds}s: {what or predicate}")
        await asyncio.sleep(0.02)


def free_port() -> int:
    """A TCP port nothing listens on (bound and released; fine for a single test process)."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def crdt_settings(database_url: str, **overrides: Any) -> Settings:
    """Settings for a test ``crdt-ws``: no dev user, known secrets."""
    values: dict[str, Any] = {
        "database_url": database_url,
        "env": "test",
        "internal_token": INTERNAL_TOKEN,
        "session_secret": SESSION_SECRET,
        "dev_user": None,
        "oidc_issuer": None,
        "qlever_url": None,
    }
    values.update(overrides)
    return Settings(**values)


def session_cookie(user_id: UUID, secret: str = SESSION_SECRET) -> str:
    """A ``lae_session`` cookie value as ``api`` (Starlette ``SessionMiddleware``) issues it."""
    payload = base64.b64encode(
        json.dumps({"user_id": str(user_id), "iat": int(time.time())}).encode()
    )
    return itsdangerous.TimestampSigner(secret).sign(payload).decode()


@dataclass
class RunningServer:
    """A ``crdt-ws`` application served by uvicorn on ``127.0.0.1:port``."""

    port: int
    app: Any

    @property
    def manager(self) -> InMemoryRoomManager:
        manager: InMemoryRoomManager = self.app.state.rooms
        return manager

    @property
    def http_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def ws_url(self, record_id: object, **params: object) -> str:
        query = "&".join(f"{key}={value}" for key, value in params.items())
        return f"ws://127.0.0.1:{self.port}/ws/rooms/{record_id}" + (f"?{query}" if query else "")


def manager_class_with(**options: Any) -> type[InMemoryRoomManager]:
    """An ``InMemoryRoomManager`` whose constructor also gets ``options`` (``retire_rows=20``)."""

    class Configured(InMemoryRoomManager):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **{**kwargs, **options})

    return Configured


@asynccontextmanager
async def running_server(
    settings: Settings,
    *,
    port: int | None = None,
    manager_class: type[InMemoryRoomManager] = InMemoryRoomManager,
) -> AsyncIterator[RunningServer]:
    """Serve ``create_crdt_app(settings)`` for real; stop it (gracefully) on exit."""
    app = create_crdt_app(settings, manager_class=manager_class)
    port = port or free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, lifespan="on")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        await eventually(lambda: server.started, what="uvicorn started")
        yield RunningServer(port, app)
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 20)


class YClient:
    """A minimal y-websocket client: one ``Doc``, y-sync, awareness."""

    def __init__(self, url: str, *, headers: dict[str, str] | None = None) -> None:
        self.url = url
        self.headers = headers or {}
        self.doc: Doc[Any] = Doc()
        self.synced = asyncio.Event()
        self.presence: dict[int, dict[str, Any]] = {}
        """Awareness states received, by client id (removed states are deleted)."""
        self.removed: list[int] = []
        self.system: list[dict[str, Any]] = []
        """Typed ``MESSAGE_SYSTEM`` messages received (``{"type": "maintenance"}``, Step 2.17)."""
        self.updates_received = 0
        self.close_code: int | None = None
        self.close_reason: str | None = None
        self.closed = asyncio.Event()
        self._clock = 0
        self._remote = False
        self._ws: ClientConnection | None = None
        self._reader: asyncio.Task[None] | None = None
        self._sends: list[asyncio.Task[None]] = []
        self.doc.observe(self._on_change)

    async def __aenter__(self) -> YClient:
        await self.connect()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def connect(self) -> None:
        """Open the socket and start the sync handshake."""
        self.synced.clear()
        self.closed.clear()
        self.close_code = None
        self._ws = await connect(self.url, additional_headers=self.headers)
        self._reader = asyncio.create_task(self._read(self._ws))
        with suppress(ConnectionClosed):  # the server may already have refused us
            await self._ws.send(create_sync_message(self.doc))

    async def _read(self, ws: ClientConnection) -> None:
        try:
            async for message in ws:
                assert isinstance(message, bytes)
                self._receive(ws, message)
        except ConnectionClosed:
            pass
        finally:
            self.close_code = ws.close_code
            self.close_reason = ws.close_reason
            self.closed.set()

    def _receive(self, ws: ClientConnection, message: bytes) -> None:
        if message[0] == YMessageType.SYNC:
            if message[1] == YSyncMessageType.SYNC_STEP1:
                reply = handle_sync_message(message[1:], self.doc)
                assert reply is not None
                self._send(ws, reply)
                return
            self._remote = True
            try:
                handle_sync_message(message[1:], self.doc)
            finally:
                self._remote = False
            if message[1] == YSyncMessageType.SYNC_STEP2:
                self.synced.set()
            else:
                self.updates_received += 1
        elif message[0] == YMessageType.AWARENESS:
            for client_id, _clock, state in decode_awareness(frame_payload(message[1:])):
                if state is None:
                    self.presence.pop(client_id, None)
                    self.removed.append(client_id)
                else:
                    self.presence[client_id] = state
        elif message[0] == MESSAGE_SYSTEM:
            self.system.append(json.loads(frame_payload(message[1:])))

    def _send(self, ws: ClientConnection, message: bytes) -> None:
        async def send() -> None:
            with suppress(ConnectionClosed):
                await ws.send(message)

        self._sends.append(asyncio.create_task(send()))

    def _on_change(self, event: Any) -> None:
        if not self._remote and self._ws is not None and not self.closed.is_set():
            self._send(self._ws, create_update_message(event.update))

    async def wait_synced(self, seconds: float = 5.0) -> None:
        """Wait for the server's sync step 2."""
        await asyncio.wait_for(self.synced.wait(), seconds)

    async def wait_closed(self, seconds: float = 5.0) -> tuple[int | None, str | None]:
        """Wait for the socket to close; return ``(code, reason)``."""
        await asyncio.wait_for(self.closed.wait(), seconds)
        return self.close_code, self.close_reason

    def project(self) -> dict[str, Any]:
        """The client's document as JSON-LD."""
        return project(self.doc)

    async def set_presence(self, state: dict[str, Any] | None) -> None:
        """Publish this client's awareness state (``None`` leaves)."""
        assert self._ws is not None
        self._clock += 1
        payload = encode_awareness([(self.doc.client_id, self._clock, state)])
        await self._ws.send(create_awareness_message(payload))

    async def send_raw(self, message: bytes) -> None:
        """Send one frame as is."""
        assert self._ws is not None
        await self._ws.send(message)

    async def close(self) -> None:
        """Close the socket gracefully."""
        if self._ws is not None:
            await self._ws.close()
        await self._finish()

    async def abort(self) -> None:
        """Drop the TCP connection without a close frame (a crashed tab)."""
        if self._ws is not None:
            self._ws.transport.abort()
        await self._finish()

    async def _finish(self) -> None:
        if self._reader is not None:
            with suppress(Exception):
                await asyncio.wait_for(self._reader, 5)
        for task in self._sends:
            task.cancel()
        self._ws = None
