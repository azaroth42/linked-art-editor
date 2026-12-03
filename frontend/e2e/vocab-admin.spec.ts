import { type APIRequestContext, expect, type Locator, type Page, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, openEditor } from "./editing.ts";

// Step 2.4: the Vocabulary Manager against the real API, as the e2e dev user (Editor and
// Vocabulary Admin, e2e/devUser.ts). It edits `vocab:type_of_work` (a rule set whose pinned
// shortlist starts Painting, Drawing; e2e/globalSetup.ts imports it) and puts it back afterwards,
// so the other specs see the seed registry.

// Both tests read and change the same Value Set.
test.describe.configure({ mode: "serial" });

const TYPE_OF_WORK = "vocab:type_of_work";
const ADMIN_PATH = `/admin/vocab?set=${encodeURIComponent(TYPE_OF_WORK)}`;
const VALUE_SET_API = `/api/vocab/${encodeURIComponent(TYPE_OF_WORK)}`;

interface Bundle {
  vocabularies: { id: string; enforcement: string; terms: { uri: string }[] }[];
}

interface ValueSet {
  label: Record<string, string>;
  scope_note: Record<string, string> | null;
  mode: string;
  enforcement: string;
  rule: unknown;
  terms: Record<string, unknown>[];
}

async function bundleEtag(request: APIRequestContext): Promise<string> {
  const response = await request.get("/api/vocab/bundle");
  expect(response.status()).toBe(200);
  return response.headers().etag ?? "";
}

/** Put the Value Set back as `stored` (definition and terms). */
async function restore(request: APIRequestContext, stored: ValueSet): Promise<void> {
  const { label, scope_note, mode, enforcement, rule } = stored;
  const terms = stored.terms.map((term) =>
    Object.fromEntries(Object.entries(term).filter(([key]) => key !== "default_label")),
  );
  const definition = await request.put(VALUE_SET_API, {
    data: { label, scope_note, mode, enforcement, rule, terms },
  });
  expect(definition.status()).toBe(200);
}

/** The Type of Work combobox's options with nothing typed: the pinned shortlist. */
async function shortlist(page: Page): Promise<Locator> {
  const card = page.getByTestId("profile-form").locator('[data-slot="type_of_work"]');
  const search = card.getByRole("combobox", { name: "Search terms for Type of Work" });
  await search.blur();
  await search.focus();
  const options = card.getByRole("listbox", { name: "Terms for Type of Work" });
  await expect(options.getByRole("option").first()).toBeVisible();
  return options.getByRole("option");
}

