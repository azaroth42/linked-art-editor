import { readdirSync, readFileSync } from "node:fs";

import { type Browser, expect, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor, publishDraft } from "./editing.ts";

// Issues #198 and #206 (docs/pattern-ranking.md, Wave 2 items 5 and 7): the find spot or
// collecting event of an object, and the standard (IIIF) of its images and web pages. Every
// object of the golden corpus that has an encounter, an image or a web page is opened in the form
// with every section shown, gets an edit that changes nothing (a find spot added and removed
// again), and is published: the published record is the corpus record. Then a collecting event,
// a IIIF manifest and a IIIF image service are written by keyboard, in the shapes of the
// linked.art Production and Digital Integration pages.
//
// No request leaves the machine: `/api/introspect` is answered here (`page.route`) with what the
// server answers for a IIIF manifest (backend/tests/introspect/ covers the server side).

type Json = Record<string, unknown>;

const PLACE = "https://places.example.org/lance-creek";
const HATCHER = "https://people.example.org/john-bell-hatcher";
const EDTF = "http://id.loc.gov/datatypes/edtf";
const MANIFEST = "https://manifests.example.org/yuag/obj/12507";
const PRESENTATION_3 = "http://iiif.io/api/presentation/3/context.json";
const SERVICE = "https://iiif.example.org/iiif/3/45567";
const IMAGE_API = "http://iiif.io/api/image";

const CORPUS = new URL("../../tests/corpus/", import.meta.url);

/** The corpus objects with an encounter, an image or a web page, by file. */
const OBJECTS: [string, Json][] = ["institutional", "linkedart", "lux"].flatMap((dir) =>
  readdirSync(new URL(`${dir}/`, CORPUS))
    .filter((file) => file.endsWith(".json"))
    .map((file): [string, Json] => [
      `${dir}/${file}`,
      JSON.parse(readFileSync(new URL(`${dir}/${file}`, CORPUS), "utf8")) as Json,
    ])
    .filter(
      ([, record]) =>
        record.type === "HumanMadeObject" &&
        ["encountered_by", "representation", "subject_of"].some((key) => key in record),
    ),
);

/**
 * The objects the vendored schema refuses (`tests/corpus/KNOWN_FAILURES.md`): their draft must
 * survive the no-op edit, but publish refuses them before and after it. (`linkedart/object-7.json`
 * lacks only its root `_label`, which the editor derives, so it is valid as a draft.)
 */
const SCHEMA_INVALID = new Set([
  "institutional/yuag-obj-31619.json",
  "lux/object-6a76f826-54e7-4b94-8fee-f043b29bb2b8.json",
  "lux/object-9e77d0f8-b0ac-402c-bfe3-3b8121ae9f58.json",
  "lux/object-b7285efb-e100-43e1-ba55-6dde6ea4b556.json",
  "lux/object-c1b6648b-caf8-4a1f-b28d-43ce8c83a852.json",
]);

async function createObject(browser: Browser, template: Json): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: { type: "HumanMadeObject", template },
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

test("the corpus has fourteen objects with an encounter, an image or a web page", () => {
  expect(OBJECTS).toHaveLength(14);
  expect(OBJECTS.filter(([, record]) => "encountered_by" in record)).toHaveLength(1);
});

