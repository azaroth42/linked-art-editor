import { readdirSync, readFileSync } from "node:fs";

import { type Browser, expect, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, openEditor, openTool, publishDraft } from "./editing.ts";

// Issue #209: the provenance event (docs/pattern-ranking.md, Wave 3 item 8), an Activity record
// classified as Provenance Activity whose parts are acquisitions, payments and transfers of
// custody. Every provenance activity of the golden corpus is opened in the Activity form with
// every section shown, gets an edit that changes nothing (an acquisition added and removed
// again), and is published: the published record is the corpus record. Every other activity
// opens in the same form unchanged. Then an acquisition with a payment is written by keyboard as
// the linked.art Acquisition page models it, and an object's "New provenance event for this
// object" creates an event whose acquisition is of the object.

type Json = Record<string, unknown>;

const AAT = "http://vocab.getty.edu/aat/";
const PROVENANCE = `${AAT}300055863`;
const FRANCS = `${AAT}300412016`;
const EDTF = "http://id.loc.gov/datatypes/edtf";
const SPRING = "https://linked.art/example/object/spring";
const MANET = "https://linked.art/example/person/manet";
const PROUST = "https://linked.art/example/person/proust";

const CORPUS = new URL("../../tests/corpus/", import.meta.url);

/** The corpus records whose class is Activity, by file. */
const ACTIVITIES: [string, Json][] = ["institutional", "linkedart", "lux"].flatMap((dir) =>
  readdirSync(new URL(`${dir}/`, CORPUS))
    .filter((file) => file.endsWith(".json"))
    .map((file): [string, Json] => [
      `${dir}/${file}`,
      JSON.parse(readFileSync(new URL(`${dir}/${file}`, CORPUS), "utf8")) as Json,
    ])
    .filter(([, record]) => record.type === "Activity"),
);

function isProvenance(record: Json): boolean {
  const types = Array.isArray(record.classified_as) ? record.classified_as : [];
  return types.some((type) => (type as Json).id === PROVENANCE);
}

const PROVENANCE_EVENTS = ACTIVITIES.filter(([, record]) => isProvenance(record));
const OTHER_ACTIVITIES = ACTIVITIES.filter(([, record]) => !isProvenance(record));

/**
 * The activities the vendored schema refuses (`tests/corpus/KNOWN_FAILURES.md`): their draft
 * must survive opening (and the no-op edit), but publish refuses them.
 */
const SCHEMA_INVALID = new Set([
  "linkedart/activity-exha-1.json",
  "linkedart/activity-exhb-1.json",
  "linkedart/event-0.json",
  "linkedart/event-1.json",
  "linkedart/event-christies_24477-1.json",
  "linkedart/event-christies_24477_16-1.json",
  "linkedart/provenance-1.json",
  "linkedart/provenance-2.json",
  "linkedart/provenance-3.json",
  "linkedart/provenance-4.json",
  "linkedart/provenance-5.json",
  "linkedart/provenance-coffin_promise-1.json",
  "linkedart/provenance-fixme-1.json",
  "linkedart/provenance-nuveen_commission-1.json",
  "linkedart/provenance-sharp_sale-1.json",
  "linkedart/provenance-transfer-1.json",
  "linkedart/provenance-unknown_faure-1.json",
  "linkedart/provenance-yuag_stora-1.json",
  "lux/activity-efeb56f7-9a98-449d-9234-375555814114.json",
]);

async function createActivity(browser: Browser, template: Json): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: { type: "Activity", template },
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

/** Validate the draft; publish it if it is valid, and check the published record is `record`. */
async function publishUnchanged(
  page: Page,
  id: string,
  uri: string,
  file: string,
  record: Json,
): Promise<void> {
  const valid = !SCHEMA_INVALID.has(file);
  // The server may still have the acquisition just removed in the browser: ask until it does not.
  await expect(async () => {
    const validated = await page.request.post(`/api/records/${id}/draft/validate`);
    expect(validated.status()).toBe(200);
    const { ok, items } = (await validated.json()) as { ok: boolean; items: { code: string }[] };
    expect(ok, JSON.stringify(items)).toBe(valid);
  }).toPass({ timeout: 5_000 });
  if (valid) {
    await publishDraft(page, "No change", 1);
    const published = await page.request.get(`/api/records/${id}`);
    expect(published.status()).toBe(200);
    const body = (await published.json()) as Json;
    expect(content(body, uri)).toEqual(content(record, String(record.id)));
  }
}

