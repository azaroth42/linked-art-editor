# Questions for the owner

Only the questions that still need an answer from you (updated 2026-12-01). Write your answer
under an item, or just reply with the item numbers. Answered items leave this file; the record
of each answer stays in `docs/questions.md`, where the full detail of every item is (named
"detail" below).

Where a default is already implemented, it stays until you change it.

## A. Decisions that shape upcoming work

**A1. How to reach full coverage of the schema** (epic #197). Every schema construct should be
creatable, nested nodes included. Either (a) curated fields everywhere, or (b) curated pattern
widgets for the common cases plus a schema-driven structured editor for the long tail of nested
properties. ADR-0043 turned down a generic "Add property" control for top-level properties.

**A2. Which patterns get a widget first** (epic #197). Candidates are listed in each per-class
issue (#198–#209): for example a production with artist, role, technique, date and place;
dimensions with units; accession number with who assigned it; birth and death; an exhibition
with venues; an acquisition with a payment.

**A3. `assigned_property`: free text or a fixed list?** (epic #197; was #175 item 5). On "Other
Relationships" (`attributed_by`) the relationship is typed as text; the schema allows any string.

**A4. Value Sets without metatypes, e.g. Material** (detail: Step 2.2 item 1, Step 2.3 item 1).
`vocab:material` claims no value, so on `made_of` a Material not yet in the membership, or a
value of the wrong class, is never warned about and shows under Other Classifications.
(A) a rule set also claims values of its class; (B) a path with a single binding claims every
value on it; A + B; or leave as is. **Recommendation: B.**

**A5. Value Sets for digital-object, Place, Type, Group and event types?** (detail: #175 item 3).
Today these are concept searches, because no Value Set exists and none was to be invented. A
Value Set (e.g. Digital Image, Web Page) would show them as a select.

**A6. Should draft validate check what publish checks?** (detail: Step 1.10 item 2). Publish
resolves aliases and uses the draft class of bundle members; the validate endpoint does neither,
so a wrong class claimed through an alias or by a never-published record is reported only at
publish. Doing it at validate needs the bundle.

**A7. Unprojectable drafts** (detail: Step 1.8 item 8). A signed-in editor's client can send a
valid Yjs update that leaves a draft that cannot be projected; the draft then fails until
discarded (nothing published is affected). Either project a copy on every update (one
projection per write) or accept "discard the draft".

**A8. An accepted warning can be a different warning at the same place** (detail: Step 1.10
item 1). Accepting is by code and path. The fix: validate returns `(draft_epoch,
last_update_id)` and publish requires them (409 if they moved). Fix now, later, or accept?

**A9. Name publishers in the revision list?** (detail: Step 1.20 item 1). History shows "You",
"Another user" or "Bulk import"; names need a small endpoint mapping user ids to display names.

**A10. Room throughput, before Phase 3 Step 3.6** (#179; detail: Step 1.22 item 2). A room applies about
170–200 updates/s. Raising it means batching waiting frames into one transaction, a change to
the persist-before-apply core. Not urgent.

## B. Implemented defaults to confirm or overturn

**B1. Merge and unmerge** (Step 2.6 items 1–3, 5–7; contract 2.6 §8):
1. A merge discards drafts without edits and refuses while the source or target has a draft
   with edits; a referrer's draft with edits is kept. An unmerge never deletes a draft with
   edits.
2. Source and target must be the same class (LUX's Type ↔ Material/Language/… merges refused).
3. A source listed in a Value Set must be replaced there first.
5. Unmerge restores only what nobody changed since, reports the rest, and undoes the target's
   later edits only on explicit confirmation; merges into one target are undone last in, first
   out.
6. Deleting a merge target stays allowed, which makes its merges impossible to undo.
7. Unmerge restores references to records deleted meanwhile (and reports them) instead of
   refusing.

**B2. Delete protection** (Step 2.5 items 1–4 and 10):
1. Drafts do not block a delete; the draft's next publish is refused until the reference goes.
2. A Value Set that lists the record blocks its delete.
3. Deleting discards the record's open draft, collaborators' unpublished edits included.
4. No undelete (what one would need is kept).
10. Without QLever configured, no published record can be deleted.

**B3. Editor sections from #175** (#175 item 1). The `advanced` sections behind "Add details":
Images and Web Pages, Relationships, Ownership and Location, Events, Activities, Contact and
Residence, Classification. Groupings and labels OK?

**B4. No SHACL shape for `Group`** (#175 item 6). Publish relies on the JSON Schema and the Python
rules for groups. Add `Group.ttl`?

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

## D. Actions only you can take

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
