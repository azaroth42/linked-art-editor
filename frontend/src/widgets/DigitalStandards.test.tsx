import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BundleVocabulary, VocabBundle } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { createScopedUndoManager } from "../crdt/useRecordDoc.ts";
import { type EditorDrop, EditorDropContext } from "../editor/dropContext.ts";
import type { IntrospectResult } from "../editor/introspection.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { DigitalObjectWidget } from "./DigitalObjectWidget.tsx";
import { serviceAddress } from "./digitalStandards.ts";
import { BUNDLE, draft, ORIGIN, projected, renderWidget, slot } from "./testing.tsx";

// Issue #206 (docs/pattern-ranking.md Wave 2 item 7): the standard a digital object conforms to,
// an image's IIIF image service, and a IIIF address typed into a web address.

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

const PRESENTATION_3 = "http://iiif.io/api/presentation/3/context.json";
const PRESENTATION = "http://iiif.io/api/presentation/";
const IMAGE_API = "http://iiif.io/api/image";
const MANIFEST = "https://manifests.example.org/obj/12507";
const SERVICE = "https://iiif.example.org/iiif/3/45567";
const DIGITAL_IMAGE = { id: "http://vocab.getty.edu/aat/300215302", type: "Type" };

const STANDARDS: BundleVocabulary = {
  id: "vocab:digital_standards",
  version: 1,
  label: { en: "Digital standards" },
  mode: "enumerated",
  enforcement: "advisory",
  terms: [
    [PRESENTATION_3, "IIIF Presentation API 3"],
    [PRESENTATION, "IIIF Presentation API"],
    [IMAGE_API, "IIIF Image API"],
  ].map(([uri = "", label = ""]) => ({
    uri,
    label: { en: label },
    default_label: label,
    is_default: false,
    deprecated: false,
  })),
};
const STANDARDS_BUNDLE: VocabBundle = {
  ...BUNDLE,
  vocabularies: [...BUNDLE.vocabularies, STANDARDS],
};

/** What `POST /api/introspect` answers for a IIIF Presentation 3 manifest (`classify.py`). */
function manifestResult(url: string): IntrospectResult {
  const object = {
    type: "DigitalObject",
    identified_by: [{ type: "Name", content: "Jeanne (Spring)" }],
    format: "application/ld+json",
    conforms_to: [{ id: PRESENTATION_3, type: "InformationObject" }],
    access_point: [{ id: url, type: "DigitalObject" }],
  };
  return {
    kind: "iiif_manifest",
    url,
    final_url: url,
    content_type: "application/ld+json",
    title: "Jeanne (Spring)",
    suggested: "subject_of",
    fragments: {
      subject_of: { type: "LinguisticObject", digitally_carried_by: [object] },
      representation: { type: "VisualItem", digitally_shown_by: [object] },
    },
    reference_type: null,
  };
}

/** What `POST /api/introspect` answers for an Image API 3 `info.json` (`classify.py`). */
function imageServiceResult(url: string): IntrospectResult {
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
                access_point: [{ id: SERVICE, type: "DigitalObject" }],
                conforms_to: [{ id: IMAGE_API, type: "InformationObject" }],
                format: 'application/ld+json;profile="http://iiif.io/api/image/3/context.json"',
              },
            ],
          },
        ],
      },
    },
    reference_type: null,
  };
}

/** The editor's drop context, as far as the widget uses it (lookups and announcements). */
function dropContext(announce: (message: string) => void): EditorDrop {
  const nothing = () => undefined;
  return {
    active: null,
    valid: new Set(),
    validSlots: new Set(),
    disabled: false,
    targetsFor: () => [],
    targetName: () => "",
    link: nothing,
    setNativeActive: nothing,
    dropNative: nothing,
    announce,
    addUrl: nothing,
    dropUrlOnSlot: nothing,
    wktSlot: null,
    setWkt: nothing,
  };
}

function inEditor(ui: ReactNode, announce: (message: string) => void) {
  return (
    <EditorDropContext.Provider value={dropContext(announce)}>{ui}</EditorDropContext.Provider>
  );
}

function digitalObjects(doc: ReturnType<typeof draft>, property: string, carrier: string) {
  const entries = projected(doc)[property] as Record<string, unknown>[] | undefined;
  return entries?.[0]?.[carrier];
}

