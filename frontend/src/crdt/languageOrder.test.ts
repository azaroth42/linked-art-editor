import { describe, expect, it } from "vitest";

import {
  askedFor,
  chooseText,
  languageOrder,
  matchLabel,
  matchTag,
  widen,
} from "./languageOrder.ts";

interface Case {
  name: string;
  asked: string[];
  chosen: boolean;
  label_language: string;
  order: string;
}

const [FILE] = Object.values(
  import.meta.glob<{ cases: Case[] }>(
    "../../../backend/tests/labels/data/language_order_cases.json",
    { eager: true, import: "default" },
  ),
);
const CASES = FILE?.cases ?? [];

/** The sources of the application, to look for another order. */
const SOURCES = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"], {
  eager: true,
  query: "?raw",
  import: "default",
});

describe("languageOrder", () => {
  it("has the cases shared with the server", () => {
    expect(CASES.length).toBeGreaterThan(20);
  });

  it.each(CASES)("$name", ({ asked, chosen, label_language, order }) => {
    expect(languageOrder(askedFor(asked, chosen), label_language).join(" ")).toBe(order);
  });

  it("widens nothing to nothing", () => {
    expect(widen([])).toEqual([]);
  });
});

describe("choosing", () => {
  it("prefers the exact tag, then the alphabetically first longer one", () => {
    expect(matchTag(["fr-FR", "fr", "fr-CA"], ["fr-CA", "fr"])).toBe("fr-CA");
    expect(matchTag(["fr-FR", "fr"], ["fr-CA", "fr"])).toBe("fr");
    expect(matchTag(["en", "fr-FR", "fr-CH"], ["fr", "und", "en"])).toBe("fr-CH");
  });

  it("takes `und` only for no language", () => {
    expect(matchTag(["und-Latn", "en"], ["fr", "und", "en"])).toBe("en");
    expect(matchTag(["und", "en"], ["fr", "und", "en"])).toBe("und");
  });

  it("hides no text for its language", () => {
    expect(matchLabel({ de: "Gemälde" }, ["fr", "und", "en"])).toBeNull();
    expect(chooseText({ de: "Gemälde", ja: "絵画" }, ["fr", "und", "en"])).toBe("Gemälde");
    expect(chooseText(null, ["en"])).toBe("");
  });
});

describe("the only order", () => {
  const files = Object.entries(SOURCES);
  const holding = (pattern: RegExp) =>
    files.filter(([, text]) => pattern.test(text)).map(([path]) => path.replace(/^.*\//, ""));

  it("is built in one place, from one reading of the browser's languages", () => {
    expect(files.length).toBeGreaterThan(100);
    expect(holding(/\blanguageOrder\(/).sort()).toEqual([
      "languageOrder.ts",
      "useLanguageOrder.ts",
    ]);
    expect(holding(/\bnavigator\.languages?\b/)).toEqual(["useLanguageOrder.ts"]);
    expect(holding(/\blocaleChain\b/)).toEqual([]);
    // What chooses is handed an order; it never writes one.
    expect(holding(/\b(?:matchTag|matchLabel|chooseText|termLabel)\([^()]*\[["'.]/)).toEqual([]);
  });
});
