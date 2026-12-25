import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, expectSavedNames, openEditor, openTool } from "./editing.ts";

// Step 1.19: the validation drawer and the Publish dialog against the real `lae api` and
// `crdt-ws`: an edit produces a finding, the finding leads to its field, the fix clears it, the
// record is published with its warning accepted, and the new version is public.

test("an edit's finding leads to its field, and the fixed draft is published", async ({
  browser,
}) => {
  const id = await createRecord(browser, "Untitled vase");
  const context = await browser.newContext();
  const page = await context.newPage();
  await openEditor(page, id);
  await openTool(page, "Checks and diagram");
  const drawer = page.getByRole("complementary", { name: "Checks" });
  const title = page.getByTestId("profile-form").getByLabel("Title 1", { exact: true });
  await expect(title).toHaveValue("Untitled vase");

  // Edit: an empty title. The server's rules find it; the finding names its field.
  await title.fill("");
  // The check reads the server's draft: wait until the edit is saved there (issue #243).
  await expectSavedNames(page, id, [""]);
  await drawer.getByRole("button", { name: "Validate" }).click();
  await expect(page.getByTestId("announcer")).toHaveText(
    "Validation finished: 1 error, 1 warning, no notes.",
  );
  const empty = drawer.getByRole("listitem").filter({
    hasText: "Error: This text is empty. Enter a value or remove the entry.",
  });
  await expect(empty).toBeVisible();
  await expectNoAxeViolations(page);

  // Jump to the field and fix it.
  await empty.getByRole("button", { name: "Go to Title" }).click();
  await expect(title).toBeFocused();
  await page.keyboard.type("A Fine Vase");
  await expect(drawer).toContainText("The draft has changed since it was last validated.");
  await expectSavedNames(page, id, ["A Fine Vase"]);
  await drawer.getByRole("button", { name: "Validate" }).click();
  await expect(page.getByTestId("announcer")).toHaveText(
    "Validation finished: no errors, 1 warning, no notes.",
  );
  await expect(drawer.getByRole("listitem")).toHaveCount(1);

  // Publish: the changes are listed; the warning must be accepted first.
  await page.getByRole("button", { name: "Publish…" }).click();
  const dialog = page.getByRole("dialog", { name: "Publish this record" });
  const changes = dialog.getByTestId("change-list");
  await expect(changes).toContainText("Title: added Name “A Fine Vase”");
  const publish = dialog.getByRole("button", { name: "Publish", exact: true });
  await expect(publish).toBeDisabled();
  await dialog
    .getByRole("checkbox", {
      name: "Publish anyway: One of the object's Names should be classified as Primary Name.",
    })
    .check();
  await dialog.getByLabel("Summary of changes (optional)").fill("Give the vase its title");
  await expect(publish).toBeEnabled();
  await expectNoAxeViolations(page);

  const reader = context.waitForEvent("page");
  await publish.click();

  // The public page opens in a new tab; the editor announces the version and goes on with a
  // fresh draft of the new epoch, without the stale-draft dialog.
  const opened = await reader;
  await opened.waitForLoadState();
  expect(new URL(opened.url()).pathname).toBe(`/id/${id}`);
  await expect(opened.locator("body")).toContainText("A Fine Vase");
  await opened.close();

  await expect(page.getByTestId("announcer")).toHaveText("Published version 1.");
  await expect(dialog).toBeHidden();
  await expect(page.getByTestId("connection-status")).toHaveText(/^Connected/);
  await expect(page.getByRole("dialog", { name: "This draft has been replaced" })).toBeHidden();
  await expect(title).toHaveValue("A Fine Vase");
  await expectNoAxeViolations(page);

  const published = await context.request.get(`/id/${id}`, {
    headers: { Accept: "application/ld+json" },
  });
  expect(published.status()).toBe(200);
  const jsonld = (await published.json()) as { identified_by: { content: string }[] };
  expect(jsonld.identified_by.map((name) => name.content)).toEqual(["A Fine Vase"]);
  const revisions = await context.request.get(`/api/records/${id}/revisions`);
  expect(((await revisions.json()) as { summary: string }[]).map((r) => r.summary)).toEqual([
    "Give the vase its title",
  ]);
  await context.close();
});

