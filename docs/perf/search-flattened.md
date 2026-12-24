# Faceted search on flattened triples at full size (issues #305, #318, #306; PR 2)

Contract `docs/contracts/2.20d-search-flattened.md` §8, ADR-0074. The write side alone was measured
with PR 1 (`search-write-side.md`).

**The gate of #305 is met:** 10 clients get a page and the total in 71 ms and the counts in 208 ms
(p95; the limit is 500 ms for both), and no request failed and no count was missing. The day before,
80 % of these requests failed (`phase-2-load.md` §4).

| Measurement (p95) | Limit | Result |
| :-- | :-- | :-- |
| 1 client: page and total / counts | < 150 / < 250 ms | **45 / 72 ms** |
| **10 clients: page and total / counts** | **< 500 / < 500 ms, 0 failed, 0 missing** | **71 / 208 ms, 0, 0** |
| 100 clients: page and total / counts | < 500 ms / reported | **90 ms** / 1,703 ms, 0 failed, 0 missing |
| publish to QLever, no other load | < 1 s | **0.32 s** |
| publish to QLever while 10 clients search | < 1 s | **0.42 s** |
| the same, index beyond the rebuild threshold | < 2 s | **0.47 s** |
| publish to found by `/api/search` by a new word, no other load | < 1.5 s | **0.35 s** (0.42 s from sending the publish) |
| searches of 10 clients meanwhile: page / counts | < 500 ms | **149 / 417 ms**; beyond the threshold 159 / 453 ms |
| equivalence with the old search, 600 searches | no unexplained difference | **0** |

| | |
| :-- | :-- |
| Date | 2026-12-24 |
| Machine | Apple M5 Max, 18 cores, 128 GB, macOS 26.6.2. **Shared**: the owner's test instance (light use) and its PostgreSQL server ran beside; load averages below |
| Software | this branch; QLever 0.7.0; PostgreSQL 18.7 with stock settings |
| Data | a copy of the full-size database: 5,318,151 published records, and AAT, ULAN and TGN; 498 million triples, 98.4 million of them search triples |
| Stack | one process each of `api`, `crdt-ws` and `sync-worker`; QLever with the defaults of `deploy/Qleverfile` (14 threads, 32G, cache 16G) |

These measurements run locally only, never in CI.

## 1. The same answers as before

`scripts/perf/search_equivalence.py`: 200,000 records drawn from the full database; from one export
one index with the search triples and one without them, with a text index; `/api/search` of commit
`6ec4078` beside today's `/api/search` and `/api/search/facets`. 600 searches; compared are the total,
the set of the first 500 URIs, and every facet count.

The script also reads the records from the export and works out by itself, in Python, what the old and
the new rules find. Each endpoint is held against its own rules, so an error in the new search is seen
even where the old one had it too.

**No unexplained difference.** 441 of the 600 searches gave the same answer in everything; 578 found
something. No request failed on either side.

| Class (contract §8.1) | Searches | Totals that differ | Counts that differ | URIs only new | URIs only old |
| :-- | --: | --: | --: | --: | --: |
| words in different names of a record (1) | 53 | 53 | 1,163 | 2,154 | |
| accents, apostrophes, special letters, marks (2) | 76 | 58 | 1,550 | 586 | 426 |
| Turkish `İ`, raised and lowered digits (3) | 6 | 1 | 11 | 2 | 5 |
| order: another page of the same set (4) | 92 | | | 20,435 | 20,595 |
| no active row in PostgreSQL (5) | 0 | | | | |
| an unfinished word in another script (6) | 1 | | | | |
| a date at the edge of a year (7) | 0 | | | | |
| old request failed, or the word is newer (8) | 0 | | | | |
| **unexplained** | **0** | | | | |

A search can be in several classes. The one of class 6 is the Hebrew `פון`, whose last letter has
another form at the end of a word; QLever takes both as equal, so `פונו` is found too. The old search
found it as well. The URIs only the old search gave are words it cut at a mark or a lowered digit
(`no` found `Kerav̱nós` and `C₈H₁₁NO₂`).

