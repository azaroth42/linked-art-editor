import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { READER_BASE_URI, READER_RECORDS } from "./readerRecords.ts";
import { GETTY_TERMS, REFERENCE_RECORDS } from "./referenceRecords.ts";

const BACKEND = fileURLToPath(new URL("../../backend", import.meta.url));
const SEED_SCRIPT = fileURLToPath(new URL("../../scripts/seed_e2e_records.py", import.meta.url));

/**
 * Import the Value Sets of `profiles/vocab/` and store the records the e2e tests open
 * (`readerRecords.ts`, `referenceRecords.ts`) in the e2e API's database (`LAE_DATABASE_URL`, as for the API itself).
 * Both replace what is there, so reruns are safe.
 */
export default function globalSetup(): void {
  const directory = mkdtempSync(join(tmpdir(), "lae-e2e-"));
  const input = join(directory, "records.json");
  try {
    // The editor's Value Set bundle (`GET /api/vocab/bundle`) reads the registry.
    execFileSync("uv", ["run", "--project", BACKEND, "--locked", "lae", "vocab", "import"], {
      stdio: "inherit",
    });
    writeFileSync(input, JSON.stringify([...READER_RECORDS, ...REFERENCE_RECORDS]));
    execFileSync(
      "uv",
      ["run", "--project", BACKEND, "--locked", "python", SEED_SCRIPT, "--input", input],
      { stdio: "inherit", env: { ...process.env, LAE_BASE_URI: READER_BASE_URI } },
    );
    // One term of the AAT, into PostgreSQL only. A version is loaded once, hence the new name.
    const terms = join(directory, "aat.jsonl");
    writeFileSync(terms, GETTY_TERMS.map((term) => `${JSON.stringify(term)}\n`).join(""));
    const load = ["sidecar", "load", "aat", terms, "--no-graph"];
    execFileSync(
      "uv",
      ["run", "--project", BACKEND, "--locked", "lae", ...load, "--version", `e2e-${Date.now()}`],
      { stdio: "inherit" },
    );
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}
