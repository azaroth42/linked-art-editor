# Questions for the owner

Only the questions that still need an answer from you (updated 2026-12-24). Write your answer
under an item, or just reply with the item numbers. Answered items leave this file; the record
of each answer stays in `docs/questions.md`, where the full detail of every item is (named
"detail" below).

Where a default is already implemented, it stays until you change it.

## A. Decisions that shape upcoming work

No open decisions.

## B. Implemented defaults to confirm or overturn

**B5. Seed Value Sets** (Step 2.1 item 3). Linked Art recommended and required terms; enforcement
`extensible` everywhere except `vocab:statement_types` (`advisory`); nothing `strict`; pinned
shortlists for occupation, nationality, type of work, material, gender; no Shape set.

**B6. Harvested metatypes are never removed** (Step 2.1 item 2, ADR-0032). A metatype a record
stops repeating stays on its label row. A provenance table would let it go away.

**B7. Single-valued nodes are last-writer-wins** (Step 0.8 item 3, ADR-0018). When two clients
create e.g. `produced_by` at once, one whole value replaces the other, rather than keeping both
for a person to resolve. Matters most for a person and an agent editing together in Phase 3.

**B8. Report imported duplicate references in the QA sweep?** (Step 0.8 item 4). Duplicates in
one array are kept losslessly; should Phase 3's sweep flag them?

**B9. `draft_epoch` also increments on discard, reaper and revert** (Step 1.8 item 1, ADR-0027).
Confirm this reading of decision B6.

**B10. WebSocket `Origin` allowlist** (Step 1.8 item 4, ADR-0027 item 10). Origins other than
`LAE_BASE_URI` need `LAE_ALLOWED_ORIGINS`; loopback only in development.

**B11. EDTF in a `TimeSpan`** (Step 1.9 item 1, ADR-0025). EDTF is marked by a Name or Identifier
classified `http://id.loc.gov/datatypes/edtf`, and "valid" means what edtf.js 4.12.0 accepts,
which differs slightly from the LoC text. Confirm the marker; should the LoC text win?

**B12. Path-operation rules R20–R25** (Step 1.4 item 1). Which missing intermediate nodes are
created single-valued (ten named properties); a node's `type` changes only by replacing the
node. Say if in-place type edits are wanted.

**B13. Records of no Linked Art class are rejected at load** (Step 1.12 item 6, `LAE-BOOT-004`),
not loaded and flagged.

**B14. A nested pinned `@context` is ignored** (ADR-0028 section item 2) in RDF and the schema
check, and kept in storage. Warn, or remove it on import?

**B15. `lae relabel` keeps `entity_labels.updated_at`** (derived `_label` decision, item 15;
ADR-0038). Relabelled rows don't enter the autocomplete overlay, so a record published since the
last index build is found by its new-language name only after the next build.

**B16. Validate/publish precondition, issue #214** (detail: `questions.md` "Issue #214"; contract
1.10b). These defaults will be implemented:
1. The token pins the drafts only. A change to *another* record between validate and publish
   (e.g. a referenced record's class) is not caught by the token. Not closed now.
2. Every edit between the check and Publish refuses the publish (409). The dialog checks again
   and waits for a new click; there is no automatic publish.
3. The change list in the Publish dialog is not tied to the checked state. Later, as a separate
   issue.
4. Batch and import publishing (Steps 2.8, 2.12) must validate first, so they validate twice.

**B17. Refusing unprojectable updates, issue #215** (detail: `questions.md` "Issue #215";
contract 1.8b, ADR-0047). These defaults will be implemented:
1. Every update is checked with the full projection, even on large records, where one room's
   updates per second roughly halve. A cheaper check is described for later.
2. A draft may nest at most 64 levels (the corpus nests 13). Updates only; import is not limited.
3. The editor whose change is refused reloads from the server and loses its unsent edits.
4. A hostile editor can get a co-editor's harmless edit refused; logged, not prevented.
5. Drafts that are already broken get no migration; they accept only a repair.
6. Two tabs on one draft in one browser may each be refused once before the storage is cleared.
7. The cost threshold was met on a busy machine (51 to 59 % of today's rate on the largest
   record, 50 % required); on an idle machine the same check would leave about 40 % (roughly
   65 updates per second, still above fast typing). Accept, or ask for the cheaper check.
