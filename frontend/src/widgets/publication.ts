/**
 * The publication of a text (issue #204, `docs/pattern-ranking.md` Wave 2 item 4): an
 * `Activity` the text is `used_for`, classified as Publishing (aat:300054686), carried out by
 * the publisher, with a date (`timespan`) and a place (`took_place_at`), as the linked.art
 * Document page ("Creation and Publication") and the LUX and YUL records write it. The
 * `publication` widget lists every activity at its path; this module says which of them are
 * publications, what a new one starts as, and what a Grid cell shows of each.
 */
import type { JsonObject } from "../crdt/rules.ts";
import { type EquivalentsOf, isConcept } from "../vocab/concepts.ts";
import { isOfKind, newActivity, PUBLICATION_KIND, PUBLISHING } from "./activityKinds.ts";

export { PUBLISHING };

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

/**
 * Whether a type (a `classified_as` value) is Publishing: aat:300054686 itself, or a concept
 * that stands for it (LUX's own Publishing concept does).
 */
export function isPublishingType(type: unknown, known: EquivalentsOf): boolean {
  return isConcept(type, PUBLISHING, known);
}

/** Whether an activity (its JSON) is a publication: one of its types is Publishing. */
export function isPublication(activity: unknown, known: EquivalentsOf): boolean {
  return isOfKind(activity, PUBLICATION_KIND, known);
}

/** What "Add publication" adds: an `Activity` classified as Publishing, in one write. */
export function newPublication(): JsonObject {
  return newActivity(PUBLICATION_KIND);
}

/** One activity of a `publication` Grid cell. */
export interface PublicationSummary {
  /** Classified as Publishing. */
  publication: boolean;
  /** The labels of its types other than Publishing. */
  types: string[];
  /** The labels of who carried it out (the publisher). */
  agents: string[];
  /** The labels of where it took place. */
  places: string[];
  /** Its date as written: the time-span's name, else its years; `null` without one. */
  date: string | null;
}

/** The year of an `xsd:dateTime` string (with its sign), or `null`. */
function yearOf(value: unknown): string | null {
  if (typeof value !== "string") {
    return null;
  }
  const match = /^(-?\d{1,})-/.exec(value);
  return match?.[1] === undefined ? null : String(Number(match[1]));
}

/** A time-span as one line: its first name's content, else its `_label`, else its years. */
export function timespanText(timespan: unknown): string | null {
  if (!isObject(timespan)) {
    return null;
  }
  for (const name of asArray(timespan.identified_by)) {
    if (isObject(name) && typeof name.content === "string" && name.content !== "") {
      return name.content;
    }
  }
  if (typeof timespan._label === "string" && timespan._label !== "") {
    return timespan._label;
  }
  const begin = yearOf(timespan.begin_of_the_begin);
  const end = yearOf(timespan.end_of_the_end);
  if (begin !== null && end !== null && begin !== end) {
    return `${begin}–${end}`;
  }
  return begin ?? end;
}

/**
 * The activities of a `publication` column's cell, one per activity at the slot path, each with
 * the labels `label` gives its references (`null`: not shown).
 */
export function publicationSummaries(
  activities: readonly unknown[],
  label: (reference: unknown) => string | null,
  known: EquivalentsOf,
): PublicationSummary[] {
  const labels = (values: unknown) =>
    asArray(values)
      .map(label)
      .filter((text): text is string => text !== null && text !== "");
  return activities.filter(isObject).map((activity) => ({
    publication: isPublication(activity, known),
    types: labels(asArray(activity.classified_as).filter((type) => !isPublishingType(type, known))),
    agents: labels(activity.carried_out_by),
    places: labels(activity.took_place_at),
    date: timespanText(activity.timespan),
  }));
}
