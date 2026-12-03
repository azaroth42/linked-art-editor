# ADR-0050: Notifications are written in the writer's transaction; first edits are emitted after the commit; draft validation summaries come from the scheduler

**Status:** Proposed with `docs/contracts/2.9-collab-hooks.md`; accepted when that contract merges · **Date:** 2026-12-03 · **Decided by:** contract 2.9 (Claude Opus 5.5) under the orchestrator's brief for issue #45; Rob Sanderson may override (`docs/questions.md` "Step 2.9") · **Recorded by:** Claude

## Context
Step 2.9 asks for `notify.emit` to be called from publish, merge, delete, comment-with-mention and the first edit of a draft (through a `RoomManager` hook), and for `GET /api/drafts` to filter on "a cached validation summary refreshed on each room save". Publish, merge, delete and batches are multi-row transactions with a fixed lock order (ADR-0044) and deadlock retries. `crdt-ws` persists each update before it applies it, under `Room.lock`, after a shadow projection that already costs up to ~9 ms on the largest records (ADR-0047). Validation of a draft as publish does it (`check_bundle`, ADR-0046) costs a snapshot per bundle member and a full pipeline run. None of this can be slowed or made to fail by notifications, and no notification may be sent for a write that rolled back.

## Decision
1. **Notifications are rows inserted in the writer's own transaction**, by `lae.collab.notify.emit(session, notices)`. It runs one `INSERT … SELECT` that computes every recipient, inside a savepoint whose failure is logged and swallowed. A write and its notifications commit together or not at all. Deadlock retries emit afresh. The emit takes no lock on records, drafts or batches.
2. **Not the outbox.** `outbox_events` is the sync worker's queue, and its `status` drives the referrer check's notion of "unsynced". Notification events there would wake the worker, skew that check, and still need actor and contributor data added in the same transactions.
3. **Batches notify once per batch**, from the transaction in `lae.batch.service._finish` that flips the batch status. That transaction runs exactly once, even for a commit that resumes. Batch versions produce no per-record notification.
4. **The first edit is detected in memory and emitted after the commit.** A draft epoch's first edit is the accepted update appended while `crdt_drafts.last_update_id = 0`. `Room._write` knows this from `self.last_update_id` without I/O. After the apply it calls a synchronous hook that only schedules a task. The task writes `draft_started` in its own transaction, deduplicated by a partial unique index. A crash between the update's commit and the task's loses that one notification. It is never duplicated and never sent for an update that was not persisted.
5. **The validation summary is computed by a scheduler job, keyed by draft state.** `draft_validations` stores the summary with the `(draft_epoch, last_update_id)` it was computed for. Every room save therefore makes it stale at no cost. The job re-checks drafts that are quiet (30 s) and stale, oldest first, 200 per minute, with `check_bundle`. The inbox shows a summary only when its state equals the draft's current state. The table has no foreign key, so the job stays out of the record lock order.

## Alternatives considered
- **Outbox plus a notifier consumer.** Durable without touching the writers only if the existing outbox rows carried actor, contributors and batch. They don't, and the outbox belongs to the sync worker (item 2).
- **Emit after the commit everywhere.** Simple, but loses notifications on a crash or a cancelled request, and adds a post-commit step to every writer.
- **First edit in the same transaction as the append** (a `CASE` on the old `last_update_id`, or a flag column set by the same statement plus a sweep). Durable, but either adds a statement under `Room.lock`, or ties `lae.crdt.store` to notifications and needs a sweeper. `draft_started` is informational; the inbox lists every draft anyway.
- **Validate on every save in `crdt-ws`, or lazily on the inbox query.** The first adds full validation under the room lock. The second makes the inbox's latency proportional to the number of drafts.

## Consequences
- Every writer of item 4 of the contract gains one `emit` call before its commit, and one more lightweight statement batch per transaction.
- `draft_started` is best-effort; every other notification is exactly-once with its write.
- The inbox may show a draft as unchecked for up to about 90 s after it goes quiet, and longer under load, but never with the result of another state of the draft.
- The scheduler now imports the validation pipeline and calls `crdt-ws` for snapshots of changed drafts.