8. **Blocking, from the review of PR #225:** two or three accepted updates can still leave a
   draft unreadable after a compaction, or make the room refuse every later edit. Default: do
   not merge; amend the contract so the server accepts only updates that integrate completely.
   **Adopted 2026-12-03** (contract 1.8b amended, ADR-0047 item 4); PR #225 reworked. Item 4
   is moot with it. Drafts saved before this change that do not reload completely become
   read-only until published or discarded (none exist outside development databases).
9. *(Answered 2026-12-03: merged as is; the crafted-update gap is fixed in #226.)*

**B18. Faceted search, Step 2.7** (detail: `questions.md` "Step 2.7"):
1. Search by words finds a newly published record only after the next index rebuild (Step 2.18);
   autocomplete already finds it.
2. Facets are multi-select: OR within a facet, AND across facets.
3. The draft/QA status facet filters the current page only, so a filtered page can be short.
4. Anonymous `GET /api/search` is allowed and cached for 60 s; the `/search` page needs sign-in.

**B19. Publisher names, issue #216** (detail: `questions.md` "Issue #216"):
`GET /api/users/names` (any signed-in user; display names only; at most 100 ids). History keeps
"You" for your own versions; a deactivated user keeps their name; only History uses it so far.

**B20. Grid and batch find-and-replace, Step 2.8** (detail: `questions.md` "Step 2.8", 18 items;
ADR-0049). The ones most worth a look:
- 2: a row that would gain a warning is refused, not written with the warning accepted.
- 4/13: revert restores only records nobody changed since; the batch then ends as `reverted`
  and the rest cannot be retried.
- 10: batch publish's "accept warnings" accepts warnings nobody was shown.
- 12/15: Replace Across Records needs `publish` only, not `manage_vocabularies`.
- 16: a replaced reference keeps the old one's other keys, inline metatypes included, which
  publish then harvests onto the new URI.
- 14: no list of batches; a batch is reverted from its dialog or the API (list: separate issue).
- 17/18: commit and revert are one request for up to 10,000 records; larger selections can't
  open in the Grid.

**B21. New Value Sets, issue #213** (detail and term lists: `questions.md` "Issue #213"):
1. Review the term lists: digital types (2), place types (15), group types (13), concept
   types (7), activity types (12 + Exhibition at Several Venues), set types (5 + Exhibition
   Collection), item flags (Collection Item, Artwork, on Sets). Events and periods get none.
2. Where a path has several sets (Group `classified_as` with nationality; activity paths with
   occupation; Set `classified_as`), an off-list group or activity type is **not** warned about:
   those sets have no metatype to claim by (ADR-0048). The picker still offers the list.
3. **LUX data warns:** LUX uses its own concept URIs (its "Web Page", "Professional Activities",
   …) rather than AAT, so LUX records get warnings on single-binding paths, as already on
   statement and name types; LUX concept records' own metatypes (Genre, Form, …) warn on Type
   `classified_as`. *Answered 2026-12-24: a term whose `equivalent` is in the set counts as in the
   set (#368, contract 1.19c; not built yet).*

**B22. Notifications and Review Inbox, Step 2.9** (detail: `questions.md` "Step 2.9", 16 items;
contract 2.9, ADR-0050). Most worth a look: comments notify only mentioned users; nobody is
watching anything automatically; agents get no notifications; `draft_started` is best-effort
(lost if crdt-ws crashes at the wrong moment); `draft_expiring` is sent once per draft, so no
second warning after Extend TTL; notifications are kept forever (no retention yet).

**B23. Pattern widgets, Wave 1** (detail: `questions.md` "Issue #236" and "Issues #239/#240"):
1. Production roles: 22 AAT terms, advisory (no warnings); "workshop of"/"possibly" not added as
   fields (the docs model them as attribution assertions, Wave 3); "after" is both a field
   (`influenced_by`) and a role, as YCBA and LUX record it.
2. Identifier "Assigned by" on `identified_by` only (contact points get none).
3. Part measured: 11 AAT terms, advisory; *decided 2026-12-03: stored in `classified_as`*.
   Dimensions statements now show both under Dimensions and under Statements.

**B24. Record cloning and starter templates, Step 2.10** (detail: `questions.md` "Step 2.10"):
1. Unique identifier types (dropped by "Create similar"): Accession Number and System Number.
2. A clone also drops the root `equivalent`, and unique identifiers of parts too.
3. Templates leave per-object values empty (title, accession number, dimension values) rather
   than sample values; no assigner is prefilled (your decision 3 on the pattern ranking).
4. The composite "Object and its visual content" asks for a title, which both records get.

**B25. SHACL shapes for every class, #217** (detail: `questions.md` "Issue #217", 9 items;
ADR-0053). Publish is unchanged on the corpus. Most worth a look: the "has a Name" warnings are
not extended to Group, Set, works and activities (they would fire on embedded statements and
parts); the schema's single `part_of` on objects and activities is a violation though CIDOC-CRM
allows several; domain mismatches (an Event `carried_out_by`) are reported upstream, not warned;
validation costs about 2 ms more per record.

**B26. Entity Workbench drag-and-drop, Step 2.11** (detail: `questions.md` "Step 2.11", 7 items).
Most worth a look: drop targets are `entity_ref`, production contributors, identifier "Assigned
by" and classification cards, not the agents/places inside event widgets, technique, period,
dimension units or digital objects (addable target by target); a concept goes only to a card
whose rule names its class; Recent is per browser (`localStorage`), Search finds published
records only.

**B27. Mermaid record diagram, Step 2.13** (detail: `questions.md` "Step 2.13", 7 items).
Most worth a look: opening the Diagram drawer loads Mermaid lazily, 2.29 MB (680 kB gzip) once
per session: acceptable, or look at a smaller Mermaid build later? The drawing caps at 150 nodes
(the table lists all); Conceptual hides Name/Identifier subtrees; Visual Diff mode is not built.

**B28. Change feed and Memento, Step 2.16** (detail: `questions.md` "Step 2.16", 7 items;
ADR-0055). Most worth a look: stream pages are blocks of 100 revision ids, not exactly 100
activities (constant cost at any depth); bulk-loaded records are not in the stream until first
changed; a source restored by unmerge appears as `Create`; activities carry no actor; a datetime
before the first version returns the first version (RFC 7089).

**B29. Introspection, SSRF egress policy, IIIF viewer and map, Step 2.12** (detail: `questions.md`
"Step 2.12", 13 items; ADR-0054). Most worth a look: private/intranet addresses can never be
fetched, not even through the allow list (an intranet IIIF server would need its own setting);
which base-map tile server the map should use (none yet; self-hosted preferred); a remote
document's `id` is used only if it is on the fetched host (a CDN `info.json` naming another host
keeps the dropped URL); a URL dropped on a one-class reference slot becomes a reference of that
class whatever it is (the reviewer would restrict it); no per-user rate limit on
`/api/introspect` yet (the reviewer suggests 2 at a time); HEAD 5 s + GET 10 s vs one shared 10 s.

