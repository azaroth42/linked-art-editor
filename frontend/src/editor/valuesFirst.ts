/**
 * Existing values before empty entry fields (issue #361, ADR-0081): inside a section, the slots
 * that hold a value come first, then the empty ones, each group in the profile's order; the cards
 * of a classification path likewise ("Other classifications" with a value before an empty "Style").
 *
 * The order is **decided once**, when the record has loaded (its draft is synced, the Value Sets
 * are here and the facts that route its classifications have arrived), and kept until the record
 * is opened again: a field that is filled or emptied, here or by a collaborator, stays where it
 * is. A user who enters a list of fields before the facts arrive ends the wait: nothing moves
 * from then on. The order is that of the DOM, so reading and tab order follow it.
 */
import { createContext, useContext, useMemo, useState, useSyncExternalStore } from "react";
import type * as Y from "yjs";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import { isInternalNodeIri } from "../crdt/hydrate.ts";
import { getPath, valueToJson } from "../crdt/paths.ts";
import { parsePath, type PathSegment } from "../crdt/pathSyntax.ts";
import { recordMap } from "../crdt/project.ts";
import { isObject } from "../crdt/rules.ts";
import { eventAffects } from "../crdt/useYPath.ts";
import { type EntityLabels, useEntityLabels } from "../vocab/useEntityLabels.ts";
import { vocabIndex } from "../vocab/useVocabBundle.ts";
import { bindingGroup, type ClassificationGroup } from "../widgets/classifications.ts";
import { referencesAt } from "../widgets/edits.ts";
import { useWidgetEnv, type WidgetEnv } from "../widgets/environment.ts";
import { CONCEPT_PATH } from "../widgets/exhibition.ts";
import type { Reference } from "../widgets/vocab.ts";

/** Whether the record's values are all here, so that an order can be decided. */
export const FormReadyContext = createContext(true);

export interface SlotListState {
  /** The order of the list is decided; the cards inside it wait for that. */
  settled: boolean;
  /** The user has entered this list of fields: nothing in it may move any more. */
  touched: boolean;
  /**
   * By classification path, the slot that shows the path's "Other classifications" (and cards
   * without a slot) in this list, where it is not the group's `ownerSlotId`.
   */
  hosts: ReadonlyMap<string, string>;
}

export const SlotListContext = createContext<SlotListState>({
  settled: true,
  touched: false,
  hosts: new Map(),
});

/** The order of a list of fields. */
export interface FieldOrder {
  /** Keys, those with a value first. */
  keys: string[];
  /** The first empty field after the ones with a value: the divider goes before it. */
  divideBefore: string | null;
}

interface Field {
  key: string;
  filled: boolean;
  /** Not drawn while it is empty (default: drawn). */
  hiddenWhenEmpty?: boolean;
}

/** `fields` with a value, then the others, each in the order given. */
export function valuesFirst(fields: readonly Field[]): FieldOrder {
  const filled = fields.filter((field) => field.filled);
  const empty = fields.filter((field) => !field.filled);
  const next = empty.find((field) => field.hiddenWhenEmpty !== true);
  return {
    keys: [...filled, ...empty].map((field) => field.key),
    divideBefore: filled.length > 0 ? (next?.key ?? null) : null,
  };
}

/** `items` in the order of `keys`; an item it does not name comes last. */
export function inOrder<T>(
  items: readonly T[],
  keys: readonly string[],
  keyOf: (item: T) => string,
) {
  const rank = (item: T) => {
    const index = keys.indexOf(keyOf(item));
    return index === -1 ? keys.length : index;
  };
  return [...items].sort((a, b) => rank(a) - rank(b));
}

/** The order of the cards one classification widget draws: live until it can be decided, then kept. */
export function useCardOrder(fields: readonly Field[], pending: boolean): FieldOrder {
  const ready = useContext(FormReadyContext);
  const { settled, touched } = useContext(SlotListContext);
  const [decided, setDecided] = useState<FieldOrder | null>(null);
  const order = decided ?? valuesFirst(fields);
  if (decided === null && settled && (touched || (ready && !pending))) {
    setDecided(order);
  }
  return order;
}

