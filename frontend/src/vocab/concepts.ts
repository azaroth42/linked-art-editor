/**
 * What an address stands for: concepts recognised through `equivalent` (contract 1.19c §2.2,
 * ADR-0082). The mirror of the pure functions of `lae.vocab.equivalents`; both are tested with
 * `backend/tests/vocab/data/equivalents_cases.json`.
 *
 * A reference stands for its own `id`, then for the `equivalent` ids stated inline on it, then
 * for those in the root of the concept's record here. It is one step: none of these is looked up
 * again. Addresses are compared by {@link conceptKey}.
 *
 * What the records state comes from the server: for the well-known concepts, such as the
 * languages and Primary Name, all at once (`useRecognisedConcepts.ts`); for any other concept
 * from the `equivalents` of `GET /api/vocab/entity-labels` (`useEntityLabels.ts`).
 */
import { isObject, own } from "../crdt/rules.ts";

/**
 * The other addresses of a concept, as its record here states them, in the order the server gives
 * them (sorted). Always an argument: a caller that has no data passes {@link NOTHING_KNOWN}.
 */
export type EquivalentsOf = (uri: string) => readonly string[];

const NONE: readonly string[] = [];

/** Only a reference's own id and its inline equivalents count. */
export const NOTHING_KNOWN: EquivalentsOf = () => NONE;

/** The addresses the server gave, by URI. */
export function knownFrom(known: Readonly<Record<string, readonly string[]>>): EquivalentsOf {
  const byUri = new Map(Object.entries(known));
  return (uri) => byUri.get(uri) ?? NONE;
}

const AAT_KEY = "//vocab.getty.edu/aat/";

/**
 * `uri` for comparison: one form for its `http:`, `https:` and `aat:` spellings. One scheme is
 * taken off, once, as the server does: `http:aat:1` is not `aat:1`.
 */
export function conceptKey(uri: string): string {
  const scheme = /^(?:(aat)|https?):/i.exec(uri);
  if (scheme === null) {
    return uri;
  }
  const rest = uri.slice(scheme[0].length);
  return scheme[1] === undefined ? rest : AAT_KEY + rest;
}

/** The `id` of each entry of the `equivalent` of `node` (a record or a reference, as JSON). */
export function statedEquivalents(node: unknown): string[] {
  if (!isObject(node)) {
    return [];
  }
  const held = own(node, "equivalent");
  return (Array.isArray(held) ? held : [held])
    .map((entry: unknown) => (isObject(entry) ? own(entry, "id") : undefined))
    .filter((id) => typeof id === "string");
}

/** The keys of a reference's address, of those it states and of those its record states. */
export function keysOf(
  id: string | null,
  stated: readonly string[],
  known: EquivalentsOf,
): string[] {
  const all = id === null ? stated : [id, ...stated, ...known(id)];
  return all.map(conceptKey);
}

/** The {@link conceptKey} of each address `reference` (JSON) stands for, best first. */
export function addresses(reference: unknown, known: EquivalentsOf): string[] {
  const id = isObject(reference) ? own(reference, "id") : undefined;
  return keysOf(typeof id === "string" ? id : null, statedEquivalents(reference), known);
}

/** Whether `reference` (JSON) stands for the concept at `uri`. */
export function isConcept(reference: unknown, uri: string, known: EquivalentsOf): boolean {
  return addresses(reference, known).includes(conceptKey(uri));
}

/** The first of {@link addresses} that is in `wanted`, a set of {@link conceptKey}s, or `null`. */
export function standsFor(
  reference: unknown,
  wanted: { has: (key: string) => boolean },
  known: EquivalentsOf,
): string | null {
  return addresses(reference, known).find((key) => wanted.has(key)) ?? null;
}
