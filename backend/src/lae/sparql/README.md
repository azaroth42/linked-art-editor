# lae.sparql

SPARQL text is built by code, never by string formatting (Phase 2 Step 2.2).

| Module | What | Origin |
| :-- | :-- | :-- |
| `terms.py` | Leaf terms (`Triple`, `Filter`, `Values`, `Binding`, `OrderBy`, ...) and the two functions that make user values safe: `iri()` (rejects anything that cannot be an IRIREF) and `string_literal()` (escapes). | Vendored from `lux/qlever-middletier/qleverlux/sparql/terms.py` @ `7b38ac1` (Phase 1 Step 1.3 took `iri` and `string_literal` @ `937ea8b`; Step 2.2 the rest). |
| `builder.py` | `GraphPattern` (plain, `OPTIONAL`, `UNION`, `FILTER NOT EXISTS`, `GRAPH`, `SERVICE`), `BNode`, `SelectQuery`, `UpdateQuery` (DELETE/INSERT/WHERE), and lae's `InsertData` / `DeleteData`. | Vendored from `qleverlux/sparql/builder.py` @ `7b38ac1`; `InsertData` and `DeleteData` added here (LUX `TODO.md` §5.1). |
| `updates.py` | The sync worker's request (`render_update`: at most four operations on the default graph and `urn:graph:search`), and strings for one kind of operation, over canonical N-Triples lines. | lae, Phase 1 Step 1.11; ADR-0074. |
| `graphs.py` | QLever's name of the default graph. | lae, ADR-0074. |

The builder has no LUX dependency. Its tests are vendored with it (`backend/tests/sparql/`: the
W3C SPARQL 1.0 examples and one SPARQL 1.1 test per construct, compared by rdflib algebra).

## Rules for callers

- **Every value that is not a literal piece of query text goes through `iri()` or
  `string_literal()`.** No other term checks or escapes anything: `Triple`, `Filter`, `Values`,
  `Binding` and the rest render their strings as written.
- `InsertData` / `DeleteData` take canonical N-Triples lines (`lae.rdf.canonical`), checked by
  `lae.sparql.updates.build_update`, and write to the default graph. With no lines they render
  as the empty string: there is nothing to send.

## Deviations from LUX

- **`string_literal`** also escapes a `u` or `U` that follows a backslash of the value, writing it
  as its own codepoint escape exactly as `lae.rdf.canonical.escape_literal` does (Step 1.13).
  SPARQL decodes `\uXXXX` / `\UXXXXXXXX` before it tokenizes, and QLever does so even after an
  escaped backslash, so LUX's version lets a value such as backslash `u0022` become a quote.
  The guide's "keep `iri()` and `string_literal()` exactly" is read as "keep lae's Phase 1
  versions", which carry this fix; `iri()` is unchanged from LUX.
- Type hints were completed for `mypy --strict`; behaviour is otherwise unchanged.

## Known limits

- **`OrderBy` with several variables** renders `ASC(?a ?b)`, which is not SPARQL. Add one
  `OrderBy` per variable (`ORDER BY ASC(?a) DESC(?b)`).
- **`Values` quoting.** Each value goes through `in_brackets`: a value starting with `<` is kept,
  a value starting with `http` is wrapped in `<...>` unchecked, anything else is written as is.
  So a string literal whose text starts with `http` becomes an IRI, and an unchecked URL can
  break out of the brackets. Always pass `iri(uri)` or `string_literal(text)` output.
- `Values` binds one variable; `VALUES` after the WHERE clause, `UNDEF`, `MINUS`,
  `SERVICE SILENT`, `CONSTRUCT`, `ASK`, `DESCRIBE`, `DELETE WHERE` (use `updates.py`), `WITH`,
  `USING`, and the graph management updates (`LOAD`, `CLEAR`, `CREATE`, `DROP`, `COPY`, `MOVE`,
  `ADD`) are not expressible; the vendored tests list them (`UNSUPPORTED`) and fail when support
  is added.
- `InsertData` / `DeleteData` write the default graph only (`GRAPH <g> { ... }` is not built).
- Property paths are written into the predicate slot of a `Triple` as text
  (`(skos:broader|crm:P127_has_broader_term)+`), unchecked.

Tests that pin the two named limits: `backend/tests/sparql/test_builder.py`.
