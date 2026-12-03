/**
 * The review dialog reads a refused row's `LAE-PUB-003` params as the batch service sends them
 * (`lae.batch.service._violations`): publish's own shape, `records`: record id → diagnostics.
 */
import { describe, expect, it } from "vitest";

import { diagnosticCodes } from "./BatchReviewDialog.tsx";

const RECORD = "0192f0c1-7b1e-7c3a-9d2e-000000000001";

describe("diagnosticCodes", () => {
  it("lists the violation codes of a row refused with LAE-PUB-003", () => {
    const params = {
      records: {
        [RECORD]: [
          { code: "LAE-SHACL-002", severity: "warning", path: "/identified_by", params: {} },
          { code: "LAE-RULE-004", severity: "violation", path: "/classified_as/0", params: {} },
          { code: "LAE-RULE-003", severity: "violation", path: "/identified_by/0", params: {} },
          { code: "LAE-RULE-004", severity: "violation", path: "/classified_as/1", params: {} },
        ],
      },
    };
    expect(diagnosticCodes(params)).toEqual(["LAE-RULE-003", "LAE-RULE-004"]);
  });

  it("finds none in the params of the other row codes", () => {
    expect(diagnosticCodes({ record_id: RECORD, expected_version: 1, version: 2 })).toEqual([]);
    expect(diagnosticCodes({ record_id: RECORD, warnings: [{ code: "LAE-SHACL-002" }] })).toEqual(
      [],
    );
  });
});
