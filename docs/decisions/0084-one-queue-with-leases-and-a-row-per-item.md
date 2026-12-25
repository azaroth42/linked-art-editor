# ADR-0084: One queue for requested work, with leases and a row per item

**Status:** Proposed · **Date:** 2026-12-24 · **Decided by:** the contract `docs/contracts/3.7-agent-jobs.md` (Claude Opus 5.6) for Step 3.7, issue #64; waits for the owner (owner-questions B58) · **Recorded by:** Claude · **Extends:** ADR-0004

## Context
ADR-0004 decided on a table `agent_jobs` with a runner in the `scheduler` process. The repository already has periodic scheduler jobs, staged batches, and the rebuild and backup runs. None of them is a queue for work that somebody asks for. The guide keeps results in one JSON column and resumes whatever is `running` after a restart.

Measured: with 10,000 items, appending each result to a JSON column took 19 ms at the end and wrote 3.8 GB; a row per item stayed under 1 ms and took 5.4 MB.

## Decision
Exact rules: contract 3.7.

1. **One queue, inside the scheduler process.** Later steps add kinds of jobs, not queues.
2. **A row per item.**
3. **A job is held by a lease** of 60 s with a random token, renewed every 15 s. Every change checks the token. All times are the database's.
4. **The runner owns the loop.** A handler lists the items and does one item.
5. **An item is marked before its first change outside the database.** If the process dies before the mark, the item is repeated. If it dies after, the item is repeated only when its handler says that is safe; otherwise it is reported as "outcome unknown" and the job goes on.
6. **Every item passes the agents' governance** (contract 3.4) with the rights of that moment. Limits make a job wait; lost rights end it.
7. **Repeated starts with one key make one job.**

## Alternatives
- **A queue library** (Celery, arq, Procrastinate). Another service or another schema to run, and governance, waiting for limits and per-item outcomes would still be ours.
- **The scheduler's advisory locks instead of leases.** The lock ends with its connection, so a short database outage would free the job while its runner still works, and a frozen process would hold it without end.
- **Resuming every `running` job at start** (the guide). Two scheduler processes, for a moment during a deploy, would run the same job.
- **Repeating every interrupted item.** Simple, but a statement could be added to a draft twice.
- **Never repeating.** Safe, but each deploy would leave failed items that had not even started to write.
- **Moving batches and imports onto the queue now.** Useful, but it changes working code; left for later.

## Consequences
- After a crash a job pauses for up to a minute.
- A frozen process can still make one change after it lost its lease. The database cannot prevent that; the item is marked, so it is not repeated by a handler that is not safe to repeat.
- Editors sometimes see an item with an unknown outcome and must look at the draft.
- Revoking a token also cancels the jobs it started. A token that only ran out or was rotated does not: the job keeps the scopes it started with.
- A job takes at most four fifths of its agent's calls per minute (contract 3.4), and its waiting is not written as a denial.
- Two jobs may work on one record at once; the room orders them.
- One agent, acting for one person, runs one job at a time. Large jobs take hours at the starting limits.
