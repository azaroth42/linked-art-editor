/**
 * Attribute assignments (`attributed_by[AttributeAssignment]`, the linked.art Assertion page):
 * what one assigns, and to which property (`assigned_property`).
 *
 * `assigned_property` is chosen from a fixed list, the properties the vendored JSON Schema allows
 * on the class of the node that has the assignment (owner decision A3 on epic #197): an object's
 * assignments may assign `produced_by` or `made_of`, a production's `part` or `carried_out_by`.
 * The list is `schemaProperties.json`, which `scripts/generate_schema_properties.py` writes from
 * `profiles/schema` (`lae.validation.schema_properties`; a backend test fails when it is stale).
 *
 * The uncertain and former attributions of a production (Wave 3 item 10 of
 * `docs/pattern-ranking.md`; ADR-0067) are such assignments on the `Production`, as the Assertion
 * page ("Uncertain or Former Assignments") and LUX write them: typed with an attribution
 * qualifier ("Possibly by"), assigning a `Production` that the agents carried out, as a `part`.
 */
import * as Y from "yjs";

import { getPath, listEntries, removeEntry, removeValue, type YMap } from "../crdt/paths.ts";
import { formatPath, parsePath } from "../crdt/pathSyntax.ts";
import { projectObject } from "../crdt/project.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { eventClass } from "./events.ts";
import SCHEMA_PROPERTIES from "./schemaProperties.json";

const AAT = "http://vocab.getty.edu/aat/";

/** The assignments of a node, from the node. */
export const ATTRIBUTIONS = "attributed_by[AttributeAssignment]";

/** The Value Set of the qualifier of an attribution (named by the widget, not bound). */
export const ATTRIBUTION_QUALIFIERS = "vocab:attribution_qualifiers";

/** "Possibly by" (aat:300404272), the qualifier of the linked.art example and of a new attribution. */
export const POSSIBLY_BY = `${AAT}300404272`;

const PROPERTIES: Readonly<Record<string, readonly string[]>> = SCHEMA_PROPERTIES;

/** The properties an assignment on a node of `subjectClass` may assign (sorted; `[]` if unknown). */
export function assignableProperties(subjectClass: string | null): readonly string[] {
  return subjectClass === null ? [] : (PROPERTIES[subjectClass] ?? []);
}

/**
 * The class of the node that has the assignments a slot path addresses (the subject of what they
 * assign): the record's class for `attributed_by[…]` at the root, else the class of the node the
 * path's parent addresses (`produced_by.attributed_by[…]` → `Production`).
 */
export function subjectClassOf(slotPath: string, recordClass: string): string | null {
  const segments = parsePath(slotPath);
  if (segments.length <= 1) {
    return recordClass;
  }
  return eventClass(formatPath(segments.slice(0, -1)));
}

/** Properties whose value is an embedded activity, with its class, by subject class. */
const EMBEDDED_ACTIVITIES: ReadonlyMap<string, ReadonlyMap<string, string>> = new Map([
  ["Production", new Map([["part", "Production"]])],
  ["Creation", new Map([["part", "Creation"]])],
]);

/** Properties of any record whose value is an embedded activity, with its class. */
const RECORD_ACTIVITIES: ReadonlyMap<string, string> = new Map([
  ["produced_by", "Production"],
  ["created_by", "Creation"],
]);

/**
 * The class of the embedded activity an assignment on a `subjectClass` assigns as
 * `property`, if it assigns one: a production's or creation's `part`, an object's `produced_by`,
 * a work's `created_by`. Its agents are what such an assignment says made the work. `null` for
 * any other property, whose value is a reference.
 */
export function assignedActivityClass(
  subjectClass: string | null,
  property: string | null,
): string | null {
  if (subjectClass === null || property === null) {
    return null;
  }
  const own = EMBEDDED_ACTIVITIES.get(subjectClass)?.get(property);
  if (own !== undefined) {
    return own;
  }
  return assignableProperties(subjectClass).includes(property)
    ? (RECORD_ACTIVITIES.get(property) ?? null)
    : null;
}

/** The class of an activity's attributions' assigned parts: `Creation` or `Production`. */
export function partClass(activityClass: string | null): string {
  return activityClass === "Creation" ? "Creation" : "Production";
}

/** A new uncertain attribution of `activityClass`: "Possibly by", assigning a `part`. */
export function newAttribution(): JsonObject {
  return {
    type: "AttributeAssignment",
    classified_as: [{ id: POSSIBLY_BY, type: "Type" }],
    assigned_property: "part",
  };
}

/**
 * How an attribution of a production names its artist, from its `assigned_property`: `part` (or
 * none, as LUX writes it) assigns a part carried out by the agents; `carried_out_by` assigns the
 * agents themselves; anything else is another assertion about the production.
 */
export type AttributionKind = "part" | "agents" | "other";

export function attributionKind(property: unknown): AttributionKind {
  if (property === undefined || property === null || property === "part") {
    return "part";
  }
  return property === "carried_out_by" ? "agents" : "other";
}

/** The keys an embedded node holds when it says nothing (`id`, `type`, `_label`). */
const EMPTY_KEYS: ReadonlySet<string> = new Set(["id", "type", "_label"]);

/**
 * Remove the `assigned` nodes of class `cls` of `assignment` that hold nothing else (after their
 * last agent was removed), in the caller's transaction. A node with anything else (a place, a
 * date, a role) is kept.
 */
export function pruneAssigned(
  doc: Y.Doc,
  assignment: YMap,
  cls: string,
  options: { origin: object },
): void {
  const empty = (map: YMap) =>
    map.get("type") === cls && Object.keys(projectObject(map)).every((key) => EMPTY_KEYS.has(key));
  const entries = listEntries(doc, "assigned", { base: assignment });
  for (const [key, map] of entries) {
    if (empty(map)) {
      removeEntry(doc, "assigned", key, { base: assignment, origin: options.origin });
    }
  }
  if (entries.length === 0) {
    const single = getPath(doc, "assigned", { base: assignment })[0];
    if (single instanceof Y.Map && empty(single as YMap)) {
      removeValue(doc, "assigned", { base: assignment, origin: options.origin });
    }
  }
}

/**
 * Remove the attribution `key` of the activity at `path` (from `base`), and the activity too if
 * that leaves it holding nothing (the first attribution of an object without a production
 * created it, R21), in one transaction: adding an attribution and removing it again changes
 * nothing.
 */
export function removeAttribution(
  doc: Y.Doc,
  path: string,
  key: string,
  options: { base: YMap | null; origin: object },
): void {
  doc.transact(() => {
    removeEntry(doc, `${path}.${ATTRIBUTIONS}`, key, options);
    const activity = getPath(doc, path, { base: options.base })[0];
    if (
      activity instanceof Y.Map &&
      Object.keys(projectObject(activity as YMap)).every((name) => EMPTY_KEYS.has(name))
    ) {
      removeValue(doc, path, options);
    }
  }, options.origin);
}
