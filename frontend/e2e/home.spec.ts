import { expect, test } from "@playwright/test";

import { login } from "./auth.ts";
import { expectNoAxeViolations } from "./axe.ts";
import { E2E_DEV_USER } from "./devUser.ts";

test("the dev user lands on the search page and it has no axe violations", async ({ page }) => {
  await login(page);
  await expect(page.getByRole("heading", { level: 1, name: "Search" })).toBeVisible();
  await expect(page.getByTestId("current-user")).toHaveText(
    `Signed in as ${E2E_DEV_USER.email} (${new Intl.ListFormat("en", { type: "conjunction" }).format(E2E_DEV_USER.roles)})`,
  );
  await expect(page).toHaveTitle("Search – Laertes");
  await expectNoAxeViolations(page);
});

test("/ redirects to the search page", async ({ page }) => {
  await login(page);
  await page.goto("/");
  await expect(page).toHaveURL("/search");
  await expect(page.getByRole("heading", { level: 1, name: "Search" })).toBeVisible();
});

test("the API answers through the preview server's proxy as the dev user", async ({ page }) => {
  const response = await page.request.get("/auth/me");
  expect(response.status()).toBe(200);
  const me = (await response.json()) as { display_name: string; permissions: string[] };
  expect(me.display_name).toBe(E2E_DEV_USER.email);
  expect(me.permissions).toContain("publish");
});

test("the skip link moves keyboard focus to the main content", async ({ page }) => {
  await login(page);
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to main content" });
  await expect(skip).toBeFocused();
  await expect(skip).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("main")).toBeFocused();
});
