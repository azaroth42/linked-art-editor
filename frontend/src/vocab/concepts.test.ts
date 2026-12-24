import { describe, expect, it } from "vitest";

import { AAT, AAT_LANGUAGE_TAGS } from "../widgets/languages.ts";
import { addresses, conceptKey, knownFrom, NOTHING_KNOWN, standsFor } from "./concepts.ts";

// The cases of `backend/tests/vocab/test_equivalents.py`: both must give the same addresses.
const FIXTURE = Object.values(
  import.meta.glob<{
    recognised: string[];
    wanted: string[];
    known: Record<string, string[]>;
    recognised_known: Record<string, string[]>;
    cases: { name: string; reference: unknown; addresses: string[]; stands_for: string | null }[];
  }>("../../../backend/tests/vocab/data/equivalents_cases.json", {
    eager: true,
    import: "default",
  }),
)[0];
if (FIXTURE === undefined) {
  throw new Error("equivalents_cases.json is missing");
}
const WANTED = new Set(FIXTURE.wanted.map(conceptKey));

describe("what a reference stands for", () => {
  it.each(FIXTURE.cases)("$name", ({ reference, addresses: expected, stands_for }) => {
    const known = knownFrom(FIXTURE.known);
    expect(addresses(reference, known)).toEqual(expected);
    expect(standsFor(reference, WANTED, known)).toBe(stands_for);
    // The short list of the records that matter gives the same answer.
    expect(standsFor(reference, WANTED, knownFrom(FIXTURE.recognised_known))).toBe(stands_for);
  });

  it("is the reference itself when nothing is known", () => {
    const local = { id: "https://ex.org/id/english" };
    expect(standsFor(local, WANTED, NOTHING_KNOWN)).toBeNull();
    const stated = { ...local, equivalent: [{ id: `${AAT}300388277` }] };
    expect(standsFor(stated, WANTED, NOTHING_KNOWN)).toBe("//vocab.getty.edu/aat/300388277");
  });

  it("is nothing for a value that is no reference", () => {
    for (const value of [null, undefined, "x", 5, []]) {
      expect(addresses(value, NOTHING_KNOWN)).toEqual([]);
    }
  });
});

/** AAT ids of the editor's code that it puts into records and compares with nothing. */
const WRITTEN_ONLY = [
  "300215302", // Digital Image
  "300404272", // Possibly by
  "300435436", // Production statement
  "300435446", // Creator description
];

describe("the addresses the editor recognises", () => {
  const sources = import.meta.glob<string>(
    ["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}", "!../**/testing.{ts,tsx}", "!../**/schema.d.ts"],
    { eager: true, query: "?raw", import: "default" },
  );
  const listed = new Set(FIXTURE.recognised);

  it("are in the server's list, each AAT id in the code", () => {
    const inCode = Object.values(sources).flatMap((source) =>
      [
        ...source
          .replace(/\/\*[\s\S]*?\*\//g, "")
          .matchAll(/["`](?:[^"`\s]*(?:\/aat\/|aat:|\{AAT\}))?(300\d{6})["`]/g),
      ].map(([, id = ""]) => id),
    );
    expect(inCode.length).toBeGreaterThan(AAT_LANGUAGE_TAGS.size);
    const missing = inCode.filter((id) => !listed.has(`${AAT}${id}`));
    expect([...new Set(missing)].sort()).toEqual(WRITTEN_ONLY);
  });
});
