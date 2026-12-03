import { type Browser, expect, type Page, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";
import { openEditor, publishDraft } from "./editing.ts";

// Step 2.10: "Create similar" in the record header, and the starter templates of the "New
// record" dialog, with the composite "Object and its visual content", whose two records are
// published together.

const AAT = "http://vocab.getty.edu/aat/";
const PRIMARY_NAME = { id: `${AAT}300404670`, type: "Type", _label: "Primary Name" };
const ACCESSION = { id: `${AAT}300312355`, type: "Type", _label: "Accession Number" };
const LOCAL_NUMBER = { id: `${AAT}300404621`, type: "Type", _label: "Local Number" };

interface Node {
  id?: string;
  type: string;
  content?: string;
  classified_as?: { id: string }[];
}
interface Draft {
  id: string;
  identified_by?: Node[];
  shows?: { id: string }[];
}

/** The record in the raw JSON-LD inspector (the editor's live draft). */
async function draft(page: Page): Promise<Draft> {
  return JSON.parse((await page.getByTestId("raw-jsonld").textContent()) ?? "{}") as Draft;
}

/** A published object with a title, an accession number and a local number; its id. */
async function publishedObject(browser: Browser, title: string): Promise<string> {
  const context = await browser.newContext();
  const created = await context.request.post("/api/records", {
    data: {
      type: "HumanMadeObject",
      template: {
        identified_by: [
          { type: "Name", content: title, classified_as: [PRIMARY_NAME] },
          { type: "Identifier", content: "1961.18.34", classified_as: [ACCESSION] },
          { type: "Identifier", content: "A-7", classified_as: [LOCAL_NUMBER] },
        ],
      },
    },
  });
  expect(created.status()).toBe(201);
  const { id } = (await created.json()) as { id: string };
  const validated = await context.request.post(`/api/records/${id}/draft/validate`);
  expect(validated.status()).toBe(200);
  const { draft_states } = (await validated.json()) as { draft_states: unknown[] };
  const published = await context.request.post(`/api/records/${id}/publish`, {
    data: { summary: "First version", accepted_warnings: [], draft_states },
  });
  expect(published.status()).toBe(200);
  await context.close();
  return id;
}

/** The record id at the end of a record URI. */
function idOf(uri: string): string {
  return uri.slice(uri.lastIndexOf("/") + 1);
}

test("Create similar opens a copy without the accession number", async ({ browser }) => {
  const title = `Create similar ${String(Date.now())}`;
  const source = await publishedObject(browser, title);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, source);
  const button = page.getByRole("button", { name: "Create similar" });
  await expect(button).toBeVisible();
  await expectNoAxeViolations(page);

  await button.focus();
  await page.keyboard.press("Enter");
  await page.waitForURL(
    (url) => url.pathname.startsWith("/edit/") && !url.pathname.endsWith(source),
  );
  const clone = idOf(new URL(page.url()).pathname);
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  // A never-published record: no "Create similar" of its own until it is published.
  await expect(page.getByRole("button", { name: "Create similar" })).toHaveCount(0);
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const record = await draft(page);
    expect(idOf(record.id)).toBe(clone);
    const nodes = record.identified_by ?? [];
    expect(nodes.map((node) => node.content)).toEqual([title, "A-7"]);
    for (const node of nodes) {
      expect(node.id?.startsWith(`${record.id}/node/`)).toBe(true);
    }
  }).toPass({ timeout: 10_000 });
  await page.context().close();
});

test("a composite template creates and publishes an object with its visual item", async ({
  page,
}) => {
  const title = `Harbour ${String(Date.now())}`;
  await login(page, "/search");
  await expect(page.getByRole("heading", { level: 1, name: "Search" })).toBeVisible();
  await page.keyboard.press("Control+k");
  const dialog = page.getByRole("dialog", { name: "Go to" });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Enter"); // "New record" is first
  const newRecord = page.getByRole("dialog", { name: "New record" });
  await expect(newRecord.getByRole("group", { name: "Templates" })).toBeVisible();
  await expect(newRecord.getByRole("option", { name: /^Painting/ })).toBeVisible();
  await expectNoAxeViolations(page);

  await page.keyboard.type("visual content");
  await page.keyboard.press("Enter");
  const titled = page.getByRole("dialog", { name: "New record: Object and its visual content" });
  const titleField = titled.getByRole("textbox", { name: "Title of the new records" });
  await expect(titleField).toBeFocused();
  await expectNoAxeViolations(page);
  await page.keyboard.type(title);
  await page.keyboard.press("Enter");

  await page.waitForURL(/\/edit\//);
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  const form = page.getByTestId("profile-form");
  await form.getByRole("textbox", { name: "Identifiers 1" }).fill("2026.1.1");
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  let visual = "";
  await expect(async () => {
    const record = await draft(page);
    const name = record.identified_by?.find((node) => node.type === "Name");
    expect(name?.content).toBe(title);
    const identifier = record.identified_by?.find((node) => node.type === "Identifier");
    expect(identifier?.content).toBe("2026.1.1");
    visual = idOf(record.shows?.[0]?.id ?? "");
    expect(visual).not.toBe("");
  }).toPass({ timeout: 10_000 });
  // The server's draft has the identifier before the publish reads it.
  const opened = idOf(new URL(page.url()).pathname);
  await expect
    .poll(async () => {
      const response = await page.request.post(`/api/records/${opened}/draft/validate`);
      const body = (await response.json()) as { items: { code: string }[] };
      return body.items.map((item) => item.code);
    })
    .toEqual([]);

  await publishDraft(page, "Object and visual item", 1);
  // The visual item was published in the same bundle.
  const revisions = await page.request.get(`/api/records/${visual}/revisions`);
  expect(revisions.status()).toBe(200);
  expect(((await revisions.json()) as unknown[]).length).toBe(1);
  const item = await page.request.get(`/api/records/${visual}`);
  expect(((await item.json()) as { _label?: string })._label).toBe(title);
});
