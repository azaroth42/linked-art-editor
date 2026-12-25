import { type Browser, expect, type Locator, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor, openTool } from "./editing.ts";
import { READER_BASE_URI } from "./readerRecords.ts";
import { PREFERRED_TERMS_ID } from "./referenceRecords.ts";

// Step 2.3: Value Set pickers and classification cards on a Person, against the real API and
// crdt-ws, with the seed Value Sets that e2e/globalSetup.ts imports (`vocab:gender` is a rule
// set whose pinned shortlist is female and male).

const AAT = "http://vocab.getty.edu/aat/";
const FEMALE = `${AAT}300189557`;
const CITY = `${AAT}300008389`;

/** Create a record of `type` (default `Person`) named `name` through the API; return its id. */
async function createNamed(browser: Browser, name: string, type = "Person"): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: { type, template: { identified_by: [{ type: "Name", content: name }] } },
  });
  expect(response.status()).toBe(201);
  const created = (await response.json()) as { id: string };
  await context.close();
  return created.id;
}

/** Press Tab until `target` has the focus (keyboard only). */
async function tabTo(page: Page, target: Locator, limit = 150): Promise<void> {
  for (let presses = 0; presses < limit; presses += 1) {
    if (await target.evaluate((element) => element === document.activeElement)) {
      return;
    }
    await page.keyboard.press("Tab");
  }
  await expect(target).toBeFocused();
}

type Json = Record<string, unknown> & { classified_as?: Json[] };

test("a gender is added by keyboard; an unbound classification goes to Other", async ({
  browser,
}) => {
  const id = await createNamed(browser, `Ada ${String(Date.now())}`);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");
  const classification = form.locator('[data-section="classification"]');

  // Gender waits behind "Add details" in the Classifications section.
  const details = classification.getByRole("button", { name: "Add details" });
  await tabTo(page, details);
  await page.keyboard.press("Enter");
  const gender = form.getByRole("group", { name: "Gender" });
  const search = gender.getByRole("combobox", { name: "Search terms for Gender" });
  await tabTo(page, search);
  // On focus the pinned shortlist opens; arrow to "female" and add it with Enter.
  const options = gender.getByRole("listbox", { name: "Terms for Gender" });
  await expect(options.getByRole("option", { name: "female" })).toBeVisible();
  await page.keyboard.press("ArrowDown");
  const first = options.getByRole("option").first();
  await expect(first).toHaveText("female");
  await expect(first).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Enter");
  await expect(gender.getByRole("button", { name: "Remove female" })).toBeVisible();
  await page.keyboard.press("Escape");

  // The raw JSON-LD inspector shows it; add an unbound classification there.
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  const raw = page.getByTestId("raw-jsonld");
  await expect(raw).toContainText(FEMALE);
  const before = JSON.parse((await raw.textContent()) ?? "") as Json;
  expect(before.classified_as).toEqual([{ id: FEMALE, type: "Type" }]);
  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Edit JSON-LD" }).click();
  const unbound = `https://example.org/concept/${String(Date.now())}`;
  const after = structuredClone(before);
  after.classified_as = [
    ...(before.classified_as ?? []),
    { id: unbound, type: "Type", _label: "Unbound concept" },
  ];
  await page.getByLabel("Edit the JSON-LD of the draft").fill(JSON.stringify(after, null, 2));
  await page.getByRole("button", { name: "Apply changes" }).click();

  const other = form.getByRole("group", { name: "Other classifications" });
  await expect(other.getByRole("button", { name: "Remove Unbound concept" })).toBeVisible();
  // Gender keeps its value; the unbound URI is kept in the draft.
  await expect(gender.getByRole("button", { name: "Remove female" })).toBeVisible();
  await expect(raw).toContainText(unbound);
  await expectNoAxeViolations(page);

  // A chip is removed with Delete when focused.
  const chip = other.getByRole("button", { name: "Remove Unbound concept" });
  await tabTo(page, chip);
  await page.keyboard.press("Delete");
  await expect(other).toBeHidden();
  await expect(raw).not.toContainText(unbound);

  // Closed again, the button says that a field behind it holds a value (issue #373).
  await classification.getByRole("button", { name: "Hide details" }).click();
  await expect(details).toHaveAccessibleName("Add details (1 with a value)");
  await page.context().close();
});

