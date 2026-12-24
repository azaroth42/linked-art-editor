# Autocomplete from PostgreSQL at full size (issue #304)

Contract `docs/contracts/2.20c-postgres-autocomplete.md` §8, ADR-0073. Compare with
`phase-2-load.md` (the endpoint over QLever, 3M records: p95 649 ms with one client, 14,859 ms with
100).

**The gate of #304 is met with one API process: one word of 2 to 6 letters, 100 clients, p95
84 ms, no failure.** None of the adjustments (a) to (d) of §8.1 was needed.

**One limit is missed.** With every word cut short (`joh b`), p95 is 77 ms with one client and
90 ms with ten, where §8.1 asks for less than 50 ms; with all classes 218 and 391 ms. See
"What is slow" below. Every other input is within 50 ms at one and ten clients.

| | |
| :-- | :-- |
| Date | 2026-12-24 |
| Machine | Apple M5 Max, 18 cores, 128 GB, macOS 26.6.2. **Shared**: the owner's test instance ran beside it (light use), on the same PostgreSQL server; load averages below |
| Software | this branch; PostgreSQL 18.7 with **stock settings** (`shared_buffers` 128 MB, `work_mem` 4 MB); QLever 0.7.0 for the comparison only |
| Data | a copy of the owner's test database: 5,318,152 records, and AAT, ULAN and TGN in full (59,601, 408,582 and 2,984,555 entities): **8,771,104 entities**, 19,105,691 names, 63,338,974 words |

These measurements run locally only, never in CI.

## 1. Latency

`scripts/perf/autocomplete_bench.py`: 1,000 queries (3,000 with 100 clients), 100 more to warm up,
three repetitions with other queries, no query twice; the figure is the **median of the three
p95**. The client alone reaches 81,000 to 89,000 requests a second against a stub, so it is not the
limit. The API answers as a signed-in Editor (`LAE_DEV_USER`).

p95 in ms, one API process. "Classes in turn" asks for `Person,Group`, `Place` or `Type`, as the
pickers do; "all" is what the Go to palette asks for.

| Input | Classes | 1 client | 10 clients | 100 clients | Requests/s at 100 | Failed |
| :-- | :-- | --: | --: | --: | --: | --: |
| **one word, 2 to 6 letters** | in turn | 5.9 | 10.0 | **84.2** (gate: 100) | 1,236 | 0 |
| several words, last one cut | in turn | 29.3 | 33.0 | 172.9 | 709 | 0 |
| every word cut short | in turn | **76.6** | **90.4** | 369.0 | 364 | 0 |
| one word | all | 7.7 | 11.5 | 91.4 | 1,156 | 0 |
| several words, last one cut | all | 25.7 | 28.7 | 166.8 | 742 | 0 |
| every word cut short | all | **218.1** | **391.3** | 1,126.0 | 145 | 0 |

Bold and above 50 ms: outside the limit for 1 and 10 clients. Two processes, 100 clients, each with
`LAE_DB_POOL_SIZE=8` and `LAE_DB_MAX_OVERFLOW=8`:

| Input | Classes in turn | All classes |
| :-- | --: | --: |
| one word | 56.6 | 68.3 |
| several words, last one cut | 114.1 | 123.8 |
| every word cut short | 300.1 | 1,001.5 |

The 1-minute load average was 3.3 to 7.5 during the runs with one process and 6.0 to 10.6 with two.

The contract expected 100 to 130 ms for several words with one process, from a prototype over ten
copies of a tenth of the data. The real vocabulary has far more different words, so a cut word
stands for more of them; and each request now also reads the context.

## 2. Two changes to the statement of several words

Both were made after a first run, and neither changes an answer.

| p95 in ms, one process | 1 client | 10 clients | 100 clients | Failed (of 15,000) |
| :-- | --: | --: | --: | --: |
| several words, all classes: contract's statement | 193.6 | 250.1 | 1,107.7 | 13 |
| … one index scan, `work_mem` 64 MB | 25.7 | 28.7 | 166.8 | 0 |
| every word cut, in turn: contract's statement | 102.3 | 120.4 | 712.8 | 20 |
| … one index scan, `work_mem` 64 MB | 76.6 | 90.4 | 369.0 | 0 |
| every word cut, all classes: contract's statement | 473.6 | 593.7 | 2,876.1 | 285 |
| … one index scan, `work_mem` 64 MB | 218.1 | 391.3 | 1,126.0 | 0 |

- **One scan for all classes.** Most of the time goes into finding all words with a beginning. The
  statement of §2.6 did that once for each class (17 times for the palette). The classes are now in
  the same `tsquery` (`& ('~2' | '~3')`), or left out when all are asked for. Over 555 inputs both
  statements gave the same entities with the same ranks.
- **`work_mem` 64 MB** for the transaction. `com d` matches 60,000 names; with 4 MB the bitmap
  becomes inexact and 6.2M other names are checked: 2.9 s instead of 0.4 s. The failures were
  statements over 2 s (`LAE-SEARCH-006`).

## 3. What is slow

A word of three or four letters with only one- or two-letter words beside it (`joh b`, `wil c`,
`com d`). These are 22 % of the inputs of "every word cut short"; with three letters p95 is 161 ms
with one client and 675 ms with all classes. The index finds tens of thousands of names, and each is
read from the table to check the short word and to find the shortest. With stock settings most of
these pages come from the system's cache each time, not from PostgreSQL's own. Not tried: larger
`shared_buffers`; the table in the order of its classes; an index in rank order for such words.
Inputs with two words of three letters or more have a p95 of 40 ms, those with none 4 ms.

**Tried in the review** (2026-12-24; the statement alone, one connection, third run, ms). The names
table and its two search indexes were copied to a private PostgreSQL with `shared_buffers` 8 GB:

