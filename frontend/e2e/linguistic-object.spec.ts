import { readdirSync, readFileSync } from "node:fs";

import { type Browser, expect, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor, publishDraft } from "./editing.ts";

// Issue #204: the LinguisticObject profile and the publication widget (docs/pattern-ranking.md,
// Wave 2 item 4). Every text of the golden corpus is opened in the form with every section
// shown, gets an edit that changes nothing (a publication added and removed again), and is
// published: the published record is the corpus record. Then a publication is written through
// the widget, by keyboard, in the shape the linked.art Document page gives.

type Json = Record<string, unknown>;

const AAT = "http://vocab.getty.edu/aat/";
const PUBLISHING = `${AAT}300054686`;
const ENGLISH = `${AAT}300388277`;
const EDTF = "http://id.loc.gov/datatypes/edtf";
const MEULENHOFF = "https://publishers.example.org/meulenhoff";
const AMSTERDAM = "https://places.example.org/amsterdam";

const CORPUS = new URL("../../tests/corpus/", import.meta.url);

/** The corpus records whose class is LinguisticObject, by file. */
const TEXTS: [string, Json][] = ["institutional", "linkedart", "lux"].flatMap((dir) =>
  readdirSync(new URL(`${dir}/`, CORPUS))
    .filter((file) => file.endsWith(".json"))
    .map((file): [string, Json] => [
      `${dir}/${file}`,
      JSON.parse(readFileSync(new URL(`${dir}/${file}`, CORPUS), "utf8")) as Json,
    ])
    .filter(([, record]) => record.type === "LinguisticObject"),
);

/**
 * The texts the vendored schema refuses (`tests/corpus/KNOWN_FAILURES.md`): their draft must
 * survive the no-op edit, but publish refuses them before and after it.
 */
const SCHEMA_INVALID = new Set([
  "institutional/yul-node-07e71913-f2be-479c-a388-65025173b4fb.json",
  "linkedart/text-0.json",
  "linkedart/text-koot_nightwatch-1.json",
  "lux/text-a76b91ea-b120-466f-bb38-973e1aa0221d.json",
]);

async function createText(browser: Browser, template: Json): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: { type: "LinguisticObject", template },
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

for (const [file, record] of TEXTS) {
  test(`corpus text ${file} survives open, a no-op edit and publish`, async ({ browser }) => {
    const id = await createText(browser, record);
    const page = await (await browser.newContext()).newPage();
    await openEditor(page, id);
    await showAllDetails(page);
    await page.getByRole("button", { name: "Show JSON-LD" }).click();
    const before = await rawJsonld(page);
    const uri = String(before.id);

    // An edit that changes nothing: add a publication, then remove it.
    const publication = page.getByRole("group", { name: "Publication", exact: true });
    const entries = publication.getByTestId("publication-entry");
    // Count the record's activities, not the entries: the form may not show them all yet.
    const usedFor: unknown[] = Array.isArray(record.used_for) ? record.used_for : [];
    const count = usedFor.filter((activity) => (activity as Json).type === "Activity").length;
    await expect(entries).toHaveCount(count);
    await publication.getByRole("button", { name: "Add publication" }).click();
    await expect(entries).toHaveCount(count + 1);
    await publication
      .getByRole("button", { name: `Remove Publication ${String(count + 1)}` })
      .click();
    await expect(entries).toHaveCount(count);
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

test("a publication is written by keyboard as linked.art models it", async ({ browser }) => {
  const id = await createText(browser, {
    identified_by: [{ type: "Name", content: `Koot ${String(Date.now())}` }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");
  const publication = form.getByRole("group", { name: "Publication", exact: true });

  // Keyboard only: "Add publication", then the publisher, the date and the place.
  await publication.getByRole("button", { name: "Add publication" }).focus();
  await page.keyboard.press("Enter");
  const entry = publication.getByTestId("publication-entry");
  await expect(entry).toHaveCount(1);
  // vocab:activity_types has more terms than pills: Publishing is a chip on its card.
  await expect(
    entry.getByRole("group", { name: "Type (Publication 1)" }).getByRole("button", {
      name: "Remove Publishing",
    }),
  ).toBeVisible();

  const publisher = entry.getByRole("combobox", {
    name: "Search to add to Publisher (Publication 1)",
  });
  await publisher.focus();
  await page.keyboard.type(MEULENHOFF);
  await expect(page.getByRole("option", { name: `Link to ${MEULENHOFF} as Group` })).toBeVisible();
  await page.keyboard.press("ArrowDown");
  // The options are Person, then Group.
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(entry.getByRole("button", { name: `Remove ${MEULENHOFF}` })).toBeVisible();

  await entry.getByLabel("Date (Publication 1)").focus();
  await page.keyboard.type("1969");
  await page.keyboard.press("Tab");

  const place = entry.getByRole("combobox", { name: "Search to add to Place (Publication 1)" });
  await place.focus();
  await page.keyboard.type(AMSTERDAM);
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(entry.getByRole("button", { name: `Remove ${AMSTERDAM}` })).toBeVisible();

  // The text's language, from the AAT table by name.
  const languages = form.getByRole("group", { name: "Languages" });
  await languages.getByLabel("Language to add to Languages").selectOption({ label: "English" });
  await languages.getByRole("button", { name: "Add to Languages" }).press("Enter");
  await expect(languages.getByRole("button", { name: "Remove English" })).toBeVisible();

  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const { used_for: usedFor, language } = content(draft, String(draft.id));
    expect({ used_for: usedFor, language }).toEqual({
      used_for: [
        {
          type: "Activity",
          classified_as: [{ id: PUBLISHING, type: "Type" }],
          carried_out_by: [{ id: MEULENHOFF, type: "Group" }],
          timespan: {
            type: "TimeSpan",
            begin_of_the_begin: "1969-01-01T00:00:00Z",
            end_of_the_end: "1969-12-31T23:59:59Z",
            identified_by: [
              { type: "Name", content: "1969", classified_as: [{ id: EDTF, type: "Type" }] },
            ],
          },
          took_place_at: [{ id: AMSTERDAM, type: "Place" }],
        },
      ],
      language: [{ id: ENGLISH, type: "Language" }],
    });
  }).toPass({ timeout: 5_000 });

  // The draft is valid: the publication passes the schema and the shapes.
  const validated = await page.request.post(`/api/records/${id}/draft/validate`);
  const result = (await validated.json()) as { ok: boolean; items: { code: string }[] };
  expect(result.ok, JSON.stringify(result.items)).toBe(true);
  await page.context().close();
});

test("the text profile with every section shown passes axe", async ({ browser }) => {
  const [, koot] = TEXTS.find(([file]) => file.endsWith("text-0.json")) ?? ["", {}];
  const id = await createText(browser, koot);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  await showAllDetails(page);
  await expect(page.getByTestId("publication-entry")).toHaveCount(1);
  await expectNoAxeViolations(page);
  await page.context().close();
});
