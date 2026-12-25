import { type Browser, expect, type Page } from "@playwright/test";

import { login } from "./auth.ts";

/**
 * Create a `HumanMadeObject` titled `title` through the API and return its id. The root
 * `_label` is derived from the name (Step 1.19a).
 */
export async function createRecord(browser: Browser, title: string): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: {
      type: "HumanMadeObject",
      template: { identified_by: [{ type: "Name", content: title }] },
    },
  });
  expect(response.status()).toBe(201);
  const created = (await response.json()) as { id: string };
  await context.close();
  return created.id;
}

/** Sign in, open the record's editor and wait until its draft is live. */
export async function openEditor(page: Page, id: string): Promise<void> {
  await login(page, `/edit/${id}`);
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
}

/** The tools above the form start closed (issue #392): the names of their buttons on the bar. */
export type RecordToolName =
  "Checks and diagram" | "Add from a web address" | "References and comments";

/** Open one of the record's tools from the bar above the form, if it is not open already. */
export async function openTool(page: Page, name: RecordToolName): Promise<void> {
  const button = page.getByRole("group", { name: "Tools" }).getByRole("button", { name });
  if ((await button.getAttribute("aria-expanded")) !== "true") {
    await button.click();
  }
  await expect(button).toHaveAttribute("aria-expanded", "true");
}

interface DiffChange {
  kind: string;
  property: string;
  parent: unknown[];
  value?: { content?: unknown };
}

/**
 * Wait until crdt-ws has saved the names a **never-published** record's editor shows: the root
 * `identified_by` contents of the server's draft equal `names`. Typing only puts an edit into
 * the browser's document; y-websocket sends it without any acknowledgement, so a check or a
 * publish that follows at once can read the server's draft before the last keystrokes
 * (issue #243). This reads the server's draft as validate and publish do, through
 * `POST /api/records/{id}/draft/diff`: a never-published record is diffed against the bare
 * record, so each of its names is an `add_node` of `identified_by` carrying the node.
 */
export async function expectSavedNames(page: Page, id: string, names: string[]): Promise<void> {
  await expect
    .poll(
      async () => {
        const response = await page.request.post(`/api/records/${id}/draft/diff`);
        expect(response.status()).toBe(200);
        const { changes } = (await response.json()) as { changes: DiffChange[] };
        return changes
          .filter(
            (change) =>
              change.kind === "add_node" &&
              change.property === "identified_by" &&
              change.parent.length === 0,
          )
          .map((change) => change.value?.content);
      },
      { message: `the server's draft of ${id} has the names the editor shows` },
    )
    .toEqual(names);
}

/**
 * Publish the open editor's draft through the Publish dialog, accepting every warning, and wait
 * until the editor is live again on the next draft. The public page the editor opens in a new tab
 * is closed.
 */
export async function publishDraft(page: Page, summary: string, version: number): Promise<void> {
  await page.getByRole("button", { name: "Publish…" }).click();
  const dialog = page.getByRole("dialog", { name: "Publish this record" });
  const summaryField = dialog.getByLabel("Summary of changes (optional)");
  await expect(summaryField).toBeVisible();
  for (const warning of await dialog.getByRole("checkbox").all()) {
    await warning.check();
  }
  await summaryField.fill(summary);
  const reader = page.context().waitForEvent("page");
  await dialog.getByRole("button", { name: "Publish", exact: true }).click();
  await (await reader).close();
  await expect(page.getByTestId("announcer")).toHaveText(`Published version ${String(version)}.`);
  await expect(dialog).toBeHidden();
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
}
