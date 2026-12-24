# ADR-0079: The same concept once in a list

**Status:** Accepted · **Date:** 2026-12-24 · **Decided by:** the owner (no classification twice, a local copy of an external concept included); Claude Opus 5.6 (the rest), issue #359 · **Recorded by:** Claude

## Context
From the owner's testing: "The system should not allow the same classification to be added multiple times, including the local copies of external concepts." The example was a title with "preferred terms", to which "Primary Name" could be added. In the test data "preferred terms" is a local record whose root `equivalent` names `aat:300404670`, and Primary Name is what the Value Set calls `aat:300404670`. They are one concept under two addresses.

Only the same address was compared until now, and only when the editor adds a reference (rule R7). Data that arrives another way was not checked at all. In a sample of 21,347 published records of the test instance, 146 have a name or identifier whose types repeat one address. In another sample of that size no list repeats a concept by an equivalent. Two texts and two LUX records of the golden corpus repeat an address too.

The equivalents of a concept are only in its record (`records.data`). The names tables (migration 0020), `entity_labels` and the sidecar rows in PostgreSQL do not have them.

## Decision
1. **The rule.** Two references name the same concept when they have the same address, when one lists the other among its equivalents, or when both list the same address among theirs. A reference's equivalents are those of its concept record here and any it states inline. `http` and `https` are the same address. The rule is about two references and is not followed through a third.
2. **Where.** In `classified_as`, `made_of`, `technique` and `language`, of the record and of any node in it. Their values are concepts that say something of the node, in no order, so a repeat says nothing. It does not apply to `equivalent` and `broader`, where the local concept and the authority's may both belong, nor to people, places and other records: two that share an equivalent are for a merge. The editor's search fields refuse the same address in every list, as dropping an item already did.
3. **Validation reports it as a warning, `LAE-RULE-006`**, at the later entry, with `uri`, `first` and `property`. Not a violation: about 7 records in 1,000 of the data have a repeat already and must stay publishable, and an `equivalent` added to a concept's record must not block every record that uses the concept. A warning must be accepted at publish, and a grid batch or an import refuses or asks about one that a record did not have. Nothing is removed for the user.
4. **The lookup** is one query by the unique index on `records.uri` and the primary key of `record_aliases` (`lae.vocab.equivalents`), for concept records only. There is no new table and no QLever query. A publish takes the equivalents of a concept in its own bundle from that draft.
5. **`GET /api/vocab/entity-labels` also gives `equivalents`.** The pickers compare with them (`frontend/src/widgets/sameConcept.ts`, the same rule).
6. **The editor shows what is there as disabled, with the reason** ("already added as preferred terms"), in every select, pill, search list and web address field. Drops and "Link to slot…" say it is already there. A select or search list waits until the equivalents are known. If they cannot be fetched, only addresses are compared and validation reports the rest.
7. **Value Sets and profiles are unchanged.** A binding says which values are allowed, not that two are one; no profile key could express this rule.

## Alternatives
- **A violation.** It fits "should not allow" more closely, but see decision 3 (owner question B52).
- **Removing the repeat on publish or import.** Something would go without the user's word (issue #346).
- **A table of equivalents.** Faster in bulk, but it needs a migration, a build over all records and upkeep at every publish, for a lookup that reads a few rows by key.
- **Equivalents in the Value Set bundle.** It would be out of date as soon as a concept record is published.
- **Hiding the option.** The user would not learn why Primary Name is missing.

## Consequences
- A name with only the local "preferred terms" cannot also get Primary Name, but the check "one of the Names should be classified as Primary Name" and the Value Set of title types still look for the AAT address. Replacing the local one satisfies both. *Decided 2026-12-24: the local one will count there too (ADR-0082, issue #368).*
- PostgreSQL holds no equivalents of authority records. The AAT and the LCSH record of one concept are found the same only when a local record or the reference itself names both.
- Validation reads the records of the concepts a document refers to, one more query.
