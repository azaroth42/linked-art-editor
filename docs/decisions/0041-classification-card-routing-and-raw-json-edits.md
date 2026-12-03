# ADR-0041: Classification card routing, the entity-label facts endpoint, and raw JSON-LD edits

**Status:** Accepted · **Date:** 2026-11-30 · **Decided by:** Claude Opus 5.5 as implementer of Phase 2 Step 2.3 (Rob Sanderson may override) · **Recorded by:** Claude

## Context
Step 2.3 builds the Value Set pickers and the classification cards. The guide fixes `routeClassification(cls, uri, entityLabel)`: "the slot id whose vocabulary contains `uri` (check `vocab_ids` on the hydrated label, then enumerated term lists) or `null`". Four things are left open or conflict:

1. The editor has no hydrated `vocab_ids`: the record's JSON-LD transcludes `_label` only (spec §3.2), and references added in the session have no label at all.
2. Step 1.18's cards also routed by inline metatype and, for a rule with neither metatypes nor broader roots (`vocab:material`), by the reference's class. Step 2.2's validation claims a value for a rule set by metatype only and never by class (ADR-0040 items 3–4; `docs/questions.md`, Step 2.2 item 1).
3. A binding has no slot id; several Value Sets share a path.
4. The e2e test adds an unbound classification "via the raw JSON-LD inspector", which Step 1.17 built read-only.

## Decision
1. **`GET /api/vocab/entity-labels?uri=…&uri=…`** (any signed-in user; at most 200 URIs, 422 beyond) answers, for each URI with an `entity_labels` row, `{uri, type, label, vocab_ids, metatype_uris}` with the label in the caller's locale chain (`lae.vocab.service.entity_label_facts`, one query). The cards ask for the URIs at their path (`useEntityLabels`, one request per set of URIs). A value whose facts are still being fetched is not shown under Other Classifications until they arrive. A term a picker adds is remembered as a member of that picker's Value Set for the session, so it stays on that card whatever the server says.
2. **Routing**, over the Value Sets of the path's cards in card order (profile slots in form order, then the other bindings of `(class, path)`), first match wins at each step: (a) the set is one of the label's `vocab_ids`; (b) `uri` is one of the set's bundle terms (enumerated terms, a rule set's pinned shortlist); (c) for a rule set, one of the label's `metatype_uris` or of the metatypes the draft states inline on the reference is one of the rule's, and `uri` is not excluded. Step (c) is the claim of ADR-0040, so a value validation flags for a Value Set shows on that set's card. **There is no routing by class**: a `Material` that is neither a member nor pinned goes to Other Classifications, as validation claims nothing for a class-only rule. `TermSelect` (name, identifier, statement, dimension types) keeps Step 1.18's `claims`. *Amended by ADR-0048 (issue #212): a fourth step (d) routes every other value of a path whose bindings claim every value (a single binding, or all enumerated) to the first card bound on the path, so a `Material` outside the membership on `made_of` is on the Materials card.*
3. **"Slot id" is the Value Set id**: a binding is `(class, path, Value Set)` and binds a set once per path, so the id names the card. The card that renders the unslotted bindings and Other Classifications is the path's last `classification` slot that is not `advanced` (else its last), so they are not hidden behind "Add details" (the Person profile's last slot, Gender, is advanced).
4. **Picker shapes** follow the guide: an enumerated set with at most 6 offered terms is segmented toggle pills; every other set (more enumerated terms, every rule set) is removable chips plus a combobox. The "select" for a larger enumerated set is that combobox, filtered in the browser, not a native `<select>`: a closed native select changes its value on arrow keys on some platforms, which for an add-only control would add a term per key press.
5. **Raw inspector edits.** With the right to edit, the inspector has "Edit JSON-LD": a text area; "Apply changes" writes the difference between the JSON shown and the edited text with the `paths.ts` operations (`lae`'s `applyJsonEdit`): array properties as multisets of items (unchanged entries untouched, removed items removed, new items appended as references or nodes), other values replaced (`setObject`, `setScalar`), missing properties removed; `id`, `type`, `@context` and the derived root `_label` cannot change. All in one transaction with the local origin (one undo step), tried first on a copy so a rejected edit changes nothing.

## Alternatives considered
- **Transclude `vocab_ids` into the record's JSON-LD.** They would travel into the Y.Doc hydration input and the inspector, and would not cover references added in the session.
- **Keep routing by class for class-only rules.** It keeps Poplar on the Materials card without a membership refresh, but it is not in the guide and differs from validation; Step 2.2 asked not to diverge silently. It can come back as a rule option if the owner wants both to claim by class (Step 2.2 item 1).
- **A native `<select>` for large enumerated sets.** See decision 4.
- **Replace the whole document from the edited text.** It would re-key every entry and lose concurrent edits to unchanged entries.

## Consequences
- Rule sets (all six seed sets bound to `classification` slots) render as chips and a term search, not pills; the Phase 1 e2e tests (`editor.spec.ts`, `collab.spec.ts`) pick materials through the search. Until `refresh_membership` has run with QLever, a material that is not pinned shows under Other Classifications on `made_of` (removable, never dropped).
- The editor makes one more small request per classification path, again when its values change.
- The raw inspector edits only top-level properties; a change inside a single-valued node replaces the node (last writer wins), a new order of unchanged array items is not applied.

Evidence: `frontend/src/vocab/useVocabBundle.test.ts`, `frontend/src/editor/ClassificationCards.test.tsx`, `frontend/src/widgets/ValueSetPicker.test.tsx`, `frontend/src/crdt/applyJson.test.ts`, `frontend/e2e/vocab-pickers.spec.ts`, `backend/tests/vocab/test_api.py`.
