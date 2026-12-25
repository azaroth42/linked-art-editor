# Questions for humans

Questions raised while implementing guide steps. Each section names the step; answer inline or in
the step's follow-up issue.

## Open for the owner

The questions that still need an owner answer are listed, with options, in
[`docs/owner-questions.md`](owner-questions.md); this file keeps the full detail of every item
and the record of the answers below.

**Answered 2026-12-23** (owner-questions B45, QLever sizes): for now the built-in defaults are sized for
the development Mac (14 threads, 32G, 16G cache, 4G single entry), since production is a while
away; a server sets its own values (`deploy/README.md`, "Sizing QLever"; ADR-0071 amended).

**Answered 2026-12-24** (where the reference card's link to a record goes; issue #374). The owner's
words: "Lets do link to read only page, button to edit". Detail: "Issue #374" below.

**Answered 2026-12-24** (owner-questions B53, language order and `equivalent`; issue #368). The
owner's words:
- To item 1 (should all of the product use the card's order?): "Yes, all languages should use the
  user's language preferences."
- To item 2 (languages known only by `equivalent`): "Yes, resolve everything through equivalent."
- On how broadly, a stored preference, and names that are not primary: "yes to broadly. Lets put
  user preference for languages in scope. Always prefer primary name -- if it's not primary and
  better than an editor should set it as the primary"
- And: "primary name is primary, then language within primary names"

So: one order everywhere; every place that knows a concept by its address resolves `equivalent`
(this also answers B21 item 3 and B52 item 2); a user can store their languages; the language order chooses among
the Primary Names, and other names count only when there is none. Contract
`docs/contracts/1.19c-language-and-equivalents.md`, ADR-0082; the details left open are
"Issue #368" below (owner-questions B56).

**Answered 2026-12-24** (owner-questions B51, B55 and B56 items 1, 2 and 4, and six points asked
with them). The owner's words, to a numbered list: "1 yes, 2 yes, 3 yes. 4 the count. 5 open without
harmful change. 6 discuss: maybe user pref, maybe menu on click, maybe link + button ? 7 yes. 8 yes
delete old index. 9 leave it as local. 10 no need to check, all are throwaway. 11 wait."
- 1, B56 item 1: in AAT the best term of each language counts as a Primary Name.
- 2, B56 item 2: the language order stands as given, also where a library heading without a language
  comes before the English name for French and German users.
- 3, B56 item 4: English in a stored language list counts where the user put it.
- 4, B55: fields behind "Add details" stay hidden, and the button says how many hold a value (issue
  #373, ADR-0081 addendum).
- 5, B51: a draft that already holds a harmful change opens read-only, without that change.
- 6, where "Open record" on the reference card leads: to be discussed. Followed up in issue #374.
- 7: the order of the fields is fixed when a record opens; nothing is sorted again during editing
  (ADR-0081).
- 8: the old QLever index files of the test instance may be deleted (not a repository matter).
- 9: the test instance's QLever token that appeared in transcripts stays; the instance is local only.
- 10: the test instance's records are not checked for damage by the bug fixed in #347; all are
  throwaway.
- 11: issue #362 (nested shared types can end `crdt-ws`) waits.

B56 items 3 and 5 were not asked and stay open with their defaults.

**Answered 2026-12-24** (owner-questions B45 to B49): the owner agrees with all defaults.
- B45 (performance quick fixes, ADR-0071): QLever stops a search query at 9.5 s; 10 + 15 database
  connections per process; a rebuild's export uses half the CPUs at a lower priority; QLever's
  defaults stay sized for the development Mac.
- B46 (issue #226, review of PR #308 finding 3): after a crafted update a co-editor's browser may
  disagree with what is published; accepted, and the remedy for such a draft is to discard it.
- B47 (search): several words may match across different names of one record; under heavy load the
  results are shown before the facet counts.
- B48 (autocomplete from PostgreSQL, contract 2.20c): the 100 ms pass line is one typed word with
  one API process (measured 84 to 89 ms, PR #323); accents, apostrophes and special letters are
  ignored, and words of only one or two letters match the start of a name; Chinese and Japanese
  names are found by their beginning only; inputs in which every word is cut short stay above
  50 ms for now (#324).
- B49 (search on flattened triples, contract 2.20d): the search triples are hidden from public
  SPARQL; `ql:contains-word` stops working there; the upgrade needs one rebuild, with search kept
  available. The owner also said the test instance may be upgraded at any time.

**Answered 2026-12-23** (owner-questions A13, Step 2.20): option (c), 3M on the development
Mac; the LUX JSON Lines dump is no longer on disk, so the 3M records were sampled from the LUX
merged LMDB store (`lux/instance/data/merged.lmdb`, 44,021,243 records, `meta.store` format 1;
keyed BLAKE2b of the 16-byte UUID key, key `lae-step-2.20`); `lae_i35` was already gone; the
10M gate is still owed. The 3M blue/green rebuild stands in for B40's unrun 1M rebuild check.
Results: `docs/perf/phase-2-load.md`.

**Answered 2026-12-23** (owner-questions B44, issue #226 items 1 and 2): keep both defaults. A busy
room retires at 5,000 rows or 16 MiB; a draft whose compaction is refused stays editable and
reloads read-only at 20,000 rows or 64 MiB until published or discarded.

**Answered 2026-12-23** (issue #226): the owner agrees with the one-lineage fix (Issue #215
item 9); a Fable review follows the implementation; it is the first Phase 3 prep item, ahead
of #179. Contract `docs/contracts/1.8c-one-lineage.md`, ADR-0070; its two questions are
"Issue #226" below (owner-questions B44).

**Answered 2026-12-03** (owner-questions A2, `docs/pattern-ranking.md`):
- the order stands, with provenance in Wave 3;
- a single artist is always written as a `part`;
- there is no default identifier assigner from an installation setting.

**Answered 2026-12-02** (owner-questions A1–A10, B1–B4):
- **A1:** full coverage (#197) by curated pattern widgets first, then a schema-driven editor for
  the long tail.
- **A2:** pattern ranking needs discussion; it is still open.
- **A3:** `assigned_property` is a fixed list, the properties in the schema (#175 item 5).
- **A4 = B:** a path with a single binding claims every value on it (Step 2.2 item 1; #212).
- **A5:** create Value Sets for digital-object, Place, Type, Group and event types (#175 item 3;
  #213).
- **A6:** validate checks what publish checks (Step 1.10 item 2; #214).
- **A7:** project a copy on every update and refuse unprojectable updates (Step 1.8 item 8;
  #215).
- **A8:** fix the accepted-warning precondition now (Step 1.10 item 1; #214).
- **A9:** name publishers (Step 1.20 item 1; #216).
- **A10:** room throughput is left for now (Step 1.22 item 2; #179).
- **B1:** the merge and unmerge defaults are confirmed (Step 2.6 items 1–3, 5–7).
- **B2:** the delete protection defaults are confirmed (Step 2.5 items 1–4, 10).
- **B3:** the `advanced` section groupings and labels are confirmed (#175 item 1).
- **B4:** build SHACL shapes for every class from scratch, using the ontology and the JSON Schema
  (#175 item 6; #217).

**Answered 2026-12-01:** issue #175 items 2 and 4 (everything the schema allows, every class
and nested nodes, must be creatable; common linked.art patterns made easier; split per class
under #197); Step 2.6 item 21 (a draft opened by revert counts as a draft without
edits: accepted, and the merge workbench says so; option (b) kept as a note in #195, not
scheduled); Step 2.6 items 4 and 23 (referrer limit default **250**; above it, merges wait for a
batched bulk-merge step to be implemented later, #196; raising the setting stays an operator
override).

**Answered 2026-11-30:** Step 2.3 item 2 (chips plus search for Gender: fine); Step 2.3 item 1's
side effect (the Mona Lisa's poplar under Other Classifications until membership is refreshed:
okay for now); issue #175 (ready-made slots for everything, no generic "Add property" control).

## Step 0.3

1. **Not verified: Linux and systemd.** `deploy/systemd/*.service` and the Debian/Ubuntu install
   steps in `deploy/README.md` were written but not run: the development machine is macOS, with
   no Linux host or systemd. What was verified on macOS: `make up` / `make run` / `make down`, and
   that `qlever start --run-in-foreground` (what `qlever.service` runs) shuts the server down on
   `SIGINT` (`KillSignal=SIGINT`). Please run the production steps once on a Debian/Ubuntu host.
2. **QLever cannot bind to localhost only.** The guide says QLever binds only to localhost / the
   internal network, but `qlever-server` listens on `0.0.0.0`, hard-coded in
   `src/engine/Server.cpp` (also in the current `lux/qlever-dev` master); there is no option. The
   port has to be closed with a host firewall; `deploy/README.md` and `qlever.service` say so.
   Decide whether that is acceptable or whether an upstream bind option should be requested.
3. **Verified binary is older than the reference source.** Homebrew `qlever` 0.6.0_1 is built
   from git `6c5861a` (2026-08-13), 480 commits behind the `lux/qlever-dev` checkout `ba7b74c`
   (2026-11-21). Both are recorded in `deploy/QLEVER_VERSION`. Decide whether Spike S1 must use a
   source build at the newer commit.

## Step 0.4

1. **Institutional records are not from `lux.collections.yale.edu`.** Every plain `GET` to LUX
   (`/data/...` and `/api/search/...`) returns `202` with an empty body and
   `x-amzn-waf-action: challenge` (an AWS WAF JavaScript challenge), and the adjacent repositories'
   test fixtures hold only synthetic records. The 33 records in `tests/corpus/institutional/` come
   instead from the public Linked Art feeds LUX harvests (YCBA, YUAG, Yale University Library);
   provenance per file is in `tests/corpus/SOURCE.md`. Not verified: (a) whether you want merged
   LUX records as well (a sample export from the domain lead would do; drop the files into
   `tests/corpus/institutional/` and add rows to `SOURCE.md`), and (b) the licence for committing
   these records to the repository; the records themselves state no metadata licence.
   **Answer (owner, 2026-11-22):** LUX records can be included, and the institutional records may be committed. Still needed: a way to obtain LUX records without the WAF-protected website (an export dropped into `tests/corpus/institutional/`, or read access to a local LUX record store).
   **Done (2026-11-22):** 32 merged LUX records are now included in `tests/corpus/lux/`, fetched
   from the LUX public API on 2026-11-22 (the WAF challenge no longer applied); provenance per
   file is in `tests/corpus/SOURCE.md`. Further LUX samples come from the full dump at
   `/Users/rs2668/Development/lux/dataset/jsonl`, not from the API.
2. **The vendored JSON Schema includes uncommitted upstream changes.** The local
   `linked-art/json-validator` checkout had uncommitted edits to `abstract.json`, `core.json` and
   `linked_art.json` (fixing duplicate `$id`s and adding properties). They were vendored as found,
   so `profiles/schema/` matches no upstream commit; `profiles/schema/SOURCE.md` lists the changes
   and SHA-256 hashes. Please commit them upstream so the pin is reproducible. The same file also
   records an upstream defect: `provenance.json` refers to `core.json#/$defs/LegalRight`, which
   does not exist.
   **Answer (owner, 2026-11-22):** the edits will be committed upstream. When they are, update `profiles/schema/SOURCE.md` with the upstream commit and re-check the hashes.
3. **60 of 244 corpus files fail the schema**, mostly drift between the Dec 2024 schema and the
   Nov 2026 examples (references without `id`, top-level `_label` missing, array versus object
   cardinality). They are listed in `tests/corpus/KNOWN_FAILURES.md`. Decide whether the schema or
   the examples should change upstream; Step 1.9 makes JSON Schema the publish gate, so as things
   stand these records would be blocked from publishing.
   **Answer (owner, 2026-11-22):** the owner will fix the mismatches upstream. The full checklist, with every error, its schema location, and the linked.art page that generates each example, is `docs/upstream/linked-art-schema-mismatches.md`, regenerated by `scripts/report_schema_mismatches.py`.
4. **7 of the 32 LUX records cannot be expanded to RDF, and 1 crashes the SHACL check.** In seven
   records (`group-41310ca5`, `object-6a76f826`, `person-07cd63b8`, `person-2107305b`,
   `person-252d23b3`, `person-3c22919c`, `place-a5b17437`) each `representation[].digitally_shown_by[]`
   digital object has its own `@context` and an `access_point` id with unencoded spaces (Wikimedia
   Commons `Special:Filepath/...` URLs). `lae.rdf.expand_to_ntriples` rejects the nested
   `@context` (`ExpansionError`) and, without it, the IRI (`InvalidIRIError`); `to_turtle` rejects
   the IRI. The BCE time-span of `object-c1b6648b` (a tetradrachm) makes pyshacl raise `TypeError`
   in `backend/tests/validation/test_hmo_shapes.py` (Step 0.9, item 1). The records stay in the
   corpus and `lae.rdf` is unchanged (critical code); decide whether the editor should accept
   them (drop a nested `@context` equal to the pinned one; percent-encode spaces in IRIs) or
   reject them on import.
   **Resolved (ADR-0028, #134):** both were accepted. After rebasing on it, all 32 LUX records
   round-trip, expand (7 948 triples; 9 ids percent-encoded) and serialize as Turtle, and the
   tetradrachm validates through the Step 1.9 pipeline (the Spike S4 test was replaced).

## Step 0.9

1. **BCE dates in `TimeSpan`s.** Linked Art bounds are `xsd:dateTime`, whose value space includes
   negative (BCE) years such as `-0500-01-01T00:00:00Z`; no corpus record has one yet, but
   antiquities need them. Two parts of the planned validation stack cannot handle them. rdflib,
   under pyshacl, cannot represent a datetime before year 1, so `sh:datatype xsd:dateTime`
   reports a valid BCE bound as a violation and `sh:lessThanOrEquals` raises `TypeError`, which
   aborts the whole validation (`docs/spikes/S4-shacl.md`, finding 6). And JSON Schema's
   `format: date-time` is RFC 3339, which allows only four-digit years, so the vendored schema
   rejects BCE bounds once Step 1.9 turns format checking on. The S4 report recommends that Step
   1.9 move both `TimeSpan` checks (`LAE-SHACL-009`, `LAE-SHACL-010`) into its Python rule
   `LAE-RULE-001`, comparing ISO 8601 values with signed years. Please confirm that BCE dates must
   be supported, so that Step 1.9 also accepts signed years in the `date-time` format check
   (for example with a custom format checker) rather than inheriting the RFC 3339 limit.
   **Resolved (orchestrator under the owner's delegation, 2026-11-22; reversible):** BCE dates must be supported (antiquities). Step 1.9 accepts signed years in `date-time` with a custom format checker, compares `TimeSpan` bounds in the Python rule `LAE-RULE-001`, and keeps `xsd:dateTime` datatype and ordering checks out of SHACL. The schema's RFC 3339 limit is listed for upstream in `docs/upstream/README.md`. **Confirmed by the owner, 2026-11-22.**

## Step 0.10

Spike S5 is a **GO** for Canvas Panel 1.0.74 (`docs/spikes/S5-canvas-panel.md`). With no alternate
viewer (ADR-0012), these measured gaps become editor work or upstream fixes. Please acknowledge them.

1. **A/V plays, but Canvas Panel has no controls and no temporal fragments.** Video and Sound Canvases
   play (measured: `currentTime` advanced in headless Chromium and Chrome). But Canvas Panel draws no
   transport controls: a Sound Canvas shows nothing at all, and a Video only toggles on click. It
   also ignores a temporal Content State (`#t=30,60` left `currentTime` at 0). The plan is for
   Step 2.12's `IIIFViewer` to build accessible, translated controls on Canvas Panel's
   `mediaActions`, and to parse and apply `#t=` itself. Confirm this scope is acceptable.
2. **Four defects in an unmaintained release.** 1.0.74 dates from 2025-06-10. Measured: a Content
   State's `xywh` is ignored on first load; `getCanvasId()`/`getManifestId()` return `undefined` for
   values set by attribute; `getContentState()` emits fractional and negative `xywh`; `#t=` is
   ignored (item 1). Each has a wrapper workaround (spike report section 8). Decide whether to keep
   the workarounds, carry a `pnpm patch`, or contribute fixes to Digirati.
3. **Region drawing is mouse-only.** Canvas Panel's box drawing listens for mouse events only, so
   there is no keyboard path and touch was not verified. The editor will add numeric x/y/w/h fields
   and "use current view" (keyboard pan and zoom work) to meet conventions §5 and WCAG 2.2 SC 2.5.7.
4. **Not verified: Linux and CI.** Every run was on macOS, where Playwright's bundled Chromium decodes
   H.264/AAC. Playwright's Linux Chromium may not, so the A/V tests skip there unless
   `SPIKE_S5_CHROME=1` selects branded Chrome. The spike tests load public `iiif.io` resources, so they
   are not wired into CI.

**Acknowledged (owner, 2026-11-22):** all four gaps accepted. Step 2.12 builds accessible, translated A/V controls on `mediaActions` and applies `#t=` itself; the editor keeps the wrapper workarounds from the spike report section 8 for the four defects (no `pnpm patch` for now); region selection gets numeric x/y/w/h fields and "use current view" as the keyboard path; A/V tests stay macOS/branded-Chrome only.

## Step 0.12

1. **One Value Set per `(class, path)`, or several?** Spec §7.2 binds Gender, Occupation, and
   Nationality to the same `(Person, classified_as)`, and spec §6.1 partitions one `classified_as`
   array into several cards (Type of Work, Style, Shape). Phase 2 Step 2.1, however, makes
   `slot_vocabulary_bindings` unique on `(entity_class, property_path)`, which allows only one
   Value Set per path. The Step 0.12 schema and validator follow the spec: several bindings may
   share a `(class, path)`, and uniqueness is on `(class, path, value_set)`. Please confirm, so
   that Step 2.1 can make its unique constraint `(entity_class, property_path, vocabulary_id)`.
   Step 2.2 is affected too: its rule flags every value at the path that is outside one bound
   Value Set, so under a strict Gender binding every Occupation would be a violation. A rule that
   accepts a value claimed by any Value Set bound at that path, and leaves unclaimed values to the
   Other Classifications bucket (decision C5), would match the spec.
   **Resolved (orchestrator, 2026-11-22):** the spec is authoritative here and the Phase 2 guide was wrong. Step 2.1 now makes bindings unique on `(entity_class, property_path, vocabulary_id)`, and Step 2.2 checks a value only against the bindings that claim it (by membership or metatype), leaving unclaimed values to Other Classifications. Register entry C4 updated. The owner may override.

## Step 0.8

1. **ADR-0018 was accepted by the reviewer, not by the owner.** Spike S3 is GO. The draft
   projection rules fail 17 of 244 corpus files when taken literally, and lose one client's work
   when two clients add the first value of the same property at once. The rules that pass are
   R1–R19 in `docs/spikes/S3-projection.md`. They refine the wording of locked register entries
   B2 and B3; `docs/decisions/0018-projection-rule-refinements-from-s3.md` records the changes,
   and the independent larger-model reviewer (Claude Fable 5.2) set it to Accepted under the
   owner's delegation and updated B2 and B3 to cite it. The one change of substance to confirm:
   **an array is no longer a `Y.Map` of its own.** Its items are entries in the map of the object
   that has the property, keyed by `[property, item key]` (item key = internal node IRI or target
   URI, as before). Everything else in B2 and B3 stands. Step 1.4 proceeds on this basis; say so
   if you want a different layout.
   **Resolved (reviewer, 2026-11-22):** accepted as above. The owner may override.
2. **Concurrent first insert into a property with no values: closed.** The first version of the
   spike lost one client's entry when two clients each created the array, and proposed
   pre-creating containers for profiled properties only. With rule R6 there is nothing to create,
   so every first insert is kept for every property, profiled or not, at any depth (tested with
   two and three Python replicas and with a JavaScript Yjs client against a Python client on all
   245 test documents). No decision is needed.
3. **Single-valued properties stay last-writer-wins. Is that what you want for nodes?** If two
   clients each create the value of a single-valued property at the same moment (each adds
   `timespan` to an activity that has none, or each creates `produced_by` on a new object), the
   record converges on one client's whole value and the other's is replaced, including anything
   added inside it. It is never a mixture. This follows from "single-valued" and from spec §4.2
   ("scalar fields use LWW"), and the window is the network round-trip of a live session, so the
   rules keep it (R14). The alternative is to keep both values and project the property as a
   two-element array, which the validator would then report for a person to resolve. That costs
   a merge step in the UI and is not in any phase guide. Please confirm that last-writer-wins is
   acceptable, in particular for a person and an agent filling in `produced_by` on a new record
   at the same time (Phase 3).
4. **Records that repeat a reference in one array are preserved, not deduplicated.**
   `tests/corpus/institutional/yuag-lin-176060.json` and `yuag-lin-176699.json` have
   `aat:300027221` twice in `classified_as`. The lossless principle (spec §1; decision C5,
   "never dropped") means both occurrences must survive a round-trip, and the reviewer confirmed
   that they do: rule R7 keys the second occurrence `<id> #2`, both project at their original
   positions (`test_duplicate_reference_is_preserved_with_suffixed_key`), and both files are in
   the 244 of 244. Editing operations never create a duplicate (adding a reference that is
   already present is a no-op). Still open, and not blocking: should the QA sweeper report an
   imported duplicate as a finding?
5. **`Text` positions differ between the libraries.** `pycrdt` counts UTF-8 bytes and Yjs counts
   UTF-16 code units, and `pycrdt` does not reject an offset inside a character. Rule R19 makes
   the operations API count code points and convert. No decision is needed; this is recorded
   because Phase 3 MCP tools that edit text ranges inherit it.
6. **Not verified:** a live browser session over `y-websocket`. The cross-language check ran Yjs
   13.6.33 under Node against `pycrdt` state offline (`docs/spikes/S3-projection.md` §4.4).

## Step 0.6

Spike S1 (`docs/spikes/S1-qlever.md`) is a **NO-GO for text freshness** and a GO for updates,
persistence, `SERVICE`, and rebuilds. Decision F9 needs a human to acknowledge the NO-GO.

1. **NO-GO: text search does not see literals inserted by SPARQL Update.** Measured on the pinned
   Homebrew QLever 0.6.0 (`6c5861a`): after `INSERT DATA` of `rdfs:label "zebra-crossing-xyz"`,
   neither prefix search (`ql:contains-word "zebra*"`) nor whole-word search (`ql:has-word
   "zebra"`) finds the new literal until the index is rebuilt; the control literal in the base
   index is found by both. A source build of `lux/qlever-dev` master (`ba7b74c`) finds it with
   `ql:has-word` (upstream #3794, after 0.6.0) but still not with `ql:contains-word` prefixes.
   **Fallback applied, as `docs/implementation_phases.md` names it:** Phase 1 Step 1.13 unions the
   QLever autocomplete results with the `entity_labels` overlay (`updated_at` after the index
   watermark, `default_label ILIKE q || '%'`), so newly published entities appear until the next
   rebuild. Please acknowledge.
   **Resolved (orchestrator under the owner's delegation, 2026-11-22; reversible):** NO-GO acknowledged; the `entity_labels` overlay is mandatory in Step 1.13 (guide updated).
2. **Which QLever binary to pin (follows Step 0.3 question 3).** Everything else in S1 behaves the
   same on both binaries, so the Homebrew 0.6.0 pin can stay. A binary at or after upstream
   `d417fa76` would make whole-word `ql:has-word` fresh (the overlay would still be needed for
   prefixes); it builds natively on this Mac in about 3 minutes with one compiler flag (spike
   report section 8). Decide whether to keep 0.6.0 until a newer Homebrew release, or pin a source
   build.
   **Resolved (orchestrator under the owner's delegation, 2026-11-22; reversible):** keep the Homebrew QLever 0.6.0 pin (`6c5861a`) for development and CI because it is reproducible; the overlay is needed for prefix search on either binary. Revisit when Homebrew ships a release at or after `d417fa76`, or if index-build time matters before then (master builds about 2–3× faster). CI jobs that need QLever install it the same way (Homebrew on a macOS runner) unless a native Linux package of the same version is available. **Confirmed by the owner, 2026-11-22.**
3. **QLever's built-in rebuild cannot be used while text search is.** `cmd=rebuild-index` (and
   `--rebuild-index-strategy automatic`) folds the delta into a new index in 2 s at 11M triples,
   but drops the text index: `ql:contains-word` returns nothing afterwards, on both binaries, and
   QLever logs a warning saying so. Phase 2 Step 2.18 therefore keeps the external blue/green build
   with `qlever-index` (ADR-0002). No decision needed unless you want to revisit ADR-0002.
   **Resolved (orchestrator under the owner's delegation, 2026-11-22; reversible):** noted in Phase 2 Step 2.18; ADR-0002 stands.

## Step 0.11

Spike S6 (`docs/spikes/S6-bootstrap.md`) is a **GO**: 1M records bootstrap in 10.0 min, projected
10M in about 1.8 h (1.2 h tuned).

1. **The GO line was set by the spike.** The guide gives no threshold, so S6 used "the projected
   10M bootstrap finishes inside an 8-hour overnight window on one machine like the development
   Mac, and no stage needs more memory than it has". Not verified: a dedicated or production-like
   host (the Mac was shared with other agents and a backup job; Postgres ran with Postgres.app's
   stock settings). Confirm the window, or give the one that applies.
   **Resolved (orchestrator under the owner's delegation, 2026-11-22; reversible):** the 8-hour single-machine window is accepted as the bulk-bootstrap target. **Confirmed by the owner, 2026-11-22.**
2. **Carry a pyld patch?** Two expansion tunings were measured; both give byte-identical triples.
   The first, returning `"tag": "static"` from `lae.rdf.context.document_loader`, uses pyld's
   public loader contract (+32 %) and is simply recommended for Step 1.3. The second memoizes
   pyld's canonicalization of context objects by replacing `pyld.context_resolver.canonicalize`
   (a further +42 %, 2.1× in total at 1M records). Decide whether Step 1.3 may carry that patch
   (with a corpus-wide equality test against unpatched pyld and the pyld version pinned exactly),
   whether it should be offered upstream to pyld instead, or neither.
   **Resolved (orchestrator under the owner's delegation, 2026-11-22; reversible):** adopt the public-contract `"tag": "static"` loader change (Step 1.12 guide updated); do not carry the pyld monkeypatch now (maintenance risk for a +42 % bulk-only gain). Revisit, or offer it upstream, if bulk loads exceed the window.

## Step 1.7

1. **Not verified: a manual login against a real identity provider.** The Verify line asks for a
   login against a local Keycloak or the institution's test IdP. Neither exists on the
   development machine or in CI, so it was not performed. The whole flow (discovery, redirect
   with state, nonce and PKCE `S256`, code exchange with `client_secret_basic`, RS256 ID-token
   validation against the JWKS, user upsert, session cookie, logout) is tested end to end
   against an in-process fake provider (`backend/tests/auth/conftest.py`), including forged
   state and a wrong nonce, audience, issuer, expiry, signing key, or PKCE verifier.
   `docs/dev-setup.md` §2 gives the native Keycloak and generic IdP setup for whoever runs it.
   Please do one real login before production use and note the IdP and date here.
2. **System Admin holds every permission, including `publish`.** The guide says "System Admin →
   everything"; spec §8.2 says "System Admin and Ops administrative permissions are separated
   cleanly from editorial publish rights". The seed follows the guide. If the spec sentence
   means the System Admin *role* must not publish, a later migration can drop the editorial
   permissions from it (ADR-0020). Please confirm.
   **Resolved (orchestrator under the owner's delegation, 2026-11-22; reversible):** the spec wins. Migration 0003 restricts System Admin to `manage_vocabularies`, `manage_roles`, `manage_users`, `manage_backups`, `manage_system`, `view_analytics`; people who also edit hold Editor too. Step 1.7 guide corrected; Step 1.8's migration becomes 0004. **Confirmed by the owner, 2026-11-22.**
3. **Vocabulary Admin is seeded with `manage_vocabularies` only.** The spec names the role but
   not its permissions; roles are additive, so a vocabulary admin who also edits records needs
   Editor too (ADR-0020). No decision needed unless you want the role to include editing.
   **Resolved (orchestrator under the owner's delegation, 2026-11-22; reversible):** kept as `manage_vocabularies` only.
4. **Not verified: a real GitHub login (follow-up adding GitHub login, ADR-0026).** By
   instruction no OAuth App was created and no login against github.com was attempted. The flow
   (redirect with `state` and PKCE `S256`, code exchange with `client_secret_post`, `/user`,
   `/user/emails`, `/user/memberships/orgs/{org}`, user upsert, session) is tested end to end
   against an in-process fake GitHub (`backend/tests/auth/test_github.py`), including forged
   state, a rejected code, a wrong PKCE verifier or client secret, an unverified primary
   address, allowlist rejection, and a failing token endpoint or API. A real `lae api` was
   checked to redirect to `github.com/login/oauth/authorize` with the expected parameters. The
   owner's steps are in `docs/dev-setup.md` §3; please sign in once and note the date here.

## Step 1.3

1. **Embedded nodes that carry their own `id`: decided, ADR-0021.** As first written, Step 1.3
   reduced every object with a foreign `id` to `{"id": uri}`, so an embedded `Name`, `Identifier`,
   `Production`, `TimeSpan`, `Dimension` or statement that an institution had given an IRI was
   not indexed beyond the link. The reviewer changed this: such a node is emitted, in RDF only,
   under the derived node IRI `<record_uri>/node/<uuidv5(original id)>` with a `la:equivalent`
   triple to its original id; `records.data` keeps the original id; references are unchanged.
   Of the 205 corpus objects with a foreign `id` and more than `type` / `_label`, 3 are embedded
   `Name`s and are now indexed; 202 are references and still emit only the link.
   **Resolved (critical-step reviewer under the owner's delegation, 2026-11-22; reversible):**
   ADR-0021. Rob Sanderson may override, in particular the two class lists and the choice of
   `la:equivalent` as the linking predicate.
2. **Inline meta-types on concept references are not indexed from records. Phase 2 must harvest
   them.** `{"id": aat:300435424, "type": "Type", "classified_as": [{"id": aat:300418049}]}`
   emits `<node> crm:P2_has_type <aat:300435424>` and nothing about the concept: the concept owns
   its meta-type (183 such references in the corpus, and the same for `notation` on a `Language`
   or `Currency`, 18). So the triple `<aat:300435424> crm:P2_has_type <aat:300418049>` is in
   QLever only if the concept's own record or a sidecar graph says it. Rule-backed Value Set
   membership (Phase 2 Step 2.1, `rule.metatype_uris`) must therefore harvest inline meta-types
   from published records, as LUX's `reference_manager.walk_for_refs` does, into
   `entity_labels.metatype_uris` (or into the sidecar graphs), and must not rely on the default
   graph alone. A note is in the Step 2.1 guide text. No decision needed unless the owner
   prefers the sidecar graphs to `entity_labels` as the place to put them.
3. **Expansion rejects what pyld would silently change.** Not a question; for the record. pyld
   drops a triple whose IRI contains a forbidden character or any Unicode white space (U+00A0,
   U+2028, …), resolves a relative `id` or an undefined `type` against
   `http://example.org/base/`, and writes `INF` for an overflowing number. `expand_to_ntriples`
   raises `InvalidIRIError` / `InvalidLiteralError` in each case, and for an `xsd:dateTime` that
   is not a full date-time (`"1642"`, `"1642-01-01"`), and `ExpansionError` for an `@context` on
   any node below the root, so a publish (Step 1.10) must be ready to report these as validation
   failures. Rejecting, not repairing, is deliberate: a repaired `id` would no longer be the one
   in `records.data`; repair belongs in import. Signed BCE years are accepted. No corpus record
   is rejected.
4. **QLever decodes `\uXXXX` in an update before it tokenizes, even after an escaped
   backslash.** Found by the review's run against Homebrew QLever 0.6.0: a literal whose text
   contains a backslash followed by `u0041` made `INSERT DATA` fail with HTTP 400, and one with
   `u0022` would have stored a different literal than the index build does. Canonical lines now
   write a `u`/`U` that follows a backslash as `\u0075`/`\u0055`, which N-Triples and SPARQL
   read alike (verified: index build and update give the same literal back). The vendored
   `lae.sparql.terms.string_literal` still has the upstream behaviour: user text containing a
   backslash followed by `u` and four hex digits gives a query QLever rejects or reads
   differently (it cannot end the string, so it is not an injection). Phase 2 Step 2.2, which
   builds queries from user input with it, should apply the same escape, and the fix should go
   upstream to `lux/qlever-middletier`. No decision needed.

## Step 1.4

1. **Rules R20–R25 and a refinement of R7 were added to `docs/spikes/S3-projection.md`.** The
   spike fixed the document layout and the entry primitives but not how the path operations
   behave, and the TypeScript mirror (Step 1.17) has to match them exactly. Nothing in R1–R19
   changed except R7's no-op, which now also applies when the item survives only as a ` #n`
   duplicate (otherwise an operation could create a duplicate). Points a human may want to
   confirm: (a) a missing intermediate node is created single-valued only for ten properties
   (`timespan`, `produced_by`, `created_by`, `destroyed_by`, `born`, `died`, `formed_by`,
   `dissolved_by`, `duration`, `paid_amount`) and as an array entry otherwise, which then needs a
   class filter in the path; (b) `add_node` and `add_reference` return the **entry key**, not the
   node IRI, because that is what `remove_entry` and `move_entry` take (S3 section 5); (c) operations
   beyond the guide's six were needed and added: `set_object`, `remove_value`, `splice_text`,
   `list_entries`, `get_entry`, and a `base` argument for editing inside one array entry.
   **Review (PR #117) added to R20:** a path given to an operation that writes or removes may
   not name `id` or `type` (`LAE-PROJ-007`). Before that, `set_scalar(doc, "id", …)` replaced the
   record URI, and a path that had to create a node and then write its `type` (for example
   `add_reference(doc, "identified_by[Identifier].type", …)`) failed after creating the node. A
   node's `type` is therefore changed only by replacing the node; say so if in-place type edits
   are wanted, since they need a rule for the `content` `Text` (R8.2) as well. `_label` cannot be
   named by a path either (the grammar excludes it): it is written with the node or reference
   (`add_reference(label=…)`, `set_object`).
2. **Not verified here:** the TypeScript mirror does not exist yet, so "same Y.Doc state in both
   implementations" rests on the shared fixtures plus a manual Yjs 13.6.33 check of the
   library-dependent outcomes (last-writer-wins by client id, write against removal, concurrent
   `Text` splices). Step 1.17 must run every fixture unchanged.

## Step 1.6

1. **`?version=1` of a bulk-loaded record stops resolving after its first edit.** Decision A9
   says bulk-loaded records have no revision row until first edited, and Step 1.10 computes the
   first edit's old triples from the previous `records.data` without saying that it keeps that
   JSON-LD. `/id/{uuid}?version=1` serves `records.data` while version 1 is current; once version
   2 is published, version 1's JSON-LD exists nowhere and the permalink answers 404
   `LAE-REC-004`, although spec §6.6 and §12 call versioned permalinks immutable. Step 1.11 also
   expects to "re-expand the previous JSON-LD from `record_revisions.jsonld_zstd`" for such
   records, which needs the same row. Suggested for Step 1.10 (critical): on the first publish
   of a record whose current version has no revision row, insert that version's row (zstd
   JSON-LD of the previous `records.data` and its N-Triples) in the same transaction.
   `lae.api.records.load_version` already serves such a row.

## Owner decisions, 2026-11-22 (import and validation)

Answers to the Step 1.12 and Step 1.9 questions. ADR numbers are pre-assigned to avoid collisions between parallel agents.

1. **Bulk-loaded records are re-minted** as `<base_uri><uuidv7>` (`/id/{uuidv7}`). The source URI is kept in `equivalent`; a second pass rewrites every reference to a re-minted record; old URIs are kept as aliases so later imports and lookups resolve them, and the editor redirects any old URI it can serve. **ADR-0030 supersedes ADR-0024** (implemented in the bootstrap rework).
2. **Load and flag:** records that fail the JSON Schema are loaded anyway when they can be written to RDF; each failure becomes a QA finding (the `qa_findings` table is created now, with the Phase 3 Step 3.10 schema), and the record cannot be re-published until fixed. Records that cannot be written to RDF at all are rejected at load, so PostgreSQL and QLever never disagree (orchestrator decision on Step 1.12 item 3). A post-load pass strips `_label` from references whose target is known (orchestrator decision on Step 1.12 item 4). Part of ADR-0030.
3. **Ignore embedded-node ids in schema validation:** ids on embedded (non-reference) nodes are stripped before the JSON Schema check, as internal node IRIs already are; storage keeps them and RDF handles them per ADR-0021. **ADR-0028.**
4. **Import robustness (orchestrator decision, reversible, consistent with "load and flag"):** a nested `@context` identical to the record's pinned context is accepted and ignored (any other nested context is still rejected); IRIs containing characters not allowed in IRIs (such as spaces in Wikimedia Commons URLs) are percent-encoded in RDF only, with a warning diagnostic, instead of rejecting the record. **ADR-0028.**

## ADR-0028 (import robustness and embedded-node ids)

Implemented as decided above (items 3 and 4). Points for a human:

1. **No corpus file left `KNOWN_FAILURES.md`: 60 of 244 before and after.** The three files with
   an `id` on an embedded `Name` each fail for a second reason (`object-3.json`: no top-level
   `_label`; `object-nightwatch-43.json` and `person-rembrandt-4.json`: a `Name` without
   `content`). `object-3.json` now has one error instead of two. The upstream report lists the
   three ids in a section of its own, because they are still a mismatch between the linked.art
   examples and the schema.
2. **A nested pinned `@context` is ignored in RDF and in the JSON Schema check** (reviewer
   decision, reversible): `validate_schema`, `lae bootstrap load`, the corpus schema test and the
   mismatch report drop it before the schema runs (`lae.rdf.strip_nested_contexts`), because a
   key that RDF treats as saying nothing should not make a record unpublishable. The schema
   accepts `@context` on the LUX `DigitalObject`s, but not on a `Name` or on a reference under
   `about` (`lux/text-a76b91ea-…`, which now validates). The stored JSON-LD and the API bodies
   keep it. Say if it should be a warning, or removed from the stored document on import.
3. **Only `id` values are percent-encoded.** A class (`type`) or property IRI with a forbidden
   character, an IRI given as a bare string, and the record URI itself still raise. Nothing is
   trimmed: an `id` with a leading space has no scheme and is refused. `a b` and `a%20b` become
   the same IRI in RDF.
4. **`EXPANDER_VERSION` is now 2** (reviewer decision). No input that expanded before gives
   different triples (the argument is in ADR-0028), but inputs that raised now expand, and a
   bulk-loaded record that `export-nt` left out for that reason has no triples in the index:
   with an unchanged version its first edit would be diffed against triples QLever never had.
   With the bump, first edits of records loaded under version 1 take the `DELETE WHERE`
   fallback until the next export and index build. Only development data exists so far.
5. **`lae bootstrap load` still rewrites ids in the stored document** (`clean_ids`, which also
   trims them), which ADR-0028 says not to do. Left for the bootstrap rework (ADR-0030); only
   the embedded-id rule was added to its schema check, so that `KNOWN_FAILURES.md` means the
   same thing for load and for publish.
6. **Not verified in CI: the 32 LUX records.** They are not on main (PR #130), so the two tests
   that read `tests/corpus/lux/` skip there. Locally, with the files of that branch: 32 of 32
   expand and serialize as Turtle (7 948 triples; 9 ids encoded; 11 nested contexts ignored);
   as fetched all 32 fail the schema for LUX's `_links`; without LUX's own keys 29 (30 since ADR-0030 §6 accepts a `Period` equivalent on a `Period`) are
   publishable and 3 have other schema violations. When PR #130 is rebased, its corpus counts
   and its `KNOWN_FAILURES.md` rows must be regenerated against this gate.
   **Done (PR #130):** counts and rows regenerated (92 of 276 files fail the schema, all 32 LUX
   records for `_links`); both LUX tests run. Four tests needed changes the LUX records
   exposed: `test_corpus_schema_failures_are_exactly_the_known_ones` counts 92; the pyld
   reference in `test_corpus_record_expands_to_owned_canonical_triples` encodes spaces in ids as
   expansion does; `test_applying_corpus_diffs_yields_exactly_the_new_triples` compares stores,
   because pyoxigraph keeps an `xsd:double` by value (`2.5E0` reads back as `2.5`); and
   `test_create_record_is_undone_when_the_draft_cannot_be_opened` counts `Currency` records
   relative to before the request (`test_public` leaves the corpus, now with a `Currency`, in
   the test database).
8. **A reference that carries `equivalent` keeps its `id` in the schema check.** ADR-0021 calls
   `{"id", "type": "VisualItem", "equivalent": […]}` an embedded node (it says more than
   `classified_as`), and expansion writes it under a derived node IRI; the schema's `*Ref`
   definitions call it a reference and require the `id`. `strip_embedded_ids` follows the schema
   here. Whether ADR-0021 should treat `equivalent` like `classified_as` (a reference may repeat
   it) is a separate question, and changing it would change triples (`EXPANDER_VERSION`).
9. **IRIs that N-Triples can hold but Turtle cannot** (`100%wool`, a `[` in a path, U+007F) are
   written by expansion as they are and refused by `to_turtle` (now with `InvalidIRIError`
   instead of pyoxigraph's `ValueError`). They are not valid RFC 3987 IRIs. Say if expansion
   should refuse them, or `repair_iri` encode them (either changes `EXPANDER_VERSION`).
7. **The Spike S4 test that crashed on the BCE tetradrachm** (`tests/validation/test_hmo_shapes.py`)
   no longer exists on main: Step 1.9 replaced it, and its shapes no longer compare
   `xsd:dateTime` literals. The tetradrachm validates through the production pipeline; a test
   asserts it once the LUX records are present.

## Step 1.12

`lae bootstrap` (load, rewrite-refs, export-nt, build-index, aat-labels) is built and was run at
1M records (`docs/spikes/S6-bootstrap.md`, "Phase 1 actual" and "ADR-0030 rerun"). The four
questions the first version raised are answered by the owner decisions of 2026-11-22 above and
implemented as ADR-0030:

1. **Records that keep a URI from elsewhere (ADR-0024).** **Resolved: re-minted** as
   `<base_uri><uuidv7>`, source URI in `equivalent` and `record_aliases`, references rewritten,
   aliases on the editor's host redirected (ADR-0030 §1). `owner_of` recognises every record
   again, so Phase 2 Step 2.7 needs no special case.
2. **JSON Schema skipped a large share of real-looking data.** **Resolved: load and flag.** All
   276 corpus records load (92 flagged: the 60 known failures and the 32 LUX records, for LUX's
   `_links`); the 1M synthetic set keeps the 37 % it used to skip.
   Each failure is a `qa_findings` row (ADR-0030 §2).
3. **Records in Postgres but not in QLever.** **Resolved: rejected at load** when RDF expansion
   refuses them (`LAE-BOOT-007`, listed in the report), so the two stores hold the same records
   (ADR-0030 §3). Year-only dates are not padded.
4. **No stub normalization at load.** **Resolved: a second pass strips `_label`** from references
   whose target has an `entity_labels` row (ADR-0030 §4).

Points from the rework for a human:

5. **Upstream schema: `equivalent` on `Event`, `Period` and `PropositionalObject`.** `event.json`
   allows only `Activity` references in `equivalent` and `abstract.json` only `LinguisticObject`
   ones, although those files are also the schemas of `Event`, `Period` and
   `PropositionalObject` records. A re-minted record carries its source URI in `equivalent` with
   its own class, so every such record would fail validation and could not be published.
   `validate_schema` now accepts a root `equivalent` entry of the record's own class (ADR-0030
   §6); the vendored files are untouched. Worth reporting to `linked-art/json-validator`: each
   file's `equivalent` should accept references of every class the file describes.
6. **Records of no Linked Art record class are still rejected** (`LAE-BOOT-004`), not loaded and
   flagged: there is no schema to flag them against and no profile to edit them with. Say if
   they should be loaded too.
7. **`access_point` is never rewritten.** Its `id` is an address to fetch. If a source used its
   record URIs as access points, those keep the old URI.
8. **Aliases on other hosts.** The editor redirects an alias only on the host of `LAE_BASE_URI`
   (both `http` and `https`). For an institution whose old URIs live on another host, that host
   has to redirect to the editor; `record_aliases` has the map (`alias_uri` → `/id/{record_id}`).
9. **Unresolved-reference findings are not written at load.** ADR-0006 pairs a kept `_label` with
   a `ref.unresolved_target` finding; that is the Step 3.10 sweep. On real data most references
   are to external authorities, so writing them at load would be millions of rows.
10. **A load after the index was built needs a rebuild.** `load` and `rewrite-refs` change
    `records` without outbox events, as the first load does; run `export-nt` and `build-index`
    afterwards. Phase 2's import path (through publish) is the way to add records to a live
    system. Both commands print `index_rebuild_needed` (reviewer addition).
11. **Reviewer changes (critical-model review of PR #136).** (a) A root `id` that is a node IRI of
    a local record is rejected (`LAE-BOOT-002`) instead of becoming an alias that names two
    records. (b) Duplicates inside one batch are found after the records are built, so a
    rejected item no longer makes a later good item with the same URI "already loaded". (c) The
    second pass's `UPDATE` itself checks that the row has no revision and no draft. (d)
    `rewrite-refs` runs the metatype harvest (ADR-0032) when it changed anything. (e) The
    migration is `0008` and revises `0010` (the scheduler took `0007`, and `0010` merged first).
12. **For Step 1.10 (publish), not built yet.** Publish must (a) replace reference ids that are
    aliases by the record's URI (`lae.aliases.resolve_aliases`) before `normalize_refs`, and (b)
    set the record's open `LAE-SCHEMA-*` `qa_findings` to `resolved` in the publish transaction.
    Until then a finding stays open for as long as its record is unpublished, which is correct.
    The Step 1.10 guide text says both.
13. **A sidecar label row whose URI is later loaded as a record stays.** If AAT is seeded as
    sidecar labels and AAT concept records are then bulk-loaded, the concept gets a local URI,
    references are rewritten to it, and the `entity_labels` row for the `vocab.getty.edu` URI
    remains, so autocomplete offers both. 12(a) makes either choice end at the local record. Say
    if the load should delete sidecar rows whose URI became an alias.
    **Answer (owner, 2026-11-23):** yes: the load deletes label-only rows when there is a full record. Implemented as `lae.bootstrap.rewrite.drop_superseded_labels` (runs in `load` and `rewrite-refs`, before the metatype harvest).

## Step 1.9

1. **How is an EDTF string marked in a `TimeSpan`?** The guide asks for a rule on "EDTF syntax in
   `identified_by` of a `TimeSpan`" (`LAE-RULE-002`), but nothing says which of a `TimeSpan`'s
   names is EDTF, and its ordinary names are free-text display labels ("ca. 1642", "1503-1506").
   The rule therefore checks only a `Name` or `Identifier` classified as
   `http://id.loc.gov/datatypes/edtf` (the Library of Congress EDTF datatype; AAT has no concept
   for EDTF), and reports invalid syntax as a warning. No corpus record has such a name, and
   until Step 1.18's `EdtfWidget` writes that classification the rule never fires. Please
   confirm the marker, or name another (ADR-0025, item 4). "Valid EDTF" means what edtf.js
   4.12.0 `parse()` accepts (the parser the editor will use), which is not quite the Library of
   Congress text: it also takes a century (`19`), a decade (`198`) and `02-29` in any year, and
   refuses a qualified season (`2001-21~`). Say if the specification should win instead; then
   client and server will disagree on those strings.
2. **OWNER DECISION NEEDED: records whose embedded nodes have their own ids cannot be
   published.** Two accepted decisions meet here. ADR-0021 says an embedded node that arrives
   with an `id` of its own (institutional data mints IRIs for a `Name`, an `Identifier`, a
   `TimeSpan`, a `Dimension`) is part of the record: it is indexed, and `records.data` keeps
   that `id` so the round trip is lossless. Decision C1 says the vendored Linked Art JSON
   Schema is the first gate, and that schema does not allow an `id` on `Name`, `Identifier`,
   `TimeSpan` or `Dimension` (`additionalProperties`; it does allow one on a `Production`).
   Internal node IRIs (`<record>/node/<uuidv7>`) are stripped before the schema runs; an id
   from elsewhere is not, because it is part of the record. So this, from
   `tests/corpus/linkedart/object-3.json`,

   ```json
   "identified_by": [{"id": "https://linked.art/example/Name/0", "type": "Name", "content": "Hacha"}]
   ```

   gives `LAE-SCHEMA-anyOf` at `/identified_by/0` with `params.cause` =
   `{"code": "LAE-SCHEMA-additionalProperties", "path": "/identified_by/0"}` (on a `TimeSpan`
   or a `Dimension` the code is `LAE-SCHEMA-additionalProperties` directly); without the `id`
   the same `Name` is valid. `validate` stops at schema violations, so `POST /api/validate`
   reports the record as not publishable and Step 1.10 will refuse it; `lae bootstrap load`
   applies the same schema and reports it as schema-invalid instead of loading it. Three corpus
   files are affected (`object-3.json`, `object-nightwatch-43.json`, `person-rembrandt-4.json`,
   all in `KNOWN_FAILURES.md`). So ADR-0021's case, a record whose `Name`s, `Identifier`s,
   `TimeSpan`s or `Dimension`s carry institutional IRIs, is indexed correctly by expansion but
   can neither be loaded nor published. The choices:
   (a) keep the gate as it is: such data has to drop those ids before it comes in, and
   ADR-0021 then matters only for the classes the schema lets carry an `id`;
   (b) before the schema runs, also strip the `id` of every node that expansion treats as
   embedded (`lae.rdf.expand._is_embedded`), in `validate_schema` and in bulk load, which
   loosens the gate relative to the upstream schema by exactly that property;
   (c) change the schema upstream to allow `id` on these classes and re-vendor.
   Nothing was changed in Step 1.9 or its review: (b) and (c) alter what "passes the Linked
   Art schema" means, which is the owner's to decide. SHACL and the rules already handle such
   nodes (their diagnostics point at the right JSON path;
   `test_paths_through_embedded_nodes_with_their_own_ids`).
3. **`POST /api/records/{id}/draft/validate` has no draft source yet.** Step 1.8 was not on main,
   so the endpoint reads the draft through the `DraftSnapshotSource` protocol
   (`lae.api.validation`) from `app.state.draft_snapshot_source`, and answers 503
   `LAE-VALID-001` while that is unset. Step 1.8 or 1.10 must set it to the `CrdtWsClient` in
   `create_app` (its `snapshot(record_id)` returning an object with `jsonld`, or `None` /
   `LookupError` when there is no draft). Not verified: the endpoint against a real `crdt-ws`.
4. **Codes added beyond the guide's list:** `LAE-RULE-005` (invalid `TimeSpan` bound),
   `LAE-RDF-001` to `-005` (expansion failures), `LAE-SHACL-000` (SHACL could not run),
   `LAE-SCHEMA-ref` / `-recordType` / `-false`, `LAE-VALID-001` / `-002` (the draft endpoint).
   ADR-0025 gives the reasons. No decision needed unless the names should differ.
5. **Not verified: the 50 ms budget on CI or production hardware.** On the development Mac the
   whole pipeline takes 2.7 ms at p50 and 11.2 ms at p95 over the 184 schema-valid corpus
   records (max 23 ms), one run, other agents sharing the machine. The budget
   is a logged threshold, as S4 recommends, not a test assertion. (The reviewer measured 2.5 /
   10.5 / 21.5 ms on the same machine, three runs.)
6. **`lae.rdf.sanitize.VALID_DATETIME` accepts digits of any script** (review finding). The
   pattern is vendored unchanged from the LUX pipeline (`mapper2.py`) and uses `\d`, which in
   Python also matches Arabic-Indic, fullwidth and other Unicode digits, so
   `"\u0661\u0666\u0664\u0662-01-01T00:00:00Z"` passes `clean_datetime` and would be written as an
   `xsd:dateTime` literal. Validation now refuses such a value (`LAE-SCHEMA-format`, with its
   path), so nothing of the kind can be published. RDF expansion on its own (`expand_to_ntriples`,
   which uses `clean_datetime`) still accepts it. The vendored file was left as it is because its header
   promises upstream behaviour; the one-line fix is `[0-9]` for `\d` (or `re.ASCII`), here and
   in LUX. Please say whether to apply it here.
7. **`entity_labels.type` is `Type` for every AAT concept** (review finding, fixed in
   validation). `lae bootstrap aat-labels` cannot know whether a concept is used as a
   `Material`, a `Language` or a `MeasurementUnit`, so validation now lets a reference's declared
   subclass of `Type` stand when the registry says only `Type` (ADR-0025, item 5). Before the
   fix every `made_of` and every `Name` `language` pointing at AAT was a violation as soon as
   the AAT labels were loaded. Phase 2 Value Sets are the real check of which concept may be
   used where.

## Step 1.8

1. **`records.draft_epoch` now also increments when a draft is discarded (ADR-0027).** Decision
   B6 says "on every publish". Without the extra increment, a draft opened after a discard, a
   reaped draft or a revert would be a second hydration at the same epoch, and a browser tab
   that still held the old document would be merged into it. Please confirm the reading of B6;
   Steps 1.10, 1.14 and 1.15 must delete drafts only through `CrdtWsClient.close(discard=True)`
   or `lae.crdt.store.delete_draft`.
2. **Compaction does not write plain `Doc.get_update()` when an update is pending (ADR-0027).**
   `pycrdt` 0.14.13 leaves out updates whose dependencies have not arrived. The room merges
   those into the compacted state. No decision needed unless the pinned pair changes.
3. **`transact` and `revert` raise `NotImplementedError`,** as the guide says. They were not
   implemented early because a transaction on the live document is broadcast before it can be
   persisted (B5), and an undo stack that only lives in memory needs a decision about eviction
   and restarts. Phase 3 Step 3.6 owns both; the route is in the docstring of
   `InMemoryRoomManager.revert`.
4. **`Origin` check on the WebSocket: added in the review (ADR-0027, item 10).** A browser
   handshake is refused with HTTP 403 unless its `Origin` is the origin of `LAE_BASE_URI`, is in
   the new `LAE_ALLOWED_ORIGINS` (comma-separated), or, with `LAE_ENV=development` only, is a
   loopback origin. Clients that send no `Origin` (scripts, agents) are not affected. Please
   confirm the default: an installation whose editor is not served from the origin of its
   record URIs must set `LAE_ALLOWED_ORIGINS`.
5. **A browser: verified in the review, not in CI.** Headless Chromium 1255 (Playwright
   1.65.1) with Yjs 13.6.33 and `y-websocket` 3.1.0 against a real `lae crdt-ws`: sync with the
   session cookie only, an edit persisted and credited to the cookie's user, stamped presence,
   presence removed 4 ms after a tab close, a second tab converging, `4409` without a reconnect
   loop, and a page on another origin refused with 403 although it held a valid token (11 of
   11 checks). The script was a throwaway; Step 1.17's Playwright test is the permanent one.
   The Node test (`tests/crdt/test_y_websocket.py`) now runs in the CI `backend` job, which
   installs the frontend's Node modules for it.
6. **A detached `lae crdt-ws` hanging on its first database connection: cause established, not
   a defect of the server.** Postgres.app loads `auth_permission_dialog`: for a client whose
   top-level process it has no stored decision for, the backend waits in `authentication` while
   a `PostgresPermissionDialog` window asks the person at the screen. A process started as
   `( uv run lae crdt-ws & )` is reparented to launchd, so its top-level process is `uv`, which
   has an entry without a policy in `ClientApplicationPermissions`; the dialog was open and
   nobody answered it (seen: backend `postgres: ... authentication`, `PostgresPermissionDialog
   --client-pid <the server>`). Started from a terminal or from pytest the top-level process is
   an application that is already allowed. Remedy on that machine: answer the dialog once
   (Allow for `uv`), or start the process from a terminal. `crdt-ws` now connects during startup
   (for its instance lock), so such a wait shows as `instance_lock_connecting` without
   `instance_lock_acquired` in the log instead of as sockets that never sync.
7. **Review findings that were fixed (ADR-0027, items 5 and 7 to 12).** Each has a test in
   `tests/crdt/test_integrity.py`, `test_instance.py`, `test_origin.py` or `test_rooms.py`:
   a publish could commit while a room was being loaded (second hydration at the old epoch);
   a write and a publish deadlocked; `max(crdt_updates.id)` could not tell publish about an
   edit that compaction had folded away (now `crdt_drafts.last_update_id` and
   `store.draft_unchanged`); a commit whose answer was lost left the room's `Doc` behind the
   database, and the next compaction deleted the row; two `crdt-ws` processes on one database
   lost updates (now an advisory lock); a stale client created a new draft before it was
   refused; a publish's late `close(discard=True)` discarded the next draft (now
   `draft_epoch=`); a socket whose write was queued behind a failing room was told
   `stale-epoch` (final) instead of being asked to reconnect.
8. **Open: a client with `edit_draft` can make a draft unprojectable.** Any bytes that are a
   valid Yjs update are accepted. In a fuzz run of 30,000 mutated updates, 3,591 were valid
   updates and 1,564 of those left a document that `project` refuses (`LAE-PROJ-005`). The
   draft's snapshot, validation and publish then fail with 422 `LAE-CRDT-008` until the draft
   is discarded; nothing published is affected. Rejecting such an update would mean projecting
   a copy of the document on every write. Should the server do that (cost: one projection per
   update), or is "discard the draft" acceptable for a fault only a signed-in editor's client
   can cause?
   **Answered 2026-12-02 (owner-questions A7):** project a copy and refuse; issue #215,
   contract `docs/contracts/1.8b-refuse-unprojectable-updates.md`, ADR-0047.
9. **Open, for Step 1.15: a never-published record can be left without a draft.** `POST
   /api/records` deletes its new row when `crdt-ws` cannot open the draft, but not when the
   request itself is cancelled between the two steps (client disconnect). Such a row
   (`version = 0`, no `crdt_drafts` row) is invisible and the reaper as specified never sees
   it. The reaper should also delete `version = 0` records without a draft that are older than
   the TTL.
   **Resolved in Step 1.15:** it does (`lae.scheduler.reaper`, "abandoned creations": no draft,
   `created_at` older than `draft_ttl_days`; partial index from migration 0007; ADR-0029).

## Step 1.17

1. **The draft epoch is a response header of `GET /api/records/{id}` (`X-Draft-Epoch`), not a
   key of the body.** The guide says "add `draft_epoch` to that response"; the body is the
   record's JSON-LD and a non-Linked-Art key in it would reach the editor's document view and
   any consumer of the endpoint. The header has the name `crdt-ws` already accepts for the
   epoch. `POST /api/records` keeps `draft_epoch` in its JSON body as before.
2. **A write path naming `_label` is `LAE-PROJ-007` in the TypeScript mirror.** Python rejects
   such a path with `PathSyntaxError` (the grammar has no `_`-prefixed keys); the mirror checks
   `id`, `type` and `_label` before parsing, as asked in review. Both reject without writing;
   only the error class differs, and no fixture covers it.
   **Resolved (Step 1.19a, ADR-0036):** Python's `_write_path` now makes the same check before
   parsing (`lae.projection.rules.WRITE_FORBIDDEN_KEYS`), so both answer `LAE-PROJ-007`; the
   shared fixture `backend/tests/projection/fixtures/write-forbidden-keys.json` covers it.
3. **Old-epoch IndexedDB stores are never deleted.** Each draft epoch of a record has its own
   store (`lae-draft:<record id>:<epoch>`), so a stale document is never merged into a new
   hydration and its unsent edits survive a `4409`. Nothing reads them until the Phase 4 rebase
   modal (Step 4.15), which should also decide when to delete them.
4. **The editor page's title field is a stand-in.** `/edit/:id` edits the first
   `identified_by[Name]` as plain text so that co-editing works end to end; Step 1.18 replaces it
   with the profile's `title` slot.
5. **Not verified here:** a browser on another origin than `LAE_BASE_URI` in production (the
   e2e test sets `LAE_ALLOWED_ORIGINS` to the preview origin); IndexedDB recovery after a browser
   restart (unit tests run without IndexedDB; the store name is tested, not the reload).

## Step 1.18

1. **No `profiles/vocab/phase1_static.yaml`.** Step 2.1 merged first, so the editor reads the
   registry's `GET /api/vocab/bundle` (Step 2.1, item 4). The e2e global setup runs
   `lae vocab import` so that the e2e database has the Value Sets.
2. **Which card shows a classification is decided on the client from the bundle**
   (`frontend/src/widgets/classifications.ts`): a pinned term, an inline metatype of a rule
   (ADR-0032), or, for a rule with only `classes`, the reference's class; `exclusions` are never
   claimed. A rule member the bundle cannot recognise (membership through QLever's
   `broader+` only) lands in "Other classifications" with remove only, which is lossless but
   shows less than the server knows. Step 2.2 may want to ship the claim per value instead. A
   value is shown on the first claiming card only. Value Sets bound to a path without a profile
   slot (Style on `HumanMadeObject.classified_as`) get a card of their own after the slot's.
3. **References picked in the editor keep `_label`.** `EntityRefAutocomplete` writes the hit's
   label (and a created stub's name) as `_label` so the draft can show it; publish removes
   `_label` from every reference whose target has an `entity_labels` row (`lae.labels.normalize`),
   so stored records still follow spec §3.2. Classification pills add no `_label` (the bundle
   labels them). Existing references are labelled from the record as `GET /api/records/{id}`
   transcluded it.
4. **`LangTextWidget`'s `dir` select is display-only.** Linked Art has no text-direction
   property, so the choice (`auto` by default) sets the text area's `dir` and is not stored.
   The language select offers the 57 languages of `lae.labels.langtags.AAT_LANGUAGE_TAGS`
   (mirrored in `frontend/src/widgets/languages.ts`, a backend test keeps them equal) and writes
   the AAT concept; a language outside the table is shown and kept until another is chosen.
5. **`EdtfWidget` stores the EDTF text as the `TimeSpan`'s `Name` classified
   `http://id.loc.gov/datatypes/edtf`** (the class `LAE-RULE-002` checks), sets
   `begin_of_the_begin`/`end_of_the_end` to the outer bounds, and removes `end_of_the_begin` and
   `begin_of_the_end` when it writes, since the EDTF string then describes the whole span. Other
   names of the span are kept. `[a..b]` sets ("one of") get the bounds edtf.js gives them, which
   are those of the first member.
6. **`wkt` is rendered by `TextWidget`** until a map widget exists (Place's `boundary` slot).

## Step 2.1

Started early, before Phase 1 is complete, because nothing in it depends on the remaining Phase 1
steps. Notes for the steps that meet it, and two choices the owner may want to change:

1. **`refresh_usage_counts` runs nightly at 03:00 UTC** as a `scheduler` job
   (`lae.vocab.usage.run_job`, registered in `lae.scheduler.main.registered_jobs`); it does
   nothing without `LAE_QLEVER_URL`. `lae vocab refresh-usage` runs it by hand. No decision
   needed.
2. **Inline metatypes are harvested into `entity_labels.metatype_uris` (ADR-0032).** Adds only,
   to existing rows only. Step 1.10's publish gets it through `upsert_entity_labels_for_record`;
   Step 2.14's sidecar loader must keep harvested metatypes when it rewrites a row (or run
   `lae vocab harvest-metatypes` after the load) before it refreshes rule memberships. The
   owner may prefer a provenance table, so that a metatype a record stops repeating goes away;
   ADR-0032 explains why that was not done now.
3. **Seed content (reversible, please review).** The twelve Value Sets use the Linked Art
   recommended and required terms (linked.art `docs/model/vocab/`). Enforcement is `extensible`
   everywhere except `vocab:statement_types`, which is `advisory` because Linked Art says statement
   types cannot be enumerated; nothing is `strict`, so no existing record is blocked from
   publishing once Step 2.2 enforces them. Rule sets carry the Linked Art recommended lists as
   pinned shortlists (occupation, nationality, type of work, material) plus female/male for
   gender; style has none. `vocab:material` is the rule "every concept of class `Material`"
   (LUX globals.json has no material metatype); with the Phase 1 AAT stand-in, whose rows are all
   `Type` (Step 1.9, item 7), it holds the 22 pinned materials and local `Material` records until
   the AAT sidecar (Step 2.14) types materials as `Material`. Work title types include Display
   Name and Sort Name, identifier types include Sort Value, and dimension types include Color,
   because Linked Art requires those terms and a Step 2.2 warning on them would be wrong.
   Spec §6.1/§7.2 also mention a Shape card; the guide's seed list has no Shape set, so none was
   added.
4. **For Step 1.18:** `GET /api/vocab/bundle` and the Name, Identifier, Statement, Dimension and
   Measurement Unit sets exist, so `profiles/vocab/phase1_static.yaml` is not needed. The bundle
   carries every Value Set (rule sets with their rule and pinned terms, so the client knows how
   to render each binding) and every binding with its effective enforcement.
5. **For Step 2.2:** membership and usage queries are built with `lae.sparql.terms.iri` (every
   IRI checked); move them onto the vendored builder. The bundle's cache key is
   `lae.vocab.service.registry_version` (max `updated_at` plus the Value Set count).
6. **For Step 2.10:** `vocabulary_terms.flags` already exists (migration `0010`), so that import
   and export are lossless; the seed marks Accession Number `{unique: true}`.
7. **Migration number.** `0010` with `down_revision` set to main's only head when this merged
   (`0007`); later Phase 1 migrations (`0008`, `0009`) rechain on top of it.

## Step 1.10

1. **A warning accepted by `(code, path)` can be a different warning at the same position**
   (contract `docs/contracts/1.10-publish.md` §6, recorded here as asked, not solved). Publish
   validates the draft again and requires every warning it finds to be accepted by record, code
   and exact path. If the draft changed between the editor's `POST
   /api/records/{id}/draft/validate` and the publish, a new warning with the same code at the
   same path (another item now at that index, say) is accepted without having been shown.
   Closing it needs the validate endpoint to return the draft's `(draft_epoch, last_update_id)`
   and publish to take them as a precondition (409 `LAE-PUB-004` when they moved).
2. **Publish can refuse what the draft validate endpoint accepted.** Publish validates the bundle
   as it will be after the commit: references to an alias are resolved to the record's URI first
   (ADR-0030), and a bundle member's class is the `type` of its draft (ADR-0033 item 4). The
   validate endpoint does neither, so a reference that claims the wrong class through an alias or
   to a never-published record is reported only by publish (422 `LAE-PUB-003` with the
   diagnostics). Codes and paths are otherwise identical, because rewriting an `id` moves
   nothing. Decide whether the validate endpoint should do the same (it would need the bundle).

*Items 1 and 2 answered 2026-12-02 (owner-questions A6, A8): both fixed in issue #214; contract
`docs/contracts/1.10b-validate-publish-parity.md`, ADR-0046.*

## Step 1.11

1. **Known limit: a request in flight from a worker that lost its connection can land last**
   (contract `docs/contracts/1.11-sync-worker.md` §4, recorded here as asked, not solved). If a
   worker's database connection dies after it read a batch and before its HTTP request to QLever
   completes, its advisory lock is released, a restarted worker can apply later events of the
   same record, and the old request (up to its 30 s timeout) can still arrive afterwards and
   reinsert a triple the later event retracted. The worker never reconnects in-process and checks
   its connection before sending, which narrows the window but cannot close it. The nightly
   consistency audit (Steps 2.18 / 3.10) is the backstop.
2. **QLever 0.6.0 statuses the worker's `classify` relies on** (test 36, measured against the
   Homebrew binary, `deploy/QLEVER_VERSION`): an update without an access token → **403**
   (`"SPARQL Update requires a valid access token but no access token was provided"`); with a
   wrong token → **403** (`"Access token was provided but it was invalid"`); a syntax error →
   **400**. 403 is therefore "unavailable" (a configuration fault that must not dead-letter the
   queue) and 400 "rejected". The 400 answer echoes the whole update in its `query` field;
   `last_error` keeps the first 2000 characters.
3. **`qlever_delta_triples` and where the old triple lives** (test 37). Changing one triple of
   the built index adds 2 to the metric (one deleted, one inserted), as Spike S1 measured.
   Changing a triple that an earlier *update* inserted adds only 1: QLever 0.6.0 moves the old
   triple from the inserted to the deleted delta set (`"before": {"inserted": 2}`, `"after":
   {"deleted": 1, "inserted": 1}` for one `DELETE DATA`). Test 37 therefore builds the index with
   the record's first version, as after a bootstrap. Replaying the same update does not lower
   the metric. Step 2.18's rebuild trigger should keep counting churn, not net change.
4. **No QLever in CI (owner decision 2026-11-23).** A `sync-integration` job on `macos-15`
   (Homebrew tap `qlever-dev/qlever` pinned at `205cc9d5183fd669c227e7ac7e1dbd0164573dd6`, which
   needs `brew trust qlever-dev/qlever`) ran green once in 7 min 4 s (46 passed). Hosted macOS
   runners then queued for 15+ min, so the owner removed the job: QLever integration tests run
   locally only (docs/conventions.md, backend/tests/sync/README.md).
5. **Closed 2026-11-25 (issue #178, Slice C; contract `docs/contracts/1.11-sync-worker.md` §10
   item 49): the export now takes its snapshot while no insert into `outbox_events` is open, so
   its watermark covers no event it lacks. Step 2.18 needs no margin when it builds from
   `export-nt`. The original entry:** *Open, for Step 2.18 (found in review of PR #148): an event
   that commits late can be missing from a rebuilt index.* `lae bootstrap export` takes its watermark as `max(outbox_events.id)`
   in its snapshot. A publish that had inserted its event (a lower id) but not yet committed is
   in neither the export nor the range above the watermark. If the worker marks it `done` on the
   old index before the rebuilt one goes live, `catch_up` and `replay(after_id=watermark)` never
   send it, and the record's next `DIFF` is then applied to the wrong version. The window is one
   publish transaction that overlaps the start of the snapshot. Replay is idempotent from any
   earlier point (contract item 17), so Step 2.18 can replay from a margin below the watermark
   (for example every `done` event created after `snapshot_at` minus a few minutes, in id order
   through the newest), or the export can record a safe lower bound.
6. **Open, for Step 2.18: replaying `DIFF` events into an index built by another expander or
   context version.** `drift_check` is computed at publish time against the index of that
   moment. Events replayed into a later index (catch-up, the green index) keep their mode, and a
   `DIFF` deletes the stored lines of `from_version`, which the new index may hold in another
   form. When the build's versions differ from those the replayed events were written under,
   the replay should translate every event as `REPLACE` (always correct, contract item 6); that
   needs a flag on `replay`, which this step does not have.
7. **Decided (issue #150, contract `docs/contracts/1.11-sync-worker.md` §7, 2026-11-23): a
   `done` event that can no longer be replayed is skipped as a dead letter.** Before: if
   `catch_up` met an event QLever now rejects or whose revision is unreadable, the worker exited
   1 and did so again at each restart (pending events waited). Now: in catch-up such an event
   goes from `done` to `failed` and catch-up continues. "Refuse with a rebuild-required state"
   was rejected: it leaves every record published since the lowered watermark behind until a
   person rebuilds, where the skip leaves one record behind, recorded (`status = 'failed'`,
   `last_error` with `"catch_up": true`, `outbox_failed` > 0, an error log line,
   `lae sync-worker --failed`) and repaired by the record's next event (a `REPLACE`, as after a
   live dead letter) or by any rebuild. A rejection counts only when the event is rejected
   alone, a probe update (`DELETE WHERE` on a subject nobody owns) is then accepted, and the
   event is rejected again; an unavailable QLever or a rejected probe writes nothing and is
   retried with backoff. The watermark is not moved by the dead letter. No migration and no new
   code. Operator action: contract §7.5, copied into `deploy/README.md` ("Dead letters in the
   sync queue"); ADR-0037.
8. **Open, for Step 2.18 (found while writing the #150 amendment): dead letters and damaged
   revisions outlive a rebuild.** (a) The heal rule (contract item 5) looks only at statuses: a
   `failed` event still makes the record's next event a `REPLACE` over a range starting at the
   dead letter's `from_version`, even after an index rebuild has made the record right. That is
   correct but wider than needed. (b) It is a real fault when a revision in that range is
   missing or unreadable: every later event of the record then fails translation
   (`LAE-SYNC-001`/`-002`) and becomes a dead letter, on the live path and in catch-up, so the
   record stays behind in QLever until the `record_revisions` row is restored, although
   `records.data` is intact. Step 2.18's contract should let a rebuild close the dead letters it
   covers (for example by recording the id up to which the index was built from current data,
   and ignoring `failed` events at or below it in the heal rule), and should say what its own
   replay into the second index does with an event that cannot be replayed (`replay` still
   raises).
9. **Decided (issue #171, contract `docs/contracts/1.11-sync-worker.md` §8, 2026-11-24): the
   live path confirms a rejection with the probe too.** Before: an update URL that answers 404
   or 405 rejected every update, and the pending events became dead letters one by one, about
   15 s each (contract item 21). Now an attempt is counted only when the event is rejected
   alone, the probe update is then accepted, and the event is rejected alone again: the same
   sequence and the same code (`confirm_rejection`) as catch-up. A rejected probe writes
   nothing, counts no attempt, logs `sync_updates_refused` (`during="live"`) and is retried with
   the capped backoff, so a refusing endpoint never makes a dead letter. The five attempts and
   their backoff stay. Cost: two more requests per counted attempt (at most 10 per dead
   letter), none on the normal path. Consequence to know: if QLever ever rejects the probe
   itself, a poisoned event holds the queue until that is fixed instead of being skipped after
   15 s (the rule catch-up already has).
   **Owner, 2026-11-24: confirmed.** The live path holds the queue while QLever refuses the
   probe: nothing is dead-lettered, it backs off, and it logs `sync_updates_refused`.
   Implemented in PR for #171 (ADR-0039).
10. **Decided (issue #171, contract §8.5): exit codes and the systemd unit.** `lae sync-worker`
    exits 0 (stopped, or done), 1 (may pass by itself or unknown: database unreachable,
    connection lost, any other database error, QLever failures of `--once` and
    `--replay-after`), 2 (refuses to start), and new **4** (a database error that cannot pass by
    itself: SQLSTATE classes 42, 23, 22 and 0A, for example our own SQL against the wrong
    schema, a violated constraint, a missing privilege). The unit gets
    `RestartPreventExitStatus=2 4` and `StartLimitIntervalSec=0`: exit 1 is restarted every 5 s
    without limit, so a Postgres outage of any length recovers by itself; 2 and 4 leave the unit
    `failed` until a person starts it. A start limit (`StartLimitBurst=`) was rejected: systemd
    counts starts, not causes, so any limit that stops a loop on a bug also stops the loop of a
    long or repeated outage, and the unit would stay down after Postgres is back.
    `--replay-after` and `--failed` classify and log a database error the same way and no
    longer raise a traceback. **For the owner to confirm:** (a) exit 2 (missing setting,
    watermark not an integer) is no longer restarted either; before, the unit retried every 5 s
    and came back by itself once the setting or the row was fixed, now it needs
    `systemctl start`. (b) A worker that meets the schema half-way during a migration or a
    restore into the live database stops with 4 and must be started afterwards
    (`deploy/README.md` will say so).
    **Owner, 2026-11-24: confirmed, (a) and (b).** Exit 2 (config) and exit 4
    (`EXIT_PERSISTENT`, SQLSTATE class 42/23/22/0A that is not a lost connection) are not
    restarted (`RestartPreventExitStatus=2 4`); the operator fixes the cause and runs
    `systemctl start`. `deploy/README.md` has the section "When the sync worker stops"
    (ADR-0039). Found while implementing: asyncpg 0.32 raises a wrong query argument type as
    `asyncpg.exceptions.DataError`, a `PostgresError` with SQLSTATE 22000, so it exits 4 (a bug
    in our call, which never passes), not 1 as contract test 66 had assumed.
11. **Known limit (issue #171, not solved): a database error of unknown kind that does not pass
    is still a restart loop.** Everything outside the four classes of item 10 (a cancelled
    statement, a deadlock, a full disk, a read-only server, an internal error of class XX, a
    client-side `InterfaceError` on an open connection) exits 1 and is restarted every 5 s,
    because some of these pass by themselves and stopping the worker on one of them would break
    self-recovery. If such an error persists, the loop stays, with a traceback in the log each
    time, and each restart sends the batch in flight again (harmless for correctness, contract
    item 17, but it adds to `qlever_delta_triples` when the error strikes after QLever applied).
    A slower loop would need `RestartSteps=`/`RestartMaxDelaySec=` (systemd 254 or later, and it
    also delays the recovery from a long outage) or a delay before exit in the worker. Proposed:
    leave it until one is seen in production; the signal is `sync_worker_failed` with
    `persistent=false` repeating. Left as proposed in the #171 implementation (no in-process
    delay, no `RestartSteps=`).
12. **Decided (issue #171, contract §8.6): the access token is removed before an error text is
    cut or encoded.** `rejected()` cut QLever's answer to 2000 characters before the token was
    removed, so a token across the cut left its first part in `last_error`. Found while writing
    the amendment: the removal also ran on the JSON-encoded string, so a token containing `"`,
    `\` or a non-ASCII character would not have been found at all (tokens made with
    `openssl rand -hex` are not affected). Now: redact the raw answer, then truncate, then
    encode, in one helper, with one limit.

## Step 1.14

1. **Who may call `POST /api/records/{id}/draft/diff`** (contract `docs/contracts/1.14-revisions.md`
   §6, recorded here as asked). The route needs `publish` (spec §4.3 gives the diff against the
   published revision to the Editor; ADR-0035 item 2). Phase 4 Step 4.2's graph overlay calls
   `draft/diff` to show what the draft changed, for users who may hold only `edit_draft`
   (Collaborators); as built they got 403 `LAE-AUTH-001`.
   **Resolved (owner, 2026-11-23): `edit_draft` only.** The route now requires `edit_draft`.
2. **The `reorder` share of the property test** (contract §5 test 14 and §7 item 2). The WIP
   generator gave a `reorder` change in about 4% of edited corpus records. Measured cause, from
   3000 applications of the `reorder` edit alone: 63% of the picks were records with no array of
   two or more items (the edit did nothing), and 41% of the rest gave the original order back
   (most such arrays hold two items, so a shuffle or a move is the identity half the time); in
   every case where the order did change, the diff reported a `reorder`. The diff was not at
   fault. The edit now always changes the order of an array that has two different items, it
   has three of the fifteen slots in the edit list, and half the examples start from a record
   that has such an array (two in five corpus records do); the edits' random generator is seeded
   by Hypothesis (`use_true_random=True`), because the Hypothesis-driven one swung between 2% and
   25% from run to run. Measured: 9.5% to 25.5% of examples over ten runs of 200, and 20.7%
   (1033 of 5000) in one run of 5000; the test requires at least 5%.

## Step 1.20

1. **Publishers are not named in the revision list.** `GET /api/records/{id}/revisions` gives
   `published_by` and `authors` as user ids, and no endpoint turns a user id into a display name
   (`GET /auth/me` names only the caller). The History page therefore shows "You" for the
   signed-in user's versions, "Another user" for anyone else's, and "Bulk import" for a version
   without a publisher (a bulk-loaded version 1). Naming people needs a small read endpoint (for
   example user ids → display names, signed in), which the contract does not provide; this step
   adds none (the admin UI's user directory may be a natural home for it).
   **Owner decision (2026-12-02, A9): name them. Done in issue #216** (see "## Issue #216").

## Owner decision, 2026-11-23 (derived `_label`)

Found while implementing Step 1.19 (PR #155): the Linked Art JSON Schema requires a root `_label`,
no profile slot edits it and `frontend/src/crdt/paths.ts` refuses to write it, so a record without
one could never be published from the UI; `CreateStubDialog` creates stubs without it, which
blocked the parent's publish with `LAE-PUB-003`; and `_label` did not follow title edits.

**Decision (owner, 2026-11-23):** a record's root `_label` is derived on the server from its
primary name, the preferred language first. It is set on every draft write and when a stub is
created, so it always follows title edits. Users cannot edit it.

Contract: `docs/contracts/1.19a-derived-label.md`. Choices made there, for the owner to overturn
if wanted:

1. **Derived on read, not written into the CRDT.** Every reading of a draft (snapshot,
   validation, publish, diff, the browser's projection) carries the derived label; the server
   appends no update of its own. The effect is the one decided; the mechanism avoids a second
   update per keystroke, undo entries and stale snapshots.
2. **The preferred language is `en`, a constant**, as for `entity_labels.default_label`. Open: a
   per-installation setting needs a way to tell the browser, which no step provides yet.
   **Overturned (owner, 2026-11-23): it must be a setting.** See below.
3. **A record without any name keeps the `_label` it has** (141 of the 276 corpus records have
   no usable name); with neither, publish is refused with the existing `LAE-SCHEMA-required` /
   `LAE-PUB-003`. Bulk load keeps the source `_label`; the first publish through the editor
   replaces it with the derived one, which the publish diff shows.
4. Step 1.17 item 2 is settled: a write path naming `_label` is `LAE-PROJ-007` in Python too.

**Owner's answers (2026-11-23, at resume), recorded in the amended contract:**

- (a) **Derive on read is accepted** as a reading of "set on every draft write": `Room.snapshot` and
  the browser's `projectDraft` derive the label; it is never written into the CRDT. Item 1 stands.
- (b) **The preferred label language must be a setting, not the constant `en`.** Item 2 is replaced:
  `LAE_LABEL_LANGUAGE` (`Settings.label_language`, default `en`; one of the 57 primary language tags
  of `AAT_LANGUAGE_TAGS`, normalized, anything else stops the process at start), read by `api`,
  `crdt-ws` and `lae bootstrap` and handed to the pure functions as an argument. The browser gets it
  as the header `X-Label-Language` of `GET /api/records/{id}`, next to `X-Draft-Epoch`, so it holds
  the value before a draft document exists and keeps it offline. A name matches by its `notation`
  or, without one, by its AAT language id (57 languages).
  `entity_labels.default_label` follows the
  same setting (`labels_from_record` takes the language; results under `en` are unchanged).
- (c) **Accepted:** the first publish of a bulk-loaded record may show a `_label` change nobody asked
  for (63 of the 135 named corpus records). Item 3 stands.

Choices made in the amendment, for the owner to overturn if wanted:

5. **The setting is an environment variable, read at start, and not a `system_settings` row**
   (Phase 2 Step 2.17 must not make it editable at run time without a contract: `api`, every room
   of `crdt-ws` and every open browser would have to change together). Changing it means restarting
   `api` and `crdt-ws`.
6. **No backfill when the setting changes.** Drafts re-derive at their next read. Published records
   and `entity_labels.default_label` keep the label they were stored with until the record is next
   published, whose diff then shows a `_label` change nobody made. Open: whether a command that
   recomputes `entity_labels.default_label` for all local records is wanted.
7. **Only a primary language is accepted** (`fr`, not `fr-CA`), and only one, with no fallback list:
   when no primary name is in that language, the first primary name is used, else the first name.
8. **Rows that do not come from a record keep an English default label** whatever the setting: the
   AAT rows of `lae.bootstrap.aat` and a vocabulary `label_override`'s `en`. Open: whether those
   should follow the setting (not in this step).
9. **Nothing checks at run time that `api` and `crdt-ws` were given the same value**, and a browser
   page open across a restart with another value keeps the old one until the record is loaded again.
   Neither loses data: what is validated, diffed and stored is always the server's snapshot.
10. `upsert_entity_labels_for_record` gains a `label_language` argument, passed by publish. Contract
    1.10 §3 item 13 spells the call with two arguments; when and where it is called is unchanged, so
    this is recorded here and not as an amendment of 1.10.

**Owner's answers to items 5–9 (2026-11-23, issue #162), recorded in contract
`docs/contracts/1.19b-relabel.md`:**

- Item 5 (an environment variable, read at start, changed with a restart): **accepted.**
- Item 6 (no backfill): **overturned. A backfill is wanted, admin-level only.**
- Item 7 (one primary language, no fallback list; then the first primary name, then the first
  name): **accepted.**
- Item 8 (AAT rows and a vocabulary `label_override` keep an English default): **overturned. Both
  must follow the setting.**
- Item 9 (no run-time check that `api` and `crdt-ws` got the same value): **accepted; no check is
  wanted.**

Choices made in contract 1.19b, for the owner to overturn if wanted:

11. **The backfill is the CLI command `lae relabel` only; there is no endpoint.** "Admin-level" is
    read as: the operator who can edit the environment file and restart the processes, which
    changing the setting needs anyway. No signed-in user can start it. Phase 2 Step 2.17 may put
    the same function behind `manage_system` with an `admin_audit_log` row; until then the audit
    trail is the log (`relabel_started`, `relabel_finished`).
12. **It rewrites `entity_labels.default_label` only. Published records keep their stored
    `_label`** (and `rdfs:label` in QLever) until each is next published. Rewriting them would be
    a publish of every record: a new version, revision and outbox event each, and every open
    draft refused as stale. What users see (reference labels, autocomplete, the drafts list, the
    vocabulary bundle, the Public Reader title) follows the new language without it. If stored
    `_label`s must follow too, that is a batch republish for Phase 2 (edit batches, Step 2.8,
    after the rebuild of Step 2.18).
13. **With the Phase 1 AAT CSV the setting changes no AAT label**: the CSV has English names only.
    The rule is in place (the AAT label in the label language, else the English preferred name)
    and takes effect when AAT rows carry other languages (Phase 2 Step 2.14, which must use the
    same function).
14. **A vocabulary term with a `label_override`:** its default label is the label in the label
    language from the override laid over the `entity_labels` labels; else the override's `en`
    (every `LangMap` must have one); else the `entity_labels` default; else the URI. So on a `fr`
    installation a French AAT label beats a curated English override as the default.
15. **`lae relabel` does not move `entity_labels.updated_at`**, so relabelled rows do not enter
    the autocomplete overlay. A record published since the last QLever index build is found by
    its default label only, so after a language change by its new-language name only, until the
    next index build.
16. The command is run after `api` and `crdt-ws` were restarted with the new value
    (`deploy/README.md`); run before, or with one process on the old value, it leaves a mixture
    that a second run repairs. Nothing detects this (item 9).

**Owner's answers to items 11, 12 and 14 (2026-11-24, issue #162), implemented in Step 1.19b
(ADR-0038):**

- Item 11 (the backfill is the CLI command `lae relabel` only; no endpoint until Step 2.17):
  **accepted.**
- Item 12 (only `entity_labels.default_label` is rewritten; published records keep their stored
  `_label` and QLever `rdfs:label` until each is next published): **accepted.**
- Item 14 (on a non-`en` installation, a label in the configured language beats a curated
  `label_override` that exists only in English): **accepted.**

## Step 1.19b

1. **Timed run on 100 000+ LUX records (measurement, not a gate).** 105,000 records from the
   start of `export_full_0.jsonl.gz` of the local LUX dump (`gzip -t` passed; the `json` wrapper
   unwrapped), loaded with `lae bootstrap load` under `en` into the slot database (91 s), then
   `LAE_LABEL_LANGUAGE=fr lae relabel` on a MacBook (Apple Silicon, Postgres.app 18):

   | Run | `changed_total` | seconds | rows/s |
   | :-- | --: | --: | --: |
   | `--dry-run --report …` | 0 | 2.98 | 35,200 |
   | real run `en` → `fr` | 0 | 3.06 | 34,300 |
   | second real run | 0 | 3.04 | 34,500 |
   | worst case, every default made stale first: `--dry-run --report …` | 105,000 | 4.48 | 23,400 |
   | worst case: real run | 105,000 | 5.44 | 19,300 |
   | worst case: second real run | 0 | 4.60 | 22,800 |

   No default label of this sample changes under `fr` (nor `ja`, `zh`, `ar`, `de`, `es`, `nl`):
   every language-tagged LUX name in it is a non-primary name, and the primary names have no
   language (`und`), so the default stays the first primary name under every setting (checked
   independently of `relabel` with `labels_from_record`). The worst case (`default_label` of
   every row set to a stale value by hand, then relabelled) measures the write path: the
   dry-run and real reports were identical (105,000 lines). **Estimate for 1M rows: about 30 s
   when little changes, about 55 s when every row changes**, far under the 30 minutes per 1M
   the contract asks to flag.

## Step 1.22

1. **Autocomplete p95 misses the 100 ms target at 1M records (owner decision).** On 1M LUX
   records, the p95 for 200 random prefixes is 211 ms (264 ms for 2 characters, 184 ms for 3,
   151 ms for 4-8). That is after this step's query-plan fix, which halves QLever's median and
   changes no result; it was 568 ms before. A minimum prefix length alone does not reach 100 ms.
   Every option measured is in `docs/spikes/P1-exit-measurements.md` §4.3, for example a
   label-start prefix search in Postgres: 11 ms p95 for 3 characters in SQL, but it matches less
   than QLever does. Each option changes behaviour, so none is implemented.
   **Owner decision, 2026-11-23:** relax the target. The Phase 1 exit criterion becomes p95 under
   250 ms on the loaded index (met: 211 ms); no behaviour change now; search latency is revisited
   in Phase 2 (its exit criteria already require the autocomplete p95 targets at full volume).
2. **High-rate updates into one room lag behind (observation).** Two clients typing into one
   field at about 170 updates per second took 8.4 s to converge after they stopped. Nothing was
   lost, and human typing is far slower. It may matter for Phase 3 agents
   (`docs/spikes/P1-exit-measurements.md` §3).
   **Explained in the core review (slice A, #178), 2026-11-25: not a defect.** A room persists
   one update per transaction, one at a time, before it applies and broadcasts it (ADR-0027
   invariant 2). Measured without a browser: 5 to 6 ms per update, so one room takes about
   170 to 200 one-character updates per second, and the probe typed at that rate. The backlog
   waits in the sockets, in order, and drains when the typing stops. Three people typing fast
   into one field produce about 30 per second. Raising the limit (one transaction for the
   frames that are waiting) changes the persist-before-apply core and is #179, to be
   decided before Phase 3 Step 3.6.
3. **Overlay and QLever disagree on word starts (minor).** The overlay finds a word only after a
   space; QLever's text index also finds it after punctuation (§4.1).

## Step 2.2

1. **A rule Value Set without metatypes never claims a value (please confirm).** The guide's
   claim rule is by metatype only, so `vocab:material` (the rule "every concept of class
   `Material`") claims nothing and `made_of` is never flagged, whatever its enforcement. The
   editor (Step 1.18, item 2) does route class-only rules by the reference's class, so the card
   and the validation disagree for such a set. Claiming by class would flag every concept that
   the membership has not caught up with; ADR-0040 keeps the guide's rule. Change it with a rule
   option if wanted.

   **Explained for the owner (2026-11-30).** A value at a path is checked only against a Value
   Set that *claims* it; an unclaimed value is never flagged and shows under Other
   Classifications (C5). This is what lets one `classified_as` hold a gender, an occupation and
   a nationality at once. A rule set claims by metatype; `vocab:material` has none (its rule is
   "any concept of class Material"), so it claims nothing. On `made_of` that means a Material
   not yet in the membership (new, or not yet indexed by QLever) and a wrong-class value (a Type
   on `made_of`) are never warned about, and in the editor sit under Other Classifications. Low
   stakes today: Material is `extensible` (a warning at most) and it is the only seed rule set
   without metatypes. Options (cards and `vocab_rules` change together):
   - **A. Claim by class.** A rule set also claims values whose class is in its `classes`.
     Poplar moves to the Material card; an unindexed Material gets a warning; a wrong-class value
     is still not flagged.
   - **B. A path with a single binding claims everything on it** (as an all-enumerated path
     already does, e.g. `identified_by[Name].classified_as`). `made_of` has only
     `vocab:material`, so every value there is checked. Catches both cases above; shared paths
     such as `classified_as` are unchanged.
   - **A + B**, or **leave as is**.

   **Recommendation: B.**

   **Answered 2026-12-02: B (owner-questions A4). Implemented 2026-12-03 (issue #212,
   ADR-0048).** A path is a binding's `(entity_class, property_path)`; it has a single binding
   when exactly one Value Set is bound for the class on it or on a path that overlaps it (same
   keys, class filters equal or absent on one side). That set then claims every value on the
   path, whatever its mode or metatypes; `vocab_rules`, the generated shapes and the editor's
   card routing apply the same rule. In the seed registry only `HumanMadeObject` `made_of`
   changes: a Material outside the membership gets an `LAE-VOCAB-002` warning and sits on the
   Materials card.
2. **The diagnostic is `LAE-VOCAB-002`, not the guide's `vocab.not_in_value_set`**, to follow
   conventions §2 and decision C3 (codes are `LAE-<AREA>-<NNN>` and the `errors.json` keys).
   Params as the guide says: `vocabulary_id`, `uri`, `path`. No decision needed.
3. **A draft's own inline metatypes claim** (ADR-0040 item 3): a value typed inline as a Gender in
   the validated draft is claimed by `vocab:gender` before the publish harvests that metatype; at
   publish, every bundle member's inline metatypes count. No decision needed.
4. **`profiles/shapes/_generated_vocab.ttl` is written only by `lae vocab import`.** It is not in
   git (it depends on the installation's registry and memberships) and the validator does not
   load it. Step 2.4's admin endpoints change the registry too and should regenerate it, as
   should `refresh-membership` if consumers rely on rule-set member lists being current.
5. **Not moved to the builder: autocomplete's SPARQL** (`lae.search.autocomplete`, Phase 1
   Step 1.13) is still assembled from `iri()` / `string_literal()` pieces. This step moved the
   membership and usage queries, as Step 2.1 item 5 asked; autocomplete can move when it is next
   changed. Every value in it already goes through `iri()` or `string_literal()`.
6. **Upstream.** LUX's `string_literal` still lets a backslash followed by `u` and four hex
   digits change the literal (Step 1.3, item 4); lae's copy is fixed (`lae/sparql/README.md`).
   The fix should be offered to `lux/qlever-middletier`; this repository does not modify it.

## Step 2.3

1. **Cards and validation now agree on class-only rule sets; Step 2.2 item 1 is still open.**
   The guide's routing (`vocab_ids`, then term lists) has no class step, so the cards no longer
   route a reference by its class as Step 1.18 did. A `Material` that is neither a member of
   `vocab:material` nor pinned now shows under Other Classifications on `made_of` (removable,
   never dropped), and validation still never flags it. Until `refresh_membership` has run with
   QLever (never in CI), e.g. the Mona Lisa's poplar sits there. If the owner wants class-only
   rules to claim by class (Step 2.2 item 1), both the cards and `vocab_rules` should change
   together. Routing also has a third step the guide does not list, by metatype (label or inline
   in the draft), which is exactly ADR-0040's claim: a value validation flags for a Value Set is
   on that set's card (ADR-0041).
   *Resolved by issue #212 (ADR-0048): `made_of` has a single binding, so every value on it is
   claimed and shown on the Materials card, the Mona Lisa's poplar included.*
2. **Rule Value Sets are chips and a term search, not pills.** The guide gives pills only to
   enumerated sets of at most 6 terms; every Value Set bound to a `classification` slot in the
   seed registry is a rule set (Gender has 2 pinned terms, Materials 22), so all of them changed
   from Step 1.18's pills to chips plus a combobox. `editor.spec.ts` and the Phase 1 exit test
   `collab.spec.ts` were changed to pick materials through the search (the collab test passes
   locally, 139 canvas and 62 oil-paint toggles). Please confirm the look is wanted for Gender.
3. **New endpoint `GET /api/vocab/entity-labels`** (ADR-0041): the editor had no hydrated
   `vocab_ids`. No decision needed.
4. **The raw inspector can now edit** (top-level properties, one undo step; ADR-0041), which
   the e2e test needs to add an unbound classification. Step 1.17 had built it read-only.

## Issue #175 (a slot for every property of the model)

1. **Please confirm the grouping and labels** of the new `advanced` sections (ADR-0043 item 2):
   Images and Web Pages, Relationships, Ownership and Location, Events, Activities, Contact and
   Residence, Classification. All new slots wait behind "Add details"; the core slots are
   unchanged.
2. **"Create new …" is now offered only for classes with a UI Profile** (`GET /api/profiles`).
   New slots point at `Set` (`member_of`), `VisualItem` (`shows`), `LinguisticObject`
   (`carries`) and, for attribute assignments, most classes; none of these has a profile, so
   such records can be searched or linked by URL but not created from the slot. Profiles for
   `VisualItem`, `LinguisticObject`, `Set`, `Activity`/`Event` are in implementation_phases for
   Phase 2 without a step; should one be scheduled? `Group` got its profile here, since
   "Create new Group" from Creator already produced records without a form. *Answered
   2026-12-01: every class the schema allows gets a profile; per-class issues #198–#209 under
   #197.*
3. **No Value Set for digital object types.** The type of an image or web page (Digital Image
   `aat:300215302`, Web Page `aat:300264578`, as the YCBA records use) is a concept search,
   because no Value Set exists and none was to be invented. If one is wanted, binding it to
   `HumanMadeObject` `representation[VisualItem].digitally_shown_by[DigitalObject].classified_as`
   (and the `subject_of` path) makes the widget show it as a select. The same holds for Place,
   Type and Group classifications and for event types. *Answered 2026-12-02 (A5): Value Sets
   for all of them; added in #213, see "Issue #213" below.*
4. **Nested properties are reachable only through the raw inspector.** Coverage is enforced for
   top-level properties. Event nodes edit type, date, place and actors (plus the
   class-specific fields), not `technique`, `influenced_by`, `referred_to_by`, `part`; digital
   objects edit address, title, format, type and standard, not their own `referred_to_by` or
   `identified_by[Identifier]`. Say if any of these should get fields. *Answered 2026-12-01:
   everything the schema allows must be creatable, nested nodes included, and common
   linked.art patterns made easier than adding one property after another; how is decided in
   #197.*
5. **`assigned_property` is free text.** On "Other Relationships" (`attributed_by`) the
   relationship is typed as text (e.g. `member_of`); the schema allows any string. A list of
   allowed properties would need an owner decision. *Moved to #197 (decision 3).*
6. **No SHACL shape for `Group`.** `profiles/shapes/` has no `Group.ttl`; publish relies on the
   JSON Schema and the Python rules for groups, as for any class without a shape.

## Step 2.5

Contract `docs/contracts/2.5-delete-protection.md` (§4 known limits, §8 owner items), ADR-0044.

**Owner to confirm** (the contract's defaults are implemented):

1. **Drafts do not block a delete.** Only published records and Value Sets do. A draft that
   refers to the deleted record gets `LAE-RULE-004` at its next validate, and its publish is
   refused (422 `LAE-PUB-003`) until the reference is removed.
2. **A Value Set that lists the record blocks its delete** (a `vocabulary_terms` row, or the URI
   in any list of `vocabularies.rule`): remove it from the Value Set first, in the Vocabulary
   Manager. The 409 `LAE-REC-007` names the Value Sets in `params.vocabularies`.
3. **Deleting discards the record's open draft**, including unpublished edits by collaborators
   in the shared room, instead of refusing while a draft exists (opening the editor creates a
   draft, so refusing would make the editor's Delete button never work). The editor names the
   draft it shows (`?draft_epoch=`); a draft replaced meanwhile is 409 `LAE-CRDT-007`.
4. **No undelete in this step.** A deleted record answers 410 for good. What a later undelete
   needs is kept: `records.data`, revision N's JSON-LD in the delete revision, and the empty
   N-Triples of the delete revision (so its first event is a `REPLACE` for the worker).

**Known limits** (not solved here):

5. **`lae bootstrap build-index` serves the new index before it writes the watermark** (Phase
   1). A delete whose whole referrer check falls inside that window can miss records published
   after the export snapshot. The bootstrap sequence runs before editors are let in; Step 2.18
   (blue/green) must not have the window (contract §7).
6. **Installations that bulk-loaded before this step have no `bootstrap_loaded_at`.** If such
   an installation never rebuilt its index after that load, the guard of the referrer check
   (step S1) cannot see that the index lacks the loaded records. Such an installation should
   rebuild its index once (`lae bootstrap export-nt`, then `build-index`) after upgrading.
7. **A Value Set term added while a delete of that record is committing is not serialized with
   it**: the Vocabulary Manager does not lock `records`. The term then names a deleted record
   until it is removed.
8. **References to another record's embedded nodes** (`<X>/node/…`) are not checked by
   validation, publish or delete: they are not record references and are not locked.

**Implementation notes** (no decision needed):

9. **The editor route is `/edit/{id}`, so "Unlink" opens `/edit/{id}?focus=<pointer>`** in a new
   tab; the contract's text says `/records/{id}/edit?focus=`, a route that does not exist (the
   editor has been at `/edit/:id` since Step 1.17). No route was added.
10. **The panel and the delete's 503 need QLever.** Without `LAE_QLEVER_URL` the backlinks panel
    answers 503 `LAE-REC-008` (`qlever_not_configured`) and no published record can be deleted;
    never-published records still can (they go through the discard path).
11. **The audit entry of a never-published record** (`record.delete`, `after = null`) is written
    in its own transaction right after the row is removed: the removal is the reaper's
    single-row transaction (`delete_unpublished_record`), which takes no audit callback. Until
    Step 2.17 adds `admin_audit_log` rows the entry is a log line either way.
12. **A test from Step 1.10 was changed**:
    `test_publishes_that_harvest_onto_each_others_label_rows_both_succeed` parked both publishes
    at the metatype harvest, each holding its own `entity_labels` row, and expected PostgreSQL to
    abort one (40P01) and the retry to win. With the record lock order of this step the two
    publishes (each cites the other's record) now queue at the `records` rows, so that cycle
    cannot form; the test now checks that they queue and that neither runs twice. The 40P01
    retry itself is unchanged and still covered by
    `test_a_publish_that_keeps_deadlocking_fails_and_writes_nothing` (and, for delete, by
    `test_a_deadlock_in_the_delete_is_retried`). The review added
    `test_a_publish_aborted_as_a_deadlock_by_postgresql_is_run_again_and_succeeds`, which keeps
    what the old test alone proved: a write transaction that wrote its whole bundle and was then
    aborted with a 40P01 raised by PostgreSQL is rolled back, run again, and makes one version.
13. **Review (PR #190): an index answer that is not a count refuses the delete.** The referrer
    check read a `COUNT` answer with no row, or with a value that is not an integer, as zero
    referrers. It now refuses with 503 `LAE-REC-008` (`qlever_unavailable`), as contract §3.2
    property 5 requires ("never `blocking = False` without having looked").

## Step 2.6

Contract `docs/contracts/2.6-merge-unmerge.md` (§4 known limits, §8 owner items), ADR-0045.

**Owner to confirm** (the contract's defaults are implemented):

1. **Drafts.** A merge discards drafts *without edits* of the records it writes (closing their
   rooms) and refuses (409 `LAE-MERGE-001`) while the source or the target has a draft *with*
   edits; a referrer's draft with edits is kept and can be published afterwards (its reference
   to the source becomes a reference to the target, `base_tolerated`). An unmerge never deletes
   a draft with edits: the target's refuses, a referrer's is left as it is (`edited_draft`).
2. **Same class only.** Source and target must have the same `type` (409 `LAE-MERGE-003`);
   LUX's Type ↔ Language/Material/Currency/MeasurementUnit merges are refused.
3. **A source listed in a Value Set cannot be merged** (409 `LAE-MERGE-005`) until it is
   replaced by the target in the Vocabulary Manager.
4. **At most 250 referrers per merge** (`LAE_MERGE_REFERRER_LIMIT`); larger merges are refused
   (409 `LAE-MERGE-004`), not split. *Answered 2026-12-01: default 250 (item 23); larger merges
   wait for a batched bulk-merge step (#196); an operator may raise the setting for a planned
   merge.*
5. **Unmerge restores only what nobody changed since the merge**: referrers edited, published,
   deleted or merged since stay pointing at the target and are listed in `left`; the target's
   own edits since the merge are undone only when the user confirms (`discard_target_edits`,
   after 409 `LAE-MERGE-014`) and stay in the history; merges into one target are undone last
   in, first out (409 `LAE-MERGE-012`).
6. **Deleting a merge target stays allowed**, which makes its merges impossible to undo (409
   `LAE-MERGE-013`).
7. **An unmerge restores references to records deleted while the source was merged** (and
   reports them in `dangling`) rather than refusing; that record's next publish shows
   `LAE-RULE-004`.

**Known limits** (not solved here):

8. **References to another record's embedded nodes** (`<A>/node/…`, contract 2.5 limit 8) are
   not rewritten; after a merge they name subjects the index no longer has.
9. **A list that cited both A and B cites B twice after the rewrite** (no deduplication, the
   rewrite is an id substitution); harmless in RDF, visible in the editor until someone removes
   one.
10. **Records bulk-loaded after a merge that cite A** keep the reference until their first
    publish (collect resolves it); `lae bootstrap rewrite-refs` does not know about merges.
11. **Deleting a merge target** is allowed (delete is unchanged) and makes its batches
    impossible to undo (`LAE-MERGE-013`).
12. **A referrer that was edited after the merge stays pointing at B after an unmerge**, even
    where the editor did not touch that reference; the result names it (`left`, `changed`).
13. **Typing into the drafts of the records a merge rewrites waits for the merge** (an append
    locks its record `FOR KEY SHARE`, which waits for the merge's `FOR UPDATE`). Measured at the
    limit on the development Mac (Postgres.app 18, `lae_i42`): 1000 `HumanMadeObject` records
    from the local LUX dump (`export_full_0.jsonl.gz`, median 8.7 kB of JSON, each given a
    reference to A, bulk-loaded, judged by the PostgreSQL part of the referrer check): plan
    0.26 s, merge write transaction **23.5 s** (every referrer bulk-loaded, so each is also
    back-filled: two expansions per referrer), unmerge 12.7 s. While it runs, typing into those
    1000 records' drafts and publishes citing them wait. Rendering happens inside the
    transaction; moving the referrer renders before the locks (re-checking the data under them)
    would shorten it, and is a possible follow-up if the limit is raised.

**Implementation notes** (no decision needed):

14. **HEAD on `/id/{uuid}`.** Contract §3.8 item 51 requires the merged 301 for `HEAD` too, and
    says `lae.api.public` needs no change; the route answered `HEAD` with 405. The GET handler
    is now also registered for `HEAD` (`include_in_schema=False`, same answers, no body sent by
    the server). No other change to the module.
15. **`list_referrers` and a listing that fills its `LIMIT`.** Contract §2.3 says `exceeded`
    when the union has more than `limit` records. URIs the index lists without an active row are
    dropped, so a listing that returned `limit + 1` URIs can map to `limit` records or fewer
    while more exist past the `LIMIT`. `exceeded` is therefore also set whenever the listing
    filled its `LIMIT`: the set cannot be known complete, and a refused merge is recoverable
    while a missed referrer is not.
16. **The merged document keeps the target's `_label` when no name gives one.** M3 copies
    `@context`, `id` and `type` from the target and M8 derives the root `_label` as a room does;
    `with_derived_label` leaves the document alone when it has no usable name, so without the
    target's `_label` such a merged record (several corpus `LinguisticObject`s) had none and
    failed `LAE-SCHEMA-required`. The target's `_label` is now part of the root before M8, which
    is what a room holding the target would show.
17. **The vendored LUX rules** (`lae.curation.merge_document`, header with the LUX commit) keep
    `merge_common`'s per-property structure, its name and statement matching by content, the
    narrower-timespan choice of `merge_activity` and the dimension identity of the per-class
    functions; the LUX-specific name typing (primary / alternate / sort) and LC type handling
    are left out, as the contract says. Embedded nodes are compared by content without their
    node IRIs (two records' node IRIs always differ), references by `id`.
18. **The revision list now carries `kind`** (`GET /api/records/{id}/revisions`, contract §3.8
    item 52); two Step 1.6 tests that compare a whole list entry gained `"kind": "publish"`.
19. **The draft diff resolves the draft as publish does** (aliases, then merged references) for
    every draft, not only for a draft whose base is tolerated: the diff then shows what publish
    would store (contract §2.5).
20. **`test_downgrade_base_then_lae_migrate`** (Step 0.5) now deletes merge and unmerge revisions
    before downgrading the shared test database: migration 0011 refuses to downgrade over them
    (contract §2.8), and merge tests that ran earlier on the same database leave some.

**Review notes** (independent review of PR #192; items 21 and 23 need the owner):

21. **A draft made by "revert to this revision" counts as a draft without edits, so a merge or
    an unmerge discards it. Owner to decide.** The contract (§3.2 item 8, §3.4 item 22) and the
    implementation read "no edits" as `crdt_drafts.last_update_id = 0`. Revert
    (`POST /api/records/{id}/revisions/{n}/revert`, Step 1.14) opens a draft whose *content* is
    the old revision and writes no update row, so `last_update_id` is 0 although the draft
    differs from the published record. Reproduced in review: with such a draft on the target the
    merge is not refused (no `LAE-MERGE-001`) and the draft is discarded; on a referrer it is
    discarded instead of kept; an unmerge does the same to the target's and to restored
    referrers'. The sockets get 4409 and the record ids are in `discarded_drafts`, but nothing
    tells the user that a revert in progress was dropped. The loss is one click to redo (revert
    again), not typed text. Options: (a) accept and say so in the workbench ("drafts without
    typed edits, including reverts in progress, are discarded"); (b) make such a draft count as
    edited, which needs a change in `lae.crdt` (for example a `from_content` flag on
    `crdt_drafts`, a migration) and a line in the merge's draft test; (c) have revert append one
    update. The reviewer recommends (b) before Phase 3 agents start merging; nothing was changed
    here because `lae.crdt` is outside this step's contract. *Answered 2026-12-01: (a), accept and
    warn. The workbench shows, under the referrer count, that drafts without typed edits are
    discarded, a revert not yet published included. (b) is kept as a note, not scheduled: #195.*
22. **A record published between a merge and its unmerge whose draft cited A cites B
    afterwards.** Collect resolved the reference when it was published (§3.6 item 40); the
    record is not in the manifest, so the unmerge does not restore it (it never had a published
    reference to A). Same family as known limit 12; the unmerge result cannot name these records.
23. **The referrer limit and what a long merge blocks. Owner to decide the default.** At the
    default limit of 1000 the write transaction was measured at 23.5 s (item 13). While it runs,
    besides typing and publishes that wait: (i) every internal call from `api` to `crdt-ws` that
    needs one of the locked rows (opening the editor on A, B or a referrer, discard, revert, the
    snapshot of a publish when the room is not in memory) waits on the row lock and fails at the
    10 s `RPC_TIMEOUT_SECONDS`, so those users see an error and must retry; (ii) every waiting
    append and publish holds a pooled connection, so about fifteen of them at once would starve
    the `crdt-ws` or `api` pool for unrelated records until the merge ends; (iii) a deadlock on
    an L3 row (`entity_labels`) repeats the whole transaction, up to three times. Nothing aborts
    the merge halfway: there is no statement, lock or idle-in-transaction timeout on the
    connections, and one transaction either commits or leaves nothing. The reviewer recommends a
    default of **250** (about 6 s in the measured worst case, below the 10 s RPC timeout), with
    the setting raised for a planned large merge in a quiet hour, or rendering the referrers
    before the locks (item 13) if 1000 should stay the default. *Answered 2026-12-01: default
    250 (`Settings.merge_referrer_limit`). Above it, the default path is a batched bulk-merge
    step to be implemented later (#196); raising the setting stays an operator override.*
24. **`test_histories_with_merges_replay`** (test 33) replays the events of a *model* of merge
    and unmerge (it shares `rewrite_referrer`, `merge_documents` and
    `resolve_merged_references` with the service, not the transactions). The service's own
    events are checked against the export by tests 1, 32, 34 and 35.
25. **Tests added by the review** (`tests/merge/test_merge_review.py`, one in
    `tests/curation/test_referrers.py`): each fails a mutant of the core that the contract's 38
    tests let through: the target counted as its own referrer when it cites the source; a
    referrer another merge rewrote judged "changed" at unmerge; the Value Set and the limit not
    re-read under the locks; a cited record merged elsewhere or created since not refused; the
    source's version and `merged_into` not checked at unmerge; the unmerge's lock-set closure;
    pristine drafts of restored referrers not discarded by an unmerge; the record's epoch not
    required with a tolerated base; the rewrite normalizing other labels; `exceeded` on a full
    index listing. Plus chains (Z → A → B), a merge undone and made again the other way, and a
    kept draft published after the unmerge.

## Issue #214

Contract `docs/contracts/1.10b-validate-publish-parity.md` (validate checks what publish checks;
publish requires the validated draft state). Each item has a default the contract follows; none
blocks the implementation.

1. **The draft state pins the drafts, not the facts about other records.** Between validate and
   publish a referenced record can be republished with another class, gain a metatype, or a
   Value Set can change. The drafts are the same, so the state matches, and a warning whose
   `(record, code, path)` is unchanged but whose `params` differ is accepted without having been
   shown. Deleted and merged targets are still caught under the locks (contract 2.5 §3.3,
   `LAE-PUB-007`). Closing it would mean comparing the warnings themselves: publish answers
   409 `LAE-PUB-004` when the warnings it finds differ, `params` included, from the ones the
   validate answer carried (a digest of them in the state). *Default: not now; the window is a
   change to another record within the seconds between opening the dialog and pressing Publish.*
2. **A busy room can need several confirmations.** Every edit by anyone between the check and the
   press of Publish now refuses the publish (`LAE-PUB-004`); the dialog checks again by itself
   and waits for a new press. Before, a publish without warnings went through with whatever the
   draft held at that moment, seen or not. *Default: no automatic publish after the re-check
   (contract 1.10 §6: no automatic retry); the publisher always confirms what was checked.*
3. **The diff in the Publish dialog is not tied to the checked state.** The dialog fetches
   `draft/validate` and `draft/diff` in parallel; each takes its own snapshot, so the list of
   changes can describe a state a moment older or newer than the one checked and published.
   `draft/diff` could return its `(draft_epoch, last_update_id)` and the dialog could fetch
   again until both agree. *Default: later, as a separate issue; the warnings and the published
   content are tied, which is what A8 asked for.*
4. **Batch and import publishing will validate twice.** Publish requires the state for every
   caller, including in-process ones. Step 2.8 (batch publish per row) and the Step 2.12 import
   commit (chunks of 200 through the publish service) must call `check_bundle` first and then
   publish, which validates again. *Default: required for every caller; those steps may propose
   a variant that reuses the checked bundle when they are specified.*

## Issue #215

Contract `docs/contracts/1.8b-refuse-unprojectable-updates.md` (`crdt-ws` projects a copy of the
draft before it persists an update and refuses one that would leave the draft unprojectable;
ADR-0047). Each item has a default the contract follows; none blocks the implementation.

1. **Large records: the room's ceiling roughly halves.** The check projects the whole draft on
   every update: 0.05 ms for the median corpus record, 8.6 ms for the largest LUX record (860
   nested nodes). Measured on a loaded development machine, one room on that record went from
   about 49 to 28 updates per second, and the check runs on the one event loop that serves every
   room. Three people typing fast produce about 30 per second; beyond the ceiling, updates wait
   and nothing is lost. A check of only what each update changed would cost about 0.01 ms and is
   equivalent in principle, but its correctness rests on `pycrdt` reporting every change as an
   event (contract §5.3). *Default: the full projection now; revisit with the throughput work of
   #179, or if the implementation misses the contract's threshold (it then stops for your
   decision).*
2. **A new limit: a draft may nest at most 64 levels.** Found while measuring: one small update
   can nest the draft so deep that its snapshot cannot be read by the api (above 198 levels) or
   projected at all (above 494). The deepest corpus record nests 13 levels. The limit applies to
   updates only; importing or creating a record deeper than that still works, after which every
   edit to its draft is refused. *Default: 64 for updates; no limit at hydration or import for
   now.*
3. **A refused client loses its unsent edits.** Its document already contains the refused update,
   and so does its browser storage, so the editor deletes that storage and reloads the draft as
   the server has it. Edits the server had not received, including offline edits sent in the
   same batch, are lost; the dialog says so. Only a faulty or hostile client sends such an update
   (or the victim in item 4). *Default: discard, no attempt to salvage.*
4. **(Moot since item 8: nothing is ever pending in a room.)** **A hostile editor can get a co-editor's harmless update refused.** An update can be built to
   wait for another client's next edit and break the draft only when that edit arrives. The
   server then refuses the co-editor's edit, which releases it; the co-editor reloads under a new
   client id, which defuses that trap. The log records it (`released_pending`). Blaming the right
   client would mean holding incomplete updates, unsaved, until they are complete.
   *Default: accept; the sender needs `edit_draft` and could damage the draft in other ways.*
5. **Drafts that are already unprojectable get no migration.** They are logged when their room
   loads, accept only an update that repairs them, and can be discarded as today. *Default: no
   migration and no automatic discard.*
6. **Two tabs on one draft in one browser share its storage.** If one is refused, deleting the
   storage waits until the other tab closes; the reload goes ahead after 3 s. Depending on the
   browser, the reloaded tab (or the other tab, which reads the shared storage now and then) may
   pick up the refused update and be refused too, until the storage is gone. *Default: accept;
   it needs a refusal and a second tab on the same draft, and each refusal only costs a reload.*
7. **The ceiling threshold depends on how busy the machine is** (found by the implementation).
   The contract's second threshold compares a room's updates per second with and without the
   check, measured in the same run. On the development machine as it was (load average 5 to 9,
   about 19 ms per write) the largest LUX record kept 51 to 59 % of today's rate in five runs,
   just above the 50 % threshold, and the check alone took 9 to 10 ms (threshold 12 ms). On an
   idle machine a write takes about 6 ms (#178) while the check stays about 9 ms, so the same
   record would keep only about 40 % of a much higher rate (roughly 65 against 170 updates per
   second): above three fast typists (about 30 per second), but under the 50 % line. Small
   records are unaffected either way (97 to 100 %). *Default: the threshold as measured passes
   and the full check ships; if you want a margin on an idle machine too, the cheaper check of
   contract §5.3 or the batching of #179 is the way, not a change to this check.*
8. **Decided 2026-12-03 (the default below adopted by the orchestrator; owner-questions B17.8):
   the room accepts only updates that integrate completely.** Contract 1.8b and ADR-0047 item 4
   amended (contract §3 items 6, 12, 13); the two tests below pass without `xfail`. Beyond the
   default: an incomplete sync step 2 closes with final `4422 incomplete-update` (a reconnect
   would resend it forever), and a draft stored before this change whose rows do not replay
   completely is frozen (read-only, never compacted) until published or discarded, because
   `pycrdt` cannot cut the parts that never integrated out of it. This also makes item 4 moot.

   *As found:* **Blocking (found by the review of PR #225): accepting incomplete updates defeats the check.**
   The contract rests on "a set of Yjs updates integrates to one state whatever the order"
   (§3 item 3). That does not hold for the server's library (`pycrdt` 0.14.13, yrs 0.28.0). yrs
   integrates a struct whose own client's earlier clocks are missing as soon as its origins and
   parent are present (Yjs in the browser keeps it pending), the state vector does not cover
   it, and what the document then shows depends on the order and grouping in which the updates
   were applied. The rebuilt shadow (`Doc.get_update()` plus `unintegrated`) and the compacted
   state (`merge_updates`) are other groupings of the same updates, so neither is guaranteed to
   be the live document. Two consequences, each with a test in `tests/crdt/test_rooms.py`
   (marked `xfail(strict=True)`; both updates are ones an ordinary Yjs client can encode, sent
   by a client that withholds its first edit):
   - `test_a_reload_after_compaction_shows_what_the_checks_approved`: two accepted updates
     (one sets `_order` on an existing entry out of order, one waits for the withheld edit);
     after a compaction and a reload the entry has no `_order` and the draft is `LAE-PROJ-005`.
     This is the state #215 exists to prevent.
   - `test_the_shadow_rebuilt_after_a_refusal_is_the_live_document`: three accepted updates
     leave a `"[bad"` key pending; after any refusal the rebuilt shadow shows it although the
     live document does not, and every later update from anybody is refused with 4422 (each
     refused editor loses unsent edits) until the draft is discarded.

   A differential fuzz of the real `Room` (mutated and reordered updates, compactions, reloads;
   500 updates per run) diverged in 299 of 300 runs as implemented, and in 0 of 500 runs when
   the room accepted only updates that integrate completely (`is_integrated(shadow, update)`
   after the apply). With nothing pending and nothing out of order the document is in the
   state every Yjs implementation agrees on, `Doc.get_update()` is the whole of it, and the
   shadow rebuild, compaction and reload are exact; `unintegrated` then only matters for old
   drafts. The honest case the contract accepts incomplete updates for (an edit sent before the
   sync step 2 that carries what it depends on, §0) does not need them: the step 2 contains
   that edit again, and with `BroadcastChannel` off a client only ever depends on its own
   earlier edits or on what the server sent it. *Default: PR #225 is not merged as it is. The
   contract and ADR-0047 item 4 are amended: an update that does not integrate completely is
   not persisted, applied or broadcast; on a socket it is dropped without closing while the
   client's sync step 2 is still outstanding and closes the socket with a reconnecting code
   afterwards (the client then sends a full step 2); the RPC answers 422. Contract tests 12
   and 13 and the fuzz fixture's 37 pending "accept" cases change with it. Alternatives: keep
   accepting incomplete updates but never compact or rebuild from another grouping (replay the
   exact sequence; rows then grow without bound while anything is pending), or a `pycrdt`
   upgrade if a later yrs keeps out-of-order structs pending (not checked).*
9. **Blocking (found by the second review of PR #225): a rebuild from `Doc.get_update()` is not
   the live document for every update that integrates completely.** Item 8 closed the case of
   incomplete updates. The room still treats `Doc.get_update()` applied to a new `Doc` as the
   same document in three places: the shadow rebuilt after a refusal, the compacted state, and
   so every reload. That holds for what a browser encodes. It does not hold for bytes a client
   with `edit_draft` can craft, and `is_integrated` does not tell them apart (it compares
   clocks, not the order or the place in which yrs integrated the items):
   - **An item with origins no editor produces.** One update holding one item whose left and
     right origin are both the item that currently holds an entry's `_order` (after that
     `_order` was set twice, which two ordinary moves do) integrates completely and projects.
     Rebuilt from `get_update()`, the entry has no `_order`: `LAE-PROJ-005`. In some variants
     the crafted item is not even visible in the live document.
   - **An update that lists one client twice, the later clocks first.** yrs appends the second
     section to the first (`Update::decode`) and integrates in that order, with a placeholder
     for the gap that the second section then fills; `get_update()` encodes clock order, and
     the rebuild resolves the two items the other way round.

   Three tests in `tests/crdt/test_crafted_updates.py` (`xfail(strict=True)`): after a
   compaction and a reload the draft is `LAE-PROJ-005`; after any refusal the room refuses
   every later edit from anybody (4422, each editor loses unsent changes) although the live
   document is fine; a root key present in the approved snapshot is gone after the reload.
   These are the two failures of item 8 again, now needing one crafted update instead of a
   withheld one. Measured outside the room (throwaway scripts, 1,500 seeded runs of up to 60
   crafted updates each, every one integrating completely): a rebuild from `get_update()`
   differed from the live document in 1,239 runs; replaying the same updates in the same order
   into a new `Doc` differed in 0, byte for byte. Requiring one section per client would close
   the second case only. The differential fuzz of test 33 does not find either case: its byte
   mutations almost never produce a well-formed item with chosen origins.

   **Owner decision, 2026-12-03:** merge PR #225 as it is; the gap stays open, tracked by the
   three strict-xfail tests, and is fixed in #226 (the one-lineage design below).

   **Owner decision, 2026-12-23:** fix it as proposed below (#226; contract
   `docs/contracts/1.8c-one-lineage.md`, ADR-0070), Fable review after the implementation.

   *Default (proposed before the decision): PR #225 is not merged as it is. The contract is amended to **one lineage**: the
   room's document, its shadow and every reload are built by the same calls in the same order
   (`crdt_drafts.state`, then the epoch's rows by id), and nothing is ever rebuilt from
   `get_update()` while it is in use. Concretely: (a) the shadow is rebuilt by replaying the
   bytes the document was built from (the room keeps the loaded state and the rows since in
   memory); (b) a new draft's document is built from the stored state, not kept from
   `hydrate`; (c) compaction no longer happens under a live room every 200 updates. It happens
   when the room leaves memory or is loaded, and only after the room has checked that a `Doc`
   built from the compacted state projects exactly what the replayed one does; otherwise the
   rows are kept and the draft is logged. A room that has collected a large number of rows
   (a bound to choose, for example 5,000) retires with `1012` so that its clients reconnect to
   the compacted one. Item 8's rule stays (it keeps the server's document one a browser agrees
   with). Cost per update: none. Alternatives: check at every update that the rebuild projects
   the same (roughly doubles the cost of the check, which measured 55 to 57 % against the
   contract's 50 % threshold on the largest record, and still leaves the shadow and the live document on different
   histories); or accept the risk (the sender needs `edit_draft`, the remedy is discarding
   the draft), which is the situation #215 was opened to end.*

   Smaller points from the same review, none blocking: the module docstring of
   `lae.crdt.protocol` still describes the first version (compaction keeping pending updates);
   the four choices the implementer flagged (final 4422 for an incomplete step 2, the frozen
   draft, `4100`, silent drops for a client that never sends a step 2) are sound as built, and
   real y-websocket reconnects without looping.

## Step 2.7

Faceted search (`GET /api/search`, `lae/search/facets.py`), the `/search` workbench and the
command palette. None blocks the step.

1. **Words find only what the index was built with.** QLever's text index is built from the
   literals at index time and does not see records published since (Spike S1), so a new record
   is found by its words only after the next rebuild (Step 2.18). Autocomplete has the overlay;
   search has none. *Default: accept until Step 2.18.*
2. **Facets are multi-select.** Each facet is counted with every filter except its own, so the
   other values of a ticked facet keep their counts and can be added (OR within a facet, AND
   across facets). *Default: as built.*
3. **The draft/QA status facet counts and filters the page only**, after the QLever page, as the
   guide says; a filtered page can be short. *Default: as built.*
4. **Anonymous `GET /api/search` is allowed and cached for 60 s** (LRU of 500, per process); the
   `/search` page itself needs sign-in, and the status facet needs a signed-in caller
   (`LAE-AUTH-002` otherwise). Signed-in requests are never cached. *Default: as built.*
5. **Disabled entries until later steps.** "Open in Grid" waits for Step 2.8; the palette's Inbox
   (Step 2.9) and Admin (Phase 4) actions are shown as not available yet. *Default: as built.*
6. **The palette's "New record" creates an empty record of the chosen class** and opens it in the
   editor, as `POST /api/records` does elsewhere. *Default: as built.*
7. **`/` redirects to `/search`**, which replaces the old home page; autocomplete results now
   carry `record_id` (local active records) so the palette can open them. *Default: as built.*

## Issue #216

Publishers are named in the revision list (owner decision A9). `GET /api/users/names?ids=…`
(any signed-in user) maps user ids to display names; the History page names everyone but the
caller. Choices made, each for the owner to overturn if wanted; none blocks anything.

1. **Path and shape.** `GET /api/users/names?ids=<uuid>&ids=<uuid>` answers a flat
   `{"<id>": "<display name>" | null}`, every distinct id asked for once, in the order asked.
   The route is a sub-path so that `GET /api/users` and `GET /api/users/{id}` stay free for the
   Phase 4 user directory (#87), which can take over the module without moving the route or
   changing its answer. The answer has no room for other attributes on purpose: only the
   display name is given out.
2. **Bound: 100 distinct ids per request** (a URL of about 4 KB; repeats count once). More is
   refused with 422 `LAE-USER-001` (params `max`, `count`) and nothing is looked up; the browser
   splits a longer list into several requests. A History page needs one request (or none when
   the caller published every version).
3. **"You" stays** for the caller's own versions: it reads faster in a list and the caller knows
   their own name. "Bulk import" stays for a version without a publisher, and "Another user"
   remains while names load, if the lookup fails, or for a user that no longer exists.
4. **A deactivated user keeps their name**; only an id with no `users` row is `null`. People
   who published a version stay named after they leave.
5. **Nowhere else needed it.** Presence already shows display names (`crdt-ws`), the drafts list
   names its contributors on the server, and neither the merge workbench nor "Undo merge" shows
   who merged (`executed_by` / `reverted_by` are returned but not displayed).

## Issue #212

A path with a single Value Set binding claims every value on it (owner decision A4 = B;
ADR-0048). Choices made, each for the owner to overturn if wanted:

1. **What "a path" and "a single binding" are** (no decision needed). A path is a binding's
   `(entity_class, property_path)`, so the same path on two record classes is two paths. It has
   a single binding when exactly one Value Set is bound for the class on it or on a path that
   overlaps it: the same keys, segment by segment, with class filters equal or absent on one
   side (`made_of` and `made_of[Material]` overlap; `made_of[Material]` and `made_of[Type]` do
   not). The same set bound on two overlapping paths counts once. On such a path the set claims
   every value whatever its mode or metatypes. In the seed registry this changes only
   `HumanMadeObject` `made_of`; every other single-binding path is enumerated and was claimed
   already.
2. **More warnings on `made_of` until the membership is refreshed.** Until `refresh_membership`
   has run with QLever, every Material that is not one of `vocab:material`'s 22 pinned terms
   (the Mona Lisa's poplar, for instance) gets an `LAE-VOCAB-002` warning, which a publish asks
   to accept. Intended by the decision; no decision needed.
3. **Excluded concepts on shared paths (not changed here; please confirm).** On a path with
   several bindings, a concept in a rule set's `exclusions` that carries the set's metatype is
   claimed by validation (it is not a member, so it is flagged), but the editor's metatype step
   never routes an exclusion (ADR-0041), so it shows under Other Classifications. Either
   validation should not claim an excluded concept, or the card should show it. On a
   single-binding path the two agree: the card shows it and validation flags it.

## Issue #213

Value Sets for the classifications that were concept searches (owner decision A5, 2026-12-02;
#175 item 3). Seven sets were added to `profiles/vocab/` and three existing sets got new
bindings; `lae vocab import` loads them with the rest (19 sets, 47 bindings, 40 generated
shapes).

**What is common to the new sets.** The terms are AAT ids as the linked.art vocabulary pages
give them (`docs/model/vocab/` required, recommended and optional; the provenance, exhibition
and collection pages for a few), checked against use in `tests/corpus/` and a sample of the LUX
dump (every 300th line of three of the 24 files). Each set is `enumerated`, `extensible`, has no
metatype and no default term. Enumerated rather than rule sets: AAT has no metatype for these
kinds of type, and a rule "every concept of class `Type`" would accept everything. The cost is
that a type outside the list can no longer be searched in the editor; it is added through the
raw JSON-LD inspector or by a Vocabulary Admin adding the term to the set.

**How each path claims (ADR-0048).** A path whose only binding is one of these sets claims every
value: any value not in the set gets an `LAE-VOCAB-002` warning. That is kept only where real
data puts nothing but that kind of type on the path. Where real data or the linked.art model
also puts other classifications on the path, the set that holds them is bound there too, so
ordinary data is not warned about:

| Path | Bindings | Claim |
| :-- | :-- | :-- |
| digital object `classified_as` (image and web page paths, 5 classes) | `vocab:digital_types` | single: every value |
| Place `classified_as` | `vocab:place_types` | single: every value |
| Type `classified_as` | `vocab:concept_types` | single: every value |
| Set `classified_as` | `vocab:set_types`, `vocab:item_flags`, `vocab:activity_types` | all enumerated: every value |
| Group `classified_as` | `vocab:group_types`, `vocab:nationality` | by metatype |
| Activity `classified_as`; `used_for[Activity]`, `carried_out[Activity]`, `participated_in[Activity]` `.classified_as` | `vocab:activity_types`, `vocab:occupation` | by metatype |

On a path claimed by metatype, as on Person `classified_as`, a value with the rule set's
metatype (a nationality, an occupation) that is not one of its members is flagged by that rule
set, and **an off-list group or activity type is not flagged**: an enumerated set without a
metatype claims only what it lists, and the value is shown under Other Classifications
(ADR-0048 item 4). Flagging those too would need a change to the claim rule (for example:
on a shared path, an enumerated set claims every value no other binding claims); that is an
owner decision, not made here.

**Editor.** Place, Group and Type `classified_as` are now `classification` slots (chips plus a
term list: every set has more than six terms); Group's also shows a Nationality card. The
digital object's type was already a select when a binding existed (`TermSelect`); the slots now
also name `vocab:digital_types`. New: the `event` widget gives a node's `classified_as` the
classification cards when its slot has a `value_set` or `<slot path>.classified_as` is bound
(`ClassificationCards` with a `bindingPath`; `profiles/README.md`, register C11): an activity
shows an Activity types card and an Occupation card; otherwise it is a concept search, as
before. In the Grid (Step 2.8), the Group profile's `group_type` column shows, like Person's
`occupation` and the object's `type_of_work`, every value of its path (a group's nationality
too), and its fill-down adds or replaces at `classified_as`.

**LUX data.** LUX records use LUX's own concept URIs (its "Web Page", "Digital Image",
"Location", "Professional Activities"), not the AAT ids, so a LUX record gets a warning on the
single-binding paths, as it already does on the statement and name type paths. No decision
needed.

### 1. `vocab:digital_types`: Digital object types (2 terms)

Source: linked.art recommended Digital Types. They are the only two types on these paths in the
corpus and in the LUX sample (YCBA, YUAG and LUX). Bindings: `representation[VisualItem].
digitally_shown_by[DigitalObject].classified_as` and `subject_of[LinguisticObject].
digitally_carried_by[DigitalObject].classified_as` on HumanMadeObject, Person, Group, Place and
Type (10 bindings, each single). The set does not say which slot a term belongs to: a Web Page
on an image is not flagged.

| Term | AAT |
| :-- | :-- |
| Digital Image | 300215302 |
| Web Page | 300264578 |

Default: these two.

### 2. `vocab:place_types`: Place types (15 terms)

Source: linked.art recommended (8) and optional (6) Place Types, plus Auction House (Premises),
300005234, from the provenance model. Binding: Place `classified_as` (single: the corpus and the
LUX sample have only place types there).

| Term | AAT | | Term | AAT |
| :-- | :-- | :-- | :-- | :-- |
| Continent | 300128176 | | Museum (as Place) | 300005768 |
| Country | 300128207 | | Gallery | 300240057 |
| State | 300000776 | | Storage Place | 300150151 |
| Province | 300000774 | | Auction House (Premises) | 300005234 |
| County | 300000771 | | Ocean | 300008687 |
| Township | 300000792 | | Sea | 300008694 |
| City | 300008389 | | Bay | 300132316 |
| City Block | 300008077 | | | |

Default: as listed. LUX also uses capitals, islands and neighborhoods; say if they should be
added.

### 3. `vocab:group_types`: Group types (13 terms)

Source: linked.art recommended (5) and optional (7) Group Types, plus Auction House
(Organization), 300417515, from the provenance model. Bindings: Group `classified_as`, shared
with `vocab:nationality`.

| Term | AAT | | Term | AAT |
| :-- | :-- | :-- | :-- | :-- |
| Organization | 300025948 | | Circle (of) | 300404283 |
| Company | 300160084 | | Followers (of) | 300404282 |
| Department | 300263534 | | Pupils (of) | 300404279 |
| Museum | 300312281 | | School (of) | 300404284 |
| Auction House (Organization) | 300417515 | | Studio (of) | 300404275 |
| Family | 300055474 | | Workshop (of) | 300404274 |
| Atelier (of) | 300404277 | | | |

Default: as listed. **(a) Fixed:** the linked.art Group example and the YCBA and LUX groups put
a nationality or culture on a Group's `classified_as` ("British", "French"). `vocab:nationality`
is now bound there too, so a nationality is fine (or, if it carries the Nationality metatype
but is not a member, flagged by `vocab:nationality` as on Person) and is shown on a Nationality
card. Consequence: an off-list group type (the linked.art example's "Society", LUX's
"repositories") is no longer flagged.

### 4. `vocab:concept_types`: Type classifications (7 terms)

**What "Type classifications" means here:** the `classified_as` of a concept record (a `Type`
record), which in Linked Art is its metatype, the kind of type it is ("types of types",
linked.art `model/base`). These are the metatypes the rule sets select on, so a concept made in
the editor and typed here joins `vocab:type_of_work`, `vocab:occupation` and so on once its
membership is refreshed. Source: linked.art required Classification Types, plus Gender
(300055147), which the actor model requires. Color (300080438) is left out: it classifies a
Dimension, not a concept. Binding: Type `classified_as` (single; the Type profile's
"Classified As").

| Term | AAT |
| :-- | :-- |
| Type of Work | 300435443 |
| Style | 300015646 |
| Shape | 300056273 |
| Statement | 300418049 |
| Occupation | 300263369 |
| Nationality | 300379842 |
| Gender | 300055147 |

Default: as listed. **Gap:** the only AAT-typed concept record in the corpus (`painting`) carries
Type of Work, which the set covers. The LUX concepts carry LUX's own concepts instead: Genre,
Form, Metatype (LUX classifies its metatype concepts as "Metatype"), Texture and taxonomic ranks
(Species, Genus, Family, Subfamily, Subspecies). They are LUX-local URIs, flagged like every
LUX value on a single-binding path; no AAT term in the set is missing for them. Say if genre or
form should be added (their AAT ids would have to be chosen). Material, Language,
MeasurementUnit and Currency records have no profile and no binding.

### 5. `vocab:activity_types`: Event, activity and period types (13 terms)

Source: linked.art required Activity Types (5), the provenance model (Auction, Auction of Lot,
Gift, Commissioning), the exhibition model (Exhibition at Several Venues), and the activities
the corpus types embedded nodes with (Editing and Curating in the YUAG records, Conservation in
the linked.art conservation example). Bindings: Activity `classified_as` (no profile yet),
HumanMadeObject `used_for[Activity].classified_as`, `carried_out[Activity].classified_as` and
`participated_in[Activity].classified_as` on Person and Group, each shared with
`vocab:occupation`; and Set `classified_as` (below). The profile's activity slots name the set,
and the event widget shows it as chips plus a term list.

| Term | AAT | | Term | AAT |
| :-- | :-- | :-- | :-- | :-- |
| Professional Activity | 300393177 | | Provenance Activity | 300055863 |
| Exhibition | 300054766 | | Auction | 300054751 |
| Exhibition at Several Venues | 300054773 | | Auction of Lot | 300420001 |
| Publishing | 300054686 | | Gift | 300417637 |
| Editing | 300054700 | | Commissioning | 300393199 |
| Curating | 300054277 | | Promise | 300435599 |
| Conservation | 300404519 | | | |

Default: as listed.

- **(b) Fixed:** the linked.art actor model types a professional activity with Professional
  Activity *and* the occupation (Rembrandt's Painter). `vocab:occupation` is now bound on
  Activity `classified_as` and on every activity path, so an occupation there is fine (or, with
  the Occupation metatype but not a member, flagged by `vocab:occupation` as on Person). The
  editor shows an Occupation card in each activity. Consequence: an off-list activity type (LUX's
  "Environmental Monitoring") is no longer flagged.
- **(c) Events and periods have no set.** Linked Art lists no event or period types, and the
  data has none to go on (LUX types every Period with its own "Period" concept). A binding to
  `vocab:activity_types` would flag every value, so Event and Period `classified_as` are not
  bound. Default: none until there is a list.
- **(d) Other event nodes keep a concept search:** acquisitions, encounters, modifications, part
  removals, destructions, attribute assignments and a concept's creation. Their types are
  different lists (conservation treatments, kinds of destruction, ...). Default: none. The
  object's `used_for` help text gives a ceremony and a performance as examples; neither is in
  the list, so say if they should be.

### 6. `vocab:set_types`: Set types (6 terms)

Not named in the issue; added because linked.art recommends a list. Source: linked.art
recommended Set Types, Exhibition Collection (300378926, exhibition model) and Auction Lot
(300411307, provenance model). Bindings: Set `classified_as`, with `vocab:item_flags` and
`vocab:activity_types`. Set has no UI profile yet (#197), so for now this only checks imported
or API-written Sets.

| Term | AAT |
| :-- | :-- |
| Collection | 300025976 |
| Archive | 300375748 |
| Archival Grouping | 300404022 |
| Archival Sub-Grouping | 300404023 |
| Exhibition Collection | 300378926 |
| Auction Lot | 300411307 |

Default: as listed. **(e) Fixed:** LUX flags Sets as Collection Item (300404024), a linked.art
required item flag that may classify anything, and the YCBA and YUAG exhibition sets are
classified Exhibition (300054766, an activity type). Collection Item is in the new
`vocab:item_flags` (below), and `vocab:activity_types` is bound to Set `classified_as` too. All
three sets on the path are enumerated, so every value is still checked: a value in none of them
is flagged (YUAG's `http://vocab.getty.edu/page/aat/300054766`, the AAT web page rather than the
concept, is one).

### 7. `vocab:item_flags`: Item flags (2 terms)

Source: linked.art required Object/Item Flags, which may classify any entity. Binding: Set
`classified_as` (see 6). Not bound on objects, where they already sit in the shared
`classified_as` without a warning.

| Term | AAT |
| :-- | :-- |
| Collection Item | 300404024 |
| Artwork | 300133025 |

Default: as listed.

## Step 2.8

Grid view, batch find-and-replace, fill-down, batch publish, Replace Across Records (migration
`0012`, `lae/batch/`, `/api/batches`, `frontend/src/grid/`; ADR-0049). None blocks the step.

1. **No contract.** Conventions §10 asks for a contract before a step rewrites other records. The
   orchestrator had this step implemented on the publish and merge machinery instead (ADR-0049
   lists what is reused); the reviewer may turn ADR-0049 into a contract. *Default: as built.*
2. **A row that would gain a warning is refused** (`LAE-BATCH-009`), not written with the warning
   accepted on the committer's behalf; warnings the record already had are accepted again.
   *Default: refuse; make the change in the editor.*
3. **A draft without edits is discarded** when the batch writes its record (merge's referrer
   rule); a draft with edits refuses the row (`LAE-BATCH-006`), listed at staging and in the
   commit report. *Default: as built.*
4. **Revert restores only records nobody changed since the commit** (unmerge's rule; a later
   merge's rewrite does not count as a change). Others are left and reported (`LAE-BATCH-006`,
   `-007`, `-008`, or the validation code when the restored data no longer validates). There is
   no "force" revert. *Default: as built.*
5. **Commit writes a record only at the version it was staged against** (`version_before`); a
   record published again in between is refused (`LAE-BATCH-007`), and staging again picks it
   up. *Default: as built.*
6. **The search selector sees only what QLever has indexed** (like search itself, Step 2.7 item
   1); the `facet.status` filter is not part of it, and "Open in Grid" drops it. The Set selector
   and the `uses` selector also see the records not yet synced (ADR-0044's referrer check).
   *Default: accept.*
7. **Revision kind stays `publish`** with the summary `batch:<id>` / `batch_revert:<id>`, and every
   outbox event carries `edit_batch_id`; no new revision kinds. *Default: as built.*
8. **Additions to the guide:** `edit_batches` also has `committed_by`, `reverted_by`,
   `commit_report` and `revert_report` (a commit that stops half way resumes from its report);
   `POST /api/batches/fill-down` and `POST /api/batches/selection` (the Grid's rows) are extra
   endpoints; the selector also takes `ids` and `uses`; at most `LAE_BATCH_RECORD_LIMIT` (10,000)
   records per batch. *Default: as built.*
9. **Fill-down** stages a batch for the selected rows of the page (it never edits drafts), adds
   the copied reference where a row's column lacks it, and replaces what the rows showed only
   when "Replace the values the rows have" is ticked. Only top-level reference columns
   (`classification`, `entity_ref`) fill down. *Default: as built.*
10. **Batch publish** checks each selected row's draft and publishes it in turn; rows with errors
    are not published, rows with only warnings only when "Publish drafts that have only warnings"
    is ticked, rows without changes are skipped. *Default: as built.*
11. **Grid columns** are the profile's `grid_columns` (every non-advanced slot when absent) for the
    class most rows on the page have; `slotsFor` lives in `editor/profileSlots.ts`, not in
    `ProfileRenderer.tsx` (the guide says it already exists there; it did not). `/grid?ids=` was
    added next to `?set=` and `?search=`, for links and for the e2e stack, which has no QLever.
    *Default: as built.*
12. **Replace Across Records needs `publish`** (it writes published versions), besides
    `manage_vocabularies`; the replacement is another term of the Value Set or any URI.
    *Default: as built.*

### Review of Step 2.8 (PR #233)

The review stood in for the contract (item 1). It tried the batch against a draft edited, a
version published, a record deleted and a target deleted or merged between the batch's check
and its locks, two commits and two reverts at once, a revert during a commit, interrupted
commits and reverts, and reverts after a later batch, merge or delete
(`backend/tests/batch/test_batch_races.py`); the write path held. One defect was fixed: a row
refused with `LAE-PUB-003` carried its diagnostics under `diagnostics`, not under `records` as
publish does and as the review dialog reads them, so the dialog never showed why a row was
refused. ADR-0049 was not turned into a contract. None of the following blocks the step.

13. **A revert ends the batch whatever it restored.** A batch whose revert restored nothing
    (every record changed since, or has a draft with edits) is `reverted` all the same, and a
    record left by a revert cannot be reverted later: there is no second revert. The same holds
    for a commit whose every row was refused. *Default: as built (item 4); restore such a
    record from its revision list.*
14. **A committed batch can be reverted only from the dialog that committed it**, or through the
    API: nothing lists batches. *Default: a list of batches with Revert as a separate issue.*
15. **Find-and-replace repoints references between records with `publish` alone.** Replacing
    one record's URI by another's, anywhere, in up to 10,000 records is what a merge's referrer
    rewrite does, which needs `merge`; and the server lets `kind = vocab_migrate` be staged
    without `manage_vocabularies` (only the Vocabulary Manager's page asks for it). Every row
    is still validated as a publish. *Default: as built; `publish` is the permission to change
    any record.*
16. **A replaced reference keeps the other keys of the reference it replaces**, among them an
    inline `classified_as` (its metatypes). Publish harvests those onto the new URI
    (ADR-0032), so replacing a term by a URI of another kind states the old term's metatypes
    for it. *Default: as built; the replacement takes the old term's place. Replace Across
    Records could later refuse a replacement outside the Value Set.*
17. **Commit and revert are one request each.** With 10,000 records, each validated, the request
    can outlast a proxy's timeout; the batch then stays `staged` with part of it written,
    committing again resumes it, and until it is finished it cannot be reverted. *Default: as
    built; a background job with progress later.*
18. **A Set or a search with more than 10,000 records cannot be opened in the Grid** (409
    `LAE-BATCH-003`): the Grid's rows come from the batch selector, with the batch's limit.
    *Default: accept; narrow the selection.*

## Step 2.9

Comments, watchlists, notifications and the Review Inbox (migration `0013`; contract
`docs/contracts/2.9-collab-hooks.md`, ADR-0050). None blocks the step; each default is what the
contract specifies.

1. **Batches notify once per batch** (`batch_committed` / `batch_reverted`, to watchers of any
   written record and of the selector's Set), not once per record, and batch versions produce no
   `record_published`. *Default: as the contract says.*
2. **Merge and unmerge notify the watchers of the source and the target only**; the watchers of
   referrers whose references were rewritten are not told. *Default: as the contract says.*
3. **A comment notifies only the users it mentions**, not the record's watchers or the thread's
   earlier participants; nobody is watched automatically (on edit, comment or publish).
   *Default: as the contract says.*
4. **Agents get no notifications in Phase 2**; an `@agent` mention is stored and not notified
   (Phase 3 turns it into a chat turn). *Default: as the contract says.*
5. **`draft_started` is best effort**: emitted after the update commits, at most once per draft
   epoch, lost if `crdt-ws` stops in between. Every other notification commits with its write.
   *Default: accept.*
6. **"Refreshed on each room save" is read as "made stale by each save"**: a scheduler job
   re-checks quiet drafts (30 s quiet, every 60 s, 200 per run, oldest first) with publish's
   `check_bundle`; until then the inbox shows the draft as unchecked, never with an older
   result. *Default: as the contract says.*
7. **The inbox filters (`contributor`, `validation`, `expires_within`) are Editor-only**: a
   Collaborator who sends one gets 403. The `validation` field of each entry is shown to anyone
   who may list the draft. `contributor` takes `human`, `agent` (spec §4, "human vs. AI agent")
   or a user id. *Default: as the contract says.*
8. **Set watches** cover the Set record itself and records whose data names the Set in
   `member_of` (publish, delete); **Value Set watches** are stored but no Step 2.9 event reaches
   them; discards (by a person or the reaper) notify nobody. *Default: as the contract says;
   vocabulary events with the Vocabulary Manager's next change.*
9. **Mention picker.** The comment box needs to find users by name; `/api/users/*` is kept free
   for the Phase 4 directory (decision E14). *Default: `GET /api/mentions/users?q=` returning
   `{id, display_name}` of active human users holding `edit_draft`, at most 20.*
10. **Notifications are kept indefinitely** in this step. *Default: a pruning job later.*

Found while implementing (PR for issue #45):

11. **Which form entries can carry a comment.** The guide says `ProfileRenderer` "already renders"
    `data-anchor-iri`; it did not. This step renders it on the record's form (the record URI) and
    on each Dimension entry (its node IRI), with a "Comment on …" button on the entry; the API
    accepts any node IRI of the record. *Default: Dimensions and the record now; other entry
    widgets gain the attribute and the button as they are touched (each is a one-line change).*
12. **A Set watch also hears of the Set record itself** for every event about that record
    (`draft_started` included), as item 8 reads; contract §3.2 item 11 names only the record
    watchers for `draft_started`. *Default: both (a Set watch is a watch of the Set record).*
13. **The Watch toggle needs to know whether the record is watched**, which the contract's
    endpoints do not say: `GET /api/watch?kind=&id=` (the caller's own watches, optionally of one
    target) was added. *Default: keep it.*

Found in review (PR #241):

14. **`draft_expiring` is sent once per draft epoch** (`ux_notifications_draft_once`, as the
    contract says). Extend TTL and further edits keep the epoch, so a draft that was warned
    about, then extended or edited, expires the next time without a second warning. *Default:
    accept for now; later key the uniqueness of `draft_expiring` on `expires_at`'s date too.*
15. **A draft whose check keeps failing** (an error of `check_bundle` other than `blocked`) is
    retried by `refresh_draft_validations` every run, first in line (oldest activity first). The
    cost is bounded by the batch (200 per run), but 200 such drafts would hold back the others.
    None is known to exist. *Default: accept; add a back-off if `failed` ever stays above zero
    in the job's result.*
16. **First-edit tasks in `crdt-ws` are not capped in number.** There is one short task (one
    statement) per draft epoch, drained on stop, so a cap seems unnecessary. *Default: no cap.*

## Issue #236

The production / creation widget (pattern ranking Wave 1 item 1; ADR-0051). Every contributor
is a `part` with a role; the old `produced_by.carried_out_by` shape is read and moved into parts
at the first edit of the contributors, in one undo step.

**The roles Value Set, `vocab:production_roles`** (22 AAT terms, enumerated, advisory). Sources:
the linked.art docs and their recommended occupations (Artist, Author, Publisher, Printer,
Composer, Architect), the linked.art examples in `tests/corpus/linkedart` (Director, Producer),
the YUAG and YUL records in `tests/corpus/institutional` (Artist, Creator/Maker, Contributor),
and the AAT equivalents of the role concepts LUX uses, from every 300th line of all 24 files of
the LUX dump (146,740 records; 75,812 roles on the creation parts of LinguisticObjects, 1,067 on
the production parts of objects, 493 on the creation parts of VisualItems). The terms: Artist, Maker, Manufacturer,
Designer, Printmaker, Printer, Publisher, Etcher, Lithographer, Illustrator, Photographer,
Architect, Author, Editor, Translator, Contributor, Composer, Director, Producer, After,
Attributed to, Circle of.

1. **Review the term list.** Left out: roles seen only in library and film data (performer,
   actor, conductor, narrator, …), Engraver (no AAT id could be confirmed offline; YCBA's
   "Engraved by" is a concept of its own), and the other AAT attribution qualifiers (workshop of
   300404274, studio of, follower of, school of, style of, possibly 300435722), which LUX lists
   as concepts but the sample never uses as roles. *Default: as built; a Vocabulary Admin can add
   terms.*
2. **Advisory, not extensible.** The set is the only binding on the part's `classified_as`, so it
   claims every role (ADR-0048); advisory makes an off-list role `info`, never a warning. YCBA's
   own role concepts (Print made by, after, Published by) and every LUX role concept are off the
   list (B21.3: should a concept whose `equivalent` is in the set count as in it?). The whole
   golden corpus gets no warning from the set (`test_issue_236_the_corpus_gets_no_warning_from_the_roles`).
   *Default: advisory.*
3. **"Workshop of" and "possibly".** The linked.art Production docs model "workshop of" as the
   workshop's Group carrying out the production (the help text says so) and "possibly" only
   through an AttributeAssignment, which is Wave 3 (item 10). The widget has no qualifier field
   besides "After" (`influenced_by` on the part). *Default: as built.*
4. **"After" is a field and a role.** YCBA and LUX record an "after" attribution as a part with
   the role "after" and the artist under `influenced_by`; the docs put `influenced_by` on the
   production. The widget offers the After field on each contributor and the After role in the
   set, but does not set one from the other. *Default: as built.*
5. **Date and place stay their own slots** (Production Date, Production Place), so the Grid keeps
   its date column; Type gets Creation Date and Creation Place slots next to its Creation.
   *Default: as built.*
6. **Creator Description** (aat:300435446, YUAG's type for the statement on a part) was added to
   `vocab:statement_types`; a new attribution statement on a contributor takes it, a new
   statement on the production takes Production Statement. *Default: as built.*
7. **The Grid's Makers column** shows one line per contributor, "Rembrandt (artist)": a role's
   label is the first Value Set term with its URI, so Artist shows as vocab:occupation's
   lower-case "artist". *Default: accept.*

## Issues #239/#240

The identifier with its assigner and the dimension with the part measured (pattern ranking Wave 1
items 2 and 3; ADR-0052). Both are written on an `AttributeAssignment` the node is
`assigned_by`: `carried_out_by` for the assigner, `classified_as` for the part measured.

**Evidence: every 300th line of all 24 files of the LUX dump** (146,716 records). Identifiers:
131,350 have one assignment, none has two; 123,278 assignments hold one assigning Group (Yale
University Library, OCLC, Library of Congress, YUAG, YCBA, …) and nothing else, 8,072 hold only
`motivated_by` (a collection Set). Dimensions of HumanMadeObjects: 1,723 of 40,371 have one
assignment (none has two), each with one `classified_as` and nothing else; 68% of the art
objects (YUAG and YCBA, n = 958) have a part measured, 88% a Dimensions statement. The part
concepts are LUX's own, with no `equivalent`: coin/medal 642, overall 280, sheet 240,
numismatics 163, image 148, object 131, platemark 26, framed 19, support 14, other 14,
with/without mounting 10 each, base 9, unframed 4, matted 4, sight size 4, with rollers 3,
picture surface 2. Run through the seed rules, the sample gets 1,723 `LAE-VOCAB-002` findings
from the new set, every one `info`, and no new warning.

1. **The part measured is `classified_as`, not `technique`.** The linked.art Physical page
   ("Measurement of Object Features") puts the feature measured in the assignment's `technique`
   and expects local vocabularies; every real record (LUX, YUAG) uses `classified_as`, as the
   issue says. The widget writes `classified_as` and leaves a `technique` alone. *Default: as
   built. Should the docs or the data change?*
   **Owner decision, 2026-12-03: keep `classified_as`** (matches the Yale data).
2. **The parts Value Set, `vocab:dimension_parts`** (11 AAT terms, enumerated, advisory): Overall
   (300404389), Sheet (300189648, sheets (paper artifacts)), Image (300264387, images (object
   genre)), Platemark (300404390), Frame (300404391, the linked.art Frame), Sight size
   (300264380), Mat (300236006), Mount (300131087), Support (300014844), Panel (300014657), Base
   (300001656). The ids were checked in the local AAT dump of the LUX dataset
   (`lux/dataset/dumps/aat`), not online. Left out: "coin/medal", "numismatics", "object" and
   "other" (YUAG's categories of the measurement rather than parts), "unframed", "with rollers"
   and "picture surface" (rare; no clear AAT term). "Image" is the AAT object genre, not an
   "image area" term (AAT has none). *Default: as built; a Vocabulary Admin can add terms.*
3. **Advisory.** The set is the only binding on its path, so it claims every value (ADR-0048) and
   the select shows LUX's own "sheet" as the current value; every LUX and YUAG part concept is
   off the list (B21.3), so anything stricter would warn on ordinary data. *Default: advisory.*
4. **Measuring (aat:300053578)**, the type cromulent gives every measuring assignment (one
   linked.art example has it), is not a part: the select neither shows nor replaces it, but
   validation reports it as `info` like any off-list type. *Default: accept.*
5. **The Dimensions statement is shown with the dimensions** (decision 2 of #240): the
   `dimension` widget lists the record's statements typed Dimensions statement (aat:300435430,
   or LUX's own type, whose `equivalent` is that) below the dimensions, and "Add" creates one.
   The same statements stay in the Statements slot, so a statement is shown twice on the form.
   *Default: as built. Alternative: hide them from the Statements slot.*
6. **No assigner on contact points.** The `identifier` widget also edits Person and Group
   `contact_point[Identifier]`; an address or e-mail has no assigning institution, so "Assigned
   by" is offered on `identified_by` slots only. *Default: as built.*
7. **Assigned by accepts several agents** (a joint assignment, as `carried_out_by` allows); real
   data always has one. Picking a second adds it rather than replacing the first. *Default: as
   built.*
8. **Grid.** A Dimensions column now shows "Height 33.5 cm (Sheet)" (types, value and unit, the
   parts measured) instead of "33.5 cm"; an Identifiers column still shows the content only, not
   the assigner. *Default: accept.*

## Step 2.10

Record cloning ("Create similar") and starter templates. Every record is created by
`lae.api.records.create_draft_record`, the code of `POST /api/records` (extracted from it, not
changed); no room, epoch or publish code was touched.

1. **No migration.** The guide asks for a new column `vocabulary_terms.flags (JSONB)`; Step 2.1's
   migration `0010` already created it, the loader and the Vocabulary Manager already read and
   write it, and `profiles/vocab/identifier_types.yaml` already flagged Accession Number
   `unique`. So no number of the Phase 2 range was used (the free ones are still `0018`, `0019`).
2. **Unique identifier types: Accession Number (aat:300312355) and System Number
   (aat:300435704)** (`vocab:identifier_types` version 2). They are the most common identifier
   types of the corpus (accession numbers: 12 with the AAT type, 3 with LUX's own; system
   numbers: 12 and 9) and by definition identify one object each. Local Number, Call Number and Sort Value stay non-unique:
   a call number or a sort value is often shared (volumes of a set), and "local number" is too
   loose a type to drop silently. *Default: those two; a Vocabulary Admin can flag more.*
3. **What else a clone does not copy.** Besides the unique identifiers: (a) the identifiers are
   removed at any depth, so a part's own accession number (1961.18.34.a) goes too; (b) a type
   counts when it is the classification's `id` **or one of its inline `equivalent`s**, which is
   how LUX classifies (its own "Accession Number" concept, `equivalent` aat:300312355); (c) the
   root `equivalent` is removed: it says which other URIs name the same entity (after a bulk
   load it holds the source's own alias, ADR-0030), never true of a copy. Everything else is
   kept, `member_of` included (the series case). Node IRIs are re-minted consistently, so a
   reference from one node of the record to another follows it. *Default: as built.*
4. **Clone source.** "Create similar" copies the **published** version (`records.data`), not the
   draft, as the guide says; a record never published answers 404 and the button is shown only
   once a record has been published. A merged record answers 409 `LAE-REC-010` naming the record
   it was merged into (not a 301, which a browser would follow with a GET). *Default: as built.*
5. **Templates validate "cleanly" with blanks.** A starter template cannot carry an accession
   number, a title or a dimension's value, which differ per object; those are left empty
   (`""`, or no `value`), exactly as the widgets' "Add" leaves them, and validation shows them as
   the fields to fill in (`LAE-RULE-003`, `LAE-SCHEMA-required`). The test
   (`backend/tests/profiles/test_templates.py`) checks that a template gives **no other**
   diagnostic and that, once its blanks are filled in, its records validate with **no**
   diagnostic at all, the seed Value Sets enforced. *Default: as built. Alternative: sample
   values that validate as they are (risks publishing "0 cm" or a fake number).*
6. **No assigner in the shipped templates.** The identifier pattern (ADR-0052) puts the assigning
   institution on `assigned_by.carried_out_by`; the shipped templates cannot know the
   installation's institution, and owner decision 3 of `docs/pattern-ranking.md` says the
   assigner is entered per identifier, with no default. An empty `AttributeAssignment` would be
   the "empty node that says nothing" ADR-0052 rejects. So the templates' accession number has no
   assignment; the identifier widget's "Assigned by" field is there to fill. An installation that
   wants its museum prefilled adds `assigned_by` with its Group to its own templates. *Default:
   as built.*
7. **The templates** (`profiles/templates/`): `HumanMadeObject-painting` (Painting; Primary Name;
   Accession Number; a production with one part, role Artist; oil paint and canvas; height and
   width in cm, part measured Overall), `HumanMadeObject-print` (Print; Printmaker; paper; height
   and width in cm, part measured Sheet), and the composite `HumanMadeObject-with-visual-item`
   ("Object and its visual content": a VisualItem, then an object that `shows` it). All are
   HumanMadeObject, the class with the richest profile; other classes can get theirs as files.
8. **The composite's order and title.** The guide's "second record references the first": the
   VisualItem is created first and the object, created second, `shows` it (the depiction
   pattern, `docs/pattern-ranking.md` item 6), so the object is the record the editor opens and
   its publish carries the VisualItem as a dependent stub in the same bundle. VisualItem has no
   UI Profile yet (#205), so its name could not be typed anywhere: the dialog asks a composite
   for a **title**, which fills the empty names of both records (LUX's visual items carry the
   object's title too). `POST /api/records/from-template/{name}` takes it as an optional
   `title`. If creating the second record fails, the first stays a never-published draft and
   expires like any other. *Default: as built.*
9. **"New record" dialog.** The command palette's "New record" list now shows, after the classes,
   a "Templates" group: the templates of classes that have a form, sorted by class, each with the
   classes it creates. `GET /api/templates` needs `edit_draft`, like creating.
10. **Editor page remounts per record.** `/edit/:id` now remounts the editor when the id changes
    (`EditorRoute`), so a "published" or "reverted" notice of the previous record is not shown
    on the clone it opens.

## Step 2.11

Entity Workbench drag-and-drop with keyboard equivalents. Frontend only: no endpoint, migration
or room code changed. Every write goes through the widgets' own `paths.ts` write paths with the
session's local origin, so Undo takes a drop back in one step.

1. **Which widgets take a drop** (`frontend/src/editor/dropTargets.ts`). `entity_ref` (a payload
   of one of the slot's `allowed_classes`; a single-valued slot is replaced), `production`
   (a Person or Group becomes a new contributor: a `part` carried out by it, through
   `production.ts`, old-shape agents moving into parts in the same undo step, ADR-0051),
   `identifier` on `identified_by` (a Group or Person becomes "Assigned by" of one identifier,
   one target per identifier, ADR-0052), and `classification` (a concept routed by
   `routeClassification` to the card the slot renders, so a single-binding path claims every
   concept, ADR-0048). Not drop targets: the production's technique and period sub-fields, the
   agents and places inside event widgets (acquisitions, uses, encounters…), dimension units and
   digital objects. *Default: as built; those can be added target by target.*
2. **A concept is not offered to a card whose rule names other classes.** On `made_of` the single
   binding `vocab:material` claims every value (ADR-0048), so routing alone would offer a `Type`
   such as *Baroque* to Materials, where the JSON Schema refuses it. A card whose rule lists
   `classes` takes only payloads of those classes; rules with no classes (Type of Work, Style,
   Occupation…) are unchanged. *Default: as built.*
3. **The guide's e2e target no longer exists.** `produced_by.carried_out_by` is not a slot since
   ADR-0051; the e2e test links a pinned Person as a contributor of the production instead
   (owner instruction for this step), and a second test drags one there with a pointer.
4. **Two kinds of drag.** An item is dragged with `@dnd-kit` by its grip (pointer only; slots
   are highlighted, collapsed sections open after 400 ms), and its label link is a native HTML5
   drag carrying `application/x-linked-art-ref+json` and `text/uri-list`, for another tab or
   window. `@dnd-kit` prevents native drags on its own draggables, so one element cannot be both.
   A native drop from another tab is checked when it lands (its data cannot be read before), so
   slots are not highlighted for it. *Default: as built.*
5. **Recent** is the records opened in the editor in this browser (newest first, 20), kept in
   `localStorage` per user like Pinned; there is no server-side history yet. **Search** lists
   published records only (`GET /api/search`, Step 2.7), so a never-published draft is found
   through Recent. *Default: as built.*
6. **Announcements.** Spec §6.9 lists the events the polite live region announces; the guide
   asks for drops to be announced too ("Linked X to Y.", "X is already in Y."), so they use the
   editor's existing live region. `@dnd-kit`'s own region announces pick-up and cancel.
7. **Linking is idempotent per target URI**: dropping or linking the same record again writes
   nothing and says it is already there, for every target kind.

## Issue #217

SHACL shapes for every class, generated from the JSON Schema and the ontology (owner decision B4;
ADR-0053). `scripts/generate_shapes.py` merges each class's schema definitions into one model and
writes 145 shapes in 42 files; the schema's constraints are violations, the ontology's warnings
where stricter. Every disagreement between the two is in
`docs/upstream/schema-ontology-mismatches.md` (31 rows).

**Evidence: the golden corpus** (`scripts/shacl_corpus_report.py`, 276 records). Through the
publish pipeline (schema-valid records only) the counts are unchanged: `LAE-SHACL-001` 46,
`-002` 7, `-014` 1, `-015` 18, `-018` 2, `-020` 3, all warnings, no violation. SHACL over every
record, schema-invalid ones included, adds six `LAE-SHACL-022` violations, each where the schema
already fails (`tests/corpus/KNOWN_FAILURES.md`): `event-early_roman-1` and
`text-koot_nightwatch-1` `/part_of/0` (a Period, a PropositionalObject: not an allowed parent),
`person-rembrandt-10` (`used_specific_object` is a LinguisticObject; the schema allows a
HumanMadeObject or a Set), `provenance-transfer-1` `/part/0` (a `Transfer`, not an allowed part),
`set-2` and `set-24477_16_objects-2` `/dimension/0` (a MonetaryAmount; those two also lose their
`LAE-SHACL-008` warning, as the node is not a Dimension). `-026` and `-027` never fire on the
corpus. Validation time (`validate_shacl`, runs interleaved with the code of `main`): median 2.5 to
4.6 ms, the largest LUX record (`person-2107305b`, 1,159 triples) 60 to 67 ms.

1. **The schema wins over the ontology on a dimension's class.** In CIDOC-CRM a MonetaryAmount
   (E97) is a Dimension (E54); the schema allows only `Dimension` in `dimension`, so a
   MonetaryAmount there is a violation (`set-2`, already schema-invalid). *Default: as built
   (decision B4); listed upstream if Linked Art wants prices as dimensions.*
2. **A HumanMadeObject or an activity has at most one `part_of`** (violation), because the schema
   allows one; the Linked Art profile of CIDOC-CRM allows several (`P46i`, `P9i`). No corpus
   record has two. *Default: as built; one of the 17 cardinality rows upstream.*
3. **Domain mismatches are reported, not warned.** The schema allows `carried_out_by`,
   `technique`, `used_specific_object`, `influenced_by`, `participant` and `caused_by` on an
   `Event` or a `Period`, where CIDOC-CRM's domain is Activity or Event (12 rows). A warning on
   every such record would be noise the editor's own forms create. *Default: report only.*
4. **The Name recommendations are not extended to the new record classes.** `LAE-SHACL-001`,
   `-015`, `-018` and `-020` (has a Name) target HumanMadeObject, Person, Place and the concepts.
   For Group, Set, the works and the activities a shape on the class would also fire on every
   embedded node of that class (statements are LinguisticObjects, a provenance entry's parts are
   activities), most of which have no name. A record-root-only recommendation needs a SPARQL
   target. *Default: not extended; say if you want it for some classes.*
5. **`LAE-SHACL-020` and `-021` now cover all five concept classes** (Material, Language,
   MeasurementUnit and Currency records as well as Type); no corpus change. *Default: as built.*
6. **`LAE-SHACL-005` is on every Production,** not only on the one under an object's
   `produced_by` (the shape is now `laes:Production-carried_out_by`; same meaning, a Production
   occurs nowhere else in the schema). *Default: as built.*
7. **`Encounter` `part_of`:** `provenance.json` allows it, but the context has no `part_of` term
   on Encounter, so expansion drops it without a word. Upstream (context or schema). *Default:
   no shape; listed upstream.*
8. **Speed.** Validation is about 2 ms slower per record (4.6 ms median). pyshacl re-reads the
   shapes graph on every run; caching its parsed form would save about 1.5 ms but needs
   pyshacl internals. *Default: not done; a follow-up if publish latency matters.*
9. **A reference that carries `equivalent` is not checked against the registry** (review of
   #248). `{"id", "type", "_label", "equivalent"}` of a class that can be embedded (a VisualItem,
   a LinguisticObject, an Activity) is schema-valid, and expansion writes it as a node of the
   record (ADR-0021), so its class is the `type` it declares: `entity_labels` is not asked, and
   a `shows` whose target the registry knows as a Person passes `LAE-SHACL-022`. Before #217
   nothing checked the class of `shows` at all, so nothing got weaker. *Default: as built; say
   if the id of such a node should take the registry's class when it has one.*

## Step 2.13

Single-record Mermaid diagram (`frontend/src/diagram/`). Frontend only: no endpoint, migration
or room code changed. The editor shows a collapsed "Diagram" drawer under the validation drawer.

1. **What a node is.** The record and every node or reference in it (`isStructured`, the
   projection's own test) are nodes; other JSON objects (LUX `_links`, `@context`) are not drawn.
   The same IRI met twice is one node with two incoming edges (a shared AAT concept, a
   self-reference back to the record). Internal node IRIs are never shown; nodes are `n1, n2…`
   in document order. *Default: as built.*
2. **Conceptual view** hides `Name` and `Identifier` nodes **with everything under them** (their
   classifications, languages and `assigned_by` too), and shows one label line per node (`_label`,
   else `content`/`value`). **Full view** shows every node and up to 4 literal values per node
   (`content: …`, `begin_of_the_begin: …`), the rest counted (`… +2`). The spec's third mode,
   Visual Diff, belongs with the pre-publish diff and merge review and is not built here.
   *Default: as built.*
3. **Size cap.** The drawing has at most 150 nodes (`MAX_NODES`); the rest are counted in one
   extra node `… +N` linked from the record, and the drawer says "The drawing shows 150 of N
   nodes. The table lists all of them." The table view is uncut. Label lines are cut at 60
   characters. The largest corpus record (LUX person, 860 typed objects) draws in about 0.6 s.
   *Default: as built; the cap is one constant.*
4. **Escaping.** Labels come from user data. A node label keeps letters, marks and digits of any
   script, spaces and `.,:-_/()'!?+*`; every other character is a Mermaid entity code
   (`#34;`), so a label can never close its quotes, start a statement or carry markup. Mermaid
   draws with `securityLevel: "strict"` and `htmlLabels: false` (SVG text only). Unit tests
   parse every corpus record and 15 hostile labels with Mermaid's own parser and check that the
   nodes, edges and drawn text are exactly the model's; an e2e test checks a hostile title in the
   browser. Control characters and bidirectional overrides are drawn as U+FFFD.
5. **Go to the form.** Only the record root and Dimension entries carry `data-anchor-iri` today,
   so selecting a node goes to the entry with its IRI if there is one, else the slot its JSON path
   belongs to (the same lookup as a diagnostic's "Go to"), else the nearest enclosing node the
   form shows, up to the record. Drawn nodes take a pointer click; the keyboard path is the table's
   "Show in form" buttons. *Default: as built; more widgets can render `data-anchor-iri` later.*
6. **Bundle.** `mermaid` (12.4.1) is loaded with `import()` only when the drawer opens. The main
   chunk grows by 16.4 kB (5.4 kB gzip: 1,091.1 → 1,107.5 kB) for the drawer itself. Mermaid
   adds 93 lazy chunks to `dist/` (5.4 MB, 1.6 MB gzip, mostly other diagram types); opening the
   drawer loads 28 of them, 2.29 MB (680 kB gzip), once per session. *Owner: acceptable, or
   should a smaller Mermaid build be looked at later?*
7. **Verify command.** The guide's `pnpm test --filter diagram` is not a Vitest option; the
   equivalent `corepack pnpm test diagram` runs the 28 diagram tests.

## Step 2.12

Resource Introspection Proxy (`POST /api/introspect`), the SSRF egress policy (`lae/net/`,
ADR-0054), the header drop zone and Smart Paste, the IIIF viewer (Canvas Panel) and the WKT map
editor.

1. **The fixed blocks cannot be opened.** Private, loopback, link-local (cloud metadata), CGNAT,
   multicast and reserved addresses, in every IPv4 and IPv6 spelling, are refused before the
   allow list is read; `LAE_EGRESS_ALLOW` only narrows the public internet. A IIIF server on an
   intranet address therefore cannot be introspected. *Default: as built (ADR-0054); a separate,
   explicit "trusted private ranges" setting could be added in Step 2.17 if needed.*
2. **Where the type, title and name go.** Spec §6.4 reads as if a web page's type and title sit
   on the `LinguisticObject`; the fragments put `classified_as` (Digital Image aat:300215302,
   Web Page aat:300264578), `format` and the `Name` on the `DigitalObject`, where the
   `digital_object` widget edits them, where `vocab:digital_types` is bound and where Yale's
   records put them. *Default: as built.*
3. **"Seed from gazetteer" is stubbed.** The WKT editor's button is hidden behind
   `gazetteerAvailable()` (returns `false`, `TODO(Step 2.14)` in
   `frontend/src/widgets/WktMapEditor.tsx`) until the TGN/GeoNames sidecars of Step 2.14 exist.
   *Default: wire it in Step 2.14.*
4. **Regions and time segments become new images.** A region taken in the IIIF viewer is added
   as a new `representation` `VisualItem` whose `DigitalObject` (Digital Image) has the Image
   API region request (`{service}/x,y,w,h/max/0/default.jpg`, `conforms_to` the Image API) as
   its `access_point`; without an image service, the Canvas id with `#xywh=` (or `#t=start,end`
   for audio/video). The alternative is a `SpecificResource`-like part of the existing
   `VisualItem`, which Linked Art has no pattern for. *Default: as built.*
5. **No base map.** The map draws on a blank style with a 30° graticule, so the editor sends no
   request to a tile server. Which tile source (self-hosted, or a provider with its own privacy
   terms) should it use? *Default: blank until decided.*
6. **WKT Smart Paste is client-side.** Pasting WKT into a text field offers it for the record's
   `defined_by` after normalizing it in the browser; only pasted URLs go to `/api/introspect`.
   *Default: as built.*
7. **The e2e test answers `/api/introspect` itself.** The policy refuses loopback, so a local
   stub server cannot stand in for a remote site in the browser test, and the suite must not use
   the internet. `frontend/e2e/introspection.spec.ts` answers the endpoint with `page.route`;
   the server side is covered by `backend/tests/introspect/` against recorded fixtures through a
   fake network backend, and `backend/tests/net/` against a loopback stub server with a
   loopback-only test policy. *Default: as built.*
8. **Timeouts.** HEAD gets 5 s and the bounded GET 10 s (2 MB), so a slow server can hold a
   request for up to 15 s; the policy's own cap (10 s connect and total, per fetch) holds for
   each. *Default: as built; one 10 s budget for both is the alternative.*
9. **(Review) A remote document's `id` is used only on its own host.** A manifest, `info.json` or
   JSON-LD document names its own `id`; the fragments used it as the access point or the
   `equivalent`. A document on one host could so name any IRI: another authority's, or a record
   of this instance. The `id` now replaces the URL the user gave only when its host is the host
   of that URL or of the URL the redirects ended on (`http`/`https` may differ); otherwise the
   URL as given is used. An `info.json` behind a CDN whose `id` names another host therefore
   gets the CDN address. *Default: as fixed in review; the alternative is to show the foreign
   `id` in the dialog and let the user choose.*
10. **(Review) A URL dropped on a reference slot with one allowed class becomes a reference of
    that class, whatever the URL is** (`referenceClassFor`: an image dropped on "took place at"
    becomes a `Place`). *Default: as built; restricting it to `linked_data` answers would refuse
    the HTML pages of authorities, which people do drag.*
11. **(Review) No limit on how often a user may call `/api/introspect`.** Each call can hold a
    connection for 15 s and a worker thread for the parse (now bounded to about 2 s for HTML;
    deeply nested RDF/XML of 2 MB still takes about 6 s). *Default: none until Step 2.17; a
    per-user concurrency cap of 2 would be cheap.*
12. **(Review) Image API 2.0 services and `max`.** A region taken in the viewer is written as
    `{service}/x,y,w,h/max/0/default.jpg`; `max` exists from Image API 2.1 on, a 2.0-only server
    wants `full`. The viewer does not know the service's version. *Default: as built.*
13. **(Review) "Blocked" and "does not resolve" are different answers** (`LAE-NET-003`,
    `LAE-NET-006`), so an editor can learn whether an internal host name exists in the server's
    DNS, though never its address. *Default: as built, for the clearer message; one code for
    both is the alternative.*

## Step 2.16

Public change feed (`/activity/stream`, IIIF Change Discovery 1.0) and Memento on `/id/{uuid}`
(ADR-0055). No migration; the publish transaction, sync worker, projection, rooms and merge are
unchanged (the stream and Memento only read).

1. **Pages are blocks of 100 ids, not exactly 100 activities.** Page *n* holds the revisions with
   ids in `((n−1)·100, n·100]`, so every page is a primary-key range however deep. Ids taken by a
   rolled-back transaction leave gaps: such a page has fewer than 100 activities, and a block
   with none is skipped by `prev`/`next` (404 if asked for). `first` is the page of the oldest
   revision, not necessarily page 1. *Default: as built. Exactly 100 per page would need an
   offset scan per request (a cost an anonymous client controls).*
2. **Unmerge in the stream.** The merge writes `Update` (target, referrers) and `Move` (source,
   `target` = the merge's target). An unmerge writes `Update` for the target and referrers it
   restores and **`Create`** for the source, whose URI resolves again. The earlier `Move` stays
   (activities are history). *Default: `Create` for the restored source; the alternative is
   `Update`.*
3. **Undelete and revert.** There is no undelete (Step 2.5), so a `Delete` is final. A revert
   only rewrites the draft; publishing it is an ordinary `Update`. *Default: as built.*
4. **Bulk-loaded records are not in the stream until first changed.** Their first activity is the
   `Create` of the back-filled version 1, written with their first edit and shown with that
   edit's `endTime`. An initial harvest uses the dump or SPARQL. *Default: as built; the
   alternative is synthetic `Create` activities for every loaded record, which the
   `record_revisions` table cannot hold without changing the bulk load.*
5. **Freshness.** Only revisions whose transaction cannot still be overtaken are shown (settled
   horizon, re-read at most every 0.5 s per process). While a long write transaction (a large
   batch edit or merge) is open, newer activities wait until it ends. *Default: as built.*
6. **Before the first Memento.** RFC 7089 §4.5.3 says a datetime before the first Memento selects
   the first ("MUST"), so that is what `/id/{uuid}` does rather than 404. Datetimes are compared
   to the second. *Default: follow the RFC.*
7. **Activities carry no actor and no activity `id`.** Both are optional in Change Discovery 1.0;
   the actor would publish who edited what. *Default: leave both out.*

## Step 2.15

Batch import CLI and Batch Staging Wizard: contract `docs/contracts/2.15-batch-import.md`,
ADR-0056. Each item has the default the contract follows; none blocks the implementation.

1. **Duplicates are exact matches of the default label, of the same class, in any dataset.** An
   item is a probable duplicate when a published entity of its class (a local record, or an
   AAT, ULAN, TGN or Wikidata entity) has the same default label, ignoring case and runs of
   whitespace. Other names (alternative names, names in other languages) are not compared, and
   neither are two items of the same file. *Default: as stated; fuzzier matching later.*
2. **A probable duplicate is skipped unless someone decides otherwise.** The wizard shows each
   with its candidates; "create anyway" and "link to existing" are per item or for all at once.
   *Default: skip.*
3. **Ids are minted when the file is staged, not when it is committed.** The ids the wizard
   shows are the ones the records get; staging the same file twice gives new ids. *Default: at
   staging (ADR-0056).*
4. **JSON-LD can only create records; updates come from CSV.** A JSON-LD item whose `id` is an
   existing record of this installation is refused (`LAE-IMPORT-012 jsonld_update`) rather
   than replacing the whole record. *Default: refuse; whole-record replacement from JSON-LD
   could come later with its own rules for node ids and labels.*
5. **A CSV column replaces what the slot held; an empty cell leaves it.** Updating a record's
   materials from a CSV removes the materials it had and adds the cell's; there is no way to
   clear a slot from a CSV, and no "append" mode. *Default: as stated.*
6. **Not every field can come from a CSV yet.** Events (acquisitions, modifications, …) and
   digital objects cannot be mapped; dates must be EDTF level 0 (`1650`, `1650-03`,
   `1650-03-12`, or an interval of these); references are URIs, except Value Set terms, which
   may also be given by their exact label. *Default: as stated; the rest later.*
7. **Warnings are accepted for the whole batch.** The commit publishes records whose warnings
   were shown in the wizard only when "Publish records that have warnings" is ticked; a warning
   that appears only at commit refuses its record. *Default: as stated; per-item acceptance
   later if needed.*
8. **Reverting an import deletes the records it created** (they become tombstones, their URIs
   answer 410), and so it needs the `delete` permission and a working index (the check that
   nobody cites them uses QLever). A created record that someone has edited, merged or cited
   since is left as it is, together with the records imported with it that it refers to or
   that refer to it. *Default: as stated.*
9. **Long imports run inside one request, and staged imports are kept.** Staging and committing
   10,000 items validates each one and can take minutes; a proxy may time the request out (a
   commit then resumes when called again). A staged batch that is never committed keeps its
   items (up to 10,000 documents) in the database. The CLI stages as the user named by `--user`
   (any user holding `publish`), since whoever runs it already has the database password.
   *Default: as stated; a background job with progress and a cleanup of stale batches later.*
10. **Reverting an import needs QLever when it created records.** Before deleting a created
    record, the revert asks QLever whether another record now cites it. Without QLever (the
    browser test stack in CI has none) the revert refuses with "cannot be checked" and changes
    nothing, so the browser test checks that answer; the tombstone and the "gone" answer are
    checked by the backend tests. *Default: as stated; the referrer check is never skipped.*

Added by the review of #267:

11. **An item PostgreSQL cannot give back is refused when the file is staged.** A text with the
    character U+0000, or a number beyond 64 bits (`1e30`), made the whole staging fail, or
    staged and then failed every commit of its chunk. Such an item (or CSV row) is now reported
    as "not a record" (`LAE-IMPORT-010`, reason `nul` or `number_range`) and the rest of the
    file is staged. A CSV with a header and no data row is refused as empty. *Default: as
    built.*
12. **A commit that keeps failing leaves its import half written, and nothing can undo it.**
    An import is committed 200 records at a time. If one chunk fails every time (a bug, a
    record the database refuses), the chunks before it stay published, the batch stays
    "staged", its decisions stay frozen, and Revert is refused because the batch is not
    "committed". The review removed the two ways it found to get there (item 11), but the state
    itself is still possible. *Default: as built. The alternative: let Revert work on a partly
    committed import (it would revert what was written and close the batch), as a step of its
    own with a contract, since it changes when a batch may be reverted.*
13. **An import can make an outside URI an alias of a new record.** A JSON-LD item whose `id`
    is, say, an AAT or ULAN URI is created as a local record, and that URI becomes its alias:
    from then on every reference to the URI in a record that is published is rewritten to the
    local record (ADR-0030, as for a bulk load). The duplicate check only catches it when the
    labels are equal. Revert takes the record away again, but not the rewritten references in
    records published in between. *Default: as built (staging needs `publish` and the wizard
    shows the source URI). The alternative: refuse a source URI that `entity_labels` knows as a
    sidecar or vocabulary entity, or that published records already cite (`LAE-IMPORT-012`).*
14. **Uploads are written to disk before their size is checked.** The 50 MiB limit is applied
    when the file is read, but the web framework has already received the whole request by
    then, also for a caller who is not signed in. The same holds for the Value Set and sidecar
    uploads. *Default: as built; a request size limit belongs in the reverse proxy
    (`deploy/README.md`) or in the hardening step (2.12), for every upload route at once.*
15. **Of two commits of one import at once, the later may be answered 409.** Each record is
    created once either way. The second call waits for the batch row; if it gets the row before
    the first call marks the batch `committed`, it answers 200 with the same result, otherwise
    409 `LAE-BATCH-002` ("This batch edit is committed; it must be staged for that."). When
    there are several chunks, either call can be the one that is refused. Contract item 31 says
    a commit of a `committed` batch is 409, so this is as designed; the test of two commits
    assumed the first order and failed once in CI (#349). The wizard shows the message and stays
    on the review until the page is loaded again. *Default: as built. The alternative: answer a
    commit of a `committed` import that carries the pinned digest with the stored result.*

## Step 2.14

Sidecar Dataset Manager (migration `0014`, ADR-0057): `lae sidecar load|unload|list`, the
adapters `lae sidecar getty|getty-changes|wikidata|geonames`, `/api/admin/sidecars` with the
page `/admin/sidecars` (`manage_system`), the gazetteer for the WKT map editor. Verified on slot
50 with samples only (2026-12-04): 53 AAT, 31 ULAN and 7 TGN records fetched from
`data.getty.edu` (91 requests in all, 1 per second), a hand-made Wikidata fixture (7 records; no
LUX Wikidata LMDB exists on this machine, only LUX's merged-record LMDB), and the GeoNames
Netherlands files (`NL.zip`, `alternatenames/NL.zip`; 22,971 places). Measured build speed:
about 31,000 triples/s with 4 workers (GeoNames NL: 305,021 triples in 9.7 s, end to end with
QLever updates). The full loads below are owner actions; sizes and times are estimates from the
samples (Getty records average 400 (AAT) to 900–1,250 (ULAN, TGN) triples each in the samples,
which over-represent large records), not measurements.

1. **Full AAT (~75,000 concepts, ~30 M triples, roughly 20 minutes to build).** The Getty
   adapter fetches one record per second and stops at 1,000 per run by design, so it is for
   small sets and deltas, not a full vocabulary. *Default: load from a full JSONL export of the Getty records that LUX already keeps (its
   Getty record cache), after the Getty adapter's repair (`to_linked_art`: `data.getty.edu` ids
   to `vocab.getty.edu`, language tags); a command that applies the repair to a whole file is
   not built yet (a small follow-up), then `lae sidecar load aat <file> --version <yyyy-mm>
   --workers 8`. The alternative is Getty's own bulk dumps, which are RDF, not Linked Art JSON,
   and would need a converter.*
2. **Full ULAN (~300,000 records, ~250 M triples, a few hours) and TGN (~2.5 M places, several
   hundred million triples, most of a day).** QLever's `INSERT DATA` is not meant for hundreds
   of millions of triples. *Default: run the full load with `lae sidecar load --no-graph`, so it
   writes only the rows and `<version>.nq.gz` (`graph_built: false`), then rebuild the index
   (`lae qlever rebuild`, which copies every live version's N-Quads) and run `lae vocab
   refresh-membership`. (Corrected by issue #311: unsetting `LAE_QLEVER_URL`, as this said, has no
   effect once a blue/green rebuild has run.) Keep SPARQL Update loads for samples and monthly deltas
   (`lae sidecar getty-changes` lists what changed).*
3. **TGN without coordinates.** Getty's TGN Linked Art has no `defined_by` (checked on Amsterdam,
   Leiden, Noord-Holland and the Netherlands), so "Seed from gazetteer" offers GeoNames places
   only. *Default: GeoNames is the gazetteer; TGN contributes names and its `part_of` context.*
4. **Full GeoNames (`allCountries.zip` ~400 MB, 12.4 M places, ~160 M triples, about 2 hours to
   build; `alternateNamesV2.zip` ~200 MB).** The converter holds the alternate names of the
   places it converts in memory, so `allCountries` at once needs several GB of RAM. *Default:
   convert per country (`<CC>.zip` with `alternatenames/<CC>.zip`) and concatenate the JSONL, or
   only the countries the collections need. Download them yourself or through the converter's
   machine; `download.geonames.org` is not called by the app.*
5. **GeoNames parents.** Without `hierarchy.zip` a GeoNames place has no `part_of`, so the
   autocomplete and gazetteer context line is empty for it (TGN and Wikidata places show their
   parent). *Default: pass `--hierarchy hierarchy.txt` (from `hierarchy.zip`, ~30 MB) in the
   full load.*
6. **Wikidata subset.** No LUX Wikidata LMDB is on this machine; the verify used a 7-record
   fixture in LUX's distribution-store layout. The adapter reads both LUX layouts (the
   distribution store of `lux export … --format lmdb`, and `make_wikidata_lmdb.py`'s). The
   guide names `TabLmdb`, but that is LUX's identifier-map codec and neither export uses it, so
   the reader of `DistributionStore` was copied instead (ADR-0057 §7). *Default: ask the LUX
   team for the `wikidata` cache export as LMDB, then `lae sidecar wikidata <lmdb> --out
   wikidata.jsonl --classes Person,Group,Place,Type`.*
7. **Prune is off by default.** A load updates and adds the dataset's rows and leaves the rows
   its new version lacks (counted as `stale`); "Delete entities the new version lacks" (`--prune`)
   removes them. With prune, a full AAT load would also delete AAT seed rows (`lae bootstrap
   aat-labels`) that the new version lacks. *Default: off; prune only with a full version.*
8. **Rows of another source are never overwritten.** A URI that a local record or another
   dataset already has keeps that row (counted as `conflicts`). *Default: as built.*
9. **Default labels of ULAN and TGN fall back to English.** `SOURCE_LANGUAGES` now has `ulan` and
   `tgn` (`en`) besides `aat`, so with `LAE_LABEL_LANGUAGE=fr` a person without a French name
   shows the Getty's English preferred name (Rembrandt is "Rembrandt, Harmensz van Rijn").
   Wikidata and GeoNames have no source language: the record's primary name. *Default: as built
   (widens contract 1.19b invariant 12 from AAT to the Getty vocabularies).*
10. **Ranking.** Autocomplete ranks as before (exact label, then prefix, then shorter labels):
    "Rembrandt" lists the Wikidata person "Rembrandt" first and ULAN's "Rembrandt, Harmensz van
    Rijn" (1606–1669) after the short GeoNames street names; with `types=Person` (a Person slot)
    it is second. *Default: as built; a per-source boost could follow if editors ask.*
11. **Audit log.** Loads and unloads are logged as `sidecar.load` / `sidecar.unload`
    (`lae.admin.audit`, with before and after) but not stored: `admin_audit_log` arrives with
    Step 2.17. `TODO(2.17)` marks both calls. *Default: Step 2.17 makes `write_admin_audit`
    insert the row; nothing to change here.*
12. **Uploads are kept.** A file uploaded through the page is saved under
    `<LAE_SIDECAR_DIR>/<id>/uploads/` and kept after the load (with the version's N-Quads and its
    rejection report). *Default: keep them; delete old versions' files by hand.*

## Step 2.17

System settings, health, metrics, maintenance mode and the public SPARQL proxy (migration
`0016`, ADR-0058). The publish transaction, room persistence and epochs, sync replay and
projection are unchanged: maintenance mode is a check in front of them.

1. **Environment values stay the defaults.** `draft_ttl_days`, `egress_allow` and `egress_deny`
   take `LAE_DRAFT_TTL_DAYS` / `LAE_EGRESS_*` until a System Admin saves them; from then on the
   saved row wins and the environment value is ignored (the settings page shows "default" or the
   version). *Default: as built. The alternative (the environment always wins, the page only
   shows it) would make the settings page useless for these three.*
2. **Which writes maintenance mode refuses.** The guide names publish and room writes; the gate
   also covers every other record write of `api` (discard, create, create from a template, clone,
   revert to a revision, delete, merge, unmerge, batch commit and revert) and `crdt-ws`'s
   internal apply RPC, and the draft reaper pauses. Comments, watchlists, extending a draft's
   lifetime, the Vocabulary Manager and the settings themselves stay writable. *Default: as built
   ("read-only" for records). Say if Value Set edits or comments should be refused too.*
3. **The race is a gate, not a drain.** A publish whose gate check ran before the switch
   committed still commits (possibly just after maintenance is on); a room update already inside
   `Room.write` is persisted. The operator waits for `lae_publish_in_flight` = 0 (per `api`
   process; also on the dashboard and in the settings answer). *Default: as built. A drain (the
   switch waits for in-flight publishes) would need a lock shared with the publish transaction,
   which the scope guard rules out.*
4. **Readiness while the sync queue lags.** The guide lists "outbox lag < 60 s" among the
   readiness checks. Lag ≥ 60 s, or an open dead letter, makes `/health/ready` answer **200** with
   `"status": "degraded"` (contract 1.11 §7.5: degraded, not failing); only a component that
   cannot be checked is 503. A 503 would take `api` out of the load balancer although it can serve
   everything it serves. *Default: degraded = 200.*
5. **Open dead letters.** A dead letter stops making `sync` degraded once a later event of its
   record exists (Retry, or a new publish) or a System Admin acknowledged it (Skip); `outbox_failed`
   in the metrics still counts every failed row, as the sync worker's own metric does. *Default:
   as built.*
6. **The maintenance code.** The guide's example body is `{code: "maintenance"}`; the REST answer
   is 503 with the structured code `LAE-OPS-001` (conventions §4: every error is a `LAE-` code with
   an English message); the WebSocket message is `{"type": "maintenance"}` as written. *Default:
   `LAE-OPS-001`.*
7. **`SERVICE` in public queries is refused (403 `LAE-SPARQL-004`).** A public query could
   otherwise make QLever fetch any URL (QLever's own `SERVICE` stays enabled for the curation
   services, ADR-0013). *Default: refused. The alternative is an allow list of federation
   endpoints.*
8. **The rate limit is per `api` process**, in memory (`sparql_public_rate_limit` per minute and
   client address); with several `api` processes a client gets that many times the limit, and a
   restart forgets the buckets. *Default: as built; a shared limit would need a Postgres or
   reverse-proxy limiter.*
9. **The SPARQL parser's recursion limit.** rdflib's parser recurses about ten frames per nested
   group, so the proxy parses on its own thread with a 256 MiB stack and raises the interpreter's
   recursion limit to 30,000 (process-wide; other threads have the default 8 MiB stack and do not
   recurse that deep). Queries nested deeper than that are 400 `LAE-SPARQL-012`. *Default: as
   built.*
10. **`qlever_rebuild_threshold` defaults to 1,000,000 delta triples** (500,000 since ADR-0074:
    an update costs more with everything added since the build; no value in the guide or Spike S1). The dashboard only warns; nothing rebuilds by itself. *Default: 1,000,000.*
11. **Retry of a deleted or merged record's dead letter** enqueues a `delete` event that retracts
    the record's triples at its current (tombstone) version. *Default: as built (contract 1.11
    §7.5 names only `replace` for active records).*
12. **`/metrics` without a token.** Without `LAE_METRICS_TOKEN`, `api`'s `/metrics` answers 404
    except under `LAE_ENV=development|test` to a loopback client; in production a token is the only
    way in. *Default: as built. The alternative is to serve it on a separate port like the sync
    worker.*
13. **Step 2.14's admin actions and the migration chain.** Step 2.14 merged first; its sidecar
    loads and unloads already call `lae.admin.audit.write_admin_audit` in their transaction, so
    they now store `sidecar.load` / `sidecar.unload` rows (the `TODO(2.17)` comments are gone).
    This step's `0016` now follows Step 2.14's `0014`; Step 2.15's `0015` is rechained by whoever
    merges after (`0015` → `0016`, or `0016` → `0015`). The ADR is ADR-0058 (2.14 took 0057).
    *Default: as described.*

Added by the review of #263:

14. **The audit log is append-only for statements, not for its owner.** The triggers refuse
    `UPDATE`, `DELETE` and `TRUNCATE` for every role, but the role the processes connect as
    (`lae`) runs the migrations and owns the table: it can disable the triggers, replace their
    function or drop the table. Whoever holds the application's database credentials can
    therefore still rewrite the log. *Default: as built (it stops the application's own
    statements and SQL injected into one). The alternative is two roles: one that migrates and
    owns the tables, and a run-time role with `INSERT`/`SELECT` on `admin_audit_log` only; that
    changes `deploy/` and every installation, so it is a step of its own.*
15. **A saved `egress_deny` replaces `LAE_EGRESS_DENY`** (question 1). An operator who denies
    hosts in the environment loses that when a System Admin saves the list on the Settings
    page, even an empty one. *Default: as built. The alternative for the deny list only: the
    environment's entries always apply, and the saved list adds to them.*
16. **`publishes_in_flight` / `lae_publish_in_flight` now count every gated write** (publish,
    discard, create, clone, revert, delete, merge, unmerge, batch commit and revert), because a
    batch commit or a merge past the gate writes as well. The names still say "publish".
    *Default: keep the names (the metric and the API field are already in the dashboard). Say
    if they should be renamed to `writes_in_flight` / `lae_writes_in_flight`.*
17. **A `sparql_public_timeout_s` above QLever's own `default-query-timeout`** (`TIMEOUT = 60s`
    in `deploy/Qleverfile`; 30 s without it) cannot take effect: QLever refuses a longer
    timeout from a caller without the access token, and the proxy then lets QLever's limit
    apply. The setting still accepts 1–300. *Default: as built. The alternative is to cap the
    setting at the Qleverfile's value, which `api` cannot read.*
18. **Text shaped like `SERVICE … {` is refused even inside a comment or a string** (the second
    check behind the parse, added because a carriage return hid a real `SERVICE` from rdflib).
    A query that searches for the literal text `service <x> {` gets 403 `LAE-SPARQL-004`.
    *Default: as built.*

## Step 2.18

Blue/green QLever rebuild automation: contract `docs/contracts/2.18-qlever-blue-green.md`,
ADR-0059. Each item has the default the contract follows; none blocks the implementation.

1. **After a rebuild, each record's first edit replaces all its triples.** The rebuilt index
   holds every record as the export re-expanded it, and nothing records which expander version
   wrote a stored revision, so the first change after the build is sent as a replace, not a
   diff (afterwards diffs again). Cost: the delta grows by the record's triples once per edited
   record per rebuild. The alternative is a new column with the expander version of each
   revision (a migration and a change to publish), so that a diff is used when the versions
   match. *Default: always replace on the first edit after a build.*
2. **Sidecar loads wait for a running rebuild.** A sidecar load or unload is refused (409
   `LAE-SIDECAR-015`) from the start of a rebuild until its swap, which can take hours at 10M
   records, and a rollback is refused once a sidecar dataset changed after the swap. Copying
   sidecar changes into the new index during the rebuild is possible but more code. *Default:
   refuse.*
3. **The index you run today is never stopped by a rebuild.** An index the rebuild did not
   start (the one `make up` or `qlever.service` runs, or any other server) is left running
   after the first swap and its directory is never removed; `lae qlever status` prints the
   command to stop it. Only servers the rebuild started are stopped, by name and port.
   *Default: as stated.*
4. **The new index is not supervised by systemd.** It is started detached by `qlever start` (as
   `lae bootstrap build-index` does), and the 10-minute scheduler job restarts it if it stops
   answering. A per-port systemd template unit could replace this. *Default: the job, for
   now.*
5. **A rebuild swaps even when one event cannot be replayed into the new index.** If the new
   index rejects an event (confirmed by the probe) or the event cannot be translated, the
   replay stops just below it; after 2 minutes the swap happens and the sync worker deals with
   the event on the new index as it always does (dead letter, the record healed at its next
   publish), as ADR-0037 decided for catch-up. *Default: swap after 2 minutes.*
6. **After a failed rebuild, the threshold trigger waits 6 hours** before trying again (a
   rebuild started by hand is never delayed). *Default: 6 hours.*
7. **Disk check.** A rebuild starts only with free space of at least twice the current index
   directory (`LAE_QLEVER_REBUILD_DISK_FACTOR`); three index directories exist during a build
   (current, previous, new), because the guide keeps the previous one until the next
   successful rebuild. *Default: factor 2.*
8. **Rollback** is possible to the immediate previous index only, until it is stopped (10 to 20
   minutes after the swap), from the Health Dashboard or `lae qlever rollback`. *Default: as
   stated.*
9. **One host.** The new index runs on the scheduler's host, at
   `http://<LAE_QLEVER_REBUILD_HOST>:<port>` with the ports of `LAE_QLEVER_REBUILD_PORTS` (two,
   used in turn); both need the same firewall rule as the QLever port today. *Default: as
   stated.*
10. **Known limit, not solved.** A label written by a transaction that started before the
    export's snapshot and committed after it is in neither the new index's text search nor
    autocomplete's Postgres overlay until the next rebuild (a window of one transaction). Fix
    if it is ever seen: record the oldest open transaction's start at the snapshot and start
    the overlay there.
11. **Found while writing the contract.** The export also wrote never-published records (draft
    skeletons, `version = 0`) into the index; it now reads published records only, so a
    rebuilt index no longer shows drafts in search.
12. **Verify at scale.** The guide's check (publish continuously during a rebuild of 1M
    records, no non-200 answer, the edits present after the swap) is run by hand on the dev
    stack on test ports, with the log pasted into the PR; Step 2.20 repeats it at 10M.

Added by the implementation (#54):

13. **Known limit, not solved: a late request from a lost worker.** A worker that lost its
    database connection (and so its advisory lock) can still have one update in flight, and it
    can land after the new worker's, now on either index (contract 1.11 §4, unchanged). The
    record's next event or the next rebuild repairs it. *Default: as before.*
14. **QLever 0.6.0 answers HTTP 500 to a lone `ql:contains-word` for a word it does not hold.**
    The green check's text query therefore pairs the word with `ql:contains-entity`
    (`SELECT ?s WHERE { ?t ql:contains-word "laertes" . ?t ql:contains-entity ?s } LIMIT 1`),
    which answers 200 with no row when the word is absent. Found by the local QLever
    integration test. **Corrected by the review (#279):** this query does not show that a text
    index exists. A QLever 0.6.0 server started without `-t` on an index that has no text index
    answers it with 200 and no row too (tried on a scratch index). What does show it is the
    start: `qlever start` with `deploy/Qleverfile` passes `-t`, and the server then refuses to
    start when the text index files are missing (also tried), which fails the rebuild with
    `LAE-QLEVER-006` (`check: start`). The query remains as a check that text queries answer.
    *Default: as built; a count of text records from QLever's index statistics would be a
    direct check if one is wanted.*
15. **The nightly audit exits 1 when it finds a mismatch** (`lae qlever audit`), so a cron or
    systemd timer can alert on it; it repairs nothing (a record is repaired by its next publish
    or by a rebuild). *Default: as built.*
16. **Run now from `api` only requests a rebuild.** The Health Dashboard's button writes the
    request into `qlever_rebuild` (409 `LAE-QLEVER-001` if one is running); the scheduler's next
    job run (at most 10 minutes) builds it on the scheduler's host. `lae qlever rebuild` on that
    host runs it at once. *Default: as built.*

Added by the review (#279):

17. **Under systemd, restarting the scheduler stops the index a rebuild started.** The new
    index is started by `qlever start` from the scheduler process, so it lives in the control
    group of `lae-scheduler.service`; with systemd's default `KillMode=control-group`, a restart
    or stop of that unit (every deploy) also stops the active QLever once a rebuild has swapped.
    Nothing is lost (updates are persisted, the worker backs off, the next `rebuild_if_needed`
    run starts the index again from its directory), but search, autocomplete and delete checks
    fail until then: up to 10 minutes plus the index's load time. Not verified on a systemd
    host (the development machine is macOS); it follows from how systemd treats a unit's
    processes. Choices: `KillMode=process` for `lae-scheduler` (then systemd no longer stops
    any child of the scheduler, including a backup or a verify cluster of Step 2.19, when the
    unit stops); or start the new index in a unit of its own (`systemd-run`, or the per-port
    template unit of item 4). *Default: none chosen; decide before the first rebuild on a
    systemd host. `deploy/README.md` says what happens.*
18. **Known limit, not solved: rollback to an index built with another expander or context
    version.** While the new index is active, the first edit of a bulk-loaded record is
    published with `drift_check` false (the active index matches the code). After a rollback
    that event is replayed into the previous index as a diff (its `built_through` is its own,
    contract item 33), although that index holds the record as the older expander wrote it, so
    triples in the old form can stay for that record until its next publish or the next
    rebuild. Only records first edited during the 10 to 20 minutes before the rollback are
    affected, and only when the versions differ; the nightly audit reports them. *Default:
    accept; a rebuild follows a rollback anyway.*
19. **Known limit: a scheduler killed outright during `qlever index`** (SIGKILL, out of
    memory) leaves that `qlever index` running in its own session. The resumed rebuild removes
    the directory and builds again in a new one of the same name; the orphan cannot write into
    it (its working directory is the removed one) and ends on its own, but until then two
    builds share the machine's memory. A stop request (SIGTERM, shutdown) terminates the build
    it started. *Default: accept.*

## Issue #204

The LinguisticObject profile and the publication widget (pattern ranking Wave 2 item 4;
ADR-0060). A text's publication is an `Activity` it is `used_for`, typed Publishing
(aat:300054686), with publisher, date and place; its languages come from the AAT language
table the editor already uses. Data: an offline sample of the LUX dump (every 30th line of
`export_full_3`, 21,393 texts): one publication on 85%, its place 80%, its date 79%, a
publisher 0.3%; `language` 94%; `about` 74%.

1. **No binding of `vocab:activity_types` for texts.** The slot names the set (it has Publishing
   and Editing), but it is not bound on LinguisticObject `used_for[Activity].classified_as`. As
   that path's only binding it would claim every value (ADR-0048), and LUX's own Publishing
   concept is not a member, so 85% of LUX texts would get an `extensible` warning (see B21.3:
   should a concept whose `equivalent` is in the set count as in it?). Without the binding,
   LUX's concept sits on the type's Other Classifications card and is kept. *Default: no
   binding until B21.3 is answered.*
2. **Languages are the AAT table, not a Value Set.** The `language` widget offers the 57 AAT
   languages of `frontend/src/widgets/languages.ts` by name (the table of the Name and statement
   language selects) and shows any other language by its label. It offers no search of local
   `Language` records. *Default: as built; a search can be added if libraries need languages
   outside the table.*
3. **Publisher only, no publication statement.** LUX names a publisher on only 0.3% of its
   publications. The widget edits who, when, where and the type; statements on an activity (YUAG's "Editor: …") are kept but have no field.
   *Default: as built.*
4. **Other activities share the slot.** YUAG's texts are `used_for` Editing activities. They are
   listed in the Publication slot as "Activity n" with "Carried out by", and "Add other
   activity" adds one. An editor could also be a contributor of the creation with the role
   Editor (`vocab:production_roles`). *Default: as built; both shapes are read.*
5. **Subjects.** `about` accepts every record class the profile schema knows (`PropositionalObject`
   is not in its `RecordClass` list, so it is not offered). LUX's and YUL's compound subject
   headings (embedded `Type` nodes without an `id`; two thirds of LUX subjects) are listed by
   their label and can be removed, not edited; the schema refuses them anyway
   (`tests/corpus/KNOWN_FAILURES.md`). *Default: as built.*
6. **Page counts have no unit list.** `vocab:measurement_units` is bound for HumanMadeObject only
   and lacks Pages (aat:300194222), which the linked.art Document page uses for a page count.
   The dimension of a text therefore has no unit picker. Add Pages to the set and bind it (and
   `vocab:dimension_types`, which has Count Of) for texts? *Default: not now; the unit of
   existing data is shown and kept.*
7. **Rights are minimal.** `subject_to[Right]` is the `event` widget with the right's type and
   holder (`possessed_by`); a right's name and statements are kept but have no field, until the
   shared Rights construct of epic #197. *Default: as built.*
8. **Grid columns:** title, identifiers, Authors (`created_by`), Published (one line per
   activity: "Meulenhoff International, Amsterdam, 1969"; another type is prefixed, "Editing:
   M. Gorniak") and languages. *Default: as built.*

## Issue #205

The VisualItem profile and depiction (pattern ranking Wave 2 item 6; ADR-0061). An object
`shows` a VisualItem, which has what it depicts (`represents`, `represents_instance_of_type`),
its subjects (`about`), its type and style, its rights (`subject_to`) and its creation. Data: an
offline sample of the LUX dump (every VisualItem of `export_full_3`, 13,593): `subject_to` 87%
(one right, typed by a URI, with a name), `about` 30%, `created_by` 32%, `classified_as` 29%,
`represents` 18%, `represents_instance_of_type` 0%.

1. **`vocab:right_types` is named, not bound.** The new Value Set (CC0, the Public Domain Mark,
   six CC BY 4.0 licences, the twelve RightsStatements.org statements) is the list the Rights
   slots of VisualItem and LinguisticObject offer by name. Bound on
   `subject_to[Right].classified_as` it would claim every value (ADR-0048); 2.3% of LUX rights
   (RightsStatements.org spelled `https://`, LUX's own Copyright concept, a `/page/` URL) are
   outside it. *Default: no binding; values outside the list are shown under Other
   Classifications and kept. If it is bound later, advisory (information only).*
2. **Only the canonical `http://rightsstatements.org/vocab/…/1.0/` URIs are in the list.**
   YUAG/LUX also write `https://rightsstatements.org/vocab/InC/1.0/` (260 of 11,824 rights).
   *Default: canonical only, as rightsstatements.org publishes them; add the `https://`
   spellings as terms if they should be offered.*
3. **CC licences: the 4.0 versions only.** Older versions (2.0, 3.0) and ports are not listed.
   *Default: 4.0, CC0 and the Public Domain Mark; others can be pasted or added to the set.*
4. **Depiction is three reference slots, not one widget.** Depicts (`represents`, any record
   class), Depicts Something of Type (`represents_instance_of_type`, concepts) and About
   (`about`) are separate slots in a Depiction section, as the Aboutness page presents them.
   LUX puts concepts on `represents` (73% of its references are Types, e.g. "servant"), which
   the Aboutness page would write as `represents_instance_of_type`; the editor offers both and
   rewrites neither. *Default: as built.*
5. **The visual item is not edited from the object's form.** "Shows Visual Work" links or
   creates a visual item (a record of its own, which several objects may show); its depiction
   is edited in its own form. Showing a summary of the shown item's subjects under the slot
   would need a read of the other record. *Default: as built; a read-only summary can follow.*
6. **"Shows Visual Work" is in the form, in a Visual Content section** (HumanMadeObject profile
   version 5), instead of behind "Add details" in Relationships. *Default: as built (95% of art
   objects show a visual item).*
7. **`conceptually_part_of` is link-only.** It refers to a `PropositionalObject`, which is not
   a record class of the editor, so the slot never searches and offers no "Create new"; a
   pasted URL is linked. *Default: as built until abstract works get records (#207).*
8. **Not in `image.json`, so no slot:** `representation` on a VisualItem (LUX 83%, YUL) and
   `shown_by` (a linked.art example). They are kept and editable in the raw inspector only; the
   schema refuses them (`tests/corpus/KNOWN_FAILURES.md`), so those records cannot be published
   as they are. The issue's "Digital image (`digitally_shown_by`)" pattern is the same case.
   *Default: as built; follows the vendored schema.*
9. **Grid columns:** title, Type and Style, Depicts, Creators, Rights (each right by its name,
   else its `_label`). *Default: as built.*

## Wave 2: encounters and IIIF

The find spot or collecting event of an object (pattern ranking Wave 2 item 5, issue #198) and
the IIIF standards of its images and web pages (item 7, issue #206); ADR-0062. Data: an offline
sample of the LUX dump (every 30th line of `export_full_3`, 20,691 objects): 2,895 have an
encounter, always one untyped `Encounter` ("Collecting Event") with a place (100%), a collector
(46%) and a date (44%); 1,612 digital objects have a standard, all manifests under `subject_of`,
95% `http://iiif.io/api/presentation/3/context.json`, 5% `…/2/context.json`.

1. **The Discovery section is in the form for every object,** after Production, not behind "Add
   details" (HumanMadeObject profile version 6). Art objects rarely have an encounter; 89% of
   natural-history specimens do. *Default: in the form, as the docs put discovery in place of
   production.*
2. **An encounter has no type by default and no Value Set.** "Add find spot or collecting event"
   writes `{type: Encounter}`, as LUX and the linked.art example do; the type field is a concept
   search. *Default: as built; a named advisory set (field collecting, excavation, …) can follow
   if wanted.*
3. **Only the discovery is edited on the object.** The docs allow `encountered_by` on the object
   for the discovery only; other encounters, the role pattern (`part` encounters) and an
   encounter that transfers ownership are provenance events (Wave 3, #209). *Default: kept
   untouched and editable in the raw inspector until then.*
4. **No Grid column for the find spot** in the default HumanMadeObject columns (title,
   identifiers, type, makers, date), which serve art objects. *Default: none; add one to the
   profile's `grid_columns` for a natural-history installation.*
5. **A manifest's standard is the versioned context** (`http://iiif.io/api/presentation/3/context.json`)
   when the lookup completes it, as Yale writes it and Step 2.12 already writes it for a drop;
   the docs write `http://iiif.io/api/presentation/`. Both are in the select. *Default: as built.*
6. **`vocab:digital_standards` is named, not bound.** Bound on `conforms_to` it would claim every
   value (ADR-0048), and the linked.art example's `https://iiif.io/api/image/2/context.json` is
   outside it. *Default: no binding; only the canonical `http://` URIs are terms; others are
   entered as a web address and kept.*
7. **A typed web address is looked up** when its digital object has no standard and no service:
   one server-side fetch (egress policy, ADR-0054) per new address. Only a IIIF manifest or image
   service writes anything, and only what the object lacks; it is its own undo step and is
   announced. An image service's address typed as an image's web address becomes the full
   image's address with the service beside it, as a drop does. *Default: as built.*
8. **The image service field is shown on images only** (`representation`), not on web pages,
   and a service's own standard is never replaced. *Default: as built.*

## Issue #209

Provenance events (pattern ranking Wave 3 item 8; ADR-0064): an `Activity` record typed
Provenance Activity (aat:300055863) whose parts are acquisitions (object, from, to), payments
(amount and currency, payer, payee) and transfers of custody, as the linked.art Acquisition and
Custody pages model them. Data: the golden corpus has 26 provenance activities (Acquisition parts
in 10, Payment in 4, TransferOfCustody in 5, RightAcquisition in 4); LUX has no structured
provenance (`docs/pattern-ranking.md`).

1. **One Activity profile for provenance events and other activities.** A profile is chosen by
   the record's `type`, and both are `Activity`; the profile covers `provenance.json` and
   `event.json`. The Provenance section is in every activity's form; on an activity not typed
   Provenance Activity it offers only "Make this a provenance event". Issue #208 (exhibitions,
   periods) will add its sections to the same profile. *Default: one profile; a profile chosen
   by type as well as class only if #208 finds the shared form confusing.*
2. **The date and place are the event's, not the parts'.** Every linked.art example puts them on
   the provenance activity; the schema also allows them on each part, and the widget keeps them
   there but has no field for them. *Default: as built.*
3. **`vocab:currencies` is named, not bound,** with the 26 AAT currencies cromulent names (no
   Euro: cromulent has none). A currency outside it is shown and kept, but cannot be picked: the
   select offers the set only. Add currencies (Euro, Japanese Yen) or a free web address? Bind it
   on `part.paid_amount.currency` (`advisory`)? *Default: no binding; add terms on request.*
4. **One Value Set for the kinds of all parts** (`vocab:provenance_part_types`: Purchase; Loan,
   Long-term Loan, Return of Loan, Theft, Looting, Loss, Sale of Stolen Goods; Commission), so a
   transfer of custody is offered Purchase too. Split it per class? Add Gift, Bequest, Exchange
   (the AAT has them; cromulent does not)? *Default: one advisory set, as built.*
5. **Not yet edited:** right acquisitions (`RightAcquisition`, whose schema refers to a
   `LegalRight` that `core.json` lacks: an upstream defect, `tests/corpus/KNOWN_FAILURES.md`),
   promises, moves and encounters as parts, auctions (the auction of a lot is a `caused_by`
   reference; the lot's objects a `used_specific_object` Set), a payment's lower and upper value
   limits, and the provenance sequence (`before`/`after` are plain reference slots). They are
   kept untouched and editable in the raw inspector. *Default: as listed, for a later wave.*
6. **The object's Provenance panel reads the backlinks**: only published events, a few moments
   behind, at most 25 per property ("and N more"). A draft event for the object does not appear
   until it is published. *Default: as built; no new endpoint.*
7. **"New provenance event for this object" starts with an untitled event** (validation shows the
   missing title) whose one acquisition is of the object; the cataloguer adds the parties, the
   payment and the date. *Default: as built.*
8. **Grid columns:** title, type, Provenance (one line per part: "Acquisition: Spring, Manet →
   Proust"; "Payment: 3,000 French Francs, Proust → Manet"), date, place. *Default: as built.*

## Wave 3: exhibitions

Exhibitions (pattern ranking Wave 3 item 9, issue #208; ADR-0066), as the linked.art Exhibitions
page models them: the activity (typed Exhibition, aat:300054766), its concept (a
`PropositionalObject` typed Exhibition, aat:300417531, that the activity is `influenced_by`), the
`Set` of the objects it shows (`used_specific_object`), and the venues of an exhibition at
several venues (exhibitions `part_of` it). Data: the golden corpus has 8 exhibition activities,
3 concepts and 17 sets; the YUAG and YCBA exhibitions have a set but no concept; LUX's sample has
few (`docs/pattern-ranking.md`).

1. **`PropositionalObject` is now a record class.** It is not in linked.art's
   `record-types.json` (there is no API endpoint for it), but `abstract.json` validates it and
   the concept of an exhibition needs a record of its own; ADR-0061 had made it link-only. It can
   now be created, searched, imported and published like any record. *Default: as built.*
2. **Venues are separate records `part_of` the exhibition, never embedded `part`s.** The issue
   wording ("venues as parts") follows the docs' model only this way: `event.json` has no `part`,
   and each venue has its own place, dates, organizer and set. *Default: as built.*
3. **The concept and the set are created as records**: by the "Exhibition" starter template (all
   three, published together) or by the widget's "Create exhibition concept" / "Create set of
   exhibited objects", named like the exhibition. Undoing the reference leaves the new record as
   an unpublished draft, which can be deleted. *Default: as built.*
4. **Objects join an exhibition's set from their own record** (`member_of`, "Collections and
   Sets"), or many at once with a Grid batch edit; the exhibition and the set never write into the
   objects (conventions §10: no writes to records other than the one edited). An "Add objects"
   action would be a batch edit started from the exhibition. *Default: as built; such an action
   later, as a batch.*
5. **Types.** An exhibition is recognised by Exhibition or Exhibition at Several Venues; a new
   set is typed Exhibition Collection (aat:300378926, the docs' type), while YUAG and YCBA type
   their sets Exhibition (aat:300054766, YUAG with the `aat/page/` spelling), which is kept. Should
   new sets follow Yale's practice instead? *Default: the docs' type.*
6. **No new Value Set or binding.** The activity's type is on `vocab:activity_types` and a set's
   on `vocab:set_types` (both already bound); the concept's type is a concept search (the docs use
   only Exhibition). *Default: as built.*
7. **The Exhibition section is in every activity's form** (as the Provenance section is): on any
   other activity it offers only "Make this an exhibition". Together with ADR-0064 this is the
   question there of a profile chosen by type as well as class. *Default: one profile.*
8. **Not covered yet:** exhibition-specific titles of objects (the Assertion page's context
   specific assertions), the custody transfers of loans `part_of` an exhibition (the provenance
   widget's TransferOfCustody covers each one, without a link from the exhibition), and an
   object's list of its exhibitions (two hops: the object's sets, then the exhibitions using
   them). A set's typical members (`members_exemplified_by`, item 13) is a plain reference slot;
   embedded descriptions of a typical member are kept and edited in the inspector. *Default: a
   later wave.*
9. **Unpublished concepts and sets are shown by their URI** in the exhibition until they are
   published and have a label (drafts have no `entity_labels` row, A18). *Default: as built.*

## Step 2.19

Backups with pgBackRest, backup jobs, and the LOUD export (ADR-0063; deploy/README.md,
"Backups (pgBackRest)"). Each item has the default the code follows; none blocks the step.

1. **Owner action: the point-in-time recovery Verify was not run.** pgBackRest is not installed
   on the development Mac, and installing it, or archiving WAL from the running server, was
   out of bounds for the agent. Everything else ran: the backup and check jobs against a
   stand-in for pgBackRest, the check restoring (a file copy) into a real scratch cluster that
   it starts, counts, compares with `alembic heads`, stops and removes. To run the guide's
   Verify (a backup, the check with matching counts, a row deleted and brought back by a
   restore to the moment before): `brew install pgbackrest`, then in `backend/`
   `LAE_TEST_PGBACKREST_PORT=5455 uv run pytest -rs tests/backup/test_pgbackrest_real.py`
   (throwaway clusters under `/tmp`, nothing running is touched, everything removed after).
   The production commands for a restore to a moment are in deploy/README.md, "Point-in-time
   recovery". *Default: run the test once before relying on the backups.*
2. **How `lae` runs pgBackRest in production.** Backups run as `postgres` through
   `sudo -n -u postgres /usr/bin/pgbackrest` (a sudoers rule for exactly that program with the
   stanza first), from both `lae-api` (on request) and `lae-scheduler`. The units'
   `NoNewPrivileges=true` forbids `sudo`, so both get the drop-in
   `deploy/systemd/lae-backups.conf` with `NoNewPrivileges=false`. The alternative keeps
   `lae-api` hardened: the API only queues a request and the scheduler runs it (a few seconds
   to a minute later, and the scheduler must be running). *Default: the drop-in on both.*
3. **`lae` is in the `postgres` group.** The check restores as `lae` into a cluster `lae` owns,
   so it must read the repository and pgBackRest's configuration, including the cipher
   passphrase and S3 keys (`conf.d/`, mode 0640). `lae` already owns the database, so this
   gives it a copy of what it has, but also the passphrase. The alternative is restoring as
   `postgres` and starting the scratch cluster as `postgres` through more `sudo` rules.
   *Default: the group.*
4. **A different record count is reported, not failed.** The check compares the restored
   `records` count with the count the backup's run read when it finished; writes during the
   backup can move it by a few, and a backup without a recorded count (taken outside `lae`)
   has nothing to compare with. The check fails on a schema revision other than `alembic heads`,
   a missing table or column, or a copy that cannot be started or read. *Default: report
   (`records_match`).*
5. **Maintenance mode allows backups and checks.** Neither writes a record, and a backup is what
   an operator takes before maintenance work. *Default: allowed.*
6. **The checksum is the SHA-256 of the backup's manifest** (`backup.manifest`, read with
   `pgbackrest repo-get`, never stored), which lists every file with its own checksum; it
   identifies the backup and changes if any file does. pgBackRest checks the files themselves
   on restore. *Default: as stated.*
7. **Schedule (UTC):** full on Sunday 01:00, incremental daily 02:00, check on Sunday 05:00;
   four full backups kept (`repo1-retention-full=4`), so a restore to any moment of about the
   last four weeks. The times are constants, not settings. *Default: as stated.*
8. **The LOUD export does not transclude labels of referenced entities** (a reference is its
   `id`, with `_label` only where storage keeps one: unresolved references). Labels depend on
   the reader's language, and every local entity is in the export with all its names.
   *Default: no transcluded labels.*
9. **Deleted and merged records are listed, without data,** in `tombstones.jsonl.gz` (`id`,
   `status`, `merged_into`), so that a consumer of an older export can remove or redirect them.
   *Default: listed.*
10. **Embedded nodes are anonymous in the export:** their internal `/node/` IRIs are removed
    (`strip_internal_iris`, as `/id/{uuid}` serves them) and they are blank nodes
    `_:r<record uuid>b<n>` in the N-Triples, the same labels in every export of the same data.
    *Default: as stated.*
11. **Check port 5499** (`LAE_BACKUP_VERIFY_PORT`); the check refuses to run while anything uses
    it. *Default: 5499.*

## Wave 3: people and groups

Birth and death, formation and dissolution as one date-and-place widget each (pattern ranking
Wave 3 item 11), and professional activity and group membership (item 12); issues #199 and
#200, ADR-0065. Data: an offline sample of the LUX dump (every 10th line of `export_full_3`:
17,309 persons, 4,343 groups): `carried_out` on 1.5% of persons and 5.1% of groups, always one
activity typed Professional Activities (LUX's concept, an equivalent of aat:300393177), with a
time-span (96%) and rarely a place (3%); `member_of` on 4.3% of persons and 3.1% of groups,
always `Group` references, never an `AttributeAssignment` of `member_of`; `formed_by` on 9.4% of
groups, `dissolved_by` on 1.8%.

1. **Membership has no dates.** `member_of` is a plain reference in the schema; the Actors page
   has no dated membership, and an `AttributeAssignment`'s time-span is when the assignment was
   made, not how long it held. *Default: a plain reference; dates of a membership go in a
   statement (or a record of the group's own), until the model has a pattern for them.*
2. **The parts of a single event are slots for the Grid and CSV import** (`birth_date`,
   `birth_place`, …, derived from the event slot, never written in a profile). The ids of the
   date and place slots they replace are unchanged, but Group's `founders` is now
   `formation_agents`. *Default: as built; a mapping or Grid column naming `founders` must be
   renamed.*
3. **A life event has a type field** (last, a concept search, no Value Set): the schema allows
   `classified_as` on a `Birth` or `Formation`, no corpus or LUX record uses it. *Default: shown,
   no Value Set.*
4. **A birth emptied by hand stays as `{type: Birth}`**: a single event has no Remove button, as
   the separate date and place slots had none; the schema and the shapes accept it. *Default: as
   built.*
5. **A professional activity has no agents of its own** (the person or group carried it out);
   any other activity in the list still has "Carried out by", as the `event` widget showed it.
   *Default: as built.*
6. **No Grid column for the professional activity or membership**; the Person columns stay
   names, occupation, birth date and death date, the Group columns names, type, formation date
   and dissolution date. *Default: none; a profile can add `carried_out` or `member_of`.*
7. **LUX's own Professional Activities concept** is not a member of `vocab:activity_types`, so
   it keeps the `extensible` warning of that binding (as before; owner question B21.3 on
   equivalents decides). *Default: unchanged.*

## Wave 3: attribution

Uncertain and former attributions (pattern ranking Wave 3 item 10), and `assigned_property` as a
fixed list (epic #197 decision A3); issue #198, ADR-0067. Data: the golden corpus has the linked.art
"possibly by" example (`linkedart/object-forum-1.json`) and five other assignments (`made_of`,
`classified_as`, related objects and people); an offline sample of the LUX dump (every 10th line
of `export_full_3`: 62,009 objects) has `produced_by.attributed_by` on 3 objects (Possibly by 2,
Probably by 1, LUX's own concepts with the AAT terms as `equivalent`, no `assigned_property`, a
Creator Description statement), qualifier roles on parts on 8 (Attributed to 5, Circle of 1,
Formerly attributed to 1, Possibly 1), `influenced_by` on a part on 108, and 8 object-level
assignments, all "Related Library Record" without `assigned_property`.

1. **The qualifiers, `vocab:attribution_qualifiers`:** Possibly by (aat:300404272), Probably by
   (300404271), Attributed to (300404269), Formerly attributed to (300404270), checked in the
   local AAT dump. Left out: the other 16 AAT attribution qualifiers (workshop of, studio of,
   follower of, circle of, school of, style of, manner of, after, copyist of, …), which the
   linked.art Production page models by the agent (a workshop's Group) or by `influenced_by`,
   not as an assignment's type. *Default: as built; a Vocabulary Admin can add terms.*
2. **Not bound.** Bound on `produced_by[Production].attributed_by[AttributeAssignment].classified_as`
   it would be that path's only binding and claim every value (ADR-0048); advisory, LUX's own
   qualifier concepts would be `info`. The select shows the assignment's first type whatever it
   is. *Default: named by the widget, not bound.*
3. **A new attribution writes `assigned_property: "part"`,** as the Assertion page does; LUX
   omits it, and its records keep their shape (the widget reads an assignment without the
   property as a part). *Default: write "part".*
4. **"Workshop of" is the Group as the agent,** and the Group's formation now has "Workshop,
   studio or followers of" (`influenced_by`), the Production page's pattern. There is no "workshop
   of" qualifier on a contributor; Attributed to, Circle of and After stay roles in
   `vocab:production_roles` for data that records them that way. *Default: as built.*
5. **`assigned_property` is checked by the editor only.** The select offers the properties the
   vendored schema allows on the class of the node that has the assignment
   (`schemaProperties.json`, generated); a value outside the list is shown and kept, and
   validation does not report it. Should validation report one (at `info` or `warning`)?
   *Default: editor only.*
6. **The schema and the docs differ twice here.** `object.json`'s `Production` has no
   `attributed_by` (the Assertion page's pattern) and the merged `Creation` has no `part` (the
   pattern ADR-0051 writes); neither definition forbids extra keys, so the JSON Schema and the
   generated shapes accept both, but neither property is in the select's list for that class.
   *Default: note for an upstream issue; no change here.*
7. **The object's assignments are "Attribution History and Other Assertions"** in the Production
   section (profile version 7), since an earlier attribution of the whole object is one; LUX's
   "Related Library Record" assignments are listed there too. Other classes keep "Other
   Relationships" behind "Add details". *Default: as built.*
8. **Removing an attribution removes a production it leaves empty** (nothing but its type), so
   that adding an attribution to an object without a production and removing it changes
   nothing; a production that held only that attribution goes too. *Default: as built.*
9. **An uncertain contributor has no role field** (no LUX record or docs example has one); a
   role, place or date inside the assigned part is kept. *Default: none.*
10. **The Grid's Makers column** lists each attribution after the contributors, "Salomon Corrodi
    (Possibly by)". *Default: as built.*

## Wave 3: sets, names, periods, condition

A set's typical members (pattern ranking Wave 3 item 13, issue #203), the parts of a person's
name, a period with its extent, and condition assessment and conservation (item 14, issues
#199, #208, #198); ADR-0068. Data: an offline sample of the LUX dump (the first 400,000 lines of
`export_full_3`): `members_exemplified_by` on 26.7% of 11,867 sets, every one an object whose
only content is a production date; name parts on 0.4% of 54,299 persons (Given Name and Family
Name, LUX's concepts); a time-span on 78% of 210 periods, a place on none. No corpus or LUX
record has a condition assessment or a conservation activity.

1. **Only "Add typical object".** A typical member of any other class (the docs' Group example
   has a person, which `group.json` refuses) is shown with its class and kept; its fields are
   edited in the inspector. Should "Add typical text" (archives of documents) follow? *Default:
   objects only, as all the data is.*
2. **A typical member's makers are parts of its production** (owner decision 2 of the ranking),
   though the docs' example puts the artist directly on the production; that shape is read and
   becomes parts at the first edit of the makers. *Default: parts.*
3. **References in `members_exemplified_by`** (what the reference slot of Set profile version 1
   wrote) are shown by name and can be removed, but no longer added: a typical member is a
   description in the set, not one of its members. *Default: as built.*
4. **`LAE-SHACL-001` no longer warns on a typical member** ("an object should have a name"):
   it describes the members and is never shown as an object of its own. The corpus count of the
   warning goes from 46 to 45. *Default: as built.*
5. **Name parts are offered on Person names only** (where `vocab:person_name_parts` is bound),
   and shown on any name that has parts. Should Group names (or works' titles) be split too?
   *Default: Person only; a binding on another class turns them on there.*
6. **The name's text is independent of its parts**: neither is composed from the other, since
   names are written in many orders and forms. *Default: as built.*
7. **A period `part_of` a period, and a period's `equivalent` of class `Period`**, are what the
   docs (the Early Roman Empire, part of the Roman Empire) and LUX write, but `event.json`
   refuses both (`part_of` must be an `Event` or `Activity`, `equivalent` an `Activity`). The
   Period form follows the schema, so what it writes publishes. Report it to the schema
   (json-validator)? *Default: follow the schema; raise it upstream.*
8. **The activity-only properties of a period** (`carried_out_by`, `participant`,
   `used_specific_object`, `technique`, `influenced_by`, which `event.json` allows on any
   temporal entity) are in "Properties of Activities", behind "Add details". *Default: as
   built.*
9. **A period's type is a concept search** (LUX types every period with its concept for
   aat:300081446, Period); there is no Value Set of period types. *Default: no Value Set.*
10. **`Event` still has no profile** (the corpus has two, the eruption of Vesuvius); it would be
    the Period profile with its own help texts. *Default: a follow-up under #208.*
11. **Condition assessment and conservation are not built.** A condition assessment (an
    `AttributeAssignment` on the object, `assigned_property: classified_as`, the condition type
    `assigned`, a statement, `part_of` a conservation project) needs the assignment's statements
    and `part_of`, and a conservation activity (`modified_by[Modification]`) its technique and
    statements, which the `event` widget does not edit (ADR-0067 gave statements to the
    production widget's attributions only). The existing slots already edit their type, date,
    place and agents. *Default: a follow-up: presets "Add condition assessment" and "Add
    conservation" in those slots, with statements, technique and `part_of`.*

## Issue #293

A valid record with an integer QLever cannot hold (2⁶⁴−1 failed the whole `qlever index`; values
beyond 60 bits were stored wrapped) is now written to the index as an `xsd:decimal`, which QLever
holds as a double of 60 bits (about 15 significant digits); validation warns with `LAE-RDF-007`; ADR-0069. QLever 0.6.0 ignores
`parser-integer-overflow-behavior` (fixed upstream after 0.6.0).

1. **A warning or a violation?** `LAE-RDF-007` is a warning, acknowledged at publish like
   `LAE-RDF-006`; the record keeps the exact value and only SPARQL sees the double. A
   violation would refuse records the projection, publish and the import accept today (the #267
   import test commits 2⁶⁴−1), and stored records would still need the index form. *Default: a
   warning.*
2. **Integer literals that are not digits under a derived integer type** (`"abc"^^xsd:long`)
   would also fail `qlever index` ("could not be parsed as an integer value"), and a decimal
   beyond the double range ("could not be parsed as a floating point value"). Neither can come
   from a JSON number (the context coerces only `xsd:dateTime`, and the schema has no typed
   `@value` objects), so nothing is done about them. The expander itself accepts a typed
   `@value` (`"abc"^^xsd:long` passes it), `lae bootstrap load` records a schema violation as a finding
   without refusing the record, and sidecar loads do not run the schema, so bulk data could carry
   one (review of #296). *Default: leave; revisit if typed literals
   are ever allowed.*

## Issue #226

Contract `docs/contracts/1.8c-one-lineage.md` (one lineage for `crdt-ws` rooms; ADR-0070). Owner
decision 2026-12-23: the fix as proposed in Issue #215 item 9, Fable review after the
implementation, first Phase 3 prep item. Each item has a default the contract follows; none blocks
the implementation (owner-questions B44).

1. **How many rows before a busy room retires and reconnects its editors?** Rooms no longer
   compact while they are live (that was the bug), so a busy room's updates pile up in memory and
   as rows until the room leaves memory. At a bound the room closes every socket with `1012`, folds
   the rows into the stored state (after checking the result), and the editors reconnect about a
   fifth of a second later without losing anything; presence blinks. Three people typing fast
   reach 5,000 rows in about three minutes, one person in about a quarter of an hour; most drafts
   never do. A higher bound means fewer blinks but slower refusals and loads (each replays the
   rows: 8 to 13 ms for 5,000 rows, measured on a heavily loaded machine) and more memory.
   *Default: 5,000 rows or 16 MiB.*
2. **What happens to a draft whose compaction is refused?** Only a crafted update (no browser
   makes one) can make the compacted state differ from the replayed draft; the check then keeps
   the rows instead and logs `compaction_refused`. Such a draft cannot shrink, so retiring it at
   the bound of item 1 would only reload the same rows. *Default: it stays editable, is not
   retired at 5,000 rows, and at 20,000 rows or 64 MiB it reloads read-only ("frozen") until it is
   published or discarded.* Until then every reload replays all its rows (slower to open, more
   memory). Alternatives: freeze it as soon as the compaction is refused (simplest and safest, but
   one crafted update stops honest co-editors at the next reload), or never freeze it (no limit on
   that draft's rows and memory).

**Recorded by the implementation (Opus 5.5, 2026-12-23; for the reviewer, not yet an owner
question).** Details where the contract was wrong or silent are listed in contract 1.8c §10.1.
One of them reaches beyond the server: after a *verified* compaction of a draft that already
holds a crafted update, a later update (even an honest one) can show differently in a browser
that has been connected since before the compaction than on the server, because the compaction
keeps the state vector and the projection but not yrs's internal structure (§10.1 item 2; the
fuzz measures it as `model_differs_after_compaction`). The server stays one lineage with its
reloads, and validate and publish read the server's document. Contract §9 already leaves the
server/browser agreement on crafted bytes out of scope; this extends it to honest edits made
after such a compaction, on drafts that received a crafted update.

Two more findings needed a decision. Invariant 1 asked for byte-equal `get_update()` between
replays, but yrs 0.28 does not always merge adjacent blocks the same way, so two replays of the
same updates can encode the same document in different bytes (one mixed acceptance run in 500
failed on it). And T5, the load of a draft with 5,000 rows, took 193.5 and 228.2 ms at p95 on the
largest LUX record against a limit of 150 ms.

*Answered 2026-12-23 (issue #226, contract §10.1 items 8 and 9): compare a merge-independent form
instead of raw bytes; T5 raised to 250 ms.* ("220 ms vs 150 at the edge case of 5000 isn't bad.")
The form is described in contract §10.1 item 8. The 250 ms apply to the small record too: it
measured 150.0 and 179.2 ms, so 150 ms would be a flaky limit there.

### Review of PR #308 (Fable 5.2, 2026-12-23)

Verdict: **merge**. The design holds against the contract; no defect was found in
`backend/src`. The review changed tests and docs only.

**Findings.**

1. *(medium, tests; fixed)* **Seven mutations of `lae.crdt.rooms` failed no test.** 45 were run
   (the list of contract §6 and the review's own), each against `tests/crdt` with `-n 4`.
   Survivors, and the test added for each:
   - the unload compaction without the record lock, in the retirement at the row bound and in
     `stop` (two mutants; test 12 only covers `close`) →
     `test_an_open_waits_for_every_unload_compaction`;
   - the lineage appended before the persist → `test_the_lineage_grows_only_after_the_apply`;
   - no freeze at `freeze_bytes` when an uncompactable draft is loaded (the room would retire
     again after every write) → `test_an_uncompactable_room_freezes_at_the_byte_bound_too`;
   - **a frozen draft compacted at load.** This one matters: `get_update()` leaves a pending
     struct out, so `compaction_differs` answers `None` for such a draft, and the compaction would
     delete the row that holds the pending edit. Only the `not frozen` guard prevents it, and no
     test held it → `test_a_frozen_draft_whose_row_is_pending_is_never_compacted`;
   - a stored row that no longer applies skipped and the draft served (§10.1 item 3 had no test)
     → `test_a_stored_row_that_no_longer_applies_freezes_the_draft`;
   - a retirement at the row bound compacting after `abandon()` began (the guard is new in this
     PR) → `test_an_abandoned_manager_compacts_nothing_at_the_row_bound`.

   One survivor is equivalent and stays: `Room._compact` without its `frozen` test (a frozen room
   has no rows, so the `rows == 0` test returns first). All other 37 were killed by the PR's own
   tests; a mutant that makes a test wait for ever counts as killed (three did).
2. *(medium, evidence; fixed)* **The fuzz no longer showed that a verified compaction is harmless
   for an honest draft.** Every mixed run is at least 10 % crafted, and after the first verified
   compaction that follows a crafted update the model check is relaxed for the rest of the run, so
   "none otherwise" (§10.1 item 2) rested on the few writes before that. Added a third traffic
   kind, *honest* (no crafted and no mutated update): the model must agree after every write, and
   each time the room leaves memory a `Doc` rebuilt from `get_update()` must place every item as
   the room's document did. In 200 honest runs of 500 updates (38,680 accepted writes, 2,879 retirements, 9,928 unloads) nothing failed, and at each of the 23,111 exits of a room the rebuild placed every item alike. An offline run of the same traffic (no database; 60 seeds
   of 150 updates per kind) gave: honest, 2,730 verified compactions, 0 placed differently;
   with mutated updates (56 accepted), 2,690 and 0; with 30 % crafted, 2,690 checks of which 537
   refused and 2,153 verified, **592 of those placed an item differently** (in 18 of the 60 runs).
3. *(low, by design; owner-questions B46)* **§10.1 item 2 is real, bounded to crafted updates, and
   not detectable by the server.** The 592 cases above are verified compactions that changed
   where invisible items sit; in none of them did the rebuilt document re-encode differently
   (same items, same delete set), so nothing the server reads can tell. A browser connected since
   before such a compaction can then show a later edit (its own, honest) differently from the
   server, and validate and publish read the server. This does not start with the compaction: a
   browser that syncs fresh receives `get_update()`, i.e. the rebuild, which projects differently
   from the server at some write in 1,011 of the 1,500 crafted-heavy runs (`rebuild_differs`); the compaction only
   changes which browsers agree with the server. The sender needs `edit_draft`. Contract §9 now
   says so. Default: accept.
4. *(low, text; fixed in issue #320)* **A draft frozen at the freeze bound is described as a pre-#215
   draft**: `FrozenDraftError`'s docstring, `lae.crdt.errors.FROZEN_DRAFT` and the English text of
   `LAE-CRDT-012` ("saved by an earlier version"). The remedy in the text (publish or discard) is
   right. Left for a follow-up, since it touches `backend/src` and the locale file. Issue #320
   reworded all three to cover both causes.
5. *(note)* `InMemoryRoomManager.apply_update` retries once after `RoomClosedError`; a second one
   is answered 409 `DRAFT_SUPERSEDED`. With a bound of 7 rows and 60 concurrent writers
   (`test_compaction_racing_with_writers_loses_nothing`) that happens, and the test now retries;
   at 5,000 rows it needs 5,000 writes to queue between an `open` and its write, so it was left.
6. *(note)* A reconnecting browser's step 2 holds its whole delete set, so it is stored as a row
   even when it brings nothing new (as before #226). After a retirement each editor's reconnect
   therefore leaves one row; harmless below thousands of editors on one draft.

**What was checked, and how.**

- *The invariant.* Every `Doc(`, `apply_update`, `get_update` and `merge_updates` under
  `backend/src` was read and classified: `replay`; `_replay_stored` (the same calls with reads
  between them); the live apply and the shadow's check in `_write` / `_check`; the candidate at
  load and at unload; the state a new draft stores; the regularity test (read only); the sync
  replies; `check_update` and `is_integrated` (pure functions of bytes); `hydrate`. Only
  `lae.crdt.store` writes `crdt_drafts.state` and `crdt_updates` (`api/drafts.py` sets
  `last_activity_at`). Mutants 01, 05, 06, 14 and 29 build something in use another way; all die.
- *Compaction.* At load it is in the transaction that holds `records` `FOR SHARE` and the draft
  `FOR UPDATE` (mutant 21: a second transaction, killed); at unload under the room lock and the
  record lock at all four sites; `store.compact` is one transaction, so a crash or a lost
  acknowledgement leaves the old lineage or the new one. Discard, the reaper and revert take the
  record lock; a publish either commits first (the compaction then matches no row: 4409) or
  waits for the row lock, and `last_update_id` is untouched either way.
- *The two encodings.* Reproduced with `pycrdt` alone: 3,000 replays of the fixture's 8 updates
  gave 14,915 bytes 1,350 times and 14,917 bytes 1,650 times, one canonical form; the first 7
  updates always give one encoding. The difference is one client's garbage-collected run, clocks
  35 to 42, written as one block of 8 or as blocks of 7 and 1. A garbage-collected block holds a
  length and nothing else, so the two are the same document; the 8th update carries deletions for
  19 clients, and yrs squashes blocks per client in the order of a hash map. Yjs 13 (an
  independent implementation) loads both encodings into byte-equal re-encodings (14,798 bytes)
  and stores with every struct's left and right neighbour equal. Not the room code.
- *The canonical form.* It keeps everything the encoding holds but block boundaries and section
  order, and its item count is checked against yrs's state vector. What it cannot see, raw bytes
  could not see either: where an item was placed (that is the very gap of #215 item 9). So the
  witness for placement is `helpers.placement`, at every exit of a room, plus the projection after
  every write. `placement` shows one mark per map key and every mark of a text, so it is a probe,
  not a proof; the argument that two replays are one document is that yrs is deterministic in
  everything but the squash above, and the fuzz compares three separately built documents each
  time.
- *Retirement.* `test_a_burst_sent_across_a_retirement_is_not_lost` (new): 12 frames at once, a
  bound of 3; the room cuts the burst, and the reconnect's step 2 brings the rest as one row.
  The real `y-websocket` check (`retire_reconnect`) and the offline-edit test pass. A client
  that was offline across a retirement and a compaction sends an ordinary step 2: the compacted
  room has the same state vector and, for an honest draft, the same structure (finding 2).
- *Costs.* Worst case by bytes, measured: a replay of 5,000 rows of 3 KB (15 MiB) takes 6 ms and
  16 rows of 1 MiB 0.5 ms; the row count, not the bytes, is what a refusal costs. T3 to T5 re-measured once with `LAE_BENCH=1` (load average 4.1 at the start, 2.7 at the end; small / largest record): T3 p99 0.0096 / 0.0022 ms (limit 0.02); T4 p95 11.5 / 12.0 ms (limit 40); T5 p50 120.2 / 156.6 ms, p95 155.8 / 191.5 ms (limit 250); write p50 29.3 / 40.9 ms, p99 34.4 / 69.5 ms. The statement-count test (§6 test 10) passes and dies with the mutant that compacts in `_write`.
- *Fuzz at the contract's counts.* 500 mixed runs of 500 updates, 1,500 crafted-heavy runs of 60 and 200 honest runs of 500 (`-n 4`, 50 minutes, load average 7 to 12): **0 failures in 2,200 runs.** `rebuild_differs > 0` in 1,011 crafted-heavy and 279 mixed runs; `model_differs_after_compaction > 0` in 140 crafted-heavy and 45 mixed runs and in no honest run; 303 drafts froze at the freeze bound; yrs merged a replay differently in none. With `LAE_ROOM_FUZZ_OLD_REBUILD=1`, 67 of 100 crafted-heavy runs fail, and 30 of 30 honest runs of 200 updates pass (the old behaviour was wrong for crafted bytes only).
- *Suites.* On the branch merged with `main` (`884ca2c`): backend `pytest -n 4`, 7,068 passed, 56
  skipped, 94 xfailed (none in `tests/crdt`); `ruff`, `ruff format --check`, `mypy src` clean;
  e2e `collab`, `editor`, `publish`, `history` (10 passed) on the slot's ports. The three
  formerly strict-xfail tests differ from `main` only by the mark and the compaction call.

**Deviations of §10.1.** Items 1, 3, 4, 5, 6 and 7 are confirmed (3 now has a test). Item 2:
finding 3. Items 8 and 9 are the owner's decisions; the evidence for 8 is above.

## Step 2.20

The performance gate ran at 3M LUX records, not 10M (owner-questions A13, option (c));
results in `docs/perf/phase-2-load.md`. None of these blocks the PR; the gate stays open.

1. **The 10M gate is still owed.** Issue #56 stays open. Run it after #303–#306 are fixed: at 3M
   every latency target already fails by one to two orders of magnitude, so a 10M run now would
   only confirm that.
2. **Every latency target fails at 3M:** autocomplete p95 14.9 s at 100 clients (#304); faceted
   search 80 % 503 at 10 clients (#305); publish-to-QLever p95 63.7 s during the benchmark (#303
   database pool, #306 QLever threads). Each issue lists options; choosing among them changes
   behaviour or deployment (QLever threads, query timeouts, facet counting), so none is done here.
   The rebuild target fails too, but not at the swap: two full rebuilds (generation 0 → 1 and
   1 → 2) lost no publish and switched cleanly; 49 of 3,226 public requests got 503 timeouts,
   40 of them while the export competed with the live index for the machine (#309). These two
   rebuilds replace B40's unrun 1M rebuild check.
3. **One LUX record stops the bulk load** (#302): a 3,080-byte label does not fit the B-tree
   index on `entity_labels (type, lower(default_label))`. It was removed from the input for this
   run. The same limit presumably makes a publish of such a record fail.
4. **The sample was drawn from the LUX LMDB store**, hashing its 16-byte UUID keys (1.22 hashed
   the dump's `id` strings), so the 3M sample is not a superset of 1.22's 1M sample. Nothing
   depends on that.
5. **The api needs `LAE_CRDT_WS_URL` and `LAE_INTERNAL_TOKEN` (shared with `crdt-ws`)** for
   publishing on a non-default port; without them every publish answers 503 `LAE-CRDT-009` or
   401 `LAE-CRDT-001`. `docs/spikes/P1-exit-measurements.md` §5 does not list them. Noted in the
   reproduction section of the new report.

## Performance quick fixes

Issues #302, #303, #309 and part of #306 (ADR-0071). Defaults implemented; none blocks the PR.

1. **QLever's default sizes are for an assumed server** of 8 cores and 32 GB that also runs
   PostgreSQL and the `lae` processes: 8 threads, 8 GB (4 GB of it cache, 1 GB for one result),
   10,000 cache entries. No production host has been named. They were not benchmarked: the 3M
   index was not loaded again for this change. A larger host should set the `QLEVER_*` variables
   (`deploy/README.md`, "Sizing QLever").
2. **Database pool 10 + 15 connections** for each of `api`, `crdt-ws` and `scheduler`, against a
   stock `max_connections` of 100. With more `api` processes raise `max_connections` first.
3. **QLever's limit is 9.5 s, the API's 10 s**, for each query of autocomplete, search and the
   gazetteer. A shorter limit would free QLever sooner but refuse more broad searches until #304
   and #305 make them cheaper.
4. **`nice` on Linux.** With autogroup scheduling on (the default on Debian and Ubuntu), a nice
   value counts only within one session, so a rebuild run by `lae-scheduler` is not lowered
   against `qlever.service`; `deploy/README.md` gives the `sysctl` that changes it. The smaller
   number of workers works everywhere. Not verified on a Linux host.

## Performance spike

Measurements for #304, #305, #306 and #318 (`docs/spikes/2026-12-perf-qlever.md`); no product code
changed. Two points need the owner's confirmation (owner-questions B47); neither blocks the PR.

1. **Several words may match across names.** The fast shape stores the words of a record, not of
   each name. Of 12 searches with several words compared, 6 found more records than today
   (2,918 → 2,985 in one, 6,405 → 10,454 in the widest). Keeping today's meaning needs a second
   check of each match against its names; that was not measured. Default: accept the wider match.
2. **Facet counts at 100 simultaneous searches** take p95 1.0 s at 5.3M records on the development
   Mac (page: 109 ms). QLever is then limited by processor time. Meeting 500 ms needs more cores,
   more than one QLever server, or cached counts. Default: show the page first and accept late
   counts under that load; the 500 ms target is met for the 10 clients that the Step 2.20 gate used.

## Autocomplete from PostgreSQL

Issue #304, contract `docs/contracts/2.20c-postgres-autocomplete.md`, ADR-0073. Items 1 to 3 need the
owner (owner-questions B48); none blocks the implementation.

1. **What "p95 < 100 ms with 100 clients" is measured with.** A prototype endpoint in the real
   application, over tables of the full size (ten copies of a 10 % sample), without the context line:
   one word p95 79 to 101 ms with one API process and 58 to 66 ms with two; several words 112 to 121
   and 99 to 105 ms; every word cut short 155 to 159 and 115 to 136 ms. The limit is the Python
   process, about 1,300 requests a second, not PostgreSQL. 100 clients that never pause are far more
   than 100 people typing. Default: the Step 2.20 mix (one word) is the pass line, with one process.
2. **Folding.** Case, accents, apostrophes and punctuation are ignored, and ø, ł, đ, ð, þ, æ, œ, ħ, ı
   and ŧ are read as plain letters. More is found than today. Words of one or two letters are checked
   but not looked up, which is what makes several words fast (p95 48 instead of 267 ms in the
   database); so a query of only such words finds only names that begin with it. Default: accept.
3. **Chinese and Japanese** (2.4 % of the default labels in a sample hold Chinese, Japanese or Korean
   characters). A run without spaces is one word, found by its beginning, as today. Indexing every
   position of such a run would find text inside it; the size was not measured. Default: leave it.
4. **For information: the Go to palette** asks for 10 results of every class and then hides those
   that are not records here. With the full Getty vocabularies loaded, a common beginning can fill
   the 10 with Getty terms, and the palette shows few records or none. It is so today, and the
   contract does not change it. A parameter for local records only would fix it.
5. **For information: Value Set pickers and the gazetteer** still compare accents as typed, so
   `Lodz` finds Łódź in one field and not in another.
6. **Measured at full size** (`docs/perf/autocomplete-postgres.md`): one word p95 84 ms with 100
   clients and one process, so the gate is met. Several words 173 ms (two processes: 114). Missed:
   every word cut short, where §8.1 asks for less than 50 ms with 1 and 10 clients, has p95 77 and
   90 ms (all classes: 218 and 391), because of inputs such as `joh b`. Default: accept.
7. **A parent that is not an entity here was shown before one that is** (settled in the review,
   below). Of several parents the first in alphabetical order is the context, and a parent without
   a row now counts with the `_label` in the document: "Kingston, Kingston" where it was "Kingston,
   Surrey County". The contract allows it (§8.2 class 5). Since the review a parent that has a row
   comes first, and the `_label` of the others is shown only when none has one.
8. **Not verified:** the latency during a sidecar load, a rebuild or many publishes; the deployment
   host; 10M records.

### Review of PR #323 (Fable 5.2, 2026-12-24)

Verdict: **merge, after the orchestrator has read the one change to `backend/src`** (finding 2:
`parent_label` in `lae.search.common`, 16 lines). No defect was found in the write paths, the
locks, the build or the endpoint. The gate of #304 was measured again: p95 89.1 ms (93.0, 88.6,
89.1) with 100 clients and one process, no failure. The missed limit of §8.1 stays missed and has
no cheap remedy (finding 3); B48 and item 6 above cover it with the default "accept".

**Findings.**

1. *(medium, tests; fixed)* **Five guards of the core failed no test.** 28 mutations were run
   against `tests/autocomplete` and the endpoint's tests; 20 were killed by the PR's own tests (one
   by a test that then waits for ever). Survivors, and the test added for each:
   - `write_entity` ignoring `pending` when the names are the same: with another year of birth it
     would mark an entity indexed that has no rows →
     `test_a_pending_row_is_indexed_by_a_publish_of_the_same_names`;
   - `write_entity` ignoring a new class when the names are the same (test 25 says "reclassified",
     but its test changes the parents, not the class) →
     `test_a_new_class_with_the_same_names_writes_the_rows_again`;
   - the typed key not cut to 256 characters (200 typed characters can fold to more) →
     `test_typed_text_that_folds_longer_than_a_key`;
   - deviation 5, the labels among the names read from a source file, and "names from the file"
     of test 42, which only checked the years → `test_a_changed_source_file_keeps_the_labels`;
   - an error of `write_entity` raised as the driver's instead of SQLAlchemy's, so that a publish
     chosen as the victim of a deadlock would fail instead of being repeated →
     `test_a_deadlock_while_writing_the_names_repeats_the_publish`.

   Three survivors stay. The statement limit and `work_mem` set for the session instead of the
   transaction (two mutants) change nothing, because the request's session ends with a rollback,
   which undoes them; `test_the_limits_do_not_stay_on_the_connection` now holds the property
   itself (it fails when a commit is added). `repair --since` excluding the rows of exactly that
   microsecond is not worth a test.
2. *(low, behaviour; fixed, in `backend/src`)* **The context of an entity with several parents.**
   `parent_label` now takes the parents that have an `entity_labels` row first, and the `_label`
   of the others only when none has a row. In a 5 % sample of the full database a parent without a
   row displaced one with a row for 133 of 8,679 concepts that have parents (1.5 %) and 6 of
   152,050 places (0.004 %); in the equivalence run, 73 contexts. For concepts it was nearly always
   an AAT guide term (`<paintings by material or technique>` instead of `Vehicles`), because `<`
   sorts before every letter. The contract's sentence (§2.6 item 6) still holds for an entity none
   of whose parents has a row. The gazetteer uses the same function and gets the same order.
   Tests: `test_parent_label_prefers_parents_that_are_entities_here`, and test 16 with a guide term.
3. *(medium, performance; not fixed, owner item 6)* **Every word cut short misses §8.1**, as the PR
   says: measured again 86.5 and 91.2 ms with 1 and 10 clients (limit 50), 217.8 and 380.2 ms for
   all classes. The time is that of reading every name that has a word with the long beginning
   (`joh`: 160,747 for Person and Group) to find the 60 shortest. Tried: the same statement with
   `shared_buffers` 8 GB in a private PostgreSQL: 340 → 82 ms for `joh b`, 561 → 89 ms for all
   classes (`docs/perf/autocomplete-postgres.md` §3). So the deployment's settings give a factor of
   four and not the limit. None of (a) to (d) of §8.1 touches this statement's cost; looking up the
   short words too was measured slower by the contract. A real remedy is an index in rank order by
   the beginning of each word of a name: a change of the contract, and several GB more.
   `deploy/README.md` now says what `shared_buffers` to give. **The 2 s limit was not reached**: only the 15
   broadest beginnings, all classes: at most 0.82 s with one client, 1.41 s with 8; with 100
   clients of nothing else, 266 of 1,500 got 503 after 5 s at the gate, none from the statement.
4. *(low, script; fixed)* **The equivalence script could have hidden one kind of miss**: an entity
   without any row, when the input has an accent or punctuation, was "folding". It is unexplained
   now. None of the 1,258 lost entities of the run was one, so the result stands; the script was
   not run again. Otherwise its rules cannot hide an entity whose folded names match: such an
   entity is "order" only if the answer is full and nothing in it ranks worse. 270 of the 947
   "order" entities were checked against the rows with other SQL: 58 have 20 better entities
   before them, 212 are ties at the 20th place. The old endpoint ran on a copy of the test
   instance's index with its updates, not on a fresh one: the check is weaker by the names that are
   in neither that index nor the overlay (one entity).
5. *(low; not fixed)* **`audit --repair` can meet a merge in a deadlock.** It sets `pending` for
   several entities in one statement without their `entity_labels` rows; a merge writes two
   entities one after the other. The merge is repeated (`40P01`); if the repair is the victim, the
   command ends with the error and is run again. Only with a `rows_differ` finding, which nothing
   has produced.
6. *(low; not fixed)* **A rebuild of a ready index** sets `building` and drops the indexes at
   once, but an `api` process believes `ready` for up to 5 s: its searches then read whole tables
   until the 2 s limit and answer `LAE-SEARCH-006` instead of `-005`.
7. *(note)* `SELECT … FOR UPDATE` of an unchanged entity writes no row version (test 26), but it
   does write the lock into the row, as the contract's own design does.

**The deviations.** (1) One index scan for all classes gives the same entities and ranks: the best
60 rows of all classes are among the best 60 of each. It differs only where the first 1,000 rows
belong to fewer than `limit` entities; the contract's statement has that bound for each class, this
one for all together. With every class asked for the class term is left out, which is right
because an entity of class 0 has no rows. (2) `work_mem` is the transaction's
(`set_config(…, true)`); at worst 8 × 64 MB for each `api` process. (4) Reading the row first:
a publish that changes no name writes no row; two transactions cannot insert the same new URI,
because each holds the `entity_labels` row first, and the loop also covers a fill that got there
before. (5) and (6) are right: the audit asks for the labels, and the first `started_at` is the
earliest time a batch was read (the migration's, for the first build). The others are as stated.

**Not verified.** The equivalence script was not run again, and not with a freshly built index.
Unloading or pruning a large sidecar dataset, whose rows now go by three cascades (TGN: about 30M
rows in one transaction). A second API process. The frontend. (Checked on the way: a sidecar load
indexes its names in transactions of its own, not inside the load's.)

## Search on flattened triples

Issue #305, contract `docs/contracts/2.20d-search-flattened.md`, ADR-0074. Items 1 to 3 need the owner
(owner-questions B49); none blocks the implementation.

1. **What `/sparql` shows.** The search triples are in the graph `urn:graph:search`. QLever's default
   is the union of all graphs, so without a measure everybody asking for everything about a record
   would get them too (31 rows instead of 14 for one record looked at). Naming the other graphs in the
   request hides them. Measured on 5.3M records: lookups, joins and label filters cost the same;
   records by class 8 → 161 ms; all triples 25 → 810 ms. A query with its own `FROM` can still use
   them. Default: hide.
2. **`ql:contains-word` and `ql:has-word`** in public queries find nothing once an index without a text
   index is live. Nothing in Laertes will use them. Keeping them would cost about 3.5 GB and 11 minutes
   for each rebuild (spike), only for `/sparql`. Default: drop.
3. **The first rebuild.** Stopping the sync worker and the scheduler, rebuilding with the new code and
   then restarting keeps search available; publishes wait in the queue, and delete checks work up to
   5,000 waiting records. The simple way (restart, then rebuild) leaves search at "being prepared" for
   the time of the rebuild. The time is an estimate: 29 min export and 2 min build measured here without
   the Getty data, plus checks and replay. Default: the first way.
4. **For information: what else changes for users.** Accents, apostrophes and special letters no longer
   matter, as in autocomplete (B48). Results of a word search are ordered by the length of the record's
   label. A record deleted a moment ago disappears from the list instead of being shown as "No longer
   available"; the number of results may count it for a few seconds.
5. **For information: scripts where a vowel has two parts** (Kannada, Sinhala, Tamil, Thai, Lao, Bengali,
   Malayalam, Oriya). An unfinished word that ends in the first part of such a vowel misses some
   words (115 of 7,832 prefixes tested). The text index misses them today as well.
6. **The `la` difference of the spike** is explained (contract §0.2): 12 records with İlahiyat or İlân,
   an effect of the spike's simpler rule for words.
7. **Updates cost per operation** (contract §0.2). Replacing one record takes 17 operations today, and
   1.8 s once 250,000 triples have been added; with three operations 0.3 s. The contract
   therefore also combines the events of a batch, which amends ADR-0034 item 7. This is the riskiest
   part of the work and has its own property test.
8. **Not verified:** anything through the API; the Getty graphs beside the search graph; 10M records;
   a Linux server.

### Implementation of the read side (Opus 5.6, 2026-12-24)

What the contract left open or what turned out otherwise; measurements in
`docs/perf/search-flattened.md`. Nothing here needs the owner.

1. **`ADD_HAS_WORD_TRIPLES` is left out of the Qleverfile** instead of set to `false` (§3.6):
   qlever-control takes any value of that option, `false` too, as true.
2. **Some counts without an answer are 200 with `missing`**, also when QLever could not be reached for
   them; 503 only when no count at all is there and QLever is not reachable.
3. **The `aiohttp` client is `lae.net.internal.FormPoster`**; `lae.sync.qlever_client` wraps it. HTTP
   clients are allowed only in `lae.net` (`tests/net/test_no_raw_clients.py`).
4. **`query_words` stays** in `lae.search.common`: the equivalence scripts need the old rule for words.
5. **`test_search_qlever.py` is in `backend/tests/sync`**, beside the fixtures it uses, and replaces
   `test_facets_qlever.py`. By default it takes every 20th of 6,048 searches
   (`LAE_TEST_SEARCH_STRIDE`).
6. **Try again is offered for every error of the results**, not only for `LAE-SEARCH-007` and `-008`.
7. **Backlinks and term usage** still hold their database connection while they wait for QLever: the
   half of test 27 about them belongs to PR 3.
8. **Digits of other scripts are equal to QLever**: `1968` also finds `١٩٦٨`, as before (contract §0.2).
9. **Left as the review of PR #328 left them:** a query of `/sparql` with `GRAPH ?g` (finding 3), and
   the size at which a batch is cut (finding 6).

### Review of PR #328 (Fable 5.2, 2026-12-24)

PR 1 of the contract, the write side. Verdict: **merge.** No defect was found in `combine`,
`render`, the worker, the export, the checks of a new index, the audit or the hiding in `/sparql`.
Nothing under `backend/src` or `frontend/src` was changed by the review; it added tests only.

**What was tried against `combine` and `render`.** The argument is per triple: an update retracts
a triple's subject, deletes the triple or inserts it, in that order, and the last event that does
any of the three decides, whatever the index held. `combine` keeps exactly that last word, and the
four operations run in the order retract, delete, insert. It therefore also holds for subjects
several records write, for a batch sent twice, for a batch that stopped after any operation and is
then sent again whole or event by event, and for a replay onto a later state. On QLever 0.7.0:

- the implementer's test 9 with my seeds 20261224 and 77, 600 histories and 600 arbitrary cases
  each: 27,158 updates, 55,489 triples compared, 2,106 cases also against the model; all equal;
- `test_combine_spellings_qlever.py` (new), seeds 328 and 1224, 300 cases each: histories in which
  all records of a case write a shared node and the first record's URI as a subject (11,007
  triples, single and combined equal); and histories full of lines that are one value to QLever;
- a request QLever rejects (a syntax error, or an integer it cannot hold, in the second operation)
  applies nothing of its first operation.

**Findings.**

1. *(low, tests; fixed)* **Two guards of the export failed no test.** 43 mutations of my own were
   run against the PR's tests: 40 were killed. Survivors: the export deriving the search triples
   from the index form of the lines (one of the mutations the contract names; the PR killed it in
   `lae.sync.events` only), and `search_records` counting every record. Both cannot be reached by
   a record that expands today (a JSON number has no leading zero, a record always has a class),
   so the new `test_search_quads_come_from_the_lines_before_their_index_form` gives the worker
   lines of its own. The third survivor is equivalent: a replay into green that always writes
   search triples differs only for a green without the version, which `check_green` refuses.
2. *(low, older than this PR; not fixed)* **The exception of §2.3 is wider than two spellings of a
   double, and still harmless.** To QLever 0.7.0 these are one value each: `"1"`, `"01"` and
   `"1"^^xsd:int`; every spelling of a number as `xsd:double` or `xsd:decimal`, across the two
   types; a time with and without `.000`; and every date of a year beyond ±9999 (only the year is
   kept). In 600 histories on QLever the combined updates never lost a triple the single ones
   kept, and never kept one that a load of the last versions would not hold; in 42 they kept a
   triple the single ones lost. Both ways of sending can *lack* a triple of the last version (123
   and 149 of 450 histories, in a pool made to provoke it): when one version has two spellings of
   one value on one subject and predicate and an edit removes one, `DELETE DATA` of that line
   takes the triple. That is the diff between lines of contract 1.11, not `combine`; the audit
   reports it and a drift check heals it. A JSON number cannot produce it (one canonical
   spelling); two typed strings can. *Default: leave.*
3. *(low; not fixed, for B49 item 1)* **`GRAPH ?g` in `/sparql` now also answers the default
   graph**, under QLever's name for it. Without the parameters QLever leaves the default graph out
   of `GRAPH ?g`; the contract puts it into `named-graph-uri` ("the same list"), so the records'
   triples appear there too. Leaving it out would make `GRAPH <default graph>` empty instead, which
   works today. The implementation follows the contract. Everything else was confirmed on QLever:
   no pattern, path, sub-query, `EXISTS`, `OPTIONAL`, `GRAPH <urn:graph:search>`, `FROM` or
   `FROM NAMED` reads the search graph when the parameters are sent (they win over the text), the
   sidecar graphs answer (`test_graph_scope_qlever.py`). The caller's own `default-graph-uri` is
   not passed on (by reading: the proxy builds the form itself).
4. *(note)* **The audit's range of IRIs is not a prefix test.** QLever orders IRIs by collation:
   `<U/node/>` to `<U/node0>` also takes `<U/node>`, `<U/node&x>` and the nodes of the same URI in
   another case, and it leaves out a node whose id begins with punctuation. It is exactly the
   record's nodes because record URIs and node ids are lower-case UUIDs (`lae.ids`); the new test
   pins both. A record with a foreign URI would get false "extra" triples, never a hidden miss.
5. *(low, older than this PR; not fixed)* **Drawing the audit's sample is slow at full size**:
   2,000 random records took 211 s, of which about 190 s is `ORDER BY random()` over 5.3M rows
   with their data (4,545 chosen records took 48 s). The nightly 500 will spend about three
   minutes there. Worth an issue; `TABLESAMPLE` or drawing ids first would do.
6. *(nit)* The batch is cut by the summed size of the single updates; the combined text can be up
   to 9 bytes longer than that sum (three separators), against a limit of 4 MB of our own.

**The deviations.** (1) Right: the replay adds and removes records, so the count is comparable
only before it; a run that dies between the check and `replaying` checks again, and nothing writes
to green in between. (2) Right: the index holds index-form lines, so the difference between them
is the difference to send. (3) Accepted: it is the probe's policy. Such an index cannot stall the
queue unnoticed: every round logs `sync_updates_refused` (an error, with status and body) and
backs off up to 30 s, and the lag grows in `/health/ready` and the metrics; writing without the
version would be the worse outcome. The question asked for an old index costs 2 ms at full size.
(4) Right, and tested. (5) Right: the probe uses it. (6) and (7) are honest descriptions of how
the figures were made.

**Measured again** (same machine, shared; index at 471,863 added triples, 94 % of the threshold):

- 900 publishes at 9 a second for 100 s, none failed: publish to QLever p50 0.184 s, **p95 0.352
  s**, max 0.414 s; visible to a query p95 0.337 s. Added triples afterwards: 473,254.
- audit, both graphs: **0 differences** in all 4,545 records changed since the build (11,332
  events, mine included), and 0 in 2,000 other random records; nothing skipped.
- QLever tests locally on 0.7.0: the 20 of sync, rebuild and combine passed, and the five new ones.

**§8.3 row 3 without searches** is acceptable for PR 1: until PR 2 the search beside it is the old
one, whose queries are what #306 is about. **PR 2 owes row 3 with 10 clients searching**, at 90 %
of the threshold, beside rows 2, 4 and 6.

**CI.** This PR adds about 17 s of tests to a job that takes 8 to 14 minutes on `main`; the run
that hit the limit was the runner, not the change. A small PR of its own should raise the
`backend` job's limit from 15 to 25 minutes and add `--durations=25` to see what to split.

**Not verified.** The 983 waiting events (another batch would have crossed the threshold; the
implementer's log agrees with the figure). The export, build and rebuild at full size, and a
full-size rebuild with publishes arriving (the rebuild tests cover it on both graphs, 4 of them on
QLever). The search equivalence of two indexes (by reading: the old queries name only predicates
that do not occur in the search graph). The QLever tests of the vocabulary, search, curation and
bootstrap packages. 10M records, Linux.

### Review of PR #331 (Fable 5.2, 2026-12-24)

PR 2 of the contract, the read side. Verdict: **merge, after the one change of the review under
`backend/src` has been read by someone else** (finding 1). At the size of the test, 5.3 million
records, no defect was found: the answers are right, the gate holds and the figures of the report
were measured again. The defect found shows only on a small index. No finding needs a decision of
the owner.

**Findings.**

1. *(high for a small installation, none at full size; fixed, production code)* **A prefix was slow
   on an index of fewer than about 16,000 records.** `lae/search/index.py::conditions` asked for
   the records of a range of words in one pattern with a filter. QLever 0.7.0 plans that by the
   size of the index: above about 250,000 `ix:word` triples it reads the words in order and takes
   the range; below, it reads by subject and compares every word as text: 0.45 to 1.9 s for each
   prefix not asked before, on 4,000 to 8,000 records. Every search with an unfinished last word
   pays it once per facet and for the page and the total. In the rehearsal of the upgrade (4,288
   records, QLever with 4 threads) all threads were busy with these, publishes took 7 to 10 s to
   reach the index and searches ended in `LAE-SEARCH-008`. No test saw it: the fixtures have a few
   dozen records (fast whatever the plan), the benchmark 5.3 million. Now the condition asks for
   the words of the range first, `{ SELECT ?w WHERE { ?x ix:word ?w . FILTER(range) } GROUP BY ?w }
   ?s ix:word ?w`, which is planned alike at every size: 3 to 5 ms small; at full size within a few
   ms of the first text (`docs/perf/search-flattened.md` §6). Other forms tried and dropped: two
   filters (only one bound is used to narrow, slow at full size), `STRSTARTS` (80 ms small), an
   inner `LIMIT` (no help), `SELECT DISTINCT ?w` inside (slower at full size than `GROUP BY`). The
   contract's §2.6 is amended to the new text. `test_a_prefix_is_fast_on_a_small_index` (QLever,
   6,000 records) fails with the first text and passes with the new one; `check_green`'s own prefix
   query has no `DISTINCT` and was never affected.
2. *(low, tests; fixed)* **Three guards failed no test.** 31 mutations of my own on the read side: 28
   killed by the PR's tests. Survivors: an index with two version triples counted as current; the
   client keeping cookies (the PR's test asked `127.0.0.1`, and aiohttp's jar never keeps a cookie
   of an IP address, so it could not fail); the keepalive of 2 s. Three tests added
   (`tests/sync/test_transport.py`, `tests/sync/test_search_version.py`); all three mutations are
   killed now.
3. *(low, text; fixed)* **`deploy/README.md` said too little about the minutes between the swap and
   the restart.** The old code against the new index answers a search with words with "0 records",
   not with an error; and the old code's sync worker must never be started against the new index
   (it would write the old form of the labels beside the new triples). Both are in the text now.
4. *(low; left)* **Selection by search for the Grid** (`batch/selection.py`) holds a database
   connection while QLever answers and sends no `timeout`. It was so before this PR; #306's rule
   (PR 3) names the reads of a page, not this POST. Worth an issue.
5. *(low; left)* `SearchState.aclose` does not cancel a question for the version that is under way
   at shutdown; the unused `ql:` prefix stays in `lae.search.common.PREFIXES`; the anonymous page
   cache and the counts share 2,000 places, so many different pages can push counts out early.
6. *(note)* **A whole word is matched exactly, an unfinished one by QLever's collation.** So `1968`
   as a last word also finds `١٩٦٨`, and `פון` finds words with the final form of the letter; the
   same as a finished word they are not found. Extras only, never a loss; it is what the
   equivalence report calls "script".

**The queries (§2.6).** Read in full. 28 hostile values of `q` (quotes, backslashes, braces,
`\u0022`, U+FFFF, U+FFFE, NUL, astral characters, 200 and 201 characters) and 17 hostile values of
the facets, the class, the dates and the page against the running API: an answer with a believable
total or a 422 (`LAE-SEARCH-001`, `-002`, `-004`), never an error of QLever, never a result that
the words do not explain. Page 500 of five searches twice: the same, in order, no record of page
499. Independently of the index (§6 of the report): three samples of 300 records from PostgreSQL,
about 6,000 searches each: no record missing, none too many, none inactive, no count wrong; the
totals of the 15 classes equal PostgreSQL's; the index has 5,318,151 records, as many as are
active; the one deleted record has no triple; no search triple is outside the search graph and no
Getty term has one. Folding: `nicolá` = `nicola`, `łódź` = `lodz`, `œuvre` = `oeuvre`, `straße` =
`strasse`, `İstanbul` = `istanbul` = `ıstanbul`, `nº` = `no`. QLever honours `timeout` (50 ms: 429
after 52 ms) and refuses one above its own.

**The endpoints, the client, the callers.** By reading and by the mutations above: the limits, the
gate of 4, 2 s per facet, 5 s in all, `missing`, the cache by generation, one flight per query,
`LAE-SEARCH-007` and `-008`. The client is the only `aiohttp` in the code and is in
`lae.net.internal`. The Grid's selection by search equals all pages of the search for four
searches (8 to 72 records) and refuses 1.25 million with `LAE-BATCH-003`. The e2e specs were not
run locally; CI ran them green on the PR's head and runs them on the review's.

**The text index is gone**: no `ql:contains-word`, `ql:has-word` or `TEXT_QUERY` under
`backend/src` or `deploy`; `QLEVER_VERSION` is 0.7.0; qlever-control's source confirms deviation 1.

**The equivalence script is sound.** It holds the new search to the new rules strictly (total,
set, order of the first 500) whenever the last word is Latin or digits, and allows "script" only
for another script. One hole in theory: a record lacking from a search in another script whose
total is higher would be classed "script"; the only such search of the run lacked nothing. By hand
against the stored JSON: 45 of 45 "lost by folding" are right to be lost (the old index split
words at a decomposed mark: "Käthe" gave "the"), 12 of 12 "lost by digits" likewise (chemical
formulas with subscripts), 125 of 125 "gained by folding" and 234 of 234 "gained across names"
obey the new rules, and none of the 234 has the words in one text. The effects of the collation
(finding 6) are acceptable.

**Measurements**: `docs/perf/search-flattened.md` §6. The gate with other searches, before the
fix: 10 clients 75 ms page and total, 243 ms counts (limit 500 ms), nothing failed or missing;
after the fix, on a busier machine (load 7 to 15): 87 and 258 ms. The two shapes that ran out,
cold: 10 clients "class only" 101 ms and 310 ms at most; 100 clients 465 and 702 ms p95. A short
storm on the PR's head on a busy machine (load 11 to 19; 1,320 publishes at 11 a second, 10 clients
searching): publish to QLever p95 0.70 s, a search for the new word finds it p95 0.59 s after the
response, 264 of 264 found; the searches beside it p95 449 and 779 ms, against the implementer's
149 and 417 on a quiet machine. **The run at 90 % of the threshold is not owed**: the one at
108 % passed, and the cost grows with the number of waiting events.

**The deviations.** 1 accept (checked in qlever-control). 2 accept (tested both ways; a page of
counts with some missing is more use than a 503). 3 accept. 4 accept (only the equivalence scripts
call `query_words`). 5, 6, 7 accept. 8 accept: `tests/api/test_connection_release.py` of PR 3
covers backlinks and term usage; the search half is killed by a mutation. 9 accept. 10 accept, see
above. 11 accept; measured here. The commit "x" goes with the squash. A deviation of the review:
the text of the prefix condition is not the contract's first one (finding 1; contract amended).

**The upgrade (`deploy/README.md`, "Search and the index") is right as written**, rehearsed on
4,288 records from the old code (6ec4078, text index) to this branch: publishes before, the old
worker stopped, 10 publishes waiting, `lae qlever rebuild` with the new code (10 s; the waiting
publishes are in the new index), the old API still answering (word searches 0 records, classes
right), restart with the new code: the same totals as before, a new word found, the new worker
drained its events, `lae qlever audit` over all 4,288: none differs. What can go wrong on a real
instance: the rebuild needs `LAE_QLEVER_REBUILD_PORTS`, the token, the data directory and the
sizes in its environment; `uv sync` and a new frontend build are needed (the old frontend shows no
counts); every API process must be restarted, and with two of them `LAE_SEARCH_FACET_SLOTS` should
be 2; while the index is built (33 to 43 minutes at 5.3 million) delete checks are refused once
more than 5,000 records wait; disk for the export and a second index, memory for two servers; a
live index the control script does not manage is stopped by hand afterwards; going back leaves
search unavailable until the old index is live again.

**Checks.** Merged with `main` (871674d; one conflict of imports in a test). ruff and mypy clean;
the backend packages search, sync, batch, api, net, sparql, vocab and deploy: 2,125 passed. On
QLever 0.7.0 locally: the 26 of search, sync, graph scope and combine and the 6 of the rebuild.

**Not verified.** The upgrade at full size, with the sidecar graphs or with the scheduler running;
a caller going away under uvicorn (unit test only); the e2e specs locally; a storm and a
100-client run on a quiet machine after the fix (the machine was never quiet; the fix changes the
prefix shapes by a few ms at most on a cold index); 10M records, Linux, `in-memory-compressed`.

## Issue #179

Contract `docs/contracts/1.8d-room-batching.md` (batched writes for `crdt-ws` rooms), ADR-0075.
Items 1 and 2 need the owner (owner-questions B50); neither blocks the implementation. The figures
come from a throwaway prototype on a shared, busy machine (load average 33 to 64), mostly from
single runs. They compare designs; they are not what an idle machine would show.

1. **Check once per batch?** Every update is checked by projecting the whole draft (issue #215,
   B17). That took 0.04 ms on a small record, 2.3 ms on the largest institutional corpus record and
   18 ms on the largest LUX record (idle, from contract 1.8b: at most 0.09, 1.1 and 7.8 ms). So on
   large records the check is the limit, not the database.

   | Record and rate | Behind after 8 s, check per update | Check per batch |
   | :-- | --: | --: |
   | institutional, 500/s | 15.9 s | 0.14 s |
   | largest, 200/s | 34.6 s | 0.05 s |
   | largest, 500/s | not run | 6.9 s |

   The price: a batch in which one update breaks the draft and a later one repairs it would be
   accepted, and other editors' browsers would hold the broken state between two messages. Stored
   drafts would still always be readable, because a batch is stored whole. A failed batch would have
   to be checked again one by one. People and well-behaved agents do not reach these rates: an agent
   call makes one update. A person typing beside a flooding agent waits about 0.2 s either way,
   because users take turns. *Default: keep checking every update.*
2. **The row bound** (5,000 updates or 16 MiB, B44). A faster room reaches it sooner: every 10 s at
   500 updates a second, every 25 s at 200. Each time all its editors reconnect, which takes about a
   fifth of a second and loses nothing. In the prototype's run of 30 s at 500/s (two reconnects) the
   largest delay was 0.26 s. Three people typing fast reach the bound in about three minutes, as
   before. *Default: leave it.*
3. **For information: frames read ahead.** Batching works only if a socket is read ahead of its
   writes; with the old way of reading, the prototype was still 6.2 s behind at 500/s. So updates
   that a client sent behind a refused one may have been read already. They are dropped, and the
   result is the same as today, when they stay unread.

### Review of PR #342 (Fable 5.2, 2026-12-24)

Verdict: **merge, after the orchestrator has read one change in `backend/src`** (finding 1; 32
lines added and 6 removed in `lae/crdt/rooms.py`). The design holds against contract 1.8d: all 17 invariants and every
row of §4 were checked in the code and attacked; nothing was found that loses, reorders or shows an
update that was not stored. No owner decision is needed for the merge. Finding 2 is not from this
PR, is the same on `main`, and should be raised to the owner on its own.

**Findings.**

1. *(low, `backend/src`; fixed)* **A writer task cancelled before its first step settled
   nothing.** `Room._drain` settles what waits in its last lines. A task that is cancelled before
   it has run executes no line of its coroutine, so its updates were never settled, and the room
   kept the finished task as its writer: every later update of that room waited for ever too
   (sockets stayed open, the RPC hung). Reproduced with the real manager. Nothing in the product
   cancels that task, and at the end of the process everything is cancelled together, so this was
   not reachable; but invariant 13 says "whatever happens", and a room that neither stores nor
   refuses is the worst way to fail. Now the task has a done callback (`Room._writer_ended`) that
   closes the room and settles what is left with `RoomClosedError` (nothing was attempted) when
   `_drain` did not get to it; `_drain`'s last step is a method of its own (`_leave`) that takes the
   waiting updates one by one, so the callback can also finish it if it raised half-way. Cancelling
   the writer at 43 other points of a batch (after 1 to 150 turns of the event loop, 14 updates of
   a socket and an RPC user waiting) always settled every update once, stored a prefix per user,
   and the reopened room replayed exactly the rows.
2. *(medium, not from this PR; issue #345)* **Two crafted updates make a draft impossible to
   open, on `main` as well.** `is_integrated` asks yrs what of an update the document lacks, and yrs
   gets that wrong for clocks of 2^31 and more: a struct more than 2^31 ahead of its client's clock
   is integrated with a gap, at 2^32 − 1 the state vector wraps to 0, and clocks of 2^32 and more
   are read modulo 2^32 (Yjs keeps all of these pending for ever). So the server accepts and shows
   what no browser shows. Worse: a struct at clock 2^32 − 1 followed by one at clock 0 for the same
   made-up client both pass the check and are committed; the live `Doc` then panics while it tells
   its update observer (the shadow has none, so the check cannot see it), and from then on
   `Doc.get_update()` panics for that document: the compaction check at load raises out of
   `InMemoryRoomManager.open`, so the draft cannot be opened, validated or published. Discarding it
   works, and a new draft opens. The sender needs `edit_draft` on that record; no browser makes
   such bytes. With batching nothing changes in kind: the same update is accepted or refused alone
   by the same function; other users' updates in the same batch get `RoomFailedError` (stored and
   replayed; their sockets reconnect), where on `main` their sockets were closed at the same
   moment. It does not have to be fixed before this merges, but it should be before Step 3.6. The
   fix is to refuse an update with a clock of 2^31 or more, read from the bytes; that needs a walk
   over the structs (the state vector cannot tell), so it was not done in the review. Details and
   the table of cases are in the issue.
3. *(low, tests; fixed)* **Three mutations of the core were caught by no test of the behaviour.** 63 were run: the 25 of
   contract §6 and 38 of the review, each against `test_batching.py` and the review's traffic tests
   and, if nothing failed, against all of `tests/crdt` and `tests/publish/test_concurrency.py`.
   All 25 of the contract die in `test_batching.py`, as the PR says. Of the review's, three
   survived and now have a test: dropped updates costing their user a turn (deviation 2 had no
   test) → `test_dropped_updates_do_not_cost_their_user_a_turn`; `Room.attend` not raising what its
   socket's update met, so that a failed batch of socket updates alone left the other sockets in a
   closed room until the next sweep → `test_a_failed_batch_of_sockets_alone_retires_the_room`; no
   yield after a slow check → `test_the_writer_yields_after_a_slow_check`. Four survivors are
   equivalent and stay: an update enqueued for a socket that closed while its reader waited (it is
   dropped unchecked either way), the refused member settled before the accepted ones (no `await`
   lies between), `_settle` without its "already settled" guard, and `Room.write` without its
   early `RoomClosedError` (the writer answers the same).
4. *(note, tests)* **The frozen check clock hides nothing in the product.** `test_batching.py`
   freezes the clock that times the checks, so in those tests the writer never yields inside a
   batch and a batch never ends on `BATCH_CHECK_SECONDS`. With a clock that makes every check take
   3 ms, 55 of its 57 tests pass unchanged; the two that fail count batches
   (`test_waiting_updates_are_written_in_one_transaction`, `test_cancelled_writers_are_still_written`),
   which is what the frozen clock is for. The review's traffic tests run with the real clock and
   with the slow one.
5. *(note)* **What the answer to a step 1 proves, and what it does not.** It proves that every
   update the socket sent before it was either stored and applied, or the socket is being closed
   (then there is no answer). It does not cover an update that was dropped without closing: one
   that is incomplete before the client's own step 2 (contract 1.8b §2.3), one sent by a read-only
   socket, one dropped for maintenance. That is as on `main`. `RecordSession.whenSaved` asks only
   when the provider is synced, so the first case needs a step 1 sent between a live edit and the
   client's step 2 of the same connection; not changed here.
6. *(note)* `InMemoryRoomManager.apply_update` retries once after `RoomClosedError`, also when the
   room was closed by a discard: the update is then written to a new draft at the next epoch. As on
   `main`; with a queue more callers can be waiting when it happens. Contract §7 item 7 tells Step
   3.6 to compare the epoch first.

**The six deviations of the PR.** All accepted. 1 (an update that would take a batch over 1 MiB
waits for the next one): the statement stays at 1 MiB unless one update is larger; that one is the
first of its batch and is always taken, so nothing starves or loops (five updates of twice the
bound are written in five batches). 2 (dropped updates cost no turn): fairer than the contract's
wording, now with a test. 3 (the counters include the batch being written): what an operator
wants. 4, 5, 6: scaffolding, a real bug in a test helper, and wording.

**What was checked, and how.**

- *The order.* `_collect` checks each member alone on the shadow after the members before it;
  `_write_batch` commits them in one transaction of two statements, calls `_persisted` once, then
  applies and appends to the lineage member by member without an `await` up to `last_update_id`,
  then settles. A refusal ends the batch, the shadow is rebuilt from the lineage and the accepted
  members, and the refused sender is settled after the commit (`1011` if the commit fails). The
  only `await` inside a batch before the commit is the yield after a slow check; there the lock is
  held, the `Doc` is untouched and a snapshot is whole. `closed` changes only under the lock or in
  the writer itself.
- *One lineage.* Every `Doc(`, `apply_update`, `get_update` and `merge_updates` under `backend/src`
  was read again: the live apply is in `_write_batch` only, the shadow in `_check`, and nothing in
  the write path merges or rebuilds except the replay after a refusal.
- *The statement.* The ids are drawn over the input in order inside the materialized `members`,
  so id and bytes are paired before anything is inserted; `last_update_id` is a scalar subquery and
  is not drawn again when the `UPDATE` waited for the row (tested by the PR). A room has one batch
  in its transaction at a time (the room lock), a retirement and its compaction wait for that lock,
  and a load takes the draft row `FOR UPDATE`, which a batch in flight holds. The ids of a batch
  are drawn before the draft row's lock is taken, so two writers of one draft could commit ids out
  of order; that needs two `crdt-ws` processes on one database, which loses updates whatever the
  order of the ids (`lae.crdt.instance`).
- *Sockets.* 150 seeds of random traffic on three sockets of two users, each with the real and the
  slow clock (`test_batching_traffic.py`, 452 tests): updates, step 1s and awareness mixed,
  `BATCH_UPDATES` from 1, 2, 5, 128 and `CONNECTION_UPDATES` from 1, 2, 7, 64. Every answer to a
  step 1 held every update its socket had sent before, stored and applied when the answer was made;
  every socket's rows were in the order it sent them. With one refused update per run: what its
  socket sent before is stored, nothing it sent after, no step 1 behind it is answered, the same
  user's other socket loses nothing. Ejection while the writer is inside a batch, and a retirement
  between the updates and the step 1.
- *Fuzz with other seeds* (first seed 342179, `-n 6`, 13 minutes at a load average of 15 to 32):
  40 mixed runs of 500 updates, 150 crafted-heavy runs of 60 and 30 honest runs of 500 (18,204
  accepted writes, 1,208 retirements, 3,907 unloads, 30 drafts frozen), and 100 burst runs of 500:
  2,685 bursts, 51,181 updates enqueued, 17,575 written in 10,468 batches, 60 % of them in batches
  of two or more, 153 failed batches, 1,215 retirements, 3,811 cancelled callers. **0 failures in
  320 runs.**
- *Suites.* On the branch merged with `main` (`5d96c3c`), with the changes of the review:
  `tests/crdt`, `tests/publish/test_concurrency.py` and `tests/api/test_metrics.py`, `-n 6`: 652
  passed, 6 skipped (the benchmarks); the real `y-websocket` test and the offline-edit test of
  `tests/crdt/test_server.py` are among them (`frontend/node_modules` installed); `ruff`,
  `ruff format --check`, `mypy src` clean.

**Measured** (`scripts/load/room_updates.py`, real `lae crdt-ws` from the branch with the review's
change and from `main` at `871674d` on a database of its own; three runs per line, medians, ms;
load average 3.7 to 6.8 during the runs, read before and after each). Every run ended with all
documents equal and complete, and the generator was never more than 6 ms late.

| Line | Branch | `main`, alternating | Limit |
| :-- | :-- | :-- | :-- |
| R1, small, 5/s, 20 s | delay p50 5.4 (4.9 to 5.7), p95 6.9 | p50 6.6 (5.1 to 6.8), p95 8.2 | p50 ≤ `main` + 1 = 7.6; p95 ≤ 30 |
| R4, small, 500/s, 8 s | convergence 3.2 (2.9 to 3.2), p95 3.1 | | ≤ 500; p95 ≤ 250 |
| R6, small, a person at 5/s beside 495/s | the person's p95 3.6 (3.2 to 8.0) | | ≤ 100 |
| R6, institutional, the same | the person's p95 8.5 (7.7 to 19.3) | | ≤ 200 |
| R8, largest, a person at 5/s beside 195/s | the person's p95 86.2 (86.0 to 88.1); the agent ends 6.7 s behind | | ≤ 300 |
| R9, largest, 50/s, 10 s, first three runs | convergence 19.9 (18.8 to 21.4) | 21.3 (20.9 to 21.4) | ≤ `main` + 20 % = 25.5 |
| R9 again | 20.4 (19.9 to 21.1) | 21.4 (21.0 to 21.6) | ≤ 25.6 |

All met. An earlier attempt at R1 and R4 with the load average at 5 to 13 met them as well.

*R9's margin is real.* The convergence there is one check of the largest record (about 20 ms).
The branch was below `main` in four of six alternating pairs here (0.1 and 0.4 ms above it in the
other two) and in all three of the implementer's; about half of its batches hold two updates (275 to 287 batches for 500 updates),
which saves a commit. The line is 5 ms away.

*T1's margin is thin, and it is not this PR's.* `LAE_BENCH=1`, load average 4.1 to 5.8, the check
alone, branch twice / `main`: small record p50 0.396 and 0.362 / 0.397 and 0.401 ms (limit 0.5);
largest p50 11.72 and 11.69 / 11.55 ms (limit 12), p95 12.30 and 12.29 / 12.19 ms (limit 20). T2:
94 to 98 % and 70 to 74 % of the unchecked rate (limits 90 and 50). The check is the same code on both
and costs the same; on the largest record its median is within 4 % of the limit on `main` too, so
T1 can fail on a slower or busier machine whatever this PR does.

*Where the gain shows depends on the machine.* At a load average of 3.7 to 4.9, `main` also keeps
up with 1,000 updates a second on a small record (8 s, two runs each, alternating): convergence
2.3 and 6.7 ms against 1.7 and 1.7 ms; what differs is the delay, p95 53 and 34 ms on `main`
against at most 2.8 ms. (The implementer measured `main` 6.4 and 2.6 s behind at that rate with
the load at 5.5 to 10.8.) At 2,000/s for 6 s (load 4.4 to 5.6) `main` ended 0.78 and 0.88 s
behind with a delay of 1.1 s (p50) and 2.5 s (p95); the branch converged in 1.8 and 1.9 ms with a
delay of 1.8 ms (p50) and 97 to 138 ms (p95, from its two retirements at the row bound in 6 s).
`docs/spikes/P1-exit-measurements.md` §3 says so now.

**Not verified.** A kill before the commit has no test of its own (the transaction makes it "none
of the batch"; the kill between commit and apply has one). The freeze bound was read, not tested
with a batch (the tests of #226 cover it for single writes, and the function is shared). No browser
was used: the Publish dialog's reliance on the step 1 answer was checked on the server side only.
The 1,000/s and 2,000/s comparisons are two runs each. The rest of the backend suite, the frontend
and the e2e tests were left to CI. Its `frontend` job failed on this branch while it held `main`
between `0224e3f` and `8ebe8ca` (three tests of `src/search/SearchPage.test.tsx`, fixed on `main`
by #353); `backend` and `e2e` passed on the review's code.

## Issue #345

Updates with clocks yrs cannot hold. Contract 1.8b §3 items 14 and 15, ADR-0078. Item 1 was
owner-questions B51 (answered 2026-12-24: read-only, without the harmful change, as built).

1. **Stored drafts with such rows.** They open read-only, without the refused rows and with
   everything that does not rest on them. The alternative was an error for the whole draft. Such a
   row can only have been sent on purpose. The rows stay in `crdt_updates` until the draft is
   published or discarded, and `stored_update_refused` names them in the log.
   *Review:* "everything else" was too strong. A co-editor's row that names a struct of a refused
   row is refused with it (it holds the same clock as an origin), and a row that rests on that one
   stays pending in yrs: neither is shown or published, and the second is not logged. A browser
   with its own copy of the epoch can show more than the server holds. The reviewer agrees with
   read-only all the same: an error would take all co-editors' work, read-only takes only what was
   built on the harmful change, and the person who publishes sees the server's document after a
   reload. No such draft is known to exist (nothing was deployed before the fix).

2. **Still open: deep nesting can end the process** (issue #362; the review confirmed it through
   a room, and one update of 433 KB is enough for the nesting; the owner deferred it on
   2026-12-24)**.** About 50,000 shared types nested in each other
   (480 KB), then a delete of the outermost, overflow yrs's stack in its recursive delete; 5,000 are
   fine. The projection refuses nesting beyond 64 levels, but only under the root `record`: under
   another root type nobody sees it, and it can be built over many updates. It needs `edit_draft`
   and intent. A fix would be to refuse updates that write to any root type other than `record`, or
   to count depth across updates. Not done here.

3. **What a report to yrs would say** (nothing was filed; yrs 0.28.0 through pycrdt 0.14.13):
   - `Update::integrate` computes `local_clock as i32 - id.clock as i32`. From 2^31 + 1 on, a block
     with missing predecessors is integrated, and the state vector covers the gap. A block at
     2^32 - 1 followed by one at 0 makes `encode_diff` panic (`store.rs:234`).
   - Var-uints larger than 32 bits are cut without an error (2^32 is read as 0, 2^35 as 8).
   - An update that lists a client twice with overlapping blocks is integrated as written and
     corrupts memory. Yjs keeps the second list only.
   - `Any::decode` and the deletion of nested types recurse without a limit.
   - Legacy JSON content (ref 2) reads one string more than its length says.

4. **Yjs may still disagree with yrs on crafted updates with ordinary clocks** (known, contract 1.8c
   §9). A replay of accepted fuzz updates in Yjs 13.6.33 showed cases in which Yjs throws or keeps
   something pending that yrs integrates. Browsers do not write such updates.

5. **Seen on the way, not changed** (issue #363)**:** `InMemoryRoomManager.stop()` can wait forever if it cancels the
   sweep at the moment the sweep waits for a room's task to end, because `Room.shutdown` swallows
   the cancellation. The window is short (an idle room evicted during a shutdown). *Fixed
   2026-12-24 (ADR-0085); a database that no longer answers cannot hold up a shutdown either.*

6. **Found in review, fixed: a state that yrs wrote was refused at the next load.** A Yjs client
   that inserts inside a surrogate pair (`text.insert(1, "x")` on two emoji) sends updates the
   room accepts. yrs then writes one half of the pair as an empty string in `get_update()`. The
   walk refuses an empty string, so after the unload compaction the draft opened frozen for good.
   On `main` it stayed editable. The stored state is now walked as yrs writes it (contract 1.8b
   §3 item 15). The editor itself counts code points and cannot do this; another Yjs client (an
   agent) can. In some 28,000 updates of random Yjs sessions, replayed as a room would accept them, an
   empty string was the only thing in yrs's own states that the walk refused. Not changed: yrs and
   Yjs then read such a text differently (yrs keeps the whole emoji, Yjs two replacement
   characters); that is older than this issue.

7. **Found in review, not changed: two shapes pass that Yjs throws on** (issue #364)**.** An integer value above
   2^53 (`Integer out of Range`) and a subdocument whose options are not an object. yrs accepts
   both, and Yjs 13.6.33 throws when it applies the update itself. The state yrs then writes holds
   both in a form Yjs reads, so a browser that connects afterwards gets the document. What a
   browser that was connected does with the update it cannot read was not tested. This is the
   known class of item 4. *Fixed 2026-12-25: both are refused (`4400`, `LAE-CRDT-006`; contract 1.8b
   §3 item 14). The test applies what the walk accepts, and the integers it refuses, with the
   browser's Yjs (`backend/tests/crdt/test_yjs_reads.py`). A stored row with either is left out
   and the draft opens read-only, like the rows of #345.*

## Issue #359

The same classification twice, a local copy of an external concept included (owner question B52;
ADR-0079). Measured by reading the UAT database (a sample of 3M LUX records with the records they
refer to), with SELECT only.

1. **How the owner's case arises.** The title's type "preferred terms" is the local record
   `…/id/01a2a3e7-fb04-75fb-8ff6-b44cf2ebd645`, whose `equivalent` names `aat:300404670`, a Wikidata
   item, and two LUX and Peabody addresses. "Primary Name" is the curated label of `aat:300404670`
   in `vocab:work_title_types`. The guess in the report was right.
2. **Warning or error?** In a random sample of 20,754 records, 177 of the 16,321 type lists of
   names and identifiers with two or more entries repeat an address; none of the lists of the
   record's own types, its materials or its statements' types does. No list there repeats a concept
   through an `equivalent`, and no two concept records of the whole instance share one. In a second
   sample 146 of 21,347 records (7 in 1,000) have a repeat. So an error for repeats through an
   equivalent would have blocked nothing in those samples, while an error for the same address
   would block those 7 in 1,000. One severity for both was chosen because a later edit of a
   concept's `equivalent` can make a repeat in records nobody touched. This also answers B8 (should
   imported duplicates be reported?) for lists of concepts: they are, at validation, though no
   sweep over all records exists yet.
3. **Local copies elsewhere.** The primary name rules (the warning of `HumanMadeObject.ttl`, the
   derived label) and Value Set membership compare the AAT address only. Before this change a user
   could satisfy them by adding Primary Name beside the local copy; now they remove the local copy
   first. Counting local copies there would change the derived labels of loaded records, so it was
   not done here. *Answered 2026-12-24: local copies count everywhere ("Issue #368"; not built yet).*

## Issue #360

The card's texts in the user's language, and links to authority records (owner question B53;
ADR-0077 items 8 and 9). Measured by reading the UAT database (a sample of 3M LUX records with the
AAT, ULAN and TGN sidecars), 2026-12-24.

1. **Languages known only by `equivalent`.** Of 34,077 names with a stated language (1 % sample of
   the records), 16,262 have a `notation`, 15,983 have none but an `equivalent`, and 1,832 have
   neither (in a smaller sample, the concept "und"). `language_tag` reads the `notation` and the
   concept's own id, so the second group is in `entity_labels.labels` under `und`, one name for all
   of those languages. `is_primary_name` has the same gap: a loaded record's Primary Name type is a
   record here with `equivalent` aat:300404670, so the first name of a language stands for the
   primary one. The card corrects both when it reads. Doing so in the shared functions changes
   what publish, the bulk load, autocomplete, `lae relabel` and the browser's copies
   (`crdt/derivedLabel.ts`, `crdt/langtags.ts`) produce (contracts 1.19a and 1.19b), and needs the
   rows computed again. *Default: not done.*
2. **What the order changes.** For 352 entities (up to 70 each of six classes), the name on the card
   differs from the one before for 18 with an English browser, 92 with a French and 91 with a German
   one. With French or German most are a name without a language in place of the English one ("Hazard,
   Paul, 1878-1944" for "Paul Hazard"). With English some are better ("Dubrovka" for the name in
   Cyrillic) and some worse: a name without a language wins over the main name in a language the user
   did not ask for. In a sample, 17 % of ULAN and 2.5 % of TGN entities get another name for an
   English-speaking user for that reason, in ULAN mostly the same words in the other order ("Beate
   Knapp" for "Knapp, Beate"). *Default: the owner's order as given, on the card only.*
3. **Time.** The endpoint's function on those 352 entities, on a busy machine (load average 15): p50
   0.8 ms before and after, p95 1.2 ms before and 2.4 ms after; on the 30 records with the most names
   of a sample, p50 1.1 and 3.6 ms, p95 1.3 and 5.2 ms. The difference is reading the names of the
   records. Without HTTP and authentication, which did not change.

*Items 1 and 2 answered 2026-12-24: the order holds everywhere, and `equivalent` is resolved
everywhere ("Issue #368"; not built yet).*

## Issue #361

Existing values before empty entry fields, ADR-0081. Its one item was owner-questions B55.

1. **Values behind "Add details".** The rule orders the fields a person sees; it does not bring out
   hidden ones. Only one slot of a visible section is `advanced` (`gender` of `Person`), but whole
   sections are (Relationships, Events, Ownership and Location, Rights). Options: (a) as now; (b) a
   field with a value is always shown, with the button for the rest, which lengthens the form of a
   rich record; (c) the button says how many fields behind it hold a value. **Default: (a)**, as
   what is `advanced` was decided per profile. (c) is the smallest change that hides nothing.
   *Answered 2026-12-24: (c), "the count" (issue #373).*

## Issue #368

One language order everywhere, and concepts recognised through `equivalent` (contract 1.19c,
ADR-0082). The owner's answers are under "Answered 2026-12-24 (owner-questions B53)". What is left
is owner-questions B56; every item has a default and none blocks the work. *Items 1, 2 and 4
answered 2026-12-24: the defaults stand; 3 and 5 are open.* Measurements: contract
§0.2 (UAT database, a sample of 15,270 of 5.3M records, and lines from the start of the Getty
files, 2026-12-24).

1. **What is primary in AAT.** AAT types exactly one name per concept as preferred (300404670), and
   it is English. It also marks names as Descriptor or Alternate Descriptor, per language. Options:
   (a) the best term of each language is primary: 300404670, else Descriptor, else Alternate
   Descriptor, else the first; (b) only Descriptors: French has one for 469 of its 1,864 concepts in
   the sample, as its terms are mostly Alternate Descriptors; (c) strictly 300404670. The shown name
   changes for a French user for 1.8 %, 24.6 % and 31.9 % of the concepts, under (b) and (c) mostly
   from French to English. **Default: (a).** ULAN and TGN have one name typed 300404670 (99.9 % and
   90.4 % of entities) and are read strictly, which keeps "Knapp, Beate" from becoming "Beate
   Knapp".
2. **Library headings.** LUX gives a person or work both an English name and a heading without a
   language, and marks both as primary. The order puts "no language" before English, so a user who
   reads neither English nor the record's other languages sees the heading: 10.6 % (French) and
   11.0 % (German) of the records change, 0.4 % for English. Users who add English to their stored
   list see the English name. **Default: the order as given.**
3. **What pickers offer.** A Value Set lists the AAT term, and a value that is a local copy of it is
   shown as that term. Listing the copy as well would offer the same thing twice. Autocomplete finds
   records, so it finds both. **Default: as now.**
4. **English in a stored list.** Browsers put English at the end of most lists, so there it is only
   the backstop. A stored list was made on purpose. **Default: taken as written.**
5. **`LAE-SHACL-003`** was silent on loaded objects because their types were not recognised. With
   recognition it holds for 162 of 2,874 objects (5.6 %). **Default: a warning, as it is now**, to
   be accepted when such an object is next published.

Settled in the contract without a question: a name counts for each of its languages, not only the
first (*Paracryphiaceae* has six, and "angiosperms", which has none, is also marked primary);
`equivalent` is followed one step; facets of the same concept are merged when they are read, so a
record that holds both a concept and its copy is counted twice in that value; an edited language
concept reaches the stored labels within a day.

**Implementation notes, PR 1 (resolver).** None needs an answer from the owner.

- *Where the list lives.* `RECOGNISED`, `RecognisedConcepts` and `load_recognised` are in
  `lae.vocab.recognised`, not in `lae.vocab.equivalents` as contract §2.2 has it: `lae.labels` needs
  the pure functions of the one, and the other needs the language table of `lae.labels`, so one
  module would import itself. The constants for the EDTF datatype and the provenance activity
  moved there, and `lae.validation` takes them from it.
- *Unique identifier types.* The contract names one; Laertes ships two (accession number 300312355,
  system number 300435704), and `lae.curation.clone` reads them from the flags of the installation's
  Value Set, not from a constant. Both shipped ones are in the list. An installation that flags
  another type is not covered by it, so place 12 of §3 should use `load_equivalents` for a clone.
- *The index has `fastupdate = off`*, which the statement in contract §2.2.3 does not. With GIN's
  default, each new version of a concept record waits in an unsorted list that every lookup reads
  whole until the next vacuum. Measured on the 157,574 concepts of the test database (a copy, load
  average 45 to 50): p50 / p95 of the lookup 35 / 42 ms right after a bulk load and 14 / 18 ms after
  2,000 updates with the default, against 1.4 / 1.9 ms in the same state without the list. The bulk
  load took 3.0 s either way. The limit of §8 is 5 ms.
- *Never-published concepts.* The contract counts only published data. `load_recognised` and
  `load_same` do. `load_equivalents` (#359) also reads the row of a concept that has never been
  published, which can hold the `equivalent` of the template it was made from. Its tests insert
  such rows and the contract keeps them unchanged, so it was left as it is. Today that affects
  only the warning `LAE-RULE-006` and the pickers. PR 6 should add `version > 0` there before more
  places use it, and change those tests.

**Implementation notes, PR 2 (names).** None needs an answer from the owner; items 1 and 2 are
where the contract is silent.

1. *GeoNames and Wikidata.* The table of §2.3 names ULAN, TGN and AAT only. Read as for records,
   a GeoNames place would keep its one main name, in the local language, and lose "Cologne" for
   "Köln". So `sidecar_names` lets every name of these two count, the main one first within a
   language, which is what their rows hold today.
2. *The language of a title* (`lang` in the reader). A name now has several languages, so
   `label_language` takes the reader's languages and gives the one they asked for; it gave the
   alphabetically first, `de` for an English reader of "Paracryphiaceae".
3. *AAT in one order.* The terms of a concept are put in the order of §2.3 and all count. The first
   of a language is then its best, and the default label follows without a rule of its own. It is
   the term typed 300404670 also where a British one sorts first: "antechoirs", not "fore-choirs".
   `lae relabel` works from the stored labels and would give "fore-choirs" back until PR 3.
4. *The draft's own `_label` in a bundle.* `crdt-ws` derives it from published concepts. When a
   language or type is published for the first time together with a record that uses it, the stored
   label row counts it and the record's root `_label` does not until the record is published again.
5. *An import* counts the concepts of its own file, at the addresses the file gives them.
6. *A bulk load* knows the concepts that were here when it started, not those it loads itself.
   References in LUX data state their equivalents inline, so nothing is missed there; the refresh
   of PR 3 covers the rest.
7. *Without migration 0021 the lookup takes 1.1 to 1.3 s* on the test database (load average 11 to
   17), and every publish, room snapshot, new record and card does one. Migrate before restarting.

*§7.6 on the test database* (2026-12-24, read only): `labels` of 16,059 records and of 6,623 AAT,
7,000 ULAN and 7,000 TGN entities (every ninth line from the start of each Getty file) by the new
code against an independent reading: **0 differences**. The table of §0.2 again, each user's first
name today against the order of §2.1, and in brackets with PR 2 alone, which keeps today's order:

| | Records here | AAT | ULAN | TGN |
| :-- | --: | --: | --: | --: |
| `labels` that change | 17.9 % | 10.6 % | 28.6 % | 5.1 % |
| `default_label` that change | 0.01 % | 2.0 % | 0.56 % | 0.19 % |
| Shown name, English | 0.4 % (0.4) | 0.02 % (0.02) | 0.6 % (0.6) | 2.3 % (0.2) |
| Shown name, French | 10.4 % (0.5) | 1.6 % (0.9) | 0.9 % (0.9) | 3.2 % (0.3) |
| Shown name, German | 10.9 % (0.7) | 10.0 % (9.4) | 0.7 % (0.7) | 3.2 % (0.2) |

The contract expected 0 changed defaults for ULAN and TGN. They are entities whose English name is
not primary ("Emilie E.S. Gordenker", now "Gordenker, Emilie E.S."): the rule, not an error.

**Implementation notes, PR 3 (stored rows).** None needs an answer from the owner. Items 1 to 4 are
where the code does not do what contract §5.1 says word for word; the contract is corrected there.

1. *When the files of the sidecars are read.* The contract reads them only when `LABELS_VERSION`
   changed. They are also read when the label language changed (the default label of an AAT entity
   depends on which of its terms is best, which the row does not say), and by every plain `lae
   relabel`, so that a row that `--check` finds wrong can be put right by the command it names. Only
   the daily job (`--if-stale`) leaves them out when nothing but a concept here changed. They cost
   3 minutes for AAT, ULAN and TGN in full.
2. *Fewer locks.* 1.19b locked every row it looked at. Now rows and records are first compared
   without a lock, in one snapshot, and only rows that differ are locked, read again and written.
   A pass that finds nothing changes no row, and a publish waits only if its own record is in the
   batch. The order "lock the row, then read the record" (1.19b invariant 4) is as it was.
3. *A file that is not the one that was loaded* is an error like a missing one: when more rows are
   missing from it than the load recorded as left over (`manifest.stale`). Left-over rows of an earlier
   version themselves are counted (`not_in_file`) and stay as they are: nothing says what their names
   were. The owner's test database has 215 of them, from the AAT list of the bootstrap.
4. *One run at a time* (an advisory lock), and none while `lae bootstrap load` runs; a run that a new
   version of a dataset overtakes begins that dataset again. `--since` also takes the 10 minutes before
   the given time, because `updated_at` is when a transaction began. Run Now of `labels_refresh`
   on the Health page only says whether labels are stale: the work belongs to the scheduler.
5. *What `--check` compares.* `entity_labels` with the rule, by the concepts here now. Never the root
   `_label` of a document: it may be older than the row in good order (PR 2, item 4), and only a
   publish changes it. The other cases of PR 2: a bundle that publishes a language first together with
   a name that uses it writes the row a relabel would write; older records that use that language
   differ until the relabel, and the state says "stale" for the same reason; a bulk load (item 6)
   prints `relabel_needed: true`, and the relabel corrects what it could not know. An import (item 5)
   may count a concept of its file that was then refused: such a row differs although nothing is
   stale, so only `--check` finds it, and a plain `lae relabel` corrects it.
6. *PR 2, item 3 ("running `lae relabel` before PR 3 would undo this").* The former command took the
   default label of a sidecar entity from the row's own labels: the one tagged exactly `en`, so
   "fore-choirs", although the preferred term is "antechoirs" (`en-US`). It now computes these rows
   as a load does, by the same function, from the same file. Without the file the row stays as it is;
   it is never computed from its labels. Do not run the command of the code between PR 2 and PR 3.
7. *Autocomplete needs nothing*, as contract §5.1 says: checked on the test database for 28,601 AAT,
   ULAN and TGN entities, whose new labels are all among the names it holds. This is so because its tables were built
   from the same files. Entities that were filled from their labels only (`labels_only`, when the file was
   missing) may lack a new label; `lae autocomplete audit --all --repair` reports and corrects that.
   One thing outside PostgreSQL does take stored labels: `lae bootstrap export-nt` writes the labels
   of the AAT list of the bootstrap (not of loaded datasets) into the index it builds. That list
   does not change.

*Measured* (contract §5.2 has the table): on a copy with 875,314 records and all of AAT, ULAN and TGN. The TGN
labels that change are 31 %, as contract §0.2 says, not the 5.1 % of PR 2, whose sample was the
start of the file.

**Review of PR 3 (#380), 2026-12-25.** None needs an answer from the owner.

1. *`LABELS_VERSION` (decision the owner left to the review): it becomes 3 in PR 4 (#391), and stays
   2 here.* PR 4 changes what an AAT row holds (#375: the term typed 300404670 also counts for its
   language without the region, so `en` is "antechoirs", not "fore-choirs"). That is a change of
   the rule, and contract §5.1 says the number changes with it. Keeping 2 would be right only if no
   database ever had a complete relabel by PR 3 alone; where one had, `/health/ready` would say
   `ok` and the daily job would do nothing, on AAT rows that are wrong. Raising it costs nothing
   where there was no such run (no state means stale either way), and where there was, the job
   reads the files again that night. The test
   `test_a_rule_that_stores_other_labels_has_another_version` holds what version 2 stores for one
   record and one AAT concept: it fails in PR 4 until the number is raised and the new values are
   added under 3.
2. *Going back and forward again is not noticed.* The old version does not know
   `sync_state.labels`. What it publishes after a relabel is by the old rule, and the state still
   says 2. The same for records published between the relabel and the restart if `--since` is
   forgotten. `deploy/README.md` and contract §5.2 now say that the steps are done again; no code
   can tell, short of a check of all rows.
3. *Checked on a copy of `lae_i380`* (591,439 rows, 30,671 records, no live dataset, so the Getty
   files were not read in this review): a dry run and the run after it reported the same 5,552
   rows; only `labels` and `default_label` of those rows differed afterwards, no `updated_at`; a
   check of all rows then found 0, a second run changed 0, `--if-stale` took 0.06 s. A sample of
   20,000 before the run found 196. Eight changes to the code, one at a time (no margin for
   `--since`, state written by `--since`, `updated_at` moved, a failed dataset counted complete,
   and others), each failed a test, except the check of the dataset's version inside each batch:
   the one at the end of the dataset finds the same load.
4. *Not changed, to know.* A batch reads 500 whole documents at once, so memory follows the
   largest records (0.34 GB measured). A sample counts rows it cannot judge (`left_alone`: a row
   without a record or a file) as checked. `GET /health/ready` reads the concepts on each call.
   `GET /api/search/facets` answering 401 for a bad bearer token is in PR 4, not here.

## Issue #374

The reference card linked a record here to the editor ("Open record", which starts a draft) and to
its public page. *Answered by the owner 2026-12-24: "Lets do link to read only page, button to
edit".* Built as "View record" and "Edit" (ADR-0077 item 10, which has the cases). Nothing is open.

## Step 3.4

Agent identities, audit log, limits, circuit breaker (contract `docs/contracts/3.4-agent-identities.md`,
ADR-0083). A proposal; nothing is built. The items are owner-questions B57; every item has a default
and none blocks the work. Measurements: contract §0.2.

1. **Starting limits.** Not derived from use, as there is none. 60 calls a minute lets an agent edit
   steadily (a drafting call makes one update; a room takes 500 a second) and stops a loop within a
   minute. The spend limits are the most a runaway model can cost in a day per agent: $5 (Tier 1),
   $10 (Tier 2). They matter only from Step 3.12 on, and local models cost 0. A limit for all agents
   together is not proposed; with n agents the worst day costs the sum. **Default: the table in
   contract §2.4.**
2. **Who may stop and who may start.** Spec §9 speaks of an "Admin/Editor operations console".
   Options: (a) Editors pause, System Admins resume and set limits; (b) both do both; (c) System
   Admins only. With (c) the person who sees a bad edit has to find an administrator. **Default: (a).**
3. **Retention.** Options: (a) keep everything; (b) remove the arguments after a year and keep who,
   what and when; (c) remove rows after a time. (b) and (c) need a way around the protection against
   changes. The log holds what agents wrote into drafts and, for chat, which person asked. If your
   institution has a rule on how long such data may be kept, (b) is the one to build. **Default: (a).**
4. **Token lifetime.** 1 to 365 days, 90 unless stated. `lae agents token rotate` gives a new token
   and lets the old one work 24 hours more. **Default: 90 days.**
5. **Trips without a person.** Exact rules in contract §2.5. A false alarm stops an agent until
   somebody looks; without the rules a broken agent works through its daily limit. **Default: on.**
6. **A person's own token at `/mcp`.** Useful for a cataloguer with a desktop AI program. The
   program can then do what the MCP tools offer and the person may do; no tool publishes. Outside
   `/mcp` a person's token stays what it is today, not limited by any of this. **Default: allowed.**

Settled in the contract without a question: an agent has exactly one tier; every agent has a
responsible person; agents are created from the command line only; reading records through `/mcp`
counts and is recorded, like the tools. Related and still open: a database role for the running
processes that does not own the tables ("Step 2.17", owner-questions B32), which would protect both
audit logs from someone who has the application's database password.
## Step 3.7

`agent_jobs`, the queue for long-running work (contract `docs/contracts/3.7-agent-jobs.md`, ADR-0084).
A proposal; nothing is built. The items are owner-questions B58; every item has a default and none
blocks the work. Measurements: contract §0.2.

1. **How long results are kept.** An item takes about 0.5 KB; at 5,000 items a day 90 days are about
   240 MB. After that the job still says how many items succeeded and failed, but not which.
   **Default: 90 days for items, 365 days for jobs.**
2. **An edit interrupted by a crash.** Before an item changes a draft it is marked in the database.
   A crash before the mark is harmless and the item is repeated. The doubtful time is between the
   mark and the confirmation, normally well under a second. Options: (a) report it and go on; (b)
   repeat it, at the risk of a text added twice; (c) stop the whole job. A kind of job that can
   safely be repeated says so and is repeated. **Default: (a).**
3. **How many jobs at once.** Two per scheduler process: one place takes only jobs somebody waits
   for, the other takes anything. More places mean more load on rooms, QLever and models; the limits
   per agent hold in any case. **Default: two.**
4. **Who sees jobs.** Names and parameters of jobs show what others work on. Options: (a) own jobs
   for everybody, all for Editors and System Admins; (b) all for everybody signed in. **Default: (a).**

Settled in the contract without a question: jobs are not started from a screen of their own;
revoking a token cancels the jobs it started; one agent acting for one person runs one job at a time.
Left for later: whether the commit of a large batch or import should become a job ("Step 2.8" item 17).

## Issue #383

The UX audit of December 2026 (`docs/ux-audit-2026-12.md`). Its open questions are owner-questions
B59, B60 and B62; each has a default and none blocks the work.

**Answered 2026-12-25 (owner-questions B61, audit finding 13; issue #392).** The question: at
1280 × 900 the action bar, Checks and diagram, Add from a web address and References and comments
took the first 830 px, and the form began under them; should each be closed until it is used? The
owner's answer, from testing: the import, diagram and checks boxes start **collapsed into one
bar**, styled like the blue "Connected" bar above them. Built in #392:

1. One bar, "Tools", with three buttons: Checks and diagram, Add from a web address, References
   and comments. Each opens its area under the bar and closes it again; several may be open. The
   form now starts about 400 px from the top instead of 830 px.
2. **What the checks find while closed.** The checks go on running. The bar counts what they find
   on the button ("1 error", "4 warnings"); it does not open the area by itself. Opening it by
   itself would push the form down again on every new record, whose name is missing until it is
   typed. Publish lists every error in its dialog in any case.
3. **What opens an area by itself:** a link dragged into the window from outside, or dropped on the
   bar (Add from a web address, where the dropped address is looked up); "Comment on …" at a
   field, and a delete refused because other records refer to this one (References and comments).
4. The areas start closed on every record; what was open is not remembered. To be asked if it
   turns out to be wanted.
