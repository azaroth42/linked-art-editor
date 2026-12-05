import { useTranslation } from "react-i18next";
import * as Y from "yjs";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import { formatPath, parsePath } from "../crdt/pathSyntax.ts";
import { getPath, type YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { assignedActivityClass, pruneAssigned } from "./assertions.ts";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { useValue, useWidgetEnv } from "./environment.ts";
import { AGENT_CLASSES } from "./production.ts";

interface AssignedValueFieldProps {
  /** The `assigned` sub-slot of the assignment (references; its path ends in `assigned`). */
  slot: ProfileSlot;
  base: YMap | null;
  /** The class of the node that has the assignment, if known. */
  subjectClass: string | null;
  /** The assignment's accessible name, e.g. "Other Relationships 1". */
  name: string;
}

/** The embedded activity classes an assignment can assign (`assertions.ts`). */
const ACTIVITY_CLASSES = ["Production", "Creation"];

/**
 * What an `AttributeAssignment` assigns (`assigned`): references to records, and, when it assigns
 * an embedded activity (its `assigned_property` is an object's `produced_by`, a production's
 * `part`, …, or it already holds such an activity), that activity's people or groups
 * (`assigned[<class>].carried_out_by`): the artist of an earlier or alternative attribution. The
 * first agent creates the activity (R21); removing its last agent removes an activity left with
 * nothing else, in the same undo step. Anything else the activity has is kept.
 */
export function AssignedValueField({ slot, base, subjectClass, name }: AssignedValueFieldProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const segments = parsePath(slot.path);
  const prefix = formatPath(segments.slice(0, -1));
  const at = (path: string) => (prefix === "" ? path : `${prefix}.${path}`);
  const property = useValue(env.doc, at("assigned_property"), base);
  // Subscribes to what is assigned, so that an activity added elsewhere shows its agents.
  useYPath(env.doc, slot.path, { base });
  const existing = ACTIVITY_CLASSES.find(
    (cls) => getPath(env.doc, `${slot.path}[${cls}]`, { base }).length > 0,
  );
  const activity =
    existing ?? assignedActivityClass(subjectClass, typeof property === "string" ? property : null);
  const agents: ProfileSlot | null =
    activity === null
      ? null
      : {
          id: `${slot.id}_agents`,
          label: { en: t("widgets.assertion.assigned_agents", { name }) },
          help_text: { en: t("widgets.assertion.assigned_agents_help") },
          path: `${slot.path}[${activity}].carried_out_by`,
          widget: "entity_ref",
          allowed_classes: AGENT_CLASSES,
          multiple: true,
          required: false,
          advanced: false,
        };
  const afterRemove = () => {
    const assignment = prefix === "" ? base : getPath(env.doc, prefix, { base })[0];
    if (activity !== null && assignment instanceof Y.Map) {
      pruneAssigned(env.doc, assignment as YMap, activity, { origin: env.origin });
    }
  };
  return (
    <>
      <EntityRefAutocomplete slot={slot} base={base} />
      {agents !== null && (
        <EntityRefAutocomplete slot={agents} base={base} afterRemove={afterRemove} />
      )}
    </>
  );
}
