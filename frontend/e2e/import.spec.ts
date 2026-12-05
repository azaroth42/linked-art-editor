import { type Browser, expect, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";
import { createRecord } from "./editing.ts";

// Step 2.15: the Batch Staging Wizard on the real `lae api` and `crdt-ws`. A 20-row CSV is
// uploaded, three of its columns are mapped, the one row that duplicates a published record is
// linked to it, the rest is committed and one created record is opened in the editor.
//
// The e2e stack has no QLever (CI never starts one), so the revert's referrer check cannot look:
// the real revert of created records answers 503 LAE-REC-008 and leaves every record as it is
// (contract 2.15 §3.8 item 44: an unavailable check never marks creations as "left"). The test
// checks that answer and that the record still resolves; the tombstones and the 410 after a
// revert with the check available are the backend's tests 36 and 45.

/** Publish a new object titled `title` (its draft validated first, its warnings accepted). */
async function published(browser: Browser, title: string): Promise<string> {
  const id = await createRecord(browser, title);
  const context = await browser.newContext();
  const validated = await context.request.post(`/api/records/${id}/draft/validate`);
  expect(validated.status()).toBe(200);
  const { items, draft_states } = (await validated.json()) as {
    items: { code: string; path: string; severity: string }[];
    draft_states: unknown[];
  };
  const response = await context.request.post(`/api/records/${id}/publish`, {
    data: {
      summary: "First version",
      accepted_warnings: items
        .filter((item) => item.severity === "warning")
        .map(({ code, path }) => ({ code, path })),
      draft_states,
    },
  });
  expect(response.status()).toBe(200);
  await context.close();
  return id;
}

function csv(tag: string, duplicate: string): string {
  const rows = ["Title,Date,Description,Ignored"];
  for (let n = 1; n <= 20; n += 1) {
    const title = n === 7 ? duplicate : `Imported object ${String(n)} ${tag}`;
    rows.push(`"${title}",19${String(10 + n)},"Description ${String(n)}",x`);
  }
  return `${rows.join("\n")}\n`;
}

test("imports a CSV through the wizard and reverts it", async ({ page, browser }) => {
  test.setTimeout(120_000);
  const tag = Date.now().toString(36);
  const duplicate = `Import duplicate ${tag}`;
  const existing = await published(browser, duplicate);

  await login(page, "/import");
  await expect(page.getByRole("heading", { level: 1, name: "Import records" })).toBeVisible();
  await page.getByLabel(/^File/).setInputFiles({
    name: "objects.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(csv(tag, duplicate), "utf-8"),
  });
  await expect(page.getByRole("radio", { name: "CSV" })).toBeChecked();
  await page.getByRole("button", { name: "Read the columns" }).click();
  await page.getByLabel("Record class").selectOption("HumanMadeObject");
  await page.getByRole("combobox", { name: "Column Title" }).selectOption("title");
  await page.getByRole("combobox", { name: "Column Date" }).selectOption("production_date");
  await page.getByRole("combobox", { name: "Column Description" }).selectOption("description");
  await expect(
    page.getByRole("combobox", { name: "Column Ignored" }).getByRole("option", {
      name: "Changes of Ownership (cannot be imported)",
    }),
  ).toBeDisabled();
  await expectNoAxeViolations(page);
  await page.getByRole("button", { name: "Stage the import" }).click();

  await expect(page).toHaveURL(/\/import\?batch=/);
  const batchId = new URL(page.url()).searchParams.get("batch") ?? "";
  const summary = page.getByTestId("import-summary");
  await expect(summary).toContainText("20 items");
  await expect(summary).toContainText("1 item has a probable duplicate.");
  await expectNoAxeViolations(page);

  // The duplicate (row 7) is linked to the published record.
  const decision = page.getByRole("combobox", { name: "Decision for item 7" });
  await expect(decision).toHaveValue("skip");
  const decided = page.waitForResponse(
    (response) =>
      response.url().endsWith(`/api/batches/${batchId}/decisions`) &&
      response.request().method() === "PUT",
  );
  await decision.selectOption("link");
  expect((await decided).status()).toBe(200);
  await expect(page.getByRole("combobox", { name: "Existing record for item 7" })).toHaveValue(
    new RegExp(`${existing}$`),
  );

  await page.getByRole("checkbox", { name: "Publish records that have warnings" }).check();
  await page.getByRole("button", { name: "Commit" }).click();
  await expect(page.getByTestId("import-written")).toHaveText("19 records were written.");
  await expect(page.getByTestId("import-not-written")).toHaveText("1 item was not written.");
  await expect(page.getByTestId("import-batch-id")).toContainText(batchId);
  await expectNoAxeViolations(page);

  // One created record, in the editor.
  await page.getByRole("link", { name: "Open the first record written" }).click();
  await expect(page).toHaveURL(/\/edit\//);
  const created = new URL(page.url()).pathname.split("/").pop() ?? "";
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);

  // Revert: without QLever the referrer check is unavailable; nothing is reverted.
  await page.goto(`/import?batch=${batchId}`);
  await expect(page.getByTestId("import-written")).toHaveText("19 records were written.");
  const reverting = page.waitForResponse(
    (response) =>
      response.url().endsWith(`/api/batches/${batchId}/revert`) &&
      response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Revert" }).click();
  const answer = await reverting;
  expect(answer.status()).toBe(503);
  expect(((await answer.json()) as { code: string }).code).toBe("LAE-REC-008");
  await expect(page.getByRole("alert")).toContainText("checked");
  await expect(page.getByRole("button", { name: "Revert" })).toBeEnabled();
  await expectNoAxeViolations(page);
  const record = await page.request.get(`/id/${created}`, {
    headers: { Accept: "application/ld+json" },
  });
  expect(record.status()).toBe(200);
});
