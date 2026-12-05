import { readdirSync, readFileSync } from "node:fs";

import { type Browser, expect, type Page, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";
import { openEditor, publishDraft } from "./editing.ts";

// Issue #208: the exhibition (docs/pattern-ranking.md, Wave 3 item 9), as the linked.art
// Exhibitions page models it: an Activity typed Exhibition, influenced by its concept (a
// PropositionalObject record), using the Set of the objects it shows; an exhibition at several
// venues has each venue as an exhibition that is part of it. Every exhibition, every abstract
// work and every set of the golden corpus is opened in its form with every section shown, gets
// an edit that changes nothing (a reference linked and removed again), and is published: the
// published record is the corpus record. Then the "Exhibition" starter template creates the
// three records, written by keyboard, and published in one bundle; and a venue is added to an
// exhibition at several venues.

type Json = Record<string, unknown>;

const AAT = "http://vocab.getty.edu/aat/";
const EXHIBITION = `${AAT}300054766`;
const TRAVELLING = `${AAT}300054773`;
const EXHIBITION_CONCEPT = `${AAT}300417531`;
const EXHIBITION_COLLECTION = `${AAT}300378926`;
const NOWHERE = "https://example.org/e2e/nothing";

const CORPUS = new URL("../../tests/corpus/", import.meta.url);

/** Every corpus record, by file. */
const RECORDS: [string, Json][] = ["institutional", "linkedart", "lux"].flatMap((dir) =>
  readdirSync(new URL(`${dir}/`, CORPUS))
    .filter((file) => file.endsWith(".json"))
    .map((file): [string, Json] => [
      `${dir}/${file}`,
      JSON.parse(readFileSync(new URL(`${dir}/${file}`, CORPUS), "utf8")) as Json,
    ]),
);

function types(record: Json): string[] {
  const classes = Array.isArray(record.classified_as) ? (record.classified_as as Json[]) : [];
  return classes.map((type) => String(type.id));
}

const EXHIBITIONS = RECORDS.filter(
  ([, record]) =>
    record.type === "Activity" &&
    types(record).some((type) => type === EXHIBITION || type === TRAVELLING),
);
const ABSTRACT_WORKS = RECORDS.filter(([, record]) => record.type === "PropositionalObject");
const SETS = RECORDS.filter(([, record]) => record.type === "Set");

/**
 * The records the vendored schema refuses (`tests/corpus/KNOWN_FAILURES.md`): their draft must
 * survive opening and the no-op edit, but publish refuses them.
 */
const SCHEMA_INVALID = new Set([
  "linkedart/activity-exha-1.json",
  "linkedart/activity-exhb-1.json",
  "linkedart/set-2.json",
  "linkedart/set-24477_16_objects-2.json",
  "lux/set-703438a0-4a84-4bc8-8c9c-28e8d3e944f8.json",
  "lux/set-92e30c6b-6b10-46f9-b460-9c2ec2914e16.json",
]);

async function create(browser: Browser, type: string, template: Json): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", { data: { type, template } });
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
  for (let left = await more.count(); left > 0; left -= 1) {
    await more.first().click();
    await expect(more).toHaveCount(left - 1);
  }
}

/** The record without the internal node IRIs under `uri` and the root `@context`, `id`, `_label`. */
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

/** Validate the draft; publish it if it is valid, and check the published record is `record`. */
async function publishUnchanged(
  page: Page,
  id: string,
  uri: string,
  file: string,
  record: Json,
): Promise<void> {
  const validated = await page.request.post(`/api/records/${id}/draft/validate`);
  expect(validated.status()).toBe(200);
  const { ok, items } = (await validated.json()) as { ok: boolean; items: { code: string }[] };
  expect(ok, JSON.stringify(items)).toBe(!SCHEMA_INVALID.has(file));
  if (ok) {
    await publishDraft(page, "No change", 1);
    const published = await page.request.get(`/api/records/${id}`);
    expect(published.status()).toBe(200);
    expect(content((await published.json()) as Json, uri)).toEqual(
      content(record, String(record.id)),
    );
  }
}

/**
 * Link `NOWHERE` in the reference field `field` and remove it again: an edit that changes
 * nothing. The draft must then be `before` again.
 */
