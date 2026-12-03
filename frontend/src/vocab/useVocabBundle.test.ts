import { describe, expect, it } from "vitest";

import { AAT, BUNDLE } from "../widgets/testing.tsx";
import { parsePath } from "../crdt/pathSyntax.ts";
import {
  claimsEveryValue,
  getBindings,
  getVocabulary,
  pathsOverlap,
  routeClassification,
  type VocabBundle,
  vocabIndex,
} from "./useVocabBundle.ts";

const PAINTING = `${AAT}300033618`;
const ARTWORK = `${AAT}300133025`;
const BAROQUE = `${AAT}300021140`;
const TYPE_OF_WORK = `${AAT}300435443`;
const STYLE = `${AAT}300015646`;
const POPLAR = `${AAT}300012363`;
const OIL_PAINT = `${AAT}300015050`;

const none = { vocab_ids: [], metatype_uris: [] };

/** {@link BUNDLE} with `extra` bindings `[class, path, Value Set]` added. */
function withBindings(extra: [string, string, string][]): VocabBundle {
  return {
    ...BUNDLE,
    bindings: [
      ...BUNDLE.bindings,
      ...extra.map(([entity_class, property_path, vocabulary_id]) => ({
        entity_class,
        property_path,
        vocabulary_id,
        enforcement: null,
        effective_enforcement: "extensible" as const,
      })),
    ],
  };
}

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

  it("routes every value of a single-binding path to its set (ADR-0048)", () => {
    // made_of has only vocab:material (a class-only rule): a non-member Material and a Type
    // alike, as validation claims every value there.
    expect(route("HumanMadeObject", POPLAR, none, { path: "made_of" })).toBe("vocab:material");
    expect(route("HumanMadeObject", PAINTING, null, { path: "made_of" })).toBe("vocab:material");
    expect(
      route(
        "HumanMadeObject",
        POPLAR,
        { vocab_ids: ["vocab:style"], metatype_uris: [STYLE] },
        {
          path: "made_of",
        },
      ),
    ).toBe("vocab:material");
    // Only a candidate card can take it.
    expect(
      route("HumanMadeObject", POPLAR, none, { path: "made_of", candidates: ["vocab:style"] }),
    ).toBeNull();
  });

  it("leaves shared paths to claims by metatype: no routing by class", () => {
    expect(route("HumanMadeObject", `${AAT}1`, none)).toBeNull();
    expect(route("HumanMadeObject", POPLAR, none, { path: "classified_as" })).toBeNull();
    // A class-only rule on a shared path claims nothing.
    const shared = withBindings([["HumanMadeObject", "made_of", "vocab:style"]]);
    expect(
      routeClassification(shared, "HumanMadeObject", POPLAR, none, { path: "made_of" }),
    ).toBeNull();
  });

  it("routes a non-member to an enumerated set when every binding is enumerated", () => {
    const path = "identified_by[Name].classified_as";
    expect(route("HumanMadeObject", `${AAT}3`, none, { path })).toBe("vocab:work_title_types");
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

describe("pathsOverlap and claimsEveryValue (mirror lae.validation.vocab_rules)", () => {
  it.each([
    ["made_of", "made_of", true],
    ["made_of", "made_of[Material]", true],
    ["made_of[Material]", "made_of[Type]", false],
    ["identified_by[Name].classified_as", "identified_by.classified_as", true],
    ["identified_by[Name].classified_as", "identified_by[Identifier].classified_as", false],
    ["dimension", "dimension.unit", false],
    ["classified_as", "made_of", false],
  ])("%s and %s overlap: %s", (first, second, overlap) => {
    expect(pathsOverlap(parsePath(first), parsePath(second))).toBe(overlap);
    expect(pathsOverlap(parsePath(second), parsePath(first))).toBe(overlap);
  });

  it("counts one binding per record class, overlapping paths together", () => {
    expect(claimsEveryValue(BUNDLE, "HumanMadeObject", "made_of")).toBe(true);
    expect(claimsEveryValue(BUNDLE, "HumanMadeObject", "classified_as")).toBe(false);
    expect(claimsEveryValue(BUNDLE, "HumanMadeObject", "identified_by[Name].classified_as")).toBe(
      true,
    );
    expect(claimsEveryValue(BUNDLE, "HumanMadeObject", "dimension")).toBe(false);
    expect(claimsEveryValue(null, "HumanMadeObject", "made_of")).toBe(false);
    // The same path on another class is another path.
    const person = withBindings([["Person", "made_of", "vocab:style"]]);
    expect(claimsEveryValue(person, "HumanMadeObject", "made_of")).toBe(true);
    expect(claimsEveryValue(person, "Person", "made_of")).toBe(true);
    // The same set on an overlapping path is still one binding; another set is not.
    const same = withBindings([["HumanMadeObject", "made_of[Material]", "vocab:material"]]);
    expect(claimsEveryValue(same, "HumanMadeObject", "made_of")).toBe(true);
    const other = withBindings([["HumanMadeObject", "made_of[Material]", "vocab:style"]]);
    expect(claimsEveryValue(other, "HumanMadeObject", "made_of")).toBe(false);
    expect(claimsEveryValue(other, "HumanMadeObject", "made_of[Material]")).toBe(false);
    // Different class filters select different values: one binding each.
    const apart = withBindings([
      ["Person", "made_of[Type]", "vocab:style"],
      ["Person", "made_of[Material]", "vocab:type_of_work"],
    ]);
    expect(claimsEveryValue(apart, "Person", "made_of[Type]")).toBe(true);
  });
});
