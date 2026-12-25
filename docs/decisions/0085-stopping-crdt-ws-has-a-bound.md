# ADR-0085: Stopping `crdt-ws` has a bound, and an eviction is all or nothing

**Status:** Accepted · **Date:** 2026-12-24 · **Decided by:** Claude Opus 5.6 while fixing issue #363 · **Recorded by:** Claude · **Amends:** contract 1.8d §4 (retirement and lost instance lock), contract 1.8c §2.4 (an `open` during `stop`)

## Context
`InMemoryRoomManager.stop()` cancelled the idle sweep once and waited for it. If the sweep was just evicting a room, `Room.shutdown` swallowed the cancellation (`with suppress(CancelledError): await runner`), the sweep went on, and `stop()` never returned. Reproduced with events, without a clock.

The same moment had two quieter faults. A cancellation during the eviction's compaction left that transaction running, unobserved, without the record lock. One during the wait for sockets left the room's tasks running with nobody to end them.

Apart from the race, every wait for the database was without a limit. With a database that stops answering, `crdt-ws` still ran 75 seconds after `SIGTERM`, on `main`, when the test gave up.

## Decision
1. **A retirement runs in a task of its own and is never cut off by its caller.** A cancelled caller waits for it, still holding the record lock, and is then cancelled. The room is either as it was or gone.
2. **Nobody awaits a cancelled task inside `suppress(CancelledError)`.** `asyncio.wait` tells the end of the other task from the cancellation of one's own.
3. **`stop` has 30 seconds, `abandon` 10.** Then, or if `stop` itself is cancelled, the rooms that are left are dropped: sockets closed, tasks cancelled, nothing compacted. Tasks get 5 seconds to end; one that does not is named in the log (`room_tasks_not_ended`).
4. **Nothing accepted is lost by dropping.** An update is accepted when its batch is committed, and compaction only shortens what is stored. An update whose commit was cut off is answered with an error, never with success; the browser still holds it and sends it again.
5. **A manager that stops opens no room,** also not for an `open` that was already loading. It would outlive `stop`.
6. **The process has bounds around that:** uvicorn waits 15 seconds for sockets and requests, then cancels them; the database connections get 5 seconds to close. The sum stays below the 90 seconds after which systemd kills.

## Alternatives considered
- **Cancel the sweep again and again until it is done** (the issue's second idea): it ends the wait but still cuts evictions in the middle.
- **Tell the sweep to stop with an event instead of a cancellation:** solves it for the sweep only. A cancelled request that closes or opens a room had the same faults.
- **Only the bounds, without 1:** every shutdown that meets an eviction would then take 30 seconds.

## Consequences
- With a database that answers, stopping is as fast as before (0.2 seconds with one room). With one that does not, the process ended after 47 seconds.
- A room that was dropped is compacted when it is next loaded.
- A caller that is cancelled during a retirement returns later than before: after its compaction and up to 5 seconds of closing sockets.
