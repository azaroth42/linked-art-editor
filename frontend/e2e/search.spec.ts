import { expect, type Page, type Route, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";
import { IMAGE_ID, KYLIX_ID, MANIFEST_ID, PAINTER_ID, READER_BASE_URI } from "./readerRecords.ts";

// Step 2.7: the faceted search workbench and the command palette. The e2e stack has no QLever
// (CI never starts one), so `GET /api/search` and `GET /api/search/facets` are answered by the test
// (`page.route`) from the records `globalSetup.ts` stores, honouring `q` and `class` and counting
// the class facet as the API does (each facet without its own filter). The answers themselves are
// checked against a real index by the backend's `tests/sync/test_search_qlever.py`. Everything
// else, the editor the results open and the palette's autocomplete, is the real stack.

interface Indexed {
  id: string;
  type: string;
  label: string;
  /** The words the pretend index has for the record. */
  words: string[];
}

const INDEX: Indexed[] = [
  {
    id: KYLIX_ID,
    type: "HumanMadeObject",
    label: "Red-figure kylix",
    words: ["red", "figure", "kylix"],
  },
  { id: PAINTER_ID, type: "Person", label: "Douris", words: ["douris", "kylix", "painter"] },
  { id: IMAGE_ID, type: "HumanMadeObject", label: "Kylix, detail", words: ["kylix", "detail"] },
  {
    id: MANIFEST_ID,
    type: "HumanMadeObject",
    label: "Kylix, manifest",
    words: ["kylix", "manifest"],
  },
];

function matchingWords(url: URL): Indexed[] {
  const words = (url.searchParams.get("q") ?? "").toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
  return INDEX.filter((record) =>
    words.every((word, index) =>
      index === words.length - 1
        ? record.words.some((w) => w.startsWith(word))
        : record.words.includes(word),
    ),
  );
}

function answer(url: URL) {
  const classes = url.searchParams.getAll("class");
  const results = matchingWords(url).filter(
    (record) => classes.length === 0 || classes.includes(record.type),
  );
  return {
    q: url.searchParams.get("q") ?? "",
    page: 1,
    page_size: 20,
    total: results.length,
    results: results.map((record) => ({
      uri: `${READER_BASE_URI}${record.id}`,
      id: record.id,
      type: record.type,
      label: record.label,
      has_draft: false,
      has_qa_findings: false,
    })),
    facets: [
      {
        name: "status",
        page_only: true,
        values: [
          { value: "draft", label: null, count: 0, selected: false },
          { value: "qa", label: null, count: 0, selected: false },
        ],
      },
    ],
  };
}

function counts(url: URL) {
  const classes = url.searchParams.getAll("class");
  const counted = new Map<string, number>();
  for (const record of matchingWords(url)) {
    counted.set(record.type, (counted.get(record.type) ?? 0) + 1);
  }
  return {
    facets: [
      {
        name: "class",
        page_only: false,
        values: [...counted]
          .sort((a, b) => b[1] - a[1])
          .map(([value, count]) => ({
            value,
            label: null,
            count,
            selected: classes.includes(value),
          })),
      },
    ],
    missing: [] as string[],
  };
}

type Counting = (route: Route, url: URL) => Promise<void>;

/**
 * Answer `GET /api/search` (not `/api/search/autocomplete`) and `GET /api/search/facets`
 * (`counting` instead, if given); returns the URLs of the searches asked for.
 */
async function pretendIndex(page: Page, counting?: Counting): Promise<URL[]> {
  const asked: URL[] = [];
  await page.route(
    (url) => url.pathname === "/api/search",
    (route: Route) => {
      const url = new URL(route.request().url());
      asked.push(url);
      return route.fulfill({ json: answer(url) });
    },
  );
  await page.route(
    (url) => url.pathname === "/api/search/facets",
    (route: Route) => {
      const url = new URL(route.request().url());
      return counting === undefined ? route.fulfill({ json: counts(url) }) : counting(route, url);
    },
  );
  return asked;
}

test("search a known label, filter by class, open the record; axe passes", async ({ page }) => {
  const asked = await pretendIndex(page);
  await login(page);
  await expect(page.getByRole("heading", { level: 1, name: "Search" })).toBeVisible();
  await expect(page).toHaveTitle("Search – Laertes");

  await page.getByRole("searchbox", { name: "Search published records" }).fill("kylix");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page).toHaveURL("/search?q=kylix");
  await expect(page.getByRole("heading", { level: 2, name: "4 records found" })).toBeVisible();
  const results = page.getByTestId("search-results");
  await expect(results.getByRole("link", { name: "Red-figure kylix" })).toBeVisible();
  await expect(results.getByRole("link", { name: "Douris" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Open in Grid" })).toHaveAttribute(
    "href",
    "/grid?search=q%3Dkylix",
  );
  await expectNoAxeViolations(page);

  const filters = page.getByRole("complementary", { name: "Filters" });
  // The box follows the URL, which changes just after the click.
  await filters.getByRole("checkbox", { name: "Human-Made Object (3)" }).click();
  await expect(page).toHaveURL("/search?q=kylix&class=HumanMadeObject");
  await expect(page.getByRole("heading", { level: 2, name: "3 records found" })).toBeVisible();
  await expect(results.getByRole("link", { name: "Douris" })).toHaveCount(0);
  // The other class keeps its count, so it can be added.
  await expect(filters.getByRole("checkbox", { name: "Person (1)" })).not.toBeChecked();
  const last = asked.at(-1);
  expect(last?.searchParams.get("q")).toBe("kylix");
  expect(last?.searchParams.getAll("class")).toEqual(["HumanMadeObject"]);
  await expectNoAxeViolations(page);

  await results.getByRole("link", { name: "Red-figure kylix" }).click();
  await expect(page).toHaveURL(`/edit/${KYLIX_ID}`);
  // The editor is headed by the label the result had.
  await expect(page.getByRole("heading", { level: 1, name: "Red-figure kylix" })).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL("/search?q=kylix&class=HumanMadeObject");
  await expect(filters.getByRole("checkbox", { name: "Human-Made Object (3)" })).toBeChecked();
});

test("results show before the counts, and without them; axe passes each time", async ({ page }) => {
  let respond: "wait" | "late" | "fail" | "count" = "wait";
  let release: () => void = () => undefined;
  const released = new Promise<void>((resolve) => {
    release = resolve;
  });
  await pretendIndex(page, async (route, url) => {
    if (respond === "wait") {
      await released;
    }
    if (respond === "fail") {
      const body = { code: "LAE-SEARCH-003", path: url.pathname, params: {} };
      return route.fulfill({ status: 503, json: body });
    }
    return route.fulfill({
      json: respond === "count" ? counts(url) : { facets: [], missing: ["class"] },
    });
  });
  await login(page);
  await page.goto("/search?q=kylix&class=Person");
  const filters = page.getByRole("complementary", { name: "Filters" });

  // Loading: the results are there, and the ticked class can be unticked.
  await expect(page.getByRole("heading", { level: 2, name: "1 record found" })).toBeVisible();
  await expect(page.getByTestId("facets")).toHaveAttribute("aria-busy", "true");
  await expect(filters.getByText("Counting…")).toBeVisible();
  await expect(filters.getByRole("checkbox", { name: "Person" })).toBeChecked();
  await expectNoAxeViolations(page);

  // Missing.
  respond = "late";
  release();
  await expect(filters.getByText("Some counts took too long.")).toBeVisible();
  await expect(filters.getByRole("checkbox", { name: "Person" })).toBeChecked();
  await expectNoAxeViolations(page);
  respond = "count";
  await filters.getByRole("button", { name: "Try again" }).click();
  await expect(filters.getByRole("checkbox", { name: "Person (1)" })).toBeChecked();
  await expect(filters.getByRole("checkbox", { name: "Object (3)" })).toBeVisible();

  // Failed.
  respond = "fail";
  await filters.getByRole("checkbox", { name: "Person (1)" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "4 records found" })).toBeVisible();
  await expect(filters.getByText("The filters could not be loaded.")).toBeVisible();
  await expectNoAxeViolations(page);
  respond = "count";
  await filters.getByRole("button", { name: "Try again" }).click();
  await expect(filters.getByRole("checkbox", { name: "Person (1)" })).not.toBeChecked();
});

test("the command palette opens a record with the keyboard alone; axe passes", async ({ page }) => {
  await pretendIndex(page);
  await login(page);
  await expect(page.getByRole("heading", { level: 1, name: "Search" })).toBeVisible();
  await page.keyboard.press("ControlOrMeta+k");
  const dialog = page.getByRole("dialog", { name: "Go to" });
  const input = dialog.getByRole("combobox", { name: "Find a record or an action" });
  await expect(input).toBeFocused();
  await expect(dialog.getByRole("option", { name: "New record" })).toBeVisible();
  await expectNoAxeViolations(page);

  // The real autocomplete: the e2e records are published and have their record ids.
  await page.keyboard.type("Douris");
  const painter = dialog.getByRole("option", { name: /^Douris/ });
  await expect(painter).toBeVisible();
  await expectNoAxeViolations(page);
  while ((await painter.getAttribute("aria-selected")) !== "true") {
    await page.keyboard.press("ArrowDown");
  }
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(`/edit/${PAINTER_ID}`);
  await expect(dialog).toBeHidden();

  // Escape closes it and gives the focus back.
  await page.keyboard.press("ControlOrMeta+k");
  await expect(input).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();

  // An action: Search, by typing and Enter.
  await page.keyboard.press("ControlOrMeta+k");
  await expect(input).toBeFocused();
  await page.keyboard.type("kylix");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL("/search?q=kylix");
  await expect(page.getByRole("heading", { level: 2, name: "4 records found" })).toBeVisible();
});

test("the header's New record button lists the classes with what each is for (issue #383)", async ({
  page,
}) => {
  await pretendIndex(page);
  await login(page);
  await expect(page.getByRole("heading", { level: 1, name: "Search" })).toBeVisible();
  await page.getByRole("banner").getByRole("button", { name: "New record" }).click();
  const dialog = page.getByRole("dialog", { name: "New record" });
  await expect(
    dialog.getByRole("combobox", { name: "Class or template of the new record" }),
  ).toBeFocused();
  // The common classes come first, each with a few words on what it is for.
  await expect(dialog.getByRole("option").first()).toHaveText(/^Human-Made Object.*a painting/);
  await expectNoAxeViolations(page);
  // There is no list of actions behind it: Escape closes.
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();

  // "new" and Enter in Go to starts a record too, rather than searching for "new".
  await page.keyboard.press("ControlOrMeta+k");
  await page.keyboard.type("new");
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("option", { name: /^Person/ })).toBeVisible();
  await page.keyboard.type("person");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/edit\//);
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
});
