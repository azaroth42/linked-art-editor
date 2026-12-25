import { describe, expect, it } from "vitest";

import type { VocabBundle } from "../../vocab/useVocabBundle.ts";
import {
  bindingsByClass,
  langTags,
  moveItem,
  setLangEntry,
  termTitle,
  tidyDefinition,
  unboundValueSets,
  uriLines,
  withBindingEnforcement,
  writeProblems,
} from "./editing.ts";

const BUNDLE: VocabBundle = {
  version: "v1",
  vocabularies: [
    {
      id: "vocab:a",
      version: 1,
      label: { en: "A" },
      mode: "enumerated",
      enforcement: "strict",
      terms: [],
    },
    {
      id: "vocab:b",
      version: 1,
      label: { en: "B" },
      mode: "enumerated",
      enforcement: "advisory",
      terms: [],
    },
    {
      id: "vocab:c",
      version: 1,
      label: { en: "C" },
      mode: "enumerated",
      enforcement: "advisory",
      terms: [],
    },
  ],
  bindings: [
    {
      entity_class: "Person",
      property_path: "classified_as",
      vocabulary_id: "vocab:b",
      enforcement: null,
      effective_enforcement: "advisory",
    },
    {
      entity_class: "HumanMadeObject",
      property_path: "classified_as",
      vocabulary_id: "vocab:a",
      enforcement: "extensible",
      effective_enforcement: "extensible",
    },
    {
      entity_class: "Person",
      property_path: "classified_as",
      vocabulary_id: "vocab:a",
      enforcement: null,
      effective_enforcement: "strict",
    },
  ],
};

describe("moveItem", () => {
  it("moves an item and clamps the target", () => {
    expect(moveItem(["a", "b", "c"], 0, 1)).toEqual(["b", "a", "c"]);
    expect(moveItem(["a", "b", "c"], 2, 0)).toEqual(["c", "a", "b"]);
    expect(moveItem(["a", "b", "c"], 1, 9)).toEqual(["a", "c", "b"]);
    expect(moveItem(["a", "b", "c"], 5, 0)).toEqual(["a", "b", "c"]);
  });
});

describe("LangMap edits", () => {
  it("sets and removes entries; an empty map is null", () => {
    expect(setLangEntry(null, "en", "Painting")).toEqual({ en: "Painting" });
    expect(setLangEntry({ en: "Painting" }, "fr", "Peinture")).toEqual({
      en: "Painting",
      fr: "Peinture",
    });
    expect(setLangEntry({ en: "Painting", fr: "Peinture" }, "fr", "")).toEqual({ en: "Painting" });
    expect(setLangEntry({ en: "Painting" }, "en", "")).toBeNull();
  });

  it("lists en first, then the other tags in code-point order", () => {
    expect(langTags({ fr: "x", de: "y", en: "z" })).toEqual(["en", "de", "fr"]);
    expect(langTags(null)).toEqual([]);
  });

  it("titles a term by its curated label, else the bundle's", () => {
    const term = {
      uri: "https://example.org/t",
      label: { en: "Curated", fr: "Choisi" },
      is_default: false,
      deprecated: false,
      default_label: "From AAT",
    };
    const french = ["fr", "und", "en"];
    expect(termTitle(term, french)).toBe("Choisi");
    expect(termTitle(term, ["de", "und", "en"])).toBe("Curated");
    expect(termTitle({ ...term, label: null }, french)).toBe("From AAT");
    // The bundle's labels count in the same order; a curated one replaces its language's.
    const bundled = { fr: "De l'AAT", de: "Aus dem AAT" };
    expect(termTitle({ ...term, label: null }, french, bundled)).toBe("De l'AAT");
    expect(termTitle(term, french, bundled)).toBe("Choisi");
    expect(termTitle(term, ["de", "und", "en"], bundled)).toBe("Aus dem AAT");
  });
});

describe("rule edits", () => {
  it("drops blank and repeated URI lines", () => {
    expect(uriLines(" https://a\n\nhttps://b \nhttps://a\n")).toEqual(["https://a", "https://b"]);
    expect(
      tidyDefinition({
        label: { en: "x" },
        mode: "rule",
        enforcement: "strict",
        rule: {
          metatype_uris: ["https://a", "", "https://a"],
          broader_roots: [""],
          exclusions: [],
          classes: ["Type"],
        },
      }).rule,
    ).toEqual({
      metatype_uris: ["https://a"],
      broader_roots: [],
      exclusions: [],
      classes: ["Type"],
    });
  });
});

describe("bindings", () => {
  it("groups bindings by class and path", () => {
    expect(
      bindingsByClass(BUNDLE).map(([cls, bindings]) => [cls, bindings.map((b) => b.vocabulary_id)]),
    ).toEqual([
      ["HumanMadeObject", ["vocab:a"]],
      ["Person", ["vocab:a", "vocab:b"]],
    ]);
    expect(unboundValueSets(BUNDLE)).toEqual(["vocab:c"]);
  });

  it("changes the enforcement of one binding in the full list", () => {
    const changed = withBindingEnforcement(
      BUNDLE,
      BUNDLE.bindings[2] as VocabBundle["bindings"][number],
      "strict",
    );
    expect(changed.map((binding) => binding.enforcement)).toEqual([null, "extensible", "strict"]);
    expect(changed[0]).toEqual({
      entity_class: "Person",
      property_path: "classified_as",
      vocabulary_id: "vocab:b",
      enforcement: null,
    });
  });
});

describe("writeProblems", () => {
  it("keeps the well-formed problems of an error's params", () => {
    expect(
      writeProblems({ problems: [{ path: "$.label", keyword: "required" }, "junk", { path: 1 }] }),
    ).toEqual([{ path: "$.label", keyword: "required" }]);
    expect(writeProblems(undefined)).toEqual([]);
  });
});
