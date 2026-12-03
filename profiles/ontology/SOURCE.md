# The Linked Art ontology (vendored)

The two data files here are copied byte for byte from `crom`, the Linked Art Python library,
which builds its classes from them (issue #217). `scripts/generate_shapes.py` reads them to
generate the SHACL shapes in `profiles/shapes/` (ADR-0053). Do not edit them here: re-vendor from
upstream, update this file, and regenerate.

| | |
| :-- | :-- |
| Repository | `thegetty/crom` (https://github.com/thegetty/crom), local checkout `/Users/rs2668/Development/linked-art/crom` |
| Commit | `3bc1e259bac6ec9b9c8dc6943cd045454d60eeaf` |
| Source path | `cromulent/data/crm_vocab.tsv`, `cromulent/data/crm-profile.json` |
| Vendored on | 2026-12-03 |

## SHA-256

| File | SHA-256 |
| :-- | :-- |
| `crm_vocab.tsv` | `9d3787645c539d07eb652b19bce2f219430fb13f38b2d561ee89ad6d0e3b6687` |
| `crm-profile.json` | `3490609086b255e48c05193e1459aa4e5ca5babc897f6f0d9d9687853c921267` |

## What the generator reads

- `crm_vocab.tsv`: one row per class or property of CIDOC-CRM, CRMsci, CRMdig and the Linked Art
  extensions (`la:`), tab-separated with a header row: `term`, `term type` (`class` or
  `property`), `json-ld key`, `label`, `scope note`, `subPropertyOf` (for a class, its
  superclasses, `|`-separated), `domain`, `range`, `inverse`, and three columns crom uses. The
  generator reads the class hierarchy and the domain and range of each property
  (`lae.validation.shapegen.Ontology`).
- `crm-profile.json`: a class maps to `1` or `0` (Linked Art uses it or not); a property to
  `[okay, multiple]`, whether Linked Art uses it and whether more than one value is allowed. A
  property with `multiple` `0` gets the warning `LAE-SHACL-027` where the JSON Schema allows a
  list.

## Re-vendoring

```sh
cp ../crom/cromulent/data/crm_vocab.tsv ../crom/cromulent/data/crm-profile.json profiles/ontology/
shasum -a 256 profiles/ontology/*.tsv profiles/ontology/*.json
uv run --project backend python scripts/generate_shapes.py
```

Then update the commit, the date and the hashes above, review the diff of
`profiles/shapes/` and `docs/upstream/schema-ontology-mismatches.md`, and run
`scripts/shacl_corpus_report.py` to see the effect on the golden corpus.
