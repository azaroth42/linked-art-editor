# Spike: how to make autocomplete and search fast enough (#304, #305, #306, #318)

**Result: both targets can be met on this Mac at 5.3M records, but only by changing the shape of
the data, not by settings.** Autocomplete from a PostgreSQL names table answers at p95 28 ms (one
word) and 74 ms (several words) with 100 clients. Search over extra "flattened" triples answers
complete, facets included, at p95 158 ms with 10 clients. With 100 clients the result page takes
p95 109 ms if facet queries are limited to four at a time, while the facet counts take about
1,030 ms: **with 100 clients searching at once, the counts miss 500 ms on this machine.** No
QLever setting rescues today's queries.

These are timings of the queries, sent directly to QLever and PostgreSQL. **Nothing was measured
through the API**, because nothing in the product was changed.

| Target | Today | Recommended shape |
| :-- | --: | --: |
| Autocomplete p95 < 100 ms, 100 clients | 9,545 ms, 24 % failed | **28 ms** one word, **74 ms** several words, 0 failed |
| Faceted search p95 < 500 ms, 1 client | 9,506 ms, 24 % failed | **34 ms**, 0 failed |
| The same, 10 clients (as in the Step 2.20 gate) | 9,706 ms, 30 % failed | **158 ms**, 0 failed |
| The same, 100 clients | 10,040 ms, all but 1 of 400 failed | page and total only: **281 ms**; page **109 ms** with counts at **1,031 ms**; 0 failed |

| | |
| :-- | :-- |
| Date | 2026-12-23 |
| Machine | Apple M5 Max, 18 cores, 128 GB, internal SSD, macOS. Shared: the owner's test instance (its own QLever server, API and database) ran throughout in light use, and the machine's usual background programs. |
| Data | **5,318,151 records and about 3.4M Getty sidecar entities**; index of 573,306,659 triples |
| Software | QLever **0.7.0**, PostgreSQL 18 (Postgres.app, stock settings), `main` at `1474b83` |
| Scripts | `scripts/perf/spike/`; local only, never in CI |

**Not like for like with `docs/perf/phase-2-load.md`.** That report measured 3M records, without
the full Getty sidecars, on QLever 0.6.0, through the API, with 4 threads. "Today" here is the
same query text on 5.3M records plus the sidecars, on 0.7.0, with 14 threads, without the API. No
0.6.0 server was run, so nothing here says whether 0.7.0 is faster than 0.6.0.

## 1. How it was measured

- **Isolation.** All servers ran on ports 7320–7329 with their own index files. "Today's index" is
  a copy of the test instance's index; the others were built from a read-only export of its
  database. PostgreSQL experiments used a separate database. No load was sent to the owner's
  servers. The machine is shared, however, so a small part of every timing is other work.
- **Inputs.** Drawn at random from a 3 % sample of `entity_labels`. Autocomplete: prefixes of 2 to
  8 letters of label words, for Person and Group, Place, or Type; a second list has two or three
  words, the last one cut short. Search: ten shapes in equal parts (landing page, one class, class
  and facet, one word, a common word, two and three words, word with class, with facet, with dates).
- **One search is eight queries**: the page, the total and six facets, sent together, as
  `lae.search.facets` does. "All" is the time until the last of them answered.
- **Cold and warm.** "Cold" means that QLever's result cache was cleared first. The operating
  system's file cache was never cleared, so no figure shows a disk that has not been read.
- **Limits.** Each query was given 9.5 s, as in ADR-0071. A failed query counts with the time it
  took, so a p95 near 9,500 ms means "failed". QLever with 14 threads, 32 GB of memory, 16 GB of it
  cache, unless stated.
- **The measuring client.** The first runs used `httpx` and hit a limit of the client (section 7).
  All figures for 10 and 100 clients come from later runs with a small client written for this.

## 2. Today's queries on 0.7.0