async function linkAndRemove(page: Page, field: string, before: Json): Promise<void> {
  const group = page.getByRole("group", { name: field, exact: true });
  await group.getByRole("combobox", { name: `Search to add to ${field}` }).fill(NOWHERE);
  await page
    .getByRole("option", { name: new RegExp(`^Link to ${NOWHERE} as `) })
    .first()
    .click();
  const remove = group.getByRole("button", { name: `Remove ${NOWHERE}` });
  await expect(remove).toBeVisible();
  await remove.click();
  await expect(remove).toHaveCount(0);
  await expect(async () => {
    expect(await rawJsonld(page)).toEqual(before);
  }).toPass({ timeout: 5_000 });
}

/** Open the corpus record `record` in its form, every section shown; its draft and URI. */
async function openCorpusRecord(
  browser: Browser,
  record: Json,
): Promise<{ page: Page; id: string; before: Json; uri: string }> {
  const id = await create(browser, String(record.type), record);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  await showAllDetails(page);
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  const before = await rawJsonld(page);
  const uri = String(before.id);
  expect(content(before, uri)).toEqual(content(record, String(record.id)));
  return { page, id, before, uri };
}

test("the corpus has eight exhibitions, three abstract works and seventeen sets", () => {
  expect(EXHIBITIONS).toHaveLength(8);
  expect(ABSTRACT_WORKS).toHaveLength(3);
  expect(SETS).toHaveLength(17);
});

for (const [file, record] of EXHIBITIONS) {
  test(`corpus exhibition ${file} survives open, a no-op edit and publish`, async ({ browser }) => {
    const { page, id, before, uri } = await openCorpusRecord(browser, record);
    await expect(page.getByRole("group", { name: "Exhibition Concept" })).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Make this an exhibition", exact: true }),
    ).toHaveCount(0);
    await linkAndRemove(page, "Exhibition Concept", before);
    await publishUnchanged(page, id, uri, file, record);
    await page.context().close();
  });
}

for (const [file, record] of ABSTRACT_WORKS) {
  test(`corpus abstract work ${file} survives open, a no-op edit and publish`, async ({
    browser,
  }) => {
    const { page, id, before, uri } = await openCorpusRecord(browser, record);
    await linkAndRemove(page, "About", before);
    await publishUnchanged(page, id, uri, file, record);
    await page.context().close();
  });
}

for (const [file, record] of SETS) {
  test(`corpus set ${file} survives open, a no-op edit and publish`, async ({ browser }) => {
    const { page, id, before, uri } = await openCorpusRecord(browser, record);
    await linkAndRemove(page, "About", before);
    await publishUnchanged(page, id, uri, file, record);
    await page.context().close();
  });
}

