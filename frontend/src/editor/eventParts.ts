/**
 * The parts of a single event slot (issues #199, #200): a UI Profile slot with the `event`
 * widget on a single-valued event property (`born`, `died`, `formed_by`, `dissolved_by`,
 * `destroyed_by`) is edited as one date-and-place widget, but its date, its place and (where the
 * node's class has them) its agents are also slots of their own, derived from it and never
 * written in the profile: what a Grid column shows (`grid_columns` may name them), what a CSV
 * column fills, and where a dropped place or agent goes.
 *
 * - `<slot id>_date`: `edtf` on `<slot path>.timespan`;
 * - `<slot id>_place`: `entity_ref` (`Place`, several) on `<slot path>.took_place_at`;
 * - `<slot id>_agents`: `entity_ref` (`Person`, `Group`, several) on
 *   `<slot path>.carried_out_by`, only for a class that has it (`Formation`).
 *
 * The mirror of `lae.profiles.event_parts`; the paths are those of the separate date and place
 * slots of the profiles before (Person v3, Group v2), so `birth_date` still names the birth date.
 */
import type { ProfileSlot } from "../api/hooks/editing.ts";
import { parsePath, PathSyntaxError } from "../crdt/pathSyntax.ts";

/** Single-valued event properties of the record classes and the class of their node. */
const EVENT_NODE_CLASSES: ReadonlyMap<string, string> = new Map([
  ["born", "Birth"],
  ["died", "Death"],
  ["formed_by", "Formation"],
  ["dissolved_by", "Dissolution"],
  ["destroyed_by", "Destruction"],
]);

/** Event classes without `carried_out_by` in the vendored JSON Schema (as `events.ts`). */
const NO_AGENT_CLASSES: ReadonlySet<string> = new Set([
  "Birth",
  "Death",
  "Dissolution",
  "Destruction",
]);

/** Which part of the event a derived slot is. */
export type EventPartField = "date" | "place" | "agents";

/** A derived slot, with the part of the event it is and the event slot it comes from. */
export interface EventPartSlot {
  slot: ProfileSlot;
  field: EventPartField;
  event: ProfileSlot;
}

/** The class of the one event node a single-valued slot path addresses, else `null`. */
export function eventNodeClass(path: string): string | null {
  let segments;
  try {
    segments = parsePath(path);
  } catch (error) {
    if (error instanceof PathSyntaxError) {
      return null;
    }
    throw error;
  }
  const [only, ...rest] = segments;
  if (only === undefined || rest.length > 0) {
    return null;
  }
  return EVENT_NODE_CLASSES.get(only.key) ?? null;
}

/**
 * The derived slots of `slot` (none unless it is a single event slot), labelled with
 * `label(field)` (default: the event slot's label and the field, "Birth (date)").
 */
export function eventParts(
  slot: ProfileSlot,
  label: (field: EventPartField) => Record<string, string> = (field) =>
    Object.fromEntries(
      Object.entries(slot.label).map(([tag, text]) => [tag, `${text} (${field})`]),
    ),
): EventPartSlot[] {
  if (slot.widget !== "event" || slot.multiple) {
    return [];
  }
  const nodeClass = eventNodeClass(slot.path);
  if (nodeClass === null) {
    return [];
  }
  const part = (
    field: EventPartField,
    widget: "edtf" | "entity_ref",
    key: string,
    allowed: string[] | null,
  ): EventPartSlot => {
    const derived: ProfileSlot = {
      id: `${slot.id}_${field}`,
      label: label(field),
      path: `${slot.path}.${key}`,
      widget,
      multiple: widget === "entity_ref",
      required: false,
      advanced: slot.advanced,
    };
    if (allowed !== null) {
      derived.allowed_classes = allowed;
    }
    return { slot: derived, field, event: slot };
  };
  const parts = [
    part("date", "edtf", "timespan", null),
    part("place", "entity_ref", "took_place_at", ["Place"]),
  ];
  if (!NO_AGENT_CLASSES.has(nodeClass)) {
    parts.push(part("agents", "entity_ref", "carried_out_by", ["Person", "Group"]));
  }
  return parts;
}

/** Every slot of `slots` followed by its derived slots, in that order. */
export function withEventParts(slots: readonly ProfileSlot[]): ProfileSlot[] {
  return slots.flatMap((slot) => [slot, ...eventParts(slot).map((part) => part.slot)]);
}
