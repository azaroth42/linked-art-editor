import { readdirSync, readFileSync } from "node:fs";

import { type Browser, expect, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, openEditor, publishDraft } from "./editing.ts";

// Issue #205: the VisualItem profile and depiction (docs/pattern-ranking.md, Wave 2 item 6).
// Every visual item of the golden corpus is opened in the form with every section shown, gets
// an edit that changes nothing (a right added and removed again), and is published: the
// published record is the corpus record. Then a depiction and a right are written by keyboard,
// in the shapes of the linked.art Aboutness and Rights pages, and an object's "Shows Visual
// Work" creates a new visual item that opens in its own form.

type Json = Record<string, unknown>;

const AAT = "http://vocab.getty.edu/aat/";
const PARASOL = `${AAT}300046218`;
const SPRING = `${AAT}300133097`;
const JEANNE = "https://people.example.org/jeanne-demarsy";
const CC0 = "https://creativecommons.org/publicdomain/zero/1.0/";

const CORPUS = new URL("../../tests/corpus/", import.meta.url);

/** The corpus records whose class is VisualItem, by file. */
const VISUALS: [string, Json][] = ["institutional", "linkedart", "lux"].flatMap((dir) =>
  readdirSync(new URL(`${dir}/`, CORPUS))
    .filter((file) => file.endsWith(".json"))
    .map((file): [string, Json] => [
      `${dir}/${file}`,
      JSON.parse(readFileSync(new URL(`${dir}/${file}`, CORPUS), "utf8")) as Json,
    ])
    .filter(([, record]) => record.type === "VisualItem"),
);

/**
 * The visual items the vendored schema refuses (`tests/corpus/KNOWN_FAILURES.md`): their draft
 * must survive the no-op edit, but publish refuses them before and after it.
 */
const SCHEMA_INVALID = new Set([
  "institutional/yul-node-14a3551f-6e93-4501-9b18-1b107f0274aa.json",
  "linkedart/visual-0.json",
  "lux/visual-cd439eb0-d7a5-41dd-bf2f-f5d95e7d1bc1.json",
]);

async function createVisual(browser: Browser, template: Json): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: { type: "VisualItem", template },
  });
  expect(response.status()).toBe(201);
  const created = (await response.json()) as { id: string };
  await context.close();
  return created.id;
}

async function rawJsonld(page: Page): Promise<Json> {
  return JSON.parse((await page.getByTestId("raw-jsonld").textContent()) ?? "{}") as Json;
}

/** Press "Add details" in every section that has one. */
async function showAllDetails(page: Page): Promise<void> {
  const form = page.getByTestId("profile-form");
  const more = form.getByRole("button", { name: "Add details" });
  // Each press turns its button into "Hide details".
  for (let left = await more.count(); left > 0; left -= 1) {
    await more.first().click();
    await expect(more).toHaveCount(left - 1);
  }
}

/**
 * The record without what the system writes: the internal node IRIs under `uri` (the corpus
 * records have none) and the root `@context`, `id` and `_label`.
 */
function content(record: Json, uri: string): Json {
  const strip = (value: unknown): unknown => {
    if (Array.isArray(value)) {
      return value.map(strip);
    }
    if (typeof value !== "object" || value === null) {
      return value;
    }
    const out: Json = {};
    for (const [key, item] of Object.entries(value as Json)) {
      if (key === "id" && typeof item === "string" && item.startsWith(`${uri}/node/`)) {
        continue;
      }
      out[key] = strip(item);
    }
    return out;
  };
  const system = new Set(["@context", "id", "_label"]);
  const rest = Object.fromEntries(Object.entries(record).filter(([key]) => !system.has(key)));
  return strip(rest) as Json;
}

test("the corpus has fifteen visual items", () => {
  expect(VISUALS).toHaveLength(15);
});

for (const [file, record] of VISUALS) {
  test(`corpus visual item ${file} survives open, a no-op edit and publish`, async ({
    browser,
  }) => {
    const id = await createVisual(browser, record);
    const page = await (await browser.newContext()).newPage();
    await openEditor(page, id);
    await showAllDetails(page);
    await page.getByRole("button", { name: "Show JSON-LD" }).click();
    const before = await rawJsonld(page);
    const uri = String(before.id);

    // An edit that changes nothing: add a right, then remove it.
    const rights = page.getByRole("group", { name: "Rights", exact: true });
    const remove = rights.getByRole("button", { name: /^Remove Rights \d+$/ });
    // Count the record's rights, not the buttons: the form may not show them all yet.
    const count = Array.isArray(record.subject_to) ? record.subject_to.length : 0;
    await expect(remove).toHaveCount(count);
    await rights.getByRole("button", { name: "Add to Rights" }).click();
    await expect(remove).toHaveCount(count + 1);
    // The focus is in the new right's first field, its type, whose list of terms opened over
    // the rest of the entry (issue #383): close it.
    await expect(
      rights.getByRole("combobox", { name: /^Search terms for Type/ }).last(),
    ).toBeFocused();
    await page.keyboard.press("Escape");
    await rights.getByRole("button", { name: `Remove Rights ${String(count + 1)}` }).click();
    await expect(remove).toHaveCount(count);
    await expect(async () => {
      expect(await rawJsonld(page)).toEqual(before);
    }).toPass({ timeout: 5_000 });
    expect(content(before, uri)).toEqual(content(record, String(record.id)));

    const validated = await page.request.post(`/api/records/${id}/draft/validate`);
    expect(validated.status()).toBe(200);
    const { ok } = (await validated.json()) as { ok: boolean };
    expect(ok).toBe(!SCHEMA_INVALID.has(file));
    if (ok) {
      await publishDraft(page, "No change", 1);
      const published = await page.request.get(`/api/records/${id}`);
      expect(published.status()).toBe(200);
      const body = (await published.json()) as Json;
      expect(content(body, uri)).toEqual(content(record, String(record.id)));
    }
    await page.context().close();
  });
}