**B30. Sidecar datasets, Step 2.14** (detail: `questions.md` "Step 2.14", 12 items; ADR-0057).
Only samples are loaded so far. Most worth a look: full AAT/ULAN/TGN should come from LUX's Getty
cache with QLever off, then an index rebuild (hours; SPARQL Update is unsuited at that size); full
GeoNames needs `hierarchy.zip` or places have no parent; the Wikidata LMDB must be requested from
the LUX team; TGN has no coordinates, so map seeding uses GeoNames only; autocomplete ranking
without a type filter puts short GeoNames names ahead of ULAN (Rembrandt 11th); prune is off by
default; ULAN/TGN default labels fall back to English.

**B31. Texts: profile, publication and language widgets, #204** (detail: `questions.md`
"Issue #204", 8 items; ADR-0060). Most worth a look: `vocab:activity_types` is not bound for
texts (a binding would warn on 85% of LUX texts; see B21.3); languages come from the 57-entry AAT
table, not a Value Set; Editing activities share the Publication slot; subject headings embedded
without an `id` can be removed but not edited; `vocab:measurement_units` lacks Pages; rights are
type and holder only.

**B32. Settings, maintenance mode, metrics and public SPARQL, Step 2.17** (detail: `questions.md`
"Step 2.17", 18 items; ADR-0058). The Fable review fixed a `SERVICE` smuggling hole in public
SPARQL (an SSRF through QLever), a parser stall, empty tokens opening `/metrics` and crdt-ws
`/internal/`, and the in-flight counter covering publish only. Most worth a look: the audit log is
append-only by trigger, but the app role owns the table and could disable that; a real fix needs
a separate migration-owner role (deployment change, item 14); maintenance is a gate, not a drain;
environment values are only defaults until a setting is saved (the reviewer would make the env
deny list always apply, item 15); `SERVICE` is refused outright, and a comment or string that
merely contains `service <x> {` is refused too (item 18); rate limits are per process (add a
reverse-proxy limit in production); production must set `LAE_ENV` and not route `/metrics`.