test("the Exhibition template creates an exhibition, its concept and its set, published together", async ({
  page,
}) => {
  const title = `Manet and Modern Beauty ${String(Date.now())}`;
  await login(page, "/search");
  await expect(page.getByRole("heading", { level: 1, name: "Search" })).toBeVisible();
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("dialog", { name: "Go to" })).toBeVisible();
  await page.keyboard.press("Enter"); // "New record" is first
  await expect(
    page.getByRole("dialog", { name: "New record" }).getByRole("group", { name: "Templates" }),
  ).toBeVisible();
  await page.keyboard.type("Exhibition");
  await expect(page.getByRole("option", { name: /^Exhibition/ }).first()).toBeVisible();
  await page.keyboard.press("Enter");
  const titled = page.getByRole("dialog", { name: "New record: Exhibition" });
  await expect(titled.getByRole("textbox", { name: "Title of the new records" })).toBeFocused();
  await page.keyboard.type(title);
  await page.keyboard.press("Enter");

  await page.waitForURL(/\/edit\//);
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  const exhibitionId = new URL(page.url()).pathname.split("/").at(-1) ?? "";
  const form = page.getByTestId("profile-form");
  const exhibition = form.getByRole("group", { name: "Exhibition", exact: true });
  // The concept and the set were created with the exhibition and are linked from it (by their
  // URI until they are published and have a label).
  const concept = exhibition.getByTestId("exhibition-concept");
  const objects = exhibition.getByTestId("exhibition-objects");
  await expect(concept.getByRole("link", { name: /^Open / })).toBeVisible();
  await expect(objects.getByRole("link", { name: /^Objects in .* \(Grid\)$/ })).toBeVisible();
  await expect(exhibition.getByRole("button", { name: "Create exhibition concept" })).toHaveCount(
    0,
  );

  // Its date, by keyboard.
  await form.getByLabel("Date", { exact: true }).focus();
  await page.keyboard.type("2019-05-26/2019-09-08");
  await page.keyboard.press("Tab");
  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  let conceptUri = "";
  let setUri = "";
  await expect(async () => {
    const draft = await rawJsonld(page);
    expect((draft.classified_as as Json[]).map((type) => type.id)).toEqual([EXHIBITION]);
    const [influence] = draft.influenced_by as Json[];
    const [set] = draft.used_specific_object as Json[];
    expect(influence?.type).toBe("PropositionalObject");
    expect(set?.type).toBe("Set");
    conceptUri = String(influence?.id);
    setUri = String(set?.id);
    expect((draft.timespan as Json).begin_of_the_begin).toBe("2019-05-26T00:00:00Z");
  }).toPass({ timeout: 10_000 });

  // The draft validates: the template's three records pass the schema, the shapes and the
  // Value Sets once titled.
  await expect
    .poll(async () => {
      const response = await page.request.post(`/api/records/${exhibitionId}/draft/validate`);
      const body = (await response.json()) as { items: { code: string }[] };
      return body.items.map((item) => item.code);
    })
    .toEqual([]);
  await publishDraft(page, "Exhibition", 1);

  // The concept and the set were published in the same bundle, typed as linked.art types them.
  for (const [uri, type, typed] of [
    [conceptUri, "PropositionalObject", EXHIBITION_CONCEPT],
    [setUri, "Set", EXHIBITION_COLLECTION],
  ] as const) {
    const id = uri.split("/").at(-1) ?? "";
    const revisions = await page.request.get(`/api/records/${id}/revisions`);
    expect(((await revisions.json()) as unknown[]).length).toBe(1);
    const published = (await (await page.request.get(`/api/records/${id}`)).json()) as Json;
    expect(published.type).toBe(type);
    expect(published._label).toBe(title);
    expect(types(published)).toEqual([typed]);
  }

  // The concept opens in the abstract work form.
  await concept.getByRole("link", { name: /^Open / }).click();
  await expect(page).toHaveURL(new RegExp(`/edit/${conceptUri.split("/").at(-1) ?? ""}$`));
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  await expect(page.getByRole("group", { name: "About", exact: true })).toBeVisible();
  await showAllDetails(page);
  await expectNoAxeViolations(page);
});

test("a venue is added to an exhibition at several venues as an exhibition part of it", async ({
  browser,
}) => {
  const title = `Travelling ${String(Date.now())}`;
  const idea = "https://linked.art/example/concept/exhidea";
  const id = await create(browser, "Activity", {
    identified_by: [{ type: "Name", content: title }],
    classified_as: [{ id: EXHIBITION, type: "Type" }],
    influenced_by: [{ id: idea, type: "PropositionalObject", _label: "Idea" }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const exhibition = page.getByRole("group", { name: "Exhibition", exact: true });
  // Keyboard only: type it for several venues, then add a venue.
  await exhibition
    .getByRole("button", { name: "Make this an exhibition at several venues" })
    .focus();
  await page.keyboard.press("Enter");
  const venues = exhibition.getByRole("group", { name: "Venues" });
  await venues.getByRole("button", { name: "Add venue" }).focus();
  await page.keyboard.press("Enter");

  // The venue opens in the Activity form: an exhibition, part of this one, with its concept.
  await expect(page).not.toHaveURL(new RegExp(`/edit/${id}$`));
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  await expect(page.getByRole("group", { name: "Exhibition Concept" })).toBeVisible();
  await expectNoAxeViolations(page);
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const parent = draft.part_of as Json;
    expect(parent.type).toBe("Activity");
    expect(String(parent.id)).toMatch(new RegExp(`/${id}$`));
    expect(types(draft)).toEqual([EXHIBITION]);
    expect(draft.influenced_by).toEqual([
      { id: idea, type: "PropositionalObject", _label: "Idea" },
    ]);
    expect((draft.identified_by as Json[])[0]?.content).toBe(title);
  }).toPass({ timeout: 5_000 });
  await page.context().close();
});

test("the set and abstract work profiles with every section shown pass axe", async ({
  browser,
}) => {
  for (const file of ["linkedart/set-exhset-1.json", "linkedart/concept-exhidea-1.json"]) {
    const [, record] = RECORDS.find(([name]) => name === file) ?? ["", {}];
    const { page } = await openCorpusRecord(browser, record);
    await expectNoAxeViolations(page);
    await page.context().close();
  }
});
