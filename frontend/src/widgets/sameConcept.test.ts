import { describe, expect, it } from "vitest";

import { findSame, isConceptList } from "./sameConcept.ts";
import { readReference, type Reference } from "./vocab.ts";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";

// The same cases as `backend/tests/validation/test_repeats.py`.

const AAT = "http://vocab.getty.edu/aat/";
const PREFERRED = `${AAT}300404670`;
const FORMER = `${AAT}300417193`;
const WIKIDATA = "http://www.wikidata.org/entity/Q115778090";
const LOCAL = "https://data.test/id/01a2a4c4-0af4-7464-a5cb-fd3cf8aaf6e3";
const LOCAL_2 = "https://data.test/id/01a2a4c6-8468-720b-abc3-1a1b7c4c4e3c";

const reference = (id: string, more: object = {}): Reference =>
  readReference({ id, type: "Type", ...more }) as Reference;
const knowing = (known: Record<string, string[]>) => (uri: string) => known[uri] ?? [];
const KNOWN = knowing({ [LOCAL]: [PREFERRED, WIKIDATA] });

describe("findSame", () => {
  it.each([
    ["the same address", PREFERRED, PREFERRED],
    ["a local record of it", LOCAL, PREFERRED],
    ["what it is a local record of", PREFERRED, LOCAL],
    ["https for http", LOCAL, PREFERRED.replace("http:", "https:")],
  ])("finds %s", (_, held, uri) => {
    expect(findSame([reference(FORMER), reference(held)], uri, KNOWN)?.id).toBe(held);
  });

  it("finds a second local record that shares an equivalent", () => {
    const known = knowing({ [LOCAL]: [PREFERRED, WIKIDATA], [LOCAL_2]: [WIKIDATA] });
    expect(findSame([reference(LOCAL)], LOCAL_2, known)?.id).toBe(LOCAL);
  });

  it("finds an equivalent the reference itself states", () => {
    const stated = reference(LOCAL, { equivalent: [{ id: PREFERRED, type: "Type" }] });
    expect(findSame([stated], PREFERRED, NOTHING_KNOWN)).toBe(stated);
  });

  it("lets unrelated concepts be", () => {
    expect(findSame([reference(LOCAL)], FORMER, KNOWN)).toBeNull();
    expect(findSame([reference(LOCAL)], LOCAL_2, knowing({ [LOCAL_2]: [FORMER] }))).toBeNull();
    // Nothing is known of the local record.
    expect(findSame([reference(LOCAL)], PREFERRED, NOTHING_KNOWN)).toBeNull();
  });
});

describe("isConceptList", () => {
  it.each([
    ["classified_as", true],
    ["identified_by[Name].classified_as", true],
    ["made_of", true],
    ["broader", false],
    ["equivalent", false],
    ["produced_by.carried_out_by", false],
  ])("%s: %s", (path, expected) => {
    expect(isConceptList(path)).toBe(expected);
  });
});
