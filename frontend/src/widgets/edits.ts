/**
 * Compound edits the widgets make, each one Yjs transaction with the editor's local origin (so
 * one undo step), built from the `paths.ts` operations.
 */
import type * as Y from "yjs";

import {
  addReference,
  getPath,
  listEntries,
  removeEntry,
  removeValue,
  setObject,
  valueToJson,
  type YMap,
} from "../crdt/paths.ts";
import { decodePlain, VALUE_KEY } from "../crdt/rules.ts";
import { readReference, type Reference } from "./vocab.ts";

/** A reference to write: `_label` only when given (references picked in this session). */
export interface NewReference {
  id: string;
  type: string;
  label?: string | null;
}

/** One value of a property that should hold references. */
export interface HeldValue {
  /** The entry key, or `null` for a single value. */
  key: string | null;
  json: unknown;
  /** The value read as a reference; `null` if it is not one (a string, an object without `id`). */
  reference: Reference | null;
}

/** Every value at `path` from `base`, in order, whether or not it can be read as a reference. */
export function valuesAt(doc: Y.Doc, path: string, base: YMap | null): HeldValue[] {
  const held = (key: string | null, value: unknown): HeldValue => {
    const json = valueToJson(value);
    return { key, json, reference: readReference(json) };
  };
  const entries = listEntries(doc, path, { base });
  if (entries.length > 0) {
    return entries.map(([key, map]) =>
      held(key, map.has(VALUE_KEY) ? decodePlain(map.get(VALUE_KEY)) : map),
    );
  }
  return getPath(doc, path, { base })
    .slice(0, 1)
    .map((value) => held(null, value));
}

/** The references at `path` from `base`, with their entry keys (`null` for a single value). */
export function referencesAt(
  doc: Y.Doc,
  path: string,
  base: YMap | null,
): { key: string | null; reference: Reference }[] {
  return valuesAt(doc, path, base).flatMap(({ key, reference }) =>
    reference === null ? [] : [{ key, reference }],
  );
}

/**
 * Remove the references at `path` that `remove` selects, then add `add` (if given) at the end
 * of the array, all in one transaction.
 */
export function replaceReferences(
  doc: Y.Doc,
  path: string,
  options: {
    base: YMap | null;
    origin: object;
    remove: (reference: Reference) => boolean;
    add?: NewReference | null;
  },
): void {
  const { base, origin, remove, add } = options;
  doc.transact(() => {
    for (const { key, reference } of referencesAt(doc, path, base)) {
      if (!remove(reference)) {
        continue;
      }
      if (key === null) {
        removeValue(doc, path, { base, origin });
      } else {
        removeEntry(doc, path, key, { base, origin });
      }
    }
    if (add !== undefined && add !== null) {
      addReference(doc, path, add.id, { base, origin, type: add.type, label: add.label ?? null });
    }
  }, origin);
}

/** Whether `value` is the first reference of `values`: the one a field for one address shows. */
export function isFirstReference(
  value: HeldValue,
  _position: number,
  values: readonly HeldValue[],
): boolean {
  return values.find(({ reference }) => reference !== null) === value;
}

/** Remove one reference found by {@link referencesAt}: an array entry, or the single value. */
export function removeReference(
  doc: Y.Doc,
  path: string,
  key: string | null,
  options: { base: YMap | null; origin: object },
): void {
  if (key === null) {
    removeValue(doc, path, options);
  } else {
    removeEntry(doc, path, key, options);
  }
}

/** Set the single-valued reference at `path` (e.g. a dimension's `unit`), or remove it. */
export function setReference(
  doc: Y.Doc,
  path: string,
  reference: NewReference | null,
  options: { base: YMap | null; origin: object },
): void {
  const { base, origin } = options;
  if (reference === null) {
    removeValue(doc, path, { base, origin });
    return;
  }
  const object: Record<string, unknown> = { id: reference.id, type: reference.type };
  if (reference.label !== undefined && reference.label !== null) {
    object._label = reference.label;
  }
  setObject(doc, path, object, { base, origin });
}

/**
 * Put `next` where the value with entry `key` is, or only remove that value (`next` `null`), or
 * only add `next` at the end (`key` `undefined`: there is nothing to replace). Every other value
 * of the property stays, where it is. One transaction with `origin`.
 */
export function replaceOneReference(
  doc: Y.Doc,
  property: string,
  key: string | null | undefined,
  next: NewReference | null,
  options: { base: YMap | null; origin: object },
): void {
  const { base, origin } = options;
  doc.transact(() => {
    let beforeKey: string | null = null;
    if (key !== undefined) {
      const keys = valuesAt(doc, property, base).map((value) => value.key);
      beforeKey = keys[keys.indexOf(key) + 1] ?? null;
      removeReference(doc, property, key, { base, origin });
    }
    if (next !== null) {
      const { id, type, label = null } = next;
      addReference(doc, property, id, { base, origin, type, label, beforeKey });
    }
  }, origin);
}

/**
 * Replace the first reference of `property` (from `base`) with `{id: uri, type}` in place, or
 * remove it (`uri` `null`); further references stay. One transaction with `origin`.
 */
export function replaceFirstReference(
  doc: Y.Doc,
  property: string,
  uri: string | null,
  options: { base: YMap | null; origin: object; type: string },
): void {
  const { base, origin, type } = options;
  doc.transact(() => {
    const [first, second] = referencesAt(doc, property, base);
    if (first !== undefined) {
      removeReference(doc, property, first.key, { base, origin });
    }
    if (uri !== null) {
      addReference(doc, property, uri, { base, origin, type, beforeKey: second?.key ?? null });
    }
  }, origin);
}
