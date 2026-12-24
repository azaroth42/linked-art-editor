import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor } from "./editing.ts";
import { READER_BASE_URI } from "./readerRecords.ts";
import {
  COGNITION_ID,
  CONCEPT_LEARNING_ID,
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
