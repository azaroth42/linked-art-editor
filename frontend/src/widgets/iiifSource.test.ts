import { describe, expect, it } from "vitest";

import {
  DIGITAL_IMAGE,
  iiifSourceOf,
  imageRegionUrl,
  regionRepresentation,
  xywhOf,
} from "./iiifSource.ts";

const MANIFEST = "https://iiif.example.org/manifest/1";
const SERVICE = "https://images.example.org/iiif/3/abc";

describe("iiifSourceOf", () => {
  it("finds a manifest by its conformance", () => {
    expect(
      iiifSourceOf({
        type: "DigitalObject",
        conforms_to: [{ id: "http://iiif.io/api/presentation/3/context.json" }],
        access_point: [{ id: MANIFEST }],
      }),
    ).toEqual({ manifestId: MANIFEST, imageService: null });
  });

  it("finds an image service on a DigitalService, an info.json or an Image API request", () => {
    expect(
      iiifSourceOf({
        type: "DigitalObject",
        digitally_available_via: [
          {
            type: "DigitalService",
            conforms_to: [{ id: "http://iiif.io/api/image" }],
            access_point: [{ id: `${SERVICE}/info.json` }],
          },
        ],
      }),
    ).toEqual({ manifestId: null, imageService: SERVICE });
    expect(iiifSourceOf({ access_point: [{ id: `${SERVICE}/info.json` }] })).toEqual({
      manifestId: null,
      imageService: SERVICE,
    });
    expect(iiifSourceOf({ access_point: [{ id: `${SERVICE}/full/max/0/default.jpg` }] })).toEqual({
      manifestId: null,
      imageService: SERVICE,
    });
    expect(
      iiifSourceOf({ access_point: [{ id: `${SERVICE}/10,20,30,40/!200,200/90/gray.png` }] }),
    ).toEqual({ manifestId: null, imageService: SERVICE });
  });

  it("is null for plain images, pages and non-http access points", () => {
    expect(iiifSourceOf({ access_point: [{ id: "https://example.org/a.jpg" }] })).toBeNull();
    expect(
      iiifSourceOf({
        conforms_to: [{ id: "http://iiif.io/api/presentation/3/context.json" }],
        access_point: [{ id: "javascript:alert(1)" }],
      }),
    ).toBeNull();
    expect(iiifSourceOf(null)).toBeNull();
    expect(iiifSourceOf("x")).toBeNull();
  });
});

describe("region fragments", () => {
  it("builds an Image API region request", () => {
    expect(imageRegionUrl(SERVICE, { x: 1, y: 2, width: 30, height: 40 })).toBe(
      `${SERVICE}/1,2,30,40/max/0/default.jpg`,
    );
  });

  it("reads xywh media fragments", () => {
    expect(xywhOf("https://c.example/canvas/1#xywh=1,2,3,4")).toEqual({
      x: 1,
      y: 2,
      width: 3,
      height: 4,
    });
    expect(xywhOf("https://c.example/canvas/1#xywh=pixel:5,6,7,8")?.width).toBe(7);
    expect(xywhOf("https://c.example/canvas/1")).toBeNull();
  });

  it("wraps a region as a VisualItem shown by a Digital Image", () => {
    const target = `${SERVICE}/1,2,3,4/max/0/default.jpg`;
    expect(
      regionRepresentation({
        target,
        conformsTo: "http://iiif.io/api/image",
        format: "image/jpeg",
      }),
    ).toEqual({
      type: "VisualItem",
      digitally_shown_by: [
        {
          type: "DigitalObject",
          classified_as: [{ id: DIGITAL_IMAGE, type: "Type" }],
          format: "image/jpeg",
          conforms_to: [{ id: "http://iiif.io/api/image", type: "InformationObject" }],
          access_point: [{ id: target, type: "DigitalObject" }],
        },
      ],
    });
    const canvas = regionRepresentation({
      target: "https://c.example/canvas/1#t=1,2",
      conformsTo: null,
      format: null,
    });
    const object = (canvas.digitally_shown_by as Record<string, unknown>[])[0];
    expect(object).not.toHaveProperty("format");
    expect(object).not.toHaveProperty("conforms_to");
  });
});
