import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import type { YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { isConcept } from "../vocab/concepts.ts";
import type { ActivityKind } from "./activityKinds.ts";
import { useWidgetEnv } from "./environment.ts";
import type { EventField } from "./events.ts";
import { eventSubSlots } from "./events.ts";
import { EventSubFields } from "./EventSubFields.tsx";
import { ENTRY, REMOVE_BUTTON } from "./styles.ts";

interface ActivityEntryProps {
  /** The slot (`used_for[Activity]`, `carried_out[Activity]`). */
  slot: ProfileSlot;
  /** The kind of the list (`activityKinds.ts`). */
  kind: ActivityKind;
  /** The activity's map. */
  entry: YMap;
  /** Its position in the list, from 1. */
  number: number;
  /** The Value Set of the activities' type (`vocab:activity_types`), or `null`. */
  typeValueSet: string | null;
  /** The path of the activities' `classified_as` from the record root. */
  typePath: string;
  onRemove: () => void;
}

/**
 * One activity of a `publication` or `professional_activity` list. An activity of the list's
 * kind (classified as its concept, or as one that stands for it) is named
 * and labelled as such ("Publication n" with its publishers; "Professional activity n", active
 * when and where); any other is "Activity n" with the `event` widget's labels.
 */
export function ActivityEntry({
  slot,
  kind,
  entry,
  number,
  typeValueSet,
  typePath,
  onRemove,
}: ActivityEntryProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { json: types } = useYPath(env.doc, "classified_as", { base: entry });
  const own = types.some((type) => isConcept(type, kind.type, env.known));
  const name = t(own ? kind.entryKey : kind.otherKey, { number });
  const label = (field: EventField) =>
    t((own ? kind.labelKeys[field] : undefined) ?? `widgets.event.${field}`, { name });
  return (
    <div className={ENTRY} data-testid={kind.testId}>
      <EventSubFields
        slots={eventSubSlots(slot, "", own ? kind.fields : kind.otherFields, label, typeValueSet)}
        base={entry}
        typePath={typePath}
      />
      <div>
        <button type="button" className={REMOVE_BUTTON} disabled={env.disabled} onClick={onRemove}>
          {t("widgets.remove", { name })}
        </button>
      </div>
    </div>
  );
}
