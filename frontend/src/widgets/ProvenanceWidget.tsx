import { useTranslation } from "react-i18next";

import { addNode, addReference, removeEntry } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { useEntries, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import {
  hasProvenanceType,
  newPart,
  PART_CLASSES,
  type PartClass,
  PROVENANCE_ACTIVITY,
} from "./provenance.ts";
import { ProvenancePartEntry } from "./ProvenancePartEntry.tsx";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { HELP, ROW, SMALL_BUTTON } from "./styles.ts";
import { useAlreadyGiven } from "./useAlreadyGiven.ts";
import { boundVocabularyIds, readReference } from "./vocab.ts";

/** The i18n key of each add button. */
const ADD_KEYS: Record<PartClass, string> = {
  Acquisition: "widgets.provenance.add_acquisition",
  Payment: "widgets.provenance.add_payment",
  TransferOfCustody: "widgets.provenance.add_transfer_of_custody",
};

/**
 * `provenance` (issue #209): the parts of a provenance event (`part`), as the linked.art
 * Acquisition and Custody pages model them: acquisitions, payments and transfers of custody,
 * each with its own fields ({@link ProvenancePartEntry}), named by class and number
 * ("Acquisition 1", "Payment 1"). "Add acquisition", "Add payment" and "Add transfer of custody"
 * each add an empty part of their class in one write, so one undo step. Other parts are listed by
 * class and kept.
 *
 * Only a provenance event (`classified_as` Provenance Activity) may have these parts
 * (`provenance.json`; `event.json` has no `part`). On any other activity the widget lists the
 * parts it has and offers "Make this a provenance event", which adds the type in one write.
 *
 * The parts' type takes the slot's `value_set` (`vocab:provenance_part_types`), else the Value
 * Sets bound to `<slot path>.classified_as`: its cards, else a concept search.
 */
export function ProvenanceWidget({ slot, base }: WidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { label, help } = useSlotText(slot);
  const entries = useEntries(env.doc, slot.path, base);
  const { json: recordTypes } = useYPath(env.doc, "classified_as", { base: null });
  // Also by a local record of the concept: the button would add the same type again.
  const given = useAlreadyGiven(
    "classified_as",
    recordTypes.map(readReference).filter((type) => type !== null),
    [PROVENANCE_ACTIVITY],
  );
  const provenance = hasProvenanceType(recordTypes) || given.find(PROVENANCE_ACTIVITY) !== null;
  const { json: parts } = useYPath(env.doc, slot.path, { base });
  const typePath = `${slot.path}.classified_as`;
  const typeValueSet =
    slot.value_set ?? boundVocabularyIds(env.bundle, env.recordClass, typePath)[0] ?? null;
  const options = { base, origin: env.origin };

  // Each part is numbered within its class: "Acquisition 1", "Payment 1", "Acquisition 2".
  const counts = new Map<string, number>();
  const names = parts.map((part) => {
    const type =
      typeof part === "object" &&
      part !== null &&
      typeof (part as { type?: unknown }).type === "string"
        ? (part as { type: string }).type
        : "";
    const number = (counts.get(type) ?? 0) + 1;
    counts.set(type, number);
    const kind = t(`widgets.provenance.parts.${type}`, { defaultValue: type });
    return { type, name: t("widgets.provenance.part", { kind, number }) };
  });

  return (
    <SlotFieldset label={label} help={help} required={slot.required} empty={entries.length === 0}>
      {entries.map(([key, entry], index) => {
        const { type, name } = names[index] ?? { type: "", name: "" };
        return (
          <ProvenancePartEntry
            key={key}
            slot={slot}
            entry={entry}
            type={type}
            name={name}
            typeValueSet={typeValueSet}
            typePath={typePath}
            onRemove={() => removeEntry(env.doc, slot.path, key, options)}
          />
        );
      })}
      {provenance ? (
        <div className={ROW}>
          {PART_CLASSES.map((partClass) => (
            <button
              key={partClass}
              type="button"
              className={SMALL_BUTTON}
              disabled={env.disabled}
              onClick={() => addNode(env.doc, slot.path, newPart(partClass), options)}
            >
              {t(ADD_KEYS[partClass])}
            </button>
          ))}
        </div>
      ) : (
        <div className="flex flex-col items-start gap-2">
          <p className={HELP}>{t("widgets.provenance.not_provenance")}</p>
          <button
            type="button"
            className={SMALL_BUTTON}
            disabled={env.disabled}
            onClick={() =>
              addReference(env.doc, "classified_as", PROVENANCE_ACTIVITY, {
                origin: env.origin,
                type: "Type",
              })
            }
          >
            {t("widgets.provenance.make_provenance")}
          </button>
        </div>
      )}
    </SlotFieldset>
  );
}
