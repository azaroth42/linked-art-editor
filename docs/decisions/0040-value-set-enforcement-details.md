# ADR-0040: Value Set enforcement details: code, claims, compilation and the generated shapes

**Status:** Accepted · **Date:** 2026-11-30 · **Decided by:** Claude Opus 5.5 as implementer of Phase 2 Step 2.2 (Rob Sanderson may override) · **Recorded by:** Claude

## Context
Step 2.2 turns slot bindings into validation rules (`lae.validation.vocab_rules`) and writes the same policy as SHACL into `profiles/shapes/_generated_vocab.ttl` on `lae vocab import`. The guide fixes the claim rule and the severities, but leaves some choices open or conflicts with the conventions:

1. It names the diagnostic `vocab.not_in_value_set`; conventions §2 and decision C3 require `LAE-<AREA>-<NNN>` codes, which are also the `errors.json` keys, and `LAE-VOCAB-001` already exists.
2. It writes `compile_bindings() -> list[Rule]` with no argument, but the rules need the registry, and validation runs as a pure function in threads and process-pool workers.
3. A draft can type a concept inline (`{"id": aat:…, "type": "Type", "classified_as": [nationality]}`) that has not been harvested yet: ADR-0032 harvests only at publish.
4. A rule Value Set may have no metatypes (`vocab:material` selects by class only). The guide's claim rule is by metatype only.
5. `lae.validation.shacl` loads every `profiles/shapes/*.ttl` and requires `LAE-SHACL-NNN` codes; the generated file depends on each installation's registry and memberships.

## Decision
1. **Code.** The diagnostic is `LAE-VOCAB-002` (params `vocabulary_id`, `uri`, `path`; English text in `errors.json`), the guide's `vocab.not_in_value_set` in the conventions' form.
2. **Compilation.** `compile_bindings(bundle: VocabBundle) -> list[Rule]` is pure: one `Rule` per `(entity_class, property_path)` holding every bound Value Set with its effective enforcement, its terms (all of an enumerated set, the pinned ones of a rule set) and its rule metatypes. `current_rules(session)` compiles the bundle of the current registry version once per process (the bundle's cache key, `max(vocabularies.updated_at)` with the Value Set count). `load_reference_facts` loads the rules, the `entity_labels.metatype_uris` of every reference (in the query that already reads their class) and, when a rule set is bound, their `vocabulary_membership` rows for the bound rule sets (one query on the primary key). The facts travel to pool workers with the document. Value Set rules run after the Python rules and before SHACL. Without a database session (`validate(..., session=None)`, the CLI corpus checks) no Value Set is enforced.
3. **Metatypes for claims** are `entity_labels.metatype_uris` together with the metatypes the validated document states inline (`lae.vocab.metatypes.inline_metatypes`, the same selection as the harvest). At publish the metatypes stated by any member of the bundle count for every member, as they will once published.
4. **Claims follow the guide literally.** A rule Value Set claims a value only through its `metatype_uris`; one without metatypes claims nothing, so `made_of` (bound only to the class-only `vocab:material`) is never flagged. Enumerated sets claim only on a path where every binding is enumerated. Membership of any set bound on the path makes a value fine, whoever claims it; membership of a set bound elsewhere does not count. *Amended by ADR-0048 (owner decision A4 = B, issue #212): a path with a single binding (one Value Set bound for the record class on the path or on an overlapping path) claims every value on it, so `made_of` is now checked; paths with several bindings keep the rule above.*
5. **Generated shapes.** `lae vocab import` writes `profiles/shapes/_generated_vocab.ttl` (or `--shapes FILE`) after its transaction commits: one `sh:NodeShape` per binding that can claim a value, targeted at the record class, nesting one property shape per path segment (a class filter as `sh:or ( [ sh:not [ sh:class C ] ] … )`), requiring each claimed value to be `sh:in` the path's members (terms of the bound enumerated sets, pinned terms and current `vocabulary_membership` of the bound rule sets); a rule set's claim is "has a `crm:P2_has_type` in its metatypes". Shapes carry `sh:severity` from the binding, `lae:code "LAE-VOCAB-002"`, `lae:valueSet` and `lae:propertyPath`. Files named `_*.ttl` are generated: `lae.validation.shacl` does not load them, and they are not in git.

## Alternatives considered
- **Keep `vocab.not_in_value_set`.** It would be the only code outside the `LAE-` scheme, and the i18n and "every code has a message" checks key on that scheme.
- **Claim by class for rule sets without metatypes.** Useful for `made_of`, but it is not what the guide says and would flag every concept the membership has not caught up with; it can be added as a rule option later.
- **Ignore the draft's inline metatypes.** A cataloger typing a new concept as a Nationality would see no claim until after publishing, and the publish would then succeed with a value the next validation flags.
- **Load the generated shapes in the validator.** Double reporting with different codes, and pyshacl over `sh:in` lists of thousands of members per record.

## Consequences
- A strict Gender binding never flags an Occupation on the same `classified_as` array; an unclaimed value is left to Other Classifications (decision C5).
- Changing a Value Set or binding (import, Step 2.4's admin endpoints) moves `updated_at` and therefore recompiles the rules in every process at its next validation; membership changes (`refresh_membership`) are read per validation and need no recompile.
- Every validation with a session costs one more small query (the registry version), and one more when a rule set is bound and the document has references.
- The generated shapes state the policy for RDF consumers; a consumer that checks inline-typed concepts needs `entity_labels.metatype_uris` too, because those metatypes are not in RDF (ADR-0021, ADR-0032). The file is regenerated only by `lae vocab import`; Step 2.4's admin writes should regenerate it as well.

Evidence: `backend/tests/validation/test_vocab_rules.py` (the Verify cases, claims, membership, the cache, publish 422 and 409), `backend/tests/vocab/test_shapes.py` (pyshacl over the generated shapes reports what the Python rules report), `backend/tests/vocab/test_cli.py` (17 shapes for the seed registry).