/** The Value Set whose card shows `reference` at `path`, or `null` ("Other classifications"). */
export function routeReference(
  env: Pick<WidgetEnv, "bundle" | "known" | "recordClass">,
  labels: EntityLabels,
  path: string,
  group: ClassificationGroup,
  reference: Reference,
): string | null {
  const facts = labels.facts.get(reference.id);
  return vocabIndex(env.bundle).routeClassification(
    env.recordClass,
    reference.id,
    {
      vocab_ids: facts?.vocab_ids ?? [],
      metatype_uris: [
        ...(facts?.metatype_uris ?? []),
        ...reference.metatypes.flatMap((uri) => [uri, ...env.known(uri)]),
      ],
      equivalents: [
        ...(reference.equivalents ?? []),
        ...(facts?.equivalents ?? env.known(reference.id)),
      ],
    },
    { path, candidates: group.vocabularies.map((card) => card.id) },
  );
}

/**
 * What a `production` widget shows of its activity. The date and place are slots of their own:
 * an activity with only a date leaves the Production field empty.
 */
const PRODUCTION_FIELDS = [
  "part",
  "carried_out_by",
  "attributed_by",
  "technique",
  "during",
  "referred_to_by",
];

/** The paths whose values `slot`'s widget shows. */
function shownPaths(slot: ProfileSlot): string[] {
  if (slot.widget === "production") {
    return PRODUCTION_FIELDS.map((field) => `${slot.path}.${field}`);
  }
  return slot.widget === "exhibition" ? [slot.path, CONCEPT_PATH] : [slot.path];
}

/** Whether `json` says anything: an embedded node of only a class and an internal id does not. */
function saysSomething(json: unknown, recordUri: string): boolean {
  if (Array.isArray(json)) {
    return json.some((item) => saysSomething(item, recordUri));
  }
  if (isObject(json)) {
    return Object.entries(json).some(([key, value]) =>
      key === "id"
        ? !isInternalNodeIri(value, recordUri)
        : key !== "type" && saysSomething(value, recordUri),
    );
  }
  return typeof json === "string" ? json.trim() !== "" : json !== null && json !== undefined;
}

/** Whether a slot other than a `classification` one holds a value. */
export function slotHasValue(doc: Y.Doc, slot: ProfileSlot): boolean {
  const recordUri = String(recordMap(doc).get("id") ?? "");
  try {
    return shownPaths(slot).some((path) =>
      getPath(doc, path).some((value) => saysSomething(valueToJson(value), recordUri)),
    );
  } catch {
    return false; // a path or document that cannot be read: the widget says so
  }
}

function isClassification(slot: ProfileSlot): boolean {
  return slot.widget === "classification";
}

function readReferences(doc: Y.Doc, path: string): Reference[] {
  try {
    return referencesAt(doc, path, null).map(({ reference }) => reference);
  } catch {
    return [];
  }
}

/** The URIs whose facts decide which classification slots of `slots` hold a value. */
export function classificationUris(doc: Y.Doc, slots: readonly ProfileSlot[]): string[] {
  const paths = new Set(slots.filter(isClassification).map((slot) => slot.path));
  return [...paths].flatMap((path) => readReferences(doc, path).map((reference) => reference.id));
}

/** The order of a list of slots, and who shows each path's other classifications. */
export interface SlotOrder extends FieldOrder {
  hosts: ReadonlyMap<string, string>;
}

/** Which slots of a list hold a value, and how the paths' other classifications are shown. */
interface SlotValues {
  /** The slots that show a value. */
  filled: ReadonlySet<string>;
  /** Those of `filled` that show both filled and empty classification cards. */
  mixed: ReadonlySet<string>;
  hosts: ReadonlyMap<string, string>;
}

/**
 * What `slots` show of the values `env.doc` has now.
 *
 * Several slots may share one classification path (a person's Occupation and Nationality), and
 * one of them also shows "Other classifications". When that has a value, the last of them that
 * has a value of its own shows it, else the first, so that it is above the empty ones too. A slot
 * that shows both kinds of card is `mixed`.
 */
