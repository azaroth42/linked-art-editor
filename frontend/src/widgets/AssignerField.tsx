import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import type { YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import {
  ASSIGNMENT,
  assignmentKey,
  assignmentsOf,
  pruneAssignment,
  pruneAssignments,
} from "./assignments.ts";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { useWidgetEnv } from "./environment.ts";

/** Who may assign an identifier: the institution (a Group), or a Person. */
export const ASSIGNER_CLASSES = ["Group", "Person"];

/** The assigning agents of an assignment, from the assignment. */
const AGENTS = "carried_out_by";

interface AssignerFieldProps {
  /** The `identifier` slot (its id prefixes the sub-slot ids). */
  slot: ProfileSlot;
  /** The `Identifier` node. */
  entry: YMap;
  /** The identifier's accessible name, e.g. "Identifiers 1". */
  name: string;
}

/**
 * "Assigned by" of one identifier (issue #239): the institution or person who assigned it,
 * `assigned_by[AttributeAssignment].carried_out_by` (linked.art, Assertions: "Assigned Value as
 * Subject Entity"). The first pick creates the assignment; removing its last agent removes the
 * assignment too, unless it holds something else (LUX's `motivated_by`), in the same undo step.
 * An identifier with several assignments shows one field per assignment.
 */
export function AssignerField({ slot, entry, name }: AssignerFieldProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  // Subscribes to the assignments, so that this re-renders when one is added or removed.
  useYPath(env.doc, "assigned_by", { base: entry });
  const assignments = assignmentsOf(env.doc, entry);
  const field = (id: string, path: string, label: string): ProfileSlot => ({
    id,
    label: { en: label },
    help_text: { en: t("widgets.identifier.assigned_by_help") },
    path,
    widget: "entity_ref",
    allowed_classes: ASSIGNER_CLASSES,
    multiple: true,
    required: false,
    advanced: false,
  });
  if (assignments.length <= 1) {
    return (
      <EntityRefAutocomplete
        slot={field(
          `${slot.id}_assigned_by`,
          `${ASSIGNMENT}.${AGENTS}`,
          t("widgets.identifier.assigned_by", { name }),
        )}
        base={entry}
        afterRemove={() => pruneAssignments(env.doc, entry, { origin: env.origin })}
      />
    );
  }
  return (
    <>
      {assignments.map((assignment, index) => {
        const label = t("widgets.identifier.assigned_by_numbered", { name, number: index + 1 });
        const agents = field(`${slot.id}_assigned_by_${String(index + 1)}`, AGENTS, label);
        return (
          <EntityRefAutocomplete
            key={assignmentKey(assignment, index)}
            slot={agents}
            base={assignment}
            afterRemove={() => pruneAssignment(env.doc, entry, assignment, { origin: env.origin })}
          />
        );
      })}
    </>
  );
}
