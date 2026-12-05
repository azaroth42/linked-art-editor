import { useTranslation } from "react-i18next";

import { addNode, removeEntry } from "../crdt/paths.ts";
import { useEntries, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { newPublication } from "./publication.ts";
import { PublicationEntry } from "./PublicationEntry.tsx";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { ROW, SMALL_BUTTON } from "./styles.ts";
import { boundVocabularyIds } from "./vocab.ts";

/**
 * `publication` (issue #204): the activities a text is `used_for` (`used_for[Activity]`), above
 * all its publication: an `Activity` classified as Publishing (aat:300054686) carried out by the
 * publisher, with a date and a place, as the linked.art Document page models it. Each activity
 * has its publisher (or other agents), date (EDTF), place and type ({@link PublicationEntry}).
 * "Add publication" adds an activity already typed Publishing, in one write and one undo step;
 * "Add other activity" adds an untyped one (an editing, a translation). Every other property of
 * an activity (statements, a `_label`, LUX's extra time-span keys) stays in the record untouched.
 *
 * The type takes the slot's `value_set`, else the Value Sets bound to `<slot path>.classified_as`
 * (`vocab:activity_types`): its cards, else a concept search.
 */
export function PublicationWidget({ slot, base }: WidgetProps) {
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
        <PublicationEntry
          key={key}
          slot={slot}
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
          onClick={() => addNode(env.doc, slot.path, newPublication(), options)}
        >
          {t("widgets.publication.add_publication")}
        </button>
        <button
          type="button"
          className={SMALL_BUTTON}
          disabled={env.disabled}
          onClick={() => addNode(env.doc, slot.path, { type: "Activity" }, options)}
        >
          {t("widgets.publication.add_activity")}
        </button>
      </div>
    </SlotFieldset>
  );
}