**B33. Visual works: profile, depiction and rights, #205** (detail: `questions.md` "Issue #205",
9 items; ADR-0061). Most worth a look: new advisory Value Set `vocab:right_types` (CC0, PD Mark,
CC BY 4.0 family, RightsStatements.org), named but not bound (a binding would flag 2.3% of LUX
rights); only the `http://` RightsStatements URIs, though LUX also writes `https://`; depiction is
three slots (Depicts, Depicts Something of Type, About), not one widget; "Shows Visual Work" moved
into a visible Visual Content section on objects; `representation`/`shown_by` have no slot (not in
`image.json`; editable in the raw inspector).

**B34. Batch import, Step 2.15** (detail: `questions.md` "Step 2.15", 14 items; contract
`docs/contracts/2.15-batch-import.md`, ADR-0056; was A11). The Fable review fixed four input
defects (one left a half-committed import that could neither finish nor be reverted). **Most
important, item 13:** a JSON-LD item whose `id` is an outside URI (AAT, ULAN…) makes that URI an
alias of the new local record, so later publishes rewrite references to it, e.g. every use of an
AAT term would point at the local record. Default as built; the alternative is to refuse source
URIs known to `entity_labels` or already cited. Also: a probable duplicate is skipped unless
someone decides otherwise; ids are minted at staging; JSON-LD only creates, updates come from CSV;
warnings accepted for the whole batch; revert tombstones created records and needs QLever (e2e
can only check the 503, item 10); a chunk that keeps failing still leaves an import half written
and unrevertable (item 12); uploads are spooled to disk before the 50 MiB check (item 14).

**B35. Find spots and IIIF standards, Wave 2 items 5 and 7** (detail: `questions.md` "Wave 2:
encounters and IIIF", 8 items; ADR-0062). Most worth a look: a visible Discovery section on every
object, after Production; an encounter has no type by default and no Value Set (LUX encounters
are untyped); a manifest's standard is written as the versioned context URI
(`…/presentation/3/context.json`); new advisory `vocab:digital_standards`, not bound; a typed or
dropped web address is looked up and fills the standard only when none is set; the image service
field is shown on images only.

**B36. Backups and LOUD export, Step 2.19** (detail: `questions.md` "Step 2.19", 11 items;
ADR-0063). Most worth a look: the systemd units' `NoNewPrivileges=true` blocks the sudo-based
backup command, so the default drop-in sets it false on lae-api and lae-scheduler (alternative:
the API only queues, the scheduler runs); `lae` joins the `postgres` group and can read the
repository and cipher pass; a restore check whose record count differs is reported, not failed;
backups are allowed in maintenance mode; full Sunday 01:00, incremental daily 02:00, check Sunday
05:00 UTC, 4 fulls kept; the LOUD export lists tombstones and has no transcluded labels.

**B37. Provenance events, Wave 3 item 8, #209** (detail: `questions.md` "Issue #209", 8 items;
ADR-0064). Most worth a look: one Activity profile for provenance events and other activities;
date and place go on the event, not on its parts; new advisory `vocab:currencies` (26 AAT
currencies, no Euro yet) and `vocab:provenance_part_types`, both unbound; rights acquisition,
promises, auctions and the before/after sequence are not edited yet; the object's Provenance panel
shows published events only (backlinks, 25 per property); a new event starts untitled.

