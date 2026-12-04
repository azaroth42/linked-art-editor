# ADR-0059: Blue/green rebuilds: a generation-numbered active index, replay to a settled horizon, a replace on first touch

**Status:** Accepted · **Date:** 2026-12-04 · **Decided by:** the contract for Step 2.18 (`docs/contracts/2.18-qlever-blue-green.md`, Claude Opus 5.5 under the orchestrator's brief for issue #54); Rob Sanderson may override (`docs/questions.md` "Step 2.18") · **Recorded by:** Claude · **Extends:** ADR-0002, ADR-0034, ADR-0037, ADR-0044

## Context
ADR-0002 decided blue/green rebuilds: snapshot at a watermark, build a second index, replay the outbox past the watermark, swap atomically, keep the old index for rollback. Step 2.18's guide text fills this in with a watermark of `max(id) where status = done`, a replay of the events above it, and a swap that updates `sync_state.qlever_active_url` "and the worker's target atomically". That loses publishes: a pending event with a lower id can commit after the snapshot (it is in neither the export nor the replay range), an event pending while the replay passes its id and `done` on the old index before the swap is in neither index the new one is built from, and a worker batch acknowledged by the old index while the swap commits would be recorded `done` against the new one. Replaying a `DIFF` into an index re-expanded by another expander version applies it to triples the index does not hold (issue #54, `docs/questions.md` Step 1.11 item 6), and a dead letter whose revision is missing keeps dead-lettering the record's later events even after a rebuild made it right (item 8). The worker and every reader also built their client once from `LAE_QLEVER_URL`.

## Decision
1. **The build's watermark is the export's settled watermark** (contract 1.11 item 49): the snapshot is taken while no insert into `outbox_events` is open, so every event at or below it is in the export or rolled back. No margin below it is needed or used.
2. **The active index is a descriptor with a generation** (`sync_state.qlever_active`: URL, name, port, directory, whether this step started it, `built_through` = the export watermark, the export's versions). Only the swap and the rollback write it, each with the next generation. Every reader resolves it per request; without the row the legacy `LAE_QLEVER_URL` is generation 0.
3. **Replay into the new index runs to a settled horizon and includes pending events.** A pass reads the outbox sequence and waits until the transactions then holding `ROW EXCLUSIVE` on `outbox_events` have ended (ADR-0055's method, no `SHARE` lock), then applies every `pending` or `done` event up to it, in id order. `failed` ones are left to the heal rule. An event the new index rejects (confirmed with the probe) or cannot translate stops the replay below it; the worker meets it after the swap with its usual rules.
4. **One swap transaction**, in the lock order watermark row → `qlever_active` → `qlever_previous` → `qlever_rebuild`, sets the new descriptor, the watermark to what the new index has replayed (lower or higher than the old one's), the watermark time and the `bootstrap_*` versions to the export's, records the old index with a rollback watermark, and notifies the worker.
5. **Every transaction of the worker that records an outcome checks the generation**, after taking the watermark row (`_record_done`, `_count_attempt`, catch-up's acknowledgement and dead letter): an update another index acknowledged never marks an event done, counts an attempt or makes a dead letter. The worker follows the descriptor at start, on `target_changed` and on every idle poll.
6. **Translation against a built index** (`built_through = B`): a record's first event above `B` is a replace (nothing records which expander wrote a revision, so a `DIFF` against the export's re-expansion is never trusted); dead letters at or below `B` are covered by the build and no longer widen or poison later events; with `built_through` unknown (legacy) translation is unchanged.
7. **Rollback** is a swap back to the immediate previous index while it still serves and while the sidecar datasets are as at the swap, with watermark `min(old watermark, a settled horizon before the swap, lowest pending id − 1)`.
8. **Interlocks.** A sidecar load or unload and a rebuild before its swap exclude each other (each writes, then reads the other's mark); no rebuild starts during an unfinished bulk load, and none swaps when a load finished after its snapshot. One rebuild, rollback or stop at a time (`QLEVER_REBUILD_LOCK`); the state is the `qlever_rebuild` row and a run resumes from its phase.
9. **Servers and directories.** Only servers this step started are stopped, only with `stop_command(name, port)`; the previous one serves at least 10 minutes. Only directories inside `LAE_QLEVER_DATA_DIR` that this step created are removed, two generations back. A legacy index is never stopped or removed.
10. **The export reads published records only** (`version >= 1`): a never-published draft skeleton is no longer put into a rebuilt index.

## Alternatives considered
- **Replay from a time margin below the watermark** (questions Step 1.11 item 5): no margin is provably enough for a transaction that stays open; the settled watermark and horizon are exact.
- **Replay only `done` events above the watermark** (the guide): loses an event pending at replay time and done on the old index before the swap.
- **Set the new watermark to the export watermark and let catch-up resend everything**: correct, but resends hours of events after the swap and grows the new index's delta for nothing.
- **Stop the sync worker for the swap**: needs a handshake with another process; the generation check gives the same guarantee without stopping anything.
- **Compare URLs instead of generations**: a rollback brings the old URL back, so a stale client would pass.
- **Force `REPLACE` for every replayed event, or only when versions differ**: the first is needless after a record's first event; the second cannot be decided without recording the expander version per revision (a migration and a change to publish; left as an owner question).
- **Change dead letters at or below the build to `done`**: not reversible by a rollback; the `built_through` rule is per index.
- **QLever's `cmd=rebuild-index`**: drops the text index (Spike S1 §7).

## Consequences
- After every rebuild, each record's first edit is a replace: the delta grows by the record's triples once per edited record, not by the changed lines.
- Sidecar loads wait for a running rebuild (hours at 10M records).
- Green servers are started detached by `qlever start` and restarted by the scheduler job if they die; systemd supervises only the legacy unit.
- `lae bootstrap build-index` refuses once a managed index exists.
