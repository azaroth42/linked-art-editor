import { type Browser, expect, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor } from "./editing.ts";

// Issues #239 and #240: an identifier with the institution that assigned it, and a dimension
// with the part measured and the record's Dimensions statement. Both survive a reload.

const AAT = "http://vocab.getty.edu/aat/";
const ACCESSION = `${AAT}300312355`;
const HEIGHT = `${AAT}300055644`;
const CENTIMETERS = `${AAT}300379098`;
const SHEET = `${AAT}300189648`;
const DIMENSION_STATEMENT = `${AAT}300435430`;
const MUSEUM = "https://museums.example.org/yuag";

interface Reference {
  id: string;
  type?: string;
}
interface Assignment {
  type: string;
  carried_out_by?: Reference[];
  classified_as?: Reference[];
}
interface Draft {
  identified_by: { type: string; content: string; assigned_by?: Assignment[] }[];
  dimension: { value: number; assigned_by?: Assignment[] }[];
  referred_to_by?: { content: string; classified_as: Reference[] }[];
}

async function createRecord(browser: Browser, title: string): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: {
      type: "HumanMadeObject",
      template: {
        identified_by: [
          { type: "Name", content: title },
          {
            type: "Identifier",
            content: "1991.77.3",
            classified_as: [{ id: ACCESSION, type: "Type", _label: "Accession Number" }],
          },
        ],
        dimension: [
          {
            type: "Dimension",
            value: 33.5,
            classified_as: [{ id: HEIGHT, type: "Type", _label: "Height" }],
            unit: { id: CENTIMETERS, type: "MeasurementUnit", _label: "centimeters" },
          },
        ],
      },
    },
  });
  expect(response.status()).toBe(201);
  const created = (await response.json()) as { id: string };
  await context.close();
  return created.id;
}

/** The record in the raw JSON-LD inspector (the editor's live draft). */
async function draft(page: Page): Promise<Draft> {
  return JSON.parse((await page.getByTestId("raw-jsonld").textContent()) ?? "{}") as Draft;
}

test("an identifier's assigner and a dimension's part measured survive a reload", async ({
  browser,
}) => {
  const id = await createRecord(browser, `Identifier and dimension ${String(Date.now())}`);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");

  // Assigned by: keyboard only, through "Link to … as Group".
  const assigner = form.getByRole("combobox", {
    name: "Search to add to Assigned by (Identifiers 1)",
  });
  await assigner.fill(MUSEUM);
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(form.getByRole("button", { name: `Remove ${MUSEUM}` })).toBeVisible();

  // Part measured, and a Dimensions statement.
  await form.getByRole("combobox", { name: "Part measured (Dimensions 1)" }).selectOption("Sheet");
  await form.getByRole("button", { name: "Add to Dimensions statement" }).click();
  await form.getByRole("textbox", { name: "Dimensions statement 1" }).fill("33.5 × 23.2 cm");
  await expectNoAxeViolations(page);

  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const record = await draft(page);
    const identifier = record.identified_by.find((node) => node.type === "Identifier");
    expect(identifier?.assigned_by?.map((a) => a.carried_out_by?.map((r) => r.id))).toEqual([
      [MUSEUM],
    ]);
    expect(record.dimension[0]?.assigned_by?.map((a) => a.classified_as?.map((r) => r.id))).toEqual(
      [[SHEET]],
    );
    const statement = record.referred_to_by?.[0];
    expect(statement?.content).toBe("33.5 × 23.2 cm");
    expect(statement?.classified_as.map((type) => type.id)).toEqual([DIMENSION_STATEMENT]);
  }).toPass({ timeout: 10_000 });

  await page.reload();
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  const reloaded = page.getByTestId("profile-form");
  await expect(reloaded.getByRole("button", { name: `Remove ${MUSEUM}` })).toBeVisible();
  await expect(
    reloaded.getByRole("combobox", { name: "Part measured (Dimensions 1)" }),
  ).toHaveValue(SHEET);
  await expect(reloaded.getByRole("textbox", { name: "Dimensions statement 1" })).toHaveValue(
    "33.5 × 23.2 cm",
  );

  // Clearing both removes the assignments.
  await reloaded.getByRole("button", { name: `Remove ${MUSEUM}` }).click();
  await reloaded.getByRole("combobox", { name: "Part measured (Dimensions 1)" }).selectOption("");
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  await expect(async () => {
    const record = await draft(page);
    const identifier = record.identified_by.find((node) => node.type === "Identifier");
    expect(identifier?.assigned_by).toBeUndefined();
    expect(record.dimension[0]?.assigned_by).toBeUndefined();
  }).toPass({ timeout: 10_000 });
  await page.context().close();
});