**B38. People and groups: life events, professional activity, membership, Wave 3 items 11–12**
(detail: `questions.md` "Wave 3: people and groups", 7 items; ADR-0065). Most worth a look:
membership (`member_of`) has no dates (the schema has only Group references; an assignment's
timespan dates the assertion, not the membership); the Group slot `founders` is renamed
`formation_agents` (saved mappings or Grid layouts using the old id need updating); no agents on
a professional activity; no Grid column for it; LUX's own activity concept triggers the
extensible-Value-Set warning.

**B39. Exhibitions, Wave 3 item 9, #208** (detail: `questions.md` "Wave 3: exhibitions", 9 items;
ADR-0066). Most worth a look: PropositionalObject is now a record class (an exhibition's concept
is a record of its own); venues are separate Activity records `part_of` the exhibition; the
concept and the objects-exhibited Set are created as records; new sets are typed Exhibition
Collection where Yale uses Exhibition; the Exhibition section shows in every activity form.

**B40. Blue/green QLever rebuild, Step 2.18** (detail: `questions.md` "Step 2.18", 19 items;
contract `docs/contracts/2.18-qlever-blue-green.md`, ADR-0059; was A12). The Fable review found
no way to lose a publish across the swap and fixed two resume defects and `make down`. **Needs a
decision before the first rebuild on a systemd host (item 17, issue #285):** the rebuilt index
is a child of `lae-scheduler`, so restarting that unit also stops the active index (search,
autocomplete and delete checks fail until the next rebuild check, up to ~10 minutes); proposed fix
is a unit of its own. Also: the guide's 1M-record check was not run (reviewer: not needed for
merge, run it before enabling rebuilds on a real installation; Step 2.20 ran two rebuilds at 3M
instead, both swaps clean with no lost publish, `docs/perf/phase-2-load.md` §6);
after a rollback to an index of another expander version, a bulk-loaded record first edited
while green was active can keep old-form triples (item 18; the nightly audit reports it); the
contract defaults of A12 (first edit after a rebuild is a full REPLACE, sidecar loads refused
during a rebuild, legacy index never stopped, 2× disk check, one-step rollback, single host).

**B41. Uncertain and former attributions, Wave 3 item 10** (detail: `questions.md` "Wave 3:
attribution", 10 items; ADR-0067). Most worth a look: the qualifiers (Possibly by, Probably by,
Attributed to, Formerly attributed to) in a new advisory `vocab:attribution_qualifiers`, not
bound; a new attribution writes `assigned_property: "part"` as the Assertion page does (LUX omits
it); `assigned_property` is checked by the editor only, not by validation; "Workshop of" is the
Group as the agent, with "Workshop, studio or followers of" on the Group's formation; **two
schema/docs gaps to raise upstream** (item 6: `object.json`'s Production has no `attributed_by`;
the merged Creation has no `part`); removing an attribution removes a production it leaves empty.

**B42. Typical members of sets, name parts, periods, Wave 3 items 13–14** (detail: `questions.md`
"Wave 3: sets, names, periods, condition", 11 items; ADR-0068). Most worth a look: **item 7, raise
upstream:** a period `part_of` another period, and a period's `equivalent` typed Period, are what
the docs and LUX write, but `event.json` refuses both (the form follows the schema); "Add typical
object" only, no typical texts yet (item 1); the "should have a name" warning no longer applies to
a typical member; condition assessment and conservation are not built (no data; item 11), nor an
Event profile (item 10).

**B43. Integers the SPARQL index cannot hold** (issue #293, detail: `questions.md` "Issue #293",
2 items; ADR-0069). QLever 0.6.0 keeps integers in 60 bits: 2⁶⁴−1 failed the whole index build,
and values past 2⁵⁹ were stored wrapped. Such a value is now written to the index (only) as an
`xsd:decimal`, which SPARQL sees to about 15 significant digits; the record keeps the exact value.
Item 1: `LAE-RDF-007` is a **warning**, not a violation (a violation would refuse records import
and publish accept today). Item 2: non-digit typed integer literals and decimals beyond the double
range would still fail a build; none can come from JSON numbers, but bulk loads could carry one;
left as is. Also: an index built before the fix keeps wrapped values until its next rebuild (the
audit reports them).

