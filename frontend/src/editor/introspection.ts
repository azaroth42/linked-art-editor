/**
 * Adding what the Resource Introspection Proxy found to the draft (Step 2.12, spec §6.4).
 *
 * `POST /api/introspect` answers one Linked Art fragment per property a URL can be added to
 * (`representation`, `subject_of`, `equivalent`). A drop on the record header asks which one
 * (`DropDisambiguation`); a drop on a `digital_object` slot commits to the slot's property, and
 * one on an `entity_ref` slot becomes a typed reference. Every write here is one undoable
 * transaction with the editor's local origin.
 */
import type * as Y from "yjs";

import type { Schemas } from "../api/client.ts";
import type { ProfileSlot } from "../api/hooks/editing.ts";
import { addNode, addReference, type YMap } from "../crdt/paths.ts";
import { parsePath } from "../crdt/pathSyntax.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { REF_MIME } from "../workbench/refPayload.ts";

export type IntrospectResult = Schemas["IntrospectResult"];
export type IntrospectTarget = "representation" | "subject_of" | "equivalent";

/** The order the targets are offered in. */
export const TARGETS: readonly IntrospectTarget[] = ["representation", "subject_of", "equivalent"];

const HTTP_URL = /^https?:\/\/\S+$/i;

/** Whether `text` is one `http(s)` URL (what a drop or a paste may carry). */
export function isHttpUrl(text: string): boolean {
  return HTTP_URL.test(text.trim());
}

/** The URL a native drag carries: the first `text/uri-list` entry, else `text/plain`. */
export function urlFromDataTransfer(data: DataTransfer | null): string | null {
  if (data === null || Array.from(data.types).includes(REF_MIME)) {
    return null;
  }
  const list = data
    .getData("text/uri-list")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => line !== "" && !line.startsWith("#"));
  const candidate = list ?? data.getData("text/plain").trim();
  return isHttpUrl(candidate) ? candidate : null;
}

/** Whether a native drag may carry a URL (its data is readable only on drop). */
export function mayCarryUrl(data: DataTransfer | null): boolean {
  if (data === null) {
    return false;
  }
  const types = Array.from(data.types);
  return (
    !types.includes(REF_MIME) && (types.includes("text/uri-list") || types.includes("text/plain"))
  );
}

/** The targets the result offers, in {@link TARGETS} order. */
export function targetsOf(result: IntrospectResult): IntrospectTarget[] {
  return TARGETS.filter((target) => result.fragments[target] !== undefined);
}

function clone(value: unknown): JsonObject {
  return structuredClone(value) as JsonObject;
}

/**
 * Add the fragment for `target` at the record's root: an embedded node for `representation`
 * and `subject_of`, a reference of the record's own class for `equivalent`. Returns the entry
 * key, or `null` if the result has no fragment for it.
 */
export function addIntrospected(
  doc: Y.Doc,
  result: IntrospectResult,
  target: IntrospectTarget,
  options: { recordClass: string; origin: object },
): string | null {
  const fragment = result.fragments[target];
  if (fragment === undefined) {
    return null;
  }
  if (target === "equivalent") {
    const id = typeof fragment.id === "string" ? fragment.id : result.url;
    return addReference(doc, "equivalent", id, {
      type: options.recordClass,
      origin: options.origin,
    });
  }
  return addNode(doc, target, clone(fragment), { origin: options.origin });
}

/** The `DigitalObject` inside a `representation` or `subject_of` fragment, if any. */
export function digitalObjectOf(fragment: Record<string, unknown> | undefined): JsonObject | null {
  if (fragment === undefined) {
    return null;
  }
  for (const key of ["digitally_shown_by", "digitally_carried_by"]) {
    const value = fragment[key];
    if (Array.isArray(value) && typeof value[0] === "object" && value[0] !== null) {
      return clone(value[0]);
    }
  }
  return null;
}

/**
 * Add the result to a `digital_object` slot (`representation[VisualItem]`,
 * `subject_of[LinguisticObject]`): the slot's own fragment if there is one, else the digital
 * object of the other, wrapped in the slot's class. Returns the entry key, or `null` if the
 * result has no digital object (linked data dropped on an images slot is still a web resource,
 * so that never happens for the kinds the server knows).
 */
export function addToDigitalObjectSlot(
  doc: Y.Doc,
  slot: ProfileSlot,
  result: IntrospectResult,
  options: { base: YMap | null; origin: object },
): string | null {
  const segment = parsePath(slot.path).at(-1);
  const embedClass = segment?.typeFilter ?? "LinguisticObject";
  const property = segment?.key;
  const own = property === "representation" || property === "subject_of" ? property : null;
  const fragment =
    own === null ? undefined : (result.fragments[own] as Record<string, unknown> | undefined);
  let node: JsonObject | null = null;
  if (fragment !== undefined && fragment.type === embedClass) {
    node = clone(fragment);
  } else {
    const object =
      digitalObjectOf(result.fragments.representation as Record<string, unknown> | undefined) ??
      digitalObjectOf(result.fragments.subject_of as Record<string, unknown> | undefined);
    if (object !== null) {
      const carrier = embedClass === "VisualItem" ? "digitally_shown_by" : "digitally_carried_by";
      node = { type: embedClass, [carrier]: [object] };
    }
  }
  return node === null ? null : addNode(doc, slot.path, node, options);
}

/** The reference an `entity_ref` slot gets for a dropped URL: its class, or `null`. */
export function referenceClassFor(slot: ProfileSlot, result: IntrospectResult): string | null {
  const allowed = slot.allowed_classes ?? [];
  const found = result.reference_type ?? null;
  if (found !== null) {
    return allowed.length === 0 || allowed.includes(found) ? found : null;
  }
  return allowed.length === 1 ? (allowed[0] ?? null) : null;
}
