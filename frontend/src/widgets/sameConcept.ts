/**
 * When two references name the same concept (issue #359, ADR-0079): they have the same address,
 * or one lists the other among its equivalents, or both list the same address among theirs. The
 * local "preferred terms" and `aat:300404670`, which its record names as an `equivalent`, are one
 * classification. The same rule as `lae.validation.repeats` (`LAE-RULE-006`), which reports what
 * reaches a record by another way than the pickers.
 *
 * It is a rule about two references: it is not followed through a third.
 */
import { parsePath } from "../crdt/pathSyntax.ts";
import type { Reference } from "./vocab.ts";

/**
 * The properties whose values are concepts that say something of the node, in no order (as
 * `CONCEPT_LISTS` in `lae.validation.repeats`). In any other list only the same address is a
 * repeat: a concept may well have both a local record and the authority's as `broader` or
 * `equivalent`, and two people who share an equivalent are for a merge to settle.
 */
export const CONCEPT_LISTS: ReadonlySet<string> = new Set([
  "classified_as",
  "made_of",
  "technique",
  "language",
]);

/** Whether `path` ends in one of the {@link CONCEPT_LISTS}. */
export function isConceptList(path: string): boolean {
  return CONCEPT_LISTS.has(parsePath(path).at(-1)?.key ?? "");
}

/** `uri` for comparison: `http` and `https` are the same address. */
export function conceptKey(uri: string): string {
  return uri.replace(/^https?:/i, "");
}

/** What is known of the other addresses of a concept. */
export type EquivalentsOf = (uri: string) => readonly string[];

/** Nothing is known of any equivalents: only the same address is the same. */
export const NO_EQUIVALENTS: EquivalentsOf = () => [];

/** The first of `held` that names the same concept as `uri`, or `null`. */
export function findSame(
  held: readonly Reference[],
  uri: string,
  equivalentsOf: EquivalentsOf = NO_EQUIVALENTS,
): Reference | null {
  const wanted = new Set([uri, ...equivalentsOf(uri)].map(conceptKey));
  return (
    held.find((reference) =>
      [reference.id, ...(reference.equivalents ?? []), ...equivalentsOf(reference.id)].some(
        (address) => wanted.has(conceptKey(address)),
      ),
    ) ?? null
  );
}
