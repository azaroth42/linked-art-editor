import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import { addNode, removeEntry, valueToJson, type YMap } from "../crdt/paths.ts";
import { recordMap } from "../crdt/project.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { ClassificationCards } from "../editor/ClassificationCards.tsx";
import { EdtfWidget } from "./EdtfWidget.tsx";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { useEntries, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { ProductionWidget } from "./ProductionWidget.tsx";
import { ReferenceCardButton } from "./ReferenceCardButton.tsx";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { ENTRY, HELP, LABEL, REMOVE_BUTTON } from "./styles.ts";
import { isEmbedded, isWork, memberSlots, TYPICAL_MEMBER_CLASS } from "./typicalMember.ts";

/**
 * `typical_member` (issue #203): a set's prototypical members, `members_exemplified_by`, each a
 * description embedded in the set (`typicalMember.ts`). For a member that is a work (an object,
 * a text, an image, …) the widget edits what it typically is (its Type of Work, the cards of
 * `vocab:type_of_work`) and how it was typically made: the date and place of its production or
 * creation, and its makers (the `production` widget, every maker a part). "Add typical object"
 * adds `{type: HumanMadeObject}` in one write; the first field written creates what it needs
 * (R21). A member of another class shows its class, and a reference to a record (what the
 * reference slot wrote before) its name; both can be removed. Every other property is kept.
 */
export function TypicalMemberWidget({ slot, base }: WidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { label, help } = useSlotText(slot);
  const entries = useEntries(env.doc, slot.path, base);
  const recordUri = String(recordMap(env.doc).get("id") ?? "");
  const add = () =>
    addNode(env.doc, slot.path, { type: TYPICAL_MEMBER_CLASS }, { base, origin: env.origin });

  return (
    <SlotFieldset
      label={label}
      help={help}
      required={slot.required}
      onAdd={slot.multiple || entries.length === 0 ? add : null}
      addLabel={t("widgets.typical_member.add")}
      addDisabled={env.disabled}
      empty={entries.length === 0}
    >
      {entries.map(([key, entry], index) => (
        <TypicalMember
          key={key}
          slot={slot}
          entry={entry}
          index={index}
          name={t("widgets.entry", { label, number: index + 1 })}
          recordUri={recordUri}
          onRemove={() => removeEntry(env.doc, slot.path, key, { base, origin: env.origin })}
        />
      ))}
    </SlotFieldset>
  );
}

interface TypicalMemberProps {
  slot: ProfileSlot;
  entry: YMap;
  index: number;
  /** The member's accessible name, e.g. "Typical Members 1". */
  name: string;
  recordUri: string;
  onRemove: () => void;
}

/** One typical member: its fields by class, or the record it refers to. */
function TypicalMember({ slot, entry, index, name, recordUri, onRemove }: TypicalMemberProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const json = valueToJson(entry) as JsonObject;
  const cls = typeof json.type === "string" ? json.type : "";
  const slots = memberSlots(slot.id, index, cls, (key) =>
    t(`widgets.typical_member.${key}`, { name }),
  );
  const remove = (
    <div>
      <button type="button" className={REMOVE_BUTTON} disabled={env.disabled} onClick={onRemove}>
        {t("widgets.remove", { name })}
      </button>
    </div>
  );

  if (!isEmbedded(json, recordUri)) {
    const id = String(json.id);
    const linked = typeof json._label === "string" ? json._label : (env.refLabels.get(id) ?? id);
    return (
      <div role="group" aria-label={name} className={ENTRY}>
        <p className={LABEL}>{name}</p>
        <p className={`${HELP} flex items-center gap-1`}>
          {t("widgets.typical_member.linked", { label: linked })}
          <ReferenceCardButton uri={id} name={linked} />
        </p>
        {remove}
      </div>
    );
  }
  return (
    <div role="group" aria-label={name} className={ENTRY} data-testid="typical-member">
      <p className={LABEL}>{name}</p>
      <p className={HELP}>
        {t("widgets.typical_member.kind", { class: t(`classes.${cls}`, { defaultValue: cls }) })}
      </p>
      {isWork(cls) && (
        <ClassificationCards
          slot={slots.type}
          base={entry}
          bindingPath={`${slot.path}.classified_as`}
        />
      )}
      {slots.making !== null && (
        <>
          <EdtfWidget slot={slots.making.date} base={entry} />
          <EntityRefAutocomplete slot={slots.making.place} base={entry} />
          <ProductionWidget slot={slots.making.activity} base={entry} />
        </>
      )}
      {slots.making === null && <p className={HELP}>{t("widgets.typical_member.other_class")}</p>}
      {remove}
    </div>
  );
}
