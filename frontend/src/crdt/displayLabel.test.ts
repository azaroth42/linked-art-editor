import { describe, expect, it } from "vitest";

import { NOTHING_KNOWN } from "../vocab/concepts.ts";
import { displayLabel, nameFrom } from "./displayLabel.ts";
import { languageTagOf, languageTagsOf, normalizeTag } from "./langtags.ts";
import type { JsonObject } from "./rules.ts";

const PRIMARY = [{ id: "http://vocab.getty.edu/aat/300404670", type: "Type" }];

function name(content: string, notation: string | null, primary = false): JsonObject {
  return {
    type: "Name",
    content,
    ...(notation !== null && { language: [{ type: "Language", notation }] }),
    ...(primary && { classified_as: PRIMARY }),
  };
}

function label(names: JsonObject[], chain: string[], rest: JsonObject = {}) {
  return displayLabel({ identified_by: names, ...rest }, "en", chain, NOTHING_KNOWN);
}

// The same rules as backend/tests/labels/test_transclude.py and test_extract.py.
describe("displayLabel", () => {
  const night = [name("The Night Watch", "en-GB", true), name("La Ronde de nuit", "fr", true)];

  it("takes the first range of the chain that matches", () => {
    expect(label(night, ["fr", "en"])).toEqual({ text: "La Ronde de nuit", language: "fr" });
    expect(label(night, ["de", "en"])).toEqual({ text: "The Night Watch", language: "en-GB" });
    // en-US does not match en-GB, nor fr-CA fr.
    expect(label(night, ["en-US", "fr-CA", "fr"])?.text).toBe("La Ronde de nuit");
  });

  it("prefers an exact tag, then the alphabetically first longer one", () => {
    const names = [name("US", "en-US"), name("GB", "en-GB"), name("Plain", "en")];
    expect(label(names, ["en"])?.text).toBe("Plain");
    expect(label(names.slice(0, 2), ["en"])?.text).toBe("GB");
  });

  it("chooses among the primary names, if there are any", () => {
    expect(label([name("Other", "fr"), name("Main", "fr", true)], ["fr"])?.text).toBe("Main");
    expect(label([name("Autre", "fr"), name("Main", "en", true)], ["fr", "en"])).toEqual({
      text: "Main",
      language: "en",
    });
  });

  it("counts a name for each of its languages", () => {
    const languages = ["de", "en", "fr"].map((notation) => ({ type: "Language", notation }));
    const names = [
      name("angiosperms", null, true),
      { ...name("Paracryphiaceae", null, true), language: languages },
    ];
    for (const language of ["de", "en", "fr"]) {
      expect(label(names, [language])).toEqual({ text: "Paracryphiaceae", language });
    }
  });

  it("gives no language for a name that has none", () => {
    const names = [name("Untagged", null, true), name("Main", "en", true)];
    expect(label(names, ["fr", "und", "en"])).toEqual({ text: "Untagged", language: null });
  });

  it("names a thing described in place by the same rule", () => {
    const reader = { order: ["fr", "und", "en"], labelLanguage: "en", known: NOTHING_KNOWN };
    expect(nameFrom(night, reader)).toBe("La Ronde de nuit");
    expect(nameFrom([{ type: "Identifier", content: "1" }], reader)).toBeNull();
    expect(nameFrom(undefined, reader)).toBeNull();
  });

  it("takes the first name of a language, in document order", () => {
    const names = [name("First", "fr", true), name("Second", "fr", true), name("Third", "fr")];
    expect(label(names, ["fr"])?.text).toBe("First");
    expect(label(names.slice(2).concat(name("Fourth", "fr")), ["fr"])?.text).toBe("Third");
  });

  it("falls back to the default name, then to the stored label, then to none", () => {
    expect(label([name("Nachtwache", "de")], ["en"])).toEqual({
      text: "Nachtwache",
      language: "de",
    });
    expect(label([name("Untagged", null)], ["en"])).toEqual({ text: "Untagged", language: null });
    expect(label([], ["en"], { _label: " Stored  label " })?.text).toBe("Stored label");
    expect(label([name("  ", "en")], ["en"], { _label: " " })).toBeNull();
    expect(label([], ["en"])).toBeNull();
  });
});

describe("normalizeTag", () => {
  it("gives the canonical form, as the server does", () => {
    expect(normalizeTag(" ENG-gb ")).toBe("en-GB");
    expect(normalizeTag("zh-hant-tw")).toBe("zh-Hant-TW");
    expect(normalizeTag("en-x-GB")).toBe("en-x-gb");
    expect(normalizeTag("not a tag")).toBeNull();
    expect(languageTagOf({ id: "http://vocab.getty.edu/aat/300388306" }, NOTHING_KNOWN)).toBe("fr");
  });
});

// The same rules as `language_tags` in backend/tests/labels/test_langtags.py.
describe("languageTagsOf", () => {
  const unknown = { id: "https://data.test/id/a-language", type: "Language" };
  const french = { type: "Language", notation: "fr" };
  const tags = (language: unknown) => languageTagsOf({ type: "Name", language }, NOTHING_KNOWN);

  it("gives every known language once, in order", () => {
    expect(tags([french, { notation: "en" }, { notation: "FR" }])).toEqual(["fr", "en"]);
    expect(tags(french)).toEqual(["fr"]);
  });

  it("gives und only when no language is known", () => {
    expect(tags([unknown, french, "not an object"])).toEqual(["fr"]);
    expect(tags([unknown])).toEqual(["und"]);
    expect(tags([])).toEqual(["und"]);
    expect(tags(undefined)).toEqual(["und"]);
    expect(languageTagsOf({ type: "Name" }, NOTHING_KNOWN)).toEqual(["und"]);
  });
});
