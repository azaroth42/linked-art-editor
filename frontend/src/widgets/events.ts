/**
 * What the `event` widget edits on an embedded event node: which sub-fields a
 * node of each class has, following the vendored Linked Art JSON Schema (`profiles/schema/`;
 * `Destruction`, `Dissolution`, `Birth` and `Death` have no `carried_out_by`), and how each is
 * edited. A `Right` (`subject_to[Right]`, issue #204) is not an event but an embedded node of the
 * same kind: its type, the name it is displayed with (issue #205: the linked.art Rights page and
 * the institutional data give every right a `Name`) and who holds it. An `Encounter` on an object
 * (`encountered_by[Encounter]`, issue #198) is where the object was found or collected first, then
 * who found or collected it, when, and its type: the find spot is on 89% of natural-history
 * specimens in LUX, a collector and a date on fewer than half. The parts of a provenance event
 * (issue #209: what an acquisition or a transfer of custody transfers, from whom and to whom, and
 * who paid whom) are edited by the `provenance` widget with the field specs of this table. Other
 * properties of the node stay in the record untouched.
 */
import type { ProfileSlot } from "../api/hooks/editing.ts";
import { parsePath } from "../crdt/pathSyntax.ts";
import { SINGLE_VALUED_CLASSES } from "../crdt/rules.ts";

export type EventField =
  | "classified_as"
  | "identified_by"
  | "assigned"
  | "assigned_property"
  | "transferred_title_of"
  | "transferred_title_from"
  | "transferred_title_to"
  | "transferred_custody_of"
  | "transferred_custody_from"
  | "transferred_custody_to"
  | "paid_from"
  | "paid_to"
  | "diminished"
  | "carried_out_by"
  | "possessed_by"
  | "influenced_by"
  | "timespan"
  | "took_place_at";

const ACTIVITY_FIELDS: readonly EventField[] = [
  "classified_as",
  "carried_out_by",
  "timespan",
  "took_place_at",
];

const NO_ACTOR_FIELDS: readonly EventField[] = ["classified_as", "timespan", "took_place_at"];

/**
 * The life events of a person or group (issues #199, #200): one date-and-place widget each, the
 * date first, then the place, who formed a group (a `Formation` has `carried_out_by`; `Birth`,
 * `Death` and `Dissolution` have not), and the type last, as the linked.art Actors page orders
 * them ("Birth and Death / Formation and Dissolution").
 */
const LIFE_EVENT_FIELDS: readonly EventField[] = ["timespan", "took_place_at", "classified_as"];

const FIELDS_BY_CLASS: ReadonlyMap<string, readonly EventField[]> = new Map([
  ["Destruction", NO_ACTOR_FIELDS],
  ["Dissolution", LIFE_EVENT_FIELDS],
  ["Birth", LIFE_EVENT_FIELDS],
  ["Death", LIFE_EVENT_FIELDS],
  ["Formation", ["timespan", "took_place_at", "carried_out_by", "influenced_by", "classified_as"]],
  [
    "Acquisition",
    [
      "classified_as",
      "transferred_title_from",
      "transferred_title_to",
      "carried_out_by",
      "timespan",
      "took_place_at",
    ],
  ],
  ["PartRemoval", ["classified_as", "diminished", "carried_out_by", "timespan", "took_place_at"]],
  [
    "AttributeAssignment",
    [
      "classified_as",
      "identified_by",
      "assigned_property",
      "assigned",
      "carried_out_by",
      "timespan",
    ],
  ],
  ["Right", ["classified_as", "identified_by", "possessed_by"]],
  ["Encounter", ["took_place_at", "carried_out_by", "timespan", "classified_as"]],
]);

/**
 * Sub-fields whose label depends on the node's class (`widgets.event.<prefix>.<field>`): an
 * encounter's place is its find spot and its agents found or collected the object.
 */
const CLASS_LABELS: ReadonlyMap<string, { prefix: string; fields: ReadonlySet<EventField> }> =
  new Map([
    ["Encounter", { prefix: "encounter", fields: new Set(["took_place_at", "carried_out_by"]) }],
    [
      "Formation",
      { prefix: "formation", fields: new Set<EventField>(["carried_out_by", "influenced_by"]) },
    ],
  ]);

/** The i18n key of the label of `field` on a node of `nodeClass` (`widgets.event.…`). */
export function eventLabelKey(nodeClass: string | null, field: EventField): string {
  const own = nodeClass === null ? undefined : CLASS_LABELS.get(nodeClass);
  return own?.fields.has(field) === true
    ? `widgets.event.${own.prefix}.${field}`
    : `widgets.event.${field}`;
}

/**
 * The i18n key of the add button of a list of nodes of `nodeClass` (`null`: the slot's "Add to
 * …"): "Add find spot or collecting event" for encounters.
 */
