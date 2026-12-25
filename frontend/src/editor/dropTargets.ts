/**
 * Where an Entity Workbench item can go in the record being edited (Step 2.11, spec §6.4), and
 * the write a drop (or "Link to slot…") makes there.
 *
 * Widget kinds that take a dropped reference:
 *
 * - `entity_ref`: a payload whose class is one of the slot's `allowed_classes`. A multi-valued
 *   slot gets the reference added; a single-valued one has it replaced.
 * - `production` (ADR-0051): a `Person` or `Group` becomes a new contributor, a `part` of the
 *   activity carried out by it, through `production.ts` (old-shape agents move into parts in the
 *   same undo step).
 * - `identifier` on the entity's own identifiers (`identified_by`, ADR-0052): a `Group` or
 *   `Person` becomes who assigned one identifier ("Assigned by"); there is one target per
 *   identifier.
 * - `classification`: a concept (`Type`, `Material`, `Language`, `MeasurementUnit`, `Currency`)
 *   goes to the slot whose card `routeClassification` routes it to, over the cards of the
 *   slot's path, so a path with a single binding claims every concept (ADR-0048). A concept no
 *   card claims ("Other Classifications") has no target, and neither does a card whose rule
 *   names `classes` the concept is not of (a `Type` is not offered to Materials, where the JSON
 *   Schema refuses it).
 *
 * - `event` on a single event (`born`, `formed_by`; issues #199, #200): a `Place` goes to its
 *   place, a `Person` or `Group` to its agents where its class has them (a formation), through
 *   the event's parts (`eventParts.ts`); the target is the event slot's frame.
 *
 * Every other widget (text, dates, dimensions, statements, lists of events, digital objects)
 * takes no drop. Every write is keyed by the payload's URI: a reference the target already holds is
 * left as it is ("present"), so dropping twice changes nothing. So is, in a list of concepts, one
 * that names the same concept by another address (`sameConcept.ts`).
 */
import type * as Y from "yjs";

import type { ProfileSlot, UiProfile, VocabBundle } from "../api/hooks/editing.ts";
import { addReference, getEntry, listEntries } from "../crdt/paths.ts";
import { parsePath } from "../crdt/pathSyntax.ts";
import { addAssigner } from "../widgets/assignments.ts";
import { classificationGroups, type ClassificationGroup } from "../widgets/classifications.ts";
import { referencesAt, replaceReferences, setReference } from "../widgets/edits.ts";
import { addAgentContributor, AGENT_CLASSES } from "../widgets/production.ts";
import { findSame, isConceptList } from "../widgets/sameConcept.ts";
import type { RefPayload } from "../workbench/refPayload.ts";
import type { EquivalentsOf } from "../vocab/concepts.ts";
import {
  type EntityLabelRouting,
  getVocabulary,
  routeClassification,
} from "../vocab/useVocabBundle.ts";
import { eventParts } from "./eventParts.ts";
import { slotsFor } from "./profileSlots.ts";

/** The classes of concepts: what `classification` slots take. */
export const CONCEPT_CLASSES: ReadonlySet<string> = new Set([
  "Type",
  "Material",
  "Language",
  "MeasurementUnit",
  "Currency",
]);

/** Who may have assigned an identifier (`AssignerField`'s classes). */
const ASSIGNER_CLASSES: ReadonlySet<string> = new Set(["Group", "Person"]);

/** What a drop on a target writes. */
export type DropKind = "reference" | "contributor" | "assigner" | "classification";

/** One place in the record a payload can be linked to. */
export interface DropTarget {
  /** The slot id, or for one identifier `<slot id>#<entry key>` ({@link entryTargetKey}). */
  key: string;
  /** The id of the profile slot whose frame holds the target (outlined while dragging). */
  slotId: string;
  /** The slot written: the profile slot, or the place or agents of a single event. */
  slot: ProfileSlot;
  kind: DropKind;
  /** The identifier's entry key (`assigner`), else `null`. */
  entryKey: string | null;
  /** The identifier's position, from 1 (`assigner`), else `null`. */
  number: number | null;
  /** The Value Set of the card the concept is routed to (`classification`), else `null`. */
  vocabularyId: string | null;
}

