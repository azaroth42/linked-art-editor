/**
 * The standard a digital object conforms to (`conforms_to`, issue #206; `docs/pattern-ranking.md`
 * Wave 2 item 7), as the linked.art Digital Integration page models IIIF:
 *
 * - a IIIF manifest is a `DigitalObject` that `conforms_to` the Presentation API. Yale's records
 *   and the link lookup (`POST /api/introspect`, Step 2.12) write the versioned context
 *   (`http://iiif.io/api/presentation/3/context.json`), the linked.art page the API's top URI;
 * - a IIIF image is a `DigitalObject` (the image) `digitally_available_via` a `DigitalService` that
 *   `conforms_to` the Image API (`http://iiif.io/api/image`), the service's address its
 *   `access_point`.
 *
 * The `digital_object` widget offers the standards of the named Value Set
 * {@link DIGITAL_STANDARDS} by name, any other by its web address; it edits an image's IIIF image
 * service ({@link SERVICE}); and when a web address typed or pasted into it turns out to be a IIIF
 * manifest or image service, it completes the digital object from the lookup
 * ({@link completeFromLookup}) as a drop of the same link would have written it.
 */
import * as Y from "yjs";

import {
  addNode,
  addReference,
  getPath,
  listEntries,
  removeEntry,
  setScalar,
  valueToJson,
  type YMap,
} from "../crdt/paths.ts";
import type { JsonObject } from "../crdt/rules.ts";
import type { IntrospectResult } from "../editor/introspection.ts";
import { digitalObjectOf } from "../editor/introspection.ts";
import { referencesAt, replaceFirstReference } from "./edits.ts";

/** The Value Set of standards the widget offers (named, not bound: advisory). */
export const DIGITAL_STANDARDS = "vocab:digital_standards";

/** The class of a `conforms_to` reference. */
export const STANDARD_TYPE = "InformationObject";

/** The class of an `access_point` reference. */
export const ACCESS_POINT_TYPE = "DigitalObject";

/** The IIIF Image API, which an image service `conforms_to` (linked.art; the link lookup). */
export const IIIF_IMAGE_API = "http://iiif.io/api/image";

/** An image's IIIF image services, from the image's `DigitalObject`. */
export const SERVICE = "digitally_available_via[DigitalService]";

/** The keys of a service that the image service field writes or that say nothing. */
const SERVICE_KEYS = new Set(["id", "type", "_label", "access_point", "conforms_to", "format"]);

/** The lookups that complete a digital object (the others only add what a drop adds). */
const COMPLETED_KINDS = new Set(["iiif_manifest", "iiif_image"]);

type Json = Record<string, unknown>;