for (const [file, record] of OBJECTS) {
  test(`corpus object ${file} survives open, a no-op edit and publish`, async ({ browser }) => {
    const id = await createObject(browser, record);
    const page = await (await browser.newContext()).newPage();
    await openEditor(page, id);
    await showAllDetails(page);
    await page.getByRole("button", { name: "Show JSON-LD" }).click();
    const before = await rawJsonld(page);
    const uri = String(before.id);

    // An edit that changes nothing: add a find spot or collecting event, then remove it.
    const slot = page.getByRole("group", { name: "Find Spot or Collecting Event", exact: true });
    const remove = slot.getByRole("button", { name: /^Remove Find Spot or Collecting Event \d+$/ });
    // Count the record's encounters, not the buttons: the form may not show them all yet.
    const count = Array.isArray(record.encountered_by) ? record.encountered_by.length : 0;
    await expect(remove).toHaveCount(count);
    await slot.getByRole("button", { name: "Add find spot or collecting event" }).click();
    await expect(remove).toHaveCount(count + 1);
    await slot
      .getByRole("button", { name: `Remove Find Spot or Collecting Event ${String(count + 1)}` })
      .click();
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

test("a collecting event is written by keyboard as linked.art models a discovery", async ({
  browser,
}) => {
  const id = await createObject(browser, {
    identified_by: [{ type: "Name", content: `Torosaurus ${String(Date.now())}` }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");

  // The slot is in a section of its own, Discovery, next to Production; not behind "Add details".
  await expect(form.getByRole("region", { name: "Discovery" })).toBeVisible();
  const slot = form.getByRole("group", { name: "Find Spot or Collecting Event", exact: true });
  await slot.getByRole("button", { name: "Add find spot or collecting event" }).focus();
  await page.keyboard.press("Enter");
  const name = "Find Spot or Collecting Event 1";

  const findSpot = slot.getByRole("combobox", { name: `Search to add to Find spot (${name})` });
  await findSpot.focus();
  await page.keyboard.type(PLACE);
  await expect(page.getByRole("option", { name: `Link to ${PLACE} as Place` })).toBeVisible();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(slot.getByRole("button", { name: `Remove ${PLACE}` })).toBeVisible();

  const collector = slot.getByRole("combobox", {
    name: `Search to add to Found or collected by (${name})`,
  });
  await collector.focus();
  await page.keyboard.type(HATCHER);
  await expect(page.getByRole("option", { name: `Link to ${HATCHER} as Person` })).toBeVisible();
  // The options are Person, then Group.
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(slot.getByRole("button", { name: `Remove ${HATCHER}` })).toBeVisible();

  await slot.getByLabel(`Date (${name})`).focus();
  await page.keyboard.type("1891");
  await page.keyboard.press("Tab");

  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const { encountered_by: encounters } = content(draft, String(draft.id));
    expect(encounters).toEqual([
      {
        type: "Encounter",
        took_place_at: [{ id: PLACE, type: "Place" }],
        carried_out_by: [{ id: HATCHER, type: "Person" }],
        timespan: {
          type: "TimeSpan",
          begin_of_the_begin: "1891-01-01T00:00:00Z",
          end_of_the_end: "1891-12-31T23:59:59Z",
          identified_by: [
            { type: "Name", content: "1891", classified_as: [{ id: EDTF, type: "Type" }] },
          ],
        },
      },
    ]);
  }).toPass({ timeout: 5_000 });

  // The draft is valid: the encounter passes the schema and the shapes.
  await expectValid(page, id);
  await page.context().close();
});

test("a IIIF manifest and a IIIF image service get their standards", async ({ browser }) => {
  const id = await createObject(browser, {
    identified_by: [{ type: "Name", content: `Jeanne ${String(Date.now())}` }],
  });
  const page = await (await browser.newContext()).newPage();
  const lookups: string[] = [];
  await page.route("**/api/introspect", async (route) => {
    const { url } = route.request().postDataJSON() as { url: string };
    lookups.push(url);
    const object = {
      type: "DigitalObject",
      identified_by: [{ type: "Name", content: "Jeanne (Spring)" }],
      format: "application/ld+json",
      conforms_to: [{ id: PRESENTATION_3, type: "InformationObject" }],
      access_point: [{ id: url, type: "DigitalObject" }],
    };
    await route.fulfill({
      json: {
        kind: "iiif_manifest",
        url,
        final_url: url,
        content_type: "application/ld+json",
        title: "Jeanne (Spring)",
        suggested: "subject_of",
        fragments: {
          subject_of: { type: "LinguisticObject", digitally_carried_by: [object] },
          representation: { type: "VisualItem", digitally_shown_by: [object] },
        },
        reference_type: null,
      },
    });
  });
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");
  await form
    .locator('[data-section="digital"]')
    .getByRole("button", { name: "Add details" })
    .click();

  // A manifest's address typed into a web page entry: the lookup completes its standard.
  const pages = form.getByRole("group", { name: "Web Pages and Documents", exact: true });
  await pages.getByRole("button", { name: "Add to Web Pages and Documents" }).focus();
  await page.keyboard.press("Enter");
  const entry = "Web Pages and Documents 1";
  await expect(pages.getByRole("textbox", { name: `Web address of ${entry}` })).toBeFocused();
  await page.keyboard.type(MANIFEST);
  await page.keyboard.press("Enter");
  await expect(pages.getByRole("combobox", { name: `Standard of ${entry}` })).toHaveValue(
    PRESENTATION_3,
  );
  expect(lookups).toEqual([MANIFEST]);

  // An image's IIIF image service, typed with its info.json.
  const images = form.getByRole("group", { name: "Images", exact: true });
  await images.getByRole("button", { name: "Add to Images" }).focus();
  await page.keyboard.press("Enter");
  await images.getByRole("textbox", { name: "IIIF image service of Images 1" }).focus();
  await page.keyboard.type(`${SERVICE}/info.json`);
  await page.keyboard.press("Enter");
  await expect(images.getByRole("textbox", { name: "IIIF image service of Images 1" })).toHaveValue(
    SERVICE,
  );

  // Another standard by keyboard: "Other standard" opens its web address.
  const imageStandard = images.getByRole("combobox", { name: "Standard of Images 1" });
  await imageStandard.focus();
  await imageStandard.selectOption({ label: "Other standard (web address)" });
  await expect(
    images.getByRole("textbox", { name: "Web address of the standard of Images 1" }),
  ).toBeFocused();

  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const { subject_of: subjectOf, representation } = content(draft, String(draft.id));
    expect({ subjectOf, representation }).toEqual({
      subjectOf: [
        {
          type: "LinguisticObject",
          digitally_carried_by: [
            {
              type: "DigitalObject",
              access_point: [{ id: MANIFEST, type: "DigitalObject" }],
              identified_by: [{ type: "Name", content: "Jeanne (Spring)" }],
              format: "application/ld+json",
              conforms_to: [{ id: PRESENTATION_3, type: "InformationObject" }],
            },
          ],
        },
      ],
      representation: [
        {
          type: "VisualItem",
          digitally_shown_by: [
            {
              type: "DigitalObject",
              digitally_available_via: [
                {
                  type: "DigitalService",
                  access_point: [{ id: SERVICE, type: "DigitalObject" }],
                  conforms_to: [{ id: IMAGE_API, type: "InformationObject" }],
                },
              ],
            },
          ],
        },
      ],
    });
  }).toPass({ timeout: 5_000 });

  await expectValid(page, id);
  await page.context().close();
});