beforeEach(stubLocaleFetch);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the standard of a digital object", () => {
  it("is picked by name from vocab:digital_standards, in one undo step", async () => {
    const user = userEvent.setup();
    const doc = draft({
      subject_of: [{ type: "LinguisticObject", digitally_carried_by: [{ type: "DigitalObject" }] }],
    });
    const undo = createScopedUndoManager(doc, ORIGIN);
    renderWidget(<DigitalObjectWidget slot={PAGES} base={null} />, doc, {
      bundle: STANDARDS_BUNDLE,
    });
    const standard = await screen.findByRole("combobox", { name: "Standard of Web Pages 1" });
    await user.selectOptions(standard, "IIIF Presentation API 3");
    expect(digitalObjects(doc, "subject_of", "digitally_carried_by")).toEqual([
      {
        type: "DigitalObject",
        id: "<node>",
        conforms_to: [{ id: PRESENTATION_3, type: "InformationObject" }],
      },
    ]);
    // No web address field while the standard is one of the set.
    expect(screen.queryByRole("textbox", { name: /standard of Web Pages 1/ })).toBeNull();
    await user.selectOptions(standard, "IIIF Presentation API");
    undo.stopCapturing();
    await user.selectOptions(standard, "Not set");
    expect(JSON.stringify(projected(doc))).not.toContain("conforms_to");
    undo.undo();
    expect(digitalObjects(doc, "subject_of", "digitally_carried_by")).toEqual([
      {
        type: "DigitalObject",
        id: "<node>",
        conforms_to: [{ id: PRESENTATION, type: "InformationObject" }],
      },
    ]);
  });

  it("shows a standard outside the set as Other, by its web address, and keeps the rest", async () => {
    const user = userEvent.setup();
    const html = "http://w3.org/TR/html";
    const other = "https://example.org/standards/x";
    const doc = draft({
      subject_of: [
        {
          type: "LinguisticObject",
          digitally_carried_by: [
            {
              type: "DigitalObject",
              conforms_to: [
                { id: html, type: "InformationObject" },
                { id: PRESENTATION, type: "InformationObject" },
              ],
            },
          ],
        },
      ],
    });
    renderWidget(<DigitalObjectWidget slot={PAGES} base={null} />, doc, {
      bundle: STANDARDS_BUNDLE,
    });
    const standard = await screen.findByRole("combobox", { name: "Standard of Web Pages 1" });
    expect(standard).toHaveProperty("value", "other");
    const url = screen.getByRole("textbox", { name: "Web address of the standard of Web Pages 1" });
    expect(url).toHaveProperty("value", html);
    await user.clear(url);
    await user.keyboard(`${other}{Enter}`);
    expect(digitalObjects(doc, "subject_of", "digitally_carried_by")).toEqual([
      {
        type: "DigitalObject",
        id: "<node>",
        conforms_to: [
          { id: other, type: "InformationObject" },
          { id: PRESENTATION, type: "InformationObject" },
        ],
      },
    ]);
  });

  it("enters another standard by keyboard: Other moves the focus to its web address", async () => {
    const user = userEvent.setup();
    const doc = draft();
    renderWidget(<DigitalObjectWidget slot={PAGES} base={null} />, doc, {
      bundle: STANDARDS_BUNDLE,
    });
    await user.click(await screen.findByRole("button", { name: "Add to Web Pages" }));
    const entry = screen.getByRole("group", { name: "Web Pages 1" });
    await user.selectOptions(
      within(entry).getByRole("combobox", { name: "Standard of Web Pages 1" }),
      "Other standard (web address)",
    );
    const url = within(entry).getByRole("textbox", {
      name: "Web address of the standard of Web Pages 1",
    });
    expect(document.activeElement).toBe(url);
    await user.keyboard("https://example.org/standards/y{Enter}");
    expect(JSON.stringify(projected(doc))).toContain("https://example.org/standards/y");
  });
});

