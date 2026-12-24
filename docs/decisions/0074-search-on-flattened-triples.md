# ADR-0074: Faceted search on flattened triples in a graph of their own

**Status:** Accepted · **Date:** 2026-12-24 · **Decided by:** Rob Sanderson (2026-12-23: search stays in QLever and is redesigned the LUX way; results before counts; counts up to a minute old; B47); details by the contract `docs/contracts/2.20d-search-flattened.md` (Claude Opus 5.6; owner-questions B49) · **Recorded by:** Claude · **Amends:** ADR-0034 items 7 and 8 (events of a batch are combined, without a net difference), ADR-0007 (a retraction names the default graph), ADR-0059 (checks of a new index), ADR-0071 (`aiohttp` for search queries; threshold), register A15 (no text index)

## Context
At 3M records faceted search failed 80 % of its requests with 10 clients (#305). Counts were computed over paths of up to three steps, and matches over literals. New words were not found until the next rebuild, because QLever's text index is fixed when an index is built (#318). Updates waited behind queries (#306).

The spike (`docs/spikes/2026-12-perf-qlever.md`) showed that a few extra triples directly on each record bring a search with all counts to 34 ms with one client and 160 ms with ten. Its open points were where those triples live, and what they do to updates. Measurements for the contract added three facts:

- A graph of their own for the triples costs no speed: p95 41 to 44 ms for the page and 156 to 162 ms for page and counts with 10 clients, against 43 to 45 and 156 to 168 ms in the default graph (5.3M records).
- An update costs per *operation* and not per request, and more with everything added since the build. A replaced record is 17 operations today: 1.8 s after 250,000 added triples, against 0.3 s with three operations. This is a main cause of #306.
- Python's `httpx` handles 300 to 1,500 queries a second in one process, while QLever can answer about 900; `aiohttp` handles 7,000.

## Decision
1. **Extra triples** for each published record: its class, the values of the four reference facets, images, first and last year, each folded word, and the length of its label.
2. **They are derived from the record's stored N-Triples** by one pure function, when an index is built or updated. The expander does not change and `EXPANDER_VERSION` stays 2, so revisions, the change feed and exports never contain them.
3. **They live in the graph `urn:graph:search`.** Everything that looks at the default graph (backlinks, delete protection, usage counts) stays right without a change.
4. **The index says which version of the triples it has.** The worker writes them, and search reads them, only if that is the version of the running code. Otherwise search answers 503 until a rebuild.
5. **No text index.** A word is matched exactly, or as a range for the last, unfinished word. Words are folded as in autocomplete (ADR-0073).
6. **Two requests.** Results and their number come first, live. Counts come from a second request: at most four count queries at a time in each process, 2 s each, 5 s in all; a count that is late is left out and said to be missing. Counts are kept for 60 s for all callers.
7. **The events of a batch become one update of at most four operations.** For each triple the last event decides. This gives the same result as the separate updates from any state of the index, so repeating a batch stays safe.
8. **`aiohttp` carries the search queries**; everything else stays with `httpx`.
9. **The rebuild threshold becomes 500,000 added triples** (was 1,000,000): up to there a batch takes about 0.6 s or less.

## Alternatives considered
- **Triples from the expander** (the spike's plan): a new expander version marks every record as changed, and puts index data into revisions and the public change feed.
- **Triples in the default graph:** the same speed; but every backlink, usage count and delete check would have to leave them out.
- **A net difference per record in a batch:** rejected again, for ADR-0034's reason: it is right only from one state.
- **PostgreSQL full-text search with facet tables:** the owner chose QLever; not measured.
- **QLever's materialized views** (what LUX uses): no faster here, and they do not see updates.
- **Falling back to the old queries on an old index:** two searches to keep right, one of them on an index nobody builds any more.
- **A hand-written HTTP client:** faster still, but `aiohttp` is already seven times faster than QLever.

## Consequences
- A published record is found by its new words as soon as the worker has sent it.
- About 17 % more triples, but no text index: the index is a little smaller and builds in about a quarter of the time.
- The first upgrade needs a rebuild; so does every later change of the rules or of the folding.
- `ql:contains-word` and `ql:has-word` find nothing in `/sparql` any more.
- Accents and punctuation no longer matter in search, and words may stand in different names of a record.
- With 100 people searching at the same moment, counts take about a second on the development Mac.
- One more dependency, `aiohttp`.