Two more sets of 600 searches (`--seed 7`, `--seed 99`): 450 and 441 the same. Seed 7 has nothing
unexplained. Seed 99 has one search, `1968`, that finds one record more than the script's rules:
`١٩٦٨`, the same digits in Arabic script. **Old and new search gave the same answer there.** It is what
the contract's §0.2 measured ("digits of other scripts count as equal"), but the script puts a search
in class 6 by the script of what was *typed*. The script was left as it is.

**The script was changed after the first run**, always in how it reads records and in its model of the
*old* search, never in what counts as allowed. Every output is kept beside the first
(`/tmp/lae-i305/results/equivalence-run*`, scripts in `eq-script/`):

| Run | Unexplained | Changed afterwards |
| :-- | --: | :-- |
| 0 | stopped by hand after 250 searches | `Rules.gained` built the same sets again for every record; now once a search. No result was printed before |
| 1 | 110 searches | (a) the script kept only the first 64 words of a name, a limit for *names of autocomplete* (`fold_words`), where the index has every word (`fold_text`, contract §2.1): the new search was right in all 96 cases. (b) QLever's text index split words at raised and lowered digits, and before lowering them; the model did it the other way round. (c) For an unfinished word `ł ø đ ħ æ œ ß` and the Hebrew final letters sort as `l o d h ae oe ss` and the usual letters; the model knew accents only. The search for a reason uses (b) and (c) too |
| 2 | 1 search (`no`) | `Nº` sorts as `No`: compatibility forms are taken apart (NFKD) |
| 3 | 0; with `--seed 7` 1 search (`الا`) | an alef with hamza sorts as a letter of its own (asked of QLever: 375 texts for `الا*`, 924 for `الأ*`); the model took the hamza for an accent. So the old search missed what the new one finds: class 2 |
| 4 | 0 (seeds 20261224 and 7), 1 (seed 99, above) | |

## 2. Searches through the API

`scripts/perf/search_bench.py`: every search sends its two requests at the same time, as the page
does; the caller is signed in, so no page is cached. Before each run it waits 61 s, so that no count is
remembered, and clears QLever's cache. No search is sent twice. Three repetitions with other searches;
the figures are medians of the three p50 and p95.

| Run | Searches | Page and total p50 / **p95** | Counts p50 / **p95** | Failed | Missing | Searches a second | Load average before → after |
| :-- | --: | --: | --: | --: | --: | --: | :-- |
| 1 client | 3 × 500 | 21 / **45** ms | 22 / **72** ms | 0 | 0 | 32 | 1.3 → 2.6 |
| **10 clients** | 3 × 2,000 | 33 / **71** ms | 139 / **208** ms | **0** | **0** | 61 to 73 | 1.3 … 4.8 → 10 |
| 100 clients | 3 × 3,000 | 35 / **90** ms | 1,457 / **1,703** ms | 0 | 0 | 67 to 69 | 5 → 14 |
| 10 clients, two processes, 2 slots each | 3 × 2,000 | 27 / **58** ms | 122 / **291** ms | 0 | 0 | 65 to 81 | 3 → 9 |

- The single repetitions with 10 clients: page 64, 71, 72 ms; counts 202, 224, 208 ms; the slowest
  request of the 12,000 took 459 ms.
- The gate again with `main` merged into the branch (idle connections to QLever are now dropped after
  2 s), on the index of the second rebuild, while others worked on the machine (load average 9 to 15
  before each run, 20 to 26 after): page **106** ms, counts **295** ms, nothing failed or missing.
- At 100 clients the counts wait for their turn (four at a time); the pages do not. The slowest count
  took 2.1 s, far from the 5 s after which one is left out. Page p99 was 508 to 548 ms.
- The slowest shapes are several classes (page 116 ms, counts 366 ms at 10 clients) and several types.
- With the page numbers there are only a few hundred different "class only" and "class and facet"
  searches. As none is sent twice, the later runs have none of them: at 10 clients the first repetition
  has all shapes, at 100 clients those two are absent. They are among the fast ones.
- About one search in six found nothing (words with a filter that does not fit).

## 3. Publishing

