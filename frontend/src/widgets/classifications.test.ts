import { describe, expect, it } from "vitest";

import type { UiProfile } from "../api/hooks/editing.ts";
import {
  bindingGroup,
  classificationGroups,
  claims,
  partitionClassifications,
} from "./classifications.ts";
import { AAT, BUNDLE, slot } from "./testing.tsx";
import { findVocabulary, type Reference } from "./vocab.ts";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";

const PAINTING = `${AAT}300033618`;
const ARTWORK = `${AAT}300133025`;
const TYPE_OF_WORK = `${AAT}300435443`;

function reference(id: string, fields: Partial<Reference> = {}): Reference {
  return { id, type: "Type", label: null, metatypes: [], ...fields };
}

const vocabulary = (id: string) => {
  const found = findVocabulary(BUNDLE, id);
  if (found === null) {
    throw new Error(id);
  }
  return found;
};

const classification = (id: string, valueSet: string, advanced = false) =>
  slot({
    id,
    label: { en: id },
    path: "classified_as",
    widget: "classification",
    value_set: valueSet,
    advanced,
  });

function profile(slots: ReturnType<typeof slot>[]): UiProfile {
  return {
    class: "HumanMadeObject",
    version: 1,
    sections: [{ id: "all", label: { en: "All" }, advanced: false, slots }],
  } as UiProfile;
}

describe("claims (TermSelect)", () => {
  it("claims pinned terms, inline metatypes of a rule, and the rule's classes", () => {
    const work = vocabulary("vocab:type_of_work");
    const material = vocabulary("vocab:material");
    expect(claims(work, reference(PAINTING), NOTHING_KNOWN)).toBe(true);
    expect(claims(work, reference(`${AAT}1`, { metatypes: [TYPE_OF_WORK] }), NOTHING_KNOWN)).toBe(
      true,
    );
    expect(claims(work, reference(`${AAT}1`), NOTHING_KNOWN)).toBe(false);
    expect(claims(work, reference(ARTWORK, { metatypes: [TYPE_OF_WORK] }), NOTHING_KNOWN)).toBe(
      false,
    );
    expect(
      claims(material, reference(`${AAT}300012363`, { type: "Material" }), NOTHING_KNOWN),
    ).toBe(true);
    expect(claims(vocabulary("vocab:work_title_types"), reference(`${AAT}1`), NOTHING_KNOWN)).toBe(
      false,
    );
  });
});

describe("partitionClassifications", () => {
  it("splits values by route, unsettled ones aside", () => {
    const routes: Record<string, string | null> = { a: "vocab:x", b: null, c: null };
    const { claimed, other, pending } = partitionClassifications(
      ["a", "b", "c"],
      ["vocab:x", "vocab:y"],
      (value) => routes[value] ?? null,
      (value) => value !== "c",
    );
    expect(claimed).toEqual(
      new Map([
        ["vocab:x", ["a"]],
        ["vocab:y", []],
      ]),
    );
    expect(other).toEqual(["b"]);
    expect(pending).toEqual(["c"]);
  });
});

describe("classificationGroups", () => {
  it("orders slot cards first, then Value Sets bound to the path without a slot", () => {
    const groups = classificationGroups(
      profile([classification("type_of_work", "vocab:type_of_work")]),
      BUNDLE,
    );
    const classified = groups.get("classified_as");
    expect(classified?.vocabularies.map((vocab) => vocab.id)).toEqual([
      "vocab:type_of_work",
      "vocab:style",
    ]);
    expect(classified?.unslotted.map((vocab) => vocab.id)).toEqual(["vocab:style"]);
    expect(classified?.ownerSlotId).toBe("type_of_work");
  });

  it("gives the path's extra cards to its last slot that is not advanced", () => {
    const groups = classificationGroups(
      profile([
        classification("type_of_work", "vocab:type_of_work"),
        classification("style", "vocab:style", true),
      ]),
      BUNDLE,
    );
    expect(groups.get("classified_as")?.ownerSlotId).toBe("type_of_work");
    const allAdvanced = classificationGroups(
      profile([
        classification("type_of_work", "vocab:type_of_work", true),
        classification("style", "vocab:style", true),
      ]),
      BUNDLE,
    );
    expect(allAdvanced.get("classified_as")?.ownerSlotId).toBe("style");
  });
});

describe("bindingGroup", () => {
  it("puts the slot's Value Set first, then the other sets bound to the path", () => {
    const group = bindingGroup(BUNDLE, "HumanMadeObject", "classified_as", {
      id: "event_type",
      value_set: "vocab:style",
    });
    expect(group.vocabularies.map((v) => v.id)).toEqual(["vocab:style", "vocab:type_of_work"]);
    expect(group.unslotted.map((v) => v.id)).toEqual(["vocab:type_of_work"]);
    expect(group.ownerSlotId).toBe("event_type");
  });

  it("has every bound set when the slot names none, and none on an unbound path", () => {
    const bound = bindingGroup(BUNDLE, "HumanMadeObject", "made_of", { id: "x" });
    expect(bound.vocabularies.map((v) => v.id)).toEqual(["vocab:material"]);
    expect(bindingGroup(BUNDLE, "Person", "made_of", { id: "x" }).vocabularies).toEqual([]);
  });
});
