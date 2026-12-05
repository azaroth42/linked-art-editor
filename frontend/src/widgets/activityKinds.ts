/**
 * The kinds of activity list the `publication` and `professional_activity` widgets edit: every
 * `Activity` at the slot path, those of the widget's kind (classified as its concept, or as a
 * concept that names it as an `equivalent`, as LUX's own concepts do) named and labelled as such,
 * the others as plain activities. "Add …" adds an activity of the kind in one write; "Add other
 * activity" an untyped one. Every other property of an activity stays in the record untouched.
 *
 * - **Publication** (issue #204, ADR-0060): a text `used_for` an activity classified as
 *   Publishing (aat:300054686), whose agents are its publishers.
 * - **Professional activity** (issues #199, #200; `docs/pattern-ranking.md` Wave 3 item 12): a
 *   person or group `carried_out` an activity classified as Professional Activities
 *   (aat:300393177), with when (`timespan`) and where (`took_place_at`) they were active and,
 *   optionally, a more specific type (Painter), as the linked.art Actors page ("Active Dates")
 *   models it. The person or group is who carried it out, so it has no agents of its own.
 */
import type { JsonObject } from "../crdt/rules.ts";
import type { EventField } from "./events.ts";
import { AAT } from "./languages.ts";

/** One kind of activity list. */
export interface ActivityKind {
  /** The concept an activity of this kind is classified as. */
  type: string;
  /** The sub-fields of an activity of this kind, in form order. */
  fields: readonly EventField[];
  /** The sub-fields of any other activity at the path, in form order. */
  otherFields: readonly EventField[];
  /** i18n keys (`editor`): an activity of this kind, `{number}`. */
  entryKey: string;
  /** Any other activity, `{number}`. */
  otherKey: string;
  /** The add buttons. */
  addKey: string;
  addOtherKey: string;
  /** Sub-field labels of this kind that differ from the `event` widget's (`{name}`). */
  labelKeys: Partial<Record<EventField, string>>;
  /** `data-testid` of each entry. */
  testId: string;
}

/** Publishing (aat:300054686), the type of a publication activity. */
export const PUBLISHING = `${AAT}300054686`;

/** Professional Activities (aat:300393177): when and where an actor was professionally active. */
export const PROFESSIONAL_ACTIVITIES = `${AAT}300393177`;

/** Publisher, date, place, then the type. */
const PUBLICATION_FIELDS: readonly EventField[] = [
  "carried_out_by",
  "timespan",
  "took_place_at",
  "classified_as",
];

export const PUBLICATION_KIND: ActivityKind = {
  type: PUBLISHING,
  fields: PUBLICATION_FIELDS,
  otherFields: PUBLICATION_FIELDS,
  entryKey: "widgets.publication.publication",
  otherKey: "widgets.publication.activity",
  addKey: "widgets.publication.add_publication",
  addOtherKey: "widgets.publication.add_activity",
  labelKeys: { carried_out_by: "widgets.publication.publisher" },
  testId: "publication-entry",
};

export const PROFESSIONAL_ACTIVITY_KIND: ActivityKind = {
  type: PROFESSIONAL_ACTIVITIES,
  fields: ["timespan", "took_place_at", "classified_as"],
  // What the `event` widget showed for every activity carried out (`events.ts`).
  otherFields: ["classified_as", "carried_out_by", "timespan", "took_place_at"],
  entryKey: "widgets.professional_activity.entry",
  otherKey: "widgets.professional_activity.activity",
  addKey: "widgets.professional_activity.add",
  addOtherKey: "widgets.professional_activity.add_activity",
  labelKeys: {
    timespan: "widgets.professional_activity.timespan",
    took_place_at: "widgets.professional_activity.took_place_at",
  },
  testId: "professional-activity-entry",
};

type Json = Record<string, unknown>;

function asArray(value: unknown): unknown[] {
  if (value === undefined || value === null) {
    return [];
  }
  return Array.isArray(value) ? value : [value];
}

function isObject(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function idOf(value: unknown): string | null {
  return isObject(value) && typeof value.id === "string" ? value.id : null;
}

/** Whether a type (a `classified_as` value) is `uri`, or a concept naming it as an `equivalent`. */
export function isTypeOf(type: unknown, uri: string): boolean {
  if (idOf(type) === uri) {
    return true;
  }
  return isObject(type) && asArray(type.equivalent).some((other) => idOf(other) === uri);
}

/** Whether an activity (its JSON) is of `kind`: one of its types is the kind's concept. */
export function isOfKind(activity: unknown, kind: ActivityKind): boolean {
  return isObject(activity) && asArray(activity.classified_as).some((t) => isTypeOf(t, kind.type));
}

/** What "Add …" adds: an `Activity` classified as the kind's concept, in one write. */
export function newActivity(kind: ActivityKind): JsonObject {
  return { type: "Activity", classified_as: [{ id: kind.type, type: "Type" }] };
}