export function eventAddKey(nodeClass: string | null): string | null {
  const own = nodeClass === null ? undefined : CLASS_LABELS.get(nodeClass);
  return own === undefined ? null : `widgets.event.${own.prefix}.add`;
}

/** Record classes an `AttributeAssignment` may assign (search and "Link to …" targets). */
export const ASSIGNABLE_CLASSES = [
  "HumanMadeObject",
  "Person",
  "Group",
  "Place",
  "Type",
  "Set",
  "VisualItem",
  "LinguisticObject",
  "DigitalObject",
  "Activity",
  "Event",
  "Period",
] as const;

/**
 * How one sub-field is edited: the widget, and for references the classes and cardinality. A
 * `text` sub-field on `identified_by[Name]` is the node's first name (`EventSubFields`).
 */
interface FieldSpec {
  widget: "entity_ref" | "edtf" | "text";
  allowed_classes?: string[];
  multiple: boolean;
  /** The path from the node, when it is not the field itself (`identified_by[Name]`). */
  path?: string;
}

const ACTORS = ["Person", "Group"];

/** What an acquisition or a transfer of custody transfers (provenance parts, issue #209). */
const OBJECTS = ["HumanMadeObject"];

const FIELD_SPECS: Record<EventField, FieldSpec> = {
  classified_as: { widget: "entity_ref", allowed_classes: ["Type"], multiple: true },
  identified_by: { widget: "text", multiple: false, path: "identified_by[Name]" },
  assigned: { widget: "entity_ref", allowed_classes: [...ASSIGNABLE_CLASSES], multiple: true },
  assigned_property: { widget: "text", multiple: false },
  transferred_title_of: { widget: "entity_ref", allowed_classes: OBJECTS, multiple: true },
  transferred_title_from: { widget: "entity_ref", allowed_classes: ACTORS, multiple: true },
  transferred_title_to: { widget: "entity_ref", allowed_classes: ACTORS, multiple: true },
  transferred_custody_of: { widget: "entity_ref", allowed_classes: OBJECTS, multiple: true },
  transferred_custody_from: { widget: "entity_ref", allowed_classes: ACTORS, multiple: true },
  transferred_custody_to: { widget: "entity_ref", allowed_classes: ACTORS, multiple: true },
  paid_from: { widget: "entity_ref", allowed_classes: ACTORS, multiple: true },
  paid_to: { widget: "entity_ref", allowed_classes: ACTORS, multiple: true },
  diminished: { widget: "entity_ref", allowed_classes: ["HumanMadeObject"], multiple: false },
  carried_out_by: { widget: "entity_ref", allowed_classes: ACTORS, multiple: true },
  possessed_by: { widget: "entity_ref", allowed_classes: ACTORS, multiple: true },
  influenced_by: { widget: "entity_ref", allowed_classes: ACTORS, multiple: true },
  timespan: { widget: "edtf", multiple: false },
  took_place_at: { widget: "entity_ref", allowed_classes: ["Place"], multiple: true },
};

/**
 * The class of the event nodes a slot path addresses: the class filter of its last segment,
 * else the class the model gives a single-valued event property (`destroyed_by` → `Destruction`).
 */
export function eventClass(path: string): string | null {
  const last = parsePath(path).at(-1);
  if (last === undefined) {
    return null;
  }
  return last.typeFilter ?? SINGLE_VALUED_CLASSES.get(last.key) ?? null;
}

/** The sub-fields of an event node of `nodeClass` (a plain activity's if it is not listed). */
export function eventFields(nodeClass: string | null): readonly EventField[] {
  return (nodeClass === null ? undefined : FIELDS_BY_CLASS.get(nodeClass)) ?? ACTIVITY_FIELDS;
}

/**
 * The sub-slots of one event node for `fields`, with paths relative to `prefix` (`""` when the
 * node itself is the base) and the given labels. With `typeValueSet` the node's `classified_as`
 * is a `classification` sub-slot of that Value Set rather than a concept search.
 */
export function eventSubSlots(
  slot: ProfileSlot,
  prefix: string,
  fields: readonly EventField[],
  label: (field: EventField) => string,
  typeValueSet: string | null = null,
): ProfileSlot[] {
  return fields.map((field) => {
    const spec = FIELD_SPECS[field];
    const relative = spec.path ?? field;
    const sub: ProfileSlot = {
      id: `${slot.id}_${field}`,
      label: { en: label(field) },
      path: prefix === "" ? relative : `${prefix}.${relative}`,
      widget: spec.widget,
      multiple: spec.multiple,
      required: false,
      advanced: false,
    };
    if (field === "classified_as" && typeValueSet !== null) {
      // The node's type has a Value Set: its cards instead of a concept search (issue #213).
      sub.widget = "classification";
      sub.value_set = typeValueSet;
    } else if (spec.allowed_classes !== undefined) {
      sub.allowed_classes = spec.allowed_classes;
    }
    return sub;
  });
}
