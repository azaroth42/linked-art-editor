# ADR-0069: Integers the SPARQL index cannot hold are written to it as decimals

**Status:** Accepted · **Date:** 2026-12-05 · **Decided by:** Claude Opus 5.5 as implementer of issue #293 (Rob Sanderson may override) · **Recorded by:** Claude · **Amends:** A13 (what `DELETE DATA` / `INSERT DATA` send), C3 (`LAE-RDF-007`), ADR-0059 (the export a rebuild loads)

## Context
A record may hold an integer from −2⁶³ to 2⁶⁴−1 (the projection's `INT_MIN … INT_MAX`, the import's `NUMBER_MIN … NUMBER_MAX`, review of #267). JSON-LD expansion writes a JSON integer as an `xsd:integer` literal with the exact digits, and the canonical lines of a revision keep it so.

QLever 0.6.0 (`deploy/QLEVER_VERSION`) stores an integer in 60 bits, −2⁵⁹ … 2⁵⁹−1. Measured against 0.6.0 for issue #293:

- **Beyond 64 bits** (2⁶⁴−1) the parser refuses the literal: `qlever index` fails the *whole* build ("Value 18446744073709551615 cannot be represented as an integer value inside QLever"), so one such record blocks every `build-index` and every blue/green rebuild (Step 2.18); the sync worker's `INSERT DATA` is answered 400, a rejection, and the event ends as a dead letter.
- **Within 64 but beyond 60 bits** the value is stored **wrapped, without a word**: 2⁵⁹ is read back as −2⁵⁹, 2⁶³−1 as −1, −2⁶³ as 0, in a build and in an update alike.
- An `xsd:decimal` of any of these digits is stored as the nearest double and answered as `xsd:double`.

The setting `parser-integer-overflow-behavior` (`overflowing-integers-become-doubles`) does not help: 0.6.0 does not pass it to the parsers that read the input (the build still fails with it set, in parallel and in serial parsing; fixed upstream after 0.6.0, QLever PR 3401), updates do not read it, and where it works it covers only the values beyond 64 bits, not the wrapped ones.

## Decision
1. **The index form.** Everything that goes to QLever passes through `lae.rdf.index_form.index_line`: the export that `build-index` and every rebuild load (`lae.bootstrap.export.expand_batch`), both sides of every update (`lae.sparql.updates.build_update`, `build_graph_insert`) and the graph files of sidecar datasets (`lae.sidecar.build.as_quad`). An object literal of `xsd:integer` or a derived integer type whose value lies outside −2⁵⁹ … 2⁵⁹−1 is written as `"<digits>"^^xsd:decimal` (sign kept, `+` and leading zeros dropped); every other line is unchanged. The index then holds the nearest double: a SPARQL query sees a number close to the value, never a wrong one, and nothing fails.
2. **Canonical lines do not change.** Revisions, diffs, `EXPANDER_VERSION` and the stored and published JSON-LD keep the exact integer; the index form is only how the index is told. Insert and delete are rewritten alike, so a `DELETE DATA` names the triple its `INSERT DATA` wrote. Records that already hold such a value need nothing: the next build or rebuild writes them in the index form.
3. **The audit** (`lae.sync.audit`) compares such an integer by the double the index holds; an index built before this change that holds a wrapped value is reported as a mismatch, and a rebuild repairs it.
4. **A warning, not a refusal.** Validation adds the warning `LAE-RDF-007` at the pointer of each such integer that expansion writes, with `params.value` and `params.indexed` (the double, as text). It comes from `validate_document`, which validate and publish share (contract 1.10b), and must be acknowledged like any warning. Nothing that was valid becomes invalid.
5. **`deploy/Qleverfile`** sets `parser-integer-overflow-behavior` to `overflowing-integers-become-doubles` as a backstop for a later QLever (input that bypasses `index_line`); with 0.6.0 it has no effect.

## Alternatives considered
- **Only the QLever setting** (option A of the issue): has no effect in 0.6.0, and would not stop the silent wrapping beyond 60 bits.
- **Refusing such integers in validation, the projection or the import** (option B): would make records invalid that are valid Linked Art and that the projection, publish and the import accept today (the import test of #267 commits 2⁶⁴−1); a refusal in the projection would also make existing drafts un-hydratable. Records already stored would still break a rebuild, so the index form is needed anyway. Whether the warning should become a violation is an owner question (`docs/questions.md`, Issue #293).
- **Writing the value as `xsd:double` with a double's digits**: the same stored value, but the decimal keeps the exact digits in what is sent, needs no float formatting, and is what QLever's own error message recommends.
- **Changing the expander** (`xsd:decimal` in the canonical lines): would change `EXPANDER_VERSION`, every diff of such a record and its published RDF, for a limit of one index.

## Consequences
- A valid record never fails a build, a rebuild or an update because of an integer; issue #293's repro builds.
- SPARQL sees 2⁶⁴−1 as 1.8446744073709552E19 (`xsd:double`), and integers between 2⁵⁹ and 2⁶³ approximately instead of wrapped. The record, its JSON-LD and Turtle, and its revisions keep the exact value.
- Two different large integers that round to the same double are one triple in the index; deleting one removes it for both until the next rebuild. The audit reports that case.
- An index built before this change that holds a wrapped value keeps it until it is rebuilt; a `DELETE DATA` in the index form does not remove the wrapped triple, and the audit reports the record.