| Words looked up; classes; short word | Names found by the index | 128 MB (stock) | 8 GB |
| :-- | --: | --: | --: |
| `joh`; Person, Group; `b` | 160,747 | 340 | 82 |
| `wil`; Person, Group; `c` | | 295 | 79 |
| `mar`; Person, Group; `a` | | 517 | 141 |
| `joh`; all; `b` | 216,103 | 561 | 89 |
| `com`; all; `d` | | 797 | 295 |
| `joh` and `smi`; Person, Group | | 34 | 34 |

A page from PostgreSQL's own cache costs about 0.5 µs here, one from the system's cache about 7 µs,
and `joh b` reads 48,000 of them. So larger `shared_buffers` make these inputs about four times
faster, and they stay above 50 ms: with the pages at hand, the time is that of reading 160,000 to
1,500,000 rows to find the 60 shortest. **No change of the statement within the contract's tables
removes that.** What would: an index in rank order for names by the beginning of each word (a new
table or index of about the size of `autocomplete_words`, a change of the contract), so that such
an input reads the shortest names first and stops. Not built.

The 2 s limit of a statement: 2,250 requests of only the broadest such inputs (`the a`, `and o`,
`com d`, … the 15 most common beginnings of three letters, all classes) took at most 0.82 s with
one client and 1.41 s with 8, and none was cancelled. With 100 clients and nothing but these
inputs, 266 of 1,500 waited more than 5 s for a slot and got 503 `LAE-SEARCH-006`, as designed
(13 such searches a second is what one process does).

## 4. Writing and building

| | |
| :-- | :-- |
| `write_entity`, a name added or removed (`autocomplete_write.py`, 1,000 random entities, 2,000 writes) | p50 0.9, **p95 2.4**, p99 3.9, max 9.7 ms (limit 20); with its commit p95 2.6 ms |
| `lae autocomplete build`, everything from nothing, 9 workers | **8 min 5 s** (limit 30 min): fill 113 s, index 178 s, create the search indexes 170 s, vacuum 9 s, catch up 15 s |
| `lae autocomplete audit`, 10,000 entities | no difference; 0.7 s |

| Table | Rows | Table (with TOAST) | Indexes |
| :-- | --: | --: | --: |
| `autocomplete_entities` | 8,771,104 | 3.9 GB | 1.7 GB |
| `autocomplete_names` | 19,105,691 | 2.5 GB | 2.2 GB |
| `autocomplete_words` | 63,338,974 | 3.1 GB | 7.1 GB |
| **Together 20.5 GB** | | 9.5 GB | 11.0 GB |

The contract estimated 16 GB, with only the labels of the sidecar entities; these are all their
names.

## 5. The same answers as before

`scripts/perf/autocomplete_equivalence.py` sent 600 inputs to the endpoint of commit `1e06b36` (with
a copy of the test instance's QLever index, updates included) and to the new one, `limit=20`.
**No unexplained difference**; no request failed. 326 answers were the same. The other
differences, counted by entity:

| Class of §8.2 | Entities | What it is |
| :-- | --: | :-- |
| 1 folding | 39 | 15 found only now, 24 no longer: QLever split names at an accent stored as a character of its own, so `noma e` found *Autónoma* |
| 2 order | 1,939 | 947 gave their place to 992 others: names of the same length at the 20th place, or another length after folding |
| 3 no long word | 287 | in 17 inputs such as `la co`, only names that begin with the text are found |
| 4 cut | 0 | |
| 5 parent without a row | 140 | its `_label` is now a context. In 73 of the first run's it replaced that of another parent, because of several the first in alphabetical order was shown. **Changed in the review:** a parent that has a row now comes first, so these 73 show what they showed before; the script was not run again |
| 6 old index | 1 | `aat/300410588` is not in the QLever index |

The script was corrected after its first run, which reported 75 differences as unexplained: 73 were
of class 5 with a second parent that has a row, and 2 were connections that the new API had closed
while the old one worked for more than 5 s.

**Checked in the review**, against the stored rows with SQL of its own (not the endpoint's): of
the 947 entities of class "order" that the old endpoint gave and the new one does not, 270 were
drawn (150 of one word, 120 of several). 58 have 20 or more entities with a better rank before
them, 212 share their rank with those at the 20th place; none should have been in the answer. All
24 entities lost to "folding" have names, and none of their folded names matches the input (the
old index split `Königreich` at the `ö`, so `nigr` found it). The 17 inputs of "no long word" have
no word of three letters. The script itself had one hole, now closed: an entity with no row at all
would have counted as "folding" when the input had an accent or a comma; none of the 1,258 lost
entities was one.

**The old endpoint's index was not built freshly**, as §8.2 asks: it was a copy of the test
instance's index of 2026-12-23, with its updates. The old endpoint adds what changed since from
PostgreSQL by itself, so it answered as it would for this database; but a name that is in neither
(one entity was not in the index) cannot be compared. That weakens the check by that much, and no
more.

## 6. What this does not tell

- Nothing was measured during a rebuild, a sidecar load or a storm of publishes.
- Not on the deployment host, and not with 10M records.
- Nothing measured with an idle machine: the test instance and other programs were running.

## 7. Measured again in the review

2026-12-24, the same database and machine, one API process of this branch, load average 2.3 to 7.2.
p95 in ms, median of three; no request failed.

| Input | Classes | 1 client | 10 clients | 100 clients |
| :-- | :-- | --: | --: | --: |
| **one word, 2 to 6 letters** | in turn | 11.7 | 12.4 | **89.1** (93.0, 88.6, 89.1; gate: 100) |
| every word cut short | in turn | 86.5 | 91.2 | 372.4 |
| every word cut short | all | 217.8 | 380.2 | 1,160.5 |
