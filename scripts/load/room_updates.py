"""Editors typing into one draft: delay and convergence of a ``crdt-ws`` room (issue #179).

One client per writer and one that only observes, each with a user, an API token and a WebSocket
of its own, against a running ``lae crdt-ws``. Every writer inserts one character at a time into
the same ``Text`` of the draft: the first one in sorted key order (the order of a Yjs map differs
between clients). Writers are **open loop**: update ``n`` is sent at ``start + n / rate``,
whether or not earlier ones have arrived anywhere. A client whose socket closes with a code
that is not final reconnects after 200 ms, as ``y-websocket`` does; what it typed meanwhile goes
out in its sync step 2.

Measured:

- **Delay**, per writer: from sending an update until the observer's state vector covers it.
- **Convergence**: from the last update sent until every client holds every update.
- Reconnects per client and their close codes; a ``1012`` seen by the observer is a retirement of
  the room at its row bound.
- ``updates_written`` and ``batches_written`` of ``/internal/system/stats`` over the run (0 for a
  ``crdt-ws`` without them), and the load average at the start and the end.
- Whether every client, and a client that connects afterwards (the server's document), hold the
  same document with every character typed.
- ``send_lag_ms_max``: how late the generator itself was. If it is large, the generator was the
  bottleneck and the run says nothing about the server.

``--check`` compares the median of ``--runs`` runs with the pass lines of contract 1.8d §5.1
(``docs/contracts/1.8d-room-batching.md``), which hold on the development machine at a load
average below 8, and exits 1 if one is missed. Lines R1 and R9 compare with another ``crdt-ws``
(``main``'s): give ``--baseline-crdt-ws`` and ``--baseline-database-url`` (a database of its own,
since a database has one ``crdt-ws``), and the runs alternate between the two.

Run with the backend environment. ``LAE_INTERNAL_TOKEN`` must be the server's. The script creates
its record, users and tokens and deletes them at the end. Local only: never in CI.

    LAE_INTERNAL_TOKEN=... uv run --project backend python scripts/load/room_updates.py \\
        --crdt-ws ws://127.0.0.1:9679 --database-url "$LAE_DATABASE_URL" \\
        --record small --rates 250,250 --seconds 8 --runs 3 --check --out /tmp/r4.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from collections import Counter
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
from uuid import UUID

import httpx
from pycrdt import (
    Array,
    Doc,
    Map,
    Text,
    YMessageType,
    YSyncMessageType,
    create_sync_message,
    create_update_message,
    handle_sync_message,
)
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from uuid_utils.compat import uuid7
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from lae.auth.tokens import generate_token, hash_token
from lae.corpus import CORPUS_DIR, load_record
from lae.crdt.protocol import decode_state_vector
from lae.db.models import ApiToken, Record, RecordStatus, Role, User, UserRole
from lae.projection.project import record_map

RECONNECT_S: Final = 0.2
FINAL_CODES: Final = range(4400, 4500)
SYNC_TIMEOUT_S: Final = 30.0
CONVERGE_TIMEOUT_S: Final = 180.0
RETIRED: Final = 1012
CORPUS: Final = {
    "institutional": "institutional/ycba-object-5497f1dd-415f-4c05-b593-2a87e00d2ee2.json",
    "largest": "lux/person-2107305b-7a4c-4af8-9d02-7a75bb1b2a4e.json",
}
SMALL: Final = {
    "@context": "https://linked.art/ns/v1/linked-art.json",
    "type": "HumanMadeObject",
    "_label": "First name",
    "identified_by": [{"type": "Name", "content": "First name"}],
    "referred_to_by": [{"type": "LinguisticObject", "content": "A statement"}],
}


# -- the pass lines of contract 1.8d §5.1 -------------------------------------------------------


@dataclass(frozen=True)
class Line:
    """One pass line; limits in ms, ``None`` where the contract gives none."""

    name: str
    records: tuple[str, ...]
    rates: tuple[float, ...]
    seconds: float
    convergence: float | None = None
    p95: float | None = None  # of the first writer (in R6 and R8 the person), else the worst
    person_only: bool = False
    largest_delay: float | None = None
    retirements: int = 0
    p50_over_baseline: float | None = None
    convergence_over_baseline: float | None = None  # a factor


LINES: Final = (
    Line("R1", ("small",), (5,), 20, p95=30, p50_over_baseline=1),
    Line("R2", ("small",), (25, 25), 20, convergence=100, p95=50),
    Line("R3", ("small",), (100, 100), 20, convergence=250, p95=100),
    Line("R4", ("small",), (250, 250), 8, convergence=500, p95=250),
    Line("R5", ("small",), (250, 250), 30, convergence=1500, largest_delay=2000, retirements=2),
    Line("R6", ("small",), (5, 495), 8, p95=100, person_only=True),
    Line("R6", ("institutional",), (5, 495), 8, p95=200, person_only=True),
    Line("R7", ("institutional",), (25, 25), 10, convergence=100),
    Line("R7", ("institutional",), (100, 100), 10, convergence=1000),
    Line("R8", ("largest",), (5, 195), 8, p95=300, person_only=True),
    Line("R9", ("largest",), (25, 25), 10, convergence_over_baseline=1.2),
)


def line_for(record: str, rates: Sequence[float], seconds: float) -> Line | None:
    """The pass line that this combination measures, if any."""
    for line in LINES:
        if record in line.records and tuple(rates) == line.rates and seconds == line.seconds:
            return line
    return None


def judge(line: Line, runs: list[dict[str, Any]], baseline: list[dict[str, Any]]) -> list[str]:
    """What the medians of ``runs`` miss of ``line`` (empty: it is met)."""

    def median(of: list[dict[str, Any]], what: str) -> float:
        return float(statistics.median(run[what] for run in of))

    def p95(run: dict[str, Any]) -> float:
        writers = run["writers"][:1] if line.person_only else run["writers"]
        return float(max(writer["delay_ms"]["p95"] for writer in writers))

    missed: list[str] = []

    def limit(what: str, value: float, most: float) -> None:
        if value > most:
            missed.append(f"{what} {value:.1f} ms > {most:.1f} ms")

    if line.convergence is not None:
        limit("convergence", median(runs, "convergence_ms"), line.convergence)
    if line.p95 is not None:
        limit("delay p95", statistics.median(p95(run) for run in runs), line.p95)
    if line.largest_delay is not None:
        limit("largest delay", median(runs, "largest_delay_ms"), line.largest_delay)
    if median(runs, "retirements") < line.retirements:
        missed.append(f"fewer than {line.retirements} retirements")
    if line.p50_over_baseline is not None or line.convergence_over_baseline is not None:
        if not baseline:
            missed.append("needs --baseline-crdt-ws")
        elif line.p50_over_baseline is not None:
            most = statistics.median(r["writers"][0]["delay_ms"]["p50"] for r in baseline)
            value = statistics.median(r["writers"][0]["delay_ms"]["p50"] for r in runs)
            limit("delay p50", value, most + line.p50_over_baseline)
        elif line.convergence_over_baseline is not None:
            most = median(baseline, "convergence_ms") * line.convergence_over_baseline
            limit("convergence", median(runs, "convergence_ms"), most)
    for number, run in enumerate(runs, 1):
        if not (run["documents_equal"] and run["complete"]):
            missed.append(f"run {number}: documents differ or miss characters")
    return missed


# -- clients ------------------------------------------------------------------------------------


def first_text(doc: Doc[Any]) -> Text:
    """The first ``Text`` of the draft, walking maps in sorted key order."""

    def walk(value: Any) -> Text | None:
        if isinstance(value, Text):
            return value
        children: list[Any] = []
        if isinstance(value, Map):
            children = [value[key] for key in sorted(value.keys())]
        elif isinstance(value, Array):
            children = list(value)
        return next((found for child in children if (found := walk(child)) is not None), None)

    text = walk(record_map(doc))
    if text is None:
        raise SystemExit("the record has no Text")
    return text


@dataclass(eq=False)
class Client:
    """A y-sync client with its own document that reconnects like ``y-websocket``."""

    url: str
    doc: Doc[Any] = field(default_factory=Doc)
    synced: asyncio.Event = field(default_factory=asyncio.Event)
    codes: Counter[str] = field(default_factory=Counter)
    ended: str | None = None
    _ws: ClientConnection | None = None
    _task: asyncio.Task[None] | None = None
    _target: dict[int, int] = field(default_factory=dict)
    _reached: asyncio.Event = field(default_factory=asyncio.Event)
    reached_at: float = 0.0

    async def start(self) -> None:
        self._task = asyncio.create_task(self._serve())
        await asyncio.wait_for(self.synced.wait(), SYNC_TIMEOUT_S)

    async def _serve(self) -> None:
        while True:
            try:
                async with connect(self.url, max_size=None) as ws:
                    self._ws = ws
                    await ws.send(create_sync_message(self.doc))
                    async for message in ws:
                        if isinstance(message, bytes):
                            await self._receive(ws, message)
            except (ConnectionClosed, OSError) as error:
                last: BaseException | None = error
            else:
                last = None
            closed, self._ws = self._ws, None
            code = closed.close_code if closed is not None else None
            self.codes[str(code or type(last).__name__)] += 1
            if code in FINAL_CODES:
                self.ended = f"{code} {closed.close_reason if closed else ''}"
                self._reached.set()
                return
            await asyncio.sleep(RECONNECT_S)

    async def _receive(self, ws: ClientConnection, message: bytes) -> None:
        if message[0] != YMessageType.SYNC:
            return
        reply = handle_sync_message(message[1:], self.doc)
        if reply is not None:
            await ws.send(reply)
        if message[1] != YSyncMessageType.SYNC_STEP1:
            self.changed(time.perf_counter())
            if message[1] == YSyncMessageType.SYNC_STEP2:
                self.synced.set()

    def changed(self, now: float) -> None:
        """The document may hold more than before."""
        if self._target and not self._reached.is_set() and self.covers(self._target):
            self.reached_at = now
            self._reached.set()

    def covers(self, target: dict[int, int]) -> bool:
        clocks = decode_state_vector(self.doc.get_state())
        return all(clocks.get(client, 0) >= clock for client, clock in target.items())

    async def reach(self, target: dict[int, int]) -> float:
        """When the document first held ``target`` (a state vector)."""
        self._target = target
        self.changed(time.perf_counter())
        await asyncio.wait_for(self._reached.wait(), CONVERGE_TIMEOUT_S)
        if self.ended is not None:
            raise RuntimeError(f"the server ended a client's session: {self.ended}")
        return self.reached_at

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task


@dataclass(eq=False)
class Observer(Client):
    """Notes when its state vector first covers each clock of each writer."""

    seen: dict[int, list[float]] = field(default_factory=dict)
    """Per writer: when each of its updates (one clock each) had arrived."""

    def changed(self, now: float) -> None:
        clocks = decode_state_vector(self.doc.get_state())
        for client, times in self.seen.items():
            times.extend([now] * (clocks.get(client, 0) - len(times)))
        super().changed(now)


@dataclass(eq=False)
class Writer(Client):
    """Types ``letter`` at the end of the shared ``Text``."""

    letter: str = "x"
    rate: float = 1.0
    sent: list[float] = field(default_factory=list)
    lag: float = 0.0

    async def type(self, start: float, count: int) -> None:
        text = first_text(self.doc)
        for number in range(count):
            due = start + number / self.rate
            if (wait := due - time.perf_counter()) > 0:
                await asyncio.sleep(wait)
            before = self.doc.get_state()
            text.insert(len(text), self.letter)
            update = self.doc.get_update(before)
            now = time.perf_counter()
            self.lag = max(self.lag, now - due)
            self.sent.append(now)
            if self._ws is not None:  # else the sync step 2 of the next connection brings it
                with suppress(ConnectionClosed):
                    await self._ws.send(create_update_message(update))


# -- one run ------------------------------------------------------------------------------------


@dataclass
class Target:
    """A running ``crdt-ws`` and its database."""

    ws: str
    engine: AsyncEngine

    @property
    def http(self) -> str:
        return "http" + self.ws.removeprefix("ws")


async def create(
    engine: AsyncEngine, record: str, users: int
) -> tuple[UUID, list[UUID], list[str]]:
    """A record, and ``users`` Editors with a token each: their ids and the plaintext tokens."""
    record_id = uuid7()
    uri = f"http://localhost:8000/id/{record_id}"
    data = dict(SMALL) if record == "small" else load_record(CORPUS_DIR / CORPUS[record])
    data["id"] = uri
    ids, tokens = [], []
    async with AsyncSession(engine) as session, session.begin():
        row = Record(
            id=record_id, uri=uri, type=data["type"], etag="W/1", data=data, context_version=1
        )
        row.version, row.draft_epoch, row.status = 1, 0, RecordStatus.ACTIVE
        session.add(row)
        role = await session.scalar(select(Role.id).where(Role.name == "Editor"))
        if role is None:
            raise SystemExit("the database has no Editor role: run the migrations first")
        for number in range(users):
            user = User(subject=f"room-updates-{record_id}-{number}", display_name="Load test")
            session.add(user)
            await session.flush()
            token = generate_token()
            session.add(UserRole(user_id=user.id, role_id=role))
            session.add(
                ApiToken(
                    user_id=user.id,
                    name="room_updates.py",
                    token_hash=hash_token(token),
                    scopes=["edit_draft"],
                )
            )
            ids.append(user.id)
            tokens.append(token)
    return record_id, ids, tokens


async def remove(target: Target, http: httpx.AsyncClient, record: UUID, users: list[UUID]) -> None:
    """Discard the draft through the server, then delete the record and the users."""
    try:
        response = await http.post(f"/internal/rooms/{record}/close", json={"discard": True})
        response.raise_for_status()
    finally:
        async with AsyncSession(target.engine) as session, session.begin():
            await session.execute(delete(Record).where(Record.id == record))
            await session.execute(delete(User).where(User.id.in_(users)))


def percentiles(values: list[float]) -> dict[str, float]:
    """p50, p95, p99 and the maximum (nearest rank), in ms."""
    ordered = sorted(values)

    def rank(share: float) -> float:
        return round(ordered[min(len(ordered) - 1, int(share * len(ordered)))] * 1000, 2)

    return {"p50": rank(0.5), "p95": rank(0.95), "p99": rank(0.99), "max": rank(1.0)}


async def run(target: Target, record: str, rates: list[float], seconds: float) -> dict[str, Any]:
    """One run on a record of its own."""
    headers = {"X-Internal-Token": os.environ.get("LAE_INTERNAL_TOKEN", "")}
    async with httpx.AsyncClient(base_url=target.http, headers=headers, timeout=60) as http:

        async def written() -> tuple[int, int]:
            stats = (await http.get("/internal/system/stats")).raise_for_status().json()
            return stats.get("updates_written", 0), stats.get("batches_written", 0)

        load = [round(os.getloadavg()[0], 1)]
        before = await written()
        record_id, users, tokens = await create(target.engine, record, len(rates) + 1)
        urls = [f"{target.ws}/ws/rooms/{record_id}?token={token}&epoch=0" for token in tokens]
        observer = Observer(urls[-1])
        writers = [
            Writer(url, letter=chr(ord("a") + number), rate=rate)
            for number, (url, rate) in enumerate(zip(urls, rates, strict=False))
        ]
        clients: list[Client] = [*writers, observer]
        late = Client(urls[-1])
        try:
            for client in clients:
                await client.start()
            initial = str(first_text(observer.doc))
            observer.seen = {writer.doc.client_id: [] for writer in writers}
            counts = [round(rate * seconds) for rate in rates]
            start = time.perf_counter() + 0.2
            await asyncio.gather(
                *(w.type(start, count) for w, count in zip(writers, counts, strict=True))
            )
            last = max(writer.sent[-1] for writer in writers)
            everything = {
                writer.doc.client_id: count for writer, count in zip(writers, counts, strict=True)
            }
            reached = await asyncio.gather(*(client.reach(everything) for client in clients))
            after = await written()
            await late.start()  # the server's document
            texts = [str(first_text(client.doc)) for client in [*clients, late]]
            states = [decode_state_vector(client.doc.get_state()) for client in [*clients, late]]
            contents = [record_map(client.doc).to_py() for client in [*clients, late]]
        finally:
            for client in [*clients, late]:
                await client.stop()
            await remove(target, http, record_id, users)
    complete = all(
        text.count(writer.letter) - initial.count(writer.letter) == count
        for text in texts
        for writer, count in zip(writers, counts, strict=True)
    ) and all(len(text) == len(initial) + sum(counts) for text in texts)
    delays = [
        [seen - sent for seen, sent in zip(observer.seen[w.doc.client_id], w.sent, strict=True)]
        for w in writers
    ]
    load.append(round(os.getloadavg()[0], 1))
    return {
        "convergence_ms": round((max(reached) - last) * 1000, 2),
        "largest_delay_ms": round(max(max(times) for times in delays) * 1000, 2),
        "writers": [
            {
                "rate": writer.rate,
                "updates": len(times),
                "delay_ms": percentiles(times),
                "closes": dict(writer.codes),
            }
            for writer, times in zip(writers, delays, strict=True)
        ],
        "reconnects": sum(client.codes.total() for client in clients),
        "retirements": observer.codes[str(RETIRED)],
        "updates_written": after[0] - before[0],
        "batches_written": after[1] - before[1],
        "documents_equal": all(state == states[0] for state in states)
        and all(content == contents[0] for content in contents),
        "complete": complete,
        "send_lag_ms_max": round(max(writer.lag for writer in writers) * 1000, 2),
        "load_average": load,
    }


async def main(args: argparse.Namespace) -> int:
    """Run, print, compare."""
    server = Target(args.crdt_ws.rstrip("/"), create_async_engine(args.database_url))
    baseline = None
    if args.baseline_crdt_ws:
        baseline = Target(
            args.baseline_crdt_ws.rstrip("/"), create_async_engine(args.baseline_database_url)
        )
    runs: list[dict[str, Any]] = []
    baseline_runs: list[dict[str, Any]] = []
    try:
        for _ in range(args.runs):
            if baseline is not None:
                baseline_runs.append(await run(baseline, args.record, args.rates, args.seconds))
            runs.append(await run(server, args.record, args.rates, args.seconds))
    finally:
        await server.engine.dispose()
        if baseline is not None:
            await baseline.engine.dispose()
    result: dict[str, Any] = {
        "record": args.record,
        "rates": args.rates,
        "seconds": args.seconds,
        "runs": runs,
        "baseline_runs": baseline_runs,
    }
    status = 0
    if args.check:
        line = line_for(args.record, args.rates, args.seconds)
        if line is None:
            raise SystemExit("no pass line has this record, these rates and this time")
        result["line"] = line.name
        result["missed"] = judge(line, runs, baseline_runs)
        status = 1 if result["missed"] else 0
    text = json.dumps(result, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + "\n")
    return status


def parse(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--crdt-ws", required=True, help="ws://host:port of the server")
    parser.add_argument("--database-url", required=True, help="its database (postgresql+asyncpg)")
    parser.add_argument("--record", choices=["small", *CORPUS], default="small")
    parser.add_argument(
        "--rates",
        type=lambda text: [float(rate) for rate in text.split(",")],
        default=[250.0, 250.0],
        help="updates per second, one per writer: 250,250 or 5,495",
    )
    parser.add_argument("--seconds", type=float, default=8.0)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--baseline-crdt-ws", help="another server to alternate with (R1, R9)")
    parser.add_argument("--baseline-database-url", help="the other server's database")
    parser.add_argument("--out", type=Path, help="also write the JSON here")
    parser.add_argument("--check", action="store_true", help="exit 1 if a pass line is missed")
    args = parser.parse_args(argv)
    if bool(args.baseline_crdt_ws) != bool(args.baseline_database_url):
        parser.error("--baseline-crdt-ws and --baseline-database-url go together")
    return args


if __name__ == "__main__":
    sys.exit(asyncio.run(main(parse())))