describe("the IIIF image service of an image", () => {
  it("is written with the IIIF Image API as its standard, and removed with its address", async () => {
    const user = userEvent.setup();
    const doc = draft({
      representation: [{ type: "VisualItem", digitally_shown_by: [{ type: "DigitalObject" }] }],
    });
    const undo = createScopedUndoManager(doc, ORIGIN);
    renderWidget(<DigitalObjectWidget slot={IMAGES} base={null} />, doc);
    const service = await screen.findByRole("textbox", { name: "IIIF image service of Images 1" });
    await user.click(service);
    await user.keyboard(`${SERVICE}/info.json{Enter}`);
    expect(service).toHaveProperty("value", SERVICE);
    expect(digitalObjects(doc, "representation", "digitally_shown_by")).toEqual([
      {
        type: "DigitalObject",
        id: "<node>",
        digitally_available_via: [
          {
            type: "DigitalService",
            id: "<node>",
            access_point: [{ id: SERVICE, type: "DigitalObject" }],
            conforms_to: [{ id: IMAGE_API, type: "InformationObject" }],
          },
        ],
      },
    ]);
    // One undo step removes the service and its standard together.
    undo.undo();
    expect(digitalObjects(doc, "representation", "digitally_shown_by")).toEqual([
      { type: "DigitalObject", id: "<node>" },
    ]);
    undo.redo();
    await user.clear(service);
    await user.keyboard("{Enter}");
    expect(digitalObjects(doc, "representation", "digitally_shown_by")).toEqual([
      { type: "DigitalObject", id: "<node>" },
    ]);
  });

  it("keeps a service's own standard, and a service that holds more than the field writes", async () => {
    const user = userEvent.setup();
    const v2 = "https://iiif.io/api/image/2/context.json";
    const service = {
      type: "DigitalService",
      _label: "IIIF Service",
      access_point: [{ id: SERVICE, type: "DigitalObject" }],
      conforms_to: [{ id: v2, type: "InformationObject" }],
      referred_to_by: [{ type: "LinguisticObject", content: "Served by the library" }],
    };
    const doc = draft({
      representation: [
        {
          type: "VisualItem",
          digitally_shown_by: [{ type: "DigitalObject", digitally_available_via: [service] }],
        },
      ],
    });
    renderWidget(<DigitalObjectWidget slot={IMAGES} base={null} />, doc);
    const field = await screen.findByRole("textbox", { name: "IIIF image service of Images 1" });
    expect(field).toHaveProperty("value", SERVICE);
    await user.clear(field);
    await user.keyboard("https://iiif.example.org/iiif/3/1{Enter}");
    expect(JSON.stringify(projected(doc))).toContain(v2);
    expect(JSON.stringify(projected(doc))).not.toContain(IMAGE_API);
    await user.clear(field);
    await user.keyboard("{Enter}");
    const [object] = digitalObjects(doc, "representation", "digitally_shown_by") as Record<
      string,
      unknown
    >[];
    expect(object?.digitally_available_via).toEqual([
      {
        type: "DigitalService",
        id: "<node>",
        _label: "IIIF Service",
        conforms_to: [{ id: v2, type: "InformationObject" }],
        referred_to_by: [
          { type: "LinguisticObject", id: "<node>", content: "Served by the library" },
        ],
      },
    ]);
  });

  it("is not offered for web pages", async () => {
    renderWidget(<DigitalObjectWidget slot={PAGES} base={null} />, draft());
    await screen.findByRole("button", { name: "Add to Web Pages" });
    await userEvent.setup().click(screen.getByRole("button", { name: "Add to Web Pages" }));
    expect(screen.queryByRole("textbox", { name: /IIIF image service/ })).toBeNull();
  });

  it("drops a trailing /info.json or slash from a typed address", () => {
    expect(serviceAddress(`${SERVICE}/info.json`)).toBe(SERVICE);
    expect(serviceAddress(`${SERVICE}/`)).toBe(SERVICE);
    expect(serviceAddress(SERVICE)).toBe(SERVICE);
  });
});

