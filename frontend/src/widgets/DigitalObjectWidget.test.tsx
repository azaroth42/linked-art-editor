import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BundleVocabulary } from "../api/hooks/editing.ts";
import { createScopedUndoManager } from "../crdt/useRecordDoc.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { DigitalObjectWidget } from "./DigitalObjectWidget.tsx";
import { AAT, BUNDLE, draft, ORIGIN, projected, renderWidget, slot } from "./testing.tsx";
import { httpUrl } from "./urls.ts";

const IMAGES = slot({
  id: "representation",
  label: { en: "Images" },
  path: "representation[VisualItem]",
  widget: "digital_object",
});

const PAGES = slot({
  id: "subject_of",
  label: { en: "Web Pages" },
  path: "subject_of[LinguisticObject]",
  widget: "digital_object",
});

const WEB_PAGE = `${AAT}300264578`;
const PAGE_URL = "https://collections.example.org/objects/45567";
const IMAGE_URL = "https://media.example.org/45567.jpg";
const IIIF = "http://iiif.io/api/presentation/3/context.json";

beforeEach(stubLocaleFetch);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("httpUrl", () => {
  it("accepts absolute http(s) addresses as typed and nothing else", () => {
    expect(httpUrl("  https://example.org/a?b=1 ")).toBe("https://example.org/a?b=1");
    expect(httpUrl("HTTP://Example.org")).toBe("HTTP://Example.org");
    expect(httpUrl("example.org")).toBeNull();
    expect(httpUrl("ftp://example.org/x")).toBeNull();
    expect(httpUrl("https://example.org/a b")).toBeNull();
    expect(httpUrl("https://")).toBeNull();
    expect(httpUrl("")).toBeNull();
  });
});

