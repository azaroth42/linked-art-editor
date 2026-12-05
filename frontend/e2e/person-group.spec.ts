import { readdirSync, readFileSync } from "node:fs";

import { type Browser, expect, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor, publishDraft } from "./editing.ts";

// Issues #199 and #200 (docs/pattern-ranking.md, Wave 3 items 11 and 12): birth and death,
// formation and dissolution, each one date-and-place widget; the professional activity of a
// person or group; and group membership. Every person and group of the golden corpus is opened
// in the form with every section shown, gets an edit that changes nothing (a professional
// activity added and removed again), and is published: the published record is the corpus
// record. Then a person and a group are written by keyboard, in the shapes of the linked.art
// Actors page, and pass validation.

type Json = Record<string, unknown>;

const LEIDEN = "https://places.example.org/leiden";
const AMSTERDAM = "https://places.example.org/amsterdam";
const NEW_HAVEN = "https://places.example.org/new-haven";
const GUILD = "https://groups.example.org/guild-of-st-luke";
const YALE = "https://groups.example.org/yale";
const TRUMBULL = "https://people.example.org/john-trumbull";
const EDTF = "http://id.loc.gov/datatypes/edtf";
const PROFESSIONAL = "http://vocab.getty.edu/aat/300393177";

const CORPUS = new URL("../../tests/corpus/", import.meta.url);

/** The corpus people and groups, by file. */
const ACTORS: [string, Json][] = ["institutional", "linkedart", "lux"].flatMap((dir) =>
  readdirSync(new URL(`${dir}/`, CORPUS))
    .filter((file) => file.endsWith(".json"))
    .map((file): [string, Json] => [
      `${dir}/${file}`,
      JSON.parse(readFileSync(new URL(`${dir}/${file}`, CORPUS), "utf8")) as Json,
    ])
    .filter(([, record]) => record.type === "Person" || record.type === "Group"),
);

/**
 * The people and groups the vendored schema refuses (`tests/corpus/KNOWN_FAILURES.md`): their
 * draft must survive the no-op edit, but publish refuses them before and after it.
 */
const SCHEMA_INVALID = new Set([
  "linkedart/group-0.json",
  "linkedart/group-14thc_italian-1.json",
  "linkedart/person-0.json",
  "linkedart/person-rembrandt-10.json",
  "linkedart/person-rembrandt-4.json",
  "lux/group-41310ca5-8137-45fe-ac2c-a6a04e2235f1.json",
  "lux/group-91803a28-6135-4564-ae16-c6658000d088.json",
  "lux/person-07cd63b8-4bd2-460a-b6cb-c8d5bd1d0b4f.json",
  "lux/person-2107305b-7a4c-4af8-9d02-7a75bb1b2a4e.json",
  "lux/person-252d23b3-b84f-4cc5-94ca-9e98928bea48.json",
  "lux/person-3c22919c-57e0-4cf0-84c3-0b4cd8a78572.json",
]);

