# ADR-0042: Vocabulary Manager endpoints, writes and the e2e dev user

**Status:** Accepted · **Date:** 2026-11-30 · **Decided by:** Claude Opus 5.5 as implementer of Phase 2 Step 2.4 (Rob Sanderson may override) · **Recorded by:** Claude

## Context
Step 2.4 adds the Vocabulary Manager (`/admin/vocab`) and its endpoints (`lae.api.vocab_admin`). The guide lists the endpoints and the UI, but leaves open:

1. How the UI reads what it edits: the bundle carries resolved labels, not the curated `label_override`, and no member count.
2. How an enumerated Value Set is created: the file schema requires at least one term, while `PUT /api/vocab/{id}` is "the definition" and terms have their own endpoint.
3. What error codes the writes use, and how a schema failure is reported without English prose.
4. What `version` does on an admin write, what a write that changes nothing does, and which memberships a write refreshes.
5. Where the generated shapes go (`_generated_vocab.ttl`, ADR-0040), and how a binding the shapes cannot express is caught.
6. The usage query: the guide's `{ ?s ?p ?uri }` over QLever's default graph is the union of every graph, so sidecar `broader` links would count; and the e2e stack has no QLever.
7. `admin_audit_log` arrives in Step 2.17.
8. The Verify e2e needs one browser user who edits drafts and Value Sets; `LAE_DEV_USER` takes one role, and no role has both `edit_draft` and `manage_vocabularies`.
9. The Verify asks that an open editor pick up the change "without reload (bundle query refetches on window focus)", but the bundle query had a five-minute `staleTime`, so focus did not refetch.

## Decision
1. **`GET /api/vocab/{id}`** (`manage_vocabularies`) returns the stored definition (`AdminValueSet`): curated labels and scope notes, flags, the bundle's resolved label per term, the bindings that name the set, and the member count.
2. **`PUT /api/vocab/{id}`** takes an optional `terms` (the full ordered list) besides the definition; without it the stored terms are kept (none for a new set). It answers 201 when it created the set, else 200. `PUT /api/vocab/{id}/terms` replaces only the terms.
3. **Codes.** 422 `LAE-VOCAB-003` for an invalid definition, term list or binding list, with `params.problems = [{path, keyword}]`: `path` is a JSON path into the request body, `keyword` the failing JSON Schema keyword (the file schema `profiles/vocab/_schema.json` validates every write, as for `lae vocab import`) or `unique`, `unknown_value_set`, `context` (the pinned context has no IRI for the binding's class or a key or class filter of its path). 409 `LAE-VOCAB-004` (`vocabulary_id`, `bindings`) for deleting a bound set; 503 `LAE-VOCAB-005` when QLever fails; 422 `LAE-VOCAB-006` for uploads, whose `params.problems` are the loader's own lines (file and JSON path, the same text `lae vocab import` prints: technical detail shown under the localized message).
4. **Writes.** A write that changes nothing is not made (no new `updated_at`, so no new `ETag`). Every other definition or term write increments `version` (the schema's "increment on every change") and moves `updated_at`; a binding write moves `updated_at` of each Value Set whose bindings changed. The membership of an enumerated set is refreshed in the same transaction; a rule set's is refreshed only by `POST /api/vocab/{id}/refresh` (QLever when configured, as `lae vocab refresh-membership`), which does not move `updated_at` (membership is read per validation, ADR-0040). Deleting a set removes it from every `entity_labels.vocab_ids`; a UI Profile slot that names a deleted set is not checked.
5. **Shapes.** Each write renders the registry's shapes inside its transaction (a `ShapesGenerationError` fails it with 422), commits, then writes the file to the new setting `LAE_VOCAB_SHAPES_FILE` (default `profiles/shapes/_generated_vocab.ttl`, which `lae vocab import` now also honours). Writes are serialized per `api` process so the file follows the newest commit; a failed file write is logged and the next write repairs it.
6. **Usage.** `GET /api/vocab/{id}/usage` counts, per term of the set, the triples of QLever's default graph (published records) whose object is the term, as `entity_labels.usage_count` does (Step 2.1): `SELECT ?uri (COUNT(?s) AS ?n) WHERE { VALUES ?uri {…} GRAPH ql:default-graph { ?s ?p ?uri } } GROUP BY ?uri`, 200 terms per query, built with the vendored builder. Without `LAE_QLEVER_URL` it answers the nightly `entity_labels.usage_count`.
7. **Audit.** `lae.admin.audit.write_admin_audit(session, actor_id, action, target, before, after)` is called in every write's transaction (`vocab.update`, `vocab.terms`, `vocab.delete`, `vocab.bindings`, `vocab.refresh`, `vocab.import`); it logs event `admin_action` to logger `lae.admin.audit` until Step 2.17 adds the row insert there.
8. **Dev user.** `LAE_DEV_USER` accepts several roles, `<email>:<Role>[,<Role>...]`; the e2e user is `e2e-editor@example.org:Editor,Vocabulary Admin`. The production refusal is unchanged.
9. **Bundle refetch.** `useVocabBundle` refetches on every window focus (`refetchOnWindowFocus: "always"`): the request is conditional (`If-None-Match`), so an unchanged bundle costs a 304. Writes in the Manager invalidate every `["vocab", …]` query of the tab.
10. **UI scope.** Term reorder is by `@dnd-kit` (pointer and keyboard: Space, arrows, Space; announcements translated) and by Move up / Move down. Bindings are listed with a per-binding enforcement select; adding or removing bindings is done with YAML import or `PUT /api/vocab/bindings`. A term is added by URI. **Replace Across Records** is shown disabled until Step 2.8.

## Alternatives considered
- **Read definitions from the bundle.** It has no curated labels and would need to grow admin-only fields that every editor downloads.
- **Prose messages from jsonschema in the 422.** Against conventions §4 and C3.
- **Count usage over all graphs, as the guide's query reads.** An AAT concept would count as "used" because narrower sidecar concepts point at it, which is not what "Used in N records" means and disagrees with `usage_count`.
- **A bearer token for the admin half of the e2e test.** Needs a token minted outside the API and does not reach crdt-ws; the multi-role dev user is simpler and also useful in development.

## Consequences
- Every admin write changes the bundle `ETag`, recompiles Value Set validation in each process at its next validation, and rewrites `_generated_vocab.ttl`.
- An editor open in another window follows a change the next time it regains focus.
- Step 2.8 enables Replace Across Records; Step 2.17 adds the `admin_audit_log` insert in `write_admin_audit`.

Evidence: `backend/tests/vocab/test_admin_api.py`, `backend/tests/vocab/test_qlever.py::test_term_usage_counts_default_graph_triples_per_term` (local QLever), `backend/tests/auth/test_dev_user.py`, `frontend/src/admin/vocab/*.test.ts(x)`, `frontend/e2e/vocab-admin.spec.ts`.