| Run | Clients | n | p50 | **p95** | max | Failed | Load average |
| :-- | --: | --: | --: | --: | --: | --: | :-- |
| Search, all 8 queries | 1 | 100 | 247 | **9,506** | 9,512 | 24 | 3–24 |
| Search, all 8 queries | 10 | 300 | 5,749 | **9,706** | 10,003 | 90 | up to 43–48 |
| Search, all 8 queries | 100 | 400 | 10,008 | **10,040** | 10,046 | 399 | up to 43–48 |
| Autocomplete | 1 | 210 | 295 | **1,106** | 2,291 | 0 | |
| Autocomplete, repeated (warm) | 1 | 210 | 4 | **9** | 13 | 0 | |
| Autocomplete | 10 | 420 | 573 | **6,749** | 9,529 | 12 | |
| Autocomplete | 100 | 1,000 | 9,533 | **9,545** | 9,577 | 244 | up to 43–48 |

Times in ms. With one client the landing page and the facets of a class without a word failed
every time (10 of 10 each), and a common word failed 4 times in 10. A warm repeat does not help
these searches (22 of 100 still failed), because a query that never finishes is never cached.
Two-letter prefixes are the slowest in autocomplete (p95 1,832 ms with one client).

**Why it is slow.** The measured causes are:

1. **Testing each URI with a regular expression.** `FILTER(!REGEX(STR(?s), …))` keeps inner nodes
   out. For the class LinguisticObject it reads the URI strings of 24.35M nodes to find 2.1M
   records: about 8.3 s, against 46 ms for the same count without it.
2. **Joining through name nodes.** `museum` reads 48.6M name rows and 22.9M labels, about 2.1 s.
3. **Reading strings in general.** Anything that needs text (`STR`, `REGEX`, `STRLEN`) reads the
   vocabulary file. Ranking by the shortest name costs 333 ms for `museum*`, against 61 ms unranked.

## 3. Changing only the query or only the settings

One client, 100 searches, same index:

| Change | p50 | p95 | Failed | Conclusion |
| :-- | --: | --: | --: | :-- |
| page query as today | 70 | 9,504 | 13 | |
| (b) no `GROUP BY`, URIs only | 33 | 9,503 | 10 | helps the median only |
| (a) and (b), no regular expression | 20 | 657 | 0 | the regular expression causes the failures |
| (a) all 8 queries, no regular expression | 87 | 1,875 | 0 | still misses 500 ms; and it lets inner nodes into the results, so it needs the marker |
| autocomplete, no regular expression | 302 | 959 | 0 | no real gain: the text join is the cost there |
| last word by `ql:has-word` instead of the text index | 337 (all) | 9,506 (all) | 26 | fixes #318, not the speed |

(c) QLever's text score is the word's frequency in the literal. Ranking by it is cheap (73 ms
against 333 ms for `museum*`) but does not prefer short or exact names. (d) Facets on four separate
connections with a 2 s limit, 10 clients: the page query still failed 51 times in 300, so
separating them is not enough by itself with today's queries. (e) Counting at most 10,001 matches
gave no gain on the flattened shape (p95 169 ms against 158 ms), so exact totals can stay.

