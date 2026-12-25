import { readFileSync } from "node:fs";

import { type Browser, expect, type Locator, type Page, test } from "@playwright/test";
import * as Y from "yjs";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";
import { expectSavedNames } from "./editing.ts";
import { E2E_DEV_USER } from "./devUser.ts";
import { PAINTER_ID, READER_BASE_URI } from "./readerRecords.ts";

// Step 1.17: two browser contexts edit one record through the real `crdt-ws` (playwright.config.ts
// starts it beside the API; the preview server proxies `/ws/` to it). Step 1.18: the profile form
// edits a corpus record and the raw inspector shows exactly the expected JSON-LD.

async function createRecord(
  browser: Browser,
  title: string,
  template: Record<string, unknown> = { identified_by: [{ type: "Name", content: title }] },
): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: { type: "HumanMadeObject", template },
  });
  expect(response.status()).toBe(201);
  const created = (await response.json()) as { id: string; draft_epoch: number };
  const record = await context.request.get(`/api/records/${created.id}`);
  expect(record.headers()["x-draft-epoch"]).toBe(String(created.draft_epoch));
  await context.close();
  return created.id;
}

async function openEditor(browser: Browser, id: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await login(page, `/edit/${id}`);
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  return page;
}

const title = (page: Page) => page.getByLabel("Title 1", { exact: true });

/** Focus a text area with the caret at its start or end (End and Home differ by platform). */
async function caretAt(field: Locator, where: "start" | "end"): Promise<void> {
  await field.focus();
  await field.evaluate((element, end) => {
    const area = element as HTMLTextAreaElement;
    const position = end ? area.value.length : 0;
    area.setSelectionRange(position, position);
  }, where === "end");
}

test("two windows see each other's edits and presence", async ({ browser }) => {
  const id = await createRecord(browser, "Night Scene");
  const a = await openEditor(browser, id);
  const b = await openEditor(browser, id);

  for (const page of [a, b]) {
    await expect(title(page)).toHaveValue("Night Scene");
    await expect(page.getByTestId("presence").getByRole("listitem")).toHaveText([
      E2E_DEV_USER.email,
    ]);
  }

  // A appends, B prepends: both edits survive on both sides (one Y.Text splice each).
  await caretAt(title(a), "end");
  await title(a).pressSequentially(" by Day");
  await expect(title(b)).toHaveValue("Night Scene by Day");
  await caretAt(title(b), "start");
  await title(b).pressSequentially("A ");
  for (const page of [a, b]) {
    await expect(title(page)).toHaveValue("A Night Scene by Day");
  }

  // Undo in A reverts only A's own edit, on both sides.
  await a.getByRole("button", { name: "Undo" }).click();
  for (const page of [a, b]) {
    await expect(title(page)).toHaveValue("A Night Scene");
  }

  // The raw inspector shows the projected JSON-LD of the shared draft, its _label derived
  // from the title (Step 1.19a).
  await b.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(b.getByTestId("raw-jsonld")).toContainText('"content": "A Night Scene"');
  await expect(b.getByTestId("raw-jsonld")).toContainText('"_label": "A Night Scene"');
  await expectNoAxeViolations(b);

  // When B leaves, A's presence list empties.
  await b.context().close();
  await expect(a.getByTestId("presence")).toHaveText("Nobody else has this draft open.");
  await expectNoAxeViolations(a);
  await a.context().close();
});

test("a stale epoch shows the blocking reload dialog", async ({ browser }) => {
  const id = await createRecord(browser, "Stale");
  const page = await (await browser.newContext()).newPage();
  // Answer the record with an epoch the room does not have: crdt-ws closes with 4409.
  await page.route(`**/api/records/${id}`, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, headers: { ...response.headers(), "x-draft-epoch": "999" } });
  });
  await login(page, `/edit/${id}`);
  const dialog = page.getByRole("dialog", { name: "This draft has been replaced" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Reload" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeVisible();
  await expectNoAxeViolations(page);
  await page.context().close();
});