/** The target key of one entry of a slot (an identifier's "Assigned by"). */
export function entryTargetKey(slotId: string, entryKey: string): string {
  return `${slotId}#${entryKey}`;
}

/** Whether `payload` is a concept (routed to a classification card). */
export function isConcept(payload: RefPayload): boolean {
  return CONCEPT_CLASSES.has(payload.type);
}

/**
 * What routing knows of the payload: its `entity_labels` facts (if fetched) and the metatypes it
 * carries (`classified_as`).
 */
export function payloadRouting(
  payload: RefPayload,
  facts: EntityLabelRouting | null,
): EntityLabelRouting {
  return {
    vocab_ids: facts?.vocab_ids ?? [],
    metatype_uris: [
      ...(facts?.metatype_uris ?? []),
      ...(payload.classified_as ?? []).map((classification) => classification.id),
    ],
    equivalents: facts?.equivalents ?? [],
  };
}

/** The ids of the cards `slot` renders: its own Value Set, and the unslotted ones it owns. */
function cardsOf(slot: ProfileSlot, group: ClassificationGroup | undefined): string[] {
  const own = slot.value_set ?? null;
  const cards = own === null ? [] : [own];
  if (group !== undefined && group.ownerSlotId === slot.id) {
    cards.push(...group.unslotted.map((vocabulary) => vocabulary.id));
  }
  return cards;
}

/** Whether `slot` edits the entity's own identifiers (which have "Assigned by"). */
function hasAssigner(slot: ProfileSlot): boolean {
  return parsePath(slot.path).at(-1)?.key === "identified_by";
}

interface SlotMatch {
  kind: DropKind;
  vocabularyId: string | null;
}

function matchSlot(
  payload: RefPayload,
  cls: string,
  slot: ProfileSlot,
  bundle: VocabBundle | null,
  groups: ReadonlyMap<string, ClassificationGroup>,
  routing: EntityLabelRouting,
): SlotMatch | null {
  switch (slot.widget) {
    case "entity_ref":
      return (slot.allowed_classes ?? []).includes(payload.type)
        ? { kind: "reference", vocabularyId: null }
        : null;
    case "production":
      return AGENT_CLASSES.includes(payload.type)
        ? { kind: "contributor", vocabularyId: null }
        : null;
    case "identifier":
      return hasAssigner(slot) && ASSIGNER_CLASSES.has(payload.type)
        ? { kind: "assigner", vocabularyId: null }
        : null;
    case "classification": {
      if (!isConcept(payload)) {
        return null;
      }
      const group = groups.get(slot.path);
      const candidates = group?.vocabularies.map((vocabulary) => vocabulary.id) ?? [];
      const routed = routeClassification(bundle, cls, payload.id, routing, {
        path: slot.path,
        candidates,
      });
      if (routed === null || !cardsOf(slot, group).includes(routed)) {
        return null;
      }
      const classes = getVocabulary(bundle, routed)?.rule?.classes ?? [];
      return classes.length === 0 || classes.includes(payload.type)
        ? { kind: "classification", vocabularyId: routed }
        : null;
    }
    default:
      return null;
  }
}

/** A slot that takes the payload: its frame's id, the slot written, and how. */
interface Matched {
  /** The id of the profile slot whose frame takes the drop. */
  key: string;
  /** The slot the drop writes: the profile slot, or a part of a single event slot. */
  slot: ProfileSlot;
  match: SlotMatch;
}

function matches(
  payload: RefPayload,
  cls: string,
  profile: UiProfile,
  bundle: VocabBundle | null,
  facts: EntityLabelRouting | null,
): Matched[] {
  const groups = classificationGroups(profile, bundle);
  const routing = payloadRouting(payload, facts);
  return slotsFor(profile, { advanced: true }).flatMap((slot): Matched[] => {
    // A single event (a birth, a formation) takes a place, and the agents its class has, in
    // its own parts (`eventParts.ts`); the first part that takes the payload is the target.
    for (const { slot: part } of eventParts(slot)) {
      const match = matchSlot(payload, cls, part, bundle, groups, routing);
      if (match !== null) {
        return [{ key: slot.id, slot: part, match }];
      }
    }
    const match = matchSlot(payload, cls, slot, bundle, groups, routing);
    return match === null ? [] : [{ key: slot.id, slot, match }];
  });
}

