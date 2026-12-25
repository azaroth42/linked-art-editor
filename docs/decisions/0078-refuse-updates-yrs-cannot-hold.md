# ADR-0078: Refuse CRDT updates yrs cannot hold, from their bytes

**Status:** Accepted · **Date:** 2026-12-24 · **Decided by:** Claude Opus 5.6 while fixing issue #345; damaged drafts opening read-only confirmed by Rob Sanderson 2026-12-24 (owner-questions B51) · **Recorded by:** Claude · **Amends:** ADR-0047 (item 4: completeness is judged only for updates that pass this), ADR-0070 (an update that lists a client twice is refused)

## Context
Two updates of 24 to 30 bytes, sent by anyone with `edit_draft`, made a draft impossible to open: a struct at clock 2^32 - 1, then one of the same client at clock 0. The room accepted both. After that yrs panicked wherever the draft was encoded or loaded: sockets were dropped, `api` got no answer, and a restart did not help.

The room decides with `is_integrated` whether an update arrived complete, and that relies on yrs's own state vector. yrs computes with clocks as signed 32-bit numbers. Beyond 2^31 - 1 it integrates a struct with a gap before it and reports it as complete.

Looking for the rule turned up two more cases with ordinary clocks, both on `main`: an update that lists a client twice with overlapping ranges corrupts yrs's memory, and a value nested about 30,000 deep (60 KB) overflows its stack. Either can end the whole `crdt-ws` process.

## Decision
1. **A walk over the bytes comes first.** `check_ranges` reads every update once, before yrs or any document sees it.
2. **Clocks above 2^31 - 1 are refused**, wherever an update names one: sections, ends of structs, origins, parents, delete ranges. Reason `"clock-out-of-range"`, `LAE-CRDT-010`, final `4422`.
3. **Shapes that Yjs never writes, and that yrs reads differently or does not survive, are not an update** (`4400`, `LAE-CRDT-006`). The list is in contract 1.8b §3 item 14.
4. **An accepted update must leave a document that can be encoded.** The check calls `get_update()` on the shadow.
5. **A stored row the walk refuses is left out, and the draft is read-only.** Only if yrs cannot read the rest either is the draft an error (`LAE-CRDT-013`, close code `4423`), and discarding it is the remedy. What rests on a row left out is not shown either. The stored state is walked as yrs writes it: an empty string, which yrs writes after a client cut a surrogate pair, passes there and nowhere else (added in review; contract 1.8b §3 item 15).
6. **pycrdt and yrs are not patched.**

## Alternatives considered
- **Refuse as incomplete (`LAE-CRDT-011`, `4100 resync`),** as the issue suggested: it tells the sender to send the update again with what it depends on. Nothing it could depend on makes it acceptable.
- **Only the clock of each section:** the end of a long range, an origin and a delete range reach the same arithmetic.
- **A bound just below 2^32:** 2^31 + 1 is already integrated with a gap.
- **Compare the state vectors before and after:** yrs reports the wrong one, and by then the shadow holds the update.
- **Catch the panic and go on:** it comes one update too late, when the first one is stored. A stack overflow or corrupted memory cannot be caught.
- **Open a draft with such a row as an error:** simpler, but it would take the co-editors' work away with it.

## Consequences
- Measured for one-character updates in the workload of the benchmark: the walk takes 2 µs on a small record and 9 µs on the largest. Encoding the shadow takes 7 to 9 µs and 0.14 ms (25 to 30 µs and 0.15 ms inside a room on a busy machine). On the largest record both together add 1.3 % to the check. On a small record they add about a quarter, because the check itself takes only 35 to 40 µs there; its limit is 500 µs. An update that holds the whole largest record takes 3 to 5 ms to walk.
- Loading a draft walks its state and rows as well: about 9 ms for 5,000 one-character rows, and 1 ms for every 1,000 structs in the state. In the load benchmark (T5), where the state grows to 60,000 inserts, loads took 30 to 45 ms longer than on `main` (median 101 to 112 against 70 to 72 ms on the small record, 139 to 150 against 103 to 109 ms on the largest; limit 250 ms at p95).
- When Yjs or yrs adds a content type, the walk refuses it until it is taught to read it. `scripts/crdt/yjs_updates.mjs` writes the updates that show this.
- Any client that is not Yjs or yrs has to keep to these shapes.
- One crash is still possible: about 50,000 shared types nested in each other, then a delete of the outermost. They can be built up over many updates, so a check of single updates cannot rule it out (`docs/questions.md`, "Issue #345" item 2; issue #362).
