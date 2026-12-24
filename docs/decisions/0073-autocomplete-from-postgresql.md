# ADR-0073: Autocomplete from PostgreSQL names tables

**Status:** Accepted · **Date:** 2026-12-23 · **Decided by:** Rob Sanderson (2026-12-23: PostgreSQL rather than a QLever word view; the target of 100 ms stays); details by the contract `docs/contracts/2.20c-postgres-autocomplete.md` (Claude Opus 5.6; owner-questions B48) · **Recorded by:** Claude · **Amends:** ADR-0001 (autocomplete leaves QLever; search and backlinks stay), ADR-0057 (sidecar rows reach autocomplete through the names tables, not the overlay), ADR-0071 items 2 and 4 (autocomplete no longer queries QLever), register F4 (migration `0020` is Phase 2's)

## Context
Autocomplete must answer within 100 ms (p95) for 100 clients. At 3M records it took 14.9 s (#304). The spike (`docs/spikes/2026-12-perf-qlever.md`) showed that joins through name nodes are the cost in QLever, and that PostgreSQL tables with words sorted by rank answer in 28 ms (one word) and 74 ms (several). QLever's text index also misses everything published since it was built, so each request already asked PostgreSQL as well.

A prototype for the contract added three facts. One API process serves about 1,300 such requests a second, so at 100 clients the process, not the database, is the limit. The connection pool serves waiting requests out of order (p50 74, p95 225 ms). And requiring whole words to match exactly, as the spike did, loses answers people get today (`rem van`).

## Decision
1. **Three tables** beside `entity_labels`: `autocomplete_entities` (class, all names as written, life years, parents), `autocomplete_names` and `autocomplete_words` (folded, with rank). Foreign keys with `ON DELETE CASCADE` from `entity_labels` remove an entity's rows wherever its label row is removed.
2. **Names are written in the publish transaction.** Bulk and sidecar loads write the facts and mark the entity `pending`; its words are built afterwards from that one row. A build, a crash and a repair all use the same step.
3. **One fold function** in Python for writer and query: compatibility decomposition, case folding, accents and modifier letters dropped, ten special letters replaced, words of letters, digits and marks. It has a version; another version needs a full rebuild.
4. **Every typed word is a prefix**, as today. Words of three or more letters are looked up; shorter ones are checked against the name.
5. **QLever is not used at all**, not for the context line and not as a fallback. While the tables are built the answer is 503 `LAE-SEARCH-005`; an existing database is filled before its processes are restarted, so users need not see it.
6. **A gate of 8 requests per process, first come first served,** stands in front of the database, and a statement may take 2 s (503 `LAE-SEARCH-006`).
7. The class is stored as a small number from an append-only list in the code.

## Alternatives considered
- **A QLever word view, or flattened triples:** the owner chose PostgreSQL; a view does not see updates.
- **Names in `entity_labels`:** filling a new column would rewrite 8.75M rows and all their indexes.
- **Triggers on `entity_labels`:** they cannot see all names, and folding would have to exist a second time, in SQL.
- **Falling back to QLever during a build:** keeps both designs and their tests alive, on an index the search redesign removes.
- **Trigram search:** p95 1.8 s for one client in the spike.
- **A larger pool instead of a gate:** more connections than stock PostgreSQL allows, and still no order.

## Consequences
- A published or renamed record is found at once, by every one of its names, and with QLever down.
- About 17 to 18 GB more in PostgreSQL at 5.3M records with the Getty vocabularies; about 27 GB at 10M (inference). Backups grow by as much.
- A publish that changes names takes a few milliseconds longer (p95 8.5 ms measured); one that does not, writes nothing.
- Accents and punctuation no longer matter. Combinations of only one- and two-letter words match only the start of a name.
- A first load of a large sidecar needs a rebuild of the indexes (minutes without autocomplete) or some hours in the background.
- Several words at 100 clients without a pause are expected at 100 to 130 ms with one API process.
- The migrations named in the Phase 3 guide move up by one number.
