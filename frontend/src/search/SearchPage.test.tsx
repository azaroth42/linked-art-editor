import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Facet, SearchFacets, SearchResult } from "../api/hooks/search.ts";
import { EDITOR, errorResponse, type Handler, stubFetch } from "../api/testing.ts";
import { App } from "../app/App.tsx";
import { routes } from "../app/routes.tsx";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";

const PAINTING = "0190a3b2-7c4d-7e8f-9a0b-1c2d3e4f5a6c";
const PAINTER = "0190a3b2-7c4d-7e8f-9a0b-1c2d3e4f5a6d";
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
        uri: `https://data.test/id/${PAINTER}`,
        id: PAINTER,
        type: "Person",
        label: "Rembrandt",
        has_draft: false,
        has_qa_findings: true,
      },
    ],
    facets: [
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

const COUNTED: Facet[] = [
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
];

function counts(...missing: string[]): SearchFacets {
  return { facets: COUNTED.filter((facet) => !missing.includes(facet.name)), missing };
}

/** An answer a test gives when it wants to. */
function later(): { handler: Handler; answer: (response: Response) => void } {
  let answer: (response: Response) => void = () => undefined;
  const promise = new Promise<Response>((resolve) => {
    answer = resolve;
  });
  return { handler: () => promise, answer };
}

function renderSearch(
  path: string,
  search: Handler,
  facets: Handler = () => Response.json(counts()),
) {
  const requests = stubFetch({
    "GET /auth/me": () => Response.json(EDITOR),
    "GET /api/search": search,
    "GET /api/search/facets": facets,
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
  const asked = (wanted: string) =>
    requests
      .filter((request) => new URL(request.url).pathname === wanted)
      .map((request) => new URL(request.url).searchParams);
  return {
    router,
    searches: () => asked("/api/search"),
    countings: () => asked("/api/search/facets"),
  };
}

const found = () => screen.findByRole("heading", { level: 2, name: "45 records found" });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SearchPage", () => {
  it("sends the URL's search to the API and shows results and facets", async () => {
    const { searches, countings } = renderSearch(
      `/search?q=night&class=HumanMadeObject&facet.classified_as=${encodeURIComponent(PAINTINGS)}&facet.date_from=-500&page=2`,
      () => Response.json(result(2)),
    );
    await found();
    const sent = searches()[0];
    expect(sent?.get("q")).toBe("night");
    expect(sent?.getAll("class")).toEqual(["HumanMadeObject"]);
    expect(sent?.getAll("facet.classified_as")).toEqual([PAINTINGS]);
    expect(sent?.get("facet.date_from")).toBe("-500");
    expect(sent?.get("page")).toBe("2");
    const counted = countings()[0];
    expect(counted?.get("q")).toBe("night");
    expect(counted?.getAll("facet.classified_as")).toEqual([PAINTINGS]);
    expect(counted?.has("page")).toBe(false);
    expect(screen.getByRole<HTMLInputElement>("searchbox").value).toBe("night");

    const list = screen.getByTestId("search-results");
    const link = within(list).getByRole("link", { name: "Night Watch" });
    expect(link.getAttribute("href")).toBe(`/edit/${PAINTING}`);
    expect(within(list).getByText("Draft")).toBeDefined();
    expect(within(list).getByText("QA findings")).toBeDefined();
    within(list).getByRole("link", { name: "Rembrandt" });

    const filters = screen.getByRole("complementary", { name: "Filters" });
    const classes = await within(filters).findByRole("group", { name: "Class" });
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

  it.each([
    ["LAE-SEARCH-003", "Search is not available right now. Please try again later."],
    [
      "LAE-SEARCH-007",
      "Search is being prepared. Please try again later. Editing and publishing work as usual.",
    ],
    ["LAE-SEARCH-008", "The search took too long. Add a word or a filter, or try again."],
  ])("says why the search failed (%s), and tries again", async (code, message) => {
    const user = userEvent.setup();
    let up = false;
    renderSearch("/search?q=night", () =>
      up ? Response.json(result()) : errorResponse(503, code, "/api/search"),
    );
    const alert = (await screen.findByText(message)).closest<HTMLElement>("[role=alert]");
    up = true;
    await user.click(within(alert as HTMLElement).getByRole("button", { name: "Try again" }));
    await found();
    expect(screen.queryByText(message)).toBeNull();
  });

  it("shows the results before the counts", async () => {
    const { handler, answer } = later();
    renderSearch("/search?q=night&class=HumanMadeObject", () => Response.json(result()), handler);
    await found();
    const facets = screen.getByTestId("facets");
    expect(facets.getAttribute("aria-busy")).toBe("true");
    expect(within(facets).getByText("Counting…")).toBeDefined();
    // What is ticked can be unticked already, and the page's own facet is there.
    const ticked = within(facets).getByRole<HTMLInputElement>("checkbox", {
      name: "Human-Made Object",
    });
    expect(ticked.checked).toBe(true);
    within(facets).getByRole("checkbox", { name: "Has a draft (1)" });
    answer(Response.json(counts()));
    await within(facets).findByRole("checkbox", { name: "Human-Made Object (40)" });
    expect(facets.getAttribute("aria-busy")).toBe("false");
    expect(within(facets).queryByText("Counting…")).toBeNull();
  });

  it("keeps the counts before while the next load, and does not count again for a page", async () => {
    const user = userEvent.setup();
    const next = later();
    const { countings, searches } = renderSearch(
      "/search?q=night",
      () => Response.json(result()),
      (request) =>
        new URL(request.url).searchParams.has("class")
          ? next.handler(request)
          : Response.json(counts()),
    );
    const facets = await screen.findByTestId("facets");
    await within(facets).findByRole("checkbox", { name: "Human-Made Object (40)" });
    await user.click(await screen.findByRole("button", { name: "Next page" }));
    await waitFor(() => expect(searches().at(-1)?.get("page")).toBe("2"));
    await user.click(within(facets).getByRole("checkbox", { name: "Has a draft (1)" }));
    await waitFor(() => expect(searches().at(-1)?.get("facet.status")).toBe("draft"));
    expect(countings()).toHaveLength(1);

    await user.click(within(facets).getByRole("checkbox", { name: "Person (5)" }));
    await waitFor(() => expect(countings()).toHaveLength(2));
    expect(facets.getAttribute("aria-busy")).toBe("true");
    within(facets).getByRole("checkbox", { name: "paintings (30)" });
    expect(
      within(facets).getByRole<HTMLInputElement>("checkbox", { name: "Person (5)" }).checked,
    ).toBe(true);
    next.answer(Response.json(counts()));
    await waitFor(() => expect(facets.getAttribute("aria-busy")).toBe("false"));
  });

  it("keeps a ticked value of a missing facet, and asks for the missing counts again", async () => {
    const user = userEvent.setup();
    let late = false;
    const { router, countings } = renderSearch(
      "/search?q=night",
      () => Response.json(result()),
      () => Response.json(late ? counts("classified_as") : counts()),
    );
    const facets = await screen.findByTestId("facets");
    late = true;
    await user.click(await within(facets).findByRole("checkbox", { name: "paintings (30)" }));
    await within(facets).findByText("Some counts took too long.");
    // The facet is missing: its ticked value stays, with the label seen before.
    const ticked = within(facets).getByRole<HTMLInputElement>("checkbox", { name: "paintings" });
    expect(ticked.checked).toBe(true);
    within(facets).getByRole("checkbox", { name: "Human-Made Object (40)" });

    late = false;
    await user.click(within(facets).getByRole("button", { name: "Try again" }));
    await within(facets).findByRole("checkbox", { name: "paintings (30)" });
    expect(within(facets).queryByText("Some counts took too long.")).toBeNull();
    expect(countings()).toHaveLength(3);

    late = true;
    await user.click(within(facets).getByRole("checkbox", { name: "paintings (30)" }));
    expect(router.state.location.search).toBe("?q=night");
  });

  it("shows the results without filters when these cannot be loaded, and tries again", async () => {
    const user = userEvent.setup();
    let up = false;
    const { router } = renderSearch(
      "/search?q=night&facet.has_iiif=true",
      () => Response.json(result()),
      () =>
        up ? Response.json(counts()) : errorResponse(503, "LAE-SEARCH-003", "/api/search/facets"),
    );
    await found();
    const facets = screen.getByTestId("facets");
    await within(facets).findByText("The filters could not be loaded.");
    screen.getByRole("link", { name: "Night Watch" });
    within(facets).getByRole("checkbox", { name: "Has a representation" });
    up = true;
    await user.click(within(facets).getByRole("button", { name: "Try again" }));
    await user.click(
      await within(facets).findByRole("checkbox", { name: "Has a representation (3)" }),
    );
    expect(within(facets).queryByText("The filters could not be loaded.")).toBeNull();
    expect(router.state.location.search).toBe("?q=night");
  });

  it("follows the text query when the URL changes under it", async () => {
    const { router } = renderSearch("/search?q=night", () => Response.json(result()));
    const box = await screen.findByRole<HTMLInputElement>("searchbox");
    expect(box.value).toBe("night");
    await router.navigate("/search?q=day");
    await waitFor(() => expect(box.value).toBe("day"));
  });
});