async function createActor(browser: Browser, type: string, template: Json): Promise<string> {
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

/** Type an EDTF date into the date field `name` by keyboard. */
async function dateByKeyboard(page: Page, name: string, edtf: string): Promise<void> {
  await page.getByTestId("profile-form").getByLabel(name, { exact: true }).focus();
  await page.keyboard.type(edtf);
  await page.keyboard.press("Tab");
}

function year(begin: string, end: string, name: string): Json {
  return {
    type: "TimeSpan",
    begin_of_the_begin: begin,
    end_of_the_end: end,
    identified_by: [{ type: "Name", content: name, classified_as: [{ id: EDTF, type: "Type" }] }],
  };
}

test("the corpus has forty-two people and groups, eleven of them refused by the schema", () => {
  expect(ACTORS).toHaveLength(42);
  expect(ACTORS.filter(([file]) => SCHEMA_INVALID.has(file))).toHaveLength(11);
});

for (const [file, record] of ACTORS) {
  test(`corpus ${String(record.type)} ${file} survives open, a no-op edit and publish`, async ({
    browser,
  }) => {
    const id = await createActor(browser, String(record.type), record);
    const page = await (await browser.newContext()).newPage();
    await openEditor(page, id);
    await showAllDetails(page);
    await page.getByRole("button", { name: "Show JSON-LD" }).click();
    const before = await rawJsonld(page);
    const uri = String(before.id);

    // An edit that changes nothing: add a professional activity, then remove it.
    const slot = page.getByRole("group", { name: "Professional Activity", exact: true });
    // Count the record's activities, not the entries: the form may not show them all yet.
    const count = Array.isArray(record.carried_out) ? record.carried_out.length : 0;
    await expect(slot.getByTestId("professional-activity-entry")).toHaveCount(count);
    await slot.getByRole("button", { name: "Add professional activity" }).click();
    const added = `Professional activity ${String(count + 1)}`;
    await slot.getByRole("button", { name: `Remove ${added}`, exact: true }).click();
    await expect(slot.getByTestId("professional-activity-entry")).toHaveCount(count);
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

test("a person's life, career and membership are written by keyboard as linked.art models them", async ({
  browser,
}) => {
  const id = await createActor(browser, "Person", {
    identified_by: [{ type: "Name", content: `Rembrandt ${String(Date.now())}` }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");

  // Birth and death are one widget each, in the Life section, not behind "Add details".
  await expect(form.getByRole("group", { name: "Birth", exact: true })).toBeVisible();
  await dateByKeyboard(page, "Date (Birth)", "1606-07-15");
  await linkByKeyboard(page, "Place (Birth)", LEIDEN, "Place");
  await dateByKeyboard(page, "Date (Death)", "1669-10-04");
  await linkByKeyboard(page, "Place (Death)", AMSTERDAM, "Place");

  // Professional activity and membership, in Career and Membership.
  const activity = form.getByRole("group", { name: "Professional Activity", exact: true });
  await activity.getByRole("button", { name: "Add professional activity" }).focus();
  await page.keyboard.press("Enter");
  await dateByKeyboard(page, "Active (Professional activity 1)", "1631/1669");
  await linkByKeyboard(page, "Active in (Professional activity 1)", AMSTERDAM, "Place");
  await linkByKeyboard(page, "Member Of", GUILD, "Group");

  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const {
      born,
      died,
      carried_out: carriedOut,
      member_of: memberOf,
    } = content(draft, String(draft.id));
    expect({ born, died, carriedOut, memberOf }).toEqual({
      born: {
        type: "Birth",
        timespan: year("1606-07-15T00:00:00Z", "1606-07-15T23:59:59Z", "1606-07-15"),
        took_place_at: [{ id: LEIDEN, type: "Place" }],
      },
      died: {
        type: "Death",
        timespan: year("1669-10-04T00:00:00Z", "1669-10-04T23:59:59Z", "1669-10-04"),
        took_place_at: [{ id: AMSTERDAM, type: "Place" }],
      },
      carriedOut: [
        {
          type: "Activity",
          classified_as: [{ id: PROFESSIONAL, type: "Type" }],
          timespan: year("1631-01-01T00:00:00Z", "1669-12-31T23:59:59Z", "1631/1669"),
          took_place_at: [{ id: AMSTERDAM, type: "Place" }],
        },
      ],
      memberOf: [{ id: GUILD, type: "Group" }],
    });
  }).toPass({ timeout: 5_000 });

  // The draft is valid: the events pass the schema and the shapes.
  await expectValid(page, id);
  await page.context().close();
});

for (const type of ["Person", "Group"]) {
  test(`the ${type} profile with every section shown and an activity of each kind passes axe`, async ({
    browser,
  }) => {
    const id = await createActor(browser, type, {
      identified_by: [{ type: "Name", content: `${type} ${String(Date.now())}` }],
      carried_out: [
        { type: "Activity", classified_as: [{ id: PROFESSIONAL, type: "Type" }] },
        { type: "Activity" },
      ],
    });
    const page = await (await browser.newContext()).newPage();
    await openEditor(page, id);
    await showAllDetails(page);
    await expect(page.getByTestId("professional-activity-entry")).toHaveCount(2);
    await expectNoAxeViolations(page);
    await page.context().close();
  });
}

test("a group's formation, dissolution and membership are written by keyboard", async ({
  browser,
}) => {
  const id = await createActor(browser, "Group", {
    identified_by: [{ type: "Name", content: `Trumbull Gallery ${String(Date.now())}` }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);

  await dateByKeyboard(page, "Date (Formation)", "1832");
  await linkByKeyboard(page, "Place (Formation)", NEW_HAVEN, "Place");
  await linkByKeyboard(page, "Formed by (Formation)", TRUMBULL, "Person");
  await dateByKeyboard(page, "Date (Dissolution)", "1867");
  await linkByKeyboard(page, "Member Of", YALE, "Group");

  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const {
      formed_by: formedBy,
      dissolved_by: dissolvedBy,
      member_of: memberOf,
    } = content(draft, String(draft.id));
    expect({ formedBy, dissolvedBy, memberOf }).toEqual({
      formedBy: {
        type: "Formation",
        timespan: year("1832-01-01T00:00:00Z", "1832-12-31T23:59:59Z", "1832"),
        took_place_at: [{ id: NEW_HAVEN, type: "Place" }],
        carried_out_by: [{ id: TRUMBULL, type: "Person" }],
      },
      dissolvedBy: {
        type: "Dissolution",
        timespan: year("1867-01-01T00:00:00Z", "1867-12-31T23:59:59Z", "1867"),
      },
      memberOf: [{ id: YALE, type: "Group" }],
    });
  }).toPass({ timeout: 5_000 });

  await expectValid(page, id);
  await page.context().close();
});