test("a place type is picked from vocab:place_types; any other value stays on its card", async ({
  browser,
}) => {
  // Issue #213: Place `classified_as` has a single binding, so every value there is on the
  // Type of Place card (ADR-0048) and none goes to Other classifications.
  const id = await createNamed(browser, `Delft ${String(Date.now())}`, "Place");
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");
  // In the Classifications section, not behind "Add details" (ADR-0076).
  const card = form
    .locator('[data-section="classification"]')
    .getByRole("group", { name: "Type of Place" });
  const search = card.getByRole("combobox", { name: "Search terms for Type of Place" });
  await tabTo(page, search);
  await page.keyboard.type("Cit");
  const options = card.getByRole("listbox", { name: "Terms for Type of Place" });
  await expect(options.getByRole("option", { name: "City", exact: true })).toBeVisible();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(card.getByRole("button", { name: "Remove City" })).toBeVisible();
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  const raw = page.getByTestId("raw-jsonld");
  await expect(raw).toContainText(CITY);
  const before = JSON.parse((await raw.textContent()) ?? "") as Json;
  expect(before.classified_as).toEqual([{ id: CITY, type: "Type" }]);
  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Edit JSON-LD" }).click();
  const outside = `https://example.org/concept/place-type-${String(Date.now())}`;
  const after = structuredClone(before);
  after.classified_as = [
    ...(before.classified_as ?? []),
    { id: outside, type: "Type", _label: "Capital" },
  ];
  await page.getByLabel("Edit the JSON-LD of the draft").fill(JSON.stringify(after, null, 2));
  await page.getByRole("button", { name: "Apply changes" }).click();
  await expect(card.getByRole("button", { name: "Remove Capital" })).toBeVisible();
  await expect(form.getByRole("group", { name: "Other classifications" })).toHaveCount(0);
  await expectNoAxeViolations(page);
  await page.context().close();
});

test("a type a name has as a local record of it cannot be added, and is reported if it is there", async ({
  browser,
}) => {
  // Issue #359: the local "preferred terms" and aat:300404670 are one classification.
  const local = { id: `${READER_BASE_URI}${PREFERRED_TERMS_ID}`, type: "Type" };
  const context = await browser.newContext();
  const create = async (types: object[]): Promise<string> => {
    const name = { type: "Name", content: "Jar with one type", classified_as: types };
    const response = await context.request.post("/api/records", {
      data: { type: "HumanMadeObject", template: { identified_by: [name] } },
    });
    expect(response.status()).toBe(201);
    return ((await response.json()) as { id: string }).id;
  };
  const page = await context.newPage();
  await openEditor(page, await create([local]));
  const form = page.getByTestId("profile-form");
  const primary = form.getByRole("option", {
    name: "Primary Name (already added as preferred terms)",
  });
  await expect(primary).toBeDisabled();
  await expect(form.getByRole("option", { name: "Alternate Title" })).toBeEnabled();
  await expectNoAxeViolations(page);

  // A record that has both opens with both; the check names the second, which can be removed.
  await openEditor(page, await create([{ id: `${AAT}300404670`, type: "Type" }, local]));
  const remove = form.getByRole("button", { name: "Remove preferred terms" });
  await expect(remove).toBeVisible();
  await openTool(page, "Checks and diagram");
  const drawer = page.getByRole("complementary", { name: "Checks" });
  await drawer.getByRole("button", { name: "Validate" }).click();
  const finding = drawer.getByRole("listitem").filter({ hasText: "both are the same concept" });
  await expect(finding).toHaveCount(1);
  await expect(finding.getByRole("button", { name: "Go to Title" })).toBeVisible();
  await remove.click();
  await expect(remove).toBeHidden();
  await context.close();
});