test("the corpus has twenty-six provenance events and fifteen other activities", () => {
  expect(PROVENANCE_EVENTS).toHaveLength(26);
  expect(OTHER_ACTIVITIES).toHaveLength(15);
});

for (const [file, record] of PROVENANCE_EVENTS) {
  test(`corpus provenance event ${file} survives open, a no-op edit and publish`, async ({
    browser,
  }) => {
    const id = await createActivity(browser, record);
    const page = await (await browser.newContext()).newPage();
    await openEditor(page, id);
    await showAllDetails(page);
    await page.getByRole("button", { name: "Show JSON-LD" }).click();
    const before = await rawJsonld(page);
    const uri = String(before.id);
    expect(content(before, uri)).toEqual(content(record, String(record.id)));

    // An edit that changes nothing: add an acquisition, then remove it.
    const parts = page.getByRole("group", {
      name: "Acquisitions, Payments and Transfers of Custody",
      exact: true,
    });
    const all = Array.isArray(record.part) ? (record.part as Json[]) : [];
    const count = all.filter((part) => part.type === "Acquisition").length;
    const remove = parts.getByRole("button", { name: /^Remove Acquisition \d+$/ });
    await expect(remove).toHaveCount(count);
    await parts.getByRole("button", { name: "Add acquisition" }).click();
    await expect(remove).toHaveCount(count + 1);
    await parts.getByRole("button", { name: `Remove Acquisition ${String(count + 1)}` }).click();
    await expect(remove).toHaveCount(count);
    await expect(async () => {
      expect(await rawJsonld(page)).toEqual(before);
    }).toPass({ timeout: 5_000 });

    await publishUnchanged(page, id, uri, file, record);
    await page.context().close();
  });
}

