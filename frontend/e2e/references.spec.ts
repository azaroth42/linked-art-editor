import { expect, type Locator, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor } from "./editing.ts";
import { IMAGE_SERVICE, READER_BASE_URI } from "./readerRecords.ts";
import {
  COGNITION_ID,
  COGNITION_LCSH,
  CONCEPT_LEARNING_ID,
  ELSEWHERE_ID,
  GETTY_CONCEPT,
  LEARNING_ID,
  OUTSIDE_CONCEPT,
} from "./referenceRecords.ts";

test("every reference has a row with its own label and address, known here or not", async ({
  page,
}) => {
  await openEditor(page, CONCEPT_LEARNING_ID);
  const rows = page.getByRole("list", { name: "Broader Concepts values" }).getByRole("listitem");
  await expect(rows).toHaveCount(3);
  await expect(rows.nth(0)).toContainText("Learning, Psychology of");
  await expect(rows.nth(0).getByRole("link")).toHaveAttribute(
    "href",
    `${READER_BASE_URI}${LEARNING_ID}`,
  );
  await expect(rows.nth(1)).toContainText("Not known here");
  await expect(rows.nth(1).getByRole("link")).toHaveAttribute("href", OUTSIDE_CONCEPT);
  await expect(rows.nth(2)).toContainText("Cognition");
  await expect(rows.nth(2).getByRole("link")).toHaveAttribute(
    "href",
    `${READER_BASE_URI}${COGNITION_ID}`,
  );
  await expect(rows.nth(2)).not.toContainText("Not known here");
  await expectNoAxeViolations(page);
});

// The card of a reference (issue #348).

/** A one-pixel PNG, for the image service no test reaches. */
const PIXEL = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
  "base64",
);

/** The whole card is inside the window. */
async function expectOnScreen(page: Page, card: Locator): Promise<void> {
  await expect(async () => {
    const box = await card.boundingBox();
    const view = page.viewportSize();
    expect(box).not.toBeNull();
    expect(view).not.toBeNull();
    if (box !== null && view !== null) {
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.y).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(view.width);
      expect(box.y + box.height).toBeLessThanOrEqual(view.height);
    }
  }).toPass();
}

test("the card of a record here opens by keyboard and by mouse", async ({ page }) => {
  await page.route(`${IMAGE_SERVICE}/**`, (route) =>
    route.fulfill({ contentType: "image/png", body: PIXEL }),
  );
  await openEditor(page, CONCEPT_LEARNING_ID);
  const about = page.getByRole("button", { name: "About Cognition" });
  const card = page.getByRole("dialog", { name: "About Cognition" });

  await about.focus();
  await page.keyboard.press("Enter");
  await expect(card).toBeFocused();
  for (const text of [
    "Record here",
    "Learning, Psychology of",
    "faculty",
    "sh85027742",
    "Mental processes by which knowledge is acquired.",
  ]) {
    await expect(card).toContainText(text);
  }
  await expect(card.locator("img")).toBeVisible();
  const view = card.getByRole("link", { name: "View record Cognition (opens in a new tab)" });
  const edit = card.getByRole("link", { name: "Edit Cognition (opens in a new tab)" });
  await expect(view).toHaveAttribute("href", `/id/${COGNITION_ID}`);
  await expect(edit).toHaveAttribute("href", `/edit/${COGNITION_ID}`);
  await expect(card.getByRole("link", { name: /^LCSH sh85027742/ })).toHaveAttribute(
    "href",
    COGNITION_LCSH,
  );
  // No link to the Wikidata.
  await expect(card.getByRole("link")).toHaveCount(3);
  await expectOnScreen(page, card);
  await expectNoAxeViolations(page);
  // By Tab: the authority's record, then reading, then editing.
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await expect(view).toBeFocused();
  const reading = page.waitForEvent("popup");
  await page.keyboard.press("Enter");
  const reader = await reading;
  await expect(reader).toHaveURL(new RegExp(`/id/${COGNITION_ID}$`));
  await expect(reader.getByRole("heading", { level: 1 })).toContainText("Cognition");
  await reader.close();
  await view.focus();
  await page.keyboard.press("Tab");
  await expect(edit).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(card).toBeHidden();
  await expect(about).toBeFocused();

  // On a narrow window, by mouse; a click elsewhere closes it.
  await page.setViewportSize({ width: 360, height: 640 });
  await about.click();
  await expect(card).toContainText("Record here");
  await expectOnScreen(page, card);
  await expectNoAxeViolations(page);
  await page.getByRole("heading", { level: 1 }).click();
  await expect(card).toBeHidden();
});

test("the card of a Getty term says so and links to the Getty", async ({ page }) => {
  await openEditor(page, ELSEWHERE_ID);
  const about = page.getByRole("button", { name: "About bone (material)" });
  const card = page.getByRole("dialog", { name: "About bone (material)" });
  await about.focus();
  await page.keyboard.press("Space");
  await expect(card).toContainText("Getty AAT");
  await expect(card).toContainText("bone and horn");
  const link = card.getByRole("link");
  await expect(link).toContainText("AAT 300011798");
  await expect(link).toHaveAttribute("href", GETTY_CONCEPT);
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(link).toHaveAttribute("rel", "noopener noreferrer");
  await expectNoAxeViolations(page);
  await page.keyboard.press("Escape");
  await expect(about).toBeFocused();
  await about.click();
  await expect(card).toBeVisible();
  await about.click();
  await expect(card).toBeHidden();
});

test("the card of an address nothing here knows says so, one card at a time", async ({ page }) => {
  await openEditor(page, CONCEPT_LEARNING_ID);
  const about = page.getByRole("button", { name: `About ${OUTSIDE_CONCEPT}` });
  const card = page.getByRole("dialog", { name: `About ${OUTSIDE_CONCEPT}` });
  await about.focus();
  await page.keyboard.press("Enter");
  await expect(card).toContainText("Not known here");
  await expect(card.getByRole("link")).toHaveAttribute("href", OUTSIDE_CONCEPT);
  await expectNoAxeViolations(page);
  await page.keyboard.press("Escape");
  await about.click();
  await expect(card).toBeVisible();
  // Tab leaves the card (after its only link), which closes it.
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await expect(card).toBeHidden();
  await about.click();
  await page.getByRole("button", { name: "About Learning, Psychology of" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(1);
  await expect(card).toBeHidden();
});