function isObject(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asArray(value: unknown): unknown[] {
  if (value === undefined || value === null) {
    return [];
  }
  return Array.isArray(value) ? value : [value];
}

/** Whether a JSON value is a reference: an `id` and nothing but `type` and `_label`. */
function isReference(value: unknown): value is { id: string; type?: string; _label?: string } {
  return (
    isObject(value) &&
    typeof value.id === "string" &&
    Object.keys(value).every((key) => key === "id" || key === "type" || key === "_label")
  );
}

/** Whether a Yjs map is still in its document (not removed meanwhile by anyone). */
function isLive(map: YMap): boolean {
  return map.doc !== null && map._item?.deleted !== true;
}

/** The `id` of the first reference of `property` from `base`, or `null`. */
export function firstReferenceId(doc: Y.Doc, property: string, base: YMap | null): string | null {
  return referencesAt(doc, property, base)[0]?.reference.id ?? null;
}

/** A IIIF image service address as typed: without a trailing `/info.json` or `/`. */
export function serviceAddress(uri: string): string {
  return uri.replace(/\/info\.json$/i, "").replace(/\/+$/, "");
}

/**
 * After the image service address of `object` (an image's `DigitalObject`) was written: a new
 * address gives a service without a standard the IIIF Image API; a removed one removes the
 * service if it now holds nothing but its standard, media type and label. Call inside the
 * transaction of the address write.
 */
export function afterServiceWrite(
  doc: Y.Doc,
  object: YMap,
  uri: string | null,
  options: { origin: object },
): void {
  const { origin } = options;
  const [entry] = listEntries(doc, SERVICE, { base: object });
  if (entry === undefined) {
    return;
  }
  const [key, service] = entry;
  if (uri !== null) {
    if (getPath(doc, "conforms_to", { base: service }).length === 0) {
      addReference(doc, "conforms_to", IIIF_IMAGE_API, {
        base: service,
        origin,
        type: STANDARD_TYPE,
      });
    }
    return;
  }
  const json = valueToJson(service) as Json;
  const empty =
    asArray(json.access_point).length === 0 &&
    Object.keys(json).every((name) => SERVICE_KEYS.has(name));
  if (empty) {
    removeEntry(doc, "digitally_available_via", key, { base: object, origin });
  }
}

/** Whether `object` (a `DigitalObject`) has a standard or a service already. */
export function hasStandardOrService(doc: Y.Doc, object: YMap): boolean {
  return (
    getPath(doc, "conforms_to", { base: object }).length > 0 ||
    getPath(doc, "digitally_available_via", { base: object }).length > 0
  );
}

/** Keys of a looked-up digital object that a completion does not copy (the address is apart). */
const NOT_COMPLETED = new Set(["id", "type", "_label", "access_point"]);

/** The digital object a lookup offers for a slot whose property is `own`, if any. */
function lookedUpObject(result: IntrospectResult, own: string | null): JsonObject | null {
  const fragments = result.fragments as Record<string, Json | undefined>;
  const first = own === null ? undefined : fragments[own];
  return (
    digitalObjectOf(first) ??
    digitalObjectOf(fragments.representation) ??
    digitalObjectOf(fragments.subject_of)
  );
}

/**
 * Complete the digital object `object` whose web address `typed` was just written, from what
 * the lookup of that address found (`result`), if it is a IIIF manifest or image service and the
 * object still has that address, no standard and no service. Everything the looked-up digital
 * object has that `object` lacks is added: a manifest's standard, media type and title; an
 * image's type, media type and IIIF image service (with its standard), the image's address then
 * becoming that of the full image, as a drop of the same link writes it (`classify.py`). Nothing
 * `object` already has is changed. One transaction with `origin`; returns whether it wrote.
 */
export function completeFromLookup(
  doc: Y.Doc,
  object: YMap,
  typed: string,
  result: IntrospectResult,
  options: { origin: object; own: string | null },
): boolean {
  const { origin } = options;
  if (!COMPLETED_KINDS.has(result.kind) || !isLive(object)) {
    return false;
  }
  const found = lookedUpObject(result, options.own);
  if (found === null) {
    return false;
  }
  let wrote = false;
  doc.transact(() => {
    const current = valueToJson(object) as Json;
    const address = asArray(current.access_point).find(isReference)?.id;
    if (
      address !== typed ||
      asArray(current.conforms_to).length > 0 ||
      asArray(current.digitally_available_via).length > 0
    ) {
      return;
    }
    for (const [key, value] of Object.entries(found)) {
      if (NOT_COMPLETED.has(key) || key in current) {
        continue;
      }
      if (typeof value === "string") {
        setScalar(doc, key, value, { base: object, origin });
      } else {
        for (const item of asArray(value)) {
          if (isReference(item)) {
            addReference(doc, key, item.id, { base: object, origin, type: item.type ?? null });
          } else if (isObject(item)) {
            addNode(doc, key, structuredClone(item) as JsonObject, { base: object, origin });
          }
        }
      }
      wrote = true;
    }
    // An image service typed as the image's address: the image is the service's full image.
    const image = asArray(found.access_point).find(isReference)?.id;
    if (result.kind === "iiif_image" && image !== undefined && image !== typed) {
      replaceFirstReference(doc, "access_point", image, {
        base: object,
        origin,
        type: ACCESS_POINT_TYPE,
      });
      wrote = true;
    }
  }, origin);
  return wrote;
}

/**
 * The `DigitalObject` map a `digital_object` field edits: `base` itself (`prefix` `""`), else the
 * first digital object under `base` at `prefix` (`digitally_shown_by[DigitalObject].`), if any.
 */
export function digitalObjectAt(doc: Y.Doc, base: YMap, prefix: string): YMap | null {
  if (prefix === "") {
    return base;
  }
  const found = getPath(doc, prefix.replace(/\.$/, ""), { base })[0];
  return found instanceof Y.Map ? (found as YMap) : null;
}
