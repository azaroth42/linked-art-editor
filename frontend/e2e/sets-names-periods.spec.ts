import { readdirSync, readFileSync } from "node:fs";

import { type Browser, expect, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor, publishDraft } from "./editing.ts";

// docs/pattern-ranking.md, Wave 3 items 13 and 14 (issues #203, #199, #208): a set's typical
// members (members_exemplified_by), the parts of a person's name, and the Period profile with
// its temporal and geographic extent. Every corpus set with a typical member, person with name
// parts and period is opened in its form with every section shown, gets an edit of the new
// widget that changes nothing, and is published when the schema accepts it: the published
// record is the corpus record. Then each pattern is written by keyboard and passes validation.

type Json = Record<string, unknown>;

const AAT = "http://vocab.getty.edu/aat/";
const EDTF = "http://id.loc.gov/datatypes/edtf";
const GIVEN_NAME = `${AAT}300404651`;
const FAMILY_NAME = `${AAT}300404652`;
const NEW_HAVEN = "https://places.example.org/new-haven";
const EUROPE = "https://places.example.org/europe";
const NINETEENTH = "https://periods.example.org/19th-century";
const MANET = "https://people.example.org/manet";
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

function names(record: Json): Json[] {
  const identified = Array.isArray(record.identified_by) ? (record.identified_by as Json[]) : [];
  return identified.filter((node) => node.type === "Name");
}

const TYPICAL = RECORDS.filter(
  ([, record]) => record.type === "Set" && Array.isArray(record.members_exemplified_by),
);
const NAME_PARTS = RECORDS.filter(
  ([, record]) =>
    record.type === "Person" && names(record).some((name) => Array.isArray(name.part)),
);
const PERIODS = RECORDS.filter(([, record]) => record.type === "Period");

/**
 * The records the vendored schema refuses (`tests/corpus/KNOWN_FAILURES.md`): their draft must
 * survive opening and the no-op edit, but publish refuses them.
 */
