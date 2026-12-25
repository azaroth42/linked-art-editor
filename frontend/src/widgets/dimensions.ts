/**
 * What the `dimension` widget reads besides each dimension's value, unit and type (issue #240):
 * the part measured, and the record's Dimensions statements.
 */
import { valueToJson, type YMap } from "../crdt/paths.ts";
import { formatSegment, parsePath } from "../crdt/pathSyntax.ts";
import { type EquivalentsOf, isConcept } from "../vocab/concepts.ts";
import { ASSIGNMENT } from "./assignments.ts";

/** The type of a measuring assignment itself (cromulent's `Measuring`), not a part measured. */
export const MEASURING = "http://vocab.getty.edu/aat/300053578";

/** The statement type of a Dimensions statement (linked.art, Physical: Dimension Statement). */
export const DIMENSION_STATEMENT = "http://vocab.getty.edu/aat/300435430";

/**
 * Where the measured parts' Value Set is bound for a `dimension` slot path:
 * `<path>.assigned_by[AttributeAssignment].classified_as` (`vocab:dimension_parts`).
 */
export function partPath(path: string): string {
  return `${path}.${ASSIGNMENT}.classified_as`;
}

/**
 * The statements of the entity that has the dimensions: the slot path without its last
 * segment, then `referred_to_by[LinguisticObject]` (`dimension` → the record's statements).
 */
export function statementsPath(path: string): string {
  const owner = parsePath(path).slice(0, -1).map(formatSegment);
  return [...owner, "referred_to_by[LinguisticObject]"].join(".");
}

/** True if the statement is typed Dimensions statement, or as a concept that stands for it. */
export function isDimensionStatement(entry: YMap, known: EquivalentsOf): boolean {
  const { classified_as: types } = valueToJson(entry) as Record<string, unknown>;
  return (Array.isArray(types) ? types : [types]).some((type) =>
    isConcept(type, DIMENSION_STATEMENT, known),
  );
}
