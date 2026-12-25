import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, openEditor, publishDraft } from "./editing.ts";

// Step 2.5: the Backlinks panel, the Delete button and the deleted state of the editor. The e2e
// stack has no QLever (CI never starts one), so the two answers that need it, the backlinks and
// the delete's referrer check, are given by the test (`page.route`); everything else is the real
// `lae api` and `crdt-ws`. The backend's own tests cover what those answers are.

const BACKLINKS = (id: string) => ({
  total: 1,
  predicates: [
    {
      predicate: "http://www.cidoc-crm.org/cidoc-crm/P14_carried_out_by",
      term: "carried_out_by",
      count: 1,
      items: [
        {
          uri: `http://localhost:8000/id/${id}`,
          id,
          type: "HumanMadeObject",
          label: "A referring object",
          path: "/identified_by/0/content",
        },
      ],
    },
  ],
});

test("a refused delete shows why, with the backlinks panel open", async ({ browser }) => {
  const id = await createRecord(browser, "Referenced vase");
  const referrer = await createRecord(browser, "Referring vase");
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  await publishDraft(page, "First version", 1);

  await page.route(`**/api/records/${id}/backlinks`, (route) =>
    route.fulfill({ json: BACKLINKS(referrer) }),
  );
  const recordPath = `/api/records/${id}`;
  await page.route(
    (url) => url.pathname === recordPath,
    (route) =>
      route.request().method() === "DELETE"
        ? route.fulfill({
            status: 409,
            json: {
              code: "LAE-REC-007",
              path: `/api/records/${id}`,
              params: {
                total: 1,
                records: [`http://localhost:8000/id/${referrer}`],
                vocabularies: [],
              },
            },
          })
        : route.fallback(),
  );

  const panel = page.getByTestId("backlinks");
  const toggle = panel.getByRole("button", { name: /What refers to this record/ });
  // References and comments is closed (issue #392); the refusal opens it, and the panel in it.
  const context = page
    .getByRole("group", { name: "Tools" })
    .getByRole("button", { name: "References and comments" });
  await expect(context).toHaveAttribute("aria-expanded", "false");
  await expect(panel).toBeHidden();
  await page.getByRole("button", { name: "Delete record" }).click();
  const dialog = page.getByRole("dialog", { name: "Delete this record?" });
  await expectNoAxeViolations(page);
  await dialog.getByRole("button", { name: "Delete", exact: true }).click();

  await expect(page.getByTestId("delete-refused")).toContainText("other records (1)");
  await expect(context).toHaveAttribute("aria-expanded", "true");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(panel.getByRole("heading", { name: "carried_out_by (1 record)" })).toBeVisible();
  const unlink = panel.getByRole("link", { name: "Unlink in A referring object" });
  await expect(unlink).toHaveAttribute(
    "href",
    `/edit/${referrer}?focus=${encodeURIComponent("/identified_by/0/content")}`,
  );
  await expect(unlink).toHaveAttribute("target", "_blank");
  await expectNoAxeViolations(page);

  // Unlink opens the referring record's editor at the referring field.
  const opened = page.context().waitForEvent("page");
  await unlink.click();
  const other = await opened;
  await expect(other.getByTestId("connection-status")).toHaveText(/^Connected/);
  await expect(
    other.getByTestId("profile-form").getByLabel("Title 1", { exact: true }),
  ).toBeFocused();
  await expectNoAxeViolations(other);
});

test("a deleted record opens in its deleted state", async ({ browser }) => {
  const id = await createRecord(browser, "Gone vase");
  const page = await (await browser.newContext()).newPage();
  const recordPath = `/api/records/${id}`;
  await page.route(
    (url) => url.pathname === recordPath,
    (route) =>
      route.request().method() === "GET"
        ? route.fulfill({
            status: 410,
            json: { code: "LAE-REC-002", path: `/api/records/${id}`, params: {} },
          })
        : route.fallback(),
  );
  await page.goto(`/login?${new URLSearchParams({ next: `/edit/${id}` }).toString()}`);
  await expect(page.getByTestId("deleted")).toHaveText(
    "This record has been deleted. Its history is kept.",
  );
  await expect(page.getByRole("link", { name: "Revision history" })).toBeVisible();
  await expect(page.getByTestId("connection-status")).toHaveCount(0);
  await expectNoAxeViolations(page);
});
