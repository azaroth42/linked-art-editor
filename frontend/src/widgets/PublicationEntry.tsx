import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import type { YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { useWidgetEnv } from "./environment.ts";
import type { EventField } from "./events.ts";
import { eventSubSlots } from "./events.ts";
import { EventSubFields } from "./EventSubFields.tsx";
import { isPublishingType, PUBLICATION_FIELDS } from "./publication.ts";
import { ENTRY, SMALL_BUTTON } from "./styles.ts";

interface PublicationEntryProps {
  /** The `publication` slot (`used_for[Activity]`). */
  slot: ProfileSlot;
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
 * One activity of the `publication` widget. A publication (classified as Publishing, or as a
 * concept that names it as an `equivalent`) is "Publication n" and its agents are its
 * publishers; any other activity (an editing, say) is "Activity n" with the `event` widget's
 * labels. Both edit the same fields: who, when, where, and the type.
 */
export function PublicationEntry({
  slot,
  entry,
  number,
  typeValueSet,
  typePath,
  onRemove,
}: PublicationEntryProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { json: types } = useYPath(env.doc, "classified_as", { base: entry });
  const publication = types.some(isPublishingType);
  const name = t(publication ? "widgets.publication.publication" : "widgets.publication.activity", {
    number,
  });
  const label = (field: EventField) =>
    publication && field === "carried_out_by"
      ? t("widgets.publication.publisher", { name })
      : t(`widgets.event.${field}`, { name });
  return (
    <div className={ENTRY} data-testid="publication-entry">
      <EventSubFields
        slots={eventSubSlots(slot, "", PUBLICATION_FIELDS, label, typeValueSet)}
        base={entry}
        typePath={typePath}
      />
      <div>
        <button type="button" className={SMALL_BUTTON} disabled={env.disabled} onClick={onRemove}>
          {t("widgets.remove", { name })}
        </button>
      </div>
    </div>
  );
}