for (const [file, record] of OTHER_ACTIVITIES) {
  test(`corpus activity ${file} opens in the Activity form unchanged`, async ({ browser }) => {
    const id = await createActivity(browser, record);
    const page = await (await browser.newContext()).newPage();
    await openEditor(page, id);
    await showAllDetails(page);
    // Not a provenance event: its parts are not offered, the type is.
    await expect(page.getByRole("button", { name: "Make this a provenance event" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Add acquisition" })).toHaveCount(0);
    await page.getByRole("button", { name: "Show JSON-LD" }).click();
    const before = await rawJsonld(page);
    const uri = String(before.id);
    expect(content(before, uri)).toEqual(content(record, String(record.id)));
    await publishUnchanged(page, id, uri, file, record);
    await page.context().close();
  });
}

test("an acquisition with a payment is written by keyboard as linked.art models it", async ({
  browser,
}) => {
  const id = await createActivity(browser, {
    identified_by: [{ type: "Name", content: `Purchase of Spring ${String(Date.now())}` }],
    classified_as: [{ id: PROVENANCE, type: "Type" }],
  });
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");
  const parts = form.getByRole("group", {
    name: "Acquisitions, Payments and Transfers of Custody",
    exact: true,
  });

  /** Link `uri` in the reference field `field`, as the `nth` class of the field. */
  const link = async (field: string, uri: string, recordClass: string, nth: number) => {
    await parts.getByRole("combobox", { name: `Search to add to ${field}` }).focus();
    await page.keyboard.type(uri);
    await expect(
      page.getByRole("option", { name: `Link to ${uri} as ${recordClass}` }),
    ).toBeVisible();
    for (let step = 0; step < nth; step += 1) {
      await page.keyboard.press("ArrowDown");
    }
    await page.keyboard.press("Enter");
    await expect(
      parts.getByRole("group", { name: field }).getByRole("button", { name: `Remove ${uri}` }),
    ).toBeVisible();
  };

  // Keyboard only: "Add acquisition", its object, from and to; Person is the first class.
  await parts.getByRole("button", { name: "Add acquisition" }).focus();
  await page.keyboard.press("Enter");
  await link("Object (Acquisition 1)", SPRING, "Human-Made Object", 1);
  await link("Ownership from (Acquisition 1)", MANET, "Person", 1);
  await link("Ownership to (Acquisition 1)", PROUST, "Person", 1);

  // "Add payment", its amount and currency, who paid whom.
  await parts.getByRole("button", { name: "Add payment" }).focus();
  await page.keyboard.press("Enter");
  await parts.getByRole("textbox", { name: "Amount (Payment 1)" }).focus();
  await page.keyboard.type("3000");
  await parts.getByLabel("Currency (Payment 1)").selectOption({ label: "French Francs" });
  await link("Paid by (Payment 1)", PROUST, "Person", 1);
  await link("Paid to (Payment 1)", MANET, "Person", 1);

  // The event's date.
  await form.getByLabel("Date", { exact: true }).focus();
  await page.keyboard.type("1881/1883");
  await page.keyboard.press("Tab");

  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    const { part, timespan } = content(draft, String(draft.id));
    expect({ part, timespan }).toEqual({
      part: [
        {
          type: "Acquisition",
          transferred_title_of: [{ id: SPRING, type: "HumanMadeObject" }],
          transferred_title_from: [{ id: MANET, type: "Person" }],
          transferred_title_to: [{ id: PROUST, type: "Person" }],
        },
        {
          type: "Payment",
          paid_amount: {
            type: "MonetaryAmount",
            value: 3000,
            currency: { id: FRANCS, type: "Currency" },
          },
          paid_from: [{ id: PROUST, type: "Person" }],
          paid_to: [{ id: MANET, type: "Person" }],
        },
      ],
      timespan: {
        type: "TimeSpan",
        begin_of_the_begin: "1881-01-01T00:00:00Z",
        end_of_the_end: "1883-12-31T23:59:59Z",
        identified_by: [
          { type: "Name", content: "1881/1883", classified_as: [{ id: EDTF, type: "Type" }] },
        ],
      },
    });
  }).toPass({ timeout: 5_000 });

  // The draft is valid: the parts pass provenance.json and the shapes.
  await expect
    .poll(async () => {
      const validated = await page.request.post(`/api/records/${id}/draft/validate`);
      const result = (await validated.json()) as { ok: boolean; items: { code: string }[] };
      return result.ok ? "ok" : JSON.stringify(result.items);
    })
    .toBe("ok");
  // The browser check uses provenance.json too: no finding about `part`.
  await openTool(page, "Checks and diagram");
  await expect(
    page.getByText("No structural problems. Validate to run every check."),
  ).toBeVisible();
  await page.context().close();
});

test("an object's New provenance event opens an event whose acquisition is of the object", async ({
  browser,
}) => {
  const title = `Spring ${String(Date.now())}`;
  const id = await createRecord(browser, title);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const panel = page.getByTestId("object-provenance");
  await expect(panel.getByRole("button", { name: "Provenance", exact: true })).toBeVisible();
  await panel.getByRole("button", { name: "New provenance event for this object" }).focus();
  await page.keyboard.press("Enter");

  // The new event opens in the Activity form, its acquisition of the object filled in.
  await expect(page).not.toHaveURL(new RegExp(`/edit/${id}$`));
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  const parts = page.getByRole("group", {
    name: "Acquisitions, Payments and Transfers of Custody",
    exact: true,
  });
  await expect(
    parts
      .getByRole("group", { name: "Object (Acquisition 1)" })
      .getByRole("button", { name: `Remove ${title}` }),
  ).toBeVisible();
  await expectNoAxeViolations(page);
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const draft = await rawJsonld(page);
    expect(draft.type).toBe("Activity");
    expect(draft.classified_as).toEqual([
      { id: PROVENANCE, type: "Type", _label: "Provenance Activity" },
    ]);
    const [acquisition] = (draft.part ?? []) as Json[];
    const [object] = (acquisition?.transferred_title_of ?? []) as Json[];
    expect(object?.type).toBe("HumanMadeObject");
    expect(String(object?.id)).toMatch(new RegExp(`/${id}$`));
  }).toPass({ timeout: 5_000 });
  await page.context().close();
});

test("the activity profile with every section shown passes axe", async ({ browser }) => {
  const [, manet] = PROVENANCE_EVENTS.find(([file]) => file.endsWith("manet_proust-1.json")) ?? [
    "",
    {},
  ];
  const id = await createActivity(browser, manet);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  await showAllDetails(page);
  await expect(page.getByTestId("provenance-part")).toHaveCount(2);
  await expectNoAxeViolations(page);
  await page.context().close();
});
