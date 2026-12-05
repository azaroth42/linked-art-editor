import { expect, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";

// Step 2.19: the Backups page against the real API, whose LAE_BACKUP_COMMAND is a stand-in for
// pgBackRest (playwright.config.ts). A backup is requested with the keyboard and its row is
// followed until it succeeds. The restore check needs a real restore and is left to the backend
// tests (tests/backup/test_jobs.py), which start and remove a real scratch cluster.

test.describe.configure({ mode: "serial" });

const PATH = "/admin/backups";

test("the Backups page has no axe violations", async ({ page }) => {
  await login(page, PATH);
  await expect(page.getByRole("heading", { level: 1, name: "Backups" })).toBeVisible();
  await expect(page).toHaveTitle("Backups – Laertes");
  await expect(page.getByRole("form", { name: "Back up now" })).toBeVisible();
  await expect(page.getByRole("form", { name: "Check the newest backup" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toContainText("Backups");
  await expectNoAxeViolations(page);
});

test("a backup is requested with the keyboard and succeeds", async ({ page }) => {
  const reason = `e2e backup ${Math.random().toString(36).slice(2, 10)}`;
  await login(page, PATH);
  const form = page.getByRole("form", { name: "Back up now" });
  await form.getByLabel("Reason").focus();
  await page.keyboard.type(reason);
  await form.getByLabel("Backup type").selectOption("full");
  await form.getByRole("button", { name: "Start backup" }).focus();
  await page.keyboard.press("Enter");
  await expect(form.getByRole("status")).toContainText("The backup has started.");

  const row = page.getByRole("row").filter({ hasText: reason });
  await expect(row.getByTestId("backup-status")).toHaveText("Succeeded", { timeout: 30_000 });
  await expect(row).toContainText("Backup on request");
  await expect(row).toContainText("sha256:");

  const show = row.getByRole("button", { name: "Show log" });
  await show.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("backup-log")).toContainText("completed successfully");
  await expectNoAxeViolations(page);
});