describe("DigitalObjectWidget", () => {
  it("adds an image by keyboard: the focus moves to its web address", async () => {
    const user = userEvent.setup();
    const doc = draft();
    renderWidget(<DigitalObjectWidget slot={IMAGES} base={null} />, doc);
    await user.click(await screen.findByRole("button", { name: "Add to Images" }));
    const url = screen.getByRole("textbox", { name: "Web address of Images 1" });
    expect(document.activeElement).toBe(url);
    await user.keyboard(`${IMAGE_URL}{Enter}`);
    await user.click(screen.getByRole("textbox", { name: "Media type of Images 1" }));
    await user.keyboard("image/jpeg");
    expect(projected(doc).representation).toEqual([
      {
        type: "VisualItem",
        id: "<node>",
        digitally_shown_by: [
          {
            type: "DigitalObject",
            id: "<node>",
            access_point: [{ id: IMAGE_URL, type: "DigitalObject" }],
            format: "image/jpeg",
          },
        ],
      },
    ]);
  });

  it("writes a web page's address on blur, its title, type and standard", async () => {
    const user = userEvent.setup();
    const doc = draft();
    renderWidget(<DigitalObjectWidget slot={PAGES} base={null} />, doc);
    await user.click(await screen.findByRole("button", { name: "Add to Web Pages" }));
    const entry = screen.getByRole("group", { name: "Web Pages 1" });
    await user.keyboard(PAGE_URL);
    // Nothing is written while typing.
    expect(JSON.stringify(projected(doc))).not.toContain(PAGE_URL);
    await user.click(within(entry).getByRole("textbox", { name: "Title of Web Pages 1" }));
    await user.keyboard("Home page");
    const standard = within(entry).getByRole("textbox", {
      name: "Web address of the standard of Web Pages 1",
    });
    await user.click(standard);
    await user.keyboard(`${IIIF}{Tab}`);
    const pages = projected(doc).subject_of as Record<string, unknown>[];
    expect(pages).toEqual([
      {
        type: "LinguisticObject",
        id: "<node>",
        digitally_carried_by: [
          {
            type: "DigitalObject",
            id: "<node>",
            access_point: [{ id: PAGE_URL, type: "DigitalObject" }],
            identified_by: [{ type: "Name", id: "<node>", content: "Home page" }],
            conforms_to: [{ id: IIIF, type: "InformationObject" }],
          },
        ],
      },
    ]);
    // Without a bound Value Set the type is a concept search.
    expect(
      within(entry).getByRole("combobox", { name: "Search to add to Type of Web Pages 1" }),
    ).toBeTruthy();
  });

  it("refuses an address that is not an http(s) URL, and an empty field removes it", async () => {
    const user = userEvent.setup();
    const doc = draft({
      subject_of: [
        {
          type: "LinguisticObject",
          digitally_carried_by: [
            {
              type: "DigitalObject",
              access_point: [{ id: PAGE_URL, type: "DigitalObject" }],
              format: "text/html",
            },
          ],
        },
      ],
    });
    renderWidget(<DigitalObjectWidget slot={PAGES} base={null} />, doc);
    const url = await screen.findByRole("textbox", { name: "Web address of Web Pages 1" });
    expect(url).toHaveProperty("value", PAGE_URL);
    await user.clear(url);
    await user.keyboard("www.example.org{Enter}");
    expect(url.getAttribute("aria-invalid")).toBe("true");
    expect(
      screen.getByText("Enter a full web address that starts with http:// or https://."),
    ).toBeTruthy();
    expect(JSON.stringify(projected(doc))).toContain(PAGE_URL);

    await user.clear(url);
    await user.keyboard("{Enter}");
    expect(url.getAttribute("aria-invalid")).toBe("false");
    const carried = (projected(doc).subject_of as { digitally_carried_by: unknown[] }[])[0];
    expect(carried?.digitally_carried_by).toEqual([
      { type: "DigitalObject", id: "<node>", format: "text/html" },
    ]);
  });

  it("replaces the first address in place, in one undo step, keeping the others", async () => {
    const user = userEvent.setup();
    const doc = draft({
      representation: [
        {
          type: "VisualItem",
          digitally_shown_by: [
            {
              type: "DigitalObject",
              access_point: [
                { id: "https://a.example/1.jpg", type: "DigitalObject" },
                { id: "https://a.example/2.jpg", type: "DigitalObject" },
              ],
            },
          ],
        },
      ],
    });
    const undo = createScopedUndoManager(doc, ORIGIN);
    renderWidget(<DigitalObjectWidget slot={IMAGES} base={null} />, doc);
    const url = await screen.findByRole("textbox", { name: "Web address of Images 1" });
    await user.clear(url);
    await user.keyboard("https://a.example/3.jpg{Enter}");
    const shown = (projected(doc).representation as { digitally_shown_by: unknown[] }[])[0];
    expect(shown?.digitally_shown_by).toEqual([
      {
        type: "DigitalObject",
        id: "<node>",
        access_point: [
          { id: "https://a.example/3.jpg", type: "DigitalObject" },
          { id: "https://a.example/2.jpg", type: "DigitalObject" },
        ],
      },
    ]);
    undo.undo();
    expect(JSON.stringify(projected(doc))).toContain("https://a.example/1.jpg");
    expect(JSON.stringify(projected(doc))).not.toContain("https://a.example/3.jpg");
  });

  it("creates the digital object of a node that has none on the first write", async () => {
    const user = userEvent.setup();
    const doc = draft({ representation: [{ type: "VisualItem", classified_as: [] }] });
    renderWidget(<DigitalObjectWidget slot={IMAGES} base={null} />, doc);
    await user.type(
      await screen.findByRole("textbox", { name: "Media type of Images 1" }),
      "image/png",
    );
    expect(projected(doc).representation).toEqual([
      {
        type: "VisualItem",
        id: "<node>",
        classified_as: [],
        digitally_shown_by: [{ type: "DigitalObject", id: "<node>", format: "image/png" }],
      },
    ]);
  });

  it("uses the Value Set bound to the digital object's type when there is one", async () => {
    const types: BundleVocabulary = {
      id: "vocab:digital_types",
      version: 1,
      label: { en: "Digital object types" },
      mode: "enumerated",
      enforcement: "extensible",
      terms: [
        {
          uri: WEB_PAGE,
          label: { en: "Web Page" },
          default_label: "Web Page",
          is_default: false,
          deprecated: false,
        },
      ],
    };
    const bundle = {
      ...BUNDLE,
      vocabularies: [...BUNDLE.vocabularies, types],
      bindings: [
        ...BUNDLE.bindings,
        {
          entity_class: "HumanMadeObject",
          property_path:
            "subject_of[LinguisticObject].digitally_carried_by[DigitalObject].classified_as",
          vocabulary_id: types.id,
          enforcement: null,
          effective_enforcement: "extensible" as const,
        },
      ],
    };
    const user = userEvent.setup();
    const doc = draft();
    renderWidget(<DigitalObjectWidget slot={PAGES} base={null} />, doc, { bundle });
    await user.click(await screen.findByRole("button", { name: "Add to Web Pages" }));
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Type of Web Pages 1" }),
      "Web Page",
    );
    const pages = projected(doc).subject_of as { digitally_carried_by: unknown[] }[];
    expect(pages[0]?.digitally_carried_by).toEqual([
      { type: "DigitalObject", id: "<node>", classified_as: [{ id: WEB_PAGE, type: "Type" }] },
    ]);
  });

  it("removes an entry", async () => {
    const user = userEvent.setup();
    const doc = draft({
      representation: [{ type: "VisualItem", digitally_shown_by: [{ type: "DigitalObject" }] }],
    });
    renderWidget(<DigitalObjectWidget slot={IMAGES} base={null} />, doc);
    await user.click(await screen.findByRole("button", { name: "Remove Images 1" }));
    expect(projected(doc).representation).toBeUndefined();
  });
});