test("terms are reordered by keyboard, enforcement becomes strict, an open editor follows", async ({
  browser,
}) => {
  const id = await createRecord(browser, `Vocab admin ${String(Date.now())}`);
  const context = await browser.newContext();
  const stored = (await (await context.request.get(VALUE_SET_API)).json()) as ValueSet;
  try {
    // An editor is open on a draft before the change.
    const editor = await context.newPage();
    await openEditor(editor, id);
    const before = await shortlist(editor);
    await expect(before.nth(0)).toHaveText("Painting");
    await expect(before.nth(1)).toHaveText("Drawing");
    await editor.keyboard.press("Escape");
    const etag = await bundleEtag(context.request);

    // The Vocabulary Manager, in another tab.
    const admin = await context.newPage();
    await login(admin, ADMIN_PATH);
    await expect(
      admin.getByRole("heading", { level: 1, name: "Vocabulary Manager" }),
    ).toBeVisible();
    await expect(admin.getByRole("heading", { level: 2, name: "Type of Work" })).toBeVisible();
    const titles = admin.getByTestId("vocab-term-title");
    await expect(titles.nth(0)).toHaveText("Painting");
    await expect(titles.nth(1)).toHaveText("Drawing");
    await expectNoAxeViolations(admin);

    // Keyboard drag: focus Drawing's handle, Space picks it up, ArrowUp moves it, Space drops.
    const handle = admin.getByRole("button", { name: "Reorder Drawing" });
    await handle.focus();
    // Each step waits for @dnd-kit's announcement (its live region) before the next key.
    const announced = (text: RegExp) => expect(admin.getByRole("status")).toHaveText(text);
    await admin.keyboard.press("Space");
    await announced(/^Drawing moved to position 2 of \d+\.$/);
    // The sensor listens for arrows a moment after the pick-up; press again until it moved.
    await expect(async () => {
      await admin.keyboard.press("ArrowUp");
      await expect(admin.getByRole("status")).toHaveText(/^Drawing moved to position 1 of \d+\.$/, {
        timeout: 500,
      });
    }).toPass();
    await admin.keyboard.press("Space");
    await announced(/^Drawing dropped at position 1 of \d+\.$/);
    await expect(titles.nth(0)).toHaveText("Drawing");
    await expect(titles.nth(1)).toHaveText("Painting");
    const saveTerms = admin.getByRole("button", { name: "Save terms" });
    await saveTerms.focus();
    await admin.keyboard.press("Enter");
    await expect(admin.getByText("Terms saved.")).toBeVisible();

    // Enforcement: strict.
    const enforcement = admin.getByRole("combobox", { name: "Enforcement", exact: true });
    await enforcement.selectOption("strict");
    await admin.getByRole("button", { name: "Save definition" }).click();
    await expect(admin.getByText("Definition saved.")).toBeVisible();
    await expectNoAxeViolations(admin);

    // The registry version moved: the bundle has a new ETag and the change.
    const changed = await bundleEtag(context.request);
    expect(changed).not.toBe(etag);
    const bundle = (await (await context.request.get("/api/vocab/bundle")).json()) as Bundle;
    const typeOfWork = bundle.vocabularies.find((vocabulary) => vocabulary.id === TYPE_OF_WORK);
    expect(typeOfWork?.enforcement).toBe("strict");

    // Back in the editor, without a reload: the bundle refetches when the window regains focus.
    await editor.bringToFront();
    const refetched = editor.waitForResponse(
      (response) => response.url().endsWith("/api/vocab/bundle") && response.ok(),
    );
    await editor.evaluate(() => window.dispatchEvent(new Event("visibilitychange")));
    await refetched;
    const after = await shortlist(editor);
    await expect(after.nth(0)).toHaveText("Drawing");
    await expect(after.nth(1)).toHaveText("Painting");

    // A new draft opened now shows the same order.
    const second = await createRecord(browser, `Vocab admin new ${String(Date.now())}`);
    const fresh = await context.newPage();
    await openEditor(fresh, second);
    await expect((await shortlist(fresh)).nth(0)).toHaveText("Drawing");
  } finally {
    await restore(context.request, stored);
    await context.close();
  }
});

test("Move up and Move down reorder with a single pointer; deprecation shows usage", async ({
  page,
}) => {
  // Nothing is saved here.
  await login(page, ADMIN_PATH);
  const titles = page.getByTestId("vocab-term-title");
  await expect(titles.nth(0)).toHaveText("Painting");
  await page.getByRole("button", { name: "Move down: Painting" }).click();
  await expect(titles.nth(0)).toHaveText("Drawing");
  await expect(titles.nth(1)).toHaveText("Painting");
  await page.getByRole("button", { name: "Move up: Painting" }).click();
  await expect(titles.nth(0)).toHaveText("Painting");
  await expect(page.getByText("Unsaved changes.")).toBeHidden();

  const deprecated = page.getByRole("checkbox", { name: "Deprecated: Drawing" });
  await expect(deprecated).toHaveAccessibleDescription(/published records|Usage/);
  await deprecated.check();
  await expect(page.getByText("Unsaved changes.")).toBeVisible();
  await page.getByRole("button", { name: "Discard changes" }).click();
  await expect(deprecated).not.toBeChecked();

  // Replace Across Records (Step 2.8) stages a batch over the records that use the term; the e2e
  // stack has no QLever to find them, so staging is refused and says why.
  await page.getByRole("button", { name: "Replace Across Records: Drawing" }).click();
  const replace = page.getByRole("dialog", { name: "Replace Drawing across records" });
  await expect(replace.getByLabel("Replacement")).toHaveValue(/aat/);
  await expectNoAxeViolations(page);
  await replace.getByRole("button", { name: "Review" }).click();
  await expect(replace.getByText(/cannot be selected right now/)).toBeVisible();
  await replace.getByRole("button", { name: "Cancel" }).click();
  await expect(replace).toBeHidden();
});
