import { expect, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";

// Step 2.17: the Health dashboard, the system settings and the maintenance notice. Maintenance
// mode itself is never switched on here: every spec shares one API, and it would refuse their
// publishes. The notice is driven by a mocked `/ws/system` instead (the backend tests cover the
// real switch: tests/api/test_admin_ops.py, tests/crdt/test_maintenance.py).

test("the Health dashboard shows its panels against the real API", async ({ page }) => {
  await login(page, "/admin/health");
  for (const name of ["PostgreSQL", "QLever", "Sync worker", "Rooms", "Background jobs"]) {
    await expect(page.getByRole("heading", { level: 2, name })).toBeVisible();
  }
  await expect(page.getByRole("rowheader", { name: "reap_drafts" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Health" })).toBeVisible();
});

// Step 2.18: the blue/green rebuild panel reads GET /api/admin/qlever. Nothing is requested here
// (a request would be the shared API's one rebuild; tests/sync/test_rebuild_process.py covers
// the endpoints).
test("the index rebuild panel shows the active index and has no axe violations", async ({
  page,
}) => {
  await login(page, "/admin/health");
  const heading = page.getByRole("heading", { level: 2, name: "Index rebuilds" });
  await expect(heading).toBeVisible();
  await expect(page.getByTestId("active-index")).toContainText(/Active index|No QLever/);
  await expect(page.getByRole("button", { name: "Rebuild now" })).toBeVisible();
  await expect(page.getByLabel("Reason (optional)")).toBeVisible();
  await expectNoAxeViolations(page);
});

test("a setting is saved with its version", async ({ page }) => {
  await login(page, "/admin/settings");
  const form = page.getByTestId("setting-qlever_rebuild_threshold");
  const field = form.getByLabel("QLever rebuild threshold (delta triples)");
  await expect(field).not.toHaveValue("");
  const current = await field.inputValue();
  // Saving the value it has changes nothing but the version (and writes an audit row).
  const saved = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/admin/settings/qlever_rebuild_threshold") &&
      response.request().method() === "PUT",
  );
  await form.getByRole("button", { name: "Save" }).click();
  const response = await saved;
  expect(response.status()).toBe(200);
  const body = (await response.json()) as { value: number; version: number };
  expect(body.value).toBe(Number(current));
  await expect(page.getByText(`Saved (version ${String(body.version)}).`)).toBeVisible();
  await expect(
    page.getByTestId("setting-qlever_rebuild_threshold").getByTestId("setting-version"),
  ).toContainText(`Version ${String(body.version)}`);
});

test("the maintenance notice appears on every page and has no axe violations", async ({ page }) => {
  const channel: { send?: (message: unknown) => void } = {};
  await page.routeWebSocket("**/ws/system", (ws) => {
    channel.send = (message) => ws.send(JSON.stringify(message));
    channel.send({
      type: "maintenance",
      payload: { maintenance_mode: false, maintenance_banner: {} },
    });
  });
  await login(page, "/search");
  await expect.poll(() => channel.send !== undefined).toBe(true);
  await expect(page.getByTestId("maintenance-notice")).toHaveCount(0);

  channel.send?.({
    type: "maintenance",
    payload: {
      maintenance_mode: true,
      maintenance_banner: { en: "Back at 14:00 UTC", fr: "Retour à 14 h UTC" },
    },
  });
  const notice = page.getByTestId("maintenance-notice");
  await expect(notice).toContainText("Maintenance: publishing and editing are paused.");
  await expect(notice).toContainText("Back at 14:00 UTC");
  await expectNoAxeViolations(page);

  await notice.getByRole("button", { name: "Dismiss" }).click();
  await expect(notice).toHaveCount(0);
  channel.send?.({
    type: "maintenance",
    payload: { maintenance_mode: false, maintenance_banner: {} },
  });
  await expect(page.getByTestId("maintenance-notice")).toHaveCount(0);
});
