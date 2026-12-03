import { expect, type Page } from "@playwright/test";

import { E2E_DEV_USER } from "./devUser.ts";

/**
 * Log in as the dev user: with `LAE_DEV_USER` set on the API every request is that user, so the
 * login page forwards straight to `next` and the header names the user. The default is the landing
 * page, the search workbench (`/` redirects there).
 *
 * The forward is the app's own readiness signal: it happens once the bundle has run, the
 * translations have loaded, `GET /auth/me` has answered and the route of `next` has loaded. When
 * every worker starts at once that can take longer than an assertion's 5 s (issue #243), so the
 * helper waits for those events themselves, within the test's timeout, not for a fixed time.
 */
export async function login(page: Page, next = "/search"): Promise<void> {
  const me = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === "/auth/me" && response.request().method() === "GET",
  );
  await page.goto(`/login?${new URLSearchParams({ next }).toString()}`);
  expect((await me).status(), "GET /auth/me of the login page").toBe(200);
  await page.waitForURL((url) => `${url.pathname}${url.search}` === next);
  await expect(page).toHaveURL(next);
  await expect(page.getByTestId("current-user")).toContainText(E2E_DEV_USER.email);
}
