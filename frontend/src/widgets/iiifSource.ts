/**
 * What a `DigitalObject` in the record shows in the IIIF viewer (Step 2.12), by the rules the
 * Public Reader uses (`backend/src/lae/reader/iiif.py`): a Manifest when it `conforms_to` the
 * IIIF Presentation API; an image service when it, or a `DigitalService` it is
 * `digitally_available_via`, conforms to the Image API, or when its access point is an
 * `info.json` or an Image API request URL. Also the fragments the viewer writes back.
 */

const PRESENTATION_API = /^https?:\/\/iiif\.io\/api\/presentation(?:\/|$)/;
const IMAGE_API = /^https?:\/\/iiif\.io\/api\/image(?:\/|$)/;
const IMAGE_URL =
  /^(https?:\/\/[^?#]+?)\/(?:full|square|\d+(?:\.\d+)?(?:,\d+(?:\.\d+)?){3}|pct:[\d.]+(?:,[\d.]+){3})\/[^/?#]+\/!?\d+(?:\.\d+)?\/[a-z]+\.[a-z0-9]+$/;
const HTTP = /^https?:\/\/\S+$/;

/** The Art & Architecture Thesaurus concept "digital images". */
export const DIGITAL_IMAGE = "http://vocab.getty.edu/aat/300215302";
export const IMAGE_API_ID = "http://iiif.io/api/image";

export interface IiifSource {
  manifestId: string | null;
  imageService: string | null;
}

function list(value: unknown): Record<string, unknown>[] {
  const items = Array.isArray(value) ? value : value === undefined ? [] : [value];
  return items.filter(
    (item): item is Record<string, unknown> => typeof item === "object" && item !== null,
  );
}

function ids(value: unknown): string[] {
  return list(value)
    .map((item) => item.id)
    .filter((id): id is string => typeof id === "string" && HTTP.test(id));
}

function conformsTo(node: Record<string, unknown>, pattern: RegExp): boolean {
  return list(node.conforms_to).some(
    (item) => typeof item.id === "string" && pattern.test(item.id),
  );
}

/** The IIIF resource a `DigitalObject` (as JSON) points at, or `null`. */
export function iiifSourceOf(digitalObject: unknown): IiifSource | null {
  if (typeof digitalObject !== "object" || digitalObject === null) {
    return null;
  }
  const node = digitalObject as Record<string, unknown>;
  const points = ids(node.access_point);
  if (conformsTo(node, PRESENTATION_API) && points[0] !== undefined) {
    return { manifestId: points[0], imageService: null };
  }
  for (const service of list(node.digitally_available_via)) {
    const servicePoint = ids(service.access_point)[0];
    if (conformsTo(service, IMAGE_API) && servicePoint !== undefined) {
      return { manifestId: null, imageService: servicePoint.replace(/\/info\.json$/, "") };
    }
  }
  for (const point of points) {
    if (point.endsWith("/info.json")) {
      return { manifestId: null, imageService: point.slice(0, -"/info.json".length) };
    }
    const match = IMAGE_URL.exec(point);
    if (match?.[1] !== undefined) {
      return { manifestId: null, imageService: match[1] };
    }
  }
  if (conformsTo(node, IMAGE_API) && points[0] !== undefined) {
    return { manifestId: null, imageService: points[0] };
  }
  return null;
}

/** A region or time segment the viewer adds to the record as a new image. */
export interface ViewerFragment {
  /** The access point: an Image API region URL, or a Canvas with `#xywh=` or `#t=`. */
  target: string;
  /** The standard it conforms to, if any (the Image API for a region URL). */
  conformsTo: string | null;
  /** Its media type, if known. */
  format: string | null;
}

/**
 * The `representation` entry for a region or time segment: a `VisualItem` shown by a
 * `DigitalObject` (Digital Image) whose access point is the region.
 */
export function regionRepresentation(fragment: ViewerFragment): Record<string, unknown> {
  const object: Record<string, unknown> = {
    type: "DigitalObject",
    classified_as: [{ id: DIGITAL_IMAGE, type: "Type" }],
  };
  if (fragment.format !== null) {
    object.format = fragment.format;
  }
  if (fragment.conformsTo !== null) {
    object.conforms_to = [{ id: fragment.conformsTo, type: "InformationObject" }];
  }
  object.access_point = [{ id: fragment.target, type: "DigitalObject" }];
  return { type: "VisualItem", digitally_shown_by: [object] };
}

/** An Image API request for a region of a service: `{service}/x,y,w,h/max/0/default.jpg`. */
export function imageRegionUrl(
  service: string,
  box: { x: number; y: number; width: number; height: number },
): string {
  return `${service}/${[box.x, box.y, box.width, box.height].join(",")}/max/0/default.jpg`;
}

/** Parse a Media Fragment `xywh=` out of an id (`…#xywh=1,2,3,4`), rounded, or `null`. */
export function xywhOf(id: string): { x: number; y: number; width: number; height: number } | null {
  const match = /#xywh=(?:pixel:)?([-\d.]+),([-\d.]+),([-\d.]+),([-\d.]+)/.exec(id);
  if (match === null) {
    return null;
  }
  const [x, y, width, height] = match.slice(1).map(Number) as [number, number, number, number];
  if ([x, y, width, height].some((n) => !Number.isFinite(n))) {
    return null;
  }
  return { x, y, width, height };
}
