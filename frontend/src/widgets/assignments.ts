/**
 * The `AttributeAssignment` a node is `assigned_by` (linked.art "Assigned Value as Subject
 * Entity"): who assigned an identifier (issue #239) and which part of the object a dimension
 * measures (issue #240).
 *
 * The widgets edit one property of the assignment through a path that starts at the node
 * ({@link ASSIGNMENT}`.carried_out_by`, {@link ASSIGNMENT}`.classified_as`), so the first value
 * creates the assignment (R21). When a node has several assignments, each is edited on its own,
 * from the assignment's map. Removing the last value of an assignment that holds nothing else
 * removes the assignment too, in the same transaction ({@link pruneAssignment}): an assignment
 * that still holds something the widget does not edit (LUX's `motivated_by`, a `technique`, a
 * date) is kept.
 */
import * as Y from "yjs";

import { getPath, listEntries, removeEntry, removeValue, type YMap } from "../crdt/paths.ts";
import { projectObject } from "../crdt/project.ts";

/** The assignments of a node, from the node: `assigned_by[AttributeAssignment]`. */
export const ASSIGNMENT = "assigned_by[AttributeAssignment]";

/** The keys of an assignment that hold nothing a widget edits or a reader needs. */
const EMPTY_KEYS = new Set(["id", "type", "_label"]);

/** The assignments of `node`, in order (array entries, or the single value). */
export function assignmentsOf(doc: Y.Doc, node: YMap): YMap[] {
  return getPath(doc, ASSIGNMENT, { base: node }).filter(
    (value): value is YMap => value instanceof Y.Map,
  );
}

/** A React key for the assignment at `index`: its `id`, else its position. */
export function assignmentKey(assignment: YMap, index: number): string {
  const id = assignment.get("id");
  return typeof id === "string" ? id : String(index);
}

/** True if `assignment` holds nothing but its `id`, `type` and `_label`. */
export function isEmptyAssignment(assignment: YMap): boolean {
  return Object.keys(projectObject(assignment)).every((key) => EMPTY_KEYS.has(key));
}

/**
 * Remove `assignment` from `node` if it holds nothing else (see {@link isEmptyAssignment}).
 * Call it inside the transaction that removed the assignment's last value.
 */
export function pruneAssignment(
  doc: Y.Doc,
  node: YMap,
  assignment: YMap,
  options: { origin: object },
): void {
  if (!isEmptyAssignment(assignment)) {
    return;
  }
  const entry = listEntries(doc, "assigned_by", { base: node }).find(
    ([, map]) => map === assignment,
  );
  if (entry !== undefined) {
    removeEntry(doc, "assigned_by", entry[0], { base: node, origin: options.origin });
  } else if (getPath(doc, "assigned_by", { base: node })[0] === assignment) {
    removeValue(doc, "assigned_by", { base: node, origin: options.origin });
  }
}

/** Remove every assignment of `node` that holds nothing else; see {@link pruneAssignment}. */
export function pruneAssignments(doc: Y.Doc, node: YMap, options: { origin: object }): void {
  for (const assignment of assignmentsOf(doc, node)) {
    pruneAssignment(doc, node, assignment, options);
  }
}