describe("a IIIF address typed into a web address", () => {
  it("completes a manifest: its standard, media type and title, and says so", async () => {
    const requests = stubFetch({
      "POST /api/introspect": () => Response.json(manifestResult(MANIFEST)),
    });
    const announce = vi.fn();
    const user = userEvent.setup();
    const doc = draft();
    renderWidget(inEditor(<DigitalObjectWidget slot={PAGES} base={null} />, announce), doc);
    await user.click(await screen.findByRole("button", { name: "Add to Web Pages" }));
    await user.keyboard(`${MANIFEST}{Enter}`);
    await waitFor(() => {
      expect(announce).toHaveBeenCalledWith(
        `${MANIFEST} is a IIIF manifest: its standard was recorded.`,
      );
    });
    expect(requests.map((request) => new URL(request.url).pathname)).toEqual(["/api/introspect"]);
    expect(digitalObjects(doc, "subject_of", "digitally_carried_by")).toEqual([
      {
        type: "DigitalObject",
        id: "<node>",
        access_point: [{ id: MANIFEST, type: "DigitalObject" }],
        identified_by: [{ type: "Name", id: "<node>", content: "Jeanne (Spring)" }],
        format: "application/ld+json",
        conforms_to: [{ id: PRESENTATION_3, type: "InformationObject" }],
      },
    ]);
  });

  it("turns an image service typed as an image's address into the image and its service", async () => {
    const info = `${SERVICE}/info.json`;
    stubFetch({ "POST /api/introspect": () => Response.json(imageServiceResult(info)) });
    const announce = vi.fn();
    const user = userEvent.setup();
    const doc = draft();
    renderWidget(inEditor(<DigitalObjectWidget slot={IMAGES} base={null} />, announce), doc);
    await user.click(await screen.findByRole("button", { name: "Add to Images" }));
    await user.keyboard(`${info}{Enter}`);
    await waitFor(() => {
      expect(announce).toHaveBeenCalledOnce();
    });
    expect(digitalObjects(doc, "representation", "digitally_shown_by")).toEqual([
      {
        type: "DigitalObject",
        id: "<node>",
        access_point: [{ id: `${SERVICE}/full/max/0/default.jpg`, type: "DigitalObject" }],
        classified_as: [DIGITAL_IMAGE],
        format: "image/jpeg",
        digitally_available_via: [
          {
            type: "DigitalService",
            id: "<node>",
            access_point: [{ id: SERVICE, type: "DigitalObject" }],
            conforms_to: [{ id: IMAGE_API, type: "InformationObject" }],
            format: 'application/ld+json;profile="http://iiif.io/api/image/3/context.json"',
          },
        ],
      },
    ]);
    expect(screen.getByRole("textbox", { name: "IIIF image service of Images 1" })).toHaveProperty(
      "value",
      SERVICE,
    );
  });

  it("changes nothing the digital object has, nor a web page, nor outside the editor", async () => {
    const requests = stubFetch({
      "POST /api/introspect": () => Response.json(manifestResult(MANIFEST)),
    });
    const user = userEvent.setup();
    // A standard already there: no lookup at all.
    const doc = draft({
      subject_of: [
        {
          type: "LinguisticObject",
          digitally_carried_by: [
            {
              type: "DigitalObject",
              conforms_to: [{ id: PRESENTATION, type: "InformationObject" }],
            },
          ],
        },
      ],
    });
    const announce = vi.fn();
    renderWidget(inEditor(<DigitalObjectWidget slot={PAGES} base={null} />, announce), doc);
    await user.click(await screen.findByRole("textbox", { name: "Web address of Web Pages 1" }));
    await user.keyboard(`${MANIFEST}{Enter}`);
    expect(requests).toEqual([]);
    cleanup();

    // Outside the editor's drop context (the Grid, tests): no lookup either.
    const plain = draft();
    renderWidget(<DigitalObjectWidget slot={PAGES} base={null} />, plain);
    await user.click(await screen.findByRole("button", { name: "Add to Web Pages" }));
    await user.keyboard(`${MANIFEST}{Enter}`);
    expect(requests).toEqual([]);
    expect(JSON.stringify(projected(plain))).not.toContain("conforms_to");
    expect(announce).not.toHaveBeenCalled();
  });

  it("writes nothing when the address changed before the answer, nor for a web page", async () => {
    let release: () => void = () => undefined;
    const answered = new Promise<void>((resolve) => {
      release = resolve;
    });
    stubFetch({
      "POST /api/introspect": async (request) => {
        const { url } = (await request.json()) as { url: string };
        if (url !== MANIFEST) {
          // A web page: the lookup adds nothing to a typed address.
          return Response.json({ ...manifestResult(url), kind: "html" });
        }
        await answered;
        return Response.json(manifestResult(MANIFEST));
      },
    });
    const announce = vi.fn();
    const user = userEvent.setup();
    const doc = draft();
    renderWidget(inEditor(<DigitalObjectWidget slot={PAGES} base={null} />, announce), doc);
    await user.click(await screen.findByRole("button", { name: "Add to Web Pages" }));
    await user.keyboard(`${MANIFEST}{Enter}`);
    const url = screen.getByRole("textbox", { name: "Web address of Web Pages 1" });
    await user.clear(url);
    await user.keyboard("https://example.org/elsewhere{Enter}");
    release();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(JSON.stringify(projected(doc))).not.toContain("conforms_to");
    expect(announce).not.toHaveBeenCalled();
  });
});