`scripts/load/publish_storm.py`, 480 s each, one after the other on the index of §4. Some of the
loaded records cannot be published (`LAE-PUB-003`: schema errors), so 11 are started each second to
publish at least 5. "Found" is new here (`--search-probe-every 5`): the time from the answer to the
publish until `GET /api/search` finds the record by a word that no record had before.

| Run | Published a second | Published | Added triples, before → after | Publish to QLever p50 / **p95** / p99 / max, s | Found p50 / **p95** / max, s | Load average |
| :-- | --: | --: | :-- | :-- | :-- | :-- |
| no other load | 9.0 | 4,324 | 0 → 137,486 | 0.192 / **0.321** / 0.337 / 1.765 | 0.194 / **0.354** / 0.385 | 7.4 → 2.9 |
| 10 clients searching | 9.9 | 4,758 | 137,486 → 164,148 | 0.251 / **0.421** / 0.514 / 0.888 | 0.257 / **0.404** / 0.498 | 4.0 → 17 |
| 10 clients searching, beyond the threshold | 10.4 | 4,992 | 540,710 → 562,203 | 0.271 / **0.466** / 0.574 / 1.298 | 0.268 / **0.456** / 0.594 | 1.9 → 16 |

Every event was done and every new word was found (856, 938 and 990 asked). No search request failed and no
count was missing in either run with searches:

| Searches of 10 clients meanwhile | Searches | Page and total p50 / **p95** | Counts p50 / **p95** |
| :-- | --: | --: | --: |
| 10 clients searching | 17,877 | 72 / **149** ms | 279 / **417** ms |
| beyond the threshold | 16,176 | 79 / **159** ms | 311 / **453** ms |

"No other load" for "found" includes the probes themselves, one search for every fifth publish.

**The events of a batch commit** (`scripts/load/batch_backlog.py`, the worker paused during the commit
so that all of them wait at once): 970, 988 and 989 events, empty after **8.7, 8.9 and 9.4 s**, with
289,292, 412,424 and 540,710 added triples afterwards.

The third batch went past the 450,000 triples the contract names (90 % of the threshold of 500,000), so
the last run started at 540,710: harder than asked. No scheduler ran, so no rebuild began.

## 4. Building the index

`lae qlever rebuild`, 11 export workers, no text index:

| | First rebuild | Second rebuild |
| :-- | :-- | :-- |
| Beside it | the tests and the equivalence of this branch; load 9 to 25 | other work on the shared Mac; load 13 to 48 |
| Export | 31 min 17 s | 40 min 34 s |
| … search triples | 98,351,760 | 98,352,181 |
| … file | 6.98 GB (gzip) | 6.98 GB |
| **Index build** | **2 min 1 s**, 10.8 GiB peak | **2 min 7 s**, 10.5 GiB peak |
| Index | 498,249,462 different triples, **14.4 GB** | 498,249,594, 14.4 GB |
| **`lae qlever rebuild` in all** | **33 min 20 s** | **42 min 42 s** |

With a text index (PR 1, the same data) the build took 10 min 51 s and the index 18.7 GB. The export is
now nearly the whole of a rebuild. Neither run had the machine to itself.

During the second rebuild and its swap, from one index with search triples to another, a search every
second was answered without a gap.

**The simple way of upgrading.** The new code ran on the old index from the start of the rebuild. A
search every second answered 503 `LAE-SEARCH-007` until the swap, and 200 with results from the second
of the swap on, without a restart: **33 min 20 s** from the start of the rebuild. Nothing was published in
this time. The other way (search available throughout) was
not tried as a whole; its parts are tested.

## 5. What this does not tell

- Not on the deployment host, not on Linux, and not with 10M records (contract §8.5).
- `in-memory-compressed` was not measured again; the figures in `deploy/README.md` are the spike's.
- No other user's load but the owner's light use; no `/sparql` load beside the searches.
- The equivalence was compared on 200,000 records, not on all.

## 6. The review's measurements (Fable 5.2, 2026-12-24)

Same machine and stack. It was never quiet: a backup and a security scanner of the machine and other
agents' tests ran beside; the load average before each run is given.

**A small index was slow, and is not any more.** Rehearsing the upgrade on 4,288 records showed what
the full size hides. Asked for the records of a range of words at once (the first text of the prefix
condition), QLever 0.7.0 reads an index of fewer than about 16,000 records by subject and compares every
word of every record as text. Cold, one query, by the number of `ix:word` triples:

