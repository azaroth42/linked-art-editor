import { describe, expect, it } from "vitest";

import { draft, ORIGIN, projected, slot } from "../widgets/testing.tsx";
import { REF_MIME } from "../workbench/refPayload.ts";
import {
  addIntrospected,
  addToDigitalObjectSlot,
  type IntrospectResult,
  isHttpUrl,
  mayCarryUrl,
  referenceClassFor,
  targetsOf,
  urlFromDataTransfer,
} from "./introspection.ts";

const IMAGE_URL = "https://media.example.org/45567.jpg";
const DIGITAL_IMAGE = "http://vocab.getty.edu/aat/300215302";

const IMAGE_OBJECT = {
  type: "DigitalObject",
  classified_as: [{ id: DIGITAL_IMAGE, type: "Type" }],
  format: "image/jpeg",
  access_point: [{ id: IMAGE_URL, type: "DigitalObject" }],
};

const IMAGE: IntrospectResult = {
  kind: "image",
  url: IMAGE_URL,
  final_url: IMAGE_URL,
  content_type: "image/jpeg",
  title: null,
  suggested: "representation",
  fragments: {
    representation: { type: "VisualItem", digitally_shown_by: [IMAGE_OBJECT] },
    subject_of: { type: "LinguisticObject", digitally_carried_by: [IMAGE_OBJECT] },
  },
  reference_type: null,
};

const PERSON_URL = "https://other.example.org/person/1";
const LINKED_DATA: IntrospectResult = {
  kind: "linked_data",
  url: PERSON_URL,
  final_url: PERSON_URL,
  content_type: "application/ld+json",
  title: "Rembrandt",
  suggested: "equivalent",
  fragments: {
    equivalent: { id: PERSON_URL, type: "Person", _label: "Rembrandt" },
    subject_of: { type: "LinguisticObject", digitally_carried_by: [IMAGE_OBJECT] },
  },
  reference_type: "Person",
};

function dataTransfer(data: Record<string, string>) {
  return {
    types: Object.keys(data),
    getData: (type: string) => data[type] ?? "",
  } as unknown as DataTransfer;
}

describe("URLs from drags and text", () => {
  it("accepts one http(s) URL", () => {
    expect(isHttpUrl(" https://example.org/a ")).toBe(true);
    expect(isHttpUrl("ftp://example.org/a")).toBe(false);
    expect(isHttpUrl("https://example.org/a b")).toBe(false);
  });

  it("prefers the first uri-list entry, skipping comments, then plain text", () => {
    expect(
      urlFromDataTransfer(
        dataTransfer({
          "text/uri-list": "# a comment\r\nhttps://a.example/1\r\nhttps://a.example/2",
          "text/plain": "https://b.example/",
        }),
      ),
    ).toBe("https://a.example/1");
    expect(urlFromDataTransfer(dataTransfer({ "text/plain": " https://b.example/ " }))).toBe(
      "https://b.example/",
    );
    expect(urlFromDataTransfer(dataTransfer({ "text/plain": "not a url" }))).toBeNull();
    expect(urlFromDataTransfer(null)).toBeNull();
  });

  it("leaves workbench drags to the reference drop", () => {
    const workbench = dataTransfer({ [REF_MIME]: "{}", "text/uri-list": "https://a.example/1" });
    expect(urlFromDataTransfer(workbench)).toBeNull();
    expect(mayCarryUrl(workbench)).toBe(false);
    expect(mayCarryUrl(dataTransfer({ "text/uri-list": "x" }))).toBe(true);
    expect(mayCarryUrl(dataTransfer({ Files: "" }))).toBe(false);
  });
});

describe("addIntrospected", () => {
  it("offers the targets the result has fragments for, in order", () => {
    expect(targetsOf(IMAGE)).toEqual(["representation", "subject_of"]);
    expect(targetsOf(LINKED_DATA)).toEqual(["subject_of", "equivalent"]);
  });

  it("adds an image as a representation VisualItem", () => {
    const doc = draft();
    expect(
      addIntrospected(doc, IMAGE, "representation", {
        recordClass: "HumanMadeObject",
        origin: ORIGIN,
      }),
    ).not.toBeNull();
    expect(projected(doc).representation).toEqual([
      {
        id: "<node>",
        type: "VisualItem",
        digitally_shown_by: [{ ...IMAGE_OBJECT, id: "<node>" }],
      },
    ]);
  });

  it("adds linked data as an equivalent of the record's class", () => {
    const doc = draft();
    addIntrospected(doc, LINKED_DATA, "equivalent", { recordClass: "Person", origin: ORIGIN });
    expect(projected(doc).equivalent).toEqual([
      expect.objectContaining({ id: PERSON_URL, type: "Person" }),
    ]);
  });

  it("adds nothing for a target the result has no fragment for", () => {
    const doc = draft();
    expect(
      addIntrospected(doc, IMAGE, "equivalent", { recordClass: "Person", origin: ORIGIN }),
    ).toBeNull();
    expect(projected(doc)).not.toHaveProperty("equivalent");
  });
});

describe("drops on slots", () => {
  const images = slot({
    id: "images",
    path: "representation[VisualItem]",
    widget: "digital_object",
  });
  const pages = slot({
    id: "pages",
    path: "subject_of[LinguisticObject]",
    widget: "digital_object",
  });

  it("uses the slot's own fragment", () => {
    const doc = draft();
    addToDigitalObjectSlot(doc, images, IMAGE, { base: null, origin: ORIGIN });
    expect((projected(doc).representation as Record<string, unknown>[])[0]?.type).toBe(
      "VisualItem",
    );
  });

  it("wraps the digital object in the slot's class when the fragment is missing", () => {
    const doc = draft();
    const result: IntrospectResult = {
      ...IMAGE,
      fragments: { representation: IMAGE.fragments.representation ?? {} },
    };
    addToDigitalObjectSlot(doc, pages, result, { base: null, origin: ORIGIN });
    expect(projected(doc).subject_of).toEqual([
      {
        id: "<node>",
        type: "LinguisticObject",
        digitally_carried_by: [{ ...IMAGE_OBJECT, id: "<node>" }],
      },
    ]);
  });

  it("types a reference by what the server found, within the slot's classes", () => {
    const owner = slot({
      id: "owner",
      path: "current_owner",
      widget: "entity_ref",
      allowed_classes: ["Person", "Group"],
    });
    expect(referenceClassFor(owner, LINKED_DATA)).toBe("Person");
    expect(referenceClassFor(owner, { ...LINKED_DATA, reference_type: "Place" })).toBeNull();
    expect(referenceClassFor(owner, IMAGE)).toBeNull();
    const place = slot({
      id: "place",
      path: "took_place_at",
      widget: "entity_ref",
      allowed_classes: ["Place"],
    });
    expect(referenceClassFor(place, IMAGE)).toBe("Place");
  });
});
