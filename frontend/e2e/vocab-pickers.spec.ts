import { type Browser, expect, type Locator, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor } from "./editing.ts";

// Step 2.3: Value Set pickers and classification cards on a Person, against the real API and
// crdt-ws, with the seed Value Sets that e2e/globalSetup.ts imports (`vocab:gender` is a rule
// set whose pinned shortlist is female and male).

const AAT = "http://vocab.getty.edu/aat/";
const FEMALE = `${AAT}300189557`;

async function createPerson(browser: Browser, name: string): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: { type: "Person", template: { identified_by: [{ type: "Name", content: name }] } },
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
  const id = await createPerson(browser, `Ada ${String(Date.now())}`);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");
  const classification = form.locator('[data-section="classification"]');

  // Gender waits behind "Add details" in the Classification section.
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
  await page.context().close();
});
