/**
 * What the `dimension` widget reads besides each dimension's value, unit and type (issue #240):
 * the part measured, and the record's Dimensions statements.
 */
import { valueToJson, type YMap } from "../crdt/paths.ts";
import { formatSegment, parsePath } from "../crdt/pathSyntax.ts";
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

function ids(value: unknown): string[] {
  const items = Array.isArray(value) ? value : value === undefined ? [] : [value];
  return items.flatMap((item) => {
    if (typeof item !== "object" || item === null) {
      return [];
    }
    const object = item as Record<string, unknown>;
    return typeof object.id === "string" ? [object.id] : [];
  });
}

/**
 * True if the statement is typed Dimensions statement: one of its types is
 * {@link DIMENSION_STATEMENT} or names it as an `equivalent` (LUX's own concepts do).
 */
export function isDimensionStatement(entry: YMap): boolean {
  const json = valueToJson(entry) as Record<string, unknown>;
  const types = Array.isArray(json.classified_as) ? json.classified_as : [json.classified_as];
  return types.some((type) => {
    if (typeof type !== "object" || type === null) {
      return false;
    }
    const object = type as Record<string, unknown>;
    return (
      object.id === DIMENSION_STATEMENT || ids(object.equivalent).includes(DIMENSION_STATEMENT)
    );
  });
}
