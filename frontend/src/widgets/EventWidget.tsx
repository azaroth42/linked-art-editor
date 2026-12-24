import { useTranslation } from "react-i18next";

import { addNode, removeEntry } from "../crdt/paths.ts";
import { subjectClassOf } from "./assertions.ts";
import { useEntries, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import {
  type EventField,
  eventAddKey,
  eventClass,
  eventFields,
  eventLabelKey,
  eventSubSlots,
} from "./events.ts";
import { EventSubFields } from "./EventSubFields.tsx";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { ENTRY, REMOVE_BUTTON } from "./styles.ts";
import { boundVocabularyIds } from "./vocab.ts";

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
 * `transferred_title_from`/`_to` of an acquisition, `diminished` of a part removal, and the
 * display name, `assigned_property` (a select of the properties the schema allows on the node
 * that has the assignment, owner decision A3) and `assigned` of an attribute assignment. A single node is reached through
 * (the sub-paths create it on the first write); a list has an add and a remove button per node.
 * Every other property of a node stays in the record untouched. An encounter (issue #198) lists
 * its find spot first, labels its agents as who found or collected the object, and its add button
 * says "Add find spot or collecting event"; it adds an `Encounter` as any other list does.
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
  const labels = (name: string) => (field: EventField) => t(eventLabelKey(type, field), { name });
  const addKey = eventAddKey(type);
  const typePath = `${slot.path}.classified_as`;
  const typeValueSet =
    slot.value_set ?? boundVocabularyIds(env.bundle, env.recordClass, typePath)[0] ?? null;
  // What an attribute assignment's `assigned_property` is chosen from (owner decision A3).
  const subjectClass =
    type === "AttributeAssignment" ? subjectClassOf(slot.path, env.recordClass) : null;

  if (!slot.multiple) {
    // A single event: the sub-paths reach through it, creating it on the first write.
    return (
      <SlotFieldset label={label} help={help} required={slot.required}>
        <EventSubFields
          slots={eventSubSlots(slot, slot.path, shown, labels(label), typeValueSet)}
          base={base}
          typePath={typePath}
          subjectClass={subjectClass}
          name={label}
        />
      </SlotFieldset>
    );
  }
  return (
    <SlotFieldset
      label={label}
      help={help}
      required={slot.required}
      onAdd={() => addNode(env.doc, slot.path, { type }, { base, origin: env.origin })}
      addLabel={addKey === null ? null : t(addKey)}
      addDisabled={env.disabled}
      empty={entries.length === 0}
    >
      {entries.map(([key, entry], index) => {
        const name = t("widgets.entry", { label, number: index + 1 });
        return (
          <div key={key} className={ENTRY}>
            <EventSubFields
              slots={eventSubSlots(slot, "", shown, labels(name), typeValueSet)}
              base={entry}
              typePath={typePath}
              subjectClass={subjectClass}
              name={name}
            />
            <div>
              <button
                type="button"
                className={REMOVE_BUTTON}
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
