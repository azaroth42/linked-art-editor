import { type APIRequestContext, type Browser, expect, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";

// Step 2.8: the Grid view. The e2e stack has no QLever, so the Grid is opened on an explicit list
// of records (`/grid?ids=`); the Set and search selectors are covered by the backend tests.
// Fill-down stages a batch edit, the review dialog commits it (new published versions); Batch
// publish checks and publishes each selected row's draft.

const PAINTING = "http://vocab.getty.edu/aat/300033618";
const MUSEUM = "http://vocab.getty.edu/aat/300312281";
const BRITISH = "http://vocab.getty.edu/aat/300111159";

interface Diagnostic {
  code: string;
  path: string;
  severity: string;
}

/** Validate a record's draft and publish it, accepting the warnings the check found. */
async function publishDraft(request: APIRequestContext, id: string): Promise<void> {
  const validated = await request.post(`/api/records/${id}/draft/validate`);
  expect(validated.status()).toBe(200);
  const { items, draft_states } = (await validated.json()) as {
    items: Diagnostic[];
    draft_states: unknown[];
  };
  const response = await request.post(`/api/records/${id}/publish`, {
    data: {
      summary: "First version",
      accepted_warnings: items
        .filter((item) => item.severity === "warning")
        .map(({ code, path }) => ({ code, path })),
      draft_states,
    },
  });
  expect(response.status()).toBe(200);
}

/** Create and publish an object titled `title`, classified as `types`; its id. */
async function published(browser: Browser, title: string, types: string[] = []): Promise<string> {
  const context = await browser.newContext();
  const template: Record<string, unknown> = { identified_by: [{ type: "Name", content: title }] };
  if (types.length > 0) {
    template.classified_as = types.map((id) => ({ id, type: "Type", _label: "Painting" }));
  }
  const created = await context.request.post("/api/records", {
    data: { type: "HumanMadeObject", template },
  });
  expect(created.status()).toBe(201);
  const { id } = (await created.json()) as { id: string };
  await publishDraft(context.request, id);
  await context.close();
  return id;
}

/** Create and publish an object titled `title` that has `production`; its id. */
async function publishedProduction(
  browser: Browser,
  title: string,
  production: Record<string, unknown>,
): Promise<string> {
  const context = await browser.newContext();
  const created = await context.request.post("/api/records", {
    data: {
      type: "HumanMadeObject",
      template: { identified_by: [{ type: "Name", content: title }], produced_by: production },
    },
  });
  expect(created.status()).toBe(201);
  const { id } = (await created.json()) as { id: string };
  await publishDraft(context.request, id);
  await context.close();
  return id;
}

/** Create and publish a Group named `name`, classified as `types`; its id. */
async function publishedGroup(browser: Browser, name: string, types: string[]): Promise<string> {
  const context = await browser.newContext();
  const created = await context.request.post("/api/records", {
    data: {
      type: "Group",
      template: {
        identified_by: [{ type: "Name", content: name }],
        classified_as: types.map((id) => ({ id, type: "Type" })),
      },
    },
  });
  expect(created.status()).toBe(201);
  const { id } = (await created.json()) as { id: string };
  await publishDraft(context.request, id);
  await context.close();
  return id;
}

async function recordOf(
  request: APIRequestContext,
  id: string,
): Promise<{ data: Record<string, unknown> }> {
  const response = await request.get(`/api/records/${id}`);
  expect(response.status()).toBe(200);
  return {
    data: (await response.json()) as Record<string, unknown>,
  };
}

function classifications(data: Record<string, unknown>): string[] {
  const values = (data.classified_as ?? []) as { id: string }[];
  return values.map((value) => value.id);
}

test("fill-down copies a classification to three rows through a reviewed batch", async ({
  browser,
}) => {
  const ids = [
    await published(browser, "Grid painting", [PAINTING]),
    await published(browser, "Grid row two"),
    await published(browser, "Grid row three"),
    await published(browser, "Grid row four"),
  ];
  const page = await (await browser.newContext()).newPage();
  await login(page, `/grid?ids=${ids.join(",")}`);
  await expect(page.getByRole("heading", { level: 1, name: "Grid" })).toBeVisible();
  await expect(page).toHaveTitle("Grid – Laertes");
  await expect(page.getByTestId("grid-count")).toHaveText("4 records, none selected");
  const row = (n: number) => page.locator(`tr[data-record="${ids[n] ?? ""}"]`);
  await expect(row(0).locator('[data-column="type_of_work"]')).toContainText("Painting");
  await expectNoAxeViolations(page);

  for (const title of ["Grid row two", "Grid row three", "Grid row four"]) {
    await page.getByRole("checkbox", { name: `Select ${title}` }).check();
  }
  await expect(page.getByTestId("grid-count")).toHaveText("4 records, 3 selected");
  await row(0)
    .getByRole("button", { name: /^Fill down Type of Work from Grid painting/ })
    .click();
  const fill = page.getByRole("dialog", { name: /^Fill down: Type of Work/ });
  await expect(fill.getByTestId("fill-value")).toContainText("Painting");
  await fill.getByRole("button", { name: "Review" }).click();

  const review = page.getByRole("dialog", { name: "Review the batch edit" });
  await expect(review.getByTestId("batch-operation")).toContainText("in 3 records");
  await expectNoAxeViolations(page);
  await review.getByRole("button", { name: "Commit" }).click();
  await expect(review.getByTestId("batch-written")).toHaveText(
    "3 records were written (1 transaction).",
  );
  await review.getByRole("button", { name: "Close" }).click();
  for (const n of [1, 2, 3]) {
    await expect(row(n).locator('[data-column="type_of_work"]')).toContainText("Painting");
  }

  const context = await browser.newContext();
  for (const id of ids.slice(1)) {
    const { data } = await recordOf(context.request, id);
    expect(classifications(data)).toEqual([PAINTING]);
    const history = await context.request.get(`/api/records/${id}/revisions`);
    expect(history.status()).toBe(200);
    expect(((await history.json()) as unknown[]).length).toBe(2);
  }
  expect(classifications((await recordOf(context.request, ids[0] ?? "")).data)).toEqual([PAINTING]);
  await context.close();
});

test("a row opened in the Grid is edited in place and batch published", async ({ browser }) => {
  const ids = [
    await published(browser, "Grid edit one"),
    await published(browser, "Grid edit two"),
  ];
  const page = await (await browser.newContext()).newPage();
  await login(page, `/grid?ids=${ids.join(",")}`);
  const row = page.locator(`tr[data-record="${ids[0] ?? ""}"]`);
  await row.getByRole("button", { name: "Open Grid edit one for editing" }).click();
  await expect(row.getByText("Editing the draft")).toBeVisible();
  const title = row.locator('[data-slot="title"]').getByRole("textbox").first();
  await expect(title).toHaveValue("Grid edit one");
  await title.fill("Grid edit one, renamed");
  await expectNoAxeViolations(page);

  // The edit reaches the server's draft before the batch publish checks it.
  const api = await browser.newContext();
  await expect
    .poll(async () => {
      const diff = await api.request.post(`/api/records/${ids[0] ?? ""}/draft/diff`);
      return ((await diff.json()) as { changes: unknown[] }).changes.length;
    })
    .toBeGreaterThan(0);

  await page.getByRole("checkbox", { name: "Select Grid edit one" }).check();
  await page.getByRole("checkbox", { name: "Select Grid edit two" }).check();
  await page.getByRole("button", { name: "Batch publish (2)" }).click();
  const dialog = page.getByRole("dialog", { name: "Publish 2 records" });
  await dialog.getByLabel("Publish drafts that have only warnings").check();
  await dialog.getByRole("button", { name: "Publish", exact: true }).click();
  const outcomes = dialog.getByTestId("publish-outcome");
  await expect(outcomes.nth(0)).toHaveText("Grid edit one: published as version 2");
  await expect(outcomes.nth(1)).toHaveText(/^Grid edit two: no unpublished changes$/);
  await expectNoAxeViolations(page);
  await dialog.getByRole("button", { name: "Close" }).click();

  const { data } = await recordOf(api.request, ids[0] ?? "");
  const names = (data.identified_by ?? []) as { content?: string }[];
  expect(names.map((name) => name.content)).toContain("Grid edit one, renamed");
  await api.close();
});

test("a Group's Type of Group column shows its type and picks one from the Value Set", async ({
  browser,
}) => {
  // Issue #213: Group `classified_as` is a `classification` slot of `vocab:group_types` (with
  // `vocab:nationality` on the same path), and the Group profile's grid columns include it.
  const ids = [
    await publishedGroup(browser, "Grid museum", [MUSEUM, BRITISH]),
    await publishedGroup(browser, "Grid family", []),
  ];
  const page = await (await browser.newContext()).newPage();
  await login(page, `/grid?ids=${ids.join(",")}`);
  const row = (n: number) => page.locator(`tr[data-record="${ids[n] ?? ""}"]`);
  await expect(row(0).locator('[data-column="group_type"]')).toContainText("Museum");
  await expect(
    row(0).getByRole("button", { name: /^Fill down Type of Group from Grid museum/ }),
  ).toBeVisible();

  await row(1).getByRole("button", { name: "Open Grid family for editing" }).click();
  await expect(row(1).getByText("Editing the draft")).toBeVisible();
  const cell = row(1).locator('[data-slot="group_type"]');
  const search = cell.getByRole("combobox", { name: "Search terms for Type of Group" });
  await search.fill("Fam");
  await cell.getByRole("option", { name: "Family", exact: true }).click();
  await expect(cell.getByRole("button", { name: "Remove Family" })).toBeVisible();
  await expect(cell.getByRole("group", { name: "Nationality" })).toBeVisible();
  await expectNoAxeViolations(page);

  const api = await browser.newContext();
  await expect
    .poll(async () => {
      const diff = await api.request.post(`/api/records/${ids[1] ?? ""}/draft/diff`);
      return ((await diff.json()) as { changes: unknown[] }).changes.length;
    })
    .toBeGreaterThan(0);
  await api.close();
});

test("the Makers column lists the contributors of a production with their roles", async ({
  browser,
}) => {
  // Issue #236: the HumanMadeObject's `production` slot is a Grid column. Its cell is read-only
  // text, one line per contributor (parts first, then agents of the old shape); an opened row
  // edits it with the production widget. It does not fill down.
  const person = (name: string) => ({
    id: `https://artists.example.org/${name.toLowerCase().replaceAll(" ", "-")}`,
    type: "Person",
    _label: name,
  });
  const ids = [
    await publishedProduction(browser, "Grid production parts", {
      type: "Production",
      part: [
        {
          type: "Production",
          classified_as: [{ id: "http://vocab.getty.edu/aat/300025103", type: "Type" }],
          carried_out_by: [person("Grid Rembrandt")],
        },
        {
          type: "Production",
          classified_as: [{ id: "http://vocab.getty.edu/aat/300404286", type: "Type" }],
          influenced_by: [person("Grid Homer")],
        },
      ],
    }),
    await publishedProduction(browser, "Grid production old shape", {
      type: "Production",
      carried_out_by: [person("Grid Leonardo")],
    }),
  ];
  const page = await (await browser.newContext()).newPage();
  await login(page, `/grid?ids=${ids.join(",")}`);
  const row = (n: number) => page.locator(`tr[data-record="${ids[n] ?? ""}"]`);
  await expect(page.getByRole("columnheader", { name: "Makers" })).toBeVisible();
  const cell = row(0).locator('[data-column="production"]');
  // The role's label is the first Value Set term with its URI (vocab:occupation's "artist").
  await expect(cell.getByRole("listitem")).toHaveText([
    /^Grid Rembrandt \(artist\)$/i,
    "after Grid Homer (After)",
  ]);
  await expect(cell.getByRole("button", { name: /^Fill down/ })).toHaveCount(0);
  await expect(row(1).locator('[data-column="production"]')).toHaveText("Grid Leonardo");
  await expectNoAxeViolations(page);

  await row(0).getByRole("button", { name: "Open Grid production parts for editing" }).click();
  await expect(row(0).getByText("Editing the draft")).toBeVisible();
  const open = row(0).locator('[data-slot="production"]');
  await expect(open.getByTestId("contributor")).toHaveCount(2);
  await expectNoAxeViolations(page);
});
