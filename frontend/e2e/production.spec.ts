import { expect, type Locator, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, openEditor } from "./editing.ts";

// Issue #236: the production widget. Every contributor is a `part` of the production with a
// role from `vocab:production_roles`; two artists with roles survive a reload. (Editing a record
// of the old shape, `produced_by.carried_out_by`, is in editor.spec.ts on the Mona Lisa.)

const AAT = "http://vocab.getty.edu/aat/";
const ARTIST = `${AAT}300025103`;
const PRINTMAKER = `${AAT}300025164`;
const REMBRANDT = "https://artists.example.org/rembrandt";
const SASKIA = "https://artists.example.org/saskia";

interface Part {
  type: string;
  classified_as?: { id: string }[];
  carried_out_by?: { id: string; type: string }[];
}

/** The production in the raw JSON-LD inspector (the editor's live draft). */
async function draftProduction(page: Page): Promise<{ part?: Part[]; carried_out_by?: unknown }> {
  const text = (await page.getByTestId("raw-jsonld").textContent()) ?? "{}";
  const record = JSON.parse(text) as { produced_by?: { part?: Part[] } };
  return record.produced_by ?? {};
}

/** Pick a role from `vocab:production_roles` (more terms than pills: a term search). */
async function pickRole(contributor: Locator, page: Page, name: string, role: string) {
  const card = contributor.getByRole("group", { name: `Role (${name})` });
  await card.getByRole("combobox", { name: `Search terms for Role (${name})` }).fill(role);
  await page.getByRole("option", { name: role, exact: true }).click();
  await expect(card.getByRole("button", { name: `Remove ${role}` })).toBeVisible();
}

/** Add `uri` as a Person through "Link to … as Person" in the contributor's agent field. */
async function linkPerson(contributor: Locator, page: Page, name: string, uri: string) {
  const field = contributor.getByRole("combobox", {
    name: `Search to add to Person or group (${name})`,
  });
  await field.fill(uri);
  await page.getByRole("option", { name: `Link to ${uri} as Person` }).click();
  await expect(contributor.getByRole("button", { name: `Remove ${uri}` })).toBeVisible();
}

test("two artists with roles are written as parts and survive a reload", async ({ browser }) => {
  const id = await createRecord(browser, `Production ${String(Date.now())}`);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  const form = page.getByTestId("profile-form");
  const contributors = form.getByRole("group", { name: "Contributors (Production)" });
  const add = contributors.getByRole("button", { name: "Add to Contributors (Production)" });

  // Keyboard: "Add" twice. Each time the focus moves into the new contributor (issue #383), so
  // the button is gone back to for the second.
  await add.focus();
  await page.keyboard.press("Enter");
  await expect(contributors.getByTestId("contributor")).toHaveCount(1);
  await expect(contributors.getByTestId("contributor").locator(":focus")).toHaveCount(1);
  await page.keyboard.press("Escape");
  await add.focus();
  await page.keyboard.press("Enter");
  await expect(contributors.getByTestId("contributor")).toHaveCount(2);
  await page.keyboard.press("Escape");

  const first = contributors.getByTestId("contributor").nth(0);
  const second = contributors.getByTestId("contributor").nth(1);
  await pickRole(first, page, "Contributor 1", "Artist");
  await pickRole(second, page, "Contributor 2", "Printmaker");
  await linkPerson(first, page, "Contributor 1", REMBRANDT);
  await linkPerson(second, page, "Contributor 2", SASKIA);
  await expectNoAxeViolations(page);

  // The draft has both parts, each a Production with its role and agent.
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  const expected = [
    { role: ARTIST, agent: REMBRANDT },
    { role: PRINTMAKER, agent: SASKIA },
  ];
  await expect(async () => {
    const production = await draftProduction(page);
    expect(production.carried_out_by).toBeUndefined();
    const parts = production.part ?? [];
    expect(
      parts.map((part) => ({
        type: part.type,
        role: part.classified_as?.map((role) => role.id),
        agent: part.carried_out_by?.map((agent) => agent.id),
      })),
    ).toEqual(
      expected.map(({ role, agent }) => ({ type: "Production", role: [role], agent: [agent] })),
    );
  }).toPass({ timeout: 10_000 });

  await page.reload();
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  const reloaded = page.getByTestId("profile-form").getByTestId("contributor");
  await expect(reloaded).toHaveCount(2);
  for (const [index, { agent }] of expected.entries()) {
    const name = `Contributor ${String(index + 1)}`;
    const contributor = reloaded.nth(index);
    await expect(
      contributor
        .getByRole("group", { name: `Role (${name})` })
        .getByRole("button", { name: `Remove ${index === 0 ? "Artist" : "Printmaker"}` }),
    ).toBeVisible();
    await expect(contributor.getByRole("button", { name: `Remove ${agent}` })).toBeVisible();
  }
  await page.context().close();
});