**B50. Batched writes in a room** (issue #179, detail: `questions.md` "Issue #179"; contract 1.8d,
ADR-0075). Rooms take 500 small updates a second without falling behind (before
about 170). Two defaults:
1. On large records the readability check of every single update stays the limit, about 125 updates
   a second on the largest record and an idle machine. Checking once per batch would lift that, but
   other editors could see a broken draft for a moment if a client sends a broken update and then
   its repair. Default: keep checking every update.
2. A room still reconnects its editors after 5,000 updates (B44). At 500 a second that is every
   10 seconds; with people typing, every few minutes. Default: leave it.

**B52. The same classification twice** (issue #359, detail: `questions.md` "Issue #359"; ADR-0079).
The editor no longer lets one be added, a local copy of an AAT concept included. Three defaults:
1. Where a repeat comes from elsewhere (an import, the raw JSON-LD, data already loaded), the check
   gives a **warning** that must be accepted to publish, not an error. About 7 in 1,000 of the loaded
   records have one already, and an error would stop their publishing until it is removed. Should it
   be an error for records made here?
2. A local copy of an AAT concept does not count as that concept elsewhere: a title with your local
   "preferred terms" still gets "should be classified as Primary Name", and its type is listed below
   the select, not in it. *Answered 2026-12-24: they count everywhere (#368, contract 1.19c; not
   built yet).*
3. The rule covers types, materials, techniques and languages. Not "broader" and "equivalent", nor
   people and places.

**B56. Concepts recognised through `equivalent`** (issue #368, detail: `questions.md` "Issue #368";
contract 1.19c, ADR-0082; not built yet). Items 1, 2 and 4 are answered; two have defaults:
- Item 3: pickers and autocomplete keep listing a local copy of a concept as they do now: not next
  to the AAT one in a Value Set, but as a result of its own in a search. Default: yes.
- Item 5: with local concepts recognised, about 6 % of the loaded objects get the check
  `LAE-SHACL-003`, which was silent before. Default: it stays a warning.

**B57. Agents: accounts, log, limits, pause** (Step 3.4, detail: `questions.md` "Step 3.4";
contract 3.4, ADR-0083; **a proposal, not built**). An agent gets its own account and can be used
only through the one agent entrance, where every call is written down before it runs. Six points:
1. Starting limits per agent: 60 calls a minute and 10,000 a day for the small models, 30 and 5,000
   for the reviewing ones, 50 automatic merges a day, $5 and $10 of paid model use a day. All can be
   changed per agent. Default: these.
2. Editors may stop all agents or automatic merging at once; only a System Admin may start them
   again or change limits. Default: yes.
3. The log of agent calls is kept for good (under 1 GB a year at 2,000 calls a day). Default: yes.
4. An agent's token expires after 90 days and must be renewed. Default: 90 days.
5. An agent that keeps hitting its limit, mostly fails, is used where agents do not belong, or had
   three merges undone in a week is stopped without anyone pressing a button, and the person
   responsible is told. Default: yes.
6. A person may let an AI program (Claude Desktop, say) work with that person's own token. It then
   has that person's rights, is limited and recorded like an agent, and Pause stops it too.
   Default: allowed.
**B58. Long-running work of agents** (Step 3.7, detail: `questions.md` "Step 3.7"; contract 3.7,
ADR-0084; **a proposal, not built**). Work on many records, such as translating a set, runs in the
background, item by item. It can be watched and cancelled, and it goes on after a restart. Four
points:
1. The result of each item is kept for 90 days, the job itself for a year. What an agent did stays
   in the agents' log (B57) in any case. Default: yes.
2. If the server dies at the moment an agent writes into a draft, nobody can know whether the edit
   arrived. The item is then shown as "outcome unknown" for a person to look at, not repeated, since
   repeating could add a text twice. Default: report, do not repeat.
3. One long job and one job that somebody is waiting for run at the same time; others wait their
   turn. Default: two at once.
4. Everybody sees their own jobs; Editors and System Admins see and may cancel all. Default: yes.

**B59. A new record starts with an empty name** (issue #383, `ux-audit-2026-12.md` finding 11). A
new record opens with nothing to type into: the required Title or Name needs "Add to Title" first.
Should a new record start with one empty name, with the cursor in it? It changes what a new draft
holds (an empty name, which the checks then report until it is filled). Default: no change; the
button stays, and the focus now moves into the entry it adds.

**B60. Opening a record from search starts a draft** (issue #383, finding 12). A search result
opens the editor, which starts a draft at once. Every record anyone looks at is then in the Review
Inbox as an open draft with "No edits yet" until it expires. Three ways out: (a) the result's title
links to the read-only page and an "Edit" button opens the editor, as the card of a reference now
does; (b) the Review Inbox leaves out drafts nobody has edited; (c) as now. Default: (c), nothing
changed.

**B61. The entry fields start below the first screen** (issue #383, finding 13). At 1280 × 900 the
action bar, Checks and diagram, Add from a web address and References and comments take the first
830 px; the form begins under them. You approved these areas above the form on 2026-12-24. Should
each be closed to one line until it is used (the checks opening themselves when there is a
finding)? Default: as approved, open; "On this page" beside the form now goes to any section.

**B62. Long lists of names** (issue #383, finding 14). A person with 40 names shows 40 full
entries of 300 px each before anything else on the form. Should an entry of a long list be closed
to one line (its text, language and type) until it is chosen? Default: no change.

## C. Technical questions waiting on a yes/no

**C1. `VALID_DATETIME` accepts non-ASCII digits** (Step 1.9 item 6). Validation already refuses
such dates; RDF expansion alone accepts them (`lae/rdf/sanitize.py`). Use `[0-9]` instead of
`\d`? (The same fix could be offered to LUX.)

**C2. IRIs that N-Triples can hold but Turtle cannot** (`100%wool`, `[`, U+007F; ADR-0028 section
item 9). Expansion writes them and `to_turtle` raises. Refuse them at expansion, or encode them
with `repair_iri`? Either changes `EXPANDER_VERSION`.

**C3. `equivalent` on a reference** (ADR-0028 section item 8). ADR-0021 treats
`{"id", "type", "equivalent"}` as an embedded node; the schema treats it as a reference. Treat
`equivalent` like `classified_as`? Changes triples (`EXPANDER_VERSION`).

**C4. `lae bootstrap load` still rewrites (and trims) ids in the stored document**, against
ADR-0028 (ADR-0028 section item 5; `lae/bootstrap/records.py`). Fix it, or accept the deviation?

**C5. QLever listens on 0.0.0.0** (Step 0.3 item 2). There is no bind option; the port is closed
with a host firewall (`deploy/README.md`). Accept, or ask upstream for a bind option?

**C6. Excluded concepts on shared paths** (`questions.md` "Issue #212" item 3). On a path with
several Value Sets (e.g. `classified_as`), a concept in a set's `exclusions` that carries the
set's metatype is flagged by validation but shown under Other Classifications by the editor.
Should validation not claim it, or should the card show it? (Predates #212.)

## D. Actions only you can take

**D-2.19. Run the real pgBackRest check** (Step 2.19 item 1). Not run here: pgBackRest is not
installed. `brew install pgbackrest`, then in `backend/`:
`LAE_TEST_PGBACKREST_PORT=5455 uv run pytest -rs tests/backup/test_pgbackrest_real.py` (throwaway
clusters under /tmp; touches nothing running). Production PITR steps: `deploy/README.md`,
"Point-in-time recovery".

**D1. Run the production install once on a Debian/Ubuntu host** (Step 0.3 item 1): the systemd
units and install steps in `deploy/README.md` were written but only run on macOS.

**D2. One real login against an identity provider** (Keycloak or the institution's test IdP)
before production, and note the IdP and date in the Step 1.7 section.

**D3. One real GitHub login** (create the OAuth App, sign in once; `docs/dev-setup.md` §3), and
note the date in the Step 1.7 section.

**D4. Commit the vendored schema's upstream edits** (Step 0.4 item 2), then
`profiles/schema/SOURCE.md` gets the upstream commit and the hashes are re-checked.

**D5. Fix the schema/example mismatches upstream** (Step 0.4 item 3; checklist
`docs/upstream/linked-art-schema-mismatches.md`).

**D6. Report to `linked-art/json-validator`: `equivalent` on Event, Period and
PropositionalObject** (Step 1.12 item 5; local workaround in ADR-0030 §6).
