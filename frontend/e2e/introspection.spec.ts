import { type Browser, expect, type Page, test } from "@playwright/test";

import { expectNoAxeViolations } from "./axe.ts";
import { createRecord, openEditor, openTool } from "./editing.ts";

// Step 2.12: a link dropped on the record header is looked up by the Resource Introspection
// Proxy (`POST /api/introspect`) and added, after one choice, as a representation; a IIIF image
// service opens in Canvas Panel, whose region is added as a new image; a Place's boundary is
// entered as Well-Known Text and stored normalized.
//
// No request leaves the machine. The proxy refuses loopback addresses (ADR-0054) and the suite
// must not reach the internet, so `/api/introspect` is answered here (`page.route`) with what the
// server answers for these kinds (backend/tests/introspect/ covers the server side against
// recorded fixtures); the image service is answered here too, as in reader.spec.ts.

const IMAGE_URL = "https://iiif.test/media/45567.jpg";
const SERVICE = "https://iiif.test/iiif/3/45567";
const DIGITAL_IMAGE = { id: "http://vocab.getty.edu/aat/300215302", type: "Type" };
const IMAGE_SIZE = { width: 1200, height: 900 };

/** A 1×1 PNG, the answer to every image request of the test image service. */
const PIXEL = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

/** What `POST /api/introspect` answers for a JPEG. */
function imageResult(url: string) {
  const object = {
    type: "DigitalObject",
    classified_as: [DIGITAL_IMAGE],
    format: "image/jpeg",
    access_point: [{ id: url, type: "DigitalObject" }],
  };
  return {
    kind: "image",
    url,
    final_url: url,
    content_type: "image/jpeg",
    title: null,
    suggested: "representation",
    fragments: {
      representation: { type: "VisualItem", digitally_shown_by: [object] },
      subject_of: { type: "LinguisticObject", digitally_carried_by: [object] },
    },
    reference_type: null,
  };
}

/** What `POST /api/introspect` answers for an Image API 3 `info.json`. */
function imageServiceResult() {
  const url = `${SERVICE}/info.json`;
  return {
    kind: "iiif_image",
    url,
    final_url: url,
    content_type: "application/ld+json",
    title: null,
    suggested: "representation",
    fragments: {
      representation: {
        type: "VisualItem",
        digitally_shown_by: [
          {
            type: "DigitalObject",
            classified_as: [DIGITAL_IMAGE],
            format: "image/jpeg",
            access_point: [{ id: `${SERVICE}/full/max/0/default.jpg`, type: "DigitalObject" }],
            digitally_available_via: [
              {
                type: "DigitalService",
                conforms_to: [{ id: "http://iiif.io/api/image", type: "InformationObject" }],
                access_point: [{ id: SERVICE, type: "DigitalObject" }],
              },
            ],
          },
        ],
      },
    },
    reference_type: null,
  };
}

/** Answer `POST /api/introspect` with `result` for the URL the editor sends. */
async function answerIntrospection(page: Page, result: object): Promise<string[]> {
  const asked: string[] = [];
  await page.route("**/api/introspect", async (route) => {
    asked.push((route.request().postDataJSON() as { url: string }).url);
    await route.fulfill({ json: result });
  });
  return asked;
}

/** Answer the test image service locally. */
async function serveImageService(page: Page): Promise<void> {
  const cors = { "Access-Control-Allow-Origin": "*" };
  await page.route("https://iiif.test/**", (route) => {
    if (route.request().url() === `${SERVICE}/info.json`) {
      return route.fulfill({
        headers: cors,
        json: {
          "@context": "http://iiif.io/api/image/3/context.json",
          id: SERVICE,
          type: "ImageService3",
          protocol: "http://iiif.io/api/image",
          profile: "level0",
          ...IMAGE_SIZE,
          sizes: [{ width: 300, height: 225 }, IMAGE_SIZE],
        },
      });
    }
    return route.fulfill({ headers: cors, body: PIXEL, contentType: "image/png" });
  });
}

interface Representation {
  type: string;
  digitally_shown_by?: { access_point?: { id: string }[]; conforms_to?: { id: string }[] }[];
}

/** Open the raw JSON-LD inspector, if it is not open. */
async function showJson(page: Page): Promise<void> {
  const show = page.getByRole("button", { name: "Show JSON-LD" });
  if (await show.isVisible()) {
    await show.click();
  }
}

/** The record's representations in the raw JSON-LD inspector (the editor's live draft). */
async function representations(page: Page): Promise<Representation[]> {
  await showJson(page);
  const text = (await page.getByTestId("raw-jsonld").textContent()) ?? "{}";
  return (JSON.parse(text) as { representation?: Representation[] }).representation ?? [];
}

/**
 * Drop `url` as a browser does for a dragged link: on the bar of the record's tools, whose
 * "Add from a web address" is closed (issue #392). The bar takes the drop and opens the area.
 */
async function dropLink(page: Page, url: string): Promise<void> {
  const bar = page.getByTestId("record-tools");
  const add = bar.getByRole("button", { name: "Add from a web address" });
  await expect(add).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByTestId("url-drop-zone")).toBeHidden();
  const data = await page.evaluateHandle((link) => {
    const transfer = new DataTransfer();
    transfer.setData("text/uri-list", link);
    transfer.setData("text/plain", link);
    return transfer;
  }, url);
  await bar.dispatchEvent("dragover", { dataTransfer: data });
  await bar.dispatchEvent("drop", { dataTransfer: data });
  await expect(add).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByTestId("url-drop-zone")).toBeVisible();
}

