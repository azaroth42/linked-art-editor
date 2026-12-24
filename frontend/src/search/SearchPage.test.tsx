import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { SearchResult } from "../api/hooks/search.ts";
import { EDITOR, errorResponse, type Routes, stubFetch } from "../api/testing.ts";
import { App } from "../app/App.tsx";
import { routes } from "../app/routes.tsx";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";

const PAINTING = "0190a3b2-7c4d-7e8f-9a0b-1c2d3e4f5a6c";
const PAINTINGS = "http://vocab.getty.edu/aat/300033618";
const DRAWINGS = "http://vocab.getty.edu/aat/300033973";

function result(page = 1): SearchResult {
  return {
    q: "night",
    page,
    page_size: 20,
    total: 45,
    results: [
      {
        uri: `https://data.test/id/${PAINTING}`,
        id: PAINTING,
        type: "HumanMadeObject",
        label: "Night Watch",
        has_draft: true,
        has_qa_findings: false,
      },
      {
        uri: "https://data.test/id/gone",
        id: null,
        type: "Person",
        label: "Gone",
        has_draft: false,
        has_qa_findings: true,
      },
    ],
    facets: [
      {
        name: "class",
        page_only: false,
        values: [
          { value: "HumanMadeObject", label: null, count: 40, selected: true },
          { value: "Person", label: null, count: 5, selected: false },
        ],
      },
      {
        name: "classified_as",
        page_only: false,
        values: [
          { value: PAINTINGS, label: "paintings", count: 30, selected: false },
          { value: DRAWINGS, label: null, count: 1200, selected: false },
        ],
      },
      { name: "made_of", page_only: false, values: [] },
      {
        name: "has_iiif",
        page_only: false,
        values: [{ value: "true", label: null, count: 3, selected: false }],
      },
      {
        name: "status",
        page_only: true,
        values: [
          { value: "draft", label: null, count: 1, selected: false },
          { value: "qa", label: null, count: 1, selected: false },
        ],
      },
    ],
  };
}

