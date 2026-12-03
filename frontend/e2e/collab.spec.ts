import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import { type Browser, expect, type Locator, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { openEditor, publishDraft } from "./editing.ts";

// Step 1.22 (Phase 1 exit gate): three browser contexts edit one record through the real
// `crdt-ws` for 60 seconds, all at the same time: A extends the title, B toggles a material,
// C changes a dimension's value and toggles another material (so B and C write the same `made_of`
// array concurrently). Then A publishes. Nothing may be lost: the published JSON-LD holds every
// editor's last state, and it passes the corpus round-trip invariant (`scripts/check_roundtrip.py`,
// the oracle of `backend/tests/test_roundtrip.py`).

const SESSION_MS = 60_000;
const AAT = "http://vocab.getty.edu/aat/";
const CANVAS = `${AAT}300014078`;
const OIL_PAINT = `${AAT}300015050`;
const HEIGHT = `${AAT}300055644`;
const CENTIMETERS = `${AAT}300379098`;
const TITLE = "Collaboration vase";
const FIRST_VALUE = 10;

const BACKEND = fileURLToPath(new URL("../../backend", import.meta.url));
const ROUNDTRIP = fileURLToPath(new URL("../../scripts/check_roundtrip.py", import.meta.url));

interface Published {
  identified_by: { content: string }[];
  made_of?: { id: string }[];
  dimension: { value: number; unit: { id: string }; classified_as: { id: string }[] }[];
}

async function createRecord(browser: Browser): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: {
      type: "HumanMadeObject",
      template: {
        _label: TITLE,
        identified_by: [{ type: "Name", content: TITLE }],
        dimension: [
          {
            type: "Dimension",
            value: FIRST_VALUE,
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

async function openEditorPage(browser: Browser, id: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  return page;
}

const form = (page: Page) => page.getByTestId("profile-form");
const title = (page: Page) => form(page).getByLabel("Title 1", { exact: true });
const materials = (page: Page) => form(page).getByRole("group", { name: "Materials" });
/** The chip of material `name` (vocab:material is a rule set: chips and a term search). */
const material = (page: Page, name: string) =>
  materials(page).getByRole("button", { name: `Remove ${name}`, exact: true });
const dimensionValue = (page: Page) =>
  form(page).getByLabel("Value of Dimensions 1", { exact: true });

/** Run `step(1)`, `step(2)`, … until `deadline`; return how many steps ran. */
async function until(deadline: number, step: (n: number) => Promise<void>): Promise<number> {
  let n = 0;
  while (Date.now() < deadline) {
    n += 1;
    await step(n);
  }
  return n;
}

/** Wait until this editor shows material `name` on or off. */
async function expectMaterial(page: Page, name: string, on: boolean): Promise<void> {
  await expect(material(page, name)).toHaveCount(on ? 1 : 0);
}

/**
 * Switch material `name`: remove its chip, or pick it in the term search; then wait until this
 * editor shows the new state.
 */
async function toggle(page: Page, name: string): Promise<void> {
  const chip: Locator = material(page, name);
  const on = (await chip.count()) > 0;
  if (on) {
    await chip.click();
  } else {
    await materials(page).getByRole("combobox").fill(name);
    await materials(page).getByRole("option", { name, exact: true }).click();
  }
  await expectMaterial(page, name, !on);
}

test("three editors co-edit one record for a minute and the publish keeps every edit", async ({
  browser,
}) => {
  test.setTimeout(SESSION_MS + 180_000);
  const id = await createRecord(browser);
  const a = await openEditorPage(browser, id);
  const b = await openEditorPage(browser, id);
  const c = await openEditorPage(browser, id);
  const pages = [a, b, c];
  for (const page of pages) {
    await expect(title(page)).toHaveValue(TITLE);
    await expect(dimensionValue(page)).toHaveValue(String(FIRST_VALUE));
    await expectMaterial(page, "canvas", false);
    await expectMaterial(page, "oil paint", false);
  }

  // The session: the three loops run at the same time until the deadline.
  const deadline = Date.now() + SESSION_MS;
  const words: string[] = [];
  let value = FIRST_VALUE;
  let oilPaintToggles = 0;
  const [titleEdits, canvasToggles, valueEdits] = await Promise.all([
    // A: append a word to the title, typed key by key at the end.
    until(deadline, async (n) => {
      const word = ` a${String(n)}`;
      await title(a).evaluate((element) => {
        const field = element as HTMLTextAreaElement;
        field.focus();
        field.setSelectionRange(field.value.length, field.value.length);
      });
      await title(a).pressSequentially(word);
      words.push(word);
      await a.waitForTimeout(250);
    }),
    // B: switch canvas on and off.
    until(deadline, async () => {
      await toggle(b, "canvas");
      await b.waitForTimeout(400);
    }),
    // C: type a new dimension value; every third time, also switch oil paint.
    until(deadline, async (n) => {
      value = FIRST_VALUE + n;
      await dimensionValue(c).fill(String(value));
      if (n % 3 === 0) {
        await toggle(c, "oil paint");
        oilPaintToggles += 1;
      }
      await c.waitForTimeout(300);
    }),
  ]);
  const session = { titleEdits, canvasToggles, valueEdits, oilPaintToggles };
  test.info().annotations.push({ type: "collab-session", description: JSON.stringify(session) });
  console.log(`collab session: ${JSON.stringify(session)}`);
  expect(titleEdits).toBeGreaterThan(10);
  expect(canvasToggles).toBeGreaterThan(10);
  expect(valueEdits).toBeGreaterThan(10);

  // Every editor converges on the same draft: all of A's words, B's and C's last states.
  const expectedTitle = TITLE + words.join("");
  const canvasOn = canvasToggles % 2 === 1;
  const oilPaintOn = oilPaintToggles % 2 === 1;
  for (const page of pages) {
    await expect(title(page)).toHaveValue(expectedTitle);
    await expect(dimensionValue(page)).toHaveValue(String(value));
    await expectMaterial(page, "canvas", canvasOn);
    await expectMaterial(page, "oil paint", oilPaintOn);
  }
  await expectNoAxeViolations(a);

  // A publishes; the public JSON-LD has every edit.
  await publishDraft(a, "Three editors", 1);
  const response = await a.request.get(`/id/${id}`, {
    headers: { Accept: "application/ld+json" },
  });
  expect(response.status()).toBe(200);
  const body = await response.text();
  const published = JSON.parse(body) as Published;
  expect(published.identified_by.map((name) => name.content)).toEqual([expectedTitle]);
  expect(published.dimension).toHaveLength(1);
  expect(published.dimension[0]?.value).toBe(value);
  expect(published.dimension[0]?.unit.id).toBe(CENTIMETERS);
  expect(published.dimension[0]?.classified_as.map((type) => type.id)).toEqual([HEIGHT]);
  const materials = (published.made_of ?? []).map((reference) => reference.id).sort();
  expect(materials).toEqual(
    [...(canvasOn ? [CANVAS] : []), ...(oilPaintOn ? [OIL_PAINT] : [])].sort(),
  );

  // The corpus round-trip invariant holds for the published record.
  const verdict = execFileSync(
    "uv",
    ["run", "--project", BACKEND, "--locked", "python", ROUNDTRIP],
    { input: body, encoding: "utf8" },
  );
  expect(JSON.parse(verdict)).toEqual({ ok: true });

  for (const page of pages) {
    await page.context().close();
  }
});

// Step 2.9 (contract 2.9 test 36): user A comments on a Dimension, mentioning user B, and
// resolves the thread; B's notification bell shows one unread mention linking to the record and
// the thread. The API runs with the dev user (A); B is a second person with an API token
// (scripts/seed_e2e_user.py), whose bearer header wins over the dev user.

const SEED_USER = fileURLToPath(new URL("../../scripts/seed_e2e_user.py", import.meta.url));

interface SeededUser {
  id: string;
  display_name: string;
  token: string;
}

function seedUser(name: string): SeededUser {
  const output = execFileSync(
    "uv",
    [
      "run",
      "--project",
      BACKEND,
      "--locked",
      "python",
      SEED_USER,
      "--name",
      name,
      "--role",
      "Collaborator",
    ],
    { encoding: "utf8" },
  );
  return JSON.parse(output.trim().split("\n").at(-1) ?? "{}") as SeededUser;
}

test("comment on a Dimension, resolve it, and see the notification", async ({ browser }) => {
  test.setTimeout(120_000);
  const bea = seedUser(`Bea ${String(Date.now())}`);
  const id = await createRecord(browser);
  const page = await openEditorPage(browser, id);

  const dimension = form(page).locator('[data-anchor-iri*="/node/"]').first();
  await dimension.getByRole("button", { name: "Comment on Dimensions 1" }).click();
  const newThread = page.getByTestId("new-thread");
  await newThread.getByLabel("New comment on Dimensions 1").fill("Is this in centimetres?");
  await newThread.getByLabel("Mention someone (search by name)").fill(bea.display_name);
  await newThread.getByRole("button", { name: `Mention ${bea.display_name}` }).click();
  await newThread.getByRole("button", { name: "Post comment" }).click();
  await expect(newThread).toBeHidden();

  const thread = page.locator("article[data-thread-anchor]");
  await expect(thread).toHaveCount(1);
  const anchor = await dimension.getAttribute("data-anchor-iri");
  await expect(thread).toHaveAttribute("data-thread-anchor", anchor ?? "");
  await expect(thread.getByText("Is this in centimetres?")).toBeVisible();
  await thread.getByRole("button", { name: "Resolve" }).click();
  await expect(thread).toHaveAttribute("data-thread-status", "resolved");
  await expect(thread.getByLabel("Reply")).toHaveCount(0);
  await expectNoAxeViolations(page);
  const threadId = ((await thread.getAttribute("id")) ?? "").replace("thread-", "");

  const other = await browser.newContext({
    extraHTTPHeaders: { Authorization: `Bearer ${bea.token}` },
  });
  const beasPage = await other.newPage();
  await beasPage.goto("/search");
  await expect(beasPage.getByTestId("current-user")).toContainText(bea.display_name);
  const bell = beasPage.getByTestId("notification-bell");
  await expect(bell).toHaveAccessibleName(/1 unread/);
  await bell.click();
  const items = beasPage.getByTestId("notification-list").getByRole("listitem");
  await expect(items).toHaveCount(1);
  await expect(items.first()).toHaveAttribute("data-event", "mention");
  await expect(items.first()).toHaveAttribute("data-unread", "true");
  await expect(items.first().getByRole("link", { name: "Open" })).toHaveAttribute(
    "href",
    `/edit/${id}#thread-${threadId}`,
  );
  await expectNoAxeViolations(beasPage);

  await other.close();
  await page.context().close();
});