async function createPlace(browser: Browser, name: string): Promise<string> {
  const context = await browser.newContext();
  const response = await context.request.post("/api/records", {
    data: { type: "Place", template: { identified_by: [{ type: "Name", content: name }] } },
  });
  expect(response.status()).toBe(201);
  const created = (await response.json()) as { id: string };
  await context.close();
  return created.id;
}

test("a dropped image URL is added as a representation VisualItem", async ({ browser }) => {
  const id = await createRecord(browser, `Introspection ${String(Date.now())}`);
  const page = await (await browser.newContext()).newPage();
  const asked = await answerIntrospection(page, imageResult(IMAGE_URL));
  await openEditor(page, id);
  // Closed until it is used (issue #392): the bar names it.
  await expect(
    page
      .getByRole("group", { name: "Tools" })
      .getByRole("button", { name: "Add from a web address" }),
  ).toBeVisible();

  await dropLink(page, IMAGE_URL);
  const dialog = page.getByRole("dialog", { name: "Add this link to the record" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("An image.");
  const suggested = dialog.getByRole("button", { name: "Add as representation (an image of it)" });
  await expect(suggested).toBeFocused();
  expect(asked).toEqual([IMAGE_URL]);
  await expectNoAxeViolations(page);

  await page.keyboard.press("Enter");
  await expect(dialog).toBeHidden();
  await expect(page.getByTestId("announcer")).toHaveText(
    `Added ${IMAGE_URL}: Add as representation (an image of it).`,
  );
  await expect.poll(() => representations(page)).toHaveLength(1);
  const [added] = await representations(page);
  expect(added?.type).toBe("VisualItem");
  expect(added?.digitally_shown_by?.[0]?.access_point?.[0]?.id).toBe(IMAGE_URL);
});

test("a IIIF image service opens in Canvas Panel and a region is added as an image", async ({
  browser,
}) => {
  const id = await createRecord(browser, `IIIF viewer ${String(Date.now())}`);
  const page = await (await browser.newContext()).newPage();
  await serveImageService(page);
  await answerIntrospection(page, imageServiceResult());
  await openEditor(page, id);

  // The keyboard path: type the address instead of dropping it.
  await openTool(page, "Add from a web address");
  await page.getByRole("textbox", { name: "Web address" }).fill(`${SERVICE}/info.json`);
  await page.getByRole("button", { name: "Look up", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Add this link to the record" });
  await expect(dialog).toContainText("A IIIF image service.");
  await dialog.getByRole("button", { name: "Add as representation (an image of it)" }).click();
  await expect.poll(() => representations(page)).toHaveLength(1);

  const digital = page.getByTestId("profile-form").locator('[data-section="digital"]');
  await digital.getByRole("button", { name: "Show Images 1 in the IIIF viewer" }).click();
  const viewer = digital.getByTestId("iiif-viewer");
  const panel = viewer.locator("canvas-panel");
  await expect(panel).toHaveAttribute("canvas-id", /.+/);
  await expectNoAxeViolations(page);

  await viewer.getByLabel("x (pixels)").fill("100");
  await viewer.getByLabel("y (pixels)").fill("50");
  await viewer.getByLabel("Width (pixels)").fill("400");
  await viewer.getByLabel("Height (pixels)").fill("300");
  await viewer.getByRole("button", { name: "Add region as an image" }).click();
  await expect.poll(() => representations(page)).toHaveLength(2);
  const region = (await representations(page))[1]?.digitally_shown_by?.[0];
  expect(region?.access_point?.[0]?.id).toBe(`${SERVICE}/100,50,400,300/max/0/default.jpg`);
  expect(region?.conforms_to?.[0]?.id).toBe("http://iiif.io/api/image");
});

test("a Place's boundary is entered as WKT and stored normalized", async ({ browser }) => {
  const id = await createPlace(browser, `WKT Place ${String(Date.now())}`);
  const page = await (await browser.newContext()).newPage();
  const outside: string[] = [];
  page.on("request", (request) => {
    if (!request.url().startsWith("http://127.0.0.1")) {
      outside.push(request.url());
    }
  });
  await openEditor(page, id);
  const geometry = page.getByTestId("profile-form").locator('[data-section="geometry"]');
  const details = geometry.getByRole("button", { name: "Add details" });
  if (await details.isVisible()) {
    await details.click();
  }
  const text = geometry.getByLabel("Boundary as Well-Known Text");
  await expect(text).toBeVisible();
  await expect(
    geometry.getByTestId("wkt-map").or(geometry.getByText(/cannot be shown/)),
  ).toBeVisible();

  await text.fill("POINT(200 0)");
  await geometry.getByRole("button", { name: "Apply" }).click();
  await expect(geometry.getByTestId("wkt-error")).toContainText("Longitudes");
  await expect(text).toHaveAttribute("aria-invalid", "true");

  // A clockwise, unclosed ring.
  await text.fill("POLYGON((0 0, 0 1, 1 1, 1 0))");
  await geometry.getByRole("button", { name: "Apply" }).click();
  const normalized = "POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))";
  await expect(text).toHaveValue(normalized);
  await expect(geometry.getByTestId("wkt-error")).toBeHidden();
  await showJson(page);
  await expect
    .poll(async () => {
      const raw = (await page.getByTestId("raw-jsonld").textContent()) ?? "{}";
      return (JSON.parse(raw) as { defined_by?: string }).defined_by;
    })
    .toBe(normalized);
  await expect(geometry.getByRole("button", { name: "Seed from gazetteer" })).toHaveCount(0);
  await expectNoAxeViolations(page);
  // The map is blank (no tile server is configured): nothing was fetched from elsewhere.
  expect(outside).toEqual([]);
});
