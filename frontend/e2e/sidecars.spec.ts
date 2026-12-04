import { expect, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";

// Step 2.14: the Sidecar Dataset Manager against the real API, as the e2e dev user (System Admin
// among its roles, e2e/devUser.ts). The load test uploads a one-place GeoNames file with a name
// no other spec uses and unloads it again, so the other specs never see it. There is no QLever
// in the e2e stack, so the load builds no graph (the manifest says so) but writes the labels.

test.describe.configure({ mode: "serial" });

const PATH = "/admin/sidecars";
const DATASETS = ["Getty AAT", "Getty ULAN", "Getty TGN", "Wikidata subset", "GeoNames"];

function onePlace(name: string): string {
  const id = `https://sws.geonames.org/${String(900_000_000 + Math.floor(Math.random() * 1e6))}`;
  return `${JSON.stringify({
    id,
    type: "Place",
    _label: name,
    identified_by: [{ type: "Name", content: name }],
    defined_by: "POINT(4.9 52.37)",
  })}\n`;
}

test("the Sidecar Dataset Manager lists every dataset and has no axe violations", async ({
  page,
}) => {
  await login(page, PATH);
  await expect(page.getByRole("heading", { level: 1, name: "Sidecar datasets" })).toBeVisible();
  await expect(page).toHaveTitle("Sidecar datasets – Laertes");
  const table = page.getByTestId("sidecar-table");
  for (const name of DATASETS) {
    await expect(table.getByRole("rowheader", { name })).toBeVisible();
  }
  await expect(page.getByRole("navigation", { name: "Main" })).toContainText("Sidecar datasets");
  await expectNoAxeViolations(page);
});

test("a version is loaded from an uploaded file with the keyboard, then unloaded", async ({
  page,
}) => {
  const suffix = Math.random().toString(36).slice(2, 10);
  const version = `e2e-${suffix}`;
  await login(page, PATH);
  const row = page.getByTestId("sidecar-geonames");
  const status = page.getByTestId("sidecar-status-geonames");
  await expect(status).toBeVisible();

  const open = row.getByRole("button", { name: "Load a version" });
  await open.focus();
  await page.keyboard.press("Enter");
  const form = page.getByRole("form", { name: "Load a version of GeoNames" });
  await expect(form).toBeVisible();
  await expectNoAxeViolations(page);

  await form.getByLabel("Version", { exact: true }).fill(version);
  await form.getByLabel("JSONL file to upload").setInputFiles({
    name: "places.jsonl",
    mimeType: "application/x-ndjson",
    buffer: Buffer.from(onePlace(`Zqsidecar ${suffix}`)),
  });
  const start = form.getByRole("button", { name: "Start loading" });
  await start.focus();
  await page.keyboard.press("Enter");

  await expect(row.getByRole("cell", { name: version })).toBeVisible({ timeout: 30_000 });
  await expect(status).toHaveText("Active");

  const unload = row.getByRole("button", { name: "Unload", exact: true });
  await unload.focus();
  await page.keyboard.press("Enter");
  await expect(row).toContainText("Unload GeoNames?");
  await row.getByRole("button", { name: "Unload now" }).click();
  await expect(status).toHaveText("Not loaded");
  await expect(row.getByRole("cell", { name: version })).toHaveCount(0);
});

test("a server path outside the sidecar directory is refused with its code's message", async ({
  page,
}) => {
  await login(page, PATH);
  const row = page.getByTestId("sidecar-wikidata");
  await row.getByRole("button", { name: "Load a version" }).click();
  const form = page.getByRole("form", { name: "Load a version of Wikidata subset" });
  await form.getByLabel("Version", { exact: true }).fill("e2e-refused");
  await form.getByLabel("Or a file on the server").fill("/etc/passwd");
  await form.getByRole("button", { name: "Start loading" }).click();
  await expect(form).toContainText("cannot be read, or is outside the sidecar directory");
});