function renderSearch(path: string, search: Routes["GET /api/search"]) {
  const requests = stubFetch({
    "GET /auth/me": () => Response.json(EDITOR),
    "GET /api/search": search,
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <Suspense fallback={null}>
        <App router={router} queryClient={queryClient} />
      </Suspense>
    </I18nextProvider>,
  );
  const searches = () =>
    requests
      .filter((request) => new URL(request.url).pathname === "/api/search")
      .map((request) => new URL(request.url).searchParams);
  return { router, searches };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SearchPage", () => {
  it("sends the URL's search to the API and shows results and facets", async () => {
    const { searches } = renderSearch(
      `/search?q=night&class=HumanMadeObject&facet.classified_as=${encodeURIComponent(PAINTINGS)}&facet.date_from=-500&page=2`,
      () => Response.json(result(2)),
    );
    await screen.findByRole("heading", { level: 2, name: "45 records found" });
    const sent = searches()[0];
    expect(sent?.get("q")).toBe("night");
    expect(sent?.getAll("class")).toEqual(["HumanMadeObject"]);
    expect(sent?.getAll("facet.classified_as")).toEqual([PAINTINGS]);
    expect(sent?.get("facet.date_from")).toBe("-500");
    expect(sent?.get("page")).toBe("2");
    expect(screen.getByRole<HTMLInputElement>("searchbox").value).toBe("night");

    const list = screen.getByTestId("search-results");
    const link = within(list).getByRole("link", { name: "Night Watch" });
    expect(link.getAttribute("href")).toBe(`/edit/${PAINTING}`);
    expect(within(list).getByText("Draft")).toBeDefined();
    expect(within(list).getByText("QA findings")).toBeDefined();
    expect(within(list).queryByRole("link", { name: "Gone" })).toBeNull();
    expect(within(list).getByText("No longer available")).toBeDefined();

    const filters = screen.getByRole("complementary", { name: "Filters" });
    const classes = within(filters).getByRole("group", { name: "Class" });
    expect(
      within(classes).getByRole<HTMLInputElement>("checkbox", { name: "Human-Made Object (40)" })
        .checked,
    ).toBe(true);
    const types = within(filters).getByRole("group", { name: "Classification" });
    within(types).getByRole("checkbox", { name: "paintings (30)" });
    within(types).getByRole("checkbox", { name: `${DRAWINGS} (1,200)` });
    expect(within(filters).queryByRole("group", { name: "Material" })).toBeNull();
    within(filters).getByRole("checkbox", { name: "Has a representation (3)" });
    const status = within(filters).getByRole("group", { name: "Status" });
    expect(within(status).getByText("Counted on this page only.")).toBeDefined();
    expect(
      within(filters).getByRole<HTMLInputElement>("spinbutton", { name: "From year" }).value,
    ).toBe("-500");

    // "Open in Grid" passes the search on, without its page.
    const grid = screen.getByRole("link", { name: "Open in Grid" });
    const target = new URL(grid.getAttribute("href") ?? "", "http://localhost");
    expect(target.pathname).toBe("/grid");
    const passed = new URLSearchParams(target.searchParams.get("search") ?? "");
    expect(passed.get("q")).toBe("night");
    expect(passed.getAll("facet.classified_as")).toEqual([PAINTINGS]);
    expect(passed.get("page")).toBeNull();
    expect(screen.getByText("Page 2 of 3")).toBeDefined();
  });

  it("ticks and unticks facet values in the URL, back on the first page", async () => {
    const user = userEvent.setup();
    const { router } = renderSearch("/search?q=night&class=HumanMadeObject&page=2", () =>
      Response.json(result(2)),
    );
    const filters = await screen.findByRole("complementary", { name: "Filters" });
    await user.click(await within(filters).findByRole("checkbox", { name: "paintings (30)" }));
    let params = new URLSearchParams(router.state.location.search);
    expect(params.getAll("facet.classified_as")).toEqual([PAINTINGS]);
    expect(params.get("page")).toBeNull();
    await user.click(within(filters).getByRole("checkbox", { name: "Person (5)" }));
    params = new URLSearchParams(router.state.location.search);
    expect(params.getAll("class")).toEqual(["HumanMadeObject", "Person"]);
    await user.click(within(filters).getByRole("checkbox", { name: "Human-Made Object (40)" }));
    params = new URLSearchParams(router.state.location.search);
    expect(params.getAll("class")).toEqual(["Person"]);
    await user.click(within(filters).getByRole("checkbox", { name: "Has a representation (3)" }));
    expect(new URLSearchParams(router.state.location.search).get("facet.has_iiif")).toBe("true");
    await user.click(within(filters).getByRole("checkbox", { name: "Has a draft (1)" }));
    expect(new URLSearchParams(router.state.location.search).get("facet.status")).toBe("draft");

    await user.click(within(filters).getByRole("button", { name: "Clear all filters" }));
    expect(router.state.location.search).toBe("?q=night");
  });

  it("sets the text query, the dates and the page", async () => {
    const user = userEvent.setup();
    const { router } = renderSearch("/search", () => Response.json(result()));
    const box = await screen.findByRole("searchbox", { name: "Search published records" });
    await user.type(box, "  rembrandt van  ");
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(router.state.location.search).toBe("?q=rembrandt+van");

    await user.type(screen.getByRole("spinbutton", { name: "From year" }), "1600");
    await user.type(screen.getByRole("spinbutton", { name: "To year" }), "1700");
    await user.click(screen.getByRole("button", { name: "Apply dates" }));
    let params = new URLSearchParams(router.state.location.search);
    expect([params.get("facet.date_from"), params.get("facet.date_to")]).toEqual(["1600", "1700"]);

    await user.click(await screen.findByRole("button", { name: "Next page" }));
    params = new URLSearchParams(router.state.location.search);
    expect(params.get("page")).toBe("2");
  });

  it("says why the search failed", async () => {
    renderSearch("/search?q=night", () => errorResponse(503, "LAE-SEARCH-003", "/api/search"));
    await screen.findByText("Search is not available right now. Please try again later.");
  });

  it("follows the text query when the URL changes under it", async () => {
    const { router } = renderSearch("/search?q=night", () => Response.json(result()));
    const box = await screen.findByRole<HTMLInputElement>("searchbox");
    expect(box.value).toBe("night");
    await router.navigate("/search?q=day");
    await waitFor(() => expect(box.value).toBe("day"));
  });
});
