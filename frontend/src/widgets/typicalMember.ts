/**
 * What the `typical_member` widget edits (issue #203): the prototypical members of a `Set`, its
 * `members_exemplified_by`, as the linked.art Collections page ("Prototypical Members") and the
 * Archives page ("Collective Description") model them. Each is a description embedded in the
 * set, with no `id` of its own in the published record: what the members typically are (the
 * type of work) and how they were typically made (the production or creation: its date, place
 * and makers). LUX writes one on 28% of its sets, every one an object with a production date.
 */
import type { ProfileSlot } from "../api/hooks/editing.ts";
import { isInternalNodeIri } from "../crdt/hydrate.ts";
import { isReference, type JsonObject } from "../crdt/rules.ts";

/** The class of a typical member the widget adds: an object, as every one in LUX and the docs. */
export const TYPICAL_MEMBER_CLASS = "HumanMadeObject";

/** The Value Set of a typical member's type (`classified_as`): Type of Work, as on the records. */
export const TYPICAL_MEMBER_TYPES = "vocab:type_of_work";

/** The Value Set of the roles of the makers (`part.classified_as` of the production). */
export const TYPICAL_MEMBER_ROLES = "vocab:production_roles";

/**
 * The property through which a typical member of `cls` was made, for the classes that are
 * works: an object is `produced_by` a Production; a text, an image, an abstract work, a digital
 * object or a set is `created_by` a Creation (`object.json`, `text.json`, …). Other classes (a
 * person, a group, a place) have no making; their type and every property are kept.
 */
export function makingProperty(cls: string): "produced_by" | "created_by" | null {
  if (cls === "HumanMadeObject") {
    return "produced_by";
  }
  return CREATED.has(cls) ? "created_by" : null;
}

const CREATED: ReadonlySet<string> = new Set([
  "LinguisticObject",
  "VisualItem",
  "PropositionalObject",
  "DigitalObject",
  "Set",
]);

/** Whether a typical member of `cls` is a work, typed with {@link TYPICAL_MEMBER_TYPES}. */
export function isWork(cls: string): boolean {
  return makingProperty(cls) !== null;
}

/**
 * Whether an entry of `members_exemplified_by` (its JSON) is a description embedded in the set
 * rather than a reference to a record (`{id, type, _label}` with an `id` that is not an internal
 * node IRI of the record), which the Typical Members reference slot wrote before this widget.
 */
export function isEmbedded(json: JsonObject, recordUri: string): boolean {
  return !isReference(json) || isInternalNodeIri(json.id, recordUri);
}

/** The sub-slots of one typical member, relative to it (`base`: the member's map). */
export interface MemberSlots {
  /** Its type (`classified_as`): the cards of {@link TYPICAL_MEMBER_TYPES}. */
  type: ProfileSlot;
  /** Its production or creation (`production` widget), with its date and place. */
  making: { date: ProfileSlot; place: ProfileSlot; activity: ProfileSlot } | null;
}

/**
 * The sub-slots of the typical member of class `cls`, the `index`-th entry of the slot `slotId`;
 * `label` gives each label from its key (`widgets.typical_member.<key>`).
 */
export function memberSlots(
  slotId: string,
  index: number,
  cls: string,
  label: (key: string) => string,
): MemberSlots {
  const sub = (key: string, fields: Partial<ProfileSlot>): ProfileSlot => ({
    id: `${slotId}_${String(index)}_${key}`,
    label: { en: label(key) },
    path: key,
    widget: "entity_ref",
    multiple: false,
    required: false,
    advanced: false,
    ...fields,
  });
  const type = sub("type", {
    path: "classified_as",
    widget: "classification",
    value_set: TYPICAL_MEMBER_TYPES,
    multiple: true,
  });
  const making = makingProperty(cls);
  if (making === null) {
    return { type, making: null };
  }
  const produced = making === "produced_by";
  return {
    type,
    making: {
      date: sub(produced ? "date_produced" : "date_created", {
        path: `${making}.timespan`,
        widget: "edtf",
      }),
      place: sub(produced ? "place_produced" : "place_created", {
        path: `${making}.took_place_at`,
        allowed_classes: ["Place"],
        multiple: true,
      }),
      activity: sub(produced ? "production" : "creation", {
        path: making,
        widget: "production",
        value_set: TYPICAL_MEMBER_ROLES,
      }),
    },
  };
}
