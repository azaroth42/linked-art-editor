/**
 * Which `classification` cards a path has (decisions C4, C5; `profiles/README.md`), and what
 * `TermSelect` treats as the value of its Value Set.
 *
 * Several Value Sets may govern one path of a class (Type of Work and Style both live in a
 * `HumanMadeObject`'s `classified_as`; Occupation, Nationality and Gender in a `Person`'s). Each
 * is its own card: first the profile's `classification` slots on that path, in form order, then
 * the other Value Sets the bundle binds to `(class, path)`. Which card shows which value is
 * `routeClassification` (`vocab/useVocabBundle.ts`, Step 2.3); a value no card takes goes to
 * "Other Classifications", where it can only be removed: nothing is ever dropped.
 */
import type {
  BundleVocabulary,
  ProfileSlot,
  UiProfile,
  VocabBundle,
} from "../api/hooks/editing.ts";
import { type EquivalentsOf, keysOf } from "../vocab/concepts.ts";
import { namesOneOf, termWithKey } from "../vocab/useVocabBundle.ts";
import { boundVocabularyIds, findVocabulary, type Reference } from "./vocab.ts";

/**
 * Whether `vocabulary` claims `reference` as `TermSelect`'s value: one of its terms, or for a
 * rule set a reference with one of the rule's metatypes inline (`classified_as`, ADR-0032) or,
 * for a rule with neither metatypes nor broader roots, of one of the rule's `classes`. The
 * rule's `exclusions` are never claimed. Every address counts that the reference, or a metatype of
 * it, stands for.
 */
export function claims(
  vocabulary: BundleVocabulary,
  reference: Reference,
  known: EquivalentsOf,
): boolean {
  const rule = vocabulary.rule ?? null;
  const keys = keysOf(reference.id, reference.equivalents ?? [], known);
  if (rule !== null && namesOneOf(rule.exclusions, keys)) {
    return false;
  }
  if (termWithKey(vocabulary, keys) !== null) {
    return true;
  }
  if (vocabulary.mode !== "rule" || rule === null) {
    return false;
  }
  if (reference.metatypes.some((uri) => namesOneOf(rule.metatype_uris, keysOf(uri, [], known)))) {
    return true;
  }
  return (
    rule.metatype_uris.length === 0 &&
    rule.broader_roots.length === 0 &&
    reference.type !== null &&
    rule.classes.includes(reference.type)
  );
}

/** The values of one path split by card. */
export interface Partition<T> {
  /** Values by the id of the Value Set whose card shows them. */
  claimed: Map<string, T[]>;
  /** Values no card takes ("Other Classifications"). */
  other: T[];
  /** Values whose route is not settled yet (their `entity_labels` facts are being fetched). */
  pending: T[];
}

/**
 * Split `values` by card: `route` names a value's card (or `null`), `settled` says whether a
 * `null` route is final. Every card in `cardIds` has an entry, empty or not.
 */
export function partitionClassifications<T>(
  values: readonly T[],
  cardIds: readonly string[],
  route: (value: T) => string | null,
  settled: (value: T) => boolean,
): Partition<T> {
  const claimed = new Map<string, T[]>(cardIds.map((id) => [id, []]));
  const other: T[] = [];
  const pending: T[] = [];
  for (const value of values) {
    const card = route(value);
    if (card !== null) {
      claimed.get(card)?.push(value);
    } else if (settled(value)) {
      other.push(value);
    } else {
      pending.push(value);
    }
  }
  return { claimed, other, pending };
}

/** The cards of one path. */
export interface ClassificationGroup {
  /** The Value Sets of the cards, in card order. */
  vocabularies: BundleVocabulary[];
  /** Value Sets bound to the path without a slot of their own: the owner renders their cards. */
  unslotted: BundleVocabulary[];
  /**
   * The slot that renders the unslotted cards and "Other Classifications": the path's last slot
   * that is not `advanced` (so that they are not hidden behind "Add details"), else its last.
   */
  ownerSlotId: string;
}

/**
 * The cards of a path that no profile `classification` slot edits, such as an event's type
 * (`carried_out[Activity].classified_as`, issue #213): the slot's own Value Set (if any) first,
 * then every other Value Set bound to `(recordClass, path)` in bundle order, all rendered by the
 * slot.
 */
export function bindingGroup(
  bundle: VocabBundle | null,
  recordClass: string,
  path: string,
  slot: Pick<ProfileSlot, "id" | "value_set">,
): ClassificationGroup {
  const own = findVocabulary(bundle, slot.value_set);
  const unslotted = boundVocabularyIds(bundle, recordClass, path)
    .filter((id) => id !== own?.id)
    .map((id) => findVocabulary(bundle, id))
    .filter((vocabulary): vocabulary is BundleVocabulary => vocabulary !== null);
  return {
    vocabularies: own === null ? unslotted : [own, ...unslotted],
    unslotted,
    ownerSlotId: slot.id,
  };
}

/** The {@link ClassificationGroup} of every path that has a `classification` slot, by path. */
export function classificationGroups(
  profile: UiProfile,
  bundle: VocabBundle | null,
): Map<string, ClassificationGroup> {
  const slotsByPath = new Map<string, { ids: string[]; owner: string; shown: boolean }>();
  for (const section of profile.sections) {
    for (const slot of section.slots) {
      if (slot.widget !== "classification" || slot.value_set === undefined) {
        continue;
      }
      const entry = slotsByPath.get(slot.path) ?? { ids: [], owner: slot.id, shown: false };
      if (slot.value_set !== null && !entry.ids.includes(slot.value_set)) {
        entry.ids.push(slot.value_set);
      }
      const shown = section.advanced !== true && !slot.advanced;
      if (shown || !entry.shown) {
        entry.owner = slot.id;
        entry.shown = shown;
      }
      slotsByPath.set(slot.path, entry);
    }
  }
  const groups = new Map<string, ClassificationGroup>();
  for (const [path, { ids, owner }] of slotsByPath) {
    const extra = boundVocabularyIds(bundle, profile.class, path).filter((id) => !ids.includes(id));
    const resolve = (list: string[]) =>
      list
        .map((id) => findVocabulary(bundle, id))
        .filter((vocabulary): vocabulary is BundleVocabulary => vocabulary !== null);
    const unslotted = resolve(extra);
    groups.set(path, {
      vocabularies: [...resolve(ids), ...unslotted],
      unslotted,
      ownerSlotId: owner,
    });
  }
  return groups;
}
