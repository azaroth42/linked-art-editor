/**
 * An exhibition (issue #208, `docs/pattern-ranking.md` Wave 3 item 9), as the linked.art
 * Exhibitions page models it:
 *
 * - the **exhibition** is an `Activity` record classified as Exhibition (aat:300054766): the
 *   showing of objects at one place (`took_place_at`) and time (`timespan`), organized by
 *   `carried_out_by`;
 * - its **concept**, the idea of the exhibition with its subjects and curators, is an abstract
 *   work of its own: a `PropositionalObject` record classified as Exhibition (aat:300417531)
 *   that the activity is `influenced_by`; it can exist without the activity (a cancelled
 *   exhibition);
 * - the **objects** it shows are the members of a `Set` record (classified as Exhibition
 *   Collection, aat:300378926) that the activity `used_specific_object`; an object is a member
 *   through its own `member_of`;
 * - an exhibition at **several venues** is an activity classified as Exhibition at Several
 *   Venues (aat:300054773); each venue is an exhibition record of its own, with its own place,
 *   dates, organizer and set, that is `part_of` it. `event.json` has no `part`, so the venues
 *   are never embedded.
 *
 * This module says what the `exhibition` widget recognises and what the records it creates
 * start as. Everything it creates is a record of its own (`POST /api/records` with a template);
 * the widget writes only references into the record being edited.
 */
import type { JsonObject } from "../crdt/rules.ts";
import { type EquivalentsOf, isConcept } from "../vocab/concepts.ts";
import { AAT } from "./languages.ts";

/** Exhibition (aat:300054766): the type of an exhibition activity at one venue. */
export const EXHIBITION = `${AAT}300054766`;

/** Exhibition at Several Venues (aat:300054773): a travelling exhibition, whose venues are parts. */
export const TRAVELLING_EXHIBITION = `${AAT}300054773`;

/** Exhibition (aat:300417531): the type of the concept of an exhibition (a PropositionalObject). */
export const EXHIBITION_CONCEPT = `${AAT}300417531`;

/** Exhibition Collection (aat:300378926): the type of the set of objects an exhibition shows. */
export const EXHIBITION_COLLECTION = `${AAT}300378926`;

/** Primary Name (aat:300404670). */
const PRIMARY_NAME = `${AAT}300404670`;

/** The path of an exhibition's concepts: the abstract works the activity is influenced by. */
export const CONCEPT_PATH = "influenced_by[PropositionalObject]";

/** The path of an exhibition's sets of objects. */
export const OBJECTS_PATH = "used_specific_object[Set]";

/** The backlinks group of the venues of an exhibition at several venues. */
export const VENUE_TERM = "part_of";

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

/** Whether `types` (a `classified_as`) make an activity an exhibition, at one or several venues. */
export function hasExhibitionType(types: unknown, known: EquivalentsOf): boolean {
  return (
    hasTravellingType(types, known) ||
    asArray(types).some((type) => isConcept(type, EXHIBITION, known))
  );
}

/** Whether `types` make an activity an exhibition at several venues. */
export function hasTravellingType(types: unknown, known: EquivalentsOf): boolean {
  return asArray(types).some((type) => isConcept(type, TRAVELLING_EXHIBITION, known));
}

/** Whether a record (its JSON) is an exhibition: an `Activity` typed Exhibition (at several venues). */
export function isExhibition(record: unknown, known: EquivalentsOf): boolean {
  return (
    isObject(record) && record.type === "Activity" && hasExhibitionType(record.classified_as, known)
  );
}

function primaryName(title: string): JsonObject {
  return {
    type: "Name",
    content: title,
    classified_as: [{ id: PRIMARY_NAME, type: "Type", _label: "Primary Name" }],
  };
}

/** A reference with its label, when it has one. */
export interface LabelledReference {
  id: string;
  label: string | null;
}

function reference(target: LabelledReference, type: string): JsonObject {
  const out: JsonObject = { id: target.id, type };
  if (target.label !== null && target.label !== "") {
    out._label = target.label;
  }
  return out;
}

/** What a new exhibition concept starts as: named like the exhibition, typed Exhibition. */
export function conceptFor(title: string): JsonObject {
  return {
    identified_by: [primaryName(title)],
    classified_as: [{ id: EXHIBITION_CONCEPT, type: "Type", _label: "Exhibition" }],
  };
}

/** What a new set of exhibited objects starts as: named like the exhibition, typed Exhibition Collection. */
export function objectSetFor(title: string): JsonObject {
  return {
    identified_by: [primaryName(title)],
    classified_as: [{ id: EXHIBITION_COLLECTION, type: "Type", _label: "Exhibition Collection" }],
  };
}

/**
 * What a new venue of an exhibition at several venues starts as: an exhibition named like it,
 * `part_of` it (one reference: `part_of` is single-valued in `event.json`), influenced by the
 * same concepts. Its place, dates, organizer and set are the venue's own and are left to fill in.
 */
export function venueFor(
  exhibition: LabelledReference,
  title: string,
  concepts: readonly LabelledReference[],
): JsonObject {
  const venue: JsonObject = {
    identified_by: [primaryName(title)],
    classified_as: [{ id: EXHIBITION, type: "Type", _label: "Exhibition" }],
    part_of: reference(exhibition, "Activity"),
  };
  if (concepts.length > 0) {
    venue.influenced_by = concepts.map((concept) => reference(concept, "PropositionalObject"));
  }
  return venue;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * The record id of `uri` when it is a record of this installation, else `null`. A local record
 * URI is the installation's base URI followed by the record id (`lae.ids.record_uri`), and
 * `recordUri` (the record being edited) is one, so a URI with the same base and a UUID after it
 * is local.
 */
export function localRecordId(uri: string, recordUri: string): string | null {
  const cut = recordUri.lastIndexOf("/") + 1;
  if (cut <= 0 || !UUID.test(recordUri.slice(cut))) {
    return null;
  }
  const base = recordUri.slice(0, cut);
  if (!uri.startsWith(base)) {
    return null;
  }
  const rest = uri.slice(base.length);
  return UUID.test(rest) ? rest : null;
}
