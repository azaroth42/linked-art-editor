import { useTranslation } from "react-i18next";

import { addNode, removeEntry } from "../crdt/paths.ts";
import { ActivityEntry } from "./ActivityEntry.tsx";
import { type ActivityKind, newActivity } from "./activityKinds.ts";
import { useEntries, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { ROW, SMALL_BUTTON } from "./styles.ts";
import { boundVocabularyIds } from "./vocab.ts";

interface ActivityListWidgetProps extends WidgetProps {
  kind: ActivityKind;
}

/**
 * Every `Activity` at the slot path, those of `kind` first in name ({@link ActivityEntry}):
 * the `publication` widget (a text's publications, issue #204) and the `professional_activity`
 * widget (when and where a person or group was active, issues #199 and #200). "Add …" adds an
 * activity already typed as the kind, in one write and one undo step; "Add other activity" adds
 * an untyped one. Every other property of an activity (statements, a `_label`, LUX's extra
 * time-span keys) stays in the record untouched.
 *
 * The type takes the slot's `value_set`, else the Value Sets bound to `<slot path>.classified_as`
 * (`vocab:activity_types`, and on Person and Group `vocab:occupation`): their cards, else a
 * concept search.
 */
export function ActivityListWidget({ slot, base, kind }: ActivityListWidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { label, help } = useSlotText(slot);
  const entries = useEntries(env.doc, slot.path, base);
  const typePath = `${slot.path}.classified_as`;
  const typeValueSet =
    slot.value_set ?? boundVocabularyIds(env.bundle, env.recordClass, typePath)[0] ?? null;
  const options = { base, origin: env.origin };

  return (
    <SlotFieldset label={label} help={help} required={slot.required} empty={entries.length === 0}>
      {entries.map(([key, entry], index) => (
        <ActivityEntry
          key={key}
          slot={slot}
          kind={kind}
          entry={entry}
          number={index + 1}
          typeValueSet={typeValueSet}
          typePath={typePath}
          onRemove={() => removeEntry(env.doc, slot.path, key, options)}
        />
      ))}
      <div className={ROW}>
        <button
          type="button"
          className={SMALL_BUTTON}
          disabled={env.disabled}
          onClick={() => addNode(env.doc, slot.path, newActivity(kind), options)}
        >
          {t(kind.addKey)}
        </button>
        <button
          type="button"
          className={SMALL_BUTTON}
          disabled={env.disabled}
          onClick={() => addNode(env.doc, slot.path, { type: "Activity" }, options)}
        >
          {t(kind.addOtherKey)}
        </button>
      </div>
    </SlotFieldset>
  );
}
