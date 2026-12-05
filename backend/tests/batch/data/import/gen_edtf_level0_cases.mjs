// Generates edtf_level0_cases.json with the editor's own EDTF bounds (contract 2.15 §5 test 17).
//
// Run once from the repository root (Node 23.6+ strips the TypeScript types itself) and commit
// the output:
//
//   node backend/tests/batch/data/import/gen_edtf_level0_cases.mjs \
//     > backend/tests/batch/data/import/edtf_level0_cases.json
//
// Each case is {text, ok, begin, end, error}: what frontend/src/widgets/edtfBounds.ts parseEdtf
// gives for the text. test_import_mapping.py checks that the importer's level 0 placement writes
// the same bounds (and refuses the same texts). Only level 0 texts and malformed ones are listed:
// edtf.js also reads texts the importer refuses by contract (a two-digit century such as "84"
// is level 1) and rolls an impossible day over (1900-02-29 becomes 1 March), which the importer
// refuses as not a level 0 date.
import { parseEdtf } from "../../../../../frontend/src/widgets/edtfBounds.ts";

const TEXTS = [
  "1984",
  "2000",
  "1900",
  "0000",
  "0001",
  "-0001",
  "-0479",
  "1984-02",
  "2000-02",
  "1900-02",
  "1984-12",
  "-0479-02",
  "1984-02-29",
  "2000-02-29",
  "1984-01-01",
  "1984-12-31",
  "-0479-03-15",
  "1950/1960",
  "1950-06/1951",
  "1950-06-15/1950-06-16",
  "-0500/-0479",
  "1984/1984",
  "1960/1950",
  "1950-06/1950",
  "1950/1950-06",
  "1984-13",
  "1984-02-30",
  "1984-1-1",
  "abc",
];

const cases = TEXTS.map((text) => {
  const found = parseEdtf(text);
  return found.ok
    ? { text, ok: true, begin: found.begin, end: found.end }
    : { text, ok: false, error: found.error };
});
process.stdout.write(JSON.stringify(cases, null, 2) + "\n");
