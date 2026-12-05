import { readdirSync, readFileSync } from "node:fs";

import { type Browser, expect, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor, publishDraft } from "./editing.ts";

// Wave 3 item 10 of docs/pattern-ranking.md (issue #198, ADR-0067): uncertain and former
// attributions. Every object of the golden corpus with a production or an attribute assignment,
// and every person or group with an assignment or a formation, is opened in the form with every
// section shown, gets an edit that changes nothing (an attribution or assertion added and removed
// again), and, when the schema accepts it, is published: the published record is the corpus
// record. Then a "possibly by" attribution and an earlier attribution of the whole object are
// written by keyboard, in the shapes of the linked.art Assertion page.

type Json = Record<string, unknown>;

const AAT = "http://vocab.getty.edu/aat/";
const POSSIBLY_BY = `${AAT}300404272`;
const FORMERLY_ATTRIBUTED_TO = `${AAT}300404270`;
const CORRODI = "https://people.example.org/salomon-corrodi";
const CURATOR = "https://people.example.org/a-curator";
const DUCROS = "https://people.example.org/louis-ducros";
const EDTF = "http://id.loc.gov/datatypes/edtf";

const CORPUS = new URL("../../tests/corpus/", import.meta.url);

/** The corpus records whose form this change touches, by file. */
const RECORDS: [string, Json][] = ["institutional", "linkedart", "lux"].flatMap((dir) =>
  readdirSync(new URL(`${dir}/`, CORPUS))
    .filter((file) => file.endsWith(".json"))
    .map((file): [string, Json] => [
      `${dir}/${file}`,
      JSON.parse(readFileSync(new URL(`${dir}/${file}`, CORPUS), "utf8")) as Json,
    ])
    .filter(
      ([, record]) =>
        (record.type === "HumanMadeObject" &&
          ["produced_by", "attributed_by"].some((key) => key in record)) ||
        ((record.type === "Person" || record.type === "Group") &&
          ["attributed_by", "formed_by"].some((key) => key in record)),
    ),
);