| `ix:word` triples (records) | first text | words first (now) |
| :-- | --: | --: |
| 60,000 (3,949) | 750 to 890 ms | 3 to 4 ms |
| 120,000 (7,935) | 910 to 1,930 ms | 3 to 5 ms |
| 250,000 (16,729) | 2 to 5 ms | 3 to 6 ms |
| 72 million (5,318,151): `berli`, 7,091 records | 2 to 3 ms | 3 to 4 ms |
| the same: `th`, 1,254,285 records (total / page / one facet) | 20 to 24 / 85 to 94 / 71 to 78 ms | 26 to 33 / 91 to 97 / 76 ms |
| the same: `co`, 1,259,435 records (total) | 33 to 38 ms | 40 to 45 ms |

On the rehearsal's stack (QLever with 4 threads, the values for a small machine) 2 publishes a second
with a search for each new word gave, with the first text: publish to QLever p50 7.3 s, 2 of 5 words
not found, `LAE-SEARCH-008`; with the words first: publish to QLever p95 0.30 s, found p95 0.30 s, 10 of
10 found. `tests/sync/test_search_qlever.py::test_a_prefix_is_fast_on_a_small_index` keeps it so.

**The gate again**, other searches (`--seed 4242` before the change, `--seed 5151` after it); medians of
three repetitions, p95:

| Run | Page and total | Counts | Failed, missing | Load average before the repetitions |
| :-- | --: | --: | --: | :-- |
| before the change: 1 client | 48 ms | 65 ms | 0, 0 | 4.0, 6.1, 5.1 |
| before the change: **10 clients** | **75 ms** | **243 ms** | **0, 0** | 5.5, 7.4, 8.0 |
| after it: 1 client | 56 ms | 70 ms | 0, 0 | 3.8, 6.2, 9.3 |
| after it: **10 clients** | **87 ms** | **258 ms** | **0, 0** | 7.3, 11.5, 15.0 |
| after it: 100 clients | 126 ms | 2,139 ms | 0, 0 | 14.4, 9.0, 17.9 |

**The two shapes that ran out** in §2 ("class only", "class and facet"), measured on their own and cold:
before each round 61 s without a request and QLever's cache cleared. "Class only" has 11 different
searches (the landing page and ten classes); with more clients than that they repeat, as they do for
real users. "Class and facet" never repeats. Before the change of the prefix text, which these do not
use; load average 3.4 to 5.4.

| Clients | Shape | Searches | Page and total p50 / p95 / max | Counts p50 / p95 / max | Failed, missing |
| --: | :-- | --: | :-- | :-- | :-- |
| 1 | class only | 11 | 13 / 39 / 39 ms | 37 / 230 / 230 ms | 0, 0 |
| 1 | class and facet | 60 | 5 / 25 / 34 ms | 17 / 55 / 187 ms | 0, 0 |
| 10 | class only, all at once | 11 | 88 / 101 / 101 ms | 205 / 310 / 310 ms | 0, 0 |
| 10 | class and facet | 300 | 16 / 37 / 65 ms | 59 / 97 / 267 ms | 0, 0 |
| 100 | class only | 300 | 259 / 465 / 712 ms | 272 / 702 / 1,057 ms | 0, 0 |
| 100 | class and facet | 600 | 21 / 209 / 343 ms | 530 / 963 / 1,137 ms | 0, 0 |

The slowest single count was all 2.1 million texts by type: 230 ms.

**The answers, checked against the records.** Three samples of 300 records drawn from PostgreSQL, their
words, classes, facet values, images and years read from the stored JSON, not from the index: about
6,000 searches a sample through the API (words, an unfinished last word, each filter the record has and
one it has not, two classes, dates that include and exclude it). Every record was found where it must
be and never where it must not; of 89,000 hits on the pages looked at, every one matched the search, was
an active record and stood in the order of label length and URI; 4,506 facet counts of searches with up
to 500 results equalled a count over the records; the totals of all 15 classes equalled PostgreSQL's.
No difference.