/** Add one update to the `updates` object store of the IndexedDB database `name` (y-indexeddb). */
async function storeUpdate(page: Page, name: string, update: Uint8Array): Promise<void> {
  await page.evaluate(
    async ({ name, bytes }) => {
      const db = await new Promise<IDBDatabase>((resolve, reject) => {
        const request = indexedDB.open(name);
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      await new Promise<void>((resolve, reject) => {
        const transaction = db.transaction("updates", "readwrite");
        transaction.objectStore("updates").add(new Uint8Array(bytes));
        transaction.oncomplete = () => resolve();
        transaction.onerror = () => reject(transaction.error);
      });
      db.close();
    },
    { name, bytes: [...update] },
  );
}

/** Every update in the `updates` store of `name` (none if the database does not exist). */
async function storedUpdates(page: Page, name: string): Promise<Uint8Array[]> {
  const stored = await page.evaluate(async (name) => {
    if (!(await indexedDB.databases()).some((db) => db.name === name)) {
      return [];
    }
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open(name);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const values = await new Promise<unknown[]>((resolve, reject) => {
      const request = db.transaction("updates", "readonly").objectStore("updates").getAll();
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    db.close();
    return values.map((value) => [...(value as Uint8Array)]);
  }, name);
  return stored.map((bytes) => new Uint8Array(bytes));
}

test("a change the server refuses resets the editor to the saved draft", async ({ browser }) => {
  const id = await createRecord(browser, "Refusal");
  const a = await openEditor(browser, id);
  const b = await openEditor(browser, id);
  const epoch = (await a.request.get(`/api/records/${id}`)).headers()["x-draft-epoch"];
  const store = `lae-draft:${id}:${String(epoch)}`;
  await expect(title(a)).toHaveValue("Refusal");

  // An update no honest client makes: a root key the projection cannot read (issue #215).
  const bad = new Y.Doc();
  bad.getMap("record").set("[bad", 1);
  await storeUpdate(a, store, Y.encodeStateAsUpdate(bad));
  await a.reload();
  const dialog = a.getByRole("dialog", { name: "Your last change could not be saved" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Reload" })).toBeFocused();
  await a.keyboard.press("Escape");
  await expect(dialog).toBeVisible();
  await expect(a.getByTestId("connection-status")).toHaveText(/refused/);
  await expectNoAxeViolations(a);
  // B is not affected.
  await expect(b.getByTestId("connection-status")).toHaveText(/^Connected/);
  await expect(title(b)).toHaveValue("Refusal");

  await dialog.getByRole("button", { name: "Reload" }).click();
  await expect(a.getByTestId("connection-status")).toHaveText(/^Connected/);
  await expect(dialog).toBeHidden();
  await expect(title(a)).toHaveValue("Refusal");
  const local = new Y.Doc();
  for (const update of await storedUpdates(a, store)) {
    Y.applyUpdate(local, update);
  }
  expect(local.getMap("record").has("[bad")).toBe(false);

  await caretAt(title(a), "end");
  await title(a).pressSequentially(" accepted");
  await expect(title(b)).toHaveValue("Refusal accepted");
  const validated = await a.request.post(`/api/records/${id}/draft/validate`);
  expect(validated.status()).toBe(200);
  expect(await validated.text()).not.toContain("[bad");
  await a.context().close();
  await b.context().close();
});

/** The Mona Lisa of the golden corpus (`tests/corpus/linkedart/object-0.json`). */
const MONA_LISA = JSON.parse(
  readFileSync(new URL("../../tests/corpus/linkedart/object-0.json", import.meta.url), "utf8"),
) as Record<string, unknown>;
const AAT = "http://vocab.getty.edu/aat/";
const OIL_PAINT = `${AAT}300015050`;
const CANVAS = `${AAT}300014078`;
const EDTF = "http://id.loc.gov/datatypes/edtf";
const DOURIS = `${READER_BASE_URI}${PAINTER_ID}`;
const ARTIST = `${AAT}300025103`;

type Json = Record<string, unknown>;
type MonaLisa = Json & {
  identified_by: Json[];
  made_of: Json[];
  produced_by: Json & { timespan: Json & { identified_by: Json[] }; part?: Json[] };
};

async function rawJsonld(page: Page): Promise<MonaLisa> {
  return JSON.parse((await page.getByTestId("raw-jsonld").textContent()) ?? "") as MonaLisa;
}

test("a corpus HumanMadeObject is edited through its profile", async ({ browser }) => {
  const id = await createRecord(browser, "", MONA_LISA);
  const page = await openEditor(browser, id);
  const form = page.getByTestId("profile-form");
  const titleField = form.getByLabel("Title 1", { exact: true });
  await expect(titleField).toHaveValue("Mona Lisa");
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  const before = await rawJsonld(page);

  // Title: the first Name's content.
  await titleField.fill("Portrait of Lisa Gherardini");

  // Materials (a rule Value Set: chips and a term search): oil paint off, canvas on. Poplar is
  // neither a member nor a pinned term of vocab:material here, but made_of has that single
  // binding, which claims every value on it (ADR-0048): poplar is on the Materials card, and
  // stays.
  const materials = form.getByRole("group", { name: "Materials" });
  await expect(materials.getByRole("button", { name: "Remove Poplar (wood)" })).toBeVisible();
  await expect(
    form.locator('[data-slot="materials"]').getByRole("group", { name: "Other classifications" }),
  ).toHaveCount(0);
  await materials.getByRole("button", { name: "Remove oil paint" }).click();
  // The focus moves to the next chip on the frame after the removal (ValueChips); typing before
  // it has moved would lose the focus, and the search, to it.
  await expect(materials.getByRole("button", { name: "Remove Poplar (wood)" })).toBeFocused();
  await materials.getByRole("combobox", { name: "Search terms for Materials" }).fill("canv");
  await materials.getByRole("option", { name: "canvas" }).click();
  await expect(materials.getByRole("button", { name: "Remove canvas" })).toBeVisible();

  // Dates: an EDTF interval.
  await form.getByLabel("Production Date").fill("1503/1519");
  await expect(page.getByTestId("production_date-bounds")).toHaveText(
    "Earliest Jan 1, 1503, latest Dec 31, 1519.",
  );

  // Production (issue #236): Leonardo is directly on the production (the old shape) and is
  // shown as Contributor 1. Giving him a role moves him into a part; then Leonardo out, Douris
  // (a published Person) in through autocomplete.
  const contributor = form.getByTestId("contributor");
  await expect(contributor).toHaveCount(1);
  // vocab:production_roles has more terms than pills: a term search.
  const role = contributor.getByRole("group", { name: "Role (Contributor 1)" });
  await role.getByRole("combobox", { name: "Search terms for Role (Contributor 1)" }).fill("Art");
  await page.getByRole("option", { name: "Artist", exact: true }).click();
  await expect(role.getByRole("button", { name: "Remove Artist" })).toBeVisible();
  const agents = contributor.getByRole("group", { name: "Person or group (Contributor 1)" });
  await agents.getByRole("button", { name: "Remove Leonardo da Vinci" }).click();
  await agents.getByRole("combobox").pressSequentially("Dour");
  await page.getByRole("option", { name: /^Douris/ }).click();
  await expect(agents.getByText("Douris", { exact: true })).toBeVisible();

  const expected = structuredClone(before);
  expected.identified_by[0] = {
    ...expected.identified_by[0],
    content: "Portrait of Lisa Gherardini",
  };
  // The root _label follows the English primary name (Step 1.19a).
  expect(before._label).toBe("Mona Lisa");
  expected._label = "Portrait of Lisa Gherardini";
  expected.made_of = [
    ...expected.made_of.filter((material) => material.id !== OIL_PAINT),
    { id: CANVAS, type: "Material" },
  ];
  delete expected.produced_by.carried_out_by;
  const part = {
    type: "Production",
    classified_as: [{ id: ARTIST, type: "Type" }],
    carried_out_by: [{ id: DOURIS, type: "Person", _label: "Douris" }],
  };
  const timespan = expected.produced_by.timespan;
  timespan.begin_of_the_begin = "1503-01-01T00:00:00Z";
  timespan.end_of_the_end = "1519-12-31T23:59:59Z";

  await expect(async () => {
    const after = await rawJsonld(page);
    // The part is new: its internal node IRI is minted under the record URI.
    const parts = (after.produced_by.part ?? []) as Json[];
    expect(String(parts[0]?.id)).toMatch(new RegExp(`^${String(before.id)}/node/[0-9a-f-]{36}$`));
    expected.produced_by.part = [{ id: parts[0]?.id, ...part }];
    const names = after.produced_by.timespan.identified_by;
    // The EDTF name is new: its internal node IRI is minted under the record URI.
    const minted = names[names.length - 1]?.id;
    expect(minted).toMatch(new RegExp(`^${String(before.id)}/node/[0-9a-f-]{36}$`));
    timespan.identified_by = [
      ...before.produced_by.timespan.identified_by,
      {
        id: minted,
        type: "Name",
        content: "1503/1519",
        classified_as: [{ id: EDTF, type: "Type" }],
      },
    ];
    expect(after).toEqual(expected);
  }).toPass({ timeout: 5_000 });

  await expectNoAxeViolations(page);
  await page.context().close();
});

test("the sections of a long form are one click away, and history is at the top", async ({
  browser,
}) => {
  // Issue #383: the form of a record is many screens long; "On this page" lists its sections
  // beside it and marks the one being read.
  const id = await createRecord(browser, "Long Form");
  const page = await openEditor(browser, id);
  const nav = page.getByRole("navigation", { name: "On this page" });
  await expect(nav.getByRole("button").first()).toHaveText("Tools");
  await expect(nav.getByRole("button", { name: "Production" })).toBeVisible();

  await nav.getByRole("button", { name: "Physical Description" }).click();
  const heading = page.getByRole("heading", { name: "Physical Description" });
  await expect(heading).toBeInViewport();
  await expect(heading).toBeFocused();
  await expect(nav.getByRole("button", { name: "Physical Description" })).toHaveAttribute(
    "aria-current",
    "location",
  );
  // The list stays in view while the form scrolls, and the heading is clear of the action bar.
  await expect(nav).toBeInViewport();
  const bar = await page.getByTestId("connection-status").boundingBox();
  const top = await heading.boundingBox();
  expect(top?.y).toBeGreaterThan((bar?.y ?? 0) + (bar?.height ?? 0));
  await expectNoAxeViolations(page);

  // The history is reached from the top of the page, not from under the form.
  await page.evaluate(() => {
    globalThis.scrollTo(0, 0);
  });
  const history = page.getByRole("link", { name: "Revision history" });
  await expect(history).toBeInViewport();
  await history.click();
  await expect(page.getByRole("heading", { level: 1, name: "Revision history" })).toBeVisible();
  await page.context().close();
});

test("the tools above the form start closed as one bar, and say what the checks find", async ({
  browser,
}) => {
  // Issue #392: checks and diagram, add from a web address, references and comments took the
  // first screen. They are one bar now; the form starts under it.
  const id = await createRecord(browser, "Closed Tools");
  const page = await openEditor(browser, id);
  const bar = page.getByRole("group", { name: "Tools" });
  const names = ["Checks and diagram", "Add from a web address", "References and comments"];
  await expect(bar.getByRole("button")).toHaveText(names);
  for (const name of names) {
    await expect(bar.getByRole("button", { name })).toHaveAttribute("aria-expanded", "false");
  }
  await expect(page.getByTestId("checks-area")).toBeHidden();
  await expect(page.getByTestId("url-drop-zone")).toBeHidden();
  await expect(page.getByTestId("backlinks")).toBeHidden();
  await expect(page.getByRole("heading", { name: "Entry fields" })).toBeInViewport();
  await expect(title(page)).toBeInViewport();
  await expectNoAxeViolations(page);

  // By keyboard: the button opens the area under the bar; the others stay closed.
  const checks = bar.getByRole("button", { name: "Checks and diagram" });
  await expect(bar.getByTestId("tool-findings")).toHaveCount(0);
  await title(page).fill("");
  await expectSavedNames(page, id, [""]);
  await checks.focus();
  await page.keyboard.press("Enter");
  await expect(checks).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByTestId("url-drop-zone")).toBeHidden();
  const drawer = page.getByRole("complementary", { name: "Checks" });
  await drawer.getByRole("button", { name: "Validate" }).click();
  await expect(drawer.getByRole("listitem")).toHaveCount(2);
  await expectNoAxeViolations(page);

  // Closed again, what the checks found is counted on the bar: nothing is found unseen.
  await checks.focus();
  await page.keyboard.press("Enter");
  await expect(checks).toHaveAttribute("aria-expanded", "false");
  await expect(drawer).toBeHidden();
  await expect(bar.getByTestId("tool-findings")).toHaveText("1 error1 warning");
  await expectNoAxeViolations(page);
  await page.context().close();
});
