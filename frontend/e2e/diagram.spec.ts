import { readFileSync } from "node:fs";

import { expect, type Locator, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, openEditor, openTool } from "./editing.ts";

// Step 2.13: the record diagram drawer. Mermaid is loaded only when the drawer opens; the
// drawing follows the draft, goes to the form, copies as Markdown, downloads as SVG, and has a
// table as its accessible equivalent. A title that tries to break out of its label stays text.

/** A title (under 60 characters, so drawn whole) that tries to add a node and inject markup. */
const HOSTILE = 'Vase"] --> e["x"]; <img src=x onerror=window.__pwned=1> %%';

const title = (page: Page) => page.getByLabel("Title 1", { exact: true });

function drawer(page: Page): Locator {
  return page.getByRole("complementary", { name: "Diagram" });
}

function drawn(page: Page): Locator {
  return drawer(page).getByTestId("diagram-frame").locator("svg");
}

/**
 * The text a drawn node shows: its rows, separated by spaces (Mermaid wraps long rows), without
 * the invisible WORD JOINER `toMermaid` puts after `<`.
 */
function nodeText(node: Locator): Promise<string> {
  return node.evaluate((element) =>
    [...element.querySelectorAll("tspan.text-outer-tspan")]
      .map((row) => row.textContent ?? "")
      .join(" ")
      .replaceAll("⁠", ""),
  );
}

test("the diagram drawer draws the draft safely and follows edits", async ({ page, browser }) => {
  const id = await createRecord(browser, HOSTILE);
  const loaded: string[] = [];
  page.on("request", (request) => {
    if (/\/assets\/mermaid\.core-/.test(request.url())) {
      loaded.push(request.url());
    }
  });
  await openEditor(page, id);
  await expect(title(page)).toHaveValue(HOSTILE);
  expect(loaded).toEqual([]); // not loaded with the editor

  await openTool(page, "Checks and diagram");
  await drawer(page).getByRole("button", { name: "Show diagram" }).click();
  const svg = drawn(page);
  await expect(svg).toHaveAttribute("role", "img");
  expect(loaded).toHaveLength(1);
  await expect(svg.locator("title")).toHaveText(`Diagram of ${HOSTILE}`);
  // One node (conceptual: the Name is hidden); its label is text, not markup or syntax.
  await expect(svg.locator("[data-diagram-node]")).toHaveCount(1);
  await expect(svg.locator("g.edgePath, g.edgeLabel, path.flowchart-link")).toHaveCount(0);
  const node = svg.locator('[data-diagram-node="n1"]');
  expect(await nodeText(node)).toBe(`HumanMadeObject ${HOSTILE}`);
  expect(await svg.locator("img, script, foreignObject, a, [onerror]").count()).toBe(0);
  expect(await page.evaluate(() => (window as { __pwned?: unknown }).__pwned)).toBeUndefined();
  await expectNoAxeViolations(page);

  // An edit is drawn after the pause.
  await title(page).fill("A tall vase");
  await expect.poll(() => nodeText(node)).toBe("HumanMadeObject A tall vase");
  await expect(svg.locator("title")).toHaveText("Diagram of A tall vase");
  await expect(svg.locator("desc")).toHaveText(/^Conceptual view: 1 node and 0 links/);

  // Full view: the Name is drawn; selecting it goes to the Title field.
  await drawer(page).getByRole("button", { name: "Full" }).click();
  await expect(svg.locator("[data-diagram-node]")).toHaveCount(2);
  await svg.locator('[data-diagram-node="n2"]').click();
  await expect(title(page)).toBeFocused();
});

test("the diagram's table, Markdown and SVG", async ({ page, context, browser }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const id = await createRecord(browser, "Night Scene");
  await openEditor(page, id);
  await openTool(page, "Checks and diagram");
  await drawer(page).getByRole("button", { name: "Show diagram" }).click();
  await expect(drawn(page)).toHaveAttribute("role", "img");

  // Copy Markdown: a fenced mermaid block of the drawing.
  await drawer(page).getByRole("button", { name: "Copy Markdown" }).click();
  await expect(drawer(page).getByRole("button", { name: "Copied" })).toBeVisible();
  const markdown = await page.evaluate(() => navigator.clipboard.readText());
  expect(markdown).toBe(
    [
      "```mermaid",
      "graph LR",
      '  n1["HumanMadeObject<br/>Night Scene"]',
      "  classDef record fill:#e0f2fe,stroke:#0369a1,color:#0f172a",
      "  classDef reference fill:#f8fafc,stroke:#64748b,color:#0f172a",
      "  class n1 record",
      "```",
      "",
    ].join("\n"),
  );

  // Download SVG: a standalone file with its title and description.
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    drawer(page).getByRole("button", { name: "Download SVG" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe(`${id}-conceptual.svg`);
  const file = readFileSync((await download.path()) ?? "", "utf8");
  expect(file).toContain("<title");
  expect(file).toContain(">Diagram of Night Scene</title>");
  expect(file).toMatch(/<desc[^>]*>Conceptual view: 1 node and 0 links/);

  // The table: every node, with a way to the form, by keyboard.
  await drawer(page).getByRole("button", { name: "Full" }).click();
  await drawer(page).getByRole("button", { name: "Table" }).click();
  const table = drawer(page).getByRole("table", { name: "Diagram nodes (2)" });
  await expect(table.getByRole("row")).toHaveCount(3);
  await expect(table.getByRole("row").nth(2)).toContainText("content: Night Scene");
  await expectNoAxeViolations(page);
  await table.getByRole("button", { name: "Show in form: n2" }).focus();
  await page.keyboard.press("Enter");
  await expect(title(page)).toBeFocused();
});

test("an arrow's label stands on an opaque box, in the page and in the download", async ({
  page,
  browser,
}) => {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: {
      type: "HumanMadeObject",
      template: {
        identified_by: [{ type: "Name", content: "Labelled arrows" }],
        referred_to_by: [{ type: "LinguisticObject", content: "A note." }],
      },
    },
  });
  expect(response.status()).toBe(201);
  const { id } = (await response.json()) as { id: string };
  await context.close();
  await openEditor(page, id);
  await openTool(page, "Checks and diagram");
  await drawer(page).getByRole("button", { name: "Show diagram" }).click();
  const box = drawn(page).locator("g.edgeLabel rect.background").first();
  await expect(box).toHaveCSS("opacity", "1");
  // The `surface` token, which is also the background of the diagram's frame.
  await expect(box).toHaveCSS("fill", "rgb(255, 254, 251)");
  await expect(drawer(page).getByTestId("diagram-frame")).toHaveCSS(
    "background-color",
    "rgb(255, 254, 251)",
  );

  const downloading = page.waitForEvent("download");
  await drawer(page).getByRole("button", { name: "Download SVG" }).click();
  const file = readFileSync(await (await downloading).path(), "utf8");
  expect(file).toMatch(/\.edgeLabel rect\.background\s*\{\s*opacity:\s*1/);
});
