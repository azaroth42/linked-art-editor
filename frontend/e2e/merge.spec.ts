import { type Browser, expect, type Page, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, openEditor } from "./editing.ts";

// Step 2.6: the merge workbench and the Undo merge button. The e2e stack has no QLever (CI never
// starts one), so the merge's referrer check cannot look: the real plan is blocked with
// LAE-REC-008, which the first test shows. The plan that can be executed, the merge and the
// unmerge are then given by the test (`page.route`); the backend's own tests cover what they do.

/**
 * Publish a new record's first version through the API, accepting its one warning. Publish
 * needs the state of the draft that was checked, so the draft is validated first (issue #214).
 */
async function published(browser: Browser, title: string): Promise<string> {
  const id = await createRecord(browser, title);
  const context = await browser.newContext();
  const validated = await context.request.post(`/api/records/${id}/draft/validate`);
  expect(validated.status()).toBe(200);
  const { draft_states } = (await validated.json()) as { draft_states: unknown[] };
  const response = await context.request.post(`/api/records/${id}/publish`, {
    data: {
      summary: "First version",
      accepted_warnings: [{ code: "LAE-SHACL-002", path: "/identified_by" }],
      draft_states,
    },
  });
  expect(response.status()).toBe(200);
  await context.close();
  return id;
}

function plan(source: string, target: string) {
  return {
    source_id: source,
    source_uri: `http://localhost:8000/id/${source}`,
    source_version: 1,
    target_id: target,
    target_uri: `http://localhost:8000/id/${target}`,
    target_version: 1,
    type: "HumanMadeObject",
    field_plan: { identified_by: "both" },
    merged: { id: `http://localhost:8000/id/${target}` },
    diagnostics: [],
    referrers: 1,
    referrer_sample: [],
    self_references: [],
    value_set_warnings: [],
    blocking: [],
  };
}

async function openWorkbench(page: Page, source: string, target: string): Promise<void> {
  await login(page, `/merge/${source}/${target}`);
  await expect(page.getByRole("heading", { level: 1, name: "Merge records" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Source record" })).toContainText("Merge source");
  await expect(page.getByRole("region", { name: "Target record" })).toContainText("Merge target");
}

test("the workbench previews, and keeps Merge disabled while the plan is blocked", async ({
  browser,
}) => {
  const source = await published(browser, "Merge source");
  const target = await published(browser, "Merge target");
  const page = await (await browser.newContext()).newPage();
  await openWorkbench(page, source, target);
  await expect(page).toHaveTitle("Merge records – Laertes");
  const names = page.getByRole("group", { name: "Values of identified_by to keep" });
  await expect(names.getByRole("radio", { name: "Both" })).toBeChecked();
  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Preview merged record" }).click();
  await expect(page.getByTestId("merge-blocking")).toContainText(
    "It cannot be checked right now what refers to this record (qlever_not_configured)",
  );
  await expect(page.getByRole("button", { name: "Merge", exact: true })).toBeDisabled();
  await expectNoAxeViolations(page);
});

test("a merge is confirmed, sent with the previewed versions, and can be undone", async ({
  browser,
}) => {
  const source = await published(browser, "Merge source");
  const target = await published(browser, "Merge target");
  const page = await (await browser.newContext()).newPage();
  const batch = "0190a3b2-7c4d-7e8f-9a0b-00000000ba7c";
  const sent: unknown[] = [];
  await page.route(`**/api/records/${source}/merge-into/${target}*`, async (route) => {
    const request = route.request();
    sent.push(request.postDataJSON());
    if (new URL(request.url()).searchParams.get("plan") === "true") {
      await route.fulfill({ json: plan(source, target) });
    } else {
      await route.fulfill({
        json: {
          merge_batch_id: batch,
          source_version: 2,
          target_version: 2,
          referrers: [],
          kept_drafts: [],
          discarded_drafts: [],
        },
      });
    }
  });
  await openWorkbench(page, source, target);
  await page.getByRole("button", { name: "Preview merged record" }).click();
  await expect(page.getByText("Nothing prevents this merge.")).toBeVisible();
  await page.getByRole("button", { name: "Merge", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Merge these records?" });
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await expectNoAxeViolations(page);
  await dialog.getByRole("button", { name: "Merge", exact: true }).click();
  await expect(page.getByTestId("merge-done")).toBeVisible();
  expect(sent.at(-1)).toEqual({
    field_plan: { identified_by: "both" },
    source_version: 1,
    target_version: 1,
  });
  await expectNoAxeViolations(page);

  // The target's editor offers Undo merge while the batch is not undone.
  await page.route(`**/api/merge-batches?record_id=${target}`, (route) =>
    route.fulfill({
      json: [
        {
          id: batch,
          source_record_id: source,
          source_uri: `http://localhost:8000/id/${source}`,
          target_record_id: target,
          target_uri: `http://localhost:8000/id/${target}`,
          executed_by: source,
          executed_at: "2026-11-30T10:00:00Z",
          reverted_at: null,
          reverted_by: null,
          referrers: 0,
        },
      ],
    }),
  );
  await page.route(`**/api/merge-batches/${batch}/unmerge*`, (route) =>
    route.fulfill({
      status: 409,
      json: {
        code: "LAE-MERGE-014",
        path: `/api/merge-batches/${batch}/unmerge`,
        params: { since_version: 2, version: 3 },
      },
    }),
  );
  await openEditor(page, target);
  await page.getByRole("button", { name: "Undo merge" }).click();
  const undo = page.getByRole("dialog", { name: "Undo the merge into this record?" });
  await expect(undo).toContainText("edited after the merge");
  await expect(undo.getByRole("checkbox", { name: /Also undo the changes/ })).toBeVisible();
  await expectNoAxeViolations(page);
});