test("a depiction and a right are written by keyboard as linked.art models them", async ({
  browser,
}) => {
  const id = await createVisual(browser, {
    identified_by: [{ type: "Name", content: `Spring ${String(Date.now())}` }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");

  /** Link the URL typed into the slot's search, as the class of the `nth` option. */
  const link = async (slot: string, uri: string, recordClass: string, nth: number) => {
    const group = form.getByRole("group", { name: slot, exact: true });
    await group.getByRole("combobox", { name: `Search to add to ${slot}` }).focus();
    await page.keyboard.type(uri);
    await expect(
      page.getByRole("option", { name: `Link to ${uri} as ${recordClass}` }),
    ).toBeVisible();
    for (let step = 0; step < nth; step += 1) {
      await page.keyboard.press("ArrowDown");
    }
    await page.keyboard.press("Enter");
    await expect(group.getByRole("button", { name: `Remove ${uri}` })).toBeVisible();
  };
  // Person is the first class of Depicts; Concept (Type) the first of the two others.
  await link("Depicts", JEANNE, "Person", 1);
  await link("Depicts Something of Type", PARASOL, "Concept", 1);
  await link("About", SPRING, "Concept", 1);

  // A right: "Add", its licence from vocab:right_types, its display name.
  const rights = form.getByRole("group", { name: "Rights", exact: true });
  await rights.getByRole("button", { name: "Add to Rights" }).focus();
  await page.keyboard.press("Enter");
  const type = rights.getByRole("group", { name: "Type (Rights 1)" });
  await type.getByRole("combobox", { name: /^Search terms for/ }).focus();
  await page.keyboard.type("Public Domain (");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(type.getByRole("button", { name: /Remove Public Domain \(CC0\)/ })).toBeVisible();
  await rights.getByRole("textbox", { name: "Name (Rights 1)" }).focus();
  await page.keyboard.type("Public Domain");

  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const {
      represents,
      represents_instance_of_type: instances,
      about,
      subject_to: subjectTo,
    } = content(draft, String(draft.id));
    expect({ represents, instances, about, subjectTo }).toEqual({
      represents: [{ id: JEANNE, type: "Person" }],
      instances: [{ id: PARASOL, type: "Type" }],
      about: [{ id: SPRING, type: "Type" }],
      subjectTo: [
        {
          type: "Right",
          classified_as: [{ id: CC0, type: "Type" }],
          identified_by: [{ type: "Name", content: "Public Domain" }],
        },
      ],
    });
  }).toPass({ timeout: 5_000 });

  // The draft is valid: the depiction and the right pass the schema and the shapes.
  await expect
    .poll(async () => {
      const validated = await page.request.post(`/api/records/${id}/draft/validate`);
      const result = (await validated.json()) as { ok: boolean; items: { code: string }[] };
      return result.ok ? "ok" : JSON.stringify(result.items);
    })
    .toBe("ok");
  await page.context().close();
});

test("an object's Shows Visual Work creates a visual item, which opens in its form", async ({
  browser,
}) => {
  const title = `Spring ${String(Date.now())}`;
  const id = await createRecord(browser, title);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");

  // The slot is in a section of its own, not behind "Add details".
  const shows = form.getByRole("group", { name: "Shows Visual Work", exact: true });
  await shows.getByRole("combobox", { name: "Search to add to Shows Visual Work" }).focus();
  const visualTitle = `Visual content of ${title}`;
  await page.keyboard.type(visualTitle);
  const create = page.getByRole("option", { name: `Create new Visual Item “${visualTitle}”…` });
  await expect(create).toBeVisible();
  // Search results (none here) come first; "Create new" is the last option.
  const options = page.getByRole("option");
  const steps = await options.count();
  for (let step = 0; step < steps; step += 1) {
    await page.keyboard.press("ArrowDown");
  }
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Create a new Visual Item" });
  await expect(dialog.getByRole("textbox", { name: "Name" })).toHaveValue(visualTitle);
  await expectNoAxeViolations(page);
  await page.keyboard.press("Enter");
  await expect(dialog).toBeHidden();
  await expect(shows.getByRole("button", { name: `Remove ${visualTitle}` })).toBeVisible();

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  let visual = "";
  await expect(async () => {
    const draft = await rawJsonld(page);
    const [shown] = (draft.shows ?? []) as { id: string; type: string }[];
    expect(shown?.type).toBe("VisualItem");
    visual = (shown?.id ?? "").split("/").at(-1) ?? "";
    expect(visual).not.toBe("");
  }).toPass({ timeout: 5_000 });

  // The new visual item opens in the VisualItem form, with its depiction slots.
  const item = await (await browser.newContext()).newPage();
  await openEditor(item, visual);
  const itemForm = item.getByTestId("profile-form");
  await expect(itemForm.getByRole("region", { name: "Depiction" })).toBeVisible();
  await expect(itemForm.getByRole("group", { name: "Depicts", exact: true })).toBeVisible();
  await item.context().close();
  await page.context().close();
});

test("the visual item profile with every section shown passes axe", async ({ browser }) => {
  const [, farm] = VISUALS.find(([file]) => file.endsWith("visual-0.json")) ?? ["", {}];
  const id = await createVisual(browser, farm);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  await showAllDetails(page);
  await expect(
    page
      .getByRole("group", { name: "Depicts", exact: true })
      .getByRole("button", { name: "Remove Mont-roig del Camp" }),
  ).toBeVisible();
  await expectNoAxeViolations(page);
  await page.context().close();
});