/**
 * The ids of the slots of `profile` (for records of class `cls`) that take `payload`; see the
 * module comment. `facts` are the payload's `entity_labels` facts, when fetched.
 */
export function validTargets(
  payload: RefPayload,
  cls: string,
  profile: UiProfile,
  bundle: VocabBundle | null,
  facts: EntityLabelRouting | null = null,
): Set<string> {
  return new Set(matches(payload, cls, profile, bundle, facts).map(({ key }) => key));
}

/**
 * The targets for `payload` in the record `doc` holds, in form order: one per valid slot, except
 * that an `identifier` slot has one per identifier (none while it has none).
 */
export function dropTargets(
  doc: Y.Doc,
  payload: RefPayload,
  profile: UiProfile,
  bundle: VocabBundle | null,
  facts: EntityLabelRouting | null = null,
): DropTarget[] {
  return matches(payload, profile.class, profile, bundle, facts).flatMap(
    ({ key, slot, match }): DropTarget[] => {
      if (match.kind !== "assigner") {
        return [
          {
            key,
            slotId: key,
            slot,
            kind: match.kind,
            entryKey: null,
            number: null,
            vocabularyId: match.vocabularyId,
          },
        ];
      }
      return listEntries(doc, slot.path).map(([entryKey], index) => ({
        key: entryTargetKey(slot.id, entryKey),
        slotId: slot.id,
        slot,
        kind: match.kind,
        entryKey,
        number: index + 1,
        vocabularyId: null,
      }));
    },
  );
}

/** What a drop did: added the reference, or found it already there. */
export type DropResult = "added" | "present";

/** The reference a drop writes; `_label` is the label the item showed (spec §3.2). */
function newReference(payload: RefPayload) {
  return {
    id: payload.id,
    type: payload.type,
    label: payload._label === "" || payload._label === payload.id ? null : payload._label,
  };
}

/**
 * The URIs whose equivalents decide whether `target` has the concept `payload` already: none
 * unless it is a list of concepts that holds something.
 */
export function comparedUris(doc: Y.Doc, target: DropTarget, payload: RefPayload): string[] {
  const { kind, slot } = target;
  if (
    (kind !== "classification" && kind !== "reference") ||
    !slot.multiple ||
    !isConceptList(slot.path)
  ) {
    return [];
  }
  const held = referencesAt(doc, slot.path, null).map(({ reference }) => reference.id);
  return held.length === 0 ? [] : [payload.id, ...held];
}

/**
 * Write `payload` into `target` of the record `doc` holds, as one transaction with `origin` (the
 * session's local origin, so one undo step). Idempotent: keyed by the payload's URI and, in a list
 * of concepts, by what `equivalentsOf` says of the {@link comparedUris}.
 */
export function applyDrop(
  doc: Y.Doc,
  target: DropTarget,
  payload: RefPayload,
  origin: object,
  equivalentsOf: EquivalentsOf,
): DropResult {
  const { slot } = target;
  const reference = newReference(payload);
  const options = { base: null, origin };
  switch (target.kind) {
    case "contributor":
      return addAgentContributor(doc, slot.path, reference, options) === null ? "present" : "added";
    case "assigner": {
      const entry = getEntry(doc, slot.path, target.entryKey ?? "");
      return addAssigner(doc, entry, reference, { origin }) ? "added" : "present";
    }
    case "classification":
    case "reference": {
      const held = referencesAt(doc, slot.path, null).map(({ reference: value }) => value);
      if (findSame(held, payload.id, equivalentsOf) !== null) {
        return "present";
      }
      doc.transact(() => {
        if (target.kind === "classification") {
          addReference(doc, slot.path, reference.id, { ...options, ...reference });
        } else if (!slot.multiple && listEntries(doc, slot.path).length === 0) {
          // A single-valued property: one reference object, as the slot's field writes it.
          setReference(doc, slot.path, reference, options);
        } else {
          replaceReferences(doc, slot.path, {
            ...options,
            remove: () => !slot.multiple,
            add: reference,
          });
        }
      }, origin);
      return "added";
    }
  }
}
