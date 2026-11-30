import { expect, type Locator, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, openEditor, publishDraft } from "./editing.ts";

// Issue #175 (ADR-0043): every property of the model has a slot; the new ones wait behind
// "Add details". On a HumanMadeObject, a web page (`subject_of`) and an image (`representation`)
// are added with the keyboard only, the draft is published, and the public JSON-LD has both.

const PAGE_URL = "https://collections.example.org/objects/175";
const IMAGE_URL = "https://media.example.org/objects/175.jpg";

/** Press Tab until `target` has the focus (keyboard only). */
async function tabTo(page: Page, target: Locator, limit = 200): Promise<void> {
  for (let presses = 0; presses < limit; presses += 1) {
    if (await target.evaluate((element) => element === document.activeElement)) {
      return;
    }
    await page.keyboard.press("Tab");
  }
  await expect(target).toBeFocused();
}

interface DigitalObject {
  access_point?: { id: string; type: string }[];
  format?: string;
  identified_by?: { type: string; content: string }[];
}

test("a web page and an image are added by keyboard and published", async ({ browser }) => {
  const id = await createRecord(browser, `Slots ${String(Date.now())}`);
  const context = await browser.newContext();
  const page = await context.newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");
  const digital = form.locator('[data-section="digital"]');
  await expect(digital.getByRole("heading", { name: "Images and Web Pages" })).toBeVisible();

  // The whole section waits behind "Add details".
  const details = digital.getByRole("button", { name: "Add details" });
  await tabTo(page, details);
  await page.keyboard.press("Enter");
  await expect(digital.getByRole("button", { name: "Hide details" })).toHaveAttribute(
    "aria-expanded",
    "true",
  );

  // A web page: "Add" moves the focus to its web address.
  const addPage = digital.getByRole("button", { name: "Add to Web Pages and Documents" });
  await tabTo(page, addPage);
  await page.keyboard.press("Enter");
  const pageName = "Web Pages and Documents 1";
  await expect(digital.getByLabel(`Web address of ${pageName}`)).toBeFocused();
  await page.keyboard.type(PAGE_URL);
  await page.keyboard.press("Tab");
  await expect(digital.getByLabel(`Title of ${pageName}`)).toBeFocused();
  await page.keyboard.type("Collection page");
  await page.keyboard.press("Tab");
  await expect(digital.getByLabel(`Media type of ${pageName}`)).toBeFocused();
  await page.keyboard.type("text/html");

  // An image.
  const addImage = digital.getByRole("button", { name: "Add to Images" });
  await tabTo(page, addImage);
  await page.keyboard.press("Enter");
  await expect(digital.getByLabel("Web address of Images 1")).toBeFocused();
  await page.keyboard.type(IMAGE_URL);
  await page.keyboard.press("Enter");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await expect(digital.getByLabel("Media type of Images 1")).toBeFocused();
  await page.keyboard.type("image/jpeg");
  await page.keyboard.press("Tab");

  // Both are in the draft.
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  const raw = page.getByTestId("raw-jsonld");
  await expect(raw).toContainText(PAGE_URL);
  await expect(raw).toContainText(IMAGE_URL);
  await expect(raw).toContainText("image/jpeg");
  await expectNoAxeViolations(page);

  await publishDraft(page, "Add a web page and an image", 1);
  await expectNoAxeViolations(page);

  const published = await context.request.get(`/id/${id}`, {
    headers: { Accept: "application/ld+json" },
  });
  expect(published.status()).toBe(200);
  const record = (await published.json()) as {
    subject_of?: { type: string; digitally_carried_by?: DigitalObject[] }[];
    representation?: { type: string; digitally_shown_by?: DigitalObject[] }[];
  };
  const webPage = record.subject_of?.[0];
  expect(webPage?.type).toBe("LinguisticObject");
  expect(webPage?.digitally_carried_by?.[0]?.access_point).toEqual([
    { id: PAGE_URL, type: "DigitalObject" },
  ]);
  expect(webPage?.digitally_carried_by?.[0]?.format).toBe("text/html");
  expect(webPage?.digitally_carried_by?.[0]?.identified_by?.[0]?.content).toBe("Collection page");
  const image = record.representation?.[0];
  expect(image?.type).toBe("VisualItem");
  expect(image?.digitally_shown_by?.[0]?.access_point).toEqual([
    { id: IMAGE_URL, type: "DigitalObject" },
  ]);
  expect(image?.digitally_shown_by?.[0]?.format).toBe("image/jpeg");
  await context.close();
});

test("every section behind Add details passes axe, with an event entry open", async ({
  browser,
}) => {
  const id = await createRecord(browser, `All slots ${String(Date.now())}`);
  const context = await browser.newContext();
  const page = await context.newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");
  const details = form.getByRole("button", { name: "Add details" });
  while ((await details.count()) > 0) {
    await details.first().click();
  }
  const ownership = form.locator('[data-section="ownership"]');
  await ownership.getByRole("button", { name: "Add to Changes of Ownership" }).click();
  await expect(
    ownership.getByRole("group", { name: "Ownership to (Changes of Ownership 1)" }),
  ).toBeVisible();
  await expect(form.getByRole("group", { name: "Destruction", exact: true })).toBeVisible();
  await expectNoAxeViolations(page);
  await context.close();
});
