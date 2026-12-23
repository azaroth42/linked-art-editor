# Phase 2 load and performance gate (Step 2.20) — 3M records, partial gate

**This is a partial gate.** The guide asks for 10M records; the owner chose 3M records on the
development Mac (owner-questions A13, option (c), 2026-12-23). **The 10M gate is still owed**
(issue #56 stays open). What 3M can and cannot tell us is in §7.

**Result: the bulk load and the blue/green rebuild work at 3M (no lost publish across two swaps); every latency target fails, and the rebuild's export pushes some public searches over their timeout.**

| Target (guide, Step 2.20 Verify) | Measured at 3M | |
| :-- | :-- | :-- |
| Autocomplete p95 < 100 ms (100 clients, 1,000 queries) | **p95 14,859 ms** (p50 8,029 ms); 1 client p95 649 ms | **fails** (#304) |
| Faceted search p95 < 500 ms | 10 clients: **80 % of requests 503** (QLever 10 s timeout); p95 of the answered 14,057 ms. 1 client: p95 7,090 ms, 13 % 503 | **fails** (#305) |
| Publish-to-QLever p95 < 1 s during the benchmark | During the benchmark: **p95 63.7 s** for the 309 of 2,400 publishes that succeeded; 2,091 failed with 500. Alone (no query load): p95 0.275 s | **fails** (#303, #306) |
| Zero non-200 public responses during the rebuild | Second rebuild, light load: **49 of 3,226** public requests 503 (search/autocomplete timeouts, 40 during the export); 0 at the swap; 0 for `/id/` and `/sparql`; the same load before the rebuild: 0 of 469 | **fails** (#309); the swap itself is clean |

The bootstrap took **about 61 minutes** for 3M LUX records (load 35 min, export 15 min, index
build 11 min), which projects to about 3.3–3.6 h at 10M, inside the 8-hour window. One LUX record
stopped the load (#302); it was removed from the input and the load resumed.

| | |
| :-- | :-- |
| Date | 2026-12-23 |
| Machine | Apple M5 Max, 18 cores, 128 GB RAM, internal SSD (3.6 TB data volume, **788 GB free** at the start), macOS 26.6.2. Shared: other agents' processes and CrowdStrike/CrashPlan ran throughout; the 1-minute load average was 7–11 before the run, 40–80 during the load, export and index build (this run's 18 workers plus others), 9–13 during the benchmarks. |
| Software | `main` at `850b643` plus this PR's scripts; Python 3.12 (uv); PostgreSQL 18.7 (Postgres.app, stock settings); QLever 0.6.0 (Homebrew) with `deploy/Qleverfile` (`NUM_THREADS = 4`, `MEMORY_FOR_QUERIES = 4G`, `CACHE_MAX_SIZE = 2G`) |
| Stack | One process each, as in `deploy/Procfile`: `lae api` (9056), `lae crdt-ws` (9556), `lae sync-worker` (`/metrics` 9856), `qlever-server` (7056, `PERSIST_UPDATES`, access token). Database `lae_i56`. `LAE_DEV_USER` with the Editor role instead of a login, so every request is signed in and the API's anonymous 60 s search cache is never used (the uncached cost). No scheduler (the rebuild ran with `lae qlever rebuild` in the foreground). |
| Scripts | `scripts/load/bootstrap_1m.sh` (`COUNT=3000000`, `LUX_LMDB=…`) with the new `scripts/load/sample_lux_lmdb.py`; new `scripts/perf/autocomplete_bench.py`, `scripts/perf/search_bench.py`, `scripts/perf/rebuild_watch.py`; `scripts/load/publish_storm.py` |

These measurements run locally only, never in CI.

## 1. Data: 3M records sampled from the LUX LMDB store

The JSON Lines dump 1.22 used (`lux/dataset/jsonl/`) is no longer on disk. The owner pointed to
the full LUX dataset in the LUX instance's LMDB store,
`/Users/rs2668/Development/lux/instance/data/merged.lmdb` (103 GB; `meta.store`: format 1, keys
`uuid`, zlib level 1, index blocks of 30 16-byte keys, **44,021,243 records**, created
2026-11-24; essentially the 44,017,795 of the 1.22 dump). It was opened read-only with
`lock=False`; nothing was written next to it. **The data is real LUX data, not synthetic.** (A
first start with the S6 generator was stopped after the generator step when the LMDB store was
offered; nothing of it was kept.)

`scripts/load/sample_lux_lmdb.py` draws the sample as 1.22 did, with one difference in what is
hashed: every record's key is the keyed BLAKE2b-64 (key `lae-step-2.20`) of its **16-byte UUID
key in the store** (1.22 hashed the `id` string of the dump), so the sample is chosen from a scan
of the `index` database alone without decompressing 44M values; the 3M smallest keys are the
sample, so every class is in proportion to the store. The values are read in key order by 8
processes and written as bare JSON Lines.

| | |
| :-- | :-- |
| Sample | 3,000,000 records, 23,074,551,688 bytes, SHA-256 `d40775e67a1292d38c8e49e981114a38b0098989c103b2f411cb52bafa21b0e3`; 85 s (index scan 19 s, reading 46 s) |
| By class | LinguisticObject 1,054,403; HumanMadeObject 1,013,063; Person 365,375; DigitalObject 364,392; Group 69,905; Place 41,874; Type 34,143; VisualItem 22,332; Set 21,541; Activity 12,046; Period 837; Language 80; Material 5; Currency 3; MeasurementUnit 1 |
| Loaded input | the sample less one record (#302): 2,999,999 lines, 23,074,530,805 bytes, SHA-256 `fc2cebd317a30ffde7cd6afa72150c112065bb532c945a77370a3a9d390b2806` |

Both files were deleted after the load; the manifest stays in `/tmp/lae-i56/3m/`.

## 2. Bulk bootstrap

Defaults as on `main`: 18 workers, 4 `COPY` streams, batches of 10,000 (load) and 500 (export);
`LAE_BASE_URI=http://127.0.0.1:9056/id/`, so every record is re-minted (ADR-0030).

| Stage | Wall | Notes |
| :-- | --: | :-- |
| sample (LMDB) | 85.1 s | above |
| `aat-labels` | 4.5 s | 58,799 AAT terms |
| `load`, first run | ≈ 1,507 s | pass 1 at 1,570–1,790 records/s; **stopped** at 2,709,991 records written: `index row size 3112 exceeds btree version 4 maximum 2704 for index "ix_entity_labels_type_lower_label"` (#302). The record's derived label is 3,080 bytes; it is the only one of the 3M that does not fit (140 labels are over 1,500 bytes). |
| `load`, resumed | 573.7 s | the same input without that record: 2,709,991 skipped as already loaded (`LAE-BOOT-006`, 208 s to read and skip), 289,999 written, 9 rejected (3 `LAE-BOOT-003`, 6 `LAE-BOOT-007`); pass 2 over all 2,999,990 records 145.7 s (11,060,293 references rewritten, 68,666,502 `_label`s stripped); 14,572 metatypes harvested |
| `export-nt` | 926.9 s | 2,999,990 records, **212,107,902 triples** (70.7 per record, as at 1M), 117,598 sidecar quads, 47.7 GB; 3,244 records/s, worker CPU 4.2 ms per record, workers 75 % busy |
| `build-index` | 639.9 s | **212,225,500 distinct triples**, peak RSS 5.18 GiB, index 8.59 GB, ready 2.6 s after the build. Phases: parse 66 s, vocabulary merge 49 s, permutations 125 s, **text index 394 s (62 %, one core)** |
| **Bootstrap (aat-labels + load + export-nt + build-index)** | **≈ 3,652 s (61 min)** | 2,999,990 records loaded |

Database after the load: 27 GB (`records` 22 GB, `entity_labels` 2.4 GB); 1,387,749 records
(46 %) have open QA findings (1.22's 1M sample: 80 %; the schema findings differ since then).

## 3. Autocomplete

`scripts/perf/autocomplete_bench.py`: `--clients` concurrent clients send `--queries` distinct
prefixes (2–6 characters, from random `entity_labels` words of the requested classes; `types`
rotates through `Person,Group`, `Place`, `Type`), each client sending its next request when its
previous answer is complete; QLever's cache cleared first; 20 warm-up requests not counted.
`entity_labels`: 435,273 Person/Group, 41,874 Place, 92,942 Type rows.

| Run | Clients | Queries | p50 | **p95** | p99 | Throughput | Failed |
| :-- | --: | --: | --: | --: | --: | --: | --: |
| **gate** (alone) | 100 | 1,000 | 8,029 ms | **14,859 ms** | 16,135 ms | 12.1/s | 0 |
| alone | 10 | 200 | 800 ms | 1,692 ms | 2,216 ms | 11.2/s | 0 |
| alone | 1 | 200 | 306 ms | 649 ms | 1,104 ms | 3.4/s | 0 |
| with publishes (§5) | 100 | 1,000 | 8,750 ms | 18,858 ms | 30,498 ms | 7.3/s | 342 (180 × 500, 162 dropped connections) |

One client, p95 by class: Person,Group 578 ms, Place 311 ms, Type 1,060 ms; by length: 2
characters 1,104 ms, 3: 530 ms, 4–6: 408–458 ms. At 1M (Step 1.22) the one-client p95 was
211 ms; it triples at 3M. **The API is throughput bound at about 12 answers a second:** QLever
answers 4 queries at a time (`NUM_THREADS = 4`) at roughly 300 ms each, so 100 clients wait in a
queue (100 / 12 ≈ 8 s, the measured median). More concurrency only lengthens the queue. #304
has the options; they are those of `docs/spikes/P1-exit-measurements.md` §4.3.

## 4. Faceted search

`scripts/perf/search_bench.py`: `GET /api/search` with seven query shapes in rotation (one word;
two words, the second a prefix; word + its record's class; word + a `classified_as` value; word +
a century; `class=HumanMadeObject` + a `classified_as` value; a class alone, page 1–20), every
query distinct, words from random record labels, facet values the 50 most frequent types of
HumanMadeObject records; QLever's cache cleared first. Every answer counts all facets.

| Run | Clients | Queries | Answered | 503 `LAE-SEARCH-003` | 500 / dropped | p50 / **p95** of the answered | p95 of all requests |
| :-- | --: | --: | --: | --: | --: | :-- | --: |
| **gate** (alone) | 10 | 350 | 70 | **280 (80 %)** | 0 | 7,013 / **14,057 ms** | 13,955 ms |
| alone | 1 | 70 | 61 | 9 (13 %) | 0 | 643 / 7,090 ms | (≥ 10 s) |
| with publishes (§5) | 10 | 350 | 73 | 231 | 23 / 23 | 15,905 / 36,890 ms | 38,792 ms |

Every 503 is QLever not answering within the API's 10 s timeout (`ReadTimeout`). With one
client, narrow queries are fast (two words: p50 79 ms; word + class: p50 98 ms) and broad ones
are not: browsing a class with no text failed 4 times in 6 and took 6.6 s when it answered
(55,889 matches); a common word (`the`) fails. With 10 clients the long queries keep QLever's 4
threads busy (QLever keeps running a query after the API gives up, up to its own 60 s), so even
narrow queries wait and time out. The facet counts are the likely cost: each facet is a
`COUNT(DISTINCT ?s)` over the whole match set (§ "Facet counts" of `lae.search.facets`), linear in
the matches. #305 has the options.

## 5. Publish to QLever during the benchmark

`scripts/load/publish_storm.py --rate 5 --duration 480` (open loop: GET, y-sync WebSocket, one
`Name` edit, validate, publish) ran while §3's 100-client autocomplete run and §4's 10-client
search run went one after the other. It started 30 s before them; autocomplete took 138 s, search
517 s, so the publishes covered autocomplete and the first 5 minutes of search.

| | With the benchmark | Alone (5/s for 120 s) |
| :-- | :-- | :-- |
| Publishes started / succeeded | 2,400 / **309** | 600 / 600 |
| Failed | 1,807 non-JSON 500s, 282 HTTP errors, 2 dropped (all: database pool, below) | none |
| **Publish to QLever** (`processed_at − created_at`) | p50 0.280 s, **p95 63.7 s**, max 66.8 s | p50 0.264 s, **p95 0.275 s**, max 0.373 s |
| Visible in QLever (`ASK` probe) | p95 28.6 s, 10 of 63 probes timed out (30 s) | p95 0.282 s, none timed out |
| `sync_lag_seconds` | p95 36.5 s, max 66.8 s | p95 0.251 s |
| Publish HTTP request | p95 43.0 s | p95 0.079 s |

Two causes, both opened as issues:

1. **The API's database pool runs out (#303).** `lae api` uses SQLAlchemy's default pool, 5
   connections plus 10 overflow, and autocomplete and search hold their session while they wait
   for QLever (0.3 s to over 10 s at 3M). With more than 15 of them in flight every other request
   waits for a connection, and after 30 s gets 500 `QueuePool limit of size 5 overflow 10
   reached`: 2,292 such 500s in this run, most of them publishes and validations.
2. **Updates queue behind queries in QLever (#306).** The sync worker's SPARQL updates go to the
   same server, whose 4 threads are busy with long queries, so the 309 publishes that got through
   waited up to 67 s to be applied (alone: 0.27 s).

Without query load publish-to-QLever is as at 1M (0.27 s, set by the worker's 0.25 s batching
window). (A first combined run is not counted: the api had no `LAE_CRDT_WS_URL` and
`LAE_INTERNAL_TOKEN`, so every publish answered 503 `LAE-CRDT-009`; its autocomplete run (p95 12.7 s at
100 clients) agrees with the gate run.)

## 6. Blue/green rebuild at 3M

Two full rebuilds ran with `lae qlever rebuild` (Step 2.18, ADR-0059) against the running
stack, `LAE_QLEVER_DATA_DIR=/tmp/lae-i56/qlever-rebuilds`, `LAE_QLEVER_REBUILD_PORTS=7356,7056`,
with publishes at 1 per second (`publish_storm.py --rate 1`) throughout and
`scripts/perf/rebuild_watch.py` sending public requests and recording every status. **They also
stand in for B40's 1M rebuild check, which was never run**: a rebuild from the legacy index
(generation 0 → 1, port 7056 → 7356) and one from a managed index to a managed index (1 → 2,
7356 → 7056), at 3M.

| | Rebuild 1 (0 → 1) | Rebuild 2 (1 → 2) |
| :-- | --: | --: |
| Export to `.nq.gz` (settled watermark) | 1,264 s (workers 56 % busy) | 881 s (80 %) |
| `qlever index` | 715 s | 582 s |
| Start and checks | 3 s | 2 s |
| Replay of the events since the export (every record's first event a full replace, ADR-0059 item 6) | 393 s, events 961–3,330 | 381 s, events 3,973–5,817 |
| **Total, request to swap** | **2,375 s (39.6 min)** | **1,847 s (30.8 min)** |
| Export / new index | 3.46 GB / 8.59 GB, 212,225,500 triples, peak RSS 5.28 GiB | 3.46 GB / 8.60 GB, peak RSS 5.23 GiB |
| Free disk before / after | 754.8 / 746.8 GB | 746.7 / 738.4 GB |
| Query load (`rebuild_watch.py`) | 2 clients each for `/id/`, search (one word), autocomplete (2+ characters); `/sparql` every 2 s | `--narrow`: 1 client each, one request a second; search two words, autocomplete 4+ characters; `/sparql` every 2 s |
| Same load before the rebuild | 22 of 24 search/autocomplete requests already 503 | 469 requests, **0 non-200** (3 min) |
| **Public non-200 during the rebuild** | 785 of 21,170: 752 search/autocomplete 503 `LAE-SEARCH-003`, 32 `/sparql` 504, 1 `/sparql` 503 | **49 of 3,226**, all search/autocomplete 503 `LAE-SEARCH-003`; 40 of them in the export phase |
| Non-200 within 60 s of the swap | 15 of 1,025 (the same 503s, spread over the minute) | 1 of 195 (48 s before the swap) |
| `/id/{uuid}` (Postgres) | 19,868 requests, 0 non-200, p95 10.8 ms | 2,014, 0 non-200, p95 6.4 ms |

**Verdict: fails on the letter of the target, for a reason that is not the swap.** In rebuild 2
every failure is QLever not answering within the API's 10 s, as in §4; none is a 502, a refused
connection or a wrong answer at the switch. (In rebuild 1, under the heavy load, the live server
was overloaded enough that one `/sparql` answer was 503 `LAE-SPARQL-011`, QLever unreachable,
and the sync worker once failed to connect, both during the export and long before the swap.) With a query load the index carries without any failure (rebuild
2's baseline), the rebuild still produced 49 503s, 40 of them while the export ran 18 worker
processes and PostgreSQL on the machine that also serves the live index (#309). At the swap the
sync worker logged `sync_target_changed` and moved on within a second, and readers followed.

**No publish was lost.** Rebuild 1: 2,998 of 3,000 publishes succeeded (2 refused by validation,
`LAE-PUB-003`), all 2,998 outbox events `done`; after the swap every one of the 1,676 records
published since the bootstrap has its current name in the new index (an `ASK` per record).
Rebuild 2: 3,000 of 3,000 publishes succeeded and were `done`; once they had drained, all 1,677
records published since the bootstrap had their current name in the new index (none missing).
During rebuild 1 the heavy query load also starved the sync worker: its updates to
the live index timed out (30 s) 33 times, and publish-to-QLever p95 was 1,051 s for those
publishes (the replay into the new index had them all before the swap). That is #306 again.
Under rebuild 2's light load the worker kept up: publish-to-QLever p50 0.30 s, **p95 5.9 s**,
max 26 s (`sync_lag_seconds` p95 5.4 s) over the whole rebuild, against 0.27 s without a rebuild;
the slow ones fall in the export phase, as the 503s do (#309).

## 7. What 3M tells us about 10M

**What it shows.** Loading real LUX data scales linearly from 1M to 3M: per record, the load and
export cost what they did at 1M (export 70.7 triples per record both times), and the index build
grows slightly faster than linear (2.6 s per million triples at 1M, 3.0 s at 3M: `b ≈ 1.14`).
The bootstrap tooling, the resume of an interrupted load, and the blue/green rebuild work at 3M on this machine, and the 8-hour window
holds with margin. **What it cannot show.** Query latency is not linear in the data: autocomplete
and search cost grows with the number of matches, and both already fail at 3M by one to two
orders of magnitude, so 10M can only be worse on the same design; the 10M numbers are needed
after #303–#306 and #309 are fixed, not before. Memory headroom (QLever's 4 GB query memory and 2 GB cache;
PostgreSQL stock settings) was not pressed at 3M and may be at 10M. A 3M sample has 3M of the 44M
records' cross-references, so link-heavy queries (backlinks, facet joins on agents) see fewer
targets than the full set would.

**Projection to 10M** (linear in records, index build `b = 1.08–1.14` as in 1.22):

| | 3M measured | 10M projected |
| :-- | --: | --: |
| `load` (pass 1 at about 1,700 records/s, without this run's failed first attempt) | ≈ 1,900 s | ≈ 1.7–1.9 h |
| `export-nt` | 927 s | ≈ 52 min |
| `build-index` | 640 s | ≈ 40–45 min (707M triples) |
| **Bootstrap** | **≈ 61 min** | **≈ 3.3–3.6 h** |
| Disk: sample / database / export / index | 23 / 27 / 48 / 8.6 GB | ≈ 77 / 90 / 160 / 29 GB |
| Rebuild, request to swap | 31–40 min | ≈ 1.7–2.2 h |

**Peak disk of this run: 84.9 GB** (files in `/tmp/lae-i56` 57.5 GB plus the database 27.4 GB),
at the end of `export-nt`, when the input sample (23 GB; held twice for a while because of the
#302 workaround) and the growing 48 GB export were on disk together; free space never fell below
705 GB (the floor was 150 GB). Without the workaround the bootstrap peak would be at the index
build: sample 23 + export 48 + index 8.6 + database 27 ≈ 107 GB. During the rebuilds the peak was
59.5 GB (database 29 GB, the live and the previous index 8.6 GB each, the new export and index).
At 10M, scale those by about 3.3: ≈ 350 GB for the bootstrap and ≈ 200 GB for a rebuild.

## 8. Reproducing

```
source /tmp/lae-i56/env.sh   # LAE_DATABASE_URL, LAE_BASE_URI, LAE_QLEVER_*, LAE_API_PORT, LAE_CRDT_WS_PORT,
                             # LAE_CRDT_WS_URL, LAE_INTERNAL_TOKEN, LAE_SYNC_METRICS_PORT, LAE_DEV_USER,
                             # LAE_QLEVER_DATA_DIR, LAE_QLEVER_REBUILD_PORTS (values in §6)
WORK=/tmp/lae-i56/3m COUNT=3000000 LUX_LMDB=/Users/rs2668/Development/lux/instance/data/merged.lmdb \
  INDEX_NAME=lae_i56 QLEVER_PORT=7056 RECORD_DOC=0 \
  AAT_CSV=../linkedart-parser/data/aat_dataset.csv scripts/load/bootstrap_1m.sh
# start lae api, lae crdt-ws, lae sync-worker on that database (api needs LAE_CRDT_WS_URL and the
# same LAE_INTERNAL_TOKEN as crdt-ws, or every publish answers 503 LAE-CRDT-009 / 401 LAE-CRDT-001)
uv run --project backend python scripts/perf/autocomplete_bench.py --api http://127.0.0.1:9056 \
  --qlever http://127.0.0.1:7056 --qlever-token "$LAE_QLEVER_ACCESS_TOKEN" --database-url "$LAE_DATABASE_URL"
uv run --project backend python scripts/perf/search_bench.py --api http://127.0.0.1:9056 \
  --qlever http://127.0.0.1:7056 --qlever-token "$LAE_QLEVER_ACCESS_TOKEN" --database-url "$LAE_DATABASE_URL"
uv run --project backend python scripts/load/publish_storm.py --rate 5 --duration 480 …  # alongside
uv run --project backend python scripts/perf/rebuild_watch.py --api http://127.0.0.1:9056 \
  --database-url "$LAE_DATABASE_URL" --stop-file /tmp/stop-watch &
uv run --project backend lae qlever rebuild --reason "…"
```

Raw results (not committed): `/tmp/lae-i56/results/*.json`, `/tmp/lae-i56/3m/summaries/`.