async function createRecord(browser: Browser, type: string, template: Json): Promise<string> {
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
  // Wait for the whole form: every section is drawn with its "Add details" or not at all.
  await expect(form.getByRole("region").last()).toBeVisible();
  // Sections may still be drawn while the first ones are opened: press until none is left.
  await expect(async () => {
    while ((await more.count()) > 0) {
      await more.first().click();
    }
    expect(await more.count()).toBe(0);
  }).toPass({ timeout: 10_000 });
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

async function validates(page: Page, id: string): Promise<boolean> {
  const validated = await page.request.post(`/api/records/${id}/draft/validate`);
  expect(validated.status()).toBe(200);
  return ((await validated.json()) as { ok: boolean }).ok;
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

/** Add an entry with `add`, then remove it with the remove button of entry `count + 1`. */
async function addAndRemove(
  slot: ReturnType<Page["getByRole"]>,
  add: string,
  removePattern: RegExp,
  removeName: (number: number) => string,
): Promise<void> {
  const remove = slot.getByRole("button", { name: removePattern });
  const count = await remove.count();
  await slot.getByRole("button", { name: add, exact: true }).click();
  await expect(remove).toHaveCount(count + 1);
  await slot.getByRole("button", { name: removeName(count + 1), exact: true }).click();
  await expect(remove).toHaveCount(count);
}

test("the corpus has the records this change touches", () => {
  const objects = RECORDS.filter(([, record]) => record.type === "HumanMadeObject");
  expect(objects).toHaveLength(29);
  expect(RECORDS).toHaveLength(35);
  // The linked.art example of "possibly by" is one of them.
  expect(RECORDS.map(([file]) => file)).toContain("linkedart/object-forum-1.json");
});

for (const [file, record] of RECORDS) {
  test(`corpus record ${file} survives open, a no-op edit and publish`, async ({ browser }) => {
    const type = String(record.type);
    const id = await createRecord(browser, type, record);
    const page = await (await browser.newContext()).newPage();
    await openEditor(page, id);
    await showAllDetails(page);
    await page.getByRole("button", { name: "Show JSON-LD" }).click();
    const before = await rawJsonld(page);
    const uri = String(before.id);
    const valid = await validates(page, id);

    // An edit that changes nothing: an attribution (an object) or an assertion added, removed.
    if (type === "HumanMadeObject") {
      const slot = page.getByRole("group", {
        name: "Uncertain and former attributions (Production)",
      });
      await addAndRemove(
        slot,
        "Add uncertain or former attribution",
        /^Remove Attribution \d+$/,
        (number) => `Remove Attribution ${String(number)}`,
      );
    } else {
      const slot = page.getByRole("group", { name: "Other Relationships", exact: true });
      await addAndRemove(
        slot,
        "Add to Other Relationships",
        /^Remove Other Relationships \d+$/,
        (number) => `Remove Other Relationships ${String(number)}`,
      );
    }
    await expect(async () => {
      expect(await rawJsonld(page)).toEqual(before);
    }).toPass({ timeout: 5_000 });
    expect(content(before, uri)).toEqual(content(record, String(record.id)));

    expect(await validates(page, id)).toBe(valid);
    if (valid) {
      await publishDraft(page, "No change", 1);
      const published = await page.request.get(`/api/records/${id}`);
      expect(published.status()).toBe(200);
      const body = (await published.json()) as Json;
      expect(content(body, uri)).toEqual(content(record, String(record.id)));
    }
    await page.context().close();
  });
}

/** Link `uri` as a Person in the reference field `field` of `scope`, by keyboard. */
async function linkPerson(
  page: Page,
  scope: ReturnType<Page["getByRole"]>,
  field: string,
  uri: string,
): Promise<void> {
  await scope.getByRole("combobox", { name: `Search to add to ${field}` }).focus();
  await page.keyboard.type(uri);
  await expect(page.getByRole("option", { name: `Link to ${uri} as Person` })).toBeVisible();
  // The options are Person, then Group.
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(scope.getByRole("button", { name: `Remove ${uri}` })).toBeVisible();
}

test("a 'possibly by' attribution and an earlier attribution are written by keyboard", async ({
  browser,
}) => {
  const id = await createRecord(browser, "HumanMadeObject", {
    identified_by: [{ type: "Name", content: `Forum Romanum ${String(Date.now())}` }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");

  // The production's uncertain attribution, the Assertion page's "possibly by".
  const list = form.getByRole("group", { name: "Uncertain and former attributions (Production)" });
  await list.getByRole("button", { name: "Add uncertain or former attribution" }).focus();
  await page.keyboard.press("Enter");
  const name = "Attribution 1";
  await expect(list.getByRole("combobox", { name: `Qualifier (${name})` })).toHaveValue(
    POSSIBLY_BY,
  );
  await linkPerson(page, list, `Person or group (${name})`, CORRODI);
  await linkPerson(page, list, `Attributed by (${name})`, CURATOR);
  await list.getByLabel(`Date of the attribution (${name})`).focus();
  await page.keyboard.type("1950");
  await page.keyboard.press("Tab");

  // An earlier attribution of the whole object, in its Attribution History.
  const history = form.getByRole("group", {
    name: "Attribution History and Other Assertions",
    exact: true,
  });
  await history
    .getByRole("button", { name: "Add to Attribution History and Other Assertions" })
    .focus();
  await page.keyboard.press("Enter");
  const entry = "Attribution History and Other Assertions 1";
  const property = history.getByRole("combobox", { name: `Relationship (${entry})` });
  await property.focus();
  await property.selectOption("produced_by");
  await linkPerson(page, history, `Made by (${entry})`, DUCROS);
  const type = history.getByRole("combobox", { name: `Search to add to Type (${entry})` });
  await type.focus();
  await page.keyboard.type(FORMERLY_ATTRIBUTED_TO);
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");

  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const record = content(draft, String(draft.id));
    const production = record.produced_by as Json;
    expect(production.attributed_by).toEqual([
      {
        type: "AttributeAssignment",
        classified_as: [{ id: POSSIBLY_BY, type: "Type" }],
        assigned_property: "part",
        assigned: [{ type: "Production", carried_out_by: [{ id: CORRODI, type: "Person" }] }],
        carried_out_by: [{ id: CURATOR, type: "Person" }],
        timespan: {
          type: "TimeSpan",
          begin_of_the_begin: "1950-01-01T00:00:00Z",
          end_of_the_end: "1950-12-31T23:59:59Z",
          identified_by: [
            { type: "Name", content: "1950", classified_as: [{ id: EDTF, type: "Type" }] },
          ],
        },
      },
    ]);
    expect(record.attributed_by).toEqual([
      {
        type: "AttributeAssignment",
        assigned_property: "produced_by",
        assigned: [{ type: "Production", carried_out_by: [{ id: DUCROS, type: "Person" }] }],
        classified_as: [{ id: FORMERLY_ATTRIBUTED_TO, type: "Type" }],
      },
    ]);
  }).toPass({ timeout: 5_000 });

  // The draft is valid: the attributions pass the schema and the shapes.
  await expectValid(page, id);
  await page.context().close();
});
