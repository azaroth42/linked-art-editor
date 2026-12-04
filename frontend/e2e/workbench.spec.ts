import { type Browser, expect, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, openEditor } from "./editing.ts";

// Step 2.11: the Entity Workbench. A Person opened in the editor is in the Recent tab; pinned
// there, it is linked from another record by keyboard alone through "Link to slot…" as a
// contributor of the production (ADR-0051: a `part` carried out by the person), in one undo step.

interface Part {
  type: string;
  carried_out_by?: { id: string; type: string }[];
}

/** Create a `Person` named `name` through the API; returns its id and URI. */
async function createPerson(browser: Browser, name: string): Promise<{ id: string; uri: string }> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: { type: "Person", template: { identified_by: [{ type: "Name", content: name }] } },
  });
  expect(response.status()).toBe(201);
  const created = (await response.json()) as { id: string; uri: string };
  await context.close();
  return created;
}

/** The production's parts in the raw JSON-LD inspector (the editor's live draft). */
async function draftParts(page: Page): Promise<Part[]> {
  const text = (await page.getByTestId("raw-jsonld").textContent()) ?? "{}";
  const record = JSON.parse(text) as { produced_by?: { part?: Part[] } };
  return record.produced_by?.part ?? [];
}

/** Focus `locator` and press `key`: the keyboard-only way to use a control. */
async function press(page: Page, locator: ReturnType<Page["getByRole"]>, key = "Enter") {
  await locator.focus();
  await page.keyboard.press(key);
}

test("workbench: a pinned person is linked as a contributor by keyboard alone", async ({
  browser,
}) => {
  const stamp = String(Date.now());
  const name = `Workbench Person ${stamp}`;
  const person = await createPerson(browser, name);
  const objectId = await createRecord(browser, `Workbench Object ${stamp}`);
  const page = await (await browser.newContext()).newPage();

  // Opening the person puts it in Recent; pin it from there.
  await openEditor(page, person.id);
  await press(page, page.getByRole("button", { name: "Show Entity Workbench" }));
  const workbench = page.getByTestId("entity-workbench");
  await press(page, workbench.getByRole("tab", { name: "Pinned" }), "ArrowLeft");
  await expect(workbench.getByRole("tab", { name: "Recent" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  const pin = workbench.getByRole("button", { name: `Pin (${name})` });
  await press(page, pin);
  await expect(pin).toHaveAttribute("aria-pressed", "true");

  // In the object's editor the panel is still open, on the Pinned tab.
  await page.goto(`/edit/${objectId}`);
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  await expect(workbench.getByRole("tab", { name: "Pinned" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  const link = workbench.getByRole("button", { name: `Link to slot… (${name})` });
  await press(page, link);
  const menu = page.getByRole("menu", { name: `Slots for ${name}` });
  await expect(menu).toBeVisible();
  const contributors = menu.getByRole("menuitem", { name: "Contributors (Production)" });
  await expect(menu.getByRole("menuitem").first()).toBeFocused();
  while (!(await contributors.evaluate((element) => element === document.activeElement))) {
    await page.keyboard.press("ArrowDown");
  }
  await expectNoAxeViolations(page);
  await page.keyboard.press("Enter");

  await expect(menu).toBeHidden();
  await expect(link).toBeFocused();
  await expect(page.getByTestId("announcer")).toHaveText(
    `Linked ${name} to Contributors (Production).`,
  );
  const form = page.getByTestId("profile-form");
  const contributor = form.getByTestId("contributor");
  await expect(contributor).toHaveCount(1);
  await expect(contributor.getByRole("button", { name: `Remove ${name}` })).toBeVisible();
  await expectNoAxeViolations(page);

  await press(page, page.getByRole("button", { name: "Show JSON-LD" }));
  await expect(async () => {
    const parts = await draftParts(page);
    expect(parts.map((part) => part.carried_out_by?.map((agent) => agent.id))).toEqual([
      [person.uri],
    ]);
  }).toPass({ timeout: 10_000 });

  // Linking it again changes nothing.
  await press(page, link);
  while (!(await contributors.evaluate((element) => element === document.activeElement))) {
    await page.keyboard.press("ArrowDown");
  }
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("announcer")).toHaveText(
    `${name} is already in Contributors (Production).`,
  );
  await expect(contributor).toHaveCount(1);

  // One undo step takes the link back.
  await press(page, page.getByRole("button", { name: "Undo" }));
  await expect(contributor).toHaveCount(0);
  await page.context().close();
});

test("workbench: dragging a recent person onto the production adds a contributor", async ({
  browser,
}) => {
  const stamp = String(Date.now());
  const name = `Dragged Person ${stamp}`;
  const person = await createPerson(browser, name);
  const objectId = await createRecord(browser, `Drop Object ${stamp}`);
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, person.id);
  await page.getByRole("button", { name: "Show Entity Workbench" }).click();
  await page.goto(`/edit/${objectId}`);
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  // Before the drag: @dnd-kit swallows the clicks of the first 50 ms after a drop.
  await page.getByRole("button", { name: "Show JSON-LD" }).click();
  const workbench = page.getByTestId("entity-workbench");
  await workbench.getByRole("tab", { name: "Recent" }).click();
  const item = workbench.getByTestId("workbench-item").filter({ hasText: name });
  const grip = item.getByTestId("workbench-grip");
  const production = page.locator('[data-slot="production"]');
  const title = page.locator('[data-slot="title"]');

  // The slot and the grip on screen together (the panel stays in view as the page scrolls).
  await production.scrollIntoViewIfNeeded();
  await expect(grip).toBeInViewport();
  const from = await grip.boundingBox();
  if (from === null) {
    throw new Error("the grip is not visible");
  }
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
  await page.mouse.down();
  await page.mouse.move(from.x - 20, from.y + 20, { steps: 5 });
  // While dragging, the production takes the person and the title does not.
  await expect(production).toHaveAttribute("data-drop-valid", "true");
  await expect(title).toHaveAttribute("data-drop-valid", "false");
  const to = await production.boundingBox();
  if (to === null) {
    throw new Error("the production slot is not visible");
  }
  // Into the middle of the slot: near the window's edges the page would scroll by itself.
  await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 10 });
  await page.mouse.up();

  await expect(page.getByTestId("announcer")).toHaveText(
    `Linked ${name} to Contributors (Production).`,
  );
  await expect(production).not.toHaveAttribute("data-drop-valid");
  const contributor = page.getByTestId("profile-form").getByTestId("contributor");
  await expect(contributor).toHaveCount(1);
  await expect(contributor.getByRole("button", { name: `Remove ${name}` })).toBeVisible();
  await expect(async () => {
    const parts = await draftParts(page);
    expect(parts.map((part) => part.carried_out_by?.map((agent) => agent.id))).toEqual([
      [person.uri],
    ]);
  }).toPass({ timeout: 10_000 });
  await page.context().close();
});
