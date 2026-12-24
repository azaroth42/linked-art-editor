# ADR-0075: Batched writes for `crdt-ws` rooms

**Status:** Accepted · **Date:** 2026-12-24 · **Decided by:** the contract `docs/contracts/1.8d-room-batching.md` (Claude Opus 5.6) for issue #179; two defaults wait for the owner (owner-questions B50) · **Recorded by:** Claude · **Amends:** ADR-0027 (item 8, who gets which error when a write fails), register B5

## Context
A room committed every update in a transaction of its own, and read the next frame of a socket only after that. It took about 170 to 200 updates a second; beyond that, everybody's edits arrived late. Phase 3 lets agents write into rooms in which people type.

Measured for the contract, on a machine busy with other work:

- One transaction with 128 updates in one statement takes about as long as one with a single update (3 ms).
- At 500 updates a second for 8 s on a small record, clients were complete 17 s after the last one. A prototype of this decision needed 12 ms.
- With batching but without reading ahead on the sockets it still needed 6.2 s: each socket then has only one update waiting.
- On large records the check of ADR-0047, which projects the whole draft for every update, is the limit, and batching does not change that.

## Decision
1. **One writer per room takes what waits.** It runs only while something waits, and never waits for more. A lone update is written at once.
2. **Sockets read ahead**, up to 64 updates or 1 MiB each. Sync steps 1 and 2 wait until the socket's earlier updates are settled, so the handshake stays as it is.
3. **One transaction and one statement per batch, one row per update.** A batch has at most 128 updates, 1 MiB and 25 ms of checks. Nothing is merged, so the lineage of ADR-0070 holds.
4. **Every update is still checked alone, before the commit**, on a shadow that holds the accepted updates before it.
5. **A refusal ends the batch.** The updates before it are committed, then its sender is told; the updates of others behind it go into the next batch.
6. **Persist, apply and broadcast hold per batch.** Nothing of a batch is applied or sent before all of it is committed, and `last_update_id` moves once, together with the document.
7. **A failed batch closes the room.** Its writers get `RoomFailedError` (perhaps stored). Writers that were still waiting get `RoomClosedError` (not stored), which the RPC path may retry.
8. **Each user has one share.** The writer takes one update of each user in turn, however many sockets a user has.
9. **The row bound of ADR-0070 counts updates** and stays exact.

## Alternatives considered
- **One row per batch, made with `merge_updates`:** no faster, and the stored bytes would not be the checked ones, which is the fault ADR-0070 removed.
- **The old statement repeated in one transaction:** still 4 to 5 ms per update.
- **Check once per batch:** removes the limit on large records (institutional record at 500 a second: 140 ms instead of 15.9 s). But an update that breaks the draft would be accepted if a later one of the same batch repairs it, and other editors would see the broken state for a moment. Owner-questions B50.
- **Wait a few milliseconds to fill a batch:** delays a single typist, and updates that arrive during a commit form the next batch anyway.
- **One queue for all, first come first served:** a person beside a flooding agent waited 2 s instead of 0.2 s on the largest record.
- **A share per socket:** an agent could open more sockets.
- **Weaker durability (`synchronous_commit = off`):** a crash could lose updates that others have already seen.

## Consequences
- On small and ordinary records the commit no longer limits a room. The ceiling is the check: about `1 / check time` updates a second.
- On large records a flood is still slow for its sender, but no longer for the others.
- Presence may be slightly ahead of text while a room has a backlog.
- Up to 1 MiB per socket waits in the room's memory instead of in the socket.
- At very high rates a room reaches its row bound within seconds and its editors reconnect more often.
- Phase 3's `transact` writes through `Room.write`, one update per call, under the agent's own user id (contract 1.8d §7).
