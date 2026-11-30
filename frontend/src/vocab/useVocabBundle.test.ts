import { describe, expect, it } from "vitest";

import { AAT, BUNDLE } from "../widgets/testing.tsx";
import { getBindings, getVocabulary, routeClassification, vocabIndex } from "./useVocabBundle.ts";

const PAINTING = `${AAT}300033618`;
const ARTWORK = `${AAT}300133025`;
const BAROQUE = `${AAT}300021140`;
const TYPE_OF_WORK = `${AAT}300435443`;
const STYLE = `${AAT}300015646`;
const POPLAR = `${AAT}300012363`;
const OIL_PAINT = `${AAT}300015050`;

const none = { vocab_ids: [], metatype_uris: [] };

describe("getVocabulary and getBindings", () => {
  it("find a Value Set and the bindings of a class", () => {
    expect(getVocabulary(BUNDLE, "vocab:style")?.mode).toBe("rule");
    expect(getVocabulary(BUNDLE, "vocab:nowhere")).toBeNull();
    expect(getVocabulary(null, "vocab:style")).toBeNull();
    expect(getBindings(BUNDLE, "HumanMadeObject").map((b) => b.vocabulary_id)).toHaveLength(4);
    expect(
      getBindings(BUNDLE, "HumanMadeObject", "classified_as").map((b) => b.vocabulary_id),
    ).toEqual(["vocab:type_of_work", "vocab:style"]);
    expect(getBindings(BUNDLE, "Person")).toEqual([]);
  });
});

describe("routeClassification", () => {
  const route = vocabIndex(BUNDLE).routeClassification;

  it("routes by the hydrated label's vocab_ids first", () => {
    // A member of Style by its label, though it is also a pinned term of Type of Work.
    expect(
      route("HumanMadeObject", PAINTING, { vocab_ids: ["vocab:style"], metatype_uris: [] }),
    ).toBe("vocab:style");
    // Memberships of sets not bound to the path do not count.
    expect(
      route("HumanMadeObject", `${AAT}1`, { vocab_ids: ["vocab:material"], metatype_uris: [] }),
    ).toBeNull();
  });

  it("then by the Value Sets' term lists", () => {
    expect(route("HumanMadeObject", PAINTING, null)).toBe("vocab:type_of_work");
    expect(route("HumanMadeObject", BAROQUE, none)).toBe("vocab:style");
    expect(route("HumanMadeObject", OIL_PAINT, none, { path: "made_of" })).toBe("vocab:material");
  });

  it("then by a rule's metatypes, as validation claims (ADR-0040), never an exclusion", () => {
    expect(route("HumanMadeObject", `${AAT}1`, { vocab_ids: [], metatype_uris: [STYLE] })).toBe(
      "vocab:style",
    );
    expect(
      route("HumanMadeObject", ARTWORK, { vocab_ids: [], metatype_uris: [TYPE_OF_WORK] }),
    ).toBeNull();
  });

  it("does not route a class-only rule by the reference's class (ADR-0041)", () => {
    expect(route("HumanMadeObject", POPLAR, none, { path: "made_of" })).toBeNull();
    expect(
      route(
        "HumanMadeObject",
        POPLAR,
        { vocab_ids: ["vocab:material"], metatype_uris: [] },
        {
          path: "made_of",
        },
      ),
    ).toBe("vocab:material");
  });

  it("follows the candidates' order and returns null without a bundle", () => {
    const both = { vocab_ids: ["vocab:type_of_work", "vocab:style"], metatype_uris: [] };
    expect(route("HumanMadeObject", `${AAT}2`, both)).toBe("vocab:type_of_work");
    expect(
      route("HumanMadeObject", `${AAT}2`, both, {
        candidates: ["vocab:style", "vocab:type_of_work"],
      }),
    ).toBe("vocab:style");
    expect(routeClassification(null, "HumanMadeObject", PAINTING, both)).toBeNull();
  });
});