**Server settings (#306)**, measured on the flattened shape of section 4 because today's queries
fail under any of them:

| Setting | 10 clients p95 | 100 clients p95 | Searches/s at 100 |
| :-- | --: | --: | --: |
| 4 threads | 169 | 1,212 | 95 |
| 8 threads | 153 | 1,001 | 112 |
| **14 threads** (default since ADR-0071) | 158 | 1,001 | 114 |
| 18 threads (one per core) | 163 | 943 | 124 |
| 36 threads | 230 | 1,034 | 121 |
| 14 threads, 4 GB memory, 2 GB cache | 177 | 1,127 | 101 |
| 14 threads, 200 cache entries instead of 10,000 | 242 | 1,609 | 68 |

The current defaults are right; the number of cache entries matters most. The limit on threads for
one query, the lazy-scan settings and a larger cache for lazy results changed nothing measurable.

**Can one slow query starve the others?** One slow search (8 slow queries) next to 10 fast clients
raised their p95 only from 158 to 189 ms. Three slow searches (24 slow queries, more than the 14
threads) made 10 of 1,000 fast searches fail after 10 s. With a limit of 1 s on the slow queries
none failed, and the p95 was 1,005 ms. So starvation begins when slow queries outnumber the
threads, and a **short `timeout` per query is an effective protection**.

## 4. Changing the index: marker and flattened triples

The export wrote these extra triples for each published record (`export_shape.py`):

| Triple | Purpose |
| :-- | :-- |
| `<record> ix:record <class>` | the marker: this is a published record |
| `ix:classified_as`, `ix:made_of`, `ix:carried_out_by`, `ix:language` | the facet value directly on the record, instead of paths of up to three steps |
| `ix:has_iiif true` | the image facet |
| `ix:begin`, `ix:end` | first and last year as integers |
| `ix:word "museum"` | each distinct word of the label, names and identifiers |
| `ix:len` | length of the shortest text, for ranking |

A search then intersects sorted lists of record ids and reads no strings.

| Run | Clients | n | Page p50 / p95 | All p50 / **p95** / max | Searches/s |
| :-- | --: | --: | --: | --: | --: |
| flattened | 1 | 500 | 11 / 32 | 14 / **34** / 166 | 63 |
| flattened | 10 | 2,000 | 74 / 140 | 84 / **158** / 298 | 113 |
| flattened | 100 | 3,000 | 848 / 987 | 861 / **1,001** / 1,408 | 114 |
| repeated cold / warm | 10 | 2,000 | 72 / 138 | 82 / **156** cold, 82 / **151** warm | 114 / 116 |
| repeated cold / warm | 100 | 3,000 | 836 / 958 | 850 / **971** cold, 856 / **956** warm | 116 |
| page and total only | 100 | 3,000 | 183 / 281 | 184 / **281** / 476 | 509 |
| at most 4 facet queries at once | 10 | 1,000 | 9 / 38 | 90 / **136** / 347 | 105 |
| at most 4 facet queries at once | 100 | 2,000 | **9 / 109** | 894 / **1,031** / 1,590 | 109 |
| marker only, facets as today | 1 | 200 | 30 / 506 | 36 / **584** / 3,984 | 5.5 |
| marker only, facets as today | 10 | 400 | 118 / 3,743 | 162 / **3,743** / 9,514 (14 failed) | 12.6 |

No query failed except where stated. Load average 2 to 33, mostly from these runs. The marker alone
is not enough; the flattened facets and words are needed. At 10 or more clients QLever used about
15.6 of the 18 cores: the limit is processor time, about 930 queries a second.

**Same answers.** 60 searches were compared with today's queries. Every search with an equal total
had identical facet counts. Totals differ in two ways:

- **Several words** found more in 4 of 6 two-word and 2 of 6 three-word searches (for example 2,918
  → 2,985), because the words may stand in different names of one record. Today all words must be in
  one name. This is a change of meaning for the owner to confirm (`owner-questions.md`, B47).
- One word (`la`) found 516,472 instead of 516,460. The cause was not looked for.

**Cost**

| | Today | Flattened |
| :-- | --: | --: |
| Triples | 573.3M | 672.5M (**+17 %**, 18.7 per record, 13.7 of them words) |
| Index on disk | 20 GB, of which the text index about 3.5 GB | 19 GB **without** a text index |
| Index build | 3 min 3 s, plus **10 min 41 s** for the text index | **3 min 2 s** |
| Extra work in the export | | 335 s of processor time for all records (63 µs each), in a run of 1,710 s |
| Update for one record | p50 13 / p95 19 ms | p50 20 / p95 26 ms |

The two builds ran at different times with different options (memory, priority), so compare them
only roughly. Removing the text index is what pays for the extra triples.

**Vocabulary in memory.** The option `in-memory-compressed` raised throughput by about 22 % (10
clients p95 140 ms, 100 clients 850 ms) and used 12.3 GB of memory. It is a choice for a host with
memory to spare.

**A materialized view for words** (the LUX design) took 3.3 s and 265 MB to write but was no faster
than plain triples (`museum`: 3–4 against 3 ms). It does not see updates. While it was loaded,
QLever answered an *ordinary* query from the stale view and missed a new record, unless started
with `--enable-materialized-view-query-rewrite false`. We should not use views here.

**Three traps in writing the queries**

1. Match a prefix with a range, `FILTER(?w >= "de" && ?w < "de\uffff")` (7 ms for `de*`).
   `STRSTARTS(?w, "de")` takes 253 ms, `STRSTARTS(STR(?w), "de")` over 30 s, and
   `REGEX(?w, "^de")` **misses words that were added by an update**.
2. Put each range into its own sub-select. Written flat, one search with dates took 15.6 s instead
   of 35 ms.
3. Order by a second key (`?facet`, `?s`). Otherwise ties change places at the limit.

## 5. Updates while people search (#306), and #318

| Situation | Update p50 / p95 | Search at the same time (all, p95) |
| :-- | --: | --: |
| alone | 20 / 26 ms | |
| 10 clients searching | 46 / 58 ms | 266 ms |
| 100 clients, at most 4 facet queries | 53 / 65 ms | page 59 ms, all 2,507 ms |
| 100 clients | 72 / 86 ms (n = 60) | 1,988 ms |
| alone, after 1.02M triples were added since the build | **604 / 637 ms** | |

n = 200 updates except where stated. Search itself did not slow down after 1.02M added triples (10
clients p95 169 ms). **Each update did**, because its cost grows with everything added since the last
build. One million is also today's rebuild threshold (`qlever_rebuild_threshold`). The extra triples
make each publish add about 18 % more, so that point comes sooner. At 604 ms an update, a single
sync worker manages fewer than two a second (inference from the latency).

**#318, cause confirmed.** The last word of every search goes to the text index
(`ql:contains-word`), and QLever builds that only when it builds the index. On 0.7.0, after an
`INSERT`, the label triple, `ql:has-word` and our own `ix:word` were all found at once, while
`ql:contains-word` returned nothing. Today's page query returned no row for the new record, and the
same query with `ql:has-word` found it. The new words also survived a restart. **The flattened shape
removes #318**: all records added in the update runs were found by their new word afterwards.

## 6. Autocomplete from PostgreSQL

The tables hold 8.77M entities (records and Getty), 19.1M names and 78.4M words. The pool is the
API's size, 25 connections. The idea is to keep words **already sorted by rank** for each class and
each two- and three-letter beginning, so that a short prefix reads the first 60 entries and stops.
Longer prefixes read their range of words. Several words are looked up first as the start of a name;
if that gives fewer than 20 results, a full-text index finds the names that contain them all.

| Input | Clients | n | p50 | **p95** | max |
| :-- | --: | --: | --: | --: | --: |
| one word | 1 | 1,050 | 1.3 | **5.1** | 18 |
| one word | 10 | 1,050 | 1.0 | **3.0** | 17 |
| one word | 100 | 6,000 | 7.1 | **28.2** | 102 |
| two letters only | 100 | 857 | 8.0 | **28.2** | 64 |
| several words | 1 | 1,050 | 2.9 | **21.2** | 108 |
| several words | 10 | 1,050 | 2.7 | **23.4** | 105 |
| several words | 100 | 6,000 | 31.7 | **73.6** | 243 |
| one word, **all classes at once** | 100 | 6,000 | 35.4 | **68.0** | 159 |

Milliseconds; no failures; load average 1.5 to 4.4. The PostgreSQL cache was warm.

Designs that did not win: a plain range on the word (100 clients p95 46 ms, two letters 88 ms);
trigram search (one client p95 1,794 ms, measured under load); several words without a stored word
list (100 clients p95 157 ms, slowest 9.5 s).

The definitions are in `names_tables.sql` and `names_indexes.sql` in `scripts/perf/spike/`. The text
columns need the `C` collation, or the range conditions cannot use the indexes. The tables read
here were unlogged; this affects writing, not reading.

| Cost | |
| :-- | :-- |
| Size | words 4.4 GB + indexes 10.8 GB; names 2.6 GB + indexes 2.1 GB; entities 2.0 GB: **about 22 GB** |
| Time to build | about 7 minutes in one connection (the sum of the steps, some measured while the export ran) |
| Replacing the names of one record | **p50 0.7 / p95 1.4 / max 9 ms** (1,000 replacements, 9.3 words on average) |

The write cost was measured with all indexes in place on normal (logged) tables, but holding a
tenth of the entities; with all of them it should be slightly higher (inference).

## 7. A limit in our own HTTP client

Against a stub server that answers at once, `httpx` 0.28.1 (with `httpcore` 1.0.9) made 2,544
requests a second over one open connection, 1,482 over 10, 364 over 50 and **304 over 100**: its
connection pool gets slower as it grows. The API sends its QLever queries through one shared `httpx`
client. At eight queries for each search that would cap one API process at about 38 searches a
second (inference; not measured in the API). The client must be measured, and probably replaced by
one with a simpler pool, or D will not deliver these figures at 100 clients.

## 8. Recommendation

### C. Autocomplete: PostgreSQL names tables, as in section 6

- Tables: names (folded text, length, stored word list with the class) and words (class, word,
  rank); indexes on the first two and first three letters in rank order, on the word, and on the
  entity. Rank is the name's length, with names that start with the typed text first.
- Write a record's rows in the publish transaction. Autocomplete then sees a new record at once.
- Fold case and accents the same way in the writer and the query.
- **Expected:** p95 of about 30 ms for one word and 75 ms for several at 100 clients, plus the API's
  own time, which was not measured. The margin for several words is thin.
- **Risks:** about 22 GB of tables, about 34 GB at 10M (inference). Storing the class as a small
  number instead of text would make them smaller (not tried). Bulk load must drop and rebuild the
  indexes, and the sidecar refresh must fill the same tables.

### D. Search: flattened triples, no text index, page first

1. Write the triples of section 4 in the expander. This changes `EXPANDER_VERSION`; the export, the
   sync worker and the audit must all know them.
2. Query the page and the total first, as URIs only, and take labels from PostgreSQL.
3. Load the facets in a separate request, with **at most four facet queries at a time** in the API
   and a limit of 1 to 2 s; show the page without counts if they are late. The allowed
   minute of staleness makes a shared cache for landing and class pages worthwhile (not measured).
4. Drop the text index. `lae.sync.rebuild` checks a new index with `ql:contains-word`; that check,
   and anything else that uses the text index, must change first.
5. Keep 14 threads, 32 GB and 10,000 cache entries on this Mac.
6. Rank by the length of the record's **label**. The spike used the shortest text of any kind, which
   puts short identifiers first. The cost should be the same (inference).
7. Lower the rebuild threshold, or measure publish-to-index time close to it (section 5).

- **Expected:** p95 of about 35 ms with one client and 160 ms with 10; with 100 clients the page at
  about 110 ms and the counts at about 1 s, plus the API's own time.
- **Risks:** the extra triples are visible to `/sparql` users and to the audit. A graph of their own
  might separate them, but its effect on speed was not measured.

### At 10 million records

This section is inference. Autocomplete reads in index order, so it should hardly change. Search
costs processor time in proportion to the matches: about 1.9 times as much, so about 60 full
searches a second on this Mac. One and 10 clients should stay under 500 ms; with 100 clients the
counts would take about 2 s. **Counts under 500 ms for 100 simultaneous searches need two to four
times this Mac's processing power** (more cores, or several read-only QLever servers), **or cached
counts.** A server with 8 cores would have roughly half this Mac's capacity or less.

## 9. Not verified

- Anything through the API: JSON, sessions, label lookup, the browser.
- 10M records, a Linux server, 8 cores, or a disk whose files are not in memory.
- QLever 0.6.0 on this data, and the effect of 0.7.0 by itself.
- `/sparql` users' queries running next to searches.
- Longer runs than about 45 s, and real search logs: the inputs are drawn from names at random.
- Publishing through the product. Updates were sent straight to QLever, one at a time.
- The one-word difference (`la`) in section 4.
