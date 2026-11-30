/**
 * Apply an edit of the raw JSON-LD inspector to the live draft (Phase 2 Step 2.3) with the
 * `paths.ts` operations, so that the edit merges with everyone else's like any widget's.
 *
 * The edit is the difference between the JSON the inspector showed (`before`) and the edited
 * JSON (`after`), compared property by property at the top level of the record:
 *
 * - **Array properties** are compared as multisets of items (canonical JSON): an item only in
 *   `before` removes one entry of the draft with that JSON, an item only in `after` is added at
 *   the end (`addReference` for a reference, `addNode` for a node). Unchanged entries are not
 *   touched, so concurrent edits to them survive; a changed entry is removed and added again;
 *   a new order of unchanged items is not applied.
 * - **Single values** are replaced: `setObject` for a node or reference, `setScalar` for a
 *   string, number, boolean or `null` (a `content` text gets the one splice that turns the old
 *   string into the new one). A property missing from `after` is removed.
 * - `id`, `type`, `@context` and the root `_label` (derived from the names, ADR-0036) cannot be
 *   changed here ({@link FixedKeyError}). Anything the operations reject (an array of plain
 *   values, an empty array, a reserved key) is a `ProjectionError`.
 *
 * Everything is one transaction with the editor's local origin: one undo step. The operations
 * are first run on a copy of the document, so a rejected edit changes nothing.
 */
import * as Y from "yjs";

import {
  addNode,
  addReference,
  listEntries,
  removeEntry,
  removeValue,
  setObject,
  setScalar,
} from "./paths.ts";
import { projectEntry } from "./project.ts";
import {
  canonicalJson,
  isNode,
  isObject,
  isReference,
  isStructured,
  type JsonObject,
  own,
  PROJ_BAD_PATH,
  ProjectionError,
} from "./rules.ts";

/** Keys of the root that the inspector cannot change. */
export const FIXED_KEYS: readonly string[] = ["id", "type", "@context", "_label"];

/** The edit changes one of {@link FIXED_KEYS}. */
export class FixedKeyError extends Error {
  constructor(readonly key: string) {
    super(`${key} cannot be changed`);
    this.name = "FixedKeyError";
  }
}

function same(a: unknown, b: unknown): boolean {
  return (
    canonicalJson(a ?? null) === canonicalJson(b ?? null) && (a === undefined) === (b === undefined)
  );
}

function isEntryArray(value: unknown): value is unknown[] {
  return Array.isArray(value) && value.length > 0;
}

/** Remove whatever `key` holds now: its entries, or its single value. */
function clear(doc: Y.Doc, key: string, origin: object): void {
  const entries = listEntries(doc, key);
  if (entries.length > 0) {
    for (const [entryKey] of entries) {
      removeEntry(doc, key, entryKey, { origin });
    }
  } else {
    removeValue(doc, key, { origin });
  }
}

function addItem(doc: Y.Doc, key: string, item: unknown, origin: object): void {
  if (isReference(item)) {
    const label = own(item, "_label");
    addReference(doc, key, own(item, "id") as string, {
      origin,
      type: typeof own(item, "type") === "string" ? (own(item, "type") as string) : null,
      label: typeof label === "string" ? label : null,
    });
  } else if (isObject(item) && isNode(item)) {
    addNode(doc, key, item, { origin });
  } else {
    throw new ProjectionError(PROJ_BAD_PATH, `${key}: only nodes and references can be added`);
  }
}

function applyArray(
  doc: Y.Doc,
  key: string,
  before: unknown,
  after: unknown[],
  origin: object,
): void {
  if (!isEntryArray(before)) {
    clear(doc, key, origin);
    for (const item of after) {
      addItem(doc, key, item, origin);
    }
    return;
  }
  const remaining = after.map((item) => canonicalJson(item));
  const removed: string[] = [];
  for (const item of before) {
    const text = canonicalJson(item);
    const index = remaining.indexOf(text);
    if (index >= 0) {
      remaining.splice(index, 1);
    } else {
      removed.push(text);
    }
  }
  for (const text of removed) {
    const entry = listEntries(doc, key).find(
      ([, map]) => canonicalJson(projectEntry(map)) === text,
    );
    if (entry !== undefined) {
      removeEntry(doc, key, entry[0], { origin });
    }
  }
  const added = [...remaining];
  for (const item of after) {
    const index = added.indexOf(canonicalJson(item));
    if (index >= 0) {
      added.splice(index, 1);
      addItem(doc, key, item, origin);
    }
  }
}

function applyKey(doc: Y.Doc, key: string, before: unknown, after: unknown, origin: object) {
  if (after === undefined) {
    clear(doc, key, origin);
  } else if (isEntryArray(after)) {
    applyArray(doc, key, before, after, origin);
  } else if (isObject(after) && isStructured(after)) {
    if (isEntryArray(before)) {
      clear(doc, key, origin);
    }
    setObject(doc, key, after, { origin });
  } else if (
    after === null ||
    typeof after === "string" ||
    typeof after === "number" ||
    typeof after === "boolean"
  ) {
    if (isEntryArray(before) || isObject(before)) {
      clear(doc, key, origin);
    }
    setScalar(doc, key, after, { origin });
  } else {
    throw new ProjectionError(PROJ_BAD_PATH, `${key}: this value cannot be written here`);
  }
}

function applyAll(doc: Y.Doc, before: JsonObject, after: JsonObject, origin: object): void {
  doc.transact(() => {
    for (const key of new Set([...Object.keys(before), ...Object.keys(after)])) {
      if (!same(own(before, key), own(after, key))) {
        applyKey(doc, key, own(before, key), own(after, key), origin);
      }
    }
  }, origin);
}

/** Apply the edit `before` → `after` to `doc` (see the module comment). */
export function applyJsonEdit(
  doc: Y.Doc,
  before: JsonObject,
  after: JsonObject,
  origin: object,
): void {
  for (const key of FIXED_KEYS) {
    if (!same(own(before, key), own(after, key))) {
      throw new FixedKeyError(key);
    }
  }
  const trial = new Y.Doc();
  Y.applyUpdate(trial, Y.encodeStateAsUpdate(doc));
  applyAll(trial, before, after, origin);
  applyAll(doc, before, after, origin);
}