const SCHEMA_INVALID = new Set([
  "linkedart/person-rembrandt-4.json",
  "lux/person-2107305b-7a4c-4af8-9d02-7a75bb1b2a4e.json",
  "linkedart/event-early_roman-1.json",
  "lux/activity-2fcb9f1b-0de3-4bb9-966c-11d160ab00a8.json",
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

/** The draft is `before` again (after an edit that changes nothing). */
async function expectUnchanged(page: Page, before: Json): Promise<void> {
  await expect(async () => {
    expect(await rawJsonld(page)).toEqual(before);
  }).toPass({ timeout: 5_000 });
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

/** A draft that validates: no error, whatever the warnings. */
async function expectValid(page: Page, id: string): Promise<void> {
  await expect
    .poll(async () => {
      const validated = await page.request.post(`/api/records/${id}/draft/validate`);
      const result = (await validated.json()) as { ok: boolean; items: { code: string }[] };
      return result.ok ? "ok" : JSON.stringify(result.items);
    })
    .toBe("ok");
}

/** The published record as the public dereference serves it (without internal node IRIs). */
async function publicRecord(page: Page, id: string): Promise<Json> {
  const response = await page.request.get(`/id/${id}`, {
    headers: { Accept: "application/ld+json" },
  });
  expect(response.status()).toBe(200);
  return (await response.json()) as Json;
}

/** Press the button `name` by keyboard. */
async function pressButton(page: Page, name: string): Promise<void> {
  await page.getByTestId("profile-form").getByRole("button", { name, exact: true }).focus();
  await page.keyboard.press("Enter");
}

/** Link `uri` in the reference field `name` by keyboard (the first "Link to …" option). */
async function linkByKeyboard(page: Page, name: string, uri: string, cls: string): Promise<void> {
  const search = page
    .getByTestId("profile-form")
    .getByRole("combobox", { name: `Search to add to ${name}` });
  await search.focus();
  await page.keyboard.type(uri);
  await expect(page.getByRole("option", { name: `Link to ${uri} as ${cls}` })).toBeVisible();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
}

/** Type `text` into the field labelled `name` by keyboard, then leave it. */
async function typeInto(page: Page, name: string, text: string): Promise<void> {
  await page.getByTestId("profile-form").getByLabel(name, { exact: true }).focus();
  await page.keyboard.type(text);
  await page.keyboard.press("Tab");
}

function timespan(begin: string, end: string, edtf: string): Json {
  return {
    type: "TimeSpan",
    begin_of_the_begin: begin,
    end_of_the_end: end,
    identified_by: [{ type: "Name", content: edtf, classified_as: [{ id: EDTF, type: "Type" }] }],
  };
}

test("the corpus has one set with a typical member, two people with name parts and three periods", () => {
  expect(TYPICAL.map(([file]) => file)).toEqual(["linkedart/set-exhset-2.json"]);
  expect(NAME_PARTS).toHaveLength(2);
  expect(PERIODS).toHaveLength(3);
});

for (const [file, record] of TYPICAL) {
  test(`corpus set ${file}: its typical member survives open, a no-op edit and publish`, async ({
    browser,
  }) => {
    const { page, id, before, uri } = await openCorpusRecord(browser, record);
    const members = page.getByRole("group", { name: "Typical Members", exact: true });
    const count = (record.members_exemplified_by as Json[]).length;
    await expect(members.getByTestId("typical-member")).toHaveCount(count);
    await members.getByRole("button", { name: "Add typical object" }).click();
    await expect(members.getByTestId("typical-member")).toHaveCount(count + 1);
    await members
      .getByRole("button", { name: `Remove Typical Members ${String(count + 1)}`, exact: true })
      .click();
    await expect(members.getByTestId("typical-member")).toHaveCount(count);
    await expectUnchanged(page, before);
    await publishUnchanged(page, id, uri, file, record);
    await page.context().close();
  });
}

for (const [file, record] of NAME_PARTS) {
  test(`corpus person ${file}: its name parts survive open, a no-op edit and publish`, async ({
    browser,
  }) => {
    const { page, id, before, uri } = await openCorpusRecord(browser, record);
    const index = names(record).findIndex((name) => Array.isArray(name.part)) + 1;
    const name = `Names ${String(index)}`;
    const parts = page.getByRole("group", { name: `Name parts of ${name}`, exact: true });
    const count = (names(record)[index - 1]?.part as Json[]).length;
    await expect(parts.getByLabel(new RegExp(`^Part \\d+ of ${name}$`))).toHaveCount(count);
    await parts.getByRole("button", { name: `Add name part to ${name}`, exact: true }).click();
    await parts
      .getByRole("button", { name: `Remove Part ${String(count + 1)} of ${name}`, exact: true })
      .click();
    await expect(parts.getByLabel(new RegExp(`^Part \\d+ of ${name}$`))).toHaveCount(count);
    await expectUnchanged(page, before);
    await publishUnchanged(page, id, uri, file, record);
    await page.context().close();
  });
}

for (const [file, record] of PERIODS) {
  test(`corpus period ${file} survives open, a no-op edit and publish`, async ({ browser }) => {
    const { page, id, before, uri } = await openCorpusRecord(browser, record);
    const group = page.getByRole("group", { name: "Place", exact: true });
    await group.getByRole("combobox", { name: "Search to add to Place" }).fill(NOWHERE);
    await page
      .getByRole("option", { name: new RegExp(`^Link to ${NOWHERE} as `) })
      .first()
      .click();
    const remove = group.getByRole("button", { name: `Remove ${NOWHERE}` });
    await remove.click();
    await expect(remove).toHaveCount(0);
    await expectUnchanged(page, before);
    await publishUnchanged(page, id, uri, file, record);
    await page.context().close();
  });
}

test("a set's typical member is written by keyboard as linked.art models it, and published", async ({
  browser,
}) => {
  const id = await create(browser, "Set", {
    identified_by: [{ type: "Name", content: `Letters ${String(Date.now())}` }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  await pressButton(page, "Add typical object");
  await typeInto(page, "Date made (Typical Members 1)", "1925/1989");
  await linkByKeyboard(page, "Place made (Typical Members 1)", NEW_HAVEN, "Place");
  await pressButton(page, "Add to Contributors (Production of Typical Members 1)");
  await linkByKeyboard(page, "Person or group (Contributor 1)", MANET, "Person");
  await expectNoAxeViolations(page);

  const expected = [
    {
      type: "HumanMadeObject",
      produced_by: {
        type: "Production",
        timespan: timespan("1925-01-01T00:00:00Z", "1989-12-31T23:59:59Z", "1925/1989"),
        took_place_at: [{ id: NEW_HAVEN, type: "Place" }],
        part: [{ type: "Production", carried_out_by: [{ id: MANET, type: "Person" }] }],
      },
    },
  ];
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    expect(content(draft, String(draft.id)).members_exemplified_by).toEqual(expected);
  }).toPass({ timeout: 5_000 });

  // It passes the schema and the shapes, and is published as a description without an id.
  await expectValid(page, id);
  await publishDraft(page, "Typical member", 1);
  const published = await publicRecord(page, id);
  expect(published.members_exemplified_by).toEqual(expected);
  await page.context().close();
});

test("a person's name parts are written by keyboard and published", async ({ browser }) => {
  const stamp = String(Date.now());
  const id = await create(browser, "Person", {
    identified_by: [{ type: "Name", content: `Elena Iarskaia-Smirnova ${stamp}` }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  await pressButton(page, "Add name part to Names 1");
  await typeInto(page, "Part 1 of Names 1", "Elena");
  await page.getByLabel("Type of Part 1 of Names 1").selectOption(GIVEN_NAME);
  await pressButton(page, "Add name part to Names 1");
  await typeInto(page, "Part 2 of Names 1", "Iarskaia-Smirnova");
  await page.getByLabel("Type of Part 2 of Names 1").selectOption(FAMILY_NAME);
  await expectNoAxeViolations(page);

  const expected = [
    { type: "Name", content: "Elena", classified_as: [{ id: GIVEN_NAME, type: "Type" }] },
    {
      type: "Name",
      content: "Iarskaia-Smirnova",
      classified_as: [{ id: FAMILY_NAME, type: "Type" }],
    },
  ];
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const [name] = content(draft, String(draft.id)).identified_by as Json[];
    expect(name?.part).toEqual(expected);
  }).toPass({ timeout: 5_000 });

  await expectValid(page, id);
  await publishDraft(page, "Name parts", 1);
  const published = await publicRecord(page, id);
  expect((published.identified_by as Json[])[0]?.part).toEqual(expected);
  await page.context().close();
});

test("a period's extent is written by keyboard, and its form with every section passes axe", async ({
  browser,
}) => {
  const id = await create(browser, "Period", {
    identified_by: [{ type: "Name", content: `Revolutions of 1848 ${String(Date.now())}` }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");
  await expect(form.getByRole("region", { name: "Extent", exact: true })).toBeVisible();
  await typeInto(page, "Date", "1848");
  await linkByKeyboard(page, "Place", EUROPE, "Place");
  await showAllDetails(page);
  await linkByKeyboard(page, "During", NINETEENTH, "Period");
  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const { timespan: span, took_place_at: place, during } = content(draft, String(draft.id));
    expect({ span, place, during }).toEqual({
      span: timespan("1848-01-01T00:00:00Z", "1848-12-31T23:59:59Z", "1848"),
      place: [{ id: EUROPE, type: "Place" }],
      during: [{ id: NINETEENTH, type: "Period" }],
    });
  }).toPass({ timeout: 5_000 });

  await expectValid(page, id);
  await page.context().close();
});
