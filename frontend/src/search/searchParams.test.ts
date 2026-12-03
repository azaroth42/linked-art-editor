import { describe, expect, it } from "vitest";

import { searchQuery } from "../api/hooks/search.ts";
import {
  hasFilters,
  searchPath,
  textSearchPath,
  toggleFacet,
  withDates,
  withoutFilters,
  withPage,
  withQuery,
} from "./searchParams.ts";

const T = "http://t.test/";

describe("searchQuery", () => {
  it("turns the URL query into the API's parameters", () => {
    const params = new URLSearchParams(
      `q=+night+&class=Person&class=Group&facet.made_of=${T}oil&facet.has_iiif=true` +
        "&facet.date_from=-500&facet.date_to=x&facet.status=draft&page=3&other=1",
    );
    expect(searchQuery(params)).toEqual({
      q: "night",
      class: ["Person", "Group"],
      "facet.made_of": [`${T}oil`],
      "facet.has_iiif": true,
      "facet.date_from": -500,
      "facet.status": ["draft"],
      page: 3,
    });
  });

  it("leaves out what is empty or the first page", () => {
    expect(searchQuery(new URLSearchParams("q=+&page=1&facet.has_iiif=false"))).toEqual({});
  });
});

describe("search URL changes", () => {
  const base = new URLSearchParams(`q=night&class=Person&page=4`);

  it("ticks and unticks a value, once, on the first page", () => {
    const ticked = toggleFacet(base, "classified_as", `${T}a`, true);
    expect(ticked.toString()).toBe(
      `q=night&class=Person&facet.classified_as=${encodeURIComponent(`${T}a`)}`,
    );
    expect(
      toggleFacet(ticked, "classified_as", `${T}a`, true).getAll("facet.classified_as"),
    ).toHaveLength(1);
    expect(toggleFacet(base, "class", "Person", false).toString()).toBe("q=night");
    expect(toggleFacet(base, "has_iiif", "true", true).get("facet.has_iiif")).toBe("true");
    expect(base.get("page")).toBe("4"); // unchanged
  });

  it("sets the text, dates and page", () => {
    expect(withQuery(base, "  day ").toString()).toBe("q=day&class=Person");
    expect(withQuery(base, " ").has("q")).toBe(false);
    const dated = withDates(base, "1600", "");
    expect([dated.get("facet.date_from"), dated.has("facet.date_to")]).toEqual(["1600", false]);
    expect(withPage(base, 1).has("page")).toBe(false);
    expect(withPage(base, 5).get("page")).toBe("5");
  });

  it("clears the filters but keeps the text", () => {
    expect(hasFilters(base)).toBe(true);
    expect(withoutFilters(base).toString()).toBe("q=night");
    expect(hasFilters(new URLSearchParams("q=night&page=2"))).toBe(false);
  });

  it("builds search paths", () => {
    expect(searchPath(new URLSearchParams())).toBe("/search");
    expect(textSearchPath(" night watch ")).toBe("/search?q=night+watch");
    expect(textSearchPath("")).toBe("/search");
  });
});
