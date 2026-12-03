import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import { addNode, removeEntry, type YMap } from "../crdt/paths.ts";
import { ClassificationCards } from "../editor/ClassificationCards.tsx";
import { EdtfWidget } from "./EdtfWidget.tsx";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { useEntries, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { type EventField, eventClass, eventFields, eventSubSlots } from "./events.ts";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { ENTRY, SMALL_BUTTON } from "./styles.ts";
import { TextWidget } from "./TextWidget.tsx";
import { boundVocabularyIds } from "./vocab.ts";

/**
 * The sub-widgets of one event node; `typePath` is the path of the nodes' `classified_as` from
 * the record root, where the Value Sets of a `classification` sub-slot are bound.
 */
function fields(slots: ProfileSlot[], base: YMap | null, typePath: string) {
  return slots.map((sub) => {
    if (sub.widget === "classification") {
      return <ClassificationCards key={sub.id} slot={sub} base={base} bindingPath={typePath} />;
    }
    if (sub.widget === "edtf") {
      return <EdtfWidget key={sub.id} slot={sub} base={base} />;
    }
    if (sub.widget === "text") {
      return <TextWidget key={sub.id} slot={sub} base={base} />;
    }
    return <EntityRefAutocomplete key={sub.id} slot={sub} base={base} />;
  });
}

interface EventWidgetProps extends WidgetProps {
  /** The sub-fields to edit; default: those of the node class (`events.ts`). */
  only?: readonly EventField[];
  /** The class of a new node; default: the class the slot path gives (`eventClass`). */
  nodeClass?: string;
}

/**
 * `event`: embedded event nodes, e.g. `destroyed_by` (one `Destruction`, single) or
 * `changed_ownership_through[Acquisition]` (several): the sub-fields the node's class has
 * (`events.ts`): its type, the people or groups involved, the date (EDTF) and the place, plus
 * `transferred_title_from`/`_to` of an acquisition, `diminished` of a part removal, and
 * `assigned`/`assigned_property` of an attribute assignment. A single node is reached through
 * (the sub-paths create it on the first write); a list has an add and a remove button per node.
 * Every other property of a node stays in the record untouched.
 *
 * The node's type takes the slot's `value_set`, else the Value Sets bound to
 * `<slot path>.classified_as` (issue #213: `vocab:activity_types` on `carried_out[Activity]`):
 * their cards (`ClassificationCards`), else a concept search.
 */
export function EventWidget({ slot, base, only, nodeClass }: EventWidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { label, help } = useSlotText(slot);
  const entries = useEntries(env.doc, slot.path, base);
  const type = nodeClass ?? eventClass(slot.path) ?? "Activity";
  const shown = only ?? eventFields(type);
  const labels = (name: string) => (field: EventField) => t(`widgets.event.${field}`, { name });
  const typePath = `${slot.path}.classified_as`;
  const typeValueSet =
    slot.value_set ?? boundVocabularyIds(env.bundle, env.recordClass, typePath)[0] ?? null;

  if (!slot.multiple) {
    // A single event: the sub-paths reach through it, creating it on the first write.
    return (
      <SlotFieldset label={label} help={help} required={slot.required}>
        {fields(eventSubSlots(slot, slot.path, shown, labels(label), typeValueSet), base, typePath)}
      </SlotFieldset>
    );
  }
  return (
    <SlotFieldset
      label={label}
      help={help}
      required={slot.required}
      onAdd={() => addNode(env.doc, slot.path, { type }, { base, origin: env.origin })}
      addDisabled={env.disabled}
      empty={entries.length === 0}
    >
      {entries.map(([key, entry], index) => {
        const name = t("widgets.entry", { label, number: index + 1 });
        return (
          <div key={key} className={ENTRY}>
            {fields(eventSubSlots(slot, "", shown, labels(name), typeValueSet), entry, typePath)}
            <div>
              <button
                type="button"
                className={SMALL_BUTTON}
                disabled={env.disabled}
                onClick={() => removeEntry(env.doc, slot.path, key, { base, origin: env.origin })}
              >
                {t("widgets.remove", { name })}
              </button>
            </div>
          </div>
        );
      })}
    </SlotFieldset>
  );
}
