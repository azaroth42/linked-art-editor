# Search triples: publishing and building at full size (issues #305, #306; PR 1)

Contract `docs/contracts/2.20d-search-flattened.md` §8.3 and §8.4, ADR-0074. Only the write side:
the new search, and publishing while clients search (#306's target), are measured with PR 2, in
`search-flattened.md`.

| Measurement | Limit | Result |
| :-- | :-- | :-- |
| publish to QLever, no other load, p95 | < 1 s | **0.32 s** |
| the same with the index at 90 % of the rebuild threshold (450,000 of 500,000 added triples), p95 | < 2 s | **0.36 s** |
| 983 waiting events of one batch commit, until the queue is empty | reported | **9.1 s** |
| audit of the index with search triples | 0 differences | **0** in 9,545 records |

| | |
| :-- | :-- |
| Date | 2026-12-24 |
| Machine | Apple M5 Max, 18 cores, 128 GB, macOS 26.6.2. **Shared** with the owner's test instance (light use) on the same PostgreSQL server; load averages below |
| Software | this branch; QLever 0.7.0; PostgreSQL 18.7 with stock settings |
| Data | a copy of the full-size database: 5,318,151 published records, and AAT, ULAN and TGN |

These measurements run locally only, never in CI.

## 1. Publishing

`scripts/load/publish_storm.py`, 480 s each, on the index of §3 and one after the other. About
half of the storm's records, drawn from the loaded sample, are refused (`LAE-PUB-003`: they have
schema errors since the load), so the first run at `--rate 5` published only 2.2 a second; the
others were started faster to reach 5.

| Run | Started / published per s | Published | Added triples, before → after | Publish to QLever p50 / **p95** / p99 / max, s | Visible to a query p95, s | Load average |
| :-- | :-- | --: | :-- | :-- | --: | :-- |
| no other load | 5 / 2.2 | 1,068 | 0 → 33,566 | 0.290 / **0.322** / 0.334 / 0.403 | 0.312 | 4.1 → 2.8 |
| no other load | 11 / 6.3 | 3,010 | 33,566 → 96,204 | 0.212 / **0.320** / 0.335 / 0.388 | 0.308 | 1.2 → 2.2 |
| near the threshold | 9 / 7.4 | 3,572 | 447,401 → 471,863 | 0.190 / **0.358** / 0.398 / 0.440 | 0.362 | 1.3 → 1.7 |

No event failed. Up to 0.25 s of each figure is the worker's wait for more events. "Added triples" is QLever's
`qlever_delta_triples`: inserted and deleted ones together. **The third run had no searches beside
it**; the search of today would keep QLever's threads busy, which is what PR 2 changes.

## 2. The events of a batch commit

`scripts/load/batch_backlog.py`: find-and-replace batches that change `classified_as` of 1,000
objects, all changed for the first time since the build, so each event retracts and inserts the
whole record (about 125 added triples a record).

| Batch | Worker | Events | Commit, s | Until the queue is empty, s | Added triples afterwards |
| :-- | :-- | --: | --: | --: | --: |
| 1 | running | 990 | 47.0 | 1.7 | 221,470 |
| 2 | paused during the commit | 983 | 45.9 | **9.1** | 345,120 |
| 3 | paused during the commit | 809 | 40.8 | 7.8 | 447,401 |

A commit publishes its records in groups of about 200 every 9 s, and the worker empties each group's
events in under 2 s. So 1,000 events never wait at once in practice; the paused worker shows what
would happen if they did: 50 events in 0.45 s. (Records with new warnings are left out of a commit,
hence 983 events.)

Before this change the same 50 events were about 850 operations. The spike put that at more than a
minute at 250,000 added triples (contract §0.2, an inference); it was not measured again here.

## 3. Building an index with search triples

`lae qlever rebuild`, 11 export workers, with this branch's tests running beside it:

| | |
| :-- | :-- |
| Export | 30 min 45 s, 2,910 records/s |
| … records' own triples | 391,352,170 |
| … search triples | 98,350,255, 18.5 a record, for each of the 5,318,151 records |
| … vocabulary quads | 8,545,807 |
| … file | 6.98 GB (gzip) |
| Index build | 10 min 51 s, 13.6 GiB peak |
| Index | 498,248,233 different triples, 18.7 GB |
| **`lae qlever rebuild` in all** | **41 min 38 s** |

Over 208,793 records (§5) the search triples made the index 12 % larger (826 MB for 737 MB).

## 4. The index holds what it should

`lae qlever audit`, both graphs, no difference and nothing skipped:

- 5,000 random records after the build (288 s, most of it for drawing them; since issue #329
  drawing takes 4 to 6 s, at a load average of 31 to 39);
- after all runs above, **every** one of the 4,545 records published since the build (10,432
  events), by the audit's own code with another selection of records.

## 5. Search answers as before

Two indexes of the same 208,793 records, one with and one without the search triples; 200 searches
of today's `/api/search` (one to three words, 83 with a cut last word; with and without class and
dates), 8 queries each. **All 1,600 answers were identical, in the same order**; 603 were not empty.
Together they took 41.2 s on either index.

## 6. What this does not tell

- Nothing was measured with searches running (§8.3 rows 2 and 6), nor "found by `/api/search`"
  (row 4): PR 2.
- Not on the deployment host, and not with 10M records.
- The time of the same runs with the old write path, on the same day and index.