// Issue #214: the publish carries the state of the draft that was checked. A co-editor's change
// after the check refuses it (LAE-PUB-004); the dialog checks again by itself and asks for the
// warning again, so nothing is published that the publisher did not see checked.
test("a co-editor's change after the check makes the dialog check again before publishing", async ({
  browser,
}) => {
  const id = await createRecord(browser, "Shared vase");
  const contextA = await browser.newContext();
  const a = await contextA.newPage();
  await openEditor(a, id);
  const b = await (await browser.newContext()).newPage();
  await openEditor(b, id);
  const titleOf = (page: typeof a) =>
    page.getByTestId("profile-form").getByLabel("Title 1", { exact: true });
  await expect(titleOf(a)).toHaveValue("Shared vase");

  await a.getByRole("button", { name: "Publish…" }).click();
  const dialog = a.getByRole("dialog", { name: "Publish this record" });
  const warning = dialog.getByRole("checkbox", {
    name: "Publish anyway: One of the object's Names should be classified as Primary Name.",
  });
  await warning.check();
  const publish = dialog.getByRole("button", { name: "Publish", exact: true });
  await expect(publish).toBeEnabled();

  // B edits after A's check; A's form, behind the dialog, has the edit.
  await titleOf(b).fill("Shared vase, retitled by B");
  await expect(titleOf(a)).toHaveValue("Shared vase, retitled by B");

  await publish.click();
  await expect(dialog.getByTestId("publish-error")).toContainText(
    "The draft changed after it was checked, so nothing was published. It has been checked again",
  );
  await expect(warning).not.toBeChecked();
  await expect(publish).toBeDisabled();
  await expectNoAxeViolations(a);

  await warning.check();
  await expect(publish).toBeEnabled();
  const reader = contextA.waitForEvent("page");
  await publish.click();
  await (await reader).close();
  await expect(a.getByTestId("announcer")).toHaveText("Published version 1.");

  const published = await contextA.request.get(`/id/${id}`, {
    headers: { Accept: "application/ld+json" },
  });
  expect(published.status()).toBe(200);
  const jsonld = (await published.json()) as { identified_by: { content: string }[] };
  expect(jsonld.identified_by.map((name) => name.content)).toEqual(["Shared vase, retitled by B"]);
  await contextA.close();
  await b.context().close();
});

// Issue #326: an edit travels over the WebSocket, the check over HTTP, so a check made at once
// could miss the editor's own last edit; the publish was then refused as "changed". Here the
// browser's frames reach crdt-ws late (in order), and Publish… is pressed right after the edit.
test("the check waits for the editor's own last edit, however late it arrives", async ({
  browser,
}) => {
  const id = await createRecord(browser, "Slow vase");
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.routeWebSocket(/\/ws\/rooms\//, (socket) => {
    const server = socket.connectToServer();
    socket.onMessage((message) => {
      setTimeout(() => server.send(message), 700);
    });
  });
  await openEditor(page, id);
  const title = page.getByTestId("profile-form").getByLabel("Title 1", { exact: true });
  await expect(title).toHaveValue("Slow vase");

  await title.fill("Slow vase, retitled");
  await page.getByRole("button", { name: "Publish…" }).click();
  const dialog = page.getByRole("dialog", { name: "Publish this record" });
  await expect(dialog.getByTestId("change-list")).toContainText("“Slow vase, retitled”");
  await dialog.getByRole("checkbox").check();
  // Long enough for a late edit to arrive between the check and the publish.
  await page.waitForTimeout(1_000);
  const reader = context.waitForEvent("page");
  await dialog.getByRole("button", { name: "Publish", exact: true }).click();
  await (await reader).close();
  await expect(page.getByTestId("announcer")).toHaveText("Published version 1.");
  const published = await context.request.get(`/id/${id}`, {
    headers: { Accept: "application/ld+json" },
  });
  const jsonld = (await published.json()) as { identified_by: { content: string }[] };
  expect(jsonld.identified_by.map((name) => name.content)).toEqual(["Slow vase, retitled"]);
  await context.close();
});

test("a never-published draft is discarded and its record deleted", async ({ browser }) => {
  const id = await createRecord(browser, "Mistake");
  const page = await (await browser.newContext()).newPage();
  await openEditor(page, id);
  await page.getByRole("button", { name: "Discard draft" }).click();
  const dialog = page.getByRole("dialog", { name: "Discard this draft?" });
  await expect(dialog.getByRole("button", { name: "Keep editing" })).toBeFocused();
  await expectNoAxeViolations(page);
  await dialog.getByRole("button", { name: "Discard", exact: true }).click();
  await expect(page).toHaveURL("/search");
  const gone = await page.request.get(`/api/records/${id}`);
  expect(gone.status()).toBe(404);
  await page.context().close();
});