function slotValues(
  env: WidgetEnv,
  slots: readonly ProfileSlot[],
  labels: EntityLabels,
): SlotValues {
  const filled = new Set<string>();
  const mixed = new Set<string>();
  const hosts = new Map<string, string>();
  for (const slot of slots) {
    if (!isClassification(slot) && slotHasValue(env.doc, slot)) {
      filled.add(slot.id);
    }
  }
  for (const path of new Set(slots.filter(isClassification).map((slot) => slot.path))) {
    const siblings = slots.filter((slot) => isClassification(slot) && slot.path === path);
    const references = readReferences(env.doc, path);
    for (const slot of siblings) {
      const group =
        env.classificationGroups.get(path) ?? bindingGroup(env.bundle, env.recordClass, path, slot);
      const used = new Set(
        references.map((reference) => routeReference(env, labels, path, group, reference)),
      );
      const holds = (candidate: ProfileSlot) => used.has(candidate.value_set ?? "");
      if (holds(slot)) {
        filled.add(slot.id);
      }
      if (group.ownerSlotId !== slot.id) {
        continue;
      }
      const extras = [null, ...group.unslotted.map((vocabulary) => vocabulary.id)];
      const extraFilled = extras.some((id) => used.has(id));
      const host = extraFilled ? (siblings.findLast(holds) ?? siblings[0] ?? slot) : slot;
      hosts.set(path, host.id);
      const extraEmpty = extras.some((id) => id !== null && !used.has(id));
      if (extraFilled) {
        filled.add(host.id);
      }
      if ((extraFilled || holds(host)) && (extraEmpty || !holds(host))) {
        mixed.add(host.id);
      }
    }
  }
  return { filled, mixed, hosts };
}

/**
 * The order of `slots` for the values `env.doc` has now. A slot that shows both filled and empty
 * cards comes last of those with a value: its empty cards begin the empty fields.
 */
export function slotOrder(
  env: WidgetEnv,
  slots: readonly ProfileSlot[],
  labels: EntityLabels,
): SlotOrder {
  const { filled, mixed, hosts } = slotValues(env, slots, labels);
  const last = slots.filter((slot) => mixed.has(slot.id));
  const order = valuesFirst(
    [...slots.filter((slot) => !mixed.has(slot.id)), ...last].map((slot) => ({
      key: slot.id,
      filled: filled.has(slot.id),
    })),
  );
  // A slot with both kinds of card has the divider inside it.
  return { ...order, divideBefore: last.length > 0 ? null : order.divideBefore, hosts };
}

/** A number that changes when the values the widgets of `slots` show may have changed. */
function changeCounter(doc: Y.Doc, slots: readonly ProfileSlot[]) {
  const paths = slots.flatMap(shownPaths).map((path): PathSegment[] => {
    try {
      return parsePath(path);
    } catch {
      return []; // matches every change
    }
  });
  let changes = 0;
  return {
    getSnapshot: () => changes,
    subscribe(onChange: () => void): () => void {
      const target = recordMap(doc);
      const observer = (events: Y.YEvent<Y.AbstractType<unknown>>[]) => {
        if (events.some((event) => paths.some((segments) => eventAffects(event, segments)))) {
          changes += 1;
          onChange();
        }
      };
      target.observeDeep(observer);
      // Catch up on anything that changed between the first read and the subscription.
      changes += 1;
      onChange();
      return () => target.unobserveDeep(observer);
    },
  };
}

/**
 * How many of `slots` hold a value (what "Add details" says is behind it, issue #373), kept
 * current. It is 0 until the record has loaded; while the facts of a new classification are on
 * their way, the last number stays.
 */
export function useFilledCount(slots: readonly ProfileSlot[]): number {
  const env = useWidgetEnv();
  const { doc } = env;
  const ready = useContext(FormReadyContext);
  const store = useMemo(() => changeCounter(doc, slots), [doc, slots]);
  const changes = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const uris = useMemo(
    () => classificationUris(doc, slots),
    // `changes` stands for the content of `doc`.
    [doc, slots, changes],
  );
  const labels = useEntityLabels(uris);
  const known = ready && (labels.isError || uris.every((uri) => labels.known.has(uri)));
  const current = useMemo(
    () => (known ? slotValues(env, slots, labels).filled.size : null),
    // `changes` stands for the content of `doc`.
    [known, env, slots, labels, changes],
  );
  const [last, setLast] = useState(0);
  if (current !== null && current !== last) {
    setLast(current);
  }
  return current ?? last;
}
