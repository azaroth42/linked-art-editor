/**
 * A provenance event (issue #209, `docs/pattern-ranking.md` Wave 3 item 8): an `Activity`
 * record classified as Provenance Activity (aat:300055863), validated by `provenance.json`,
 * whose `part`s are what changed hands, as the linked.art provenance pages model them:
 *
 * - an `Acquisition` transfers the ownership of an object (`transferred_title_of`) from the
 *   seller (`transferred_title_from`) to the buyer (`transferred_title_to`), possibly through an
 *   agent (`carried_out_by`); one per object (Acquisition page);
 * - a `Payment` is one amount of money (`paid_amount`, a single `MonetaryAmount` with a `value`
 *   and a `currency`) paid by someone (`paid_from`) to someone (`paid_to`) (Acquisition page,
 *   "Payments");
 * - a `TransferOfCustody` moves an object (`transferred_custody_of`) from one custodian to
 *   another without changing its owner: a loan, its return, a theft (Custody page).
 *
 * The date and place of the event are the record's own `timespan` and `took_place_at`, as in
 * every linked.art example. Other parts (`RightAcquisition`, `Encounter`, `Move`, a promise
 * `Activity`) are shown by their class and kept. This module says which parts the `provenance`
 * widget edits, with which fields, what a new one starts as, and what a Grid cell shows.
 */
import type { JsonObject } from "../crdt/rules.ts";
import { type EquivalentsOf, isConcept } from "../vocab/concepts.ts";
import type { EventField } from "./events.ts";
import { AAT } from "./languages.ts";

/** Provenance Activity (aat:300055863): the type that makes an `Activity` a provenance event. */
export const PROVENANCE_ACTIVITY = `${AAT}300055863`;

/** The Value Set of a payment's currency (named by the widget, not bound). */
export const CURRENCIES = "vocab:currencies";

/** The part classes the widget edits, in the order of its add buttons. */
export const PART_CLASSES = ["Acquisition", "Payment", "TransferOfCustody"] as const;
export type PartClass = (typeof PART_CLASSES)[number];

/**
 * The reference fields of each part class, in form order: the object, then who it passed from
 * and to (or who paid whom), then an agent, then the type. A payment's amount and currency come
 * first, in their own field (`MonetaryAmountField`).
 */
export const PART_FIELDS: Readonly<Record<PartClass, readonly EventField[]>> = {
  Acquisition: [
    "transferred_title_of",
    "transferred_title_from",
    "transferred_title_to",
    "carried_out_by",
    "classified_as",
  ],
  Payment: ["paid_from", "paid_to", "classified_as"],
  TransferOfCustody: [
    "transferred_custody_of",
    "transferred_custody_from",
    "transferred_custody_to",
    "carried_out_by",
    "classified_as",
  ],
};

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

/** Whether `type` is one the widget edits. */
export function isPartClass(type: unknown): type is PartClass {
  return typeof type === "string" && (PART_CLASSES as readonly string[]).includes(type);
}

/** Whether a record (its JSON) is a provenance event: an `Activity` typed Provenance Activity. */
export function isProvenanceActivity(record: unknown, known: EquivalentsOf): boolean {
  return (
    isObject(record) &&
    record.type === "Activity" &&
    hasProvenanceType(asArray(record.classified_as), known)
  );
}

/** Whether a list of `classified_as` values includes Provenance Activity, or one that stands for it. */
export function hasProvenanceType(types: readonly unknown[], known: EquivalentsOf): boolean {
  return types.some((type) => isConcept(type, PROVENANCE_ACTIVITY, known));
}

/** What an add button adds: an empty part of that class, in one write. */
export function newPart(partClass: PartClass): JsonObject {
  return { type: partClass };
}

/** A reference to an object (`HumanMadeObject`), with its label when known. */
export interface ObjectReference {
  id: string;
  label: string | null;
}

/**
 * The content of "New provenance event for this object" (`POST /api/records` with a
 * `template`): a provenance event with an untitled primary name, typed Provenance Activity,
 * whose one part is an acquisition of the object. The cataloguer fills in the rest.
 */
export function provenanceEventFor(object: ObjectReference): JsonObject {
  const reference: JsonObject = { id: object.id, type: "HumanMadeObject" };
  if (object.label !== null && object.label !== "") {
    reference._label = object.label;
  }
  return {
    identified_by: [
      {
        type: "Name",
        content: "",
        classified_as: [{ id: `${AAT}300404670`, type: "Type", _label: "Primary Name" }],
      },
    ],
    classified_as: [{ id: PROVENANCE_ACTIVITY, type: "Type", _label: "Provenance Activity" }],
    part: [{ type: "Acquisition", transferred_title_of: [reference] }],
  };
}

/** One part of a provenance Grid cell. */
export interface PartSummary {
  /** The part's class (`Acquisition`, `Payment`, …, or any other). */
  type: string;
  /** The labels of the objects it transfers (none for a payment). */
  objects: string[];
  /** The labels of who it passes from: the seller, the former custodian, the payer. */
  from: string[];
  /** The labels of who it passes to: the buyer, the new custodian, the payee. */
  to: string[];
  /** A payment's amount: its value and its currency's label, or `null`. */
  amount: { value: number; currency: string | null } | null;
}

/**
 * The parts of a provenance column's cell, one per part at the slot path, each with the labels
 * `label` gives its references (`null`: not shown).
 */
export function partSummaries(
  parts: readonly unknown[],
  label: (reference: unknown) => string | null,
): PartSummary[] {
  const labels = (values: unknown) =>
    asArray(values)
      .map(label)
      .filter((text): text is string => text !== null && text !== "");
  return parts.filter(isObject).map((part) => {
    const amount = isObject(part.paid_amount) ? part.paid_amount : null;
    return {
      type: typeof part.type === "string" ? part.type : "",
      objects: labels([
        ...asArray(part.transferred_title_of),
        ...asArray(part.transferred_custody_of),
      ]),
      from: labels([
        ...asArray(part.transferred_title_from),
        ...asArray(part.transferred_custody_from),
        ...asArray(part.paid_from),
      ]),
      to: labels([
        ...asArray(part.transferred_title_to),
        ...asArray(part.transferred_custody_to),
        ...asArray(part.paid_to),
      ]),
      amount:
        amount !== null && typeof amount.value === "number"
          ? { value: amount.value, currency: label(amount.currency) }
          : null,
    };
  });
}
